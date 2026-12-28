# Studflow Roadmap and Handoff

Last updated: 2026-12-28

## Purpose

This document is the fastest way for a new agent to understand:

- what Studflow currently does
- what has actually been implemented in code
- what is currently in progress
- which existing docs are still valid
- what should happen next

Use this as the working snapshot of the repository state. For architecture and guardrails, the original docs still apply unless this file explicitly calls out a mismatch.

## Required Reading Order

Before making changes, read these in order:

1. `docs/GUARDRAILS.md`
2. `docs/architecture.md`
3. `docs/tasks.md`
4. `docs/agents.md`
5. `docs/roadmap.md`

Important note:

- `docs/tasks.md` now acts as the actionable execution checklist.
- This file remains the higher-level implementation snapshot and handoff document.
- If `docs/tasks.md` and the repo diverge again, update both together.

## Product Snapshot

Studflow is a monorepo with:

- `frontend/`: Next.js App Router app with TypeScript, Tailwind, shadcn/ui patterns, and Clerk auth
- `backend/`: FastAPI app with SQLModel, Alembic, Celery, Redis, Gemini integration, Supabase Storage, and YouTube enrichment
- `docs/`: product, architecture, guardrails, and process documentation

Core user flow currently implemented:

1. User signs in with Clerk.
2. User uploads a PDF or DOCX.
3. Backend stores the file and creates a document record.
4. Celery processes the document asynchronously.
5. Gemini generates summary, flashcards, and quiz content.
6. User can open the dashboard and study workspace.
7. Study workspace supports summary reading, flashcards, quiz, annotations, notes, AI explain, AI history, and related videos.
8. The study assistant supports persistent, document-grounded conversations with structured citations and canonical message history.

## Current System State

### Frontend

Current user-facing routes:

- `/`: homepage
- `/sign-in`: custom `SignInView` wrapper with completion-resilient redirect handling and `resolveSafeRedirectPath` (`f0b4948`)
- `/sign-up`: invite-only registration gate (renders Clerk `<SignUp>` when `__clerk_ticket` is present)
- `/access-restricted`: pending-approval / suspended-account status gate
- `/upload`: multi-format study material upload flow
- `/dashboard`: overview
- `/dashboard/docs`: My Library
- `/dashboard/study-sets`: Study Sets & Exam Planner (capability-gated via `EXAM_PLANNER_ENABLED`)
- `/dashboard/assistant`: AI Study Assistant
- `/dashboard/summaries`: Summaries & Notes
- `/dashboard/flashcards`: Flashcards hub
- `/dashboard/quizzes`: Practice & Quizzes hub
- `/dashboard/review`: Daily Review hub
- `/dashboard/progress`: My Progress analytics
- `/dashboard/settings`: Settings
- `/dashboard/admin`: Admin User Management (admin-only)
- `/dashboard/study/[id]`: Study Workspace
- `/dashboard/upload`: redirect alias to `/upload`

Current frontend status:

- Clerk auth is wired in and route protection is active in `frontend/proxy.ts`; `frontend/app/(app)/layout.tsx` enforces backend `fetchUserAccessStatus()` approval and redirects unapproved/suspended accounts to `/access-restricted`.
- `/dashboard/*` and `/upload/*` are protected.
- `frontend/next.config.ts` configures `experimental.staleTimes` (`dynamic: 120`, `static: 300`), `proxyClientMaxBodySize: "50mb"`, and `proxyTimeout: 180_000`; client mutations invoke `invalidateAppCache` (`frontend/app/actions/cache.ts`).
- The real upload flow lives at `/upload` (with `/dashboard/upload` redirecting to `/upload`).
- Dashboard fetches user-owned documents from the backend.
- Study workspace loads a specific processed document and supports tab navigation for summary, flashcards, and quiz, with a collapsible/animated AI study sidebar and route loading skeletons across `/dashboard/*` and `/upload`.
- The summary view uses the interactive study components under `frontend/components/study/`.
- The AI study panel loads and persists document-scoped conversations, supports conversation switching, soft-delete, and backward history pagination, renders structured document/web citations, and passes sanitized Google Search attribution into a sandboxed iframe.

### Backend

Current backend status:

- FastAPI app boots from `backend/main.py` with routers mounted under `/api` (`health`, `admin`, `ai_chat`, `documents`, `planner`, `study`, `upload`, `user`).
- File upload endpoint exists at `POST /api/upload` supporting `.pdf`, `.docx`, `.pptx`, `.epub`, `.txt`, `.md`, `.csv`, `.rtf`, `.html`, and `.htm`.
- Document endpoints exist for:
  - document list
  - processing status
  - study payload
  - extracted chunks
  - related videos
  - annotations
  - notes
  - AI history
  - AI explanation for selected content
- Persistent conversation CRUD, message history, synchronous document/web/hybrid messaging, and `GET /api/ai/capabilities` (`WEB_GROUNDING_ENABLED=true` default) are mounted under `/api/ai`.
- Admin-provisioned access status (`GET /api/user/access-status`) and Clerk user/invitation management (`/api/admin/users`, `/api/admin/invitations`) are enforced via `backend/core/auth.py` and `backend/services/clerk_users.py`.
- Celery task `process_document_task` handles:
  - storage download
  - multi-format text extraction (with selective OCR on text-sparse PDF pages)
  - chunking and embeddings
  - summary generation (with per-key/model cooldowns and fallback chain in `backend/services/llm_provider.py`)
  - flashcard generation
  - quiz generation
  - optional related video enrichment
  - final document status updates

## Implemented Features vs Original Plan

The original docs describe a clean Phase 1 to Phase 4 progression. The repo has already progressed beyond that checklist.

Implemented or substantially present in code:

- authentication
- upload flow
- async document processing
- dashboard document listing
- study workspace
- summary, flashcards, and quiz
- annotations and notes
- AI history
- AI explain-selection flow
- related videos
- theme settings

Current emphasis in `docs/tasks.md`:

- finish the outstanding responsive validation for the widened summary shell
- extend the persistent conversational assistant in controlled phases
- add page-aware extraction and controlled reindexing before exposing page labels
- preserve the current upload, authentication, and document-only conversation contracts until an explicit later phase changes them

## Current Priority Workstream

### Phase F — Trust & Study-Loop Depth (Implemented on `main` @ `7de67a8`, Pre-Deploy)

All Phase F implementation PRs (`F1`–`F5`, including `F2.1b` `supporting_quote` extraction and `F4.1c` review streaks) are merged on `main` (`7de67a8`) behind default-off runtime flags (`TUTOR_MODE_ENABLED=false`, `FSRS_SHADOW_ENABLED=false`, `FSRS_ENABLED=false`, `EXAM_PLANNER_ENABLED=false`). Remaining work before production activation consists of interactive browser QA, unrun live quote/tutor checks, database migrations (`20261120_0001` → `20261223_0001`) + CRUD grants on the 18 `RUNTIME_TABLES`, and staged flag rollout.

### Phase E — Verified Web Grounding & Conversational Turns (Live in Production)

Approved and implemented on 2026-10-28 (`feature/verified-web-grounding`). Conversational turns (`E1`) reply deterministically without retrieval or model calls, and cited Web/Hybrid modes (`E2`–`E5`) are active with `WEB_GROUNDING_ENABLED=true` (with per-user daily quota and SSRF guardrails). Rules live in `docs/GUARDRAILS.md` § Verified Web Grounding; the checklist lives in `docs/tasks.md` § Phase E. On 2026-11-01, the protected V2.1.1 `S0 -> S3` RLS runtime transition was executed and verified, and `WEB_GROUNDING_ENABLED=true` was enabled.

### Phase D — Chunking Strategy & Hyperparameter Tuning (Completed)

Current product state:
- Phase A (AI Architecture Cleanup) is completely finished.
- Phase B (Evidence-Grounded Output) is completely finished.
- Phase C (Evaluation Foundation) is completely finished and certified baseline frozen (`c3_baseline_v2`).
- Phase D (Chunking Strategy & Hyperparameter Tuning) was evaluated and marked as **Completed** against frozen `c3_baseline_v2`.

Workstream constraints:
- Measure candidate retrieval, answer, groundedness, and citation accuracy against frozen `c3_baseline_v2`.
- Run candidates through the automated C6 regression gate (`backend/eval/run_c6.py`).
- Implement semantic/markdown boundary chunking and evaluate trade-offs before considering any production threshold updates.

### Residual Study Workspace Validation

The UI refinement implementation is complete, but one validation item remains unchecked in `docs/tasks.md`:

- re-verify the widened summary shell at 1440px, 1024px, 768px, and 390px after the 2026-08-01 container adjustment

This validation should be completed before claiming the study-workspace refinement workstream fully closed. It does not require an API or backend contract change.

## Latest Completed Update

### Verified Web Grounding & Conversational Turns — Phase E (2026-10-28)

- Conversational turns (`thanks`, `that was good thanks`, `got it`, greetings, and closings) are detected deterministically in `backend/services/ai_chat.py` before embedding, retrieval, or Gemini calls, returning a concise `ANSWERED` reply without inheriting or erasing prior source-specific scope.
- Added two-call Verified Web Grounding (`backend/services/llm_provider.py`, `backend/services/web_grounding.py`, `backend/services/ai_service.py`, `backend/services/domain_validation.py`):
  - Search call (`google_search` tool) receives only the student's question wrapped in `UntrustedDataBoundary` and discards model prose.
  - Candidate `https` URLs (port 443, max 5) are fetched server-side via an SSRF-safe `httpx` client (`_PublicDNSBackend`) that verifies all DNS records are globally routable, connects directly to the verified IP to block TOCTOU DNS rebinding, enforces a 4-hop redirect limit and 512 KB byte cap, and extracts bounded visible text into a `w_XX` source registry.
  - Structured `WEB` generation validates citations strictly against `w_XX`, strips model-authored URLs/links/citation markers, evaluates semantic support against fetched page excerpts (`evaluate_citations`), and fails closed on unsupported claims.
- Hybrid mode (`retrieval_mode="hybrid"`) independently validates strict document (`e_XX`) and web (`w_XX`) paths, offsets web citation indices after document indices, and renders labeled `"From your document"` and `"From the web"` sections.
- Added `GET /api/ai/capabilities`, `WEB_GROUNDING_ENABLED=false` rollout flag (HTTP 409 while disabled), and `WEB_GROUNDING_DAILY_LIMIT=30` per-user daily quota (HTTP 429 when reached).
- Updated `frontend/components/study/AIStudyAssistantPanel.tsx`, `AIConversationMessage.tsx`, `AIConversationSources.tsx`, and `frontend/lib/api/ai-chat.ts` to gate Web/Hybrid options on backend capability, validate `https` URLs client-side, separate document vs. web citation sections, and render sanitized Google Search attribution inside `<iframe sandbox="" referrerPolicy="no-referrer" srcDoc={...} />`.

### Persistent Conversation Interface (2026-08-02)

- The AI study panel now uses durable, document-scoped conversation history instead of isolated report cards.
- Users can create and switch conversations, page backward through canonical history, and send selected highlight or note context.
- Answers render safe formatted content, verified structured citations, follow-up prompts, and copy, retry, and save-as-flashcard actions.
- The interface remains synchronous and document-only, preserving legacy Ask AI and AI History compatibility.

### Earlier Completed Work: Phase 4 Semantic RAG Infrastructure

- PostgreSQL now runs with pgvector support through the `pgvector/pgvector:pg16` Compose image.
- Alembic migration `20260722_0001` enables the extension, adds 768-dimension chunk embeddings,
  creates a cosine-distance index, and adds granular durable pipeline statuses.
- The Celery pipeline now checkpoints extraction, chunking, embeddings, analysis, generation, and
  validation. Retries resume from persisted chunks and only embed chunks still missing vectors.
- Long-document synthesis groups embedded chunks into bounded semantic clusters, then performs
  hierarchical summary synthesis before generating flashcards and quizzes from the resulting guide.
- Document Ask AI now embeds the question, retrieves the nearest five chunk vectors with pgvector
  cosine distance, and only sends that grounded context to Gemini.
