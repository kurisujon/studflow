"""Exam Planner and Study Sets API routes (/api/planner/*)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Literal, cast
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from api.routes.documents import (
    FlashcardResponse,
    QuizQuestionResponse,
    to_flashcard_response,
)
from core.auth import CurrentUser, get_current_user
from core.config import settings
from core.database import commit_and_reassert_rls, get_session
from models.tables import (
    Document,
    DocumentStatus,
    ExamGoal,
    Flashcard,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    StudySet,
    StudySetDocument,
)
from services.exam_planner import (
    ExamStudyPlan,
    ExamUrgency,
    compute_exam_study_plan,
    overview_sort_key,
)
from services.fsrs import ensure_utc
from services.study_service import get_effective_scheduler, load_user_preferences

router = APIRouter()

ExamStatus = Literal["active", "completed", "archived"]
ExamStatusFilter = Literal["active", "completed", "archived", "all"]


def _require_exam_planner_enabled() -> None:
    if not settings.exam_planner_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Exam planner is not enabled.",
        )


def _normalize_title(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Title cannot be blank.")
    if len(cleaned) > 160:
        raise ValueError("Title must be 160 characters or fewer.")
    return cleaned


def _normalize_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned or None


class PlannerCapabilitiesResponse(BaseModel):
    exam_planner_enabled: bool


class StudySetCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    document_ids: list[uuid.UUID] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _normalize_title(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _normalize_description(value)

    @field_validator("document_ids")
    @classmethod
    def deduplicate_document_ids(cls, values: list[uuid.UUID]) -> list[uuid.UUID]:
        return list(dict.fromkeys(values))


class StudySetUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_title(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _normalize_description(value)


class StudySetAttachDocumentRequest(BaseModel):
    document_id: uuid.UUID


class StudySetDocumentSummary(BaseModel):
    id: uuid.UUID
    filename: str
    status: DocumentStatus
    created_at: datetime


class StudySetResponse(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None
    document_ids: list[uuid.UUID]
    document_count: int
    created_at: datetime
    updated_at: datetime


class ExamGoalCreateRequest(BaseModel):
    study_set_id: uuid.UUID
    title: str = Field(min_length=1, max_length=160)
    exam_date: datetime
    target_readiness: float = Field(default=0.85, ge=0.50, le=0.99)
    daily_study_minutes: int | None = Field(default=None, ge=5, le=480)
    status: ExamStatus = "active"

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _normalize_title(value)

    @field_validator("exam_date")
    @classmethod
    def normalize_exam_date(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class ExamGoalUpdateRequest(BaseModel):
    study_set_id: uuid.UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=160)
    exam_date: datetime | None = None
    target_readiness: float | None = Field(default=None, ge=0.50, le=0.99)
    daily_study_minutes: int | None = Field(default=None, ge=5, le=480)
    status: ExamStatus | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_title(value)

    @field_validator("exam_date")
    @classmethod
    def normalize_exam_date(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return ensure_utc(value)


class ExamGoalResponse(BaseModel):
    id: uuid.UUID
    study_set_id: uuid.UUID
    title: str
    exam_date: datetime
    target_readiness: float
    daily_study_minutes: int | None
    status: ExamStatus
    created_at: datetime
    updated_at: datetime


class StudySetDetailResponse(StudySetResponse):
    documents: list[StudySetDocumentSummary]
    exams: list[ExamGoalResponse]


class DocumentStudyPriorityResponse(BaseModel):
    document_id: uuid.UUID
    filename: str
    due_now_cards: int
    pending_cards: int
    weak_question_count: int
    predicted_retention: float | None
    priority_score: float


class ExamStudyPlanResponse(BaseModel):
    exam: ExamGoalResponse
    study_set_title: str
    readiness_score: float
    urgency: ExamUrgency
    days_remaining: int
    is_overdue: bool
    total_cards: int
    due_now_cards: int
    due_before_exam_cards: int
    new_cards: int
    predicted_card_retention: float | None
    quiz_accuracy: float | None
    weak_question_count: int
    recommended_cards_today: int
    recommended_weak_questions_today: int
    documents: list[DocumentStudyPriorityResponse]


class PlannerOverviewResponse(BaseModel):
    active_exams: list[ExamStudyPlanResponse]
    total_active_exams: int


def _to_exam_goal_response(goal: ExamGoal) -> ExamGoalResponse:
    goal_status = (
        cast(ExamStatus, goal.status)
        if goal.status in {"active", "completed", "archived"}
        else "active"
    )
    return ExamGoalResponse(
        id=goal.id,
        study_set_id=goal.study_set_id,
        title=goal.title,
        exam_date=ensure_utc(goal.exam_date),
        target_readiness=goal.target_readiness,
        daily_study_minutes=goal.daily_study_minutes,
        status=goal_status,
        created_at=ensure_utc(goal.created_at),
        updated_at=ensure_utc(goal.updated_at),
    )


def _load_study_set_document_ids(
    session: Session,
    *,
    study_set_ids: list[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    if not study_set_ids:
        return {}
    links = session.exec(
        select(StudySetDocument)
        .where(StudySetDocument.study_set_id.in_(study_set_ids))
        .order_by(StudySetDocument.created_at.asc(), StudySetDocument.id.asc())
    ).all()
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {sid: [] for sid in study_set_ids}
    for link in links:
        grouped.setdefault(link.study_set_id, []).append(link.document_id)
    return grouped


def _to_study_set_response(
    study_set: StudySet,
    document_ids: list[uuid.UUID],
) -> StudySetResponse:
    return StudySetResponse(
        id=study_set.id,
        title=study_set.title,
        description=study_set.description,
        document_ids=document_ids,
        document_count=len(document_ids),
        created_at=ensure_utc(study_set.created_at),
        updated_at=ensure_utc(study_set.updated_at),
    )


def _get_owned_study_set(
    session: Session,
    *,
    study_set_id: uuid.UUID,
    clerk_user_id: str,
) -> StudySet:
    study_set = session.exec(
        select(StudySet)
        .where(StudySet.id == study_set_id)
        .where(StudySet.clerk_user_id == clerk_user_id)
    ).first()
    if study_set is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Study set not found.",
        )
    return study_set


def _get_owned_document(
    session: Session,
    *,
    document_id: uuid.UUID,
    clerk_user_id: str,
) -> Document:
    document = session.exec(
        select(Document)
        .where(Document.id == document_id)
        .where(Document.clerk_user_id == clerk_user_id)
    ).first()
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    return document


def _get_owned_documents_by_ids(
    session: Session,
    *,
    document_ids: list[uuid.UUID],
    clerk_user_id: str,
) -> list[Document]:
    if not document_ids:
        return []
    docs = session.exec(
        select(Document)
        .where(Document.id.in_(document_ids))
        .where(Document.clerk_user_id == clerk_user_id)
    ).all()
    by_id = {doc.id: doc for doc in docs}
    if len(by_id) != len(document_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more documents were not found.",
        )
    return [by_id[did] for did in document_ids]


def _get_owned_exam_goal(
    session: Session,
    *,
    exam_id: uuid.UUID,
    clerk_user_id: str,
) -> ExamGoal:
    goal = session.exec(
        select(ExamGoal)
        .where(ExamGoal.id == exam_id)
        .where(ExamGoal.clerk_user_id == clerk_user_id)
    ).first()
    if goal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam goal not found.",
        )
    return goal


def _load_study_set_documents(
    session: Session,
    *,
    study_set_id: uuid.UUID,
    clerk_user_id: str,
) -> list[Document]:
    links = session.exec(
        select(StudySetDocument)
        .where(StudySetDocument.study_set_id == study_set_id)
        .order_by(StudySetDocument.created_at.asc(), StudySetDocument.id.asc())
    ).all()
    doc_ids = [link.document_id for link in links]
    if not doc_ids:
        return []
    docs = session.exec(
        select(Document)
        .where(Document.id.in_(doc_ids))
        .where(Document.clerk_user_id == clerk_user_id)
    ).all()
    by_id = {doc.id: doc for doc in docs}
    return [by_id[did] for did in doc_ids if did in by_id]


def _build_plan_inputs_and_compute(
    session: Session,
    *,
    exam_goal: ExamGoal,
    documents: list[Document],
    fsrs_enabled: bool,
    now_utc: datetime,
) -> tuple[ExamStudyPlan, list[Flashcard], dict[uuid.UUID, QuizQuestion]]:
    doc_ids = [doc.id for doc in documents]
    if not doc_ids:
        plan = compute_exam_study_plan(
            exam_goal=exam_goal,
            documents=[],
            flashcards=[],
            quiz_attempts=[],
            question_doc_map={},
            fsrs_enabled=fsrs_enabled,
            now=now_utc,
        )
        return plan, [], {}

    flashcards = list(
        session.exec(
            select(Flashcard).where(Flashcard.document_id.in_(doc_ids))
        ).all()
    )
    quiz_attempts = list(
        session.exec(
            select(QuizAttempt)
            .where(QuizAttempt.document_id.in_(doc_ids))
            .order_by(QuizAttempt.created_at.desc())
        ).all()
    )
    quiz_rows = session.exec(
        select(QuizQuestion, Quiz.document_id)
        .join(Quiz, QuizQuestion.quiz_id == Quiz.id)
        .where(Quiz.document_id.in_(doc_ids))
        .order_by(Quiz.document_id.asc(), QuizQuestion.order_index.asc(), QuizQuestion.id.asc())
    ).all()

    question_map: dict[uuid.UUID, QuizQuestion] = {}
    question_doc_map: dict[uuid.UUID, uuid.UUID] = {}
    for question, doc_id in quiz_rows:
        question_map[question.id] = question
        question_doc_map[question.id] = doc_id

    plan = compute_exam_study_plan(
        exam_goal=exam_goal,
        documents=documents,
        flashcards=flashcards,
        quiz_attempts=quiz_attempts,
        question_doc_map=question_doc_map,
        fsrs_enabled=fsrs_enabled,
        now=now_utc,
    )
    return plan, flashcards, question_map


def _to_exam_study_plan_response(
    *,
    exam_goal: ExamGoal,
    study_set_title: str,
    plan: ExamStudyPlan,
) -> ExamStudyPlanResponse:
    return ExamStudyPlanResponse(
        exam=_to_exam_goal_response(exam_goal),
        study_set_title=study_set_title,
        readiness_score=plan.readiness_score,
        urgency=plan.urgency,
        days_remaining=plan.days_remaining,
        is_overdue=plan.is_overdue,
        total_cards=plan.total_cards,
        due_now_cards=plan.due_now_cards,
        due_before_exam_cards=plan.due_before_exam_cards,
        new_cards=plan.new_cards,
        predicted_card_retention=plan.predicted_card_retention,
        quiz_accuracy=plan.quiz_accuracy,
        weak_question_count=plan.weak_question_count,
        recommended_cards_today=plan.recommended_cards_today,
        recommended_weak_questions_today=plan.recommended_weak_questions_today,
        documents=[
            DocumentStudyPriorityResponse(
                document_id=item.document_id,
                filename=item.filename,
                due_now_cards=item.due_now_cards,
                pending_cards=item.pending_cards,
                weak_question_count=item.weak_question_count,
                predicted_retention=item.predicted_retention,
                priority_score=item.priority_score,
            )
            for item in plan.documents
        ],
    )


@router.get("/planner/capabilities", response_model=PlannerCapabilitiesResponse)
def get_planner_capabilities(
    _current_user: CurrentUser = Depends(get_current_user),
) -> PlannerCapabilitiesResponse:
    return PlannerCapabilitiesResponse(
        exam_planner_enabled=settings.exam_planner_enabled
    )


@router.get("/planner/study-sets", response_model=list[StudySetResponse])
def list_study_sets(
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[StudySetResponse]:
    _require_exam_planner_enabled()
    sets = session.exec(
        select(StudySet)
        .where(StudySet.clerk_user_id == current_user.clerk_user_id)
        .order_by(StudySet.created_at.desc(), StudySet.id.asc())
    ).all()
    grouped_doc_ids = _load_study_set_document_ids(
        session,
        study_set_ids=[item.id for item in sets],
    )
    return [
        _to_study_set_response(item, grouped_doc_ids.get(item.id, []))
        for item in sets
    ]


@router.post(
    "/planner/study-sets",
    response_model=StudySetResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_study_set(
    request: StudySetCreateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StudySetResponse:
    _require_exam_planner_enabled()
    _get_owned_documents_by_ids(
        session,
        document_ids=request.document_ids,
        clerk_user_id=current_user.clerk_user_id,
    )
    now_utc = datetime.now(timezone.utc)
    study_set = StudySet(
        clerk_user_id=current_user.clerk_user_id,
        title=request.title,
        description=request.description,
        created_at=now_utc,
        updated_at=now_utc,
    )
    session.add(study_set)
    session.flush()

    for doc_id in request.document_ids:
        session.add(
            StudySetDocument(
                study_set_id=study_set.id,
                document_id=doc_id,
                created_at=now_utc,
            )
        )

    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(study_set)
    return _to_study_set_response(study_set, list(request.document_ids))


@router.get(
    "/planner/study-sets/{study_set_id}",
    response_model=StudySetDetailResponse,
)
def get_study_set(
    study_set_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StudySetDetailResponse:
    _require_exam_planner_enabled()
    study_set = _get_owned_study_set(
        session,
        study_set_id=study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    docs = _load_study_set_documents(
        session,
        study_set_id=study_set.id,
        clerk_user_id=current_user.clerk_user_id,
    )
    exams = session.exec(
        select(ExamGoal)
        .where(ExamGoal.study_set_id == study_set.id)
        .where(ExamGoal.clerk_user_id == current_user.clerk_user_id)
        .order_by(ExamGoal.exam_date.asc(), ExamGoal.id.asc())
    ).all()
    doc_ids = [doc.id for doc in docs]
    return StudySetDetailResponse(
        id=study_set.id,
        title=study_set.title,
        description=study_set.description,
        document_ids=doc_ids,
        document_count=len(doc_ids),
        created_at=ensure_utc(study_set.created_at),
        updated_at=ensure_utc(study_set.updated_at),
        documents=[
            StudySetDocumentSummary(
                id=doc.id,
                filename=doc.filename,
                status=doc.status,
                created_at=ensure_utc(doc.created_at),
            )
            for doc in docs
        ],
        exams=[_to_exam_goal_response(goal) for goal in exams],
    )


@router.put(
    "/planner/study-sets/{study_set_id}",
    response_model=StudySetResponse,
)
def update_study_set(
    study_set_id: uuid.UUID,
    request: StudySetUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StudySetResponse:
    _require_exam_planner_enabled()
    study_set = _get_owned_study_set(
        session,
        study_set_id=study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    fields_set = request.model_fields_set
    if "title" in fields_set:
        if request.title is None:
            raise HTTPException(
                status_code=422,
                detail="Title cannot be null.",
            )
        study_set.title = request.title
    if "description" in fields_set:
        study_set.description = request.description
    study_set.updated_at = datetime.now(timezone.utc)
    session.add(study_set)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(study_set)

    grouped_doc_ids = _load_study_set_document_ids(session, study_set_ids=[study_set.id])
    return _to_study_set_response(study_set, grouped_doc_ids.get(study_set.id, []))


@router.delete(
    "/planner/study-sets/{study_set_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_study_set(
    study_set_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    _require_exam_planner_enabled()
    study_set = _get_owned_study_set(
        session,
        study_set_id=study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    session.exec(
        delete(ExamGoal)
        .where(ExamGoal.study_set_id == study_set.id)
        .where(ExamGoal.clerk_user_id == current_user.clerk_user_id)
    )
    session.exec(
        delete(StudySetDocument).where(StudySetDocument.study_set_id == study_set.id)
    )
    session.delete(study_set)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/planner/study-sets/{study_set_id}/documents",
    response_model=StudySetResponse,
    status_code=status.HTTP_201_CREATED,
)
def attach_document_to_study_set(
    study_set_id: uuid.UUID,
    request: StudySetAttachDocumentRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> StudySetResponse:
    _require_exam_planner_enabled()
    study_set = _get_owned_study_set(
        session,
        study_set_id=study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    _get_owned_document(
        session,
        document_id=request.document_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    existing = session.exec(
        select(StudySetDocument)
        .where(StudySetDocument.study_set_id == study_set.id)
        .where(StudySetDocument.document_id == request.document_id)
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document is already attached to this study set.",
        )

    now_utc = datetime.now(timezone.utc)
    session.add(
        StudySetDocument(
            study_set_id=study_set.id,
            document_id=request.document_id,
            created_at=now_utc,
        )
    )
    study_set.updated_at = now_utc
    session.add(study_set)
    try:
        commit_and_reassert_rls(session, current_user.clerk_user_id)
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document is already attached to this study set.",
        ) from exc

    session.refresh(study_set)
    grouped_doc_ids = _load_study_set_document_ids(session, study_set_ids=[study_set.id])
    return _to_study_set_response(study_set, grouped_doc_ids.get(study_set.id, []))


@router.delete(
    "/planner/study-sets/{study_set_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def detach_document_from_study_set(
    study_set_id: uuid.UUID,
    document_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    _require_exam_planner_enabled()
    study_set = _get_owned_study_set(
        session,
        study_set_id=study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    link = session.exec(
        select(StudySetDocument)
        .where(StudySetDocument.study_set_id == study_set.id)
        .where(StudySetDocument.document_id == document_id)
    ).first()
    if link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Study set document membership not found.",
        )
    session.delete(link)
    study_set.updated_at = datetime.now(timezone.utc)
    session.add(study_set)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/planner/exams", response_model=list[ExamGoalResponse])
def list_exam_goals(
    status_filter: ExamStatusFilter = Query(default="all"),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[ExamGoalResponse]:
    _require_exam_planner_enabled()
    statement = select(ExamGoal).where(
        ExamGoal.clerk_user_id == current_user.clerk_user_id
    )
    if status_filter != "all":
        statement = statement.where(ExamGoal.status == status_filter)
    statement = statement.order_by(ExamGoal.exam_date.asc(), ExamGoal.id.asc())
    goals = session.exec(statement).all()
    return [_to_exam_goal_response(goal) for goal in goals]


@router.post(
    "/planner/exams",
    response_model=ExamGoalResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_exam_goal(
    request: ExamGoalCreateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ExamGoalResponse:
    _require_exam_planner_enabled()
    _get_owned_study_set(
        session,
        study_set_id=request.study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    now_utc = datetime.now(timezone.utc)
    goal = ExamGoal(
        clerk_user_id=current_user.clerk_user_id,
        study_set_id=request.study_set_id,
        title=request.title,
        exam_date=request.exam_date,
        target_readiness=request.target_readiness,
        daily_study_minutes=request.daily_study_minutes,
        status=request.status,
        created_at=now_utc,
        updated_at=now_utc,
    )
    session.add(goal)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(goal)
    return _to_exam_goal_response(goal)


@router.get("/planner/exams/{exam_id}", response_model=ExamGoalResponse)
def get_exam_goal(
    exam_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ExamGoalResponse:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    return _to_exam_goal_response(goal)


@router.put("/planner/exams/{exam_id}", response_model=ExamGoalResponse)
def update_exam_goal(
    exam_id: uuid.UUID,
    request: ExamGoalUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ExamGoalResponse:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    fields_set = request.model_fields_set

    for required_field in ("study_set_id", "title", "exam_date", "target_readiness", "status"):
        if required_field in fields_set and getattr(request, required_field) is None:
            raise HTTPException(
                status_code=422,
                detail=f"{required_field} cannot be null.",
            )

    if request.study_set_id is not None:
        _get_owned_study_set(
            session,
            study_set_id=request.study_set_id,
            clerk_user_id=current_user.clerk_user_id,
        )
        goal.study_set_id = request.study_set_id
    if request.title is not None:
        goal.title = request.title
    if request.exam_date is not None:
        goal.exam_date = request.exam_date
    if request.target_readiness is not None:
        goal.target_readiness = request.target_readiness
    if "daily_study_minutes" in fields_set:
        goal.daily_study_minutes = request.daily_study_minutes
    if request.status is not None:
        goal.status = request.status

    goal.updated_at = datetime.now(timezone.utc)
    session.add(goal)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    session.refresh(goal)
    return _to_exam_goal_response(goal)


@router.delete(
    "/planner/exams/{exam_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_exam_goal(
    exam_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Response:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    session.delete(goal)
    commit_and_reassert_rls(session, current_user.clerk_user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/planner/exams/{exam_id}/plan", response_model=ExamStudyPlanResponse)
def get_exam_study_plan(
    exam_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> ExamStudyPlanResponse:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    study_set = _get_owned_study_set(
        session,
        study_set_id=goal.study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    docs = _load_study_set_documents(
        session,
        study_set_id=study_set.id,
        clerk_user_id=current_user.clerk_user_id,
    )
    prefs = load_user_preferences(session, current_user.clerk_user_id)
    fsrs_enabled = get_effective_scheduler(prefs) == "fsrs"
    now_utc = datetime.now(timezone.utc)
    plan, _, _ = _build_plan_inputs_and_compute(
        session,
        exam_goal=goal,
        documents=docs,
        fsrs_enabled=fsrs_enabled,
        now_utc=now_utc,
    )
    return _to_exam_study_plan_response(
        exam_goal=goal,
        study_set_title=study_set.title,
        plan=plan,
    )


@router.get(
    "/planner/exams/{exam_id}/due-flashcards",
    response_model=list[FlashcardResponse],
)
def get_exam_due_flashcards(
    exam_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[FlashcardResponse]:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    docs = _load_study_set_documents(
        session,
        study_set_id=goal.study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    doc_ids = [doc.id for doc in docs]
    if not doc_ids:
        return []

    prefs = load_user_preferences(session, current_user.clerk_user_id)
    scheduler_used = get_effective_scheduler(prefs)
    now_utc = datetime.now(timezone.utc)

    cards = session.exec(
        select(Flashcard).where(Flashcard.document_id.in_(doc_ids))
    ).all()
    due_cards = [
        card for card in cards if ensure_utc(card.next_review_date) <= now_utc
    ]
    due_cards.sort(
        key=lambda card: (
            ensure_utc(card.next_review_date),
            card.order_index,
            str(card.id),
        )
    )
    return [
        to_flashcard_response(card, scheduler_used=scheduler_used)
        for card in due_cards[:limit]
    ]


@router.get(
    "/planner/exams/{exam_id}/weak-quiz",
    response_model=list[QuizQuestionResponse],
)
def get_exam_weak_quiz(
    exam_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=20),
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[QuizQuestionResponse]:
    _require_exam_planner_enabled()
    goal = _get_owned_exam_goal(
        session,
        exam_id=exam_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    docs = _load_study_set_documents(
        session,
        study_set_id=goal.study_set_id,
        clerk_user_id=current_user.clerk_user_id,
    )
    if not docs:
        return []

    prefs = load_user_preferences(session, current_user.clerk_user_id)
    fsrs_enabled = get_effective_scheduler(prefs) == "fsrs"
    now_utc = datetime.now(timezone.utc)
    plan, _, question_map = _build_plan_inputs_and_compute(
        session,
        exam_goal=goal,
        documents=docs,
        fsrs_enabled=fsrs_enabled,
        now_utc=now_utc,
    )
    if not question_map:
        return []

    selected: list[QuizQuestion] = []
    seen_ids: set[uuid.UUID] = set()
    for qid in plan.weak_question_ids:
        question = question_map.get(qid)
        if question is None or qid in seen_ids:
            continue
        seen_ids.add(qid)
        selected.append(question)
        if len(selected) >= limit:
            break

    if len(selected) < limit:
        for qid, question in question_map.items():
            if qid in seen_ids:
                continue
            seen_ids.add(qid)
            selected.append(question)
            if len(selected) >= limit:
                break

    return [
        QuizQuestionResponse(
            id=q.id,
            question=q.question,
            options=json.loads(q.options),
            correct_answer_index=q.correct_answer_index,
            explanation=q.explanation,
            order_index=q.order_index,
        )
        for q in selected
    ]


@router.get("/planner/overview", response_model=PlannerOverviewResponse)
def get_planner_overview(
    current_user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> PlannerOverviewResponse:
    _require_exam_planner_enabled()
    active_goals = session.exec(
        select(ExamGoal)
        .where(ExamGoal.clerk_user_id == current_user.clerk_user_id)
        .where(ExamGoal.status == "active")
    ).all()
    if not active_goals:
        return PlannerOverviewResponse(active_exams=[], total_active_exams=0)

    prefs = load_user_preferences(session, current_user.clerk_user_id)
    fsrs_enabled = get_effective_scheduler(prefs) == "fsrs"
    now_utc = datetime.now(timezone.utc)

    set_ids = list({goal.study_set_id for goal in active_goals})
    sets = session.exec(
        select(StudySet)
        .where(StudySet.id.in_(set_ids))
        .where(StudySet.clerk_user_id == current_user.clerk_user_id)
    ).all()
    set_map = {item.id: item for item in sets}

    plans: list[ExamStudyPlanResponse] = []
    for goal in active_goals:
        study_set = set_map.get(goal.study_set_id)
        if study_set is None:
            continue
        docs = _load_study_set_documents(
            session,
            study_set_id=study_set.id,
            clerk_user_id=current_user.clerk_user_id,
        )
        plan, _, _ = _build_plan_inputs_and_compute(
            session,
            exam_goal=goal,
            documents=docs,
            fsrs_enabled=fsrs_enabled,
            now_utc=now_utc,
        )
        plans.append(
            _to_exam_study_plan_response(
                exam_goal=goal,
                study_set_title=study_set.title,
                plan=plan,
            )
        )

    plans.sort(
        key=lambda item: overview_sort_key(
            urgency=item.urgency,
            exam_date=item.exam.exam_date,
            exam_id=item.exam.id,
        )
    )
    return PlannerOverviewResponse(
        active_exams=plans,
        total_active_exams=len(plans),
    )
