export type DocumentListItem = {
  id: string;
  filename: string;
  status: DocumentProcessingStatus;
  created_at: string;
  updated_at: string;
  page_count: number | null;
  summary_ready: boolean;
  flashcard_count: number;
  quiz_ready: boolean;
};

export type SummaryLibraryItem = {
  document_id: string;
  filename: string;
  document_created_at: string;
  summary_created_at: string;
  page_count: number | null;
  overview: string;
  topics: string[];
  key_takeaways: string[];
  important_terms: string[];
  topic_count: number;
};

export type DocumentProcessingStatus =
  | "PENDING"
  | "PROCESSING"
  | "EXTRACTING"
  | "CHUNKING"
  | "EMBEDDING"
  | "ANALYZING"
  | "GENERATING"
  | "VALIDATING"
  | "COMPLETED"
  | "FAILED";

export type SchedulerAlgorithm = "sm2" | "fsrs";
export type FSRSState = "new" | "learning" | "review" | "relearning";
export type FlashcardRating = "again" | "hard" | "good" | "easy";

export type ScheduledIntervalPreview = {
  scheduled_days: number;
  next_review_date: string;
  state_after: FSRSState;
};

export type FlashcardSchedulePreview = {
  flashcard_id: string;
  scheduler_used: SchedulerAlgorithm;
  intervals: Record<FlashcardRating, ScheduledIntervalPreview>;
};

export type FlashcardReviewItem = {
  id: string;
  flashcard_id: string;
  rating: FlashcardRating;
  scheduler_used: SchedulerAlgorithm;
  reviewed_at: string;
  elapsed_days: number;
  scheduled_days: number;
  review_duration_ms: number | null;
  state_before: FSRSState;
  state_after: FSRSState;
  stability_after: number | null;
  difficulty_after: number | null;
  shadow_scheduled_days: number | null;
  shadow_stability: number | null;
  shadow_difficulty: number | null;
  shadow_state: FSRSState | null;
};

export type FlashcardReviewList = {
  flashcard_id: string;
  reviews: FlashcardReviewItem[];
  next_before_reviewed_at: string | null;
};

export type StudyFlashcard = {
  id: string;
  front: string;
  back: string;
  order_index: number;
  next_review_date: string;
  interval: number;
  repetition: number;
  easiness_factor: number;
  scheduler_used?: SchedulerAlgorithm;
  fsrs_state?: FSRSState;
  fsrs_stability?: number | null;
  fsrs_difficulty?: number | null;
  fsrs_lapses?: number;
};

export type StudyQuizQuestion = {
  id: string;
  question: string;
  options: string[];
  correct_answer_index: number;
  explanation: string;
  order_index: number;
};

export type QuizAttemptSummary = {
  id: string;
  documentId: string;
  score: number;
  totalQuestions: number;
  incorrectQuestionIds: string[];
  createdAt: string;
};

export type StudyDocument = {
  id: string;
  filename: string;
  status: DocumentProcessingStatus;
  created_at: string;
  summary: string | null;
  summary_data: {
    overall_overview: string;
    detailed_sections: Array<{
      topic_title: string;
      key_points: string[];
      important_terms_and_definitions: string[];
    }>;
  } | null;
  flashcards: StudyFlashcard[];
  quiz: StudyQuizQuestion[];
};

export type UserStats = {
  total_documents: number;
  total_flashcards: number;
  avg_quiz_score: number;
  streak_days: number;
  streak_activity: boolean[];
};

export type QueueItem = {
  title: string;
  subtitle: string;
  badge: string;
  color: string;
  text_color: string;
};

export type UserQueue = {
  tasks: QueueItem[];
};

export type UserPreferences = {
  id: string;
  theme: string;
  daily_review_goal: number;
  sm2_aggressiveness: number;
  scheduler_algorithm?: SchedulerAlgorithm;
  desired_retention?: number;
  fsrs_available?: boolean;
};

export type UserRole = "admin" | "user";
export type AccountAccessState = "active" | "pending" | "suspended";

export type UserAccessStatus = {
  clerk_user_id: string;
  email: string | null;
  full_name: string;
  role: UserRole;
  is_admin: boolean;
  approved: boolean;
  suspended: boolean;
  status: AccountAccessState;
};

export type ManagedUser = {
  clerk_user_id: string;
  email: string | null;
  first_name: string | null;
  last_name: string | null;
  full_name: string;
  image_url: string | null;
  role: UserRole;
  approved: boolean;
  suspended: boolean;
  status: AccountAccessState;
  created_at: string | null;
  last_sign_in_at: string | null;
};

export type PendingInvitation = {
  id: string;
  email_address: string;
  role: UserRole;
  status: string;
  created_at: string | null;
  expires_at: string | null;
};

export type AdminUserSummaryCounts = {
  total_users: number;
  active_users: number;
  pending_users: number;
  suspended_users: number;
  admin_users: number;
  pending_invitations: number;
};

export type AdminUsersOverview = {
  users: ManagedUser[];
  invitations: PendingInvitation[];
  counts: AdminUserSummaryCounts;
};

export type ExamUrgency = "on_track" | "needs_focus" | "urgent" | "exam_passed";
export type ExamStatus = "active" | "completed" | "archived";
export type ExamStatusFilter = ExamStatus | "all";

export type PlannerCapabilities = {
  exam_planner_enabled: boolean;
};

export type StudySet = {
  id: string;
  title: string;
  description: string | null;
  document_ids: string[];
  document_count: number;
  created_at: string;
  updated_at: string;
};

export type StudySetDocumentSummary = {
  id: string;
  filename: string;
  status: DocumentProcessingStatus;
  created_at: string;
};

export type ExamGoal = {
  id: string;
  study_set_id: string;
  title: string;
  exam_date: string;
  target_readiness: number;
  daily_study_minutes: number | null;
  status: ExamStatus;
  created_at: string;
  updated_at: string;
};

export type StudySetDetail = StudySet & {
  documents: StudySetDocumentSummary[];
  exams: ExamGoal[];
};

export type DocumentStudyPriority = {
  document_id: string;
  filename: string;
  due_now_cards: number;
  pending_cards: number;
  weak_question_count: number;
  predicted_retention: number | null;
  priority_score: number;
};

export type ExamStudyPlan = {
  exam: ExamGoal;
  study_set_title: string;
  readiness_score: number;
  urgency: ExamUrgency;
  days_remaining: number;
  is_overdue: boolean;
  total_cards: number;
  due_now_cards: number;
  due_before_exam_cards: number;
  new_cards: number;
  predicted_card_retention: number | null;
  quiz_accuracy: number | null;
  weak_question_count: number;
  recommended_cards_today: number;
  recommended_weak_questions_today: number;
  documents: DocumentStudyPriority[];
};

export type PlannerOverview = {
  active_exams: ExamStudyPlan[];
  total_active_exams: number;
};

export type CreateStudySetPayload = {
  title: string;
  description?: string | null;
  document_ids?: string[];
};

export type UpdateStudySetPayload = {
  title?: string;
  description?: string | null;
};

export type CreateExamGoalPayload = {
  study_set_id: string;
  title: string;
  exam_date: string;
  target_readiness?: number;
  daily_study_minutes?: number | null;
  status?: ExamStatus;
};

export type UpdateExamGoalPayload = {
  study_set_id?: string;
  title?: string;
  exam_date?: string;
  target_readiness?: number;
  daily_study_minutes?: number | null;
  status?: ExamStatus;
};
