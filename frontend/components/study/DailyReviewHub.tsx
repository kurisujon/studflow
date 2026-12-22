"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { motion, AnimatePresence, useReducedMotion } from "framer-motion";

import { invalidateAppCache } from "@/app/actions/cache";
import { reviewFlashcardAction } from "@/app/actions/study";
import { Button } from "@/components/ui/button";
import { getDueFlashcards, getFlashcardPreview } from "@/lib/api/flashcards";
import type {
  FlashcardRating,
  FlashcardSchedulePreview,
  SchedulerAlgorithm,
  StudyFlashcard,
} from "@/lib/types";
import { useRouter } from "next/navigation";

const CARD_FLIP_DURATION_MS = 500;
const MAX_REVIEW_DURATION_MS = 3_600_000;

type QueueMode = "all" | "daily_goal";

const RATING_OPTIONS: ReadonlyArray<{
  rating: FlashcardRating;
  label: string;
  shortcut: string;
  buttonClass: string;
}> = [
  {
    rating: "again",
    label: "Again (1)",
    shortcut: "1",
    buttonClass:
      "border-red-500/50 bg-red-500/5 text-red-700 hover:bg-red-500/10 dark:text-red-300",
  },
  {
    rating: "hard",
    label: "Hard (2)",
    shortcut: "2",
    buttonClass:
      "border-amber-500/50 bg-amber-500/5 text-amber-800 hover:bg-amber-500/10 dark:text-amber-300",
  },
  {
    rating: "good",
    label: "Good (3)",
    shortcut: "3",
    buttonClass:
      "border-emerald-500/50 bg-emerald-500/5 text-emerald-800 hover:bg-emerald-500/10 dark:text-emerald-300",
  },
  {
    rating: "easy",
    label: "Easy (4)",
    shortcut: "4",
    buttonClass:
      "border-blue-500/50 bg-blue-500/5 text-blue-700 hover:bg-blue-500/10 dark:text-blue-300",
  },
];

function formatIntervalLabel(days: number): string {
  if (days < 14) return `${days}d`;
  if (days < 30) {
    const weeks = Math.round((days / 7) * 10) / 10;
    return `${Number.isInteger(weeks) ? weeks : weeks.toFixed(1)}w`;
  }
  if (days < 365) {
    const months = Math.round((days / 30) * 10) / 10;
    return `${Number.isInteger(months) ? months : months.toFixed(1)}mo`;
  }
  const years = Math.round((days / 365) * 10) / 10;
  return `${Number.isInteger(years) ? years : years.toFixed(1)}y`;
}

