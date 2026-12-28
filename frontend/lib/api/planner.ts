import { API_BASE_URL, readAPIErrorDetail } from "@/lib/api";
import type {
  CreateExamGoalPayload,
  CreateStudySetPayload,
  DocumentProcessingStatus,
  DocumentStudyPriority,
  ExamGoal,
  ExamStatus,
  ExamStatusFilter,
  ExamStudyPlan,
  ExamUrgency,
  FSRSState,
  PlannerCapabilities,
  PlannerOverview,
  SchedulerAlgorithm,
  StudyFlashcard,
  StudyQuizQuestion,
  StudySet,
  StudySetDetail,
  StudySetDocumentSummary,
  UpdateExamGoalPayload,
  UpdateStudySetPayload,
} from "@/lib/types";

export class PlannerAPIError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string, fallback: string) {
    super(`${fallback}: ${status} ${detail}`);
    this.name = "PlannerAPIError";
    this.status = status;
    this.detail = detail;
  }
}

async function throwPlannerError(response: Response, fallback: string): Promise<never> {
  const detail = await readAPIErrorDetail(response);
  throw new PlannerAPIError(response.status, detail, fallback);
}

function buildHeaders(authToken: string | null, includeJson = false): HeadersInit {
  const headers: Record<string, string> = {};
  if (includeJson) {
    headers["Content-Type"] = "application/json";
  }
  if (authToken) {
    headers.Authorization = `Bearer ${authToken}`;
  }
  return headers;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function reqString(value: unknown, field: string): string {
  if (typeof value !== "string") {
    throw new Error(`Invalid planner string field ${field}.`);
  }
  return value;
}

function nullableString(value: unknown, field: string): string | null {
  if (value === null || value === undefined) return null;
  return reqString(value, field);
}

function reqNumber(value: unknown, field: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new Error(`Invalid planner numeric field ${field}.`);
  }
  return value;
}

function reqInt(value: unknown, field: string): number {
  const num = reqNumber(value, field);
  if (!Number.isInteger(num)) {
    throw new Error(`Invalid planner integer field ${field}.`);
  }
  return num;
}

function nullableInt(value: unknown, field: string): number | null {
  if (value === null || value === undefined) return null;
  return reqInt(value, field);
}

function nullableNumber(value: unknown, field: string): number | null {
  if (value === null || value === undefined) return null;
  return reqNumber(value, field);
}

function reqBoolean(value: unknown, field: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`Invalid planner boolean field ${field}.`);
  }
  return value;
}

function reqStringArray(value: unknown, field: string): string[] {
  if (!Array.isArray(value)) {
    throw new Error(`Invalid planner string array in ${field}.`);
  }
  return value.map((item, idx) => reqString(item, `${field}[${idx}]`));
}

function parseDocumentStatus(value: unknown, field: string): DocumentProcessingStatus {
  if (
    value === "PENDING" ||
    value === "PROCESSING" ||
    value === "COMPLETED" ||
    value === "FAILED"
  ) {
    return value;
  }
  throw new Error(`Invalid document status in ${field}.`);
}

function parseExamStatus(value: unknown, field: string): ExamStatus {
  if (value === "active" || value === "completed" || value === "archived") {
    return value;
  }
  throw new Error(`Invalid exam status in ${field}.`);
}

function parseExamUrgency(value: unknown, field: string): ExamUrgency {
  if (
    value === "on_track" ||
    value === "needs_focus" ||
    value === "urgent" ||
    value === "exam_passed"
  ) {
    return value;
  }
  throw new Error(`Invalid exam urgency in ${field}.`);
}

function parseSchedulerAlgorithm(value: unknown, field: string): SchedulerAlgorithm {
  if (value === "sm2" || value === "fsrs") return value;
  throw new Error(`Invalid scheduler algorithm in ${field}.`);
}

