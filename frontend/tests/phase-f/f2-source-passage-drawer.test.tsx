import { useRef, useState } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AIConversationSources } from "@/components/study/AIConversationSources";
import { SafeMessageContent } from "@/components/study/SafeMessageContent";
import { SourcePassageDrawer } from "@/components/study/SourcePassageDrawer";
import { getAICitationPassage } from "@/lib/api/ai-chat";
import type { AIChatCitation, AICitationPassage } from "@/types/ai-chat";

vi.mock("@/lib/api/ai-chat", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api/ai-chat")>("@/lib/api/ai-chat");
  return {
    ...actual,
    getAICitationPassage: vi.fn(),
  };
});

const mockedGetAICitationPassage = vi.mocked(getAICitationPassage);

function buildCitation(overrides: Partial<AIChatCitation> = {}): AIChatCitation {
  return {
    id: "cit-1",
    index: 1,
    source_type: "document",
    title: "Cellular Respiration Notes",
    url: null,
    document_id: "doc-1",
    chunk_id: "chunk-1",
    page_number: 4,
    excerpt: "Mitochondria synthesize ATP through oxidative phosphorylation.",
    quote: "Oxidative phosphorylation generates most cellular ATP.",
    quote_start: 0,
    quote_end: 53,
    ...overrides,
  };
}

function PassageHarness({
  citation,
  answerText = "ATP is produced mainly in mitochondria [1].",
}: {
  citation: AIChatCitation;
  answerText?: string;
}) {
  const [openCitation, setOpenCitation] = useState<AIChatCitation | null>(null);
  const triggerRef = useRef<HTMLElement | null>(null);

  const openFromTrigger = (targetCitation: AIChatCitation, triggerEl: HTMLElement | null) => {
    triggerRef.current = triggerEl;
    setOpenCitation(targetCitation);
  };

  return (
    <div>
      <SafeMessageContent
        content={answerText}
        citations={[citation]}
        onOpenDocumentCitation={openFromTrigger}
      />
      <AIConversationSources
        citations={[citation]}
        onOpenDocumentCitation={openFromTrigger}
      />
      <SourcePassageDrawer
        citation={openCitation}
        getToken={vi.fn().mockResolvedValue("test-token")}
        setCachedPassage={vi.fn()}
        triggerElementRef={triggerRef}
        onClose={() => setOpenCitation(null)}
      />
    </div>
  );
}

