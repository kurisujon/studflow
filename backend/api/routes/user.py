from datetime import datetime, timedelta, timezone
from typing import Literal, cast
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session, select
from sqlalchemy import text, func
from core.config import settings
from core.database import engine, get_session, commit_and_reassert_rls
from core.auth import get_authenticated_user_id, get_current_user, CurrentUser
from models.tables import (
    Document,
    Flashcard,
    FlashcardReview,
    QuizAttempt,
    QuizQuestion,
    UserPreferences,
)
from services.clerk_users import get_user_access_profile
from services.fsrs import ensure_utc

router = APIRouter()


class UserAccessStatusResponse(BaseModel):
    clerk_user_id: str
    email: str | None = None
    full_name: str
    role: str
    is_admin: bool
    approved: bool
    suspended: bool
    status: str


@router.get("/user/access-status", response_model=UserAccessStatusResponse)
def get_user_access_status(
    user_id: str = Depends(get_authenticated_user_id),
) -> UserAccessStatusResponse:
    profile = get_user_access_profile(user_id)
    return UserAccessStatusResponse(
        clerk_user_id=profile.clerk_user_id,
        email=profile.email,
        full_name=profile.full_name,
        role=profile.role,
        is_admin=(profile.role == "admin"),
        approved=profile.approved,
        suspended=profile.suspended,
        status=profile.status,
    )

class UserPreferencesResponse(BaseModel):
    id: uuid.UUID
    theme: str
    daily_review_goal: int
    sm2_aggressiveness: float
    scheduler_algorithm: Literal["sm2", "fsrs"] = "sm2"
    desired_retention: float = 0.90
    fsrs_available: bool = False


class UpdatePreferencesRequest(BaseModel):
    theme: str | None = None
    daily_review_goal: int | None = Field(default=None, ge=1, le=500)
    sm2_aggressiveness: float | None = None
    scheduler_algorithm: Literal["sm2", "fsrs"] | None = None
    desired_retention: float | None = Field(default=None, ge=0.70, le=0.97)


def _to_user_preferences_response(prefs: UserPreferences) -> UserPreferencesResponse:
    scheduler = (
        cast(Literal["sm2", "fsrs"], prefs.scheduler_algorithm)
        if prefs.scheduler_algorithm in {"sm2", "fsrs"}
        else "sm2"
    )
    return UserPreferencesResponse(
        id=prefs.id,
        theme=prefs.theme,
        daily_review_goal=prefs.daily_review_goal,
        sm2_aggressiveness=prefs.sm2_aggressiveness,
        scheduler_algorithm=scheduler,
        desired_retention=prefs.desired_retention,
        fsrs_available=settings.fsrs_enabled,
    )

class UserStatsResponse(BaseModel):
    total_documents: int
    total_flashcards: int
    avg_quiz_score: int
    streak_days: int
    streak_activity: list[bool] # last 7 days including today

class QueueItem(BaseModel):
    title: str
    subtitle: str
    badge: str
    color: str
    text_color: str

class UserQueueResponse(BaseModel):
    tasks: list[QueueItem]

