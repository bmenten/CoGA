---
name: coga-pr-verification
description: Execute CoGA's pre-commit and pre-PR verification gates in the required order, keep the test catalogue, coverage floors, dependency locks, and generated schemas in sync, and prepare a QA-ready Conventional Commit and PR description. Use before committing, pushing, or opening a pull request in CoGA.
---

# CoGA Pre-Commit & Pre-PR Verification

Use this skill before every `git commit`, push, or pull request in CoGA to pass all 12 required CI checks on `main` and produce a QA-auditable PR.

## Step 1 — Mandatory Code-Quality Review

Before executing `git commit`, pushing, or opening a PR, run the `thermo-nuclear-code-quality-review` skill (`.agents/skills/thermo-nuclear-code-quality-review/SKILL.md`) over the staged/branch diff:
- Simplify structures ("code judo") and delete incidental complexity.
- Never push a file from under 1,000 lines to over 1,000 lines without decomposing first.
- Reject ad-hoc conditionals, thin wrappers, unnecessary `any`/casts, canonical-helper duplication, and leftover debug statements.

## Step 2 — Check Synced Artifacts & Guardrails

Verify every artifact that CI checks for drift:

1. **Test catalogue (`docs/testing.md`):**
   - Every backend test lives under `backend/tests/` (the only `testpaths` entry in `pyproject.toml`).
   - Add a row to `docs/testing.md` for every new test file (backend `test_*.py`, frontend `*.test.ts(x)`, Playwright `frontend/e2e/*.spec.ts`), and remove rows for deleted test files.
2. **Generated schemas & types:**
   - Changed a Pydantic API model? Run `python scripts/generate-api-types.py` and commit `frontend/src/lib/apiSchema.generated.ts`.
   - Changed `backend/app/services/coga_package.py`? Run `python scripts/generate-coga-package-schema.py` and commit `docs/schemas/coga-package-1.schema.json`.
   - Changed the CNV criterion catalogue (`backend/app/services/cnv_acmg_points.py`)? Run `python scripts/generate-cnv-criteria.py` and commit `frontend/src/lib/cnvAcmg/criteria.generated.ts`; update the second copy of the published values in `backend/tests/test_cnv_acmg_points.py` with it.
3. **Clinical-critical mypy & coverage floors:**
   - Any file listed under `[tool.mypy]` in `pyproject.toml` MUST have a floor in `scripts/check-coverage-floor.py` (`MODULE_FLOORS` or `COMBINED_FLOORS`).
   - A new module under `backend/app/` MUST be listed under `[tool.mypy]`: `scripts/check-mypy-ratchet.py` fails on a module that is neither there nor in its shrink-only `UNTYPED_EXCLUSIONS`.
   - If the whole-backend `GLOBAL_FLOOR` changes, keep `--cov-fail-under` in `.github/workflows/ci.yml` identical (`backend/tests/test_ci_workflows.py` enforces equality).
4. **Bilingual handleiding & agent skills:**
   - Edited `docs/handleiding/` or `VERSION`? Edit both NL and EN with matching structure and rebuild with `python docs/handleiding/build_site.py` (`ci/requirements-handleiding.txt`).
   - Changed a workflow, `/api` route, `coga-package.json` schema, Postgres/ClickHouse rule, script, or convention described by a skill? Update the affected skill(s) in `.agents/skills/` (keeping `.claude/skills/` symlinks mirrored) and `skills/` in the same PR.
5. **Backend dependency locks:**
   - Edited `backend/requirements*.in`? Recompile with `./scripts/compile-requirements.sh` (Docker, Python 3.12, linux/amd64) and commit both `backend/requirements.txt` and `backend/requirements-dev.txt`. Never hand-edit locks.
6. **Secret-scan (gitleaks) & synthetic data hygiene:**
   - Gitleaks scans every commit of every pushed branch. Never put key- or token-shaped literals in tests — build them at runtime (e.g. `base64.b64encode(bytes(range(32))).decode()`).
   - Confirm nothing from gitignored `data/` folders entered the diff; use synthetic IDs (`PROBAND`, `MOTHER`, `FATHER1`, `EMB1`) and roles (never people's names).
7. **GitHub Actions (if `.github/workflows/` changed):**
   - Keep GitHub Actions at their latest versions; never revert to older versions.

## Step 3 — Run Verification Suites Sequentially

**Run backend and frontend suites one after the other — never concurrently** (timing-sensitive tests fail under combined CPU load).

### 1. Backend lint, types, generated schemas & unit suite
From the repository root (with `backend/requirements-dev.txt` installed):
```bash
ruff check .
mypy
python scripts/check-mypy-ratchet.py
python scripts/generate-api-types.py --check
python scripts/generate-coga-package-schema.py --check
python scripts/generate-cnv-criteria.py --check
python -m pytest -q
```
*(Note: without `RUN_INTEGRATION=1`, `conftest.py` points Postgres/ClickHouse to a closed loopback port and skips integration/e2e tests.)*

### 2. Frontend type-check, lint & Vitest
Run **both** `tsc` and `vitest`: `tsc` misses broken component tests, and `vitest` misses type errors in tests. `npm run lint` fails on any warning (`--max-warnings 0`).
```bash
(cd frontend && npm run tsc && npm run lint && npx vitest run)
```
To verify Vitest coverage floors (`frontend/vite.config.mts`) as CI does:
```bash
(cd frontend && npm run test:coverage)
```

### 3. Repository gates
```bash
./scripts/check-test-catalogue.sh
python scripts/check-skills-sync.py
./scripts/check-handleiding-sync.sh
node scripts/audit-frontend-prod.mjs
```

### 4. Integration, E2E & Playwright suites (when datastores are running)
Run `integration` and `e2e` as **separate pytest invocations** (running them in one process causes event-loop errors), each against **fresh Postgres and ClickHouse instances** (`e2e/conftest.py` refuses a database containing integration-suite data):
```bash
# On fresh Postgres + ClickHouse:
RUN_INTEGRATION=1 python -m pytest backend/tests/integration -q

# On fresh Postgres + ClickHouse:
RUN_INTEGRATION=1 python -m pytest backend/tests/e2e -q

# Browser E2E (Playwright, against seeded stack + production frontend CSP):
python scripts/seed_playwright_e2e.py
(cd frontend && npx playwright test)
```

Always report explicitly which suites were run and which were skipped (e.g., if Postgres/ClickHouse containers were not running).

## Step 4 — Branch, Commit & QA-Ready PR Description

- **Branch name:** Branch from `main` as `<type>/<short-description>` (`fix/…`, `feat/…`, `chore/…`, `docs/…`, `refactor/…`, `ci/…`, `build/…`, `deploy/…`).
- **Commit message:** Follow Conventional Commits (`type(scope): imperative summary`). Explain **why** in the body and state what clinical behaviour was verified and how.
- **Pre-RC rule (`TF-18 §3a`):** Do not add a `CHANGELOG.md` entry or a `TF-18 §8` row before the first release candidate; update `TF-10 §8` only if adding a new clinical behaviour area.
- **PR description (for QA's per-release review, `TF-18 §6`):**
  1. Summary of what changed and why.
  2. Change classification per `TF-18 §4`: **Patch** / **Minor** / **Major** + rationale.
  3. Verification performed (exact commands/suites executed and passed).
  4. Documentation, handleiding, and technical-file updates included.
