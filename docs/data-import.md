# Data import

What CoGA loads and in which format: reference data, the gene reference, family packages and
single-file uploads. For admins, bioinformaticians and QA. The step-by-step use of the Package
Import page and the common mistakes are in the in-app guide
([Data import](../frontend/src/content/docs/data-import.md), at `/docs/reference/data-import`).

**For a new family:** check that its assembly has its reference data (section 1), that its
project exists (**Admin → Projects & access**), then import its package (section 3).

A family gets into CoGA in one of two ways:

- **Family builder** (`/family-builder`): a pedigree typed in by hand, metadata only. A member
  not ticked as a carrier is recorded as carrier `unknown`, never `not_carrier`. Its
  request may mark the family as the monogenic NIPT of a pregnancy (`analyses:
  ["monogenic_nipt:ZW1"]`, the page asking the pregnancy ID; the family's child is then recorded
  as the pregnancy's `fetus`) and a sample as the mother's cfDNA (`assay: nipt_cfdna`), nothing else: the keys an import or an audited
  edit writes (the annotation manifest, a sample's sequencing QC, the import state) are refused
  with 400.
- **Package import** (`/package-import`): one package folder, checked, approved and imported
  with all its data in one job.

Who may do what:

- A superuser or administrator imports packages.
- Only an administrator replaces an existing family (a package import with overwrite, a PED
  upload or the family builder), uploads a PED file or a single data file, or loads reference
  data.

All API paths below sit under `/api`. Every setting named here is listed with its default in
[.env.example](../.env.example).

## 1. Reference data

Genes, cytobands and the annotation layers belong to one genome assembly. An empty viewer, or a
gene search that finds nothing, usually means the assembly's reference data is missing.

### What startup loads

Each start fills in what is missing. A table that already holds rows for the assembly is left
alone.

| What | Where it comes from | Settings |
| --- | --- | --- |
| Homo sapiens / GRCh38 | Created if absent | `REFERENCE_BOOTSTRAP_ENABLED` |
| GRCh38 cytobands | UCSC `hg38` download (`cytoBandIdeo`, else `cytoBand`), as published that day, recorded by file name and SHA-256. Without UCSC (unreachable, or no table): the shipped backup `data/ref-data/cytobands/hg38.cytoBandIdeo.txt.gz`, loaded only if its SHA-256 is pinned (`CYTOBAND_BACKUP_FILES`; [README](../data/ref-data/cytobands/README.md)), so the genes still load. Without either, GRCh38 has no cytobands and no genes, and each later start tries again. A GRCh37 (`hg19`) import has its backup too | |
| GRCh38 gene loci | GENCODE GTF (see below); the UCSC gene table if GENCODE fails | `REFERENCE_GENCODE_GTF_URL`, `REFERENCE_GENCODE_REFSEQ_METADATA_URL` |
| T2T-CHM13v2.0 (off by default) | UCSC `hs1` RefSeq GTF. UCSC has no `hs1` cytoband table, so each chromosome gets one band spanning it, from UCSC's chromosome sizes; without UCSC, none | `REFERENCE_BOOTSTRAP_T2T`, `REFERENCE_T2T_GTF_URL` |
| Segmental duplications / LCRs | The ClinGen recurrent-CNV BED in `data/ref-data/`: ClinGen's V2.1 GRCh38 file, unchanged ([checked against ClinGen by SHA-256](../data/ref-data/clinical_cnv_syndromes_hg38_bundle/COGA-PROVENANCE.md)). The file read (the setting's, else the repository's) must be that file byte for byte, SHA-256 `e6a7428f58b0…` (`SEGMENTAL_DUPLICATIONS_PINNED_SHA256`; no setting overrides it). Another file is not loaded: the log names it, both digests and the fix (copy the repository's file there unchanged), and the start goes on without the track. GRCh38 only (below) | `REFERENCE_SEGMENTAL_DUPLICATIONS_PATH`, `REFERENCE_BOOTSTRAP_ASSEMBLY_NAME` |
| Clinical CNV syndromes | Built, not read from a file: for a GRCh37 or GRCh38 assembly without clinical CNVs, a start queues the knowledgebase build in the background, which downloads its sources ([below](#loading-or-replacing-reference-data)) | `REFERENCE_BOOTSTRAP_CLINICAL_CNVS` |
| Monarch associations | For a database without Monarch data: Monarch's newest release, as **Admin → Monarch data** loads it (the gene–disease and disease–phenotype files of `monarch-kg/latest`, both tables in one transaction, refused when the release cannot be read). A failure is logged and the start goes on; the next start or the admin page tries again. No Mendeliome panel is built (a panel is created by an account): build it on the Gene panels page | `REFERENCE_BOOTSTRAP_MONARCH` |
| DGV | For a GRCh37 or GRCh38 assembly without DGV rows: the load of the pinned DGV release, queued in the background, from dgv.tcag.ca, committed only if the whole file matches its SHA-256 ([DGV](#dgv)) | `REFERENCE_BOOTSTRAP_DGV`, `DGV_LOAD_TIMEOUT_SECONDS` |
| ClinVar | For a GRCh37 or GRCh38 assembly without a ClinVar release: the load of ClinVar's newest weekly VCF, queued in the background once ClickHouse is ready, from NCBI, released only if its MD5, its release and its assembly check out and every record is stored ([ClinVar](#clinvar)); with `CLINVAR_WEEKLY_LOAD`, a daily check for a newer release | `REFERENCE_BOOTSTRAP_CLINVAR`, `CLINVAR_WEEKLY_LOAD`, `CLINVAR_SOURCE_URL`, `CLINVAR_LOAD_TIMEOUT_SECONDS` |
| Genes with incomplete penetrance | With `GENE_PENETRANCE_WEEKLY_LOAD`, the check ten minutes after a start loads the list from HPO's newest release and PanelApp when no load has completed in seven days, a new instance's first list included ([Genes with incomplete penetrance](#genes-with-incomplete-penetrance)) | `GENE_PENETRANCE_WEEKLY_LOAD` |
| HPO ontology | HPO's newest release, read from HPO's latest GitHub release and downloaded over HTTPS from the release's versioned PURL; imported only if the file states that release, its SHA-256 kept on the terms. Backup, when HPO cannot be reached, the file is refused or the download is off: `data/ref-data/hpo/hp.obo`, imported only if its SHA-256 is the vendored file's. Another file in place (another release, say) is refused and logged (the file, both digests, the fix), and nothing is imported or downloaded instead. With no file in place, the vendored release is downloaded from its versioned URL, under the same check. The backup's URL and SHA-256 are fixed in code ([how a start loads HPO](../data/ref-data/hpo/README.md#how-a-start-loads-hpo)) | `HPO_BOOTSTRAP_ON_STARTUP`, `HPO_DOWNLOAD_LATEST_ON_STARTUP`, `HPO_ONTOLOGY_PATH` |
| TRGT repeat catalogue | The built-in loci (`repeat_expansion_catalog.py`) and the shipped STRchive release, `data/ref-data/STRchive-loci.json`, both refreshed on every start; any other STRchive file stops the start ([The STRchive release](#the-strchive-release)). A built-in locus carries its STRchive row's thresholds, so a call classifies the same whether its TRID is the gene name or STRchive's locus ID (for ARX and HOXA13 the call's region picks the locus). Not assessed (`not_assessed`), never normal: a call whose TRID no row names, or whose row states no intermediate, premutation or pathogenic threshold (STRchive's MUC1, CEL, POLG and VWA1), except a count inside the benign range such a row states (POLG: exactly 10; VWA1: exactly 2; MUC1 and CEL state none). In a row without a grey zone of its own (27 of STRchive's 82 loci, ABCD3 and PRTS_ARX among them), a count between the benign range and the pathogenic threshold is grey zone (`intermediate`; the owner's decision of 2026-10-27). The repeat page and the genome tracks classify imported calls against the current catalogue | `TRGT_STRCHIVE_LOCI_PATH` |
| First gene reference sync | Queued in the background, as no account, when no gene has been synced yet, with or without the dbNSFP gene file; its other sources (HGNC, ClinGen, GenCC, ClinVar) are each one's current export. Without the file every gene costs one NCBI request (the sync takes hours) and dbNSFP's fields stay empty. A start also queues it once the file is in place while no cached gene was synced with it; after that a sync is the administrator's | `GENE_REFERENCE_BOOTSTRAP_ON_STARTUP`, `GENE_REFERENCE_DBNSFP_GENE_PATH` |

**TRGT's counting units.** TRGT counts the motif across the region its own catalogue gives a
locus, which need not be the stretch the clinical repeat number (and so the catalogue's ranges)
counts. Seen in the public HG002 TRGT output and the laboratory's long-read files:

- FMR1: TRGT counts the CGG copies only, not the AGG interruptions, so an allele of about 31
  triplets reads 29 (1 to 3 below; a premutation of 55 can read 53, in the grey zone).
- HTT: it also counts the CAG after the CAA interruption, so HG002's pure 17-repeat allele
  reads 18.
- POLG: in the TRGT catalogue in use (TRID `CPEO_POLG`, chr15:89333579-89333629, motifs GCT and
  GTT) it counts four flanking GCT copies, so the common 10-repeat allele reads 14 and stays not
  assessed.

Neither the cut-offs nor TRGT's count against the clinical repeat number are validated per locus
(the owner's decision, 2026-11-16). So at every locus the repeat page and the genome tracks mark a
count within 3 repeats of a boundary its classification uses (`services/repeat_count_units.py`);
the mark changes no status.

QA can record a count correction per locus on the admin page **Repeat catalogue**
(`repeat_locus_count_units`, which no start rewrites; [database.md](database.md)): repeats added
to TRGT's count before it is classified (−1 turns TRGT's 18 into 17). It applies at import, on
the repeat page, in the genome tracks and in the signed record, with TRGT's own count shown beside
the corrected one. A correction does not lift the mark. None is recorded in advance, for HTT,
POLG or any other locus; FMR1 has no constant correction (its count is 1 to 3 low, by the number
of AGG interruptions), so it stays at 0.

**Segmental duplications** load only into the assembly `REFERENCE_BOOTSTRAP_ASSEMBLY_NAME` names
(GRCh38), and only if it is GRCh38 by the `grc_build` rule (below), as the shipped file holds
GRCh38 coordinates. For another assembly (T2T-CHM13, GRCh37) the start loads nothing and logs one warning naming the
assembly and the fix: upload that assembly's own file on **Admin → Species & assemblies**.
Without UCSC, startup still creates the empty GRCh38 assembly and carries on.

**Clinical CNVs.** A start builds the clinical CNVs of a GRCh37 or GRCh38 assembly that has none,
in the background ([below](#loading-or-replacing-reference-data)), so a fresh install has none
until that build ends. Build them again with the clinical CNV knowledgebase rebuild (↻ next to
the clinical-CNV count on **Admin → Species & assemblies**; `POST /admin/clinical-cnv-kb/rebuild`),
or upload a file (below). The rebuild fails, says why on that page and leaves the clinical CNVs as
they were when:

- it cannot load the ClinGen dosage curation or the recurrent CNV regions;
- its administrator is no longer an active administrator (deactivated, given another role or
  deleted): it keeps that account by its id and checks it as it starts and again before the load,
  as the build runs for up to two hours before it;
- a ClinGen recurrent CNV file is not the one pinned for the assembly by its SHA-256
  (`CLINGEN_RECURRENT_CNV_SHA256` in `scripts/clinical_cnv_knowledgebase.py`); the error names
  the file, both digests and the fix. GRCh38: ClinGen's V2.1 file, which the repository ships as
  the segmental-duplication file (`e6a7428f58b0…`). GRCh37: ClinGen's V2.1 GRCh37 file,
  downloaded from ftp.clinicalgenome.org on 2026-10-27 with the owner's permission
  (`92f331fe6dd2…`, 16,772 bytes).

Read as published on the day of the rebuild, unpinned: the ClinGen dosage curation, the UCSC
cytobands, ClinVar's variant summary, Orphanet's nomenclature and a DECIPHER map. The build
records each file it read by SHA-256 and size (`recorded_files`; a local file by its name only),
except a file it could not read (an Orphanet download that does not parse, say) and OMIM's API
answers (only with `OMIM_API_KEY`). A build that does not record each file it read, with its
source, URL and full SHA-256, is not loaded. The rebuild's import record names the files as its
release, every digest in full, and the signed analysis record freezes it: first the pinned file
(`ClinGen recurrent CNV V2.1: ClinGen_recurrent_CNV_V2.1-hg38.bed, SHA-256 e6a7428f…`), then
`read as published: ClinGen dosage curation: …, SHA-256 …; UCSC cytobands: cytoBand.txt.gz,
SHA-256 …`.

**Gene loci.** GRCh38 gene loci come from the GENCODE basic annotation, pinned by the release in
`REFERENCE_GENCODE_GTF_URL`; the variant pipeline uses the same annotation, so the coordinates
agree. Each row is one transcript, with its biotype, Ensembl and HGNC identifiers, MANE tags and
RefSeq accessions (from GENCODE's `metadata.RefSeq` file). The import records its release (for
example `gencode v50 (Ensembl 116)`). If GENCODE cannot be fetched, the UCSC gene table is used:
the import result and the log warn, and the import record names the UCSC table. The report's
annotation manifest shows the source as `gene_loci`. For a newer GENCODE release, change both
GENCODE URLs together and re-import the genes with overwrite.

**T2T-CHM13v2.0** is an optional second assembly (`REFERENCE_BOOTSTRAP_T2T=true`), outside the
validated scope (GRCh38 only). It roughly doubles the reference data; the gene page's T2T rows
stay empty until it is on. GENCODE publishes no T2T annotation, so the genes come from UCSC's
RefSeq GTF (labelled `ucsc ncbiRefSeq`): coordinates, but no biotypes, Ensembl identifiers or
MANE tags, and one cytoband per chromosome.

**Assembly names.** The import names T2T as UCSC's description does, `T2T CHM13v2.0` with a space
(`hs1` where the description gives no name); its ClickHouse tables are keyed `T2T_CHM13v2.0`, and
NCBI writes `T2T-CHM13v2.0`. CoGA reads T2T-CHM13v2.0 under all these names, in any case:
`T2T-CHM13`, `T2T CHM13` or `T2T_CHM13`, with or without `v2.0`, and `CHM13v2.0` and `hs1`
(`is_t2t_chm13` in `services/sex_chromosomes.py`; `isT2tChm13` in the frontend's
`lib/reference.ts`). Another CHM13 release (v1.0, v1.1) or telomere-to-telomere genome is not:
`hs1` is v2.0. By this rule IGV opens the `hs1` genome for a T2T family, the gene page links to
UCSC's `hs1`, a gene's loci and a panel's regions list T2T after GRCh38, and a repeat call is
placed by STRchive's T2T coordinates. IGV opens no genome for an assembly it has none for, and
says so.

GRCh38 and GRCh37 follow one rule too, `grc_build` in `services/sex_chromosomes.py` (`grcBuild`
in the frontend), which the PAR lookup uses: GRCh38 or UCSC's hg38, GRCh37 or hg19, in any case,
with or without a patch suffix such as `.p14`. The UCSC import names an assembly `hg38` where
UCSC's description gives no name.

- The gene page links GRCh38 to UCSC's `hg38` and gnomAD v4, and GRCh37 to `hg19` and gnomAD
  v2.1. The variant list's UCSC and gnomAD links and the gene page's hg38 locus read the
  assembly's name, else its version, each as a whole. A name the rules do not read, such as
  `GRCh38_no_alt`, gets no UCSC link, no gnomAD release and no IGV genome.
- A gene's loci, a panel's regions and the panel list's sizes are ordered GRCh38, T2T-CHM13,
  GRCh37, then any other assembly by name (`assembly_display_rank` in
  `services/sex_chromosomes.py`; `compareAssemblyNames` in the frontend); the gene page opens on
  the first that has the gene.
- Wherever a project, a family, a gene or the explorers name an assembly, they show its build
  (`GRCh38`, `GRCh37`) or, for any other assembly, its name, never its version
  (`assemblyDisplayName` in `lib/reference.ts`). A list to choose an assembly from adds the
  version only where two assemblies would read alike. **Admin → Species & assemblies** shows the
  version, as the release of the reference data.
- The version names the release of the reference data CoGA loaded (UCSC's hg38 is `GRCh38.p14`),
  not the reference a family's data was aligned to. A patch adds scaffolds and leaves the
  chromosomes' coordinates as they are; the FASTA the pipeline aligned to (an analysis set, with
  or without ALT contigs, decoys or masked regions) is the family's, named in its annotation
  manifest as its Reference assembly ([annotation-provenance.md](annotation-provenance.md)).
- A package file's `assembly` is checked against its project's by build (`same_assembly` in
  `services/sex_chromosomes.py`).

### Loading or replacing reference data

Admins manage reference data on **Admin → Species & assemblies** (`/reference-data`, which
everyone can view):

- **Add organism / assembly (from UCSC)** (`POST /assemblies/reference-import`) downloads
  cytobands and genes for any UCSC genome: human GRCh38 and T2T genes from their GTFs as above,
  other genomes from a UCSC gene table.
  - For GRCh37 and GRCh38 the import then starts, in the background and as the importing
    administrator, what the assembly does not have yet: the clinical CNV knowledgebase build and
    the load of the pinned DGV release (below). Its result says what it started, or that it waits
    on another rebuild or load.
  - An assembly is its name: CoGA never holds two of one name. A genome whose assembly is already
    there keeps that assembly, its id and everything loaded for it, and takes the version and
    release date UCSC states now (the GRC patch, such as `p14`, also when UCSC has moved to a
    later one). With *overwrite* its cytobands and genes are replaced; without it an assembly that
    holds them is refused (409) and nothing changes. A name that is another species' assembly is
    refused (409).
- **A start** does the same for a GRCh37 or GRCh38 assembly already there, the bootstrap
  assembly (`REFERENCE_BOOTSTRAP_ASSEMBLY_NAME`) first, as no account (`startup-bootstrap`).
  `REFERENCE_BOOTSTRAP_CLINICAL_CNVS` and `REFERENCE_BOOTSTRAP_DGV` (both on by default, under
  `REFERENCE_BOOTSTRAP_ENABLED`) switch each off. One rebuild and one DGV load run at a time, so a
  second assembly's waits for the next start or its button. An assembly that already has the data
  gets nothing new: a newer release is an administrator's step. A GRCh38 that lacks cytobands or
  genes, such as the empty one a first start makes when it cannot reach UCSC (version `hg38`), is
  completed in place and takes the version and release date UCSC states.
- **Add assembly manually** (`POST /assemblies`) makes an empty assembly to upload files into. A
  name that is already there is refused (409), whatever its version.
- **Rebuild** (the ↻ beside *Clin CNVs*) builds the clinical CNV knowledgebase again from ClinGen,
  UCSC, ClinVar, Orphanet and OMIM (`POST /admin/clinical-cnv-kb/rebuild`).
- **Load DGV** (the ↻ beside *DGV*, for an assembly with a pinned release) loads the pinned DGV
  release (`POST /admin/dgv/load`; [DGV](#dgv) below).
- **Upload** (`POST /assemblies/{assembly_id}/reference-upload/{dataset_type}`) loads one file
  into one assembly. If the assembly already holds that dataset, the upload is refused unless
  `overwrite=true`, which replaces it.

Every import and upload is recorded with who ran it, the source, and the release the source
states: a GENCODE import's version and date, a clinical CNV knowledgebase rebuild's files
(above), a DGV load's release, file and SHA-256, and `not stated` for every other import
([database.md](database.md)). They show under "Recent reference activity".

| `dataset_type` | File format |
| --- | --- |
| `cytobands` | Tab-separated: chrom, start, end, band, stain (UCSC cytoband format) |
| `genes` | The 12-column tab-separated transcript file that `scripts/gtf_to_ccds_gene_bed.py` writes (with exon and intron columns) |
| `blacklist` | BED-like: chrom, start, end, label |
| `clinical_cnvs` | UCSC bedDetail-style (at least 11 columns), or a TSV with a header such as the knowledgebase output |
| `segmental_duplications` | BED-like intervals; the ClinGen recurrent-CNV BED is supported |
| `dgv` | The Database of Genomic Variants TSV (variantaccession, chr, start, end, varianttype, variantsubtype, …) |

The full DGV file (about 2 million rows) is too large for the upload: load the pinned release
([DGV](#dgv)), or another DGV file with `scripts/import_dgv.py` inside the backend container
([scripts/README.md](../scripts/README.md)).

### DGV

The DGV track shows the Database of Genomic Variants. It is a display track: no score, filter or
signed record reads it. CoGA loads one DGV release per assembly, pinned in `DGV_PINNED_RELEASES`
(`backend/app/core/config.py`) by URL, size and SHA-256: DGV's *variants* file of
release **2025-12-01**, DGV's newest, for GRCh38 (`GRCh38_hg38_variants_2025-12-01.txt`, 364 MB)
and GRCh37 (`GRCh37_hg19_variants_2025-12-01.txt`, 367 MB). The file states no release of its
own; its name does.

A load (`services/dgv_load_jobs.py`, a row of `dgv_load_jobs`):

- streams the file from dgv.tcag.ca over HTTPS and inserts its rows as they arrive, in one
  transaction that first deletes the assembly's DGV rows;
- commits only once the whole file is read and its size and SHA-256 are the pinned ones. Any other
  file, a failed download or a stopped load commits nothing, and the DGV rows from before stay;
- resumes a download that stalls (DGV's server does) or drops from the byte it reached, up to five
  times;
- skips rows without a chromosome (about 4,300 per file), as the upload and the script do;
- runs and commits, when an administrator started it, only while that account is an active
  administrator.

The Reference page shows the load's progress, and a failed load with its reason. The import
record names the release, the file and its SHA-256.

To move to a new DGV release (a reviewed change): download the release's variants file per
assembly, compute its size and SHA-256 (`shasum -a 256`), check that the parser reads it (the
header, the row count), and update `DGV_PINNED_RELEASES`, this section and the SOUP register
([TF-08](regulatory/TF-08-soup-register.md)). Then load it on the Reference page: an assembly
that already has DGV rows is not reloaded on its own.

### ClinVar

CoGA loads ClinVar itself: one release per assembly from NCBI's weekly VCF. For small variants
that release is the one ClinVar CoGA shows and uses, on every page, filter, ranking, ACMG criterion,
NIPT criterion, export and frozen evidence; the ClinVar of a callset's annotation (the ClinVar file
the pipeline annotated, or VEP's cache) is neither shown nor used, only compared at import
([below](#concordance-at-each-import);
[annotation-provenance.md](annotation-provenance.md#the-clinvar-release)). NCBI publishes a new
file every week, `clinvar_YYYYMMDD.vcf.gz` in the assembly's folder (`vcf_GRCh38/`, `vcf_GRCh37/`
under `CLINVAR_SOURCE_URL`), about 190 MB, with an `.md5` file beside it. There is none for
T2T-CHM13: that assembly has no ClinVar release.

A load (`services/clinvar_load_jobs.py`, a row of `clinvar_load_jobs`):

- finds the newest weekly file the assembly's folder lists. When its release is the current one
  already, the job ends *unchanged* and nothing is downloaded;
- downloads it over HTTPS to a temporary file and refuses it unless its MD5 is the one NCBI's
  `.md5` file states; it computes the file's SHA-256;
- refuses a file whose `##fileDate` is not the date in its name, or whose `##reference` is not
  the assembly;
- stores one row per record in the release's own partition of the ClickHouse table
  `<assembly>/SNV_INDEL/clinvar` ([database.md](database.md#clickhouse)), keyed by the allele in
  its minimal form: the chromosome without `chr` and mtDNA as `M`, the shared suffix of REF and
  ALT taken off, then the shared prefix down to one anchor base. A record without an ALT (`.`),
  with a symbolic ALT or with more than one is skipped and counted by its reason. A variant ClinVar
  classifies only as part of a haplotype or combination (`CLNSIGINCL`, no `CLNSIG`) is stored
  without a classification;
- checks that the partition holds exactly the rows stored, and that the release has no more than
  5 % fewer rows than the current one;
- only then records the release in `reference_dataset_imports` (`dataset_type = 'clinvar'`, with the
  release, the file, its SHA-256 and the URL), which makes it the current release, and adds its
  event to the clinical audit chain `system:clinvar-releases`, in one transaction;
- drops its partition when it fails, is refused or is stopped: nothing of it stays, and the current
  release stays current. The job ends *refused* when one of the checks above refused the file (and
  when the folder lists no weekly file, or a URL is not HTTPS), and *failed* when the load could not
  be completed: NCBI did not answer or answered with an error, the download broke off, the load ran
  past `CLINVAR_LOAD_TIMEOUT_SECONDS`, it was stopped, its requester may no longer run it, or
  another error;
- runs and releases, when an administrator started it, only while that account is an active
  administrator.

ClickHouse keeps the current release and the one before it: a release made current drops the
partition of the release before those two, and each load first drops a partition no recorded
release keeps (one a stopped load left). The Reference page shows both releases, the load's
progress, and a refused or failed load with its reason; **Load newest** starts a load. A start loads the
newest release for a GRCh37 or GRCh38 assembly that has none (`REFERENCE_BOOTSTRAP_CLINVAR`), and so
does adding such an assembly from UCSC.

**The daily check** (`services/clinvar_weekly_load.py`, the owner's decisions B3 and B3b), with
`CLINVAR_WEEKLY_LOAD`, on by default (the owner's decision; `false` leaves a newer release to an
administrator). Whether a weekly release may become current within a procedure validated once,
without each release being a major change, is QA's question V1 of the design. Ten minutes
after a start and then once a day, it looks, for each GRCh37 or GRCh38 assembly CoGA holds that has
a current release, at the newest weekly file NCBI lists. An assembly without a release is left
alone, NCBI not even asked: its first release is a start's (`REFERENCE_BOOTSTRAP_CLINVAR`), an
assembly import's or an administrator's, so with the start's load off (as for the browser
end-to-end run) the check loads nothing. When NCBI's newest release is newer than the current one,
the check runs a load as the requester `clinvar-weekly`, the Reference page's own, whose checks
above decide whether the release becomes current; a new release so comes in within a day of its
publication. A load that does not release its file ends one of two ways, and the Reference page
shows either with its reason while the current release stays current:

- **Refused** (`refused`): the load's checks refused the file. Its MD5 is not the one NCBI
  states, or NCBI's `.md5` states none; it is larger than any ClinVar file; its header names
  another release or assembly; it holds no record; the partition does not hold the rows stored;
  or it has more than 5 % fewer records than the current release. Every active administrator is told by mail
  (`SMTP_HOST`; without it the log says so): the assembly, the release, why, and the release that
  stays current. The check does not load that release again: an administrator loads it once the
  reason is known, or the next week's release comes in. A mail that does not go out (no mail
  server, no active administrator, a mail server or a database that fails) is tried again by each
  later check until one has (`clinvar_load_jobs.mailed_at`), so the administrators are told once.
- **Failed** (`failed`): the load could not be completed. NCBI did not answer or answered with an
  error (a `.md5` it has not published yet, a 5xx while it publishes), the download broke off,
  the load ran past `CLINVAR_LOAD_TIMEOUT_SECONDS`, a restart stopped it (closed as failed once
  its worker has been silent for ten minutes), or another error. No mail goes out, and the next
  day's check loads that release again.

One assembly's check that fails (NCBI does not answer), or its mail, leaves the other's; while
another load runs, the check waits for the next day. The Reference page says whether the check is
on.

#### Concordance at each import

Each callset annotated with ClinVar's VCF checks CoGA's allele matching against the pipeline's
(`services/clinvar_concordance.py`). This comparison is the only use of the annotation's ClinVar:
CoGA neither shows nor uses it. The import writes, on each `entries` row, the allele key of
each ALT in its minimal form (`allele_keys`), and notes, per allele it stores, the classification,
review status and VariationID of the ClinVar file the pipeline annotated it with (VEP's cache's
classification is ClinVar at rsID level, and is not compared). Once a load has stored its file, and
when CoGA keeps the release of that ClinVar file (the date in its name, as the annotation manifest's
`clinvar` module states it; the current release or the one before it), the import reads that
release for the allele keys of the rows the load stored, those that hold a call of a sample of its
file, and compares. Both sides are the load's own alleles: a callset loaded one sample's file at a
time (a monogenic NIPT's plasma and parents, the mtDNA calls of each member) is compared per
sample, on that sample's alleles, never on another sample's that its file does not hold:

- an allele **agrees** when both sides name the same classification terms (as `_status_terms` reads
  them), the same review status and the same VariationID;
- every other allele either side classifies is a **difference**, with its reason: *not in CoGA's
  release* (the pipeline matched an allele CoGA's minimal form does not find: another
  representation, such as a left-aligned indel, or a record of ClinVar's `_papu` file), *not in the
  annotation* (CoGA's release classifies an allele the pipeline did not match), *classification*,
  *review status* or *VariationID*.

The import keeps, with the dataset, the counts and the first 100 differences of each load, named by
its samples (`clinvar_concordances`: one for a dataset loaded whole, one per sample for one loaded a
sample at a time), and the import page shows each under **ClinVar concordance**. A callset whose
ClinVar release CoGA does not keep is recorded *not compared*, with its release, and one that names
none says so. A comparison that fails is recorded as not compared, by the error's kind; it never
fails the import. Its read of Postgres runs in a savepoint of the import's transaction, so one that
fails leaves that transaction usable for the import's next statement.

### Genes with incomplete penetrance

CoGA keeps a list of the genes known for incomplete penetrance (the owner's decisions of
2026-12-01), from two sources:

- **HPO**: every gene HPO's `genes_to_disease.txt` links to a disease that `phenotype.hpoa`
  annotates with *Incomplete penetrance* (HP:0003829), whatever the association type: Mendelian,
  polygenic (as it links a susceptibility gene such as BRCA2) or unknown. Both files are the assets
  of HPO's newest release on GitHub, which do not change once published.
- **PanelApp** (Genomics England): every gene a panel rates green (confidence 3) with penetrance
  *Incomplete*.

Neither source is complete: HPO's release of 2026-09-01 names 152 genes and PanelApp about 100,
and PanelApp rates many genes *Complete* that are not. A gene on neither is not known to be fully
penetrant.

CoGA reads the current list (`services/gene_penetrance.py`) where a small variant's gene matters for
segregation, never as a filter:

- the ranking weighs dominant with incomplete penetrance as dominant in a gene on the list
  ([variant-ranking-cache.md](variant-ranking-cache.md));
- the variant card shows an *Incomplete penetrance* chip, with the diseases and panels that name the gene;
- the ACMG suggestion offers BS2 for review, never applies it, in a gene on the list (and for a variant
  ClinVar classifies with low penetrance);
- the annotation manifest records the current list (`gene_penetrance`), so a signed record names
  the one its analysis read ([annotation-provenance.md](annotation-provenance.md#the-reference-modules)).

A load (`services/gene_penetrance_jobs.py`, a row of `gene_penetrance_load_jobs`):

- looks up HPO's newest release and downloads both files over HTTPS. It refuses them unless the
  annotation file names that release as the ontology it annotates (`#hpo-version`) and states its
  own version (`#version`), and both files have the columns it reads. It computes each file's
  SHA-256;
- reads every PanelApp gene entry over HTTPS, 100 to a page, at most a page a second (PanelApp
  answers about 100 requests a minute), so the read takes about ten minutes. When PanelApp says to
  wait (429 or 503), it waits as long as PanelApp asks, at most two minutes, and asks again, at most
  five times for one page. It refuses the read when the entries read are not as many as PanelApp
  counts (a panel changed during the read) or a page is not PanelApp's list;
- refuses a source that names no gene, or fewer than half the genes it named in the current list
  (as when its format changed);
- stores the genes, each with the diseases and panels that named it, as a new list, the current one
  from then on, when they differ from the current list's (the SHA-256 of the genes as stored, panel
  versions included). Otherwise it ends *unchanged* and stores nothing.

The new list, the job's end and the comparison with the current list are one transaction: a load
that is refused, fails, is stopped or loses its worker stores nothing, and the current list stays.
Each list is kept as it was stored (append-only;
[database.md](database.md#02_referencesql-reference-and-annotation-data)).

**The weekly load**, with `GENE_PENETRANCE_WEEKLY_LOAD`, on by default (the owner's decision;
`false` leaves the load to an administrator). Ten minutes after a start and then once a day, a check
loads the list as `gene-penetrance-weekly` when no load has ended *completed* or *unchanged* in the
past seven days. A new instance so has its first list minutes after its start, and a load that was
refused or failed is tried again the next day; no mail goes out. While another load runs, the check
waits for the next day. On the Reference page, **Genes with incomplete penetrance** (administrators)
shows the current list with what it read of each source and its genes, a running load's progress,
and the newest load when it was refused or failed, with its reason; **Load now** starts a load.

### Updating the HPO ontology

**Admin → HPO terminology** says whether HPO has published a newer release than the loaded one
(`GET /admin/hpo/release-check`, which reads HPO's latest GitHub release, at most every 15 minutes).
The sync (`POST /admin/hpo/sync`) takes the new release from either source:

- **Download an HPO release**: the release's own PURL,
  `https://purl.obolibrary.org/obo/hp/releases/<date>/hp.obo`, which never floats. *Use this
  release* fills in the newest one. Every request, each redirect included, goes over HTTPS, and the
  file must be an OBO file that states the release asked for. Nothing is written to disk.
- **File on the server**: a new `hp.obo` put in `/data/ref-data/hpo/`. The page starts from the
  file the backend is configured to load (`HPO_ONTOLOGY_PATH`), and the sync reads only files
  inside the configured ontology folders.

Either way the sync previews the changes first, and nothing is imported until an administrator
applies it. Apply sends the SHA-256 the preview showed, and the sync imports only those bytes: a
file changed since the preview, or a release HPO serves anew, is refused. A newer release is never
imported on its own: it changes phenotype matching, so it is an administrator's step.

- The release is the one the file states about itself (its `data-version`). The terms keep the
  SHA-256 of the imported bytes (`metadata.release_sha256`), which the admin page, the loaded
  release and every signed record's HPO entry name (the owner's choice of 2026-10-27).
- The page's *Expected release* and *Expected release date* are what the admin expects the file
  to be: the whole release (`hp/releases/2026-02-16`) or its last part (`2026-02-16`). A file
  that states another release, or none, is refused (400) and nothing is imported.
- A start imports HPO only on a database without HPO terms: HPO's newest release, checked the
  same way (the file must state the release; its SHA-256 is kept), without the preview. Its
  backup is the vendored release, and a file in place that is not the vendored one is refused.
  Moving the backup's pin and the vendored file is a code change
  ([data/ref-data/hpo/README.md](../data/ref-data/hpo/README.md#updating-the-backup-controlled-change)).

### The STRchive release

The repeat catalogue is built from one STRchive release: the one shipped as
`data/ref-data/STRchive-loci.json`. That is STRchive release **v2.28.0** (2026-10-08),
`STRCHIVE_PINNED_RELEASE`. The file is byte-identical to the `STRchive-loci-v2.28.0.json`
STRchive published with that release: its SHA-256 is the digest GitHub lists for that release
asset. The file states no release of its own, so its SHA-256 identifies it: `16301ecb0023…`
(82 loci), held in full as `STRCHIVE_PINNED_LOCI_SHA256` in `backend/app/core/config.py`. No
setting overrides the pin, and `.gitattributes` keeps git from changing the file's line endings
in a checkout.

STRchive's thresholds are CoGA's repeat cut-offs, as the release states them (the owner's
decision, 2026-11-16): each locus's benign, intermediate and pathogenic ranges are taken from
the release without a validation of their own per locus, and the built-in loci carry the same
thresholds. CoGA adds one range STRchive does not state, FMR1's premutation (from 55 repeats,
ACMG). A locus's thresholds change only when the pin moves to another release.

The pipeline's TRGT catalogue is the same release's `STRchive-disease-loci-v2.28.0.<assembly>.TRGT.bed`:
its IDs are the TRIDs CoGA looks up, and its motifs the ones whose counts CoGA reads. A call
whose TRID the release does not list reads *not assessed*. An allele's count is the copies TRGT
counts of the locus's motif (STRchive's first pathogenic motif) in every rotation the call
lists: STRchive's TRGT file lists FXN's repeat as both `GAA` and `AAG`, and TRGT can count one
tract partly under each, so CoGA adds them up. A call that lists no rotation of the motif is
read at the row's motif index.

Every start reads the file `TRGT_STRCHIVE_LOCI_PATH` names (`/data/ref-data/STRchive-loci.json`;
on Cloud Run, the reference-data bucket mounted there), or the repository's copy when that file
does not exist.

- If the file read is not the shipped release byte for byte, or there is no file at all, the
  backend does not start. It writes nothing, and logs one error naming the file, both SHA-256
  digests and the fix: copy the repository's `data/ref-data/STRchive-loci.json` there unchanged.
- An identical copy is accepted wherever it lies; a copy with the same loci in other text (written
  out again by another tool) is not.
- A start removes the STRchive rows of `repeat_loci` that the shipped release does not list (the
  loci of a release pinned before, say), so no TRID can find their thresholds.

A TRGT call's TRID chooses the catalogue row that classifies it: STRchive's locus ID
(`PRTS_ARX`), another identifier STRchive records for the locus (STRipy's `ARX_2`), or the gene's
name. A gene with several STRchive loci has a repeat tract per locus, each with its own
thresholds: ARX (`EIEE1_ARX`, `PRTS_ARX`) and HOXA13 (`HFG_HOXA13-I`, `-II`, `-III`). Its name
picks the locus whose STRchive coordinates on the family's assembly (GRCh38, GRCh37 or
T2T-CHM13) overlap the call's region. A region that overlaps none of them or more than one, or
an assembly STRchive gives no coordinates on, leaves the call without thresholds: it reads *not
assessed*, never another tract's status, and the call's note on the repeat page says why. Any
other name several STRchive loci share, such as a tag, is resolved the same way.

Moving to another STRchive release is a reviewed change, made in one pull request:

1. replace `data/ref-data/STRchive-loci.json` with the new release's file, byte for byte as
   published, and check its SHA-256 against the digest the release lists for it;
2. set `STRCHIVE_PINNED_LOCI_SHA256` to its digest (`shasum -a 256`) and
   `STRCHIVE_PINNED_RELEASE` to the release, and give both here and in TF-08;
3. give the built-in loci the new release's thresholds
   (`test_repeat_thresholds_follow_strchive.py` fails until they agree);
4. update the expected loci of the repeat tests.

A deployment then needs the new file in its reference data before the new version starts, or
the new version does not start. From the release candidate on, the change is also recorded in
`CHANGELOG.md` and TF-18 §8.

## 2. Gene reference sync

The gene reference is the cached information per human gene (`gene_info`): names and
identifiers, disease links, dosage, constraint, expression and more. An admin refreshes it from
**Admin → Species & assemblies** (↻ next to the gene count) or the gene reference page
(`/admin/reference/gene-reference`; `POST /admin/gene-reference/refresh-all`).

- The refresh runs as a job that keeps the requesting administrator's account by its id. A worker
  runs it only while that account is an active administrator: deactivated, given another role or
  deleted by then, the job ends failed, says why and writes no gene record, also when it is taken
  up again after its worker stopped. The refresh a start queues on an empty cache
  (`startup-bootstrap`) belongs to no account, and runs.
- HGNC decides which human genes exist: the sync takes the HGNC complete set as its gene list. A
  symbol HGNC renamed moves onto the current symbol and keeps its locus. A gene HGNC knows but the
  assembly does not place still gets a record, without coordinates. A historic symbol claimed by
  two genes is dropped, not guessed.
- A whole sync also stores HGNC's names of every gene (*Gene names*, below).

Every source below is consulted for every gene:

| Source | Contributes |
| --- | --- |
| HGNC complete set | identity: HGNC ID, current, previous and alias symbols, Ensembl, Entrez, RefSeq, CCDS, UniProt and MANE ids, locus group, band |
| dbNSFP gene file (`GENE_REFERENCE_DBNSFP_GENE_PATH`) | constraint metrics, HPO/GO/pathway terms, OMIM/Orphanet/GenCC disease context, model organisms, tissue expression |
| ClinGen gene validity and dosage | gene-disease validity, haploinsufficiency and triplosensitivity |
| GenCC | submitted gene-disease assertions and their classifications |
| ClinVar `gene_condition_source_id` | gene-disease relationships and OMIM disease links |
| ACMG SF list (`data/ref-data/acmg-sf/`, shipped with CoGA) | whether the gene is on the ACMG secondary-findings list, with the phenotype, category, inheritance, variants to report and footnotes the list gives it |
| NCBI Gene (one lookup per gene) | a gene summary for genes that are not in dbNSFP |

### Gene names

HGNC renames genes, and papers, requests, panels and older annotations keep the earlier names. A
whole sync therefore stores the names HGNC publishes of every gene in `gene_names`: its present
symbol, the symbols it had before and its aliases. They are written in one transaction, from the
same file as the rest of the sync; a download that failed leaves the names as they are, and a sync of
part of the genes does not touch them. The sync a new instance queues at its first start loads them.
The gene reference page shows the release they are of, or that they are not loaded, and so does the
annotation manifest (`gene_names`).

One rule reads a name, wherever it is typed or uploaded (`services/gene_names.py`):

1. a present symbol always means its own gene, also when another gene had it or has it as an alias
   (AGT is AGT, never AGXT);
2. a former symbol or an alias of exactly one gene means that gene (GBA is GBA1);
3. a former symbol or an alias of several genes means each of them (MLL2 is KMT2D and KMT2B);
4. any other name is no gene's, and is searched as typed only.

Capitals never matter. A name only the gene reference holds (a clone's symbol, an Ensembl gene ID, a
transcript where one can be entered) is looked up as it is written. The names of other registers
(NCBI's, dbNSFP's) do not count.

| Where a name is given | What CoGA does with it |
| --- | --- |
| A gene search (small variants, SVs, the Variant Explorer, the monogenic NIPT list and coverage) | Looks for the typed name, the present symbol, the Ensembl gene ID and the former symbols the gene alone had, so it finds a variant whichever symbol its annotation has. A name of several genes searches each of them. The page says above the list what was read, and says so of a name no gene has |
| A gene to leave out | As for a search, but a name of several genes leaves none of them out, and the page says so |
| The gene page and the jump box of the chromosome view | Opens the gene, or lists the genes of the name to choose from |
| A gene panel made or edited by hand | Keeps the present symbol; the version records the name given. A name of several genes is refused: the page asks which gene is meant |
| A PanelApp import and the Mendeliome | The same, but a name of several genes is kept as given, without coordinates, and listed in the message |
| A region of interest | Only the present symbol, an identifier or a region sets one, and never the region of another gene that had the symbol in an older gene reference. Any other name is refused with the symbol to enter; a package that names one imports without the region, with a warning |

A saved panel does not change when HGNC renames a gene. Its filter, the gene coverage, the panels
shown at a gene, the *Carrier couple* page, and the alleles that sign-out and *Newly pathogenic in
ClinVar* check match each of its genes by the present and the former symbols (`matching_names`), and
*Newly linked genes* compares the genes, not the names. A present symbol the loaded gene reference does
not have yet is found there by the gene's Ensembl gene ID or a former symbol.

While the names are not loaded, every name is looked up as it is written, and the page says that a
former name could not be checked.

### What each gene stores

Each gene stores a status per source:

- `success`: the source had a record;
- `missing`: asked, it had nothing;
- `not_consulted`: never asked, so it says nothing about the source;
- `error`: the download or parse failed.

Each status also records which release answered: `release` (the version the file states, if
any), `release_detail.checksum` (the sha256 of the parsed bytes), `release_detail.size_bytes` and
`fetched_at`. The checksum always exists, so two caches have the same provenance exactly when
their checksums match. The admin page flags a source whose cached genes came from more than one
release (a partial refresh); a full sync fixes it.

**dbNSFP.** The pinned release is **dbNSFP 5.4** (August 2026, GENCODE 50 / Ensembl 116). The
gene table ships inside the full dbNSFP archive from <https://www.dbnsfp.org/download>
(registration required); place its gene file at the configured path, renamed to
`dbNSFP5.4_gene.gz`.

- Until the file is in place, dbNSFP reports `missing` for every gene and the other sources still
  answer: a new instance syncs its genes without it. The first start that finds the file while no
  cached gene was synced with it queues a sync that adds it.
- Its checksum is taken over the file as it sits on disk, so `sha256sum` on the deployed file
  reproduces it.
- Columns are read by header name, so new or reordered dbNSFP gene columns are safe; a renamed or
  removed column silently empties that field.
- To move to a newer release: put the new gene file next to (or over) the old one, update
  `GENE_REFERENCE_DBNSFP_GENE_PATH` and the defaults that name the file, and run a gene reference
  sync. Cached `gene_info` rows are **not** refreshed automatically: they keep the values of the
  release they were synced with.

**The ACMG SF list** is **ACMG SF v3.3** (*Genet Med* 2025), vendored as
`data/ref-data/acmg-sf/acmg-sf-genes.json`. Its [README](../data/ref-data/acmg-sf/README.md)
names the publication, how the list was transcribed and checked, and how to update it.

- There is no setting: the backend reads `data/ref-data/acmg-sf/` (`/data/ref-data/acmg-sf/` in
  the containers, so a Cloud Run deployment needs it in its reference-data bucket).
- Every sync reads the whole list. A gene on it gets `success` and its entry, any other gene
  `missing`, both with the release `v3.3` and the file's checksum. Genes are matched by HGNC ID,
  so a gene HGNC renamed since publication still matches.
- A list file that is missing, unreadable or not whole (no version; a gene without its symbol,
  HGNC ID, phenotype or category; a gene listed twice; a gene count other than the one it states)
  is refused: every gene gets `error`, and the gene page says the list could not be read, never
  that a gene is not on it.
- For a gene without a status for the list, the gene page says it was not checked; a full sync
  fills it in.
- The list is shown on the gene page only: no filter, ranking or report reads it.

## 3. Package import

### Where packages live

Terms used below:

| Term | Meaning |
| --- | --- |
| Package folder | One family's pipeline output, in one folder ([layouts](#4-package-layout-and-manifest)). |
| Package file | `coga-package.json`, which a pipeline writes into the package folder: who is in the family, which datasets the import reads, and every file ([coga-package.md](coga-package.md)). |
| Delivery | A package folder as CoGA checks and records it before its import: delivered into a watched import folder, or added by hand. A person approves or refuses each one. |
| Discover | CoGA's draft of a folder's members and datasets from its PED, its per-sample folders and its file names (`discover_family_package_manifest` in `family_package_discovery.py`). |
| Manifest | What the import reads: made by CoGA from the delivery's package and kept in CoGA ([below](#a-manifest-kept-in-coga)). |
| Fingerprint | A SHA-256 over the folder's entries (names, sizes, modification times) that tells CoGA the folder changed ([below](#a-package-that-changes-after-it-was-checked)). |

`FAMILY_IMPORT_ROOTS` lists the local folders Package Import may read (comma-separated or a JSON
list). The default is `/data/families`, which Docker Compose mounts from `./data`:

```env
FAMILY_IMPORT_ROOTS=/data/families
```

- A path outside these roots is refused (`package_folder_not_allowed`), and so is a path that
  cannot be followed: one through a symlink loop, or starting with `~` for a home folder the
  server does not have.
- Only local folders are read. A bucket is read through a folder it is mounted on, named in
  `FAMILY_IMPORT_ROOTS` like any other: on Google Cloud, the PHI bucket's `imports/` folder is
  mounted read-only at `/data/imports`
  ([deployment-gcp.md](deployment-gcp.md#11-import-packages-and-reference-data)). An entry with a
  scheme (`gs://`, `s3://`) stops the backend at start.
- CoGA writes nothing into a package folder, so a share or bucket mounted read-only serves as it
  is: the import reads the manifest CoGA keeps ([below](#a-manifest-kept-in-coga)).
- A package reaches an import only as a delivery ([below](#watched-import-folders)).

### The import job

The Package Import page shows:

- **Deliveries** ([below](#watched-import-folders)), where a package is checked, corrected and
  approved;
- **Recent family imports**, the import jobs an approval queued, the latest 10 first (**Show
  all** lists up to 100, the most the job history returns, in a list that scrolls): each one's
  status, its progress while it runs (each dataset's share read and the time left), and on
  **View** its report: the datasets, validation errors and warnings, the log, the SHA-256 of the
  manifest CoGA kept, the package fingerprint, and a link to the imported family.

**Add a folder by hand** lists the folders that can be added (`GET /family-imports/packages`,
[family_package_source.py](../backend/app/services/family_package_source.py)): those directly in an
import root or in a project folder in it (`<root>/<project>/<package>`; choosing one fills in the
project of that name) that hold a `*.ped` file, at their top or in their `ped/` folder, or the
long-read pipeline's per-sample layout, and no `coga-package.json` of their own (a pipeline
delivers that one through a watched folder).

- Discover reads only the PED at the top: a folder whose only PED is the PGT pipeline's in `ped/`
  is listed, and its delivery says the family's PED is missing (`ped_file_missing`).
- Nothing is read in a folder the import would refuse: a package folder that is a symlink leading
  out of the roots, or one that loops (`_listed_package_folder` checks each folder with the
  import's own folder guard before looking into it). A symlink that stays under the roots is
  followed, and its target listed.
- A package's `ped/` or long-read folder that is a symlink is followed wherever it leads; Discover
  and validation report it ([A package folder that is a symbolic link](#4-package-layout-and-manifest)).
- A typed path to a folder the list leaves out is refused with the reason.

**Imported folders.** A package folder stays on the share after its import: CoGA never moves it,
and serves the alignments and the QC report from it. The list gives each folder the families one
of whose package records names it as the folder they were imported from
(`families.metadata.package_imports[<analysis>].folder_path`, with or without its closing `/`; a
family imported for two analyses from two folders is listed under both), with when their last
import from it registered them and whether that import did not complete or still runs (the
family is flagged import-incomplete, or carries an import's unfinished mark). The form marks a
folder:

| Mark | When | Listed |
| --- | --- | --- |
| *imported* | its families were all imported completely, and its latest import was not undone | only with **Show imported folders** ticked |
| *import incomplete* | an import from it did not complete | always |
| *import undone* | its latest import was undone because the package changed while it was read (`changed_during_import`), whatever families were imported from it before | always |

Add an imported folder again only to add or replace data, with update or overwrite. The list
reads the families' records, not the folders: a folder whose family is deleted is not marked.

The API behind the page. Each call needs the session of a signed-in superuser or administrator:
CoGA has no credential for a program ([security-posture.md](security-posture.md), section 1), so
a pipeline delivers through the watched folder and a person decides here.

| Call | Does |
| --- | --- |
| `GET /family-imports/packages` | lists the folders under `FAMILY_IMPORT_ROOTS` that can be added by hand, each with the families imported from it (`imported_families`: `family_id`, `registered_at`, `import_incomplete`) and whether its latest import was undone because the package changed (`changed_during_import`) |
| `GET /family-imports/deliveries` | lists the packages pipelines delivered into the watched import folders, with their state ([below](#watched-import-folders)) |
| `POST /family-imports/deliveries` | adds a package folder to the deliveries by hand: CoGA makes its package from the folder (`folder_path`, `project_id`, `analysis_type`, `pregnancy_id`, `family_id`; [below](#adding-a-folder-by-hand)) |
| `GET /family-imports/deliveries/{id}/package` | a delivery's package as its import would read it now, the pipeline's file, what CoGA proposed, and every correction ([below](#correcting-a-delivery)) |
| `POST /family-imports/deliveries/{id}/revisions` | corrects a delivery's package before it is approved (`revision`, `reason`, `changes`) |
| `POST /family-imports/deliveries/{id}/approve` | queues the import, or a dry run, of a delivery that is ready or whose family exists (`revision`, `dry_run`, `conflict_mode`, `acknowledge_warnings`) |
| `POST /family-imports/deliveries/{id}/refuse` | refuses an open delivery, with a `reason` |
| `POST /family-imports/deliveries/{id}/archive` | confirms an imported delivery's gone package folder as deliberately gone (archived), with a `reason` ([below](#after-the-import-a-package-folder-that-changes)) |
| `GET /family-imports` | the latest jobs as summaries (at most 100): status, family, timestamps, requester, and a running job's dataset with its progress; no log or dataset reports |
| `GET /family-imports/{job_id}` | one job in full: status, logs, validation errors and warnings, and a summary per dataset |

#### A manifest kept in CoGA

Every import reads the manifest CoGA keeps: the one an approved delivery's package makes
(`coga_package_manifest.package_manifest`), its members under `family.add_members`, never a file
in the package folder. So a share mounted read-only, or a folder whose permissions refuse the
backend's user, imports as any other.

- The job keeps the manifest in `family_import_jobs.manifest_text` and its SHA-256 in
  `manifest_sha256`, which the job's record shows. A worker that takes the job up, also again
  after its worker stopped, reads the kept text.
- Its paths are relative to the package folder, under the same guards: a path out of the folder
  is refused. A manifest file in the folder is just another file: no import reads it.
- Its members, under `family.add_members`, are the pedigree the import reads: no PED is read, and
  a manifest that names one (`ped`) is refused (`manifest_names_a_ped`).
- The validation report names the manifest read in its metadata: `manifest_source` (`coga`) and
  `manifest_sha256`. The family's package record of the package's analysis
  (`families.metadata.package_imports[<analysis>]`) keeps both, and the family's raw files hold a
  managed copy of it, as dataset `manifest`, for download and **Verify**
  ([database.md](database.md)).

#### A package that changes after it was checked

A package folder is a pipeline's output on a share other hosts write, and an import is
validated, queued and run at different moments. The package's **fingerprint** tells CoGA that the
folder changed in between, without reading the files' content: a SHA-256 over each entry of the
folder at any depth (a file's path, size and modification time in nanoseconds; a symbolic link's
path and target, not followed), and over the manifest CoGA keeps for the import, if any. Files a
file browser writes and no import reads (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `._*`) are left
out, and an empty folder adds nothing.

- **Validation** takes it before reading the folder and reports it (`package_fingerprint`). A
  folder of more than 100,000 entries (`package_folder_too_large`, most likely an import folder
  named by mistake) or that cannot be listed (`package_folder_unreadable`) is refused before
  anything in it is read.
- **A delivery** keeps the fingerprint its check read the folder with; its approval is refused
  (409) when the folder's differs now ([below](#watched-import-folders)).
- **The job** keeps the fingerprint of the folder as it is queued
  (`family_import_jobs.package_fingerprint`, shown with the job). As the job starts, its
  validation takes it again: when it differs, the job ends `failed` with
  `package_changed_since_queued`, having written nothing. The job's log names the fingerprint the
  import read the folder with.
- **During the import**, after each dataset and once more after the last, the import takes it
  again. When it differs from the validation's, or the folder can no longer be read, what the
  import read may be partly the package as it was and partly as it is now: the import stops and is
  **undone** (the owner's decision of 2026-11-05).
  - Every dataset it wrote, or had still to run, counts as failed (one an update skipped wrote
    nothing and stays skipped).
  - A family it created is removed with everything of it, the managed copy of a kept manifest
    included.
  - An existing family's datasets are put back from the snapshot taken before the datasets (for an
    update as for an overwrite, whenever the package has a fingerprint), and so is what the
    registration wrote (`put_back_family_package_record`): the package record of the package's
    analysis (the record it replaced, or none), the family's analysis types, the keys it wrote of
    each sample (its assays, its capture panels, its manifest entry and its package records, as
    the record keeps them in `previous_samples`), and the raw-file rows of the package folder when
    no record names that folder any more, with the copy of the manifest CoGA kept for the job. The
    records of the family's other analyses stay as they are. The pedigree the registration changed
    stays, as for any failed overwrite, each change on the family's clinical audit trail, and so
    does an annotation manifest an admin replaced (**A failed dataset**, below). Where the family
    cannot be put back, it is flagged import-incomplete.
  - The job ends `failed` with `package_changed_during_import`, and the package list flags the
    folder (above): import it again once it is complete, dry run first.
- **The family's package record** of the package's analysis keeps the fingerprint it was imported
  with (`families.metadata.package_imports[<analysis>].package_fingerprint`).
- **After the import of a delivery**, the watcher follows its folder by the same fingerprint, read
  with the folder's own manifest: a folder that changes, or goes, is shown on the family's pages
  and warned of at sign-out ([below](#after-the-import-a-package-folder-that-changes)).

`conflict_mode` decides what happens when the family or its samples already exist:

- `cancel` (default): the import fails (`existing_family_or_samples`). A dry run only warns.
- `update`: import into the existing family, and skip each dataset that already has data as
  stored (small variants, structural variants and tracks in ClickHouse; repeats and Paraphase
  results in Postgres), not Postgres's record of a track (`sample_interval_track_sources`), which
  a failed overwrite's restore can leave behind its rows.
  - Track datasets and Paraphase are skipped per sample (the HiFiCNV tracks of `cnv` per track,
    its calls whole); the message names what was skipped. A dataset skipped whole ends `skipped`,
    not `imported`.
  - The SNV family VCF is skipped when the family holds small variants of the callset the file
    holds, which the message names ([below](#the-small-variant-callset-an-import-records)).
    Imputed genotypes and the `haplotypes` dataset are also skipped when the family holds
    haplotype blocks made from imputed genotypes, since the loader writes both.
  - A track dataset reads only its own source's track
    ([Where each dataset lands](#where-each-dataset-lands)): a coverage BED is imported though the
    sample holds WisecondorX bins, an APCAD though it holds HiFiCNV's minor allele fraction.
- `overwrite` (an administrator's; a superuser may run it as a dry run): import into the existing
  family, and replace each imported dataset.

#### The existing family's members

The package's members are the pedigree an import reads. It is compared with the family as CoGA
holds it (each member, its sex and its parents).

A family that holds only the package's analysis, or no package's yet, takes the package as its
pedigree:

- `update` adds the members the family lacks, with the links the package gives them, and changes
  no member the family holds (its tissue included). A package that does (another sex, other parents), or that lacks one
  of the family's members, is refused: the delivery's check says so
  (`package_members_differ_from_family`), and its approval with `update` is refused (400), as is
  the import itself. A package that only adds members warns of it (`package_adds_members`).
- `overwrite` makes the package's members the family's pedigree: a member the family lacks is
  added (one it held before is made active again), each member it holds takes the package's sex,
  role and statuses (and its tissue, where the package names one), one the package lacks is made inactive (its stored data stays, as for a
  structure edit), and the family's links are the package's. The family's PED text is the
  package's.

A family may hold several analyses, each from a package of its own (the monogenic and the
conventional NIPT of each of a woman's pregnancies; short-read and then long-read WGS of the same
DNA), each with its package record (`families.metadata.package_imports`, keyed by the analysis's
key: the package's `analysis_type`, a NIPT's with its `pregnancy_id`, `monogenic_nipt:ZW1`).
An import of one of them must not change another's members behind its back (the owner's decision
of 2026-11-20). So when the family holds a package record of another analysis:

- **Members.** The import keeps every active member of the family but those only its own
  analysis's record lists (its `members`): the other packages' members, and those added or
  renamed in the members editor, whom no record lists. None of them is missing: a conventional
  NIPT package that lists only the maternal plasma updates a family that holds the monogenic
  NIPT's trio. An overwrite makes inactive only a member the package lacks that only its own
  analysis's record listed.
- **Values.** A member the family holds keeps every value it knows: its sex, its parents, its
  role, its clinical and carrier status, carrier type and evidence, and its links. The package
  fills a value the family does not know (a sex, a parent, a status), and the delivery's check
  warns of it (`package_fills_member_values`). It adds the members the family lacks, with their
  links, and the links the family lacks, but never a second father or mother of a child.
- **A value stated otherwise.** A package that gives a member the family holds a known value
  other than the family's known one is refused, with `update` and with `overwrite`, before
  anything of the family is written. The message names the member and both values, such as
  *The package gives members of family 'F' values other than those CoGA holds: PLASMA1's clinical
  status is affected in the package, unaffected in CoGA.* The delivery's check says so
  (`package_member_values_conflict`), and no choice approves it: correct the package
  (**Correct…**), or the member in the family's members editor, whose change is a structure
  version on the family's clinical audit trail.
- **The PED text.** The family's PED text stays its own: the package lists its own analysis's
  members only.

A package that leaves a value unknown (a PED phenotype `0` or `-9`, no carrier column, a parent
`0`) changes nothing of the member: the long-read package that gives no phenotypes keeps the
short-read analysis's affected proband affected.

Either change is made through the family-structure service once the import has marked the
family, before its datasets: the next structure version, a pedigree change on the family's
clinical audit trail made by the package import, and the family's analyses marked stale. A change
the family cannot take (a structure changed since the import read it, a new member's sample ID
held by another family) refuses the import before its first dataset. The changed pedigree stays
when a dataset then fails or the import is undone; the restore puts back the datasets.

**Two samples of one person.** A package may link a member to a sample of another analysis's
package (`same_individual_as`: a conventional NIPT's plasma under another sample ID than the
monogenic NIPT's plasma of the same pregnancy). The family must then hold that sample as an active
member, its ID written as the family holds it (case included). Otherwise the delivery needs
attention (`package_same_individual_outside`) and the import is refused before anything is
written: *The package links PLASMA1 to one of its members as the same individual, but family 'F'
does not hold that sample: import the package that lists it first, or link the samples in the
family's members editor once both are in the family.* The delivery is checked again when the
family changes, so the import of the package that lists the sample clears it.

- A package that makes a new family has its same-individual links checked as a structure edit
  checks them: the samples of one person agree on sex, clinical and carrier status and parents
  ([family-member-management.md](family-member-management.md#rules-checked-on-every-change)).
- In a PGT family, two samples of one parent of the embryos, or of one child of the couple, are linked
  before the phased genotypes are imported. A link made or removed later outdates the haplotype blocks
  ([haplotype-segregation-analysis.md](haplotype-segregation-analysis.md), *Outdated blocks*) when it
  changes which sample of a parent they are read from, which children in the file are the couple's (one
  recorded under the parent's other sample), or which samples are one child. No embryo is then called until the phased VCF is uploaded again with `overwrite=true` ([single-file uploads](#6-single-file-uploads)): a package's
  `update` skips haplotypes the family already holds, and its `overwrite` makes the package's links
  the family's.
- `update` adds the package's links that name a member it adds, and keeps the family's. A link
  the package names between two samples the family holds already, which the family does not
  link, is not made: the delivery's check and the import warn of it
  (`package_same_individual_not_made`).
- `overwrite` makes the package's links the family's, a link between two samples it holds
  already included (also when no member differs). It keeps a same-individual link of the family
  that joins a member of another analysis's package to one this package lists, also when the
  package does not name it: the link is no more this package's than the other's. The package's
  link and the family's of one pair are one link, whatever made each; a parent whom one names as
  the father and the other as the mother is refused. A link to a member the
  overwrite makes inactive is refused before anything is written
  (`package_same_individual_outside`): with another analysis held, a member the package lacks
  that only its own analysis's record listed (a member added by hand, whom no record lists,
  stays and may be linked); without one, any member the package lacks.
- With another analysis held, `update` and `overwrite` keep each link of the family between the
  members that stay.
- Whatever the mode, the samples of one person keep agreeing on their statuses. Once the
  family's pedigree has taken the package's links, the registration reads the family's
  same-individual links and refuses the import before it writes when the statuses it gives or
  keeps would leave two samples of one person with different known clinical or carrier statuses:
  *The package's statuses cannot be those of family 'F': MOTHER and MOTHER2 are linked as the
  same individual but their clinical status differs (affected, unaffected). …*

**Projects.** An import into an existing family also links it to the job's `project_id`. Every
project the family is linked to gets the small and structural variant callsets it holds none of,
under the family's variant-write locks and before the import's snapshot, so the family's other
callsets show in the new project and a failed import's restore keeps them. A project on another
assembly than the family's stored variants is refused before anything of the family is written
([A family's rows follow its projects](database.md#a-familys-rows-follow-its-projects)).

**Progress.** While a job runs, the page shows each dataset's progress (`progress` in its
summary): how long a finished dataset took and, for the running one, the share of its files read
and the time left at its pace so far, first after half a minute of reading. The time left covers
the running dataset only; the page says how many follow. The loaders that count what they read
are the small variants (the SNV VCF, the NIPT pair's files, the imputed genotypes) and APCAD,
which take most of an import's time; another dataset shows how long it has run.

**The account.** A job runs as the account that queued it, found by its id whatever its e-mail
address is by then, and only while that account is an active superuser or administrator, as
queueing an import requires; an overwrite only while it is an active administrator. If, when a
worker takes the job up (also a `validating` job taken up again after its worker stopped), the
account has been deactivated, has lost that role or no longer exists, the job is not run: it
ends `failed`, saying why, with nothing of the family written. An active superuser or
administrator then queues the import again (an overwrite: an active administrator, or the import
is made with update). An import already running when its account is deactivated or demoted runs
to its end.

**Workers.** Jobs run on background workers, one job at a time each; every worker takes the
oldest job left.

- Docker Compose runs them in the `import-worker` service, in their own processes
  (`python -m app.import_worker`), and the API runs none
  ([application-scheme.md](application-scheme.md#import-worker-processes)). A Python process uses
  one core, so `IMPORT_WORKER_REPLICAS` processes import that many families at once, each on its
  own core. Each process runs `FAMILY_IMPORT_WORKER_COUNT` workers (1 by default, up to 8), which
  share its core.
- Without that service, as on Google Cloud, the API runs `FAMILY_IMPORT_WORKER_COUNT` workers
  itself, on its one core and the event loop that answers requests. With 0 in the API and no
  import-worker process, a job stays `queued` until one starts.
- A running job's record names its worker, whose ID starts with the process ID; the log line
  `Package-import worker <worker> claimed job <job>` keeps that after the job ends.
- A process that stops (`docker compose stop`, a restart, a crash) stops its import where it is;
  its job is taken over as below.

**Heartbeat.** A running job writes a heartbeat every minute. The database's clock stamps it and
judges its age, so workers in other processes and on hosts with other clocks agree. A job whose
heartbeat is ten minutes old counts as stopped (a restart, a crash, out of memory), and the next
worker to look, in any process, takes it over:

- Not yet writing the family (still `validating`): the worker runs it again from the start. The
  job keeps the earlier attempt's log lines.
- Writing (`running`): the job ends `failed`, interrupted, and is not run again, as a new run
  would not undo what it wrote. Its log and dataset summaries stay as the import left them.

A process that is alive but cannot write its heartbeat for those ten minutes (no database
connection for it, or an event loop held by other work) is stopped too. When its heartbeat next
reaches the database and finds that its worker does not hold the job, the import stops where it
is, as a stopped process would: no clean-up below runs, nothing more is written, the family keeps
the import's `import_unfinished` entry (as the job's *Interrupted* record says), and the family's
variant-write locks go with their connection. Until then the import may go on: a job update that
matches no row (its progress, or how it ended) changes nothing, and the backend log says so,
naming the job. An import whose heartbeat has not reached the database for five minutes (half the
window) stops itself the same way, before any worker can take its job over; the job is ended as
interrupted once a worker finds its heartbeat stale.

**One import of a family at a time.** An import holds its family's import lock, keyed by the
family ID, from before it registers the family until it ends, whichever worker or process runs it
([database.md](database.md#one-write-at-a-time-per-family)). The imports of two analyses of one
family (each from a package of its own) so run one after the other: the second waits for the
first to end, and its log says *Another import of the family is running: this import waits for it
to end.* Without it, one could register the family (its pedigree, its samples' metadata, its
package record) while the other wrote, restored or removed it.

**The variant-write locks.** The family's import lock and variant-write locks are held on one
database connection of the import's own, and Postgres releases them with it. A running import
checks that connection every ten seconds (`SELECT 1` in the locks' transaction; no answer within
thirty seconds counts as lost), except while the import waits on it for another writer of the
family: a connection lost then fails the wait itself. Once it is lost, another import or write of
the family may have started, so the import stops where it is and restores nothing: the job ends
`failed`, saying why, its backups of the family are dropped, and the family keeps the import's
`import_unfinished` entry until it is imported again with overwrite.

**A failed dataset.** The job ends `failed`, and CoGA leaves no half-loaded family that looks
complete:

- A new family where nothing imported is removed again.
- A failed `overwrite` of an existing family is put back to its state before the import. An
  annotation manifest an admin replaced stays, one replaced while the import ran too: if it was
  written for the new delivery, it stays with the old data until an admin replaces it again
  ([annotation-provenance.md](annotation-provenance.md#the-update-rules)).
- Otherwise the imported datasets are kept, and the family is flagged import-incomplete
  (`families.metadata.import_incomplete`).

The flag holds the failed and the imported datasets, the time and the import job's id; the job's
record holds each dataset's error, which the flag does not copy. The flag stays until each failed
dataset has been brought again, by an import or an upload
([What an upload records](#what-an-upload-records)), for the same samples and (for small
variants) the same callset ([below](#the-small-variant-callset-an-import-records)). An import that
completes without that leaves the flag, and says so in its log.

- An `update` will do: the failing loader's rows were rolled back or cleaned up, so the update
  finds none and imports the dataset whole. A dataset or sample it skips (its rows stayed) does
  not count; a dataset imported for some samples and skipped for others counts for those it
  imported.
- A dataset counts as imported again when the import ends it imported, imported with warnings
  (the phenotype rows it refused left out, each named in the job), or registered because the
  package carries nothing CoGA imports for it (phenotypes without an HPO row, per-sample GLIMPSE2
  BCFs, a family-level APCAD BED, a pipeline run record without versions or parameters): nothing
  of such a dataset can be missing, and its registration completes no failure of data another
  import brought. A dataset registered for want of an assembly, or of a file it could read, does
  not count.
- A later failure keeps an earlier one's failed datasets. A dataset that fails again for another
  callset or other samples keeps each: the flag lists every scope a dataset failed for, each with
  the job that holds its error (`failed_scopes`), and the dataset leaves only once each has been
  brought again. An admin's deletion of a sample removes the sample from each scope
  ([below](#the-mark-of-an-upload-that-did-not-finish)), as no import can bring its data again.
- `failed_jobs` names the job of each dataset's latest failure, which the family pages and a
  sign-out show. For a dataset it names with no job (it failed outside one: a single-file upload,
  or an import run outside a job), they say no import job records its error, and never name the
  flag's own job, another failure's, for it.
- The flag, the `import_unfinished` entries and the dataset scopes each have one shape, and CoGA
  reads them only in it. A value in another shape (`true`, text, a list) is never read as
  something it does not say: reading it raises (`ImportMarkShapeError`). A sign-out that meets one
  fails, so its gate stays closed. An import, upload or deletion that meets one leaves it as
  stored; an upload or a deletion fails on it.
- Each failure records the analysis of the import it failed in (`analysis_type`: the key of its
  package's record, `unspecified` for a package that named no analysis; none for an upload's), when
  it failed and what that import did import; `failed_analysis_types` lists, for each failed
  dataset, the analyses its failures are of. A family of several analyses shares dataset types
  (a short-read and a long-read package both carry `snv`, `qc` and `alignments`), so the dataset
  alone cannot say whose a failure is. The same scope failing in two analyses' imports is two
  failures, and only an import of the same analysis, or an upload, brings a failure of an analysis
  again: each analysis's sequencing QC, alignments and pipeline record are its own. The sign-out
  of one analysis is gated by its own failures and those of no analysis
  ([clinical-traceability.md](clinical-traceability.md#one-sign-out-per-analysis)).

**An import that stops part-way.** Nothing runs in an ended process, so none of the above
happens. Therefore an import marks the family before it writes anything of it: an entry in
`families.metadata.import_unfinished` (its job, its start time, its analysis, its datasets). It records each
dataset it finishes there, and removes the entry when it ends, unless its restore failed part-way
(below). An entry that stays names an import that stopped, and the datasets it had not finished,
which may be partly written or missing.

- Only an import that completes with `overwrite` and imports those datasets again, for the same
  samples and (for small variants) the same callset, removes it, since an overwrite replaces just
  that. An `update` cannot: it skips a dataset that has data, partly written data too.
- An import that fails after marking the family but before its first dataset (while registering
  it, say) wrote none of its datasets: its entry becomes the import-incomplete flag, naming them
  all as failed. One that fails once it has registered an existing family (its locks, the copy
  of the family's variants to its projects or an overwrite's backup failed) puts back what the registration wrote first
  (`put_back_family_package_record`), so the family's record names no delivery whose data it never
  imported.

**An overwrite's backups.** An `overwrite` of an existing family first copies the family's
variant and track rows into backup tables in ClickHouse, to put the family back if a dataset
fails, and drops them when it ends. Before it drops them, an overwrite that was not put back
compares the family's reviewed small variants and SVs with their rows in them, and records each one
it changed ([clinical-traceability.md](clinical-traceability.md#reviewed-variants-an-overwrite-changed)).
A backup that fails stops the overwrite before it deletes anything: the job ends `failed`, with the
family as it was. The backup, the restore and the copy
of a family's variants to its projects write with one thread (`max_insert_threads`), which keeps
the copy of a whole-genome family under ClickHouse's per-query memory cap. If its process
stopped, the worker that ends its job drops them, and every start drops the backups no running
import owns. The family is not put back from
such a backup: its Postgres part was lost with the process, and the family may have been written
since.

**A restore that fails.** An import still alive when its job was ended can reach its restore
before its heartbeat stops it, with its backups dropped. So a restore first checks that every
backup table is there, and deletes nothing if one is missing: the family keeps what the import
left, flagged import-incomplete with the failed and the imported datasets. A restore that fails
otherwise (part-way, say) may have removed rows of any of the family's datasets, whichever import
wrote them, since table by table it deletes the family's rows before putting the backup's back.

- Its flag names every dataset the import set out to import as failed, those it imported or only
  registered too, and none as imported; the family stays flagged until an import has imported
  each again. The job's dataset table shows each as failed, with how its loader had ended, and
  its error names them all.
- Postgres is put back after ClickHouse, so it can still record a track whose rows the restore
  removed. An `update` reads the rows: it imports again a dataset whose rows were removed, which
  then leaves the flag, and skips one whose rows are there, which stays flagged.
- Such a restore also removes rows of datasets the import did not carry (another small-variant
  source, another package's SV calls, an upload's data), which its flag cannot name. So the
  import's `import_unfinished` entry stays too. Once the restore begins, the entry names every
  dataset of the import and every dataset the family holds in ClickHouse (as its imports and
  single-file uploads recorded them in `families.metadata.imported_scopes`;
  [What an upload records](#what-an-upload-records)), each with its samples and (for small
  variants) its callset: those of every active member of the family, the members of its other
  analyses too, whose packages this one does not list. Datasets held in Postgres alone (repeat calls, Paraphase results, QC,
  phenotypes) are not named: the restore puts Postgres back in one transaction, which a failure
  rolls back whole, so none is left partly written.
- A sign-out refused for such an entry, its dialog and the signed record call it a restore that
  did not finish, not an import that stopped: the record freezes the entry with
  `whole_family: true`.

The family stays marked import-incomplete until each dataset has been brought again with
`overwrite`: import the whole family again, every package of it, not only the failed datasets,
and upload again with `overwrite` what an upload brought. Each import that completes with
`overwrite`, and each upload with `overwrite`, removes from the entry what it brought again; the
entry goes with the last. An `update` removes nothing (it skips a dataset whose rows are there),
nor does an upload without `overwrite`. The job's log says so and names the datasets, as does the
log of each import that leaves some still to import. An import whose process stops during its
restore leaves the same entry. A restore that puts the family back, or refuses to start, removes
the entry.

**Uploads and deletions mark too.** A single-file upload, and each deletion of the family's data
that deletes or rewrites rows in ClickHouse, marks the family the same way before its first write
there ([below](#the-mark-of-an-upload-that-did-not-finish)).

While the flag or an entry is set, every family page shows *Import incomplete*, and sign-out needs
the signer to acknowledge it with a reason ([clinical-traceability.md](clinical-traceability.md)).

#### The small-variant callset an import records

An import records its small variants (in the flag, its entry and `imported_scopes`) as the
callset it stores them as: the `source_format` the SNV dataset declares or, with `auto` (the
default), the callset its family VCF holds. The import reads that from the file before it writes
anything of the family, as the small-variant loader reads it
([Small-variant callsets](#small-variant-callsets)): the caller the header names, else `glimpse2`
for imputed genotypes (genotype posteriors in the first record, or phased genotypes in a file
whose header or name says it was phased). A monogenic NIPT pair's files are `nipt`; a long-read
couple's are the callset of the caller their dataset declares. So two imports that both leave
`source_format` at `auto` complete each other's failure or entry only when their files hold the
same callset: direct calls do not bring again imputed genotypes the family held, nor the other way
round, and one caller's calls do not bring again another caller's. A file that reads as another
callset when its dataset's turn comes changed while the import ran, and is refused before anything
of it is written.

The SNV dataset's update check and clean-up read that callset too, never an assumed one:

- An `update` skips the dataset when the family holds small variants of the file's callset
  (imputed genotypes are imported beside direct calls the family holds, and one caller's calls
  beside another caller's: a long-read package imported with update into a family that holds the
  short-read callset imports its own).
- After a failure the clean-up removes that callset's rows only, the callset the flag names (a
  failed import of imputed genotypes leaves the direct calls, and the other way round).
- An import that could not read the file when it began reads it when the dataset's turn comes;
  one it still cannot read is refused, as the loader refuses it, before anything is counted,
  written or removed.
- The clean-up of the `snv` and `haplotypes` datasets (for the latter, the imputed genotypes and
  their haplotype blocks) runs only once the loader began writing ClickHouse: its delete of the
  callset it replaces or, with none stored, its first insert. A file the loader refuses before
  that (a VEP table without its header row, a lock it cannot take) replaced nothing, and the
  family's callset stays; the dataset still fails, and the flag names it.

A record whose callset reads `auto` names no callset, and no import or upload completes it,
whatever callset it stores. An import that could not read its family VCF when it began writes
such a record (it then fails on the file, or registers it only). The family stays marked, and its
sign-out needs the acknowledgement.

### Watched import folders

A pipeline, or the step that copies its output onto the share, delivers a package by writing the
package folder, with its package file `coga-package.json` ([coga-package.md](coga-package.md)),
into the folder of its project in a **watched import folder**
(`<watched folder>/<project>/<package>`). The package file's `status` says when the package is
complete. The import watcher ([import_watcher.py](../backend/app/services/import_watcher.py)) finds
it, checks it once and records where it stands. It imports nothing: a person approves each
delivery on the Package Import page, and only then is its import queued (below).

**Settings.**

- `FAMILY_IMPORT_WATCH_ROOTS` names the watched folders: local folders under
  `FAMILY_IMPORT_ROOTS`, comma-separated or a JSON list. Empty, the default, means no folder is
  watched; the rounds still run, for what they do beyond the watched folders (the end of each
  approved delivery's import, a failed one offered again, the folders of imported ones followed),
  which a folder added by hand needs too. A folder outside the import roots is not watched, and the
  log says how many; an entry with a scheme (`gs://` or `s3://`) stops the backend at start: name
  the folder a bucket is mounted on.
- `FAMILY_IMPORT_WATCH_INTERVAL_SECONDS` (default 300, 30 to 86400) is the time between rounds.
- `FAMILY_IMPORT_WATCH_CHECKS` (default 2, 1 to 8) is how many new deliveries the watcher checks
  at a time, beside its rounds (below).
- The watcher runs where the import workers run, whether a folder is watched or not: in each
  import-worker process, and in the API when it runs import workers itself
  (`FAMILY_IMPORT_WORKER_COUNT` above 0). One watcher looks at a time: it holds a Postgres advisory
  lock on a connection of its own, and the others skip their rounds until that connection is gone.

**Project folders.** A watched folder holds a folder per project, named exactly as the project in
CoGA, and each package folder lies in the folder of its project (the owner's decision of
2026-11-10). The watcher looks into each project folder. A package folder directly in the watched
folder is found too, and its delivery needs attention (`package_not_in_project_folder`). So does
a delivery whose package file names another project than the folder it lies in
(`package_project_folder_differs`): correct the project in **Deliveries**, or move the package
into the folder of its project.

**The package file** (format `coga-package/1`, [coga_package.py](../backend/app/services/coga_package.py)):
its fields, how to write it and the checks of the file itself are in
[coga-package.md](coga-package.md). It is read as a regular file in the package folder, never
through a link, at most 20 MB. A `manifest.yaml` in the folder is not read.

**A run under way.** A package file whose `status` is `running` or `failed` is no delivery: the
pipeline is writing the folder, or stopped. An open delivery of the folder from before
(`incomplete`, `ready`, `needs_attention`) is `superseded`, recorded with the run and the status,
and the folder is a delivery again once its file says `complete`. The status is read also from a
file that breaks the format otherwise.

**The manifest the import reads** ([coga_package_manifest.py](../backend/app/services/coga_package_manifest.py)).
The delivery keeps the manifest its import will read (`manifest_text`), made from the package
file, as JSON so that every ID stays text:

- The file's `members` are the pedigree: each becomes a row of `family.add_members` (with its
  role and tissue, which the import writes as the `role=` and `tissue=` columns of its PED row),
  and no PED is read. Their carrier fields go under `family.members`, their HPO terms under `individuals`,
  their assay under `samples`, the couples, the relatives and the same-individual links
  (`same_individual_as`, each pair once) under `family.relationships`. A member without a `role`
  gets one from the pedigree, as a PED row does.
- A file that leaves out its `members` or its `datasets` has them proposed by Discover, from the
  folder, for the family the file names: the members from the folder's PED (or its per-sample
  folders), the datasets from its layout. The warnings `package_members_proposed` and
  `package_datasets_proposed` say so, with Discover's own notes: check them before approving.
  - A dataset the PED's members do not cover (a phased family VCF with a column for a PGT index or
    an affected relative the PED lacks) does not stop the proposal: the members are read from the
    PED alone, the datasets are proposed all the same, and the delivery needs attention
    (`dataset_vcf_sample_unknown`) until that sample is added as a member
    ([Correcting a delivery](#correcting-a-delivery)).
  - Only a draft whose members themselves do not validate is refused (`discover_failed`), and the
    package then keeps no members: the delivery needs attention until a correction gives the
    members and datasets (a folder added by hand, edited as JSON).
- What the file gives wins over Discover's draft: the family ID, the analysis and the indications
  (the region of interest and the PGT details).
- What Discover proposes is written into the package the delivery keeps
  (`import_deliveries.package`): the members as the import reads Discover's draft (from the PED,
  with Discover's roles and carrier fields, never the statuses the import derives from the PGT
  model, which it derives again for the indication), the couples and relatives, assays, HPO terms,
  the indication (its region and the PGT details) and the datasets it found. A person then corrects what was proposed as they correct what the
  pipeline gave ([below](#correcting-a-delivery)).
- A PED in the folder that says otherwise than the file's members (a member it does not name, or
  another sex or parents) is warned of (`package_ped_differs`): the pipeline's own tools may have
  read that PED, so a dataset computed with it may not match the members the import records. A
  member the PED lacks (a PGT index) is no difference.

**A round.** In each watched folder, every package folder whose package file is complete, or does
not say it is running or failed, is a delivery per package fingerprint (above): a folder that
changes is a new delivery. One seen before is checked again only when what CoGA holds has changed
(below). A round walks the package folders of a watched folder four at a time and marks the
deliveries it finds again as seen in one statement; it reads a delivery's stored check only for one
it may check again. A package folder settled with an import (a delivery imported, none open) is
walked, and followed after its import, every 30 minutes instead of each round: a change in it is
found by the next round that looks at it (a sign-out checks the folder itself). A new one is
checked:

1. the package file is read and checked ([coga-package.md](coga-package.md#what-coga-checks));
2. every listed file is there with its listed size; if not, the delivery is `incomplete` (the copy
   runs still; its fingerprint changes once it has finished, which makes a new delivery);
3. every file is read once: its SHA-256, or MD5, is the listed one, where the package file gives
   one (a file that differs is a copy that is not what the pipeline made). A file listed without a
   checksum has its SHA-256 computed, and the delivery warns that the copy is unchecked
   (`package_files_without_checksum`). The import records the SHA-256 this check computed, for
   the folder as it read it, rather than read each file again. A file in the folder that the
   package file does not list is a warning (a file browser's own files are not counted), unless
   the import reads it (step 7);
4. the pipeline's QC (`fail` needs attention, `warn` is a warning), and the project and its
   assembly;
5. the manifest made from the package file (above), and the folder's PED against the members;
6. the package's validation, as a dry run runs it ([Validation](#validation)), and the region of
   interest;
7. every file the import reads (each file an enabled dataset names) is listed, with a matching
   checksum where it has one. One the package file does not list (a file put into the folder after
   the pipeline wrote its file, such as a CRAM added later that a dataset Discover proposed reads)
   is listed by CoGA itself, as it proposes what the file leaves out (the owner's decision of
   2026-11-23): CoGA reads it once, adds it to the package's `files` with its size and no checksum
   (the pipeline gave none), keeps the SHA-256 it read (which the import records), and warns
   (`package_files_proposed`): the approver acknowledges that CoGA cannot check it is what the
   pipeline made. A file it cannot list that way (no regular file of the folder, or unreadable),
   and one a correction makes the import read, needs attention (`package_file_not_listed`);
8. a family or samples that already exist: an existing family needs an approver's choice of update
   or overwrite, never a new family.

Any of these that fails makes the delivery `needs_attention`, each failure an issue; one that
passes them all is `ready`. A check that cannot run (an error) is the issue `watch_check_failed`,
with a fixed sentence. A folder that changed while it was checked is left to the next round.

**Checks beside the rounds.** A check reads the folder's files whole (step 3, and each VCF to its
end in step 6), which for a genome's package over a share takes minutes to an hour. So a round
does not wait for the checks of the new deliveries it finds: it hands them over and goes on, and
they run beside the rounds, `FAMILY_IMPORT_WATCH_CHECKS` at a time, the smallest folder (the bytes
its files hold) first. A round hands over every new delivery of a watched folder before any of
them starts, so the smallest of them goes first, not the one it lists first. One large package then holds neither the smaller ones behind it nor what
the rounds do every interval: an import job's end recorded, a failed import offered again, a
folder followed after its import. A folder is checked once at a time: a round that finds it again
as it is being checked leaves it to that check, and one that finds it changed has it checked again
after that check. A check that waited takes the folder's fingerprint first, and leaves a folder
changed or gone since to the next round. A delivery is listed once its check is done; until then
the round's log line counts the deliveries waiting for their check and being checked, never
naming a folder. A watcher that stops, or no longer leads, drops the checks it has not finished:
the one that leads finds those folders again, as new.

**Checked again when CoGA changes.** Some issues come from what CoGA holds, not from the folder:
the project the package file names (`package_project_unknown`, `package_assembly_differs`), a
family or samples that already exist (`existing_family`, `existing_samples`), and what the check
reads of that family (a member's values the package states otherwise, `package_member_values_conflict`;
the members it lacks or changes; the indications another analysis holds,
`package_indication_conflict`; another purpose, `package_purpose_conflict`). Each round, an open
delivery (`ready` or `needs_attention`) seen again is compared with what CoGA holds now (a project
added, deleted or of another assembly; a family or samples imported or deleted; and what its check read of the family, kept as a digest,
`validation.family_state`: the members' sample, sex, role, clinical and carrier values and whether
active, the links between them, the region, purpose and pedigree, and the package records). When that
differs from what its check found, it is checked again as a whole, in place (the same delivery),
and the event `import_delivery_checked_again` records the state and issue codes before and after.
So adding the project a package file names makes its delivery `ready` in the next round, without
touching the folder; so does correcting a member in the members editor, or the region on the
family page, as an issue asks. Only what the check read is compared: a delivery whose package file could not
be read, or whose check could not run or be stored, is checked again only when its folder changes.

**States** (`import_deliveries.state`):

| State | Meaning |
| --- | --- |
| `incomplete`, `ready`, `needs_attention` | open: checked, waiting for a person |
| `superseded` | a newer delivery of the same folder came before anyone decided, or its pipeline runs again in the folder; reopened when the folder is as it was checked again (below) |
| `gone` | its folder, or its package file, missing for two rounds while the watched folder could be read; reopened when the folder is back as it was checked |
| `queued`, `imported`, `refused` | a person decided (below) |
| `failed` | its import failed; the round that finds it so offers it again (below) |
| `changed_after_import` | the reference delivery of a family whose package folder changed, or went, after its import |
| `archived` | one whose gone folder a superuser confirmed as deliberately gone ([below](#after-the-import-a-package-folder-that-changes)) |

A watched folder that cannot be read, or that lists nothing but hidden entries while it had open
deliveries (a share that is not mounted reads as an empty folder), is skipped for the round:
nothing is decided on it. A watched folder that lists anything else, even only folders without a
package file, is mounted: it is watched, so a delivery whose folder was moved away is `gone` after
two rounds. A project folder in it that cannot be listed decides nothing either: the deliveries in
it are not missing. A watched folder emptied of everything keeps its open deliveries until a
delivery or another folder is back in it.

**A folder as it was again.** A delivery is one row per folder and fingerprint, so a folder that
comes back to a state seen before is that delivery again. One a round set aside, `superseded` or
`gone` (a lock file of a document opened on the share made a new delivery, and went with the
document), is reopened: checked again as a whole, in place, its corrections kept, and the open
deliveries of the folder are superseded by it. The event `import_delivery_reopened` records it.
A delivery a person decided (refused, imported) stays as it is.

**The record.** Each change of a delivery's state is an event on the clinical audit chain
`system:import-inbox`, by `system:import-watcher`: the folder, its fingerprint, the package
file's SHA-256 (`marker_sha256`), the run and the family, the state and its issue codes (for a
delivery checked again, also the state and issue codes it had; for one superseded by a run, the
run and its status). Verify it with
`GET /admin/integrity/verify?table=clinical_audit_events&family_id=system:import-inbox`. The logs
name counts only, never a folder or a family.

**The list.** `GET /family-imports/deliveries` (superuser) gives the deliveries: those that wait for
a person or their import first (with an imported one whose folder changed, a failed one not yet
offered again, and one an administrator may approve again), so that none drops off behind the
superseded deliveries of a slow copy, then the latest change first. Each comes with its state,
issues and warnings, what the package file says (the pipeline, run and request; the project,
analysis type and pregnancy as last corrected in CoGA) and the last import job it was approved
for (`job_id`, `job_status`, `job_dry_run`); `state` (repeatable) keeps those in the states named,
`limit` (at most 200) how many. The Package Import page shows them under **Deliveries**, the open ones first (the decided
and superseded ones on request), with how many wait. A folder is one row:

- The new delivery of a folder that changed after its import tells of the change (*Changed after
  import*, what changed since, and what ends the family's notice); the imported delivery whose
  change it is is not listed apart.
- A decided delivery's issues are those of its last check (an existing family it was approved for
  with update, say): they are folded, under *issue(s) at its last check*.
- A delivery whose import failed, offered again, says so with the failed job, whose record under
  *Recent family imports* says why.

#### Correcting a delivery

A pipeline's package file says what the pipeline knows; the laboratory completes or corrects the
rest before the import ([import_delivery_revisions.py](../backend/app/services/import_delivery_revisions.py);
the owner's decisions of 2026-11-10, [coga-package.md](coga-package.md#what-can-be-changed-in-coga)).
The pipeline's file is never changed. Each correction is a **revision**, numbered from 1, in the
append-only table `import_delivery_revisions`: what it changed (each field, its value before and
after, and its kind), the reason, who made it and when, and the whole package after it with its
SHA-256. The import reads the latest.

- **On the page.** **Correct…** on a delivery that is ready or needs attention opens the package
  as a form, with a reason: the project, the analysis, the pregnancy of a NIPT and what is stated of
  it (`pregnancy_facts`), each indication's
  region of interest, inheritance model, egg or sperm donor (`clear_donor`, under XLR), affected parents
  and indexes, each member's sex, parents,
  the member it is related to (`related_to`), role, clinical status, carrier fields and HPO terms,
  the members added or removed, and which datasets are in the import. The corrections so far are
  listed with it, and the package as `coga-package.json` (**Download coga-package.json** saves it).
  An indication is added there, or removed with its label, its causal variants and its members' statuses; a
  sample an indication names that is no member is shown with it, to be removed. The other fields (an
  indication's label, its causal variants and its members' statuses, assays, couples, `same_individual_as` and a
  dataset's options) change through the API, and for a folder added by hand also with
  **Edit as JSON**.
  **Package…** shows, with its corrections, the package of any other delivery but an `incomplete`
  one.
- **`GET /family-imports/deliveries/{id}/package`** (superuser) gives the package as the import
  would read it now (`revision` 0 when it was not corrected), the pipeline's file as written
  (`original`), the sections CoGA proposed, every revision, the delivery's `origin`, the samples
  that may be added as members (`addable_members`) and the members of the package as checked
  (`members_as_checked`).
- **`POST /family-imports/deliveries/{id}/revisions`** (superuser) takes `revision` (the latest the
  person saw), `reason` (plain text, at most 2,000 characters) and either `changes`, each a `path`
  and a `value` (null removes a field; a list is emptied), or `package`, the whole package as
  edited, whose changes CoGA works out field by field under the same rules. A path is
  `["project"]`, `["analysis_type"]`, `["pregnancy_id"]`, `["pregnancy_facts"]`, `["family", "purpose"]`,
  `["family", "indications"]` (the whole list), `["members", <sample ID>]` (a member added, its fields as the value, or
  removed with null), `["members", <sample ID>, <field>]`, `["couples"]` or
  `["datasets", <dataset>]`.

**Which fields change:**

| Fields | Rule |
| --- | --- |
| The laboratory's: the project, the analysis type, the pregnancy (`pregnancy_id`) and what is stated of it (`pregnancy_facts`, one change), a member's role, clinical status, carrier fields, tissue, HPO terms, `related_to`, `same_individual_as`, assay and panel, the family's purpose, its region of interest and PGT details, each dataset's entry (in or out of the import, its options, another file the package lists) | changed freely |
| Those the pipeline used: a member's sex and parents, and the couples | changed, but while a dataset the pipeline computed with them (`pipeline_used_pedigree`) is in the import, the delivery needs attention (`package_pedigree_changed`) and is not approved: leave those datasets out, or put the value back |
| Every other field: the format, status and run, the assembly, the family ID, every sample ID, the files, the QC, the request (correct it on the family page after the import), the reference, the notes and `extra` | the pipeline's: refused (400) |

**Members added and removed** (the owner's decision of 2026-11-11). A sample the package's files
name and no member is (a column of the phased family VCF: `dataset_vcf_sample_unknown`, one issue
per column, naming it) is added as a member: an affected relative read for segregation, or a PGT
index the PED lacks.

- Its sample ID is the file's: no other is added to a pipeline's package (400). Give its sex,
  role, status and how it is related (its parents, or the member it is related to by an unknown
  degree; a PGT index without one stays grey).
- A member added in CoGA can be removed again; a member the package delivered cannot (400).
- A member added with parents, or removed, needs attention while a dataset the pipeline computed
  with the pedigree is in the import, as a parent changed does.
- A folder added by hand has no pipeline: any member is added or removed there.

**Refused:** a correction made on another revision than the latest (409); one of a delivery that
is not ready or needing attention, whose package CoGA could not read, or whose folder changed
(409); a correction that changes nothing or names a field twice, and a package the format refuses
(400).

**After a correction:**

- The delivery is checked again at once with the corrected package, as the watcher checks it,
  without reading the folder's files again: what reading them found is kept with the delivery
  (`import_deliveries.package_check`). A check again after a change in CoGA (above) reads the
  corrected package too.
- Each revision is the event `import_delivery_revised` on the `system:import-inbox` chain, by
  the person who made it: what it changed, the reason, the package's SHA-256, and the state and
  issues before and after.
- A correction belongs to its delivery: a folder that changes is a new delivery, checked from its
  package file, without the corrections of the one before.
- Once the delivery is imported, the family's package record of its analysis keeps its
  corrections (`families.metadata.package_imports[<analysis>].delivery.corrections`): the family
  page lists them (*Corrected at intake*, one note per corrected delivery, naming its analysis),
  and every signed version of the family's analysis freezes them in its section `package_intake`
  ([clinical-traceability.md](clinical-traceability.md)).

#### Adding a folder by hand

A folder no pipeline delivered, or delivered without a package file, goes the same way
([import_manual_delivery.py](../backend/app/services/import_manual_delivery.py)). **Add a folder
by hand** under **Deliveries** on the Package Import page (or `POST /family-imports/deliveries`,
superuser) takes:

- a folder under the import roots;
- the project it belongs to;
- its analysis, the package's `analysis_type` ([coga-package.md](coga-package.md)): LR-WGS,
  LR-AS (long-read adaptive sampling), SR-WGS (short-read WGS), PGT, Expanded Carrier Screening,
  mNIPT or cNIPT (conventional NIPT);
- for an mNIPT or a cNIPT, the pregnancy it is of (**Pregnancy ID**, the package's
  `pregnancy_id`), by the rule of a family ID;
- its family ID, where it is not the folder's name. Left empty, the family ID is the folder's
  name; it is fixed once the folder is added, as a pipeline's is.

CoGA makes the package a pipeline's `coga-package.json` would hold: the project and its assembly,
the analysis, the family, and the members and datasets Discover proposes from the folder (from
its PED or per-sample folders, and its layout), written into the package. It is checked as a
delivered package is, and is a delivery of origin `manual` (`import_deliveries.origin`), listed as
*Added by hand*. It is then corrected (**Correct…**), approved or refused like any delivery, and
the family's package record of its analysis names it as added by hand.

- CoGA writes nothing in the folder: the package it made is kept with the delivery, shown and
  saved as `coga-package.json`, and corrected in **Correct…** as a form or as JSON (**Edit as
  JSON**), members added and removed too ([above](#correcting-a-delivery)).
- No file list with checksums is made (the owner's decision of 2026-11-10; the warning
  `added_by_hand` says so): the folder's fingerprint guards it until the import, which records each
  file it reads with its SHA-256 (`raw_import_files`).
- An analysis is needed: Discover names one only where the folder shows it (a NIPT pair); without
  one, the delivery needs attention until it is corrected.
- No watcher looks at it before its import, also when the folder lies in a watched folder: it is
  never superseded or gone by a round, and is not checked again when what CoGA holds changes; a
  correction checks it. It is superseded when a pipeline's package file appears in its folder (the
  watcher's delivery of the folder is the one to decide on), or when its folder changed after its
  import failed; one whose import failed is offered again as a watched delivery is (below). An
  approval or a correction of one whose folder changed since it was added answers 409: refuse it,
  and add the folder again by hand. After its import the watcher follows its folder as it does a watched
  delivery's ([below](#after-the-import-a-package-folder-that-changes)).
- Refused: a folder outside the import roots, a family ID no family can be stored under (400), a
  project CoGA does not have (404), a folder that holds its own `coga-package.json` (409: deliver
  it through a watched import folder, whose watcher checks its checksums) and a second open
  delivery of the same folder (409). A folder imported before can be added again: its family
  exists, and the approval asks update or overwrite.
- The addition is the event `import_delivery_added` on the `system:import-inbox` chain, by the
  person who made it.

**Approving a delivery** ([import_delivery_review.py](../backend/app/services/import_delivery_review.py)).
Nothing is imported until a superuser decides, on the Package Import page or through the API:

- `POST /family-imports/deliveries/{id}/approve` with `revision` (the revision of the package the
  approver saw, 0 when it was not corrected: one corrected since answers 409), `dry_run`,
  `conflict_mode`, `acknowledge_warnings` and `warnings_sha256` (the SHA-256 of the warnings
  acknowledged, as the list gives them).
  - A delivery that is `ready` is a new family, approved with `cancel`. One that needs attention
    only because its family exists (`existing_family`, with `existing_samples`) is approved with
    `update` (add the missing datasets) or `overwrite` (an administrator's, as every overwrite; a
    superuser may dry-run it).
  - A project CoGA lacks is resolved in CoGA, after which the watcher checks the delivery again;
    an issue in what the package says is corrected in CoGA ([above](#correcting-a-delivery)); any
    other issue is resolved in the package, which makes a new delivery.
  - A delivery with warnings is approved only once they are acknowledged, named by their SHA-256
    (400 without it): a check again may change them after the approver looked, and an approval of
    warnings that changed answers 409. Its folder must be as it was checked (the same package
    fingerprint), or the approval answers 409 and the watcher checks it again as a new delivery
    (a folder added by hand is added again).
  - The import job is queued as the approver, into the project the package file names, with the
    manifest the delivery keeps (made from the package as last corrected). Its metadata names the
    delivery (its id, run, package file's SHA-256 and fingerprint, the revision, the SHA-256 of
    the package it imports, and every correction: what it changed, why, by whom and when), which
    the family's package record of its analysis keeps
    (`families.metadata.package_imports[<analysis>].delivery`). The job's own checks (its
    fingerprint as it starts, the undo of a package that changes while it is read) hold as for any
    import.
  - A real approval makes the delivery `queued`; a dry run leaves it as it is. The delivery is
    locked while it is decided, so two approvals of it queue one job.
- `POST /family-imports/deliveries/{id}/refuse` with a `reason` (plain text, at most 2,000
  characters) refuses an open delivery (`incomplete`, `ready`, `needs_attention`): the watcher
  leaves its folder as it is until it changes. The delivery keeps who refused it, when and why.
- `POST /family-imports/deliveries/{id}/archive` with a `reason` (plain text, at most 2,000
  characters) confirms the gone folder of a delivery `changed_after_import` as deliberately gone:
  it is `archived` ([below](#after-the-import-a-package-folder-that-changes)).
- At the start of each round the watcher records the end of each queued delivery's import job:
  `imported` when it completed, `failed` when it failed.
- **A failed import is offered again** (the owner's decision of 2026-11-23), in the same round,
  whatever its origin: a delivery whose folder is as it was checked is checked again as a whole,
  in place, for what the failed import may have left (a new family kept with the datasets that
  imported, flagged import-incomplete: its family now exists, so an update completes it), and is
  `ready` or `needs_attention` again, the failed job still named (`job_id`, `job_status`). The event
  `import_delivery_offered_again` records it with the failed job and the state and issues before
  and after. One whose folder changed since is `superseded` (a watched folder's new delivery is the
  offer; a folder added by hand is added again); one whose folder cannot be read now is tried again
  in the next round, and one whose folder is not there, while the folder it lies under lists
  something, is `gone` after two rounds. A failed overwrite of a delivery approved again stays
  `imported` (below).

Each decision is an event on the `system:import-inbox` chain, by the person who made it (the
reason of a refusal, the job, the policy and whether the warnings were acknowledged), and in the
request audit.

#### After the import: a package folder that changes

CoGA shows a family's read files (IGV), signal tracks and QC report from the package folder the
import that recorded them read, where it lies. So after the import the watcher follows that folder
([package_changed_after_import.py](../backend/app/services/package_changed_after_import.py); the
owner's decisions of 2026-11-11). A family keeps one package record per analysis it was imported
for (`families.metadata.package_imports`, keyed by the analysis's key: the monogenic and the
conventional NIPT of each pregnancy each have their own), and all below holds per record: each
analysis's folder is followed against its own reference, never another's.

- **The reference.** An import with update skips the datasets the family holds already, so only an
  import that read the analysis's data whole, as a new family or with overwrite, says what its
  source files were. The analysis's record keeps that delivery as its reference
  (`families.metadata.package_imports[<analysis>].reference_delivery`) with the import's mode
  (`import_mode`: `new_family`, `update` or `overwrite`); an update keeps the reference the record
  had. An analysis's first package import is its reference, whatever its mode.
- **The rule.** The folder CoGA serves the analysis's source files from (that of the delivery its
  record names, `delivery`) must be as the reference was imported. The watcher compares it (each
  round for a reference with a change or a missing round, every 30 minutes for one as imported),
  for every record of a family imported from a delivery (delivered into a watched folder or
  added by hand), by its package fingerprint alone: each file's size and modification time,
  nothing of its content, so a slow share costs one listing of the folder. A delivery keeps the
  listing its fingerprint was taken over (`import_deliveries.file_listing`, at most 5,000 entries;
  a larger folder is kept without one), so a change says which files changed.
- **Changed.** A fingerprint that differs from the reference's makes the reference delivery
  `changed_after_import`, with what changed (`source_change`): the files added, removed and changed
  in size or modification time against the reference's listing, each list to 50 paths with its
  count (a folder kept without a listing is said to have changed, without its files). A watched
  folder that changed is also a new delivery of the folder; its family exists, so it needs an update
  or overwrite. Importing it with update keeps the change: the analysis's record then names the new
  delivery, but its reference stays the one before, and the folder still differs from it. An update
  from another folder is a change too: CoGA then serves the source files from that folder.
- **Gone.** A folder that cannot be listed for two rounds, while the folder it lies under (its
  watched folder; the import root of one added by hand) lists something, is `changed_after_import`
  too, saying that the source files are not available. A folder it lies under that cannot be read,
  or that lists nothing (a share that is not mounted), decides nothing.
- **Archived.** A superuser confirms a gone folder as deliberately gone in Deliveries (*Confirm
  archived…*, `POST /api/family-imports/deliveries/{delivery_id}/archive`, with a reason of 1 to
  2,000 characters; 409 unless the delivery is `changed_after_import` with its folder gone). The
  delivery is `archived`, its change keeping who confirmed it, when and why. A sign-out does not
  warn of it, but every page of the family says *Source files archived*, and the record of a later
  sign-out freezes it. A folder that comes back as it was imported ends it; one that comes back
  otherwise is a change again.
- **What it shows.** Every page of the family shows one *Package folder changed after import* (or
  *Package folder gone*, or *Source files archived*) banner per analysis whose folder changed,
  naming the analysis (*The package folder the data of this family's monogenic NIPT of pregnancy
  ZW1 was imported from …*), with what changed (`GET /families/{family_id}`, `package_source_changes`: a list, one
  entry per such analysis, each with its `analysis_type`; it answers 404 for a family outside the
  caller's projects as the family does). The Deliveries list shows the reference delivery as
  *Changed after import*, with what changed and what ends it, among the deliveries that wait, and
  asks before an approval of the changed folder's new delivery that only an overwrite ends the
  notice. A sign-out warns of it, to acknowledge with a reason, which the signed record keeps with
  the change ([clinical-traceability.md](clinical-traceability.md#sign-out)). The sign-out also
  takes the folder's fingerprint itself, so a change the watcher has not seen yet warns too.
- **How it ends.** Only so:
  - the folder is as the reference was imported again (the same fingerprint), by itself;
  - a delivery of the same analysis is imported with overwrite, which makes it the reference;
  - the folder's new delivery is refused with a reason, which ends the change at once. A folder
    state a refused delivery of the folder has is never raised again; a state neither imported
    nor refused is. A sign-out over a state refused since the import asks for no reason: its record
    holds what changed, with who refused the delivery, when and why.

  A folder added by hand is added again by hand, and that delivery imported with overwrite or
  refused. A folder that is gone has no new delivery: it ends when the folder is back as it was
  imported, or is confirmed as archived. A delivery imported with update whose family still has
  the notice (a package record names it, made with update, and that record's reference is
  `changed_after_import`) may be approved again by an administrator, with overwrite only
  (`overwrite_approvable` in the list; 400 for another choice, 409 for any other imported
  delivery). A failed overwrite of it leaves it `imported` (`import_delivery_overwrite_failed`),
  the family put back as it was.
- **The record.** Each transition is an event on the `system:import-inbox` chain:
  `import_delivery_changed_after_import` (by `system:import-watcher`, with the change and the one
  it replaced), `import_delivery_archived` (by the superuser, with the reason) and
  `import_delivery_change_resolved` (with how it ended: `as_imported`, `refused` with the refused
  delivery and the reason, by the person who refused it, `overwritten` with the delivery the
  family's package record names as its reference now, or `not_named` when no family's record names
  it any more).

## 4. Package layout and manifest

Discover recognises the layouts below and shows what it found. The exact file-name patterns are
`DATASET_PATTERNS` in `backend/app/services/family_package_patterns.py`.
A pattern may contain `*` (the SV annotator puts its version in the file name); the saved manifest
always holds the real path.

A short-read package, with every dataset folder optional:

```text
FAM001/
  coga-package.json        (the pipeline's package file; none in a folder added by hand)
  family.ped               (read by Discover for a folder added by hand)
  snv/family.annotated.vcf.gz (+ .tbi)
  needlr/family.sv.annotated.vcf.gz (+ .tbi)
  repeats/FAM001_tr.vcf
  wisecondorx/SAMPLE1/{bins,segments}.bed
  QDNAseq/EMBRYO1/{bins,segments}.csv
  apcad/SAMPLE1.apcad.bed
  PCF/EMBRYO1_pcf_{mat,pat}_data.csv
  GLIMPSE2/FAM001.vcf.gz
  paraphase/SAMPLE1.paraphase.json
```

A long-read package (nf-core/lrsvar) is laid out per sample:

```text
pacbio/
  coga-package.json
  pacbio.ped
  bams/HG002.cram (+ .crai)
  snv/HG002/annotation/HG002_annot.vcf.gz (+ .tbi)
  sv/HG002/annotation/HG002_sv_phased.needLR.4.0.vcf.gz (+ .tbi)
  cnv/HG002/annotation/HG002_annot.vcf.gz, cnv/HG002/HG002.*.{copynum.bedgraph,depth.bw,maf.bw}
  mito/HG002/HG002.vcf.gz, mito/annotation/HG002/HG002_snv_annot.txt
  repeats/HG002/HG002_tr.vcf.gz (+ .csi)
  paraphase/HG002/HG002.paraphase.json
  qc/nanoplot/HG002/…, qc/depth/HG002/HG002.mosdepth.summary.txt
  pipeline_info/software_versions.yaml, params_*.json
```

A couple screened for carriership on the long-read pipeline has no PED and no joint callset, only
each partner's own files (the NeedlR VCF in `sv/<sample>/annotation/` or `sv/<sample>/needlr/`).
How Discover reads it: [Per-sample callsets of a long-read couple](#per-sample-callsets-of-a-long-read-couple).

```text
COUPLE1/
  snv/MOTHER1/annotation/MOTHER1_annot.vcf.gz (+ .tbi)   and FATHER1's
  sv/MOTHER1/needlr/MOTHER1_sv_phased.needLR.4.0.vcf.gz (+ .tbi)
  repeats/MOTHER1/MOTHER1_tr.vcf.gz (+ .csi)
  paraphase/MOTHER1/MOTHER1.paraphase.json
```

A trio on the long-read pipeline (nf-LRSvar, ONT) has a PED, a family callset (DeepVariant per
sample, merged and phased with whatshap `--ped`, with a VEP table) and a folder per sample for its
alignment:

```text
FAM001/
  family.ped
  snv/FAM001_phased.vcf.gz (+ .tbi), snv/FAM001_annot.tsv.gz
  needlr/family.sv.annotated.vcf.gz (+ .tbi)
  repeats/FAM001_tr.vcf, repeats/PROBAND/PROBAND_tr.vcf.gz (+ .csi)
  bams/PROBAND/PROBAND.cram (+ .crai)                   and MOTHER's, FATHER1's
  paraphase/PROBAND/PROBAND.paraphase.json
  wisecondorx/PROBAND/PROBAND_{bins,segments}.bed
  qc/nanoplot/PROBAND/…, qc/depth/PROBAND/PROBAND.mosdepth.summary.txt
  pipeline_info/software_versions.yaml, params_*.json, execution_{report,trace}_*
```

Discover takes `bams/<sample>/<sample>.cram` (or `.bam`) as the sample's alignment, never another
file in that folder (a `<sample>_phased.bam` beside it). For the family callset it sets
`source_format: deepvariant`, the caller its header names, and `exclude_filters`, as for the
long-read per-sample callsets (below).

A trio on nf-cmgg/lrsvar (ONT) has no family callset: each sample has its own, as a couple's
([Per-sample callsets of a long-read couple](#per-sample-callsets-of-a-long-read-couple)), and a
folder of its own in each dataset:

```text
FAM001/
  coga-package.json, pedigree.ped
  bams/PROBAND/PROBAND.cram (+ .crai)                     and MOTHER's, FATHER1's
  snv/PROBAND/annotation/PROBAND_annot.vcf.gz (+ .tbi)    Clair3, phased with longphase, VEP-annotated
  sv/PROBAND/needlr/PROBAND_sv_phased.needLR.4.0.vcf.gz   the proband's, with the parents' genotypes
  repeats/PROBAND/PROBAND_tr.vcf.gz, paraphase/PROBAND/PROBAND.paraphase.json
  mito/snv/PROBAND/PROBAND.vcf.gz (+ .tbi)                mitorsaw's chrM calls
  mito/annotation/PROBAND/PROBAND_annot.txt               their mutserve annotation
  wisecondorx/PROBAND/PROBAND_{bins,segments}.bed
  qc/report/PROBAND/PROBAND_FAM001_qc_report.html         the pipeline's QC report of the sample
  qc/nanoplot/PROBAND/…, qc/depth/PROBAND/PROBAND.mosdepth.summary.txt
  pipeline_info/software_versions.yaml, params_*.json, execution_{report,trace}_*
```

- Discover links the pipeline's own QC report of a sample
  (`qc/report/<sample>/<sample>_<family>_qc_report.html`) before a MultiQC or NanoPlot report.
- mitorsaw writes one allele per mitochondrial haplotype it found (`1|1|1|1`, `0|0|1|0`). The
  filters read a call whose alleles are all the variant's as homozygous and any other as
  heterozygous; the mtDNA workspace reads the heteroplasmy from the call's `VAF`, so a call such as
  `1|1|1` at a VAF of 0.90 is homozygous to the filters and heteroplasmic in the workspace.
- The run's methylation, Exomiser and joint Sniffles2 output are not read.

A run of nf-cmgg/lrsvar with ONT adaptive sampling (analysis `long_read_adaptive_sampling`, LR-AS)
over a target set (the targeted genes and chrM) is laid out the same way, but writes its NanoPlot
and mosdepth over the targets to folders of their own:

```text
FAM001/
  qc/nanoplot_ontarget/PROBAND/PROBANDNanoStats.txt, PROBANDNanoPlot-report.html
  qc/depth_ontarget/PROBAND/PROBAND.mosdepth.summary.txt, .regions.bed.gz, .mosdepth.global.dist.txt
```

- Discover takes the `*_ontarget` files before a whole-genome `qc/nanoplot/` or `qc/depth/` file
  (`report`, `read_stats`, `depth_summary`, `depth_regions`, `depth_global_dist`).
- A targeted analysis (`family_analysis_types.TARGETED_ANALYSIS_TYPES`) reads its depth over its
  targets: mosdepth's `_region` rows, which it computes over the target BED, never its plain rows,
  which spread the reads over whole contigs (a genome-wide depth well below 1x). Its on-target mean
  depth (`depth.target_mean_depth`) is that of its nuclear targets, their bases over their length:
  chrM, read at hundreds to tens of thousands x as the tissue's mtDNA copy number goes, would swamp
  `total_region` in muscle or liver, and is recorded on its own (`depth.mito_mean_depth`, from
  `chrM_region`). No genome-wide `depth.mean_depth` is recorded, so a whole-genome depth cut-off
  never judges the run.
- The analysis is judged by the profile `long_read_adaptive_sampling`
  ([database.md](database.md), *Sequencing-QC limits*). Its `depth_summary` must be the mosdepth
  run over the targets: a whole-genome summary read as one reads its windows as targets, and its
  genome-wide depth as the on-target depth.

A family on conventional short-read WGS (Illumina, analysis `short_read_wgs`, SR-WGS) has its PED,
its joint callset (GATK HaplotypeCaller per sample, joint-genotyped with GenotypeGVCFs) twice at
the top of the folder, and a folder per sample for its alignment:

```text
FAM001/
  FAM001.ped
  FAM001.GRCh38.annotated.vcf.gz (+ .tbi)   the callset, VEP-annotated: the family's SNV callset
                                            (or FAM001.GRCh38.annotated.<suffix>.vcf.gz)
  FAM001.vcf.gz (+ .tbi)                    the same callset unannotated: not read
  vep-commands.json                         the annotation's VEP commands: not read
  PROBAND/PROBAND.cram (+ .crai)            and MOTHER's, FATHER1's; optional
```

- Discover takes the annotated callset as the family's SNV callset, never the unannotated one, and
  `<sample>/<sample>.cram` (or `.bam`) as each sample's alignment; a sample without one has calls
  but no reads in the genome browser.
- The annotated callset's name may carry a suffix after `annotated` that names what else annotated
  it (`FAM001.GRCh38.annotated.gnomad41j.vcf.gz`); its index is the `.tbi` or `.csi` beside it,
  named after it. A folder with two annotated callsets (`FAM001.GRCh38.annotated.vcf.gz` beside
  `FAM001.GRCh38.annotated.gnomad41j.vcf.gz`, say) is refused (`snv_multiple_candidates`):
  Discover does not choose between them.
- It sets `source_format: haplotypecaller`, the caller the header names
  (`##GATKCommandLine=<ID=HaplotypeCaller,…`). The header also describes GATK's physical phasing,
  and the first record can be physically phased (`0|1`); the caller's name decides, so the file is
  never read as imputed genotypes, which the diagnostic views leave out. A package file the
  pipeline writes for such a family should name the caller the same way in its `snv` dataset.
- The callset's records carry no FILTER of their own (`.`, as GATK writes them without VQSR), which
  a PASS-only filter keeps; its contigs are in the order the joint calling concatenated them, which
  the import does not need sorted.

A PGT package from nf-cmgg/copgtm is laid out per tool, and holds the files Discover reads for
each dataset:

```text
FAM001/
  FAM001.ped                             the family's pedigree: the couple, the embryos, the index
  ped/combined.ped                       the pipeline's own PED: not read
  dashboard/samplesheet*.csv, pedigree.csv  the pipeline's input and pedigree table: not read
  qdnaseq/SAMPLE_cnv.csv                 QDNAseq bins (copynumber) and segments (segmented)
  apcad/EMBRYO1_APCAD_parental_data.csv APCAD: the sites the run's APCAD read, when it writes them
  split_trio/filter_trio/EMBRYO1.trio_filtered.vcf.gz (+ .tbi)          APCAD otherwise
  apcad/EMBRYO1_pcf_{mat,pat}_data.csv   PCF segments, when the run writes them
  mito/variants.annotated.txt            mtDNA-Server calls of every sample, when the run writes them
  phasing/shapeit_filter/FAM001_shapeit_rephased_final.vcf.gz (+ .tbi)  haplotypes
  phasing/haplotype_origin/PARENT_haplotype_conclusion.txt (+ PARENT_affected_normal_haplotype.csv,
                                         which a run with a sibling as its index does not write)
  cram/SAMPLE.cram (+ .crai)
  mean/SAMPLE_coverage.csv, ngsbits/SAMPLE.tsv, qualimap/SAMPLE/genome_results.txt + qualimapReport.html
  picard/FAM001_ADO_ADI.csv, rtgtools/FAM001_{cohort,imputed}_concordance.csv, king/FAM001.kin0
  pipeline_info/params_*.json, copgtm_software_mqc_versions.yml
```

**The PGT family's PED.** The family's pedigree is the PED at the top of the folder
(`FAM001.ped`), which the laboratory puts there; Discover reads no other. The pipeline's own PED
(`ped/combined.ped`) lacks the index (the relative whose haplotypes tell the affected parent's two
haplotypes apart) and gives the embryos the sex ngs-bits read, so CoGA cannot tell them from born
children; its samplesheet, `dashboard/pedigree.csv` and KING table do not make the pedigree
either. The family's PED holds every member in the six standard columns, and what a standard PED
cannot say in `key=value` columns after the sixth:

```text
FAM001  FATHER1  0        0        1  -9  role=father   carrier=1
FAM001  MOTHER1  0        0        2  -9  role=mother   carrier=1
FAM001  INDEX1   FATHER1  MOTHER1  1  2   role=proband
FAM001  EMB1     FATHER1  MOTHER1  0  -9  role=embryo
FAM001  EMB2     FATHER1  MOTHER1  0  -9  role=embryo
```

- **Roles and statuses.** `role=` gives a member's role (`father`, `mother`, `proband`,
  `embryo`, `fetus`, `relative`, `sibling`); without one, the pedigree gives it. A `fetus` is a
  pregnancy's, of a monogenic or a conventional NIPT; in a NIPT package a child of both parents of
  unknown sex that is not affected is read as the fetus. The sixth column gives
  the clinical status (`2` affected, `1` unaffected, `0` or `-9` unknown), and `carrier=1` (with
  `carrier_type=obligate` or `proven` when known) a carrier.
- **Embryos** have sex `0`, unknown before the analysis, and `role=embryo`; a child of the couple
  of unknown sex is read as an embryo without it.
- **The index** is every member but the couple (the embryos' parents) and the embryos who is no
  one's parent. The couple's child, as above, is the proband. Any other index is a relative,
  linked through its parents in the PED (the affected mother's sister under the mother's parents,
  who are then in the PED too), or through the member a `related_to=` column names, when its degree
  is not known or the phased file does not hold both of its parents: an aunt read from one
  grandparent does not help find a dominant disease haplotype, and linked to the mother she does.
  `FAM001 INDEX1 0 0 2 -9 related_to=MOTHER1` links the index to the mother by an unknown degree (`family.relationships.relatives`; several members separated by
  commas). A member with `related_to=` and no `role=` is a relative in any family's PED. A
  standard PED has no column for such a link, and tools that read only the first six columns
  ignore it.
- Discover's `pgt_index` warning says how it read each index. An index linked neither way is
  warned about (`pgt_index_unlinked`): its haplotype stays grey and is not used to find the risk
  haplotype until it is linked, with **Correct…** in Deliveries or on the family page after the
  import.

**What else Discover takes from a PGT run.**

- Indication 1 (`indications`): the region of the newest `params_*.json` (`roi`), the parent the
  run traced (`affected_parent`) under `affected_parents`, and the PED's indexes under `indexes`.
  The run does not record the inheritance model: set the indication's `inheritance_model`. The
  embryo calls read it and CoGA assumes none, so a complete `pgt` package without it is refused
  (`package_indication_model_missing`). The import records that parent and the index as affected or as proven carriers for the indication,
  as the model asks (see the manifest below); a clinical status in the PED's sixth column wins.
- Not imported: the embryo-only VCFs (`split_trio/extract_embryo/`), the pipeline's HTML plots and
  the `dashboard/` copies. The PCF segmentation is read from its table only: a run that only draws
  it in `apcad/EMBRYO1_pcf_apcad_plot.html` gets no PCF track, and Discover leaves the `pcf`
  dataset off.

**APCAD** is read from the run's own table of the sites it read for each embryo, where the run
writes one (`apcad/EMBRYO1_APCAD_parental_data.csv`: parents homozygous for opposite alleles,
embryo read deep enough; the owner's decision of 2026-10-30). It takes from `raw_AF` the embryo's
allele fraction (its `AF` column is the cohort's), from `source` the parent the alternate allele
came from (`mat`, `pat`), and its FILTER and QUAL. These are the points the laboratory's own APCAD
plots and the PCF segments rest on, and the table imports in seconds. An embryo without one is
read from its trio VCF: every site at which only one parent carries the alternate allele. A table
whose `Indiv` column names another sample than its entry's fails validation
(`apcad_table_sample_mismatch`).

**The segregation table.** Beside that table, an embryo's entry names its segregation table
(`segregation:`, `apcad/EMBRYO1_APCAD_segregation_data.csv`). Discover writes the line where the
run has one, but not into a manifest that already declares the `apcad` dataset, whose entries it
keeps as they are: there, add it to each embryo's entry by hand.

- The table holds the sites where one parent is heterozygous and the other homozygous (`source`
  2A/2B: the mother heterozygous; 3A/3B: the father; A: the homozygous parent carries the
  alternate allele), read into the embryo's `apcad_segregation` track.
- Each site is stored at the embryo's fraction of the allele the homozygous parent does not carry
  (`raw_AF` for B, one minus it for A), with the heterozygous parent as its origin; a read serves
  each site's group beside it.
- The genome and chromosome views draw them as the *Parental origin* track, which tells
  heterodisomy from isodisomy on an aneuploid chromosome.
- The table is checked with the APCAD files, before any track is replaced. One without a site of
  group 2 or 3 is refused; one whose `Indiv` names another embryo fails validation like the APCAD
  table. The track is read only: a BED upload of it is refused.

**The mtDNA-Server table** (`mito/variants.annotated.txt`) holds the chrM calls of every sample
the run analysed, one row per variant per sample; its `ID` column names the sample's chrM BAM. The
run writes no chrM VCF.

- Discover gives each member with rows in the table a `mito` entry naming the table and that ID
  (`table`, `table_id`: `EMBRYO1.depth_10x_chrM.bam` is EMBRYO1's), and says which IDs name no
  member.
- The import writes each member's rows as its chrM VCF (the genotype, `Coverage` as depth,
  `VariantLevel` as heteroplasmy level) with their own annotation, and reads them as a chrM VCF and
  its mutserve annotation. A row whose allele is not one base (mutserve's `D` for a deletion) is
  not read as a call. An entry whose ID holds no call fails validation (`mito_table_rows_missing`).
- The `Phylotree17_haplogroups` and `Phylotree17_clades` columns count the PhyloTree 17
  haplogroups and clades that carry a variant. Such a number, written with or without a decimal
  (`471`, `471.0`), is kept as that count (`haplogroup_count`, `haplogroup_clade_count`), never
  read as a haplogroup, so the table gives no sample a haplogroup.

A monogenic NIPT package from the NIPT-M pipeline holds a one-sample VCF per parent: the
maternal plasma's (cfDNA) and the father's, both called by Mutect2 in tumour-only mode. A
per-target coverage table per sample gives each capture target's depth, and each sample's CRAM
its aligned reads:

```text
NIPTFAM1/
  nipt_trio.ped              the father, the mother (her sample is the plasma) and the fetus
  CFDNA1.mutect2.vcf.gz      the plasma's calls
  FATHER1.mutect2.vcf.gz     the father's calls
  coverage_CFDNA1.txt        per-target coverage of the plasma
  coverage_FATHER1.txt       per-target coverage of the father
  CFDNA1_consensus.minreads2.mapped.filtered.cram (+ .crai)   the plasma's reads
  FATHER1_consensus.minreads2.mapped.filtered.cram (+ .crai)  the father's reads
```

When Discover finds no joint SNV VCF, it looks for such a pair: a PED child without a VCF of its
own (the fetus) whose mother and father each have a one-sample VCF named after them
(`<sample>.vcf.gz` or `<sample>.<anything>.vcf.gz`), in the package folder or one folder down. It
takes the mother's sample as the maternal-plasma cfDNA and drafts a NIPT manifest:
`analysis_type: monogenic_nipt`, `assay: nipt_cfdna` on the plasma's sample, the two VCFs under
`datasets.snv.per_sample`, the coverage tables it finds (`coverage_<sample>.txt` or `.tsv`,
in the same places) under `datasets.coverage.per_sample` as `target_table`, and each parent's
aligned reads under `datasets.alignments.per_sample`, so the genome browser shows the plasma's and
the father's reads under their calls: a CRAM (or BAM) named after the sample (`<sample>.cram`, or
with the pipeline's tags after a dot or an underscore, `<sample>_<anything>.cram`), in the same
places, with its index beside it (`<file>.crai` or `<name>.crai`; `.bai` for a BAM).

- Its warning (`nipt_pair_detected`) names the samples it took for the plasma and for the father:
  check both before the import.
- A parent's alignment is not proposed when several files are named after the sample (which one
  holds its reads is the person's to say), or when the file has no index beside it; a warning says
  which (`nipt_alignment_not_proposed`). A file named after another member whose ID begins with the
  parent's (`CFDNA1_2_….cram` of `CFDNA1_2`) is that member's, not the parent's.
- A VCF whose one column is named neither after its sample nor after its entry's `vcf_sample`
  (another tube's name, say) is warned of too (`nipt_vcf_column_named_otherwise`), as in
  validation.
- A parent's VCF that Discover cannot read (cut short, damaged, not gzip) is refused by name
  (`dataset_vcf_unreadable`), and no pair is drafted from it.

How the pair is imported: [Monogenic NIPT pairs](#monogenic-nipt-pairs).

A conventional NIPT package holds the output of ccnv, the laboratory's copy-number tool for shallow
whole-genome sequencing, in its prenatal mode: per maternal plasma its bins, segments, calls and QC
file, beside the package file or in a folder named after the sample:

```text
CNIPTFAM1/
  coga-package.json
  CFDNA1_bins.bed.gz (+ .tbi)       each 100 kb bin's log2 ratio, z-score and weight
  CFDNA1_segments.bed.gz            the segments, their call, expected ratio, implied fetal fraction
  CFDNA1_calls.vcf.gz               the gain and loss calls, with the run's results in the header
  CFDNA1_qc.json                    read metrics, fetal fractions, fetal sex, sex-chromosome call
  CFDNA1_calls.bed.gz, CFDNA1_segments.vcf.gz, CFDNA1_plot.html   copies and ccnv's plot: not read
  pipeline_info/params_*.json, software_versions.yml
```

Without a package file or a PED, Discover reads such a folder (`<sample>_qc.json` with the sample's
bins beside it, at the top, in `<sample>/` or under `ccnv/`) as a conventional NIPT: the sample is
the maternal plasma, the mother of the pregnancy, female, tagged `assay: cnipt_cfdna`, and the
manifest gets `analysis_type: conventional_nipt` and the `ccnv` dataset. Its warning
(`ccnv_plasma_proposed`) says so; no fetus is proposed, as its ID would be invented. How the output
is imported: [Conventional NIPT](#conventional-nipt-ccnv).

**How Discover picks files.**

- A long-read package's per-sample SNV or NeedlR file counts as the family's callset only when the
  family has one sample. With two or more samples and no joint VCF, Discover proposes one VCF per
  sample (`per_sample`) and names a sample that has none.
- For the long-read pipeline's annotated SNV files it sets `source_format` to the caller every
  file's header names (`deepvariant` for `##DeepVariant_version`) and, when the header declares
  them, `exclude_filters: [RefCall, NoCall]`. It does the same for a family VCF of a caller's own
  calls whose header names the caller ([Small-variant callsets](#small-variant-callsets)):
  DeepVariant's, merged and phased or not, as `deepvariant`; a short-read WGS family's GATK
  callset as `haplotypecaller`. A file whose header declares genotype posteriors (FORMAT `GP`) or
  names an imputation or statistical phasing tool (GLIMPSE, Beagle, IMPUTE, Minimac, SHAPEIT) is
  left to the loader, which reads it as imputed. Any other file whose header names no caller, or
  files whose headers do not name the same one, get no `source_format`: validation refuses them
  until the delivery names the caller (**Correct…**; `dataset_callset_unnamed`, or
  `dataset_per_sample_unsupported` for per-sample files). A file whose header Discover cannot read
  (cut short, damaged, not gzip) is refused by name (`dataset_vcf_unreadable`, naming a sample's
  file's sample), and the block is drafted without a `source_format`.
- A resumed Nextflow run writes an execution report, a trace and a params file at every start,
  failed ones included. For `pipeline_info` Discover names the records of the last run whose
  execution report says it completed (`Workflow execution completed successfully`, read from the
  report's first MiB): its report, the trace of the same time stamp, and the params written at its
  start. Its message names that run. With no report saying so, it names the newest of each. A PGT
  package keeps the newest of each, because its region and traced parent come from the newest
  params.
- Discover names the files it looks for after the family and sample IDs, and looks for them in the
  package folder only (`package_path_within` in
  [family_package_common.py](../backend/app/services/family_package_common.py)). An ID is read as
  written: a `*`, `?` or `[` in it matches only itself, so one sample never takes another's file,
  and a leading `~` is part of the name, not the home folder. An ID is no path (the ID rule,
  [Validation](#validation)): one holding a `/` or a `\`, or that is `.` or `..`, is refused
  (`family_id_invalid`, `sample_id_invalid`) before Discover looks anything up under it, so no file
  named after an ID lies outside the package.
- These count as absent, as validation refuses them: a PED, a NIPT VCF or a dataset's file that is
  a symlink leading out of the package, or that loops; and a long-read per-sample entry that loops.
  A folder named like a PED (`FAM1.ped/`) is no PED to Discover or the package list.

**A package folder that is a symbolic link is reported.** The package list and Discover read some
of a package's folders by their layout: `ped/`, a long-read dataset folder (`snv/`, `sv/`, `cnv/`,
`repeats/`, `paraphase/`, `mito/`), a folder in one (a sample's, `snv/HG002/`) and a folder in
that. When one of them is a symbolic link they follow it, wherever it leads: a PED or per-sample
folder behind it lists the package, and Discover proposes a member from a linked per-sample
folder, though what it holds may be another family's.

- Discover and validation (a dry run, and the import, which runs it) report each such link as a
  warning (`package_folder_link`): the folder in the package, and where it leads, as a path
  relative to the import folder that holds it (`COUPLE2/snv/HG003`) or as "a folder outside the
  import folders". A message never names an absolute path.
- Nothing under a link is looked into, and a link to no folder is not reported.
- The owner chose a warning over a refusal (`package_folder_link_issues` in
  [family_package_source.py](../backend/app/services/family_package_source.py)). The guards above
  still hold: a file the manifest names, or Discover looks for, through a link leading out of the
  package is not read.

### The manifest

The manifest is the one CoGA keeps for the import ([above](#a-manifest-kept-in-coga)), made from
the delivery's package (`coga_package_manifest.package_manifest`); Discover drafts one in the same
form for what a package file leaves out. It is described here as the import reads it.

Every path the manifest names is relative to the package folder, or an absolute path inside it.
Validation refuses with 400 a path that leads out of the package (an absolute path elsewhere,
`..` that climbs out, a symlink that leads out), one that starts with `~`, and one through a
symlink loop (`_resolve_package_path` in
[family_package_common.py](../backend/app/services/family_package_common.py)). CoGA reads no home
folder. A `~` further on in a path is part of a name. The guard
finds a loop by looking the resolved path up, so Python 3.12 (whose `Path.resolve` raises on a
loop) and 3.13 (whose does not) refuse it alike.

```yaml
schema_version: 1          # must be 1
family_id: FAM001          # defaults to the folder name
analysis_type: monogenic_nipt   # optional
reference: GRCh38_no_alt_analysis_set.fasta   # optional: the FASTA the pipeline aligned to
purpose: control           # optional: patient (the default), control, eqa or training

indications:               # optional: what the family is analysed for, at most five
  - label: Cystic fibrosis # optional: its name; without one, its region's
    roi: CFTR              # optional region of interest
    inheritance_model: AR  # AD, AR, XLD, XLR or mitochondrial
    # clear_donor: egg     # under XLR only: the egg donor is not a carrier (sperm: the donor is unaffected)
    causal_variants:       # optional, at most two: as in a VCF, or a name in words alone
      - {chr: chr7, pos: 117480100, ref: G, alt: A, name: c.10G>A, carried_by: father}
      - {name: Deletion of exons 2 and 3, carried_by: mother}
    affected_parents: [MOTHER]   # the parent(s) whose condition the PGT tests for
    indexes: [INDEX1]            # the relative(s) the risk haplotype is read from
    members:                     # a member's statuses for this indication
      FATHER: {carrier_status: carrier, carrier_type: proven, carrier_test: {variants: [1], report: R-1}}

family:                    # optional: member states, extra members and relationships
  members:
    FATHER: {clinical_status: unaffected, carrier_status: carrier, carrier_type: proven}
  add_members:             # members the PED lacks, read as extra PED rows
    - {sample_id: INDEX1, sex: female, role: relative}
    - {sample_id: CHILD1, sex: male, father: FATHER, mother: MOTHER, role: proband}
  relationships:
    couples:
      - partners: [FATHER, MOTHER]
        context: reproductive
    parent_child:
      - child: PROBAND
        parents: [FATHER, MOTHER]
    relatives:             # related through a member by an unknown degree
      - member: INDEX1
        related_to: [MOTHER]
    same_individual:       # two samples of one person
      - samples: [CFDNA1, PLASMA1]

individuals:
  PROBAND:
    hpo:
      present: [HP:0001250]
      absent: [HP:0004322]

datasets:
  snv:
    family_vcf: snv/family.annotated.vcf.gz
    index: snv/family.annotated.vcf.gz.tbi
    annotation_tsv: snv/annotation/FAM001_annot.tsv.gz   # optional VEP table
  sv_needlr:
    family_vcf: needlr/family.sv.annotated.vcf.gz
  wisecondorx:
    per_sample:
      SAMPLE1: {bins: wisecondorx/SAMPLE1/bins.bed, segments: wisecondorx/SAMPLE1/segments.bed}
  ccnv:                    # a conventional NIPT's maternal plasma (analysis_type: conventional_nipt)
    per_sample:
      CFDNA1: {bins: CFDNA1_bins.bed.gz, segments: CFDNA1_segments.bed.gz, calls: CFDNA1_calls.vcf.gz, qc: CFDNA1_qc.json}
  coverage:
    per_sample:
      SAMPLE1: {bed: coverage/SAMPLE1.coverage.bed, content: read_depth}   # or log2_ratio
  cnv:
    per_sample:
      HG002:
        vcf: cnv/HG002/annotation/HG002_annot.vcf.gz
        copy_number_bedgraph: cnv/HG002/HG002.Sample0.copynum.bedgraph
        maf_bigwig: cnv/HG002/HG002.HG002.maf.bw
```

`indications` lists what the family is analysed for, in order: the first is indication 1. A family
has at most five; validation refuses a manifest that names more (`manifest_indications_too_many`).
An indication's `roi` is its region of interest: a gene (its symbol, an Ensembl gene or transcript
ID, or a RefSeq accession) or a region such as `chr7:117480025-117668665`. The import looks a gene
up in the assembly of the import's project, or else of the existing family, on its chromosome
before a copy on an ALT contig, as the family page does. A manifest that names indications makes
them the family's (`family_indications`): each with its label (without one, its region's name: its
gene, or the genes a region lies in), its
region, its inheritance model, the donor it states to be without the disorder and its causal variants, and
each member of the package's PED with its statuses for the
indication, the carrier test they rest on and its role as the affected parent or the index
(`family_indication_members`). A
manifest's only indication starts from the members' own statuses; beside another, none does: each
holds only what it states and what its model derives (the owner's decision of 2026-12-18). The PGT
embryo calls and the NIPT coverage check read the indications' regions, so after such an import
each indication has the region the manifest names or none:

- An `roi` the import does not find, or an indication without one, leaves the indication without a
  region. The import warns (`manifest_roi_unresolved`) and names the region it cleared and, for a
  gene given by a former name or an alias ([Gene names](#gene-names)), the symbol to enter. No embryo
  is called until the region is set again, on the family page or in a corrected package
  (**Correct…**).
- The dry run and the delivery's check look the region up the same way and give the same warning
  ahead of the import. With no project and no existing family to look it up in, they say it was
  not checked (`manifest_roi_not_checked`).
- An indication of the family beyond those the manifest names is removed. The import warns
  (`manifest_indication_removed`) and names it; the dry run and the delivery's check say so ahead.
- A manifest without indications leaves the family's as they are.
- Each change the import makes to the indications is on the family's clinical audit trail
  (`family_indications_set`), with the indications before and after, as a save on the family page
  and a PED upload's are.
- A family that holds another analysis and an indication with a region keeps its indications, as
  it keeps a member's known values: a package of one of its analyses gives them only to a family
  without a region, and a region that does not resolve clears nothing (the dry run's and the
  delivery's warning `manifest_roi_unresolved` then says the family keeps its region). A package
  whose indication states what the family's indication of the same number does not hold is refused
  before anything is written (`package_indication_conflict`), in the delivery's check too, and no
  choice approves it: a `roi` that resolves to another locus, another `inheritance_model` or
  `clear_donor`, other causal variants, or a member's status, carrier status, carrier test or role (the affected
  parent, an index) that the indication states or its model derives otherwise; or an indication the family does
  not hold. What the
  package does not state is not compared. Correct the package's indication, or change the
  indication on the family page first. Where an indication the family keeps states a donor to be
  without the disorder and the package, which has an embryo, does not state it, the import warns, as the
  dry run and the delivery's check do (`manifest_clear_donor_kept`): the calls read the statement for this
  package's embryos too.

`reference` is the reference genome the pipeline aligned to, the package file's `reference`. The
import records its FASTA's name (without a path before it) as the Reference assembly of the
annotation manifest of the package's analysis, under the modality `package`, beside the
`##reference` of its VCF headers ([annotation-provenance.md](annotation-provenance.md)).

An indication's `affected_parents` names the parent whose condition the PGT tests for (the PGT
pipeline's `affected_parent`, which Discover copies). Its `indexes` names the index, the relative
whose haplotypes the risk haplotype is read from (for a folder's PED, Discover names every member
but the couple and the embryos who is no one's parent). Each gets, for the indication, the status
its inheritance model asks, which the haplotype analysis reads to find the risk haplotype:

| Model | Affected parent | Index |
| --- | --- | --- |
| AD, XLD | affected | affected |
| AR | proven carrier | affected (under a recessive model the index is the affected child or relative) |
| XLR | mother: proven carrier; father: affected | male: affected; female: proven carrier; sex not recorded: none |
| mitochondrial | none | none |

- A status recorded for the parent or the index wins: under the indication's `members`, and for a
  manifest's only indication also under `family.members` or in the PED (for the index also a
  `clinical_status` given in `family.add_members`). Where it contradicts the model, validation warns.
- An index recorded with a carrier status, as a carrier or as not a carrier, is not recorded as affected
  unless its clinical status says so: it is a relative who was tested, and read as affected it would name the
  haplotype it has as the disease haplotype. Validation says so (`pgt_index_tested_relative`). Nor is an affected
  parent recorded as not a carrier (`pgt_affected_parent_status_conflict`).
- Validation reads the package alone. A family that holds another analysis keeps each status it knows and the
  package leaves out, and for a manifest's only indication the import derives over those too: its result tells
  the statuses it derived, in place of those validation announced. The next package is compared with the family's
  indications in the same way.
- Without an inheritance model the indication derives no status, and validation says the model is
  missing.
- `clear_donor` gives no member a status: a donor is no member. Validation refuses it under a model other
  than XLR (`manifest_clear_donor_model`).
- Validation lists each status it derives as a warning, and says when an index gets none. A
  derived carrier status names the model in the indication member's `carrier_evidence`.
- The index must be a member, and not the affected parent. A member an indication's `members`
  names must be a member of the family too.
- The statuses an indication states or derives are the indication's alone: the members' own
  statuses, which the pedigree and the members table show, stay as the package gives them.
  A manifest's only indication starts from the members' own; the embryo calls read the indication's.

Under AR both parents of an affected child are obligate carriers. Where the index is the
embryos' parents' child and affected (derived or recorded), the parent the run did not trace is
recorded as a proven carrier too (the owner's decision of 2026-10-30), its `carrier_evidence`
naming the indication's `indexes`, and validation lists it (`pgt_index_parent_status`). A status
recorded for that parent wins, as above. An index that is not the couple's child says nothing of
the other parent.

`family.add_members` names the family's members: each one PED row, with its `sex` (default
unknown), `clinical_status` (default unknown), its `role` and, when given, its `father` and
`mother`. Every check and the stored pedigree treat these rows as a PED's. A member listed twice
is an error; its carrier states go under `family.members`. Other links go under
`family.relationships`, which may only name members. A member without a `role` gets one from the
pedigree, as a PED row does: father or mother when it is one, else embryo, proband or sibling.

`family.relationships.relatives` links a member to the family through another member by an
unknown degree: a PGT index known only to be on the mother's side, say, or related to both
parents. The pedigree draws the link as a dotted arc with a question mark. The haplotype track
colours the member along the genome when it turns out to be the linked member's parent or child,
sharing one of that member's haplotypes along nearly every chromosome. A more distant relative is
coloured across the ROI and 3 Mb on each side when the markers on both sides show it carrying the
same one of the linked member's haplotypes, and is grey elsewhere (see
[haplotype-segregation-analysis.md](haplotype-segregation-analysis.md)). These links are errors,
since the family editor would refuse the family's every later edit: a member linked to itself;
two members the PED or the manifest already records as parent and child or as a couple (a
child's parents count as one); the same pair linked twice.

`family.relationships.same_individual` links two samples of one person (`samples`, the two IDs):
the plasmas of a monogenic and a conventional NIPT of one pregnancy under two sample IDs, or the
plasmas of two pregnancies of one woman, say. The pedigree draws them as one symbol labelled with
both IDs, and Sample QC expects their genotypes identical, but never a maternal plasma's: a mixture
of the mother's and a fetus's DNA, which no relatedness check reads. Two plasmas of one woman are
one person, never one pregnancy. One of the two may be a member of another analysis's package that the family already
holds ([Two samples of one person](#the-existing-familys-members)). These links are errors
(`manifest_same_individual_link_invalid`): a sample linked to itself; two members also linked as
parent and child, as a couple or by an unknown degree; the same pair linked twice; a sample whose
ID differs from a member's only in case (a sample is named as its ID is written).

`analysis_type: monogenic_nipt` marks a monogenic NIPT family (see
[monogenic-nipt.md](monogenic-nipt.md)). Its `samples` entry for the maternal plasma says
`assay: nipt_cfdna` (without one, CoGA takes the mother's sample), and may name the capture panel
as `assay_panel`, which scopes the NIPT artifact list. The assay is added to the sample's
`assays`; the panel is kept as the package's analysis's (`samples.metadata.assay_panels`, keyed as
the family's package records are), so a conventional NIPT of the same plasma that names a panel of
its own leaves the monogenic NIPT's artefact list as it was: that list reads the monogenic NIPT's
panel only. A dataset can be switched off with `enabled: false`.

The `snv` dataset takes three optional settings:

- `source_format`: the callset the calls are stored as. For direct calls, the caller that made
  them (`haplotypecaller`, `mutect2`, `clair3`, `deepvariant`, or any other caller's name); for
  imputed genotypes, `glimpse2`. With `auto`, the default, the loader reads it from the file
  ([Small-variant callsets](#small-variant-callsets)), and validation refuses a family VCF whose
  caller neither the dataset nor its header names (`dataset_callset_unnamed`). A value that is not
  a callset's name is refused (`dataset_callset_invalid`). A per-sample callset of germline calls
  must name its caller ([below](#per-sample-callsets-of-a-long-read-couple)).
- `exclude_filters`: FILTER values to drop at import, such as `[RefCall, NoCall]` for a
  DeepVariant whole-genome callset. A record is dropped only when all its FILTER values are in
  the list.
- `vcf_sample`: the VCF column to use, when the caller named the sample column after its input
  file. CoGA already strips known tool suffixes; a column that matches no family sample fails the
  import. It is for a file with one sample column: a family VCF with several columns whose
  `vcf_sample` would bind two of them to one sample is refused (`dataset_vcf_sample_shared`, and
  by the import), so one member's genotypes are never stored as another's. Leave it out of the
  entry of a multi-sample file; each column resolves by its own name.

A `coverage` entry that names a BED (`bed:`) declares what it holds: `content: read_depth` for
read depths, `content: log2_ratio` for log2 ratios against the sample's baseline. The import
keeps it with the track (`sample_interval_track_sources.metadata.content`,
[database.md](database.md)), and it decides how the track is read: the coverage chart draws read
depth on a depth axis and a log2 ratio on its log2-ratio axis, and the readers that take coverage
as depth read only a BED declared as read depth ([below](#where-each-dataset-lands)). An entry
without `content` imports as `unknown`, and validation warns (`coverage_content_undeclared`): the
track is drawn on its own range without an axis, with a note, and never read as depth. Any other
`content` is an error (`coverage_content_invalid`). A per-target coverage table (`target_table:`)
declares nothing: it holds each target's depth.

#### Causal variants and carrier tests

An indication names at most two `causal_variants` (REQ-PGT-016;
[causal_variants.py](../backend/app/schemas/causal_variants.py)). Each has its chromosome, position,
reference and alternate allele together, as in a VCF, or a `name` in words alone where it has no single
position; with the first, the `name` is its HGVS name. `carried_by` names the embryos' parent who carries it.
The alleles are held in their minimal form, as a variant's key is, so two spellings are one variant. A
member's `carrier_test` gives the `variants` its test looked for, by their number, and the `report`'s number.
No embryo call reads either, and CoGA gives no genotype of an embryo at a causal variant.

- A variant on another chromosome than the indication's region of interest, one beyond the end of its
  chromosome, or the same variant twice refuses the package before anything is written
  (`package_causal_variant_misplaced`), in the dry run and the delivery's check too. Where no region resolves,
  the chromosome is not compared. One on that chromosome outside the region is imported with a warning
  (`package_causal_variant_outside`): a causal variant may lie beside the region the haplotypes are read at.
- **An import never writes over what the family holds.** It replaces the family's indications and their members'
  statuses, but fills in causal variants and carrier tests only where the family's indication of that number
  holds none ([family_package_causal_variants.py](../backend/app/services/family_package_causal_variants.py)).
  Where the package states others, the family's stay and the import warns which it did not take
  (`manifest_causal_variants_kept`): change them on the family page if the package is right. Neither can stay
  where the package makes it wrong: the variants when its region is on another chromosome, a member's test when
  it gives the member another carrier status or does not list it, or when the variants it names go. The import
  then removes them and says so (`manifest_causal_variants_removed`). Where the package gives another region and
  they stay (another gene of the same chromosome, or a variant named in words), the import warns to check that they
  belong to it (`manifest_causal_variants_region`). The indications before and after are on the clinical audit trail.

### Small-variant callsets

A family's small variants are stored per callset (the ClickHouse `source`), and a callset of direct
calls is named by the caller that made it
([small_variant_callsets.py](../backend/app/services/small_variant_callsets.py)):

- `haplotypecaller` (GATK HaplotypeCaller: short-read WGS), `mutect2` (GATK Mutect2: a NIPT
  plasma's calls), `clair3` and `deepvariant` (long-read WGS);
- any other caller a package or an upload names: lower-case letters, digits and underscores,
  starting with a letter, 2 to 32 characters (`CALLSET_NAME`).

Which caller a pipeline runs can change with its preprocessing, so the name comes from the package,
the upload or the file's header, never from the kind of analysis. Beside the direct callsets sit
callsets read by rules of their own: the imputed genotypes (`glimpse2`, `shapeit`), the mtDNA calls
(`mito`) and a monogenic NIPT pair's per-sample calls (`nipt`). A family VCF is stored as a direct
callset or as `glimpse2`, never as `mito`, `nipt` or `shapeit` (`is_family_vcf_callset`; validation
refuses it, `dataset_callset_invalid`).

#### Several analyses in one family

A family may hold several analyses, on the same DNA or on different samples of one person (linked
as the same individual): short-read and then long-read WGS, a monogenic and a conventional NIPT of
one pregnancy, the NIPTs of several pregnancies of one woman. Each is imported from its own package
(the second with update) and signed out on its own, and each stays apart from the others (the
owner's decisions of 2026-11-20 and 2026-11-21):

- **Each analysis has a key.** An analysis is keyed by its `analysis_type`; a monogenic or a
  conventional NIPT by its type and the pregnancy its package names (`pregnancy_id`, required for a
  NIPT, refused for any other analysis: `monogenic_nipt:ZW1`). The family's analyses
  (`families.metadata.analyses`), its package records, its reviews, its annotation manifests, its
  import marks and its sign-outs are keyed by it. A monogenic and a conventional NIPT that name the
  same pregnancy are one pregnancy; a package that names a pregnancy the family holds imports that
  pregnancy's analysis again (with update or overwrite), and one that names another pregnancy is a
  new analysis beside the others.
- **Each pregnancy keeps its data as its own.** The sources of a pregnancy's small variants,
  coverage and ccnv output carry its pregnancy (`family_package_records.suffixed_source`:
  `nipt_p1a2b3c4d`, `ccnv_p…`, `web_p…`), so the father's calls of one pregnancy are never
  another's and an import of one pregnancy replaces nothing of another; the readers read such a
  source as the one it is kept for (`source_base`). A maternal plasma and a fetus (role `fetus`) are
  one pregnancy's: an import of another pregnancy whose package lists one of them is refused before
  anything is written. A plasma is read as the import reads it, whether or not its `assay` is
  given: a sample tagged `nipt_cfdna` or `cnipt_cfdna`, a monogenic NIPT's PED mother, and each
  sample of a `ccnv` dataset. Two plasmas of one woman, linked as the same individual, are one
  person, never one pregnancy.
- **What is stated of the pregnancy.** An import gives a NIPT the facts of its own package
  (`pregnancy_facts`, [coga-package.md](coga-package.md#the-pregnancy-of-a-nipt)) once its datasets are
  in: one that states none leaves them not stated, as the package can be of another blood sample than
  the one before it, and an import that is undone leaves those of the data put back. Facts an analyst
  saved on the NIPT page no import replaces: when the package states others, or none, the delivery's
  check and the import warn (`package_pregnancy_facts_not_taken`). Each change is a clinical audit event
  (`pregnancy_facts_set`; [clinical-traceability.md](clinical-traceability.md#the-pregnancy-of-a-nipt)).

- **No two analyses share a storage source.** An import is refused before anything is written when
  its package would store data under a source another analysis's package record lists
  (`family_package_records.source_collisions`): a small-variant callset of the same caller (both
  DeepVariant), or a dataset of a fixed source (`mito`, `trgt`, `paraphase`, the coverage BEDs'
  `web`, `hificnv`, `needlr`…). The message names the source and the analysis that holds it: leave
  that dataset out of the package, or, for small variants, name its caller differently
  (`source_format`). So one analysis's import never replaces, skips or claims another's data. A
  record keeps the sources it listed when its analysis is imported again: a dataset the new package
  leaves out keeps its rows, which stay that analysis's. A small-variant callset whose caller CoGA
  cannot read from its VCF at the time is refused beside another analysis rather than stored
  unchecked. The delivery's check names a shared source, or another pregnancy's plasma or fetus,
  before it is approved (`package_shared_with_another_analysis`).
- **Each analysis is read on its own** ([analysis_scope.py](../backend/app/services/analysis_scope.py)).
  A family with two or more analyses whose records list a small-variant callset of their own is
  read one analysis at a time: its small-variant list, filters, counts, ranking, export,
  statistics and the evidence and drift of its reviews read that analysis's callsets, and the
  members only another analysis's package lists are neither required nor read by an inheritance
  filter. The request names the analysis (`analysis=`), whether or not it names a callset
  (`source`, read among the analysis's own: another analysis's callset reads nothing); one that
  names none is refused (422). The whole family's Sample QC, which reads the genotypes of one
  callset it chose and no review, is the one reading of such a family that names no analysis. The
  pages offer the analysis to read beside the family's name, the one imported last first. A
  family whose one analysis holds small variants (a monogenic NIPT beside a conventional one) is
  read as that analysis without naming it. The structural-variant list, its count, export,
  reviews and their summary are read the same way among the analyses whose records list an SV
  caller of their own (the conventional NIPT of each pregnancy): named when the family holds
  several, else that one analysis's; the SV page, the presence check, the genome view's SV track
  and the Circos plot name it. Another reading of the SVs (the genome view's per-sample
  availability, the variant summary's SV counts) reads every analysis's. The mtDNA page reads the
  analysis whose package holds the mtDNA calls; the monogenic NIPT page its own.
- **The list names the members without calls.** A member an analysis's package lists but whose
  sample its callset does not hold (long-read WGS of the proband alone, its PED listing the
  parents) has no call in any row of that analysis. An inheritance filter reads a call it does not
  find as no ALT allele: the de novo / dominant, homozygous recessive, X-linked and compound-het
  filters read an unaffected member without calls as reference, so they cannot leave out a variant
  inherited from that member, and keep no variant when an affected member has none. The filter is
  kept as it is, and the list says so (the owner's decision of 2026-11-20): the small-variant
  page's response names those members (`members_without_calls`, with each one's role and how an
  inheritance filter reads it), the page warns while an inheritance filter that reads them is
  applied and mentions them otherwise, the Inheritance section says what the filter does with
  them, and the export names them in its last column (*Members without calls*), on every row.
  CoGA finds them in a fixed sample of the rows the list reads, the 2,000 with the smallest
  storage keys (`family_members_without_calls`, sampled as the Sample QC's genotypes are): a member
  holds calls when it has a called genotype (`0/0`, `0/1`, `1/1`, a haploid call) at one of them;
  a no-call (`./.`) is none. A member whose sample the callset holds has a called genotype at
  nearly every site of a joint callset and at its own variant sites in a callset of one file per
  sample, so the sample finds it. Each API process keeps the samples with calls per query and the
  family's small-variant data version (`small_variant_called_samples`), so the sample is read once
  per write of the family's variants, not on every page; the members named are taken from it on
  every request, so a member shown or hidden is named or left out at once.
- **A review is the analysis's** it was made in; a sign-out freezes and checks its own analysis's
  data, reviews and evidence ([clinical-traceability.md](clinical-traceability.md)).
- **The family's indications are kept**: a package of another analysis gives them only to a
  family without a region, and is refused when its indications state otherwise
  (`package_indication_conflict`). A member it
  adds whose sample ID another family holds is refused before the family is marked.
- **A person sampled twice is one person.** *Expanded carrier screening* reads a partner on each of
  their samples the analysis reads, a call of either counting (`_carrier_partners`). The Variant
  Explorer counts the person once ([database.md](database.md), "The variant carrier summary"). Of
  a parent sampled twice, the monogenic NIPT reads the plasma and the father its package lists
  ([monogenic-nipt.md](monogenic-nipt.md)), and the PGT analysis the sample with phased genotypes
  ([haplotype-segregation-analysis.md](haplotype-segregation-analysis.md)).

A package's `snv` dataset and an upload name their callset (`source_format`), and that name is used
as given. With `auto`, the default, the loader reads it from the family VCF
(`variant_upload_files._detect_small_variant_format_from_upload`):

1. The caller the header names (`caller_from_vcf_header`, read without regard to case). It decides
   even for a GATK callset whose header says it was phased and whose first record is physically
   phased.

   | Header line | Callset |
   | --- | --- |
   | `##GATKCommandLine=<ID=HaplotypeCaller,…` or `##GATKCommandLine.HaplotypeCaller=` | `haplotypecaller` |
   | `##GATKCommandLine=<ID=Mutect2,…`, `##GATKCommandLine.Mutect2=`, `##source=Mutect2` or `##MutectVersion=` | `mutect2` |
   | `##DeepVariant_version=` or `##source=DeepVariant` | `deepvariant` |
   | `##source=Clair3` or `##clair3_version=` | `clair3` |

   A header that names two different callers (a merge of two callers' files) names none.
2. Else `glimpse2`, when the first record carries genotype posteriors (FORMAT `GP`), or phased
   genotypes in a file whose header or name says it was phased.
3. Else the file is refused (400, *"CoGA cannot tell which caller made this small-variant VCF …"*,
   `UNNAMED_CALLER_MESSAGE`). CoGA never stores a callset under a guessed name: name the caller (the
   dataset's `source_format`, or the upload's callset) and load the file again. Package validation
   refuses such a file before anything is written (`dataset_callset_unnamed`).

A header that names a caller over imputed or statistically phased genotypes (genotype posteriors in
the first record or declared in the header, or an imputation or phasing tool on a header line that
declares no field: `header_shows_imputation`) is refused the same way (`AMBIGUOUS_CALLER_MESSAGE`),
as Discover leaves it unnamed: stored as either, imputed genotypes would read as calls, or calls as
imputed.

The caller's version is recorded from the same header in the annotation manifest of the
package's analysis ([annotation-provenance.md](annotation-provenance.md)). A reader that reads one callset of a family
(the Sample QC's genotypes, the ancestry estimate) takes the direct calls first (`clair3`,
`deepvariant`, `haplotypecaller`, `mutect2`, then any other by name), then a monogenic NIPT's
per-sample calls, then the imputed genotypes (`callset_preference`). Of several callsets of the
same kind, the Sample QC reads the one with calls for the most of its members, read at a fixed
sample of its sites (`_choose_covering_source`): a short-read trio beside a long-read proband is
checked on the trio's. The Sample QC of one analysis's sign-out chooses among that analysis's own
callsets and checks its own members.

### Where each dataset lands

| Dataset | Stored as |
| --- | --- |
| `snv` | small variants (ClickHouse), with the VEP table if given (VEP's `--tab` output, or its default output, whose `Extra` column's `KEY=VALUE` fields are read as the `--tab` columns). A family VCF as the callset of its caller, or as imputed genotypes ([above](#small-variant-callsets)). A monogenic NIPT pair's one-sample VCFs (`per_sample`) as one callset, source `nipt` ([below](#monogenic-nipt-pairs)); a long-read couple's one-sample VCFs (`per_sample`, `source_format` naming their caller, such as `deepvariant`) as one callset under that name ([below](#per-sample-callsets-of-a-long-read-couple)) |
| `sv_needlr` | structural variants (ClickHouse), source `needlr`, from one family VCF or one VCF per sample (`per_sample`), each file's calls bound to its sample. A breakend keeps its mate, the position its ALT names in brackets, as a structural-variant upload reads it ([below](#6-single-file-uploads)). Each SV takes the id its coordinates give it, never the record's ID, which its annotation keeps (below this table) |
| `repeats_trgt` | repeat expansions (Postgres), scored against the TRGT catalogue |
| `wisecondorx`, `qdnaseq` | bins as the `coverage` track, segments as the `segments` track; the gain and loss calls CoGA makes from every family sample's stored segments as structural variants, source `wisecondorx` or `qdnaseq`, in place of the family's earlier calls of that source, whenever the import stores segments (an `update` that adds a sample's too; one that stores none leaves the stored calls). A segment of at least `segment_calls.min_length_kb` (provisional 10 kb) is a `DUP` above `segment_calls.gain_log2` (+0.35) and a `DEL` below `segment_calls.loss_log2` (−0.35), its log2 ratio read less the level a sample's usual copies give there: 0 on the autosomes, and on chrX and chrY 0 for WisecondorX and, for QDNAseq, the level of the sex read from the sample's chrY (`backend/app/services/segment_calls.py`). What a sample's calls were made with is kept with its segments ([database.md](database.md), `segment_calls`), and an embryo's gains and losses of more than 10 Mb stand beside its PGT calls. Each call names the protein-coding genes it overlaps, read from the assembly's stored transcripts (`sv_gene_location.py`) |
| `ccnv` | a conventional NIPT's maternal plasma: its bins as the `coverage` track and its segments as the `segments` track, both log2 ratios, source `ccnv`, each row with ccnv's values beside it; its gain and loss calls as structural variants, source `ccnv`; its QC file under `samples.metadata.ccnv` ([below](#conventional-nipt-ccnv)) |
| `coverage` | the `coverage` track (a BED per sample, `bed:`, with what it holds, `content:`, [above](#the-manifest)), or the `target_coverage` track (a capture panel's per-target coverage table, `target_table:`, [below](#monogenic-nipt-pairs)) |
| `apcad` | the `apcad` track: per SNV the embryo's alternate-allele fraction, tagged with the parent the alternate allele can only have come from. From a family VCF, one trio VCF per embryo (`vcf:` under `per_sample`), or the PGT pipeline's table of the sites its APCAD read (`file:`; the embryo's `raw_AF`, the parent in `source`). An embryo's segregation table (`segregation:`) gives its `apcad_segregation` track |
| `pcf` | the `apcad_pcf` track (maternal and paternal segment files) |
| `haplotypes` | a phased family VCF (GLIMPSE2, or SHAPEIT5 from the PGT pipeline) becomes small variants plus haplotype blocks; a switch in a parent's phasing is undone where the couple's children all switch together, and a short swap in it where their blocks all read through the same stretch (kept in `families.metadata.haplotype_phase_corrections`). A per-sample BCF is only registered, not imported. The PGT pipeline's haplotype-origin files (`haplotype_origin`, `haplotype_conclusion`) are kept on the family as its reading of the affected haplotype, replaced with the blocks and gone when a later import holds none; the family page and the signed record show it beside the embryo calls, which do not use it |
| `paraphase` | Paraphase results (Postgres), shown on the family's Paraphase page. Paraphase 3's JSON and Paraphase 4's are read alike: Paraphase 3 writes the fields of a region's own analysis (`gene_cn`, `fusions_called`, SMN1's copy numbers, read counts and haplotypes, RCCX's alleles and phasing) at a result's top level, Paraphase 4 under the result's `region_specific_info`. The stored `payload` keeps each result as Paraphase wrote it |
| `cnv` (HiFiCNV) | structural variants, source `hificnv`, each named by its coordinates, type and source, never by the record's ID (its annotation keeps it); one event in two samples' VCFs is one SV with both calls. The depth bigWig as `coverage` and the copy-number bedGraph as `segments`, both stored as log2 ratios like the other callers, each with its transform recorded in its `sample_interval_track_sources` row ([database.md](database.md)); a depth file without autosomal depth gives no median to normalise by, so its depths are stored as read, recorded as `none`. The MAF bigWig as `apcad` |
| `mito` | chrM small variants, source `mito`, annotated from the mutserve table, from a chrM VCF per sample or a sample's rows of one mtDNA-Server table for all samples (`table`, `table_id`); each sample's mtDNA haplogroup is the one most of its annotated variants name, and none when the annotation only counts haplogroups, as mtDNA-Server's does. The chrM SV file (`sv_vcf`, Sniffles2 `--mosaic`) as structural variants, source `mito_sv`, with each sample's heteroplasmy (`INFO/VAF`) and the mtDNA genes it overlaps, shown on the mtDNA page |
| `qc` | the sample's sequencing QC, shown as a chip in the family members table: NanoPlot and mosdepth (over its targets for LR-AS, [section 4](#4-package-layout-and-manifest)), or the PGT pipeline's mean coverage, Qualimap summary and report, and ngs-bits sex. The PGT pipeline's family tables (`ado_adi`, `concordance`, `imputed_concordance`) go onto each embryo, its KING table (`kinship`) onto the family. Each sample's QC is recorded under the analysis the package names (`samples.metadata.sequencing_qc`, keyed as the family's package records are), beside the sample's QC of other analyses, and judged against that analysis's cut-offs ([database.md](database.md), *Sequencing-QC limits*); its QC report is read in that analysis's package folder and nowhere else. A sample sequenced short-read and then long-read has a chip of each. mosdepth's per-region depth (`depth_regions`, a `*.regions.bed.gz`: the windows of a whole-genome run, or the targets of a targeted one) is kept as each gene's depth over the exons of its main transcript (`sample_gene_depths`), shown on the *Gene coverage* page; the regions themselves are not kept. A file that is not mosdepth's per-region depth, or none of whose regions lies over an exon, fails the dataset; on an assembly without a gene reference the rest of the QC is imported, and the dataset's message says that the depth per gene was not read |
| `alignments` | the CRAM/BAM location, used by IGV: the package-relative path of the file and its index, recorded on the sample under the analysis whose import recorded it (`samples.metadata.alignments`), beside the other analyses' alignments of that sample. IGV reads the file there, under any name, in the package folder that analysis's import read (below `FAMILY_IMPORT_ROOTS`, such as a share or bucket mounted as a second root), never in another analysis's nor in the family's folders: a recorded file that is gone shows no track; a sample sequenced short-read and then long-read shows a track of each, and in a family of several analyses every track names its analysis |
| `pipeline_info` | tool versions in the annotation manifest; run parameters on the family, under the package's analysis beside the family's other analyses' (for the PGT pipeline also the affected parent, the ROI, the QDNAseq bin size, and the callset and phasing panel it started from) |

An import of an analysis first clears what an earlier import of that analysis recorded under its
key: the run parameters (`families.metadata.pipeline`) and each sample's sequencing QC and alignment
(`samples.metadata.sequencing_qc`, `samples.metadata.alignments`). Its `pipeline_info`, `qc` and
`alignments` datasets then record the package's own, so a re-import that carries no run record, or no
QC or alignment of a sample, leaves none of that analysis shown as current. The other analyses'
entries are kept, and an import that is undone puts the cleared entries back with its package record.

Each caller's rows carry their own source tag, so re-importing one callset never removes another,
and two callers' rows of one variant stay two rows in storage
([database.md](database.md#row-identity)).

**`mito`: one file per sample.** Each file replaces only that sample's calls; the other samples'
mitochondrial calls stay. One row per variant holds every sample's call, so the mtDNA analysis can
set the mother's calls beside the children's. To merge a file, the import rewrites the callset's
rows of every sample.

- A write that fails after the rewrite's delete puts the stored rows back; if it cannot, the
  dataset is flagged failed for every sample whose calls the rows held, not only for those it
  names (a monogenic NIPT pair's files merge the same way).
- A chrM VCF without a variant record fails the dataset before any sample's calls are replaced
  (below).
- The chrM SV files follow the same rules: one deletion called in the mother and the child is one
  SV with both calls, and a sample's new SV file replaces only its own calls. For this the import
  rewrites the `mito_sv` rows of every sample, and an `update` takes no snapshot of the family: a
  write that fails after the delete puts the stored rows back, and if it cannot, `mito` is flagged
  failed for every sample whose chrM SVs the rows held.

**How a NeedlR SV is named.** By its coordinates and type, a breakend's with its mate
(`1-7000-12000-DEL---`, `1-20000-20001-BND-5-3000000-3000000`), as a structural-variant upload
names its call; never by the record's ID, which its annotation keeps. A caller numbers its calls
per run (`Sniffles2.DEL.1S0`), so two samples' files, or two runs in one family VCF, give one ID
to different calls. Named by it, they would become one SV at the first call's position, the other
call attached to it and its own deletion lost.

- One event (the same chromosome, start, end, type, mate, REF, ALT and SVLEN), called in two
  samples' files or repeated in the family VCF, is one SV with every call. A sample keeps a
  genotype over a no-call (`./.`, which a line without `Maternal_GT` or `Paternal_GT` gives a
  parent), then its own call (its line's query call) over the genotype another sample's line
  gives it as a parent, whichever file comes first.
- Two calls on one position, type and mate with other alleles, or a symbolic allele (`<INS>`) of
  another length, are two SVs. The shortest keeps the id, then by REF and ALT; each other one gets
  its length as a suffix (`1-20000-20000-INS----7`), then `.2`. The events' order decides, not the
  lines'.
- The same event uploaded from Sniffles or Spectre has the same id, and so one review, as two
  uploads' calls of one event have; each caller's call stays a row of its own
  ([database.md](database.md#row-identity)). A NeedlR record without END ends where VCF 4.4 puts
  it, as in an upload ([below](#6-single-file-uploads)), so one call has one id from either.

**Tracks per caller.** A sample's track of one type can come from several callers, each under its
own source:

| Track | Sources |
| --- | --- |
| `coverage` | a BED (`web`), WisecondorX, QDNAseq, HiFiCNV, ccnv |
| `segments` | the same callers |
| `apcad` | the `apcad` dataset (`apcad`), HiFiCNV's minor allele fraction (`hificnv`), a BED upload (`web`) |
| `apcad_pcf` | the `pcf` dataset (`pcf`), a BED upload |

A dataset replaces only its own source's track of a sample: its rows and its record in
`sample_interval_track_sources`. The `coverage` dataset's BED leaves the WisecondorX and QDNAseq
bins (which import before it) and HiFiCNV's depth; the `apcad` dataset leaves HiFiCNV's minor
allele fraction and an uploaded APCAD. A dataset replaces the track of each sample its file holds
a value for, and leaves the track of a sample it holds none for (a family VCF without that
sample's column). An embryo's VCF in which its reader finds no record is read as a BED, into the
dataset's own track. A package's coverage BED and a BED upload share the source `web`, and each
replaces the other ([below](#6-single-file-uploads)); a NIPT package's coverage BED is stored as
its pregnancy's own (`web_p…`, [above](#several-analyses-in-one-family)) and shares none.

**A file without a record.** A dataset that replaces stored data reads its file before it deletes
anything, and fails, with the stored data as it was, when the file holds no record its loader can
store: a header alone, a file cut short before its first record, or nothing at all. This holds
for:

- a TRGT VCF (a sample's, or a family VCF, which must hold a record for each sample it names);
- WisecondorX and QDNAseq bins and segments, and ccnv's;
- HiFiCNV's copy-number bedGraph and its depth and minor-allele-fraction bigWigs (a depth file
  without a bin above zero holds none);
- an APCAD file, and a PCF table (both of a sample's tables are read before its track is
  deleted);
- a Paraphase JSON without a gene;
- a sample's NeedlR file, and a long-read sample's SNV file;
- a sample's chrM VCF (the `mito` dataset checks every sample's chrM VCF for a record before it
  replaces any sample's calls).

Each measures its sample across the genome, a catalogue or the mitochondrial genome, so a file
without a record is no result: a chrM caller reports every variant against the reference, and
practically every person carries some (the owner's decision). A track reader reads its file up to
the first record before it deletes the track; a file cut short after that still fails the dataset
where the read stops, after the delete, and the family is put back or flagged as for any failed
dataset. After a chrM VCF without a variant record, every sample's mitochondrial calls are as they
were, and an import that keeps the family flags it import-incomplete for `mito`.

A file without a record is a result where a sample can have no call:

- a chrM SV file with its `#CHROM` line and no call (most samples carry no mtDNA deletion)
  replaces the sample's earlier chrM SVs with none; a chrM SV file without its `#CHROM` line is
  refused before anything of the `mito` dataset is written;
- a HiFiCNV VCF without a call leaves the sample without `hificnv` calls, whether or not another
  sample's VCF holds one, and the `cnv` dataset ends `imported` with its tracks.

Deliver the parents' CNV files of the same caller beside the child's (HiFiCNV's VCF and depth,
WisecondorX's and QDNAseq's bins and segments): CoGA reads the inheritance of a child's CNV from the
parents' own calls, and shows their depth over it where they have none. Without the files every CNV
reads *No matching call in the parents* and their depth *not measured*
([clinical-traceability.md](clinical-traceability.md#evidence-snapshot-of-an-sv-or-cnv)).

**A BGZF file cut where one of its blocks ends.** gzip has no end mark: a gzip file cut exactly
where one of its members ends reads as a whole file, short of the rest. bgzip, which writes the
pipelines' `.vcf.gz` files and their tabix-indexed BEDs and tables, writes BGZF: blocks of at most
64 KiB, each a gzip member whose header names it BGZF (the extra subfield `BC`), and last an empty
28-byte block, BGZF's end-of-file block. A BGZF file whose last block is not that block is refused
as cut short, like a gzip file cut inside a block (the owner's decision of 2026-10-28):
*… is not valid gzip: it is truncated (it does not end with BGZF's end-of-file block)*.

- An upload answers 400 and a package dataset fails, before anything is replaced. The readers
  that stream a file (the small-variant VCFs, a long-read or NIPT sample's SNV file, the track
  files) read its end before its first record. A dataset that checks every sample's file before
  it replaces any sample's data (below) checks each file's end in that check, a NIPT's per-sample
  SNV files included.
- Read as its first blocks, such a file would silently lose the records after the cut, and
  `gzip -t` passes it (htslib's tools warn that its EOF marker is absent).
- A plain gzip file, which no BGZF writer wrote, has no end-of-file block and is read without
  that check: one cut exactly between two of its members still reads as whole.
- The validation, and so a dry run, reads every package VCF and an embryo's APCAD and segregation
  tables to their end ([Validation](#validation)): it refuses such a file, and a gzip file cut
  short, before anything is written. Another file it reads only up to its first lines. The
  reference downloads' reader refuses a BGZF download without its end-of-file block too.

**Every sample's file before any sample's data.** A dataset of one file per sample reads every
sample's file, or checks it up to its first record, before it replaces any sample's data. A later
sample's refused file then fails the dataset with every sample's data as it was. Per dataset:

| Dataset | Checked before anything is replaced |
| --- | --- |
| `repeats_trgt` | each sample's TRGT VCF, read whole (and again to store it, so that one sample's calls are held at a time) |
| `cnv` | each sample's HiFiCNV VCF (its sample column, its records), and each signal file up to its first value |
| `wisecondorx`, `qdnaseq` | every sample's bins and segments, up to the first row |
| `ccnv` | every sample's QC file and calls VCF, read whole and checked against each other, and its bins and segments up to the first row |
| `pcf` | every sample's tables, up to the first row |
| `apcad` | every embryo's file up to the embryo's first value (a VCF in which its reader finds no record is read whole, as a BED) |
| `coverage` | every sample's file: a BED decoded whole, as the BED loader decodes it, and read up to its first record; a per-target table parsed whole |
| monogenic NIPT `snv` | each per-sample SNV file: its one sample column, a record and, for a BGZF file, its end-of-file block, before the plasma's calls are written |
| `paraphase` | every sample's JSON: its copy numbers, and each result in Paraphase 3's layout or Paraphase 4's (a `region_specific_info` that is not an object, or a field both there and at the result's top level, fails the dataset) |
| `mito` | every chrM SV file, before a chrM call is replaced. One whose records all lie on other chromosomes is no chrM callset and fails the dataset; one that cannot be read fails it before the chrM VCFs are written |

When the BED or TRGT loader refuses a sample's file (a coverage BED, an APCAD file read as a BED,
a TRGT VCF), the dataset's failure names the sample and the file, by its path in the package,
before the loader's words: *The coverage BED of S2 (coverage/S2.bed): No valid BED records
found*. The loaders' own words, which a single-file upload answers with, name neither. A
per-target coverage table's refusal names the sample and the table too (*The per-target coverage
table of S2 (coverage_S2.txt) holds no target*). A family TRGT VCF's refusal names the file before
the loader's words, which name the samples (*The family TRGT VCF (trgt/family.vcf): No valid TRGT
records found for S2*).

An update checks no file of a track it leaves as stored. A file the check passes is read again to
be stored; one cut short after the record the check stops at still fails the dataset where the
read stops, as above. A long-read sample's SNV file is checked up to its first record only: a
record out of position order is found as the callset is written
([below](#per-sample-callsets-of-a-long-read-couple)), since checking it first would read the
longest import's files twice.

**Numbers a column cannot hold.**

- A TRGT value that cannot be read as a number is refused before anything is replaced: a position
  that is no whole number or exceeds 2³² − 1; a motif count, allele length or purity that is no
  number; a purity or methylation of `nan` or `inf` (Postgres holds no NaN in JSON); a motif span
  (`MS`) of another form than `0(0-54)`, or of a motif the record does not list. A TRGT upload
  answers 400 naming the line; a package fails the dataset.
- A Paraphase copy number (`total_cn`, `gene_cn`, `highest_total_cn`) that Postgres's `integer`
  cannot hold (below −2,147,483,648 or above 2,147,483,647, however the JSON writes it) is refused
  the same way: the `paraphase` dataset fails, naming the sample, the field and the gene, with
  every sample's results as they were. A copy number that is no number is stored as missing.

**How tracks are drawn.** The track viewers draw one track per caller.
`GET /families/{family_id}/track-availability` lists them, with the transform each coverage
track's record names (`coverage_normalizations`) and what each holds (`coverage_contents`:
`read_depth`, `log2_ratio` or `unknown`, by the depth readers' rule, below):

- A log2 ratio is drawn on the viewers' log2-ratio axis, with the gain/loss colouring and the
  caller's segments.
- A conventional NIPT's maternal plasma (ccnv) is a log2 ratio too, but a fetal trisomy raises it
  by only log2(1 + FF/2), about +0.08 at a fetal fraction of 12 %, which the gain/loss colouring
  (±0.35) would never colour. Its track is drawn on a NIPT axis of its own (±0.3, a gridline every
  0.1), each segment and its bins in the colour of ccnv's call (gain, loss, or discordant with the
  fetal fraction, in purple; uncalled ones neutral, called ones thicker), and dashed lines where a
  fetal trisomy and monosomy lie at the plasma's fetal fraction, log2(1 ± FF/2), on chromosomes 1–22
  and X, as ccnv's own plot draws them. The fetal fraction is ccnv's effective one, which ccnv's own
  lines use; the track availability serves it with every other estimate, the fetal sex and the
  sex-chromosome call (`ccnv`), which the track's head shows.
- A segments read serves each segment with the values its caller gives beside it (`details`): a
  ccnv segment's call, z-score, bins, expected ratio, implied fetal fraction, discordance and
  origin, a WisecondorX segment's z-score. The viewers show them over the segment under the
  pointer.
- Read depth (a coverage BED declared as read depth, HiFiCNV's depths stored as read) is drawn on
  a depth axis from 0 to a round number above the 99th percentile of the values shown, without
  the colouring or the segments, which are log2 ratios. HiFiCNV's track says why its depths are
  not a log2 ratio.
- Values of unknown kind (a coverage BED that declares nothing, an unknown transform) are drawn on
  their own range, without an axis, and the track's head says so in the warning tone.

The three HiFiCNV files are also served unchanged to the genome browser (IGV): from the package
folder of the analysis whose import recorded them (the source's `package`), at the path the import
recorded, then from `data/families/<family>/`, and never from outside that folder (a recorded path
or a symlink that leads elsewhere names no file).

**Coverage read as depth.** The readers that take coverage as read depth (the mtDNA coverage with
its depth verdict, and the NIPT coverage check without a per-target table) read one coverage track
per sample whose values are depth: the coverage BED (`web`) when declared as read depth, else
HiFiCNV's depth when its record says it is stored as read (`none`).

- Never read as depth: WisecondorX's, QDNAseq's and ccnv's bins and HiFiCNV's normalised depth (log2
  ratios), a coverage BED declared as a log2 ratio or declaring nothing (`unknown`), and another
  caller's track whose record names no transform.
- Each track a reader leaves out is named with the reason: in the family's mtDNA QC notes, and in
  the NIPT coverage check's `coverage_notes`, shown with the coverage on the NIPT pages and in the
  printed NIPT report (*"CFDNA1: the coverage BED does not declare whether it holds read depth or a
  log2 ratio; it is not read as depth."*).
- A sample without such a track has no coverage to these readers: the mtDNA analysis reads its
  calls' depth, and the NIPT check reports its regions as without coverage
  ([database.md](database.md)).

**Raw files.** Every file a dataset names, per sample or for the whole family, is recorded in
`raw_import_files` with its size and SHA-256 ([database.md](database.md)), whichever of its names
the entry uses: a NIPT pair's coverage table under `target_table`, a PCF table under
`maternal_file` as under `maternal`. The admin page lists these files with the family's data, and
**Verify** checks them later. It reads a recorded file only where an import of its family puts
one: in a package folder one of the family's package records names (one per analysis it was
imported for), below `FAMILY_IMPORT_ROOTS`, or in the upload folder
([database.md](database.md)).

### Monogenic NIPT pairs

A NIPT pair's manifest, as Discover drafts it (`assay_panel` added by hand):

```yaml
analysis_type: monogenic_nipt
samples:
  CFDNA1: {assay: nipt_cfdna, assay_panel: PANEL1}
datasets:
  snv:
    per_sample:
      CFDNA1: {vcf: CFDNA1.mutect2.vcf.gz}
      FATHER1: {vcf: FATHER1.mutect2.vcf.gz}
  coverage:
    per_sample:
      CFDNA1: {target_table: coverage_CFDNA1.txt}
      FATHER1: {target_table: coverage_FATHER1.txt}
  alignments:
    per_sample:
      CFDNA1: {file: CFDNA1_consensus.minreads2.mapped.filtered.cram, index: CFDNA1_consensus.minreads2.mapped.filtered.cram.crai}
      FATHER1: {file: FATHER1_consensus.minreads2.mapped.filtered.cram, index: FATHER1_consensus.minreads2.mapped.filtered.cram.crai}
```

The VCFs under `snv.per_sample` become one small-variant callset, the source `nipt` as the
pregnancy's own (`nipt_p…`, [above](#several-analyses-in-one-family))
([family_package_nipt.py](../backend/app/services/family_package_nipt.py)):

- **Order and merge.** The plasma's file goes first, whatever the manifest's order: the sample
  tagged `assay: nipt_cfdna`, else the mother of the PED's child. Each other file is merged into
  the stored rows for its own sample, as the `mito` files are: a variant is one row holding each
  sample's call where its file has one, and a file replaces only its own sample's calls. A sample
  without a call at a variant had no alt read there that its caller reported; the analysis reads
  its depth there from the sample's coverage table.
- **The father's noise.** The father's file is mostly low-level noise: nearly all its calls sit
  below 20% alt reads. The importer keeps a paternal record when one of its calls reaches 15% alt
  reads (`NIPT_PATERNAL_KEEP_MIN_VAF`, below the 20% of a heterozygous call, so no genotype is
  lost; the alt reads over all the record's reads, or the caller's AF without allele depths), when
  his caller genotyped one of its calls as carrying the allele (a GQ and no TLOD, as HaplotypeCaller
  writes: the analysis reads such a call from its GT, whatever its allele fraction), or when it lies
  on a position where the plasma has a call (an MNV over any of its bases). The
  dataset summary counts, per sample, the records it left out (`skipped_by_filter`).
- **Caller metrics.** Each file holds one sample, so a record's FILTER values and caller metrics
  (Mutect2's TLOD, FS, mapping quality, mismatches, repeat units and so on) are that one call's.
  They are kept with the call ([database.md](database.md), `calls.filters` and `calls.metrics`)
  for the NIPT quality filter and the de novo triage.
- **Settings that do not apply.** `source_format`, `exclude_filters` and `annotation_tsv`: the
  callset is always the pregnancy's `nipt_p…`, and each file's annotation is read from its own
  records. Nor does `vcf_sample` choose a column: each file's one column is bound to its entry's
  sample (below). With `update`, the dataset is skipped when the family already holds calls of
  that pregnancy's callset; another pregnancy's calls do not count.
- **The column is the entry's sample.** Each file's one column is read as its entry's sample
  whatever it is named, on purpose: the laboratory maps its genetically verified tubes to the
  files they are in, and a file and its column can be named after another tube. A column named
  neither as the member (its sample ID, or that ID with a caller's suffix such as `_sorted`) nor as
  the entry's own `vcf_sample` (or `sample_name`) is warned of by Discover, the dry run and the
  import alike, never refused (`nipt_vcf_column_named_otherwise`; the owner's decision of
  2026-10-28): *The NIPT SNV file of FATHER1 (FATHER1.mutect2.vcf.gz) names its one sample column
  'TUBE9', not FATHER1: the import reads that column as FATHER1's calls. …* The warning names
  another member the column is named after (a swapped file reads as the other parent's calls), and
  an entry's `vcf_sample` the column differs from. A laboratory that verified the tube records the
  column in the entry (`FATHER1: {vcf: FATHER1.mutect2.vcf.gz, vcf_sample: TUBE9}`), which
  silences the warning; a `vcf_sample` of the member's own ID does not, as it names no column. The
  dataset's summary records the column each sample's calls were read from (`vcf_column`).

**The per-target coverage table** (`target_table`) is tab-separated with a header line, one row
per capture target. It needs the columns `chromosome`, `start` and `end` (BED coordinates),
`attribute` (`GENE;transcript;…`: the gene comes first) and `mean`, and reads `median`, `min`,
`max`, `proportion_covered` and `zero_coverage_bases` when present; a number may have a decimal
comma. The table becomes the sample's `target_coverage` track, replacing the one stored before
([database.md](database.md)); with `update`, a sample that has one is skipped. The NIPT coverage
check and the plasma's sex profile read the plasma's table, and the analysis reads each sample's
depth from its table where its VCF has no call ([monogenic-nipt.md](monogenic-nipt.md)).

One combined VCF with a father column and a plasma column, genotyped jointly, still imports as an
ordinary `snv` `family_vcf`, as the demo family does
([demo/nipt_family](../demo/nipt_family/README.md)); the analysis is the same. Without coverage
tables, the NIPT coverage check reads the plasma's `coverage` track (a BED) instead.

### Conventional NIPT (ccnv)

A conventional NIPT reads the genome-wide copy number of a maternal plasma from ccnv's prenatal
output ([family_package_ccnv.py](../backend/app/services/family_package_ccnv.py),
[ccnv_output.py](../backend/app/services/ccnv_output.py)). Its manifest names, per plasma, the four
files the import reads:

```yaml
analysis_type: conventional_nipt
samples:
  CFDNA1: {assay: cnipt_cfdna}
datasets:
  ccnv:
    per_sample:
      CFDNA1: {bins: CFDNA1_bins.bed.gz, segments: CFDNA1_segments.bed.gz, calls: CFDNA1_calls.vcf.gz, qc: CFDNA1_qc.json}
```

- **Only for a conventional NIPT.** The dataset is refused in a package of another analysis
  (`ccnv_analysis_type`). The plasma's `assay: cnipt_cfdna` keeps it apart from a monogenic NIPT's
  plasma (`nipt_cfdna`): the monogenic NIPT's artefact list and recurrence counts, which read the
  samples tagged `nipt_cfdna`, do not count it.
- **The bins** become the plasma's `coverage` track, source `ccnv`: each 100 kb bin's log2 ratio
  (`ratio`), with its z-score, precision weight, reference size and reference branch (`autosomal`;
  `female_sex` for chrX, which ccnv's prenatal mode normalises against the diploid XX reference)
  kept with the row. A bin ccnv masked has no ratio and is not stored. The viewers draw the track on
  their log2-ratio axis; it is never read as depth.
- **The segments** become the plasma's `segments` track, source `ccnv`: each segment's log2 ratio,
  with its z-score, weight, bin count, call (`gain`, `loss` or none), expected ratio, implied fetal
  fraction, discordance and its reason, fragment-length statistics and origin call kept with the row.
- **The calls VCF** gives the plasma's structural variants, source `ccnv`: each `<DUP>` or `<DEL>`
  record as a gain or a loss, named by its coordinates, type and source like a HiFiCNV call. ccnv
  writes no genotype, as none holds for a mixture of the mother's and the fetus's DNA: the call's
  genotype is `./1`, an alternate allele and the other unknown, so the SV tracks and the SV list's
  sample filters count the plasma as carrying it. Its FORMAT values (log2 ratio,
  z-score, weight, bins, expected log2 ratio, implied fetal fraction) are kept in its annotation
  (`format`) beside its INFO (discordance, fragment statistics, origin, mosaic fraction). A VCF
  without a record is the run's answer that it called no gain or loss: the plasma's earlier ccnv
  calls go.
- **The QC file** is kept under `samples.metadata.ccnv` as ccnv wrote it (`qc`), with its path
  (`qc_file`): the read metrics, every fetal-fraction estimate, the fetal sex, the sex-chromosome
  call, the limits of detection and the warnings. It is read strictly: one JSON object, no key
  twice, no NaN or Infinity; of format version 2 (`schema_version` 2.x.y); of ccnv's `prenatal`
  mode; naming its sample; with `prenatal.active_ff` and `prenatal.effective_ff` from 0 to 1, the
  fetal sex and the sex-chromosome call (`prenatal.sca.call`). Any other file is refused
  (`ccnv_qc_invalid`).

**One run's result.** The four files of an entry are one run's result for one sample, and are
checked as such in validation and again by the import, before anything is written:

- the calls VCF's header states the fetal sex (`##fetalSex`), the fetal fraction
  (`##fetalFraction`, `prenatal.active_ff` to four decimals) and the sex-chromosome call
  (`##scaCall`) its QC file states (`ccnv_results_disagree`);
- the calls VCF holds one sample column, named as the QC file's `sample` (`ccnv_samples_disagree`);
- the bins and segments start with ccnv's header line and have the columns CoGA reads
  (`ccnv_file_invalid`).

A sample name other than the member's is read as the member's all the same, with a warning
(`ccnv_sample_named_otherwise`), as a monogenic NIPT's per-sample file is: the laboratory maps its
verified tubes to the files they are in. The entry's `vcf_sample` records a name the laboratory
verified, which silences the warning.

**Replacing.** Every sample's files are read and checked first, so a later sample's refused file
fails the dataset with every sample's data as it was. An overwrite replaces each sample's ccnv
tracks and the family's ccnv calls, both stored under the pregnancy's own source (`ccnv_p…`,
[above](#several-analyses-in-one-family)). An update leaves the dataset as it is when the family
holds that pregnancy's ccnv bins of one of its samples or its ccnv calls, since the calls of every
sample are replaced together; another pregnancy's ccnv output does not count.

### Per-sample callsets of a long-read couple

The long-read pipeline calls and annotates each sample on its own, and writes neither a PED nor a
joint callset for a couple screened for carriership. The package list shows such a folder all the
same: a folder counts as a package when it holds a PED or the pipeline's per-sample folders
(`snv/<sample>/`, `sv/<sample>/`, `repeats/<sample>/`, `paraphase/<sample>/`, `cnv/<sample>/`,
`mito/<sample>/`, each holding a file named after the sample).

**Discover without a PED.** The members are those per-sample folders, named under
`family.add_members`.

- A folder whose name cannot be a sample ID (with a space, a control character, a `\` or another
  character the ID rule refuses) is listed too, and Discover refuses it (`sample_id_invalid`)
  rather than leave a member out.
- Each member's sex is the karyotype TRGT genotyped its repeats with (`--karyotype XX` or `XY` in
  the TRGT VCF's `##trgtCommand`). The pipeline sets it from its samplesheet, so it is the
  recorded sex, which the Sample QC checks against the reads. A member without a TRGT VCF gets no
  sex.
- Two members of opposite sex are proposed as a couple (`family.relationships.couples`, context
  `carrier screening`): the female partner with the mother role, the male with the father role,
  clinical status unknown. Any other set of members gets no link.
- The warning `ped_proposed_from_folders` says what was proposed: check it before approving.

**The SNV files are one callset**, declared as `snv.per_sample` with `source_format` naming the
caller that made them, and stored under that name: Discover declares the caller every file's header
names, `deepvariant` for the long-read pipeline's files
([Small-variant callsets](#small-variant-callsets),
[per_sample_small_variants.py](../backend/app/services/per_sample_small_variants.py)):

- The files are read side by side, each sorted in the order of its `##contig` lines. A file whose
  contigs are listed in another order than the others' fails the dataset before anything is
  written. A record out of that order is found only as the files are read, once writing has begun
  (an `overwrite` has then already deleted the stored callset): it fails the dataset there, the
  rows already written are removed, and the family is put back or flagged as for any failed
  dataset ([The import job](#the-import-job)).
- Each file must hold one sample column, and that column must be the entry's sample
  (`per_sample_vcf_column`): the partner's file under an entry is refused. So is a file without a
  record (*"… holds no record"*), whose first record is read before anything is deleted.
- The records of one site (chromosome, position, REF and ALT) become one row holding the call of
  each sample whose file has a record there. Two records of one position with other alleles
  (`A>G`, `A>G,T`) are two rows; a multi-allelic record is not split.
- `exclude_filters` (DeepVariant's `RefCall` and `NoCall`) leaves out a site where every record is
  excluded. Where one partner has a variant, the other partner's excluded record is kept as their
  call: a `RefCall` (0/0) says the caller read them as reference, a `NoCall` (./.) that it could
  not. The dataset summary counts them (`excluded_calls_kept`).
- A partner whose file has no record at a site had no read evidence of the variant that the caller
  reported. The genotype filters (a genotype class including reference) and the Sample QC read it
  as reference, as a joint VCF calls a covered site; a site without reads is read the same way,
  which the Sample QC notes.
- Each record's QUAL, FILTER and caller metrics are the call's own (`calls.filters`,
  `calls.metrics`). The row's FILTER holds every record's; its annotation is that of the first
  file with a kept record there.
- The callset replaces the family's callset of the same name, joint or per-sample: the import
  must bring the file of every sample with calls in it, or it is refused before anything is
  deleted (*"The family's callset also holds the calls of …"*). With `update`, the dataset is
  skipped when the family holds a callset of that name; another caller's callset does not skip it.

A monogenic NIPT pair's per-sample files are read differently ([above](#monogenic-nipt-pairs)).
Without `analysis_type: monogenic_nipt`, a per-sample SNV callset whose `source_format` names no
caller's direct callset (left out, or `glimpse2`, `mito` or `nipt`) is refused
(`dataset_per_sample_unsupported`), so a NIPT pair whose analysis type was left out is never read
as germline calls.

**The NeedlR files** go under `sv_needlr.per_sample`. NeedlR has no sample column; each record
names its query in `Query_ID`, after the caller's input (`<sample>_sv_phased`). A file whose query
names another sample is refused before anything is written, as is a file without a record; a query
naming no known sample is the entry's. One event called in both partners is one SV with both
calls, whatever IDs their files give it ([above](#where-each-dataset-lands)).

### Validation

Discover, dry run and import check:

- **Folder and manifest**: the folder exists; the manifest is the one CoGA keeps, its
  `schema_version` 1.
- **IDs**: the family ID (the manifest's `family_id`, else the folder name; for Discover, the
  request's `family_id` first) and every sample ID are printable text without spaces, and no
  path. Sample IDs are checked in the PED (for Discover also a parent the PED names but lacks as
  a member), under `family.add_members` (as a member or a parent), and in a long-read package's
  per-sample folder names. The whitespace around an ID is stripped. An ID is refused
  (`family_id_invalid`, `sample_id_invalid`), and nothing else of the package is read until it is
  corrected (Discover drafts no manifest), when it holds:
  - a control character (C0, `\x00`–`\x1f`: a line break, a tab, an escape; DEL, `\x7f`; or C1,
    `\x80`–`\x9f`) or whitespace;
  - another character a reader cannot see: a text-direction character (U+200E, U+200F,
    U+202A–U+202E, U+2066–U+2069, U+061C), with which `FAM\u202e100` shows as `FAM001`; a
    zero-width character (U+200B–U+200D, U+2060, and U+FEFF, also the byte-order mark a text file
    can start with); or any other character that is not printable (a soft hyphen, a private-use
    or unassigned code point, a file name that is not UTF-8);
  - a `/` or a `\` anywhere, or when it is `.` or `..`, which a folder named after the ID and a
    URL's path segment read as a separator, the folder itself or its parent. `..` inside a longer
    ID (`F..1`) is part of one name, and is kept.

  Such an ID would reach the pedigree, the report, the audit trail, the logs, file paths and the
  app's links; two IDs that look the same would name two records, and a NUL cannot be stored at
  all. The message shows the ID with each invisible character escaped (`\n`, `\x1b`, `\u200b`),
  says what is wrong and where the ID comes from, and states the rule
  ([family_identifiers.py](../backend/app/services/family_identifiers.py)). On a case-insensitive
  file system (a macOS bind mount in development) two family IDs that differ only in case share
  every folder named after an ID; the rule leaves case alone, since production storage is
  case-sensitive ([development.md](development.md)).
- **Members**: `family.add_members` names the members (`members_missing` when it names none), each
  once, every parent among them; the manifest's samples and per-sample entries name members; every
  `family.relationships` entry names members. A manifest that names a PED is refused
  (`manifest_names_a_ped`). For a family that exists already, see
  [the existing family's members](#the-existing-familys-members).
- **Files**: every file the manifest names exists and lies in the package (a path that leads out
  of it, starts with `~` or runs through a symlink loop is refused with 400, see
  [the manifest](#the-manifest)). A compressed family VCF has its index (`.tbi`, `.csi` or `.idx`,
  next to it or given as `index:`); a plain `.vcf` needs none.
- **The SNV callset's name**: the `source_format` of an `snv` dataset with a family VCF is `auto`
  or a callset's name (`dataset_callset_invalid` otherwise). With `auto`, the family VCF is read as
  the loader reads it, and one whose caller neither the dataset nor its header names, and that
  holds no imputed genotypes, is refused (`dataset_callset_unnamed`,
  [Small-variant callsets](#small-variant-callsets)).
- **Per-sample SNV callsets** (`snv.per_sample` without `family_vcf`) are read for a family with
  `analysis_type: monogenic_nipt`, or as a callset of germline calls made one sample at a time
  when the dataset names the caller that made them as its `source_format` (`deepvariant`,
  `clair3`, `haplotypecaller`…; otherwise `dataset_per_sample_unsupported`). Each VCF holds
  exactly one sample (`dataset_vcf_not_single_sample`) and needs no index. A NIPT pair's VCF whose
  one column is named neither as its member nor as its entry's `vcf_sample` is a warning
  (`nipt_vcf_column_named_otherwise`, [Monogenic NIPT pairs](#monogenic-nipt-pairs)).
- **Whole VCFs**: every VCF of `snv`, `sv_needlr` and `repeats_trgt` (a family's or a sample's),
  a sample's chrM and chrM SV VCF of `mito`, a sample's VCF of `cnv`, the phased family VCF of
  `haplotypes` and an APCAD VCF (an embryo's, or the family's) is read to its end, with the
  import's own readers of it, before anything is written. One that cannot be read whole is refused
  by name, and a sample's file names the sample:
  - `dataset_vcf_unreadable`: a `.vcf.gz` cut short or damaged anywhere in it, a BGZF file without
    BGZF's end-of-file block (cut short wherever the cut lies), a plain-text file named `.gz`
    (NeedlR, TRGT and HiFiCNV VCFs are read by their first bytes, so such a one passes as text),
    and a NeedlR, TRGT, HiFiCNV, chrM or chrM SV VCF that is not UTF-8 text;
  - `dataset_vcf_record_cut`: a VCF whose last line is a record cut short (no line end, fewer
    columns than its `#CHROM` line names), as a plain-text copy cut short leaves it;
  - `dataset_vcf_too_large`: an SNV, phased or chrM VCF with a line longer than 16 MiB, or a
    NeedlR, TRGT, HiFiCNV, chrM or chrM SV VCF larger than `MAX_UPLOAD_BYTES` on disk or
    `MAX_DECOMPRESSED_UPLOAD_BYTES` unpacked, which the import reads whole.

  The readers stream the SNV, phased and APCAD VCFs, a line at a time; the NeedlR, TRGT, HiFiCNV,
  chrM and chrM SV VCFs are held whole, as the import holds them. A whole-genome SNV callset takes
  a minute or more (about half a gigabyte of unpacked text a second). A file read whole is
  remembered per reader, with its size and its modification and change times
  ([package_file_reads.py](../backend/app/services/package_file_reads.py), the owner's decision of
  2026-11-21): a later check of its delivery, a correction among them, and the import's own
  validation do not read it again while those three are unchanged, and read a changed file again.
  Only a read that succeeded is remembered, so a refused file is read at each check. A phased family VCF with no `#CHROM`
  line naming its samples is refused too (`dataset_vcf_no_sample_columns`): the import reads each
  member's genotypes from the member's own column. An APCAD VCF without sample columns is read
  from its records' INFO, and an APCAD file without a VCF record as a BED.
- **The build a VCF was called on**: a VCF whose header (`##contig`) gives the primary chromosomes
  other lengths than the assembly the package is stored under is refused
  (`dataset_vcf_other_assembly`), with the build its lengths are of: under another build every
  variant would lie at another place of the genome. It holds for every VCF read whole (above) and
  for the calls VCF of ccnv. One length is enough: no chromosome is as long in GRCh38 as in GRCh37 or
  T2T-CHM13v2.0 ([assembly_lengths.py](../backend/app/services/assembly_lengths.py)). A
  header that gives no lengths says nothing of its build and is not refused, nor is any VCF of an
  assembly other than those three, whose lengths CoGA does not hold. chrM and the scaffolds are not
  compared. A single-file upload refuses such a VCF too (400).
- **What a callset holds** ([family_package_content_checks.py](../backend/app/services/family_package_content_checks.py)),
  read in the same pass as the whole file. Both are warnings, which the approver acknowledges:
  - `dataset_annotation_missing`: an SNV callset whose header (its INFO keys and the fields of its
    CSQ or ANN entries), with the header of its `annotation_tsv` where it has one, declares none of
    the fields CoGA reads an annotation from. The warning names each and what goes without it: gene
    and consequence (gene, panel and consequence filters), the gnomAD allele frequency (the
    frequency filters, PM2), MANE (*MANE only*), LOFTEE (*LoF only*), SpliceAI, REVEL and CADD (their
    cut-offs), AlphaMissense (PP3 and BP4 where REVEL is absent). ClinVar is not among them: CoGA
    reads its own release. Checked for every analysis whose small variants are read by their
    annotation: whole genomes, adaptive sampling, carrier screening and the monogenic NIPT;
  - `dataset_chromosome_absent`: a whole genome's SNV or NeedlR callset without a record on a
    chromosome of 1 to 22 or X. Y is never named: a woman's callset has none. A panel's, an enriched
    region's or a PGT's callset is not checked.

  Neither shows that a callset is right: a declared field can be empty in every record, and a
  chromosome can lose most of its variants and keep one.
- **APCAD tables**: an embryo's APCAD table and segregation table (`.csv` or `.bed`, gzipped or
  not) are read to their end; one that cannot be read (cut short or damaged, a BGZF file without
  its end-of-file block, a plain-text file named `.gz`) is refused by name
  (`dataset_table_unreadable`). One whose `Indiv` column names another embryo is refused
  (`apcad_table_sample_mismatch`).
- **Coverage**: a per-target coverage table's header names `chromosome`, `start`, `end`,
  `attribute` and `mean` (`coverage_target_table_columns`). A coverage BED's `content` is
  `read_depth` or `log2_ratio` (`coverage_content_invalid`); a BED without one is a warning
  (`coverage_content_undeclared`) and imports as `unknown`.
- **Records**: a data file the import refuses when it holds no record (a family VCF of `snv`,
  `sv_needlr`, `repeats_trgt` or `apcad`; a sample's SNV, NeedlR, TRGT or chrM VCF; an embryo's
  APCAD file; a sample's coverage BED) holds a line after its header. One with nothing after it is
  a warning (`dataset_file_without_record`): the import fails that dataset with the stored data as
  it was ([A file without a record](#where-each-dataset-lands)). A VCF is told by its whole read
  (above); another file is read up to its first line after the header. Any line counts, so a line
  the loader cannot read as a record passes it (a BED's `track` line, a column header). A HiFiCNV
  VCF or a chrM SV VCF without a call is a result and is not warned of; a per-target coverage
  table is checked for its columns instead.
- **Datasets**: every dataset key is a known one. A missing `snv` or `sv_needlr` dataset is a
  warning; other datasets are optional, without a warning.
- A bad phenotype row (an unknown person, HPO ID or status) is a warning: the row is skipped and
  never blocks the import.

**IDs in API requests.** The API applies part of the ID rule to every request that looks an ID up.
A family or sample ID in a request's path, or in its `family_id` or `sample_id` query parameter,
that holds a C0 control character or DEL is refused with 400 once the caller is signed in, before
any lookup, with the same answer for every caller. So is any other path parameter with one, and a
NUL in any query value: a `%00` in a URL arrives as a NUL, which Postgres cannot compare
([security-posture.md](security-posture.md#1-authentication--rbac)).

### The annotation fields CoGA reads

This is CoGA's side of the field contract with the annotation workflow. CoGA reads a small
variant's annotation from VEP's `CSQ` (or snpEff's `ANN`) and the record's INFO, under these
names (`variant_annotation_parser.py`). A field under another name is not read, and nothing
reports that it was left out. Field names as VEP writes them: a `--custom` file's fields as
`<short name>_<field>`, a plugin's under its own names.

| What CoGA shows and reads | Field names read | Used by |
| --- | --- | --- |
| ClinVar classification | `ClinVar_CLNSIG`, `CLNSIG`, `CLINVAR`; without those, VEP cache `CLIN_SIG` (`CLIN_SIG_VEP_CACHE`) | the import's ClinVar concordance (the file's only); not shown or used |
| ClinVar review status (stars) | `ClinVar_CLNREVSTAT`, `CLNREVSTAT` | the import's ClinVar concordance; not shown or used |
| ClinVar conditions | `ClinVar_CLNDN`, `CLNDN` | read, not shown or used |
| ClinVar VariationID | `ClinVar` (the matched record's ID, VEP `--custom`), digits only | the import's ClinVar concordance; not shown or used |
| ClinVar AlleleID | `ClinVar_ALLELEID`, `ALLELEID` | read, not shown or used |
| gnomAD AF (overall, exomes, genomes) | `gnomAD_AF`, `gnomADe_AF`, `gnomADg_AF` | filters, PM2 (with the gnomAD datasets the header declares them of) |
| gnomAD popmax | `gnomAD_AF_POPMAX`, `gnomAD_AF_grpmax`, `gnomADe_AF_grpmax`, `gnomADg_AF_grpmax` (and `…_popmax`) | popmax filter, card |
| VEP MAX_AF | `MAX_AF` (`MAX_AF_VEP_ALL_POPULATIONS`), `POPMAX_AF` | popmax filter where gnomAD has none, card |
| gnomAD FAF95 | `gnomAD_fafmax_faf95_max`, `gnomADe_fafmax_faf95_max`, `gnomADg_fafmax_faf95_max` (and `…_faf95_popmax`) | BA1/BS1, card |
| gnomAD counts and allele number | `…_AC`, `…_nhomalt` (`…_Hom`), `…_Hemi`, `…_AN` with `gnomAD`, `gnomADe` or `gnomADg` | count filters, BS2, card |
| gnomAD site filter | `gnomAD_FILTER`, `gnomADe_FILTER`, `gnomADg_FILTER` | card (a site failing gnomAD's QC) |
| gnomAD-MT | `GNOMAD_MT31_AF_hom`, `GNOMAD_MT31_AF_het`, `GNOMAD_MT31_max_hl`, `GNOMAD_MT31_AN` | mtDNA page and criteria |
| TOPMed | `TOPMed_AF` | filters |
| LOFTEE | `LoF`, `LoF_filter`, `LoF_flags` | PVS1, card |
| NMD | `NMD` (VEP's NMD plugin) | PVS1, card |
| SpliceAI | `SpliceAI_pred_DS_AG/AL/DG/DL`, `SpliceAI_pred_DP_AG/AL/DG/DL`, or `SpliceAI_pred` | filters, PP3/BP4/BP7, card |
| REVEL, CADD, AlphaMissense | `REVEL`, `CADD_PHRED`, `CADD_RAW`, `am_pathogenicity`, `am_class` | filters, PP3/BP4, card |
| SIFT, PolyPhen | `SIFT`, `PolyPhen` | filters, card |
| Gene constraint | `pLI`, `MISSENSE_Z` | card, PP2 (where the gene profile has none) |
| Transcript | `SYMBOL`, `Gene`, `Feature`, `BIOTYPE`, `Consequence`, `IMPACT`, `HGVSc`, `HGVSp`, `EXON`, `INTRON`, `CANONICAL`, `MANE_SELECT`, `MANE_PLUS_CLINICAL` | everywhere |
| MANE RefSeq transcript | `MANE_SELECT`, else `MANE_PLUS_CLINICAL`: the RefSeq transcript MANE pairs with the entry's (`NM_007294.4`), a versioned `NM_`/`NR_` accession only | the card's ClinVar search (`NM_…:c.…`) where the variant has no rsID, the transcript list |
| Genomic HGVS | `HGVSg` (`--hgvsg`; `--hgvsg_use_accession` writes it on the RefSeq accession) | the card's HGVS.g, the CSV's *HGVSg* and the signed record's variant description |
| Allele of an entry | `ALLELE_NUM` (`--allele_number`), else `Allele` | a multi-allelic record's ALT |
| UTRAnnotator | `5UTR_annotation`, `5UTR_consequence`, `Existing_InFrame_oORFs`, `Existing_OutOfFrame_oORFs`, `Existing_uORFs` | card |

What the workflow should hold to:

- **HGVSg.** Run VEP with `--hgvsg` and `--hgvsg_use_accession`, so the card's HGVS.g is VEP's
  HGVS on the RefSeq accession (`NC_000013.11:g.…`). Without it the card writes the change from
  the VCF record, not HGVS-normalised, and says so on the label; the CSV's *HGVSg* column and the
  signed record's HGVS g. stay empty.
- **Escaped HGVS.** Without `--no_escape` VEP URI-escapes an `=` in HGVS as `%3D`
  (`p.Ala261%3D`). The import decodes `HGVSc`, `HGVSp` and `HGVSg`, so CoGA stores and shows
  `p.Ala261=` either way.
- **dbNSFP scores per transcript.** Pass `transcript_match=1`, or the `Ensembl_transcriptid`
  column: a field listing several different values is read as none.
- **Multi-allelic records.** Split them before VEP (`bcftools norm -m -any`) to filter and
  classify each allele on its own; CoGA reads an unsplit one as one variant.
- **ClinVar release.** Keep the date in the ClinVar file's name (`clinvar_YYYYMMDD.vcf.gz`):
  the annotation manifest reads the release from it.
- **ClinVar as a `--custom` file.** Use the short name `ClinVar`, so the fields are
  `ClinVar_CLNSIG`, `ClinVar_CLNREVSTAT` and so on, and the VariationID is `ClinVar`. CoGA shows and
  uses its own ClinVar release, not the annotated one; the file's lets each import check CoGA's
  allele matching (the ClinVar concordance).
- **gnomAD genomes.** Annotate gnomAD's genomes (`--af_gnomadg`, or its genomes or joint file
  with `--custom`), not its exomes alone: a variant without a gnomAD frequency is then read as
  absent from gnomAD, and PM2 applies. A `--custom` file keeps its dataset in its name
  (`gnomad.genomes.…`, `gnomad.joint.…`), or its short name says it (`gnomADg`).
- **SpliceAI.** Annotate SpliceAI's raw (not masked) delta scores, computed over the tool's widest
  window (10,000 bases, ±4,999 around the variant): the ACMG suggestions read their maximum on ClinGen's cut-offs
  for PP3, BP4 and BP7, which were calibrated on that score. CoGA reads the scores as annotated and
  cannot tell how they were computed (CLIN-83).

The mtDNA page also reads a mutserve table's columns (HelixMTdb's `Helix_vaf_hom` and
`Helix_vaf_het`, `MutPred_Score`, `mtDNA_Selection_Score`, `NuMTs_dayama` and `LowComplexityRegion`,
among others; [Where each dataset lands](#where-each-dataset-lands)).

#### How CoGA reads the annotation

A single-file upload, a package's `snv` dataset, its VEP table and the per-sample callsets are read
the same way:

- A record's annotation is read from its VEP `CSQ` (or snpEff `ANN`) entries, and from its INFO
  where an entry has no value (`variant_annotation_parser.py`). `-`, how a VEP table writes an
  empty value, is read as no value.
- A flag of the INFO, an item without a value, marks a transcript (`CANONICAL`, `MANE_SELECT`) and
  is read as no text or number: a flag `dbSNP` gives no rsID.
- **Population frequencies and counts** are read only from a field that names its source:
  gnomAD's (`gnomAD_AF`, `gnomADe_AF`, `gnomADg_AF`, `gnomAD_AF_POPMAX`, `gnomAD_AC`,
  `gnomAD_nhomalt`, `gnomAD_Hom`, `gnomAD_Hemi`, and the exome and genome counts `gnomADe_…` and
  `gnomADg_…` of `AC`, `nhomalt`, `Hom` and `Hemi`, in the spellings the parser lists), TOPMed's
  (`TOPMed_AF`), and VEP's `MAX_AF` and `POPMAX_AF`. The INFO's `AC`, the callset's own allele
  count, is never read as gnomAD's, nor are `AC_Adj`, `nhomalt` and `hemi` without a prefix.
  - gnomAD's popmax is gnomAD's own (`gnomAD_AF_POPMAX`, and gnomAD v4's grpmax:
    `gnomAD_AF_grpmax`, or the higher of the exome and genome `gnomADe_AF_grpmax` and
    `gnomADg_AF_grpmax`). VEP's `MAX_AF` (and `POPMAX_AF`), the highest frequency over every 1000
    Genomes and gnomAD population VEP reads, is kept as `max_af` and shown as *MAX_AF (VEP)*. The
    popmax filter column reads gnomAD's popmax, else `max_af`, so an annotation with `MAX_AF`
    alone is still bounded by a frequency ceiling.
  - A gnomAD count is gnomAD's total, as its browser shows it: the combined count, else the exome
    and genome counts added, either alone when the other is missing (the owner's choice of
    2026-10-27).
  - A variant without a population value has none, and a maximum frequency or count filter keeps
    it, as absent from gnomAD. With a count filter applied, the variant list says how many of the
    variants it shows the filter kept unchecked (`gnomadCountNotes.ts`): those without the count
    that have a gnomAD frequency, or whose callset was not annotated with gnomAD. A VCF annotated
    with gnomAD's frequencies alone (VEP's `--af_gnomad…`) carries no counts, so a count filter
    excludes nothing. A hemizygote count exists only on chrX and chrY outside the pseudo-autosomal
    regions (`hemizygous_in_males`), so the note counts a missing one only there.
- **The gnomAD datasets annotated.** Each annotation names the gnomAD datasets whose allele
  frequency its file's header declares (`gnomad_annotated`): a field the gnomAD allele frequency is
  read from (`gnomAD_AF`, `gnomADe_AF`, `gnomADg_AF`) as a CSQ or ANN field, an INFO key, or a VEP
  table's column or described Extra key, whether VEP's cache, a VEP `--custom` file or another tool
  wrote it. A field holds the dataset the gnomAD file its description names says (`… AF field from
  [PATH]/gnomad.genomes.v4.1.sites.vcf.bgz`: `exomes`, `genomes` or `joint`), else the one its
  name says (`gnomADe_`: exomes, `gnomADg_`: genomes), else `unspecified`. A variant without a
  gnomAD frequency in a callset annotated with gnomAD's genomes or joint set is absent from
  gnomAD, which PM2 reads (the owner's choice of 2026-11-13;
  [acmg-classification.md](../frontend/src/content/docs/acmg-classification.md#frequency-pm2-bs1-ba1)).
  A record without a `CSQ` or `ANN` entry and none of the INFO keys the parser reads has no
  annotation, and names no dataset.
- **Several values in one field.** A numeric field listing several different numbers (dbNSFP's one
  per transcript, a `--custom` file's per record at the position, a `Number=A` INFO field's per
  allele) is read as no value; its text is kept as `<field>_values` and shown under *More
  annotations*. A gnomAD allele frequency that lists several is not absence from gnomAD: PM2 is
  offered for review with the values, never applied. A list repeating one number is that number. An entry carrying dbNSFP's
  `Ensembl_transcriptid` reads the value of its own transcript (`Feature`).
- **Multi-allelic records.** A multi-allelic record (ALT `G,T`) is stored as one variant, not
  split, with the entries of every allele. Each entry is tied to its ALT, by VEP's `ALLELE_NUM`
  where the CSQ has one, else by its `Allele` as VEP writes the record's alleles (an indel's shared
  first base trimmed), as `--minimal` writes them, or as written (snpEff), and its annotation names
  it (`alt_allele`). The card, the transcript list, the ACMG dialog and the frozen evidence show
  it. A VEP table's rows of such a record are found by the name VEP gives it (`1_101_A/G/T`).
  Filters still read the record's annotations together (an allele's value keeps the record): split
  multi-allelic records upstream (`bcftools norm -m -any`) to filter, rank and classify each allele
  on its own.
- **ClinVar.** A small variant's ClinVar is the classification in the ClinVar release CoGA loads
  itself ([ClinVar](#clinvar)); the annotation's is neither shown nor used. The import reads
  it: the ClinVar file's that the pipeline annotated (`ClinVar_CLNSIG` from VEP `--custom`, or
  `CLNSIG`), which VEP matches to the record's own allele, and VEP's cache `CLIN_SIG` only when the
  header declares no such field, marked as the cache's (`clinvar_from_vep_cache`); with a ClinVar
  file declared, the cache's is kept apart as `clinvar_vep_cache`, and a `CLNSIG` in INFO is not
  replaced by an entry's `CLIN_SIG`. The concordance compares the file's alone with CoGA's copy of
  its release ([Concordance at each import](#concordance-at-each-import)): the cache's is the
  classification of the known variant (the dbSNP rsID) that `--check_existing` finds at the
  position, which can be another allele's. The annotation manifest records the file's release as
  `clinvar` and the cache's as `clinvar_vep_cache`
  ([annotation-provenance.md](annotation-provenance.md#the-clinvar-release)).

## 5. Pedigrees and phenotypes

- `POST /ped/manual`: an analyst of the project, or an admin, creates a family from typed-in
  members; a reader of the project is refused (403).
- `POST /ped/upload`: admins upload a PED file, with an optional region of interest, inheritance
  model and carrier lists. With any of these the family gets an indication: that region and model,
  each member with the status the PED and the carrier lists give it. Roles are read as in a package's PED: a member another member names as
  its father or mother takes that role; the first affected member no member names as a parent is
  the proband, wherever the parents' rows stand (with none affected, the first member not named
  as a parent); every other member is a sibling.
- Only admins can replace an existing family or sample (`overwrite=true`).
- Replacing a family deletes it and its small and structural variants.
  - Its phenotypes go with it, each recorded as removed on the family's clinical audit trail
    before the family is deleted ([clinical-traceability.md](clinical-traceability.md)).
  - The variants go last, once the family has been written again, just before the commit: a
    replacement refused before that leaves the family as it was, its variants included. What can
    still refuse it then: a sample ID another family has (409); a phenotype other than `0`, `-9`,
    `1` or `2`, carriers the PED does not name, the inheritance model or the region of interest
    (400 or 404); the database's own constraints (500). A six-field header line such as
    `#FID IID PAT MAT SEX PHENOTYPE` is read as a family, and refused for its phenotype.
  - Before its row is touched, the replaced family is marked for its small and structural
    variants (`deletion-` and an id). A commit that fails, or a process that stops, after
    their delete brings the family back without them, and marked
    ([below](#the-mark-of-an-upload-that-did-not-finish)). The
    commit removes the replaced family and its mark; a replacement refused before the delete
    removes the mark.
- Both endpoints refuse (400), before anything is written, a family or sample ID (a PED's parent
  IDs too) that the ID rule refuses, as a package import does ([Validation](#validation)): one
  that is not printable text without spaces (a control character, whitespace, a text-direction or
  zero-width character), holds a `/` or a `\`, or is `.` or `..`. The whitespace around a typed-in
  ID is stripped.
- The edits of an existing family refuse such an ID the same way: a member's new sample ID, the
  father or mother a member edit names, and a member the structure edit adds
  ([family-member-management.md](family-member-management.md)).

PED column 6 is the phenotype: `0` or `-9` unknown, `1` unaffected, `2` affected. CoGA stores it as
the member's clinical status and keeps carrier state apart (`carrier_status`: unknown,
not_carrier or carrier; `carrier_type`: obligate, proven, reported or inferred). A package PED may
add `key=value` columns after the sixth, such as `role=embryo`, `role=relative`, `carrier=true`,
`carrier_type=obligate` or `related_to=MOTHER1` ([The PGT family's PED](#4-package-layout-and-manifest)).

The PED stays coarse. Detailed phenotypes are HPO terms per person, stored apart from the
pedigree. A package brings them in through the manifest: `individuals.<sample>.hpo.present` and
`.absent`, which the manifest takes from the member's `hpo` in the package file.

A row naming an unknown person, or an HPO term that is not loaded, is skipped with a warning.

What an import changes of a family's phenotypes goes on the family's clinical audit trail, as made
by the user who ran the import: one `phenotype` event per member whose phenotypes it added or
changed, naming the package and the manifest the terms were read from, with what it added and what it changed
(before and after). An import that changes no phenotype (the same package again, say) writes
none. A failed overwrite whose restore puts the phenotypes back records that too, as does a failed
import that removes the family it created ([clinical-traceability.md](clinical-traceability.md)).

After import, phenotypes are edited per person (`/families/{family_id}/hpo`,
`/families/{family_id}/members/{sample_id}/hpo`), each edit a `phenotype` event on the trail too.
Family and member edits are in [family-member-management.md](family-member-management.md); how the
haplotype risk colours are derived is in
[haplotype-segregation-analysis.md](haplotype-segregation-analysis.md).

## 6. Single-file uploads

Admins can also load one file at a time on the **Upload family and sample data** page
(`/upload-data`). An upload refuses to replace existing data unless `overwrite=true`; the page
asks before it sends that. A VCF called on another genome build than the family's is refused (400,
[Validation](#validation), *The build a VCF was called on*).

| Upload | Endpoint | Stored in |
| --- | --- | --- |
| Family small variants (VCF) | `POST /families/{family_id}/small-variants/upload` | ClickHouse |
| Structural variants (VCF) | `POST /structural-variants/upload/{sample_id}` | ClickHouse |
| Repeat expansions (TRGT VCF) | `POST /repeat-expansions/upload/{sample_id}` | Postgres |
| Interval tracks (BED) | `POST /bed/upload/{sample_id}/{bed_type}` | ClickHouse |

**The sample's own column.** A file stored as one sample's is read from that sample's own column
(`per_sample_vcf_column`): a TRGT upload, a Sniffles or Spectre structural-variant upload, and a
package's per-sample `repeats_trgt`, `mito` (its chrM VCF and its chrM SV VCF) and `cnv`
(HiFiCNV) files.

- The column the shared sample-name rules resolve to the sample (`<sample>_sort`,
  `<sample>_sv_phased`) is read, at any position, so a family TRGT, Sniffles or chrM VCF can serve
  each member in turn.
- A single column that names no stored sample (a caller's placeholder, such as HiFiCNV's
  `Sample0`) belongs to the sample.
- A file whose columns name other samples and none this one (a family member, or another
  family's sample: sample ids are unique), or that has two columns for it, is refused before
  anything is written: an upload with 400, a package dataset as failed.
- A package entry's `vcf_sample` is the operator's recorded word: the column it names is read or,
  set to the entry's own sample, the file's one column. A lab that verified its tubes and maps a
  sample to a file named after another tube sets it.

Each stored TRGT call records its column (`metadata.vcf_sample`).

**Repeat expansions.** An upload loads one sample's TRGT calls. It is refused (409) when the sample
has TRGT calls; `overwrite=true` replaces them. The file is read, and each call built, before
anything is replaced or recorded. A file that is not text or whole gzip, has no column for the
sample, or holds no record for it (*No valid TRGT records found*: TRGT writes a record for every
locus of its catalogue, so a file without one is a header alone, or cut short) is refused (400),
with the stored calls and the family's records as they were.

**Interval tracks.** `bed_type` is `coverage`, `segments`, `apcad` or `apcad_pcf`. Haplotype
blocks cannot be uploaded as a BED; they come from a GLIMPSE2 small-variant upload
(`source_format=glimpse2`) or package. An upload loads one sample's track of `bed_type` from a
BED under the source `web`, and checks and replaces only that source's track:

- A coverage BED declares what it holds in the `content` query parameter, `read_depth` or
  `log2_ratio` (the upload form asks, with no default). A coverage upload without it, or another
  track type with it, is refused (422) before anything is read. The track's record, the raw
  file's record (`raw_import_files.metadata`) and what the upload records for the family keep it,
  and it decides how the track is drawn and whether it is read as depth
  ([Where each dataset lands](#where-each-dataset-lands)). The request's audit row names the
  parameter (`AUDIT_LOG_QUERY_STRING_MODE=keys` keeps the key, `sanitized` its value too).
- The track's record also says what loaded it: `uploaded_from: web` for a single-file upload,
  `family_package` for a package's coverage BED. Both are stored under the source `web`, and a
  sign-out freezes, per coverage track, what it holds and where it came from (`coverage_tracks`,
  [clinical-traceability.md](clinical-traceability.md#sign-out)).
- The file is read and checked whole first: one that is not text, or holds no record of the track
  type, is refused (400), and no track or record is replaced. A line with a negative start or end
  is no record, and is left out, as a package's track readers do.
- The upload is refused (409) only when rows a BED brought of that track type are stored for the
  sample: a BED upload's, or a package's coverage BED's, which share the source. It reads the
  rows, not Postgres's record of the track, which a failed overwrite's restore can leave behind
  its rows; such a record is replaced with the upload's own.
- `overwrite=true` replaces those rows and their record. Other callers' tracks (WisecondorX,
  QDNAseq, HiFiCNV, a package's APCAD or PCF tables) stay.
- The upload marks the family before its first write to ClickHouse, for the sample's track, and
  its commit removes the mark. A write that fails after that (the delete of the replaced rows, or
  an insert), or a process that stops there, leaves the track missing or partly written, and the
  family marked until the track has been uploaded again with `overwrite`
  ([below](#the-mark-of-an-upload-that-did-not-finish)).

Deleting a sample's track type on **Admin → Family & sample data** removes every caller's track of
that type.

**Family small variants.** An upload is one family VCF from one callset:

- `source_format` names the callset: a caller's direct calls by the caller's name
  (`haplotypecaller`, `mutect2`, `clair3`, `deepvariant`, or any other callset name), `glimpse2`
  (imputed genotypes, which also make the haplotype blocks), `mito` (chrM calls) or `auto`, the
  default: the caller the VCF header names, else `glimpse2` for imputed genotypes
  ([Small-variant callsets](#small-variant-callsets)). A file whose caller `auto` cannot tell is
  refused (400) until the upload names it. A value that is not a callset's name, `nipt` and
  imputed genotypes other than `glimpse2` are refused (422) before anything is stored. Only
  Package Import writes the `nipt` callset of a monogenic NIPT pair, one file per sample
  ([Monogenic NIPT pairs](#monogenic-nipt-pairs)); a combined father and plasma VCF uploads as an
  ordinary callset, Mutect2's (`mutect2`).
- The page's **Callset** field offers *The caller the VCF header names* (`auto`), Clair3,
  DeepVariant, GATK HaplotypeCaller, GATK Mutect2 and GLIMPSE2 imputed genotypes. The answer's
  `source_format` is the callset the rows were stored as.
- The upload is refused (409) when the family already has calls from that callset or, for imputed
  genotypes, haplotype blocks. `overwrite=true` replaces them; every other callset stays.
- With `overwrite`, the file is read and checked whole before anything is replaced: each record
  is built as it would be stored and, for imputed genotypes, the haplotype blocks are made, but
  nothing is written. A file the upload refuses or cannot read leaves the stored callset, the
  haplotype blocks and their records untouched. Refused: a file naming a sample the family does
  not have, or holding no record it can store (400); a gzip file cut short or damaged (400; a BGZF
  file without its end-of-file block before any of it is read, [above](#where-each-dataset-lands));
  a line over the length limit (413). Only then is the stored data deleted and the file read again
  and written, streamed through both reads, never held in memory. With nothing stored to replace,
  the file is read once.
- A value its ClickHouse column cannot hold, or that is no number, is stored as missing and never
  fails the upload: a GQ above 65,535 or written `inf`, a negative phase set, a QUAL beyond the
  largest Float32. A read depth is kept as written up to 4,294,967,295 reads, so a mitochondrial
  or amplicon call keeps its depth. A record whose POS is negative or beyond 4,294,967,295 has no
  position: it is skipped and counted with the malformed records (`skipped_malformed`), and a file
  of such records alone holds no record the upload can store (400). The rule for every column is
  in [database.md](database.md#clickhouse-tables).
- A genotype (`GT`) is stored as written, in VCF's allele notation: allele indices, `.` for a
  missing allele, `/` or `|` between them (`0/1`, `1|0`, `./.`, haploid `1`). A record whose `GT`
  holds anything else (a word such as `HET`, `HETEROZYGOUS`, `HOM` or `REF`, or bases such as
  `A/G`) is refused (400), naming the file, the line and the sample, with the value shortened:
  *The VCF family.vcf, line 1204: the genotype (GT) of S2 is 'HET', which is not VCF's allele
  notation (such as 0/1, 1|0 or ./.)*. Only a malformed VCF holds one (the owner's decision of
  2026-10-28). A package's `snv`, `haplotypes` and `mito` datasets, a NIPT pair's files and a
  long-read couple's files fail their dataset the same way. A dataset that reads its file once,
  after the delete (an `overwrite`), is put back as for any failed dataset; a long-read sample's
  word in a file's first record is found before anything is deleted. A record a FILTER value
  leaves out (`exclude_filters`) is not read, and nothing of it is stored.
- The annotation is read as [How CoGA reads the annotation](#how-coga-reads-the-annotation) says.
- A write that still fails after that delete (ClickHouse, which has no transactions, failing
  part-way) answers 500 with the callset gone, and the rows the write had stored are removed
  again. The family is then flagged import-incomplete for what the upload was to bring
  ([What an upload records](#what-an-upload-records)): every family page shows *Import
  incomplete*, and its report is signed out only with an acknowledgement, until the callset has
  been uploaded or imported again. Until then, after such a failed upload of imputed genotypes,
  Postgres still records the deleted haplotype blocks, and the parents' phase corrections stay.
- Before its first write to ClickHouse (that delete or, with nothing stored, its first insert) the
  upload marks the family for the callset; its commit removes the mark. A process that stops after
  that write runs none of the clean-up above: the mark stays, and the family reads as incomplete
  until the callset has been uploaded or imported again with `overwrite`
  ([below](#the-mark-of-an-upload-that-did-not-finish)). A write that fails after the delete turns
  the mark into the flag above; one with nothing stored to replace removes it once its own rows are
  removed again.
- A package's `snv` and `haplotypes` datasets load their family VCF through the same loader, but
  with `overwrite` read it once: the import puts an existing family back from its snapshot when a
  dataset fails ([The import job](#the-import-job)).
- The answer says what was stored: the records loaded and skipped, the callset, the haplotype
  blocks made, and the tool versions the VCF header names, which also go into the family's
  annotation manifest.

**Structural variants.** An upload loads one sample's calls from one caller, and checks and
replaces only that caller's calls. Every rule below for reading a record (end, type, length, mate,
copy number, flags, values a column cannot hold) holds for a package's NeedlR, HiFiCNV and chrM
Sniffles2 files too.

- `source_format` is `sniffles`, `spectre`, `manual` (a TSV, stored as source `manual_upload`) or
  `auto`, the default, which works the caller out from the file. Any other value is refused (400).
- A Sniffles or Spectre VCF is read from the sample's own column, by the rule above. Refused (400)
  before anything is read or replaced: a file with no column for the sample (another member's, or
  a joint VCF without it) or with two, and a VCF without exactly one `#CHROM` line before its
  records. A manual TSV has no sample column: each row is the sample's call. Nor has it an SVLEN,
  so the SV length filters measure a TSV call by its alleles when its REF and ALT are sequences
  (below), and otherwise by its END minus POS: an insertion written `N`, `<INS>` with its END at
  its POS is 0 bp to them.
- **Flags.** An INFO item without a value (`IMPRECISE`, `Segdup`) is kept as `true` among the
  call's annotation (`vcf_fields.parse_info`), so the region filter finds a region written as a flag.
- **End.** A record without END, or with END `.`, ends where VCF 4.4 puts it: at POS + SVLEN (its
  sign dropped) for a `<DEL>`, `<DUP>`, `<INV>` or `<CNV>` allele, subtypes included, and at POS +
  the length of REF − 1 for any other allele (an `<INS>`, a breakend, a sequence allele).
  - One of the four without an SVLEN (and without END) does not say how far it reaches: it is left
    out and counted (`skipped_without_extent`) in the upload's result, as in the import's dataset
    summary (the owner's decision, 2026-10-27).
  - A file whose every record is so is refused: an upload answers 400 saying why, and a HiFiCNV
    or chrM SV file, where a file without a call is an answer, fails its dataset with the earlier
    calls as they were (a NeedlR file without a call fails it anyway).
  - An SV is listed with the genes its POS–END span overlaps, so a deletion written with SVLEN
    alone is found by a search for a gene it deletes.
  - A written END is kept as written, except a translocation's whose INFO/CHR2 names another
    chromosome: that END is its mate's position (below), and the record ends on its own
    breakpoint.
- **Type.** A record without SVTYPE, or with SVTYPE `.`, takes the type its ALT states, as VCF
  4.4 deprecates SVTYPE as redundant with ALT: a symbolic allele's name (`<DUP:TANDEM>` is
  `DUP:TANDEM`), BND for breakend notation (`N]5:3000000]`, or a single breakend such as `G.`),
  INS or DEL for a sequence longer or shorter than REF, and `SV` when the ALT states none.
- **Length.** A record without SVLEN, or with SVLEN `.` (VCF 4.4 writes SVLEN for a symbolic
  allele only), written as a sequence allele (REF and ALT bases of other lengths) is stored with
  the length its alleles state: len(ALT) − len(REF), the bases an insertion inserts or, as a
  negative number, those a deletion deletes, as Sniffles2 and pbsv write a deletion's SVLEN
  (the owner's decision, 2026-10-14).
  - The SV list, its CSV export and the report sentence show that length, and the length filters
    measure it. Measured by END − POS, such an insertion would be 0 bp and a minimum length would
    drop it. A sequence deletion written without END or SVLEN is as long as its alleles.
  - A written SVLEN is kept as written. A symbolic allele, a breakend, or alleles as long as each
    other without one are still measured by END − POS. The record's END and its SV id do not
    change.
  - A translocation (BND, TRA) has no length: the list, its export and the report show none; the
    length filters give it none.
  - The filters read a length typed with a minus sign, such as an exact length copied from a
    deletion in the list (`-5000`), without it, as they measure.
- **Mate.** A breakend keeps its mate, the position its ALT names in brackets: `N]5:3000000]` has
  its mate on 5:3000000. A record is read so when its ALT is written in breakend notation,
  whatever its SVTYPE says, and when its type is BND or TRA, in any capitals. A translocation
  without breakend notation (`<TRA>`, as Sniffles 1 writes one) has its mate in INFO/CHR2, where
  that names another chromosome, and its END.
  - The SV list and its CSV export show the mate in their *Remote chr* and *Remote start* columns,
    beside the locus (empty for an SV without a mate). The report sentence and the report's locus
    line under it name it as the remote breakpoint. The *Remote chr* and *Remote start ≥* filters
    find the breakend by it.
  - A breakend's id holds its mate, an uploaded's and a NeedlR breakend's alike
    ([above](#where-each-dataset-lands)).
- **Copy number.** A call keeps its copy number (`FORMAT/CN`), which gives a CNV its gain or loss.
- **Two calls.** Two calls of one position, type and mate with other alleles or another length are
  two SVs, as in a NeedlR import ([above](#where-each-dataset-lands)): the SV this source already
  stores under the id keeps it, matched by its length (an upload stores no alleles). The same
  event twice in the file is one call of the sample.
- **Values a column cannot hold.** A record whose POS or END is negative or beyond 4,294,967,295
  cannot be placed and is skipped, as is one whose POS is no number. An SVLEN, a read support, a
  phase set or a QUAL its column cannot hold is stored as missing
  ([database.md](database.md#clickhouse-tables)).
- **Replacing.** The upload is refused (409) only when the sample already has calls from the same
  source. `overwrite=true` replaces that sample's calls from that source; the other samples' calls
  from it, and every other source's SVs (a package's `needlr` or `hificnv` calls, another caller's
  upload), stay.
- **The rewrite.** To do so the upload rewrites that source's rows of every sample: it deletes
  them, then writes them back with the sample's calls changed. A write that fails after the delete
  (ClickHouse failing part-way) writes the deleted rows back and answers 500, with every sample's
  calls as they were. Before the rewrite the upload marks the family for that caller's calls of
  each sample the rows hold; its commit, or a failure whose rows were put back, removes the mark.
  A rewrite that cannot put them back either, or a process that stops in it, leaves the family
  marked until each of those samples' files has been uploaded again with `overwrite`
  ([below](#the-mark-of-an-upload-that-did-not-finish)).
- The caller the VCF header names is recorded in the annotation manifest of no analysis, which
  every analysis of the family states ([annotation-provenance.md](annotation-provenance.md)).

Deleting a sample's structural variants on **Admin → Family & sample data** removes its calls from
every source, as does deleting the sample with its data. These deletes and an upload rewrite the
stored rows, and write every call they do not change back as stored: with its phase set and
breakend end, in its project, an inactive member's included. A delete whose rewrite fails after
its delete writes the deleted rows back and answers 500. Each marks the family before its first
write to ClickHouse. One that cannot put the rows back either, or whose process stops, leaves the
family marked for each SV dataset it holds, the deleted sample's excepted (for the deletion of a
sample with its data, also for what else it reached:
[below](#the-mark-of-an-upload-that-did-not-finish)).

### What an upload records

Each upload records what it brought in the family's `imported_scopes`, as a package import
records what it imported, in the transaction that commits the upload. A failed overwrite whose
restore fails part-way then names it among what the family holds, and the family stays marked
import-incomplete until it has been brought again ([The import job](#the-import-job)). An upload
is recorded as the package dataset that brings the same data, so an overwrite of either brings
again what the other brought; where no package dataset brings it, under a name of its own:

| Upload | Recorded as |
| --- | --- |
| Family small variants | `snv`, with the callset it stored (a caller's direct callset, such as `haplotypecaller`, or `mito`; `auto` as it resolved): what a package `snv` dataset stored as that callset brings (its `source_format`, or `auto` as the import resolved it). Imputed genotypes (`glimpse2`), with their haplotype blocks: `haplotypes`, as a package's imputed family VCF |
| Structural variants | `sv_sniffles`, `sv_spectre` or `sv_manual`, for the sample: no package dataset brings them |
| Repeat expansions (TRGT) | `repeats_trgt`, for the sample: what a package's TRGT file of that sample brings |
| Interval tracks (BED) | `bed_coverage`, `bed_segments`, `bed_apcad` or `bed_apcad_pcf`, for the sample: a package dataset that writes such a track may read another kind of file into it, or write another track. A coverage BED's scope also says what it declared it holds (`content`), as the package `coverage` dataset's says each sample's (`unknown` without the manifest's `content`); a later record of the same sample's BED replaces it, and no overwrite compares it |

- An upload with `overwrite` also removes from such an entry what it brought again: the same
  dataset, for the same sample and (for small variants) the same callset. One without `overwrite`
  removes nothing, as a package import's `update` removes nothing.
- A package `snv` dataset that leaves `source_format` at `auto` is recorded as the callset its
  file holds ([The small-variant callset an import records](#the-small-variant-callset-an-import-records)),
  so it and an upload bring again each other's callset when they stored the same one. One recorded
  as `auto` names no callset: no upload brings it again.
- A small-variant upload that fails after deleting the callset it replaces
  ([above](#6-single-file-uploads)) records nothing of what it brought and strikes nothing off an
  entry. It flags the family import-incomplete (`families.metadata.import_incomplete`) for what it
  was to bring, as an import flags a failed dataset: under the dataset and scope of the table
  above, with no import job, merged with a flag already there.
- Each upload that completes removes from the flag what it brought again (the same sample and, for
  small variants, the same callset), as an import that imports a failed dataset again does; the
  flag goes with the last. An upload without `overwrite` counts too: it is refused while any of
  that data is stored, so it brought it whole.

**Write locks.** The repeat-expansion and interval-track uploads hold the family's write locks
from their first read until they commit, as the small-variant and structural-variant uploads do
([database.md](database.md#one-write-at-a-time-per-family)). Such an upload waits while a package
import of the family runs, which would otherwise undo it when it puts the family back, and a
sign-out is refused while one runs. An admin's delete of a sample's interval track or repeat calls
holds them too. The demo loader (`scripts/load_demo_quartet.py`) loads through the same uploads and
records what it loads as they do.

An interval-track upload with `overwrite` that fails after its delete also removes Postgres's
record of the track, in a transaction of its own: the record's delete is the upload's and rolls
back with it, which would leave Postgres naming rows that are gone. A package dataset that
replaces a caller's track clears that caller's rows whether or not Postgres records them.

### The mark of an upload that did not finish

ClickHouse has no transactions, and an upload that replaces stored data deletes it before writing
the file's: a process that stops in between (a restart, a crash, out of memory) runs none of the
upload's clean-up. So the small-variant, structural-variant and interval-track uploads mark the
family before their first write to ClickHouse, as an import does ([The import job](#the-import-job)).

The mark is an entry in `families.metadata.import_unfinished` under a key of its own (`upload-` and
an id), with no import job and of no analysis (`analysis_type` null: what an upload brings is every
analysis's, so its mark holds each analysis's sign-out), written and committed apart from the upload (whose transaction holds
the family's write locks until it commits). It lists what the upload may leave partly written or
missing, each dataset with its scope as the table above records it, one sample at a time:

- a small-variant upload: its callset (`snv` with the callset, or `haplotypes`);
- a structural-variant upload: its caller's calls (`sv_sniffles`, `sv_spectre` or `sv_manual`) of
  every sample whose calls the rewrite deletes and writes back, its own sample's among them;
- an interval-track upload: the sample's track (`bed_coverage`, …).

The upload's commit removes the mark. So does a failure when nothing is missing: the upload failed
before its first write, the structural-variant rewrite put the stored rows back, or a small-variant
upload with nothing stored removed its own rows again. A small-variant upload that had deleted its
callset turns the mark into the import-incomplete flag ([above](#what-an-upload-records)).
Otherwise the mark stays: the upload stopped, or failed leaving data missing or partly written. An
upload that cannot write its mark writes nothing. The repeat-expansion upload writes Postgres
alone, in the transaction that deletes what it replaces, so a stop rolls its delete back; it writes
no mark.

**Deletions.** A deletion of the family's data that deletes or rewrites rows in ClickHouse marks
the family the same way before its first write there (`deletion-` and an id), under the family's
write locks and before its own transaction touches the family row. It lists each dataset the
family holds (`imported_scopes`) whose data the deletion may leave partly written or missing, one
sample at a time. A sample that is not the family's any more is left out, as nothing can bring its
data again. Which stores hold a dataset's data is fixed per dataset:

| Store | Datasets |
| --- | --- |
| Small variants | `snv`, `haplotypes`, `mito` |
| Structural variants | an SV upload's, `sv_needlr`, `cnv`, `ccnv`, `mito` |
| Interval tracks | a BED upload's, `haplotypes`, `wisecondorx`, `qdnaseq`, `ccnv`, `apcad`, `pcf`, `coverage`, `cnv` |
| Postgres alone (the deletion's transaction rolls them back) | the repeat calls, paraphase results, QC, run record and phenotypes |

| Deletion | What it does | What its mark lists |
| --- | --- | --- |
| An admin's deletion of a sample with its data | deletes the sample's tracks, then rewrites the family's small and structural variants without the sample's calls, before the sample's Postgres rows go; each rewrite puts the rows it deleted back when it fails (the small variants' as the structural variants' do, [above](#6-single-file-uploads)) | every small-variant and structural-variant dataset of the family, which it rewrites, and the sample's tracks |
| An admin's deletion of a sample's structural variants | rewrites every source's SVs without the sample's calls | each SV dataset of the family except the sample's own, whose calls were to go |
| An admin's deletion of a family, a PED upload or manual family that replaces it (with `overwrite`), and a structure change that clears its data | delete its variants and tracks before their commit; the replacement runs the structure change's deletes, and Postgres's records of the tracks go with the family | each dataset held in those stores |

The deletion's commit removes the mark; a deletion of the family, or a replacement, removes the
family and the mark with it. A deletion of a sample also removes the sample's items from every
mark, every entry a restore left, the import-incomplete flag and the entry of an import that
stopped, since nothing of a sample that is gone can be missing: a failure, or an entry's dataset,
whose scope named that sample alone goes; one that named other samples too keeps them; one of a
family-level file stays, as the others' part of it may still be missing. The flag, or the entry,
goes with its last item. No import or upload can bring a deleted sample's data again.

A deletion that fails rolls its transaction back, and leaves the mark listing exactly what its
writes may have left partly written or missing, given how far it got:

- what a delete that began may have removed;
- what a rewrite that could not put its rows back may have removed (every sample's);
- what a rewrite that completed removed (the sample's: its own items, and its part of a dataset
  held in one family-level file, such as the direct calls of a family VCF, as an item that names
  the sample).

A rewrite that put its rows back leaves nothing; a deletion that failed before its first
ClickHouse write removes the mark. A process that stops leaves the mark as written, listing all it
may reach. A deletion that cannot write its mark deletes nothing. The admin's deletions of a
sample's tracks of one type, and of a family's small variants, delete exactly what was asked and
touch nothing else: they write no mark.

**What a mark does.** It gates sign-out as an import's entry does, and is frozen into the signed
record with its key, which says what wrote it. It reads:

| Where | Single-file upload | Deletion |
| --- | --- | --- |
| *Import incomplete* banner, every family page | "A single-file upload (…) began rewriting this family's data and has not finished: it is still running, or it stopped or failed part-way. … may be partly written or missing" | "A deletion of this family's data (…) began and has not finished: it is still running, or it stopped or failed part-way" |
| Sign-out refusal | "a single-file upload (…) did not finish, so … may be partly written or missing", listed as *Not finished (single-file upload)* | "a deletion of this family's data (…) did not finish", listed as *Not finished (deletion of this family's data)* |
| Signed record | "A single-file upload (begun …) had not finished: …" | "A deletion of this family's data (begun …) had not finished: …" |

The banner asks to upload or import again, with overwrite, what the mark did not finish. Each
upload with `overwrite` removes from a mark what it brought again (the same dataset, for the same
sample and, for small variants, the same callset), as does an import that completes with
`overwrite`; the mark goes with the last. One without `overwrite` removes nothing, as an `update`
removes nothing. The import job's claim and its heartbeat read the jobs alone
(`family_import_jobs`), so a mark, which names no job, is never taken for an import that runs or
stopped.

### The NIPT artifact list

The recurrent-artifact list of monogenic NIPT is kept per assembly and assay
(`nipt_artifact_variants`; see [monogenic-nipt.md](monogenic-nipt.md)). Admins maintain it on the
admin page *NIPT artefact list*, through the API. Besides adding or removing one allele
(`POST /admin/nipt/artifacts`, `DELETE /admin/nipt/artifacts/{artifact_id}`) and seeding it with
the alleles that are an unexplained low-VAF call in at least `min_unexplained_samples` (default 3)
of the assay's cfDNA samples (`POST /admin/nipt/artifacts/auto-seed`, previewed without writing by
`GET /admin/nipt/artifacts/auto-seed/preview`), an admin can import the
NIPT-M pipeline's recurrent table with `POST /admin/nipt/artifacts/import`: a multipart form with
the table as `file`, the `assembly_id`, and the `assay_key` (default `nipt_cfdna`; a list for a
capture panel takes the panel's key, the `assay_panel` of its cfDNA samples).

- The table is tab-separated with a header line. It needs a `variant_key` column
  (`CHROM:POS:REF:ALT`) or the columns `CHROM`, `POS`, `REF` and `ALT`; without them it is refused
  (400). With a `filter_as_recurrent_artifact` column, as in the pipeline's
  `recurrent_cfdna_artifact_filter_*.tsv`, only the rows it marks TRUE are read; without it, every
  row is an artifact.
- Each allele is listed as `curated`, with `n_cfdna_families` as its recurrence count and the
  label `recurrent (<recurrent_filter_profile>)`. An allele already on the list keeps its source
  and label and takes the table's count.
- The auto-seed's protections hold. Not listed: an allele whose annotation on the assembly has a
  gnomAD or TopMed frequency above 5%, or that ClinVar, in the release CoGA loads, calls
  pathogenic or likely pathogenic (a conflicting record is no pathogenic call). An allele no family on the assembly
  carries has no frequency there to check; its ClinVar is checked all the same. Each family's
  analysis checks its listed alleles again, and keeps one its own annotation marks common or that
  ClinVar calls (likely) pathogenic, flagged `artifact_list_protected`. An allele without a frequency
  and without a ClinVar record in CoGA's release is not protected: review the list.
- The table's count matters: a family's analysis also keeps a listed allele its father carries, at
  most 30% of the plasma's reads (or no plasma call), when the list counts it in at most 3 cfDNA
  samples ([monogenic-nipt.md](monogenic-nipt.md#the-artifact-list)).
- The answer counts the rows read, those the table does not flag (`not_flagged`), those it could
  not read (`invalid`, such as a multi-allelic `ALT`), the alleles listed (`imported`), and those
  refused as common (`protected_common`) or for ClinVar (`protected_clinvar`).
- An import that lists alleles is one clinical audit event, `nipt_artifacts_imported`, on the
  artifact list's own chain: it names the file and every allele it listed
  ([clinical-traceability.md](clinical-traceability.md)). An import that lists none records no
  event.

## 7. Troubleshooting

**Package folders and deliveries**

| Message or symptom | Cause and fix |
| --- | --- |
| `package_folder_not_allowed` | The folder is not under `FAMILY_IMPORT_ROOTS`, or its path cannot be followed: it runs through a symlink loop, or starts with `~` for a home folder the server does not have. |
| A package folder in a watched folder is not under **Deliveries** yet | It is listed once its check is done. A check reads the package's files whole, so a genome's package takes up to an hour, and the first rounds over a share that already holds many packages take hours; the smallest packages are checked first, `FAMILY_IMPORT_WATCH_CHECKS` at a time ([Checks beside the rounds](#watched-import-folders)). The import-worker's log line *Import watch round* counts the deliveries waiting for their check and being checked. A folder that is not counted there either lies outside a project folder of a watched folder, holds no `coga-package.json`, or its file says the run is under way or failed. |
| A folder in the import folder is not in **Add a folder by hand**'s list | It holds no PED (at its top or in `ped/`) and no long-read per-sample folders; it holds its own `coga-package.json` (deliver it through a watched folder); it was imported completely (tick **Show imported folders**); or the import refuses it: a symlink leading out of `FAMILY_IMPORT_ROOTS`, or one that loops. Type its path to see the reason (`package_folder_not_allowed`). |
| `family_id_invalid` | The family ID holds a control character, whitespace, a text-direction, zero-width or other non-printable character, a `/` or a `\`, or is `.`, `..` or empty ([Validation](#validation)). The message says where it comes from (the manifest's `family_id`, the folder name, the request's `family_id`, the PED): correct it there. |
| `sample_id_invalid` | A sample ID breaks the same rule. The message says where it comes from (the PED, `family.add_members`, a per-sample folder's name, the existing family): correct it there. |
| `manifest_names_a_ped` | The manifest names a PED (`ped`). The import reads no PED: the members go under `family.add_members`. |
| `members_missing` | The manifest names no members under `family.add_members`. |
| `pregnancy_missing` | A `monogenic_nipt` or `conventional_nipt` package names no pregnancy (`pregnancy_id`). Give the laboratory's pregnancy ID in the package, or in **Deliveries** with **Correct…**. |
| `pregnancy_not_nipt`, `pregnancy_without_analysis` | A package that is no monogenic or conventional NIPT, or names no analysis type, names a pregnancy or states facts of one. Leave `pregnancy_id` and `pregnancy_facts` out, or correct the analysis type. |
| `pregnancy_id_invalid` | The pregnancy ID breaks the rule of a family ID (printable, no whitespace, no `/` or `\`, not `.` or `..`) or is longer than 64 characters. |
| `package_shared_with_another_analysis` | The family holds another analysis, and the package would store data under a source that analysis's record lists (the message names the source and the analysis), or it is another pregnancy's package and lists a maternal plasma or a fetus of the family's. No choice approves it: the import refuses it before anything is written. Leave the dataset out of the package or name its caller differently (`source_format`); for a plasma or a fetus, give this pregnancy's samples IDs of their own, or correct the package's `pregnancy_id` if it is that pregnancy ([Correcting a delivery](#correcting-a-delivery)). |
| `package_pregnancy_facts_not_taken` | A warning: an analyst saved the gestational age or the circumstances of this NIPT's pregnancy, and the package states others (`pregnancy_facts`), or none. The import keeps the analyst's. Check on the NIPT page that they are those of this blood sample, and correct them there. |
| `package_not_in_project_folder` | The package folder lies directly in the watched folder. Move it into the folder of its project (`<watched folder>/<project>/`), or refuse the delivery. |
| `package_project_folder_differs` | The package lies in the folder of another project than its package file names. Correct the project in **Deliveries**, or move the package into the folder of its project. |
| `package_members_differ_from_family` | The family exists, and the package changes or lacks one of its members (another sex, other parents). In a family that holds another analysis, only a member that only this analysis's package listed can be lacking. An update changes no member the family holds: correct the package (**Correct…**) to the family's members, or have an administrator approve it with overwrite, which makes the package's members the pedigree of its analysis and keeps the other analyses' members. |
| `package_member_values_conflict` | The family holds another analysis, and the package gives a member the family holds a known value (sex, a parent, clinical or carrier status, carrier type or evidence) other than the family's known one; the message names the member and both values. No choice approves it: the family keeps every value it knows. Correct the package (**Correct…**), or the member in the family's members editor, then check the delivery again. |
| `package_indication_conflict` | The family holds another analysis and a region of interest, and one of the package's indications states what the family's indication of the same number does not hold: a `roi` that resolves to another locus, another inheritance model or donor without the disorder, other causal variants, or a member's status, carrier status, carrier test or role (stated, or derived from its model) otherwise; or the family holds no indication of that number. No choice approves it: the family keeps its indications. Correct the package's indication ([Correcting a delivery](#correcting-a-delivery)), or change the indication on the family page first. |
| `package_purpose_conflict` | The package states another purpose (`family.purpose`) than the family has in CoGA. An import never changes whether a family counts among the patients: change the purpose on the family page, or correct the package's (**Correct…**). |
| `manifest_indication_removed` (warning) | The family holds an indication beyond those the package names, and the import removes it: the family's indications are the package's. Set it again on the family page if the family is still analysed for it, or add it to the package (**Correct…**). |
| `manifest_clear_donor_kept` (warning) | The family keeps its indications (it holds another analysis and a region of interest, or the package names no indication), and one of them states that the egg donor is not a carrier or the sperm donor is unaffected, which the package's indication of that number does not, or the package has none of that number. The embryo calls read the statement for this package's embryos too. Where they have another donor, change the indication on the family page. |
| `package_causal_variant_misplaced` | A causal variant of an indication is on another chromosome than its region of interest, lies beyond the end of its chromosome, or is named twice. Correct the region in **Correct…**, or the variant: in the pipeline, through the API, or for a folder added by hand with **Edit as JSON**. |
| `package_causal_variant_outside` (warning) | A causal variant of an indication lies on the chromosome of its region of interest, outside the region. The import takes it: check the variant and the region. |
| `manifest_causal_variants_kept` (warning) | The package states other causal variants or another carrier test than the family's indication holds. The family's are kept: change them on the family page if the package is right. |
| `manifest_causal_variants_removed` (warning) | The import removed causal variants or a carrier test the family's indication held: the package gives another region of interest or carrier status, to which they do not belong, or does not list the member. Enter them again on the family page where they still hold. |
| `manifest_causal_variants_region` (warning) | The package gives the family's indication another region of interest, and the causal variants or carrier tests it holds stay, as they are not on another chromosome. Check on the family page that they belong to the disorder of that region: the sign-out takes the tests as recorded. |
| `package_same_individual_outside` | The package links a member to a sample as the same individual (`same_individual_as`), and that sample is neither in the package nor an active member of the family (its ID written as the family holds it, case included), or, for an overwrite, a member the overwrite makes inactive. Import the package that lists it first, or take the link out of the package ([Correcting a delivery](#correcting-a-delivery)) and link the samples in the family's members editor once both are in the family. |
| `package_same_individual_not_made` (warning) | The package links two samples the family holds already as the same individual, and the family does not link them. An update does not make the link: link them in the family's members editor, or overwrite, which makes the package's links the family's. |
| `package_adds_members` (warning) | The package adds members to a family that exists. Update and overwrite add them to the family's pedigree: check that they belong to it. |
| `package_fills_member_values` (warning) | The family holds another analysis, and the package gives a member the family holds a value the family does not know yet (a sex, a parent, a status). The import fills it in and keeps every value the family knows: check that it is right. |
| `package_files_without_checksum` (warning) | `coga-package.json` lists files without a `sha256` or `md5`. CoGA computed their SHA-256 (the import records it), but cannot check that the copy on the share is what the pipeline made. Acknowledge it to approve, or have the pipeline or its copy step write the checksums. |
| `package_files_proposed` (warning) | The import reads files `coga-package.json` does not list (put into the folder after the pipeline wrote it, such as a CRAM added later): CoGA listed them in the package with their size and the SHA-256 it read (**Correct…** and **Package…** name them). Check that they belong to the package, and acknowledge it to approve; or leave their dataset out in **Correct…**, or have the pipeline write the package file again. |
| "The delivery's warnings changed since you looked at them" (409, approval) | CoGA checked the delivery again after you opened the list (what CoGA holds changed), and its warnings are not the ones you acknowledged. Look at them again, and approve it as it is now. |
| `package_file_not_listed` | The import reads a file `coga-package.json` does not list, and CoGA could not list it (no regular file of the folder, or unreadable), or a correction named it. Point the dataset at a file the package lists, or leave it out (**Correct…**); or put the file right, which makes a new delivery. |
| `package_folder_link` (warning) | The package's `ped/` folder, a long-read dataset folder, a sample's folder in one, or a folder in that is a symbolic link. The message says where it leads, relative to its import folder, or that it lies outside the import folders. The package list and Discover follow it (a member may come from it): check that what it holds belongs to this family, or put the files themselves in the package. |
| "Package manifest path '…' starts with '~'", "… runs through a symlink loop", "Package manifest paths must stay within the package directory" (400) | A path in the manifest names no file in the package. Write it relative to the package folder, without `~`, and replace a symlink on it that leads out of the package or loops. An import job of such a package ends failed with the message. |
| `manifest_schema_version_unsupported` | `schema_version` is not 1. |
| `dataset_vcf_index_missing` | A compressed VCF has no `.tbi`, `.csi` or `.idx`. |
| `manifest_relationship_unknown_member` | A `family.relationships` entry names someone in neither the PED nor `family.add_members`. |
| `manifest_indications_too_many` | The manifest names more indications than a family has (five). |
| `manifest_clear_donor_model` | An indication states that a donor is without the disorder (`clear_donor`) under a model other than XLR, or without one. Only an X-linked recessive call reads it: correct the model, or leave `clear_donor` out. |
| `manifest_carrier_test` | An indication gives a member a `carrier_test` without a carrier status the test gave, or for a causal variant the indication does not name. Give the carrier status, or correct the test's `variants`. |
| `manifest_indication_member_unknown` | An indication's `members` names someone in neither the PED nor `family.add_members`. |
| `dataset_vcf_sample_unknown` | The phased family VCF has a sample column no member is, such as an affected relative or a PGT index the PED lacks: add it as a member with **Correct…** in Deliveries, or leave the haplotypes out of the import. |
| `ped_file_missing` | The package folder holds no PED at its top (`<family>.ped`). A PGT folder whose only PED is the pipeline's `ped/combined.ped` needs the family's PED put at its top: the couple, the embryos (`role=embryo`) and the index ([PGT package](#4-package-layout-and-manifest)). |
| `existing_family_or_samples` | The family or a sample exists; choose `update` or `overwrite`. |
| `nipt_alignment_not_proposed` (warning) | Discover proposed no aligned reads for a parent of a monogenic NIPT pair: several files are named after the sample, or its file has no index beside it. Name the parent's alignment with **Correct…** in Deliveries, or add the index, to see its reads in the genome browser. |
| `nipt_pair_detected` (warning) | Discover took the folder for a monogenic NIPT pair. Check the samples it took for the maternal plasma and for the father. |
| `ped_proposed_from_folders` (warning) | Discover found no PED and took the members from the long-read per-sample folders (a couple when of opposite sex). Check them before approving the delivery. |
| `snv_multiple_candidates` | A short-read WGS folder holds two or more annotated callsets of the family (`<family>.GRCh38.annotated.vcf.gz`, `<family>.GRCh38.annotated.<suffix>.vcf.gz`), and Discover does not choose between them: nothing is proposed. Leave one in the folder, or name the family's SNV callset in the package file's `snv` dataset. |

**Import jobs**

| Message or symptom | Cause and fix |
| --- | --- |
| A job stays `queued` | No worker is running: the API runs none (`FAMILY_IMPORT_WORKER_COUNT=0`, as with Docker Compose) and no import-worker process is up. Check `docker compose ps import-worker` and `docker compose logs import-worker`: a process that refuses to start says why (another schema revision, `FAMILY_IMPORT_WORKER_COUNT` 0 for the worker). |
| "Not run: the account that requested this import has been deactivated …", "Not run: the account that requested this import is no longer a superuser or an administrator …", "Not run: … only an administrator overwrites an existing family …", "Requesting user no longer exists" (a job) | The account that queued the job was deactivated, lost its role (or, for an overwrite, is no longer an administrator), or was deleted before a worker ran it; a job runs only as the active account that queued it. Nothing was written: queue the import again as an active superuser or administrator (an overwrite: an administrator, or import with update). |
| "The dataset failed on an unexpected error (…); the server log shows where it failed." (a dataset), "The import failed on an unexpected error (…) …" (the job) | An error CoGA did not raise in its own words, such as a database or file error, named by its kind (for example `OperationalError (ConnectionResetError)`). Its text is not shown, as it can quote the values it was reading. The server log names the import job (and the dataset) with the error's kind and frames. |

**Data files**

| Message or symptom | Cause and fix |
| --- | --- |
| "sample column(s) … match no sample in the family" | Set `vcf_sample` on the dataset (a file with one sample column). |
| `dataset_vcf_sample_shared` | Two columns of the SNV family VCF resolve to one sample, as a `vcf_sample` on a multi-sample file makes them: remove `vcf_sample` from the entry, or rename the columns to their samples. |
| "… has no sample column for X: '…' is Y" | A per-sample file names another sample: point the entry at X's own file or, if the file is X's after all, set `vcf_sample` on X's entry. An upload (TRGT, Sniffles, Spectre) takes X's own file. |
| "… VCF has no #CHROM line", "… has a record before its #CHROM line", "… has more than one #CHROM line" | An uploaded Sniffles or Spectre VCF has no header line naming its sample columns before its records, or two files were joined into one: upload the sample's VCF as the caller wrote it. |
| `dataset_per_sample_unsupported` | `snv.per_sample` in a family that is not `analysis_type: monogenic_nipt`, whose `source_format` does not name the caller that made the files. For the long-read pipeline's per-sample calls set the caller (`source_format: deepvariant`, or `clair3`…); else give a joint VCF as `snv.family_vcf`. |
| `dataset_callset_unnamed` | The SNV family VCF's `source_format` is `auto`, its header names no caller CoGA reads (HaplotypeCaller, Mutect2, DeepVariant, Clair3) or two of them, and it holds no imputed genotypes ([Small-variant callsets](#small-variant-callsets)). Name the caller that made it as the dataset's `source_format` (**Correct…**), such as `haplotypecaller` or `deepvariant`. A single-file upload of such a file is refused (400) with the same message: choose its callset. |
| `dataset_callset_invalid` | The SNV dataset's `source_format` is not a callset's name: write the caller in lower-case letters, digits and underscores, starting with a letter (`haplotypecaller`, `deepvariant`, `clair3`, `glimpse2`…). |
| "The family's callset also holds the calls of …" | A per-sample SNV import that does not bring every sample's file would drop the others' calls: import every sample's SNV file together. |
| `dataset_vcf_not_single_sample` | A VCF under `snv.per_sample` (a NIPT pair's, or a long-read sample's) holds no sample column or more than one. |
| `dataset_vcf_unreadable` | A package VCF could not be read to its end ([Validation](#validation), *Whole VCFs*): a `.vcf.gz` cut short or damaged in a copy, a BGZF file without its end-of-file block, a plain-text VCF named `.gz`, or a NeedlR, TRGT, HiFiCNV, chrM or chrM SV VCF that is not UTF-8 text. Discover refuses so an SNV file or a NIPT pair's parent VCF whose header it cannot read. The message names the file, and the sample where the file is a sample's. Copy the file again from where the pipeline wrote it. An import that meets such a file fails its dataset with "… could not be read: it is cut short or damaged, or is not gzip". |
| `dataset_vcf_record_cut` | A package VCF's last line is a record cut short: no line end, and fewer columns than its `#CHROM` line names, as a plain-text copy cut short leaves it. The readers would skip that record without a word. Copy the file again from where the pipeline wrote it. |
| `dataset_vcf_too_large` | A package VCF is larger than the import reads: an SNV, phased or chrM VCF with a line longer than 16 MiB, or a NeedlR, TRGT, HiFiCNV, chrM or chrM SV VCF, which the import reads whole, larger than `MAX_UPLOAD_BYTES` on disk or `MAX_DECOMPRESSED_UPLOAD_BYTES` unpacked. Check that the manifest names the right file; the import would refuse it. |
| `dataset_vcf_other_assembly` | A package VCF was called on another genome build than the package's project: its header's chromosome lengths are another assembly's, which the message names ([Validation](#validation), *The build a VCF was called on*). Deliver the package for a project of that assembly, or the VCF called on this one. |
| "… was called on GRCh37, not on GRCh38: its header gives GRCh37's chromosome lengths. Nothing was stored." (an upload of small variants, structural variants or TRGT calls, 400) | As above, for a single-file upload: the family's assembly is another than the file's. |
| `dataset_annotation_missing` (warning) | The SNV callset's header declares none of the fields CoGA reads an annotation from; the message names each and what goes without it. Annotate the VCF with it and deliver it again, or acknowledge that the analysis runs without. |
| `dataset_chromosome_absent` (warning) | A whole genome's SNV or NeedlR callset has no record on a chromosome of 1 to 22 or X: a calling or merging step probably lost it. Compare the file with the pipeline's output before approving the delivery. |
| `dataset_table_unreadable` | An embryo's APCAD table or segregation table (`.csv` or `.bed`, gzipped or not), or a monogenic NIPT sample's coverage target table, could not be read to its end: cut short or damaged in a copy, a BGZF file without its end-of-file block, or a plain-text file named `.gz`. The message names the embryo or sample and the file. Copy the file again from where the pipeline wrote it. |
| `dataset_vcf_no_sample_columns` | The phased family VCF of `haplotypes` has no `#CHROM` line naming its samples (none at all, or one with only the fixed columns): the import could give no member a genotype from it. Copy the file again from where the pipeline wrote it. |
| `nipt_vcf_column_named_otherwise` (warning) | A NIPT pair's VCF names its one sample column neither as the member nor as the entry's `vcf_sample`; the import reads it as the member's calls ([Monogenic NIPT pairs](#monogenic-nipt-pairs)). If the file holds the member's verified tube, set the entry's `vcf_sample` to the column's name; if not, correct the manifest. |
| `coverage_target_table_columns` | A per-target coverage table's header lacks `chromosome`, `start`, `end`, `attribute` or `mean`. |
| `coverage_content_undeclared` (warning) | A coverage BED's manifest entry has no `content`: it imports as `unknown`, drawn without an axis and never read as depth. Add `content: read_depth` or `content: log2_ratio` and import again. |
| `coverage_content_invalid` | A coverage BED's `content` is neither `read_depth` nor `log2_ratio`. |
| "Declare what the coverage BED holds: content=read_depth or content=log2_ratio" (BED upload, 422) | A coverage BED was uploaded without `content`. Choose what it holds in the form, or pass `content`. |
| A coverage track drawn *without an axis*, or *"… is not read as depth"* in the mtDNA QC notes or the NIPT coverage check | The coverage BED declares nothing (`unknown`), or holds log2 ratios. Upload or import it again with what it holds. |
| "VCF file must be plain text or gzipped" (small-variant upload, 400) | The file is neither text nor whole gzip: a `.vcf.gz` cut short in a copy, or damaged. Copy it again; a refused upload with `overwrite` kept the stored callset. |
| "The VCF …, line …: the genotype (GT) of … is '…', which is not VCF's allele notation (such as 0/1, 1\|0 or ./.)" (small-variant upload, 400, or the `snv`, `haplotypes` or `mito` dataset; a long-read sample's file: "The SNV file of … (…), line …: the genotype (GT) is …") | A record's `GT` is a word (`HET`, `HOM`, `REF`) or anything else VCF's allele notation does not use ([section 6](#6-single-file-uploads)): the file is malformed. A refused upload with `overwrite` kept the stored callset; a package dataset failed, and the import put the family back as for any failed dataset. Correct the file, or the tool that wrote it, and import or upload it again. |
| "… is not valid gzip: it is truncated (it does not end with BGZF's end-of-file block)" (an upload, 400, or a package dataset) | The file is BGZF (bgzip's `.gz`) and its last block is not BGZF's end-of-file block: it was cut short, perhaps exactly where a block ends, which `gzip -t` passes ([A BGZF file cut where one of its blocks ends](#where-each-dataset-lands)). Nothing was replaced. Copy the file again from the pipeline's output. |
| `dataset_file_without_record` (warning) | A data file holds nothing after its header. The import will fail its dataset and keep the stored data as it was: use the complete file. |
| "No valid TRGT records found" (TRGT upload, 400, or the `repeats_trgt` dataset: "The TRGT VCF of … (…): No valid TRGT records found" for a sample's file, "The family TRGT VCF (…): No valid TRGT records found for …" for a family VCF) | The TRGT VCF holds no record for the sample (a family VCF: for the samples it names): a header alone, or a file cut short in a copy. Nothing was replaced. Use the sample's complete TRGT VCF. |
| "… holds no record of the … track", "… holds no interval on a primary chromosome …", "… holds no segment", "… holds no APCAD value for …" | A package's track file holds nothing its reader can store: an empty or truncated pipeline output, or another file than the manifest means. Its dataset failed before the track was deleted ([Where each dataset lands](#where-each-dataset-lands)). Correct the file and import again. |
| "Paraphase JSON for … holds no gene result", "The NeedlR file of … holds no structural variant", "The SNV file of … holds no record" | That sample's file holds no result; its dataset failed before the sample's data was replaced. |
| "No mitochondrial call was replaced: the chrM VCF of … holds no variant record" (the `mito` dataset) | A sample's chrM VCF holds no variant record: a failed analysis or a file cut short. Every sample's mitochondrial calls are as they were; rerun the analysis and import its VCF. |
| "No mitochondrial call was replaced: the chrM SV VCF of … holds … record(s), none on chrM" (the `mito` dataset) | The entry's `sv_vcf` is another SV callset than Sniffles2's chrM calls, such as the sample's genome-wide SV VCF. Point it at the chrM SV VCF. |
| "No valid BED records found" (BED upload, 400; the `coverage` dataset, "The coverage BED of … (…): No valid BED records found"; the `apcad` dataset for an embryo's VCF without a record, read as a BED, "The APCAD file of … (…), read as a BED: No valid BED records found") | The BED holds no record: an empty or truncated pipeline output. A dataset's message names the sample and the file by its path in the package. The dataset checks every sample's file before it replaces a track, so every sample's track is as it was; an upload replaced nothing. Correct the file and import or upload it again. |
| "TRGT VCF line … holds a value that cannot be read where a number is expected; nothing was stored" (TRGT upload, 400, or the `repeats_trgt` dataset) | A record holds a position, motif count, allele length, purity or motif span that cannot be read, or a position beyond any chromosome: a damaged file or another format. Nothing was replaced. |
| "Paraphase JSON for … holds a value that cannot be read where a number is expected (total_cn of …); nothing was stored" (the `paraphase` dataset) | That gene's copy number is beyond what Postgres's `integer` holds: a damaged file or another format. No sample's Paraphase results were replaced. |
| "Paraphase JSON for … is in neither of Paraphase's layouts (… in the result of …); nothing was stored" (the `paraphase` dataset) | That gene's result has a `region_specific_info` that is not an object, or writes a field both there and at its top level: neither Paraphase 3's layout nor Paraphase 4's, so a fusion or a gene copy number cannot be read. No sample's Paraphase results were replaced. Import the JSON as Paraphase wrote it. |
| "The NIPT SNV file of … holds no record; no NIPT call was replaced" | A monogenic NIPT's per-sample SNV file holds nothing after its header. Neither file's calls were replaced. |

**Incomplete families**

| Message or symptom | Cause and fix |
| --- | --- |
| *Import incomplete* for `snv` or `haplotypes`, with no import job | A small-variant upload with `overwrite` failed after deleting the callset it replaced ([section 6](#6-single-file-uploads)). Upload the callset again, or import it. |
| *Import incomplete*: "A single-file upload … began rewriting this family's data and has not finished" | An upload is still running, or one stopped (a restart, a crash, out of memory) or failed after its first write to ClickHouse and could not put back what it deleted ([the mark](#the-mark-of-an-upload-that-did-not-finish)). Once no upload of the family runs, upload again with `overwrite` each dataset and sample the banner names (or import it again with overwrite); each leaves the mark as it is brought again. |
| *Import incomplete*: "A deletion of this family's data … began and has not finished" | A deletion of the family's data (an admin's deletion of a sample, of its structural variants or of the family; a PED upload or manual family that replaced it; a structure change that cleared its data) is still running, or stopped or failed after its first write to ClickHouse ([the mark](#the-mark-of-an-upload-that-did-not-finish)). Once it has ended, upload or import again, with `overwrite`, each dataset and sample the banner names; or, for a sample's deletion, delete the sample again: once it is gone its own items go. |

**Reference data**

| Message or symptom | Cause and fix |
| --- | --- |
| Empty viewers or gene search | The assembly's reference data is missing (section 1). |
| dbNSFP `missing` on every gene | The dbNSFP gene file is not at `GENE_REFERENCE_DBNSFP_GENE_PATH`. |

## 8. Demo data and helper scripts

Synthetic demo families and their loader are described in [demo/README.md](../demo/README.md);
the helper scripts are listed in [scripts/README.md](../scripts/README.md).

## Exploratory ancestry PCA after an import

The exploratory ancestry PCA is outside the intended purpose ([ancestry-pca.md](ancestry-pca.md)).
Nothing in a package or an upload has to declare anything for it. Within half a minute of an import or
upload that changed a GRCh38 family's small variants, the ancestry worker calculates a projection
from the stored callsets, once no import of the family is running; it reads whether each covers a
genome, an exome or only part of the markers. It never fails or delays the import.

