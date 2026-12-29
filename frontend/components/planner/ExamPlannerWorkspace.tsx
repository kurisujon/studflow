"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@clerk/nextjs";
import { motion, useReducedMotion } from "framer-motion";
import {
  BookMarkedIcon,
  BrainIcon,
  CalendarCheckIcon,
  CheckCircle2Icon,
  CircleHelpIcon,
  FileTextIcon,
  PlusIcon,
  TargetIcon,
  Trash2Icon,
} from "@/components/home/icon-registry";

import { invalidateAppCache } from "@/app/actions/cache";
import { ExamPracticePanel } from "@/components/planner/ExamPracticePanel";
import { Button } from "@/components/ui/button";
import {
  attachDocumentToStudySet,
  createExamGoal,
  createStudySet,
  deleteExamGoal,
  deleteStudySet,
  detachDocumentFromStudySet,
  getExamDueFlashcards,
  getExamStudyPlan,
  getExamWeakQuiz,
  getPlannerOverview,
  listExamGoals,
  listStudySets,
  PlannerAPIError,
  updateExamGoal,
  updateStudySet,
} from "@/lib/api/planner";
import type {
  DocumentListItem,
  ExamGoal,
  ExamStatus,
  ExamStatusFilter,
  ExamStudyPlan,
  ExamUrgency,
  PlannerOverview,
  StudyFlashcard,
  StudyQuizQuestion,
  StudySet,
} from "@/lib/types";

type UrgencyStyle = {
  label: string;
  badgeClass: string;
  barClass: string;
};

const URGENCY_STYLES: Record<ExamUrgency, UrgencyStyle> = {
  on_track: {
    label: "On track",
    badgeClass:
      "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    barClass: "bg-emerald-500",
  },
  needs_focus: {
    label: "Needs focus",
    badgeClass:
      "border-amber-500/30 bg-amber-500/10 text-amber-800 dark:text-amber-300",
    barClass: "bg-amber-500",
  },
  urgent: {
    label: "Urgent",
    badgeClass:
      "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300",
    barClass: "bg-red-500",
  },
  exam_passed: {
    label: "Exam passed",
    badgeClass:
      "border-zinc-500/30 bg-zinc-500/10 text-zinc-700 dark:text-zinc-300",
    barClass: "bg-zinc-500",
  },
};

const STATUS_TABS: ReadonlyArray<{ value: ExamStatusFilter; label: string }> = [
  { value: "active", label: "Active" },
  { value: "all", label: "All" },
  { value: "completed", label: "Completed" },
  { value: "archived", label: "Archived" },
];

function formatCountdown(daysRemaining: number, isOverdue: boolean): string {
  if (isOverdue) return "Exam date passed";
  if (daysRemaining === 0) return "Today";
  if (daysRemaining === 1) return "1 day left";
  return `${daysRemaining} days left`;
}

