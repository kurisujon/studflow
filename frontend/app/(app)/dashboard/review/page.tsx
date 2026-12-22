import { PageContainer, PageHeader } from "@/components/dashboard/shared/PageHeader";
import { DailyReviewHub } from "@/components/study/DailyReviewHub";
import { fetchDueFlashcards, fetchUserPreferences } from "@/lib/server-api";

export default async function ReviewPage() {
  const [flashcards, preferences] = await Promise.all([
    fetchDueFlashcards(),
    fetchUserPreferences().catch(() => null),
  ]);
  return (
    <PageContainer width="reading">
      <PageHeader
        eyebrow="Spaced repetition"
        title="Daily Review"
        description="Work through the cards due now. Your Again, Hard, Good, and Easy ratings update your spaced-repetition schedule."
        aside={
          <span className="rounded-full border border-[var(--theme-border)] bg-[var(--theme-soft)] px-3 py-1.5 text-sm font-semibold text-[var(--theme-primary)]">
            {flashcards.length} in starting queue
          </span>
        }
      />
      <DailyReviewHub
        initialFlashcards={flashcards}
        dailyReviewGoal={preferences?.daily_review_goal ?? null}
      />
    </PageContainer>
  );
}