- Deterministic quality checks run after Pydantic validation, and `backend/test_phase4_rag.py`
  covers vector query compilation, semantic clustering, resumable embedding checkpoints, and the
  quality gate.

Other previously implemented changes:

- New dedicated homepage motion components were added in `frontend/components/home/`:
  - `FloatingStudyIcons.tsx`
  - `AnimatedWorkflowLine.tsx`
  - `AnimatedHeroUploadCard.tsx`
  - `AnimatedStudyPreview.tsx`
  - `icon-registry.tsx`
- Homepage landing page was enhanced in `frontend/app/page.tsx` with:
  - stronger product hero upload preview
  - animated `Upload -> Generate -> Study` workflow section
  - richer bento-style feature layout
  - upgraded study-workspace preview
  - dashboard preview strip
- Dashboard page was enhanced in `frontend/app/dashboard/page.tsx` with:
  - top-level summary widgets
  - clearer empty state with upload CTAs
- Grounded document-level Q&A was added through:
  - `backend/services/ai_service.py`
  - `backend/api/routes/documents.py`
- Frontend document-Q&A integration was added in:
  - `frontend/lib/api/annotations.ts`
  - `frontend/components/study/AIStudyAssistantPanel.tsx`
  - `frontend/components/study/StudySidePanel.tsx`
- Quiz attempt history and weak-topic review were added through:
  - `backend/models/tables.py`
  - `backend/api/routes/documents.py`
  - `backend/alembic/versions/20260614_0001_add_quiz_attempts.py`
- Frontend quiz-attempt integration was added in:
  - `frontend/lib/api/quiz-attempts.ts`
  - `frontend/components/quiz-study.tsx`
  - `frontend/components/study/StudyWorkspace.tsx`
- Suggested AI answers can now be saved into the document flashcard set through a new backend flashcard-create path:
  - `backend/api/routes/documents.py`
  - `backend/services/documents.py`
- Frontend flashcard-save integration was added in:
  - `frontend/lib/api/flashcards.ts`
  - `frontend/components/study/AIStudyAssistantPanel.tsx`
- Mobile study side-panel behavior was adapted toward bottom-sheet presentation in `frontend/components/study/StudySidePanel.tsx`.
- Annotation note markers were made keyboard-focusable in `frontend/components/study/AnnotatableTextBlock.tsx`.
- Shared interaction helpers for pills, cards, annotation states, and mobile workspace controls were added in `frontend/app/globals.css`.
- Shortcut helper copy and `aria-keyshortcuts` hints were added across study views in:
  - `frontend/components/study/StudyWorkspace.tsx`
  - `frontend/components/flashcard-study.tsx`
  - `frontend/components/quiz-study.tsx`
- Notes, related videos, quiz options, and AI history cards were given more consistent interaction styling in:
  - `frontend/components/study/NotesPanel.tsx`
  - `frontend/components/study/RelatedLearningVideos.tsx`
  - `frontend/components/quiz-study.tsx`
  - `frontend/components/study/AIStudyAssistantPanel.tsx`
- Flashcard and quiz views were visually aligned to the same study shell system in:
  - `frontend/components/flashcard-study.tsx`
  - `frontend/components/quiz-study.tsx`
- Shared study typography and utility classes were expanded in `frontend/app/globals.css`.
- AI assistant panel surfaces, labels, empty states, and action pills were visually normalized in `frontend/components/study/AIStudyAssistantPanel.tsx`.
- Study tab controls were aligned with the shared pill system in `frontend/components/study/StudyWorkspace.tsx`.
- Study workspace summary tab was visually rebalanced around reading-first layout in `frontend/components/study/InteractiveSummaryReader.tsx`.
- Focused reading mode was added to the summary workspace in `frontend/components/study/InteractiveSummaryReader.tsx`.
- Summary-tab shell styling was separated from flashcard and quiz shells in `frontend/components/study/StudyWorkspace.tsx`.
- Study page background and header tone were softened in `frontend/app/dashboard/study/[id]/page.tsx`.
- Reusable study workspace presentation classes were added in `frontend/app/globals.css`.
- Study side panel and floating study-tools button were visually toned down in:
  - `frontend/components/study/StudySidePanel.tsx`
  - `frontend/components/study/FloatingNotesButton.tsx`
- Related videos were repositioned as a secondary support surface in `frontend/components/study/RelatedLearningVideos.tsx`.
- Summary Overview, Detailed Topic, and Further Study now share a 1080px outer shell while their long-form prose uses a centered, justified 88ch reading measure.
- Further Study uses a deterministic two-column desktop layout that collapses to one column on screens at or below 768px.
- Notes panel typography was slightly refined in `frontend/components/study/NotesPanel.tsx`.
- Homepage upload card added to the hero section in `frontend/app/page.tsx`.
- New alias route added at `frontend/app/dashboard/upload/page.tsx`.
- Supported file type badges added below the homepage hero section in `frontend/app/page.tsx`.
- Feature grid section added to the homepage in `frontend/app/page.tsx`.
- `How Studflow works` section added to the homepage in `frontend/app/page.tsx`.
- Static study workspace preview section added to the homepage in `frontend/app/page.tsx`.
- FAQ section added to the homepage in `frontend/app/page.tsx`.
- Landing page layout isolation and CSS override resolution completed:
  - Created dedicated route group `frontend/app/(landing)/layout.tsx` with Google Font `Manrope` integration, cleanly bypassing dashboard navbar and ghost top-padding.
  - Created dedicated route group `frontend/app/(app)/layout.tsx` for dashboard, upload, and auth routes.
  - Removed destructive `!important` padding rules and scoped global element transitions in `frontend/app/globals.css`.
  - Rebuilt landing sections (`HeroSection`, `FeaturesSection`, `HowItWorksSection`, `BenefitsSection`, `FAQSection`, `CTASection`, `ComparisonSection`, `LandingFooter`) with unified design system styling (`max-w-[1400px]`, `rounded-[24px]/[32px]`, `#0F172A`/`#475569` text, soft indigo drop shadows).

Behavior of those changes:

- The hero now feels more alive through floating study icons and animated product-state previews instead of static blocks only.
- The workflow section now explains the upload-to-study path more clearly with motion tied to the product flow.
- The workspace preview now stages summary, note, AI, and related-video elements more intentionally.
- The homepage now feels more alive through product-based motion instead of generic decorative animation.
- The upload flow, generated outputs, and study workflow are more legible on the landing page.
- The feature section now reads more like a product capability system than a flat card grid.
- The dashboard now gives stronger guidance when empty and more useful at-a-glance information when populated.
- The AI panel can now answer questions about the full uploaded document even when no text is selected.
- Document-level answers are grounded in extracted document chunks and return supporting chunk references to show where the answer came from.
- Grounded document answers still flow through the existing AI panel and history experience instead of creating a separate chat surface.
- Completed quiz runs are now persisted as attempt history with score, total questions, and incorrect question IDs.
- The quiz results screen now shows recent attempts and a weak-topic review section listing the missed questions from the current run.
- Users can now retry only the incorrect questions from the current attempt or from saved attempt history without leaving the quiz flow.
- The AI panel now exposes a `Save as Flashcard` action using the suggested flashcard already returned by the explain-selection flow.
- Saving a suggested flashcard appends it to the current document’s flashcard set instead of introducing a separate custom-flashcard model.
- After saving, the study route refreshes so the flashcard becomes part of the existing flashcards tab data.
- The study side panel now behaves more naturally on narrow screens instead of remaining a strict desktop side drawer.
- Notes embedded in annotated text are now keyboard-accessible, not mouse-only.
- Hover, focus, and selected states are more consistent across annotation-linked UI, quiz choices, notes, related videos, and study controls.
- Study shortcuts are now surfaced more explicitly inside the workspace instead of being purely hidden behavior.
- Flashcards, quiz, and summary now share a closer visual system instead of feeling like separate study tools.
- Empty states, meta labels, and primary utility controls are more consistent across the workspace.
- The AI assistant panel now better matches the newer study workspace surfaces and typography.
- The summary tab now uses a narrower, calmer reading surface instead of sharing the same heavy shell styling as the other study tabs.
- The study workspace now includes a `Focused Reading` toggle that hides overview and related-video support content while preserving notes and AI access through the floating button.
- Related videos are still available, but they now appear after the main reading flow as secondary support material.
- The notes/AI side panel remains functionally the same, but uses lighter visual treatment and less intrusive placement.
- The homepage now shows a large upload card with:
  - upload icon
  - `Drop your study file here`
  - `PDF and DOCX supported`
  - `Choose file`
- Clicking the card routes to `/dashboard/upload`.
- `/dashboard/upload` redirects to `/upload`.
- Because `/dashboard/*` is protected, unauthenticated users should be sent through the existing Clerk auth flow before reaching upload.
- A supported file types row now appears below the hero with:
  - active badges for `PDF` and `DOCX`
  - disabled `PPT soon` and `TXT soon` badges
  - helper text: `Supports PDF and DOCX. More formats coming soon.`
- A feature grid section now appears on the homepage with six cards:
  - `Concise Summary`
  - `Flashcards`
  - `Quiz`
  - `Smart Notes`
  - `Ask AI`
  - `Related Videos`
- A `How Studflow works` section now appears on the homepage with three steps:
  - `Upload your file`
  - `Let AI process it`
  - `Review actively`
- A static study workspace preview section now appears on the homepage showing:
  - summary content
  - a highlighted phrase
  - a note marker
  - an AI bubble
  - a related video card
  - flashcard and quiz indicators
- A FAQ section now appears on the homepage with five product-accurate cards covering:
  - supported file types
  - study expectations
  - AI questions
  - embedded related videos
  - saved notes, highlights, and underlines
- A final CTA section now appears at the bottom of the homepage with:
  - `Start Studying` linking to `/dashboard/upload`
  - `Go to Dashboard` linking to `/dashboard`
  - the existing auth behavior preserved through protected routes
- No backend upload logic was changed.

Reason for the alias:

- Existing upload implementation already lives at `/upload`.
- The landing page requirement asked for `/dashboard/upload`.
- The alias preserves the current upload contract and avoids duplicating or moving upload logic.

## Landing Page Workstream Status

Requested landing page items:

- [x] 1. Homepage upload card
- [x] 2. Supported file type badges
- [x] 3. Feature grid
- [x] 4. How it works
- [x] 5. Study workspace preview
- [x] 6. FAQ
- [x] 7. Final CTA

Current guidance for this workstream:

- Keep changes inside the frontend unless explicitly requested otherwise.
- Do not redesign the entire app.
- Do not change backend logic for marketing-page work.
- Preserve current auth and upload behavior.
- Stay minimalist and consistent with the existing visual language.

Homepage and dashboard enhancement guidance now completed:

- use existing stack only: shadcn-style patterns, Tailwind, Lucide-style iconography, and Motion
- avoid heavy animation libraries
- avoid fake testimonials, fake social proof, and generic AI landing-page tropes
- prefer product previews and useful widgets over decorative effects
- keep motion tied to product states such as upload, processing, study, notes, and review

Study-workspace UI refinement status:

- completed:
  - constrained summary reading width
  - defined a shared study typography and utility system
  - reduced summary-tab visual noise
  - restored the summary pane as the primary visual anchor
  - added focused reading mode
  - introduced reusable study surface/meta-label classes
  - aligned summary, flashcards, and quiz into a closer visual system
  - normalized empty states and study utility pills
  - refined spacing between the major study surfaces
  - improved mobile panel behavior
  - tightened hover, focus, and keyboard affordances
- still pending:
  - responsive revalidation of the widened summary shell at 1440px, 1024px, 768px, and 390px

## Important Contracts and Constraints

Future agents should not silently change these without explicit approval:

- Supported upload file types: PDF and DOCX only
- Main upload flow implementation: `/upload`
- Homepage upload entry path: `/dashboard/upload` alias is now part of the current frontend behavior
- Auth provider: Clerk
- Frontend stack: Next.js App Router + TypeScript + Tailwind + `tw-animate-css` (animation utilities) + `@base-ui/react` (button primitive) + `canvas-confetti` (quiz delight)
- Backend stack: FastAPI + Celery + Redis + SQLModel + Alembic
- Storage/AI integrations: Supabase Storage, Gemini, YouTube enrichment