function formatDateTimeShort(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function toDatetimeLocalValue(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  const tzOffsetMs = parsed.getTimezoneOffset() * 60_000;
  return new Date(parsed.getTime() - tzOffsetMs).toISOString().slice(0, 16);
}

function defaultFutureDatetimeLocal(daysAhead = 7): string {
  const dt = new Date(Date.now() + daysAhead * 86_400_000);
  dt.setHours(9, 0, 0, 0);
  return toDatetimeLocalValue(dt.toISOString());
}

function formatPercent(value: number | null): string {
  if (value === null) return "—";
  return `${Math.round(value * 100)}%`;
}

type ExamPlannerWorkspaceProps = {
  documents: DocumentListItem[];
  initialStudySets: StudySet[];
  initialExamGoals: ExamGoal[];
  initialOverview: PlannerOverview;
};

type PracticeSessionState =
  | {
      mode: "flashcards";
      examId: string;
      examTitle: string;
      flashcards: StudyFlashcard[];
      quizQuestions: StudyQuizQuestion[];
    }
  | {
      mode: "weak_quiz";
      examId: string;
      examTitle: string;
      flashcards: StudyFlashcard[];
      quizQuestions: StudyQuizQuestion[];
    }
  | null;

export function ExamPlannerWorkspace({
  documents,
  initialStudySets,
  initialExamGoals,
  initialOverview,
}: ExamPlannerWorkspaceProps) {
  const { getToken } = useAuth();
  const reduceMotion = useReducedMotion();

  const [studySets, setStudySets] = useState<StudySet[]>(initialStudySets);
  const [examGoals, setExamGoals] = useState<ExamGoal[]>(initialExamGoals);
  const [overview, setOverview] = useState<PlannerOverview>(initialOverview);
  const [statusFilter, setStatusFilter] = useState<ExamStatusFilter>("active");

  const [selectedSetId, setSelectedSetId] = useState<string>(
    initialStudySets[0]?.id ?? "",
  );
  const [selectedExamId, setSelectedExamId] = useState<string>(
    initialOverview.active_exams[0]?.exam.id ?? initialExamGoals[0]?.id ?? "",
  );
  const [selectedPlan, setSelectedPlan] = useState<ExamStudyPlan | null>(
    initialOverview.active_exams[0] ?? null,
  );
  const [planFetchError, setPlanFetchError] = useState(false);

  const [feedback, setFeedback] = useState<{
    kind: "error" | "success";
    text: string;
  } | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [practiceSession, setPracticeSession] =
    useState<PracticeSessionState>(null);

  // Study Set create & edit form states
  const [showNewSetForm, setShowNewSetForm] = useState(
    initialStudySets.length === 0,
  );
  const [newSetTitle, setNewSetTitle] = useState("");
  const [newSetDescription, setNewSetDescription] = useState("");
  const [newSetDocIds, setNewSetDocIds] = useState<string[]>([]);

  const [editingSetId, setEditingSetId] = useState<string | null>(null);
  const [editSetTitle, setEditSetTitle] = useState("");
  const [editSetDescription, setEditSetDescription] = useState("");
  const [attachDocId, setAttachDocId] = useState<string>("");

  // Exam Goal create & edit form states
  const [showNewExamForm, setShowNewExamForm] = useState(
    initialExamGoals.length === 0 && initialStudySets.length > 0,
  );
  const [newExamSetId, setNewExamSetId] = useState<string>(
    initialStudySets[0]?.id ?? "",
  );
  const [newExamTitle, setNewExamTitle] = useState("");
  const [newExamDate, setNewExamDate] = useState<string>(() =>
    defaultFutureDatetimeLocal(7),
  );
  const [newExamTargetPct, setNewExamTargetPct] = useState<number>(85);
  const [newExamMinutes, setNewExamMinutes] = useState<string>("");

  const [editingExamId, setEditingExamId] = useState<string | null>(null);
  const [editExamTitle, setEditExamTitle] = useState("");
  const [editExamDate, setEditExamDate] = useState("");
  const [editExamTargetPct, setEditExamTargetPct] = useState(85);
  const [editExamMinutes, setEditExamMinutes] = useState("");

  const planAbortRef = useRef<AbortController | null>(null);

  const docById = useMemo(
    () => new Map(documents.map((doc) => [doc.id, doc])),
    [documents],
  );

  const selectedSet = useMemo(
    () => studySets.find((s) => s.id === selectedSetId) ?? studySets[0] ?? null,
    [selectedSetId, studySets],
  );

  const unattachedDocuments = useMemo(() => {
    if (!selectedSet) return documents;
    const attached = new Set(selectedSet.document_ids);
    return documents.filter((doc) => !attached.has(doc.id));
  }, [documents, selectedSet]);

  const filteredExams = useMemo(() => {
    if (statusFilter === "all") return examGoals;
    return examGoals.filter((goal) => goal.status === statusFilter);
  }, [examGoals, statusFilter]);

  const activeSelectedExam = useMemo(
    () =>
      filteredExams.find((goal) => goal.id === selectedExamId) ??
      filteredExams[0] ??
      null,
    [filteredExams, selectedExamId],
  );
  const effectiveNewExamSetId = useMemo(
    () =>
      studySets.some((setItem) => setItem.id === newExamSetId)
        ? newExamSetId
        : (selectedSet?.id ?? ""),
    [newExamSetId, selectedSet?.id, studySets],
  );
  const effectiveAttachDocId = useMemo(
    () =>
      unattachedDocuments.some((doc) => doc.id === attachDocId)
        ? attachDocId
        : (unattachedDocuments[0]?.id ?? ""),
    [attachDocId, unattachedDocuments],
  );
  const activeExamId = activeSelectedExam?.id ?? null;
  const visiblePlan = useMemo(
    () =>
      selectedPlan && activeExamId && selectedPlan.exam.id === activeExamId
        ? selectedPlan
        : null,
    [activeExamId, selectedPlan],
  );

  const loadExamPlan = useCallback(
    async (examId: string) => {
      planAbortRef.current?.abort();
      const controller = new AbortController();
      planAbortRef.current = controller;

      try {
        const token = await getToken();
        if (!token) return;
        const plan = await getExamStudyPlan(examId, token, controller.signal);
        if (planAbortRef.current === controller) {
          setPlanFetchError(false);
          setSelectedPlan(plan);
        }
      } catch (err) {
        if (!(err instanceof Error && err.name === "AbortError")) {
          setPlanFetchError(true);
          setFeedback({
            kind: "error",
            text: err instanceof Error ? err.message : "Could not load study plan.",
          });
        }
      } finally {
        if (planAbortRef.current === controller) {
          planAbortRef.current = null;
        }
      }
    },
    [getToken],
  );

  useEffect(() => {
    if (!activeExamId) return;

    const controller = new AbortController();
    let cancelled = false;

    void (async () => {
      try {
        const token = await getToken();
        if (!token || cancelled) return;
        const plan = await getExamStudyPlan(activeExamId, token, controller.signal);
        if (!cancelled) {
          setPlanFetchError(false);
          setSelectedPlan(plan);
        }
      } catch (err) {
        if (!cancelled && !(err instanceof Error && err.name === "AbortError")) {
          setPlanFetchError(true);
          setFeedback({
            kind: "error",
            text: err instanceof Error ? err.message : "Could not load study plan.",
          });
        }
      }
    })();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [activeExamId, getToken]);

  const refreshPlannerData = useCallback(
    async (preferredExamId?: string) => {
      const token = await getToken();
      if (!token) return;
      const [nextSets, nextExams, nextOverview] = await Promise.all([
        listStudySets(token),
        listExamGoals(token),
        getPlannerOverview(token),
      ]);
      setStudySets(nextSets);
      setExamGoals(nextExams);
      setOverview(nextOverview);

      const targetExamId =
        preferredExamId ?? activeSelectedExam?.id ?? nextExams[0]?.id ?? "";
      if (targetExamId && nextExams.some((g) => g.id === targetExamId)) {
        await loadExamPlan(targetExamId);
      } else {
        setSelectedPlan(null);
      }
    },
    [activeSelectedExam?.id, getToken, loadExamPlan],
  );

  const handleCreateStudySet = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = newSetTitle.trim();
    if (!trimmed) {
      setFeedback({ kind: "error", text: "Enter a study set title." });
      return;
    }

    setBusyAction("create-set");
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      const created = await createStudySet(
        {
          title: trimmed,
          description: newSetDescription.trim() || null,
          document_ids: newSetDocIds,
        },
        token,
      );
      setNewSetTitle("");
      setNewSetDescription("");
      setNewSetDocIds([]);
      setShowNewSetForm(false);
      setSelectedSetId(created.id);
      setNewExamSetId(created.id);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: `Created study set "${created.title}".` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not create study set.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveStudySetEdit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!editingSetId) return;
    const trimmed = editSetTitle.trim();
    if (!trimmed) {
      setFeedback({ kind: "error", text: "Study set title cannot be blank." });
      return;
    }

    setBusyAction("edit-set");
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      const updated = await updateStudySet(
        editingSetId,
        {
          title: trimmed,
          description: editSetDescription.trim() || null,
        },
        token,
      );
      setEditingSetId(null);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: `Updated study set "${updated.title}".` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not update study set.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteStudySet = async (setItem: StudySet) => {
    setBusyAction(`delete-set-${setItem.id}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await deleteStudySet(setItem.id, token);
      if (editingSetId === setItem.id) setEditingSetId(null);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: `Deleted study set "${setItem.title}".` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not delete study set.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleAttachDocument = async () => {
    if (!selectedSet || !effectiveAttachDocId) return;
    setBusyAction("attach-doc");
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await attachDocumentToStudySet(selectedSet.id, effectiveAttachDocId, token);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: "Attached document to study set." });
    } catch (err) {
      if (err instanceof PlannerAPIError && err.status === 409) {
        setFeedback({
          kind: "error",
          text: "This document is already attached to the selected study set.",
        });
      } else {
        setFeedback({
          kind: "error",
          text: err instanceof Error ? err.message : "Could not attach document.",
        });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleDetachDocument = async (documentId: string) => {
    if (!selectedSet) return;
    setBusyAction(`detach-${documentId}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await detachDocumentFromStudySet(selectedSet.id, documentId, token);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: "Removed document from study set." });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not remove document.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleCreateExamGoal = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = newExamTitle.trim();
    if (!trimmed) {
      setFeedback({ kind: "error", text: "Enter an exam title." });
      return;
    }
    const targetSetId = effectiveNewExamSetId;
    if (!targetSetId) {
      setFeedback({ kind: "error", text: "Create or select a study set first." });
      return;
    }
    const parsedDate = new Date(newExamDate);
    if (Number.isNaN(parsedDate.getTime())) {
      setFeedback({ kind: "error", text: "Enter a valid exam date and time." });
      return;
    }
    let minutes: number | null = null;
    if (newExamMinutes.trim()) {
      const num = Number(newExamMinutes.trim());
      if (!Number.isInteger(num) || num < 5 || num > 480) {
        setFeedback({
          kind: "error",
          text: "Daily study minutes must be a whole number between 5 and 480.",
        });
        return;
      }
      minutes = num;
    }

    setBusyAction("create-exam");
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      const created = await createExamGoal(
        {
          study_set_id: targetSetId,
          title: trimmed,
          exam_date: parsedDate.toISOString(),
          target_readiness: Math.min(0.99, Math.max(0.5, newExamTargetPct / 100)),
          daily_study_minutes: minutes,
          status: "active",
        },
        token,
      );
      setNewExamTitle("");
      setNewExamMinutes("");
      setShowNewExamForm(false);
      setStatusFilter("active");
      setSelectedExamId(created.id);
      await refreshPlannerData(created.id);
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: `Added exam "${created.title}".` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not create exam goal.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveExamEdit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!editingExamId) return;
    const trimmed = editExamTitle.trim();
    if (!trimmed) {
      setFeedback({ kind: "error", text: "Exam title cannot be blank." });
      return;
    }
    const parsedDate = new Date(editExamDate);
    if (Number.isNaN(parsedDate.getTime())) {
      setFeedback({ kind: "error", text: "Enter a valid exam date and time." });
      return;
    }
    let minutes: number | null = null;
    if (editExamMinutes.trim()) {
      const num = Number(editExamMinutes.trim());
      if (!Number.isInteger(num) || num < 5 || num > 480) {
        setFeedback({
          kind: "error",
          text: "Daily study minutes must be between 5 and 480.",
        });
        return;
      }
      minutes = num;
    }

    setBusyAction("edit-exam");
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await updateExamGoal(
        editingExamId,
        {
          title: trimmed,
          exam_date: parsedDate.toISOString(),
          target_readiness: Math.min(0.99, Math.max(0.5, editExamTargetPct / 100)),
          daily_study_minutes: minutes,
        },
        token,
      );
      const savedId = editingExamId;
      setEditingExamId(null);
      await refreshPlannerData(savedId);
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: "Updated exam goal." });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not update exam goal.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleUpdateExamStatus = async (goal: ExamGoal, nextStatus: ExamStatus) => {
    setBusyAction(`status-${goal.id}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await updateExamGoal(goal.id, { status: nextStatus }, token);
      await refreshPlannerData(goal.id);
      void invalidateAppCache().catch(() => undefined);
      setFeedback({
        kind: "success",
        text: `Marked "${goal.title}" as ${nextStatus}.`,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not update exam status.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleDeleteExam = async (goal: ExamGoal) => {
    setBusyAction(`delete-exam-${goal.id}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      await deleteExamGoal(goal.id, token);
      if (editingExamId === goal.id) setEditingExamId(null);
      await refreshPlannerData();
      void invalidateAppCache().catch(() => undefined);
      setFeedback({ kind: "success", text: `Deleted exam "${goal.title}".` });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Could not delete exam goal.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleLaunchFlashcards = async (goal: ExamGoal) => {
    setBusyAction(`launch-fc-${goal.id}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      const cards = await getExamDueFlashcards(goal.id, token);
      setPracticeSession({
        mode: "flashcards",
        examId: goal.id,
        examTitle: goal.title,
        flashcards: cards,
        quizQuestions: [],
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof Error
            ? err.message
            : "Could not load exam flashcards.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  const handleLaunchWeakQuiz = async (goal: ExamGoal) => {
    setBusyAction(`launch-quiz-${goal.id}`);
    setFeedback(null);
    try {
      const token = await getToken();
      if (!token) throw new Error("Your session is unavailable.");
      const questions = await getExamWeakQuiz(goal.id, token);
      setPracticeSession({
        mode: "weak_quiz",
        examId: goal.id,
        examTitle: goal.title,
        flashcards: [],
        quizQuestions: questions,
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text:
          err instanceof Error ? err.message : "Could not load exam weak quiz.",
      });
    } finally {
      setBusyAction(null);
    }
  };

  if (practiceSession) {
    return (
      <div className="mb-8">
        <ExamPracticePanel
          mode={practiceSession.mode}
          examTitle={practiceSession.examTitle}
          initialFlashcards={practiceSession.flashcards}
          initialQuizQuestions={practiceSession.quizQuestions}
          onBack={() => setPracticeSession(null)}
          onReviewComplete={() => {
            void refreshPlannerData(practiceSession.examId);
          }}
        />
      </div>
    );
  }

  return (
    <section
      className="mb-10 space-y-6"
      aria-labelledby="exam-planner-heading"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card px-5 py-4 shadow-sm">
        <div className="flex min-w-0 items-center gap-3">
          <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-violet-500/15 text-violet-700 dark:text-violet-300">
            <TargetIcon className="size-5" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <h2
              id="exam-planner-heading"
              className="text-base font-bold tracking-tight text-foreground sm:text-lg"
            >
              Exam Planner &amp; Study Sets
            </h2>
            <p className="text-xs text-muted-foreground sm:text-sm">
              Group materials for an exam and track daily flashcards, weak quiz topics, and readiness ({overview.total_active_exams} active exam{overview.total_active_exams === 1 ? "" : "s"}).
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setShowNewSetForm((prev) => !prev)}
          >
            <PlusIcon className="mr-1.5 size-4" aria-hidden="true" />
            New study set
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={studySets.length === 0}
            onClick={() => setShowNewExamForm((prev) => !prev)}
          >
            <CalendarCheckIcon className="mr-1.5 size-4" aria-hidden="true" />
            New exam goal
          </Button>
        </div>
      </div>

      {feedback ? (
        <div
          role="status"
          aria-live="polite"
          className={`flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${
            feedback.kind === "error"
              ? "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300"
              : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
          }`}
        >
          <span className="min-w-0 break-words">{feedback.text}</span>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            className="shrink-0 text-xs font-semibold underline-offset-2 hover:underline"
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {showNewSetForm ? (
        <form
          onSubmit={(e) => void handleCreateStudySet(e)}
          className="space-y-4 rounded-2xl border border-border bg-card p-5 shadow-sm"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-foreground">Create study set</h3>
            <button
              type="button"
              onClick={() => setShowNewSetForm(false)}
              className="text-xs font-medium text-muted-foreground hover:text-foreground"
            >
              Cancel
            </button>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="new-study-set-title"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Title
              </label>
              <input
                id="new-study-set-title"
                type="text"
                maxLength={160}
                required
                value={newSetTitle}
                onChange={(e) => setNewSetTitle(e.target.value)}
                placeholder="e.g., Biology Midterm"
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>

            <div>
              <label
                htmlFor="new-study-set-description"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Description (optional)
              </label>
              <input
                id="new-study-set-description"
                type="text"
                maxLength={2000}
                value={newSetDescription}
                onChange={(e) => setNewSetDescription(e.target.value)}
                placeholder="Chapters 1–6 and lab notes"
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
          </div>

          {documents.length > 0 ? (
            <div>
              <p className="mb-2 text-xs font-semibold text-foreground">
                Include materials ({newSetDocIds.length} selected)
              </p>
              <div className="grid max-h-40 gap-2 overflow-y-auto rounded-xl border border-border bg-muted/25 p-3 sm:grid-cols-2">
                {documents.map((doc) => {
                  const checked = newSetDocIds.includes(doc.id);
                  return (
                    <label
                      key={doc.id}
                      className="flex min-w-0 cursor-pointer items-center gap-2 text-xs text-foreground"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setNewSetDocIds((prev) =>
                            checked
                              ? prev.filter((id) => id !== doc.id)
                              : [...prev, doc.id],
                          )
                        }
                        className="rounded border-border"
                      />
                      <span className="truncate" title={doc.filename}>
                        {doc.filename}
                      </span>
                    </label>
                  );
                })}
              </div>
            </div>
          ) : null}

          <div className="flex justify-end gap-2">
            <Button type="submit" disabled={busyAction === "create-set"}>
              {busyAction === "create-set" ? "Creating..." : "Create study set"}
            </Button>
          </div>
        </form>
      ) : null}

      {showNewExamForm && studySets.length > 0 ? (
        <form
          onSubmit={(e) => void handleCreateExamGoal(e)}
          className="space-y-4 rounded-2xl border border-border bg-card p-5 shadow-sm"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-foreground">Add exam goal</h3>
            <button
              type="button"
              onClick={() => setShowNewExamForm(false)}
              className="text-xs font-medium text-muted-foreground hover:text-foreground"
            >
              Cancel
            </button>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label
                htmlFor="new-exam-set"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Study set
              </label>
              <select
                id="new-exam-set"
                value={effectiveNewExamSetId}
                onChange={(e) => setNewExamSetId(e.target.value)}
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {studySets.map((setItem) => (
                  <option key={setItem.id} value={setItem.id}>
                    {setItem.title}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                htmlFor="new-exam-title"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Exam title
              </label>
              <input
                id="new-exam-title"
                type="text"
                maxLength={160}
                required
                value={newExamTitle}
                onChange={(e) => setNewExamTitle(e.target.value)}
                placeholder="e.g., Midterm Exam"
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>

            <div>
              <label
                htmlFor="new-exam-date"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Exam date &amp; time
              </label>
              <input
                id="new-exam-date"
                type="datetime-local"
                required
                value={newExamDate}
                onChange={(e) => setNewExamDate(e.target.value)}
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>

            <div>
              <label
                htmlFor="new-exam-target"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Target readiness ({newExamTargetPct}%)
              </label>
              <input
                id="new-exam-target"
                type="range"
                min={50}
                max={99}
                value={newExamTargetPct}
                onChange={(e) => setNewExamTargetPct(Number(e.target.value))}
                className="w-full accent-[var(--theme-primary)]"
              />
            </div>

            <div>
              <label
                htmlFor="new-exam-minutes"
                className="mb-1.5 block text-xs font-semibold text-foreground"
              >
                Daily study budget (min, optional)
              </label>
              <input
                id="new-exam-minutes"
                type="number"
                min={5}
                max={480}
                value={newExamMinutes}
                onChange={(e) => setNewExamMinutes(e.target.value)}
                placeholder="5–480"
                className="w-full rounded-xl border border-border bg-background px-3 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2">
            <Button type="submit" disabled={busyAction === "create-exam"}>
              {busyAction === "create-exam" ? "Saving..." : "Save exam goal"}
            </Button>
          </div>
        </form>
      ) : null}

      <div className="grid gap-6 xl:grid-cols-12">
        {/* Study Sets column */}
        <div className="min-w-0 space-y-4 rounded-2xl border border-border bg-card p-5 shadow-sm xl:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <BookMarkedIcon className="size-4 shrink-0 text-violet-600 dark:text-violet-400" aria-hidden="true" />
              <h3 className="text-sm font-bold text-foreground">
                Study Sets ({studySets.length})
              </h3>
            </div>
          </div>

          {studySets.length === 0 ? (
            <p className="rounded-xl border border-dashed border-border bg-muted/30 p-4 text-xs text-muted-foreground">
              Create your first study set to bundle related PDFs and notes toward an exam goal.
            </p>
          ) : (
            <div className="space-y-3">
              <div className="space-y-2">
                {studySets.map((setItem) => {
                  const active = selectedSet?.id === setItem.id;
                  return (
                    <div
                      key={setItem.id}
                      className={`rounded-xl border p-3 transition-colors ${
                        active
                          ? "border-violet-500/50 bg-violet-500/5"
                          : "border-border bg-background/60 hover:bg-muted/40"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setSelectedSetId(setItem.id)}
                          className="min-w-0 flex-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <p className="truncate text-sm font-semibold text-foreground">
                            {setItem.title}
                          </p>
                          <p className="mt-0.5 break-words text-xs text-muted-foreground">
                            {setItem.document_count} document{setItem.document_count === 1 ? "" : "s"}
                            {setItem.description ? ` · ${setItem.description}` : ""}
                          </p>
                        </button>

                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingSetId(setItem.id);
                              setEditSetTitle(setItem.title);
                              setEditSetDescription(setItem.description ?? "");
                            }}
                            className="rounded-lg px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            aria-label={`Delete study set ${setItem.title}`}
                            disabled={busyAction === `delete-set-${setItem.id}`}
                            onClick={() => void handleDeleteStudySet(setItem)}
                            className="rounded-lg p-1.5 text-muted-foreground hover:bg-red-500/10 hover:text-red-600 dark:hover:text-red-400"
                          >
                            <Trash2Icon className="size-3.5" aria-hidden="true" />
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>

              {editingSetId ? (
                <form
                  onSubmit={(e) => void handleSaveStudySetEdit(e)}
                  className="space-y-3 rounded-xl border border-border bg-muted/30 p-3.5"
                >
                  <p className="text-xs font-bold text-foreground">Edit study set</p>
                  <div>
                    <label
                      htmlFor="edit-study-set-title"
                      className="mb-1 block text-xs font-medium text-foreground"
                    >
                      Title
                    </label>
                    <input
                      id="edit-study-set-title"
                      type="text"
                      maxLength={160}
                      required
                      value={editSetTitle}
                      onChange={(e) => setEditSetTitle(e.target.value)}
                      className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm text-foreground"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="edit-study-set-desc"
                      className="mb-1 block text-xs font-medium text-foreground"
                    >
                      Description
                    </label>
                    <input
                      id="edit-study-set-desc"
                      type="text"
                      maxLength={2000}
                      value={editSetDescription}
                      onChange={(e) => setEditSetDescription(e.target.value)}
                      className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm text-foreground"
                    />
                  </div>
                  <div className="flex justify-end gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setEditingSetId(null)}
                    >
                      Cancel
                    </Button>
                    <Button
                      type="submit"
                      size="sm"
                      disabled={busyAction === "edit-set"}
                    >
                      Save
                    </Button>
                  </div>
                </form>
              ) : null}

              {selectedSet ? (
                <div className="min-w-0 space-y-3 border-t border-border pt-3">
                  <p className="break-words text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Materials in {selectedSet.title}
                  </p>

                  {selectedSet.document_ids.length > 0 ? (
                    <ul className="space-y-1.5">
                      {selectedSet.document_ids.map((docId) => {
                        const doc = docById.get(docId);
                        return (
                          <li
                            key={docId}
                            className="flex min-w-0 items-center justify-between gap-2 rounded-lg border border-border bg-background px-3 py-1.5 text-xs"
                          >
                            <Link
                              href={`/dashboard/study/${docId}`}
                              className="flex min-w-0 flex-1 items-center gap-2 font-medium text-foreground hover:text-[var(--theme-primary)]"
                            >
                              <FileTextIcon className="size-3.5 shrink-0 text-orange-500" aria-hidden="true" />
                              <span className="truncate">
                                {doc?.filename ?? docId}
                              </span>
                            </Link>
                            <button
                              type="button"
                              disabled={busyAction === `detach-${docId}`}
                              onClick={() => void handleDetachDocument(docId)}
                              className="shrink-0 text-xs font-medium text-muted-foreground hover:text-red-600 dark:hover:text-red-400"
                            >
                              Remove
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      No documents attached yet.
                    </p>
                  )}

                  {unattachedDocuments.length > 0 ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <label htmlFor="attach-doc-select" className="sr-only">
                        Attach document to {selectedSet.title}
                      </label>
                      <select
                        id="attach-doc-select"
                        value={effectiveAttachDocId}
                        onChange={(e) => setAttachDocId(e.target.value)}
                        className="w-full min-w-0 max-w-full flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground"
                      >
                        {unattachedDocuments.map((doc) => (
                          <option key={doc.id} value={doc.id}>
                            {doc.filename}
                          </option>
                        ))}
                      </select>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={!effectiveAttachDocId || busyAction === "attach-doc"}
                        onClick={() => void handleAttachDocument()}
                      >
                        Attach
                      </Button>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          )}
        </div>

        {/* Exam Goals & Readiness column */}
        <div className="min-w-0 space-y-4 rounded-2xl border border-border bg-card p-5 shadow-sm xl:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-foreground">Exam Goals &amp; Readiness</h3>
            <div className="flex flex-wrap gap-1" role="tablist" aria-label="Filter exam goals by status">
              {STATUS_TABS.map((tab) => {
                const selected = statusFilter === tab.value;
                return (
                  <button
                    key={tab.value}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => setStatusFilter(tab.value)}
                    className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition-colors ${
                      selected
                        ? "bg-foreground text-background"
                        : "bg-muted/60 text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>
          </div>

          {filteredExams.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border bg-muted/30 p-5 text-center">
              <p className="text-sm font-semibold text-foreground">
                No {statusFilter === "all" ? "" : `${statusFilter} `}exam goals yet
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {studySets.length > 0
                  ? "Add an exam goal to compute readiness, urgency, and daily study targets."
                  : "Create a study set first, then attach an exam goal to it."}
              </p>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                {filteredExams.map((goal) => {
                  const selected = activeSelectedExam?.id === goal.id;
                  return (
                    <button
                      key={goal.id}
                      type="button"
                      onClick={() => setSelectedExamId(goal.id)}
                      className={`min-w-0 max-w-full rounded-xl border px-3 py-2 text-left text-xs transition-colors ${
                        selected
                          ? "border-[var(--theme-primary)] bg-[var(--theme-primary)]/10 text-foreground"
                          : "border-border bg-background hover:bg-muted/45 text-muted-foreground"
                      }`}
                    >
                      <span className="block break-words font-semibold text-foreground">
                        {goal.title}
                      </span>
                      <span className="mt-0.5 block text-[11px]">
                        {formatDateTimeShort(goal.exam_date)}
                      </span>
                    </button>
                  );
                })}
              </div>

              {activeSelectedExam ? (
                <div className="min-w-0 space-y-4 rounded-2xl border border-border bg-background/70 p-4 sm:p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h4 className="break-words text-base font-bold text-foreground">
                          {activeSelectedExam.title}
                        </h4>
                        {visiblePlan ? (
                          <span
                            className={`rounded-full border px-2.5 py-0.5 text-[11px] font-bold ${URGENCY_STYLES[visiblePlan.urgency].badgeClass}`}
                          >
                            {URGENCY_STYLES[visiblePlan.urgency].label}
                          </span>
                        ) : null}
                      </div>
                      <p className="mt-1 break-words text-xs text-muted-foreground">
                        {visiblePlan
                          ? `${visiblePlan.study_set_title} · ${formatCountdown(visiblePlan.days_remaining, visiblePlan.is_overdue)} · `
                          : ""}
                        {formatDateTimeShort(activeSelectedExam.exam_date)} · Target{" "}
                        {Math.round(activeSelectedExam.target_readiness * 100)}%
                        {activeSelectedExam.daily_study_minutes
                          ? ` · ${activeSelectedExam.daily_study_minutes} min/day`
                          : ""}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setEditingExamId(activeSelectedExam.id);
                          setEditExamTitle(activeSelectedExam.title);
                          setEditExamDate(
                            toDatetimeLocalValue(activeSelectedExam.exam_date),
                          );
                          setEditExamTargetPct(
                            Math.round(activeSelectedExam.target_readiness * 100),
                          );
                          setEditExamMinutes(
                            activeSelectedExam.daily_study_minutes !== null
                              ? String(activeSelectedExam.daily_study_minutes)
                              : "",
                          );
                        }}
                      >
                        Edit
                      </Button>
                      {activeSelectedExam.status !== "completed" ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busyAction === `status-${activeSelectedExam.id}`}
                          onClick={() =>
                            void handleUpdateExamStatus(activeSelectedExam, "completed")
                          }
                        >
                          <CheckCircle2Icon className="mr-1 size-3.5 text-emerald-600" aria-hidden="true" />
                          Complete
                        </Button>
                      ) : (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busyAction === `status-${activeSelectedExam.id}`}
                          onClick={() =>
                            void handleUpdateExamStatus(activeSelectedExam, "active")
                          }
                        >
                          Reactivate
                        </Button>
                      )}
                      {activeSelectedExam.status !== "archived" ? (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busyAction === `status-${activeSelectedExam.id}`}
                          onClick={() =>
                            void handleUpdateExamStatus(activeSelectedExam, "archived")
                          }
                        >
                          Archive
                        </Button>
                      ) : null}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        aria-label={`Delete exam ${activeSelectedExam.title}`}
                        disabled={busyAction === `delete-exam-${activeSelectedExam.id}`}
                        onClick={() => void handleDeleteExam(activeSelectedExam)}
                      >
                        <Trash2Icon className="size-3.5 text-red-600 dark:text-red-400" aria-hidden="true" />
                      </Button>
                    </div>
                  </div>

                  {editingExamId === activeSelectedExam.id ? (
                    <form
                      onSubmit={(e) => void handleSaveExamEdit(e)}
                      className="grid gap-3 rounded-xl border border-border bg-muted/30 p-3.5 sm:grid-cols-2"
                    >
                      <div>
                        <label
                          htmlFor="edit-exam-title"
                          className="mb-1 block text-xs font-medium text-foreground"
                        >
                          Title
                        </label>
                        <input
                          id="edit-exam-title"
                          type="text"
                          maxLength={160}
                          required
                          value={editExamTitle}
                          onChange={(e) => setEditExamTitle(e.target.value)}
                          className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm text-foreground"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="edit-exam-date"
                          className="mb-1 block text-xs font-medium text-foreground"
                        >
                          Exam date &amp; time
                        </label>
                        <input
                          id="edit-exam-date"
                          type="datetime-local"
                          required
                          value={editExamDate}
                          onChange={(e) => setEditExamDate(e.target.value)}
                          className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm text-foreground"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="edit-exam-target"
                          className="mb-1 block text-xs font-medium text-foreground"
                        >
                          Target readiness ({editExamTargetPct}%)
                        </label>
                        <input
                          id="edit-exam-target"
                          type="range"
                          min={50}
                          max={99}
                          value={editExamTargetPct}
                          onChange={(e) => setEditExamTargetPct(Number(e.target.value))}
                          className="w-full accent-[var(--theme-primary)]"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="edit-exam-minutes"
                          className="mb-1 block text-xs font-medium text-foreground"
                        >
                          Daily budget (min)
                        </label>
                        <input
                          id="edit-exam-minutes"
                          type="number"
                          min={5}
                          max={480}
                          value={editExamMinutes}
                          onChange={(e) => setEditExamMinutes(e.target.value)}
                          placeholder="Optional"
                          className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm text-foreground"
                        />
                      </div>
                      <div className="flex justify-end gap-2 sm:col-span-2">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setEditingExamId(null)}
                        >
                          Cancel
                        </Button>
                        <Button
                          type="submit"
                          size="sm"
                          disabled={busyAction === "edit-exam"}
                        >
                          Save exam
                        </Button>
                      </div>
                    </form>
                  ) : null}

                  {!visiblePlan && !planFetchError ? (
                    <p className="text-xs text-muted-foreground">
                      Calculating exam readiness...
                    </p>
                  ) : visiblePlan ? (
                    <div className="space-y-4">
                      <div>
                        <div className="mb-1.5 flex items-baseline justify-between gap-2 text-xs">
                          <span className="font-semibold text-foreground">
                            Estimated Readiness
                          </span>
                          <span className="font-bold text-foreground">
                            {visiblePlan.readiness_score}% /{" "}
                            {Math.round(visiblePlan.exam.target_readiness * 100)}% goal
                          </span>
                        </div>
                        <div
                          className="h-2.5 w-full overflow-hidden rounded-full bg-muted"
                          role="progressbar"
                          aria-valuenow={Math.round(visiblePlan.readiness_score)}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-label="Estimated exam readiness"
                        >
                          <motion.div
                            className={`h-full rounded-full ${URGENCY_STYLES[visiblePlan.urgency].barClass}`}
                            initial={false}
                            animate={{
                              width: `${Math.min(100, Math.max(0, visiblePlan.readiness_score))}%`,
                            }}
                            transition={{ duration: reduceMotion ? 0 : 0.35 }}
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                        <div className="min-w-0 rounded-xl border border-violet-500/25 bg-violet-500/5 p-3">
                          <p className="text-[11px] font-semibold text-violet-700 dark:text-violet-300">
                            Cards today
                          </p>
                          <p className="mt-1 text-lg font-bold text-foreground">
                            {visiblePlan.recommended_cards_today}
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            {visiblePlan.due_now_cards} due now
                          </p>
                        </div>
                        <div className="min-w-0 rounded-xl border border-amber-500/25 bg-amber-500/5 p-3">
                          <p className="text-[11px] font-semibold text-amber-800 dark:text-amber-300">
                            Weak quiz today
                          </p>
                          <p className="mt-1 text-lg font-bold text-foreground">
                            {visiblePlan.recommended_weak_questions_today}
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            {visiblePlan.weak_question_count} weak total
                          </p>
                        </div>
                        <div className="min-w-0 rounded-xl border border-border bg-card p-3">
                          <p className="text-[11px] font-semibold text-muted-foreground">
                            Card breakdown
                          </p>
                          <p className="mt-1 text-sm font-bold text-foreground">
                            {visiblePlan.total_cards} total
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            {visiblePlan.due_before_exam_cards} upcoming · {visiblePlan.new_cards} new
                          </p>
                        </div>
                        <div className="min-w-0 rounded-xl border border-border bg-card p-3">
                          <p className="text-[11px] font-semibold text-muted-foreground">
                            Signals
                          </p>
                          <p className="mt-1 text-sm font-bold text-foreground">
                            {formatPercent(visiblePlan.predicted_card_retention)} recall
                          </p>
                          <p className="text-[11px] text-muted-foreground">
                            {formatPercent(visiblePlan.quiz_accuracy)} quiz acc
                          </p>
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-2.5">
                        <Button
                          type="button"
                          disabled={
                            busyAction === `launch-fc-${activeSelectedExam.id}` ||
                            visiblePlan.total_cards === 0
                          }
                          onClick={() => void handleLaunchFlashcards(activeSelectedExam)}
                        >
                          <BrainIcon className="mr-1.5 size-4" aria-hidden="true" />
                          {busyAction === `launch-fc-${activeSelectedExam.id}`
                            ? "Loading..."
                            : `Review due flashcards (${visiblePlan.due_now_cards})`}
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          disabled={
                            busyAction === `launch-quiz-${activeSelectedExam.id}` ||
                            visiblePlan.documents.length === 0
                          }
                          onClick={() => void handleLaunchWeakQuiz(activeSelectedExam)}
                        >
                          <CircleHelpIcon className="mr-1.5 size-4" aria-hidden="true" />
                          {busyAction === `launch-quiz-${activeSelectedExam.id}`
                            ? "Loading..."
                            : "Practice weak-topic quiz"}
                        </Button>
                      </div>

                      {visiblePlan.documents.length > 0 ? (
                        <div className="space-y-2 border-t border-border pt-3">
                          <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                            Material Priority Order
                          </p>
                          <ul className="space-y-1.5">
                            {visiblePlan.documents.map((doc) => (
                              <li key={doc.document_id} className="min-w-0">
                                <Link
                                  href={`/dashboard/study/${doc.document_id}`}
                                  className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-card px-3 py-2 text-xs transition-colors hover:bg-muted/50"
                                >
                                  <span className="flex min-w-0 max-w-full items-center gap-2 font-semibold text-foreground">
                                    <FileTextIcon className="size-3.5 shrink-0 text-orange-500" aria-hidden="true" />
                                    <span className="truncate">{doc.filename}</span>
                                  </span>
                                  <span className="text-muted-foreground">
                                    {doc.due_now_cards} due · {doc.weak_question_count} weak ·{" "}
                                    {formatPercent(doc.predicted_retention)} recall
                                  </span>
                                </Link>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