function parseFSRSState(value: unknown, field: string): FSRSState {
  if (
    value === "new" ||
    value === "learning" ||
    value === "review" ||
    value === "relearning"
  ) {
    return value;
  }
  throw new Error(`Invalid FSRS state in ${field}.`);
}

export function parsePlannerCapabilities(raw: unknown): PlannerCapabilities {
  if (!isObject(raw) || typeof raw.exam_planner_enabled !== "boolean") {
    return { exam_planner_enabled: false };
  }
  return { exam_planner_enabled: raw.exam_planner_enabled };
}

export function parseStudySet(raw: unknown): StudySet {
  if (!isObject(raw)) {
    throw new Error("Invalid study set payload.");
  }
  return {
    id: reqString(raw.id, "study_set.id"),
    title: reqString(raw.title, "study_set.title"),
    description: nullableString(raw.description, "study_set.description"),
    document_ids: reqStringArray(raw.document_ids, "study_set.document_ids"),
    document_count: reqInt(raw.document_count, "study_set.document_count"),
    created_at: reqString(raw.created_at, "study_set.created_at"),
    updated_at: reqString(raw.updated_at, "study_set.updated_at"),
  };
}

export function parseStudySetList(raw: unknown): StudySet[] {
  if (!Array.isArray(raw)) {
    throw new Error("Invalid study sets array.");
  }
  return raw.map(parseStudySet);
}

function parseStudySetDocumentSummary(raw: unknown): StudySetDocumentSummary {
  if (!isObject(raw)) {
    throw new Error("Invalid study set document summary.");
  }
  return {
    id: reqString(raw.id, "document.id"),
    filename: reqString(raw.filename, "document.filename"),
    status: parseDocumentStatus(raw.status, "document.status"),
    created_at: reqString(raw.created_at, "document.created_at"),
  };
}

export function parseExamGoal(raw: unknown): ExamGoal {
  if (!isObject(raw)) {
    throw new Error("Invalid exam goal payload.");
  }
  return {
    id: reqString(raw.id, "exam.id"),
    study_set_id: reqString(raw.study_set_id, "exam.study_set_id"),
    title: reqString(raw.title, "exam.title"),
    exam_date: reqString(raw.exam_date, "exam.exam_date"),
    target_readiness: reqNumber(raw.target_readiness, "exam.target_readiness"),
    daily_study_minutes: nullableInt(raw.daily_study_minutes, "exam.daily_study_minutes"),
    status: parseExamStatus(raw.status, "exam.status"),
    created_at: reqString(raw.created_at, "exam.created_at"),
    updated_at: reqString(raw.updated_at, "exam.updated_at"),
  };
}

export function parseExamGoalList(raw: unknown): ExamGoal[] {
  if (!Array.isArray(raw)) {
    throw new Error("Invalid exam goals array.");
  }
  return raw.map(parseExamGoal);
}

export function parseStudySetDetail(raw: unknown): StudySetDetail {
  const base = parseStudySet(raw);
  if (!isObject(raw) || !Array.isArray(raw.documents) || !Array.isArray(raw.exams)) {
    throw new Error("Invalid study set detail payload.");
  }
  return {
    ...base,
    documents: raw.documents.map(parseStudySetDocumentSummary),
    exams: raw.exams.map(parseExamGoal),
  };
}

function parseDocumentStudyPriority(raw: unknown): DocumentStudyPriority {
  if (!isObject(raw)) {
    throw new Error("Invalid document study priority.");
  }
  return {
    document_id: reqString(raw.document_id, "doc_priority.document_id"),
    filename: reqString(raw.filename, "doc_priority.filename"),
    due_now_cards: reqInt(raw.due_now_cards, "doc_priority.due_now_cards"),
    pending_cards: reqInt(raw.pending_cards, "doc_priority.pending_cards"),
    weak_question_count: reqInt(raw.weak_question_count, "doc_priority.weak_question_count"),
    predicted_retention: nullableNumber(raw.predicted_retention, "doc_priority.predicted_retention"),
    priority_score: reqNumber(raw.priority_score, "doc_priority.priority_score"),
  };
}

