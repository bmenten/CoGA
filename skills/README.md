# CoGA External Agent Skills

This directory contains self-contained, importable [Agent Skills](https://agentskills.io/) for **external agents** interacting with a CoGA instance—for example, bioinformatics pipelines delivering sequencing packages, LIMS/automation agents driving CoGA's import API, bio-IT operators managing reference data, or QA agents auditing traceability and integrity.

*(Skills for developing CoGA's own codebase live in `.agents/skills/` and `.claude/skills/`.)*

## Available Skills

| Skill | Path | Purpose |
| --- | --- | --- |
| `coga-package-delivery` | [`coga-package-delivery/SKILL.md`](coga-package-delivery/SKILL.md) | Build, validate, and atomically deliver `coga-package/1` sequencing packages (`coga-package.json`) into CoGA's watched import folders from pipelines (Nextflow, Snakemake, custom scripts). |
| `coga-import-and-deliveries-api` | [`coga-import-and-deliveries-api/SKILL.md`](coga-import-and-deliveries-api/SKILL.md) | Register, inspect, correct, approve, or refuse package deliveries, poll import jobs, and perform admin single-file uploads (PED, VCF, TRGT, BED) via CoGA's `/api`. |
| `coga-reference-data-ops` | [`coga-reference-data-ops/SKILL.md`](coga-reference-data-ops/SKILL.md) | Bootstrap, refresh, and troubleshoot CoGA reference assemblies, ClinVar, clinical CNV KB, DGV, HPO, Monarch, gene reference, incomplete-penetrance lists, repeat count-unit corrections, and NIPT artifact lists. |
| `coga-traceability-and-integrity-audit` | [`coga-traceability-and-integrity-audit/SKILL.md`](coga-traceability-and-integrity-audit/SKILL.md) | Look up frozen signed analysis records by report code (EPD linkage), check evidence drift and `sign-out-check`, verify per-family hash chains, manage Ed25519 integrity anchors, and verify stored source-file checksums. |

The three API skills need the session of a signed-in person with the role each names: CoGA has no API key or service account for a machine, and where its users sign in through their organisation (Microsoft or CAS) a program cannot sign in at all. `coga-package-delivery` needs no sign-in.

## Importing Into Another Repository or Agent

Each subdirectory under `skills/` is a standalone Agent Skill (`SKILL.md` with YAML frontmatter `name` and `description`):

- **Agent Skills CLI / workspace copy:** Copy the desired `skills/<skill-name>/` directory into your target repository's `.agents/skills/` (Antigravity, Cursor, OpenHands, Codex) and symlink or copy it into `.claude/skills/` (Claude Code).
- **Schema reference:** For pipeline package validation, `coga-package-delivery` validates against [`docs/schemas/coga-package-1.schema.json`](../docs/schemas/coga-package-1.schema.json).
