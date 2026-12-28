import { ExamPlannerWorkspace } from "@/components/planner/ExamPlannerWorkspace";
import { DocumentLearningCard } from "@/components/dashboard/shared/DocumentLearningCard";
import { EmptyState } from "@/components/dashboard/shared/States";
import { PageContainer, PageHeader } from "@/components/dashboard/shared/PageHeader";
import {
  fetchDocuments,
  fetchExamGoals,
  fetchPlannerCapabilities,
  fetchPlannerOverview,
  fetchStudySets,
} from "@/lib/server-api";

export default async function StudySetsPage() {
  const [documents, capabilities] = await Promise.all([
    fetchDocuments(),
    fetchPlannerCapabilities(),
  ]);

  let plannerData: {
    studySets: Awaited<ReturnType<typeof fetchStudySets>>;
    examGoals: Awaited<ReturnType<typeof fetchExamGoals>>;
    overview: Awaited<ReturnType<typeof fetchPlannerOverview>>;
  } | null = null;

  if (capabilities.exam_planner_enabled) {
    const [studySets, examGoals, overview] = await Promise.all([
      fetchStudySets(),
      fetchExamGoals(),
      fetchPlannerOverview(),
    ]);
    plannerData = { studySets, examGoals, overview };
  }

  return (
    <PageContainer>
      <PageHeader
        eyebrow="Learning spaces"
        title="Study Sets"
        description="Each material is a focused learning space with its generated summary, flashcards, quiz, notes, and grounded AI conversation."
        action={{ href: "/upload", label: "New material" }}
      />
      {plannerData ? (
        <ExamPlannerWorkspace
          documents={documents}
          initialStudySets={plannerData.studySets}
          initialExamGoals={plannerData.examGoals}
          initialOverview={plannerData.overview}
        />
      ) : null}
      {documents.length ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {documents.map((document) => (
            <DocumentLearningCard key={document.id} document={document} />
          ))}
        </div>
      ) : (
        <EmptyState
          title="Create your first learning space"
          description="Upload study material (PDF, PPTX, DOCX, EPUB, TXT, MD) to generate a document-centered study set."
        />
      )}
    </PageContainer>
  );
}
