import { API_BASE_URL, readAPIErrorDetail } from "@/lib/api";
import type {
  AICapabilities,
  AIChatAnswer,
  AIChatCitation,
  AIChatMessage,
  AIChatAnswerStatus,
  AICitationPassage,
  AIConversation,
  AIInteractionMode,
  AIMessagePage,
  AITutorAction,
  AITutorAssessment,
  AITutorMetadata,
  AITutorStage,
} from "@/types/ai-chat";

export class AIChatAPIError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "AIChatAPIError";
  }
}

function headers(token: string | null): HeadersInit {
  return {
    "Content-Type": "application/json",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

async function request(path: string, token: string | null, init?: RequestInit) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { ...headers(token), ...init?.headers },
  });
  if (!response.ok) {
    throw new AIChatAPIError(await readAPIErrorDetail(response), response.status);
  }
  return response;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function string(value: unknown, field: string): string {
  if (typeof value !== "string") throw new Error(`Invalid AI chat ${field}.`);
  return value;
}

function nullableString(value: unknown, field: string): string | null {
  if (value === null || value === undefined) return null;
  return string(value, field);
}

function number(value: unknown, field: string): number {
  if (typeof value !== "number" || Number.isNaN(value)) {
    throw new Error(`Invalid AI chat ${field}.`);
  }
  return value;
}

function boolean(value: unknown, field: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`Invalid AI chat ${field}.`);
  }
  return value;
}

function nullableNumber(value: unknown, field: string): number | null {
  if (value === null || value === undefined) return null;
  return number(value, field);
}

export function sanitizeExternalHttpsUrl(rawUrl: string | null): string | null {
  if (!rawUrl) return null;
  const trimmed = rawUrl.trim();
  if (!trimmed || trimmed.length > 2048) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:") return null;
    if (parsed.username || parsed.password) return null;
    if (!parsed.hostname) return null;
    if (parsed.port && parsed.port !== "443") return null;
    return parsed.toString();
  } catch {
    return null;
  }
}

export function extractCitationDomain(rawUrl: string | null): string | null {
  const safeUrl = sanitizeExternalHttpsUrl(rawUrl);
  if (!safeUrl) return null;
  try {
    const hostname = new URL(safeUrl).hostname.toLowerCase();
    return hostname.replace(/^www\./, "") || hostname;
  } catch {
    return null;
  }
}


function chatStatus(value: unknown): AIChatAnswerStatus {
  if (
    value === "ANSWERED" ||
    value === "PARTIALLY_ANSWERED" ||
    value === "INSUFFICIENT_EVIDENCE" ||
    value === "OUT_OF_SCOPE" ||
    value === "FAILED"
  ) {
    return value;
  }
  throw new Error(`Invalid AI chat status: ${value}`);
}

function interactionMode(value: unknown): AIInteractionMode {
  if (value === undefined) return "explain";
  if (value === "explain" || value === "tutor") return value;
  throw new Error("Invalid AI interaction mode.");
}

function tutorStage(value: unknown): AITutorStage {
  if (value === "probe" || value === "check" || value === "hint" || value === "reveal") {
    return value;
  }
  throw new Error("Invalid AI tutor stage.");
}

function tutorAssessment(value: unknown): AITutorAssessment | null {
  if (value === undefined || value === null) return null;
  if (value === "correct" || value === "partial" || value === "incorrect") {
    return value;
  }
  throw new Error("Invalid AI tutor assessment.");
}

function tutorMetadata(value: unknown): AITutorMetadata | null {
  if (value === undefined || value === null) return null;
  if (!isObject(value)) {
    throw new Error("Invalid AI tutor metadata.");
  }
  const hintLevel = number(value.hint_level, "tutor hint_level");
  const maxHints = number(value.max_hints, "tutor max_hints");
  if (!Number.isInteger(hintLevel) || hintLevel < 0 || hintLevel > 3) {
    throw new Error("Invalid AI tutor hint_level.");
  }
  if (!Number.isInteger(maxHints) || maxHints < 1 || maxHints > 3) {
    throw new Error("Invalid AI tutor max_hints.");
  }
  const targetConcept = string(value.target_concept, "tutor target_concept").trim();
  if (!targetConcept) {
    throw new Error("Invalid AI tutor target_concept.");
  }
  return {
    stage: tutorStage(value.stage),
    hint_level: hintLevel,
    max_hints: maxHints,
    assessment: tutorAssessment(value.assessment),
    target_concept: targetConcept,
    allow_hint: boolean(value.allow_hint, "tutor allow_hint"),
    allow_reveal: boolean(value.allow_reveal, "tutor allow_reveal"),
    allow_new_question: boolean(value.allow_new_question, "tutor allow_new_question"),
  };
}

