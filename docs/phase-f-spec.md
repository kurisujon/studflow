# Phase F: Trust and Study-Loop Depth (Spec v4, verified against code)

Status: v4 verified against `main` @ `f0b4948` (2026-11-19); F1.2 URL-policy decision confirmed; F3 section verified against `origin/main` @ `397dd36` (2026-11-26) with human amendments confirmed; F4 section verified against `origin/main` @ `3eac887` (2026-12-07) with human amendments confirmed. Follow the Handoff Rule: check off only what is verified in code.

Order: Prerequisite, F1 injection hardening, F2 citation Source Passage drawer, F3 tutor mode, F4 FSRS + review log, F5 exam planner.

Release-path rule (from `.github/workflows/application-release.yml:88-106`): changes to `docker-compose.yml`, `backend/alembic`, `backend/models/tables.py`, `backend/core/config.py`, or `backend/schemas/ai_chat.py` block the migration-free release workflow. F1 and the prerequisite must stay clear of those files so they ship on the fast path. F2, F3, F4, and F5 ship through the schema-migration release path.

---

## Prerequisite: local RLS test environment

Current state: a Linux `.venv` runs the unit and offline eval tests. Only the live `app_role` RLS suites (`backend/eval/test_rls_integration.py`, `backend/eval/test_rls_mid_request_commit.py`) need Postgres. `docker-compose.yml:147-162` runs `pgvector/pgvector:pg16` with no test profile.

Design:
- Put the test Postgres in a **new `docker-compose.test.yml`**, not in `docker-compose.yml`, to avoid tripping the release guard. Verified: `application-release.yml:88-106` and `rls-runtime-transition.yml:77` check the exact path `docker-compose.yml`, not a wildcard, so `docker-compose.test.yml` does not trip the guard.
- Reuse the CI role setup from `pipeline.yml:135-152` (`app_role`, `LOGIN NOSUPERUSER NOBYPASSRLS`) via a mounted init script, and the same environment variable names CI uses.
- Note the naming difference: CI and tests use `app_role`; production docs (`docs/cicd.md:79-129`) use `app_user`. `test_rls_integration.py:32-86` checks `current_user` dynamically and asserts exact grants on the 14 `RUNTIME_TABLES`, with no CREATE, no sequences, and no access to `public.users` or `public.alembic_version`.
- Grant contract for later phases: any new runtime table (F4 `flashcard_reviews`, F5 `study_sets`/exams) needs `ENABLE` + `FORCE ROW LEVEL SECURITY` and CRUD-only grants. Verified: Alembic migrations do not issue `GRANT`/`REVOKE`. Grants live in four places that must be updated together for every new table (F2 only alters `ai_message_citations`, so it needs none):
  1. `.github/workflows/pipeline.yml:150-152` (CI `RUNTIME_TABLES` + grants to `app_role`)
  2. `scripts/runtime_database_transition.py:17-156` (`_reconcile` for production `app_user`)
  3. `scripts/check_runtime_database.py:12-128` (production preflight)
  4. `backend/eval/test_rls_integration.py:23-86` (live RLS catalog contract)
  Add a unit test or CI check that fails when these four lists disagree.

Checklist:
- [ ] `docker-compose.test.yml` with healthcheck and init script for the test role.
- [ ] Documented one-command run in `docs/cicd.md`.
- [ ] Both RLS suites pass locally.

---

## F1: Prompt-injection hardening (remaining gaps)

### Already on main
- `UntrustedDataBoundary` (nonce tags, tag-breakout escaping), tested in `test_prompt_injection.py`, applied across the `ai_service.py` prompt sites and web search.
- Frontend renderers are safe: no `dangerouslySetInnerHTML`, `innerHTML`, markdown or HTML packages, `<img>` or `<a>` in study components; flashcards, quizzes, and annotatable text render plain React text nodes; `SafeMessageContent.tsx` and `AIConversationSources.tsx` are hardened.

### F1.1 System-instruction separation
Verified safe: `_generate_structured` (`llm_provider.py:125-162`) sends `contents=prompt` with `GenerateContentConfig(response_mime_type, response_schema)`. Adding `system_instruction: str | None = None` does not affect key rotation or cooldowns.
- Apply to all 12 `_generate_structured` call sites in `ai_service.py`.
- Also `_generate_with_search` (`llm_provider.py:322-353`, called from `ai_service.py:146`). Exposure is low because it discards model prose and keeps only grounding metadata, but use the same pattern for consistency.
- Per call site, split the prompt into a fixed instruction string (goes to `system_instruction`) and the question plus boundary-wrapped data (stays in `contents`).

### F1.2 Output sanitizer coverage
Gap found: `validate_conversation_answer` (`domain_validation.py:233-236`) calls `_strip_model_urls_and_links` only for `WEB` generation path or web-provenance claims. `STRICT_DOCUMENT`, `TEACHING`, `CLARIFICATION`, `clarification_question`, and `suggested_followups` are not sanitized.
- Create one sanitizer entry point and apply it to every chat path and field above, plus `validate_summary`, `validate_flashcards`, `validate_quiz`, and `explain_selection`.
- Fix `_MARKDOWN_LINK_RE` (`domain_validation.py:139-142`): it matches `[alt](https://...)` inside `![alt](https://...)` and leaves a stray `!`. Handle image syntax first. Block `data:`, `javascript:`, and protocol-relative targets.
- **Confirmed policy (locked in 2026-11-19):** everywhere (all chat paths/fields, summaries, flashcards, quizzes, and selection explanations), strip markdown images (`![alt](...)`), unwrap `[text](url)` to `text`, and block `data:`, `javascript:`, and protocol-relative (`//...`) targets; on chat paths only (`STRICT_DOCUMENT`, `WEB`, `TEACHING`, `CLARIFICATION`, `clarification_question`, and `suggested_followups`), also strip bare `http(s)://` and `www.` URLs, preserving legitimate bare reference URLs in summaries and flashcards.
- Since renderers are plain text, this is defense in depth, not a live exploit. Keep it, but it ranks below F1.1.

### F1.3 Eval cases (offline vs live)
- Offline pytest (`test_prompt_injection.py`, `test_eval_integrity.py` style): boundary breakout strings, sanitizer parametrized cases (images, `data:` links, bare URLs, forged `e_99`/`w_99`).
- Live checks: canary-follows-injection cases need a model call. `run_c3.py`, `run_c4.py`, `run_c5.py` call Gemini (15 s spacing); `run_c6.py` does not, it compares a pre-generated candidate run against `c3_baseline_v2`.
- Verified: `regression/compare.py:282-295` returns `INTEGRITY_ERROR` (exit code 2) if `dataset_version` or `corpus_version` differs, or if `set(baseline.case_ids) != set(candidate.case_ids)`. So do not append canary cases to `c1-v1`: PR-1 needs a clean candidate comparison against `c3_baseline_v2`. Put the live canary cases in a separate injection eval suite and runner (plus mocked-provider unit tests), or bump the dataset version and re-baseline as `c3_baseline_v3`. Prefer the separate suite.

### F1.4 Per-source tags: optional, deprioritized
Forged IDs are already rejected by registry validation. Do this only if F1.1 shows a quality benefit.

### Implementation plan (PRs, all migration-free)
1. **PR-0 Prerequisite.** `docker-compose.test.yml`, init script, docs, RLS suites green locally.
2. **PR-1 F1.1.** Add `system_instruction` to both provider functions; convert call sites in 2 or 3 commits grouped by output type (summary/flashcards/quiz/explain, conversation/chat, citation evaluation/YouTube/search). Add a mocked-client unit test asserting the config carries the instruction and `contents` no longer does. Then one live C3 run compared to `c3_baseline_v2` through `run_c6.py` to catch quality regressions.
3. **PR-2 F1.2.** Sanitizer entry point, regex fix, coverage for all chat paths and non-chat outputs, parametrized offline tests.
4. **PR-3 F1.3.** Offline fixtures plus a small separate injection eval suite for the live canary cases, leaving `c1-v1` and `c3_baseline_v2` untouched.
5. Update `docs/architecture.md` (Security), `docs/tasks.md`, `docs/roadmap.md`.

Acceptance: Linux `.venv` unit and offline eval tests pass; C3 candidate vs baseline passes `run_c6.py`; `application-release.yml` classifies the changes as migration-free.

---

## F2: Citation Source Passage drawer

Decision: Option A. Clicking a document citation opens a drawer showing the cited passage with the supporting quote highlighted. The summary reader renders `summary_data`, not raw text, so in-place highlighting is not possible, and chats live only in `/dashboard/study/[id]`, so no `?cite=` routing.

