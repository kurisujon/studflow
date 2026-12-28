# Studflow Execution Checklist

This file tracks the current implementation state and the next practical work to ship.

Read it alongside:

1. `docs/GUARDRAILS.md`
2. `docs/architecture.md`
3. `docs/agents.md`
4. `docs/roadmap.md`

## Implemented Foundation

### Frontend
- [x] Next.js App Router project with TypeScript, TailwindCSS, and shadcn/ui patterns
- [x] Clerk authentication and route protection
- [x] Homepage, upload flow, dashboard, and study workspace routes
- [x] Dashboard document listing
- [x] Processing-status polling and upload completion flow

### Backend
- [x] FastAPI application bootstrapped and routed from `backend/main.py`
- [x] PostgreSQL-backed persistence with SQLModel and Alembic
- [x] Redis and Celery async document processing
- [x] Supabase Storage upload and download pipeline
- [x] PDF/DOCX extraction and chunking

### AI Study Flow
- [x] Gemini integration with structured schema validation
- [x] Summary generation
- [x] Flashcard generation
- [x] Quiz generation
- [x] Study payload persistence and retrieval

### Study Workspace
- [x] Summary tab
- [x] Interactive flashcard UI
- [x] Multiple-choice quiz UI with instant scoring
- [x] Annotations and highlights
- [x] Notes and note restore/delete flow
- [x] AI explain-selection flow
- [x] AI history
- [x] Related learning videos
- [x] Theme settings

## Completed Implementation and Residual Validation

### Active Learning Hubs (Global Study Center)

Goal: Evolve the global sidebar pages (Flashcards and Quizzes) from static, redundant lists into dynamic, spaced-repetition and mixed-practice hubs.

#### Backend: Spaced Repetition & Mixed Practice
- [x] Add SRS (Spaced Repetition System) fields to the Flashcard model (`interval`, `repetition`, `easiness_factor`, `next_review_date`)
- [x] Create `GET /api/study/flashcards/due` endpoint to fetch global flashcards due for review across all documents
- [x] Create `POST /api/study/flashcards/{id}/review` endpoint to update SRS stats based on user rating (Again, Hard, Good, Easy)
- [x] Create `GET /api/study/quizzes/mixed` endpoint to generate a cross-document quiz (prioritizing weakest topics from past attempts)

#### Frontend: Daily Review & Challenge Mode
- [x] Redesign `/dashboard/flashcards/page.tsx` into a Daily Review Hub (showing cards due today)
- [x] Implement SRS review interface (flashcard flipper with rating buttons: Again, Hard, Good, Easy)
- [x] Redesign `/dashboard/quizzes/page.tsx` into a Challenge Mode Hub
- [x] Implement multi-document mixed quiz UI leveraging the weakest-topic history

### Study Workspace UI Refinement

Goal: make Studflow feel calmer, more editorial, and more focused for long-form reading before adding new backend scope.

#### Reading Surface
- [x] Constrain summary reading width so long-form content feels document-like instead of dashboard-wide
- [x] Separate the shared 1080px summary shell from the centered 88ch prose measure so Overview, Detailed Topic, and Further Study use the available space without producing overly long text lines
- [x] Define a dedicated typography scale for study content: headings, section labels, paragraph text, terms, and helper copy
- [x] Reduce visual noise in the study workspace background and keep the reading surface visually primary
- [x] Standardize spacing between topic sections, notes, AI panels, and related-video areas

#### Workspace Hierarchy
- [x] Make the summary pane the main visual anchor of the study screen
- [x] Demote secondary tools so notes, AI, and videos support reading instead of competing with it
- [x] Standardize meta labels, tab labels, empty states, and utility actions across the workspace
- [x] Review mobile behavior so side panels and tool surfaces collapse cleanly without clutter

#### Interaction Polish
- [x] Add a focused reading mode that reduces non-essential chrome while studying
- [x] Tighten hover, focus, and selected states for annotations, tabs, and study controls
- [x] Ensure transitions stay subtle and purposeful inside the study workspace
- [x] Audit keyboard interaction affordances so shortcuts still feel intentional after layout cleanup

#### Component Cleanup
- [x] Replace repeated inline visual patterns with reusable workspace presentation primitives where practical
- [x] Align summary, flashcard, and quiz containers to one visual system
- [x] Keep homepage styling decisions from leaking into the actual study-reading experience