export function parseExamStudyPlan(raw: unknown): ExamStudyPlan {
  if (!isObject(raw) || !Array.isArray(raw.documents)) {
    throw new Error("Invalid exam study plan payload.");
  }
  return {
    exam: parseExamGoal(raw.exam),
    study_set_title: reqString(raw.study_set_title, "plan.study_set_title"),
    readiness_score: reqNumber(raw.readiness_score, "plan.readiness_score"),
    urgency: parseExamUrgency(raw.urgency, "plan.urgency"),
    days_remaining: reqInt(raw.days_remaining, "plan.days_remaining"),
    is_overdue: reqBoolean(raw.is_overdue, "plan.is_overdue"),
    total_cards: reqInt(raw.total_cards, "plan.total_cards"),
    due_now_cards: reqInt(raw.due_now_cards, "plan.due_now_cards"),
    due_before_exam_cards: reqInt(raw.due_before_exam_cards, "plan.due_before_exam_cards"),
    new_cards: reqInt(raw.new_cards, "plan.new_cards"),
    predicted_card_retention: nullableNumber(raw.predicted_card_retention, "plan.predicted_card_retention"),
    quiz_accuracy: nullableNumber(raw.quiz_accuracy, "plan.quiz_accuracy"),
    weak_question_count: reqInt(raw.weak_question_count, "plan.weak_question_count"),
    recommended_cards_today: reqInt(raw.recommended_cards_today, "plan.recommended_cards_today"),
    recommended_weak_questions_today: reqInt(
      raw.recommended_weak_questions_today,
      "plan.recommended_weak_questions_today",
    ),
    documents: raw.documents.map(parseDocumentStudyPriority),
  };
}

export function parsePlannerOverview(raw: unknown): PlannerOverview {
  if (!isObject(raw) || !Array.isArray(raw.active_exams)) {
    throw new Error("Invalid planner overview payload.");
  }
  return {
    active_exams: raw.active_exams.map(parseExamStudyPlan),
    total_active_exams: reqInt(raw.total_active_exams, "overview.total_active_exams"),
  };
}

function parseStudyFlashcard(raw: unknown): StudyFlashcard {
  if (!isObject(raw)) {
    throw new Error("Invalid flashcard payload.");
  }
  const card: StudyFlashcard = {
    id: reqString(raw.id, "flashcard.id"),
    front: reqString(raw.front, "flashcard.front"),
    back: reqString(raw.back, "flashcard.back"),
    order_index: reqInt(raw.order_index, "flashcard.order_index"),
    next_review_date: reqString(raw.next_review_date, "flashcard.next_review_date"),
    interval: reqInt(raw.interval, "flashcard.interval"),
    repetition: reqInt(raw.repetition, "flashcard.repetition"),
    easiness_factor: reqNumber(raw.easiness_factor, "flashcard.easiness_factor"),
  };
  if (raw.scheduler_used !== undefined) {
    card.scheduler_used = parseSchedulerAlgorithm(raw.scheduler_used, "flashcard.scheduler_used");
  }
  if (raw.fsrs_state !== undefined) {
    card.fsrs_state = parseFSRSState(raw.fsrs_state, "flashcard.fsrs_state");
  }
  if (raw.fsrs_stability !== undefined) {
    card.fsrs_stability = nullableNumber(raw.fsrs_stability, "flashcard.fsrs_stability");
  }
  if (raw.fsrs_difficulty !== undefined) {
    card.fsrs_difficulty = nullableNumber(raw.fsrs_difficulty, "flashcard.fsrs_difficulty");
  }
  if (raw.fsrs_lapses !== undefined) {
    card.fsrs_lapses = reqInt(raw.fsrs_lapses, "flashcard.fsrs_lapses");
  }
  return card;
}

