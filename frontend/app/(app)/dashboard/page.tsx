import { DashboardOverview } from "@/components/dashboard/overview/DashboardOverview";
import {
  fetchDocuments,
  fetchDueFlashcards,
  fetchPlannerCapabilities,
  fetchPlannerOverview,
  fetchUserStats,
} from "@/lib/server-api";

export default async function DashboardPage() {
  const [documents, stats, dueFlashcards, plannerCapabilities] = await Promise.all([
    fetchDocuments(),
    fetchUserStats(),
    fetchDueFlashcards(),
    fetchPlannerCapabilities(),
  ]);

  const plannerOverview = plannerCapabilities.exam_planner_enabled
    ? await fetchPlannerOverview()
    : null;

  return (
    <DashboardOverview
      documents={documents}
      stats={stats}
      dueCount={dueFlashcards.length}
      plannerOverview={plannerOverview}
    />
  );
}