function conversation(value: unknown): AIConversation {
  if (!isObject(value)) throw new Error("Invalid AI conversation response.");
  return {
    id: string(value.id, "conversation id"),
    document_id: nullableString(value.document_id, "document id"),
    title: nullableString(value.title, "conversation title"),
    created_at: string(value.created_at, "created timestamp"),
    updated_at: string(value.updated_at, "updated timestamp"),
  };
}

function citation(value: unknown): AIChatCitation {
  if (!isObject(value) || typeof value.index !== "number") {
    throw new Error("Invalid AI citation response.");
  }
  if (value.source_type !== "document" && value.source_type !== "web") {
    throw new Error("Invalid AI citation source.");
  }
  const rawUrl = nullableString(value.url, "citation URL");
  return {
    id: string(value.id, "citation id"),
    index: value.index,
    source_type: value.source_type,
    title: string(value.title, "citation title"),
    url: value.source_type === "web" ? sanitizeExternalHttpsUrl(rawUrl) : null,
    document_id: nullableString(value.document_id, "citation document id"),
    chunk_id: nullableString(value.chunk_id, "citation chunk id"),
    page_number: value.page_number === null ? null : Number(value.page_number),
    excerpt: nullableString(value.excerpt, "citation excerpt"),
    quote: nullableString(value.quote ?? null, "citation quote"),
    quote_start: nullableNumber(value.quote_start, "citation quote start"),
    quote_end: nullableNumber(value.quote_end, "citation quote end"),
  };
}

function message(value: unknown): AIChatMessage {
  if (!isObject(value) || typeof value.sequence_number !== "number") {
    throw new Error("Invalid AI message response.");
  }
  if (value.role !== "user" && value.role !== "assistant" && value.role !== "system") {
    throw new Error("Invalid AI message role.");
  }
  if (value.retrieval_mode !== "document" && value.retrieval_mode !== "web" && value.retrieval_mode !== "hybrid") {
    throw new Error("Invalid AI retrieval mode.");
  }
  if (!Array.isArray(value.citations) || !Array.isArray(value.suggested_followups)) {
    throw new Error("Invalid AI message collections.");
  }
  return {
    id: string(value.id, "message id"),
    conversation_id: string(value.conversation_id, "message conversation id"),
    sequence_number: value.sequence_number,
    role: value.role,
    content: string(value.content, "message content"),
    selected_text: nullableString(value.selected_text, "selected text"),
    retrieval_mode: value.retrieval_mode,
    interaction_mode: interactionMode(value.interaction_mode),
    tutor_metadata: tutorMetadata(value.tutor_metadata),
    suggested_followups: value.suggested_followups.map((item) => string(item, "follow-up")),
    citations: value.citations.map(citation),
    status: chatStatus(value.status),
    created_at: string(value.created_at, "message timestamp"),
  };
}

export async function listAIConversations(
  documentId: string,
  token: string | null,
  signal?: AbortSignal,
) {
  const response = await request(
    `/api/ai/conversations?document_id=${encodeURIComponent(documentId)}`,
    token,
    { signal },
  );
  const payload: unknown = await response.json();
  if (!isObject(payload) || !Array.isArray(payload.conversations)) {
    throw new Error("Invalid AI conversation list.");
  }
  return payload.conversations.map(conversation);
}

export async function createAIConversation(
  documentId: string,
  token: string | null,
  signal?: AbortSignal,
) {
  const response = await request("/api/ai/conversations", token, {
    method: "POST",
    signal,
    body: JSON.stringify({ document_id: documentId }),
  });
  return conversation(await response.json());
}

export async function deleteAIConversation(
  conversationId: string,
  token: string | null,
  signal?: AbortSignal,
): Promise<void> {
  await request(`/api/ai/conversations/${encodeURIComponent(conversationId)}`, token, {
    method: "DELETE",
    signal,
  });
}

export async function getAIConversationMessages(
  conversationId: string,
  token: string | null,
  options?: { beforeSequence?: number; signal?: AbortSignal },
): Promise<AIMessagePage> {
  const params = new URLSearchParams({ limit: "50" });
  if (options?.beforeSequence) params.set("before_sequence", String(options.beforeSequence));
  const response = await request(
    `/api/ai/conversations/${conversationId}/messages?${params}`,
    token,
    { signal: options?.signal },
  );
  const payload: unknown = await response.json();
  if (!isObject(payload) || !Array.isArray(payload.messages)) {
    throw new Error("Invalid AI message history.");
  }
  return {
    conversation: conversation(payload.conversation),
    messages: payload.messages.map(message),
    next_before_sequence:
      payload.next_before_sequence === null ? null : Number(payload.next_before_sequence),
  };
}

