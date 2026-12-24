# TF-02 — Device Description & Specification

| Field | Value |
| --- | --- |
| Document ID | TF-02 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review |
| Owner | ‹CMGG software lead› |
| Approver | ‹Lab director› |
| Date | 2026-06-25 |
| Device | CoGA, software version ‹X.Y.Z› |

---

## 1. Device identification

| Attribute | Value |
| --- | --- |
| Name | CoGA — Comprehensive Genomic Analysis |
| Type | Software as a Medical Device (in-house IVD), standalone (MDSW per MDCG 2019-11) |
| Manufacturer | Center for Medical Genetics Ghent (CMGG), Ghent University Hospital |
| Device identifier | CMGGMC **software number `Sxxxx`** (assigned in the CMGGMC ICT module per H11.1-OP5) — the UDI-DI-equivalent for this in-house device. **🔲 INPUT NEEDED:** the assigned `Sxxxx`. |
| Version identifier | Semantic version `x.y.z` + git commit hash ([TF-18 §2](TF-18-change-configuration-management.md)). Served at `/api/version` and shown in the footer of every page and every report ([TF-15 §1](TF-15-instructions-for-use.md)); frozen into every signed report and shown in its sign-out block. |
| Form of delivery | Server-deployed web application, used internally at CMGG; no physical media, no transfer to third parties. |

## 2. Intended purpose

See [TF-01 Intended Purpose Statement](TF-01-intended-purpose.md). CoGA is decision-support
software for genomic variant interpretation across seven clinical applications (monogenic
NIPT, expanded carrier screening, PGT for a monogenic disorder, rare-disorder diagnostics from
long-read and from short-read whole-genome sequencing, combined mtDNA + nuclear
mitochondrial-disease testing from ONT long-read adaptive sampling, and conventional NIPT
screening for fetal aneuploidy from the copy number of maternal plasma).

## 3. Device boundary

CoGA's regulated boundary **begins at validated digital inputs and ends at the closed, frozen
analysis in CoGA**: *annotated VCF → closed, frozen analysis in CoGA; the clinical report is
drafted and medically signed in the EPD and refers 1:1 to that analysis* (owner decision,
2026-10-14).

- **Analytical sign-off, in CoGA:** the sign-out, by a supervisor (TF-06 H15), closes the
  analysis and freezes it into a signed version (§6, §8).
- **Medical sign-off, in the EPD:** the clinical report is drafted and medically signed in the
  hospital's electronic patient record (EPD); each report refers to exactly one signed version
  (1:1).
- Everything upstream is out of scope for this device and is covered by separate
  validation/accreditation; the EPD, downstream, is outside the device too.

