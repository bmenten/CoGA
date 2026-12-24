---
name: coga-signed-record-section
description: Add or modify a section of CoGA's frozen signed analysis record across backend builders, strict Pydantic schemas, sign-out comparison, TypeScript parsers, React report rendering, tests, and documentation. Use whenever changing what a clinical sign-out freezes, renders in the signed view, or compares in sign-out-check.
---

# CoGA Signed Analysis Record Section

Use this skill when adding or modifying a section of the frozen signed analysis record (`ReportSnapshot`). Every section is hashed into the append-only, hash-chained `report_signouts` record and compared by `sign-out-check`. Missing any step either causes sign-out to reject the record or silently omits the section from the signed report view.

Reference: `docs/clinical-traceability.md` (*Adding a section to the signed record*) and `backend/app/services/signed_record_sections.py`.

## Core Rules

- **Deterministic output only.** Builders must sort lists stably and never read the wall clock or depend on dict/DB iteration order: `sign-out-check` compares a freshly built snapshot against the stored JSONB right after sign-out.
- **No silent empty fallback.** Every builder runs inside a savepoint via `_guarded`. When a section cannot be read, freeze `Unavailable(unavailable="<fixed sentence>")` — never an empty list/object (which would falsely read as "nothing there") and never raw exception text (PHI leak risk).
- **No live data in the signed view.** `signedReportRecord.ts` and `SignedFamilyReport.tsx` render strictly from the frozen snapshot. Never fall back to live API queries or add legacy-record shims for older snapshots.
- **A test or journey that signs out chooses the outcome.** After the gates the sign-out answers `409` with `gate = "outcome"` until the request carries `outcome` (`services/signout_outcome.py`), except for a PGT and a conventional NIPT. Sign out through `sign_out_report_through_the_dialogs` (`backend/tests/_signout_dialogs.py`) or, end to end, `sign_out` (`backend/tests/e2e/_harness.py`): both answer each dialog as a signer would.
- **Application & analysis scoping:**
  - If a section applies to only one application, set `application="couple" | "pgt" | "nipt" | "cnipt" | "pregnancy" | "rare_disease"` (`"pregnancy"`: either NIPT) on its `RecordSection`. `build_record_sections` builds it only for those families and stores `None` for others.
  - If a family can hold multiple analyses, read `SignoutScope` (passed into `build_record_sections`) so a sign-out of one analysis freezes only that analysis's data.

## Five-Step Implementation Checklist

### 1. Backend Builder (`backend/app/services/signed_record_sections.py`)
- Implement an `async` builder returning the section's strict Pydantic model (either in `signed_record_sections.py` or in a focused sibling module like `signed_record_variants.py`, `signed_record_known_pathogenic.py`, `signed_record_findings.py`, `signed_record_mito.py`, `signed_record_requested_panels.py`, `signed_record_nipt.py`, `signed_record_cnipt.py`).
- Add a `RecordSection` entry (key, human label, fixed unavailable sentence, and optional `application`) to `RECORD_SECTIONS`.
- Add the typed field to `RecordSections` and invoke the builder via `_guarded` in `build_record_sections` (returning `None` when outside its `application`).
- Verify `REPORT_CONTENT_SECTIONS` in `backend/app/services/signout_check.py` picks up the new section key (it includes every key of `RECORD_SECTIONS`) so `sign-out-check` compares it and `record_section_gaps` / `snapshot_gaps` reports it in `not_captured` when unavailable.
- If you created a new service module, add it to `[tool.mypy]` in `pyproject.toml` and add its floor to `scripts/check-coverage-floor.py`.

### 2. Strict Schema & Fixture (`backend/app/schemas/signed_record.py`)
- Add the strict Pydantic model in `backend/app/schemas/signed_record.py` (or a sibling: `signed_record_qc.py`, `signed_record_findings.py`, `signed_record_known_pathogenic.py`, `signed_record_mito.py`, `signed_record_nipt.py`, `signed_record_requested_panels.py`), on the `SnapshotModel` of `signed_record_base.py`. Keep Pydantic strictness (`init_typed`, `init_forbid_extra` enforced by `pydantic.mypy`).
- Add the section field to `ReportSnapshotBody`:
  - Universal section: `Unavailable | <SectionModel>`
  - Single-application section: `Unavailable | <SectionModel> | None`
- Wire the field from `RecordSections` in `build_report_snapshot` (`backend/app/services/report_signout_service.py`).
- Update `backend/tests/_signed_record_fixture.py` so `backend/tests/test_signed_record_schema.py` validates and JSON-round-trips the new section.
- Regenerate the frontend API types and the record's published JSON Schema (`docs/schemas/coga-signed-record-1.schema.json`):
  ```bash
  python scripts/generate-api-types.py
  python scripts/generate-json-schemas.py
  ```

### 3. Frontend Parser (`frontend/src/pages/families/signedReportRecord.ts`)
- Import the generated model type from `frontend/src/lib/apiSchema.generated.ts`. Render the generated shape directly unless the view needs derived labels, wording, or ordering.
- Add the field to `SignedReport` and parse it inside `parseSignedReport` using:
  - `recordSection(snapshot.<key>)` for universal sections (`SignedRecordSection<T>`), or
  - `applicationSection(snapshot.<key>)` for single-application sections (`SignedApplicationSection<T>` with `'absent'` state when `null`).
- Add the section's human-readable label to `REPORT_SECTION_LABELS` (`frontend/src/pages/families/reportContentSections.ts`) so `describeReportSections` names it when `sign-out-check` reports changes.

### 4. Frontend Rendering (`frontend/src/pages/families/SignedFamilyReport.tsx`)
- Render the section in `SignedFamilyReport.tsx` (or a dedicated subcomponent such as `SignedMembersSection.tsx` to keep files under 1,000 lines) wrapped in `RecordSectionBlock` (`frontend/src/pages/families/SignedRecordSectionBlock.tsx`) so unavailable sections clearly display the frozen reason.
- For single-application sections, render only when `section.state !== 'absent'`.

### 5. Tests & Documentation
- Add/update tests across every layer:
  - Backend: `backend/tests/test_signed_record_schema.py`, `backend/tests/test_signed_record_sections.py` (use `built` for builder fakes and `json_of` to assert stored JSON shape, plus unavailable-state and determinism tests).
  - Frontend: `frontend/src/pages/families/__tests__/signedReportRecord.test.ts` and `FamilyReportPage.test.tsx`.
  - Catalogue any new test file in `docs/testing.md`.
- Document the section in:
  - `docs/clinical-traceability.md` (under *Sign-out* → *What the analysis looked at*),
  - `frontend/src/content/docs/clinical-traceability.md`,
  - Handleiding chapter 11 (`docs/handleiding/11-rapport-en-traceerbaarheid.md` and `docs/handleiding/en/11-report-and-traceability.md`), then rebuild `docs/handleiding/coga-handleiding.html`.

## Verification Commands

Run sequentially (not in parallel):

```bash
ruff check . && mypy
python scripts/generate-api-types.py --check
python scripts/generate-json-schemas.py --check
python -m pytest backend/tests/test_signed_record_schema.py backend/tests/test_signed_record_sections.py -q
(cd frontend && npm run tsc && npm run lint && npx vitest run src/pages/families/__tests__/signedReportRecord.test.ts)
./scripts/check-test-catalogue.sh && ./scripts/check-handleiding-sync.sh
```