#### Validation
- [x] Verify desktop reading comfort on long summaries
- [x] Verify mobile layout for `/dashboard/study/[id]`
- [x] Confirm no backend API contract changes are introduced by UI refinement
- [x] Run frontend lint/validation after each meaningful UI batch
- [ ] Re-verify the widened summary shell at 1440px, 1024px, 768px, and 390px after the 2026-08-01 container adjustment

## Next Features After UI

These are intentionally sequenced after the UI refinement workstream:

- [x] Save AI answer as flashcard
- [x] Quiz attempt history with weak-topic review
- [x] Document-level Q&A grounded in extracted document chunks

## Current Priority: Persistent Conversational Assistant

Goal: replace isolated AI report sessions with durable, ownership-safe conversations while preserving verified source metadata.

### Phase 1 — Conversation Foundation
- [x] Add additive conversation, ordered-message, and structured-citation tables
- [x] Add Clerk-owned conversation CRUD and message-history endpoints
- [x] Add document-only, history-aware RAG message generation
- [x] Persist successful user/assistant turns and citations atomically
- [x] Build citations from real retrieved document chunk UUIDs
- [x] Keep legacy Ask AI and AI History contracts available during rollout
- [x] Add conversation deletion to terminal document deletion
- [x] Add backend unit-test discovery to CI

### Phase 2 — Persistent Conversation Interface
- [x] Replace report-style AI result cards with canonical conversation history
- [x] Add conversation selection, new-chat creation, and backward history pagination
- [x] Send selected highlight or note context as intent while preserving verified document citations
- [x] Keep a single message scroll region with a persistent composer and responsive panel
- [x] Keep the study assistant panel viewport-bounded on desktop and mobile, with internally scrollable message history and a persistent composer
- [x] Add safe formatted-answer rendering, structured source cards, follow-up prompts, copy, retry, and save-as-flashcard actions
- [x] Preserve the synchronous document-only contract and legacy compatibility endpoints
- [x] Repair incomplete legacy search indexes with an embedding-only task that preserves completed status and existing study materials
- [x] Normalize contradictory insufficient-evidence AI outputs into a deterministic citation-free fallback while preserving grounded citation validation and atomic turn persistence
- [x] Retry malformed `ConversationAnswer` output once, preserve the existing stable 502 and atomic no-partial-write behavior on exhaustion, and cover chronological second-turn persistence
- [x] Prevent post-commit detached assistant responses by capturing the flushed assistant UUID as a scalar, with a default-expiring real-session regression
- [x] Allow soft-deleting individual chat sessions from the visible list while preserving stored messages for bounded cross-session discussion memory and keeping request-scope and selection carry-forward isolated to the active session

### Later Phases
- [x] Add page-aware PDF chunking and controlled legacy-document reindexing
- [x] Propagate verified PDF page numbers through active-generation document citations
- [x] Keep document retrieval selected while rejecting Web and Hybrid before AI generation or persistence
- [x] Add verified Google Search grounding with document, web, and hybrid modes (approved 2026-10-28 — implemented and enabled in Phase E)
- [ ] Add authenticated streaming after the synchronous contract is stable

## Phase A: AI Architecture Cleanup (Current Priority)

Goal: Harden the AI architecture to decouple generative orchestration from domain persistence, improve observability, and increase reliability without changing product behavior.

### Step 1: AI Provider Abstraction
- [x] Extract Gemini API client, retry loops, and key rotation out of `ai_service.py` into a dedicated `llm_provider.py` module.
- [x] Ensure `ai_service.py` handles only prompt construction and schema declaration.

### Step 2: Strict Domain Boundary Enforcement
- [x] Define explicit internal domain models mapping to raw LLM output schemas
- [x] Implement validation and sanitation logic before converting LLM outputs to domain models
- [x] Refactor `services/documents.py` and `services/ai_chat.py` to depend only on sanitized internal domain models.

### Step 3: Granular Observability & Telemetry
- [x] Introduce a standardized structured logging decorator for LLM calls.
- [x] Log generation duration, attempt counts, token usage, and fallback models.

### Step 4: Fallback & Default Hardening
- [x] Audit generation functions for graceful retry exhaustion handling.
- [x] Return defined deterministic fallback states instead of bubbling up raw SDK errors.

### Step 6: Security & Isolation
- [x] Mitigate prompt injection by delimiting untrusted document text in AI prompts.
- [x] Enforce Row-Level Security (RLS) with Clerk user IDs across all tenant tables.

### Phase A Step 5: Verification & Gate
- [x] Run backend test suite.
- [x] Run frontend linter and production build (or explicitly justify skipping).
- [x] Verify no regressions in legacy document handling.
- [x] Review diff against `docs/GUARDRAILS.md`.