```
  ┌─────────────────────── OUT OF SCOPE (separately validated & accredited) ────────────────────────┐
  │  Specimen → wet-lab assay → sequencing → alignment/variant-calling → annotation (Nextflow)      │
  └────────────────────────────────────────────────┬────────────────────────────────────────────────┘
                                                   │  annotated VCF, coverage/segment/CNV/APCAD tracks,
                                                   │  repeat/Paraphase/mtDNA results, pedigree metadata
  ┌────────────────────────────────────────────────▼─────────────────────────── CoGA (THIS DEVICE) ─┐
  │  Ingestion → storage (Postgres metadata + ClickHouse variants) → filtering/aggregation →        │
  │  pedigree-aware analysis (trio, NIPT, PGT haplotyping, SV/CNV, repeats, mtDNA, Paraphase) →     │
  │  visualization → semi-automatic ACMG/AMP classification (overridable) → review/curation →       │
  │  the analyst's sign-out: a closed, version-pinned, content-hashed, frozen analysis              │
  └────────────────────────────────────────────────┬────────────────────────────────────────────────┘
                                                   │  the clinical report refers 1:1 to one signed version
                                                   │  of the frozen analysis
  ┌────────────────────────────────── OUT OF SCOPE (the hospital's electronic patient record, EPD) ─┐
  │  Clinical report drafted and medically signed by an authorised signatory                        │
  └─────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Explicitly upstream / not part of CoGA:** base-calling, demultiplexing, alignment,
variant calling, annotation, per-target coverage computation (for monogenic NIPT, CoGA
estimates the fetal fraction itself from the calls and takes no externally supplied value),
imputation/phasing computation (CoGA consumes phased/imputed markers), and the conventional
NIPT's copy number, segmentation, z-scores and fetal-fraction estimates (the laboratory's ccnv
pipeline computes them; CoGA applies its result rule to them), and the copy-number
segmentation of WisecondorX and QDNAseq (CoGA reads gain and loss calls from those segments by
fixed bounds, REQ-DATA-017). The provenance and
versions of these upstream modules are captured per family and frozen into the signed-out
analysis ([clinical-traceability.md](../clinical-traceability.md)).

**Explicitly downstream / not part of CoGA:** drafting the clinical report, its medical
sign-off and its storage, all in the EPD. CoGA does not see the EPD report: it does not check
that the report refers to a signed version, nor that the report says what that version holds.
The reference is written into the report by the person who drafts it.

## 4. Inputs

| Input | Description | Used by |
| --- | --- | --- |
| Annotated VCF (SNV/indel) | Single- or multi-sample, with VEP/ClinVar/gnomAD/dbNSFP/SpliceAI annotations; site QUAL and per-call GT/DP/AF/AD; a single-sample VCF's FILTER and caller metrics (e.g. Mutect2 TLOD, FS) kept with its call. For the mitochondrial app (3.5) this includes the nuclear mito-gene panel from the ONT adaptive-sampling run. For monogenic NIPT, one VCF per sample (cfDNA and paternal) or a joint VCF. | All applications |
| Structural-variant VCF | SV calls | PGT (large SV), rare-disorder |
| Interval tracks | Coverage, segments, copy-number, APCAD (allele fraction), haplotype-lineage, in BED-like form | PGT (aneuploidy/SV/coverage), NIPT (coverage), rare-disorder |
| Per-target coverage table | Per capture target: mean and median depth and the share of its bases covered (the NIPT-M pipeline's `coverage_<sample>.txt`), stored as the sample's target-coverage track | NIPT (coverage QC, the plasma's sex profile, a sample's depth where its VCF has no call) |
| Phased/imputed markers | Per-site phased genotypes for haplotype segregation | PGT |
| Repeat expansions (TRGT), Paraphase, mtDNA results | Per-sample specialized caller outputs; the **complete-mtDNA** call set from ONT adaptive sampling drives the mitochondrial app | Rare-disorder, mitochondrial (3.5) |
| Conventional NIPT copy-number output (ccnv, prenatal mode) | Per maternal plasma: the copy number in 100-kb bins and the segments (log2 ratio, z-score, expected ratio, implied fetal fraction, discordance, origin), stored as the plasma's log2-ratio tracks; the gain and loss calls VCF, stored as its structural variants; the QC file (the fetal-fraction estimates, the fetal sex, the sex-chromosome call, the limits of detection, ccnv's warnings), kept under the sample. The import refuses files that are not one run's result (REQ-CNIPT-001) | Conventional NIPT (3.7) |
| Copy-number VCF (depth-based caller) | Per-sample CNV calls with copy number, confidence intervals and overlapping genes; ingested as reviewable structural variants alongside the alignment-based SV calls | Rare-disorder, PGT |
| mtDNA annotation table | Per-variant heteroplasmy level, coverage, haplogroup assignment and mtDNA population frequency accompanying the chrM call set | Mitochondrial (3.5) |
| Sequencing QC | Per-sample read metrics (length, quality, N50, yield) and per-chromosome depth, plus the location of the pipeline's rendered QC report | All |
| Aligned reads (CRAM/BAM) | Location only — read data is streamed to the browser for visual confirmation and never re-analysed by the device | All |
| Pipeline run record | Tool versions and run parameters of the upstream analysis pipeline, captured per family for report traceability | All |
| Pedigree / family metadata | Roles, parentage, sex, affected/carrier status, ROI, inheritance model, assay tags | All |
| Reference data | Assembly, gene/transcript reference, ClinVar/gnomAD/GenCC/PanelApp/HPO/Monarch, clinical-CNV catalogue, STRchive repeat catalogue, ACMG SF list | All |

## 5. Functional modules

| Module | Function | Reference |
| --- | --- | --- |
| Ingestion | Parse multi-sample VCF and tracks into Postgres/ClickHouse | [data-import.md](../data-import.md) |
| Family-scoped variant query | Filter SNV/SV by gene/panel/frequency/consequence/ROI; trio inheritance via genotype matching | [application-scheme.md](../application-scheme.md) |
| Global Small Variant Explorer | Cross-project variant-centric aggregation with carrier counts, from a carrier summary kept as the families' variants are written; the same variants by gene, by transcript and by cohort frequency against gnomAD | [database.md](../database.md#the-variant-carrier-summary) |
| Variant summary | Per family and member, what each kind of variant data holds; for small variants the genotypes, types, Ti/Tv, consequences and call quality, and for each child with both parents the Mendelian inconsistencies per autosome and callset. No filter, classification or sign-out reads it (REG-15) | In-app user guide (*Structural variants, repeats, Paraphase and mtDNA*) |
| Semi-automatic ACMG/AMP classifier | Pre-position ACMG criteria, server-recompute points/class on save; overridable | In-app reference ([source](../../frontend/src/content/docs/acmg-classification.md)); [acmg-classification.md](../acmg-classification.md) |
| Monogenic-NIPT analysis | Fetal-fraction estimation, cfDNA quality filter, 8-category VAF zygosity classification with fetal-inheritance probabilities (chrX by the fetal sex), de novo triage, the locked diagnostic candidates of the analysis's diagnostic gene panel, inheritance views with the per-gene recessive fetal status and its probabilities, quality checks (the expected fetal reads, paternity, fetal sex, maternal-plasma sample, target coverage), coverage/QC funnels | [monogenic-nipt.md](../monogenic-nipt.md) |
| Conventional-NIPT result | A fixed rule of z-score and fetal-fraction concordance over ccnv's segments and QC, with bounds QA sets in the QC-threshold profile `nipt_conventional` (a provisional value where QA has set none, named on the result): a result per target (each autosome, the sex chromosomes, the segmental CNVs: high risk, inconclusive, low risk, no result, not assessed), each with its reasons, whether the intended purpose claims it and the analyst's assessment beside it; each finding named by its bands and, for a segmental CNV, its genes and known CNV regions; the cNIPT page; the ccnv tracks in the genome and chromosome views with the fetal trisomy and monosomy lines (REQ-CNIPT-001…013) | [conventional-nipt.md](../conventional-nipt.md) |
| PGT haplotype segregation | Pedigree-IBD founder colouring, disease-haplotype inference, derived embryo classification + QC | [haplotype-segregation-analysis.md](../haplotype-segregation-analysis.md) |
| Structural / CNV / aneuploidy review | SV second hit, as a badge and as a compound-het pair with a small variant, and on the SV with every small variant and other SV it pairs with; each sample's segment, copy-number and APCAD tracks, on which the analyst judges an embryo's aneuploidy and large SVs (CoGA gives no aneuploidy or mosaicism verdict, REQ-PGT-008); the gain and loss calls of WisecondorX's and QDNAseq's segments among the SVs (REQ-DATA-017), an embryo's of more than 10 Mb beside its calls (REQ-PGT-015), and there the analyst's conclusion on the embryo (REQ-PGT-017) | [snv-sv-compound-het.md](../snv-sv-compound-het.md) |
| Repeat / Paraphase / mtDNA | Specialized per-data-type views | README |
| Visualization | Whole-genome, per-chromosome, Circos, embedded IGV | README |
| Review & reporting | Per-variant ACMG/tags/notes, phenotype & carrier axes; the family report, which a supervisor signs out as a version-pinned, frozen analysis (§3) | [report-template.md](../report-template.md), [clinical-traceability.md](../clinical-traceability.md) |

## 6. Outputs

- Filtered/prioritized candidate-variant lists with annotations and internal/external frequencies.
- Semi-automatic ACMG/AMP classification (5-class + VUS sub-tier), fully overridable, server-recomputed.
- Application-specific derived calls: NIPT fetal-fraction + per-variant category and fetal-inheritance probabilities, triaged de novo candidates, per-gene recessive fetal status with its probabilities and quality checks; the conventional NIPT's screening result per target, with its reasons, findings and bounds, each target outside the claim (the other autosomes, the segmental CNVs) marked *outside the validated claim*; PGT per-embryo ROI classification with QC; the gain and loss calls of WisecondorX's and QDNAseq's segments, listed as structural variants with the bounds they were made with. For the analyst's aneuploidy and large-SV review, each embryo's segment, copy-number and APCAD tracks (no aneuploidy or mosaicism verdict). The analyst's conclusion on an embryo stands beside its calls as theirs, never as a call of CoGA.
- A **signed-out analysis** (the family report, signed out by a supervisor: the analytical sign-off) with a provenance footer, and an immutable clinical audit trail. Each signed version is frozen and content-hashed, rendered and printed from its frozen record, and downloadable; the live report says when it no longer matches the latest signed version (TF-06 H9). It states the analytical outcome the signer chose, except for a PGT and a conventional NIPT, whose results are per embryo and per target (REQ-TRACE-031), lists the searches the analyst marked for the analysis, with their filters and counts (REQ-TRACE-032), and, for a rare-disease analysis, what the check for ClinVar pathogenic variants found and left out (REQ-TRACE-016). The clinical report is not a CoGA output: it is drafted and medically signed in the EPD and refers 1:1 to a signed version (§3).

**Which outputs are signed.** The sign-out freezes an analysis of the family into one signed record,
which the clinical report in the EPD quotes by its report code (§3; the owner's decision of
2026-10-14; TF-06 H5, H6, H9). A family that holds several analyses (the monogenic and the
conventional NIPT of each of a woman's pregnancies) signs each out on its own: each record freezes
and checks that analysis's data, a NIPT's its own pregnancy's (the owner's decisions of 2026-11-19
and 2026-11-21).

- **Every family's record** holds the reported small variants, structural variants and CNVs
  (each with its classification, criteria, frozen evidence, tags and note, and its description
  as the analyst reviewed it); the annotation, reference and software versions; the
  reference-data releases; the gene-panel versions the analysis's searches applied; the
  repeat-expansion and Paraphase calls with their status; the mtDNA analysis (each sample's depth,
  contamination and QC, the heteroplasmy of the reported variants, the chrM structural variants);
  what each coverage track held;
  the homozygous stretches of each member, what their share says of that member's parents and the
  regions where a child shows one parent's alleles alone, with the provisional limits they were read
  with (REQ-QC-012);
  the evidence drift; the Sample QC; the sequencing QC with its cut-offs; and the import state
  ([clinical-traceability.md](../clinical-traceability.md)).
- **A PGT family's record** also holds the embryo calls (REQ-PGT-005). The backend makes them
  from the stored haplotype blocks at each of the family's indications, and reads each embryo's
  calls together, the worst winning; the family page and the haplotype tracks show the calls it
  serves. The record
  freezes them with each embryo's phasing QC at the ROI and that QC's verdict against
  provisional thresholds, the family's causal variants, which no call reads, and the carrier tests
  the calls rest on (REQ-PGT-016).
- **A monogenic NIPT family's** analysis is signed out from the NIPT report or the report page (of a
  family that holds other analyses too, from the NIPT report).
  Its record also holds the NIPT results as the backend computes them: the fetal-fraction
  estimate; the quality checks with their verdicts; the target coverage; each variant tagged
  for the report, with its category, fetal-inheritance probabilities and, for a de novo
  candidate, its triage; and the recessive fetal status of those variants' genes.
- **A conventional NIPT family's** analysis is signed out from the report page, which shows the
  live cNIPT result above the reported findings. Its record also holds the section `cnipt`: each
  maternal plasma's result as the cNIPT page shows it (each target's verdict, reasons, whether
  the intended purpose claims it and the analyst's assessment; the findings with ccnv's values; the fetal fractions, fetal sex
  and sex-chromosome call; the warnings), the bounds it applied, each QA's or provisional, and its
  inputs (a digest of the kept QC, the number and a digest of the segments read, the segments
  files). The ccnv calls tagged for the report are frozen like any reported CNV.
- **The record of either NIPT** holds what is stated of its pregnancy (the gestational age at sampling,
  the fetuses, the special circumstances) and whether that lies within the validated population, as the
  page and the report show it. It is only shown and holds back no sign-out (REQ-NIPT-022).
- **What the analysis was asked** is in the record of every family: the HPO terms of the members it
  read and the family's indications. Each reported variant names who classified it last.
- **The record holds nothing** of what is known of a variant's gene, no population frequencies or in silico
  predictions beyond those a small variant's classification froze in its evidence snapshot, and
  no NIPT candidate that is not tagged for the report (TF-09b §3).

> No output is an autonomous diagnosis. All outputs are reviewed by a qualified professional
> (TF-01 §4). A supervisor signs out the analysis in CoGA (the analytical sign-off), from the
> report page or, for a monogenic NIPT family, the NIPT report; the clinical report is medically
> signed in the EPD (TF-01 §1).

## 7. Architecture & technology

- **Frontend:** React, TypeScript, Vite, Tailwind.
- **Backend:** FastAPI (Python), SQLAlchemy async, ClickHouse client.
- **Processes:** the API runs as one uvicorn process per backend container. The family-package
  imports run in separate import-worker processes (`python -m app.import_worker`; the
  `import-worker` service of Docker Compose), from the backend's image with its settings. Such
  a process serves nothing and opens no port; each of its workers takes one queued import job
  at a time. The API then runs no import itself (`FAMILY_IMPORT_WORKER_COUNT=0`). Without such
  processes, as in the Cloud Run configuration in `terraform/`, the API runs the import workers
  itself. Postgres carries the claim of a job, its heartbeat, the end of a job whose process
  stopped, and the locks that let one write of a family's variants run at a time, whichever
  process runs it. So the controls of §8 and TF-06 H16 hold across processes
  ([application-scheme.md](../application-scheme.md#import-worker-processes)).
- **Postgres:** authoritative for metadata, users/projects, review state, ACMG blobs, audit logs, repeat/Paraphase results, gene/HPO/panel cache, version manifest, sign-out snapshots.
- **ClickHouse:** authoritative for variant payloads and interval tracks per assembly, plus cross-project genotype aggregates.
- **Filesystem (local folders, a share or a bucket mounted as one):** reference FASTA, and the import packages, read where they lie; the backend serves their BAM/CRAM, signal tracks and QC reports for visualization (access-checked).

The [TF-08 SOUP Register](TF-08-soup-register.md) holds the complete component list, with
versions and the risk classification of third-party components.

## 8. Integrity, reproducibility & traceability features (design elements)

These are product features and also risk controls / GSPR evidence:

- **Per-family annotation/version manifest** and report **provenance footer**.
- **Per-classification evidence snapshot** frozen at classification time; **evidence-drift detection** flags when underlying data changed.
- **Immutable, append-only clinical audit trail** (who classified/tagged/edited/signed, with field-level deltas).
- **Frozen, versioned, SHA-256 content-hashed case sign-out**, the analytical sign-off (by a supervisor) that closes the analysis; the clinical report in the EPD refers 1:1 to a signed version (§3). Amendments create new versions; signed snapshots are never changed.
  - The signer chooses the **analytical outcome**; CoGA proposes none, and asks for a reason when the choice does not fit what is on the report or left off it (REQ-TRACE-031).
  - Sign-out is **refused**, with no override, for a family on an assembly outside the validated set, and while the family's data is being written: an import of it queued or running, or another write holding its variant-write locks (a sign-out shares those locks while it reads its snapshot, TF-06 H16).
  - Sign-out is **blocked**, until the analyst records a reason, by unacknowledged evidence drift, by a failed or unverifiable Sample QC (for a monogenic NIPT, also a failed NIPT quality check; for a conventional NIPT, a maternal plasma without a result or a result that rests on a provisional bound, REQ-CNIPT-011), and by an incomplete import (an import that failed for some datasets, or an import, upload or deletion that did not finish, REQ-TRACE-013), and by a finding whose review is not finished, among them, in a rare-disease analysis, a ClinVar (likely) pathogenic small variant nobody reviewed (REQ-TRACE-016).
- A signed version is **rendered and printed from its frozen record** alone, and says what that record does not hold (REQ-TRACE-007). The live report is labelled as not the signed version and is **checked against the latest signed version**: it says when the two differ. The signed version can be downloaded.
- **Server-side recomputation** of ACMG scores so stored classifications never depend on the browser.

Reference: [clinical-traceability.md](../clinical-traceability.md).

## 9. Configurations / variants

CoGA is one device with per-application configuration (assay tags, gene panels, inheritance
presets), not separate software variants. Configuration items under control: gene-panel
definitions and their source version, ACMG criterion pre-positioning rules, NIPT artifact
lists (per assay/panel; seeded from the assay's cfDNA samples or imported from the NIPT-M
pipeline's recurrent-artefact table), the conventional NIPT rule's bounds (the QC-threshold
profile `nipt_conventional`, each change with its reason in the append-only history),
reference-data releases. **TF-18** governs
configuration management.

## 10. Operating environment & deployment

- Containerized. **Production target: Google Cloud**, deployed with Terraform (owner decision of
  2026-09-29). There is **no production deployment yet**: the configuration in `terraform/` is
  written but never applied. It describes Cloud Run services behind an external
  HTTPS load balancer (TLS 1.2+, Cloud Armor), Cloud SQL, a ClickHouse VM and CMEK-encrypted
  buckets in the configured region (default `europe-west1`). The load balancer is
  **internet-facing** until the go-live switches are on; those switches and the other open
  security items are listed in [TF-13 §3](TF-13-cybersecurity.md).
- **Docker Compose** is for local development and verification, on synthetic data only. The
  databases and the API are bound to the host's loopback; only the web UI is published. The
  import workers run as a service of their own, which publishes no port (§7).
- Authentication: users sign in with their institutional Microsoft account (Microsoft Entra ID /
  Azure AD, through MSAL with the authorization code flow and PKCE); the backend checks the RS256
  access token Entra ID issues for CoGA's API. Where the organisation offers it, users sign in
  through its CAS server instead (such as `login.ugent.be`): the backend checks the service ticket
  with that server and binds the account to the Entra object ID it releases; a first sign-in
  waits for an administrator's approval. One local emergency administrator signs in with a
  password only while `AZURE_ADMIN_OVERRIDE` is on. Without an organisation sign-in (development)
  accounts sign in with a password and an HS256 token ([TF-13 §2](TF-13-cybersecurity.md)). Project-scoped
  RBAC; admin-gated mutations.
- The **device** is not transferred to any other legal entity (Art. 5(5)(a)). Hosting of
  patient data by Google Cloud, the DPIA and the data-processing agreement:
  [TF-14 §1](TF-14-dpia.md).

## 11. Standards & common specifications applied

IVDR Annex I; ISO 14971 (risk); IEC 62304 & IEC 82304-1 (software lifecycle); IEC 62366-1
(usability); IEC 81001-5-1 & MDCG 2019-16 (cybersecurity); EN ISO 15189 (lab QMS, via CMGG
accreditation); GDPR. The full list and the GSPR mapping are in [TF-03](TF-03-gspr-checklist.md).
