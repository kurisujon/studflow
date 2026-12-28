import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import StudySetsPage from "@/app/(app)/dashboard/study-sets/page";
import { DashboardOverview } from "@/components/dashboard/overview/DashboardOverview";
import { ExamPlannerWorkspace } from "@/components/planner/ExamPlannerWorkspace";
import { ExamPracticePanel } from "@/components/planner/ExamPracticePanel";
import { PlannerOverviewWidget } from "@/components/planner/PlannerOverviewWidget";
import { reviewFlashcardAction } from "@/app/actions/study";
import { getFlashcardPreview } from "@/lib/api/flashcards";
import {
  createStudySet,
  getExamStudyPlan,
  getPlannerOverview,
  listExamGoals,
  listStudySets,
  PlannerAPIError,
} from "@/lib/api/planner";
import {
  fetchDocuments,
  fetchPlannerCapabilities,
  fetchStudySets,
} from "@/lib/server-api";
import type {
  DocumentListItem,
  ExamGoal,
  ExamStudyPlan,
  PlannerOverview,
  StudyFlashcard,
  StudySet,
  UserStats,
} from "@/lib/types";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    getToken: vi.fn().mockResolvedValue("test-token"),
  }),
}));

vi.mock("@/app/actions/cache", () => ({
  invalidateAppCache: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/app/actions/study", () => ({
  reviewFlashcardAction: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/lib/api/flashcards", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/flashcards")>("@/lib/api/flashcards");
  return {
    ...actual,
    getFlashcardPreview: vi.fn(),
  };
});

vi.mock("@/lib/api/planner", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/planner")>("@/lib/api/planner");
  return {
    ...actual,
    createStudySet: vi.fn(),
    listStudySets: vi.fn(),
    listExamGoals: vi.fn(),
    getPlannerOverview: vi.fn(),
    getExamStudyPlan: vi.fn(),
  };
});

vi.mock("@/lib/server-api", () => ({
  fetchDocuments: vi.fn(),
  fetchPlannerCapabilities: vi.fn(),
  fetchStudySets: vi.fn(),
  fetchExamGoals: vi.fn(),
  fetchPlannerOverview: vi.fn(),
}));

const mockedCreateStudySet = vi.mocked(createStudySet);
const mockedListStudySets = vi.mocked(listStudySets);
const mockedListExamGoals = vi.mocked(listExamGoals);
const mockedGetPlannerOverview = vi.mocked(getPlannerOverview);
const mockedGetExamStudyPlan = vi.mocked(getExamStudyPlan);
const mockedReviewFlashcardAction = vi.mocked(reviewFlashcardAction);
const mockedGetFlashcardPreview = vi.mocked(getFlashcardPreview);
const mockedFetchDocuments = vi.mocked(fetchDocuments);
const mockedFetchPlannerCapabilities = vi.mocked(fetchPlannerCapabilities);
const mockedFetchStudySets = vi.mocked(fetchStudySets);

const SAMPLE_DOCUMENT: DocumentListItem = {
  id: "doc-1",
  filename: "biology-midterm.pdf",
  status: "COMPLETED",
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:05:00Z",
  page_count: 18,
  summary_ready: true,
  flashcard_count: 12,
  quiz_ready: true,
};

const SAMPLE_STATS: UserStats = {
  total_documents: 1,
  total_flashcards: 12,
  avg_quiz_score: 84,
  streak_days: 3,
  streak_activity: [false, false, false, false, true, true, true],
};

const SAMPLE_STUDY_SET: StudySet = {
  id: "set-1",
  title: "Biology Midterm",
  description: "Chapters 1-4",
  document_ids: ["doc-1"],
  document_count: 1,
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};

const SAMPLE_EXAM: ExamGoal = {
  id: "exam-1",
  study_set_id: "set-1",
  title: "Midterm Exam 1",
  exam_date: "2027-01-15T09:00:00Z",
  target_readiness: 0.85,
  daily_study_minutes: 45,
  status: "active",
  created_at: "2026-12-10T10:00:00Z",
  updated_at: "2026-12-10T10:00:00Z",
};

const SAMPLE_PLAN: ExamStudyPlan = {
  exam: SAMPLE_EXAM,
  study_set_title: "Biology Midterm",
  readiness_score: 76,
  urgency: "needs_focus",
  days_remaining: 5,
  is_overdue: false,
  total_cards: 12,
  due_now_cards: 4,
  due_before_exam_cards: 6,
  new_cards: 2,
  predicted_card_retention: 0.81,
  quiz_accuracy: 0.78,
  weak_question_count: 3,
  recommended_cards_today: 4,
  recommended_weak_questions_today: 2,
  documents: [
    {
      document_id: "doc-1",
      filename: "biology-midterm.pdf",
      due_now_cards: 4,
      pending_cards: 2,
      weak_question_count: 3,
      predicted_retention: 0.81,
      priority_score: 90,
    },
  ],
};

const SAMPLE_OVERVIEW: PlannerOverview = {
  active_exams: [SAMPLE_PLAN],
  total_active_exams: 1,
};

const SAMPLE_FLASHCARD: StudyFlashcard = {
  id: "card-exam-1",
  front: "Define oxidative phosphorylation.",
  back: "ATP generation driven by the mitochondrial proton gradient.",
  order_index: 0,
  next_review_date: "2026-12-28T00:00:00Z",
  interval: 1,
  repetition: 1,
  easiness_factor: 2.5,
  scheduler_used: "fsrs",
};