## Phase B: Evidence-Grounded Output (Completed)

Goal: Enforce strict semantic validation of AI citations against retrieved document chunks before presenting them to the user.

- [x] B1: Controlled Evidence IDs (1-indexed identifiers mapped to chunks)
- [x] B2: Claim-Level Structured Output (LLM outputs distinct claims with citation arrays)
- [x] B3: Citation Validation (Model-assisted semantic citation evaluation)
- [x] B4: Retrieval Quality Threshold (Short-circuit model if retrieval quality is too low)
- [x] B5: Abstention States (Add deterministic `status` to ChatAnswer and persist)
- [x] B6: Unsupported-Claim Defense (Filter claims based on strict validation policy)
- [x] Phase B Verification & Gate (Holistic pipeline test and frontend alignment)

## Phase B.1: Evidence-Aware Hybrid Tutoring (Completed)

- [x] Route document, teaching, clarification, insufficient, and mixed answers through isolated internal paths
- [x] Require semantic citation validation for every document claim while keeping general teaching citation-free and visibly labeled
- [x] Support formulas, worked examples, practical explanations, and natural follow-ups without weakening explicit document-only behavior
- [x] Clarify ambiguous source notation and preserve valid teaching when a mixed question's document portion cannot be verified
- [x] Prevent stale selected text, fabricated citation markers, source-dependent suggestions, and cross-path provenance claims
- [x] Add mocked regression coverage for the ten approved tutoring scenarios and adversarial routing/provenance cases
- [x] Preserve public APIs, database schema, authentication, persistence, retrieval thresholds, and frozen evaluation artifacts

## Explicit Non-Goals For This Workstream

- [ ] Do not turn Studflow into a general-purpose AI toolbox
- [ ] Do not add image, voice, slide, or generic writing tools
- [ ] Do not broaden upload contracts beyond PDF and DOCX without explicit approval
- [ ] Do not introduce new dependencies or architecture layers without explicit approval

## V2.1.1 Controlled Application Release Tooling

- [x] Replace the retired frontend-only release path with a manual, protected frontend/backend/worker release workflow
- [x] Bind release compatibility checks to preflight-attested running image digests and source SHAs
- [x] Add a read-only production preflight for service, storage, queue, database, Redis, image, architecture, and rollback evidence
- [x] Add bounded Celery drain, named-service rollout, compatible-set rollback, and protected-service preservation checks
- [x] Add mocked failure coverage for worker drain, partial deploys, partial rollbacks, digest drift, source impersonation, and secret isolation
- [ ] Run the protected read-only production preflight and approve a release only after its evidence is reviewed
- [ ] Execute authenticated production smoke tests and the separately authorized live Gemini acceptance check after release

## V2.1.1 Non-BYPASSRLS Runtime Hardening

- [x] Restore immutable tenant RLS context at every request and worker transaction boundary
- [x] Authenticate Celery tenant provenance while preserving task names and positional arguments
- [x] Reject forged and legacy document jobs before database access and preserve provenance on retries
- [x] Verify backend and worker roles, runtime grants, sequences, and broker backlog during preflight
- [x] Add positive and negative PostgreSQL isolation coverage for transactions and background jobs
- [x] Document Supabase pooler, separate migration credentials, controlled cutover, and rollback
- [ ] Run protected production data/queue/role preflight before changing runtime credentials

## Recent Frontend Enhancement

### Homepage and Dashboard Enhancement

- [x] Enhance homepage hero with a more product-like upload preview
- [x] Add animated `Upload -> Generate -> Study` workflow section using the current motion stack
- [x] Upgrade homepage feature cards into a stronger bento-style layout
- [x] Add floating study icons around the hero section
- [x] Add staged motion to the study workspace preview section
- [x] Add a richer homepage dashboard preview section
- [x] Improve dashboard empty state with clearer upload guidance
- [x] Add useful dashboard summary widgets without changing backend contracts

## Phase 3: Deep Customization & Study Session Analytics (Completed)

Goal: Replace mock dashboard data with real user analytics, and give users control over their study experience.

#### Backend: Analytics & Preferences
- [x] Create `GET /api/user/stats` endpoint to calculate real study streaks, average quiz scores, and total completed reviews
- [x] Create `GET /api/user/queue` endpoint to fetch the actual pending review tasks (due flashcards and weak quizzes)
- [x] Create `UserPreferences` model to store custom study settings (e.g., SM-2 aggressiveness, dark mode preference, daily goals)
- [x] Create `GET` and `PUT` endpoints for user preferences

