---
name: coga-package-delivery
description: Produce, validate, and deliver coga-package/1 family sequencing packages (coga-package.json) into CoGA's watched import folders from bioinformatics pipelines (Nextflow, Snakemake, or custom wrappers). Use when writing a pipeline integration that outputs data for CoGA, building a coga-package.json file, or debugging package delivery validation errors.
---

# Delivering Sequencing Packages to CoGA (`coga-package/1`)

Use this skill when building or maintaining an upstream bioinformatics pipeline or automation script that delivers family genomic data packages to CoGA.

CoGA never modifies a pipeline's package folder (it may be mounted read-only). CoGA's import watcher polls `<watched_folder>/<project>/<package>/coga-package.json`, validates the package, and lists it in **Deliveries** for human approval before anything is imported. A delivery needs no CoGA account and no API call, only write access to the watched folder: it is the path a pipeline takes, whichever way the instance's users sign in.

## 1. Folder Placement & Atomic Delivery Protocol

1. **Exact folder path:** Place the package folder inside its project subfolder under the watched import root:
   ```text
   <watched_folder>/<project>/<package>/coga-package.json
   ```
   The `<project>` folder name MUST match the `project` field inside `coga-package.json` exactly.
2. **Copy files — never symlink them:** CoGA refuses to read files through symlinks. In Nextflow, use `publishDir mode: 'copy'`.
3. **Write `coga-package.json` atomically:** Write to `.coga-package.json.tmp` in the same folder and `rename()` it over `coga-package.json` so the watcher never reads a partial file.
4. **Use `status` as the lifecycle signal:**
   - `"running"` (optional, written at pipeline start): tells CoGA the folder is actively changing and immediately supersedes any undecided prior delivery of that folder.
   - `"complete"` (the go-ahead): write **last**, only after every output file is fully copied into the folder (in Nextflow, from `workflow.onComplete` or after the final copy step — never while `publishDir` is still copying).
   - `"failed"`: tells CoGA the run stopped; offers nothing and supersedes undecided deliveries.
5. **Strict JSON encoding:**
   - UTF-8, single JSON object, ≤ 20 MB, **no duplicate keys**, no `NaN` or `Infinity`, no NUL or lone surrogates.
   - Never use YAML for `coga-package.json` (YAML silently coerces IDs like `012345`, `NA`, or `no`).
   - Unknown keys are rejected; put custom pipeline metadata under `extra`.

## 2. Format Reference (`coga-package/1`)

### Top-Level Fields

