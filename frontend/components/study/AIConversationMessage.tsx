import type { ReactNode } from "react";
import {
  Bot,
  Check,
  CheckCircle2,
  Clipboard,
  Layers3,
  User,
} from "lucide-react";

function BadgeSvgIcon({ size, children }: { size: number; children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

import { AIConversationSources } from "@/components/study/AIConversationSources";
import { SafeMessageContent } from "@/components/study/SafeMessageContent";
import { Button } from "@/components/ui/button";
import type {
  AIChatCitation,
  AIChatMessage,
  AIInteractionMode,
  AIRetrievalMode,
} from "@/types/ai-chat";

function insufficientEvidenceCopy(
  mode: AIRetrievalMode,
  interactionMode: AIInteractionMode = "explain",
): string {
  if (interactionMode === "tutor") {
    return "StudFlow Tutor does not have enough verified evidence in this document to guide this step. Switch to Explain mode or ask about another topic from the document.";
  }
  if (mode === "web") {
    return "StudFlow could not find enough verified web evidence to support an answer.";
  }
  if (mode === "hybrid") {
    return "StudFlow could not find enough verified evidence in your document or on the web to support an answer.";
  }
  return "StudFlow could not find enough verified evidence in this material to support an answer.";
}

export function AIConversationMessage({
  message,
  precedingQuestion,
  pending = false,
  copied,
  flashcardSaved,
  flashcardSaving,
  searchAttributionHtml,
  onCopy,
  onSaveFlashcard,
  onFollowup,
  onOpenDocumentCitation,
}: {
  message: AIChatMessage;
  precedingQuestion?: string;
  pending?: boolean;
  copied: boolean;
  flashcardSaved: boolean;
  flashcardSaving: boolean;
  searchAttributionHtml?: string | null;
  onCopy: () => void;
  onSaveFlashcard: (question: string, answer: string) => void;
  onFollowup: (question: string) => void;
  onOpenDocumentCitation?: (
    citation: AIChatCitation,
    triggerElement: HTMLElement | null,
  ) => void;
}) {
  const isUser = message.role === "user";

  if (isUser) {
    return (
      <article className="ai-chat-user-row" aria-label="Your message">
        <div className="ai-chat-user-bubble">
          <div className="ai-chat-message-label"><User size={14} aria-hidden="true" /> You</div>
          <p>{message.content}</p>
          {message.selected_text ? (
            <details className="ai-chat-used-context">
              <summary>Used selected context</summary>
              <p>{message.selected_text}</p>
            </details>
          ) : null}
          {pending ? <span className="ai-chat-pending-label">Sending…</span> : null}
        </div>
      </article>
    );
  }

  const modeBadgeLabel =
    message.retrieval_mode === "web"
      ? "Web"
      : message.retrieval_mode === "hybrid"
        ? "Hybrid"
        : "Document";
  const tutorMeta = message.tutor_metadata;
  const isTutorTurn = message.interaction_mode === "tutor" || tutorMeta !== null;
  const isProbeTurn = tutorMeta?.stage === "probe";

  return (
    <article className="ai-chat-assistant-row" aria-label="StudFlow AI message">
      <div className="ai-chat-assistant-heading">
        <div className="ai-chat-assistant-identity">
          <span className="ai-chat-avatar" aria-hidden="true"><Bot size={16} /></span>
          <span>StudFlow AI</span>
          <span className="ai-chat-mode-pill">{modeBadgeLabel}</span>
          {isTutorTurn ? (
            <span className="ai-chat-tutor-pill">
              <BadgeSvgIcon size={11}>
                <path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" />
              </BadgeSvgIcon>
              {" "}Tutor
            </span>
          ) : null}
          {tutorMeta?.stage === "check" && tutorMeta.assessment === "correct" ? (
            <span className="ai-chat-assessment-pill ai-chat-assessment-correct">
              <CheckCircle2 size={12} aria-hidden="true" /> Correct
            </span>
          ) : null}
          {tutorMeta?.stage === "check" && tutorMeta.assessment === "partial" ? (
            <span className="ai-chat-assessment-pill ai-chat-assessment-partial">
              <BadgeSvgIcon size={12}>
                <circle cx="12" cy="12" r="10" />
                <line x1="12" x2="12" y1="8" y2="12" />
                <line x1="12" x2="12.01" y1="16" y2="16" />
              </BadgeSvgIcon>
              {" "}Partially right
            </span>
          ) : null}
          {tutorMeta?.stage === "check" && tutorMeta.assessment === "incorrect" ? (
            <span className="ai-chat-assessment-pill ai-chat-assessment-incorrect">
              <BadgeSvgIcon size={12}>
                <circle cx="12" cy="12" r="10" />
                <path d="m15 9-6 6" />
                <path d="m9 9 6 6" />
              </BadgeSvgIcon>
              {" "}Not quite
            </span>
          ) : null}
          {tutorMeta?.stage === "hint" ? (
            <span className="ai-chat-stage-pill ai-chat-stage-hint">
              <BadgeSvgIcon size={12}>
                <path d="M15 14c.2-1 .7-1.7 1.5-2.5 1-.9 1.5-2.2 1.5-3.5A6 6 0 0 0 6 8c0 1 .2 2.2 1.5 3.5.7.7 1.3 1.5 1.5 2.5" />
                <path d="M9 18h6" />
                <path d="M10 22h4" />
              </BadgeSvgIcon>
              {" "}Hint {tutorMeta.hint_level} of {tutorMeta.max_hints}
            </span>
          ) : null}
          {tutorMeta?.stage === "reveal" ? (
            <span className="ai-chat-stage-pill ai-chat-stage-reveal">
              <BadgeSvgIcon size={12}>
                <path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" />
                <circle cx="12" cy="12" r="3" />
              </BadgeSvgIcon>
              {" "}Answer revealed
            </span>
          ) : null}
        </div>
        <time className="ai-chat-timestamp" dateTime={message.created_at}>
          {new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(new Date(message.created_at))}
        </time>
      </div>
      <SafeMessageContent
        content={message.content}
        citations={message.citations}
        onOpenDocumentCitation={onOpenDocumentCitation}
      />
      {message.status === "INSUFFICIENT_EVIDENCE" ? (
        <p className="mt-3 rounded-xl border border-amber-500/25 bg-amber-500/10 px-3.5 py-2.5 text-sm text-amber-900 dark:text-amber-200" role="status">
          {insufficientEvidenceCopy(message.retrieval_mode, isTutorTurn ? "tutor" : "explain")}
        </p>
      ) : message.status === "OUT_OF_SCOPE" ? (
        <p className="mt-3 rounded-xl border border-border bg-muted px-3.5 py-2.5 text-sm text-muted-foreground" role="status">
          This question falls outside the selected material. Try asking about a topic contained in the document.
        </p>
      ) : null}
      <AIConversationSources
        citations={message.citations}
        searchAttributionHtml={searchAttributionHtml}
        onOpenDocumentCitation={onOpenDocumentCitation}
      />
      {message.status === "ANSWERED" && message.suggested_followups.length > 0 ? (
        <div className="ai-chat-followups-section">
          <p className="study-meta-label">Related follow-ups</p>
          <div className="ai-chat-followups" aria-label="Suggested follow-up questions">
            {message.suggested_followups.map((followup) => (
              <button key={followup} type="button" onClick={() => onFollowup(followup)}>
                <span>{followup}</span>
                <span className="ai-chat-followup-arrow" aria-hidden="true">→</span>
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <div className="ai-chat-message-actions">
        <Button type="button" variant="ghost" size="sm" onClick={onCopy}>
          {copied ? <Check size={14} /> : <Clipboard size={14} />}
          {copied ? "Copied" : "Copy"}
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={isProbeTurn || !precedingQuestion || flashcardSaving || flashcardSaved}
          title={
            isProbeTurn
              ? "Answer, request a hint, or reveal the answer before saving as a flashcard."
              : undefined
          }
          onClick={() =>
            !isProbeTurn && precedingQuestion && onSaveFlashcard(precedingQuestion, message.content)
          }
        >
          {flashcardSaved ? <Check size={14} /> : <Layers3 size={14} />}
          {flashcardSaving ? "Saving…" : flashcardSaved ? "Saved" : "Save as flashcard"}
        </Button>
      </div>
    </article>
  );
}
