---
name: coga-api-endpoint
description: Build or modify FastAPI endpoints and their typed React frontend consumers in CoGA while enforcing project-scoped RBAC (404 on invisible records), strict input validation, PHI-free logging, explicit Pydantic response models, generated OpenAPI TypeScript types, and encoded URL/route helpers. Use when adding or changing any /api route, Pydantic schema, or frontend API integration.
---

# CoGA API Endpoint & Frontend Contract

Use this skill whenever adding, changing, or wiring a backend `/api` route, Pydantic schema, or frontend API consumer in CoGA.

## Non-Negotiable Invariants

- **No legacy shims or fallbacks.** CoGA holds synthetic test data only: a field the current writer writes is required when read. Never add read shims, backwards-compatibility fallbacks, or migration branches for older payloads.
- **Project-scoped RBAC with 404 masking.** A record outside the caller's accessible projects MUST answer `404` identically to an unknown record by raising `RecordNotVisible` (`backend/app/services/access_control.py`), never `403`.
- **Zero PHI in logs or responses.** Never log exception text (`str(exc)`), SQL parameters, or patient/sample values. Use `describe_error` / `describe_traceback` from `backend/app/core/coga_logging.py`.
- **Every JSON route declares a response model.** Never return a bare `dict` or untyped JSON. `backend/tests/test_api_response_models.py` fails on any JSON route without an explicit Pydantic response model.
- **No synthetic-data violations.** Tests and examples use synthetic IDs (`PROBAND`, `MOTHER`, `FATHER1`, `EMB1`), never anything from `data/families/` or other gitignored folders.

## Step 1 — Backend Route & Access Control

1. Place the route in the owning domain router under `backend/app/routers/` (or create a focused router and register it in `backend/app/routers/__init__.py` under `/api`). Keep business and clinical logic in `backend/app/services/`, not in the router.
2. Enforce project-scoped RBAC before reading or mutating any family, sample, or project data:
   - Resolve family/sample context with `build_family_metadata_context` or `build_sample_metadata_context` (`backend/app/services/family_metadata_context.py`).
   - Use helpers from `backend/app/services/access_control.py`: `user_can_access_metadata_projects`, `require_change_access`, `require_sign_out_authority`, `require_audit_trail_access`, and raise `RecordNotVisible` whenever a record is outside the caller's projects.
   - Annotate routes that only mutate the caller's own state with `@changes_only_own_data` when applicable.
3. Validate every request identifier before it touches SQL or ClickHouse:
   - Parse every UUID from path, query, or body with `require_uuid` or `canonical_uuid` (`backend/app/core/sql.py`) so invalid values never reach asyncpg's UUID codec.
   - Validate family and sample identifiers with `backend/app/services/family_identifiers.py` (`identifier_problem`, `request_value_problem`).
4. Keep queries and server-generated headers safe:
   - Parameterize every Postgres and ClickHouse query; allowlist every `ORDER BY` expression and int-coerce `LIMIT`/`OFFSET` (zero string interpolation into SQL).
   - Build browser-facing URLs with `url_path` (`backend/app/core/url_path.py`) and download filenames with `content_disposition` (`backend/app/core/content_disposition.py`).
5. Keep the single uvicorn event loop responsive and lint-clean:
   - Offload CPU-heavy parsing or analysis with `asyncio.to_thread` (never block inside `async def`; Ruff enforces `ASYNC`).
   - Do not swallow broad exceptions silently (Ruff enforces `BLE001`, `B023`, `B904`, `RUF100`). Log failures with `describe_error` / `describe_traceback`.
   - Record clinically significant mutations in the audit pipeline (`clinical_audit_service.py` / `audit_log_events`).

## Step 2 — Pydantic Schema & Generated Frontend Types

1. Define strict request/response Pydantic models in `backend/app/schemas/` and attach `response_model=...` to the route.
   - Only non-JSON routes (files, streams, CSV exports, HTML pages) belong in `NOT_JSON` in `backend/tests/test_api_response_models.py`.
2. Regenerate the frontend OpenAPI TypeScript types from the repository root (using the `backend/requirements-dev.txt` environment):
   ```bash
   python scripts/generate-api-types.py
   ```
   Commit the updated `frontend/src/lib/apiSchema.generated.ts`. CI runs `python scripts/generate-api-types.py --check`.
3. A new filter parameter of the small-variant or SV list is also held by a marked search (REQ-TRACE-032): add its name to `MarkedSearchParameterName` (`backend/app/schemas/signed_record_searches.py`), an example to `frontend/src/pages/families/__tests__/fixtures/markedSearchExamples.json` and its filter chip. `backend/tests/test_marked_searches.py` and `markedSearches.test.ts` fail until each is there.
4. If the route changes a clinical-critical service module, check whether the module belongs under `[tool.mypy]` in `pyproject.toml`. Every file listed under `[tool.mypy]` MUST also have a coverage floor in `scripts/check-coverage-floor.py` (`MODULE_FLOORS` or `COMBINED_FLOORS`).

## Step 3 — Frontend Consumer, Routing & Styling

1. **API calls:** Call the API through `frontend/src/lib/api.ts` and build every path with ``apiPath`…` `` from `frontend/src/lib/apiPath.ts` so identifiers containing `/`, `?`, `#`, or `..` cannot alter the target endpoint. Wrap intentional query strings or pre-built suffixes in `raw(...)`:
   ```ts
   api.get<MyResponseOut>(apiPath`/families/${familyId}/items${raw(queryString)}`);
   ```
2. **Types:** Read responses directly through generated types from `frontend/src/lib/apiSchema.generated.ts`. A name in `frontend/src/lib/apiTypes.ts` is an alias of the generated type (extended only for a narrower client reading), never a hand-written copy: change the backend model, regenerate, and fix the code `npm run tsc` then flags (no `any` casts; `npm run lint` enforces `--max-warnings 0`).
3. **In-app routes:** Build every route carrying an identifier with ``routePath`…` `` from `frontend/src/lib/routePath.ts` (and validate return links with `familyPagePath`).
4. **Styles:** Reuse shared classes from `frontend/src/styles/theme/` (`base.css`, `controls.css`, `tables.css`, `layout.css`). Put feature-specific rules in that feature's CSS module and **never reorder `@import` lines** in `frontend/src/styles/theme.css` (`frontend/src/styles/__tests__/themeSelectors.test.ts` relies on cascade order).

## Verification Checklist

Run backend and frontend checks sequentially (never concurrently):

```bash
# Backend
ruff check . && mypy
python scripts/generate-api-types.py --check
python -m pytest backend/tests/test_api_response_models.py -q
python -m pytest -q

# Frontend
(cd frontend && npm run tsc && npm run lint && npx vitest run)
```

Also verify:
- Every new test file has a row in `docs/testing.md` (`./scripts/check-test-catalogue.sh`).
- If the route changes user-visible or audited behavior, update the relevant chapters in `docs/handleiding/` (NL and EN) and `docs/` as needed.
