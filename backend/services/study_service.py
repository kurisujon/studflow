from datetime import datetime, timedelta, timezone
from typing import Literal, cast
import uuid
from sqlmodel import Session, func, select
from core.config import settings
from core.database import commit_and_reassert_rls
from models.tables import Document, Flashcard, FlashcardReview, UserPreferences
from services.fsrs import (
    DEFAULT_DESIRED_RETENTION,
    FSRSCardState,
    FSRSPreviewItem,
    FSRSRating,
    FSRSState,
    VALID_FSRS_RATINGS,
    ensure_utc,
    preview_fsrs_ratings,
    review_fsrs_card,
)

MAX_REVIEW_DURATION_MS = 3_600_000


def get_effective_scheduler(prefs: UserPreferences | None) -> Literal["sm2", "fsrs"]:
    """Return the active scheduler algorithm for this user under feature-flag gating."""
    if settings.fsrs_enabled and prefs is not None and prefs.scheduler_algorithm == "fsrs":
        return "fsrs"
    return "sm2"


def load_user_preferences(session: Session, clerk_user_id: str) -> UserPreferences | None:
    """Read the user's preferences row without creating one."""
    return session.exec(
        select(UserPreferences).where(UserPreferences.clerk_user_id == clerk_user_id)
    ).first()


def _sm2_state_before(flashcard: Flashcard) -> FSRSState:
    if flashcard.repetition == 0 and flashcard.interval == 0:
        return "new"
    if flashcard.repetition == 0:
        return "relearning"
    if flashcard.repetition == 1:
        return "learning"
    return "review"


def _sm2_state_after(new_repetition: int, rating: str) -> FSRSState:
    if rating == "again":
        return "relearning"
    if new_repetition <= 1:
        return "learning"
    return "review"


def _card_to_fsrs_state(flashcard: Flashcard) -> FSRSCardState:
    state = (
        cast(FSRSState, flashcard.fsrs_state)
        if flashcard.fsrs_state in {"new", "learning", "review", "relearning"}
        else "new"
    )
    return FSRSCardState(
        state=state,
        stability=flashcard.fsrs_stability,
        difficulty=flashcard.fsrs_difficulty,
        lapses=flashcard.fsrs_lapses,
        last_review_at=flashcard.fsrs_last_review_at,
        next_review_date=flashcard.fsrs_next_review_date,
    )


def _apply_fsrs_columns(flashcard: Flashcard, fsrs_state: FSRSCardState) -> None:
    flashcard.fsrs_state = fsrs_state.state
    flashcard.fsrs_stability = fsrs_state.stability
    flashcard.fsrs_difficulty = fsrs_state.difficulty
    flashcard.fsrs_lapses = fsrs_state.lapses
    flashcard.fsrs_last_review_at = fsrs_state.last_review_at
    flashcard.fsrs_next_review_date = fsrs_state.next_review_date