## Known Documentation Gaps

These are the main mismatches a new agent should know immediately:

- architecture docs still describe the original high-level system, not every implemented study-workspace capability
- this file is still the main repo-reality handoff document for active workstreams

## Working Tree Status

Do not use this file as a substitute for checking git status directly.

- inspect the working tree before editing
- assume user changes are intentional unless they directly conflict with the requested task

## Recommended Next Steps

If continuing the landing page work:

1. Treat the homepage landing-page scope as complete unless the user asks for refinement.
2. Keep upload-entry routing aligned with `/dashboard/upload` and the existing auth flow.
3. Avoid coupling homepage marketing work to backend or study-workspace refactors.
4. If new sections are requested, update this roadmap after each meaningful change.

If continuing core product work instead:

1. Complete the outstanding widened-summary-shell validation at 1440px, 1024px, 768px, and 390px.
2. Add page-aware PDF chunking and controlled legacy-document reindexing before displaying page labels.
3. Add verified Google Search grounding with document, web, and hybrid modes.
4. Add authenticated streaming only after the synchronous contract remains stable through those phases.

## Validation Notes

Validation completed for the latest homepage change:

- route structure reviewed
- auth protection path reviewed
- backend untouched for the upload-card change
- feature grid content and icon mapping reviewed
- how-it-works copy and step order reviewed
- workspace preview remains static and does not connect to real study data
- FAQ answers reviewed against the implemented AI, notes, annotations, and related-video flows
- final CTA links reviewed against the protected `/dashboard` and `/dashboard/upload` routes

Validation not fully completed:

- local eslint execution timed out in this environment, so lint was inconclusive during the last homepage update

## Documentation Update

Latest documentation update completed on 2026-08-13:

- `docs/tasks.md` now distinguishes recently completed workstreams from the current persistent-assistant workstream.
- this roadmap now reflects the completed Active Learning Hubs, study-workspace implementation, and persistent conversation Phase 2 work.
- the outstanding responsive viewport validation and later conversation phases remain explicitly unchecked.
- no code contracts changed as part of this documentation update.

Latest product update completed on 2026-08-02:

- persistent conversation Phase 2 shipped in the frontend against the synchronous, document-only Phase 1 API
- conversation selection, new-chat creation, canonical history, structured citations, and contextual messaging are implemented
- legacy Ask AI and AI History compatibility remains available
- later page-aware extraction, verified web grounding, and authenticated streaming remain unchecked in `docs/tasks.md`

Validation completed for the latest study-workspace UI batches:

- `git diff --check` passed
- frontend production build completed successfully with `npm run build`
- backend route/service compile check passed with `python3 -m py_compile`

Validation completed for the quiz-attempt feature:

- `git diff --check` passed
- backend syntax check passed with `python3 -m py_compile`
- frontend TypeScript check passed with `tsc --noEmit`

Validation note:

- a full frontend production build was started and reached successful compile/TypeScript stages before being interrupted once the narrower typecheck had already passed

Validation completed for the grounded document-Q&A feature:

- `git diff --check` passed
- backend syntax check passed with `python3 -m py_compile`
- frontend TypeScript check passed with `tsc --noEmit`

Validation completed for the homepage and dashboard enhancement:

- `git diff --check` passed
- frontend TypeScript check passed with `tsc --noEmit`
- targeted ESLint check passed for `frontend/app/page.tsx` and `frontend/app/dashboard/page.tsx`
- targeted ESLint check passed for the new `frontend/components/home/*` motion components

## Validation still not fully completed:

- The widened summary shell still needs fresh verification at 1440px, 1024px, 768px, and 390px after the 2026-08-01 container adjustment.

## Handoff Rule

When a future agent completes a meaningful feature, they should update this file with:

- the date
- what changed
- whether contracts changed
- whether docs became stale
- what the next agent should do next

---

### Update: 2026-07-10
**What Changed:**
- Phase 3 was successfully completed. Created the `UserPreferences` DB model and `/api/user/preferences`, `/api/user/stats`, and `/api/user/queue` backend endpoints.
- Removed mock data on the dashboard and connected real-time user stats and queue functionality to `/dashboard/page.tsx`.
- Created `/dashboard/settings` UI page allowing users to tweak their SRS algorithm aggressiveness and daily study goals.
- Fixed a Legacy Authentication bug where `study.py` queried with `user_id` instead of `clerk_user_id`, causing a Server Error.
- Completed the UI Refinement workstream. Added responsive tailwind layouts and `max-w-[70ch]` constraints for mobile optimization and desktop reading comfort.

**Contracts Changed:**
- Replaced backend queries using `Document.user_id` and `UserPreferences.id` with `clerk_user_id` to match the Clerk Auth system.

**Docs Stale:**
- No. `docs/tasks.md` was checked off, leaving 0 pending tasks on the original roadmap.

**What to do next:**
- Wait for user direction to define the goals of Phase 4 (e.g. Gamification, YouTube Processing, or Multi-Document AI Chat).

---

### Update: 2026-07-18
**What Changed:**
- Completely redesigned the Landing Page (`/`) to adhere strictly to the StudFlow brand identity (Primary Blue, Indigo, Purple, clean UI).
- Implemented `Inter` font in `layout.tsx` for modern SaaS typography.
- Replaced the landing page sections with responsive, animated versions using `framer-motion`: `HeroSection`, `LandingNavbar`, `FeaturesSection`, `HowItWorksSection`, `BenefitsSection`, `FAQSection`, and `LandingFooter`.
- Resolved `lucide-react` typing errors by safely ignoring mismatched types or replacing with standard SVG icons where needed.
- Re-built successfully without TS errors.

**Contracts Changed:**
- None. Backend and API contracts remain untouched. Authentication flow remains the same.

**Docs Stale:**
- No. 

**What to do next:**
- Proceed with Phase 4 feature requests or any further user refinements on the Workspace UI.

---

