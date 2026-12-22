from datetime import datetime, timezone
import json
import random
from typing import Literal, cast
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import Session, select

from api.routes.documents import (
    FlashcardResponse,
    QuizQuestionResponse,
    ReviewFlashcardRequest,
    to_flashcard_response,
)
from core.auth import CurrentUser, get_current_user
from core.database import get_session
from models.tables import Document, Flashcard, Quiz, QuizAttempt, QuizQuestion
from services.fsrs import FSRSRating, FSRSState
from services.study_service import (
    count_reviewed_today_utc,
    get_effective_scheduler,
    get_flashcard_reviews,
    load_user_preferences,
    preview_flashcard_schedule,
    review_flashcard,
)

router = APIRouter()

DEFAULT_DAILY_REVIEW_GOAL = 20


class ScheduledIntervalPreview(BaseModel):
    scheduled_days: int
    next_review_date: datetime
    state_after: FSRSState


class FlashcardSchedulePreviewResponse(BaseModel):
    flashcard_id: uuid.UUID
    scheduler_used: Literal["sm2", "fsrs"]
    intervals: dict[FSRSRating, ScheduledIntervalPreview]


class FlashcardReviewResponse(BaseModel):
    id: uuid.UUID
    flashcard_id: uuid.UUID
    rating: FSRSRating
    scheduler_used: Literal["sm2", "fsrs"]
    reviewed_at: datetime
    elapsed_days: float
    scheduled_days: int
    review_duration_ms: int | None
    state_before: FSRSState
    state_after: FSRSState
    stability_after: float | None
    difficulty_after: float | None
    shadow_scheduled_days: int | None
    shadow_stability: float | None
    shadow_difficulty: float | None
    shadow_state: FSRSState | None


class FlashcardReviewListResponse(BaseModel):
    flashcard_id: uuid.UUID
    reviews: list[FlashcardReviewResponse]
    next_before_reviewed_at: datetime | None = None


def _get_owned_flashcard(
    session: Session,
    flashcard_id: uuid.UUID,
    current_user: CurrentUser,
) -> Flashcard:
    statement = (
        select(Flashcard)
        .join(Document, Flashcard.document_id == Document.id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
        .where(Flashcard.id == flashcard_id)
    )
    flashcard = session.exec(statement).first()
    if not flashcard:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Flashcard not found",
        )
    return flashcard


