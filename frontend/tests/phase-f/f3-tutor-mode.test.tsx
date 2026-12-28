import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AIConversationMessage } from "@/components/study/AIConversationMessage";
import { AIStudyAssistantPanel } from "@/components/study/AIStudyAssistantPanel";
import {
  getAICapabilities,
  getAIConversationMessages,
  listAIConversations,
  sendAIConversationMessage,
} from "@/lib/api/ai-chat";
import type { AIChatMessage, AIConversation, AITutorMetadata } from "@/types/ai-chat";

vi.mock("@clerk/nextjs", () => ({
  useAuth: () => ({
    getToken: vi.fn().mockResolvedValue("test-token"),
    isLoaded: true,
    isSignedIn: true,
  }),
}));

vi.mock("@/app/actions/cache", () => ({
  invalidateAppCache: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/lib/api/ai-chat", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/ai-chat")>("@/lib/api/ai-chat");
  return {
    ...actual,
    getAICapabilities: vi.fn(),
    listAIConversations: vi.fn(),
    createAIConversation: vi.fn(),
    getAIConversationMessages: vi.fn(),
    sendAIConversationMessage: vi.fn(),
    deleteAIConversation: vi.fn(),
    getAICitationPassage: vi.fn(),
  };
});

vi.mock("@/lib/api/flashcards", () => ({
  createFlashcard: vi.fn(),
}));

const mockedGetAICapabilities = vi.mocked(getAICapabilities);
const mockedListAIConversations = vi.mocked(listAIConversations);
const mockedGetAIConversationMessages = vi.mocked(getAIConversationMessages);
const mockedSendAIConversationMessage = vi.mocked(sendAIConversationMessage);

const BASE_CONVERSATION: AIConversation = {
  id: "conv-1",
  document_id: "doc-1",
  title: "Tutor Session",
  created_at: "2026-12-20T10:00:00Z",
  updated_at: "2026-12-20T10:05:00Z",
};

function makeTutorMeta(overrides: Partial<AITutorMetadata> = {}): AITutorMetadata {
  return {
    stage: "probe",
    hint_level: 0,
    max_hints: 3,
    assessment: null,
    target_concept: "ATP synthase",
    allow_hint: true,
    allow_reveal: true,
    allow_new_question: true,
    ...overrides,
  };
}

function makeMessage(overrides: Partial<AIChatMessage> = {}): AIChatMessage {
  return {
    id: "msg-1",
    conversation_id: "conv-1",
    sequence_number: 1,
    role: "assistant",
    content: "Which gradient drives ATP synthase rotation?",
    selected_text: null,
    retrieval_mode: "document",
    interaction_mode: "tutor",
    tutor_metadata: makeTutorMeta(),
    suggested_followups: [],
    citations: [],
    status: "ANSWERED",
    created_at: "2026-12-20T10:01:00Z",
    ...overrides,
  };
}