function parseStudyQuizQuestion(raw: unknown): StudyQuizQuestion {
  if (!isObject(raw)) {
    throw new Error("Invalid quiz question payload.");
  }
  return {
    id: reqString(raw.id, "question.id"),
    question: reqString(raw.question, "question.question"),
    options: reqStringArray(raw.options, "question.options"),
    correct_answer_index: reqInt(raw.correct_answer_index, "question.correct_answer_index"),
    explanation: reqString(raw.explanation, "question.explanation"),
    order_index: reqInt(raw.order_index, "question.order_index"),
  };
}

export async function getPlannerCapabilities(
  authToken: string | null,
  signal?: AbortSignal,
): Promise<PlannerCapabilities> {
  const response = await fetch(`${API_BASE_URL}/api/planner/capabilities`, {
    headers: buildHeaders(authToken),
    signal,
  });
  if (response.status === 404) {
    return { exam_planner_enabled: false };
  }
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam planner capabilities");
  }
  return parsePlannerCapabilities(await response.json());
}

export async function listStudySets(
  authToken: string | null,
  signal?: AbortSignal,
): Promise<StudySet[]> {
  const response = await fetch(`${API_BASE_URL}/api/planner/study-sets`, {
    headers: buildHeaders(authToken),
    signal,
  });
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load study sets");
  }
  return parseStudySetList(await response.json());
}

export async function createStudySet(
  payload: CreateStudySetPayload,
  authToken: string | null,
): Promise<StudySet> {
  const response = await fetch(`${API_BASE_URL}/api/planner/study-sets`, {
    method: "POST",
    headers: buildHeaders(authToken, true),
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    await throwPlannerError(response, "Failed to create study set");
  }
  return parseStudySet(await response.json());
}

export async function getStudySet(
  studySetId: string,
  authToken: string | null,
  signal?: AbortSignal,
): Promise<StudySetDetail> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/study-sets/${encodeURIComponent(studySetId)}`,
    {
      headers: buildHeaders(authToken),
      signal,
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load study set");
  }
  return parseStudySetDetail(await response.json());
}

export async function updateStudySet(
  studySetId: string,
  payload: UpdateStudySetPayload,
  authToken: string | null,
): Promise<StudySet> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/study-sets/${encodeURIComponent(studySetId)}`,
    {
      method: "PUT",
      headers: buildHeaders(authToken, true),
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to update study set");
  }
  return parseStudySet(await response.json());
}

export async function deleteStudySet(
  studySetId: string,
  authToken: string | null,
): Promise<void> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/study-sets/${encodeURIComponent(studySetId)}`,
    {
      method: "DELETE",
      headers: buildHeaders(authToken),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to delete study set");
  }
}

export async function attachDocumentToStudySet(
  studySetId: string,
  documentId: string,
  authToken: string | null,
): Promise<StudySet> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/study-sets/${encodeURIComponent(studySetId)}/documents`,
    {
      method: "POST",
      headers: buildHeaders(authToken, true),
      body: JSON.stringify({ document_id: documentId }),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to attach document to study set");
  }
  return parseStudySet(await response.json());
}

