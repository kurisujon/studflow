"""Deterministic Exam Planner readiness and daily study-plan engine (0 LLM calls)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from typing import Literal
import uuid

from models.tables import Document, ExamGoal, Flashcard, QuizAttempt, QuizQuestion
from services.fsrs import calculate_retrievability, ensure_utc

ExamUrgency = Literal["on_track", "needs_focus", "urgent", "exam_passed"]

URGENCY_ORDER: dict[ExamUrgency, int] = {
    "urgent": 0,
    "needs_focus": 1,
    "on_track": 2,
    "exam_passed": 3,
}

RECENT_QUIZ_ATTEMPTS_WINDOW = 30
MAX_WEAK_QUIZ_RECOMMENDATION = 20


@dataclass(frozen=True)
class DocumentStudyPriority:
    document_id: uuid.UUID
    filename: str
    due_now_cards: int
    pending_cards: int
    weak_question_count: int
    predicted_retention: float | None
    priority_score: float


@dataclass(frozen=True)
class ExamStudyPlan:
    days_remaining: int
    is_overdue: bool
    total_cards: int
    due_now_cards: int
    due_before_exam_cards: int
    new_cards: int
    predicted_card_retention: float | None
    quiz_accuracy: float | None
    weak_question_ids: tuple[uuid.UUID, ...]
    weak_question_count: int
    readiness_score: float
    urgency: ExamUrgency
    recommended_cards_today: int
    recommended_weak_questions_today: int
    documents: tuple[DocumentStudyPriority, ...]


def project_card_retention(
    card: Flashcard,
    *,
    target_dt: datetime,
    days_remaining: int,
    fsrs_enabled: bool,
) -> float:
    """Estimate recall probability [0.0, 1.0] for one flashcard at target_dt."""
    if (
        fsrs_enabled
        and card.fsrs_stability is not None
        and card.fsrs_last_review_at is not None
    ):
        return float(
            calculate_retrievability(
                card.fsrs_stability,
                card.fsrs_last_review_at,
                target_dt,
            )
        )

    if card.repetition == 0:
        return 0.0

    interval_days = max(1, card.interval)
    horizon_days = max(1, days_remaining)
    score = (
        0.55
        + 0.40 * min(1.0, interval_days / horizon_days)
        + 0.05 * min(card.repetition, 3) / 3.0
    )
    return min(0.98, max(0.20, score))


def _parse_incorrect_question_ids(raw_payload: str) -> list[uuid.UUID]:
    try:
        parsed = json.loads(raw_payload)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []

    valid_ids: list[uuid.UUID] = []
    for item in parsed:
        try:
            valid_ids.append(uuid.UUID(str(item)))
        except (TypeError, ValueError, AttributeError):
            continue
    return valid_ids


def _determine_urgency(
    *,
    is_overdue: bool,
    days_remaining: int,
    readiness_score: float,
    target_readiness: float,
    due_now_cards: int,
) -> ExamUrgency:
    if is_overdue:
        return "exam_passed"
    target_score = target_readiness * 100.0
    if days_remaining <= 3 and (readiness_score < target_score or due_now_cards > 0):
        return "urgent"
    if readiness_score >= target_score and due_now_cards == 0:
        return "on_track"
    return "needs_focus"


def compute_exam_study_plan(
    *,
    exam_goal: ExamGoal,
    documents: Sequence[Document],
    flashcards: Sequence[Flashcard],
    quiz_attempts: Sequence[QuizAttempt],
    question_doc_map: Mapping[uuid.UUID, uuid.UUID],
    fsrs_enabled: bool = False,
    now: datetime | None = None,
) -> ExamStudyPlan:
    """Compute deterministic readiness metrics and daily workload for an exam goal."""
    now_utc = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    exam_date_utc = ensure_utc(exam_goal.exam_date)
    days_remaining = max(0, (exam_date_utc.date() - now_utc.date()).days)
    is_overdue = exam_date_utc < now_utc
    target_dt = max(now_utc, exam_date_utc)

    doc_map: dict[uuid.UUID, Document] = {doc.id: doc for doc in documents}
    doc_ids = set(doc_map.keys())

    # Flashcard metrics (overall and per-document)
    scoped_cards = [card for card in flashcards if card.document_id in doc_ids]
    total_cards = len(scoped_cards)
    due_now_cards = 0
    due_before_exam_cards = 0
    new_cards = 0
    pending_card_ids: set[uuid.UUID] = set()
    retention_sum = 0.0

    doc_due_now: dict[uuid.UUID, int] = {did: 0 for did in doc_ids}
    doc_pending_ids: dict[uuid.UUID, set[uuid.UUID]] = {did: set() for did in doc_ids}
    doc_retentions: dict[uuid.UUID, list[float]] = {did: [] for did in doc_ids}

    for card in scoped_cards:
        next_due = ensure_utc(card.next_review_date)
        is_due_now = next_due <= now_utc
        is_due_before_exam = now_utc < next_due <= exam_date_utc
        is_new = card.repetition == 0 and card.fsrs_last_review_at is None

        if is_due_now:
            due_now_cards += 1
            doc_due_now[card.document_id] += 1
        if is_due_before_exam:
            due_before_exam_cards += 1
        if is_new:
            new_cards += 1
        if is_due_now or is_due_before_exam or is_new:
            pending_card_ids.add(card.id)
            doc_pending_ids[card.document_id].add(card.id)

        p_exam = project_card_retention(
            card,
            target_dt=target_dt,
            days_remaining=days_remaining,
            fsrs_enabled=fsrs_enabled,
        )
        retention_sum += p_exam
        doc_retentions[card.document_id].append(p_exam)

    pending_cards = len(pending_card_ids)
    predicted_card_retention: float | None = (
        retention_sum / total_cards if total_cards > 0 else None
    )

    # Quiz accuracy and weak questions across bounded recent attempts
    recent_attempts = sorted(
        (att for att in quiz_attempts if att.document_id in doc_ids),
        key=lambda att: (ensure_utc(att.created_at), str(att.id)),
        reverse=True,
    )[:RECENT_QUIZ_ATTEMPTS_WINDOW]

    attempt_accuracies = [
        att.score / att.total_questions
        for att in recent_attempts
        if att.total_questions > 0
    ]
    quiz_accuracy: float | None = (
        sum(attempt_accuracies) / len(attempt_accuracies)
        if attempt_accuracies
        else None
    )

    weak_counts: dict[uuid.UUID, int] = {}
    weak_latest: dict[uuid.UUID, datetime] = {}
    for attempt in recent_attempts:
        attempt_ts = ensure_utc(attempt.created_at)
        for qid in set(_parse_incorrect_question_ids(attempt.incorrect_question_ids)):
            if qid not in question_doc_map or question_doc_map[qid] not in doc_ids:
                continue
            weak_counts[qid] = weak_counts.get(qid, 0) + 1
            prev_ts = weak_latest.get(qid)
            if prev_ts is None or attempt_ts > prev_ts:
                weak_latest[qid] = attempt_ts

    ranked_weak_ids = tuple(
        sorted(
            weak_counts.keys(),
            key=lambda qid: (
                -weak_counts[qid],
                -weak_latest[qid].timestamp(),
                str(qid),
            ),
        )
    )
    weak_question_count = len(ranked_weak_ids)

    doc_weak_counts: dict[uuid.UUID, int] = {did: 0 for did in doc_ids}
    for qid in ranked_weak_ids:
        q_doc_id = question_doc_map[qid]
        if q_doc_id in doc_weak_counts:
            doc_weak_counts[q_doc_id] += 1

    # Composite readiness & urgency
    if predicted_card_retention is not None and quiz_accuracy is not None:
        readiness_ratio = 0.65 * predicted_card_retention + 0.35 * quiz_accuracy
    elif predicted_card_retention is not None:
        readiness_ratio = predicted_card_retention
    elif quiz_accuracy is not None:
        readiness_ratio = quiz_accuracy
    else:
        readiness_ratio = 0.0

    readiness_score = round(min(1.0, max(0.0, readiness_ratio)) * 100.0, 1)
    urgency = _determine_urgency(
        is_overdue=is_overdue,
        days_remaining=days_remaining,
        readiness_score=readiness_score,
        target_readiness=exam_goal.target_readiness,
        due_now_cards=due_now_cards,
    )

    # Daily study pacing
    effective_days = max(1, days_remaining)
    if total_cards == 0:
        recommended_cards_today = 0
    else:
        spread_remaining = math.ceil(max(0, pending_cards - due_now_cards) / effective_days)
        recommended_cards_today = min(total_cards, due_now_cards + spread_remaining)

    if weak_question_count == 0:
        recommended_weak_questions_today = 0
    else:
        recommended_weak_questions_today = min(
            weak_question_count,
            MAX_WEAK_QUIZ_RECOMMENDATION,
            max(
                math.ceil(weak_question_count / effective_days),
                min(weak_question_count, 5),
            ),
        )

    # Per-document priority ranking
    priorities: list[DocumentStudyPriority] = []
    for doc_id, doc in doc_map.items():
        d_due_now = doc_due_now[doc_id]
        d_pending = len(doc_pending_ids[doc_id])
        d_weak = doc_weak_counts[doc_id]
        d_ret_list = doc_retentions[doc_id]
        d_retention: float | None = (
            sum(d_ret_list) / len(d_ret_list) if d_ret_list else None
        )
        retention_gap = 0.0 if d_retention is None else max(0.0, 1.0 - d_retention)
        priority_score = round(
            d_due_now * 3.0
            + d_weak * 2.5
            + max(0, d_pending - d_due_now) * 1.0
            + retention_gap * 10.0,
            3,
        )
        priorities.append(
            DocumentStudyPriority(
                document_id=doc_id,
                filename=doc.filename,
                due_now_cards=d_due_now,
                pending_cards=d_pending,
                weak_question_count=d_weak,
                predicted_retention=(
                    round(d_retention, 4) if d_retention is not None else None
                ),
                priority_score=priority_score,
            )
        )

    priorities.sort(key=lambda item: (-item.priority_score, str(item.document_id)))

    return ExamStudyPlan(
        days_remaining=days_remaining,
        is_overdue=is_overdue,
        total_cards=total_cards,
        due_now_cards=due_now_cards,
        due_before_exam_cards=due_before_exam_cards,
        new_cards=new_cards,
        predicted_card_retention=(
            round(predicted_card_retention, 4)
            if predicted_card_retention is not None
            else None
        ),
        quiz_accuracy=(round(quiz_accuracy, 4) if quiz_accuracy is not None else None),
        weak_question_ids=ranked_weak_ids,
        weak_question_count=weak_question_count,
        readiness_score=readiness_score,
        urgency=urgency,
        recommended_cards_today=recommended_cards_today,
        recommended_weak_questions_today=recommended_weak_questions_today,
        documents=tuple(priorities),
    )


def overview_sort_key(
    *,
    urgency: ExamUrgency,
    exam_date: datetime,
    exam_id: uuid.UUID,
) -> tuple[int, datetime, str]:
    """Deterministic ordering key for /api/planner/overview active exams."""
    return (URGENCY_ORDER[urgency], ensure_utc(exam_date), str(exam_id))
