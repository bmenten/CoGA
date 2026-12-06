---
name: coga-ivdr-regulatory-impact
description: Assess clinical-safety, traceability, IVDR Article 5(5) technical file (docs/regulatory/TF-*), and CMGG H11.1-OP5 change-classification (patch/minor/major) impact for a CoGA change. Use when designing clinical features, changing variant scoring/filtering/NIPT/PGT/ACMG/import/sign-out logic, or writing PR change classifications and regulatory updates.
---

# CoGA IVDR & Clinical-Safety Impact Assessment

CoGA is an **in-house IVD under Regulation (EU) 2017/746 (IVDR) Article 5(5)** at CMGG (ISO 15189), governed by CMGG SOP **H11.1-OP5**. Use this skill to weigh clinical safety, classify changes under `TF-18`, and identify which documents in `docs/regulatory/` must be updated.

## 1. Device Boundary & Clinical-Safety Review

Before finalizing any design or code change, verify these non-negotiable safety boundaries:

- **Device boundary:** _annotated VCF → closed, frozen analysis in CoGA_. The patient's clinical report is drafted and medically signed in the hospital EPD outside CoGA and links 1:1 via report code. CoGA's sign-out is always the **analytical (supervisor) sign-off**, never the medical one.
- **Fail-safe abstention on degraded input:** In NIPT, cNIPT, ACMG, CNV, repeats, Paraphase, and PGT haplotype segregation, missing, degraded, or ambiguous inputs MUST abstain (low confidence, VUS, uninformative, unavailable) — never silently mis-call or fall back to an empty "all clear" state.
- **People vs. samples:** One individual may carry multiple samples (e.g., different tissues or assays). Segregation, inheritance, compound-het, mtDNA maternal-line, and signed-record member logic must respect person identity, not confuse distinct samples of one person.
- **Tamper-evident traceability:** Preserve append-only triggers, `coga_app` privilege separation, hash chains (`clinical_audit_events`, `report_signouts`, `family_structure_versions`), Ed25519 integrity anchors, and annotation/reference version manifests.
- **PHI & privacy:** Zero patient data in code, fixtures, logs, screenshots, commits, branches, or issues. Synthetic IDs (`PROBAND`, `MOTHER`, `FATHER1`, `EMB1`) and role names ("the owner", "QA") only.

## 2. Change Classification (`TF-18 §4` & `H11.1-OP5`)

Every PR description must state the change's semantic level and why:

| Level | Criteria | Required Evidence (Post-RC / Clinical Use) |
| --- | --- | --- |
| **Patch `x.y.Z`** | Backward-compatible technical change; **no functional or clinical impact** on output (refactor, logging, security/dependency patch, bugfix with no output change). | System test + unit test for fix; `CHANGELOG.md` entry (post-RC). No follow-up validation report. |
| **Minor `x.Y.z`** | New backward-compatible functionality; **no change to clinical meaning or intended use** (UI workflow addition, performance improvement, parameter within validated bounds). | Patch steps + **technical opvolgvalidatie** (`H11.1-F13`, `VAL-Sxxxx-OPVx`) on a fixed dataset + risk review (`TF-06`) + explicit confirmation clinical interpretation is unchanged. |
| **Major `X.y.z`** | Backward-incompatible, or **any potential impact on clinical output, interpretation, or intended use** (filter/decision rules, ACMG/CNV criteria, NIPT/PGT/repeat/Paraphase callers or cut-offs, annotation/reference versions, new assay/assembly). | Minor steps + **clinical opvolgvalidatie** per affected method (`H11.1-F2` / `TF-10`) + CMGGMC ICT update; scope/intended-use changes also update `TF-01`–`TF-05`. |

**Rule of thumb (minor vs. major):** If the change could alter a clinical output, its interpretation, or the validated scope, classify it as **major**.

## 3. Lifecycle Phase Rules (`TF-18 §3a`)

CoGA is currently in **pre-release development** (synthetic data only, no validated clinical baseline yet):

- **Pre-RC (now):**
  - Do **not** add a per-change entry to `CHANGELOG.md` (it holds one pre-release summary).
  - Do **not** add a row to `TF-18 §8` (the PR itself is the record).
  - Update `TF-10 §8` (`docs/regulatory/TF-10-performance-evaluation-plan.md`) **only** when the PR adds clinical behaviour not already covered by an existing validation area.
  - Keep `TF-06`, `TF-09a`, `TF-09b`, `TF-09c`, `TF-09d`, `TF-13`, `TF-15` accurate when the change touches their scope.
- **From Release Candidate (`-rc.N`) onward:**
  - Every change adds an entry under `[Unreleased]` in `CHANGELOG.md` carrying its level AND a row to `TF-18 §8`, confirmed by QA.

## 4. Technical File Impact Map (`docs/regulatory/`)

Check which technical file documents are affected by your change:

| Change Touches | Check / Update |
| --- | --- |
| Intended purpose, supported assays, or device boundary | `TF-01`, `TF-02`, `TF-03`, `TF-04`, `TF-05` |
| New hazard, failure mode, or mitigation / clinical safeguard | `TF-06-risk-management-plan.md` |
| Added/upgraded third-party runtime or reference database (SOUP) | `TF-08-soup-register.md` |
| New or modified software requirement | `TF-09a-software-requirements-specification.md` + `TF-09b-requirements-traceability-matrix.md` |
| Golden-trio pipeline or browser E2E verification journeys | `TF-09c-e2e-pipeline-verification.md` / `TF-09d-browser-e2e-verification.md` |
| Brand-new clinical behaviour area requiring validation | `TF-10-performance-evaluation-plan.md` (§8) |
| Safety-critical UI workflow, warnings, or operator interaction | `TF-12-usability.md` + `TF-15-instructions-for-use.md` (and `frontend/src/content/docs/user-guide/`) |
| Auth, RBAC, encryption, headers, secrets, SBOM, or dependency audit | `TF-13-cybersecurity.md` (and `docs/security-posture.md`) |
| Personal/genetic data flow or storage categories | `TF-14-dpia.md` |
| Versioning, CI gates, schema migration policy, or deployment process | `TF-18-change-configuration-management.md` |

## 5. QA Four-Eyes Review Readiness (`TF-18 §6`)

CoGA has no per-PR approving review; QA performs a per-release four-eyes review of every PR touching clinical-critical modules (`[tool.mypy]` in `pyproject.toml`) plus a sample of the rest. Write every PR description for QA:

1. **What changed and why** (clinical and technical rationale).
2. **Change classification** (`patch` / `minor` / `major`) with justification per `TF-18 §4`.
3. **Clinical-critical modules & TF documents touched** (or explicit confirmation none were affected).
4. **Verification performed** (exact test suites and gates executed, synthetic fixtures checked).

Remember clean-slate writing rules for all TF edits: present-tense description of the device, roles never people, no pre-release history or closed PR/issue labels.