export function DailyReviewHub({
  initialFlashcards,
  dailyReviewGoal = null,
}: {
  initialFlashcards: StudyFlashcard[];
  dailyReviewGoal?: number | null;
}) {
  const { getToken } = useAuth();
  const [flashcards, setFlashcards] = useState<StudyFlashcard[]>(initialFlashcards);
  const [queueTotal, setQueueTotal] = useState(initialFlashcards.length);
  const [reviewedCount, setReviewedCount] = useState(0);
  const [queueMode, setQueueMode] = useState<QueueMode>("all");
  const [loadingQueue, setLoadingQueue] = useState(false);
  const [preview, setPreview] = useState<FlashcardSchedulePreview | null>(null);
  const [isFlipped, setIsFlipped] = useState(false);
  const [isChangingCard, setIsChangingCard] = useState(false);
  const [isReviewing, setIsReviewing] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const router = useRouter();
  const reduceMotion = useReducedMotion();
  const flipDurationMs = reduceMotion ? 0 : CARD_FLIP_DURATION_MS;
  const hasRatedRef = useRef(false);
  const cardShownAtRef = useRef(0);
  const queueAbortRef = useRef<AbortController | null>(null);

  const activeCardId = flashcards[0]?.id ?? null;

  useEffect(() => {
    cardShownAtRef.current = Date.now();
  }, [activeCardId]);

  useEffect(() => {
    if (!activeCardId) return;

    const controller = new AbortController();
    let cancelled = false;

    void (async () => {
      try {
        const token = await getToken();
        if (!token || cancelled) return;
        const nextPreview = await getFlashcardPreview(
          activeCardId,
          token,
          controller.signal,
        );
        if (!cancelled) {
          setPreview(nextPreview);
        }
      } catch {
        // Preview is informational only; fail soft without blocking review.
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [activeCardId, getToken]);

  useEffect(() => {
    return () => {
      queueAbortRef.current?.abort();
    };
  }, []);

  const flushInvalidation = useCallback(() => {
    if (!hasRatedRef.current) return;
    hasRatedRef.current = false;
    void invalidateAppCache().catch(() => undefined);
  }, []);

  useEffect(() => {
    if (flashcards.length === 0) {
      flushInvalidation();
    }
  }, [flashcards.length, flushInvalidation]);

  useEffect(() => {
    return () => {
      flushInvalidation();
    };
  }, [flushInvalidation]);

  const handleQueueModeChange = useCallback(
    async (nextMode: QueueMode) => {
      if (nextMode === queueMode || isReviewing || isChangingCard) return;
      queueAbortRef.current?.abort();
      const controller = new AbortController();
      queueAbortRef.current = controller;

      setLoadingQueue(true);
      setReviewError(null);
      try {
        const token = await getToken();
        if (!token) throw new Error("Your session is unavailable.");
        const nextCards = await getDueFlashcards(token, {
          applyDailyGoal: nextMode === "daily_goal",
          signal: controller.signal,
        });
        setQueueMode(nextMode);
        setFlashcards(nextCards);
        setQueueTotal(nextCards.length);
        setIsFlipped(false);
      } catch (error) {
        if (!(error instanceof Error && error.name === "AbortError")) {
          setReviewError("Could not switch the review queue right now.");
        }
      } finally {
        if (queueAbortRef.current === controller) {
          queueAbortRef.current = null;
        }
        setLoadingQueue(false);
      }
    },
    [getToken, isChangingCard, isReviewing, queueMode],
  );

  const handleReview = useCallback(
    async (rating: FlashcardRating) => {
      if (isReviewing || isChangingCard || loadingQueue || !flashcards[0]) return;

      const rawDuration = Date.now() - cardShownAtRef.current;
      const reviewDurationMs = Math.min(
        MAX_REVIEW_DURATION_MS,
        Math.max(0, rawDuration),
      );

      setIsReviewing(true);
      setReviewError(null);
      try {
        await reviewFlashcardAction(flashcards[0].id, rating, reviewDurationMs);
        hasRatedRef.current = true;
        setReviewedCount((count) => count + 1);

        setIsChangingCard(true);
        setIsFlipped(false);

        setTimeout(() => {
          setFlashcards((prev) => prev.slice(1));
          setIsChangingCard(false);
          setIsReviewing(false);
        }, flipDurationMs);
      } catch (error) {
        console.error(error);
        setIsReviewing(false);
        setReviewError("The review could not be saved. Your current card is still here, so you can try again.");
      }
    },
    [isReviewing, isChangingCard, loadingQueue, flashcards, flipDurationMs]
  );

  useEffect(() => {
    function handleFlashcardShortcuts(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        (target &&
          (target.tagName === "INPUT" ||
            target.tagName === "TEXTAREA" ||
            target.tagName === "SELECT" ||
            target.tagName === "BUTTON" ||
            target.tagName === "A" ||
            target.isContentEditable))
      ) {
        return;
      }

      if (event.key === " ") {
        event.preventDefault();
        if (!isChangingCard && !isReviewing && !loadingQueue && flashcards.length > 0) {
          setIsFlipped((current) => !current);
        }
        return;
      }

      if (isFlipped && !isChangingCard && !isReviewing && !loadingQueue) {
        if (event.key === "1") void handleReview("again");
        if (event.key === "2") void handleReview("hard");
        if (event.key === "3") void handleReview("good");
        if (event.key === "4") void handleReview("easy");
      }
    }

    window.addEventListener("keydown", handleFlashcardShortcuts);
    return () => {
      window.removeEventListener("keydown", handleFlashcardShortcuts);
    };
  }, [flashcards.length, isFlipped, isChangingCard, isReviewing, loadingQueue, handleReview]);

  if (flashcards.length === 0) {
    return (
      <div
        className="study-stage-shell"
        style={{
          width: "100%",
          maxWidth: "800px",
          margin: "0 auto",
          textAlign: "center",
          padding: "4rem 2rem",
          background:
            "linear-gradient(180deg, color-mix(in srgb, var(--background) 98%, white), color-mix(in srgb, var(--background) 94%, var(--theme-soft)))",
        }}
      >
        <h2 style={{ fontSize: "2rem", marginBottom: "1rem" }}>
          {queueMode === "daily_goal" ? "🎉 Daily goal reached!" : "🎉 You're all caught up!"}
        </h2>
        <p className="study-body-copy" style={{ marginBottom: "2.5rem" }}>
          {queueMode === "daily_goal"
            ? "You have completed your daily review goal for today. Switch to All due cards if you want to keep studying."
            : "You have reviewed all your due flashcards for today. Excellent work!"}
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3">
          {queueMode === "daily_goal" ? (
            <Button
              type="button"
              variant="outline"
              disabled={loadingQueue}
              onClick={() => void handleQueueModeChange("all")}
              className="study-utility-pill"
            >
              {loadingQueue ? "Loading…" : "Show all due cards"}
            </Button>
          ) : null}
          <Button
            onClick={() => router.push("/dashboard")}
            className="study-utility-pill"
          >
            Back to Dashboard
          </Button>
        </div>
      </div>
    );
  }

  const activeCard = flashcards[0];
  const activePreview =
    preview && preview.flashcard_id === activeCard.id ? preview : null;
  const queueCompleted = Math.max(0, queueTotal - flashcards.length);
  const safeQueueTotal = Math.max(1, queueTotal);
  const progress = Math.min(100, (queueCompleted / safeQueueTotal) * 100);
  const activeScheduler: SchedulerAlgorithm =
    activePreview?.scheduler_used ?? activeCard.scheduler_used ?? "sm2";

  return (
    <section className="study-stage-shell" style={{ width: "100%", maxWidth: "1080px", margin: "0 auto" }}>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <p className="study-meta-label">
            {reviewedCount} reviewed · {flashcards.length} remaining
            {dailyReviewGoal !== null ? ` · Goal: ${dailyReviewGoal}` : ""}
          </p>
          <span
            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
              activeScheduler === "fsrs"
                ? "border border-indigo-500/35 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300"
                : "border border-[var(--theme-border)] bg-[var(--theme-soft)] text-[var(--theme-primary)]"
            }`}
          >
            {activeScheduler === "fsrs" ? "FSRS-6" : "SM-2"}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {dailyReviewGoal !== null ? (
            <div
              role="group"
              aria-label="Queue filter"
              className="inline-flex rounded-xl border border-[var(--theme-border)] bg-[var(--muted)]/50 p-0.5"
            >
              <button
                type="button"
                aria-pressed={queueMode === "all"}
                disabled={loadingQueue || isReviewing || isChangingCard}
                onClick={() => void handleQueueModeChange("all")}
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  queueMode === "all"
                    ? "bg-[var(--card)] text-[var(--foreground)] shadow-sm"
                    : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                }`}
              >
                All due
              </button>
              <button
                type="button"
                aria-pressed={queueMode === "daily_goal"}
                disabled={loadingQueue || isReviewing || isChangingCard}
                onClick={() => void handleQueueModeChange("daily_goal")}
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                  queueMode === "daily_goal"
                    ? "bg-indigo-600 text-white shadow-sm dark:bg-indigo-500"
                    : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                }`}
              >
                Daily goal
              </button>
            </div>
          ) : null}

          <div
            role="progressbar"
            aria-label="Daily review progress"
            aria-valuemin={0}
            aria-valuemax={safeQueueTotal}
            aria-valuenow={queueCompleted}
            className="h-1.5 w-44 max-w-full overflow-hidden rounded-full bg-[var(--distill-border)] sm:w-56"
          >
            <div
              style={{
                width: `${progress}%`,
                height: "100%",
                backgroundColor: "var(--theme-primary)",
                transition: "width 0.3s ease",
              }}
            />
          </div>
        </div>
      </div>
      <p
        className="study-body-copy"
        style={{ fontSize: "0.88rem", marginBottom: "1rem" }}
      >
        Shortcuts: Space flips the card. Number keys 1-4 to rate when flipped.
      </p>

      {reviewError ? (
        <div role="alert" className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm font-medium text-red-700 dark:text-red-300">
          {reviewError}
        </div>
      ) : null}

      <div style={{ perspective: "1400px", marginBottom: "1.5rem" }}>
        <motion.button
          type="button"
          disabled={isReviewing || isChangingCard || loadingQueue}
          aria-keyshortcuts="Space"
          onClick={() => {
            if (!isChangingCard && !isReviewing && !loadingQueue && !isFlipped) {
              setIsFlipped(true);
            }
          }}
          animate={{ rotateY: isFlipped ? 180 : 0 }}
          transition={{
            duration: flipDurationMs / 1000,
            ease: "easeInOut",
          }}
          style={{
            width: "100%",
            minHeight: "400px",
            position: "relative",
            transformStyle: "preserve-3d",
            border: "1px solid color-mix(in srgb, var(--theme-border) 54%, var(--border))",
            borderRadius: "28px",
            background:
              "linear-gradient(180deg, color-mix(in srgb, var(--card) 98%, white), color-mix(in srgb, var(--card) 90%, var(--theme-soft)))",
            boxShadow:
              "0 22px 52px color-mix(in srgb, var(--theme-shadow) 32%, transparent)",
            cursor: isFlipped ? "default" : "pointer",
            padding: 0,
          }}
        >
          {[
            { label: "Question", content: activeCard.front, rotate: 0 },
            { label: "Answer", content: activeCard.back, rotate: 180 },
          ].map((face) => (
            <div
              key={face.label}
              aria-hidden={face.rotate === 180 ? !isFlipped : isFlipped}
              style={{
                position: "absolute",
                inset: 0,
                padding: "2rem",
                display: "flex",
                flexDirection: "column",
                justifyContent: "space-between",
                backfaceVisibility: "hidden",
                transform: `rotateY(${face.rotate}deg)`,
              }}
            >
              <p className="study-meta-label">{face.label} side</p>
              <p
                style={{
                  fontSize: "clamp(1.4rem, 3vw, 2.25rem)",
                  lineHeight: 1.32,
                  color: "var(--distill-text-primary)",
                  letterSpacing: "-0.02em",
                }}
              >
                {face.content}
              </p>
              <p
                className="study-body-copy"
                style={{ fontSize: "0.92rem", opacity: isFlipped && face.rotate === 180 ? 0 : 1 }}
              >
                Tap the card to flip.
              </p>
            </div>
          ))}
        </motion.button>
      </div>

      <AnimatePresence>
        {isFlipped && (
          <motion.div
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            transition={{ duration: reduceMotion ? 0 : 0.2 }}
            className="grid grid-cols-2 gap-3 sm:grid-cols-4"
          >
            {RATING_OPTIONS.map((option) => {
              const intervalDays = activePreview?.intervals[option.rating]?.scheduled_days;
              return (
                <Button
                  key={option.rating}
                  variant="outline"
                  disabled={isReviewing || isChangingCard || loadingQueue}
                  aria-keyshortcuts={option.shortcut}
                  onClick={() => void handleReview(option.rating)}
                  className={`study-utility-pill flex h-auto flex-col items-center gap-0.5 py-2.5 ${option.buttonClass}`}
                >
                  <span>{option.label}</span>
                  {typeof intervalDays === "number" ? (
                    <span className="text-[11px] font-medium opacity-80">
                      {formatIntervalLabel(intervalDays)}
                    </span>
                  ) : null}
                </Button>
              );
            })}
          </motion.div>
        )}
      </AnimatePresence>
    </section>
  );
}
