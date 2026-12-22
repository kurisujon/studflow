import { API_BASE_URL, buildAPIError } from "@/lib/api";
import type {
  FlashcardRating,
  FlashcardReviewItem,
  FlashcardReviewList,
  FlashcardSchedulePreview,
  FSRSState,
  ScheduledIntervalPreview,
  SchedulerAlgorithm,
  StudyFlashcard,
} from "@/lib/types";

export type CreateFlashcardPayload = {
  front: string;
  back: string;
};

const RATINGS: readonly FlashcardRating[] = ["again", "hard", "good", "easy"];

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function reqString(value: unknown, field: string): string {
  if (typeof value !== "string") {
    throw new Error(`Invalid flashcard field ${field}.`);
  }
  return value;
}

function nullableString(value: unknown, field: string): string | null {
  if (value === null || value === undefined) return null;
  return reqString(value, field);
}

function reqNumber(value: unknown, field: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`Invalid flashcard numeric field ${field}.`);
  }
  return value;
}

function nullableNumber(value: unknown, field: string): number | null {
  if (value === null || value === undefined) return null;
  return reqNumber(value, field);
}

function schedulerAlgorithm(value: unknown, field: string): SchedulerAlgorithm {
  if (value === "sm2" || value === "fsrs") return value;
  throw new Error(`Invalid scheduler algorithm in ${field}.`);
}

function fsrsState(value: unknown, field: string): FSRSState {
  if (
    value === "new" ||
    value === "learning" ||
    value === "review" ||
    value === "relearning"
  ) {
    return value;
  }
  throw new Error(`Invalid FSRS state in ${field}.`);
}

function nullableFSRSState(value: unknown, field: string): FSRSState | null {
  if (value === null || value === undefined) return null;
  return fsrsState(value, field);
}

function flashcardRating(value: unknown, field: string): FlashcardRating {
  if (
    value === "again" ||
    value === "hard" ||
    value === "good" ||
    value === "easy"
  ) {
    return value;
  }
  throw new Error(`Invalid flashcard rating in ${field}.`);
}

function parseScheduledIntervalPreview(
  raw: unknown,
  rating: FlashcardRating,
): ScheduledIntervalPreview {
  if (!isObject(raw)) {
    throw new Error(`Invalid interval preview payload for ${rating}.`);
  }
  const scheduledDays = reqNumber(raw.scheduled_days, `intervals.${rating}.scheduled_days`);
  if (!Number.isInteger(scheduledDays) || scheduledDays < 1) {
    throw new Error(`Invalid scheduled_days for ${rating}.`);
  }
  return {
    scheduled_days: scheduledDays,
    next_review_date: reqString(raw.next_review_date, `intervals.${rating}.next_review_date`),
    state_after: fsrsState(raw.state_after, `intervals.${rating}.state_after`),
  };
}

function parseReviewItem(raw: unknown): FlashcardReviewItem {
  if (!isObject(raw)) {
    throw new Error("Invalid flashcard review item.");
  }
  return {
    id: reqString(raw.id, "review.id"),
    flashcard_id: reqString(raw.flashcard_id, "review.flashcard_id"),
    rating: flashcardRating(raw.rating, "review.rating"),
    scheduler_used: schedulerAlgorithm(raw.scheduler_used, "review.scheduler_used"),
    reviewed_at: reqString(raw.reviewed_at, "review.reviewed_at"),
    elapsed_days: reqNumber(raw.elapsed_days, "review.elapsed_days"),
    scheduled_days: reqNumber(raw.scheduled_days, "review.scheduled_days"),
    review_duration_ms: nullableNumber(raw.review_duration_ms, "review.review_duration_ms"),
    state_before: fsrsState(raw.state_before, "review.state_before"),
    state_after: fsrsState(raw.state_after, "review.state_after"),
    stability_after: nullableNumber(raw.stability_after, "review.stability_after"),
    difficulty_after: nullableNumber(raw.difficulty_after, "review.difficulty_after"),
    shadow_scheduled_days: nullableNumber(
      raw.shadow_scheduled_days,
      "review.shadow_scheduled_days",
    ),
    shadow_stability: nullableNumber(raw.shadow_stability, "review.shadow_stability"),
    shadow_difficulty: nullableNumber(raw.shadow_difficulty, "review.shadow_difficulty"),
    shadow_state: nullableFSRSState(raw.shadow_state, "review.shadow_state"),
  };
}

