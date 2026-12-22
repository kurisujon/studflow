"""Pure-Python FSRS-6 spaced-repetition scheduler.

Reference implementation pinned from:
    Repository: https://github.com/open-spaced-repetition/py-fsrs
    Release tag: v6.3.4
    Commit SHA: cb8b14e5157d14e7f8e448be2e5cbb933197ff6c

Configured for StudFlow's day-level v1 contract:
    - learning_steps = ()
    - relearning_steps = ()
    - enable_fuzzing = False
    - scheduled_days = max(1, round(raw_interval_days))
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
from typing import Literal, cast

PY_FSRS_REFERENCE_REPO = "open-spaced-repetition/py-fsrs"
PY_FSRS_REFERENCE_TAG = "v6.3.4"
PY_FSRS_REFERENCE_COMMIT_SHA = "cb8b14e5157d14e7f8e448be2e5cbb933197ff6c"

FSRSState = Literal["new", "learning", "review", "relearning"]
FSRSRating = Literal["again", "hard", "good", "easy"]

VALID_FSRS_STATES: tuple[FSRSState, ...] = ("new", "learning", "review", "relearning")
VALID_FSRS_RATINGS: tuple[FSRSRating, ...] = ("again", "hard", "good", "easy")
RATING_VALUES: dict[FSRSRating, int] = {
    "again": 1,
    "hard": 2,
    "good": 3,
    "easy": 4,
}

# Constants and 21 default weights w[0..20] copied from
# open-spaced-repetition/py-fsrs v6.3.4 (cb8b14e5157d14e7f8e448be2e5cbb933197ff6c)
# fsrs/scheduler.py:31-108
FSRS_DEFAULT_DECAY = 0.1542
DEFAULT_FSRS6_PARAMETERS: tuple[float, ...] = (
    0.212,
    1.2931,
    2.3065,
    8.2956,
    6.4133,
    0.8334,
    3.0194,
    0.001,
    1.8722,
    0.1666,
    0.796,
    1.4835,
    0.0614,
    0.2629,
    1.6483,
    0.6014,
    1.8729,
    0.5425,
    0.0912,
    0.0658,
    FSRS_DEFAULT_DECAY,
)

STABILITY_MIN = 0.001
LOWER_BOUNDS_PARAMETERS: tuple[float, ...] = (
    STABILITY_MIN,
    STABILITY_MIN,
    STABILITY_MIN,
    STABILITY_MIN,
    1.0,
    0.001,
    0.001,
    0.001,
    0.0,
    0.0,
    0.001,
    0.001,
    0.001,
    0.001,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.1,
)

INITIAL_STABILITY_MAX = 100.0
UPPER_BOUNDS_PARAMETERS: tuple[float, ...] = (
    INITIAL_STABILITY_MAX,
    INITIAL_STABILITY_MAX,
    INITIAL_STABILITY_MAX,
    INITIAL_STABILITY_MAX,
    10.0,
    4.0,
    4.0,
    0.75,
    4.5,
    0.8,
    3.5,
    5.0,
    0.25,
    0.9,
    4.0,
    1.0,
    6.0,
    2.0,
    2.0,
    0.8,
    0.8,
)

MIN_DIFFICULTY = 1.0
MAX_DIFFICULTY = 10.0
DEFAULT_DESIRED_RETENTION = 0.90
MIN_DESIRED_RETENTION = 0.70
MAX_DESIRED_RETENTION = 0.97
DEFAULT_MAXIMUM_INTERVAL = 36500


@dataclass(frozen=True, slots=True)
class FSRSCardState:
    """Immutable snapshot of a card's FSRS memory and scheduling state."""

    state: FSRSState = "new"
    stability: float | None = None
    difficulty: float | None = None
    lapses: int = 0
    last_review_at: datetime | None = None
    next_review_date: datetime | None = None


@dataclass(frozen=True, slots=True)
class FSRSReviewResult:
    """Deterministic output of applying one FSRS-6 review step."""

    card: FSRSCardState
    state_before: FSRSState
    state_after: FSRSState
    rating: FSRSRating
    reviewed_at: datetime
    elapsed_days: float
    scheduled_days: int
    stability: float
    difficulty: float
    lapses: int
    next_review_date: datetime