describe("F2-B SourcePassageDrawer integration", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.restoreAllMocks();
  });

  it("opens from [1] chip and source entry, preserves emoji/non-ASCII quote offsets, and scrolls highlight into view", async () => {
    const user = userEvent.setup();
    const scrollIntoViewSpy = vi.fn();
    vi.spyOn(HTMLElement.prototype, "scrollIntoView").mockImplementation(scrollIntoViewSpy);

    // Note: "🧬" and "🚀" are astral emoji (surrogate pairs in UTF-16).
    const prefix = "🧬 Café résumé 🚀 — " + "Background context ".repeat(40);
    const verbatimQuote = "Oxidative phosphorylation generates most cellular ATP in eukaryotes.";
    const content = `${prefix}${verbatimQuote} Further downstream pathways continue.`;
    const codePointStart = Array.from(prefix).length;
    const codePointEnd = codePointStart + Array.from(verbatimQuote).length;

    const passage: AICitationPassage = {
      citation_id: "cit-1",
      document_id: "doc-1",
      chunk_id: "chunk-1",
      title: "Cellular Respiration Notes",
      page_number: 4,
      order_index: 2,
      content,
      content_start: 100,
      content_end: 100 + Array.from(content).length,
      has_more_before: true,
      has_more_after: true,
      quote: verbatimQuote,
      quote_start: codePointStart,
      quote_end: codePointEnd,
      stale: false,
      note: null,
    };
    mockedGetAICitationPassage.mockResolvedValue(passage);

    const citation = buildCitation({
      quote: verbatimQuote,
      quote_start: codePointStart,
      quote_end: codePointEnd,
    });

    render(<PassageHarness citation={citation} />);

    // Open via inline [1] citation chip.
    const chipButton = screen.getByRole("button", { name: "View source 1: Cellular Respiration Notes" });
    await user.click(chipButton);

    const dialog = await screen.findByRole("dialog");
    expect(mockedGetAICitationPassage).toHaveBeenCalledWith(
      "cit-1",
      "test-token",
      expect.any(AbortSignal),
    );

    const mark = within(dialog).getByText(verbatimQuote);
    expect(mark.tagName).toBe("MARK");
    expect(mark.textContent).toBe(verbatimQuote);

    await waitFor(() => {
      expect(scrollIntoViewSpy).toHaveBeenCalledWith(
        expect.objectContaining({ block: "center" }),
      );
    });

    // Close drawer, then open again via the AIConversationSources card button.
    await user.click(within(dialog).getByRole("button", { name: "Close source passage" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const sourceCardButton = screen.getByRole("button", {
      name: "View passage for source 1: Cellular Respiration Notes",
    });
    await user.click(sourceCardButton);

    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("renders stale and deleted-chunk fallback notices cleanly without crashing", async () => {
    const user = userEvent.setup();
    mockedGetAICitationPassage.mockResolvedValue({
      citation_id: "cit-stale",
      document_id: "doc-1",
      chunk_id: null,
      title: "Re-indexed Lecture",
      page_number: null,
      order_index: null,
      content: "Fallback excerpt from the stored citation record.",
      content_start: 0,
      content_end: 49,
      has_more_before: false,
      has_more_after: false,
      quote: null,
      quote_start: null,
      quote_end: null,
      stale: true,
      note: "The original chunk was removed during re-indexing; showing the saved excerpt.",
    });

    const staleCitation = buildCitation({
      id: "cit-stale",
      chunk_id: null,
      title: "Re-indexed Lecture",
      quote: null,
      quote_start: null,
      quote_end: null,
    });
    render(<PassageHarness citation={staleCitation} />);

    await user.click(screen.getByRole("button", { name: "View source 1: Re-indexed Lecture" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("status")).toHaveTextContent(
      "The original chunk was removed during re-indexing; showing the saved excerpt.",
    );
    expect(
      within(dialog).getByText("Fallback excerpt from the stored citation record."),
    ).toBeInTheDocument();
  });

  it("traps Tab/Shift+Tab focus inside the dialog, closes on Escape, and restores focus to trigger", async () => {
    const user = userEvent.setup();
    vi.spyOn(HTMLElement.prototype, "getClientRects").mockImplementation(() => {
      const rect = {
        x: 0,
        y: 0,
        width: 40,
        height: 24,
        top: 0,
        left: 0,
        bottom: 24,
        right: 40,
        toJSON: () => ({}),
      } as DOMRect;
      return {
        length: 1,
        item: (idx: number) => (idx === 0 ? rect : null),
        [Symbol.iterator]: function* () {
          yield rect;
        },
        0: rect,
      } as DOMRectList;
    });

    // Reject once so the drawer exposes multiple focusable buttons (Header close, Retry, Error close)
    // to exercise full forward/backward Tab wrapping.
    mockedGetAICitationPassage.mockRejectedValueOnce(new Error("Temporary network error"));

    const citation = buildCitation();
    render(<PassageHarness citation={citation} />);

    const chipButton = screen.getByRole("button", { name: "View source 1: Cellular Respiration Notes" });
    await user.click(chipButton);

    const dialog = await screen.findByRole("dialog");
    const headerCloseButton = within(dialog).getByRole("button", { name: "Close source passage" });
    const retryButton = within(dialog).getByRole("button", { name: "Retry" });
    const footerCloseButton = within(dialog).getByRole("button", { name: "Close" });

    await waitFor(() => {
      expect(document.activeElement).toBe(headerCloseButton);
    });

    // Shift+Tab from first focusable wraps to last focusable inside drawer.
    await user.keyboard("{Shift>}{Tab}{/Shift}");
    expect(document.activeElement).toBe(footerCloseButton);

    // Tab from last focusable wraps back to first focusable inside drawer.
    await user.keyboard("{Tab}");
    expect(document.activeElement).toBe(headerCloseButton);

    // Normal Tab advances inside drawer without escaping.
    await user.keyboard("{Tab}");
    expect(document.activeElement).toBe(retryButton);
    expect(dialog.contains(document.activeElement)).toBe(true);

    // Escape closes dialog and restores focus to the trigger button.
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(document.activeElement).toBe(chipButton);
    });
  });
});