export async function detachDocumentFromStudySet(
  studySetId: string,
  documentId: string,
  authToken: string | null,
): Promise<void> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/study-sets/${encodeURIComponent(studySetId)}/documents/${encodeURIComponent(documentId)}`,
    {
      method: "DELETE",
      headers: buildHeaders(authToken),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to remove document from study set");
  }
}

export async function listExamGoals(
  authToken: string | null,
  options?: { statusFilter?: ExamStatusFilter; signal?: AbortSignal },
): Promise<ExamGoal[]> {
  const params = new URLSearchParams();
  if (options?.statusFilter && options.statusFilter !== "all") {
    params.set("status_filter", options.statusFilter);
  }
  const query = params.toString();
  const suffix = query ? `?${query}` : "";
  const response = await fetch(`${API_BASE_URL}/api/planner/exams${suffix}`, {
    headers: buildHeaders(authToken),
    signal: options?.signal,
  });
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam goals");
  }
  return parseExamGoalList(await response.json());
}

export async function createExamGoal(
  payload: CreateExamGoalPayload,
  authToken: string | null,
): Promise<ExamGoal> {
  const response = await fetch(`${API_BASE_URL}/api/planner/exams`, {
    method: "POST",
    headers: buildHeaders(authToken, true),
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    await throwPlannerError(response, "Failed to create exam goal");
  }
  return parseExamGoal(await response.json());
}

export async function getExamGoal(
  examId: string,
  authToken: string | null,
  signal?: AbortSignal,
): Promise<ExamGoal> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}`,
    {
      headers: buildHeaders(authToken),
      signal,
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam goal");
  }
  return parseExamGoal(await response.json());
}

export async function updateExamGoal(
  examId: string,
  payload: UpdateExamGoalPayload,
  authToken: string | null,
): Promise<ExamGoal> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}`,
    {
      method: "PUT",
      headers: buildHeaders(authToken, true),
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to update exam goal");
  }
  return parseExamGoal(await response.json());
}

export async function deleteExamGoal(
  examId: string,
  authToken: string | null,
): Promise<void> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}`,
    {
      method: "DELETE",
      headers: buildHeaders(authToken),
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to delete exam goal");
  }
}

export async function getExamStudyPlan(
  examId: string,
  authToken: string | null,
  signal?: AbortSignal,
): Promise<ExamStudyPlan> {
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}/plan`,
    {
      headers: buildHeaders(authToken),
      signal,
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam study plan");
  }
  return parseExamStudyPlan(await response.json());
}

export async function getExamDueFlashcards(
  examId: string,
  authToken: string | null,
  options?: { limit?: number; signal?: AbortSignal },
): Promise<StudyFlashcard[]> {
  const params = new URLSearchParams();
  if (typeof options?.limit === "number" && Number.isFinite(options.limit)) {
    params.set("limit", String(Math.min(200, Math.max(1, Math.round(options.limit)))));
  }
  const query = params.toString();
  const suffix = query ? `?${query}` : "";
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}/due-flashcards${suffix}`,
    {
      headers: buildHeaders(authToken),
      signal: options?.signal,
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam due flashcards");
  }
  const raw: unknown = await response.json();
  if (!Array.isArray(raw)) {
    throw new Error("Invalid exam due flashcards array.");
  }
  return raw.map(parseStudyFlashcard);
}

export async function getExamWeakQuiz(
  examId: string,
  authToken: string | null,
  options?: { limit?: number; signal?: AbortSignal },
): Promise<StudyQuizQuestion[]> {
  const params = new URLSearchParams();
  if (typeof options?.limit === "number" && Number.isFinite(options.limit)) {
    params.set("limit", String(Math.min(20, Math.max(1, Math.round(options.limit)))));
  }
  const query = params.toString();
  const suffix = query ? `?${query}` : "";
  const response = await fetch(
    `${API_BASE_URL}/api/planner/exams/${encodeURIComponent(examId)}/weak-quiz${suffix}`,
    {
      headers: buildHeaders(authToken),
      signal: options?.signal,
    },
  );
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load exam weak quiz");
  }
  const raw: unknown = await response.json();
  if (!Array.isArray(raw)) {
    throw new Error("Invalid exam weak quiz array.");
  }
  return raw.map(parseStudyQuizQuestion);
}

export async function getPlannerOverview(
  authToken: string | null,
  signal?: AbortSignal,
): Promise<PlannerOverview> {
  const response = await fetch(`${API_BASE_URL}/api/planner/overview`, {
    headers: buildHeaders(authToken),
    signal,
  });
  if (!response.ok) {
    await throwPlannerError(response, "Failed to load planner overview");
  }
  return parsePlannerOverview(await response.json());
}