#### Frontend: Dashboard & Settings
- [x] Connect the `DashboardPage` widgets (Streak, Stats, Queue) to the new real-time backend endpoints
- [x] Build a `/dashboard/settings` page allowing users to configure their study algorithm variables and appearance

## Phase 4: Vector Embeddings, pgvector & Semantic RAG Infrastructure (Completed)

Goal: Scale document processing to support 100+ page documents with high precision, fast retrieval, and lowered token consumption.

### Step 4.1: Database Schema & Vector Extension (`pgvector`)
- [x] Enable `pgvector` extension in PostgreSQL database
- [x] Create Alembic migration script to add `embedding` vector column (768 dimensions for Gemini `gemini-embedding-2`) to `DocumentChunk` table
- [x] Update `backend/models/tables.py` with `Vector` type definition for SQLModel / SQLAlchemy
- [x] Expand `Document.status` enum/field to support granular orchestration states (e.g., `uploaded`, `extracting`, `chunking`, `embedding`, `analyzing`, `generating`, `validating`, `completed`, `failed`)

### Step 4.2: Embedding Service & Stateful Pipeline (`backend/services/ai_service.py`)
- [x] Implement batch embedding generator function `generate_embeddings_batch(chunks: list[str])` using Gemini API (`gemini-embedding-2`)
- [x] Update Celery task `process_document_task` to be **stateful and resumable** (e.g., if embedding fails at chunk 81, retry starts at 81, not 0)
- [x] Implement Celery-native AI Agent Orchestration pipeline that reads the current DB state, executes the next stage, and updates the state
- [x] Tune Celery worker soft/hard time limits (`task_soft_time_limit=300`, `task_time_limit=600`) to guarantee stability on 100+ page uploads

### Step 4.3: Semantic Vector Search & RAG Service (`backend/services/documents.py`)
- [x] Implement `search_similar_chunks(document_id, query_embedding, top_k=5)` using `pgvector` cosine similarity search
- [x] Upgrade `Ask AI` endpoint (`POST /api/documents/{id}/ask`) to retrieve semantic top-K chunks via RAG agent retrieval

### Step 4.4: Agent Orchestration, Synthesis & Quality Control
- [x] Build multi-step Agent reasoning loop for long documents (decomposing 100+ page PDFs into structured sub-topic tasks)
- [x] Enforce strict pipeline: `Retrieved Context -> Semantic Generation -> Pydantic Validation -> Quality Verification -> Final Result`
- [x] Optimize summary, flashcard, and quiz generation prompts to utilize top semantic vector clusters
- [x] Run backend verification tests (`unittest` / `py_compile`) validating resumability, vector storage, RAG retrieval, and quality control orchestration

## Phase C: Evaluation Foundation (Completed)

Goal: Stop relying on "tests pass" and start measuring actual RAG and AI quality to prepare for Phase D chunking changes.

- [x] C1: Golden evaluation dataset
- [x] C2: Retrieval evaluation
- [x] C2.1: Threshold analysis
- [x] C3: Answer evaluation infrastructure
- [x] C3: Certified live baseline (24/24 with zero unresolved infrastructure failures)
- [x] C4: Groundedness evaluation infrastructure
- [x] C4: Certified live evaluation after C3 baseline closure
- [x] C5: Citation accuracy evaluation infrastructure
- [x] C5: Certified live evaluation after C3 baseline closure
- [x] C6: Regression runner
- [x] C7: CI integration

## Phase D: Chunking Strategy & Hyperparameter Tuning (Completed)

Goal: Begin systematic chunking experiments and threshold tuning evaluating candidate runs against frozen baseline.

*Status: Completed. The existing chunking strategy performs perfectly against the C3/C4/C5 evaluation baselines, requiring no further optimization.*

### Production Stabilization
- [x] Add `lru_cache` to Clerk JWKS fetch to prevent rate limit 500s
- [x] Rename eval scripts to prevent pytest collection errors that broke CI/CD
- [x] Disable psycopg3 prepared statements for PgBouncer compatibility to fix intermittent 500s on the status polling route

## Phase 12: Documents Library Redesign (Completed)

- [x] Redesign `document-list-view.tsx` to replace `ResourceCard` with `ResourceRow`
- [x] Update `LibraryStats` with `shadow-sm` and `rounded-xl`
- [x] Add `variant="icon"` prop to `DeleteDocumentButton` and `RetryDocumentButton`