@dataclass(frozen=True, slots=True)
class FSRSPreviewItem:
    """Read-only scheduled outcome preview for a single review rating."""

    rating: FSRSRating
    scheduled_days: int
    next_review_date: datetime
    state_after: FSRSState


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC (interpreting naive as UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_rating(rating: str) -> FSRSRating:
    if rating not in RATING_VALUES:
        raise ValueError(f"Unsupported FSRS rating: {rating!r}")
    return cast(FSRSRating, rating)


def _validate_state(state: str) -> FSRSState:
    if state not in VALID_FSRS_STATES:
        raise ValueError(f"Unsupported FSRS state: {state!r}")
    return cast(FSRSState, state)


def _validate_desired_retention(desired_retention: float) -> float:
    if not math.isfinite(desired_retention) or not (
        MIN_DESIRED_RETENTION <= desired_retention <= MAX_DESIRED_RETENTION
    ):
        raise ValueError(
            f"desired_retention must be between {MIN_DESIRED_RETENTION} and {MAX_DESIRED_RETENTION}."
        )
    return float(desired_retention)


def _validate_parameters(parameters: Sequence[float]) -> tuple[float, ...]:
    if len(parameters) != len(LOWER_BOUNDS_PARAMETERS):
        raise ValueError(
            f"Expected {len(LOWER_BOUNDS_PARAMETERS)} parameters, got {len(parameters)}."
        )
    for index, (param, lower, upper) in enumerate(
        zip(parameters, LOWER_BOUNDS_PARAMETERS, UPPER_BOUNDS_PARAMETERS)
    ):
        if not math.isfinite(param) or not lower <= param <= upper:
            raise ValueError(
                f"parameters[{index}] = {param} is out of bounds: ({lower}, {upper})"
            )
    return tuple(float(p) for p in parameters)


def _clamp_stability(stability: float) -> float:
    return max(float(stability), STABILITY_MIN)


def _clamp_difficulty(difficulty: float) -> float:
    return min(max(float(difficulty), MIN_DIFFICULTY), MAX_DIFFICULTY)


def _decay_and_factor(parameters: Sequence[float]) -> tuple[float, float]:
    decay = -float(parameters[20])
    factor = 0.9 ** (1.0 / decay) - 1.0
    return decay, factor


def calculate_retrievability(
    stability: float | None,
    last_review_at: datetime | None,
    current_datetime: datetime | None = None,
    *,
    parameters: Sequence[float] = DEFAULT_FSRS6_PARAMETERS,
) -> float:
    """Compute FSRS-6 predicted recall probability R(t, S) using power-law decay w[20]."""
    if last_review_at is None or stability is None:
        return 0.0

    params = (
        DEFAULT_FSRS6_PARAMETERS
        if parameters is DEFAULT_FSRS6_PARAMETERS
        else _validate_parameters(parameters)
    )
    now = ensure_utc(current_datetime) if current_datetime is not None else datetime.now(timezone.utc)
    last_utc = ensure_utc(last_review_at)
    elapsed_days = max(0, (now - last_utc).days)
    decay, factor = _decay_and_factor(params)
    return float((1.0 + factor * elapsed_days / stability) ** decay)


def _initial_stability(params: Sequence[float], rating: FSRSRating) -> float:
    return _clamp_stability(params[RATING_VALUES[rating] - 1])


def _initial_difficulty(
    params: Sequence[float], rating: FSRSRating, *, clamp: bool
) -> float:
    difficulty = params[4] - (math.e ** (params[5] * (RATING_VALUES[rating] - 1))) + 1.0
    if clamp:
        difficulty = _clamp_difficulty(difficulty)
    return float(difficulty)


def _next_difficulty(
    params: Sequence[float], difficulty: float, rating: FSRSRating
) -> float:
    arg_1 = _initial_difficulty(params, "easy", clamp=False)
    delta_difficulty = -(params[6] * (RATING_VALUES[rating] - 3))
    linear_damping = (10.0 - difficulty) * delta_difficulty / 9.0
    arg_2 = difficulty + linear_damping
    next_difficulty = params[7] * arg_1 + (1.0 - params[7]) * arg_2
    return _clamp_difficulty(next_difficulty)


def _short_term_stability(
    params: Sequence[float], stability: float, rating: FSRSRating
) -> float:
    increase = (math.e ** (params[17] * (RATING_VALUES[rating] - 3 + params[18]))) * (
        stability ** -params[19]
    )
    if rating in ("hard", "good", "easy"):
        increase = max(increase, 1.0)
    return _clamp_stability(stability * increase)


def _next_forget_stability(
    params: Sequence[float],
    difficulty: float,
    stability: float,
    retrievability: float,
) -> float:
    long_term = (
        params[11]
        * (difficulty ** -params[12])
        * (((stability + 1.0) ** params[13]) - 1.0)
        * (math.e ** ((1.0 - retrievability) * params[14]))
    )
    short_term = stability / (math.e ** (params[17] * params[18]))
    return min(long_term, short_term)


def _next_recall_stability(
    params: Sequence[float],
    difficulty: float,
    stability: float,
    retrievability: float,
    rating: FSRSRating,
) -> float:
    hard_penalty = params[15] if rating == "hard" else 1.0
    easy_bonus = params[16] if rating == "easy" else 1.0
    return stability * (
        1.0
        + (math.e ** params[8])
        * (11.0 - difficulty)
        * (stability ** -params[9])
        * ((math.e ** ((1.0 - retrievability) * params[10])) - 1.0)
        * hard_penalty
        * easy_bonus
    )


def _next_stability(
    params: Sequence[float],
    difficulty: float,
    stability: float,
    retrievability: float,
    rating: FSRSRating,
) -> float:
    if rating == "again":
        updated = _next_forget_stability(params, difficulty, stability, retrievability)
    else:
        updated = _next_recall_stability(
            params, difficulty, stability, retrievability, rating
        )
    return _clamp_stability(updated)


def _next_interval(
    params: Sequence[float],
    stability: float,
    desired_retention: float,
    maximum_interval: int,
) -> int:
    decay, factor = _decay_and_factor(params)
    raw_interval = (stability / factor) * ((desired_retention ** (1.0 / decay)) - 1.0)
    interval_days = round(raw_interval)
    interval_days = max(interval_days, 1)
    return min(interval_days, maximum_interval)


def review_fsrs_card(
    card: FSRSCardState,
    rating: FSRSRating,
    *,
    reviewed_at: datetime | None = None,
    desired_retention: float = DEFAULT_DESIRED_RETENTION,
    maximum_interval: int = DEFAULT_MAXIMUM_INTERVAL,
    parameters: Sequence[float] = DEFAULT_FSRS6_PARAMETERS,
) -> FSRSReviewResult:
    """Apply one FSRS-6 review step without mutating the input state."""
    validated_rating = _validate_rating(rating)
    state_before = _validate_state(card.state)
    retention = _validate_desired_retention(desired_retention)
    if maximum_interval < 1:
        raise ValueError("maximum_interval must be at least 1.")
    params = (
        DEFAULT_FSRS6_PARAMETERS
        if parameters is DEFAULT_FSRS6_PARAMETERS
        else _validate_parameters(parameters)
    )

    now = ensure_utc(reviewed_at) if reviewed_at is not None else datetime.now(timezone.utc)

    if card.last_review_at is not None:
        last_review_utc = ensure_utc(card.last_review_at)
        elapsed_days = max(0.0, (now - last_review_utc).total_seconds() / 86400.0)
        days_since_last_review: int | None = (now - last_review_utc).days
    else:
        last_review_utc = None
        elapsed_days = 0.0
        days_since_last_review = None

    if card.stability is None or card.difficulty is None:
        new_stability = _initial_stability(params, validated_rating)
        new_difficulty = _initial_difficulty(params, validated_rating, clamp=True)
    elif days_since_last_review is not None and days_since_last_review < 1:
        new_stability = _short_term_stability(params, card.stability, validated_rating)
        new_difficulty = _next_difficulty(params, card.difficulty, validated_rating)
    else:
        retrievability = calculate_retrievability(
            card.stability,
            last_review_utc,
            now,
            parameters=params,
        )
        new_stability = _next_stability(
            params,
            card.difficulty,
            card.stability,
            retrievability,
            validated_rating,
        )
        new_difficulty = _next_difficulty(params, card.difficulty, validated_rating)

    # Under StudFlow's day-level v1 contract (learning_steps=(), relearning_steps=()),
    # every review resolves into the Review queue with an integer interval >= 1 day.
    state_after: FSRSState = "review"
    scheduled_days = _next_interval(params, new_stability, retention, maximum_interval)
    next_review_date = now + timedelta(days=scheduled_days)
    new_lapses = card.lapses + 1 if (state_before == "review" and validated_rating == "again") else card.lapses

    updated_card = FSRSCardState(
        state=state_after,
        stability=new_stability,
        difficulty=new_difficulty,
        lapses=new_lapses,
        last_review_at=now,
        next_review_date=next_review_date,
    )
    return FSRSReviewResult(
        card=updated_card,
        state_before=state_before,
        state_after=state_after,
        rating=validated_rating,
        reviewed_at=now,
        elapsed_days=elapsed_days,
        scheduled_days=scheduled_days,
        stability=new_stability,
        difficulty=new_difficulty,
        lapses=new_lapses,
        next_review_date=next_review_date,
    )


def preview_fsrs_ratings(
    card: FSRSCardState,
    *,
    now: datetime | None = None,
    desired_retention: float = DEFAULT_DESIRED_RETENTION,
    maximum_interval: int = DEFAULT_MAXIMUM_INTERVAL,
    parameters: Sequence[float] = DEFAULT_FSRS6_PARAMETERS,
) -> dict[FSRSRating, FSRSPreviewItem]:
    """Return read-only FSRS-6 scheduled intervals across all four review ratings."""
    review_time = ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    previews: dict[FSRSRating, FSRSPreviewItem] = {}
    for rating in VALID_FSRS_RATINGS:
        result = review_fsrs_card(
            card,
            rating,
            reviewed_at=review_time,
            desired_retention=desired_retention,
            maximum_interval=maximum_interval,
            parameters=parameters,
        )
        previews[rating] = FSRSPreviewItem(
            rating=rating,
            scheduled_days=result.scheduled_days,
            next_review_date=result.next_review_date,
            state_after=result.state_after,
        )
    return previews
