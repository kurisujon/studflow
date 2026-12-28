import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { reviewFlashcardAction } from "@/app/actions/study";
import { SettingsForm } from "@/components/settings-form";
import { DailyReviewHub } from "@/components/study/DailyReviewHub";
import { getDueFlashcards, getFlashcardPreview } from "@/lib/api/flashcards";
import type { FlashcardSchedulePreview, StudyFlashcard, UserPreferences } from "@/lib/types";

const mockRouterPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    push: mockRouterPush,
    replace: vi.fn(),
    refresh: vi.fn(),
  }),
}));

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

vi.mock("@/components/theme/ThemeSettings", () => ({
  ThemeSettings: () => <div data-testid="theme-settings-stub" />,
}));

vi.mock("@/lib/api/flashcards", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/flashcards")>("@/lib/api/flashcards");
  return {
    ...actual,
    getDueFlashcards: vi.fn(),
    getFlashcardPreview: vi.fn(),
  };
});

const mockedGetDueFlashcards = vi.mocked(getDueFlashcards);
const mockedGetFlashcardPreview = vi.mocked(getFlashcardPreview);
const mockedReviewFlashcardAction = vi.mocked(reviewFlashcardAction);

function makePreferences(overrides: Partial<UserPreferences> = {}): UserPreferences {
  return {
    id: "pref-1",
    theme: "system",
    daily_review_goal: 20,
    sm2_aggressiveness: 2.5,
    scheduler_algorithm: "sm2",
    desired_retention: 0.9,
    fsrs_available: false,
    ...overrides,
  };
}

function makeFlashcard(overrides: Partial<StudyFlashcard> = {}): StudyFlashcard {
  return {
    id: "card-1",
    front: "What does ATP synthase catalyze?",
    back: "Phosphorylation of ADP to ATP driven by a proton gradient.",
    order_index: 0,
    next_review_date: "2026-12-28T00:00:00Z",
    interval: 1,
    repetition: 1,
    easiness_factor: 2.5,
    scheduler_used: "fsrs",
    fsrs_state: "review",
    fsrs_stability: 4.2,
    fsrs_difficulty: 5.1,
    fsrs_lapses: 0,
    ...overrides,
  };
}

const SAMPLE_PREVIEW: FlashcardSchedulePreview = {
  flashcard_id: "card-1",
  scheduler_used: "fsrs",
  intervals: {
    again: { scheduled_days: 1, next_review_date: "2026-12-29T00:00:00Z", state_after: "relearning" },
    hard: { scheduled_days: 6, next_review_date: "2027-01-03T00:00:00Z", state_after: "review" },
    good: { scheduled_days: 14, next_review_date: "2027-01-11T00:00:00Z", state_after: "review" },
    easy: { scheduled_days: 30, next_review_date: "2027-01-27T00:00:00Z", state_after: "review" },
  },
};

describe("F4-2 FSRS-6 Settings and DailyReviewHub", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("hides Spaced Repetition Scheduler and Desired Retention when fsrs_available is false", () => {
    render(<SettingsForm preferences={makePreferences({ fsrs_available: false })} />);

    expect(screen.getByText("Daily Review Goal")).toBeInTheDocument();
    expect(screen.queryByText("Spaced Repetition Scheduler")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Desired Retention")).not.toBeInTheDocument();
  });

  it("renders FSRS-6 scheduler selector + retention slider when fsrs_available is true and saves preferences", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          id: "pref-1",
          theme: "system",
          daily_review_goal: 20,
          sm2_aggressiveness: 2.5,
          scheduler_algorithm: "fsrs",
          desired_retention: 0.93,
          fsrs_available: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(<SettingsForm preferences={makePreferences({ fsrs_available: true })} />);

    expect(screen.getByText("Spaced Repetition Scheduler")).toBeInTheDocument();
    const retentionSlider = screen.getByLabelText("Desired Retention");
    expect(retentionSlider).toBeDisabled();

    const fsrsBtn = screen.getByRole("button", { name: "FSRS-6 (Adaptive)" });
    await user.click(fsrsBtn);
    expect(fsrsBtn).toHaveAttribute("aria-pressed", "true");
    expect(retentionSlider).toBeEnabled();

    fireEvent.change(retentionSlider, { target: { value: "0.93" } });
    try {
      await user.click(screen.getByRole("button", { name: "Save Preferences" }));

      await waitFor(() => {
        expect(screen.getByRole("status")).toHaveTextContent("Preferences saved.");
      });

      expect(fetchSpy).toHaveBeenCalledWith(
        expect.stringContaining("/api/user/preferences"),
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({
            daily_review_goal: 20,
            sm2_aggressiveness: 2.5,
            scheduler_algorithm: "fsrs",
            desired_retention: 0.93,
          }),
        }),
      );
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it("supports All due / Daily goal queue filtering, interval preview hints, and review_duration_ms submission", async () => {
    const user = userEvent.setup();
    const card1 = makeFlashcard({ id: "card-1", front: "Card One Front" });
    const card2 = makeFlashcard({ id: "card-2", front: "Card Two Front" });

    mockedGetFlashcardPreview.mockResolvedValue(SAMPLE_PREVIEW);
    mockedGetDueFlashcards.mockResolvedValue([card1]);

    render(
      <DailyReviewHub
        initialFlashcards={[card1, card2]}
        dailyReviewGoal={1}
      />,
    );

    // Wait for FSRS preview hints to load.
    await waitFor(() => {
      expect(mockedGetFlashcardPreview).toHaveBeenCalledWith(
        "card-1",
        "test-token",
        expect.any(AbortSignal),
      );
    });
    expect(screen.getByText("FSRS-6")).toBeInTheDocument();

    // Queue filter switches from All due -> Daily goal calling applyDailyGoal: true.
    const filterGroup = screen.getByRole("group", { name: "Queue filter" });
    await user.click(within(filterGroup).getByRole("button", { name: "Daily goal" }));

    await waitFor(() => {
      expect(mockedGetDueFlashcards).toHaveBeenCalledWith(
        "test-token",
        expect.objectContaining({ applyDailyGoal: true }),
      );
    });
    expect(screen.getByText(/0 reviewed · 1 remaining · Goal: 1/i)).toBeInTheDocument();

    // Move focus off the queue-filter button so window Space shortcut flips the card.
    const dailyGoalBtn = within(filterGroup).getByRole("button", { name: "Daily goal" });
    dailyGoalBtn.blur();
    await user.keyboard(" ");

    const againBtn = await screen.findByRole("button", { name: /Again \(1\)/i });
    const hardBtn = screen.getByRole("button", { name: /Hard \(2\)/i });
    const goodBtn = screen.getByRole("button", { name: /Good \(3\)/i });
    const easyBtn = screen.getByRole("button", { name: /Easy \(4\)/i });

    expect(againBtn).toHaveTextContent("1d");
    expect(hardBtn).toHaveTextContent("6d");
    expect(goodBtn).toHaveTextContent("2w");
    expect(easyBtn).toHaveTextContent("1mo");

    await user.click(goodBtn);

    await waitFor(() => {
      expect(mockedReviewFlashcardAction).toHaveBeenCalledWith(
        "card-1",
        "good",
        expect.any(Number),
      );
    });
    const submittedDuration = mockedReviewFlashcardAction.mock.calls[0]?.[2];
    expect(typeof submittedDuration).toBe("number");
    expect(submittedDuration).toBeGreaterThanOrEqual(0);
    expect(submittedDuration).toBeLessThanOrEqual(3_600_000);
  });
});