@router.get("/user/preferences", response_model=UserPreferencesResponse)
def get_user_preferences(
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UserPreferencesResponse:
    statement = select(UserPreferences).where(UserPreferences.clerk_user_id == current_user.clerk_user_id)
    prefs = session.exec(statement).first()
    if not prefs:
        prefs = UserPreferences(clerk_user_id=current_user.clerk_user_id)
        session.add(prefs)
        commit_and_reassert_rls(session, current_user.clerk_user_id)
        session.refresh(prefs)
    return _to_user_preferences_response(prefs)


@router.put("/user/preferences", response_model=UserPreferencesResponse)
def update_user_preferences(
    request: UpdatePreferencesRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> UserPreferencesResponse:
    if request.scheduler_algorithm == "fsrs" and not settings.fsrs_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="FSRS scheduling is not enabled.",
        )

    statement = select(UserPreferences).where(UserPreferences.clerk_user_id == current_user.clerk_user_id)
    prefs = session.exec(statement).first()
    if not prefs:
        prefs = UserPreferences(clerk_user_id=current_user.clerk_user_id)
        session.add(prefs)

    if request.theme is not None:
        prefs.theme = request.theme
    if request.daily_review_goal is not None:
        prefs.daily_review_goal = request.daily_review_goal
    if request.sm2_aggressiveness is not None:
        prefs.sm2_aggressiveness = request.sm2_aggressiveness
    if request.scheduler_algorithm is not None:
        prefs.scheduler_algorithm = request.scheduler_algorithm
    if request.desired_retention is not None:
        prefs.desired_retention = request.desired_retention

    prefs.updated_at = datetime.now(timezone.utc)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(prefs)
    return _to_user_preferences_response(prefs)

@router.get("/user/stats", response_model=UserStatsResponse)
def get_user_stats(current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)):
    docs = session.exec(select(Document).where(Document.clerk_user_id == current_user.clerk_user_id)).all()
    doc_ids = [d.id for d in docs]

    if not doc_ids:
        return UserStatsResponse(
            total_documents=0,
            total_flashcards=0,
            avg_quiz_score=0,
            streak_days=0,
            streak_activity=[False]*7
        )

    flashcards_count = session.exec(
        select(func.count(Flashcard.id)).where(Flashcard.document_id.in_(doc_ids))
    ).first() or 0

    attempts = session.exec(
        select(QuizAttempt).where(QuizAttempt.document_id.in_(doc_ids))
    ).all()

    avg_score = 0
    if attempts:
        total_pct = sum([(a.score / a.total_questions)*100 for a in attempts if a.total_questions > 0])
        avg_score = int(total_pct / len(attempts))

    # Streak logic combines quiz attempts and (when enabled) flashcard reviews
    today = datetime.now(timezone.utc).date()
    activity_dates = {ensure_utc(a.created_at).date() for a in attempts}
    if settings.fsrs_shadow_enabled:
        window_start = datetime(
            today.year,
            today.month,
            today.day,
            tzinfo=timezone.utc,
        ) - timedelta(days=6)
        review_timestamps = session.exec(
            select(FlashcardReview.reviewed_at)
            .where(FlashcardReview.document_id.in_(doc_ids))
            .where(FlashcardReview.reviewed_at >= window_start)
        ).all()
        activity_dates.update(ensure_utc(ts).date() for ts in review_timestamps)

    streak_activity = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        streak_activity.append(day in activity_dates)

    streak_days = 0
    for i in range(7):
        if today - timedelta(days=i) in activity_dates:
            streak_days += 1
        else:
            break

    return UserStatsResponse(
        total_documents=len(docs),
        total_flashcards=flashcards_count,
        avg_quiz_score=avg_score,
        streak_days=streak_days,
        streak_activity=streak_activity
    )

@router.get("/user/queue", response_model=UserQueueResponse)
def get_user_queue(current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)):
    docs = session.exec(select(Document).where(Document.clerk_user_id == current_user.clerk_user_id)).all()
    doc_ids = [d.id for d in docs]

    if not doc_ids:
        return UserQueueResponse(tasks=[])

    tasks = []

    # Flashcards due
    due_flashcards = session.exec(
        select(func.count(Flashcard.id))
        .where(Flashcard.document_id.in_(doc_ids))
        .where(Flashcard.next_review_date <= datetime.now(timezone.utc))
    ).first() or 0

    if due_flashcards > 0:
        tasks.append(QueueItem(
            title="Daily Flashcard Review",
            subtitle=f"{due_flashcards} cards due",
            badge="Review",
            color="#fef2f2",
            text_color="#ef4444"
        ))

    # Weak topics
    attempts = session.exec(
        select(QuizAttempt)
        .where(QuizAttempt.document_id.in_(doc_ids))
        .order_by(QuizAttempt.created_at.desc())
        .limit(10)
    ).all()

    weak_count = 0
    for a in attempts:
        if a.incorrect_question_ids and a.incorrect_question_ids != "[]":
            weak_count += 1

    if weak_count > 0:
        tasks.append(QueueItem(
            title="Challenge Mode",
            subtitle=f"Weak topics from {weak_count} quizzes",
            badge="Practice",
            color="#fdf4ff",
            text_color="#d946ef"
        ))

    return UserQueueResponse(tasks=tasks)