@router.get("/study/flashcards/due", response_model=list[FlashcardResponse])
def get_due_flashcards(
    apply_daily_goal: bool = Query(default=False),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[FlashcardResponse]:
    """Fetch flashcards due for review across all user documents."""
    now = datetime.now(timezone.utc)
    statement = (
        select(Flashcard)
        .join(Document, Flashcard.document_id == Document.id)
        .where(Document.clerk_user_id == current_user.clerk_user_id)
        .where(Flashcard.next_review_date <= now)
        .order_by(Flashcard.next_review_date.asc())
    )
    flashcards = list(session.exec(statement).all())
    prefs = load_user_preferences(session, current_user.clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)

    if apply_daily_goal:
        daily_goal = prefs.daily_review_goal if prefs is not None else DEFAULT_DAILY_REVIEW_GOAL
        reviewed_today = count_reviewed_today_utc(session, current_user.clerk_user_id, now=now)
        remaining_quota = max(0, daily_goal - reviewed_today)
        flashcards = flashcards[:remaining_quota]

    return [
        to_flashcard_response(card, scheduler_used=effective_scheduler)
        for card in flashcards
    ]


@router.post("/study/flashcards/{flashcard_id}/review", response_model=FlashcardResponse)
def review_flashcard_endpoint(
    flashcard_id: uuid.UUID,
    request: ReviewFlashcardRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FlashcardResponse:
    """Update SRS stats for a flashcard based on the rating."""
    _get_owned_flashcard(session, flashcard_id, current_user)

    updated_flashcard = review_flashcard(
        session=session,
        flashcard_id=flashcard_id,
        rating=request.rating,
        clerk_user_id=current_user.clerk_user_id,
        review_duration_ms=request.review_duration_ms,
    )
    if updated_flashcard is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Flashcard not found",
        )

    prefs = load_user_preferences(session, current_user.clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)
    return to_flashcard_response(updated_flashcard, scheduler_used=effective_scheduler)


@router.get(
    "/study/flashcards/{flashcard_id}/preview",
    response_model=FlashcardSchedulePreviewResponse,
)
def preview_flashcard_endpoint(
    flashcard_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FlashcardSchedulePreviewResponse:
    """Preview next review intervals for all four ratings without writing to the database."""
    flashcard = _get_owned_flashcard(session, flashcard_id, current_user)
    effective_scheduler, previews = preview_flashcard_schedule(
        session=session,
        flashcard=flashcard,
        clerk_user_id=current_user.clerk_user_id,
    )
    return FlashcardSchedulePreviewResponse(
        flashcard_id=flashcard.id,
        scheduler_used=effective_scheduler,
        intervals={
            rating: ScheduledIntervalPreview(
                scheduled_days=item.scheduled_days,
                next_review_date=item.next_review_date,
                state_after=item.state_after,
            )
            for rating, item in previews.items()
        },
    )


@router.get(
    "/study/flashcards/{flashcard_id}/reviews",
    response_model=FlashcardReviewListResponse,
)
def list_flashcard_reviews_endpoint(
    flashcard_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    before_reviewed_at: datetime | None = Query(default=None),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> FlashcardReviewListResponse:
    """Fetch paginated review history for a flashcard owned by the caller."""
    _get_owned_flashcard(session, flashcard_id, current_user)
    rows, next_cursor = get_flashcard_reviews(
        session=session,
        flashcard_id=flashcard_id,
        limit=limit,
        before_reviewed_at=before_reviewed_at,
    )
    return FlashcardReviewListResponse(
        flashcard_id=flashcard_id,
        reviews=[
            FlashcardReviewResponse(
                id=row.id,
                flashcard_id=row.flashcard_id,
                rating=cast(FSRSRating, row.rating),
                scheduler_used=cast(Literal["sm2", "fsrs"], row.scheduler_used),
                reviewed_at=row.reviewed_at,
                elapsed_days=row.elapsed_days,
                scheduled_days=row.scheduled_days,
                review_duration_ms=row.review_duration_ms,
                state_before=cast(FSRSState, row.state_before),
                state_after=cast(FSRSState, row.state_after),
                stability_after=row.stability_after,
                difficulty_after=row.difficulty_after,
                shadow_scheduled_days=row.shadow_scheduled_days,
                shadow_stability=row.shadow_stability,
                shadow_difficulty=row.shadow_difficulty,
                shadow_state=cast(FSRSState | None, row.shadow_state),
            )
            for row in rows
        ],
        next_before_reviewed_at=next_cursor,
    )

@router.get("/study/quizzes/mixed", response_model=list[QuizQuestionResponse])
def get_mixed_quiz(current_user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)):
    """Generate a cross-document quiz prioritizing weakest topics from past attempts."""
    # 1. Find all documents owned by user
    docs = session.exec(select(Document.id).where(Document.clerk_user_id == current_user.clerk_user_id)).all()
    if not docs:
        return []

    # Get recent incorrect question IDs
    attempts = session.exec(
        select(QuizAttempt)
        .where(QuizAttempt.document_id.in_(docs))
        .order_by(QuizAttempt.created_at.desc())
        .limit(30)
    ).all()

    incorrect_ids_set = set()
    for attempt in attempts:
        try:
            ids = json.loads(attempt.incorrect_question_ids)
            incorrect_ids_set.update(ids)
        except Exception:
            continue

    # Fetch those specific questions (weak topics)
    mixed_questions = []
    if incorrect_ids_set:
        valid_uuids = []
        for id_str in incorrect_ids_set:
            try:
                valid_uuids.append(uuid.UUID(id_str))
            except Exception:
                pass
        if valid_uuids:
            weak_questions = session.exec(
                select(QuizQuestion)
                .where(QuizQuestion.id.in_(valid_uuids))
            ).all()
            mixed_questions.extend(weak_questions)

    # If we have less than 10, fill up with random questions from user's documents
    if len(mixed_questions) < 10:
        limit_needed = 10 - len(mixed_questions)
        exclude_ids = [q.id for q in mixed_questions]

        random_statement = (
            select(QuizQuestion)
            .join(Quiz, QuizQuestion.quiz_id == Quiz.id)
            .where(Quiz.document_id.in_(docs))
        )
        if exclude_ids:
            random_statement = random_statement.where(QuizQuestion.id.not_in(exclude_ids))

        random_questions = session.exec(random_statement).all()
        random.shuffle(random_questions)
        mixed_questions.extend(random_questions[:limit_needed])

    # Limit to 10 and shuffle
    random.shuffle(mixed_questions)
    mixed_questions = mixed_questions[:10]

    return [
        QuizQuestionResponse(
            id=q.id,
            question=q.question,
            options=json.loads(q.options),
            correct_answer_index=q.correct_answer_index,
            explanation=q.explanation,
            order_index=q.order_index,
        )
        for q in mixed_questions
    ]
