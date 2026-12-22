---
name: coga-handleiding-and-docs
description: Update CoGA's bilingual review-board manual (handleiding in Dutch and English), in-app user guide and clinical docs, technical docs, and the published JSON Schemas while preserving structural parity and clean-slate standards. Use when editing docs/handleiding/, frontend/src/content/docs/, docs/, or docs/schemas/.
---

# CoGA Bilingual Handleiding & Documentation

Use this skill whenever updating technical documentation, in-app docs, or the review-board codebase manual (`docs/handleiding/`).

## Clean-Slate Documentation Rules (All Docs & Comments)

- **Describe the device as it is today — no history, no patchwork.** Never write "used to", "before X it did Y", "previously", transitional notes, or pre-release fix history. History belongs only in Git, PRs, and GitHub issues.
- **No closed issue or PR numbers.** Only cite an open issue ID from `docs/open-issues.md` where it points to a still-open item.
- **Roles, never people.** Name roles ("the owner", "QA", "the lab director"), never individuals' names.
- **Synthetic identifiers only.** Use synthetic IDs (`PROBAND`, `MOTHER`, `FATHER1`, `EMB1`). Never include anything from `data/families/` or other gitignored paths.
- **Verify every code reference.** Paths are repository-relative in `` `monospace` `` (e.g. `backend/app/routers/auth.py`). Name functions, classes, and endpoints by symbol name — never by line number.

## Bilingual Handleiding (`docs/handleiding/`)

The handleiding is the review-board manual in Dutch (`docs/handleiding/`) and English (`docs/handleiding/en/`), compiled into one standalone page (`docs/handleiding/coga-handleiding.html`).

### Chapter Map

| # | Dutch (`docs/handleiding/`) | English (`docs/handleiding/en/`) | Scope |
| --- | --- | --- | --- |
| 01 | `01-architectuur.md` | `01-architecture.md` | Architecture, layers, request flow, config |
| 02 | `02-beveiliging-rollen-rechten.md` | `02-security-roles-permissions.md` | Roles, project RBAC, `coga_app`, headers, upload safety |
| 03 | `03-databankstructuren.md` | `03-database-structures.md` | Postgres & ClickHouse tables, locks, append-only guarantees |
| 04 | `04-deployment-en-seeding.md` | `04-deployment-and-seeding.md` | Startup, schema, reference bootstrap, workers, GCP |
| 05 | `05-login-authenticatie.md` | `05-login-authentication.md` | Entra ID, CAS, password login, tokens, rate limiting |
| 06 | `06-import-pipeline.md` | `06-import-pipeline.md` | Package deliveries, `coga-package.json`, manifest, provenance |
| 07 | `07-backend-routers-en-services.md` | `07-backend-routers-and-services.md` | Router/service/storage pattern, SQL safety, logging |
| 08 | `08-filterpaginas-en-api.md` | `08-filter-pages-and-api.md` | Small/SV filter chains, mtDNA, sample QC, repeats, Paraphase, NIPT, PGT |
| 09 | `09-visualisaties.md` | `09-visualisations.md` | Genome/chromosome views, Circos, IGV, tracks |
| 10 | `10-tagging-en-acmg-classificatie.md` | `10-tagging-and-acmg-classification.md` | Tags, ACMG/CNV classification, evidence snapshots, drift |
| 11 | `11-rapport-en-traceerbaarheid.md` | `11-report-and-traceability.md` | Sign-out gates, frozen record, hash chains, anchors |
| 12 | `12-hpo-monarch-prioritisatie.md` | `12-hpo-monarch-prioritisation.md` | HPO, Monarch semantic similarity, ranking cache |
| 13 | `13-gene-explorer.md` | `13-gene-explorer.md` | Gene profile, sources, reference version control |
| 14 | `14-variant-explorer.md` | `14-variant-explorer.md` | Cross-project Variant Explorer & project isolation |
| 15 | `15-overige-modules-en-admin.md` | `15-other-modules-and-admin.md` | CNV KB, gene panels, admin, in-app docs, telemetry |

### Strict Parity & Build Rules

`docs/handleiding/build_site.py` compares every English chapter structurally against its Dutch original and **refuses to write** when they diverge:

1. Always edit **both** the Dutch and English chapters in the same change.
2. Keep **identical structure** between NL and EN:
   - Exact same heading hierarchy and count
   - Exact same number of paragraphs, list items, fenced code blocks, and tables (with identical row counts)
   - Exact same inline `` `code` `` references and cross-chapter links
   - Keep `"Waar in de code"` (NL) / `"Where in the code"` (EN) callouts and the ending `"Belangrijkste bestanden"` / `"Key files"` table aligned
3. Rebuild the HTML with the exact `markdown` package version pinned in `ci/requirements-handleiding.txt` (so output matches CI byte for byte):
   ```bash
   pip install -r ci/requirements-handleiding.txt
   python docs/handleiding/build_site.py
   ```
4. Commit `docs/handleiding/coga-handleiding.html` alongside the Markdown edits (also required whenever `VERSION` changes).
5. Verify with:
   ```bash
   ./scripts/check-handleiding-sync.sh
   ```
   *(Note: `check-handleiding-sync.sh` refuses to run if `coga-handleiding.html` has uncommitted changes unless you inspect or run `build_site.py` first and verify no further drift.)*

## In-App Documentation (`frontend/src/content/docs/`)

- Clinical reference pages live under `frontend/src/content/docs/*.md` and render at `/docs`.
- User guide chapters live under `frontend/src/content/docs/user-guide/*.md`. They are part of the device's information for safety (`TF-15`), so `frontend/src/pages/docs/__tests__/UserGuideContent.test.tsx` pins every rendered paragraph, heading, list item, table cell, callout, card, code span, and link against `fixtures/user-guide-content.json`.
- If you intentionally change user-guide copy, regenerate the golden snapshot and inspect every line of its diff:
  ```bash
  (cd frontend && COGA_REGENERATE_GOLDEN=1 npx vitest run src/pages/docs/__tests__/UserGuideContent.test.tsx)
  ```

## Published JSON Schemas (`docs/schemas/`)

`python scripts/generate-json-schemas.py` writes the schemas in `docs/schemas/`. Run it whenever `backend/app/services/coga_package.py` changes, commit `docs/schemas/coga-package-1.schema.json` (documented in `docs/coga-package.md`), and update `skills/coga-package-delivery/SKILL.md`. Run it too whenever a model of the signed record changes, and commit `docs/schemas/coga-signed-record-1.schema.json` (documented in `docs/clinical-traceability.md`, *The record's format*):

```bash
python scripts/generate-json-schemas.py
python scripts/generate-json-schemas.py --check
```

## Agent Skills Sync (`.agents/skills/` & `skills/`)

Keep both repository skills (`.agents/skills/`, symlinked in `.claude/skills/`) and external consumer/operator skills (`skills/`, indexed in `skills/README.md`) in sync with code and documentation changes, then verify:

```bash
python scripts/check-skills-sync.py
```