describe("F5-2 Exam Planner & Study Sets UI", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedGetFlashcardPreview.mockResolvedValue({
      flashcard_id: "card-exam-1",
      scheduler_used: "fsrs",
      intervals: {
        again: { scheduled_days: 1, next_review_date: "2026-12-29T00:00:00Z", state_after: "relearning" },
        hard: { scheduled_days: 3, next_review_date: "2026-12-31T00:00:00Z", state_after: "review" },
        good: { scheduled_days: 7, next_review_date: "2027-01-04T00:00:00Z", state_after: "review" },
        easy: { scheduled_days: 15, next_review_date: "2027-01-12T00:00:00Z", state_after: "review" },
      },
    });
  });

  it("omits PlannerOverviewWidget on DashboardOverview and omits ExamPlannerWorkspace on StudySetsPage when disabled", async () => {
    const overviewView = render(
      <DashboardOverview
        documents={[SAMPLE_DOCUMENT]}
        stats={SAMPLE_STATS}
        dueCount={4}
        plannerOverview={null}
      />,
    );
    expect(screen.queryByText("Upcoming Exam Readiness")).not.toBeInTheDocument();
    overviewView.unmount();

    mockedFetchDocuments.mockResolvedValue([SAMPLE_DOCUMENT]);
    mockedFetchPlannerCapabilities.mockResolvedValue({ exam_planner_enabled: false });

    const pageElement = await StudySetsPage();
    render(pageElement);

    expect(screen.getByText("Study Sets")).toBeInTheDocument();
    expect(screen.queryByText("Exam Planner & Study Sets")).not.toBeInTheDocument();
    expect(mockedFetchStudySets).not.toHaveBeenCalled();
  });

  it("handles 409 unavailable cleanly and creates study sets when Exam Planner is enabled", async () => {
    const user = userEvent.setup();
    const createdSet: StudySet = {
      ...SAMPLE_STUDY_SET,
      id: "set-2",
      title: "Organic Chemistry Final",
      description: "Reaction mechanisms",
    };

    mockedCreateStudySet
      .mockRejectedValueOnce(new PlannerAPIError(409, "Exam planner is not enabled.", "Failed"))
      .mockResolvedValueOnce(createdSet);
    mockedListStudySets.mockResolvedValue([SAMPLE_STUDY_SET, createdSet]);
    mockedListExamGoals.mockResolvedValue([SAMPLE_EXAM]);
    mockedGetPlannerOverview.mockResolvedValue(SAMPLE_OVERVIEW);
    mockedGetExamStudyPlan.mockResolvedValue(SAMPLE_PLAN);

    render(
      <ExamPlannerWorkspace
        documents={[SAMPLE_DOCUMENT]}
        initialStudySets={[SAMPLE_STUDY_SET]}
        initialExamGoals={[SAMPLE_EXAM]}
        initialOverview={SAMPLE_OVERVIEW}
      />,
    );

    expect(screen.getByText("Exam Planner & Study Sets")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New study set" }));

    const titleInput = screen.getByLabelText("Title");
    await user.type(titleInput, "Organic Chemistry Final");
    await user.click(screen.getByRole("button", { name: "Create study set" }));

    // First attempt surfaces 409 status cleanly without crashing.
    expect(await screen.findByRole("status")).toHaveTextContent(/Exam planner is not enabled/i);

    // Retry creates the study set cleanly and refreshes state.
    await user.click(screen.getByRole("button", { name: "Create study set" }));
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent('Created study set "Organic Chemistry Final".');
    });
  });

  it("renders PlannerOverviewWidget linking to /dashboard/study-sets", () => {
    render(<PlannerOverviewWidget overview={SAMPLE_OVERVIEW} />);

    expect(screen.getByText("Upcoming Exam Readiness")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Open exam planner/i });
    expect(link).toHaveAttribute("href", "/dashboard/study-sets");
    expect(screen.getByText("76% readiness")).toBeInTheDocument();
  });

  it("supports card keyboard shortcuts without hijacking Space/Enter on focused buttons or links", async () => {
    const user = userEvent.setup();
    const onBack = vi.fn();

    render(
      <ExamPracticePanel
        mode="flashcards"
        examTitle="Midterm Exam 1"
        initialFlashcards={[SAMPLE_FLASHCARD]}
        initialQuizQuestions={[]}
        onBack={onBack}
      />,
    );

    const backButton = screen.getByRole("button", { name: "Back to Exam Planner" });
    expect(document.activeElement).toBe(backButton);

    // Pressing Space while Back button is focused must NOT flip the card.
    await user.keyboard(" ");
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Define oxidative phosphorylation.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Good \(3\)/i })).not.toBeInTheDocument();

    // Blur focused button so Enter flips the card cleanly.
    backButton.blur();
    await user.keyboard("{Enter}");

    expect(
      await screen.findByText("ATP generation driven by the mitochondrial proton gradient."),
    ).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Good \(3\)/i })).toBeInTheDocument();

    // Pressing '3' while focus is outside buttons/links triggers Good rating cleanly.
    await user.keyboard("3");
    await waitFor(() => {
      expect(mockedReviewFlashcardAction).toHaveBeenCalledWith(
        "card-exam-1",
        "good",
        expect.any(Number),
      );
    });
  });
});