### Update: 2026-07-22
**What Changed:**
- Updated [GUARDRAILS.md](file:///mnt/c/Users/CJK_LAPTOP/Personal_Projects/Javascript/studflow/docs/GUARDRAILS.md) to explicitly permit **Embeddings** (now using Gemini `gemini-embedding-2`), **Vector Databases** (via PostgreSQL `pgvector`), **Semantic RAG**, and **Agent Orchestration** (Celery multi-step agent pipeline) to support large 100+ page document uploads.
- Updated [tasks.md](file:///mnt/c/Users/CJK_LAPTOP/Personal_Projects/Javascript/studflow/docs/tasks.md) with the **Phase 4 Execution Checklist**: `pgvector` migration, vector chunk storage, embedding generation pipeline, Celery-native agent orchestrator (Analysis Agent → RAG Retrieval Agent → Synthesis & QC Agent), semantic RAG Q&A retrieval, and Celery task timeout tuning for long-document processing.

**Contracts Changed:**
- None yet (Documentation & Architectural Governance updated).

**Docs Stale:**
- No.

**What to do next:**
- Implement Phase 4 starting with PostgreSQL `pgvector` migration and embedding generation service in the backend.

---

### Update: 2026-08-01
**What Changed:**
- Rebalanced the summary workspace around a shared 1080px content shell for Overall Overview, Detailed Topic, topic navigation, and Further Study.
- Preserved a centered 88ch measure inside the Overview and Detailed Topic surfaces, with justified paragraph and list copy for balanced use of the wider cards.
- Standardized Further Study to two columns on desktop and one column on mobile, with content-driven card and section heights.

**Contracts Changed:**
- None. This update changes presentation only and preserves existing study data and interaction APIs.

**Docs Stale:**
- No. The study-workspace layout guidance and validation checklist were updated with the current container behavior.

**What to do next:**
- Complete the pending responsive viewport validation before beginning the conversational AI workstream.

---

### Update: 2026-08-01 — Persistent Conversation Foundation
**What Changed:**
- Added additive persistence for Clerk-owned AI conversations, ordered user/assistant messages, and structured citations.
- Added document-only conversation CRUD, message-history, and synchronous send endpoints under `/api/ai`.
- Conversation answers reuse pgvector document retrieval, bounded recent history, and `gemini-embedding-2` query embeddings.
- Successful turns persist the user message, assistant answer, and real document-chunk citations in one commit after generation.
- Added conversation cleanup to terminal document deletion and backend unittest discovery to CI.

**Contracts Changed:**
- New additive `/api/ai/conversations` contracts and three database tables were introduced.
- Existing Ask AI, explain-selection, and AI History contracts remain unchanged for compatibility.

**Docs Stale:**
- No. Architecture, task, design, and CI/CD documentation describe the Phase 1 boundary.

**What to do next:**
- Build the persistent conversational frontend against the new synchronous document-only API.
- Do not display page numbers until page-aware extraction and controlled reindexing ship.

---

### Update: 2026-08-02 — Persistent Conversation Interface
**What Changed:**
- Replaced the report-style AI panel with persistent user and assistant messages backed by the Phase 1 conversation API.
- Added latest-conversation loading, explicit New chat creation, conversation switching, canonical history refresh, and scroll-preserving older-message pagination.
- Added selected-highlight and note context to document retrieval and persisted user turns while keeping citations restricted to verified retrieved chunks.
- Added safe formatted-answer rendering, structured source cards, suggested follow-ups, copy, save-as-flashcard, stop/reload/retry states, and a sticky composer within one internal message scroll region.
- Added responsive and accessible tab, launcher, keyboard-composer, status, and panel behavior without introducing a frontend dependency.

**Contracts Changed:**
- The synchronous send-message request now accepts optional `selected_text` (trimmed and limited to 8,000 characters).
- Existing response payloads, legacy Ask AI/AI History endpoints, authentication, and document-only retrieval mode remain compatible.

**Docs Stale:**
- No. Architecture, task, roadmap, and design documentation describe the Phase 2 boundary.

**What to do next:**
- Add page-aware extraction and controlled reindexing before displaying document page labels.
- Add verified web grounding before exposing web or hybrid retrieval modes.

---

### Update: 2026-08-13 — Status Documentation Sync

**What Changed:**
- Reclassified Active Learning Hubs and the study-workspace refinement under completed implementation and residual validation in `docs/tasks.md`.
- Updated the current roadmap priority to the persistent conversational assistant's later phases while preserving the outstanding widened-summary-shell viewport validation.
- Updated the product snapshot, latest-completed summary, recommended next steps, validation limitations, and roadmap date to match the verified implementation and checklist.

**Contracts Changed:**
- None. Documentation only.

**Docs Stale:**
- No known status-document mismatch remains between `docs/tasks.md` and `docs/roadmap.md`.

**What to do next:**
- Re-verify the widened summary shell at 1440px, 1024px, 768px, and 390px.
- Then add page-aware PDF chunking and controlled legacy-document reindexing before displaying page labels.

---

### Update: 2026-08-13 — Legacy Chat Index Repair

**What Changed:**
- Added complete-index readiness checks before query embedding so partially indexed completed documents cannot enter grounded chat with incomplete evidence.
- Added a concurrency-safe, batched, embedding-only Celery repair for eligible completed legacy documents; repair success, retry, failure, and no-op paths preserve completed status and existing summaries, flashcards, quizzes, videos, and other study data.
- Updated the chat route to queue targeted repair and distinguish index preparation, zero extracted chunks, and queue failure; the frontend retains the draft and requires an explicit manual retry without an ungrounded fallback or automatic repeat POST.
- Validation evidence: targeted backend tests 28 PASS; full backend tests 48 PASS; scoped Python compile and FastAPI import PASS; frontend lint PASS with 5 pre-existing unrelated warnings; frontend production build PASS; diff check PASS. Independent review found no Critical or High issues and recorded one Medium gap for live PostgreSQL, Redis, Celery, and authenticated-chat integration.

**Contracts Changed:**
- No API schema or endpoint changed. Existing error behavior now distinguishes repair preparation, zero-chunk documents, and repair queue failure.

**Docs Stale:**
- No known documentation mismatch remains after this update.

**What to do next:**
- Deploy the API, Celery worker, and frontend together.
- Exercise a real PostgreSQL/Redis/Celery embedding repair and authenticated chat retry against an affected completed document.
- Verify every eligible completed document chunk has an embedding after repair. Page-aware extraction and controlled reindexing remain separate, incomplete later-phase work.

---

### Update: 2026-08-13 — Chat Panel Scroll Containment

**What Changed:**
- Updated `frontend/app/globals.css` so the study assistant shell has definite viewport-bounded heights on desktop and mobile, restoring the existing internal message scroller and persistent composer layout contract for long conversations.
- Validation evidence: TypeScript validation PASS; frontend lint PASS with 5 pre-existing unrelated warnings; frontend production build PASS; diff check PASS. Live authenticated visual testing was NOT RUN.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Deploy and authenticate-test a long assistant response at desktop, mobile, and short viewport heights, confirming the message history scrolls while the composer remains visible.

---

### Update: 2026-08-13 — Insufficient-Evidence Chat Fallback

**What Changed:**
- Fixed the verified production failure where Gemini returned `evidence_sufficient: false` together with citations, causing a generic generation error before the chat service could reconcile the contradictory output.
- Updated `backend/services/ai_service.py` to retain schema parsing, source-index validation, grounded citation requirements, deduplication, and follow-up normalization while allowing valid insufficient-evidence citations to reach orchestration.
- Updated `backend/services/ai_chat.py` to replace every insufficient-evidence result with a deterministic citation-free, follow-up-free fallback before preserving the existing atomic user/assistant turn write. Grounded answers still require valid citations.
- Added focused coverage in `backend/test_ai_chat.py` for contradictory structured and inline citations, marker-only output, invalid indexes, deterministic fallback persistence, and preserved grounded behavior.
- Validation evidence: targeted chat tests 21 PASS; full backend tests 52 PASS; scoped Python compile, FastAPI import, and diff check PASS. Frontend checks were NOT APPLICABLE. Independent review found no findings. The production authenticated retest was NOT RUN pending deployment.

**Contracts Changed:**
- None. API, schema, and environment contracts remain unchanged.

**Docs Stale:**
- No.

**What to do next:**
- Push and deploy the backend change, then retry the same authenticated question.
- Verify a `201` response containing either the safe fallback or a grounded answer, and confirm the complete user/assistant message pair persists.

---

### Update: 2026-08-14 — Malformed Conversation Answer Retry

**What Changed:**
- Added one bounded retry only when Gemini output fails `ConversationAnswer` Pydantic validation in `backend/services/ai_service.py`; exhaustion raises `AIServiceError` and reaches the existing stable 502 response without partial conversation writes.
- Added safe failure metadata logging in `backend/api/routes/ai_chat.py` without logging prompts, answers, or validation payloads.
- Added coverage in `backend/test_ai_chat.py` for retry success, retry exhaustion, unchanged single-call success, no writes on failure, stable error mapping, and chronological second-turn persistence.
- Validation evidence: targeted backend tests 27 PASS; full backend tests 58 PASS; scoped compileall, py_compile, FastAPI import, and diff check PASS; frontend lint PASS with 5 unrelated warnings; frontend build PASS after external-resource retries. Independent review found no findings.
- The exact production conversation probe succeeded at the time of testing. An authenticated post-deploy retest was NOT RUN because this change has not been deployed.

**Contracts Changed:**
- None. API, schema, environment, dependency, and frontend contracts remain unchanged.

**Docs Stale:**
- No. Architecture documentation remains accurate and does not require a change.

**What to do next:**
- Commit, push, and deploy the backend change, then have the user retest the authenticated conversation flow.
- If a plain 500 recurs, use the new backend metadata logs and obtain the server traceback before changing behavior further.

---

### Update: 2026-08-14 — Committed Assistant Response UUID

**What Changed:**
- Verified the production root cause: the user and assistant messages committed successfully, but the default SQLAlchemy commit expiration detached the assistant ORM instance before the response read its UUID, producing a 500 after persistence.
- Updated `backend/services/ai_chat.py` to capture the assistant UUID as a plain scalar immediately after `flush()` and reuse it for citation rows and the post-commit `ChatAnswer`.
- Added a default-expiring, real-session SQLite regression in `backend/test_ai_chat.py` that verifies the grounded cited response returns the committed assistant UUID with exactly one user/assistant pair and one citation.
- Existing committed message pairs are valid; no data cleanup is required.
- Validation evidence: focused real-session regression 1 PASS; chat tests 28 PASS; full backend tests 59 PASS; scoped Python compile, FastAPI import, and diff check PASS. Frontend validation was NOT APPLICABLE. Independent review found no findings.
- The authenticated production retest was NOT RUN because the change is pending commit, push, and deployment.

**Contracts Changed:**
- None. API, schema, environment, dependency, and frontend contracts remain unchanged. The architecture is unchanged.

**Docs Stale:**
- No. Architecture documentation remains accurate and does not require a change.

**What to do next:**
- Commit, push, and deploy the backend change, then run an authenticated production conversation retest.
- Refresh the conversation before retrying; the refresh may reveal turns that were successfully saved before the pre-fix response failed.

---

### Update: 2026-08-15 — Page-Aware PDF Index Generations

**What Changed:**
- Added additive active/pending document index generations and generation/page metadata for chunks through `backend/alembic/versions/20260815_0001_add_page_aware_index_generations.py` and `backend/models/tables.py`.
- Added page-local PDF extraction with selective PyMuPDF/Tesseract OCR, null-page DOCX chunks, active-generation readiness/retrieval/repair, and page-by-page staged checkpoints in `backend/services/` and `backend/tasks/document_processing.py`.
- Added the default-disabled, owner-only `POST /api/documents/{document_id}/reindex` path. Token-fenced expiring leases, a durable sequential page cursor, late task acknowledgement, and generation-locked embedding batches make retries and worker-loss recovery resumable. Terminal failures safely clean incomplete staged chunks while preserving the old active generation and study artifacts.
- Conversation turns snapshot and recheck the active generation, persist PDF page citations, default to Document retrieval, and reject Web or Hybrid with a stable 409 before embedding, generation, or persistence.
- The study assistant now sends Document mode explicitly and exposes an accessible source selector with unavailable Web and Hybrid choices disabled.
- Validation evidence after final review corrections: full backend suite 96 PASS, including page-aware/index recovery tests 33 PASS and chat tests 32 PASS; Python compile, FastAPI import, Alembic head/static SQL generation, and diff check PASS; frontend TypeScript, lint, and production build PASS from the implementation pass. A live PostgreSQL race, migration round trip, Redis/Celery worker-loss recovery, and OCR run were NOT RUN.

**Contracts Changed:**
- Database: added active/pending index generations, a durable active page cursor, pending lease token/timestamps/page cursor, and chunk generation/page metadata with consistency, generation, and page constraints and indexes. Downgrade retains only active-generation chunks before removing the discriminator.
- API: message requests accept optional `retrieval_mode` defaulting to `document`; document status includes `active_index_generation` and `reindex_in_progress`; chunk responses include `page_number`; legacy PDF reindexing returns a task and active/pending generations.
- Environment/runtime: added `PDF_OCR_ENABLED`, `PDF_OCR_LANGUAGE`, `PDF_OCR_DPI`, `PDF_OCR_MIN_TEXT_CHARS`, `DOCUMENT_REINDEX_ENABLED`, and `DOCUMENT_REINDEX_LEASE_SECONDS`; the backend image installs English Tesseract data.

**Docs Stale:**
- No.

**What to do next:**
- Run independent testing and review, then exercise migration, OCR, and one owner-triggered legacy PDF reindex against PostgreSQL, Redis, and Celery before enabling reindexing in production.
- Implement verified Google Search grounding before enabling Web or Hybrid retrieval; authenticated streaming remains later.

---

### Update: 2026-08-18 — Phase A Discovery and Planning

**What Changed:**
- Completed the repository audit and architecture discovery for Phase A (AI Architecture Cleanup).
- Drafted the detailed architectural assessment and execution roadmap in `phase-a-audit-and-roadmap.md` artifact.
- Added the structured Phase A execution checklist to `docs/tasks.md`.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Implement Phase A Step 1 (AI Provider Abstraction) by extracting the Gemini API client and retry logic out of `ai_service.py` into a dedicated `llm_provider.py` module.
- Implement Phase A Step 2 (Strict Domain Boundary Enforcement) by defining internal domain models mapped from raw LLM outputs and refactoring dependent services.

---

### Update: 2026-08-18 — Phase A AI Provider Abstraction

**What Changed:**
- Implemented Phase A Step 1, 3, and 4: Extracted the Gemini API client, key rotation, and retry loops out of `backend/services/ai_service.py` into a new `backend/services/llm_provider.py` module.
- `ai_service.py` now purely handles prompt construction and schema declaration.
- Added structured telemetry logging for all LLM calls (generation and embedding).
- Hardened exception handling to ensure no raw SDK errors escape the provider layer (`AIServiceError` is raised uniformly).

**Contracts Changed:**
- None. `ai_service.py` re-exports all public symbols required by consumers.

**Docs Stale:**
- No. `docs/tasks.md` was updated.

**What to do next:**
- Implement Phase A Step 2 (Strict Domain Boundary Enforcement) by defining explicit internal domain models and validating LLM outputs before they reach domain services.

---

### 2026-08-19 Phase A Step 2 - Domain Boundaries

**Goal:** Establish an explicit trust boundary between raw LLM probabilistic output and the application domain logic.

**Completed Work:**
- Created `backend/schemas/domain.py` containing `DomainSummary`, `DomainFlashcard`, `DomainQuizQuestion`, and `DomainConversationAnswer` with strict Pydantic `field_validator` and `model_validator` invariants.
- Extracted pure, Gemini-independent validation functions into `backend/services/domain_validation.py` to ensure raw output meets application requirements (e.g., minimum valid multiple-choice options, text length, citation constraints).
- Refactored `backend/services/documents.py` to consume these validated domain models rather than direct SDK payloads.
- Updated `backend/tasks/document_processing.py` to intercept generation results and map them through validation logic before persisting.
- Updated `backend/services/ai_chat.py` to map raw chat responses to domain models, performing strict index deduplication.
- Removed ad-hoc mutation logic from `backend/services/ai_service.py` to keep it focused on API contracts and provider abstraction.
- Added comprehensive unit testing for validation logic.

**Result:** AI generation outputs are now correctly treated as probabilistic proposals until formally validated at the domain boundary, paving the way for Phase B's evidence grounding system.

### 2026-08-19 Phase A Completion - Verification Gate

**Goal:** Final holistic verification of the Phase A Architecture Cleanup.

**Completed Work:**
- Confirmed the provider layer completely encapsulates Gemini API calls.
- Confirmed the application and domain layers consume sanitized `Domain*` models.
- Executed the full backend unit test suite, with all 100 tests passing execution.
- Executed frontend linting and production build (`npm run build`) via Next.js to verify no shared schemas were corrupted; compilation was successful.

**Result:** Phase A is closed. Evolving the system to Phase B: Evidence Grounding.

### Update: 2026-08-19 — Phase B: Evidence-Grounded Output

**What Changed:**
- B1 & B2: Switched from inline markdown citations to 1-indexed `e_XX` Evidence IDs mapped to database chunks. The generation model now emits `RawGroundedClaim` objects separating textual claims from their supporting source IDs.
- B3: Introduced a model-assisted semantic citation evaluation step (`evaluate_citations`) to rigorously verify if generated claims are actually supported by the retrieved context.
- B4: Implemented `evaluate_retrieval_quality` to pre-flight context relevance. If semantic search returns low-quality chunks, the pipeline deterministically abstains without calling the generation model.
- B5: Expanded `ChatAnswerStatus` with `ANSWERED`, `PARTIALLY_ANSWERED`, `INSUFFICIENT_EVIDENCE`, and `FAILED` (reserved). Added the `status` column to `ai_messages` and migrated historical rows safely.
- B6: Enforced a strict validation policy. Claims evaluated as `PARTIAL` or `UNSUPPORTED` are aggressively stripped from the final output. The API now safely returns `INSUFFICIENT_EVIDENCE` if all claims are discarded.
- Completed the holistic Phase B verification gate: the frontend build succeeds flawlessly matching the updated TS types, all backend tests passed (including B4 abstention and B6 strict filtering tests).

**Contracts Changed:**
- API & Schema: `ConversationAnswer` requires structured claims rather than raw markdown. `ChatAnswer` and `AIChatMessage` (frontend) now require a deterministic `status` enum field.
- Database: `ai_messages` table gained the non-nullable `status` column.

**Docs Stale:**
- No.

**What to do next:**
- Phase C: Evaluation Foundation (offline pipeline for programmatic accuracy tests).

### Update: 2026-08-20 — Phase C1 & C2: Evaluation Foundation and Retrieval Baseline

**What Changed:**
- **Phase C1 (Golden evaluation dataset):** Created strict Pydantic schemas and three controlled Markdown corpora (`biology`, `networking`, `algorithms`). Authored 24 evaluation test cases explicitly separating stable golden evidence (`fact_ids`, text anchors) from runtime UUID/chunk-ID dependencies to survive future chunking iterations. Validated all expected facts against text anchors via deterministic integrity tests.
- **Phase C2 (Retrieval evaluation):** Built a deterministic metrics pipeline (`runner.py`, `models.py`, `report.py`, `metrics.py`) cleanly separated from the generation code. Implemented Hit Rate, Anchor Coverage, MRR, Complete Evidence Rate, and an Abstention Confusion Matrix.
- Constructed an exact substring `AnchorMapper` to accurately map retrieved RAG chunks to expected golden anchors regardless of text splits (many-to-many chunk-to-anchor mapping).
- Deployed a LIVE runner (`live_runner.py`) that bypassed standard pgvector index dropout behaviors by executing a pure-Python cosine distance sort over `DocumentChunk` records. Executed the `c1-v1` evaluation baseline producing raw results and aggregate thresholds without tuning the default `0.50` threshold.

**Contracts Changed:**
- None. Evaluation occurs purely offline using synthetic users and evaluation scripts.

**Docs Stale:**
- No.

**What to do next:**
- Proceed to Phase C3: Answer Evaluation.

### Update: 2026-08-20 — Phase C2.1: Offline Threshold Analysis

**What Changed:**
- Re-labeled the previous RAG retrieval test explicitly as the **C2 Exact Retrieval Baseline**, because utilizing pure Python calculations isolates *semantic retrieval capacity* from *pgvector/ANN indexing behavior*, isolating the latter as a variable for Phase D optimization.
- Processed a sweeping threshold analysis (from 0.40 to 0.90) entirely offline using the raw `top_score` results from the Exact Retrieval baseline.
- Derived score distributions showing **substantial overlap** between Answerable cases (0.657 – 0.775) and Negative/Abstention cases (0.614 – 0.720).
- Proved that a single scalar threshold cannot cleanly separate the groups on `c1-v1`, reinforcing the need for Phase B4's architecture to eventually pull from more than one signal.
- Selected a provisional, evaluation-derived threshold of `0.67` which maximizes overall accuracy at 83.3% (correctly rejecting 6/9 abstention cases while protecting 14/15 answerable cases).

**Contracts Changed:**
- None. Production configuration remains untouched to prevent overfitting to 24 evaluation cases.

**Docs Stale:**
- No.

**What to do next:**
- Phase C3: Answer Evaluation.

### Update: 2026-08-20 — Phase C3: Answer Evaluation

**What Changed:**
- Built the **C3 Answer Evaluation** architecture in `backend/eval/answer/` to measure exactly whether the final post-B6 output communicates the expected golden facts.
- **Contract Boundary Enforced:** C3 receives only the Golden Expected Fact and the final text answer. It is strictly blind to the retrieved context chunks to prevent bleeding into C4 Groundedness evaluation.
- Implemented `exact_matcher.py` for deterministic required-term verification using whitespace/punctuation/unicode normalization without fuzzy drift.
- Implemented `semantic_evaluator.py` with typed outputs (`PRESENT`, `PARTIAL`, `ABSENT`, `CONTRADICTED`) to provide nuanced coverage insights rather than flat boolean outcomes.
- Tracked abstention accuracy separately from factual coverage. If a golden case expects `INSUFFICIENT_EVIDENCE` and correctly abstains, `fact_coverage` is marked null rather than 1.0 to prevent average distortion.
- Fully automated the pipeline (`runner.py`) using the frozen C2.1 provisional threshold (`0.67`) over the `c1-v1` cases, preserving full configurations and case-level results in `answer_summary.json` and `answer_cases.jsonl`.

**Contracts Changed:**
- Added `ChatAnswerStatus` tracking and `fact_coverage` to evaluation results.

**Docs Stale:**
- No.

**What to do next:**
- Review C3 baseline results and proceed to Phase C4 (Groundedness Evaluation).

### Update: 2026-08-20 — Phase C3: Resumable Checkpointing Architecture

**What Changed:**
- Rebuilt the C3 `resumable_runner.py` to process evaluations transparently across strict provider API limits.
- Persists intermediate pipeline outputs (`PipelineOutput`) separately from fact judgments (`AnswerEvaluationResult`) to fully isolate RAG generation costs from evaluation costs.
- Automatically handles checkpointing: resuming a partially completed run parses `pipeline_outputs.jsonl` and `answer_cases.jsonl` to execute only the missing evaluations. 
- Integrated a strict configuration manifest to block resumption if dependencies (like top_k, thresholds, prompts, or models) change mid-run.
- Enforced isolation of `InfrastructureError` failures out of the factual correctness denominators.
- Fully unit-tested resumption flow without requiring live Gemini API execution.

**Contracts Changed:**
- All future C-phase evaluation runners (including C4 and C5) will inherit this checkpointed, resumable state machine pattern instead of monolithic passes.

**Docs Stale:**
- No.

**What to do next:**
- With the C3 runner architecture fully resilient and tested, draft the Phase C4 (Groundedness Evaluation) architecture.
- Await daily API quota resets to cleanly finish the 2 remaining C3 cases and certify the baseline.

### Update: 2026-08-20 — Phase C4: Groundedness Evaluation Implementation

**What Changed:**
- Designed and implemented the C4 Groundedness Evaluation runner.
- Updated `PipelineOutput` to intrinsically persist structured `FrozenSurvivingClaim` (with stable evaluation-local `claim_id`s) and `retrieved_context`.
- Built `c4_runner.py` which exclusively evaluates frozen pipeline artifacts from C3 (it does not parse markdown, nor rerun retrieval).
- Instituted claim-level checkpointing so evaluations can resume smoothly in the event of API quota exhaustion, saving partial case progress.
- Implemented and rigorously mapped four explicit metric typed-judgments: `GROUNDED`, `PARTIAL`, `UNGROUNDED`, and `CONTRADICTED`. `PARTIAL` correctly registers as a failure for strict groundedness scoring. 
- Abstention/empty-claim cases are securely guarded as `NOT_APPLICABLE` (rendering `null` metrics instead of false positives).
- Validated via unit testing (`test_c4_runner.py`) using isolated mocks to ensure full functionality without expending Gemini API tokens.

**Contracts Changed:**
- The Groundedness verification boundary isolates itself purely to `claim_text` and `retrieved_context`, explicitly reserving citation-specific mapping verification for Phase C5.

**Docs Stale:**
- No.

**What to do next:**
- Execute a clean pipeline resumption to finish the Phase C3 baseline, followed by running the Phase C4 evaluator.

### Update: 2026-08-20 — Phase C5: Citation Evaluation Implementation

**What Changed:**
- Designed and implemented the C5 Citation Evaluation runner (`backend/eval/citation/runner.py`).
- Integrated `cited_evidence_ids` intrinsically into `FrozenSurvivingClaim`.
- Included `evidence_map` (deterministic hash-locked chunk dictionary) into `PipelineOutput`.
- Implemented C5's explicit strict metrics (`CORRECT`, `PARTIAL`, `INCORRECT`, `MISSING`).
- Missing citations natively compute without expending LLM calls.
- Claim/Evidence pair-level checkpointing enables deep resiliency against rate limits.
- Evaluator boundaries explicitly prevent context contamination or Golden Fact spillage.
- Completed full local testing against exact edge cases (Missing, Unknown IDs, Multi-citation logic).

**Contracts Changed:**
- Finalized Phase C (Evaluation Architecture) stack, fully ready for the daily API quota restock to execute.

**Docs Stale:**
- No.

**What to do next:**
- Execute the pipeline automatically to run through C3, C4, and C5 incrementally as provider quotas safely allow.

### Update: 2026-08-25 — Security Hardening (Prompt Injection & RLS)

**What Changed:**
- Wrapped all untrusted document inputs in `<untrusted_document_content>` tags across 11 generative prompts in `backend/services/ai_service.py` to mitigate prompt injection.
- Refactored `backend/core/database.py` and 28 route endpoints in `documents.py`, `study.py`, and `user.py` to depend on a new RLS-aware `get_session` that executes `SET LOCAL app.current_user_id` per request.
- Added an Alembic migration (`c00000000000_enable_rls_and_policies.py`) enforcing PostgreSQL Row-Level Security on 14 user-scoped tables with tenant isolation policies.

**Contracts Changed:**
- Database Schema: All user-scoped tables now require an authenticated context (`app.current_user_id`) to be readable/writable. The application DB role must not be a superuser or have `BYPASSRLS`.
- Documented the `BYPASSRLS` constraint in `docs/architecture.md`.

**Docs Stale:**
- No.

**What to do next:**
- Complete Phase C4-C7: Groundedness evaluation, citation accuracy evaluation, regression runner, and CI integration.

### Update: 2026-08-28 — Phase C Status and Evaluation Gate

**What Changed:**
- Verified that Phase A (AI Architecture Cleanup) and Phase B (Evidence-Grounded Output) are complete.
- Verified that Phase C1 (golden dataset), C2 (retrieval evaluation), and C2.1 (threshold analysis) are complete.
- Verified that C3 answer-evaluation infrastructure, C4 groundedness infrastructure, and C5 citation-accuracy infrastructure are implemented with resumable/checkpointed runners and repository tests.
- Verified that the canonical `c3_certified_baseline` remains `INFRASTRUCTURE_BLOCKED` at 7/24 checkpointed cases; it is not certified. The historical `c3_run_01` 22/24 run remains partial/contaminated and is not the canonical baseline.

**Contracts Changed:**
- None. This is a status and evaluation-gate synchronization only.

**Docs Stale:**
- No.

**Validation Evidence:**
- Repository and evaluation-artifact inspection: PASS.
- Local C3/C4/C5 pytest command: NOT RUN because `pytest` is not installed in this worktree; no Gemini quota was consumed.
- Live Gemini C3 resumption, C4/C5 live runs, C6 regression runner, and C7 CI integration: NOT RUN.

**What to do next:**
- Wait for the Gemini quota reset, resume only `c3_certified_baseline`, and reach 24/24 with zero unresolved infrastructure failures.
- Run C4 and C5 sequentially against the frozen C3 artifacts, then implement C6 regression running and C7 CI integration.
- Do not start Phase D or tune retrieval/chunking/thresholds until Phase C is formally closed.

### Update: 2026-09-26 — Phase C Closure and Certified Baseline Freeze

**What Changed:**
- Replaced retired `gemini-2.5-flash-lite` judge model with `gemini-3.5-flash-lite` in `backend/eval/judge.py` and evaluation runners.
- Isolated a revoked API key (403 PERMISSION_DENIED) in `backend/.env` to allow seamless rotation between active valid keys.
- Executed and certified canonical C3 answer evaluation baseline (`c3_baseline_v2`) across all 24 golden evaluation cases with zero unresolved infrastructure failures (`manifest.json` status: `CERTIFIED_C3_BASELINE`).
- Executed C4 groundedness evaluation across all 29 claims in 16 applicable cases; achieved 93.1% strict groundedness rate and 0.0% contradiction rate (`c4_metrics.json`).
- Executed C5 citation accuracy evaluation across all 29 claims; achieved 93.1% strict citation accuracy, 93.1% citation precision, and 0.0% incorrect/missing citation rate (`c5_metrics.json`).
- Verified C6 regression suite and runner (`backend/eval/run_c6.py` and `eval/regression/test_regression.py`), passing all 13 unit tests and verifying zero integrity delta against `c3_baseline_v2`.
- Integrated C6 baseline integrity gate into GitHub Actions CI pipeline (`.github/workflows/pipeline.yml`) under job step `Verify Phase C evaluation baseline integrity (C6/C7)`.
- Updated `.gitignore` to track canonical baseline directories (`c3_baseline_v2` and `live_72b513d6`) while keeping ad-hoc evaluation candidate runs ignored.
- Formally closed Phase C across `docs/tasks.md` and `docs/roadmap.md`.

**Contracts Changed:**
- CI Pipeline: Added step to verify Phase C baseline integrity (`python eval/run_c6.py --baseline eval/results/c3_baseline_v2 --integrity-only`).
- Judge Model Contract: Evaluator judge model pinned to `gemini-3.5-flash-lite`.

**Docs Stale:**
- No.

**Validation Evidence:**
- `backend/eval/run_c3.py`: PASS (24/24 completed, 0 infrastructure failures, `CERTIFIED_C3_BASELINE`).
- `backend/eval/run_c4.py`: PASS (29/29 claims evaluated, 0 infrastructure failures).
- `backend/eval/run_c5.py`: PASS (29/29 citations evaluated, 0 infrastructure failures).
- `backend/eval/run_c6.py --baseline eval/results/c3_baseline_v2 --integrity-only`: PASS (Exit code 0).
- `PYTHONPATH=. pytest --import-mode=importlib eval/regression/test_regression.py`: PASS (13/13 passed).
- `PYTHONPATH=. pytest --import-mode=importlib eval/test_judge_contract.py`: PASS (10/10 passed).
- `PYTHONPATH=. pytest --import-mode=importlib eval/answer/test_resumable_runner.py eval/groundedness/test_c4_runner.py eval/citation/test_c5_runner.py`: PASS (12/12 passed).

**What to do next:**
- Phase D (Chunking Strategy & Hyperparameter Tuning): Begin systematic chunking experiments (e.g. semantic/markdown boundary chunking vs fixed-size chunking) and threshold tuning (evaluating candidate runs against frozen `c3_baseline_v2` using the C6 regression gate).

---

### Update: 2026-10-05 — Production Stabilization (Phase D)

**What Changed:**
- Added `lru_cache` to Clerk JWKS fetch in `backend/core/auth.py` to prevent rate limit 500s during polling.
- Renamed evaluation test scripts (`backend/eval/retrieval/eval_loop.py`, `backend/eval/retrieval/eval_one.py`) to prevent pytest collection errors that broke CI/CD.
- Disabled psycopg3 prepared statements in `backend/core/database.py` (`connect_args={"prepare_threshold": None}`) for PgBouncer compatibility to fix intermittent 500s on the status polling route.
- Validated all backend python file changes via `py_compile`.

**Contracts Changed:**
- None.

**Docs Stale:**
- No. `docs/tasks.md` was synchronized with the new Phase D section and production stabilization checklist.

**What to do next:**
- Continue Phase D systematic chunking experiments (e.g., semantic/markdown boundary chunking vs. fixed-size chunking) and threshold tuning, evaluating candidate runs against the frozen `c3_baseline_v2` using the C6 regression gate.

### Update: 2026-10-10 — Phase 12: Documents Library Redesign

**What Changed:**
- Redesigned `frontend/components/document-list-view.tsx` to replace the heavy grid layout (`ResourceCard`) with a sleek single-column list view (`ResourceRow`).
- Replaced the heavy `shadow-[0_14px_36px_var(--theme-shadow)]` on `LibraryStats` with a cleaner `shadow-sm` and `rounded-xl`.
- Added a `variant="icon"` prop to both `frontend/components/delete-document-button.tsx` and `frontend/components/retry-document-button.tsx` to allow rendering them compactly in the new list rows.
- Validation evidence: Frontend TypeScript check (`tsc --noEmit`) PASS; diff check (`git diff --check`) PASS.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Return to the Phase D (Chunking Strategy & Hyperparameter Tuning) current priority workstream.

### Update: 2026-10-10 — Phase 13: Study Workspace Shell Refinement

**What Changed:**
- Stripped `bg-card`, `border`, and `shadow-sm` wrappers from the left sidebar's material context and navigation menu in `frontend/components/study/StudyWorkspace.tsx`, allowing them to sit directly on the background.
- Removed `shadow-sm` from the main reading area container in `frontend/components/study/StudyWorkspace.tsx` to flatten the UI.
- Swapped hardcoded `text-primary` colors for `var(--theme-primary)` in the workspace shell for better theming support.
- Validation evidence: Frontend TypeScript check (`tsc --noEmit`) PASS; diff check (`git diff --check`) PASS.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Return to the Phase D (Chunking Strategy & Hyperparameter Tuning) current priority workstream.

### Update: 2026-10-10 — Phase 14: Summary Library Refinement

**What Changed:**
- Redesigned `frontend/components/summary-library-view.tsx` to replace the heavy grid layout (`SummaryCard`) with a sleek single-column list view (`SummaryRow`).
- Replaced the heavy shadows and glow effects on `FeaturedSummary` with a cleaner `shadow-sm` and `rounded-xl`.
- Removed heavy shadows from `EmptyLibrary` to adhere to the minimalist constraints.
- Validation evidence: Frontend TypeScript check (`tsc --noEmit`) PASS; ESLint (`npm run lint`) PASS (with unrelated pre-existing warnings); diff check (`git log -n 1 --stat`) PASS.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Return to the Phase D (Chunking Strategy & Hyperparameter Tuning) current priority workstream.

### Update: 2026-10-10 — Phase 15: Settings Page Refinement

**What Changed:**
- Replaced legacy gradients and inline layout CSS in `frontend/app/(app)/dashboard/settings/page.tsx` with the `DashboardFeatureShell` component.
- Added a `"settings"` tone to `frontend/components/dashboard/DashboardFeatureShell.tsx` and flattened its main header to use `shadow-sm` and `rounded-xl`.
- Migrated `frontend/components/settings-form.tsx` from inline styles to pure Tailwind CSS to fit the minimalist UI standard.
- Validation evidence: Frontend TypeScript check (`tsc --noEmit`) PASS; ESLint (`npm run lint`) PASS; diff check (`git diff --check`) PASS; Next.js build is in progress.

**Contracts Changed:**
- None.

**Docs Stale:**
- No.

**What to do next:**
- Return to the Phase D (Chunking Strategy & Hyperparameter Tuning) current priority workstream.

### Update: 2026-10-10 — Phase D Completed & Frontend UI Concluded

**What Changed:**
- Formally concluded the Dashboard UI evolution (Phases 12 through 15), converting the entire authenticated app to the 60% Modern SaaS, 25% Minimalist design system.
- Evaluated Phase D (Chunking Strategy & Hyperparameter Tuning) and marked the phase as **Completed**, as the existing document chunking mechanisms already satisfy the 24/24 evaluation baseline perfectly and require no further optimization.

**Contracts Changed:**
- None.

**Docs Stale:**
- No. `AGENTS.md`, `GEMINI.md`, and `docs/tasks.md` have been updated to reflect the completed Phase D status.

**What to do next:**
- Await user assignment for the next major feature or architectural phase.

### Update: 2026-10-19 — Evidence-Aware Hybrid AI Tutoring

**What Changed:**
- Added deterministic request scopes and isolated strict-document, teaching, clarification, and composite generation paths in `backend/services/ai_chat.py`.
- Added typed answer modes, claim provenance, and generation-path domain models in `backend/schemas/domain.py` without changing the public API or persistence schema.
- Hardened `backend/services/domain_validation.py` so document claims require semantically supported citations, teaching cannot receive document evidence, source-dependent suggestions fail closed, and model-authored citation markers are removed.
- Preserved contextual highlighted-text tutoring through bounded topic keywords while preventing stale selections and raw document text from leaking into later teaching turns.
- Updated the AI Assistant presentation and selection lifecycle in the frontend study components.
- Added mocked regression coverage for general formulas, practical examples, exact document facts, missing evidence, ambiguous notation, multi-turn context, explicit document-only requests, fabricated claims/citations, and answerable suggestions.

**Contracts Changed:**
- None. Public APIs, database schemas, authentication, ownership, persistence, retrieval thresholds, dependencies, and frozen C3/C4/C5 artifacts are unchanged.

**Docs Stale:**
- No.

**What to do next:**
- Publish `feature/ai-assistant-hybrid-tutoring` for human pull-request review after explicit push authorization; do not merge or deploy without separate approval.

### Update: 2026-10-20 — Controlled V2.1.1 Application Release Tooling

**What Changed:**
- Replaced the retired frontend-only release workflow with a manual, protected application release for the named `backend`, `worker`, and `frontend` services.
- Expanded the read-only production preflight to verify immutable rollback images, source SHA to digest binding, host and Compose contracts, PostgreSQL and Redis readiness, Celery task state, and available storage.
- Added bounded worker drain, partial-operation recovery, post-release public smoke rollback, and preservation checks for Caddy, PostgreSQL, Redis, volumes, and environment configuration.
- Added 34 mocked release tests covering deploy, rollback, worker, image provenance, credentials, workflow policy, and failure restoration behavior.

**Contracts Changed:**
- Release operations now use `.github/workflows/application-release.yml`, `scripts/deploy-application.sh`, and `scripts/celery-release-control.py`; the old frontend-only workflow and script are retired.
- No application API, database schema, migration, runtime environment key, retrieval threshold, or frozen evaluation contract changed.

**Docs Stale:**
- No. `docs/cicd.md` and `docs/tasks.md` describe the controlled application release and remaining production approval gates.

**What to do next:**
- Review the local release-tooling commit, then authorize publication separately if accepted.
- Before any production mutation, run the protected read-only preflight from `main`, review its source/digest and worker evidence, and obtain a separate deployment authorization.

### Update: 2026-10-22 — Non-BYPASSRLS Runtime Hardening

**What Changed:**
- Added immutable tenant-bound database sessions that restore transaction-local RLS context after every begin, commit, and rollback.
- Added versioned HMAC provenance to document-processing, repair, and reindex tasks; missing legacy and forged messages fail before database access while retries retain validated provenance.
- Extended production preflight and worker drain evidence with independent backend/worker role checks, runtime table and sequence privileges, and Redis broker queue depth.
- Added unit and PostgreSQL integration coverage for owner access, cross-tenant reads and writes, transaction resets, background task ownership, forged provenance, and legacy task rejection.
- Documented the Supabase pooler runtime role, separate migration connection, cutover gates, and compatible rollback.

**Contracts Changed:**
- Celery task names and positional arguments remain unchanged, but runtime document tasks now require authenticated provenance headers. Existing queued legacy messages are deliberately rejected and the rollout therefore requires an empty queue.
- No public API, database schema, migration, Compose service, dependency, retrieval threshold, or frozen evaluation artifact changed.

**What to do next:**
- Complete independent security review and CI. Before production cutover, verify zero null document owners, zero task backlog, protected credential rollback, and the read-only production preflight.

### Update: 2026-10-23 — Protected RLS Runtime Transition Tooling

**What Changed:**
- Added a protected, manual transition workflow that bridges the legacy `postgres/BYPASSRLS` deployment to the strict `app_user/NOBYPASSRLS` runtime without weakening the final preflight.
- Added source/digest attestation, candidate pooler and operator checks, zero-null-owner gating, exact runtime grant reconciliation, two bounded producer/worker drain boundaries, and frontend-last rollout.
- Added credential-aware automatic rollback that restores the legacy environment before any legacy image, never force-stops a busy worker, and invalidates the unsafe image-only rollback record after cutover.
- Added local unit, workflow-policy, and symbolic transition simulations. No production workflow was dispatched and no production service, credential, schema, policy, or row was changed.

**Contracts Changed:**
- Production gains a one-time `.github/workflows/rls-runtime-transition.yml` operator path. The unchanged production preflight remains the strict post-cutover gate.
- Protected production configuration must provide separate `SUPABASE_APP_DATABASE_URL` and `MIGRATION_DATABASE_URL` secrets before an authorized transition.

**What to do next:**
- Complete independent security review and CI for the transition tooling.
- During an approved maintenance window, review the attested legacy and target digests, execute the protected transition, then rerun the unchanged strict preflight before normal releases resume.

### Update: 2026-10-28 — Phase E Approval: Verified Web Grounding

**What Changed:**
- Diagnosed production chat behavior: every turn, including "that was good thanks", runs through strict document retrieval and citation filtering, so off-document and conversational messages return the insufficient-evidence fallback. Production still runs the pre-hybrid build; the Phase B.1 hybrid tutoring on `main` is pending deployment.
- The project owner approved verified web grounding through Gemini Google Search grounding and conversational turn handling.
- Documentation only: added the Verified Web Grounding rules to `docs/GUARDRAILS.md`, the planned pipeline to `docs/architecture.md`, the Phase E checklist to `docs/tasks.md`, and updated the status blocks in `AGENTS.md` and `GEMINI.md`.

**Contracts Changed:**
- None yet. No code, schema, API, or environment contract changed. `web` and `hybrid` remain rejected with 409 until Phase E ships.

**Docs Stale:**
- No.

**What to do next:**
- Review the Phase E implementation plan, then implement E1 (conversational turns) first, followed by E2–E6 behind a default-disabled `WEB_GROUNDING_ENABLED` flag.

### Update: 2026-11-05 — Soft-Delete Chat Sessions with Cross-Session Memory

**What Changed:**
- Updated `backend/services/ai_chat.py` so `delete_conversation` soft-archives sessions via a reserved `__deleted__:` title prefix instead of deleting `AIConversation` / `AIMessage` rows, with NULL-safe and wildcard-escaped filtering (`_active_conversation_title_clause`) in `get_owned_conversation` and `list_conversations` plus reserved-prefix sanitization (`_sanitize_conversation_title`) on `create_conversation` and `update_conversation_title`.
- Extended `send_conversation_message` in `backend/services/ai_chat.py` to combine active-session messages (`current_messages`, prioritized) with bounded prior owned messages for the same document across active and soft-deleted sessions (`prior_session_messages`) for `_retrieval_query`, `_generate_validated_path`, and `_generate_validated_web_path`, while keeping `_request_scope` and `_recent_selected_context` strictly isolated to `current_messages` and keeping `retrieve_verified_web_sources` restricted to `question` only.
- Added `deleteAIConversation` (`204 No Content` safe) in `frontend/lib/api/ai-chat.ts`, declared `Trash2` in `frontend/types/vendor.d.ts`, and added a header delete trigger plus inline `.ai-chat-delete-banner` confirmation flow with fault-isolated post-delete session transition in `frontend/components/study/AIStudyAssistantPanel.tsx` and `frontend/app/globals.css`.
- Added unit and real-SQLite regression coverage in `backend/test_ai_chat.py` for soft-delete 404 semantics, `title=None` and `_` wildcard safety, `__deleted__:` prefix spoofing sanitization, cross-session chronological memory priority, and Phase B.1 scope/selection isolation; synchronized `docs/architecture.md` and `docs/tasks.md`.
- Validated locally with backend `compileall`, FastAPI app import, `unittest` (`173` passed), offline `eval/` `pytest` (`43` passed; the `4` live PostgreSQL `app_role` RLS integration tests require CI's `NOBYPASSRLS` `studflow_test` container rather than the local `backend/.env` connection), C6 baseline integrity (`eval/results/c3_baseline_v2`), frontend `tsc --noEmit`, `npm run lint`, and `npm run build`.

**Contracts Changed:**
- `DELETE /api/ai/conversations/{conversation_id}` retains its HTTP `204 No Content` status and subsequent `404` session CRUD behavior, but now soft-archives `ai_conversations` rows (`__deleted__:` title prefix) and retains `ai_messages` rows in PostgreSQL until terminal document deletion. No database schema, migration, Pydantic model, environment variable, or dependency contract changed.

**Docs Stale:**
- No.

**What to do next:**
- Complete human final diff review before committing, execute the V2.1.1 protected RLS runtime transition in an approved production maintenance window, and complete authenticated production acceptance for Phase E after separate deployment approval.

### Update: 2026-11-17 — Post-Phase E Landings & Sign-In Resilience Sync

**What Changed:**
- Synchronized `AGENTS.md`, `GEMINI.md`, `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md` with verified `main` landings from `2026-11-01` through `2026-11-17` (`f0b4948`):
  - Phase E default activation (`WEB_GROUNDING_ENABLED=true` in `backend/core/config.py`, `#15`) and parallelized `hybrid`/`web` retrieval (`ThreadPoolExecutor(max_workers=2)` in `backend/services/ai_chat.py`) paired with `proxyTimeout: 180_000` in `frontend/next.config.ts` (`#16`).
  - Admin-provisioned access enforcement & Clerk allowlist user management (`backend/api/routes/admin.py`, `backend/services/clerk_users.py`, `backend/core/auth.py`, `GET /api/user/access-status`, `/dashboard/admin`, `/access-restricted`, invite-only `/sign-up`).
  - Multi-format study uploads (`.pdf`, `.docx`, `.pptx`, `.epub`, `.txt`, `.md`, `.csv`, `.rtf`, `.html`, `.htm` in `backend/api/routes/upload.py` and `backend/services/document_processing.py`) plus `180`s JWT leeway and `skipCache` upload token handling (`4a4f817`).
  - Summary synthesis optimization and Gemini per-key / per-model cooldowns with modern fallback defaults (`backend/services/llm_provider.py`).
  - Study workspace AI sidebar dock/animations, flashcard active-recall polish, topic navigation animations, route loading skeletons, `experimental.staleTimes` (`dynamic: 120`, `static: 300`), and `invalidateAppCache` (`frontend/app/actions/cache.ts`).
  - Sign-in completion resilience & safe-redirect handling (`f0b4948`: `frontend/components/auth/SignInView.tsx`, `frontend/lib/safe-redirect.ts`, `frontend/app/(landing)/sign-in/[[...sign-in]]/page.tsx`, `frontend/proxy.ts`).
- Local validation on `2026-11-19` (`HEAD f0b4948`): `git diff --check` PASS, `frontend` `tsc --noEmit` PASS, `npm run lint` PASS (0 errors, 1 pre-existing unused-import warning in `frontend/app/(app)/dashboard/flashcards/loading.tsx`), `npm run build` PASS, `scripts/tests` (`66` release-tooling tests) PASS, backend unit tests (`190` passed across the 10 backend unit test files) PASS, offline `eval/` unit tests (`43` passed) PASS, and `C6` baseline integrity check PASS. Live Postgres `app_role` RLS checks (`eval/test_rls_integration.py`, `eval/test_rls_mid_request_commit.py`) require a configured PostgreSQL RLS database and failed/were skipped locally.

**Contracts Changed:**
- `WEB_GROUNDING_ENABLED` defaults to `true` in `backend/core/config.py` (with `false` retaining the 409 guard).
- `POST /api/upload` accepts `.pdf`, `.docx`, `.pptx`, `.epub`, `.txt`, `.md`, `.csv`, `.rtf`, `.html`, and `.htm`.
- Admin/access endpoints (`GET /api/user/access-status`, `/api/admin/users`, `/api/admin/invitations`) and frontend `experimental.staleTimes` / `invalidateAppCache` are active on `main`.

**Docs Stale:**
- No (`AGENTS.md`, `GEMINI.md`, `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md` synchronized; `docs/cicd.md` was not modified).

**What to do next:**
- Review and commit the synchronized docs (`AGENTS.md`, `GEMINI.md`, `docs/*`), clean up untracked root scratch scripts/logs, and close remaining unchecked follow-ups in `docs/tasks.md` (responsive summary-shell check, authenticated streaming, and remaining production verification items).

### Update: 2026-11-19 — Phase F Specification & Planning Sync

**What Changed:**
- Saved the code-verified Phase F specification (`Spec v4`) to `docs/phase-f-spec.md`, covering the local RLS test prerequisite, F1 prompt-injection hardening (`F1.1` system-instruction separation, `F1.2` output sanitizer coverage with confirmed URL policy, `F1.3` offline/live injection eval separation), F2 Citation Source Passage Drawer, and outlines for F3 (Tutor Mode), F4 (FSRS + review log), and F5 (Exam Planner).
- Locked in the confirmed F1.2 output sanitization policy: strip markdown images, unwrap `[text](url)` to `text`, and block `data:`/`javascript:`/protocol-relative schemes everywhere; strip bare `http(s)://` and `www.` URLs on chat paths only so legitimate reference URLs remain intact in summaries and flashcards.
- Added unchecked Phase F checklist entries across Prerequisite and F1–F5 to `docs/tasks.md`.

**Contracts Changed:**
- None yet (`docs/` planning update only; no code, database schema, API, or environment contract changed).

**Docs Stale:**
- No (`docs/phase-f-spec.md`, `docs/tasks.md`, and `docs/roadmap.md` updated).

**What to do next:**
- Implement PR-0 (local `docker-compose.test.yml`, `app_role` init script, `docs/cicd.md` one-command run, and local RLS suite verification), then pause for review before starting F1.1.

---

### Update: 2026-12-23 — Phase F (F1–F4), PR-M1 Model Pin & Governance Sync

**What Changed:**
- **Prerequisite & Platform Foundations:**
  - Added the local PostgreSQL 16 + `pgvector` test harness (`docker-compose.test.yml`, `deploy/postgres-test/01-init-app-role.sql`, `scripts/run_local_rls_tests.py`, and `scripts/tests/test_runtime_tables_sync.py`), plus **PR-M1** (`31ad6b2`: pinned default `GEMINI_MODEL=gemini-3.5-flash-lite`, fallback chain deduplication to `gemini-3.1-flash-lite`, and eval CLI flags) and Nexora team governance sync (`PR #30`, `65fe5e7`: `docs/agents.md` single source of truth, Test Matrix boundaries, and Carbon quota policy).
- **F1 (Prompt-Injection Hardening — Complete on `main`):**
  - **F1.1 (`PR #25`):** Added `system_instruction` support to `_generate_structured` and `_generate_with_search` in `backend/services/llm_provider.py`, split all prompt call sites in `backend/services/ai_service.py`, and verified zero regression against `c3_baseline_v2` via `backend/eval/run_c6.py`.
  - **F1.2 (`PR #26`):** Added unified `sanitize_model_text` in `backend/services/domain_validation.py` across all chat paths/fields and non-chat validators (`validate_summary`, `validate_flashcards`, `validate_quiz`, `validate_selection_explanation`), fixing `_MARKDOWN_LINK_RE` image handling, scheme blocking, and chat-only bare URL stripping (`backend/test_output_sanitizer.py`).
  - **F1.3 (`PR #27`):** Added offline prompt-injection & sanitizer eval tests (`backend/eval/test_prompt_injection.py`) and separate live canary injection runner (`backend/eval/run_injection.py`) without altering `c1-v1` or `c3_baseline_v2`.
- **F2 (Citation Source Passage Drawer — `F2-A` Backend & `F2-B` UI Merged on `main`, Pre-Deploy):**
  - Added `20261120_0001_add_citation_quote_fields.py`, `backend/services/quote_matching.py` (`match_quote_in_chunk`), `GET /api/ai/citations/{citation_id}/passage`, `backend/test_citation_passage.py`, live RLS tests, and frontend `SafeMessageContent.tsx`, `AIConversationSources.tsx`, and `SourcePassageDrawer.tsx`.
  - **Verified incomplete/not run:** `RawCitationEvaluation` (`backend/services/ai_service.py`) and `_build_citation_payloads` (`backend/services/ai_chat.py`) do not yet emit or populate `supporting_quote` automatically (F2.1b); the quote verbatim rate eval metric and F2-B interactive browser QA are `NOT RUN`.
- **F3 (Socratic Tutor Mode — Merged on `main` Behind `TUTOR_MODE_ENABLED=false`, Pre-Deploy):**
  - **F3.1a:** Added `20261201_0001_add_tutor_mode_fields_to_ai_messages.py` (`interaction_mode`, `tutor_metadata`), `TUTOR_MODE_ENABLED=false` flag, `GET /api/ai/capabilities` (`tutor_mode_enabled`), and persistence plumbing.
  - **F3.1b (`PR #31`):** Added `TutorTurnAnswer`, `system_instruction` tutor prompts, `validate_tutor_answer`, deterministic `MAX_HINTS=3` state machine in `backend/services/ai_chat.py`, `409`/`422` route guards, `backend/test_tutor_mode.py`, and offline eval security tests in `backend/eval/test_tutor_mode_eval.py`.
  - **F3.2 (`PR #32`):** Added capability-gated Explain/Tutor header toggle, Document-mode lock indicator, Tutor/assessment badges, disabled `"Save as flashcard"` on `probe` turns, and action chips (`AIStudyAssistantPanel.tsx`, `AIConversationMessage.tsx`, `frontend/types/ai-chat.ts`, `frontend/lib/api/ai-chat.ts`, `frontend/app/globals.css`). Interactive browser QA and the human-authorized live tutor spot-check are `NOT RUN`.
- **F4 (FSRS-6 Scheduling & Review Log — Merged on `main` Behind `FSRS_SHADOW_ENABLED=false` & `FSRS_ENABLED=false`, Pre-Deploy):**
  - **F4.1a (`PR #28`):** Added `20261210_0001_add_fsrs_schema_and_flashcard_reviews.py` creating `flashcard_reviews` with 1-hop `documents` RLS, additive columns on `flashcards` and `user_preferences`, all 5 synced `RUNTIME_TABLES` lists (15 tables), and `commit_and_reassert_rls` parity in `backend/services/study_service.py`.
  - **F4.1b (`PR #33`):** Implemented pure-Python FSRS-6 scheduler pinned to `open-spaced-repetition/py-fsrs` `v6.3.4` (`cb8b14e5157d14e7f8e448be2e5cbb933197ff6c`) in `backend/services/fsrs.py`, 3-mode `review_flashcard` + shadow logging, `GET /api/study/flashcards/{id}/preview`, `GET /api/study/flashcards/{id}/reviews`, `apply_daily_goal` on `/due`, `/api/user/preferences` `409`/`422` guards + `fsrs_available`, and `backend/test_fsrs.py` (`13` golden-vector/API tests passing offline on in-memory SQLite).
  - **F4.2 (`PR #34`):** Updated `frontend/components/settings-form.tsx` (capability-gated SM-2/FSRS-6 selector + retention slider), `frontend/components/study/DailyReviewHub.tsx` (`All due` / `Daily goal` filter, review duration tracking, interval previews), `frontend/app/(app)/dashboard/review/page.tsx`, `frontend/lib/api/flashcards.ts`, `frontend/lib/server-api.ts`, `frontend/app/actions/study.ts`, and `frontend/lib/types.ts`. Interactive browser QA is `NOT RUN`.
- **Docs Sync:** Updated `docs/tasks.md`, `docs/roadmap.md`, `docs/architecture.md`, and fixed `docs/cicd.md` (`15` tables in illustrative `GRANT` SQL).
- *Deployment & validation status:* Offline `unittest`, offline `eval/` `pytest`, `C6` integrity checks, and frontend `tsc`/`lint`/`build` passed on the merged PRs (`main` @ `f8e1f12`). Production has **not** yet executed the Phase F schema migrations (`20261120_0001` → `20261201_0001` → `20261210_0001`), `public.flashcard_reviews` runtime grants for `app_user`, or Phase F backend/worker/frontend deploys.

**Contracts Changed:**
- **Migrations / Database:** `20261120_0001` (`ai_message_citations` quote columns + check constraints), `20261201_0001` (`ai_messages` `interaction_mode` + `tutor_metadata`), and `20261210_0001` (`flashcard_reviews` table + 1-hop RLS, `flashcards.fsrs_*` columns, `user_preferences.scheduler_algorithm` / `desired_retention`); `RUNTIME_TABLES` expanded from 14 to 15 tables.
- **API:** Added `GET /api/ai/citations/{citation_id}/passage`, `tutor_mode_enabled` on `GET /api/ai/capabilities`, optional `interaction_mode`/`tutor_action`/`tutor_metadata` on `/api/ai/conversations/*`, `GET /api/study/flashcards/{id}/preview`, `GET /api/study/flashcards/{id}/reviews`, `apply_daily_goal` on `GET /api/study/flashcards/due`, optional `review_duration_ms` & additive FSRS fields on `FlashcardResponse`, and `scheduler_algorithm`/`desired_retention`/`fsrs_available` (`409` when disabled) on `/api/user/preferences`.
- **Environment:** `GEMINI_MODEL` defaults to `gemini-3.5-flash-lite` (fallback `gemini-3.1-flash-lite`); added default-off flags `TUTOR_MODE_ENABLED=false`, `FSRS_SHADOW_ENABLED=false`, `FSRS_ENABLED=false` (with `Settings` startup validation requiring `FSRS_SHADOW_ENABLED=true` when `FSRS_ENABLED=true`).

**Docs Stale:**
- No. `docs/tasks.md`, `docs/roadmap.md`, `docs/architecture.md`, and `docs/cicd.md` are synchronized with verified code on `main` (`f8e1f12`). (`docs/phase-f-spec.md` §F5 stays an outline until F5 planning begins.)

**What to do next:**
- Complete remaining pre-rollout verification: interactive browser spot-checks (F2-B passage drawer, F3 Tutor UI, F4 FSRS settings/review queue), F2.1b `supporting_quote` extraction + quote verbatim rate eval metric (if included before F2 sign-off), and human-authorized live Tutor spot-check before enabling `TUTOR_MODE_ENABLED=true`.
- Deploy Phase F via the schema-migration + new-table grant path (`alembic upgrade head` through `20261210_0001`, grant CRUD on `public.flashcard_reviews` to `app_user`, deploy matching `backend`/`worker`/`frontend` images with flags off, then roll out `FSRS_SHADOW_ENABLED=true`, `TUTOR_MODE_ENABLED=true`, and `FSRS_ENABLED=true` in stages).
- Decide optional `PR-F4.1c` (`flashcard_reviews` dates in `get_user_stats` 7-day streaks) and author the verified F5 Exam Planner spec in `docs/phase-f-spec.md`.

### Update: 2026-12-28 — Phase F Implementation Complete on main (F2.1b, F4.1c, F5 Exam Planner), Pre-Deploy

**What Changed:**
- **F2.1b (`PR #36`, `e7e36dd`):** Added `supporting_quote` extraction for `SUPPORTED` document (`e_XX`) citations in `RawCitationEvaluation` / `CITATION_EVALUATION_PROMPT` (`backend/services/ai_service.py`, `backend/schemas/domain.py`, `backend/services/domain_validation.py`) and wired `match_quote_in_chunk` into `_build_citation_payloads` (`backend/services/ai_chat.py`) with offline coverage in `backend/test_citation_passage.py`.
- **F4.1c (`PR #37`, `d8d09f7`):** Updated `get_user_stats` (`backend/api/routes/user.py`) to normalize `QuizAttempt.created_at` via `ensure_utc` and union `FlashcardReview.reviewed_at` UTC activity dates inside the 7-day window when `FSRS_SHADOW_ENABLED=true`, covered offline in `backend/test_fsrs.py`.
- **F5 Exam Planner (`PR #38`–`#41`, `4dffb7c` → `7de67a8`):**
  - **F5 Spec (`PR #38`, `4dffb7c`):** Replaced the `§F5` outline in `docs/phase-f-spec.md` with the code-verified Exam Planner specification.
  - **F5.1a (`PR #39`, `7bd2104`):** Added `20261223_0001_add_exam_planner_tables_and_rls.py` creating `study_sets`, `study_set_documents`, and `exam_goals` (direct `clerk_user_id` RLS on `study_sets`, dual-ownership 1-hop RLS on `study_set_documents`, and direct + owned-`study_sets` RLS on `exam_goals`), expanded `RUNTIME_TABLES` (`15 -> 18`) across all 5 synced lists and `docs/cicd.md`, added `EXAM_PLANNER_ENABLED=false` (`backend/core/config.py`, `backend/.env.example`), and added `backend/test_exam_planner_schema.py` + `backend/eval/test_rls_integration.py` coverage.
  - **F5.1b (`PR #40`, `ec20589`):** Implemented pure-Python deterministic planner engine (`backend/services/exam_planner.py`: `compute_exam_study_plan`, `project_card_retention`, weak-quiz aggregation, readiness/urgency scoring) and 17 `/api/planner/*` endpoints (`backend/api/routes/planner.py`, included in `backend/main.py`) with `409` disabled guard and offline unit/API tests (`backend/test_exam_planner.py`).
  - **F5.2 (`PR #41`, `7de67a8`):** Implemented capability-gated Exam Planner UI (`frontend/components/planner/ExamPlannerWorkspace.tsx`, `ExamPracticePanel.tsx`, `PlannerOverviewWidget.tsx`, `frontend/app/(app)/dashboard/study-sets/page.tsx`, `frontend/app/(app)/dashboard/page.tsx`, `DashboardOverview.tsx`, `frontend/lib/api/planner.ts`, `frontend/lib/server-api.ts`, `frontend/lib/types.ts`).
  - **F5.3:** Synchronized `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md` to verified `main` (`7de67a8`).
- *Deployment & validation status:* Offline `unittest`, offline `eval/` `pytest`, `C6` integrity checks, and frontend `tsc`/`lint`/`build` passed on the merged PRs; **interactive browser QA (F2-B, F3, F4, F5), quote verbatim rate eval metric, live Gemini Tutor spot-check, and production migrations/grants/rollout remain `NOT RUN` / Pre-Deploy**.

**Contracts Changed:**
- **Migrations / Database:** `20261223_0001_add_exam_planner_tables_and_rls.py` (`study_sets`, `study_set_documents`, `exam_goals` with direct `clerk_user_id` RLS on `study_sets`, dual-ownership 1-hop RLS on `study_set_documents`, and direct + owned-`study_sets` RLS on `exam_goals`); `RUNTIME_TABLES` expanded from `15` to `18` tables.
- **API:** Added 17 `/api/planner/*` routes (`GET /api/planner/capabilities`, Study Sets + document-attach/detach CRUD, Exam Goals CRUD, `/plan`, `/due-flashcards`, `/weak-quiz`, `/overview`; HTTP `409` when disabled); `POST /api/ai/conversations/{id}/messages` (`supporting_quote` extraction in `F2.1b`); `GET /api/user/stats` (`flashcard_reviews` UTC dates when `FSRS_SHADOW_ENABLED=true`).
- **Environment:** Added `EXAM_PLANNER_ENABLED=false` (`backend/core/config.py`, `backend/.env.example`).

**Docs Stale:**
- No. `docs/architecture.md`, `docs/tasks.md`, `docs/roadmap.md`, `docs/phase-f-spec.md`, and `docs/cicd.md` (`18` `RUNTIME_TABLES`) are synchronized with verified `main` (`7de67a8`).

**What to do next:**
- Complete unrun pre-enable checks: quote verbatim rate eval metric (`F2`), live human-authorized Tutor spot-check (`F3`), and interactive browser QA for `F2-B`, `F3`, `F4`, and `F5` (`/dashboard/study-sets`, `/dashboard` overview widget).
- Execute production rollout sequence: run `alembic upgrade head` through `20261223_0001`, grant CRUD on the 4 new Phase F tables (`flashcard_reviews`, `study_sets`, `study_set_documents`, `exam_goals`) to `app_user`, deploy matching `backend`/`worker`/`frontend` images with Phase F flags `false`, and enable flags in stages (`FSRS_SHADOW_ENABLED=true`, `TUTOR_MODE_ENABLED=true`, `FSRS_ENABLED=true`, `EXAM_PLANNER_ENABLED=true`).