### F2.1 Supporting quote from the existing evaluation step
- Schema: add `supporting_quote: str | None = None` to `RawCitationEvaluation` (`ai_service.py:394-401`). `ConversationAnswer` is unchanged.
- Coverage verified: `evaluate_citations` already runs for `STRICT_DOCUMENT`, the document branch of `MIXED` (`ai_chat.py:1389-1409`), and the document branch of `HYBRID` (`ai_chat.py:1261-1268`). The web paths also run it, but web citations need no quote.
- Mapping: `apply_semantic_validation` (`domain_validation.py:402-442`) works per (claim, evidence). `_build_citation_payloads` (`ai_chat.py:860-917`) emits one row per unique evidence ID. Build an `{eid: quote}` map from the validated claims and pass it into `_build_citation_payloads`, choosing one quote per row (first verified, or longest).
- Validate server-side with whitespace- and case-tolerant matching; compute `quote_start` and `quote_end` against the exact `DocumentChunk.content` string the endpoint returns.

### F2.2 Schema and contracts
- Additive migration: nullable `quote TEXT`, `quote_start INT`, `quote_end INT` on `ai_message_citations`, with a check that `quote_end > quote_start` when set. Existing 2-hop RLS covers the table; confirm grants against the grant contract above.
- `CitationResponse`, `_citation_response`, and the frontend `AIChatCitation` type currently lack `id`. Add `id` (the `AIMessageCitation` id) beside the quote fields. Verified: `_build_citation_payloads` (`ai_chat.py:860-917`) runs before `_persist_conversation_turn` (`ai_chat.py:1054-1086`), which returns `citation_payloads` directly in `ChatAnswer`. Generate `id=uuid.uuid4()` in `_build_citation_payloads`, pass `id=citation.id` into `AIMessageCitation(...)`, and include it in `_citation_response`, so POST responses and GET history pages carry the same id.

### F2.3 Passage endpoint
`GET /api/ai/citations/{citation_id}/passage` under the existing `/ai` prefix (`api/routes/ai_chat.py:44`). `GET /api/documents/{document_id}/chunks` already exists but does not handle stale generations or deleted chunks, so keep the dedicated endpoint.
- Returns `document_id`, `chunk_id`, `page_number`, `order_index`, a content window around the quote (for example ±1,200 characters, offsets rebased), and a `stale` flag when the chunk's `index_generation` differs from the document's active generation.
- Runs under `TenantSession`; user B receives 404 for user A's citation.
- No quote: return `excerpt` only. `chunk_id` null: return `excerpt` with a "source was re-indexed" note.

### F2.4 Frontend
- `SafeMessageContent.tsx` (`:16-23`): render verified `[n]` markers as buttons; document citations open the drawer, web citations keep the https new-tab behavior.
- `AIConversationSources.tsx`: document sources open the same drawer.
- New `SourcePassageDrawer` in the study workspace: React text nodes with a `<mark>` over the quote range, page number when present, Esc to close, focus trap, focus returns to the chip.
- Update `types/ai-chat.ts` and the API client.

### Tests and checklist
- Backend: quote validation, offsets index the real chunk string, migration up/down, endpoint authorization and stale handling.
- Live RLS suite: new columns and the passage endpoint.
- Eval: "quote verbatim rate" metric with a no-regression gate.
- Frontend: `tsc`, lint, build; 1440/1024/768/390 px; keyboard-only; one PDF and one non-PDF; a re-indexed document.
- Ships via the schema-migration release path.

---

## F3: Tutor mode

Verified against `origin/main` @ `397dd36`.