def calculate_sm2(rating: str, interval: int, repetitions: int, easiness: float) -> tuple[int, int, float]:
    # Map text rating to SM-2 quality score
    # again = 0, hard = 3, good = 4, easy = 5
    quality_map = {
        "again": 0,
        "hard": 3,
        "good": 4,
        "easy": 5
    }
    quality = quality_map.get(rating, 0)
    
    if quality >= 3:
        if repetitions == 0:
            interval = 1
        elif repetitions == 1:
            interval = 6
        else:
            interval = int(round(interval * easiness))
        repetitions += 1
    else:
        repetitions = 0
        interval = 1

    easiness = easiness + (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
    if easiness < 1.3:
        easiness = 1.3

    return interval, repetitions, easiness


def review_flashcard(
    session: Session,
    flashcard_id: uuid.UUID,
    rating: str,
    clerk_user_id: str,
    review_duration_ms: int | None = None,
    reviewed_at: datetime | None = None,
) -> Flashcard | None:
    """Update SRS state (and FSRS shadow/active state when enabled) for one review."""
    if rating not in VALID_FSRS_RATINGS:
        raise ValueError(f"Unsupported review rating: {rating!r}")
    if review_duration_ms is not None and not (0 <= review_duration_ms <= MAX_REVIEW_DURATION_MS):
        raise ValueError("review_duration_ms must be between 0 and 3600000.")

    flashcard = session.get(Flashcard, flashcard_id)
    if not flashcard:
        return None

    now = ensure_utc(reviewed_at) if reviewed_at is not None else datetime.now(timezone.utc)
    sm2_state_before = _sm2_state_before(flashcard)

    # Always keep SM-2 columns updated so switching back from FSRS to SM-2 is seamless.
    sm2_interval, sm2_repetitions, sm2_easiness = calculate_sm2(
        rating=rating,
        interval=flashcard.interval,
        repetitions=flashcard.repetition,
        easiness=flashcard.easiness_factor,
    )
    flashcard.interval = sm2_interval
    flashcard.repetition = sm2_repetitions
    flashcard.easiness_factor = sm2_easiness

    prefs = load_user_preferences(session, clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)

    if effective_scheduler == "sm2" and not settings.fsrs_shadow_enabled:
        flashcard.next_review_date = now + timedelta(days=sm2_interval)
        session.add(flashcard)
        commit_and_reassert_rls(session, clerk_user_id)
        session.refresh(flashcard)
        return flashcard

    desired_retention = (
        prefs.desired_retention if prefs is not None else DEFAULT_DESIRED_RETENTION
    )
    fsrs_result = review_fsrs_card(
        _card_to_fsrs_state(flashcard),
        cast(FSRSRating, rating),
        reviewed_at=now,
        desired_retention=desired_retention,
    )
    _apply_fsrs_columns(flashcard, fsrs_result.card)

    if effective_scheduler == "fsrs":
        flashcard.next_review_date = fsrs_result.next_review_date
        review_row = FlashcardReview(
            flashcard_id=flashcard.id,
            document_id=flashcard.document_id,
            rating=rating,
            scheduler_used="fsrs",
            reviewed_at=now,
            elapsed_days=fsrs_result.elapsed_days,
            scheduled_days=fsrs_result.scheduled_days,
            review_duration_ms=review_duration_ms,
            state_before=fsrs_result.state_before,
            state_after=fsrs_result.state_after,
            stability_after=fsrs_result.stability,
            difficulty_after=fsrs_result.difficulty,
            shadow_scheduled_days=None,
            shadow_stability=None,
            shadow_difficulty=None,
            shadow_state=None,
        )
    else:
        flashcard.next_review_date = now + timedelta(days=sm2_interval)
        review_row = FlashcardReview(
            flashcard_id=flashcard.id,
            document_id=flashcard.document_id,
            rating=rating,
            scheduler_used="sm2",
            reviewed_at=now,
            elapsed_days=fsrs_result.elapsed_days,
            scheduled_days=sm2_interval,
            review_duration_ms=review_duration_ms,
            state_before=sm2_state_before,
            state_after=_sm2_state_after(sm2_repetitions, rating),
            stability_after=None,
            difficulty_after=None,
            shadow_scheduled_days=fsrs_result.scheduled_days,
            shadow_stability=fsrs_result.stability,
            shadow_difficulty=fsrs_result.difficulty,
            shadow_state=fsrs_result.state_after,
        )

    session.add(flashcard)
    session.add(review_row)
    commit_and_reassert_rls(session, clerk_user_id)
    session.refresh(flashcard)

    return flashcard


def preview_flashcard_schedule(
    session: Session,
    flashcard: Flashcard,
    clerk_user_id: str,
    now: datetime | None = None,
) -> tuple[Literal["sm2", "fsrs"], dict[FSRSRating, FSRSPreviewItem]]:
    """Compute read-only next-review previews for all 4 ratings under active scheduler."""
    prefs = load_user_preferences(session, clerk_user_id)
    effective_scheduler = get_effective_scheduler(prefs)
    review_time = ensure_utc(now) if now is not None else datetime.now(timezone.utc)

    if effective_scheduler == "fsrs":
        desired_retention = (
            prefs.desired_retention if prefs is not None else DEFAULT_DESIRED_RETENTION
        )
        return effective_scheduler, preview_fsrs_ratings(
            _card_to_fsrs_state(flashcard),
            now=review_time,
            desired_retention=desired_retention,
        )

    previews: dict[FSRSRating, FSRSPreviewItem] = {}
    for candidate_rating in VALID_FSRS_RATINGS:
        interval, new_rep, _ = calculate_sm2(
            rating=candidate_rating,
            interval=flashcard.interval,
            repetitions=flashcard.repetition,
            easiness=flashcard.easiness_factor,
        )
        previews[candidate_rating] = FSRSPreviewItem(
            rating=candidate_rating,
            scheduled_days=interval,
            next_review_date=review_time + timedelta(days=interval),
            state_after=_sm2_state_after(new_rep, candidate_rating),
        )
    return effective_scheduler, previews


def get_flashcard_reviews(
    session: Session,
    flashcard_id: uuid.UUID,
    *,
    limit: int = 50,
    before_reviewed_at: datetime | None = None,
) -> tuple[list[FlashcardReview], datetime | None]:
    """Fetch paginated review logs for one flashcard ordered newest-first."""
    stmt = select(FlashcardReview).where(FlashcardReview.flashcard_id == flashcard_id)
    if before_reviewed_at is not None:
        cutoff = ensure_utc(before_reviewed_at)
        stmt = stmt.where(FlashcardReview.reviewed_at < cutoff)

    stmt = stmt.order_by(
        FlashcardReview.reviewed_at.desc(),
        FlashcardReview.id.desc(),
    ).limit(limit + 1)

    rows = list(session.exec(stmt).all())
    if len(rows) > limit:
        page = rows[:limit]
        next_cursor = ensure_utc(page[-1].reviewed_at)
        return page, next_cursor
    return rows, None


def count_reviewed_today_utc(
    session: Session,
    clerk_user_id: str,
    now: datetime | None = None,
) -> int:
    """Count reviews logged today (00:00 UTC onwards) when shadow/FSRS logging is enabled."""
    if not settings.fsrs_shadow_enabled:
        return 0

    current_time = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    start_of_day = current_time.replace(hour=0, minute=0, second=0, microsecond=0)
    count = session.exec(
        select(func.count(FlashcardReview.id))
        .join(Document, FlashcardReview.document_id == Document.id)
        .where(Document.clerk_user_id == clerk_user_id)
        .where(FlashcardReview.reviewed_at >= start_of_day)
    ).first()
    return int(count or 0)