## Phase 13: Study Workspace Shell Refinement (Completed)

- [x] Strip `bg-card`, `border`, and `shadow-sm` from left sidebar material context and navigation menu.
- [x] Remove `shadow-sm` from the main reading area container to flatten the UI.
- [x] Swap hardcoded `text-primary` colors for `var(--theme-primary)` in the workspace shell.

## Phase 14: Summary Library Refinement (Completed)

- [x] Redesign `summary-library-view.tsx` to replace the heavy grid layout (`SummaryCard`) with a single-column list view (`SummaryRow`)
- [x] Replace heavy shadows and glow effects on `FeaturedSummary` with a cleaner `shadow-sm` and `rounded-xl`
- [x] Remove heavy shadows from `EmptyLibrary` to adhere to minimalist constraints

## Phase 15: Settings Page Refinement (Completed)

- [x] Replace legacy gradients and inline layout CSS in `frontend/app/(app)/dashboard/settings/page.tsx` with the `DashboardFeatureShell` component
- [x] Add a `"settings"` tone to `DashboardFeatureShell` and flatten its main header to use `shadow-sm` and `rounded-xl`
- [x] Strip inline styles from `frontend/components/settings-form.tsx` and migrate to Tailwind CSS with clean borders, backgrounds, and hover states

## V2.1.1 RLS Runtime Transition Tooling

- [x] Preserve the strict post-cutover production preflight contract
- [x] Add protected manual S0 legacy → S1 hardened/legacy DB → S2 hardened/app_user → S3 frontend transition tooling
- [x] Require immutable current and target source-to-digest attestation
- [x] Verify candidate pooler authentication and zero null/blank document owners before service mutation
- [x] Reconcile `app_user` to exact runtime CRUD while denying `users`, `alembic_version`, and public sequences
- [x] Stop API producers and prove stable visible/unacknowledged queue drain before each worker boundary
- [x] Restore legacy credentials before any legacy image during automatic rollback
- [x] Add symbolic success, audit failure, drain failure, role failure, and rollback-order tests
- [x] Run the protected transition in an approved production maintenance window (executed 2026-11-01 per `docs/roadmap.md`)
- [ ] Rerun the unchanged strict production preflight after cutover

## Phase E: Verified Web Grounding & Conversational Turns (Merged & Active with `WEB_GROUNDING_ENABLED=true`)

Goal: let the study assistant answer beyond the uploaded document using cited web sources, and reply naturally to conversational turns, without allowing uncited or invented facts. Rules are defined in `docs/GUARDRAILS.md` § Verified Web Grounding.

Prerequisite: the V2.1.1 RLS runtime transition and the deployment of the Phase B.1 hybrid tutoring build to production.

### E1: Conversational Turn Handling
- [x] Deterministically detect pure acknowledgement/greeting/closing turns before retrieval
- [x] Return a short claim-free, citation-free reply without document retrieval or web search
- [x] Stop pronoun-only matches (e.g. "that was good thanks") from inheriting source-specific scope

### E2: Web Retrieval Provider
- [x] Add a Google Search grounding call to `llm_provider.py` with retry and model fallback
- [x] Build the web source registry (`w_XX`) only from grounding metadata URLs/titles with SSRF-guarded server-side excerpt verification
- [x] Enforce `https`, derive domain, bound excerpts, and wrap web text in `UntrustedDataBoundary`
- [x] Send only the student's question to search (no document text, selections, notes, or identifiers)