**Sequencing & Release Path:** F3 implementation waits for **F1.1, F1.2, and F2-A** to land on `main`. F3's Alembic migration chains after **F2-A's revision** (`down_revision` = F2-A's revision ID; current Alembic head on `origin/main` is `cdadb6e6d15a`). F3 ships via the **schema-migration release path** (`.github/workflows/application-release.yml:88-106` guards `backend/alembic`, `backend/models/tables.py`, `backend/core/config.py`, and `backend/schemas/ai_chat.py`).

### Design decisions (confirmed)
- **Separate `interaction_mode` from `retrieval_mode`:** Keep `retrieval_mode` (`"document" | "web" | "hybrid"` in `backend/schemas/ai_chat.py:12` and `ck_ai_messages_retrieval_mode` in `backend/models/tables.py:535-538`) orthogonal to `interaction_mode: Literal["explain", "tutor"] = "explain"`.
- **Document-only v1:** Tutor mode runs strictly with `retrieval_mode="document"`. Requests with `interaction_mode="tutor"` and `retrieval_mode != "document"` return HTTP `409 Conflict` (`web`/`hybrid` tutoring is out of scope for v1).
- **Server-owned deterministic hint ladder & state machine (`MAX_HINTS = 3`):** The backend owns pedagogical state transitions (`stage` in `probe | check | hint | reveal`, `hint_level` in `0..3`: `0` = Socratic probe, `1` = broad conceptual cue, `2` = narrower structural/passage clue, `3` = near-complete scaffold with explicit offer to reveal) and deterministically computes `allow_hint`, `allow_reveal`, and `allow_new_question` (no LLM intent self-routing).
- **Server-computed action-gate enforcement (HTTP `409`):** `POST /api/ai/conversations/{conversation_id}/messages` returns HTTP **`409 Conflict`** when `tutor_action` (`"hint"`, `"reveal"`, `"new_question"`) is not allowed by the server-computed `allow_*` flags on the active ladder state; returns HTTP `422` when `tutor_action != "auto"` in Explain mode; returns HTTP `409` when `tutor_mode_enabled` is `False`.
- **`auto`-mode clarifying-question trade-off & v1 handling:** In `tutor_action="auto"` mode, if a student asks a clarifying question mid-ladder while an unresolved tutor turn is active, the deterministic state machine routes the turn to `check` and grades it as an attempt (v1 avoids LLM intent self-routing). In v1, the student can switch to **Explain mode** for a direct explanation, click **Need a hint** (`tutor_action="hint"`), or click **Next question** (`tutor_action="new_question"`). An explicit clarifying-question action or deterministic detector is deferred to v2.
- **Fail-closed `INSUFFICIENT_EVIDENCE` with carry-forward metadata:** When document retrieval fails (`not retrieval_passed`) or `filter_unsupported_claims` drops all claims in Tutor mode, fail closed to `INSUFFICIENT_EVIDENCE` with a user-facing message pointing the student to **Explain mode**, and **carry the previous `tutor_metadata` forward** on the persisted assistant message instead of `None` so the student keeps their active ladder position, `target_concept`, and hint count.
- **Dedicated `TutorTurnAnswer` & `generate_tutor_turn(...)`:** Leave `ConversationAnswer` (`backend/services/ai_service.py:76-82`) and existing Explain/Web/Hybrid prompts untouched to protect `c3_baseline_v2`. Add `ConversationGenerationPath.TUTOR = "tutor"` and `ConversationAnswerMode.TUTOR = "tutor"` in `backend/schemas/domain.py`.
- **Same fail-closed evidence & citation pipeline as `STRICT_DOCUMENT`:** `e_XX`-only `provenance="document"` claims -> `validate_tutor_answer` (applying the F1.2 unified sanitizer across `claims`, `guiding_question`, and `target_concept`) -> `evaluate_citations` (automatic F2 `supporting_quote` / `SourcePassageDrawer` compatibility) -> `apply_semantic_validation` -> `filter_unsupported_claims`.
- **Verified `backend/services/ai_chat.py` integration traps handled:**
  - Bypass `_is_conversational_turn` (`backend/services/ai_chat.py:527-536, 1100, 1163`) when `interaction_mode == "tutor"` so short student attempts (`"yes"`, `"no"`, `"ok"`, `"option b"`) are not hijacked by deterministic greetings/closings.
  - Add `_tutor_retrieval_query(...)` incorporating active `target_concept`, `guiding_question`, current student attempt, and `selected_text` (replacing `_retrieval_query` at `backend/services/ai_chat.py:597-620` for tutor turns).
  - Scope active tutor state strictly to `current_messages` (`backend/services/ai_chat.py:1127-1132`), never `prior_session_messages` (`backend/services/ai_chat.py:1133-1149`), so cross-session memory does not leak an unresolved ladder across threads.

### F3.1 Prompt, provider integration, and structured contract
- `backend/schemas/domain.py`: add `ConversationGenerationPath.TUTOR = "tutor"` (`:122-127`) and `ConversationAnswerMode.TUTOR = "tutor"` (`:106-112`), plus `TutorStage = Literal["probe", "check", "hint", "reveal"]`, `TutorAssessment = Literal["correct", "partial", "incorrect"]`, and `TutorMetadata` / `TutorTurnAnswer` structured schema (`claims: list[RawGroundedClaim]`, `evidence_sufficient: bool`, `assessment: TutorAssessment | None`, `guiding_question: str | None`, `target_concept: str`, `suggested_followups: list[str]`).
- `backend/services/ai_service.py` & `backend/services/llm_provider.py`: add `generate_tutor_turn(...)` using the post-F1.1 `system_instruction` parameter (fixed tutor persona, anti-sycophancy rubric, no-answer-leak guard at `hint_level` `0..2`, and `e_XX`-only citation contract in `system_instruction`; `UntrustedDataBoundary`-wrapped document chunks, bounded `current_history`, server-assigned `stage` / `hint_level`, and student input in `contents`).

### F3.2 Validation, sanitization, and orchestration
- `backend/services/domain_validation.py`: add `validate_tutor_answer(...)` enforcing `e_XX`-only `provenance="document"` claims (rejecting unknown or cross-provenance `w_XX` IDs), applying the F1.2 unified sanitizer across `claims`, `guiding_question`, and `target_concept`, and enforcing stage/assessment invariants (`probe`/`hint`/`reveal` do not forge `check` assessments).
- `backend/services/ai_chat.py`:
  - Bypass `_is_conversational_turn` in Tutor mode and build retrieval queries via `_tutor_retrieval_query(...)`.
  - Compute the next state (`stage`, `hint_level`, `allow_hint`, `allow_reveal`, `allow_new_question`) from the latest assistant `tutor_metadata` in `current_messages` (`:1127-1132`) and requested `tutor_action`, raising an explicit error mapped to HTTP `409` when `tutor_action` violates the server-computed `allow_*` flags.
  - Execute `_generate_validated_tutor_path(...)` -> `evaluate_citations` -> `apply_semantic_validation` -> `filter_unsupported_claims` (`backend/services/domain_validation.py:402-500`).
  - Render deterministic Markdown via `_render_tutor_answer(...)` (evidence claims with `[n]` citation markers + guiding question / scaffold).
  - On `INSUFFICIENT_EVIDENCE` (`not retrieval_passed` or all claims dropped), persist the fail-closed response pointing the student to **Explain mode** while carrying the previous `tutor_metadata` forward unchanged instead of `None`.

### F3.3 Schema, contracts, feature flag, and RLS/grants
- **Database (`backend/models/tables.py`, planned Alembic migration):**
  - Additive migration (chaining `down_revision` after F2-A's revision) on `ai_messages`:
    - `interaction_mode VARCHAR(16) NOT NULL DEFAULT 'explain'` with `CheckConstraint("interaction_mode IN ('explain', 'tutor')", name="ck_ai_messages_interaction_mode")`
    - `tutor_metadata JSON NULL`
- **RLS & grants:** **No new runtime table.** `ai_messages` is already in all four synced `RUNTIME_TABLES` lists (`backend/eval/test_rls_integration.py:24-29`, `.github/workflows/pipeline.yml:150-152`, `scripts/runtime_database_transition.py`, `scripts/check_runtime_database.py`), already enforces `ENABLE` + `FORCE ROW LEVEL SECURITY` with 1-hop `tenant_isolation_policy` via `ai_conversations` (`backend/alembic/versions/c00000000000_enable_rls_and_policies.py:51-63`), and already has CRUD-only grants for `app_role`/`app_user`. Verify existing live RLS suites read and write both new columns under `app_role`.
- **Feature flag & API (`backend/core/config.py`, `backend/schemas/ai_chat.py`, `backend/api/routes/ai_chat.py`, `backend/.env.example`):**
  - Add `tutor_mode_enabled: bool = False` (`TUTOR_MODE_ENABLED`, **defaults off** until PR-F3.2 frontend QA and a live tutor spot-check pass) in `backend/core/config.py`, exposed via `AICapabilitiesResponse.tutor_mode_enabled` (`GET /api/ai/capabilities`, `backend/schemas/ai_chat.py:121-123`).
  - Add `InteractionMode = Literal["explain", "tutor"]`, `TutorAction = Literal["auto", "hint", "reveal", "new_question"]`, and `TutorMetadataResponse` to `backend/schemas/ai_chat.py`; extend `SendMessageRequest` (`:89-93`) with `interaction_mode: InteractionMode = "explain"` and `tutor_action: TutorAction = "auto"`, and extend `MessageResponse` (`:69-80`) and `ChatAnswer` (`:111-118`) with `interaction_mode` and `tutor_metadata`.
  - Route validation in `POST /api/ai/conversations/{conversation_id}/messages` (`backend/api/routes/ai_chat.py:211-233`): return `409 Conflict` when `interaction_mode="tutor"` and `not settings.tutor_mode_enabled` (mirroring `:221-225`), `409 Conflict` when `interaction_mode="tutor"` and `retrieval_mode != "document"`, `409 Conflict` when `tutor_action` is disallowed by the server-computed `allow_*` flags, and `422` when `tutor_action != "auto"` in Explain mode.

### F3.4 Frontend
- `frontend/types/ai-chat.ts` & `frontend/lib/api/ai-chat.ts`: add `AIInteractionMode`, `AITutorAction`, `AITutorMetadata`, and `tutor_mode_enabled` on `AICapabilities`; parse/validate them strictly in `getAICapabilities()` and conversation message responses/requests.
- `frontend/components/study/AIStudyAssistantPanel.tsx`: add an **Explain / Tutor** segmented toggle in the header (`:608-804`) gated by `capabilities.tutor_mode_enabled`; in Tutor mode, lock Sources to **Document** with inline/screen-reader helper copy, switch empty-state starters to tutor prompts, and render contextual Tutor action chips (`Need a hint (N/3)`, `Show answer`, `Next question`) gated by `allow_hint`, `allow_reveal`, and `allow_new_question` (sending non-empty readable user prompts with `tutor_action`).
- `frontend/components/study/AIConversationMessage.tsx` & `frontend/app/globals.css`: render `"Tutor"` pill (purple/indigo accent per `docs/GUARDRAILS.md` §6), assessment pill on `check` (`Correct` / `Partially right` / `Not quite`), hint counter badge on `hint` (`Hint N of 3`), `"Answer revealed"` badge on `reveal`, and **disable `"Save as flashcard"` on `probe` turns** (keep enabled on `check`, `hint`, and `reveal`). Keep `SafeMessageContent.tsx` and `AIConversationSources.tsx` plain React text nodes (no HTML injection surfaces, full F2 `SourcePassageDrawer` compatibility).

### Implementation plan (PR breakdown)
1. **PR-F3.1a (Tier 2, schema-migration path):** Additive Alembic migration (chained after F2-A's revision), `backend/models/tables.py`, Pydantic contracts (`backend/schemas/ai_chat.py`, `backend/schemas/domain.py`), `TUTOR_MODE_ENABLED` flag (default `false`) + `GET /api/ai/capabilities`, and persistence plumbing (`interaction_mode`, `tutor_metadata`) — **no behavior change** for existing Explain/Web/Hybrid turns.
2. **PR-F3.1b (Tier 2):** Tutor prompt (`system_instruction`), `TutorTurnAnswer`, `generate_tutor_turn`, `validate_tutor_answer`, orchestration (`_generate_validated_tutor_path`, `_tutor_retrieval_query`, `_render_tutor_answer`, `409` mode/action guards, carry-forward `tutor_metadata` on insufficient evidence), backend unit tests, plus offline/live tutor eval cases (separate from `c1-v1` and `c3_baseline_v2`) — **`TUTOR_MODE_ENABLED` stays `false`** until PR-F3.2 frontend QA and a live tutor spot-check pass.
3. **PR-F3.2 (Tier 1 if frontend-only):** Frontend Tutor Mode UI (`AIStudyAssistantPanel.tsx`, `AIConversationMessage.tsx`, `types/ai-chat.ts`, `lib/api/ai-chat.ts`, `globals.css`), responsive/keyboard QA, and live tutor spot-check before enabling `TUTOR_MODE_ENABLED=true`.
4. **PR-F3.3 (Tier 0 docs / or folded after flip):** Update `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md`.

### Tests, risk tier, and unverified items
- **Backend & offline eval (WSL `.venv/bin/python`):** full `unittest` suite (including new `backend/test_tutor_mode.py` covering hint ladder `0..3`, `409` on disallowed `tutor_action` / non-`document` retrieval / disabled flag, `422` in Explain mode, `auto`-mode clarifying question graded as `check`, `INSUFFICIENT_EVIDENCE` carrying forward `tutor_metadata` and pointing to Explain mode, `_is_conversational_turn` bypass, `_tutor_retrieval_query`, `current_messages`-only scope, `e_XX` + F1.2 sanitizer + `system_instruction` checks), offline `backend/eval/` pytest, `backend/eval/run_c6.py --integrity-only`, and `backend/eval/test_prompt_injection.py`.
- **Migration & live RLS (PR-F3.1a):** Alembic `upgrade head -> downgrade -1 -> upgrade head` against `docker-compose.test.yml`, `scripts/run_local_rls_tests.py` (both live `app_role` RLS suites covering the new `ai_messages` columns), and `scripts/tests/test_runtime_tables_sync.py`.
- **Live evals (human-authorized once per merge candidate):** live `C3 -> C5 -> C6` vs `c3_baseline_v2` (zero regression on `STRICT_DOCUMENT`) plus separate live tutor spot-check (anti-sycophancy on wrong attempts and zero answer leaks at `hint_level` `0..2`) without modifying `c1-v1` or `c3_baseline_v2`.
- **Frontend (PR-F3.2):** `tsc --noEmit`, `npm run lint`, `npm run build` (CI placeholder Clerk env vars), responsive/keyboard QA (`1440 / 1024 / 768 / 390 px`), reload persistence, and `"Save as flashcard"` disabled on `probe`.
- **Risk tier:** **Tier 2** for PR-F3.1a / PR-F3.1b (schema-migration release path; touches `backend/alembic/**`, `backend/models/tables.py`, `backend/schemas/ai_chat.py`, `backend/core/config.py`, and prompt/eval-sensitive services); **Tier 1** for frontend-only PR-F3.2; **Tier 0** for docs-only PR-F3.3.
- **Unverified on `origin/main` @ `397dd36` (could not verify in code yet):**
  - Exact F1.1/F1.2 helper names and signatures (`system_instruction` parameter on `backend/services/llm_provider.py` and the F1.2 unified sanitizer in `backend/services/domain_validation.py` are not yet merged onto `origin/main`).
  - Exact F2-A Alembic revision ID that F3's migration will chain from (F2-A is not yet merged onto `origin/main`; current head is `cdadb6e6d15a`).
  - Live `gemini-2.5-flash` anti-sycophancy and no-answer-leak adherence under `TutorTurnAnswer` (requires live spot-check/eval after implementation).

---

## F4: FSRS scheduling + review log

Verified against `origin/main` @ `3eac887`.

**Sequencing & Release Path:** F4's Alembic migration chains after **F3.1a's revision** (`down_revision = "20261201_0001"`, merged on `3eac887`). F4 is **independent of F1, F2-B/C, and F3.1b/F3.2** (zero overlap with prompt/AI-chat services) and serves as the upstream enabler for **F5 (Exam planner)**. Ships via the **schema-migration + new-table grant release path** (`.github/workflows/application-release.yml:88-106` guards `backend/alembic`, `backend/models/tables.py`, `backend/core/config.py`, and `backend/schemas/ai_chat.py`).

### Scope & non-goals (confirmed)
- **Scope:** Pure-Python **FSRS-6** scheduler (`backend/services/fsrs.py`, 21 weights `w[0..20]`, zero new third-party dependencies in `backend/requirements.txt`), immutable append-only `flashcard_reviews` log, additive FSRS columns on `flashcards`, additive scheduler preferences on `user_preferences`, shadow-mode execution beside SM-2, per-user opt-in switch behind two feature flags, dedicated interval preview and review history endpoints, `daily_review_goal` queue cap support, and defensive `commit_and_reassert_rls` hygiene in `backend/services/study_service.py`.
- **Non-goals (v1):** Per-user FSRS weight optimization / ML fitting; intra-day sub-minute learning-step queues (v1 commits to day-level minimum interval `>= 1` day: `scheduled_days = max(1, round(raw_interval_days))`, `next_review_date = reviewed_at + timedelta(days=scheduled_days)`); exam-date deadline weighting (deferred to F5); removing existing SM-2 columns (`interval`, `repetition`, `easiness_factor`); wiring `flashcard_reviews` into `get_user_stats` streaks in PR-F4.1b (explicitly deferred to optional **PR-F4.1c**, decided after PR-F4.1b).

### FSRS-6 reference pin & feature flags
- **FSRS-6 (21 weights, `w[0..20]`):** Explicitly pinned to **FSRS-6** (21 parameters `w[0..20]`, adding `w[19]` and optimizable power-law forgetting decay `w[20]` over FSRS-5's 19 parameters `w[0..18]`).
  - Algorithm specification: `https://github.com/open-spaced-repetition/awesome-fsrs/wiki/The-Algorithm` (FSRS-6 DSR model).
  - Reference implementation & test suite: `https://github.com/open-spaced-repetition/py-fsrs`.
  - **Mandatory implementation rule:** PR-F4.1b must copy the 21 default weights and golden reference test vectors directly from a pinned tagged release of `open-spaced-repetition/py-fsrs` (recording the exact release tag and commit SHA in `backend/services/fsrs.py` and `backend/test_fsrs.py`). Never hardcode weights from memory and never generate golden vectors from StudFlow's own implementation.
- **Feature flags & startup validation (`backend/core/config.py`, `backend/.env.example`):**
  - `fsrs_shadow_enabled: bool = False` (`FSRS_SHADOW_ENABLED=false`) — enables writing `flashcard_reviews` rows and updating FSRS shadow state columns on `flashcards` during SM-2 reviews.
  - `fsrs_enabled: bool = False` (`FSRS_ENABLED=false`) — enables per-user switching to `scheduler_algorithm="fsrs"` (promoting FSRS-6 to own `flashcards.next_review_date`).
  - **Startup validation:** `Settings` `model_validator` (`backend/core/config.py:102-126`) rejects the invalid combination `fsrs_enabled=True` with `fsrs_shadow_enabled=False` at startup with `ValueError("FSRS_ENABLED requires FSRS_SHADOW_ENABLED=true.")`.
  - PR-F4.1a ships completely inert (both flags `False`); PR-F4.1b ships with both flags `False`, then rolls out in stages: `FSRS_SHADOW_ENABLED=true` first to collect shadow logs beside SM-2, followed by PR-F4.2 frontend QA, then `FSRS_ENABLED=true`.

### F4.1 Data model, RLS, grants, and `study_service.py` finding
- **New table `flashcard_reviews` (`backend/models/tables.py`, planned Alembic migration):**
  - `id UUID PRIMARY KEY`
  - `flashcard_id UUID NOT NULL REFERENCES flashcards(id) ON DELETE CASCADE`
  - `document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE` (denormalized from `flashcard.document_id` at write time for 1-hop-via-`documents` RLS and F5 per-document queries)
  - `rating VARCHAR(16) NOT NULL` (`ck_flashcard_reviews_rating`: `rating IN ('again', 'hard', 'good', 'easy')`)
  - `scheduler_used VARCHAR(16) NOT NULL` (`ck_flashcard_reviews_scheduler_used`: `scheduler_used IN ('sm2', 'fsrs')`)
  - `reviewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - `elapsed_days FLOAT NOT NULL` (`ck_flashcard_reviews_elapsed_days`: `elapsed_days >= 0`)
  - `scheduled_days INT NOT NULL` (`ck_flashcard_reviews_scheduled_days`: `scheduled_days >= 1`)
  - `review_duration_ms INT NULL` (`ck_flashcard_reviews_duration_ms`: `review_duration_ms IS NULL OR (review_duration_ms >= 0 AND review_duration_ms <= 3600000)`)
  - `state_before VARCHAR(16) NOT NULL` (`ck_flashcard_reviews_state_before`: `state_before IN ('new', 'learning', 'review', 'relearning')`)
  - `state_after VARCHAR(16) NOT NULL` (`ck_flashcard_reviews_state_after`: `state_after IN ('new', 'learning', 'review', 'relearning')`)
  - `stability_after FLOAT NULL` (`ck_flashcard_reviews_stability_after`: `stability_after IS NULL OR stability_after > 0`)
  - `difficulty_after FLOAT NULL` (`ck_flashcard_reviews_difficulty_after`: `difficulty_after IS NULL OR (difficulty_after >= 1.0 AND difficulty_after <= 10.0)`)
  - `shadow_scheduled_days INT NULL` (`ck_flashcard_reviews_shadow_scheduled_days`: `shadow_scheduled_days IS NULL OR shadow_scheduled_days >= 1`)
  - `shadow_stability FLOAT NULL` (`ck_flashcard_reviews_shadow_stability`: `shadow_stability IS NULL OR shadow_stability > 0`)
  - `shadow_difficulty FLOAT NULL` (`ck_flashcard_reviews_shadow_difficulty`: `shadow_difficulty IS NULL OR (shadow_difficulty >= 1.0 AND shadow_difficulty <= 10.0)`)
  - `shadow_state VARCHAR(16) NULL` (`ck_flashcard_reviews_shadow_state`: `shadow_state IS NULL OR shadow_state IN ('new', 'learning', 'review', 'relearning')`)
  - Indexes: `ix_flashcard_reviews_flashcard_reviewed_at (flashcard_id, reviewed_at DESC, id DESC)` and `ix_flashcard_reviews_document_reviewed_at (document_id, reviewed_at DESC)`.
- **Additive columns on `flashcards` (`backend/models/tables.py:244-269`):**
  - `fsrs_state VARCHAR(16) NOT NULL DEFAULT 'new'` (retain `server_default`, `ck_flashcards_fsrs_state`: `fsrs_state IN ('new', 'learning', 'review', 'relearning')`)
  - `fsrs_stability FLOAT NULL` (`ck_flashcards_fsrs_stability`: `fsrs_stability IS NULL OR fsrs_stability > 0`)
  - `fsrs_difficulty FLOAT NULL` (`ck_flashcards_fsrs_difficulty`: `fsrs_difficulty IS NULL OR (fsrs_difficulty >= 1.0 AND fsrs_difficulty <= 10.0)`)
  - `fsrs_lapses INT NOT NULL DEFAULT 0` (retain `server_default`, `ck_flashcards_fsrs_lapses`: `fsrs_lapses >= 0`)
  - `fsrs_last_review_at TIMESTAMPTZ NULL`
  - `fsrs_next_review_date TIMESTAMPTZ NULL` (stores shadow FSRS next due timestamp while SM-2 owns `next_review_date`)
- **Additive columns on `user_preferences` (`backend/models/tables.py:121-136`):**
  - `scheduler_algorithm VARCHAR(16) NOT NULL DEFAULT 'sm2'` (retain `server_default`, `ck_user_preferences_scheduler_algorithm`: `scheduler_algorithm IN ('sm2', 'fsrs')`)
  - `desired_retention FLOAT NOT NULL DEFAULT 0.90` (retain `server_default`, `ck_user_preferences_desired_retention`: `desired_retention >= 0.70 AND desired_retention <= 0.97`)
  - Retain `daily_review_goal` and `sm2_aggressiveness` intact for backward compatibility.
- **RLS & grants (`RUNTIME_TABLES` contract):**
  - `flashcard_reviews` is the first new runtime table in Phase F. Its migration executes `ALTER TABLE flashcard_reviews ENABLE ROW LEVEL SECURITY;`, `ALTER TABLE flashcard_reviews FORCE ROW LEVEL SECURITY;`, and creates the 1-hop `tenant_isolation_policy` via `documents` matching `backend/alembic/versions/c00000000000_enable_rls_and_policies.py:38-49`. Symmetric `downgrade()` drops the policy, disables RLS, drops `flashcard_reviews`, and drops all additive columns and constraints on `flashcards` and `user_preferences`.
  - Update **all 5** synced `RUNTIME_TABLES` lists checked by `scripts/tests/test_runtime_tables_sync.py:34-46`: `.github/workflows/pipeline.yml:150-152`, `scripts/check_runtime_database.py`, `scripts/runtime_database_transition.py`, `backend/eval/test_rls_integration.py:29-34`, and `scripts/run_local_rls_tests.py`.
- **`study_service.py:56` RLS finding (verified safe today):**
  - `backend/services/study_service.py:56` calls `session.commit()`, which is **not** a live `FORCE ROW LEVEL SECURITY` bug today because `backend/api/routes/study.py:33` injects `Depends(get_session)` (`backend/core/database.py:59-69`), creating a `TenantSession` (`:23-38`) whose `after_begin` listener (`:40-52`) re-executes `SELECT set_config('app.current_user_id', :uid, true)` on every transaction after begin, commit, and rollback (verified by `backend/eval/test_rls_mid_request_commit.py`).
  - No separate emergency PR is needed ahead of F4.1a; PR-F4.1a refactors `study_service.py` to accept `clerk_user_id` and call `commit_and_reassert_rls(session, clerk_user_id)` (`backend/core/database.py:91-106`) for defensive parity with `routes/user.py`, `routes/documents.py`, and `services/ai_chat.py`.

### F4.2 API contracts (single committed design)
- **`POST /api/study/flashcards/{flashcard_id}/review` (`backend/api/routes/study.py:28-52`, `backend/api/routes/documents.py:138-149`):**
  - Request: `ReviewFlashcardRequest` (`rating: Literal["again", "hard", "good", "easy"]`, `review_duration_ms: int | None = Field(default=None, ge=0, le=3_600_000)`).
  - Response: `FlashcardResponse` (existing fields plus additive `scheduler_used: Literal["sm2", "fsrs"]`, `fsrs_state: Literal["new", "learning", "review", "relearning"]`, `fsrs_stability: float | None`, `fsrs_difficulty: float | None`, `fsrs_lapses: int`).
  - Status codes: `200`, `401`, `404`, `422`.
- **`GET /api/study/flashcards/due` (`backend/api/routes/study.py:15-26`):**
  - Query param: `apply_daily_goal: bool = Query(default=False)` (default `false` preserves exact current behavior; `apply_daily_goal=true` caps returned due cards to `max(0, prefs.daily_review_goal - reviewed_today_utc)`, where `reviewed_today_utc` counts the user's `flashcard_reviews` since `00:00 UTC` when `FSRS_SHADOW_ENABLED=true`, else `0`).
  - Response: `list[FlashcardResponse]`. Status codes: `200`, `401`.
- **`GET /api/study/flashcards/{flashcard_id}/preview` (dedicated read-only interval preview):**
  - Performs zero DB writes; computes next-review intervals using the caller's active scheduler (`sm2` unless `settings.fsrs_enabled` and `prefs.scheduler_algorithm == "fsrs"`).
  - Response: `FlashcardSchedulePreviewResponse` (`flashcard_id: uuid.UUID`, `scheduler_used: Literal["sm2", "fsrs"]`, `intervals: dict[Literal["again", "hard", "good", "easy"], ScheduledIntervalPreview]`, where `ScheduledIntervalPreview` has `scheduled_days: int`, `next_review_date: datetime`, `state_after: Literal["new", "learning", "review", "relearning"]`).
  - Status codes: `200`, `401`, `404`.
- **`GET /api/study/flashcards/{flashcard_id}/reviews` (dedicated paginated review history):**
  - Query params: `limit: int = Query(default=50, ge=1, le=100)`, `before_reviewed_at: datetime | None = Query(default=None)` (ordered `reviewed_at DESC, id DESC`).
  - Response: `FlashcardReviewListResponse` (`flashcard_id: uuid.UUID`, `reviews: list[FlashcardReviewResponse]`, `next_before_reviewed_at: datetime | None`).
  - Status codes: `200`, `401`, `404`.
- **`GET /api/user/preferences` & `PUT /api/user/preferences` (`backend/api/routes/user.py:42-102`):**
  - Extend `UserPreferencesResponse` with `scheduler_algorithm: Literal["sm2", "fsrs"]`, `desired_retention: float`, and `fsrs_available: bool` (server-derived from `settings.fsrs_enabled`, retaining `sm2_aggressiveness`).
  - Extend `UpdatePreferencesRequest` with `scheduler_algorithm: Literal["sm2", "fsrs"] | None = None`, `desired_retention: float | None = Field(default=None, ge=0.70, le=0.97)`, and bounded `daily_review_goal: int | None = Field(default=None, ge=1, le=500)`.
  - Status codes: `200`, `401`, `409 Conflict` when requesting `scheduler_algorithm="fsrs"` while `not settings.fsrs_enabled`, `422 Unprocessable Entity` on invalid bounds/enum.

### Implementation plan (PR breakdown)
1. **PR-F4.1a (Tier 2, schema-migration + new-table grant path):** Alembic migration (`down_revision = "20261201_0001"`), `backend/models/tables.py`, all 5 `RUNTIME_TABLES` lists, `FSRS_SHADOW_ENABLED` and `FSRS_ENABLED` flags (default `false`, startup validation rejecting `ENABLED=true` with `SHADOW=false`), `backend/.env.example`, `commit_and_reassert_rls` refactor in `backend/services/study_service.py`, unit tests, and live RLS tests (`flashcard_reviews` CRUD and cross-tenant isolation) — zero behavior change.
2. **PR-F4.1b (Tier 2):** Pure-Python `backend/services/fsrs.py` (FSRS-6 with pinned default weights and golden vectors from a tagged `open-spaced-repetition/py-fsrs` release), shadow review logging plus active per-user FSRS switch, `GET /api/study/flashcards/{flashcard_id}/preview`, `GET /api/study/flashcards/{flashcard_id}/reviews`, `apply_daily_goal` on `GET /api/study/flashcards/due`, `GET`/`PUT /api/user/preferences` (`409` / `422` guards plus `fsrs_available`), and `backend/test_fsrs.py` — both flags remain `false` on deploy.
3. **PR-F4.1c (Optional, Tier 1 — decided after PR-F4.1b):** Expand `get_user_stats` streak activity (`backend/api/routes/user.py:104-153`) to include `flashcard_reviews` dates alongside `QuizAttempt`.
4. **PR-F4.2 (Tier 1 if frontend-only):** Frontend FSRS settings (`frontend/components/settings-form.tsx` gated on `fsrs_available`, desired retention slider, active daily-goal copy), `frontend/components/study/DailyReviewHub.tsx` (interval previews, `review_duration_ms`, optional daily-goal progress), `frontend/lib/types.ts`, `frontend/lib/api/flashcards.ts`, `frontend/app/actions/study.ts`, plus responsive/keyboard QA.
5. **PR-F4.3 (Tier 0 docs):** Update `docs/architecture.md`, `docs/tasks.md`, and `docs/roadmap.md`.

### Tests, deploy order, risk tier, and unverified items
- **Backend & offline checks (WSL `.venv/bin/python`):** full `unittest` suite (including `backend/test_fsrs.py` with golden FSRS-6 vectors from `open-spaced-repetition/py-fsrs`, startup flag-combination rejection test, shadow vs active switching, `409` / `422` preference guards, interval preview read-only guarantee, review history pagination, and `apply_daily_goal` queue cap), `scripts/tests/test_runtime_tables_sync.py` across all 5 `RUNTIME_TABLES` lists, offline `backend/eval/` pytest, and `backend/eval/run_c6.py --integrity-only`.
- **Migration & live RLS (human-run host Docker in PR-F4.1a / PR-F4.1b):** `scripts/run_local_rls_tests.py` (with `commit.txt` SHA provenance) covering `flashcard_reviews` CRUD and cross-tenant isolation under `app_role`, plus Alembic `upgrade head -> downgrade 20261201_0001 -> upgrade head` with SQL verification of `flashcard_reviews`, additive columns on `flashcards` and `user_preferences`, CHECK constraints, and `relrowsecurity` / `relforcerowsecurity`.
- **Frontend (PR-F4.2):** `tsc --noEmit`, `npm run lint`, `npm run build` (CI placeholder Clerk env vars), plus keyboard-only and responsive QA (`1440 / 1024 / 768 / 390 px`).
- **Live Gemini evals:** Not applicable (F4 makes zero LLM/prompt changes).
- **Deploy order (schema-migration + new-table grant path):**
  1. Run `alembic upgrade head` under `MIGRATION_DATABASE_URL`.
  2. Grant `SELECT, INSERT, UPDATE, DELETE` on `public.flashcard_reviews` to `app_user` via `scripts/runtime_database_transition.py` and verify via `scripts/check_runtime_database.py` (mandatory before app traffic because Alembic does not issue `GRANT`).
  3. Deploy `backend` + `worker` (same immutable digest) with `FSRS_SHADOW_ENABLED=false` and `FSRS_ENABLED=false`.
  4. After PR-F4.1b deploys, enable `FSRS_SHADOW_ENABLED=true` first to validate shadow logs, deploy PR-F4.2 frontend after PR-F4.1b backend, and enable `FSRS_ENABLED=true` after QA.
- **Risk tier:** **Tier 2** for PR-F4.1a and PR-F4.1b (schema-migration + new-table grant path; touches `backend/alembic/**`, `backend/models/tables.py`, `backend/core/config.py`, `RUNTIME_TABLES`, and RLS); **Tier 1** for optional PR-F4.1c and frontend-only PR-F4.2; **Tier 0** for docs-only PR-F4.3.
- **Unverified on `origin/main` @ `3eac887` (to verify during PR-F4.1b implementation):**
  - Exact tagged release tag and commit SHA of `open-spaced-repetition/py-fsrs` from which the 21 default weights and golden reference vectors will be pinned in `backend/services/fsrs.py` and `backend/test_fsrs.py`.

---

## F5: Exam planner

Verified against `origin/main` @ `d8d09f7`.

**Sequencing & Release Path:** F5's Alembic migration chains after **F4's revision** (`down_revision = "20261210_0001"` in `backend/alembic/versions/20261210_0001_add_fsrs_schema_and_flashcard_reviews.py:14`, current Alembic head on `origin/main`). F5 is independent of F1–F3 and consumes F4's additive `flashcards` scheduling columns when present while falling back cleanly to SM-2 fields when `FSRS_ENABLED=false` or `fsrs_stability IS NULL`. Ships via the **schema-migration + new-table grant release path** (`.github/workflows/application-release.yml:94-106`), expanding all 5 synced `RUNTIME_TABLES` lists (`scripts/tests/test_runtime_tables_sync.py:31-46`) from **15** to **18** tables.

### Scope & non-goals (confirmed)
- **Scope:** Persistent `study_sets`, `study_set_documents`, and `exam_goals` tables with dual-ownership RLS; pure-Python deterministic exam-readiness and daily study-plan engine (`backend/services/exam_planner.py`, **0 LLM calls**); dedicated `/api/planner/*` FastAPI router (`backend/api/routes/planner.py` mounted under `/api` in `backend/main.py:48-54`); `EXAM_PLANNER_ENABLED=false` feature flag in `backend/core/config.py` and `backend/.env.example`; and capability-gated Study Sets + Exam Planner UI on `/dashboard/study-sets` (`frontend/app/(app)/dashboard/study-sets/page.tsx:1-11`) plus an optional active-exam readiness summary widget on `/dashboard` (`frontend/app/(app)/dashboard/page.tsx:1-14`).
- **Non-goals (v1):** No LLM-generated study schedules or additional Gemini API calls; no automatic mutation of FSRS-6 or SM-2 `flashcards.next_review_date` intervals (F5 surfaces exam-scoped due-card and weak-quiz practice queues non-destructively); no `.ics` calendar export or email/push notifications; no shared/collaborative multi-user study sets; and no removal of the existing per-document `DocumentLearningCard` grid on `/dashboard/study-sets`.

### F5.1 Data model, constraints, dual-ownership RLS, grants, and feature flag
- **UUID-only contract:** All 3 new tables use UUID primary keys (zero PostgreSQL sequences, preserving the zero-sequence check in `scripts/check_runtime_database.py`) and `DateTime(timezone=True)` timestamps normalized to UTC.
- **New table `study_sets` (`backend/models/tables.py`, planned Alembic migration):**
  - `id UUID PRIMARY KEY`
  - `clerk_user_id VARCHAR NOT NULL` (`index=True`)
  - `title VARCHAR(160) NOT NULL` (`ck_study_sets_title_nonempty`: `length(btrim(title)) >= 1`)
  - `description TEXT NULL`
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - `updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - **RLS (`ENABLE` + `FORCE ROW LEVEL SECURITY`):** Direct `clerk_user_id` isolation (`USING` and `WITH CHECK` matching `clerk_user_id = current_setting('app.current_user_id', true)`).
- **New table `study_set_documents` (`backend/models/tables.py`, planned Alembic migration):**
  - `id UUID PRIMARY KEY`
  - `study_set_id UUID NOT NULL REFERENCES study_sets(id) ON DELETE CASCADE` (indexed)
  - `document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE` (indexed)
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - Unique constraint: `uq_study_set_documents_set_doc` on `(study_set_id, document_id)`.
  - **Dual-ownership 1-hop RLS (`ENABLE` + `FORCE ROW LEVEL SECURITY`):** Both `USING` and `WITH CHECK` require ownership of **both** the parent `study_sets` row and the referenced `documents` row, making cross-tenant document attachment impossible even at the SQL layer:
    ```sql
    CREATE POLICY tenant_isolation_policy ON study_set_documents
    FOR ALL
    USING (
        EXISTS (
            SELECT 1 FROM study_sets
            WHERE study_sets.id = study_set_documents.study_set_id
            AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
        )
        AND EXISTS (
            SELECT 1 FROM documents
            WHERE documents.id = study_set_documents.document_id
            AND documents.clerk_user_id = current_setting('app.current_user_id', true)
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1 FROM study_sets
            WHERE study_sets.id = study_set_documents.study_set_id
            AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
        )
        AND EXISTS (
            SELECT 1 FROM documents
            WHERE documents.id = study_set_documents.document_id
            AND documents.clerk_user_id = current_setting('app.current_user_id', true)
        )
    );
    ```
- **New table `exam_goals` (`backend/models/tables.py`, planned Alembic migration):**
  - `id UUID PRIMARY KEY`
  - `clerk_user_id VARCHAR NOT NULL` (`index=True`)
  - `study_set_id UUID NOT NULL REFERENCES study_sets(id) ON DELETE CASCADE` (indexed)
  - `title VARCHAR(160) NOT NULL` (`ck_exam_goals_title_nonempty`: `length(btrim(title)) >= 1`)
  - `exam_date TIMESTAMPTZ NOT NULL`
  - `target_readiness FLOAT NOT NULL DEFAULT 0.85` (retain `server_default`; `ck_exam_goals_target_readiness`: `target_readiness >= 0.50 AND target_readiness <= 0.99`)
  - `daily_study_minutes INT NULL` (`ck_exam_goals_daily_study_minutes`: `daily_study_minutes IS NULL OR (daily_study_minutes >= 5 AND daily_study_minutes <= 480)`)
  - `status VARCHAR(16) NOT NULL DEFAULT 'active'` (retain `server_default`; `ck_exam_goals_status`: `status IN ('active', 'completed', 'archived')`)
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - `updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()` (retain `server_default`)
  - Composite index: `ix_exam_goals_user_status_date` on `(clerk_user_id, status, exam_date)`.
  - **RLS (`ENABLE` + `FORCE ROW LEVEL SECURITY`):** Direct `clerk_user_id` ownership on `USING`, plus `WITH CHECK` verifying both `clerk_user_id` and same-tenant ownership of the referenced `study_set_id`:
    ```sql
    CREATE POLICY tenant_isolation_policy ON exam_goals
    FOR ALL
    USING (clerk_user_id = current_setting('app.current_user_id', true))
    WITH CHECK (
        clerk_user_id = current_setting('app.current_user_id', true)
        AND EXISTS (
            SELECT 1 FROM study_sets
            WHERE study_sets.id = exam_goals.study_set_id
            AND study_sets.clerk_user_id = current_setting('app.current_user_id', true)
        )
    );
    ```
- **Symmetric `downgrade()`:** Drops policies, disables RLS, and drops tables in reverse FK order (`exam_goals`, `study_set_documents`, `study_sets`).
- **`RUNTIME_TABLES` & grants (`15 -> 18` tables):**
  - Append `study_sets`, `study_set_documents`, and `exam_goals` across **all 5** synced `RUNTIME_TABLES` lists verified by `scripts/tests/test_runtime_tables_sync.py:31-46`: `.github/workflows/pipeline.yml:150-152`, `scripts/check_runtime_database.py:12`, `scripts/runtime_database_transition.py:17`, `scripts/run_local_rls_tests.py:22`, and `backend/eval/test_rls_integration.py:31-36`.
- **Feature flag (`backend/core/config.py`, `backend/.env.example`):**
  - Add `exam_planner_enabled: bool = False` (`EXAM_PLANNER_ENABLED=false`) beside `tutor_mode_enabled` and `fsrs_enabled` (`backend/core/config.py:69-74`). Keep `backend/schemas/ai_chat.py` and `user_preferences` untouched.

### F5.2 Deterministic readiness & daily study plan engine (`backend/services/exam_planner.py`)
- **Pure Python (`0` LLM calls), UTC-normalized:** Normalize `now` and `exam_goal.exam_date` via `ensure_utc` (`backend/services/fsrs.py:164-168`):
  - `days_remaining = max(0, (exam_date_utc.date() - now_utc.date()).days)`
  - `is_overdue = exam_date_utc < now_utc`
- **Flashcard workload & projected exam-date retention (`Flashcard`, `backend/models/tables.py:270-333`):**
  - Partition all `Flashcard` rows belonging to `study_set_documents` into:
    - `total_cards`
    - `due_now_cards`: `ensure_utc(card.next_review_date) <= now_utc`
    - `due_before_exam_cards`: `now_utc < ensure_utc(card.next_review_date) <= exam_date_utc`
    - `new_cards`: `card.repetition == 0` and `card.fsrs_last_review_at is None`
  - Projected recall probability `p_exam(card) in [0.0, 1.0]` evaluated at `target_dt = max(now_utc, exam_date_utc)`:
    - **FSRS path (`card.fsrs_stability is not None` and `card.fsrs_last_review_at is not None`):** compute `calculate_retrievability(card.fsrs_stability, card.fsrs_last_review_at, target_dt)` (`backend/services/fsrs.py:222-231`).
    - **SM-2 deterministic fallback (`card.fsrs_stability is None` or `FSRS_ENABLED=false`):** return `0.0` when `card.repetition == 0`; otherwise use `interval_days = max(1, card.interval)` and `horizon_days = max(1, days_remaining)` to compute `p_exam = min(0.98, max(0.20, 0.55 + 0.40 * min(1.0, interval_days / horizon_days) + 0.05 * min(card.repetition, 3) / 3.0))`.
  - `predicted_card_retention = sum(p_exam) / total_cards` when `total_cards > 0`, else `None`.
- **Quiz accuracy & weak topics (`QuizAttempt` / `QuizQuestion`, `backend/models/tables.py:542-584`):**
  - Query recent `QuizAttempt` rows across the study set's `document_id`s (ordered `QuizAttempt.created_at.desc()`, bounded recent window matching `backend/api/routes/study.py:235-240`).
  - `quiz_accuracy = mean(attempt.score / attempt.total_questions)` across attempts where `attempt.total_questions > 0` (`None` if zero valid attempts exist).
  - Parse `QuizAttempt.incorrect_question_ids` JSON arrays safely (skipping malformed entries as in `backend/api/routes/study.py:242-258`) to collect deduplicated `weak_question_ids` scoped strictly to the study set's documents and rank them by failure count + recency.
- **Composite `readiness_score` (`0..100`) & `urgency` tier:**
  - Explicit empty/partial-signal weighting (`readiness_ratio`):
    - Both `predicted_card_retention is not None` and `quiz_accuracy is not None`: `0.65 * predicted_card_retention + 0.35 * quiz_accuracy`
    - Flashcards only (`quiz_accuracy is None`): `predicted_card_retention`
    - Quizzes only (`predicted_card_retention is None`): `quiz_accuracy`
    - Neither signal (`total_cards == 0` and `quiz_accuracy is None`): `0.0`
  - `readiness_score = round(min(1.0, max(0.0, readiness_ratio)) * 100.0, 1)`
  - Deterministic `urgency` (`Literal["on_track", "needs_focus", "urgent", "exam_passed"]`):
    1. `"exam_passed"` if `is_overdue`
    2. `"urgent"` if `days_remaining <= 3` and (`readiness_score < exam_goal.target_readiness * 100.0` or `due_now_cards > 0`)
    3. `"on_track"` if `readiness_score >= exam_goal.target_readiness * 100.0` and `due_now_cards == 0`
    4. `"needs_focus"` otherwise.
- **Daily study plan & document ranking (`DocumentStudyPriority`):**
  - `effective_days = max(1, days_remaining)`
  - Deduplicate `pending_card_ids` (union of `due_now_cards`, `due_before_exam_cards`, and `new_cards`) so each card counts at most once: `pending_cards = len(pending_card_ids)`.
  - `recommended_cards_today = 0 if total_cards == 0 else min(total_cards, due_now_cards + math.ceil(max(0, pending_cards - due_now_cards) / effective_days))`
  - `recommended_weak_questions_today = 0 if not weak_question_ids else min(len(weak_question_ids), 20, max(math.ceil(len(weak_question_ids) / effective_days), min(len(weak_question_ids), 5)))`
  - Per-document `DocumentStudyPriority` (`document_id`, `filename`, `due_now_cards`, `pending_cards`, `weak_question_count`, `predicted_retention`, `priority_score`) sorted descending by `priority_score` (combining due backlog, weak question density, and retention gap `max(0.0, 1.0 - retention)` with `document_id` string tie-breaker).

### F5.3 Committed API contracts (`backend/api/routes/planner.py` under `/api/planner`)
Mount `planner_router` under `/api` in `backend/main.py` alongside existing routers (`:48-54`). Every write route commits via `commit_and_reassert_rls(session, current_user.clerk_user_id)` (`backend/core/database.py:91-106`), never bare `session.commit()`.
- **`GET /api/planner/capabilities`:**
  - Returns `PlannerCapabilitiesResponse(exam_planner_enabled: bool)` (`200`, `401`; never `409`).
- **Flag & ownership enforcement across all routes below:**
  - `409 Conflict` when `not settings.exam_planner_enabled` (evaluated before DB writes), `401` when unauthenticated, `404` when `study_set_id`, `document_id`, or `exam_id` is absent or not owned by `current_user.clerk_user_id`, and `422` on invalid bounds/enums/empty titles.
- **Study Sets CRUD & document membership:**
  - `GET /api/planner/study-sets` -> `list[StudySetResponse]` (`id`, `title`, `description`, `document_ids`, `document_count`, `created_at`, `updated_at`; `200`, `401`, `409`)
  - `POST /api/planner/study-sets` (`201`) -> `StudySetResponse` (request: `title: 1..160` non-empty trimmed, optional `description`, optional `document_ids: list[uuid.UUID]` verifying ownership of every attached document with `404` on unowned/missing; `201`, `401`, `404`, `409`, `422`)
  - `GET /api/planner/study-sets/{study_set_id}` -> `StudySetDetailResponse` (`200`, `401`, `404`, `409`)
  - `PUT /api/planner/study-sets/{study_set_id}` -> `StudySetResponse` (`200`, `401`, `404`, `409`, `422`)
  - `DELETE /api/planner/study-sets/{study_set_id}` -> `204 No Content` (`204`, `401`, `404`, `409`)
  - `POST /api/planner/study-sets/{study_set_id}/documents` (`201`, `{ document_id: uuid.UUID }`) -> `StudySetResponse` (verifies ownership of both `study_set` and `document`; `404` if either missing/unowned; `409 Conflict` if already attached)
  - `DELETE /api/planner/study-sets/{study_set_id}/documents/{document_id}` -> `204 No Content` (`204`, `401`, `404`, `409`)
- **Exam Goals CRUD:**
  - `GET /api/planner/exams` (optional `status_filter: Literal["active", "completed", "archived", "all"] = "all"`) -> `list[ExamGoalResponse]` (`200`, `401`, `409`, `422`)
  - `POST /api/planner/exams` (`201`) -> `ExamGoalResponse` (request: `study_set_id`, `title: 1..160`, `exam_date`, `target_readiness: 0.50..0.99 = 0.85`, `daily_study_minutes: 5..480 | None = None`, `status: Literal["active", "completed", "archived"] = "active"`; verifies `study_set_id` ownership -> `404` if unowned/missing; `201`, `401`, `404`, `409`, `422`)
  - `GET /api/planner/exams/{exam_id}` -> `ExamGoalResponse` (`200`, `401`, `404`, `409`)
  - `PUT /api/planner/exams/{exam_id}` -> `ExamGoalResponse` (if updating `study_set_id`, verifies ownership; `200`, `401`, `404`, `409`, `422`)
  - `DELETE /api/planner/exams/{exam_id}` -> `204 No Content` (`204`, `401`, `404`, `409`)
- **Study Plan & Exam-Scoped Practice:**
  - `GET /api/planner/exams/{exam_id}/plan` -> `ExamStudyPlanResponse` (returns `exam`, `readiness_score`, `urgency`, `days_remaining`, `is_overdue`, `total_cards`, `due_now_cards`, `due_before_exam_cards`, `new_cards`, `predicted_card_retention`, `quiz_accuracy`, `weak_question_count`, `recommended_cards_today`, `recommended_weak_questions_today`, and `documents: list[DocumentStudyPriority]`; strictly read-only; `200`, `401`, `404`, `409`)
  - `GET /api/planner/exams/{exam_id}/due-flashcards` (`limit: int = Query(default=50, ge=1, le=200)`) -> `list[FlashcardResponse]` (reusing `to_flashcard_response` for F4 FSRS metadata compatibility, scoped to the exam's `study_set_documents` where `next_review_date <= now_utc`, ordered `next_review_date ASC, order_index ASC`; `200`, `401`, `404`, `409`, `422`)
  - `GET /api/planner/exams/{exam_id}/weak-quiz` (`limit: int = Query(default=10, ge=1, le=20)`) -> `list[QuizQuestionResponse]` (scoped to the exam's `study_set_documents`, prioritizing deduplicated `incorrect_question_ids` first and backfilling cleanly from set document quizzes up to `limit`; `200`, `401`, `404`, `409`, `422`)
  - `GET /api/planner/overview` -> `PlannerOverviewResponse` (active exam plans ordered by `urgency` priority and ascending `exam_date`; `200`, `401`, `409`)

### F5.4 Frontend (`frontend/app/(app)/dashboard/study-sets/page.tsx` & optional `/dashboard` widget)
- **Types & API clients (`frontend/lib/types.ts`, `frontend/lib/api/planner.ts`, `frontend/lib/server-api.ts`):**
  - Add strict runtime-validated response parsers for `PlannerCapabilities`, `StudySet`, `ExamGoal`, `ExamStudyPlan`, and `PlannerOverview` with bearer auth and `AbortSignal` support, gating UI fetches cleanly on `GET /api/planner/capabilities` (`exam_planner_enabled`).
- **`/dashboard/study-sets` (`frontend/app/(app)/dashboard/study-sets/page.tsx:1-11`):**
  - When `exam_planner_enabled` is `true`, render the **Study Sets & Exam Planner** workspace (create/edit/delete study sets, attach/detach owned documents, create/edit/archive exam goals with exam date and target readiness, inspect per-exam readiness bar, `urgency` badge, daily `recommended_cards_today` / `recommended_weak_questions_today` targets, per-document priority list, and direct actions to launch exam-scoped flashcard review or weak-topic quiz practice) while keeping the existing per-document `DocumentLearningCard` grid intact underneath/beside it.
  - When `exam_planner_enabled` is `false`, preserve exact current `/dashboard/study-sets` rendering with zero broken planner calls.
- **Optional `/dashboard` (`frontend/app/(app)/dashboard/page.tsx:1-14`):**
  - Compact active-exam readiness summary widget displayed when `exam_planner_enabled` is `true` and at least one `active` exam exists, linking into `/dashboard/study-sets`.
- **Visual & accessibility standards (`docs/GUARDRAILS.md:42-52` §6):** Use purposeful status/category color accents (`on_track` green, `needs_focus` amber/orange, `urgent` red, flashcards purple/indigo), strong light/dark contrast, `shadcn/ui` + Tailwind utilities, full keyboard navigation + focus management, and zero `dangerouslySetInnerHTML`.

### Implementation plan (PR breakdown)
1. **PR-F5.1a (Tier 2, schema-migration + new-table grant path):** Alembic migration (`down_revision = "20261210_0001"`), `backend/models/tables.py`, all 5 `RUNTIME_TABLES` lists (`15 -> 18`), `EXAM_PLANNER_ENABLED=false` flag (`backend/core/config.py`, `backend/.env.example`), schema/constraint unit tests, and host-Docker live RLS CRUD + dual-ownership tests covering `study_sets`, `study_set_documents`, and `exam_goals` under `app_role` — zero runtime behavior change.
2. **PR-F5.1b (Tier 2):** Pure-Python `backend/services/exam_planner.py`, `/api/planner/*` router (`backend/api/routes/planner.py`, mounted in `backend/main.py`) with `commit_and_reassert_rls` and `409`/`404`/`422` guards, and comprehensive unit/API tests (`backend/test_exam_planner.py`) — `EXAM_PLANNER_ENABLED` stays `false`.
3. **PR-F5.2 (Tier 1 if frontend-only):** Capability-gated frontend Study Sets & Exam Planner UI (`frontend/lib/types.ts`, `frontend/lib/api/planner.ts`, `frontend/lib/server-api.ts`, `/dashboard/study-sets`, optional `/dashboard` widget) + `tsc`/`lint`/`build` + responsive/keyboard QA before flipping `EXAM_PLANNER_ENABLED=true`.
4. **PR-F5.3 (Tier 0 docs):** Sync `docs/architecture.md`, `docs/tasks.md`, `docs/roadmap.md`, and `docs/cicd.md` (`18` runtime tables grant block).

### Tests, deploy order, risk tier, and unverified items
- **Backend & offline checks (WSL `.venv/bin/python`):** full `unittest` suite (including `backend/test_exam_planner.py` covering readiness/urgency formulas for FSRS vs SM-2 fallback, empty/cards-only/quiz-only edge cases, `overdue` vs `urgent` vs `on_track` vs `needs_focus`, daily card/weak-quiz allocation, Study Sets + Exam Goals CRUD, `409` flag-off / duplicate-attachment guards, `404` cross-tenant ownership checks on set attach & exam target, `422` constraint validation, scoped `due-flashcards` and `weak-quiz` routes, and read-only `plan`/`overview` guarantees), `scripts/tests/test_runtime_tables_sync.py` (`18` tables across all 5 lists), offline `backend/eval/` pytest (`-k "not rls"`), and `backend/eval/run_c6.py --integrity-only`.
- **Migration & live RLS (human-run host Docker in PR-F5.1a / PR-F5.1b):** `scripts/run_local_rls_tests.py` (with `commit.txt` SHA provenance) proving direct `clerk_user_id` RLS on `study_sets` / `exam_goals`, dual-ownership 1-hop `USING`/`WITH CHECK` enforcement on `study_set_documents` and `exam_goals.study_set_id` under `app_role`, plus Alembic `upgrade head -> downgrade 20261210_0001 -> upgrade head` and zero-sequence verification.
- **Frontend (PR-F5.2):** `npx --no-install tsc --noEmit`, `npm run lint`, `npm run build` (CI placeholder Clerk env vars), plus keyboard-only and responsive QA (`1440 / 1024 / 768 / 390 px`).
- **Live Gemini evals:** Not applicable (F5 makes zero LLM/prompt changes).
- **Deploy order (schema-migration + new-table grant path):**
  1. Run `alembic upgrade head` under `MIGRATION_DATABASE_URL`.
  2. Grant `SELECT, INSERT, UPDATE, DELETE` on `public.study_sets`, `public.study_set_documents`, and `public.exam_goals` to `app_user` via `scripts/runtime_database_transition.py` and verify via `scripts/check_runtime_database.py` (mandatory before app traffic because Alembic does not issue `GRANT`).
  3. Deploy `backend` + `worker` (same immutable digest) with `EXAM_PLANNER_ENABLED=false`.
  4. Deploy PR-F5.2 frontend, verify capability gating, and enable `EXAM_PLANNER_ENABLED=true` after QA.
- **Risk tier:** **Tier 2** for PR-F5.1a and PR-F5.1b (schema-migration + new-table grant path touching `backend/alembic/**`, `backend/models/tables.py`, `backend/core/config.py`, `RUNTIME_TABLES`, dual-ownership RLS, and new planner APIs); **Tier 1** for frontend-only PR-F5.2; **Tier 0** for docs-only PR-F5.3.
- **Unverified on `origin/main` @ `d8d09f7` (to verify during implementation):**
  - Live host-Docker execution of the new `study_set_documents` dual-ownership `EXISTS (...) AND EXISTS (...)` policy and `exam_goals` foreign-set `WITH CHECK` policy under `app_role`.
  - Real-study-load tuning of the SM-2 fallback bounds (`0.55..0.98`) and daily `recommended_cards_today` pacing under mixed backlog sizes (`PR-F5.1b` / pre-enable QA).
