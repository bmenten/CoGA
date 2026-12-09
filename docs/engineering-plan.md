# Engineering plan: scale, redundancy and clean-up

The engineering work that keeps CoGA correct, fast and small as the database grows to thousands
of families. It lists what a whole-codebase review found and could not be settled by a small,
behaviour-preserving change. Defects and decisions that block a release stay ranked in
[open-issues.md](open-issues.md); this plan refers to them by ID where they overlap (OPS-9 for
scale).

Every item names where the code is, what is wrong, and the approach. An item that changes
behaviour, the API contract, the schema or the signed record needs the owner (or QA) before work
starts. Nothing here was measured on the real stack: the scale
items rest on the SQL, the sort keys and [clickhouse-scale-benchmark.md](clickhouse-scale-benchmark.md),
and each one starts with a measurement under OPS-9.

## Order of work

| Wave | What | Why first |
|---|---|---|
| 1 | 2.12 compression and memory | Every page load pays for these; they fail first as families are added |
| 2 | 2.7 NIPT | The pages analysts wait on |
| 3 | 2.10 audit tables | Background work |
| 4 | Section 5 (redundancy) | One module per PR, no behaviour change |

## 2. Scale

### 2.7 NIPT

| Item | Where | Approach |
|---|---|---|

### 2.10 Audit and traceability tables

| Item | Where | Approach |
|---|---|---|
| The ClinVar re-analysis list reads every signed snapshot and review of a project | `clinvar_reanalysis.py` | Remaining: an `analysis_type` column on `report_signouts` (a traceability baseline change, owner decision: not now) if the list proves slow; the list now reads only the paths it uses of the latest versions' snapshots, and no unused review columns |

### 2.12 Deployment

| Item | Where | Approach |
|---|---|---|
| One uvicorn process per container (OPS-9) | `backend/Dockerfile` | Measure API replicas on the VM |

## 5. Redundancy and structure

One module per PR, no behaviour change, messages and signed text byte-identical.

### Backend

- **Upload and package paths** keep near-copies of the same logic.