### E3: Web and Hybrid Generation Paths
- [x] Add `WEB` generation path and `web` claim provenance with web-only evidence IDs
- [x] Strip model-authored URLs and citation markers; reject unknown evidence IDs
- [x] Run semantic citation evaluation and unsupported-claim filtering for web claims
- [x] Hybrid: document retrieval first, web for the remaining gap, independently validated paths
- [x] Keep explicit document-only requests on the strict document path with no web search
- [x] Gate `web`/`hybrid` behind `WEB_GROUNDING_ENABLED` (preserving 409 when disabled; enabled by default via #15)

### E4: Persistence, Limits, and API
- [x] Persist web citations with `source_type="web"`, URL, title, and bounded excerpt (domain derived on read)
- [x] Add per-user web/hybrid daily rate limiting through configuration (`WEB_GROUNDING_DAILY_LIMIT`)
- [x] Preserve existing response shapes and document-mode behavior, plus `GET /api/ai/capabilities`

### E5: Frontend
- [x] Enable Web and Hybrid source options when `GET /api/ai/capabilities` reports the backend flag is on
- [x] Render separate "From your document" and "From the web" citation sections with validated `https` external links
- [x] Show sanitized Google Search attribution inside a scriptless sandboxed iframe (`sandbox=""`)

### E6: Verification & Gate
- [x] Unit tests: fabricated links, unknown IDs, cross-provenance citations, prompt-injection web content, SSRF/DNS rebinding, privacy of search queries, conversational turns
- [x] Confirm document-mode C6 regression gate still passes against `c3_baseline_v2`
- [x] Backend tests, frontend lint/build, independent security review
- [ ] Authenticated production acceptance after separate deployment approval

## Post-Phase E Landings on `main` (2026-11-01 to 2026-11-17)

- [x] Enable `WEB_GROUNDING_ENABLED=true` default (`#15`), parallelize `hybrid`/`web` retrieval in `backend/services/ai_chat.py`, and raise `proxyTimeout: 180_000` in `frontend/next.config.ts` (`#16`)
- [x] Redesign Study Workspace AI assistant sidebar (docked/collapsible panel, spring animations, notes active-tab indicator, topic page navigation animations, and flashcard active-recall polish)
- [x] Enforce admin-provisioned access, Clerk allowlist sync, `/access-restricted` gate, invite-only `/sign-up`, and `/dashboard/admin` user management (`backend/api/routes/admin.py`, `backend/services/clerk_users.py`, `GET /api/user/access-status`)
- [x] Support multi-format study uploads (`.pdf`, `.docx`, `.pptx`, `.epub`, `.txt`, `.md`, `.csv`, `.rtf`, `.html`, `.htm`) and add JWT leeway (`180`s) + `skipCache` for large file uploads
- [x] Optimize summary synthesis and add modern Gemini fallback model defaults with per-key and per-model cooldowns in `backend/services/llm_provider.py`
- [x] Add route loading skeletons across `/dashboard/*` and `/upload`, enable Next.js `experimental.staleTimes` client router cache (`dynamic: 120`, `static: 300`), intent prefetching, and `invalidateAppCache` (`frontend/app/actions/cache.ts`)
- [x] Redirect already signed-in users away from `/sign-in` safely (`resolveSafeRedirectPath`) and guard Clerk `setActive()` completion transition (`SignInView`, `f0b4948`)

## Local Workspace Follow-Ups (2026-11-17)

- [ ] Clean up untracked local scratch scripts/logs in repository root before committing docs updates

## Phase F: Trust & Study-Loop Depth (Implemented on `main` @ `7de67a8`, Pre-Deploy — see `docs/phase-f-spec.md`)

### Prerequisite: Local RLS Test Environment
- [x] Add `docker-compose.test.yml` (`pgvector/pgvector:pg16` with healthcheck) and `app_role` init script (`deploy/postgres-test/01-init-app-role.sql`) matching `pipeline.yml:135-152`
- [x] Document the one-command local RLS test run (`scripts/run_local_rls_tests.py`) in `docs/cicd.md`
- [x] Verify `backend/eval/test_rls_integration.py` and `backend/eval/test_rls_mid_request_commit.py` pass locally against PostgreSQL `app_role`
- [x] Add a unit check (`scripts/tests/test_runtime_tables_sync.py`) asserting `RUNTIME_TABLES` stays aligned across `pipeline.yml`, `scripts/runtime_database_transition.py`, `scripts/check_runtime_database.py`, `scripts/run_local_rls_tests.py`, and `backend/eval/test_rls_integration.py`

### F1: Prompt-Injection Hardening
- [x] F1.1: Add `system_instruction` support to `_generate_structured` and `_generate_with_search` in `backend/services/llm_provider.py` and split all `backend/services/ai_service.py` prompt call sites (`PR #25`)
- [x] F1.1: Verify C3 candidate vs `c3_baseline_v2` via `backend/eval/run_c6.py` (including pinned `gemini-3.5-flash-lite` in `PR-M1` / `PR #29`)
- [x] F1.2: Create unified output sanitizer entry point (`sanitize_model_text`) covering all chat paths/fields (`STRICT_DOCUMENT`, `WEB`, `TEACHING`, `CLARIFICATION`, `clarification_question`, `suggested_followups`) plus `validate_summary`, `validate_flashcards`, `validate_quiz`, and `validate_selection_explanation` (`PR #26`)
- [x] F1.2: Fix `_MARKDOWN_LINK_RE` image-prefix leak (`![alt](...)`), block `data:`/`javascript:`/protocol-relative schemes everywhere, and strip bare `http(s)://`/`www.` URLs on chat paths only
- [x] F1.3: Add offline boundary/sanitizer eval fixtures (`backend/eval/test_prompt_injection.py`) and a separate live canary injection eval suite (`backend/eval/run_injection.py`, keeping `c1-v1` and `c3_baseline_v2` untouched) (`PR #27`)
- [x] F1.3 follow-up: Add `run_injection.py` to the `docs/agents.md` Test Matrix (`PR #30`)
- [x] Update `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md`

### F2: Citation Source Passage Drawer (Schema-Migration Release Path; Backend `F2-A` & UI `F2-B` Merged, Pre-Deploy)
- [x] F2.1a: Implement server-side quote matching and character offset calculation (`backend/services/quote_matching.py`, `match_quote_in_chunk`) against `DocumentChunk.content` (`F2-A`)
- [x] F2.1b: Add `supporting_quote` to `RawCitationEvaluation` (`evaluate_citations` in `backend/services/ai_service.py`) and wire quote extraction into `_build_citation_payloads` (`backend/services/ai_chat.py`) so generated document citations populate `quote` / `quote_start` / `quote_end` automatically (`PR #36`)
- [x] F2.2: Add Alembic migration `20261120_0001_add_citation_quote_fields.py` (`quote`, `quote_start`, `quote_end` + check constraints on `ai_message_citations`) and expose `AIMessageCitation.id` + quote fields in `CitationResponse`, `_citation_response`, and `AIChatCitation` (`F2-A`)
- [x] F2.3: Add `GET /api/ai/citations/{citation_id}/passage` under `/api/ai` with `TenantSession` authz, `±1,200`-char context window, `stale` detection, and deleted-chunk `excerpt` fallback (`F2-A`)
- [x] F2.4: Make `[n]` chips in `SafeMessageContent.tsx` and document entries in `AIConversationSources.tsx` open `SourcePassageDrawer.tsx` (keyboard accessible, Esc close, focus trap & return) (`F2-B`)
- [x] F2 Tests (Backend + RLS): Add backend passage/offset unit tests (`backend/test_citation_passage.py`) and live RLS suite expansion (`backend/eval/test_rls_integration.py`)
- [ ] F2 Remaining Validation: Quote verbatim rate eval harness (`backend/eval/quote_verbatim.py`, `backend/eval/run_quote_verbatim.py`, `backend/eval/test_quote_verbatim.py`, `PR #43`) is implemented and offline-verified; complete human-authorized live `run_quote_verbatim.py` run and F2-B interactive browser spot-check (responsive widths `1440 / 1024 / 768 / 390 px`, keyboard walkthrough, emoji/non-ASCII text before quote, and long passage scrolling to highlight) before release

### F3: Socratic Tutor Mode (Merged Behind `TUTOR_MODE_ENABLED=false`, Pre-Deploy)
- [x] F3.1a: Add additive `interaction_mode` and `tutor_metadata` columns/constraints on `ai_messages` (`20261201_0001_add_tutor_mode_fields_to_ai_messages.py`), `TUTOR_MODE_ENABLED=false` flag + `GET /api/ai/capabilities`, and persistence plumbing
- [x] F3.1b: Implement `TutorTurnAnswer`, `system_instruction` tutor prompts, `validate_tutor_answer`, deterministic `MAX_HINTS=3` state machine in `backend/services/ai_chat.py`, `409`/`422` route guards, and offline unit/eval coverage (`backend/test_tutor_mode.py`, `backend/eval/test_tutor_mode_eval.py`) (`PR #31`)
- [x] F3.2: Implement capability-gated Explain/Tutor UI toggle, Document-mode lock indicator, Tutor/assessment badges, `probe`-turn flashcard disable, and action chips (`AIStudyAssistantPanel.tsx`, `AIConversationMessage.tsx`, `frontend/types/ai-chat.ts`, `frontend/lib/api/ai-chat.ts`, `frontend/app/globals.css`) (`PR #32`)
- [ ] F3 Gate before enabling `TUTOR_MODE_ENABLED=true`: Deterministic tutor spot-check runner (`backend/eval/tutor_spotcheck.py`, `backend/eval/run_tutor_spotcheck.py`, `backend/eval/test_tutor_mode_eval.py`, `PR #43`) is implemented and offline-verified; complete interactive browser QA (responsive widths, keyboard walkthrough, reload persistence, `probe` flashcard guard) and human-authorized live `run_tutor_spotcheck.py` run (anti-sycophancy and zero answer leaks at `hint_level` `0..2`) before enabling `TUTOR_MODE_ENABLED=true`

### F4: FSRS-6 Scheduling & Review Log (Merged Behind `FSRS_SHADOW_ENABLED=false` & `FSRS_ENABLED=false`, Pre-Deploy)
- [x] F4.1a: Add `flashcard_reviews` table + 1-hop RLS policy, additive FSRS columns on `flashcards` and `user_preferences` (`20261210_0001_add_fsrs_schema_and_flashcard_reviews.py`), all 5 synced `RUNTIME_TABLES` lists (15 tables), default-off flags with startup validation, and `commit_and_reassert_rls` parity in `backend/services/study_service.py` (`PR #28`)
- [x] F4.1b: Implement pure-Python FSRS-6 engine pinned to `open-spaced-repetition/py-fsrs` `v6.3.4` (`cb8b14e5157d14e7f8e448be2e5cbb933197ff6c`) in `backend/services/fsrs.py`, 3-mode `review_flashcard` + shadow logging, `GET /api/study/flashcards/{id}/preview` and `/reviews`, `apply_daily_goal` queue cap on `/due`, `/api/user/preferences` `409`/`422` guards + `fsrs_available`, and golden-vector/API tests (`backend/test_fsrs.py`) (`PR #33`)
- [x] F4.2: Implement capability-gated Spaced Repetition Scheduler settings (`SM-2` / `FSRS-6` + desired retention slider in `settings-form.tsx`), `All due / Daily goal` queue filter, review duration tracking, and interval preview hints in `DailyReviewHub.tsx` (`PR #34`)
- [x] F4.1c: Include `flashcard_reviews` UTC activity dates in `get_user_stats` 7-day streaks (`backend/api/routes/user.py`, gated behind `FSRS_SHADOW_ENABLED=true`) (`PR #37`)
- [ ] F4 Follow-up & Staged Rollout: Complete interactive browser QA, execute schema-migration (`alembic upgrade head`) + `public.flashcard_reviews` CRUD grant to `app_user`, and roll out `FSRS_SHADOW_ENABLED=true` followed by `FSRS_ENABLED=true`

### F5: Exam Planner (Implemented Behind `EXAM_PLANNER_ENABLED=false`, Pre-Deploy)
- [x] F5 Spec: Author code-verified F5 Exam Planner specification in `docs/phase-f-spec.md` §F5 (`PR #38`)
- [x] F5.1a: Add `study_sets`, `study_set_documents`, and `exam_goals` tables with direct + dual-ownership RLS policies (`20261223_0001_add_exam_planner_tables_and_rls.py`), expand `RUNTIME_TABLES` (`15 -> 18`) across all synced lists and `docs/cicd.md`, add `EXAM_PLANNER_ENABLED=false` flag, and add RLS/schema tests (`backend/test_exam_planner_schema.py`, `backend/eval/test_rls_integration.py`) (`PR #39`)
- [x] F5.1b: Implement deterministic pure-Python exam planner engine (`backend/services/exam_planner.py`) and 17 `/api/planner/*` endpoints (`backend/api/routes/planner.py`, mounted in `backend/main.py`) with `409` disabled guard, ownership validation, and unit/API tests (`backend/test_exam_planner.py`) (`PR #40`)
- [x] F5.2: Implement capability-gated Exam Planner UI (`frontend/components/planner/ExamPlannerWorkspace.tsx`, `ExamPracticePanel.tsx`, `PlannerOverviewWidget.tsx`, `frontend/app/(app)/dashboard/study-sets/page.tsx`, `DashboardOverview.tsx`, `frontend/lib/api/planner.ts`, `frontend/lib/server-api.ts`, `frontend/lib/types.ts`) (`PR #41`)
- [x] F5.3: Synchronize Phase F documentation (`docs/architecture.md`, `docs/tasks.md`, `docs/roadmap.md`)
- [ ] F5 Pre-Enable Gate: Complete interactive browser QA for `/dashboard/study-sets` and `/dashboard` overview widget, execute schema-migration (`alembic upgrade head` through `20261223_0001`) + CRUD grants for `study_sets`, `study_set_documents`, and `exam_goals` to `app_user`, deploy matching backend/worker/frontend images with flags off, and enable `EXAM_PLANNER_ENABLED=true` after verification
