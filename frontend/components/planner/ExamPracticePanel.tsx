"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@clerk/nextjs";
import { motion, useReducedMotion } from "framer-motion";
import {
  ArrowLeftIcon,
  BrainIcon,
  CheckCircle2Icon,
  CircleHelpIcon,
} from "@/components/home/icon-registry";

import { invalidateAppCache } from "@/app/actions/cache";
import { reviewFlashcardAction } from "@/app/actions/study";
import { ChallengeModeHub } from "@/components/study/ChallengeModeHub";
import { Button } from "@/components/ui/button";
import { getFlashcardPreview } from "@/lib/api/flashcards";
import type {
  FlashcardRating,
  FlashcardSchedulePreview,
  SchedulerAlgorithm,
  StudyFlashcard,
  StudyQuizQuestion,
} from "@/lib/types";

const MAX_REVIEW_DURATION_MS = 3_600_000;
const CARD_TRANSITION_MS = 220;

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

type ExamPracticePanelProps = {
  mode: "flashcards" | "weak_quiz";
  examTitle: string;
  initialFlashcards: StudyFlashcard[];
  initialQuizQuestions: StudyQuizQuestion[];
  onBack: () => void;
  onReviewComplete?: () => void;
};

export function ExamPracticePanel({
  mode,
  examTitle,
  initialFlashcards,
  initialQuizQuestions,
  onBack,
  onReviewComplete,
}: ExamPracticePanelProps) {
  const { getToken } = useAuth();
  const reduceMotion = useReducedMotion();
  const transitionMs = reduceMotion ? 0 : CARD_TRANSITION_MS;

  const [flashcards, setFlashcards] = useState<StudyFlashcard[]>(initialFlashcards);
  const [reviewedCount, setReviewedCount] = useState(0);
  const [isFlipped, setIsFlipped] = useState(false);
  const [isReviewing, setIsReviewing] = useState(false);
  const [isChangingCard, setIsChangingCard] = useState(false);
  const [preview, setPreview] = useState<FlashcardSchedulePreview | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);

  const hasRatedRef = useRef(false);
  const cardShownAtRef = useRef(0);
  const backButtonRef = useRef<HTMLButtonElement | null>(null);
  const transitionTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onReviewCompleteRef = useRef(onReviewComplete);

  useEffect(() => {
    onReviewCompleteRef.current = onReviewComplete;
  }, [onReviewComplete]);

  useEffect(() => {
    return () => {
      if (transitionTimerRef.current !== null) {
        clearTimeout(transitionTimerRef.current);
        transitionTimerRef.current = null;
      }
    };
  }, []);

  const activeCard = flashcards[0] ?? null;
  const activeCardId = activeCard?.id ?? null;

  useEffect(() => {
    backButtonRef.current?.focus();
  }, [mode, examTitle]);

  useEffect(() => {
    cardShownAtRef.current = Date.now();
  }, [activeCardId]);

  useEffect(() => {
    if (mode !== "flashcards" || !activeCardId) return;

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
        // Preview hints are optional and never block exam flashcard review.
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [activeCardId, getToken, mode]);

  const flushReviewSync = useCallback(() => {
    if (!hasRatedRef.current) return;
    hasRatedRef.current = false;
    void invalidateAppCache().catch(() => undefined);
    onReviewCompleteRef.current?.();
  }, []);

  useEffect(() => {
    if (mode === "flashcards" && flashcards.length === 0) {
      flushReviewSync();
    }
  }, [flashcards.length, flushReviewSync, mode]);

  useEffect(() => {
    return () => {
      flushReviewSync();
    };
  }, [flushReviewSync]);

  const handleExit = useCallback(() => {
    flushReviewSync();
    onBack();
  }, [flushReviewSync, onBack]);

  const handleRate = useCallback(
    async (rating: FlashcardRating) => {
      if (isReviewing || isChangingCard || !activeCard) return;

      const rawDuration = Date.now() - cardShownAtRef.current;
      const reviewDurationMs = Math.min(
        MAX_REVIEW_DURATION_MS,
        Math.max(0, rawDuration),
      );

      setIsReviewing(true);
      setReviewError(null);
      try {
        await reviewFlashcardAction(activeCard.id, rating, reviewDurationMs);
        hasRatedRef.current = true;
        setReviewedCount((prev) => prev + 1);
        setIsChangingCard(true);
        setIsFlipped(false);

        if (transitionTimerRef.current !== null) {
          clearTimeout(transitionTimerRef.current);
        }
        transitionTimerRef.current = setTimeout(() => {
          transitionTimerRef.current = null;
          setFlashcards((prev) => prev.slice(1));
          setPreview(null);
          setIsChangingCard(false);
          setIsReviewing(false);
        }, transitionMs);
      } catch {
        setIsReviewing(false);
        setReviewError(
          "Could not save your rating right now. This card remains in your exam queue.",
        );
      }
    },
    [activeCard, isChangingCard, isReviewing, transitionMs],
  );

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (
        event.defaultPrevented ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT" ||
        target?.isContentEditable
      ) {
        return;
      }

      if (event.key === "Escape") {
        event.preventDefault();
        handleExit();
        return;
      }

      if (
        mode !== "flashcards" ||
        !activeCard ||
        isReviewing ||
        isChangingCard ||
        target?.closest("button, a")
      ) {
        return;
      }

      if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        setIsFlipped((prev) => !prev);
        return;
      }

      if (isFlipped) {
        const option = RATING_OPTIONS.find((item) => item.shortcut === event.key);
        if (option) {
          event.preventDefault();
          void handleRate(option.rating);
        }
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [activeCard, handleExit, handleRate, isChangingCard, isFlipped, isReviewing, mode]);

  const activeScheduler: SchedulerAlgorithm =
    preview?.scheduler_used ?? activeCard?.scheduler_used ?? "sm2";

  return (
    <section
      className="rounded-2xl border border-border bg-card p-5 shadow-sm sm:p-6"
      aria-label={mode === "flashcards" ? "Exam flashcard practice" : "Exam weak-topic quiz"}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
        <div className="flex items-center gap-3 min-w-0">
          <span
            className={`inline-flex size-10 shrink-0 items-center justify-center rounded-xl ${
              mode === "flashcards"
                ? "bg-violet-500/15 text-violet-700 dark:text-violet-300"
                : "bg-amber-500/15 text-amber-800 dark:text-amber-300"
            }`}
          >
            {mode === "flashcards" ? (
              <BrainIcon className="size-5" aria-hidden="true" />
            ) : (
              <CircleHelpIcon className="size-5" aria-hidden="true" />
            )}
          </span>
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              {mode === "flashcards" ? "Exam Due Flashcards" : "Exam Weak-Topic Quiz"}
            </p>
            <h2 className="truncate text-lg font-bold tracking-tight text-foreground">
              {examTitle}
            </h2>
          </div>
        </div>

        <button
          ref={backButtonRef}
          type="button"
          onClick={handleExit}
          className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-3 text-xs font-medium text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ArrowLeftIcon className="size-3.5" aria-hidden="true" />
          Back to Exam Planner
        </button>
      </div>

      {mode === "flashcards" ? (
        <div className="mt-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
            <span>
              {activeCard
                ? `${flashcards.length} remaining in exam queue · ${reviewedCount} reviewed`
                : `${reviewedCount} card${reviewedCount === 1 ? "" : "s"} reviewed`}
            </span>
            <span className="rounded-full border border-violet-500/30 bg-violet-500/10 px-2.5 py-0.5 font-semibold text-violet-700 dark:text-violet-300">
              {activeScheduler === "fsrs" ? "FSRS-6" : "SM-2"}
            </span>
          </div>

          {reviewError ? (
            <p
              role="status"
              aria-live="polite"
              className="rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-700 dark:text-red-300"
            >
              {reviewError}
            </p>
          ) : null}

          {activeCard ? (
            <div className="mx-auto max-w-2xl space-y-4">
              <motion.button
                type="button"
                onClick={() => setIsFlipped((prev) => !prev)}
                initial={false}
                animate={{ opacity: isChangingCard ? 0.65 : 1 }}
                transition={{ duration: transitionMs / 1000 }}
                className="flex min-h-[220px] w-full flex-col justify-between rounded-2xl border border-border bg-muted/35 p-6 text-left transition-colors hover:bg-muted/55 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label={isFlipped ? "Flashcard answer showing; click to view prompt" : "Flashcard prompt showing; click to reveal answer"}
              >
                <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                  {isFlipped ? "Answer" : "Prompt"} · Press Space or Enter to flip
                </span>
                <p className="my-4 whitespace-pre-wrap text-base font-semibold leading-relaxed text-foreground sm:text-lg">
                  {isFlipped ? activeCard.back : activeCard.front}
                </p>
                <span className="text-xs text-muted-foreground">
                  {isFlipped ? "Rate recall using 1–4 below" : "Tap card to reveal answer"}
                </span>
              </motion.button>

              {isFlipped ? (
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                  {RATING_OPTIONS.map((opt) => {
                    const previewItem =
                      preview?.flashcard_id === activeCard.id
                        ? preview.intervals[opt.rating]
                        : null;
                    return (
                      <button
                        key={opt.rating}
                        type="button"
                        disabled={isReviewing || isChangingCard}
                        onClick={() => void handleRate(opt.rating)}
                        className={`flex flex-col items-center justify-center rounded-xl border px-3 py-2.5 text-sm font-semibold transition-colors disabled:opacity-50 ${opt.buttonClass}`}
                      >
                        <span>{opt.label}</span>
                        {previewItem ? (
                          <span className="mt-0.5 text-[11px] font-medium opacity-80">
                            {formatIntervalLabel(previewItem.scheduled_days)}
                          </span>
                        ) : null}
                      </button>
                    );
                  })}
                </div>
              ) : (
                <div className="flex justify-center">
                  <Button type="button" onClick={() => setIsFlipped(true)}>
                    Show Answer (Space)
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 p-6 text-center">
              <CheckCircle2Icon
                className="mx-auto size-8 text-emerald-600 dark:text-emerald-400"
                aria-hidden="true"
              />
              <h3 className="mt-3 text-base font-bold text-foreground">
                Exam flashcard queue complete
              </h3>
              <p className="mt-1 text-sm text-muted-foreground">
                {reviewedCount > 0
                  ? `Saved ${reviewedCount} review${reviewedCount === 1 ? "" : "s"}. Readiness metrics will refresh when you return.`
                  : "No flashcards are currently due for this exam."}
              </p>
              <Button type="button" className="mt-4" onClick={handleExit}>
                Return to Exam Planner
              </Button>
            </div>
          )}
        </div>
      ) : (
        <div className="mt-5">
          {initialQuizQuestions.length > 0 ? (
            <ChallengeModeHub questions={initialQuizQuestions} />
          ) : (
            <div className="rounded-2xl border border-border bg-muted/35 p-6 text-center">
              <p className="text-sm font-semibold text-foreground">
                No quiz questions available yet for this exam&apos;s documents.
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                Open a document in this study set and generate or complete a quiz first.
              </p>
              <Button type="button" className="mt-4" onClick={handleExit}>
                Return to Exam Planner
              </Button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
