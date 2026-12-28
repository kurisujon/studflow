## Agent Team & Workflow

StudFlow uses the Nexora agent team (**Vikir**, planner/engineer lead; **Kayden**, programmer; **Selene**, QA/tester). See `docs/agents.md` as the single source of truth for team roles, engineering standards, UI/UX directives, system fidelity, tiered plan and deploy gates, serial handoff loop, dispatch/review schemas, QA test matrix, and model/quota rules.

# Agent Instructions

Before making architectural or product changes, review these documents in order:

1. `docs/GUARDRAILS.md`
2. `docs/architecture.md`
3. `docs/tasks.md`
4. `docs/agents.md`
5. `docs/roadmap.md`

Constraints:
- Keep the monorepo structure with `frontend/`, `backend/`, and `docs/`.
- Do not introduce microservices.
- Do not move `docs/` inside frontend or backend.
- Do not change business logic unless explicitly requested.

## Current System State
- **Active Phase**: Phase F — Learning Depth & Study Effectiveness (`F1`–`F5` + `PR-3A` offline/live eval tooling implemented and merged on `main` @ `d905e2e`, pre-deploy behind default-off feature flags: `TUTOR_MODE_ENABLED=false`, `FSRS_SHADOW_ENABLED=false`, `FSRS_ENABLED=false`, `EXAM_PLANNER_ENABLED=false`)
- **Status**: Phase E (`WEB_GROUNDING_ENABLED=true` default in `backend/core/config.py`, kept `false` on free-tier keys) and Phase F (`F1`–`F5`, `18` `RUNTIME_TABLES`, Alembic head `20261223_0001_add_exam_planner_tables_and_rls.py`) are merged on `main`. Production has not yet executed the Phase F schema migrations (`20261120_0001` through `20261223_0001`), the 18-table `app_user` CRUD grants, or the Phase F application deploy; all Phase F flags remain off.
- **Recent Landings**: `F1` (prompt-injection hardening, `system_instruction` split, `sanitize_model_text`, `gemini-3.5-flash-lite` pin), `F2` (citation `supporting_quote` extraction, `GET /api/ai/citations/{citation_id}/passage`, `SourcePassageDrawer.tsx`), `F3` (Socratic Tutor Mode backend + UI), `F4` (FSRS-6 scheduling, `flashcard_reviews`, streaks, settings/review UI), `F5` (Exam Planner schema/RLS, deterministic engine + 17 `/api/planner/*` routes, capability-gated UI, docs sync), and `PR-3A` (`backend/eval/run_quote_verbatim.py` & `backend/eval/run_tutor_spotcheck.py`).
- **Next Steps**: Complete remaining pre-enable human interactive browser QA (`F2-B`, `F3.2`, `F4.2`, `F5.2`) and optional human-authorized live Gemini eval spot-checks (`backend/eval/run_quote_verbatim.py`, `backend/eval/run_tutor_spotcheck.py`), then execute the production schema-migration + 18-table `app_user` grant release with flags off, followed by staged flag activation (`FSRS_SHADOW_ENABLED` -> `TUTOR_MODE_ENABLED` -> `FSRS_ENABLED` -> `EXAM_PLANNER_ENABLED`).
- **Build Status**: Verified clean on `main` (`d905e2e`): `263` backend unit tests, `78` offline `backend/eval/` tests, `backend/eval/run_c6.py --integrity-only`, `scripts/tests/test_runtime_tables_sync.py` (`18` `RUNTIME_TABLES`), and frontend `tsc --noEmit`, `npm run lint`, `npm run build` passing.