| Field | Required | Rules & Values |
| --- | --- | --- |
| `schema` | always | `"coga-package/1"` |
| `status` | always | `"running"`, `"complete"`, or `"failed"` |
| `written_at` | always | ISO-8601 timestamp **with timezone** (e.g. `"2026-11-10T15:42:10+01:00"`) |
| `pipeline` | always | `{ "name": "...", "version": "...", "run_id": "..." }` (`run_id` consistent across `running` and `complete`) |
| `project` | `complete` | Exact CoGA project name (determines assembly) |
| `assembly` | `complete` | Reference assembly matching the project's build (e.g. `"GRCh38"`; `"GRCh38.p14"` / `"hg38"` match GRCh38) |
| `analysis_type` | `complete` | One of: `long_read_wgs`, `long_read_adaptive_sampling`, `short_read_wgs`, `pgt`, `expanded_carrier_screening`, `monogenic_nipt`, `conventional_nipt` |
| `pregnancy_id` | NIPT `complete` | **Required** for `monogenic_nipt` and `conventional_nipt`; **forbidden** for all other `analysis_type` values. Printable, no whitespace, no `/` or `\`, not `.` or `..`, ≤ 64 chars (e.g. `"ZW2026-001"`). |
| `pregnancy_facts` | optional | NIPT packages only (else `package_pregnancy_not_nipt`): `{ "gestational_age": "12+3", "circumstances": [] }`. `gestational_age`: at the sampling, weeks + days, never a date. `circumstances`: those known of `vanishing_twin`, `maternal_transplant`, `recent_transfusion`, `maternal_malignancy`, `egg_donation`. **`[]` states that none is known; leave the field out when the request does not say**, and CoGA shows it as *not stated*. Never invent either. An import never replaces facts an analyst saved (warning `package_pregnancy_facts_not_taken` when the package states others, or none). |
| `family` | `complete` | `{ "family_id": "...", "purpose": "patient" \| "control" \| "eqa" \| "training", "indications": [ { ... } ] }`: `purpose` (optional; a new family without one is a patient's) says what the family is in CoGA for, and only patient families count in a variant's recurrence, so state it for a reference sample, an EQA case or a training copy; another purpose than an existing family has is refused (`package_purpose_conflict`). `indications` (optional): what the family is analysed for, at most five |
| `members` | optional* | Pedigree list (replaces PED; if omitted in a minimal file, CoGA proposes members from a PED/folder and warns `package_members_proposed`). |
| `couples` | optional | `[{ "partners": ["FATHER1", "MOTHER"], "context": "reproductive" \| "carrier screening" \| "consanguineous" }]`: `consanguineous` or `related` records partners who are related, which the PGT calls count |
| `datasets` | optional* | Dataset map (if omitted in a minimal file, CoGA proposes datasets from folder layout and warns `package_datasets_proposed`). |
| `pipeline_used_pedigree` | optional | List of dataset keys computed using pedigree or sex (e.g. `["apcad", "haplotypes"]`, phased family VCFs). Guards against post-run pedigree edits contradicting computed outputs. |
| `files` | `complete` | Non-empty list of `{ "path": "relative/path", "size": <bytes>, "sha256": "<64-hex>" }` (`md5` accepted if SHA-256 unavailable; omitting checksum warns `package_files_without_checksum`). Relative `/`-separated paths only, no `..`, no `~`, never list `coga-package.json` itself. |
| `qc` | optional | `{ "status": "pass" \| "warn" \| "fail", "report": "relative/qc.html" }` |
| `request_id` | optional | The laboratory's request number this analysis answers: one word, at most 64 characters. The analysis takes it and its signed record holds it; leaving it out keeps the number the analysis has. |
| `reference` | optional | Alignment reference FASTA name (recorded in annotation manifest) |
| `notes` / `extra` | optional | Free text (`notes`); arbitrary pipeline metadata ignored by CoGA (`extra`) |

### Members (`members[]`)

Every member—including a fetus without sequencing data—must be listed when `members` is present. A PED file in the folder is **not** read when `members` is given (CoGA only cross-checks it and warns on mismatch).

- `sample_id` (required): printable, no whitespace, no `/` or `\`, not `.` or `..`.
- `sex` (required): `"male"`, `"female"`, or `"unknown"`.
- `father`, `mother`: member `sample_id`s (father cannot be female; mother cannot be male).
- `role`: `"proband"`, `"father"`, `"mother"`, `"sibling"`, `"embryo"`, `"fetus"`, or `"relative"`.
- `clinical_status`: `"affected"`, `"unaffected"`, or `"unknown"`.
- `carrier_status` / `carrier_type`: `"carrier"` | `"not_carrier"` | `"unknown"`; `"obligate"` | `"proven"` | `"reported"` | `"inferred"`.
- `tissue`: must be one of `blood`, `cord_blood`, `saliva`, `buccal_swab`, `hair_follicles`, `urine`, `skin_fibroblasts`, `muscle`, `liver`, `heart`, `kidney`, `brain`, `amniotic_fluid`, `chorionic_villi`, `placenta`, `fetal_tissue`, `trophectoderm`.
- `assay` / `assay_panel`: e.g. `assay: "nipt_cfdna"` (monogenic NIPT plasma) or `"cnipt_cfdna"` (conventional NIPT plasma) and capture panel name.
- `hpo`: `{ "present": ["HP:0001250"], "absent": [...] }`.
- `related_to`: list of member `sample_id`s related by unknown degree (e.g. PGT maternal index).
- `same_individual_as`: list of other `sample_id`s belonging to the same person (in this package or already stored in the family, exact case match; cannot overlap with parents/children/relatives or disagree on known sex).

### Application-Specific Requirements

- **Monogenic & Conventional NIPT (`monogenic_nipt`, `conventional_nipt`):**
  - Must set `pregnancy_id`. Multiple pregnancies of one woman use distinct `pregnancy_id`s; monogenic + conventional NIPT of the **same** pregnancy share the same `pregnancy_id`.
  - A maternal plasma sample and a `fetus` belong to one pregnancy only; reusing them under another `pregnancy_id` is refused. The father's `sample_id` may be reused across pregnancies.
  - List two `fetus` members for a twin/multiple pregnancy, and one for a singleton: a package that lists none does not state the number of fetuses. For ccnv, run it with the same twin setting; CoGA warns when the two contradict.
  - Give `pregnancy_facts` in each package, as the monogenic and the conventional NIPT may be of separate blood samples. CoGA shows from them whether the pregnancy lies within the validated population.
- **PGT-M (`pgt`):**
  - Provide one indication per disorder tested for in `family.indications` (at most five): `{ "label": "...", "roi": "CFTR" | "chrN:start-end", "inheritance_model": "AD" | "AR" | "XLD" | "XLR" | "mitochondrial", "clear_donor": "egg" | "sperm", "causal_variants": [...], "affected_parents": [...], "indexes": [...], "members": { "<sample_id>": { "clinical_status": ..., "carrier_status": ..., "carrier_type": ..., "carrier_test": ... } } }` (every field optional, except `inheritance_model` in a complete `pgt` package: without it the package is refused, `package_indication_model_missing`, as the embryo calls read it and CoGA assumes none). Set `clear_donor` only under `XLR` (else `manifest_clear_donor_model`) and only when the laboratory knows it of this donor: `egg`, the egg donor is not a carrier, or `sperm`, the sperm donor is unaffected; the embryo calls read it for the parent the embryos have no record of. The statuses the import derives from the model go into the indication only (an index recorded with a carrier status is not made affected under any model, `pgt_index_tested_relative`: state `clinical_status` `affected` if it has the disorder); the members' own statuses stay as `members` gives them. With more than one indication, give each indication's statuses in its own `members`: none takes the members' own.
  - Give the family's variants in the indication's `causal_variants`, at most two: `{ "chr": "chr7", "pos": 117559590, "ref": "ATCT", "alt": "A", "name": "c.1521_1523del", "carried_by": "father" | "mother" | "both" }`, the alleles as in a VCF. A variant without a single position is `{ "name": "..." }` in words. One on another chromosome than the region is refused (`package_causal_variant_misplaced`), one outside the region a warning (`package_causal_variant_outside`).
  - Give the carrier test a member's status rests on in `members.<id>.carrier_test`: `{ "report": "<report number>", "variants": [1] }`, the numbers of the `causal_variants` that were tested, counted from 1. Take both from the report; leave out what is not known. CoGA shows the calls without it and refuses the sign-out until it is recorded for each member the calls rest on.
  - An import never writes over the causal variants and carrier tests the family's indication holds: it fills them in only where there are none, and warns (`manifest_causal_variants_kept`). Where the package gives the indication another region and they stay, it warns to check them (`manifest_causal_variants_region`).
  - Include pedigree-derived datasets (e.g. `apcad`, `pcf`, `haplotypes`) in `pipeline_used_pedigree`.

### Supported `datasets` Keys

Every file path referenced inside `datasets` MUST also appear in `files`.

CoGA reads what each VCF says of itself: keep its `##contig` lines with their lengths. A VCF whose
chromosome lengths are another assembly's is refused (`dataset_vcf_other_assembly`), and CoGA warns
of an SNV callset without the fields of an annotation it reads (`dataset_annotation_missing`) and of
a whole genome's SNV or NeedlR callset without a variant on a chromosome (`dataset_chromosome_absent`).