function parseStudyFlashcard(raw: unknown): StudyFlashcard {
  if (!isObject(raw)) {
    throw new Error("Invalid flashcard payload.");
  }
  const card: StudyFlashcard = {
    id: reqString(raw.id, "flashcard.id"),
    front: reqString(raw.front, "flashcard.front"),
    back: reqString(raw.back, "flashcard.back"),
    order_index: reqNumber(raw.order_index, "flashcard.order_index"),
    next_review_date: reqString(raw.next_review_date, "flashcard.next_review_date"),
    interval: reqNumber(raw.interval, "flashcard.interval"),
    repetition: reqNumber(raw.repetition, "flashcard.repetition"),
    easiness_factor: reqNumber(raw.easiness_factor, "flashcard.easiness_factor"),
  };
  if (raw.scheduler_used !== undefined) {
    card.scheduler_used = schedulerAlgorithm(raw.scheduler_used, "flashcard.scheduler_used");
  }
  if (raw.fsrs_state !== undefined) {
    card.fsrs_state = fsrsState(raw.fsrs_state, "flashcard.fsrs_state");
  }
  if (raw.fsrs_stability !== undefined) {
    card.fsrs_stability = nullableNumber(raw.fsrs_stability, "flashcard.fsrs_stability");
  }
  if (raw.fsrs_difficulty !== undefined) {
    card.fsrs_difficulty = nullableNumber(raw.fsrs_difficulty, "flashcard.fsrs_difficulty");
  }
  if (raw.fsrs_lapses !== undefined) {
    card.fsrs_lapses = reqNumber(raw.fsrs_lapses, "flashcard.fsrs_lapses");
  }
  return card;
}

function buildHeaders(authToken: string | null, includeJson = false): HeadersInit {
  const headers: Record<string, string> = {};
  if (includeJson) {
    headers["Content-Type"] = "application/json";
  }
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  return headers;
}

export async function createFlashcard(
  documentId: string,
  payload: CreateFlashcardPayload,
  authToken: string | null,
): Promise<StudyFlashcard> {
  const response = await fetch(`${API_BASE_URL}/api/documents/${encodeURIComponent(documentId)}/flashcards`, {
    method: "POST",
    headers: buildHeaders(authToken, true),
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw await buildAPIError(response, "Failed to save flashcard");
  }

  return parseStudyFlashcard(await response.json());
}

export async function getFlashcardPreview(
  flashcardId: string,
  authToken: string | null,
  signal?: AbortSignal,
): Promise<FlashcardSchedulePreview> {
  const response = await fetch(
    `${API_BASE_URL}/api/study/flashcards/${encodeURIComponent(flashcardId)}/preview`,
    {
      headers: buildHeaders(authToken),
      signal,
    },
  );

  if (!response.ok) {
    throw await buildAPIError(response, "Failed to load review interval preview");
  }

  const raw: unknown = await response.json();
  if (!isObject(raw) || !isObject(raw.intervals)) {
    throw new Error("Invalid flashcard preview response.");
  }

  const flashcardIdVal = reqString(raw.flashcard_id, "flashcard_id");
  if (!flashcardIdVal.trim()) {
    throw new Error("Invalid flashcard preview flashcard_id.");
  }

  const intervals = {} as Record<FlashcardRating, ScheduledIntervalPreview>;
  for (const rating of RATINGS) {
    intervals[rating] = parseScheduledIntervalPreview(raw.intervals[rating], rating);
  }

  return {
    flashcard_id: flashcardIdVal,
    scheduler_used: schedulerAlgorithm(raw.scheduler_used, "scheduler_used"),
    intervals,
  };
}

export async function getFlashcardReviews(
  flashcardId: string,
  authToken: string | null,
  options?: { limit?: number; beforeReviewedAt?: string; signal?: AbortSignal },
): Promise<FlashcardReviewList> {
  const params = new URLSearchParams();
  if (typeof options?.limit === "number" && Number.isFinite(options.limit)) {
    params.set("limit", String(Math.min(100, Math.max(1, Math.round(options.limit)))));
  }
  if (options?.beforeReviewedAt) {
    params.set("before_reviewed_at", options.beforeReviewedAt);
  }
  const query = params.toString();
  const suffix = query ? `?${query}` : "";

  const response = await fetch(
    `${API_BASE_URL}/api/study/flashcards/${encodeURIComponent(flashcardId)}/reviews${suffix}`,
    {
      headers: buildHeaders(authToken),
      signal: options?.signal,
    },
  );

  if (!response.ok) {
    throw await buildAPIError(response, "Failed to load flashcard reviews");
  }

  const raw: unknown = await response.json();
  if (!isObject(raw) || !Array.isArray(raw.reviews)) {
    throw new Error("Invalid flashcard reviews response.");
  }

  return {
    flashcard_id: reqString(raw.flashcard_id, "flashcard_id"),
    reviews: raw.reviews.map(parseReviewItem),
    next_before_reviewed_at: nullableString(
      raw.next_before_reviewed_at,
      "next_before_reviewed_at",
    ),
  };
}

export async function getDueFlashcards(
  authToken: string | null,
  options?: { applyDailyGoal?: boolean; signal?: AbortSignal },
): Promise<StudyFlashcard[]> {
  const suffix = options?.applyDailyGoal === true ? "?apply_daily_goal=true" : "";
  const response = await fetch(`${API_BASE_URL}/api/study/flashcards/due${suffix}`, {
    headers: buildHeaders(authToken),
    signal: options?.signal,
  });

  if (!response.ok) {
    throw await buildAPIError(response, "Failed to load due flashcards");
  }

  const raw: unknown = await response.json();
  if (!Array.isArray(raw)) {
    throw new Error("Invalid due flashcards response.");
  }

  return raw.map(parseStudyFlashcard);
}
