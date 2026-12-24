# Annotation and tool provenance

For every analysis of a family, CoGA records which tool and database versions produced its
data: the variant callers (DeepVariant, GATK, Sniffles, Spectre, TRGT, …), the annotation
engine (VEP, snpEff, bcftools) and the reference databases it names (gnomAD, ClinVar,
dbNSFP, SpliceAI, dbSNP, GENCODE, …). The versions are read from the input files at import,
kept per analysis, shown on the filter pages and the report, and frozen into every sign-out of
that analysis.

A result must be traceable to exactly what produced it (IVDR Annex I §16.1; see
[TF-09](regulatory/TF-09-verification-validation.md), "Traceerbaarheid"). This record is the
per-analysis annotation manifest of [clinical-traceability.md](clinical-traceability.md); this
page covers how it is captured.

## What is captured

[`vcf_header_provenance.py`](../backend/app/services/vcf_header_provenance.py) parses the `##`
header lines.

| Input | Captured by | What is read |
| --- | --- | --- |
| Small variants (SNV/indel), package or direct upload | `variant_upload_service.upload_family_small_variant_file` (a monogenic NIPT pair's files one by one); for a long-read package's one VCF per sample read as one callset, `per_sample_small_variants.upload_family_per_sample_small_variant_files` | the VCF header: caller (`##source`, `##DeepVariant_version`, `##GATKCommandLine`, `##SentieonCommandLine`), annotation engine (`##VEP=…` with the gnomAD, ClinVar, dbNSFP, SpliceAI, dbSNP, COSMIC, SIFT, PolyPhen, assembly and GENCODE releases it embeds; `##SnpEffVersion`; `##bcftools_*Version`); and, when the annotation comes as a separate VEP table, that file's `## … version …` lines (`extract_vep_tab_provenance`) |
| Structural variants, from a package (NeedlR, and the `mito` dataset's chrM SV files) or a per-sample upload (Sniffles, Spectre) | `family_package_datasets_structural_variants._import_sv_needlr_dataset`, `family_package_datasets_mito._import_mito_structural_variants`, `structural_variant_upload.upload_structural_variant_file` | the SV caller (`##source=Sniffles2_…`, Spectre, NeedlR) and `##reference`; for NeedlR and an upload also the database releases named in the `##INFO` descriptions (`extract_info_description_provenance`: GENCODE, OMIM, GenCC, gnomAD, GIAB, ClinVar, dbSNP, COSMIC, each tied to a version-shaped token) |
| Repeat expansions (TRGT), family or per sample | `repeat_expansion_pg.ingest_family_trgt_text`, `ingest_trgt_text` | `##trgtVersion`, `##source=TRGT`, `##reference` |
| Copy-number calls (HiFiCNV), from a package's `cnv` dataset | `family_package_datasets_structural_variants._import_cnv_dataset` | each sample's VCF header: `##source=HiFiCNV v…`, recorded as the `cnv caller` |
| The package file's reference genome | `family_package_provenance._record_package_reference`, in the import's dataset loop once the first dataset of the package is imported, so an import that is undone takes it away with its data | the package file's `reference`, the FASTA the pipeline aligned to: recorded as the `assembly` module under the modality `package`, by the FASTA's name as a VCF's `##reference` is read (`reference_name`), with `source='manifest'` |
| The pipeline run record of a long-read or PGT package | `family_package_datasets_qc._import_pipeline_info_dataset` | not a VCF: the Nextflow `software_versions.yaml` (the PGT pipeline's `copgtm_software_mqc_versions.yml`), recorded with `source='manifest'`. It names every tool behind the data, including tools whose outputs carry no version. The run parameters go to `families.metadata["pipeline"]`. |

A version is read only from a line that states one:

- a `##<tool>Version` or `##<tool>_version` line;
- the `Version` field of a structured line: GATK's `##GATKCommandLine…=<…>` (quoted or, as
  GATK 3 writes it, not), Sentieon's `##SentieonCommandLine.…=<…>`, DRAGEN's
  `##DRAGENVersion=<…>`;
- the `##VEP=` line;
- a version that `##source` states apart from the tool's name (below).

A version line gives its first version-shaped word: one that starts with a digit, or with a
`v` and a digit (`1.21+htslib-1.21`, `v1.4.1-0-g68e25e5`, `5.1d` from SnpSift's
`"SnpSift 5.1d (build …)"`). A value without such a word is a version only when it is a single
word with a digit that is not the tool's own name, such as the release tag `r0.8`. A command
line gives no version (`##bcftools_viewCommand=view …`, `##SnpSiftCmd="SnpSift annotate …"`,
`##trgtCommand=trgt genotype …`, the arguments inside GATK's structured line); the tool's
version line does, before or after it.

`##source` names the tool that wrote the file, and a tool's name can end in a digit: `Clair3`,
`GLIMPSE2`, `Mutect2` and `SHAPEIT5` are names, not a tool and its version. The line gives a
version, as written, only where it states one apart from the name:

- after a `_` or `-` in its first word (`Sniffles2_2.2`, `cuteSV-1.0.13`);
- as its second word (`pbsv 2.9.0`, `freeBayes v1.3.6`, `hificnv v1.0.1-4de7d40`,
  `GLIMPSE_phase v2.0.0`).

A later word gives none: in `SHAPEIT5 phase_common 1.1` it is phase_common's own number
(SHAPEIT5 reports it as release 5.1.1), and LoFreq writes its command line there. Nor does a number
glued to the name (`shapeit4.1.3`, which SHAPEIT4 4.2.2 still writes). Further rules:

- Strelka states its version on `##source_version`. It gives the version of the tool
  `##source` names, when the header names one.
- Clair3's `##source=Clair3` and `##clair3_version` make one module, `clair3`; Mutect2's
  `##source=Mutect2` and `##MutectVersion` make one module, `mutect2`.
- A tool that names one of its programs there is that tool: `GLIMPSE_phase` (and GLIMPSE's
  ligate) is `glimpse`, Manta's `GenerateSVCandidates` is `manta`, and `DRAGEN_SNV` is
  `dragen`.

When one header names a tool at several versions (`##bcftools_viewVersion=1.10.2+htslib-1.10.2`
and `##bcftools_normVersion=1.21+htslib-1.21`, two `##SnpEffVersion` lines, gnomAD's exome and
genome releases on one `##VEP=` line), every version is kept, joined with `, ` as the pipeline
run record joins them; a repeated version is listed once.

The parser is best-effort and never raises: an unrecognised header yields less information,
never an error, so capture cannot fail an import.

### The ClinVar release

For small variants CoGA shows and uses one ClinVar: the classification in the ClinVar release CoGA
loads itself (`clinvar_coga`, below; the owner's decision of 2026-11-27). The ClinVar of a callset's
annotation is neither shown nor used. The import reads it, from the ClinVar file the pipeline
annotated the record with (VEP `--custom`'s `ClinVar_CLNSIG`, the `CLNSIG` that bcftools annotate or
vcfanno write), and from VEP's cache (`CLIN_SIG`) only when no such file was annotated
([variant_annotation_parser.py](../backend/app/services/variant_annotation_parser.py)), and compares
the file's with CoGA's copy of the same release ([data-import.md](data-import.md#concordance-at-each-import)).
The manifest records where each came from, in three modules:

- **`clinvar`** is the ClinVar file's release, and only a callset annotated with a ClinVar file has
  one. A ClinVar file is annotated when the header declares one of its fields, as an `##INFO` key or
  a CSQ field (in a VEP table: a column, or a described Extra key). VEP names a `--custom` file only
  in the description of its fields' INFO lines (`… CLNSIG field from [PATH]/clinvar_20261101.vcf.gz`)
  and states no release, so the release is the date in ClinVar's file name (`20261101`). A ClinVar
  version line of its own (`##ClinVarVersion=…`) wins over the name. A file named without a date is
  recorded by its name, with no version: the cache's release never stands in for the file's.
- **`clinvar_vep_cache`** (*ClinVar (VEP cache)*) is the ClinVar release of VEP's cache, from the
  `##VEP=` line (`ClinVar="…"`) or a VEP table's `## ClinVar version …`, with or without a ClinVar
  file. Without one it is the release of the records' classification, named as the cache's.
- **`clinvar_coga`** (*ClinVar (CoGA)*) is the ClinVar release CoGA loaded itself, NCBI's weekly
  VCF for the assembly ([data-import.md](data-import.md#clinvar)): the release every small
  variant's ClinVar is read from. It is a module of the reference layer, under a key of its own, so
  the pipeline's `clinvar` never stands in for it ([below](#the-reference-modules)).

## How it is stored

One row per family and analysis in `family_annotation_manifest`
([04_traceability.sql](../backend/db/schema/postgres/04_traceability.sql)):

| Column | Meaning |
| --- | --- |
| `analysis_type` | the analysis whose import wrote the row: the key of its package record (`short_read_wgs`, `long_read_wgs`, `monogenic_nipt`…), or `unspecified` for a package that named no analysis and for a single-file upload |
| `modules` (JSON) | `{ moduleKey: { version, detail, by_modality } }`, one entry per tool or database |
| `source` | `vcf_header` (from headers), `manifest` (from the package) or `manual` (an admin's replacement through the API) |
| `recorded_by`, `recorded_at` | who or what wrote it, and when |
| `assembly_id` | the family's assembly |

A family sequenced short-read and then long-read WGS of the same DNA keeps a row of each: the
long-read import writes the long-read row and leaves the short-read one as its own import recorded
it. What an analysis's manifest states is its own row laid over the row of no analysis
(`unspecified`: an upload's data, or a package's that named none, is every analysis's): for a
module both name, the analysis's own fields win and the versions per modality are joined. The row
of an analysis the family does not hold (an import that was put back, whose data are gone) states
nothing. An analysis's row an admin replaced is that analysis's whole manifest. A family that
holds no analysis has one manifest, of the row of no analysis.

The parser normalises module keys (`vep`, `deepvariant`, `gnomad`, `clinvar`, …), so versions
from different input files of one analysis merge into its manifest. The variant caller is tagged with its input
(`detail: "snv caller"`, `"sv caller"`, `"repeats caller"`), so a family can list several
callers.

Inputs can cite different releases of one database: the SNV annotation may state GENCODE 49,
the SV annotator GENCODE 45. So each module keeps `by_modality` (for example
`{"snv": "49", "sv": "45"}`) beside a single `version`, the latest write.

## The update rules

All in `merge_vcf_header_provenance`
([annotation_manifest_service.py](../backend/app/services/annotation_manifest_service.py)):

- **An import writes its own analysis's row.** A package's datasets write the row of the
  package's analysis (`DatasetImportJob.analysis`); a single-file upload writes the row of no
  analysis. Another analysis's row is never read or written.
- **A re-import refreshes.** Newly read versions replace the old ones key by key. Modules the
  new input does not mention are kept, so re-importing only the SV file keeps the SNV-derived
  versions. An analysis's manifest always reflects its latest import.
- **The ClinVar modules are replaced whole.** A new `clinvar` or `clinvar_vep_cache` module
  replaces the stored version and detail together, and one without a version drops its
  modality's entry in `by_modality`. Merged field by field, an earlier import's cache release
  would stay beside a ClinVar file named without a date, and read as that file's release.
- **A manual manifest is never overwritten.** Once an admin has replaced an analysis's manifest
  through `PUT /families/{family_id}/annotation-manifest` (`source='manual'`; the request names
  the analysis, `analysis_type`, which a family that holds several must), imports of that
  analysis leave it alone.
- **A failed import's restore keeps it too.** When a failed import is put back, each analysis's
  manifest goes back to what it was before the import, except a manual one, which stays as it is
  (`put_back_imported_manifests`). So a replacement made while the import ran is kept, as the
  clinical audit trail says it was made. The restore does not read what it states: one that an
  admin wrote for the delivery being imported then stays with the data from before that import,
  and later sign-outs freeze it, until an admin replaces it again.
- **An import and a replacement take turns.** Both take the family's manifest lock before
  reading its rows and hold it until they commit, so a replacement cannot land between an
  import's read and write. An import commits after each dataset, so a replacement made while it
  runs waits for the dataset being written at most, not for the import's end. A restore holds the
  lock until the family is put back.
- **It commits with the data.** The write runs in a savepoint inside the import's transaction:
  the provenance is stored exactly when its data is, and a provenance failure cannot roll back
  an import.
- **History lives in the sign-outs and the audit trail.** The table holds only the current
  manifests. Each sign-out freezes a copy of its analysis's into its content-hashed snapshot; each
  replacement goes to the clinical audit trail, naming its analysis, with the manifest it replaced
  ([clinical-traceability.md](clinical-traceability.md)).

The manifest names versions; it does not detect change. That is the job of the
`annotationSetHash` ClickHouse keeps per variant: it changes whenever the variant's annotation
changes, and the drift check compares it with the hash frozen at classification. The hash
proves that something changed; the manifest says which versions are in use.

## The reference modules

Beside the pipeline versions, the manifest lists what CoGA itself loaded. `_platform_modules`
(same service) reads these live at each build of the manifest, so a sign-out freezes the
versions in use at that moment. A module whose data is not loaded (no Monarch release, no HPO
terms, no ClinVar release) is absent from the record; a lookup that failed is recorded as
`unavailable`. The record freezes no list of the modules it could have held.

| Module | What is read |
| --- | --- |
| `assembly` | the family's assembly, with its release date |
| `gene_loci` | the source of the latest gene import for the assembly (GENCODE, or the UCSC table used when GENCODE could not be fetched), with its date |
| `gene_names` | the release of HGNC's complete set the gene names are of, with the file's SHA-256 (`gene_names.loaded_gene_names`): what a typed name, a panel's gene and a region of interest were read by |
| `clinvar_coga` | the assembly's current ClinVar release (`clinvar_releases.current_clinvar_release`): its date, with the file, its SHA-256 and its URL (`2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 3f1c…); https://ftp.ncbi.nlm.nih.gov/…`). Looked up by the assembly's name: when the assembly cannot be read, it is `unavailable` too |
| `monarch` | the loaded Monarch release |
| `hpo` | the release of the latest HPO ontology import, with its release date and the SHA-256 of the ontology file (`2026-02-16; SHA-256 8d6c…`) |
| `gene_penetrance` | the current list of genes known for incomplete penetrance (`gene_penetrance.current_gene_penetrance_list`), which the ranking's segregation weight and the BS2 suggestion read: the day it was stored, with HPO's release and annotation version, PanelApp's read and the list's SHA-256 (`HPO 2026-09-01 (annotations 2026-09-02); PanelApp read 2026-12-01 (32794 gene entries); list SHA-256 cd…`) |

Each lookup runs in its own savepoint, so a failure cannot break the sign-out around it. A
failed lookup is listed as version `unavailable` with the detail `lookup failed`, never left
out. A module with nothing loaded is left out.

No table holds the HPO release. An import writes its release onto every term in the file; a
term that a newer release no longer lists keeps its old release. So the loaded release is the
one on the most recently written term (`get_loaded_hpo_release` in `hpo_service.py`). It is
not the highest release string (an older release can be imported again), nor the latest one
recorded. Each term also keeps the SHA-256 of its source file (`metadata.release_sha256`),
recorded by every import: the startup import (HPO's newest release, or the pinned file as the
backup) and the admin sync. No import takes a file without a `data-version` header. The HPO admin
page and the cached phenotype ranking ([variant-ranking-cache.md](variant-ranking-cache.md)) read
the release the same way.

When the family's pipeline declares a module under the same key (for example `assembly` from a
VCF `##reference` line or the package file's `reference`), the pipeline's value is listed. So
the Reference assembly is the reference layer's (the build, `GRCh38`, with its release date)
only for a family whose inputs name no reference; otherwise it is what they name (the FASTA, or
VEP's `assembly`), per input where they differ (`GRCh38_no_alt.fa (package), hg38_alt_masked.fa
(snv)`).

## Where it is shown

- **Filter pages.** `AnnotationProvenanceSummary.tsx` shows "Annotation versions" at the
  bottom of the small-variant and structural-variant pages: that input's versions, the shared
  reference modules and the source (for example "from VCF headers"). Of a family that holds
  several analyses it shows a line per analysis, named (*Annotation versions — short-read WGS*).
- **Report.** `LiveReportFooter.tsx` shows the full list ("Modules & versions"), a line per
  analysis when the family holds several, with the per-input values where they differ (for
  example `GENCODE 49 (snv), 45 (sv)`); a sign-out of an analysis freezes its list. Each
  analysis's pipeline settings show its own tool versions.
- **API.** `GET /families/{family_id}/annotation-manifest` returns the merged list of each
  analysis the family holds (`analyses`, one of no analysis for a family that holds none).
  `PUT /families/{family_id}/annotation-manifest` lets an admin replace one analysis's, recorded as
  `source='manual'` whatever `source` the request sends.
- **SV evidence.** A CNV classification freezes the versions its SV comes from: those of the
  manifest of the analysis whose package record lists the SV's caller, or of no analysis for an
  uploaded SV (`structural_variant_evidence.read_structural_evidence_versions`).
- **One ClinVar.** A small variant's ClinVar is its classification in CoGA's release, per ALT
  (`VariantOut.clinvar_coga`, `services/clinvar_coga.py`), its own ClinVar fields those of the ALT
  it is shown with (`attach_clinvar_coga`), shown as *ClinVar* without a release
  ([clinvar-knowledgebase-design.md](clinvar-knowledgebase-design.md), B13). A request reads CoGA's
  current release once and serves it with the page (`VariantPage.clinvar_coga_release`), and its
  filters read the same one: a page never reads two releases, even while a newer one is released.
  The *ClinVar status* filter, its exclusion, the P/LP override, the ranking's pathogenicity score,
  the genome track, PP5/BP6, the mtDNA status and the monogenic NIPT read it
  (`clinvar_coga.clinvar_classification`; in SQL `_clinvar_condition`); an allele the release does
  not hold has no ClinVar. The annotation's `clinvar` module is provenance and the concordance's
  key, never a value shown.
- **ClinVar in the trail.** A small-variant classification freezes each ALT's value with its
  release; the drift check compares it with the release current then, and the signed record names
  the release it was signed with ([clinical-traceability.md](clinical-traceability.md#evidence-drift)).
  The annotation's ClinVar is neither frozen nor compared.

## Limitations

- A manual TSV of structural variants has no header. For long-read packages the pipeline run
  record names their tools.
- Paraphase results are JSON, with no header. Their version is recorded only if the package
  declares it.
- Mining free-text `##INFO` descriptions is more fragile than reading a `##VEP=` line, hence
  the allowlist of databases.
- An unknown tool is still captured, under its key as written, so a new caller or annotator
  shows up without a code change.
- `##fileformat`, `##fileDate` and a bare command line (Sniffles' `##command=…`) are read but
  not stored: the manifest keeps only the modules (`HeaderProvenance.as_modules`).
- A tool that a header names only in a command line, with no version line, has no version
  there, and the manifest does not list it from that file. The package's pipeline run record,
  or an admin's replacement, can state it.
- Of several files of one dataset (a per-sample dataset's VCFs), the first file's version of a
  tool is kept (`merge_module_maps`); within one header, every version is.

## Tests

- [test_vcf_header_provenance.py](../backend/tests/test_vcf_header_provenance.py): the
  parsers, with realistic headers for every input, and the merge rules; a version only from a
  line that states one, never from a command line, wherever it stands; from `##source` only a
  version stated apart from the tool's name, never a digit of the name.
- [test_annotation_manifest.py](../backend/tests/test_annotation_manifest.py): the refresh
  rules (a re-import whose header names a tool only in a command line keeps its recorded
  version; a SHAPEIT5 header adds no version beside the pipeline record's), the module list,
  the reference modules with their `unavailable` states, the replacement's audit event and the
  lock both writers take; one manifest per analysis (an import writes its own analysis's row, an
  upload the row of none; each analysis states its own versions over the rows of none; an
  admin's replacement names its analysis and is that analysis's whole manifest).
- [e2e/test_e2e_annotation_manifest_per_analysis.py](../backend/tests/e2e/test_e2e_annotation_manifest_per_analysis.py):
  short-read then long-read WGS of one family; the short-read record keeps its versions and its
  check matches after the long-read import; the long-read record states its own.
- [integration/test_hpo_release_provenance.py](../backend/tests/integration/test_hpo_release_provenance.py):
  the HPO release read from a real database, after a re-import of an older release and after an
  import without one.
- [integration/test_annotation_manifest_integration.py](../backend/tests/integration/test_annotation_manifest_integration.py):
  a replacement on the family's hash chain, an import and a replacement taking turns, and a
  failed import's restore that keeps a replacement made meanwhile, on real Postgres.
- [test_sv_rewrite_keeps_every_call.py](../backend/tests/test_sv_rewrite_keeps_every_call.py):
  a per-sample SV upload records its caller and the releases its `##INFO` lines cite.
- [AnnotationProvenanceSummary.test.tsx](../frontend/src/pages/families/__tests__/AnnotationProvenanceSummary.test.tsx):
  the filter-page summary.

See also [TF-08](regulatory/TF-08-soup-register.md) (the SOUP register) and
[TF-09c](regulatory/TF-09c-e2e-pipeline-verification.md) /
[TF-09d](regulatory/TF-09d-browser-e2e-verification.md) (pipeline and browser verification).