- `snv`: family VCF or `per_sample` VCFs. Optional settings:
  - `source_format`: caller name (`haplotypecaller`, `mutect2`, `clair3`, `deepvariant`, etc.), `glimpse2` (imputed genotypes + haplotype blocks), or `auto` (must be identifiable from VCF header or validation fails with `dataset_callset_unnamed`).
  - `exclude_filters`: e.g. `["RefCall", "NoCall"]` (drops a record only when all its FILTER values are listed).
  - `vcf_sample`: explicit VCF column name when it differs from `sample_id`; for a file with one sample column (a multi-sample file whose `vcf_sample` binds two columns to one sample is refused, `dataset_vcf_sample_shared`).
- `sv_needlr`, `cnv`, `mito`, `repeats_trgt`, `paraphase`, `wisecondorx`, `qdnaseq`, `ccnv` (per-sample `bins`, `segments`, `calls`, `qc`), `apcad` (`file`, `segregation`), `pcf` (`maternal`, `paternal`), `haplotypes`, `alignments`, `qc`, `pipeline_info` (`params`, `versions`).
- `coverage`: per-sample `target_table` or `bed`. **Always declare `content: "read_depth"` or `content: "log2_ratio"`** on a coverage BED (omitting it imports as `unknown` and warns `coverage_content_undeclared`, preventing depth-based checks from reading it).

## 3. Minimal Example (Quick Start)

```json
{
  "schema": "coga-package/1",
  "status": "complete",
  "written_at": "2026-11-10T16:30:00+01:00",
  "pipeline": { "name": "example-pipeline", "version": "1.0.0", "run_id": "RUN-2026-0001" },
  "project": "LR-WGS",
  "assembly": "GRCh38",
  "analysis_type": "long_read_wgs",
  "family": { "family_id": "FAM001" },
  "files": [
    { "path": "FAM001.ped", "size": 256, "sha256": "<64-hex>" },
    { "path": "snv/FAM001.annotated.vcf.gz", "size": 1048576, "sha256": "<64-hex>" },
    { "path": "snv/FAM001.annotated.vcf.gz.tbi", "size": 8192, "sha256": "<64-hex>" }
  ]
}
```

## 4. Validate Before Writing `status: "complete"`

1. Validate `coga-package.json` against CoGA's JSON Schema (`docs/schemas/coga-package-1.schema.json`):
   ```bash
   check-jsonschema --schemafile coga-package-1.schema.json .coga-package.json.tmp
   ```
2. Verify every entry in `files` exists on disk, is a regular file (not a symlink), matches `size` in bytes, and matches its `sha256`.
3. Verify `coga-package.json` itself is **not** listed in `files`.
4. Atomically rename `.coga-package.json.tmp` → `coga-package.json`.
5. Never alter fixed pipeline fields (`schema`, `pipeline`, `assembly`, `family.family_id`, `sample_id`s, `files`, `qc`) after delivery—if any of those are wrong, refuse the delivery in CoGA and deliver a corrected run.
