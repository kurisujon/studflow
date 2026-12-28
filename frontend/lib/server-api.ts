import { cache } from "react";
import { API_BASE_URL, readAPIErrorDetail } from "@/lib/api";
import {
  parseExamGoalList,
  parsePlannerCapabilities,
  parsePlannerOverview,
  parseStudySetList,
} from "@/lib/api/planner";
import type {
  AdminUsersOverview,
  DocumentListItem,
  ExamGoal,
  ExamStatusFilter,
  PlannerCapabilities,
  PlannerOverview,
  StudyDocument,
  StudyFlashcard,
  StudyQuizQuestion,
  StudySet,
  SummaryLibraryItem,
  UserAccessStatus,
  UserPreferences,
  UserQueue,
  UserStats,
} from "@/lib/types";
import { auth } from "@clerk/nextjs/server";
import { redirect } from "next/navigation";

const getAuthToken = cache(async (): Promise<string | null> => {
  const { getToken } = await auth();
  return getToken();
});

const fetchJSON = cache(async <T>(path: string): Promise<T> => {
  const token = await getAuthToken();

  const headers: HeadersInit = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    cache: "no-store",
    headers,
  });

  if (!response.ok) {
    const detail = await readAPIErrorDetail(response);

    if (response.status === 401) {
      redirect("/sign-in");
    }
    if (response.status === 403) {
      redirect("/access-restricted");
    }

    throw new Error(
      `Request failed for ${path}: ${response.status} ${detail}`,
    );
  }

  return (await response.json()) as T;
});

export function fetchDocuments(): Promise<DocumentListItem[]> {
  return fetchJSON<DocumentListItem[]>("/api/documents");
}

export function fetchSummaries(): Promise<SummaryLibraryItem[]> {
  return fetchJSON<SummaryLibraryItem[]>("/api/summaries");
}

export function fetchStudyDocument(id: string): Promise<StudyDocument> {
  return fetchJSON<StudyDocument>(`/api/documents/${id}/study`);
}

export function fetchDueFlashcards(
  options?: { applyDailyGoal?: boolean },
): Promise<StudyFlashcard[]> {
  const suffix = options?.applyDailyGoal === true ? "?apply_daily_goal=true" : "";
  return fetchJSON<StudyFlashcard[]>(`/api/study/flashcards/due${suffix}`);
}

export async function reviewFlashcard(
  id: string,
  rating: "again" | "hard" | "good" | "easy",
  reviewDurationMs?: number,
): Promise<StudyFlashcard> {
  const { getToken } = await auth();
  const token = await getToken();

  const headers: HeadersInit = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const payload: {
    rating: "again" | "hard" | "good" | "easy";
    review_duration_ms?: number;
  } = { rating };
  if (typeof reviewDurationMs === "number" && Number.isFinite(reviewDurationMs)) {
    payload.review_duration_ms = Math.min(3_600_000, Math.max(0, Math.round(reviewDurationMs)));
  }

  const response = await fetch(
    `${API_BASE_URL}/api/study/flashcards/${encodeURIComponent(id)}/review`,
    {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    },
  );

  if (!response.ok) {
    const detail = await readAPIErrorDetail(response);
    if (response.status === 401) {
      redirect("/sign-in");
    }
    if (response.status === 403) {
      redirect("/access-restricted");
    }
    throw new Error(`Review failed: ${response.status} ${detail}`);
  }

  return (await response.json()) as StudyFlashcard;
}

export function fetchMixedQuiz(): Promise<StudyQuizQuestion[]> {
  return fetchJSON<StudyQuizQuestion[]>("/api/study/quizzes/mixed");
}

export function fetchUserStats(): Promise<UserStats> {
  return fetchJSON<UserStats>("/api/user/stats");
}

export function fetchUserQueue(): Promise<UserQueue> {
  return fetchJSON<UserQueue>("/api/user/queue");
}

export function fetchUserPreferences(): Promise<UserPreferences> {
  return fetchJSON<UserPreferences>("/api/user/preferences");
}

export function fetchUserAccessStatus(): Promise<UserAccessStatus> {
  return fetchJSON<UserAccessStatus>("/api/user/access-status");
}

export function fetchAdminUsersOverview(): Promise<AdminUsersOverview> {
  return fetchJSON<AdminUsersOverview>("/api/admin/users");
}

export const fetchPlannerCapabilities = cache(
  async (): Promise<PlannerCapabilities> => {
    const token = await getAuthToken();
    const headers: HeadersInit = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(`${API_BASE_URL}/api/planner/capabilities`, {
      cache: "no-store",
      headers,
    });

    if (!response.ok) {
      if (response.status === 401) {
        redirect("/sign-in");
      }
      if (response.status === 403) {
        redirect("/access-restricted");
      }
      if (response.status === 404) {
        return { exam_planner_enabled: false };
      }
      const detail = await readAPIErrorDetail(response);
      throw new Error(
        `Request failed for /api/planner/capabilities: ${response.status} ${detail}`,
      );
    }

    return parsePlannerCapabilities(await response.json());
  },
);

export async function fetchStudySets(): Promise<StudySet[]> {
  const raw = await fetchJSON<unknown>("/api/planner/study-sets");
  return parseStudySetList(raw);
}

export async function fetchExamGoals(
  statusFilter: ExamStatusFilter = "all",
): Promise<ExamGoal[]> {
  const suffix =
    statusFilter && statusFilter !== "all"
      ? `?status_filter=${encodeURIComponent(statusFilter)}`
      : "";
  const raw = await fetchJSON<unknown>(`/api/planner/exams${suffix}`);
  return parseExamGoalList(raw);
}

export async function fetchPlannerOverview(): Promise<PlannerOverview> {
  const raw = await fetchJSON<unknown>("/api/planner/overview");
  return parsePlannerOverview(raw);
}