describe("F3-2 Socratic Tutor Mode UI", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedListAIConversations.mockResolvedValue([BASE_CONVERSATION]);
  });

  it("hides the Explain / Tutor toggle when tutor_mode_enabled is false", async () => {
    mockedGetAICapabilities.mockResolvedValue({
      web_grounding_enabled: false,
      web_grounding_daily_limit: 0,
      tutor_mode_enabled: false,
    });
    mockedGetAIConversationMessages.mockResolvedValue({
      conversation: BASE_CONVERSATION,
      messages: [],
      next_before_sequence: null,
    });

    render(
      <AIStudyAssistantPanel
        documentId="doc-1"
        context={{ source: "general", selectedText: "" }}
        mode="ask-ai"
      />,
    );

    await waitFor(() => {
      expect(mockedGetAIConversationMessages).toHaveBeenCalledTimes(1);
    });

    expect(screen.queryByRole("group", { name: "Interaction mode" })).not.toBeInTheDocument();
    expect(screen.queryByText("Document only in Tutor mode")).not.toBeInTheDocument();
  });

  it("renders Explain/Tutor toggle, Document-mode lock, action chips, and restores Tutor state on reload", async () => {
    const user = userEvent.setup();
    mockedGetAICapabilities.mockResolvedValue({
      web_grounding_enabled: true,
      web_grounding_daily_limit: 30,
      tutor_mode_enabled: true,
    });

    const probeReply: AIChatMessage = makeMessage({
      id: "msg-probe-assistant",
      sequence_number: 2,
      content: "Consider the inner membrane. What drives ATP synthesis?",
      tutor_metadata: makeTutorMeta({ stage: "probe", hint_level: 0 }),
    });
    const probeUser: AIChatMessage = makeMessage({
      id: "msg-probe-user",
      sequence_number: 1,
      role: "user",
      content: "Quiz me on ATP synthase.",
      tutor_metadata: null,
    });
    const hintUser: AIChatMessage = makeMessage({
      id: "msg-hint-user",
      sequence_number: 3,
      role: "user",
      content: "I need a hint.",
      tutor_metadata: null,
    });
    const hintAssistant: AIChatMessage = makeMessage({
      id: "msg-hint-assistant",
      sequence_number: 4,
      content: "Think about hydrogen ions moving across the membrane.",
      tutor_metadata: makeTutorMeta({ stage: "hint", hint_level: 1 }),
    });

    mockedGetAIConversationMessages
      .mockResolvedValueOnce({
        conversation: BASE_CONVERSATION,
        messages: [probeUser, probeReply],
        next_before_sequence: null,
      })
      .mockResolvedValue({
        conversation: BASE_CONVERSATION,
        messages: [probeUser, probeReply, hintUser, hintAssistant],
        next_before_sequence: null,
      });

    mockedSendAIConversationMessage.mockResolvedValue({
      conversation_id: "conv-1",
      message_id: "msg-hint-assistant",
      answer_markdown: hintAssistant.content,
      citations: [],
      suggested_followups: [],
      status: "ANSWERED",
      interaction_mode: "tutor",
      tutor_metadata: makeTutorMeta({ stage: "hint", hint_level: 1 }),
      search_attribution_html: null,
    });

    const firstRender = render(
      <AIStudyAssistantPanel
        documentId="doc-1"
        context={{ source: "general", selectedText: "" }}
        mode="ask-ai"
      />,
    );

    const toggleGroup = await screen.findByRole("group", { name: "Interaction mode" });
    const explainBtn = within(toggleGroup).getByRole("button", { name: "Explain" });
    const tutorBtn = within(toggleGroup).getByRole("button", { name: "Tutor" });
    expect(explainBtn).toHaveAttribute("aria-pressed", "true");
    expect(tutorBtn).toHaveAttribute("aria-pressed", "false");

    await user.click(tutorBtn);

    expect(tutorBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Document only in Tutor mode")).toBeInTheDocument();
    const retrievalButton = document.getElementById("ai-retrieval-mode-doc-1");
    expect(retrievalButton).toBeDisabled();
    expect(retrievalButton).toHaveAttribute("data-locked", "true");

    // On probe turn, Save as flashcard is disabled.
    const saveFlashcardBtn = screen.getByRole("button", { name: /Save as flashcard/i });
    expect(saveFlashcardBtn).toBeDisabled();

    // Action chip sends hint tutor_action in Tutor + Document mode.
    const hintChip = screen.getByRole("button", { name: "Need a hint (0/3)" });
    await user.click(hintChip);

    await waitFor(() => {
      expect(mockedSendAIConversationMessage).toHaveBeenCalledWith(
        "conv-1",
        expect.objectContaining({
          question: "I need a hint.",
          retrieval_mode: "document",
          interaction_mode: "tutor",
          tutor_action: "hint",
        }),
        "test-token",
        expect.any(AbortSignal),
      );
    });

    // Simulate reload: unmount and re-render loading persisted messages from backend.
    firstRender.unmount();

    render(
      <AIStudyAssistantPanel
        documentId="doc-1"
        context={{ source: "general", selectedText: "" }}
        mode="ask-ai"
      />,
    );

    expect(await screen.findByText(/Hint 1 of 3/)).toBeInTheDocument();
    const reloadToggle = screen.getByRole("group", { name: "Interaction mode" });
    await user.click(within(reloadToggle).getByRole("button", { name: "Tutor" }));
    expect(screen.getByText("Document only in Tutor mode")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Need a hint (1/3)" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show answer" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next question" })).toBeInTheDocument();
  });

  it("renders Tutor & assessment badges (incorrect/partial/correct) and enforces probe Save-as-flashcard guard", () => {
    const cases: Array<{
      label: string;
      meta: AITutorMetadata;
      expectedBadge: string;
      saveDisabled: boolean;
    }> = [
      {
        label: "probe",
        meta: makeTutorMeta({ stage: "probe", assessment: null }),
        expectedBadge: "Tutor",
        saveDisabled: true,
      },
      {
        label: "incorrect",
        meta: makeTutorMeta({ stage: "check", hint_level: 1, assessment: "incorrect" }),
        expectedBadge: "Not quite",
        saveDisabled: false,
      },
      {
        label: "partial",
        meta: makeTutorMeta({ stage: "check", hint_level: 1, assessment: "partial" }),
        expectedBadge: "Partially right",
        saveDisabled: false,
      },
      {
        label: "correct",
        meta: makeTutorMeta({ stage: "check", hint_level: 1, assessment: "correct" }),
        expectedBadge: "Correct",
        saveDisabled: false,
      },
    ];

    for (const item of cases) {
      const view = render(
        <AIConversationMessage
          message={makeMessage({
            id: `msg-${item.label}`,
            tutor_metadata: item.meta,
          })}
          precedingQuestion="What drives ATP synthase?"
          copied={false}
          flashcardSaved={false}
          flashcardSaving={false}
          onCopy={vi.fn()}
          onSaveFlashcard={vi.fn()}
          onFollowup={vi.fn()}
        />,
      );

      expect(screen.getByText("Tutor")).toBeInTheDocument();
      expect(screen.getByText(item.expectedBadge)).toBeInTheDocument();
      const saveBtn = screen.getByRole("button", { name: /Save as flashcard/i });
      if (item.saveDisabled) {
        expect(saveBtn).toBeDisabled();
      } else {
        expect(saveBtn).toBeEnabled();
      }
      view.unmount();
    }
  });
});
