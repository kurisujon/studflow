import { Bot, Check, Clipboard, Layers3, User } from "lucide-react";

import { AIConversationSources } from "@/components/study/AIConversationSources";
import { SafeMessageContent } from "@/components/study/SafeMessageContent";
import { Button } from "@/components/ui/button";
import type { AIChatCitation, AIChatMessage, AIRetrievalMode } from "@/types/ai-chat";

function insufficientEvidenceCopy(mode: AIRetrievalMode): string {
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

  return (
    <article className="ai-chat-assistant-row" aria-label="StudFlow AI message">
      <div className="ai-chat-assistant-heading">
        <div className="ai-chat-assistant-identity">
          <span className="ai-chat-avatar" aria-hidden="true"><Bot size={16} /></span>
          <span>StudFlow AI</span>
          <span className="ai-chat-mode-pill">{modeBadgeLabel}</span>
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
          {insufficientEvidenceCopy(message.retrieval_mode)}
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
          disabled={!precedingQuestion || flashcardSaving || flashcardSaved}
          onClick={() => precedingQuestion && onSaveFlashcard(precedingQuestion, message.content)}
        >
          {flashcardSaved ? <Check size={14} /> : <Layers3 size={14} />}
          {flashcardSaving ? "Saving…" : flashcardSaved ? "Saved" : "Save as flashcard"}
        </Button>
      </div>
    </article>
  );
}
