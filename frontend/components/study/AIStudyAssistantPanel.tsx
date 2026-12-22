"use client";

import {
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useAuth } from "@clerk/nextjs";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ChevronDown, ChevronUp, MessageSquarePlus, RefreshCw, Send, Square, Trash2 } from "lucide-react";

function PanelSvgIcon({
  size,
  className,
  children,
}: {
  size: number;
  className?: string;
  children: ReactNode;
}) {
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
      className={className}
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

function TutorSparklesIcon({ size }: { size: number }) {
  return (
    <PanelSvgIcon size={size}>
      <path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" />
    </PanelSvgIcon>
  );
}

function SourcesLockIcon({ size, className }: { size: number; className?: string }) {
  return (
    <PanelSvgIcon size={size} className={className}>
      <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
      <path d="M7 11V7a5 5 0 0 1 10 0v4" />
    </PanelSvgIcon>
  );
}

import { invalidateAppCache } from "@/app/actions/cache";
import { AIConversationMessage } from "@/components/study/AIConversationMessage";
import { SourcePassageDrawer } from "@/components/study/SourcePassageDrawer";
import { Button } from "@/components/ui/button";
import {
  AIChatAPIError,
  createAIConversation,
  deleteAIConversation,
  getAICapabilities,
  getAIConversationMessages,
  listAIConversations,
  sendAIConversationMessage,
} from "@/lib/api/ai-chat";
import { createFlashcard } from "@/lib/api/flashcards";
import type { AIToolMode, StudyAIContext } from "@/types/annotations";
import type {
  AIChatCitation,
  AIChatMessage,
  AICitationPassage,
  AIConversation,
  AIInteractionMode,
  AIRetrievalMode,
  AITutorAction,
  AITutorMetadata,
} from "@/types/ai-chat";

const QUICK_ACTIONS = [
  { label: "Simplify", question: "Explain this in simpler terms." },
  { label: "Define", question: "Define the main term clearly and explain how it is used." },
  { label: "Give an example", question: "Give me a clear practical example of this concept." },
] as const;

const TUTOR_QUICK_ACTIONS = [
  { label: "Quiz me on this", question: "Quiz me on the main idea from this document." },
  { label: "Walk me through a concept", question: "Walk me through a key concept from this document." },
  { label: "Test my understanding", question: "Test my understanding of this material." },
] as const;

const CONVERSATION_CHANGED_MESSAGE = "The conversation changed while the answer was generated. Please retry.";
const INDEX_PREPARING_MESSAGE = "The document search index is being prepared. Please retry shortly.";
const WEB_UNAVAILABLE_MESSAGE = "Web and hybrid retrieval are not available yet.";
const WEB_RATE_LIMITED_FALLBACK_MESSAGE = "Daily verified web search limit reached. Switch Sources to Document to continue studying, or try Web again tomorrow.";
const TUTOR_UNAVAILABLE_MESSAGE = "Tutor mode is not available yet.";
const TUTOR_DOCUMENT_ONLY_MESSAGE = "Tutor mode supports document retrieval only.";

function contextText(context: StudyAIContext): string | undefined {
  const selected = context.selectedText.trim();
  const note = context.noteContent?.trim();
  if (context.source === "general" || (!selected && !note)) return undefined;
  if (context.source === "note") {
    return [selected ? `Selected passage:\n${selected}` : "", note ? `Student note:\n${note}` : ""]
      .filter(Boolean)
      .join("\n\n")
      .slice(0, 8000);
  }
  return selected.slice(0, 8000) || undefined;
}

function contextLabel(context: StudyAIContext) {
  if (context.source === "note") return "Note context";
  if (context.source === "highlight") return "Highlighted passage";
  if (context.source === "underline") return "Underlined passage";
  return "Selected passage";
}

function mergeMessages(current: AIChatMessage[], incoming: AIChatMessage[]) {
  const byId = new Map<string, AIChatMessage>();
  for (const message of [...current, ...incoming]) byId.set(message.id, message);
  return [...byId.values()].sort((left, right) => left.sequence_number - right.sequence_number);
}

function initialQuestion(mode: AIToolMode, value?: string) {
  if (value?.trim()) return value;
  if (mode === "simplify") return QUICK_ACTIONS[0].question;
  if (mode === "define-term") return QUICK_ACTIONS[1].question;
  return "";
}

function conversationLabel(item: AIConversation, items: AIConversation[], index: number) {
  const base = item.title || `Study conversation ${items.length - index}`;
  const duplicates = items.filter((candidate) => candidate.title === item.title);
  const duplicateCount = duplicates.length;
  if (duplicateCount < 2) return base;
  const created = new Date(item.created_at);
  if (Number.isNaN(created.getTime())) return `${base} · ${items.length - index}`;
  const timestamp = new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(created);
  return `${base} · ${timestamp} · ${duplicates.findIndex((candidate) => candidate.id === item.id) + 1}/${duplicateCount}`;
}

export function AIStudyAssistantPanel({
  documentId,
  context,
  initialQuestion: suppliedQuestion,
  mode,
}: {
  documentId: string;
  context: StudyAIContext;
  initialQuestion?: string;
  mode: AIToolMode;
}) {
  const { getToken, isLoaded, isSignedIn } = useAuth();
  const [conversations, setConversations] = useState<AIConversation[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<AIChatMessage[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [draft, setDraft] = useState(() => initialQuestion(mode, suppliedQuestion));
  const [pendingContext, setPendingContext] = useState<StudyAIContext>(context);
  const [contextExpanded, setContextExpanded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [sending, setSending] = useState(false);
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [retryQuestion, setRetryQuestion] = useState<string | null>(null);
  const [retryAction, setRetryAction] = useState<AITutorAction>("auto");
  const [reconciliationRequired, setReconciliationRequired] = useState(false);
  const [showJump, setShowJump] = useState(false);
  const [copiedMessageId, setCopiedMessageId] = useState<string | null>(null);
  const [savingFlashcardId, setSavingFlashcardId] = useState<string | null>(null);
  const [savedFlashcardIds, setSavedFlashcardIds] = useState<Set<string>>(new Set());
  const [webGroundingEnabled, setWebGroundingEnabled] = useState(false);
  const [webGroundingDailyLimit, setWebGroundingDailyLimit] = useState(0);
  const [tutorModeEnabled, setTutorModeEnabled] = useState(false);
  const [interactionMode, setInteractionMode] = useState<AIInteractionMode>("explain");
  const [retrievalMode, setRetrievalMode] = useState<AIRetrievalMode>("document");
  const [searchAttributionByMessageId, setSearchAttributionByMessageId] = useState<Record<string, string>>({});
  const [threadMenuOpen, setThreadMenuOpen] = useState(false);
  const [sourceMenuOpen, setSourceMenuOpen] = useState(false);
  const [activeCitationEntry, setActiveCitationEntry] = useState<{
    citation: AIChatCitation;
    cachedPassage: AICitationPassage | null;
    documentId: string;
    conversationId: string | null;
  } | null>(null);
  const threadMenuRef = useRef<HTMLDivElement | null>(null);
  const sourceMenuRef = useRef<HTMLDivElement | null>(null);
  const citationTriggerRef = useRef<HTMLElement | null>(null);
  const passageCacheRef = useRef<Map<string, AICitationPassage>>(new Map());

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (threadMenuRef.current && !threadMenuRef.current.contains(event.target as Node)) {
        setThreadMenuOpen(false);
      }
      if (sourceMenuRef.current && !sourceMenuRef.current.contains(event.target as Node)) {
        setSourceMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const listRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const loadAbortRef = useRef<AbortController | null>(null);
  const sendAbortRef = useRef<AbortController | null>(null);
  const deleteAbortRef = useRef<AbortController | null>(null);
  const nearBottomRef = useRef(true);
  const requestIdRef = useRef(0);
  const incomingContextKey = JSON.stringify([
    context.source,
    context.selectedText,
    context.noteContent,
    mode,
    suppliedQuestion,
  ]);
  const [previousContextKey, setPreviousContextKey] = useState(incomingContextKey);

  if (previousContextKey !== incomingContextKey) {
    setPreviousContextKey(incomingContextKey);
    setPendingContext(context);
    setContextExpanded(false);
    const seeded = initialQuestion(mode, suppliedQuestion);
    if (seeded) setDraft(seeded);
  }

  const scrollToLatest = useCallback((behavior: ScrollBehavior = "smooth") => {
    const node = listRef.current;
    if (!node) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollTo({ top: node.scrollHeight, behavior: reduced ? "auto" : behavior });
    nearBottomRef.current = true;
    setShowJump(false);
  }, []);

  const loadConversation = useCallback(async (
    id: string,
    token: string,
    options?: { preserveScroll?: boolean; beforeSequence?: number; forceLatest?: boolean },
  ) => {
    loadAbortRef.current?.abort();
    const controller = new AbortController();
    loadAbortRef.current = controller;
    const node = listRef.current;
    const oldHeight = node?.scrollHeight ?? 0;
    const shouldScrollToLatest = options?.forceLatest || nearBottomRef.current;
    const page = await getAIConversationMessages(id, token, {
      beforeSequence: options?.beforeSequence,
      signal: controller.signal,
    });
    if (options?.beforeSequence) {
      setMessages((current) => mergeMessages(page.messages, current));
    } else {
      setMessages(page.messages);
    }
    setNextBefore(page.next_before_sequence);
    requestAnimationFrame(() => {
      const currentNode = listRef.current;
      if (!currentNode) return;
      if (options?.preserveScroll) currentNode.scrollTop += currentNode.scrollHeight - oldHeight;
      else if (shouldScrollToLatest) scrollToLatest("auto");
      else setShowJump(true);
    });
    return page.messages;
  }, [scrollToLatest]);

  const initialize = useEffectEvent(async (requestId: number, controller: AbortController) => {
    setLoading(true);
    setDeleting(false);
    setConfirmingDelete(false);
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable. Please sign in again.");
      const [capabilities, initialItems] = await Promise.all([
        getAICapabilities(token, controller.signal).catch((capError: unknown) => {
          if (capError instanceof Error && capError.name === "AbortError") throw capError;
          return {
            web_grounding_enabled: false,
            web_grounding_daily_limit: 0,
            tutor_mode_enabled: false,
          };
        }),
        listAIConversations(documentId, token, controller.signal),
      ]);
      if (requestIdRef.current !== requestId) return;
      setWebGroundingEnabled(capabilities.web_grounding_enabled);
      setWebGroundingDailyLimit(capabilities.web_grounding_daily_limit);
      setTutorModeEnabled(capabilities.tutor_mode_enabled);
      if (!capabilities.web_grounding_enabled) {
        setRetrievalMode("document");
      }
      if (!capabilities.tutor_mode_enabled) {
        setInteractionMode("explain");
      }
      let items = initialItems;
      if (requestIdRef.current !== requestId) return;
      if (items.length === 0) {
        const created = await createAIConversation(documentId, token, controller.signal);
        items = [created];
      }
      if (requestIdRef.current !== requestId) return;
      setConversations(items);
      setConversationId(items[0].id);
      await loadConversation(items[0].id, token, { forceLatest: true });
    } catch (loadError) {
      if (loadError instanceof Error && loadError.name === "AbortError") return;
      setError(loadError instanceof Error ? loadError.message : "Conversation could not be loaded.");
    } finally {
      if (requestIdRef.current === requestId) setLoading(false);
    }
  });

  useEffect(() => {
    passageCacheRef.current.clear();
  }, [documentId]);

  useEffect(() => {
    if (!isLoaded) return;
    if (!isSignedIn) {
      return;
    }
    const controller = new AbortController();
    const requestId = ++requestIdRef.current;
    void initialize(requestId, controller);
    return () => {
      controller.abort();
      loadAbortRef.current?.abort();
      sendAbortRef.current?.abort();
      deleteAbortRef.current?.abort();
    };
  }, [documentId, isLoaded, isSignedIn]);

  useEffect(() => {
    if (contextText(context)) requestAnimationFrame(() => composerRef.current?.focus());
  }, [context, incomingContextKey]);

  useEffect(() => {
    const textarea = composerRef.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(Math.max(textarea.scrollHeight, 52), 160)}px`;
  }, [draft]);

  async function reloadCurrent() {
    if (!conversationId || deleting || creating || sending || panelLoading) return;
    const targetConversationId = conversationId;
    const activeRequestId = requestIdRef.current;
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      if (requestIdRef.current !== activeRequestId) return;
      await loadConversation(targetConversationId, token);
      if (requestIdRef.current !== activeRequestId) return;
      setReconciliationRequired(false);
      setNotice(null);
    } catch (reloadError) {
      if (reloadError instanceof Error && reloadError.name === "AbortError") return;
      if (requestIdRef.current === activeRequestId) {
        setError(reloadError instanceof Error ? reloadError.message : "Conversation could not be reloaded.");
      }
    }
  }

  async function chooseConversation(id: string) {
    if (deleting || creating || sending || panelLoading) return;
    setConfirmingDelete(false);
    setConversationId(id);
    setPendingContext({ source: "general", selectedText: "" });
    setContextExpanded(false);
    setLoading(true);
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      await loadConversation(id, token, { forceLatest: true });
      setReconciliationRequired(false);
      setNotice(null);
    } catch (loadError) {
      if (!(loadError instanceof Error && loadError.name === "AbortError")) {
        setError(loadError instanceof Error ? loadError.message : "Conversation could not be loaded.");
      }
    } finally {
      setLoading(false);
    }
  }

  async function createNewChat() {
    if (creating || deleting) return;
    setConfirmingDelete(false);
    setCreating(true);
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      const created = await createAIConversation(documentId, token);
      setConversations((current) => [created, ...current]);
      setConversationId(created.id);
      setMessages([]);
      setNextBefore(null);
      setReconciliationRequired(false);
      setNotice(null);
      setPendingContext({ source: "general", selectedText: "" });
      setContextExpanded(false);
      setDraft(initialQuestion(mode, suppliedQuestion));
      requestAnimationFrame(() => composerRef.current?.focus());
    } catch (createError) {
      setError(createError instanceof Error ? createError.message : "A new conversation could not be created.");
    } finally {
      setCreating(false);
    }
  }

  async function deleteCurrentChat() {
    if (!conversationId || deleting || sending || creating || panelLoading) return;
    const targetId = conversationId;
    const activeRequestId = requestIdRef.current;
    const deleteController = new AbortController();
    deleteAbortRef.current?.abort();
    deleteAbortRef.current = deleteController;
    setDeleting(true);
    setError(null);
    loadAbortRef.current?.abort();
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      await deleteAIConversation(targetId, token, deleteController.signal);
      if (requestIdRef.current !== activeRequestId) return;
      loadAbortRef.current?.abort();
      setConfirmingDelete(false);
      setReconciliationRequired(false);
      setNotice(null);
      setError(null);
      setRetryQuestion(null);
      setRetryAction("auto");
      setPendingContext({ source: "general", selectedText: "" });
      setContextExpanded(false);

      const remaining = conversations.filter((item) => item.id !== targetId);
      setConversations(remaining);

      if (remaining.length > 0) {
        const nextConversationId = remaining[0].id;
        setConversationId(nextConversationId);
        setMessages([]);
        setNextBefore(null);
        try {
          await loadConversation(nextConversationId, token, { forceLatest: true });
        } catch (loadError) {
          if (
            requestIdRef.current === activeRequestId
            && !(loadError instanceof Error && loadError.name === "AbortError")
          ) {
            setError(loadError instanceof Error ? loadError.message : "Conversation could not be loaded.");
          }
        }
        if (requestIdRef.current === activeRequestId) {
          requestAnimationFrame(() => composerRef.current?.focus());
        }
      } else {
        setConversationId(null);
        setMessages([]);
        setNextBefore(null);
        try {
          const created = await createAIConversation(documentId, token, deleteController.signal);
          if (requestIdRef.current !== activeRequestId) return;
          loadAbortRef.current?.abort();
          setConversations([created]);
          setConversationId(created.id);
          setMessages([]);
          setNextBefore(null);
          setDraft(initialQuestion(mode, suppliedQuestion));
          requestAnimationFrame(() => composerRef.current?.focus());
        } catch (createError) {
          if (
            requestIdRef.current === activeRequestId
            && !(createError instanceof Error && createError.name === "AbortError")
          ) {
            setError(
              createError instanceof Error
                ? createError.message
                : "Session deleted, but a new conversation could not be started. Click New to continue.",
            );
            requestAnimationFrame(() => {
              document.getElementById(`ai-chat-new-${documentId}`)?.focus();
            });
          }
        }
      }
    } catch (deleteError) {
      if (
        requestIdRef.current === activeRequestId
        && !(deleteError instanceof Error && deleteError.name === "AbortError")
      ) {
        setError(deleteError instanceof Error ? deleteError.message : "Conversation could not be deleted.");
      }
    } finally {
      if (deleteAbortRef.current === deleteController) {
        deleteAbortRef.current = null;
      }
      setDeleting(false);
    }
  }

  const effectiveInteractionMode: AIInteractionMode = tutorModeEnabled ? interactionMode : "explain";
  const isTutorMode = effectiveInteractionMode === "tutor";
  const effectiveRetrievalMode: AIRetrievalMode = isTutorMode
    ? "document"
    : webGroundingEnabled
      ? retrievalMode
      : "document";

  const activeTutorMetadata: AITutorMetadata | null = (() => {
    for (let idx = messages.length - 1; idx >= 0; idx -= 1) {
      const candidate = messages[idx];
      if (candidate.id.startsWith("pending-")) continue;
      if (
        candidate.role === "assistant" &&
        candidate.interaction_mode === "tutor" &&
        candidate.tutor_metadata !== null
      ) {
        return candidate.tutor_metadata;
      }
    }
    return null;
  })();

  function handleInteractionModeChange(nextMode: AIInteractionMode) {
    if (!tutorModeEnabled && nextMode === "tutor") return;
    setInteractionMode(nextMode);
    setSourceMenuOpen(false);
    setError(null);
    setNotice(null);
    setRetryQuestion(null);
    setRetryAction("auto");
    if (nextMode === "tutor") {
      setRetrievalMode("document");
    }
  }

  async function submit(question: string, options?: { tutorAction?: AITutorAction }) {
    const normalized = question.trim();
    if (!normalized || !conversationId || sending || deleting || reconciliationRequired) return;
    setConfirmingDelete(false);
    const selected = contextText(pendingContext);
    const activeInteractionMode = effectiveInteractionMode;
    const requestedTutorAction: AITutorAction =
      activeInteractionMode === "tutor" ? (options?.tutorAction ?? "auto") : "auto";
    const activeMode = effectiveRetrievalMode;
    const optimisticId = `pending-${Date.now()}`;
    const optimistic: AIChatMessage = {
      id: optimisticId,
      conversation_id: conversationId,
      sequence_number: (messages.at(-1)?.sequence_number ?? 0) + 1,
      role: "user",
      content: normalized,
      selected_text: selected ?? null,
      retrieval_mode: activeMode,
      interaction_mode: activeInteractionMode,
      tutor_metadata: null,
      suggested_followups: [],
      citations: [],
      status: "ANSWERED",
      created_at: new Date().toISOString(),
    };
    setMessages((current) => [...current, optimistic]);
    setDraft("");
    setSending(true);
    setError(null);
    setNotice(null);
    setRetryQuestion(null);
    setRetryAction("auto");
    requestAnimationFrame(() => scrollToLatest());
    const controller = new AbortController();
    sendAbortRef.current = controller;

    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      const answer = await sendAIConversationMessage(
        conversationId,
        {
          question: normalized,
          ...(selected ? { selected_text: selected } : {}),
          retrieval_mode: activeMode,
          interaction_mode: activeInteractionMode,
          ...(activeInteractionMode === "tutor" ? { tutor_action: requestedTutorAction } : {}),
        },
        token,
        controller.signal,
      );
      if (answer.search_attribution_html) {
        const attributionHtml = answer.search_attribution_html;
        setSearchAttributionByMessageId((current) => ({
          ...current,
          [answer.message_id]: attributionHtml,
        }));
      }
      await loadConversation(conversationId, token, { forceLatest: true });
      setReconciliationRequired(false);
      setPendingContext({ source: "general", selectedText: "" });
      setConversations((current) => current.map((item) => item.id === conversationId ? { ...item, updated_at: new Date().toISOString() } : item));
      requestAnimationFrame(() => composerRef.current?.focus());
    } catch (sendError) {
      setMessages((current) => current.filter((item) => item.id !== optimisticId));
      setDraft(normalized);
      setRetryQuestion(normalized);
      setRetryAction(requestedTutorAction);
      if (sendError instanceof Error && sendError.name === "AbortError") {
        setReconciliationRequired(true);
        setNotice("Stopped waiting. This response may still finish on the server. Reload before sending again.");
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 429
      ) {
        setNotice(sendError.message || WEB_RATE_LIMITED_FALLBACK_MESSAGE);
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && sendError.message === TUTOR_UNAVAILABLE_MESSAGE
      ) {
        setTutorModeEnabled(false);
        setInteractionMode("explain");
        setRetryQuestion(null);
        setRetryAction("auto");
        setNotice("Tutor mode is not enabled right now. Switched back to Explain mode.");
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && sendError.message === TUTOR_DOCUMENT_ONLY_MESSAGE
      ) {
        setRetrievalMode("document");
        setNotice("Tutor mode uses Document retrieval only. Retrying uses Document.");
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && sendError.message === WEB_UNAVAILABLE_MESSAGE
      ) {
        setWebGroundingEnabled(false);
        setRetrievalMode("document");
        setNotice("Verified web sources are not enabled right now. Switched Sources back to Document.");
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && sendError.message === CONVERSATION_CHANGED_MESSAGE
      ) {
        setReconciliationRequired(true);
        setNotice("The conversation changed while the answer was generated. Canonical history has been reloaded; retry when ready.");
        try {
          const token = await getToken({ skipCache: true });
          if (token) {
            await loadConversation(conversationId, token);
            setReconciliationRequired(false);
          }
        } catch {
          setError("The conversation changed and could not be reloaded.");
        }
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && sendError.message === INDEX_PREPARING_MESSAGE
      ) {
        setNotice(sendError.message);
      } else if (
        sendError instanceof AIChatAPIError
        && sendError.status === 409
        && activeInteractionMode === "tutor"
      ) {
        setRetryQuestion(null);
        setRetryAction("auto");
        setNotice(sendError.message || "That tutor action is no longer available. Reload to sync your session.");
      } else {
        setError(sendError instanceof Error ? sendError.message : "StudFlow AI could not answer right now.");
      }
    } finally {
      sendAbortRef.current = null;
      setSending(false);
    }
  }

  async function loadEarlier() {
    if (!conversationId || !nextBefore || loadingEarlier || deleting || creating || panelLoading) return;
    setLoadingEarlier(true);
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      await loadConversation(conversationId, token, { beforeSequence: nextBefore, preserveScroll: true });
    } catch (olderError) {
      if (!(olderError instanceof Error && olderError.name === "AbortError")) {
        setError(olderError instanceof Error ? olderError.message : "Earlier messages could not be loaded.");
      }
    } finally {
      setLoadingEarlier(false);
    }
  }

  function stopWaiting() {
    sendAbortRef.current?.abort();
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submit(draft);
    }
  }

  async function copyMessage(message: AIChatMessage) {
    await navigator.clipboard.writeText(message.content);
    setCopiedMessageId(message.id);
    window.setTimeout(() => setCopiedMessageId(null), 1500);
  }

  async function saveFlashcard(message: AIChatMessage, question: string, answer: string) {
    setSavingFlashcardId(message.id);
    setError(null);
    try {
      const token = await getToken({ skipCache: true });
      if (!token) throw new Error("Your session is unavailable.");
      await createFlashcard(documentId, { front: question, back: answer }, token);
      setSavedFlashcardIds((current) => new Set(current).add(message.id));
      void invalidateAppCache().catch(() => undefined);
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : "Flashcard could not be saved.");
    } finally {
      setSavingFlashcardId(null);
    }
  }

  const setCachedPassage = useCallback((citationId: string, passage: AICitationPassage) => {
    passageCacheRef.current.set(citationId, passage);
  }, []);

  const handleOpenDocumentCitation = useCallback(
    (citation: AIChatCitation, triggerElement: HTMLElement | null) => {
      if (citation.source_type !== "document") return;
      citationTriggerRef.current = triggerElement;
      setActiveCitationEntry({
        citation,
        cachedPassage: passageCacheRef.current.get(citation.id) ?? null,
        documentId,
        conversationId,
      });
    },
    [conversationId, documentId],
  );

  const handleClosePassageDrawer = useCallback(() => {
    setActiveCitationEntry(null);
  }, []);

  const activeScopeMatches =
    activeCitationEntry !== null &&
    activeCitationEntry.documentId === documentId &&
    activeCitationEntry.conversationId === conversationId;
  const activeCitation = activeScopeMatches ? activeCitationEntry.citation : null;
  const activeInitialPassage = activeScopeMatches
    ? activeCitationEntry.cachedPassage
    : null;

  const selectedContext = contextText(pendingContext);
  const panelLoading = !isLoaded || (Boolean(isSignedIn) && loading);
  const visibleError = isLoaded && !isSignedIn ? "Sign in to use StudFlow AI." : error;

  const activeConversation = conversations.find((c) => c.id === conversationId);
  const activeConversationIndex = activeConversation ? conversations.indexOf(activeConversation) : -1;
  const currentConversationLabel = activeConversation
    ? conversationLabel(activeConversation, conversations, activeConversationIndex)
    : conversations.length > 0
      ? "Select conversation"
      : "No conversations";

  return (
    <div className="ai-chat-shell">
      <header className="ai-chat-header flex flex-wrap items-center justify-between gap-1.5 py-1.5 px-0.5">
        {/* Custom Conversation Thread Dropdown */}
        <div ref={threadMenuRef} className="relative flex-1 min-w-[130px]">
          <button
            type="button"
            id={`ai-conversation-${documentId}`}
            onClick={() => {
              setThreadMenuOpen((prev) => !prev);
              setSourceMenuOpen(false);
            }}
            disabled={panelLoading || sending || creating || deleting || conversations.length === 0}
            aria-haspopup="listbox"
            aria-expanded={threadMenuOpen}
            className="flex w-full items-center justify-between gap-1.5 rounded-lg border border-border/80 bg-muted/40 px-2.5 py-1.5 text-[11.5px] font-semibold text-foreground transition-all hover:bg-muted/70 hover:border-border disabled:opacity-50"
            title={currentConversationLabel}
          >
            <span className="truncate text-left font-medium">
              {currentConversationLabel}
            </span>
            <ChevronDown
              size={12}
              className={`shrink-0 text-muted-foreground transition-transform duration-200 ${
                threadMenuOpen ? "rotate-180 text-foreground" : ""
              }`}
            />
          </button>

          <AnimatePresence>
            {threadMenuOpen && (
              <motion.div
                initial={{ opacity: 0, y: -4, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.98 }}
                transition={{ duration: 0.14 }}
                role="listbox"
                aria-label="Select conversation thread"
                className="absolute left-0 top-[calc(100%+4px)] z-50 max-h-60 w-full min-w-[210px] max-w-[320px] overflow-y-auto rounded-xl border border-border bg-popover/95 p-1 shadow-xl backdrop-blur-md"
              >
                {conversations.map((item, index) => {
                  const isSelected = item.id === conversationId;
                  const label = conversationLabel(item, conversations, index);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onClick={() => {
                        setThreadMenuOpen(false);
                        void chooseConversation(item.id);
                      }}
                      className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs text-left transition-colors ${
                        isSelected
                          ? "bg-primary/10 text-primary font-semibold"
                          : "text-foreground hover:bg-muted/80"
                      }`}
                    >
                      <span className="truncate">{label}</span>
                      {isSelected && <Check size={13} className="shrink-0 text-primary" />}
                    </button>
                  );
                })}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Explain / Tutor Segmented Toggle (only when tutor_mode_enabled) */}
        {tutorModeEnabled ? (
          <div
            className="ai-chat-mode-toggle shrink-0"
            role="group"
            aria-label="Interaction mode"
          >
            <button
              type="button"
              className="ai-chat-mode-toggle-btn"
              data-mode="explain"
              data-active={!isTutorMode}
              aria-pressed={!isTutorMode}
              disabled={panelLoading || sending || creating || deleting}
              onClick={() => handleInteractionModeChange("explain")}
            >
              Explain
            </button>
            <button
              type="button"
              className="ai-chat-mode-toggle-btn"
              data-mode="tutor"
              data-active={isTutorMode}
              aria-pressed={isTutorMode}
              disabled={panelLoading || sending || creating || deleting}
              onClick={() => handleInteractionModeChange("tutor")}
            >
              <TutorSparklesIcon size={11} />
              Tutor
            </button>
          </div>
        ) : null}

        {/* Custom Sources Dropdown */}
        <div ref={sourceMenuRef} className="relative shrink-0">
          <button
            type="button"
            id={`ai-retrieval-mode-${documentId}`}
            onClick={() => {
              if (isTutorMode) return;
              setSourceMenuOpen((prev) => !prev);
              setThreadMenuOpen(false);
            }}
            disabled={panelLoading || sending || creating || deleting || isTutorMode}
            aria-haspopup="listbox"
            aria-expanded={isTutorMode ? false : sourceMenuOpen}
            aria-describedby={`ai-retrieval-mode-help-${documentId}`}
            title={isTutorMode ? "Document only in Tutor mode" : undefined}
            data-locked={isTutorMode ? "true" : "false"}
            className="flex items-center gap-1.5 rounded-lg border border-border/80 bg-muted/40 px-2.5 py-1.5 text-[11.5px] font-semibold text-foreground transition-all hover:bg-muted/70 hover:border-border disabled:opacity-50"
          >
            {isTutorMode ? (
              <SourcesLockIcon size={11} className="shrink-0 text-violet-600 dark:text-violet-300" />
            ) : null}
            <span className="capitalize">{effectiveRetrievalMode}</span>
            {!isTutorMode ? (
              <ChevronDown
                size={12}
                className={`shrink-0 text-muted-foreground transition-transform duration-200 ${
                  sourceMenuOpen ? "rotate-180 text-foreground" : ""
                }`}
              />
            ) : null}
          </button>
          <span id={`ai-retrieval-mode-help-${documentId}`} className="sr-only">
            {isTutorMode
              ? "Document only in Tutor mode. Switch to Explain mode to choose Web or Hybrid sources."
              : webGroundingEnabled
                ? `Selected source mode: ${effectiveRetrievalMode}. Web and hybrid searches are limited to ${webGroundingDailyLimit} per day and never send your document text.`
                : "Document is selected. Web and hybrid sources are disabled until verified web grounding is available."}
          </span>

          <AnimatePresence>
            {sourceMenuOpen && (
              <motion.div
                initial={{ opacity: 0, y: -4, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, y: -4, scale: 0.98 }}
                transition={{ duration: 0.14 }}
                role="listbox"
                aria-label="Select source retrieval mode"
                className="absolute right-0 top-[calc(100%+4px)] z-50 min-w-[170px] rounded-xl border border-border bg-popover/95 p-1 shadow-xl backdrop-blur-md"
              >
                <button
                  type="button"
                  role="option"
                  aria-selected={effectiveRetrievalMode === "document"}
                  onClick={() => {
                    setRetrievalMode("document");
                    setSourceMenuOpen(false);
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs text-left transition-colors ${
                    effectiveRetrievalMode === "document"
                      ? "bg-primary/10 text-primary font-semibold"
                      : "text-foreground hover:bg-muted/80"
                  }`}
                >
                  <span>Document</span>
                  {effectiveRetrievalMode === "document" && <Check size={13} className="shrink-0 text-primary" />}
                </button>
                <button
                  type="button"
                  role="option"
                  aria-selected={effectiveRetrievalMode === "web"}
                  disabled={!webGroundingEnabled}
                  onClick={() => {
                    if (webGroundingEnabled) {
                      setRetrievalMode("web");
                      setSourceMenuOpen(false);
                    }
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs text-left transition-colors ${
                    effectiveRetrievalMode === "web"
                      ? "bg-primary/10 text-primary font-semibold"
                      : "text-foreground hover:bg-muted/80 disabled:opacity-40 disabled:hover:bg-transparent"
                  }`}
                >
                  <span>Web (verified)</span>
                  {effectiveRetrievalMode === "web" && <Check size={13} className="shrink-0 text-primary" />}
                </button>
                <button
                  type="button"
                  role="option"
                  aria-selected={effectiveRetrievalMode === "hybrid"}
                  disabled={!webGroundingEnabled}
                  onClick={() => {
                    if (webGroundingEnabled) {
                      setRetrievalMode("hybrid");
                      setSourceMenuOpen(false);
                    }
                  }}
                  className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs text-left transition-colors ${
                    effectiveRetrievalMode === "hybrid"
                      ? "bg-primary/10 text-primary font-semibold"
                      : "text-foreground hover:bg-muted/80 disabled:opacity-40 disabled:hover:bg-transparent"
                  }`}
                >
                  <span>Hybrid (doc + web)</span>
                  {effectiveRetrievalMode === "hybrid" && <Check size={13} className="shrink-0 text-primary" />}
                </button>
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Action Buttons: New & Delete */}
        <div className="flex items-center gap-1 shrink-0">
          <Button
            id={`ai-chat-new-${documentId}`}
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void createNewChat()}
            disabled={panelLoading || creating || sending || deleting}
            className="h-7 px-2 text-xs font-semibold gap-1"
          >
            <MessageSquarePlus size={13} /> {creating ? "Creating…" : "New"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label="Delete current conversation"
            aria-expanded={confirmingDelete}
            title="Delete current conversation"
            onClick={() => setConfirmingDelete((current) => !current)}
            disabled={panelLoading || sending || creating || deleting || !conversationId}
            className="size-7 p-0 text-muted-foreground hover:text-destructive"
          >
            <Trash2 size={13} />
          </Button>
        </div>
      </header>

      {isTutorMode ? (
        <p className="ai-chat-sources-locked-note" role="note">
          <SourcesLockIcon size={11} />
          <span>Document only in Tutor mode</span>
        </p>
      ) : null}

      {confirmingDelete && conversationId ? (
        <section className="ai-chat-delete-banner" role="region" aria-label="Confirm conversation deletion">
          <p>
            Delete this chat session from your list? StudFlow AI will still remember what you discussed.
          </p>
          <div className="ai-chat-delete-actions">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={deleting}
              onClick={() => setConfirmingDelete(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              disabled={deleting}
              onClick={() => void deleteCurrentChat()}
            >
              {deleting ? "Deleting…" : "Delete session"}
            </Button>
          </div>
        </section>
      ) : null}

      {selectedContext ? (
        <section className="ai-chat-context-banner" aria-label="Pending study context">
          <div>
            <p className="study-meta-label">{contextLabel(pendingContext)}</p>
            <p className={contextExpanded ? "" : "ai-chat-context-preview"}>{selectedContext}</p>
          </div>
          <div className="ai-chat-context-actions">
            <Button type="button" variant="ghost" size="sm" disabled={deleting} onClick={() => setContextExpanded((value) => !value)}>
              {contextExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
              {contextExpanded ? "Collapse" : "Expand"}
            </Button>
            <Button type="button" variant="ghost" size="sm" disabled={deleting} onClick={() => setPendingContext({ source: "general", selectedText: "" })}>Clear</Button>
          </div>
        </section>
      ) : null}

      <div
        ref={listRef}
        className="ai-chat-message-list"
        onScroll={(event) => {
          const node = event.currentTarget;
          const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 96;
          nearBottomRef.current = nearBottom;
          if (nearBottom) setShowJump(false);
        }}
        aria-live="polite"
        aria-busy={panelLoading || sending}
      >
        {nextBefore ? (
          <Button type="button" variant="ghost" size="sm" onClick={() => void loadEarlier()} disabled={loadingEarlier || deleting} className="ai-chat-load-earlier">
            {loadingEarlier ? "Loading…" : "Load earlier messages"}
          </Button>
        ) : null}
        {panelLoading ? <div className="ai-chat-empty" role="status">Loading your conversation…</div> : null}
        {!panelLoading && messages.length === 0 ? (
          <div className="ai-chat-empty">
            <span className="ai-chat-empty-icon" aria-hidden="true">
              {isTutorMode ? <TutorSparklesIcon size={18} /> : "✦"}
            </span>
            <h4>{isTutorMode ? "Practice with Socratic Tutor" : "Learn with your document"}</h4>
            <p>
              {isTutorMode
                ? "Test your understanding step-by-step. StudFlow guides you with hints grounded in verified citations without giving the answer away."
                : "Ask about the material or request a general explanation, formula, or worked example. Document claims include verified citations."}
            </p>
          </div>
        ) : null}
        {messages.map((message, index) => {
          const preceding = message.role === "assistant" ? [...messages.slice(0, index)].reverse().find((item) => item.role === "user" && !item.id.startsWith("pending-")) : undefined;
          return (
            <AIConversationMessage
              key={message.id}
              message={message}
              precedingQuestion={preceding?.content}
              pending={message.id.startsWith("pending-")}
              copied={copiedMessageId === message.id}
              flashcardSaved={savedFlashcardIds.has(message.id)}
              flashcardSaving={savingFlashcardId === message.id}
              searchAttributionHtml={searchAttributionByMessageId[message.id] ?? null}
              onCopy={() => void copyMessage(message)}
              onSaveFlashcard={(question, answer) => void saveFlashcard(message, question, answer)}
              onFollowup={(question) => void submit(question)}
              onOpenDocumentCitation={handleOpenDocumentCitation}
            />
          );
        })}
        {sending ? (
          <div className="ai-chat-thinking" role="status">
            <span aria-hidden="true" />
            {isTutorMode
              ? "StudFlow Tutor is reviewing your step…"
              : "StudFlow is preparing an evidence-aware explanation…"}
          </div>
        ) : null}
      </div>

      {showJump ? <Button type="button" variant="outline" size="sm" className="ai-chat-jump" onClick={() => scrollToLatest()}>Jump to latest</Button> : null}
      <footer className="ai-chat-composer-shell">
        {notice ? (
          <div className="ai-chat-notice" role="status">
            <span>{notice}</span>
            <div>
              <Button type="button" variant="ghost" size="sm" disabled={panelLoading || sending || creating || deleting || !conversationId} onClick={() => void reloadCurrent()}><RefreshCw size={14} /> Reload</Button>
              {retryQuestion && !reconciliationRequired ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={panelLoading || sending || creating || deleting || !conversationId}
                  onClick={() => void submit(retryQuestion, { tutorAction: retryAction })}
                >
                  Retry
                </Button>
              ) : null}
            </div>
          </div>
        ) : null}
        {visibleError ? <div className="ai-chat-error" role="alert">{visibleError}</div> : null}
        {isTutorMode && activeTutorMetadata ? (
          <div className="ai-chat-tutor-actions" role="group" aria-label="Tutor actions">
            {activeTutorMetadata.allow_hint ? (
              <button
                type="button"
                className="ai-chat-tutor-action-chip ai-chat-tutor-action-hint"
                disabled={sending || deleting || reconciliationRequired || !conversationId}
                onClick={() => void submit("I need a hint.", { tutorAction: "hint" })}
              >
                Need a hint ({activeTutorMetadata.hint_level}/{activeTutorMetadata.max_hints})
              </button>
            ) : null}
            {activeTutorMetadata.allow_reveal ? (
              <button
                type="button"
                className="ai-chat-tutor-action-chip ai-chat-tutor-action-reveal"
                disabled={sending || deleting || reconciliationRequired || !conversationId}
                onClick={() => void submit("Please reveal the answer.", { tutorAction: "reveal" })}
              >
                Show answer
              </button>
            ) : null}
            {activeTutorMetadata.allow_new_question ? (
              <button
                type="button"
                className="ai-chat-tutor-action-chip ai-chat-tutor-action-next"
                disabled={sending || deleting || reconciliationRequired || !conversationId}
                onClick={() => void submit("Ask me a new question from this document.", { tutorAction: "new_question" })}
              >
                Next question
              </button>
            ) : null}
          </div>
        ) : null}
        <div className="ai-chat-quick-actions" aria-label="Quick prompts">
          {(isTutorMode ? TUTOR_QUICK_ACTIONS : QUICK_ACTIONS).map((action) => (
            <button
              key={action.label}
              type="button"
              disabled={sending || deleting || reconciliationRequired || !conversationId}
              onClick={() => void submit(action.question)}
            >
              {action.label}
            </button>
          ))}
        </div>
        <label htmlFor={`ai-chat-composer-${documentId}`} className="sr-only">
          {isTutorMode ? "Answer the tutor or ask a study question" : "Ask a study question or follow-up"}
        </label>
        <div className="ai-chat-composer" data-mode={effectiveInteractionMode}>
          <textarea
            ref={composerRef}
            id={`ai-chat-composer-${documentId}`}
            value={draft}
            maxLength={4000}
            rows={2}
            placeholder={
              isTutorMode
                ? activeTutorMetadata
                  ? "Type your answer or thinking…"
                  : "Ask Tutor to quiz you on this document…"
                : "Ask a follow-up…"
            }
            disabled={!conversationId || panelLoading || deleting}
            onChange={(event) => {
              setDraft(event.target.value);
              setRetryQuestion(null);
              setRetryAction("auto");
            }}
            onKeyDown={handleComposerKeyDown}
          />
          <div className="ai-chat-composer-bar">
            <span className="ai-chat-composer-help">Enter to send · Shift+Enter for a new line</span>
            <div className="ai-chat-composer-controls">
              {sending ? (
                <Button type="button" variant="outline" size="icon" onClick={stopWaiting} aria-label="Stop waiting for this response"><Square size={14} /></Button>
              ) : (
                <Button type="button" size="icon" onClick={() => void submit(draft)} disabled={!conversationId || deleting || reconciliationRequired || !draft.trim()} aria-label="Send message"><Send size={16} /></Button>
              )}
            </div>
          </div>
        </div>
      </footer>
      <SourcePassageDrawer
        citation={activeCitation}
        initialPassage={activeInitialPassage}
        getToken={getToken}
        setCachedPassage={setCachedPassage}
        triggerElementRef={citationTriggerRef}
        onClose={handleClosePassageDrawer}
      />
    </div>
  );
}
