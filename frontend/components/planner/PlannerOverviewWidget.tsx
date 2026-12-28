import Link from "next/link";
import { ArrowRightIcon, TargetIcon } from "@/components/home/icon-registry";
import type { ExamUrgency, PlannerOverview } from "@/lib/types";

const URGENCY_BADGES: Record<
  ExamUrgency,
  { label: string; badgeClass: string }
> = {
  on_track: {
    label: "On track",
    badgeClass:
      "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
  },
  needs_focus: {
    label: "Needs focus",
    badgeClass:
      "border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300",
  },
  urgent: {
    label: "Urgent",
    badgeClass:
      "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300",
  },
  exam_passed: {
    label: "Exam passed",
    badgeClass:
      "border-zinc-500/30 bg-zinc-500/10 text-zinc-700 dark:text-zinc-300",
  },
};

function countdownText(daysRemaining: number, isOverdue: boolean): string {
  if (isOverdue) return "Passed";
  if (daysRemaining === 0) return "Today";
  if (daysRemaining === 1) return "1d left";
  return `${daysRemaining}d left`;
}

export function PlannerOverviewWidget({
  overview,
}: {
  overview: PlannerOverview;
}) {
  if (!overview.active_exams.length) {
    return null;
  }

  const topExams = overview.active_exams.slice(0, 3);

  return (
    <section
      className="rounded-2xl border border-border bg-card p-5 shadow-[0_12px_30px_-24px_rgba(15,23,42,0.35)]"
      aria-labelledby="upcoming-exams-heading"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex size-9 items-center justify-center rounded-xl bg-violet-500/15 text-violet-700 dark:text-violet-300">
            <TargetIcon className="size-4" aria-hidden="true" />
          </span>
          <div>
            <h2
              id="upcoming-exams-heading"
              className="text-base font-bold tracking-tight text-foreground"
            >
              Upcoming Exam Readiness
            </h2>
            <p className="text-xs text-muted-foreground">
              {overview.total_active_exams} active exam goal{overview.total_active_exams === 1 ? "" : "s"}
            </p>
          </div>
        </div>

        <Link href="/dashboard/study-sets" className="bento-text-link shrink-0">
          Open exam planner
          <ArrowRightIcon className="size-3.5" aria-hidden="true" />
        </Link>
      </div>

      <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {topExams.map((plan) => {
          const badge = URGENCY_BADGES[plan.urgency];
          return (
            <article
              key={plan.exam.id}
              className="rounded-xl border border-border bg-background/70 p-3.5"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-bold text-foreground">
                    {plan.exam.title}
                  </h3>
                  <p className="truncate text-xs text-muted-foreground">
                    {plan.study_set_title}
                  </p>
                </div>
                <span
                  className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold ${badge.badgeClass}`}
                >
                  {badge.label}
                </span>
              </div>

              <div className="mt-3 flex items-baseline justify-between text-xs">
                <span className="font-bold text-foreground">
                  {plan.readiness_score}% readiness
                </span>
                <span className="text-muted-foreground">
                  {countdownText(plan.days_remaining, plan.is_overdue)}
                </span>
              </div>

              <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-violet-500"
                  style={{
                    width: `${Math.min(100, Math.max(0, plan.readiness_score))}%`,
                  }}
                />
              </div>

              <p className="mt-2.5 text-[11px] text-muted-foreground">
                Today: {plan.recommended_cards_today} card{plan.recommended_cards_today === 1 ? "" : "s"} ·{" "}
                {plan.recommended_weak_questions_today} weak Q
              </p>
            </article>
          );
        })}
      </div>
    </section>
  );
}
