# Security-audit suppression register

_Companion to the automated security checks in [`.github/workflows/security.yml`](.github/workflows/security.yml)
(dependency audit, secret scan, SAST). Every exception those checks apply is recorded here,
so it is **code-reviewed**, justified and dated rather than buried in a CI flag. This is
evidence for the cybersecurity item of the technical file (TF-13)._

> **Policy:** suppress only what genuinely cannot be fixed, scope the justification to
> why the device is not exposed, name an owner, and record a flip/review date. Anything
> with an available non-breaking fix is **fixed**, not suppressed.

Owner: ‹CMGG software lead› · Review cadence: each release, and on every Dependabot alert.

---

## 1. Dependency audit (`pip-audit` / `npm audit`)

### 1a. Backend — `ecdsa` Minerva timing attack (**not applicable, not suppressed**)

| Field | Value |
| --- | --- |
| Advisory | **GHSA-wj6h-64fc-37mp** — Minerva timing attack on P-256 in `python-ecdsa` |
| Why it does not apply | **The dependency is absent.** JWT handling is **PyJWT** (`PyJWT[crypto]`), which verifies HS256/RS256 through the `cryptography` backend, without `ecdsa`. The hash-locked requirements contain no `ecdsa`, `python-jose` or `rsa`. |
| Suppression | **None.** `pip-audit` blocks on any advisory, including one in `ecdsa` should it enter the tree. |

### 1b. Frontend production tree — **no suppressions**

`npm audit --omit=dev` reports no advisories, and the allowlist the gate reads
([`scripts/frontend-audit-allowlist.json`](scripts/frontend-audit-allowlist.json)) is empty,
so the production gate blocks on **any** high or critical advisory.

### 1c. Frontend dev/build tree — report-only

| Field | Value |
| --- | --- |
| Exposure | **Build and test tools only** — nothing in this tree ships in the deployed frontend. |
| Mechanism | A non-blocking `npm audit --audit-level=high` step in `security.yml` shows any advisory as a CI `::warning::`. |
| Status (2026-12-06) | `npm audit` over the full tree reports **no advisories**. The ESLint toolchain holds two `minimatch` copies: 3.1.5 (`eslint` 9, `@eslint/config-array`, `@eslint/eslintrc`, `eslint-plugin-react@7.37.5`, `eslint-plugin-jsx-a11y@6.10.2`), outside every `minimatch` advisory, and the 11.0.10 that `@typescript-eslint/typescript-estree` asks for (`^11.0.1`). `eslint`'s `cross-spawn` is 7.1.2. `frontend/package.json` holds no `overrides`. |
| Flip action | Make the step blocking. Nothing in the tree prevents it today; **🔲 owner decision**. |

---

## 2. Secret scanning (`gitleaks`)

Run as the **gitleaks binary** (pinned and checksum-verified in `security.yml`), not
`gitleaks-action@v2`, which needs a paid `GITLEAKS_LICENSE` for repositories owned by an
organisation. The binary is MIT-licensed, uses the same `.gitleaks.toml`, and scans the
**full git history** (`fetch-depth: 0`) — stricter than the action's diff-only default.

Allowlisted in [`.gitleaks.toml`](.gitleaks.toml) — all **non-secrets**:

| Entry | Why it is not a secret |
| --- | --- |
| `ci-smoke-not-a-real-secret`, `ci-admin-not-a-real-secret` | Deliberate placeholder values used only by the CI smoke job (`.github/workflows/ci.yml`); not valid for any real environment. |
| `grch3[78]_coordinates` | False positive: the `grch37_coordinates` / `grch38_coordinates` dict-field selector in `panelapp_service.py` (PanelApp is a public, key-less API). The default `generic-api-key` rule flags the assignment shape around it, not a credential. |
| `(?:upload\|deletion)-[0-9a-f]{32}` | False positive: the key of an upload's or a deletion's mark on a family (`import_unfinished` entries), a random identifier, not a credential. Tests hold fixed ones (`DELETION_KEY = 'deletion-…'`), which the default `generic-api-key` rule flags on the `KEY =` assignment shape. |
| `^(?:SNV_INDEL\|SV\|INTERVAL)/[a-z_/]+$` | False positive: a ClickHouse table name of an assembly (`INTERVAL/entries`) listed after one with "key" in its name (`SV/key_lookup`), which the default `generic-api-key` rule reads as that key's value. Letters, `_` and `/` only, not a credential. |
| `"(?:clickhouse\|admin)_password"` | False positive: the Secret Manager secret ids that `backend_runtime_secrets` (`terraform/cloudrun.tf`) maps to `CLICKHOUSE_PASSWORD` and `ADMIN_PASSWORD`: the name of a secret the container reads at start, which the `hashicorp-tf-password` rule flags on the `*_PASSWORD = "…"` shape. No value is in the repository. |
| `.env.example` (path) | The template operators copy and fill in; ships `change-me`-style placeholders by design. |
| `sbom/*.cdx.json` (path) | Generated dependency inventories (names + hashes), not credentials. |

The check fires on any **new** secret outside these documented entries.

---

## 3. SAST (CodeQL)

No file-based allowlist. CodeQL's per-PR **diff baseline** is the mechanism: on a pull
request the Code Scanning check fails only on alerts **introduced by the PR**.
Pre-existing alerts on `main` are recorded in the Security tab without blocking, and are
triaged there, not suppressed here.

---

## 4. Branch protection

`deps (pip-audit + npm audit)`, `secret-scan (gitleaks)`, `codeql (python)` and
`codeql (javascript-typescript)` are required status checks on `main`, so these checks block
merges. The protection and its open gaps are recorded in
[TF-18 §6](docs/regulatory/TF-18-change-configuration-management.md).