export async function getAICapabilities(
  token: string | null,
  signal?: AbortSignal,
): Promise<AICapabilities> {
  const response = await request("/api/ai/capabilities", token, { signal });
  const payload: unknown = await response.json();
  if (
    !isObject(payload) ||
    typeof payload.web_grounding_enabled !== "boolean" ||
    typeof payload.web_grounding_daily_limit !== "number" ||
    (payload.tutor_mode_enabled !== undefined && typeof payload.tutor_mode_enabled !== "boolean")
  ) {
    throw new Error("Invalid AI capabilities response.");
  }
  return {
    web_grounding_enabled: payload.web_grounding_enabled,
    web_grounding_daily_limit: payload.web_grounding_daily_limit,
    tutor_mode_enabled: payload.tutor_mode_enabled ?? false,
  };
}

export async function sendAIConversationMessage(
  conversationId: string,
  payload: {
    question: string;
    selected_text?: string;
    retrieval_mode?: "document" | "web" | "hybrid";
    interaction_mode?: AIInteractionMode;
    tutor_action?: AITutorAction;
  },
  token: string | null,
  signal?: AbortSignal,
): Promise<AIChatAnswer> {
  const requestBody: {
    question: string;
    selected_text?: string;
    retrieval_mode?: "document" | "web" | "hybrid";
    interaction_mode?: AIInteractionMode;
    tutor_action?: AITutorAction;
  } = {
    question: payload.question,
    ...(payload.selected_text ? { selected_text: payload.selected_text } : {}),
    ...(payload.retrieval_mode ? { retrieval_mode: payload.retrieval_mode } : {}),
    ...(payload.interaction_mode ? { interaction_mode: payload.interaction_mode } : {}),
  };
  if (payload.interaction_mode === "tutor" && payload.tutor_action) {
    requestBody.tutor_action = payload.tutor_action;
  }
  const response = await request(`/api/ai/conversations/${conversationId}/messages`, token, {
    method: "POST",
    signal,
    body: JSON.stringify(requestBody),
  });
  const value: unknown = await response.json();
  if (!isObject(value) || !Array.isArray(value.citations) || !Array.isArray(value.suggested_followups)) {
    throw new Error("Invalid AI answer response.");
  }
  return {
    conversation_id: string(value.conversation_id, "answer conversation id"),
    message_id: string(value.message_id, "answer message id"),
    answer_markdown: string(value.answer_markdown, "answer content"),
    citations: value.citations.map(citation),
    status: chatStatus(value.status),
    interaction_mode: interactionMode(value.interaction_mode),
    tutor_metadata: tutorMetadata(value.tutor_metadata),
    suggested_followups: value.suggested_followups.map((item) => string(item, "follow-up")),
    search_attribution_html:
      value.search_attribution_html === undefined
        ? null
        : nullableString(value.search_attribution_html, "search attribution HTML"),
  };
}

function citationPassage(value: unknown): AICitationPassage {
  if (!isObject(value)) throw new Error("Invalid AI citation passage response.");
  return {
    citation_id: string(value.citation_id, "passage citation id"),
    document_id: nullableString(value.document_id, "passage document id"),
    chunk_id: nullableString(value.chunk_id, "passage chunk id"),
    title: string(value.title, "passage title"),
    page_number: nullableNumber(value.page_number, "passage page number"),
    order_index: nullableNumber(value.order_index, "passage order index"),
    content: string(value.content, "passage content"),
    content_start: number(value.content_start, "passage content start"),
    content_end: number(value.content_end, "passage content end"),
    has_more_before: boolean(value.has_more_before, "passage has_more_before"),
    has_more_after: boolean(value.has_more_after, "passage has_more_after"),
    quote: nullableString(value.quote, "passage quote"),
    quote_start: nullableNumber(value.quote_start, "passage quote start"),
    quote_end: nullableNumber(value.quote_end, "passage quote end"),
    stale: boolean(value.stale, "passage stale flag"),
    note: nullableString(value.note, "passage note"),
  };
}

export async function getAICitationPassage(
  citationId: string,
  token: string | null,
  signal?: AbortSignal,
): Promise<AICitationPassage> {
  const response = await request(
    `/api/ai/citations/${encodeURIComponent(citationId)}/passage`,
    token,
    { signal },
  );
  return citationPassage(await response.json());
}
