# Clinical traceability, sign-out and audit

A signed-out analysis must be reproducible and defensible: it states what produced it, and who
decided what and when. This page covers what CoGA records, how sign-out works, how tampering is
detected, and the limits. It is for developers and auditors; lab users find the same in plain
words in the in-app reference
([clinical-traceability](../frontend/src/content/docs/clinical-traceability.md), at
`/docs/reference/clinical-traceability`).

**What sign-out is.** The analytical sign-off, by a supervisor: it closes the analysis and freezes
it into a *signed version* (in the UI also *signed report*; *Sign out report* makes one). It is not
the medical sign-off. The device boundary is *annotated VCF → closed, frozen analysis in CoGA*
([TF-02 §3](regulatory/TF-02-device-description.md)). The clinical report is drafted and medically
signed in the hospital's electronic patient record (EPD), outside the device, and refers 1:1 to the
signed version. A family that holds several analyses signs each out on its own (*One sign-out per
analysis*, below).

Code comments number the parts: Phase 0 annotation manifest, Phase 1 evidence snapshots and drift,
Phase 2 clinical audit trail, Phase 3 sign-out.

## What is recorded

| Record | Where | What it holds |
| --- | --- | --- |
| Annotation manifest | `family_annotation_manifest` | per analysis of a family, the versions of the tools and databases that produced its annotated input (VEP, ClinVar, gnomAD, dbNSFP, SpliceAI, callers, pipeline) |
| Evidence snapshot | `small_variant_reviews.acmg_evidence_snapshot`, `structural_variant_reviews.cnv_evidence_snapshot`, `repeat_expansion_reviews.evidence_snapshot`, `paraphase_reviews.evidence_snapshot` | what the classifier saw, per ACMG classification of a small variant and per CNV (ClinGen) classification of a structural variant or CNV; the calls a repeat-locus or Paraphase-region review rests on, when it carries a classification or the Report tag |
| Clinical audit trail | `clinical_audit_events` | who changed what and when, with before and after: reviews and compound-het pairs, the pedigree, members, indications and phenotypes, the case's status, assignee and reviewer, the manifest, the NIPT artifact list, a gene-panel version's first use, the family's deletion, sign-out (below) |
| Pedigree history | `family_structure_versions` | the pedigree after each change (members with sex, role, affected and carrier status, and the relationships), one version per change, hash-chained per family |
| Signed reports | `report_signouts` | each sign-out as a frozen, versioned, content-hashed snapshot, found again by its report code |
| HTTP audit log | `audit_log_events` | every API request, with the user and a masked body |

### Annotation manifest

Three sources, each named in `source` (how each is captured:
[annotation-provenance.md](annotation-provenance.md)):

- `vcf_header`: the VCF headers, read at import;
- `manifest`: the pipeline's own record in a package;
- `manual`: an admin's replacement through `PUT /families/{family_id}/annotation-manifest`, always
  recorded as manual. Later imports leave a manual manifest alone, and so does the restore of a
  failed one, also for a replacement made while that import ran: written for the delivery being
  imported, it stays with the data from before it until an admin replaces it again.

The manifest is kept **per analysis**: one row per family and analysis (`analysis_type`, the key of
the analysis's package record; `unspecified` for a package that named no analysis and for a
single-file upload). A family sequenced short-read and then long-read WGS keeps both: each import
writes its own analysis's row and leaves the other's, so the long-read import never replaces the
short-read analysis's VEP, ClinVar, reference FASTA or caller.

An analysis's manifest is its own row laid over the row of no analysis (`unspecified`: an
upload's, a package's that named none: their data is every analysis's, *One sign-out per analysis*,
below). For a module both name, the analysis's own fields win and the versions per modality are
joined. The row of an analysis the family does not hold (an import that was put back) states
nothing. A row an admin replaced is that analysis's whole manifest. A family that holds no analysis
has one manifest, of the row of no analysis.

An import and a replacement of one family take turns on one lock, so neither overwrites the other
halfway. A replacement names the analysis whose manifest it replaces (`analysis_type`; required
for a family that holds several, 422 otherwise), and its audit event names it too.
`GET /families/{family_id}/annotation-manifest` returns one manifest per analysis the family holds
(`analyses`), each merged with what CoGA itself loaded: the reference assembly, the gene-loci source
(`gene_loci`: GENCODE, or the UCSC table used when GENCODE could not be fetched), CoGA's current
ClinVar release (`clinvar_coga`), the Monarch release, the HPO release with the SHA-256 of the
ontology file its terms came from, the release of HGNC's gene names (`gene_names`), and the current
list of genes known for incomplete penetrance (`gene_penetrance`)
([how each is read](annotation-provenance.md#the-reference-modules)). The pages show each
analysis's list; a sign-out of an analysis freezes that analysis's.

### Evidence snapshot of a small variant

Taken on every ACMG save, with the time. It holds:

- the variant's annotation version and annotation-set hash. The hash changes with any annotation of
  the variant, so it is the drift key;
- its ClinVar: each ALT's value in the ClinVar release CoGA loads (`clinvar_coga`,
  [the release CoGA loads](data-import.md#clinvar)), as the variant list serves it: the release,
  the classification, the review status and its stars, the conditions and the VariationID, or why
  it has none (`not_in_release`, `no_release`, `not_available`). The save reads the assembly's
  current release. This is the one ClinVar CoGA shows and uses for a small variant; the ClinVar of
  the callset's annotation is not frozen;
- the values the classification rests on, as the ACMG dialog reads them: from the primary
  transcript (MANE Select, then canonical, then most severe impact; its id in `transcript_id`),
  through the variant list's own helpers (`small_variant_review_acmg.small_variant_evidence`).

Those values, by group:

- `consequence`: the term or terms (`effect`) the null, missense, synonymous and length-change
  criteria read (PVS1, PM4, PP2, BP7, and those a consequence rules out); the HGVS c. description
  (`hgvsc`), from which BP7 reads an intronic variant's distance to the splice sites; the `impact`; LOFTEE's
  loss-of-function call (`lof`) for the PVS1 strength; LOFTEE's flags (`lof_flags`) and VEP's NMD
  prediction (`nmd`), either of which makes PVS1 Consider, as a low-confidence call (`LC`) does. For a multi-allelic record (ALT `G,T`)
  only, the ALT these values are of (`alt_allele`): the transcript alone does not say which
  allele's annotation was read.
- `frequencies`: the gnomAD allele frequency the frequency criteria read (`gnomad_af`); the gnomAD
  datasets the variant's callset was annotated with (`gnomad_annotated`; none when none), which say
  whether a variant without that frequency is absent from gnomAD (PM2); the exome, genome, gnomAD
  popmax, VEP `MAX_AF` (`max_af`) and TOPMed frequencies and gnomAD allele, homozygote and
  hemizygote counts the filters read; gnomAD's FAF95 (`gnomad_faf95_af`), which BA1 and BS1 read.
  Only where a gnomAD allele-frequency field lists several different values, of which none is read:
  those fields with their values (`gnomad_af_unread`), for which PM2 is offered, never applied.
  For a chrM variant only, the homoplasmic and heteroplasmic frequencies the mtDNA criteria read
  (`gnomad_mt_af_hom`, `gnomad_mt_af_het`, `helix_af_hom`, `helix_af_het`).
- `in_silico`: CADD (`cadd_phred`), REVEL, SpliceAI (`spliceai_max`), SIFT, PolyPhen and the
  AlphaMissense class and score.
- `gene_constraint`, for a missense variant only (null for any other): the gene's gnomAD missense Z that PP2 reads
  (`gene_missense_z`) and its source (`gene_missense_z_source`).

Every field is frozen, `null` when empty, so a value that appears later is a change. A value JSONB
cannot hold (NaN, infinity) is frozen as `null`.

**PP2's missense Z.** A missense variant has `missense_variant` among its consequences, as the
dialog decides for PP2 (`reads_gene_missense_z`). PP2 reads the missense Z for no other variant, so
for those the group is left out and the gene's profile is not read (the owner's decision,
2026-10-20). The value comes from:

1. the gene's profile (`gene_info`), not the variant's annotation, through the variant list's own
   lookup (`gene_constraint_metrics.fetch_gene_constraint_metrics`) in the profiles of the
   family's assembly, for the gene the variant is served with: the primary transcript's gene id,
   else its symbol (in any letter case), else the variant's first gene;
2. else the VCF's own `MISSENSE_Z`, which the import stores in the primary transcript's
   annotation as `gene_missense_z` and the variant list serves in `annotation_extra`
   (`small_variant_review_acmg.pp2_gene_missense_z`, the owner's decision of 2026-10-28).

The source is `gene_profile` or `vcf`; it is `null`, with the value, when neither holds one.

### Evidence snapshot of an SV or CNV

A structural variant (SV) or CNV has no annotation-set hash in ClickHouse. Its snapshot
(`services/structural_variant_evidence.py`) is taken on every save of a CNV scoring and holds:

- what the CNV classifier reads: the SV's type, the genes its caller names, how many
  protein-coding genes it hits an exon of (`gene_count`) and the row of section 3 that number is
  (`gene_count_tier`), what ClinGen's dosage curation says of its own loss or gain (`dosage`, below) and
  its inheritance, read from the parents' calls (`services/structural_variant_inheritance.py`), so the
  snapshot is read with the SV's calls and the family's pedigree. The classifier reads no population
  CNVs (DGV, gnomAD-SV); the analyst scores those criteria by hand;
- what each parent shows of the SV (`parents`), for the callers that call each sample apart
  (HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre, a manual file): the parent's sample and role;
  their own call of the same SV by that caller, with its ID and place and how much it overlaps;
  where no parent has one, their depth over a loss or gain on chromosomes 1 to 22 as the median log2
  ratio of that caller's bins and their number, or not measured
  (`services/sv_parent_evidence.py`). A missing call shows nothing, so these SVs are never de novo.
  Empty for NeedlR, whose rows hold the parents' calls;
- the event (caller, chromosome, start, end, length, breakend partner), a hash of its whole
  annotation record, and the time;
- the versions the evidence comes from: those the manifest records for the SV callset
  (`by_modality.sv`, else `pipeline`), the reference assembly and the gene loci. They are recorded,
  not compared.

`dosage` (`services/cnv_dosage.py`, the object the SV page serves as `cnv_dosage`) holds the regions of
the clinical CNV knowledgebase the SV overlaps, each with ClinGen's score and the share covered, the
genes ClinGen scores 3 with the part of each the SV takes, the constrained genes 2H reads, the regions of
score 40 that hold the SV whole with why no benign row is suggested, and how many genes were not read. The
knowledgebase and each release of ClinGen's dosage file stand beside them. It is null for an SV that
changes no copy.

The drift key is `evidence_hash`, SHA-256 over the evidence without the numbers and releases that can
move without moving a suggestion (`structural_variant_evidence._compared`; "Evidence drift", below).
Genotype calls are not held. A save, with a scoring or without, for an SV not in the family's data gets 404; a scoring saved for a
family without an assembly (no SV storage to read) is stored without a snapshot.

**One SV, several callers.** Several callers can call one event under one SV id (an uploaded SV's
id names no caller, and a NeedlR SV's has the same form); they share its review. Each caller's call
is its own row on the SV page, with its own genes and inheritance. So the snapshot is taken
from the row of the caller the scoring was made on, which the save names in `source` (the
classification dialog sends the row's caller):

- a save naming no caller takes the SV's one row. When several callers call the SV the row cannot
  be told, so it gets 422 rather than a snapshot of another caller's row;
- a save naming a caller that does not call the SV gets 404.

The snapshot names its caller (`evidence.source`) and holds that caller's genes, inheritance
and what the parents show; the drift check compares it with that caller's row.

### Clinical audit trail

Written in the same transaction as the change it records, so it cannot drift from the data. Each
family has its own chain; five system chains hold what belongs to no family.

| Action | Written by |
| --- | --- |
| `classification`, `tags`, `note` | a review save of a small variant, SV, CNV, repeat locus (`repeat:<locus_id>`) or Paraphase region (`paraphase:<gene_symbol>`) |
| `compound_het_pair` | a save that records, changes or breaks up a compound-het pair |
| `pedigree` | a change of the pedigree or its members |
| `phenotype` | every change to a family's phenotypes |
| `reviewed_variant_data_replaced` | a package import with overwrite that changed, or may have changed, the data of a variant the family has reviewed, one event per variant (*Reviewed variants an overwrite changed*, below) |
| `family_indications_set` | every change of a family's indications, with the indications before and after and what made it (`metadata.source`: `editor`, `import` or `ped_upload`); a write that leaves them as they were, such as an update import naming the same indications, records none |
| `family_case_set` | every save that changes a family's purpose, status, assignee or reviewer, with the case before and after (the purpose and the status by their key and label, each person by their id and user name) and a summary naming what changed; a save that leaves all four as they were records none |
| `request_number_set` | every change of an analysis's request number, by a package's import or on the family page, with the number before and after, and the analysis (`metadata.analysis`) |
| `pregnancy_facts_set` | every change of what is stated of a NIPT's pregnancy, by a package's import or an analyst on the NIPT page, with both facts before and after, and the analysis (`metadata.analysis`; *The pregnancy of a NIPT*) |
| `requested_panels_set` | every change of the gene panels requested for an analysis, with each panel's version and gene-list digest before and after, and the analysis (`metadata.analysis`); a save that leaves them as they were records none |
| `signout_submitted`, `signout_returned` | an analysis handed over for sign-out, with the concerns its submission showed, and sent back, with the reason (*Handing an analysis over for sign-out*) |
| `search_marked`, `marked_search_removed` | a search marked for an analysis, with its filters, what it read and what it returned (and the mark it replaces, when the same search was marked before), and a marked search removed (*Marked searches*, below) |
| `family_deleted` | a family's deletion |
| `annotation_manifest` | an admin's manifest replacement, with the old and the new manifest |
| `panel_applied` | the first use of a gene-panel version by a search of an analysis (`metadata.analysis`; *Gene panels applied*, below) |
| `diagnostic_panel_set` | every change of an analysis's diagnostic gene panel, with the panel, its version and its gene list's digest before and after, and the analysis (`metadata.analysis`) |
| `sign_out` | a sign-out (*Sign-out*) |
| `nipt_artifact_added`, `nipt_artifact_updated`, `nipt_artifact_removed`, `nipt_artifacts_auto_seeded`, `nipt_artifacts_imported` | every NIPT artifact-list change, on its own chain (`system:nipt-artifacts`); an import of the NIPT-M pipeline's recurrent table names the file and every allele it listed |
| `repeat_count_correction_recorded` | every record of a repeat locus's count correction, on another (`system:repeat-loci`): the locus, and the record before and after (its count correction, `count_offset`, and its reason) |
| `import_delivery_incomplete`, `import_delivery_ready`, `import_delivery_needs_attention`, `import_delivery_checked_again`, `import_delivery_superseded`, `import_delivery_gone`, `import_delivery_added`, `import_delivery_revised`, `import_delivery_dry_run`, `import_delivery_queued`, `import_delivery_refused`, `import_delivery_imported`, `import_delivery_failed`, `import_delivery_offered_again`, `import_delivery_reopened`, `import_delivery_overwrite_failed`, `import_delivery_changed_after_import`, `import_delivery_archived`, `import_delivery_change_resolved` | every change of a delivery's state and every correction of its package, on the third (`system:import-inbox`): the watcher's by `system:import-watcher`, an addition by hand, a correction and a decision by the person who made it ([data-import.md](data-import.md#watched-import-folders)) |
| `clinvar_release_current` | a ClinVar release made the current one of an assembly, on the fourth (`system:clinvar-releases`), with the release before and after |
| `event_log_month_removed` | a month of `audit_log_events` or `ui_events` removed after its export, on the fifth (`system:event-log-retention`): the table, the month, its rows, and the export file and its SHA-256 |

An unchanged re-save writes no event; a save that clears or deletes a review is recorded like any
other change.

**`classification`.** For a small variant: the ACMG class, the accepted criteria, the point total,
the VUS tier, every stored criterion (its strength, whether accepted, its evidence text, whether an
automatic suggestion, the analyst's note and the PubMed IDs it rests on), the condition the class is
given for (`classified_for`: its name, its MONDO or OMIM number and the inheritance, each of the last
two null when not stated), and the review's classification text as stored (the label the review dialog
writes with the class tag, or a text sent through the API alone). A change of that text is
recorded like a change of the ACMG record, and the summary names it after the class
(*Classification text VUS - class 3 → Likely pathogenic - class 4*). A quick tag toggle
(*Review*, *Exclude*, *Report*) sends the text back as stored, so it writes a `tags` event and no
`classification` event; the review dialog changes the text only when another class is chosen.

A save that gives a small variant another class than one of CoGA's other reviews of the same alleles,
or an SV another than one of the reviews of the same SV (`services/earlier_classifications.py`,
`services/earlier_sv_classifications.py`: of the families the reviewer's projects hold, and of this
family's other analyses), says so on the event that records the class: the summary ends with
*differs from an earlier class in CoGA* and the reason the reviewer gave, or that none was given.
`metadata.class_difference` holds the reason and the IDs of the reviews that differ, not their
families: a reader of this family's trail need not be a reader of theirs. The save is never refused
for it.

For an SV or CNV: the reviewer's classification and the CNV (ClinGen) scoring (class, kind, point
total, the accepted criteria with their points, every stored criterion in the same detail, its
evidence text being the analyst's note), and the condition the class is given for. SV and
CNV events carry `metadata.modality = "sv"`, so an SV id is never read as a small variant's.

Every `classification`, `tags`, `note` and `compound_het_pair` event of a small variant, SV or CNV
review names the family's analysis whose review it changed (`metadata.analysis`; '' for a review
made while the family held none, *Reviews per analysis*, below). The trail serves it as the
event's `analysis`, '' as null. A repeat-locus or Paraphase-region review is the family's for one
assembly, not one analysis's, so its events name no analysis (`metadata` holds the `modality`,
the `assembly_id` and the `evidence_digest` of the calls it rests on) and the trail serves their
`analysis` as null.

Any change to the record writes an event, even when the class stays, and the summary names the
change (*ACMG criteria updated (…): PM2 moderate → supporting*). Points are recorded as the
database reads them back, so a total of -0.0 is stored as 0 and the chain still verifies.

**`compound_het_pair`.** The review of a compound-heterozygous pair, given on one variant's review
with its partner. A save that records, changes or breaks up a pair writes one event per changed
pair, with the pair before and after (partner, gene, classification, tags, note, phase). It is
filed under the variant whose review held the pair: the saved variant or, for a pair the save
broke up by pairing either variant with another, the variant that held it. The summary names the
partner (*Compound-het pair with 1-200-C-T: classification Likely pathogenic → Pathogenic*);
`metadata.compound_het_group_id` names the pair's group.

**`pedigree`.** A change of the pedigree or members:

- its creation (*Pedigree recorded with 3 members: …*);
- an edit of the structure or of members (sex, role, affected or carrier status, parents, a rename,
  a member made inactive);
- a package import that changes a member's affected or carrier status;
- an admin's deletion of a sample with its data.

It holds each changed member and, when they changed, the couples, links of unknown degree and
same-individual links (two samples of one person), before and after. Its metadata names the structure version the change stored, with its hash and the
change's reason. An edit that leaves the pedigree as it was writes none
([family-member-management.md](family-member-management.md#what-is-recorded-of-a-change)).

Structure versions are numbered per family row, so a family made again under a deleted family's ID
numbers its own from 1 again. Its events then also name how many structure versions the deleted
families under the ID stored (`metadata.deleted_family_versions`): its first event in its summary
(*Pedigree recorded with 3 members: …. Made again under this family ID, after 2 structure versions
of a deleted family: its own start again at 1.*), and its deletion with its latest version
(`before.deleted_family_versions`). So the ID's trail names each version once. A family never made
again carries no such count.

**`phenotype`.** A phenotype edit writes one event per HPO term added, changed or removed: the
member, the term and its label, and the status, onset, evidence, source and note before and after
(none before an added term, none after a removed one). The summary names the change (*Phenotype
changed for S1: HP:0001250 Seizure: status present → absent*).

An import that changes a family's phenotypes writes one event per changed member, as the user who
ran it, in the change's transaction and under the edit lock
(`hpo_service.record_imported_phenotype_changes`):

- a package import (*Phenotypes imported for S1 by a package import of FAM1 (manifest kept in CoGA (sha256 …)):
  added HP:0001250 Seizure (present)*);
- the restore of a failed overwrite (*Phenotypes put back for S1 after a failed package import of
  FAM1: …*);
- a failed import that removes the family it created;
- a PED upload or the Family Builder replacing a family (*Phenotypes removed for S1: the family
  was replaced by a PED upload (FAM1.ped): …*);
- an administrator deleting a family or a sample with its data (*Phenotypes removed for S1: an
  administrator deleted the sample with its data: …*, metadata `source: admin_deletion`).

Before and after hold the member and the annotations the change touched
(`{"sample_id": …, "phenotypes": […]}`, each as an edit's event holds it): before, those altered or
removed, as they were; after, those added or altered, as they are (none before when it only added,
none after when it only removed). The summary names five changes at most; the metadata names the
package (its folder) or uploaded file, the manifests the terms were read from and the import job. A family deletion
writes these events just before its `family_deleted` event; a sample deletion, before its
`pedigree` event. A member removed from the pedigree keeps its phenotypes: its sample stays,
inactive.

**`family_deleted`.** A deleted family's last event, for an admin's deletion with its data
(Admin → Data), a PED upload or hand-made family that replaces it with overwrite, or a package
import that created it and imported nothing; `metadata.source` says which. It holds who deleted it
and when, its samples by ID, its latest structure version, and what went with it: the variant
reviews, repeat calls, Paraphase results, interval tracks and raw files Postgres held, and for an
admin's deletion the small and structural variants counted in ClickHouse (*Family deleted with its
data: 3 samples (F1, M1, P1), 1204 small variants, 3 structural variants, 5 variant reviews*).

- An admin's deletion requires a reason (the owner's decision of 2026-10-27): the dialog asks it,
  and `DELETE /api/admin/families/{family_id}` without `{"reason": …}` in its body gets 400. The
  event holds it as `metadata.reason` and ends its summary with it (*… 5 variant reviews. Reason:
  duplicate of F2*). The other deletions, which their `source` explains, ask none.
- It is written in the deletion's transaction, before anything of the family is deleted (an admin's
  deletion) or before the family row goes, so a failed deletion records nothing.
- The family's chains (clinical audit events, sign-outs, structure versions) stay, unlinked from the
  family row and verifiable by the family's ID. A family made again under that ID (a replacement
  with overwrite does so at once) writes on the same three chains, so each chain of a family ID
  covers every family made under it.

### Gene panels applied

REQ-CARR-003, `services/panel_use_audit.py`. The first time a search of an analysis applies a panel
version, it writes a `panel_applied` event before it runs. Such searches are the small-variant,
SV and NIPT variant lists and their CSV exports, the NIPT report's diagnostic candidates, the NIPT
coverage and a panel chosen on the *Gene coverage* page. The event holds the panel's id, name, local
version and gene count, and its source's release: for a PanelApp panel, PanelApp's panel id, its
version of the panel, the date PanelApp gives that version, the confidence levels imported and when
CoGA imported it; for the Mendeliome, the Monarch release.

- `metadata.analysis` names the analysis whose data the search reads (`services/analysis_scope.py`):
  the one its request states, else the family's only analysis with variants of the kind searched,
  else its only analysis. A search that must name one of several analyses and names none is refused
  (`422`) and records nothing. It is '' for a search of no one analysis: the family holds none, or it
  holds several and none of them has variants of that kind.
- One event per panel version and analysis. A version already recorded for the analysis writes
  nothing; the check runs again under the family's audit-chain lock, so two searches at once record
  it once.
- An analysis's record (`gene_panels`, `gene_coverage`) and its *Gene coverage* page read the events
  of its own searches and those of no analysis the family holds, as they read the reviews
  (*Reviews per analysis*): never a panel only another analysis's search applied. A version is listed
  once, at its first use, with the analysis that use was of, so a later search never changes an entry.
- An event of no one analysis counts as a change of every analysis handed over for sign-out before it,
  one of an analysis as a change of that analysis only (*Handing an analysis over for sign-out*).
- A panel edited or imported again (each such version is archived in `gene_panel_versions`), or a
  PanelApp version imported over the same genes, is recorded again at the next search that applies
  it.
- A search whose event cannot be recorded fails with it.
- A panel applied in the variant explorer, which searches across families, is recorded for no
  family.

The HTTP audit log cannot record the panel instead: it keeps only the query's keys by default
(`AUDIT_LOG_QUERY_STRING_MODE=keys`), writes in batches after the response and can be switched
off, so it cannot anchor a signed record.

### Reading the trail

`GET /families/{family_id}/clinical-audit` returns a family's trail a page at a time, newest first,
in one fixed order (`created_at`, then `id`: the chain's order, reversed): 200 events by default, at
most 500 (`limit`). A viewer, and a reader in the family's project, are refused it
(`access_control.require_audit_trail_access`).

- `before`, the id of the previous page's last event, reads the events recorded before it, so an
  event written meanwhile is neither repeated nor skipped. An id that is not an event of the
  family's trail gets 404.
- `total` is the trail's event count, read in the same statement as the page; `has_more` says older
  events remain.

The report shows the trail as the clinical audit trail. When it shows only the newest events it
says so, on screen and atop every printed page, and **Show older events** reads the next page.

### Reviews per analysis

A review (classification with its condition, tags, note, compound-het pair, ACMG record, CNV scoring) is the review
of one of the family's analyses (the owner's decision of 2026-11-20;
`services/analysis_reviews.py`). A family may hold several analyses on the same DNA, short-read and
then long-read WGS, each signed out on its own, and the report in the EPD refers 1:1 to one
analysis's signed record. So a variant reviewed in the short-read analysis is not in the long-read
analysis's record unless it is reviewed there too, and a variant reviewed in both holds its own
review in each.

- **Stored per analysis.** Each review row names the analysis it was made in
  (`small_variant_reviews.analysis`, `structural_variant_reviews.analysis`): one review per family,
  analysis and variant. A review made while the family held no analysis is stored under none ('').
- **Named on each save.** A review save names the analysis (`analysis`) when the family holds
  several analyses with small variants of their own (for an SV review: with structural variants of
  their own): 422 without it, and 422 for an analysis the family does not hold. A family of one
  such analysis, or of none, need name none.
- **What an analysis reads.** A reading for analysis X (the variant list and its review filters,
  the review summary, the drift check, the sign-out) reads, per variant, X's own review, else the
  review stored under no analysis the family holds (the shared one). Another analysis's review is
  never X's.
- **What a save writes.** A save in X always writes X's own review: when X has none, it is made
  from the review X read (the shared one, its ACMG record and compound-het pair included) and the
  save's values. The shared review stays as it is, for the other analyses. A save that clears X's
  review keeps it empty while a shared review of the variant holds something, so X reads the
  variant as not reviewed; an empty review is no review to every reader. A compound-het pair is
  made and broken up within one analysis.
- **Read across analyses.** The Variant Explorer reads every review in effect in one of a family's
  analyses (each analysis's own, and a shared one an analysis still reads): a variant's row shows
  the tags of all of them and the most severe class, under a class filter the most severe of the
  classes asked for, with a more severe class of another review named beside it. A tag-catalogue change, a family's tag list, a structure change (a member renamed or
  removed) and the family's data clear act on the reviews of every analysis.

### Concurrent review saves

Two people saving the same review cannot silently overwrite each other.

- A save carrying the `expected_updated_at` it loaded gets 409 `review_conflict` when the review
  changed in between. Saves of one variant's review wait for each other (a transaction-scoped lock
  per variant), so the check sees every earlier save, and no save is stamped with an `updated_at`
  earlier than the version it replaces.
- A compound-het pair save (`compound_het` with a `partner_variant_id`) also writes the partner's
  review, and breaking up a pair rewrites the review of each of its variants. Each review is locked
  as its own save would lock it, all in one order (so two pair saves cannot wait on each other), and
  read only under its lock: a partner review saved meanwhile is kept, never overwritten from an
  older copy.
- The partner's version is checked like the variant's own. A pair save carrying
  `compound_het.partner_expected_updated_at` (the partner review's `updated_at` as loaded, null for
  none) gets the same 409 `review_conflict`, which names the partner (`variant_id`) and carries its
  current review. A pair that changed between the save's look-up and its locks is refused the same
  way.
- A refused save writes nothing, so it leaves no clinical audit event; the request log records the
  409 as for every refused save.

### Concurrent saves of a family's case

A family's purpose, status, assignee and reviewer are saved from the top card of every family page,
one as it is picked, so two people can change the same case.

- The family record carries `case_version`, a digest of the purpose, the status key and the ids of
  the assignee and the reviewer. A save (`PUT /families/{family_id}/metadata`) names the version it was made from
  and is refused without one (422). It gets 409 when the family holds another version: a colleague's
  save changed the case in between, or its status was deleted from the catalogue, or the account of
  its assignee or reviewer was. The page then reads the family again and shows the case as it is,
  with the refusal.
- Saves of one family's case wait for each other (the family's row is held until the save commits),
  so the check sees every earlier save, and the *before* of each `family_case_set` event is the case
  the save replaced.
- A status given another label, or a user another name, is the same version: only another purpose,
  status, assignee or reviewer is a change.
- A refused save writes nothing and e-mails nobody, so it leaves no clinical audit event.
- Deleting a status from the catalogue, or a user's account, empties that field on every family
  that held it (the foreign key's `ON DELETE SET NULL`) and writes no event to those families'
  trails (TRACE-22).

### What a family is in CoGA for

A family's `purpose` is `patient`, `control` (a reference or validation sample), `eqa` (external
quality assessment) or `training`. It is `patient` until a package or a person says otherwise, is
never empty, and is changed on the family page only: a package that gives an existing family
another purpose is refused (`package_purpose_conflict`).

- **Every family is analysed and signed alike.** The purpose changes no filter, score, gate or
  finding of the family itself. A family that is no patient's says so at the top of each of its
  pages, in the family list, and in its signed record (`family_purpose`), whose view states that the
  record is of no patient.
- **Only a patient family counts among CoGA's families** (the owner's decision of 2026-12-22). A
  count says how often a variant occurs among the laboratory's patients, and a list what the
  laboratory made of it there. A reference sample imported three times would otherwise hide a
  patient's variant as recurrent. One rule (`family_purpose.COUNTED_FAMILY`) is read by the callset
  recurrence filter, the SV *In CoGA* count and its filter, the recurrence in other cfDNA samples and
  the artefact list's auto-seed, the Variant Explorer, the earlier classifications of a variant, and
  the lists of signed analyses to look at again (ClinVar reanalysis, genes linked to a disease since).
- A family that does not count still reads the counts: its own variants are compared with the patient
  families.
- **A change holds from the next count.** The counts read the purpose with each request; the Variant
  Explorer's summary is brought up to date by its worker and names the family as pending until then.
  The change is a `family_case_set` event with the purpose before and after.

### The request an analysis answers

The clinical report in the EPD refers 1:1 to one signed record, and the laboratory knows the
analysis by its request number. CoGA keeps that number per analysis (`family_analysis_requests`),
since a family's short-read and later long-read analysis, or the NIPT of each pregnancy, are each
asked for on a request of their own.

- **Where it comes from.** The package that brings the analysis names it (`request_id` of
  [coga-package.md](coga-package.md)), and an analyst sets, corrects or clears it on any page of the
  family, in the top card (`PUT /families/{family_id}/request`). A package that names another number
  replaces it; one that names none leaves it.
- **A number is one word** of at most 64 characters. CoGA does not check it against the laboratory
  system, and two analyses may answer one request.
- **It finds the family.** The dashboard's search reads the request numbers beside the family IDs,
  the sample IDs and the project names, in the families the caller can see.
- **Concurrent saves.** A save names the number it was made from (`replaces`) and is refused (409)
  when the analysis has another by then; the page then shows the number as it is.
- **On the trail and in the record.** Each change is a `request_number_set` event of its analysis, so
  an analysis submitted for sign-out shows as changed by it. The signed record holds the number
  (`request_id`, null when CoGA held none), its signed view states it, and another number afterwards
  makes the sign-out check report a change.

### The pregnancy of a NIPT

Each NIPT is validated for a population of pregnancies (TF-01 §3.1 and §3.7). CoGA shows with each
analysis whether its pregnancy lies within it, with each fact this rests on (REQ-NIPT-022,
`services/pregnancy_population.py`):

| Fact | From | Monogenic NIPT | Conventional NIPT |
| --- | --- | --- | --- |
| Gestational age at sampling (weeks + days) | the package, or an analyst | more than 12 weeks: 12+0 is outside, 12+1 within | the same |
| Number of fetuses | the `fetus` members the package lists | one | one or two |
| Vanishing twin, transplant, recent transfusion or malignancy of the mother | the package, or an analyst | not said: *not known* | outside |
| Egg donation | the package, or an analyst | not said: *not known* | not said: *not known* |

- **It is only shown** (the owner's decision of 2026-12-23): one line on top of the NIPT page, the cNIPT
  page and their reports, and in the signed version. It changes no result, holds back no sign-out and
  asks no reason.
- ***Within the validated population*** is written only when every fact is stated and none is outside. A
  fact that is not stated is named as *not stated*. A circumstance the validated population does not
  mention for the test is named as such. In both cases, when nothing is outside, the line says *Not
  known to be within the validated population*. That line and *Outside the validated population* are
  drawn as a warning.
- **The facts are the analysis's** (`family_analysis_pregnancies`), since the two NIPTs of a pregnancy
  can be of separate blood samples. No date is kept, and of the mother's health only the circumstances
  of that list.
- **Where they come from.** The package states them (`pregnancy_facts` of
  [coga-package.md](coga-package.md#the-pregnancy-of-a-nipt)), and an analyst corrects or clears them on
  the NIPT page or its report (*Correct the facts*, `PUT /families/{family_id}/pregnancy`). The number
  of fetuses is corrected in the package alone.
- **An import** gives the analysis the facts of its own package once its datasets are in; a package that
  states none leaves them not stated, as it can be of another blood sample. An import that is undone
  leaves the facts of the data put back. Facts an analyst saved, the cleared ones too, no import
  replaces; when the package states others, or none, the delivery's check and the import warn
  (`package_pregnancy_facts_not_taken`): the analyst checks that they are those of the new blood sample.
- **Concurrent saves.** A save names the facts it was made from (`replaces`) and is refused (409) when
  the analysis has others by then; the page then shows them as they are.
- **On the trail and in the record.** Each change is a `pregnancy_facts_set` event of its analysis. The
  signed record holds the facts and the line (`pregnancy`, below), and another fact afterwards makes the
  sign-out check report a change.
- **ccnv's twin setting.** The laboratory runs ccnv for a singleton or for a twin pregnancy. When that
  contradicts the number of fetuses the package lists, a warning of the plasma says so, on the cNIPT
  page, on the report and in the signed record ([conventional-nipt.md](conventional-nipt.md)).

### The gene panels requested for an analysis

A request often asks to read an analysis on a gene panel. CoGA keeps the panels requested per analysis
(`family_analysis_gene_panels`, the table that also holds a monogenic NIPT's one diagnostic panel;
REQ-DIAG-018; `services/requested_panels.py`; the owner's decision of 2026-12-23).

- **Which analyses.** A rare-disease analysis and a carrier screen. A PGT is read at its indications, and
  a NIPT on what its own page sets. A family without an analysis has requested panels of its own.
- **Requested before the data.** A panel requested while the family held no analysis is that of each
  analysis imported since, as a review made then is; so is one of an analysis whose import was undone. The
  next change of the family's requested panels stores it with each (`settle_requested_panels`), so a panel
  taken from one analysis stays with the others.
- **Several, read one at a time.** An analysis may have several panels, in the order they were set. A
  carrier screen has one at most: its screen and the *Carrier couple* page read one panel, so a second is
  refused (422) until the first is removed.
- **Who sets them.** Whoever may change the family, in the top card of any page of the family
  (`PUT /families/{family_id}/requested-panels`). A save names the panels it was made from (`replaces`)
  and is refused (409) when the analysis has others by then. Each change is a `requested_panels_set`
  event. A requested panel cannot be deleted.
- **What reads them.** The small-variant and the SV page open on the first requested panel, and on the
  Mendeliome where none is set; a line above the filters searches another requested panel, or the
  Mendeliome, with the other filters as they are. A search in the address, saved or shared, goes first.
  The page's opening search is recorded like any other (*Gene panels applied*). The *Gene coverage* page
  lists the requested panels first.
- **One panel for a carrier screen.** `carrier_screen_panel` decides it for the *Expanded carrier
  screening* preset with its gene cards, the *Carrier couple* page and the record's `carrier_couple`: the
  requested panel, else the panel named *BeGECS v3*. The family's record states it (`carrier_panel`), so
  no page works it out itself.
- **What was read of them** stands on the live report and in the record (`requested_panels`, below), as
  facts. Neither the sign-out nor its dialogs ask anything about a panel that no marked search covers
  (the owner's decision of 2026-12-23).
- **A local panel's document.** A local panel can name the document of the quality handbook that lays it
  down, by its number and version (`external_id`, `external_version`). Both stand wherever the panel is
  named with its source: on its own page, in the applied and requested panels of a report and a record.
  One document lays down one panel, and a change of either makes a new version of the panel.

## Evidence drift

`GET /families/{family_id}/classification-drift` compares each classification's snapshot with the
variant's current annotation, read as a classification saved now would freeze it.

| Status | Meaning |
| --- | --- |
| `current` | the annotation-set hash and every frozen value are unchanged |
| `drifted` | the hash changed (a new annotation release; the version shown from → to), or a frozen value did, even under the same hash |
| `noted` | nothing moved but the review status or the stars of an ALT's same classification in CoGA's own ClinVar release: listed, never counted at sign-out (the owner's decision B5) |
| `unknown` | nothing is seen to have moved, but a hash is missing or a frozen group cannot be read, so the match cannot be verified |
| `variant_missing` | the variant is no longer in the data, or only a sample the family does not show, such as a member taken out of it, carries it: the family's list leaves it out too |

- `changed` names what moved: `clinvar_coga` (an ALT's ClinVar classification in CoGA's current
  release; the annotation's ClinVar is not compared), `transcript_id` (the primary transcript), each
  consequence, frequency or in-silico field by name (`effect`, `impact`, `lof`, `gnomad_af`,
  `revel`, …), `gene_missense_z`, `gene_missense_z_source` when PP2 reads the missense Z from the
  other source (the gene's profile gained or lost one: *gnomAD missense Z 4.20 (VCF) → 3.52 (gene
  profile)*), and `annotations` when the hash moved.
- `evidence_from` and `evidence_to` hold the transcript, consequence, frequencies, in-silico scores
  and missense Z with its source, as frozen and as now; `clinvar_coga_from` and `clinvar_coga_to`
  each ALT's ClinVar value.
- ClinVar is read in the assembly's current release, once for all the family's variants. A
  classification compares by its terms, so an aggregate written in another order is the same one; a
  classification where there was none, or none where there was one, is a change. Another review
  status or other stars of the same classification is `noted`, and a new release that says the same
  is no change. A snapshot without `clinvar_coga`, or not as a list of values, is `unknown`.
- Each frozen value is compared, numbers by value (JSONB keeps a number's digits, not whether it
  was an integer).
- A stored snapshot that is not a JSON object (the writer never stores one) counts as one that
  froze nothing: `unknown` (or `variant_missing`).
- The gene missense Z is outside the hash, so a gene-profile refresh can move a missense variant's
  classification. A variant that is not missense froze none, so its gene's profile never makes it
  drift. A variant classified as missense and no longer called missense names its consequence and
  missense Z as gone (*gnomAD missense Z 2.95 → n/a*); one that became missense names its
  consequence only. The check reads the missense Z of all the family's missense variants in one
  query.

**SVs and CNVs** are under `structural`. The compared facts of each CNV scoring's snapshot are held, by
their hash, against the SV as the SV page reads it now, in the row of the caller the snapshot names
(`evidence.source`); another caller's call of the SV is other evidence, not a change to this one.

- `drifted` names what moved in `changed` (`gene_symbols`, `copy_change`, `dosage_regions`,
  `dosage_genes`, `constrained_genes`, `benign_regions`, `gene_count_tier`, `inheritance`,
  `parents`, `sv_type`, `locus`, or `annotations` for any other annotation), with the evidence
  from → to. A parent's calls or depth that a later import adds, moves or removes are a change
  under `parents`.
- `gene_count_tier` is the row of section 3 of the number of protein-coding genes the SV hits an exon
  of, by the assembly's transcripts (`exon_hit_gene_count`); null (*not known*) where the genes could
  not be read. A gene reference that moves the number within its row is no drift. `gene_symbols` are
  the genes the caller's annotation names, which are not counted.
- `dosage_regions` compares each region by its name, ClinGen's score, whether its records disagree and
  whether it counts as covered whole; `dosage_genes` each gene by its score and the part of it the SV
  takes; `constrained_genes` their names; `benign_regions` the regions, whether an end lies in a gene and
  why the benign row is withheld (`cnv_dosage.compared_dosage`). Coordinates, shares, exons, pLI values and
  releases are frozen and not compared: a new release that says the same is no drift.
- `variant_missing`: that caller's call is no longer in the data, or no member of the family carries
  it, even while another caller still calls the SV. The drift banner and the signed version name that caller (*its needlr call is no
  longer present*).
- Frozen evidence that cannot be read, or that names no caller, is `unknown`, never `current`.

At sign-out, a reported classification without a snapshot, of a small variant or an SV, also
counts as drift (`no_snapshot`).

**Repeat and Paraphase reviews** (REQ-TRACE-015,
[repeat-paraphase-review-design.md](repeat-paraphase-review-design.md)). A review of a repeat locus
or Paraphase region that carries a classification or the Report tag freezes the calls it rests on
(`services/finding_review_pg.py`):

- a repeat locus: its entry as the signed record's `repeat_expansions` section freezes it (each
  member's call with what its alleles say at the locus's inheritance and which parent a child's fit,
  alleles, near-boundary warnings, the locus's thresholds and QA's counting-units record);
- a Paraphase region: its entry in `paraphase`, without each result's load time.

A save that sets or changes the classification, or adds the Report tag, freezes them again. A save
of only tags or the note keeps them, so it cannot clear a change without a new judgement. A re-import
with other counts or copy numbers, a new catalogue threshold, or a count correction at the locus
each changes what a review froze. So does a changed pedigree, but only at the repeat loci where a
child's alleles then read differently against the parents. The repeat and Paraphase tables
(`GET /families/{family_id}/repeat-expansions`, `/paraphase`) give each review's `drift`:
`unchanged`; `changed`, with `changes` listing each difference as `path: before → after`, a
member's call named by its sample (`calls[PROBAND].alleles[1].repeat_count: 34 → 38`); `not_found`
(no call at the locus or region now); `no_snapshot`; or `unverifiable`. A review with only tags or
a note is not checked.

### Marked searches

An analyst marks the search a page shows as one the analysis rests on (**Mark this search for the
analysis**, on the small-variant and the SV page; REQ-TRACE-032; `services/marked_searches.py`;
the owner's decision). It answers a later question: which filters, panel version and releases
the analysis searched with.

- **Only by hand.** Nothing is marked by itself, and a sign-out never asks for one: not for an
  analysis without a marked search, and not for a search marked before the family's data changed.
- **The server's own search.** The request holds the page's query and a name. The server reads the
  filters as the list reads them, runs the search and stores each filter and the order by the names of
  the list's parameters, with the count: exact, *more than* when the count stops at its limit, or *at
  least* when the search read its first candidates only. A filter that no variant page has is refused
  (422).
- **What it read.** What can change after the marking is kept as it was: the gene panel with its
  version, source and gene count; the ClinVar release (small variants); the CNV knowledgebase of
  a search that keeps the known syndromes or asks for a second hit by an SV, or that CoGA held none
  for the assembly; the HPO terms, HPO release and Monarch release of a ranking; the members without
  calls; the labels of the review tags; each gene name as typed, with the genes it was read as
  (REQ-DATA-020). A recurrence filter and the SV second hit count the other
  families CoGA held at that moment, which has no version: the time of the mark says which.
- **While nobody writes.** A mark is refused (409) while an import, an upload or a deletion of the
  family's variants runs, after one that stopped before it had written the variants the search reads
  (`import_unfinished`), and when the family's data or what the search read changed while it ran.
- **Changed since.** Beside its count a marked search says when the family's variants or its pedigree
  changed after it was marked. The variants are the whole family's, so an import for another analysis
  counts too. A small-variant search with the SV second hit reads the SVs too. A change of a review
  does not count, also when the search filters on reviews.
- **One mark per search.** Marking the same filters and order again for the analysis replaces its
  earlier mark. An analysis holds at most 20. Each marking and each removal is a clinical audit event
  (`search_marked`, with the mark it replaces; `marked_search_removed`).
- **Who.** Who may review the family marks and removes; the others see the list. The live report lists
  the marks of both pages, a variant page those of its own; **Open** runs the search again on the data
  as they are now.
- **What it does not say.** Which of the returned variants were looked at: the live report and the
  signed version say so beside each count.
- **What it decides.** The genes of the marked small-variant searches are those in which the sign-out
  of a rare-disease analysis names a ClinVar pathogenic variant nobody reviewed (gate 8,
  `known_pathogenic`, below). Without a marked search it names one in any gene. A search marked on a
  requested panel reads fewer genes than one on the Mendeliome, so the sign-out names fewer of these
  variants and counts more as outside the marked searches.

The words of the filters are those of the page's own filter chips
(`frontend/src/pages/families/markedSearches.ts`), built from the stored mark alone, so that a signed
version reads the same after a panel or a tag changed. The monogenic NIPT, conventional NIPT, PGT, repeat,
Paraphase and mtDNA pages and the Variant Explorer mark no search.

### Reviewed variants an overwrite changed

The drift check compares what a classification froze: the annotation, never the genotypes, and
nothing of a variant that is only tagged or noted. A package import with overwrite can change a
genotype under any review, or take its variant away. So once the datasets of an overwrite are in,
and before the copy of the family's rows it made is dropped, every small variant and SV with a
review that holds anything is read in both (`services/reviewed_variant_changes.py`,
REQ-TRACE-030). An import of one analysis compares the reviews that analysis reads, any other
import those of every analysis. Each one that differs is an event of the family's clinical audit trail
(`reviewed_variant_data_replaced`, as made by the user who runs the import), with its rows before
and after per callset or caller, the import's job, its analysis when it names one, and a summary
that says what differs. The import job's log gives the number that changed and the number that
could not be compared. An overwrite that fails and is put back changed nothing; one that could not
be put back is compared as it left the family.

| Compared | Not compared |
| --- | --- |
| that a callset or caller now calls the variant, or no longer does; each member's genotype, by its alleles, or by the class of its share of alt reads, where the genotype does not say it (a small variant's call on chrM, in any callset, by the level the mtDNA page shows; a call of Mutect2's or a monogenic NIPT's callset, save one with a GQ and no TLOD, as the father's can be): under 20 % (on chrM under 2 %, or 2 to 20 %), 20 to 80 %, 80 % or more, or too few reads (under 10); an SV call's copy number; each member's FILTER, its call's own or, for a call that keeps none (a multi-sample VCF's), the site's; a small variant's gene (the one it is listed under) and most severe impact; an SV's genes, and its length when the shorter is under 80 % of the longer (an insertion's ID holds no length) | depth, quality and an allele balance within its class, which differ in every run; a monogenic NIPT's category, which also reads the fetal fraction and the father; the heteroplasmy level of a chrM SV; the phase; a small variant's other genes; two lengths a few bases apart |

- An SV that a caller no longer calls names the calls that are the same SV in the data the import
  left, each with its caller, by the rule of the *In CoGA* count
  (`services/sv_cohort_recurrence.py`): a new run places its breakpoints a little differently, which
  gives it another ID, and the review does not follow it. A later import can place them elsewhere
  again.
- When the rows of a kind cannot be read, every reviewed variant of that kind is recorded as not
  compared: the import stays completed, and what became of the reviews is said to be unknown.
- An import that stopped before it ended (a restart, a crash) compared nothing, and the copy of the
  rows it replaced goes with its job. The family's next import finds its mark (`import_unfinished`)
  and first records every reviewed variant of the kinds it was writing as not compared, once per
  stopped import (`metadata.interrupted_import`; the mark then says so, `reviews_recorded`). A
  review saved after the stopped import's job was ended is left out: it was made on the rows that
  import left. Only an overwrite replaces rows, so another import that stopped records none, unless
  it stopped while the family was being put back. The mark of an import that stopped there can also
  be ended by single-file uploads with overwrite, so such an upload of small variants or SVs records
  them first; any other mark it leaves to the next import.

`GET /families/{family_id}/reviewed-variant-changes` lists the reviews whose variant changed since
the review was last saved (`changed`, `gone` or `not_compared`): those the analysis named by
`analysis` reads, or those of each of the family's analyses. The family page, the live report and the
NIPT report show them. The list compares the variant's rows before the first overwrite import that changed it since
that save, which its event holds, with the rows the family has now: data that is back as it was ends the entry,
also when an upload brought it. Its time (`recorded_at`) is the last event's: the end of the import
that made the change, or, for an import that stopped, the start of the import or upload after it, whose
user that event names. A variant whose earlier rows are not known is `not_compared`, or
`gone` when the callsets of the analysis do not hold it now: a stopped import can have removed it.
Each analysis is told of the callsets it reads, and a review made while the family held no analysis is
listed for each analysis that reads it. Saving the review again, also as it is, ends the entry. That holds for a save from a page opened before the import too, which still
shows the earlier data: the notice asks to reload such a page. A variant that is gone cannot be
saved (404) and stays listed with its review. The list is no gate: a sign-out is not refused for
it, and the signed record does not hold it. A classified variant whose frozen evidence changed or
that is gone is counted by the drift gate, and an analysis handed over for sign-out shows that it
changed.

A single-file upload with overwrite is not compared: what it changes in a variant no import changed
is not listed, and what it changed after a review counts as the data before the overwrite import that
next changes the variant, so an import that puts the right data back lists the variant. Repeat-locus
and Paraphase-region reviews compare the calls they froze themselves (above).

## Sign-out

A sign-out is the analytical sign-off (*What sign-out is*, above).
`POST /families/{family_id}/report/sign-out` signs out one analysis of the family (`analysis_type`;
*One sign-out per analysis*, below): it runs eight gates (*The gates*, below), asks the signer what
the analysis concludes (*The outcome*, below), then freezes a snapshot, which the clinical report in
the EPD refers to by its report code (*The report code*).

### What a sign-out freezes

A sign-out of one analysis of a family that holds several freezes that analysis's part of each
item below (*One sign-out per analysis*).

The snapshot has one definition, `backend/app/schemas/signed_record.py` (with
`signed_record_base.py`, `signed_record_qc.py`, `signed_record_findings.py`,
`signed_record_mito.py` and `signed_record_nipt.py`): the Pydantic models of every key and
section below. Each writer constructs its section's model, `build_report_snapshot` composes
`ReportSnapshotBody` from them, and the sign-out hashes and stores the model's JSON; a value
another module produced (a review's stored evidence, the annotation manifest, the drift check's
entries) is validated into its model at that boundary. A key the models do not name, or one they
name that is missing, refuses the sign-out, and the type checker (mypy with the `pydantic.mypy`
plugin) refuses a writer that constructs a model with an argument it does not name, so nothing is
frozen that the signed view cannot show. The readers read the record as that model too: the
sign-out's gates read the body the writers built, and the sign-out check, the detail and the
ClinVar re-analysis read a stored record back as `ReportSnapshot` (a stored record is the model's
JSON; one altered past that shape is refused by the detail read with a fixed sentence, never read
around, and the chain verification names it). The detail endpoint serves the snapshot as
that model, and the frontend reads it through the TypeScript types generated from it
(`scripts/generate-api-types.py`, `frontend/src/lib/apiSchema.generated.ts`). Every key is
present in every record: a section
only one application's families hold (`carrier_couple`, `pgt_analysis`, `nipt`, `cnipt`) is null in
every other record, and a section that could not be read is the fixed sentence frozen in its place
(`{"unavailable": …}`).

**The reviews are read once.** A sign-out reads the reviews it freezes once, before the
evidence-drift gate is evaluated (`signout_reviews.read_signout_reviews`): the analysis's
small-variant and SV/CNV reviews (*Reviews per analysis*) and the family's repeat and Paraphase
reviews. The drift gate checks those rows, and every key that rests on a review is built from
them: `reported_variants`, `reported_structural_variants`, the drift entries of a reported
classification without frozen evidence, the reported variants the NIPT section classifies, the
class 4 and 5 variants that are not reported (`unreported_pathogenic`), what the check for ClinVar
pathogenic variants calls reviewed (`known_pathogenic`), and
`repeat_expansion_reviews`, `paraphase_reviews`, `finding_review_drift` and
`unreviewed_findings`. A review saved while the sign-out runs is in neither its gate nor its
record, never frozen without the gate having checked it; the next sign-out, and the sign-out
check, read it.

- **The analysis** (`analysis_type`): the analysis the record closes, by its key as the family's
  `analyses` name it (`short_read_wgs`, or a NIPT with its pregnancy: `monogenic_nipt:ZW1`,
  `conventional_nipt:ZW1`), or null for a family that holds none. The content hash covers it.
- **The request it answers** (`request_id`): the laboratory's request number of that analysis, or null
  when CoGA held none (*The request an analysis answers*).
- **What the record is** (`record_statement`): *This record is the analytical sign-off in CoGA,
  which closes and freezes the analysis; the medical sign-off of the patient report happens in
  the EPD, which refers to this record by its report code.*
- **Provenance:** the analysis's merged manifest (its own versions, never another analysis's) and
  the reference assembly; the software version and git commit that produced the snapshot.
- **Reported variants:** the small variants tagged `report`, each with its classification, ACMG
  criteria and evidence snapshot; the reported SVs and CNVs with their classification, CNV criteria
  and evidence snapshot.
  - A small variant is tagged `report` when its review or its compound-het pair review holds the
    tag: the review-tag filter's rule, by which the live report and the NIPT page's *Show reported*
    list the reported variants. A variant its pair review reports (only the API sets a pair
    review's tags) is frozen with that pair review (`compound_het`: partner, gene, the pair's
    classification, tags and note, and its phase), shown in the signed version under *Compound-het
    pair*. A variant only its own tag reports is frozen without it.
  - Each reported small variant and SV also holds its review's classification text as stored
    (`classification`) and the class its review shows (`class_shown`, null when the review shows
    no class): the family page's one rule (`review_pg_utils.review_class_label`: a bare class word
    in the text, else the most severe ACMG class tag, else the text), worked out by the backend at
    sign-out from the review as stored, never taken from the request. The ACMG record and the CNV
    scoring are frozen beside it, so a class the analyst chose over the ACMG score keeps that score
    in the record.
  - `classified_for` is the condition the class is given for, as stored with the review: its name, its
    MONDO or OMIM number and the inheritance; null when the analyst named none. The live report and
    the signed version say so beside a class 4 or 5 without one; the sign-out is not refused for it.
    Each criterion is frozen with the analyst's note and the PubMed IDs it rests on.
  - `classified_by` and `classified_at` say who classified the variant last, and when
    (REQ-TRACE-027): the user whose save changed the class the review shows, its ACMG or CNV
    scoring, the evidence frozen with it, or the condition. A note, another tag or a compound-het
    pair saved later leaves them (`review_pg_utils.classification_authorship`); null for a review
    that holds neither a class nor a scoring. The live report, the variant's card and the signed
    version name them, the signed version with whether the signer classified it too. CoGA refuses no
    sign-out for it: a supervisor may sign out what they classified.
- **Repeat and Paraphase reviews** (`repeat_expansion_reviews`, `paraphase_reviews`;
  REQ-TRACE-017): those in the family's assembly that carry a classification or the Report tag,
  each with its key, classification and label, tags, whether reported, note, who saved it last and
  when, the calls it froze, and whether they still are the family's (`drift`); those whose calls
  are not (`finding_review_drift`). The `repeat_expansions` and `paraphase` sections still freeze
  every call: a review marks a finding, it removes none.
- **Unfinished reviews** (`unreviewed_findings`; REQ-TRACE-016): each finding of the analysis whose
  review was not finished, with why (gate 8). A region that fits uniparental disomy is one of them,
  and the only one the audit trail holds by kind alone: it is a sensitive finding, so the trail says
  that one was acknowledged, with the reason as written, and the record alone says which.
- **Drift and QC:** the drift state (`drift` for the small variants, `structural_drift` for the SVs
  and CNVs), the sample-integrity QC result, and the sequencing QC with the cut-offs it was judged
  against (`sequencing_qc`). The sequencing QC is kept per analysis (`analyses`, keyed as the
  family's package records are), each judged against its own analysis's cut-offs. For each analysis
  the record holds the profiles its cut-offs were read from, in order (`profiles`: key and label);
  each metric that had a cut-off, with its warning and error value and the profile it came from
  (`thresholds`: `warn_value`, `error_value`, `profile_key`); and each sample's values and verdicts
  (`samples`). The record holds the QC of the analysis it closes and of a package that named no
  analysis; a record of a family of one analysis or none holds every analysis's.
- **Import state:**
  - `import_incomplete`: null when the family's data imported completely; otherwise the failed and
    the imported datasets, when, the import job, the job of each failed dataset (`failed_jobs`) and
    the analyses its failures are of (`failed_analysis_types`: each the key of the package record
    of the import it failed in, null for a single-file upload's);
  - `import_unfinished`, the imports that stopped part-way: empty when there are none; otherwise
    for each its import job, when it began, the analysis it is of (`analysis_type`), its datasets
    and those it finished. For a failed overwrite whose restore did not finish, that is every
    dataset of the family still to import again, none finished; for a single-file upload or a
    deletion that did not finish, no job and no analysis, under its `upload-…` or `deletion-…` key.
  - A record of one of a family's analyses holds only that analysis's marks and those of no
    analysis, and the entry of a failed overwrite whose restore did not finish, whichever
    analysis's import it was (*One sign-out per analysis*, below).
- **Package folders** (`package_source_changes`, gate 7): a family holds one package record per
  analysis it was imported for (the monogenic and the conventional NIPT of each pregnancy each have
  their own), and CoGA serves each analysis's source files from the folder its record names. The
  list is empty when each such folder is as its analysis's reference delivery was imported, or the
  family was not imported from a delivery. Otherwise it holds one entry per analysis whose folder
  is not, in the order of the analyses: the analysis (`analysis_type`, its record's key), that
  delivery (its id), the name of the folder, the fingerprint the reference was imported with and
  the folder's now; what was found (`changed`, with the paths added, removed and changed in size or
  modification time, each list to 50 paths with its count, none named when `listed` is false; or
  `gone`, the source files no longer available); when the watcher found it, or `found_at_sign_out`
  when the sign-out's own check did; for a gone folder a superuser confirmed as deliberately
  gone, `archived` (when, by whom and why); and, for a folder state a superuser refused as a
  delivery since that analysis's last import, `refused` (that delivery's id, when, by whom and why)
  ([data-import.md](data-import.md#after-the-import-a-package-folder-that-changes)). It is read
  outside any savepoint: a read that fails stops the sign-out, never lets the gate pass. The
  sign-out check compares the list without `detected_at` and `found_at_sign_out`.
- **What the analysis looked at:** the sections below.
- **Who and when:** the signer, the time, and any acknowledgement with its reason.

### What the analysis looked at

`services/signed_record_sections.py` builds one section each. Each is read inside a savepoint. One
that cannot be read is frozen as `{"unavailable": <a fixed sentence>}`, never as an empty section,
and named in `not_captured` (a part of `reference_data` on its own). The error's own text, which
may quote what it read, is not frozen.

The record is the same for every reader. No section reads a review of another family, or of this family's
other analyses (`report_signout_service._report_snapshot`), because one reader may open it and another not.
What a page shows only for the class of such a review, the record does not hold.

**`members`** (REQ-TRACE-007; `signed_record_sections.analysis_members`). Each member whose sample
the analysis read (not a member only another analysis's package lists,
`AnalysisScope.left_out_members`), in the family's order: its sample ID, role, sex and affected
status (`clinical_status`), the tissue its DNA was taken from (`tissue`, one of `sample_tissue.py`'s
list; null when none is recorded) and the other samples of its person the analysis read
(`same_individual_as`, from the family's same-individual links, `family_people.py`). A person sampled
in several tissues is several members, so the record says of which sample, of which tissue, each
genotype and call is. Every family holds the section; the sign-out check compares it whole, so a
tissue, role, sex or affected status edited after sign-out, or a same-individual link made or
removed, reads as a change to the members.

**`clinical_question`** (REQ-TRACE-027; `services/signed_record_question.py`). What the analysis was
asked:

- `phenotypes`: the HPO terms of each member the analysis read who has any, each with its number, its
  label in the loaded HPO release and its status (`present`, `absent` or `unknown`; the present ones
  first, then by label). They are what the phenotype ranking, PP4 and a de novo variant's PS2 rest on.
  What an analyst typed with a term (its onset, evidence and note) stays on the family page.
- `indications`: each indication of the family, in its order: its label, the region of interest as
  typed (`roi_query`) and as found on the family's assembly (`roi`, null when it is not found or none
  is set), the inheritance model, what it states of the embryos' donor (`clear_donor`: `egg`, `sperm`
  or null), its causal variants (`causal_variants`, REQ-PGT-016; empty when none is recorded), and per member
  the statuses it names (`clinical_status`, `carrier_status` with `carrier_type`, the `carrier_test` it
  rests on, `pgt_role`).

Every family holds the section, both lists empty when nothing was recorded, and the signed version
says so. The sign-out check compares it whole: a term or an indication added, changed or removed
after sign-out reads as a change to the phenotype and the indications.

**`pregnancy`** (REQ-NIPT-022; `services/analysis_pregnancy.py`). In the record of a monogenic or a
conventional NIPT only, null in every other analysis's: the analysis, the fetuses its package lists,
what is stated of the pregnancy (`facts`: `gestational_age` and `circumstances`, each null when not
stated), whether that lies within the validated population (`population`: `within`, `outside` or
`unknown`) and the line that says it (`statement`), as the NIPT page showed it (*The pregnancy of a
NIPT*, above). The signed version shows the line above the rest of the record. The sign-out check
compares the section whole: a fact corrected, or a fetus added, after sign-out reads as a change to
the pregnancy and the validated population.

**`variant_descriptions`** (REQ-TRACE-007; `services/signed_record_variants.py`). Each reported
variant as the analyst reviewed it, read from the family's variant lists as the report page reads
them (`review_tag=report`), one entry per callset or caller that calls it.

- A small variant: locus, reference and alternative allele, gene, transcript (and whether MANE
  Select), HGVS g. (VEP's HGVSg, null where the annotation has none), c. and p., consequence and
  impact, and each sample's genotype with depth, genotype quality, allele depths and allele
  fraction.
- An SV or CNV: type, copy change (loss or gain), locus, length, breakend mate, the genes its
  annotation names (`annotated_genes`), where it lies against the assembly's transcripts and the
  genes it overlaps on them in the order its card ranked them (`gene_location`: its `location`
  and its `genes`, `sv_gene_ranking`, the first one or two heading the card; null on an assembly
  without transcripts), each with the transcript it was read on, the exons or the intron it overlaps
  there and how many of its ends lie inside it (`ends_inside`), cytoband and caller, and each sample's genotype, copy number, supporting reads, quality
  and filter. What its card showed beside: its ISCN code (`iscn`, null for an SV that changes no
  copy or whose bands are not known), the known CNV regions its loss or gain matches
  (`known_cnv_regions`, the most covered first, each with its ClinGen scores and the share the SV
  covers; null on an assembly without a clinical CNV knowledgebase), and for a WisecondorX or
  QDNAseq segment call what supports it: each sample's log2 ratio (`log2_ratio` on its genotype),
  the card's lines of each sample's segment against the level it was read at, with the sex read on
  chrX or chrY (`segment_calls`), and the bounds that made the call, each with the profile it came
  from, an admin's or provisional (`segment_call_bounds`). A transcript whose gene the reference does not name is named by its Ensembl gene
  ID, else by its own ID (`sv_gene_location`), and the reference data lists such a name among the
  genes it has no record of. The sign-out check compares the section whole, so a reload of the
  gene reference or the transcripts that reorders an SV's genes, or changes which genes it
  overlaps, reads as a changed description.

**`second_hits`** (REQ-DIAG-003; `services/signed_record_second_hits.py`). The reported variants that hit
the two copies of one gene, or may, one of them an SV: the pairs of the SV page and the small-variant page
([snv-sv-compound-het.md](snv-sv-compound-het.md)) of which both variants are reported.

- Each pair (`pairs`) holds the gene, the two variants (`variant`, the SV, and `partner`: kind, ID and
  name), the phase (`trans`, or `unknown` when neither the reads nor the family tell) and what the phase rests
  on (`phase_evidence`: `read`, `segregation`, `only_copy`, or null). A pair in cis is none.
- `cut_offs` holds what both variants passed: those of the *Compound het* preset for the small variant, those
  of a patient's second hit for the SV. A reported variant that did not pass them is in no pair.
- An SV of class 4 or 5 passes however common it is, by the review of the analysis signed out alone. The SV page
  also counts the class of a review in another family the reader may open, or in the family's other analysis; the
  record does not, so that it is the same whoever signs or checks it. A pair the page shows for such a class only
  is not in the record.
- Without a reported SV beside another reported variant, or without an affected member, there is no pair to look
  for: `cut_offs` is null.
- The number of other families that have a variant is not in the record, as every import can change it; the
  limit on it is. The sign-out check compares the section whole. An SV below class 4 that more than 3 other
  families have since the sign-out makes no pair any more, nor does a small variant that more than 1 other family
  has and ClinVar does not call (likely) pathogenic, and so reads as a change.

**`unreported_pathogenic`** (REQ-TRACE-031; `services/signed_record_unreported.py`). The variants of
the analysis whose review shows class 4 or 5 and does not hold the Report tag, small variants and SVs
or CNVs: each with what names it (its gene and HGVS, or its type, locus and genes; its ID when the
family's data no longer hold it) and the class shown. The signer chooses the outcome beside them (*The
outcome*, below).

- **In a carrier screen** (`expanded_carrier_screening`, or a family without an analysis whose Sample
  QC reads a couple) the couple rule of the carrier preset (REQ-CARR-002) reads the analysis's class 4
  and 5 variants together, reported or not, small variants and SVs alike. The list holds those it
  keeps: in a gene both partners carry one in, or X-linked. A variant that one partner only carries, in
  a gene the other carries none in, is counted (`one_partner_only`), not listed. The rule reads no
  inheritance: a variant in a dominant gene is counted too.
- A variant the rule cannot judge is listed: one on the mtDNA or without a gene, one neither partner is
  called to carry, one the family's data no longer hold, and every one when the two partners are not
  known.
- The sign-out check compares the section whole, so a variant classified as class 4 or 5 after the
  sign-out reads as a change.

**`marked_searches`** (REQ-TRACE-032; `schemas/signed_record_searches.py`). The searches marked for
the analysis (*Marked searches*, below), the first marked first: each with its name and page, its
filters and order, what it read (the assembly, the gene panel at its version, the ClinVar release, the
CNV knowledgebase, the phenotype of a ranking, the members without calls, the labels of the review
tags, the genes each typed name was read as), what it returned, who marked it and when, and whether the family's variants or its pedigree
changed between then and the sign-out. Nothing is searched again at a sign-out: the counts are those
of the marking. No marked search is an empty list, which the signed version says. The sign-out check
compares the marks, so a search marked or removed after the sign-out reads as a change. It leaves out
whether the family changed since a marking: that is of the whole family, and an import for another
analysis changes it.

**`requested_panels`** (REQ-DIAG-018; `services/signed_record_requested_panels.py`,
`schemas/signed_record_requested_panels.py`). The gene panels requested for the analysis (*The gene panels
requested for an analysis*, above) and what was read of each. A rare-disease analysis and a carrier screen
hold the section, empty when no panel was requested; it is null in the record of a NIPT and a PGT. Of each
panel, the first set first:

- its name, version, gene count, gene-list digest and source, a local panel's document among it, and who
  requested it and when;
- per kind of variants, the names of the marked searches that read a gene of it (`searches`) and the genes
  none of them reads (`genes_not_read`, given only beside such a search). A search reads a gene when it
  covers the whole genome, a panel with the gene at the version it was marked with, or the gene by name,
  and does not leave the gene out. A search of a chromosome or a region, of one variant or transcript, by
  a review tag, a phenotype, a mode of inheritance of the gene or a constraint reads part of a gene or of a
  panel, so it counts for none. So does one that stopped at its first candidates: it listed the variants of
  some genes only. A small-variant search by an inheritance pattern counts for the genes on the chromosomes
  it reads: *X-linked recessive* for those on chrX alone, *Recessive (homozygous)* for all but those; neither
  for a gene without coordinates. The other filters (impact, frequency, genotype) narrow a search and not
  its genes: the section says that a gene was searched with them, never that it holds no pathogenic variant;
- per member with a depth per gene, the genes that were partly and not assessed, as the *Gene coverage*
  page reads them. Members without one are named (`without_depth`);
- the genes without coordinates in the family's assembly (`genes_without_coordinates`): a search of the
  panel finds their variants by the annotated gene name alone, so it can miss one.

A marked search whose panel version CoGA no longer holds is named (`searches_not_told`): what it read is
not known. When the marked searches could not be read, the section is unavailable. The sign-out check
compares the section whole, so a panel requested, removed or edited after the sign-out, and a search
marked since, read as a change. The live report shows the same
(`GET /families/{family_id}/requested-panels`).

**`known_pathogenic`** (REQ-TRACE-016; `services/signed_record_known_pathogenic.py`,
`schemas/signed_record_known_pathogenic.py`). The check for small variants ClinVar calls (likely)
pathogenic, which gate 8 reads (the owner's decisions of 2026-12-23). Only a rare-disease analysis has
one, the mitochondrial test among them; it is null in the record of a carrier screen, a NIPT and a PGT.
So a negative analysis shows that the check was made and what it found.

- **What it reads.** Every allele of the analysis's own callsets, imputed ones left out, that an affected
  member carries (any member, where none is affected) and that the assembly's current ClinVar release
  classifies (likely) pathogenic, low penetrance included, conflicting classifications not. Each allele
  of a multi-allelic record is judged by itself. No frequency, quality, depth or level leaves one out:
  each carrier stands with the genotype, the depth, the share of the reads and the filters the call
  failed. Where two callsets call a member differently, the call with the most copies counts.
- **Of whom it says nothing** (`without_calls`). A person read of whom no sample holds a small-variant
  call is named. When nobody read holds one, the check was not made (`no_small_variants`), whatever a
  relative's calls hold.
- **What it names.** An allele with two stars or more that was reviewed, or that nobody reviewed and
  that lies in the genes of the marked searches or on the mtDNA. One heterozygous copy in genes
  known for autosomal recessive disease alone (`gene_inheritance_fit.recessive_only`) is named only
  when a second hit is possible.
- **What it counts** (`left_out`). Each allele nobody reviewed that it does not name, once, under the
  first reason that holds: fewer than two stars, outside the marked searches, one recessive copy.
- **The genes of the marked searches** (`services/marked_search_genes.py`). Of each marked small-variant
  search: the genes of its panel at the version it was marked with, those of its gene filter, its
  chromosome, start and end, and its intervals, less the genes and intervals it leaves out; where
  several are set, all of them hold. A variant is covered when one of the marked searches reads its place
  and genes, so a search of a region covers it whatever its gene. The other filters (impact, frequency,
  genotype) narrow nothing. Every gene counts when no small-variant search is marked, when CoGA no
  longer holds the genes of a marked panel version (`panels_not_held`) and when the marked searches
  could not be read; `every_gene` says which.
- **A possible second hit** (`second_hit`), in one of the people read: another variant of the gene
  ClinVar calls (likely) pathogenic, whatever its stars; a small variant by the cut-offs of the
  *Compound het* preset (`second_hit_small_variants.py`); a variant or SV reviewed and not classed 1 or
  2; or an SV that damages the gene and counts for a patient (`sv_second_hit_partners.py`), unless it
  lies on the same copy or its phase contradicts itself. The preset asks every affected member for the
  small variant; here one of them is enough, with one copy or two. A value a call does not give (its
  quality, its depth) or a member without a call rules nothing out; an unaffected member called with
  two copies does. When the SVs could not be read, the variant stays named, says so, and the sign-out
  lists it under `not_captured`.
- **The ACMG SF list** (`secondary_finding`). A variant in a gene of the list is a possible secondary
  finding, with the list's version and its words on which variants to report. Where those ask for two
  variants, HFE's p.C282Y homozygotes among them, and an affected member holds one, the record says that
  the list asks for more. The list's limit to truncating variants is given in its words, not judged. A
  gene whose place on the list is not known is named (`secondary_finding_not_known`).
- **What the sign-out check compares**: the variants named, who carries them and how, and whether they
  were reviewed; so a newer ClinVar release that newly names one is a change. The release, the class and
  stars of a variant, the counts, the second hits and the ACMG list are not compared: they move with
  reference data and other families. The number of queries does not grow with the variants.

**`gene_panels`** (REQ-CARR-003). Each gene-panel version the analysis's searches applied, as its
`panel_applied` event recorded it (*Gene panels applied*, above): name, id, local version, gene
count, source and the source's release (PanelApp's version of the panel, or the Mendeliome's Monarch
release), when CoGA imported that release, and when, by whom and in a search of which analysis it was
first applied (`analysis`, null for a search of no one analysis). The signed view says so of a panel
whose first search was not the record's analysis's (*in a search not tied to one analysis*).

**`reference_data`**, beside the manifest's modules:

- the gene reference's releases for the reported variants' genes (`described_genes`: a small
  variant's gene; the genes an SV's annotation names and the genes it overlaps, so every gene its
  card read): per source, the release and checksum of the file that answered for each gene, and
  the genes it has no record of;
- the clinical CNV knowledgebase loaded for the assembly: its source, the release its source
  states, for a rebuild the ClinGen recurrent CNV file it read by release and SHA-256, and when it
  was loaded;
- the ClinVar release CoGA loaded for the assembly, current at sign-out (`clinvar_coga`): the
  release, its file and SHA-256 (`source_version`), where it came from, when it was loaded and its
  rows; null when the assembly has none. The drift at sign-out compared each reported variant's
  frozen ClinVar value with this release. Building a record holds the current-release
  lock shared to the end of its transaction, and a load makes a newer release current under the
  same lock held exclusively (`hold_current_clinvar_release`), so the manifest, the drift check,
  a NIPT analysis and this section all read the one release.

PanelApp gives each panel its own version, which `gene_panels` holds.

**`repeat_expansions`** (`services/signed_record_findings.py`). Every TRGT call of the family's
samples, with its status at sign-out (as the repeat page classifies it), its alleles and the
thresholds behind it; and the catalogue it was classified against: how many loci, from which
sources (STRchive, CoGA's built-in rows) and a SHA-256 digest of every locus's thresholds, since
STRchive's file states no release.

- Per allele: the count classified (`repeat_count`: TRGT's count with QA's count correction for the
  locus, CLIN-57), TRGT's own count (`trgt_repeat_count`), and its near-boundary warning as the
  repeat page serves it (`count_unit_warning`, `services/repeat_count_units.py`: the count, the
  nearest count within the margin on each side that reads another status, and the margin; null
  when there is none). The allele's own status is the one on its side of the boundary.
- Per allele also what the count rests on, as TRGT gives it: its length in bases (`bp_length`) with
  the range of lengths (`length_range`), the reads that span it (`support_reads`), its purity and
  its mean methylation (`purity`, `methylation`, each from 0 to 1), and its interruption label; each
  null where TRGT gives none. None of them changes the status.
- Per call, beside its status, what its pathogenic alleles say at the locus's inheritance
  (`inheritance_reading`, `repeat_expansion_classifier.repeat_inheritance_reading`; the locus's
  `inheritance` is frozen beside it). It changes neither the status nor what a sign-out lists as not
  finished:
  - `one_of_two`: one pathogenic allele beside a normal one at a recessive locus. It alone does not
    explain the disease, and CoGA does not look for a second hit on the other allele here;
  - `biallelic`: both alleles pathogenic, at any locus;
  - `hemizygous`: a man's single chrX allele, outside the pseudo-autosomal regions;
  - `heterozygous`: one of a woman's two alleles at an X-linked locus;
  - `unresolved`: CoGA cannot tell. The other allele has no count or no length, is above the normal
    range, or is as long as the pathogenic cut-off (RFC1's ACAGG expansion counts 0 of the AAGGG
    CoGA counts); or, on chrX, the sex is not recorded, or a man has two different alleles;
  - null: no pathogenic allele, or one at a locus that is dominant, dominant as well as recessive, or
    of no stated inheritance.
- Per call of a child, whether its alleles fit the parents' (`parental_fit`), and per allele the
  parents it may be from (`parents`) (REQ-DIAG-016, `services/repeat_parental_alleles.py`). A child
  has one allele from each parent: one must fit the mother and the other the father. With one parent
  to compare, one must fit that parent. It changes no status and asks nothing at sign-out.
  - `parental_fit`: the parents compared (`compared_with`) and the `result`: `fits`, `does_not_fit`,
    or `not_told`, when a call shows a single length and an allele may not have been read.
  - `parents`: per parent, how the allele matches (`match`) and the count and length of the parent's
    allele that says so. An empty list is an allele in no parent compared, never called de novo.
    - `fits`: the same length within one repeat unit in bases (`TOLERANCE_UNITS`, provisional until
      QA confirms it, CLIN-90), and both abnormal or neither: abnormal is in the grey zone or above,
      or as long as a pathogenic allele. The length says nothing where the reference allele is that
      long (FAME8_RAI1, CHNG3_MIR7-2);
    - `changed`: both are abnormal and their lengths differ more; or they are within one unit and only
      one of them is abnormal;
    - `one_length`: the parent lacks it but shows a single length, so an allele may not have been read;
    - `not_compared`: that parent has no call to compare, and the allele may be theirs.
  - Of the ways to lay the two alleles at the two parents, the one that assumes least is read; when
    more than one does, an allele may be from either parent.
  - The pedigree is the one the small-variant filters read (`FamilyPedigree`): people, not samples. A
    parent sampled twice is one parent with the alleles of both samples; each sample of a child is
    read alone, as it checks that file.
  - On chrX, outside the pseudo-autosomal regions, a son is compared with his mother alone, and a
    father has one allele to pass on to a daughter.
  - Null: no parent to compare; a locus outside the catalogue; a call without a length; on chrX a
    child of unknown sex or a man with two different alleles. A parent whose file reads the locus over
    another region is not compared there.
- Per locus: QA's record of TRGT's counting units there, as `repeat_locus_count_units` held it
  (`count_units`: the correction `count_offset`, the `reason`, who (`updated_by`) and when
  (`updated_at`); for a locus without a record `count_offset: 0` and the rest null), with the
  margin in force (`count_unit_margin`).
- `unanswered`: the STRchive loci that gave a member with repeat calls no answer, as the repeat page
  lists them (`services/unanswered_loci.py`); null in a record without a call. Without
  it, a locus nobody has a call at would read as normal.
  - `loci`: those for which STRchive states definitive, strong or moderate evidence that the locus
    causes the disease; `weak_evidence_loci`: the others, which the signed view gives as a number that
    opens to their names (the owner's decision). Each locus with its gene and disease, the members
    whose file holds it without a call (`no_call`), and those whose file holds no record of it under a
    name CoGA knows (`not_in_file`);
  - `without_calls`: the members without any repeat call, each named once;
  - `targeted`: whether the calls are of an assay that reads only its target regions deeply (long-read
    adaptive sampling), where a locus outside them can have no call.

Any call is an answer, however few reads it rests on. The built-in and the STRchive row of a locus
are one; a gene with several tracts (ARX, HOXA13) is listed per tract, and a call CoGA cannot place on
one tract answers none. The list does not depend on the gene panels applied. It asks nothing at
sign-out, and it is no part of what a review of a locus froze.

The counts, statuses, warnings and record never disagree: the family table reads QA's record in the
statement that reads the calls, and the record frozen is the one they were classified and marked
with. A locus corrected since reads as a change.

**`paraphase`** (`services/signed_record_findings.py`). Every Paraphase result of the family's
samples, with its status as CoGA reads it at sign-out, its copy numbers, the region's status rule
and copy-number norm, and the catalogue of regions (how many, and a digest of their rules).
`unanswered` lists the regions of the catalogue without an answer, by the same rule and in the same
form as the repeat loci's: those whose status is a no-call, and those the file does not hold. An RCCX
result with neither a copy number nor an allele label is listed as a no-call too, though its status is
`review`. Every region is named, so `weak_evidence_loci` is empty.

**`mitochondrial`** (REQ-MITO-004; the owner's decision of 2026-12-22;
`services/signed_record_mito.py`). The mtDNA analysis, from the function the mtDNA page is served
from (`mitochondrial_analysis.family_mtdna_analysis`):

- `samples`: of each member the analysis read, its tissue and haplogroup, the chrM depth its QC
  judged with the lowest depth and where it comes from (`depth_source`), the share of chrM read
  (`breadth`), its contamination, and the QC verdict with its notes;
- `limits`: the warning and fail limits of `mtdna.mean_depth` and `mtdna.contamination` the verdicts
  were given by, each with the profile it came from; a metric without a limit is left out;
- `heteroplasmy_threshold` and `homoplasmy_threshold`, the levels a call's class changes at;
- `small_variant_count`, and of each reported chrM small variant (`reported_variants`) its level in
  every sample that has a call of it, with the 95% interval, the reads and the class; its maternal
  transmission; and whether it differs between tissues or rises from mother to child. Its
  classification is in `reported_variants` of the record, as any small variant's is;
- `structural_variants`: chrM's structural variants, reported or not, with each sample's
  heteroplasmy and read support.

A family without mtDNA data holds the section without a sample, so mtDNA loaded after the sign-out
reads as a change. It is not a gate: a failed mtDNA QC does not hold the sign-out.

**`carrier_couple`** (REQ-CARR-005; a carrier screen only: `expanded_carrier_screening`, or a family
without an analysis whose Sample QC reads it as a couple; `services/couple_screen.py`,
`couple_screen_record`). What the two partners carry together, as the *Carrier couple* page shows it:

- the panel read by (`panel`: its name, version and number of genes) and the fixed criteria
  (`criteria`, whole sentences with every limit), so the record says by what rule it was read;
- the partners, each with their samples and recorded sex;
- what was not loaded, not called or not covered in each partner (`not_read`);
- the genes that put the couple's children at risk (`at_risk`), those to assess (`to_assess`) and those
  with a finding in a gene that is not on the panel (`unmatched`). Each gene states its reason and, per
  partner, the findings (kind, key, name, genotype, weight with its reason, the place of a variant or an SV, and the number
  of other families in CoGA with it) and what was not read of the gene;
- the genes a review of class 1 or 2, or *Exclude*, left out (`set_aside`).

A sign-out of one analysis reads the data, reviews and coverage limits of that analysis, as the rest of
its record does. A couple the page refuses (no panel was requested and *BeGECS v3* is not in CoGA, or there are no two known partners)
holds the page's sentence as unavailable. The number of other families with an SV is frozen and not
compared since signing: any import can move it, and no limit reads it.

**`pgt_analysis`** (REQ-PGT-005; the owner's decisions of 2026-10-14 and 2026-12-17). The PGT
analysis at each of the family's indications, the object the family page reads its embryo calls from
(`services/pgt_analysis.py`, `GET /families/{family_id}/pgt-analysis`):

- `indications`, one per indication of the family, in its order (`position`, `label`):
  - its region of interest (ROI) and the span of haplotype blocks read (the ROI and 1 Mb on each
    side);
  - its inheritance model (none is assumed: without one, or with one the haplotypes do not trace,
    mitochondrial, no embryo is called);
  - `clear_donor`: what it states of a donor, as the calls read it (`egg`: the egg donor is not a carrier;
    `sperm`: the sperm donor is unaffected). Null where it states nothing, and where the embryos have a
    parent recorded on that side, whose status counts instead (the owner's decision of 2026-12-22);
  - its causal variants (`causal_variants`, at most two; REQ-PGT-016): the place and alleles as in a VCF, or a
    name in words, and the parent who carries it when known; and the numbers of those that lie outside the
    region of interest (`causal_variants_outside`), as the embryos are called at the region. No call reads them,
    and CoGA gives no genotype of an embryo at one;
  - each member's role, sex, the person it is a sample of (`person_id`), whether it is the embryos'
    father or mother (`parent_side`), the samples of its recorded parents (`parents`), whether it may be a
    relative of the embryos' other parent too
    (`open_sides`: one of its own parents is not recorded, or the embryos have one parent recorded and it is
    that one's child), whether the embryos' parents are related (`parents_related`),
    affected and carrier status for the indication, from which the disease haplotype is inferred (a
    member the indication does not list is unknown, never read from `family_members`), the test a carrier
    status rests on (`carrier_test`: which of the causal variants, and the report's number), and, for a member
    who is no embryo, its state at the ROI against the disease haplotypes, as the haplotype tracks show it
    (`risk_state`; the signed version does not show it), and the
    disease haplotype(s) found at the ROI (side, homolog, kind) or that none was, each with the members it was
    read from, their status, their homologs there and where their blocks change in the ROI or within 250 kb of it
    (`read_from`; one without a homolog counts by its status alone);
  - the members whose carrier test the disease haplotypes rest on (`carrier_tests_of`,
    `services/pgt_carrier_tests.py`): a member recorded as not a carrier or as a proven carrier, where some of
    the tests tell the same as all of them and no longer do without this member's. Empty where the affected
    relatives tell them whatever is recorded of the others;
  - recessive, the members whose statuses and haplotypes contradict each other on a parent's side
    (`contradictions`, each with its status, homologs and recombinations): no disease haplotype is told there and no embryo is called;
  - the members the calls rest on whose markers at the ROI, on a side they are read on for them, fail a gate
    below (`gated_members`, each with its phasing QC and the gates it fails):
    with any, no disease haplotype is resolved and no embryo is called;
  - the couple's children and other relatives not used for the disease haplotype, as their markers at the ROI do
    not bear out their block or, with one known parent, it changes near the ROI (`unused_relatives`, each with the parent's side, the reason, and the flank and
    measure; a child that fails a gate is in `gated_members` alone);
  - the parents' phase corrections near the ROI;
  - per embryo: its recorded sex; its call (affected / at risk, carrier, unaffected,
    uninformative; none when the indication has no ROI or no blocks were read there); whether an
    uninformative call is due to its own missing data at the ROI; the parents' sides on which the
    statuses do not say that its homolog is free of the disease (`undecided_sides`), which leave its
    call, or a daughter's where its sex is not recorded, uninformative; both calls when an X-linked recessive call depends on an unrecorded sex; recessive,
    with one parent's disease haplotype told alone, what that side tells of the uncalled embryo (`one_side`: not
    affected with the carrier status unknown, or a carrier or affected), which is no call; the
    homologs it carries at the ROI with their blocks' extent; and the block boundaries inside the
    ROI or within 250 kb of it (recombinations);
  - per embryo, its phasing QC at the ROI, counted over the same window as the ROI marker review:
    informative sites, Mendelian errors and their rate, the sites read on each parent's side (in
    all and on each ROI flank), the share of each side's markers off one homolog, or two either
    side of one crossover, and, of each side's markers within 250 kb of the ROI (with one known
    parent, at least the nearest 20), the ones its blocks name a homolog for and the share of those off its block;
  - the parental sides whose markers mix both of that parent's homologs (`mixed_homologs`): the
    embryo is then not called, since it may carry both, as in a trisomy, which its blocks cannot
    show;
  - the parental sides on which those markers near the ROI disagree with its block there
    (`markers_off_block`): the embryo is then not called, since its block may name the wrong
    homolog at the ROI;
  - the parental sides the call reads on which its block names a homolog without a single marker at
    the ROI or its flanks (on a father's one X, without an informative site)
    (`sides_without_markers`): the embryo is then not called, since nothing bears out its block
    there;
  - that QC's verdict against the thresholds of `services/pgt_embryo_qc.py` (`qc_verdict`: `pass`;
    `warning`, naming each measure that does not meet its threshold, with its value and the
    threshold; or `not_counted` when no QC was counted, which is no pass), with the parental sides
    whose markers were checked (the sides the call reads);
  - the number of blocks read over its window and a SHA-256 digest of them as read (lineage tags
    included), and whether the marker review's site cap cut the window's sites
    (`markers_truncated`);
- `combined`, per embryo, its calls at the indications read together, the worst winning
  (`pgt_analysis.combined_call`): affected / at risk at one, else uninformative or not called at one,
  else carrier at one, else unaffected at all; with the positions of the indications whose call it
  is. None when no indication called the embryo. It reads the indications only, no copy number. With
  each embryo stands the analyst's `conclusion` (REQ-PGT-017), null where none was made: per indication
  the genetic result with the call and the one-sided line CoGA gave then (`results`), the
  `chromosomes`, the `note`, who concluded and when, and whether it is made of the results the
  record holds (`current`);
- `copy_number` (REQ-PGT-015), per embryo its gains and losses longer than 10 Mb (`longer_than`), read
  from the family's stored calls of its QDNAseq and WisecondorX segments (`services/pgt_copy_number.py`),
  whatever their tags and however many families carry them:
  - `callers`: per caller whose segments the embryo has, the bounds its calls were made with, each with
    its QC profile; from about which percentage of the cells they call a gain, or a loss, of one copy
    (`gain_mosaic_percent`, `loss_mosaic_percent`: 100·|2·2^bound − 2|, null above 100); the sex read
    from chrY (QDNAseq); and the chromosomes no call could be made on. An embryo without a caller has no
    copy-number data;
  - `changes`: each gain or loss, with every caller's own call of it (place, log2 ratio, the level it was
    read against, ISCN code). Two callers' calls that cover 80% of the longer are one change;
  - `shorter_calls`: how many other gains and losses were called, among which the pieces of a trisomy
    the caller cut up.

  It gives no verdict: an embryo without a change is one in which none was called, not one with normal
  chromosomes, and both views say so. A log2 ratio does not tell triploidy or a balanced rearrangement.
  Where it could not be read, or where the stored calls are not as many as the import made (the
  family's structural variants were deleted since, say), it holds that sentence instead of a list, the
  embryo calls stand, and the record names it in `not_captured`. The live report is then marked
  incomplete, with a retry, but the sign-out is not held back;
- `pipeline_reading`: the PGT pipeline's own reading of the affected parent's haplotypes, where the
  package held one: the parent, how many sites each haplotype shares with the index's affected and
  normal ones, and the pipeline's sentence. It is evidence beside the calls, read from the same phased
  genotypes: no call reads it, its haplotype names are not matched to CoGA's homologs, and a
  difference does not hold the sign-out back;
- `inputs`: the haplotype file each member's blocks were built from and its load time, and whether
  the blocks were built for another pedigree or other sexes than the family's (`blocks_outdated`:
  every embryo is then uninformative at every indication, and the signed version says why);
- `rules`: the distances the calls and warnings use, and the QC thresholds in force
  (`rules.qc_thresholds`).

Only a PGT family (one with an embryo) holds the key. A monogenic NIPT family none of whose embryos
has haplotype blocks of its own holds none either (`pgt_analysis.embryo_has_haplotype_blocks`): the
import reads a child of unknown sex and unknown or unaffected status as an embryo, as a NIPT PED
usually gives the fetus, and the NIPT trio takes that embryo for the fetus; but the fetus has no
sequencing column, so no blocks and no call. The blocks an embryo call reads are the narrowest input
that makes the section a PGT analysis: a NIPT family with them keeps it, as the family page calls
such an embryo. The live report shows the same **Embryo results** as the family page, read only, by the
same rule (`useReportEmbryoResults.ts`), so the supervisor reads what the sign-out freezes.

The backend makes the embryo calls from the stored haplotype blocks
(`services/pgt_embryo_calls.py`, against the disease haplotype `services/pgt_disease_haplotype.py` finds, a
recessive disorder's through `services/pgt_recessive_haplotype.py`);
the family page shows the calls the backend serves, the haplotype tracks draw the disease haplotypes and
show each member's state from the same answer (`frontend/src/lib/haplotypeIndicationRisk.ts`), and sign-out
freezes the same analysis, without the two fields that tell the pages which blocks it read and whether a
relative is still to be read (`ServedPgtAnalysisOut`). So the record holds the calls the analyst saw, made by
one implementation from stored data. The cases of `backend/tests/fixtures/pgt_embryo_call_cases.json` pin the rules
(`test_pgt_embryo_calls.py`).

**`nipt`** (a monogenic NIPT family only; `services/signed_record_nipt.py`; REQ-NIPT-001, -004,
-006, -010 to -013, -015). The NIPT analysis as the NIPT page computes it at sign-out, by the
backend's code (`nipt_service`, `nipt_quality_checks`), never the browser:

- the trio (`samples`);
- the fetal fraction with its interval, site count, per-site median and verdict, and the de novo
  window;
- the category counts, the filter funnel and why cfDNA calls failed the quality filter;
- the quality checks, each with its verdict and the sentence that says why (`checks`: the QC gate
  on the expected fetal reads, paternity, the fetal sex from the father's X alleles and from the
  plasma's chrY coverage, the maternal plasma sample's sex profile). The QC gate
  (`expected_fetal_reads`, REQ-NIPT-021) holds what it read (`median_depth`, `fetal_fraction`,
  `expected_reads`) and the bound it applied (`metric`, `warn_value`, `error_value`, and
  `provisional` while QA has not set it);
- the coverage of every capture target and each gene with a weak target (`target_coverage`, null
  without a per-target coverage table), with the depth that gives the QC gate's fetal reads at the
  estimated fetal fraction (`fetal_read_depth`) and the targets below it (`below_fetal_read_depth`,
  in all and per gene);
- without a per-target table, the coverage check's notes over the plasma's coverage tracks
  (`coverage_notes`; owner decision of 2026-10-28), word for word as the NIPT page shows them, each
  naming a track the check does not read as depth and why, with what the check ran for: `gene` and
  `panel`, both null, the `regions` it read the tracks over, and the `notes`. Null with a
  per-target table, whose targets the check reads instead;
- each variant tagged `report` as the NIPT variant list classifies it (`variants`): category,
  maternal state and fetal inheritance, observed and expected allele fraction, confidence,
  fetal-inheritance probabilities, flags and quality-filter failures, the plasma's and the father's
  reads, its recurrence in the assay's other cfDNA samples (the counts, not how many other samples
  there were), and for a de novo candidate in the fetal window its triage, including one the de
  novo view leaves out as recurrent;
- each reported variant it does not classify, with why (`not_classified`: not in the data, on the
  artifact list, no plasma call);
- the recessive fetal status of the genes the reported variants make both parents carriers in (and
  of the X-linked genes read by the fetal sex: a son's mother's, one parent's of a daughter, either
  parent's of a fetus whose sex is not known), with its probabilities (`status`, `risk`,
  `carrier_probability`, `unaffected_probability`, `mode`), as the recessive view computes them over
  them (`recessive_genes`);
- the analysis's diagnostic gene panel (`diagnostic_panel`, REQ-NIPT-019): the panel's id, name,
  version, source release and gene count, and a digest of its gene list (`genes_digest`); null when
  the analysis had none, which stops the sign-out until a reason is recorded
  (`nipt_signout_concerns`). And the coverage of its capture targets (`panel_target_coverage`): the
  panel's gene count, the totals over its genes' targets, each gene with a weak target, each gene
  with a target too thin for the QC gate's fetal reads (`genes_below_fetal_read_depth`) and each
  gene without a target (not tested); null without a panel or without a per-target table. The record is
  rebuilt from the saved panel and its current version, so a panel edited since the sign-out shows
  as a change;
- the locked diagnostic candidates of the diagnostic panel (`diagnostic_candidates`,
  REQ-NIPT-020): the criteria with their version (`criteria`), the scope (`panel_id`, null: every
  variant), whether the scope held more variants than the analysis classifies (`capped`), and each
  view's candidates (de novo, paternal, maternal, the recessive genes and their alleles), each with
  what the criteria read (frequency, impact, SpliceAI, a strict ClinVar call, its count in the
  assay's other cfDNA samples), its confidence and its flags. A count that grows with the assay can
  change the list, which the sign-out check then shows;
- what the analysis ran with. `inputs`: the per-target coverage tables with their file, number of
  targets and load time, and the assay's artifact list with its scope, number of alleles, a SHA-256
  digest of its alleles with their recurrence counts, how many it left out of this analysis, and
  which stayed in and why (`clinvar` by ClinVar in CoGA's release, `common` by the family's
  annotation, `paternal_carrier` when the family's father carries the allele). `model`: the R NIPT-M v0.7.3 validation, its
  constants, the plasma call from which the recessive pairing reads the mother as a carrier
  (`maternal_allele_vaf_boundary`), the cfDNA quality filter and the father's genotype classes, and
  the fetal-fraction rules.

The coverage check depends on the gene or panel of the NIPT page's search, which the sign-out is
not told. So the sign-out runs the page's own code (`nipt_service.nipt_coverage_notes`) over the
analysis's diagnostic panel's genes, or, without one, as the page runs it without a gene or panel,
over the family's region of interest (without one, no region and so no note), as `target_coverage`
holds the check of every capture target. In the record of a family that is not a
monogenic NIPT family the key is null. A trio that cannot be resolved (no active father, or no
maternal plasma sample) is frozen as unavailable, with a sentence of its own.

**`cnipt`** (a family that holds a ccnv output only: a conventional NIPT;
`services/signed_record_cnipt.py`). Each maternal plasma's result as the cNIPT page shows it, the
same object from the same code (`cnipt_service.family_cnipt_results`, `cnipt_result`), in sample
order (`samples`):

- the status (`result`, or `no_result` with its reasons) and each target's verdict with its reasons
  (each autosome, `sex_chromosomes`, `segmental`) and whether the intended purpose claims it
  (`claimed`: chromosomes 21, 18 and 13 and the sex chromosomes);
- each target's `assessment` by an analyst (null when none): what they made of the result, the note,
  who saved it and when, the verdict it was made of, and whether that is still the target's result
  (`current`; REQ-CNIPT-012);
- the findings the rule looked at, each with ccnv's values (log2 ratio, z-score, implied fetal
  fraction, discordance, origin), whether it is read as an aneuploidy or a segmental CNV, its
  verdict, and its names: its bands (`cytoband`) and, for a segmental CNV, its genes (`genes`, with the
  releases of ClinGen's dosage file they were looked up in and how many were in none) and the known CNV
  regions it matches (`known_cnv_regions`), so a newer gene reference or clinical CNV knowledgebase
  that names a finding otherwise reads as a change of `cnipt`. One that names it the same does not: the
  sign-out check leaves the dosage file's release out of the comparison, and a region's ID is made from
  its place and name;
- the fetal fractions (the effective one the rule reads and every other estimate), the fetal sex,
  the sex-chromosome call, the pregnancy, the limits of detection, ccnv's read metrics and warnings;
- the bounds the rule applied, each QA's or provisional (`bounds`), and what of the rule is fixed in
  code (`rule`);
- what it was computed from (`inputs`): the SHA-256 digest of the QC object as the import kept it
  (`qc_digest`; the file's name is `qc_file`), the number of segments read and a digest of them
  (`segments_digest`), and the segments files the track was loaded from, with their rows and load
  time (`segment_files`). The plasma's bins are in `coverage_tracks`.

A family without a ccnv output holds no `cnipt` key.

**`homozygosity`** (REQ-QC-012). The long homozygous stretches of each member and the regions
where a child shows one parent's alleles alone, as the Sample QC page shows them
(`services/family_homozygosity.py`, read from the genotypes of the callset the Sample QC chose):

- `status`: `assessed`, or `not_assessed` with the sentence that says why (an imputed, plasma,
  carrier-couple or targeted analysis, or a family without directly called small variants); a family
  that was read and shows nothing is `assessed` with nothing marked, which is not the same;
- per member (`members`): each stretch with its place, the share of its SNVs that are heterozygous
  and its depth over the member's own genome; their total, the length of the autosomes that could be
  read and the share; the autosomes that were not read; and what the share says of the member's
  parents (`relatedness`), with the relationships it can fit (`relationships`, never one alone) and,
  from the share of second-degree relatives up, the sentence that marks it a sensitive finding
  (`warning`). A stretch whose depth fits a deletion of one copy is listed and does not count for
  the parents;
- per trio (`trios`): whether it was read, why not when it was not, and each region where the child
  shows one parent's alleles alone, with the sites that can tell, the depth, whether that depth fits
  a deletion of the other parent's copy (`reading`), the deletions CoGA holds over it (`deletions`)
  and the sentence shown with it. A trio is read only when the Sample QC passed both parents as the
  child's, its Mendelian check did not fail, and the sex of the parents' samples tells which is the
  father's: exchanged with each other they pass both checks, and the wrong parent would be named;
- `expected` (the share a child of related parents is expected to hold, computed from the
  relationships' coefficients), `not_shown` (what the reading cannot show) and `limits`, the
  provisional limits it was read with, frozen with it.

Every family's record holds the section. Nothing here is a conclusion: no check reads it, no verdict
changes, and a region that fits uniparental disomy asks for a reason at sign-out (gate 8), which is
the only thing it gates. The finding is sensitive: it is visible to whoever reads the Sample QC, the
audit trail holds that one was acknowledged and not which region of which member, and the laboratory
needs a written policy before it is used clinically ([TF-14](regulatory/TF-14-dpia.md),
[TF-15](regulatory/TF-15-instructions-for-use.md), `docs/open-issues.md` CLIN-98).

**`coverage_tracks`** (owner decision of 2026-10-20). Every coverage track of the family's members,
one per sample and caller (`source`: `web` for a coverage BED, an upload's or a package's;
`wisecondorx`, `qdnaseq`, `hificnv`, `ccnv`). For each:

- what it holds as the depth readers read it (`content`: `read_depth`, `log2_ratio` or `unknown`),
  by their one rule (`coverage_read_depth.coverage_track_content`) over the same records: for a
  coverage BED, what it declared when loaded; for another caller's track, what its import's
  transform made of its file;
- each file it was loaded from (`files`: name, rows, load time, and from where: `upload` for a
  single-file upload, `package` for a package import's dataset, null when its record does not say),
  with what a coverage BED declared and the transform another caller's import recorded.

Only a read-depth track is read as depth (by the mtDNA coverage and its `mtdna.mean_depth` verdict,
and by the NIPT coverage check without a per-target table), so the record says which kind of
coverage a depth check rested on. The section is read from the tracks' records in Postgres, as the
PGT and NIPT sections read their inputs. Every family's record holds it, as `{"tracks": []}` for a
family without a coverage track, so a track loaded after sign-out reads as a change. A monogenic
NIPT family's per-target coverage tables are another track type (`target_coverage`), held in
`nipt` (`inputs.target_tables`), as are, without them, the coverage check's notes over these tracks
(`nipt.coverage_notes`, above).

**`gene_coverage`** (REQ-QC-008; owner decision of 2026-12-22). How deep each member was read over
the genes of the panel versions the analysis applied (*Gene panels applied*), as the *Gene coverage*
page reads them (`services/gene_coverage.py`, `services/gene_depth.py`):

- `limits`: the depth from which a gene is assessed and the one below which it is not, each with the
  QC profile that set it, null for a provisional one;
- `gene_count`, the genes of those panels, and `missing_panels`, the versions whose genes CoGA no
  longer holds;
- per member with a depth per gene (`samples`): the file it was read from, the median length of its
  regions and its load time, how many genes were `assessed`, each gene that was `partly` with its
  mean and lowest depth and the measured part of its exons, and the genes that were `not_assessed`;
- the members without one (`without_depth`).

A gene without a measured region, or not in the gene reference, counts as not assessed. Every
family's record holds the section: a family whose packages delivered no depth per gene has no
`samples`, and the signed view says that the record does not tell which genes were read deep enough.
It is no gate: a gene that was not assessed does not hold the sign-out.

**`package_intake`** (owner decision of 2026-11-10). Per analysis the family was imported for, the
delivered package that analysis's last package import came from, as its package record names it
(`families.metadata.package_imports[<analysis>].delivery`), in `deliveries`, in the order of the
analyses: the analysis (`analysis_type`), the delivery's id, the pipeline's run, the SHA-256 of the
pipeline's package file, the package's fingerprint, the revision imported and the SHA-256 of the
package imported. With each, each correction made to that package in CoGA before the import
(`import_delivery_revisions`), in revision order: every field changed, by its path
(`members.PROBAND.sex`), its kind (`pipeline_used` for a member's sex or parents and the couples,
which the pipeline computed with; `laboratory` else) and its value before and after, with the
reason, who made it and when. Every family's record holds it: `{"deliveries": []}` for one no
analysis of which was last imported from a delivery, so an import after sign-out reads as a change.
The family page shows the same corrections, one *Corrected at intake* note per corrected delivery,
naming its analysis.

### A NIPT family's record

A monogenic NIPT family is signed out through the same `POST /families/{family_id}/report/sign-out`
(owner decision of 2026-10-14), from the NIPT report or the report page (of a family that holds
other analyses too, from the NIPT report alone): one signed record per analysis, with the same
gates, version and report code, which also holds the NIPT results (`nipt`, above). Where it is
signed out from does not change what is frozen.

- The Sample QC's NIPT checks stay in `sample_qc` (`paternity_check`, `fetal_sex_check` from the
  father's X alleles, `category_qc_check`, the parents' sex, and their fixed notes); the gene panels
  its NIPT searches applied stay in `gene_panels`.
- The paternity check is frozen with its four counts (the father's homozygous and het alleles seen
  and not seen), not the totals the Sample QC page is served.
- Each sample's contamination estimate (`contamination`, REQ-QC-011), which no check judges, is frozen
  with its number of sites and its sentence.
- The Sample QC's summary (`application_summary`) is frozen as it read: it says paternity is read
  from the father's alleles in the plasma.
- A NIPT variant whose review, or compound-het pair review, is tagged `report` is frozen in
  `reported_variants` and `variant_descriptions` like any reported small variant, with its
  classification, and in `nipt` with its category, reads and probabilities. The recessive fetal
  status in `nipt` is computed over them, so it equals the NIPT page's recessive view over *Show
  reported*.
- The Sample QC's NIPT checks and the NIPT section read one run of the NIPT analysis
  (`nipt_service.SharedNiptAnalysis`): the same artifact list (which the lab curates apart from the
  family's data) and the same values. A failed run fails both: the Sample QC notes that the NIPT
  cfDNA analysis could not run, and the section is frozen as unavailable.
- The Sample QC runs its NIPT checks in a savepoint, as each section is read. The analysis reads the
  family and the artifact list from Postgres; a database error there is rolled back to the
  savepoint and reads like any other failure of the analysis. The gate then lists the NIPT checks
  among those that could not run, and the sign-out goes on in a clean transaction.

### A conventional NIPT family's record

A family that holds a ccnv output is signed out through the same sign-out, from its report page,
which shows the live cNIPT result above the reported findings (*Conventional NIPT result*): one
signed record per analysis, with the same gates, version and report code, which also holds the
cNIPT results (`cnipt`, above).

- The ccnv calls a reviewer tags `report` are frozen in `reported_structural_variants` and
  `variant_descriptions`, like any reported CNV.
- A plasma without a result, a result that rests on provisional bounds, and a conventional NIPT's
  record that froze no result (a section that could not be read, none, or one without a plasma of
  the analysis) gate the sign-out under the Sample QC's acknowledgement (gate 5 below): signing out such a result is a choice the signer
  makes with a reason, which the record and the audit event keep.
- The bounds are read at sign-out. A bound QA sets afterwards changes the section (the bound's value
  or its provisional mark), so the sign-out check names `cnipt` as changed.

### One sign-out per analysis

A family may hold several analyses (`families.metadata.analyses`), each imported from a package of
its own: the monogenic and the conventional NIPT of each of a woman's pregnancies, or short-read and
then long-read WGS of the same DNA. Each analysis is signed out on its own, and its record freezes
and checks that analysis's data only (the owner's decisions of 2026-11-19 and 2026-11-21;
`services/signout_scope.py`). An analysis is named by its key: its type, and a NIPT's pregnancy
(`monogenic_nipt:ZW1`); a pregnancy's NIPT section (`nipt`, `cnipt`) is its own pregnancy's, its
trio, its fetuses and, for a multiple pregnancy, the note that a fetal result may be present in one
fetus or in more than one.

- **Which analysis.** The request names it (`analysis_type`, the analysis's key). A family that holds two or more
  analyses must name one: 422 without it, and 422 for an analysis the family does not hold. A
  family of one analysis or none need name none: its record names its only analysis, or none, and
  it is signed out whole.
- **One series of versions.** A family's versions are numbered in one series, whichever analysis
  each closes, and the report code is made as for any record (*The report code*). Each snapshot
  names its analysis (`analysis_type`), which the content hash covers.
- **What is the analysis's data.** Each package record
  (`families.metadata.package_imports[<analysis>]`) lists the storage sources its import wrote, per
  kind of data (`sources`: `small_variants`, `structural_variants`, `tracks`, `repeats`,
  `paraphase`; `family_package_records.package_sources`), and its `datasets`. An item belongs to
  analysis X when one of its sources is X's own or is claimed by no other analysis the family holds.
  So the data of an upload, of an analyst's addition or of a package that named no analysis belong
  to every analysis, and each sign-out freezes and checks them, unless an analysis's record lists
  the upload's source. A package's `coverage` dataset outside a pregnancy stores its coverage BED
  under the upload's source `web`, and its record lists `web` and `coverage_table` among its
  tracks whatever files it held (`family_package_records._DATASET_SOURCES`). So once such a
  package's analysis is imported, a track uploaded under `web` (a coverage, APCAD or APCAD PCF
  BED) is that analysis's alone, and the other analyses' sign-outs neither freeze nor check it.
- **Whose import mark.** The analyses of a family share dataset types (both a short-read and a
  long-read package carry `snv`, `qc`, `alignments`), so the dataset an import mark names cannot
  say whose it is. Each mark records the analysis it is of (`analysis_type`): an import's entry in
  `import_unfinished` and each failure of its `import_incomplete` flag, the key of its package's
  record (`unspecified` for a package that named no analysis); an upload's or a deletion's mark,
  none. A mark of X, or of no analysis the family holds, or of none, is X's
  (`SignoutScope.holds_mark`).
- **A record not in the import's shape.** A package record whose `sources` are not in the shape the
  import writes them stops the sign-out (`PackageRecordShapeError`): it does not guess which data
  are the analysis's.
- **Its reviews.** A review is one analysis's (*Reviews per analysis*): a sign-out of X reads X's
  own review of each variant, else the shared one, and never another analysis's.

A sign-out of analysis X freezes and checks:

| Part of the record | X's part |
| --- | --- |
| `reported_variants`, `reported_structural_variants`, their evidence drift (`drift`, `structural_drift`) and their descriptions (`variant_descriptions`) | the variants X's reviews report: X's own review of each variant, else the shared one (*Reviews per analysis*); the drift checks the classifications of those reviews. Each small variant's description, genotypes and evidence now are read from X's own callsets (`analysis_scope.py`): a variant another analysis's callset holds too is described from X's |
| `second_hits` | the pairs among the variants X's reviews report, read from X's own callsets and SV callers |
| `unreported_pathogenic` | the class 4 and 5 variants of X's reviews without the Report tag, named from X's own callsets |
| `marked_searches` | the searches marked for X, and those marked while the family held no analysis. Each says whether the whole family's variants or pedigree changed since, which the sign-out check does not compare |
| `requested_panels` | the panels requested for X, and those requested while the family held no analysis, read against the searches marked for X and X's own depths per gene; null for a NIPT and a PGT |
| `known_pathogenic` | X's own callsets and reviews, in the genes of the searches marked for X; null for a carrier screen, a NIPT and a PGT |
| `members` | X's members: not a member only another analysis's package lists |
| `coverage_tracks` | the tracks of X's sources or of no other analysis's |
| `gene_panels` | the panel versions X's own searches applied, and those of a search of no analysis the family holds (*Gene panels applied*) |
| `gene_coverage` | over the genes of those panels, the depths per gene X's own import recorded, and those of a package that named no analysis, against the limits of X's profile |
| `repeat_expansions` and `paraphase`, with their reviews, `finding_review_drift` and `unreviewed_findings` (gate 8) | each section whole when the calls are X's by the sources they are stored under (`repeat_expansions.source`; Paraphase's one source), or when the family holds none; otherwise the section and its reviews hold no call, as in the record of a family without such calls |
| `mitochondrial` | the chrM calls, the depth and the chrM structural variants of X's sources, of X's members, judged by the limits of X's profile |
| `carrier_couple` | for a carrier screen, the couple read from X's own callsets, calls and reviews |
| `pregnancy` | what is stated of X's own pregnancy, when X is a monogenic or a conventional NIPT; null otherwise |
| `pgt_analysis`, `nipt`, `cnipt` | the PGT embryo calls for `pgt` or `monogenic_nipt`, the NIPT results for `monogenic_nipt`, the cNIPT results for `conventional_nipt`; a section of an application none of whose analyses the family holds goes to every analysis |
| `sample_qc` | the QC of X's own application (the conventional NIPT runs no check), of X's members (not a member only another analysis's package lists), on genotypes from a callset of X's own: of several of one kind, the one with calls for the most of them |
| `sequencing_qc` | the sequencing QC X's own import recorded, and that of a package that named no analysis, each judged against its analysis's cut-offs |
| `package_intake`, `package_source_changes` (gate 7) | X's own package record, and that of a package that named no analysis |
| `import_incomplete`, `import_unfinished` (gate 6) | the marks of X's imports and of no analysis: the flag's failures of X or of none, with the time, job and imported datasets of the latest of them, and the entries of X or of none; the entry of a failed overwrite whose restore did not finish (`whole_family`), whichever analysis's import it was, as the restore rewrote the whole family's rows |
| `modules` | X's annotation manifest (*Annotation manifest*, above) |
| `reference_data` | whole, for the genes the record describes |

The gates read this snapshot, so each gate is the analysis's own: a drifted classification, a QC
concern or a failed dataset of another analysis does not stop it. The sign-out check of X compares
X's snapshot as a sign-out would freeze it now with X's latest record, and skips a section neither
holds, so a change to another analysis's data leaves X's check matching.

No two analyses of a family share a storage source: an import that would store data under a source
another analysis's record lists is refused before it writes anything
([data-import.md](data-import.md), *Several analyses in one family*). So "X's sources" and "another
analysis's sources" never overlap, and no import of one analysis replaces, skips or claims another's
data. The family's variant pages read one analysis at a time too (`analysis=`; a family with two
or more analyses with small variants of their own names it, and its SV list one of its analyses
with structural variants of their own, or the reading is refused), so what an analyst reviews is
the analysis's own callset, as its sign-out freezes it.

The family's report pages show its current data whole; a sign-out freezes the analysis's part of it.
The NIPT report signs out the monogenic NIPT, and the Report page every other analysis (*The live
report*, *The NIPT report*, below).

### Versions and the sign-out check

- **Hash and version.** The snapshot is hashed with SHA-256 over a canonical encoding and stored as
  the next version. An amendment is a new sign-out; no version is ever changed. The sign-out is also
  written to the clinical audit trail, naming the analysis it closes (*Report of the short-read WGS
  signed out (v3, report code …)*, with its `analysis_type`). A stored hash is always checked
  against the snapshot as stored.
- **Numbering.** Versions are numbered per family ID: a family made again under a deleted family's
  ID numbers on from the deleted family's last version (its first sign-out is version 3 after two),
  on the same chain. So a family ID and a version name one signed record for good, and the database
  refuses a second record under them (`uq_report_signouts_family_identifier_version`). The family's
  pages list only its own versions; the deleted family's stay on the chain, verifiable by the ID,
  and are not opened through the new family.
- **The sign-out check** (`signout_check.py`, `compare_report_with_latest_signout`) is of one
  analysis (`analysis_type`, named as for a sign-out): it compares that analysis's latest record
  with the snapshot a sign-out of it would freeze now. It reads the one snapshot format CoGA writes:
  every record holds every section and field (a section of one application, that application's
  families' records only). Each section is compared whole, but for when a change of a package folder
  was found, the releases of ClinGen's dosage file and, for a drifted CNV classification, of the CNV
  knowledgebase, whether the family changed since a search was marked and what ClinVar and the gene
  reference say of a variant `known_pathogenic` names (`_NOT_COMPARED`), so a section that differs, or
  that only one of the record and the family's current data holds, is changed. A section that
  neither holds (the NIPT results of a family that is not a NIPT family) is not compared. An
  analysis signed out whole, as the family's only one, and checked once the family holds another
  compares the same sections: its own manifest, and repeat and Paraphase sections without the other
  analysis's calls. The live report, the signed version and the NIPT pages say whether the family's
  data still matches the analysis's latest version, and name the sections that changed. A page that
  signs out a family of one analysis reads that analysis's latest version, as the check does, never
  the latest version of another analysis or of none.
- **The check, kept per worker** (`signout_check.py`). Each server process keeps the record the
  check last built of a few analyses (`MAX_KEPT_CHECKS`, 128): the fingerprint of each section,
  under the versions of every input the record reads (below), and of the family's metadata context
  as the caller reads it (the projects it sees name a record of their own). Each version moves
  when its input changes and never returns to an earlier value. Every check reads them all again
  before any row they version, and the record built is kept only if they read the same once it is
  built (`kept_computations`): a change, also one made while the record was being built, makes the
  check build it again, never answer "unchanged" from a record built before it. A version that
  cannot be read keeps nothing. The package folders are read at every check, never kept. A carrier
  screen's record is never kept either, and nor is one that looked for second hits (`second_hits`, its
  `cut_offs` not null): both are also read on how many other families have a variant or an SV, which no
  version covers. Only the
  check keeps records: a sign-out, and the signed record it freezes, are built whole each time.

| Input the record reads | Its version | Where |
| --- | --- | --- |
| The family's Postgres rows: the family row, its members, samples, relationships and projects, its HPO terms and indications, its manifest, its analyses' panels, request numbers, pregnancies and packages and the deliveries they name (the watcher's `source_change`), its repeat and Paraphase calls, its coverage files, every review with its tags, notes and pair reviews, its clinical audit trail and its pedigree's structure versions | the family's record revision: statement-level triggers add a row per family and transaction to `family_record_changes`, so no writer leaves it out and a deleted review moves it too | `family_record_revision`; [database.md](database.md), "The family record's revision" |
| The family's interval rows (coverage, segments, APCAD, haplotype blocks) | `INTERVAL/family_data_version`, moved by every write | `get_family_interval_data_version` |
| The family's small variants and SVs | their data versions; a read while a write of the family's variants runs gives a value of its own, so nothing built meanwhile is kept | `get_family_small_variant_data_version`, `get_family_structural_variant_data_version` |
| The reference data: the assembly and its chromosomes (cytobands), the gene reference (`genes`, `gene_info`, `gene_names`), the loaded releases of every reference dataset (ClinVar's current release included), the gene panels with their genes and regions, the HPO release, Monarch's gene-disease links, the incomplete-penetrance lists, the repeat catalogue and the QC thresholds | the reference revision: statement-level triggers on each of these tables, a TRUNCATE included, add a row per transaction to `reference_changes` | `reference_revision`; [database.md](database.md) |
| The Paraphase medical-regions catalogue | its identity (regions and digest), which the record freezes: a worker reads the file once and holds it | `paraphase_catalogue_identity` |
| A monogenic NIPT record's recurrence counts over the other families' plasmas: their calls | the assembly's settled small-variant version: another family's write counts once it ends | `get_assembly_small_variant_settled_version` |
| The same counts: the other families' cfDNA samples, the fathers of their families, the families that own them and whether those count (`samples`, `family_members`, `families.purpose`) | the revision of every family's samples, members and purpose: triggers add a row per transaction that changed one to `cohort_membership_changes`, never removed | `cohort_membership_revision` |
| The NIPT artifact list (`nipt_artifact_variants`) | the head of its audit chain `system:nipt-artifacts`: each writer records its event in the transaction of its change, and the chain's writers are serialised under its lock | `nipt_artifact_list_version` |
| The build | the worker's own, which keeps the records | frozen in `software` |
| The package folders | none: the check walks each folder itself at every view (`check_family_package_folders`) and compares that section as it finds it | `package_folder_sign_out.py` |

  The three versions of the other families and the artifact list are read for a monogenic NIPT
  family's record alone: another family's import does not make every family's check build again.
  The folders are walked at every check, not versioned by the watcher's rounds: the watcher looks
  at a settled folder every 30 minutes, so a version kept by it would let the check say
  "unchanged" for up to that long after a folder changed. The walk lists each file's size and
  modification time only: about 0.2 to 0.4 ms for a package folder of 12 to 60 files on local
  disk, 1.4 ms for 300, 8 ms for 1,500; on a network share it costs one round trip per entry, and
  never more than `SIGN_OUT_FOLDER_CHECK_SECONDS`. On the end-to-end harness's families a view
  takes 57 ms (golden trio) and 82 ms (monogenic NIPT demo) built and 10 and 11 ms kept, of which
  the folders' section (the walk with the reads of the folders' records) takes about 0.9 ms.

Because everything else in each section is compared, these read as a change since signing:

- a reference module loaded since sign-out, or a new release of one: a change to `modules` (a
  module in the record's `modules` was loaded at sign-out);
- **a PGT embryo's QC verdict**: a verdict or threshold changed since signing;
- **the repeat calls' near-boundary warnings**: a warning a count correction or a catalogue
  threshold added or lifted since signing;
- **QA's count corrections** (CLIN-57): a correction recorded or changed since signing that moves a
  count or a status;
- **the NIPT coverage check's notes** over the coverage tracks (as null too, with a per-target
  table): a track declared, loaded or removed since, or a changed region of interest, that changes
  the notes or what the check ran for;
- a section that another build of CoGA computes differently.

The signed version still shows what was signed; signing out again records the new result.

### The record's format

A signed record is read by other programs too: the EPD, an archive, an auditor's script. So each
record names the format it is written in (`record_format`: `coga-signed-record/1`), and CoGA
publishes the JSON Schema of that format (REQ-TRACE-029):
[schemas/coga-signed-record-1.schema.json](schemas/coga-signed-record-1.schema.json).

- The schema describes the snapshot: the value of `snapshot` in the file the *Download signed
  version N (JSON)* button gives, and in the answer of `GET
  /families/{family_id}/report/sign-outs/{version}`. The keys beside it are what CoGA knows about
  the record (its report code, `content_hash`, whether it still verifies), not part of it.
- It is made from the models the sign-out writes the record with (`signed_record_json_schema` in
  `schemas/signed_record.py`), by `python scripts/generate-json-schemas.py`. A key it does not name
  is in no record, and each key it names is in every record. `test_json_schemas.py` fails while the
  file is out of date.
- The number in the format changes when a record gets another shape than the schema of that number
  describes, and the schema of the number before stays published. Until the release candidate the
  format is `coga-signed-record/1`, whose schema follows the models.
- Any JSON Schema validator (draft 2020-12) checks a record: take `snapshot` out of the downloaded
  file (`jq .snapshot`) and run `check-jsonschema --schemafile coga-signed-record-1.schema.json` on
  it. The schema checks the record's shape. Whether its content is the one signed is what the content
  hash says.

The signed view names the format beside the download. The sign-out check does not compare it.

### The gates

Eight gates run first, in this order. Each refuses the sign-out with 409. Gate 3 is passed by a
confirmation, gates 4 to 8 by an acknowledgement: the request sets the gate's flag with a reason (a
flag without its reason gets 422). Gates 3 to 8 read the snapshot of the analysis signed out, so each
is that analysis's own (*One sign-out per analysis*).

| # | Gate | Refusal | Acknowledgement |
| --- | --- | --- | --- |
| 1 | Assembly scope | `gate: "assembly_scope"` | none |
| 2 | Data being written | two kinds (below) | none |
| 3 | PGT indications | `gate: "pgt_relatives_unread"`; `gate: "pgt_indications_incomplete"`; `gate: "pgt_indications_confirmation"` | none; the confirmation, `indications_confirmation_fingerprint` |
| 4 | Evidence drift | `gate: "evidence_drift"` | `acknowledge_drift`, `drift_acknowledgement_reason` |
| 5 | Sample-integrity QC | `gate: "sample_qc"` | `acknowledge_qc`, `qc_acknowledgement_reason` |
| 6 | Incomplete import | `gate: "import_incomplete"` | `acknowledge_import_incomplete`, `import_incomplete_acknowledgement_reason` |
| 7 | Package folder changed after its import | `gate: "package_source_change"` | `acknowledge_package_source_change`, `package_source_change_acknowledgement_reason` |
| 8 | Unfinished reviews | `gate: "unreviewed_findings"` | `acknowledge_unreviewed_findings`, `unreviewed_findings_acknowledgement_reason` |

The acknowledgements and their reasons, and whether the PGT indications were confirmed
(`indications_confirmed`), are part of the hashed snapshot and the audit event.

**1. Assembly scope.** A family whose assembly is not in `VALIDATED_ASSEMBLIES` (default GRCh38),
or that has none. The family and report pages say such a family is not validated for clinical use,
and neither the report page nor the NIPT report offers a sign-out.

**2. Data being written.** A package import writes a family over minutes, commits as it goes, and
flags it `import_incomplete` only once it has failed, so a snapshot read meanwhile could hold a
half-imported family. The sign-out does not wait; it is refused for:

- a family with a package-import job (not a dry run) that is `queued` (naming the family in its
  request), `validating` or `running` (`gate: "import_in_progress"`, naming the job);
- a family whose variant-write locks a writer holds (`gate: "variant_writes_in_progress"`: an
  import, an upload, an admin delete, or the background read of its relatives' haplotypes, gate 3).

Past this gate the sign-out shares the family's variant-write locks
(`pg_try_advisory_xact_lock_shared`) until it commits, so no write of the family's variants starts
while it reads, and it checks the import jobs again after the snapshot. An import claimed meanwhile
commits its job as `running` on the family before writing anything of it, and so refuses the
sign-out. That record is not best-effort: an import whose job cannot record it (a database error,
or another worker has claimed the job) stops without writing anything of the family, its job ended
`failed` with the reason while it is still this worker's. The job's later updates (logs, dataset
summaries, heartbeat) are informational: one that fails leaves the status and the family as they
are.

A stopped or stalled import:

- A job whose worker stopped keeps refusing until a worker claims it again.
- A running job writes its heartbeat every minute, stamped and judged by the database's clock. One
  whose heartbeat is ten minutes old is taken for stopped: the worker that claims it runs it again
  only if it had not begun writing the family (`validating`); one that was `running` it ends
  `failed`, interrupted, keeping its log, and the family stays marked (gate 6).
- An import that is alive but could not write its heartbeat stops where it is once its heartbeat
  reaches the database again and finds the job ended, leaving the family marked the same way.
  Between the claim and that stop its variant-write locks, not its job, refuse a sign-out
  (`variant_writes_in_progress`), while their connection holds them.
- An import whose heartbeat has not reached the database for five minutes stops itself the same
  way, before a worker can take its job for stopped; one whose locks' connection is lost is stopped
  where it is, its job ended `failed` and the family left marked.

**3. PGT indications** (REQ-PGT-014; the owner's decisions of 2026-12-17, 2026-12-18 and
2026-12-24). Only a record that holds the PGT embryo calls (`pgt_analysis`) passes this gate; any
other passes it unasked (`services/signout_indications.py`).

- Refused, with no acknowledgement (`gate: "pgt_relatives_unread"`), while a relative of unknown degree
  is not read yet on the family's haplotype blocks: an embryo may then read as unaffected that reads as
  uninformative afterwards. The section the record would freeze says so itself, so the check and the
  record are one reading, under the locks of gate 2. The refusal starts the reading
  (`precompute_family_lineage_safe`) once its transaction has given those locks back, since the run an
  import or an edit started may have been skipped or have failed. The signer tries again: refused by gate
  2 while it runs, past this gate once it has ended, whether or not it could place the relative
  ([haplotype-segregation-analysis.md](haplotype-segregation-analysis.md)). Meanwhile the sign-out check
  of a family signed before reads its embryo calls as changed, never as still matching.
- Refused, with no acknowledgement (`gate: "pgt_indications_incomplete"`, a `message` naming each
  incomplete indication), while the family has no indication, while an indication has no region of
  interest (none set, or its query not found on the assembly) or no model the haplotypes trace
  (none recorded, or mitochondrial; `pgt_analysis.indication_lacks`), or while the PGT analysis
  could not be built. The analysis is then not the one of the request.
- Refused by the same gate, once every indication is complete, while a carrier test the calls rest on
  (`carrier_tests_of`) is not recorded in full: its report's number and, where the indication names its causal
  variants, which of them it looked for (REQ-PGT-016; the owner's decision of 2026-12-23). The message names the
  members at each indication, and that an administrator enters the tests on the family page, in the indication's
  **Edit**. The calls are shown meanwhile, with what is missing beside them. Nothing is asked where the calls
  rest on affected relatives alone, and a causal variant that is not recorded is said and refuses nothing.
- Otherwise the signer confirms the indications as exactly those of the request: CoGA cannot know
  whether one is missing. The 409 (`gate: "pgt_indications_confirmation"`) lists each indication
  as the embryo calls read it (`position`, `label`, `region_of_interest`, `inheritance_model`,
  `clear_donor`, `causal_variants`, `causal_variants_outside`, `members` with their statuses and carrier tests
  for its disorder, and `carrier_tests_of`), with its `concerns_fingerprint`. The sign-out
  dialog lists them, with **⚠** at a causal variant outside the region, and its *Confirm and sign out*
  sends the fingerprint back as `indications_confirmation_fingerprint`, as an acknowledgement does (*An acknowledgement covers
  the concerns its dialog showed*, below). The record freezes `indications_confirmed`, and the
  audit event the fingerprint.
- The same 409 lists what the analyst concluded of each embryo, as the record will hold it (`conclusions`:
  the `sample` and its `conclusion`; REQ-PGT-017), and the dialog shows it below the indications. An analyst
  may replace a conclusion while the signer's page is open, and for the chromosomes it is the only verdict there
  is. When one is replaced or removed after that, or becomes one of an earlier result, nothing is signed and the
  dialog shows the list as it is now. No reason is asked, and CoGA's own calls are not listed: an embryo CoGA reads otherwise since, or
  one nobody concluded on, is a finding of gate 8.

**4. Evidence drift.** Any drifted, unknown, missing or unsnapshotted classification, of a small
variant or of an SV or CNV; a `noted` one is frozen with them and neither counted nor listed. One acknowledgement covers both; the message says how many are SVs or
CNVs. The 409 lists each classification it counts, as the snapshot freezes it: small variants in
`drifted`, SVs and CNVs in `structural_drifted` (without `classified_by` and `classified_at`, which
a condition named for the class changes while its drift stays). The sign-out dialog lists them as the signed version
does. Repeat and Paraphase reviews whose frozen calls are no longer the family's
(`finding_review_drift`, *Evidence drift* above) count in the same gate and acknowledgement: they
are listed in `finding_drifted` (kind, key, classification, whether reported, status and what
changed, without the review's time), and the message says how many.

**5. Sample-integrity QC.** Refused for:

- a QC fail (a detected sample or pedigree swap);
- a check that could not run for lack of data where it is what confirms the pedigree or a sample's
  identity: a relationship the pedigree asserts (parent and child, siblings, a second- or
  third-degree relative, a relative of unknown degree, two samples it records as the same
  individual) or a Mendelian check, NIPT paternity or maternal lineage, or the sex of a sample no
  relatedness check covers, such as a NIPT parent. A sample is covered by a recorded relationship
  an unrelated person in its place fails: parent and child, siblings, the second degree, the same
  individual. A third-degree relative or one of unknown degree can read as unrelated, so it covers
  no sample (`signout_gate_messages.py`, `_ANCHORING_RELATIONSHIPS`);
- in a conventional NIPT family, from the record's `cnipt` section under the same acknowledgement: a
  maternal plasma without a result, with its reasons ("Sample X (cNIPT maternal plasma): no result
  — the fetal fraction (3.1%) is below 4.0%."), a result that rests on bounds QA has not set,
  naming them, and a conventional NIPT's record that froze no result (its results could not be
  read, or no plasma of the analysis holds a ccnv result), since its result is what the sign-out
  closes. The 409 lists each in
  `cnipt_concerns` and in `qc_summary.messages`; the audit event records them (`cnipt_concerns`).
  The Sample QC of a conventional NIPT runs no check (application `cnipt`, verdict `skip`; owner
  decision of 2026-11-19): ccnv's output holds no genotypes, and as for a PGT embryo the fetal sex
  is known only from the analysis, ccnv's call in `cnipt`. In the record of another analysis, cNIPT
  results that could not be read are not captured (named in `not_captured`), not a QC concern;
- in a monogenic NIPT family, a NIPT quality check that failed in the record's `nipt` section, under
  the same acknowledgement: no fetal-fraction estimate, too few expected fetal reads or a QC gate
  that rests on the provisional bound QA has not set (REQ-NIPT-021), a fetal sex whose paternal-X
  and chrY signals disagree, male DNA given as the maternal plasma (REQ-NIPT-015; TF-06 H4), no
  diagnostic gene panel (REQ-NIPT-019), a locked diagnostic candidate list frozen `capped` (the scope
  held more variants the criteria can keep than the analysis classifies at once, so a candidate may be among those it did
  not read; REQ-NIPT-020), or a `nipt` section that could not be read (the record then
  verifies none of these; as a conventional NIPT's record without a result). The 409
  lists each in `nipt_failed_checks` and in `qc_summary.messages`, the plasma's naming its sample
  ("Sample X (maternal plasma): male DNA …"); the audit event records them (`nipt_failed_checks`).
  Paternity is not among them: the Sample QC reads it from the same analysis and gates on it
  already. NIPT results that could not be read are also named in `not_captured`.

The 409 lists every concern in its group: checks that failed (`failed_checks`), could not run
(`unverifiable_checks`), NIPT quality checks that failed (`nipt_failed_checks`), the conventional
NIPT's concerns (`cnipt_concerns`), and checks that warn (`warning_checks`), which do not gate on
their own. A check that warns because it could not
run is listed only with those that could not run, so each concern is listed once.
`qc_summary.messages` lists the warnings, failures, failed NIPT checks and cNIPT concerns together. The message
names each kind of concern the gate holds, so a failure does not hide a check that could not run,
and leaves the concerns to the groups.

- Each concern names the sample, the pair, the child with its parents, or the NIPT father its check
  read ("Sample X: no chrX genotypes available for sex inference."), in `qc_summary.messages`, in
  each group and in the groups the sign-out's audit event records. Fetal sex and the NIPT maternal
  lineage, read from the cfDNA as a whole, name no sample. The checks frozen in `sample_qc` keep
  their own messages beside their sample fields.
- The sign-out dialog of the report page and of the NIPT report shows each group under its heading,
  before the reason. The acknowledged sign-out's audit event records the same groups (`qc_failed`,
  `qc_unverifiable`, `nipt_failed_checks`, `cnipt_concerns`, `qc_warnings`): what the
  acknowledgement covered.

**6. Incomplete import.** Refused, naming the failed datasets and the import job, while any of the
marks below is set. Every mark gates in this one 409, under the one acknowledgement, and every
family page shows *Import incomplete* while one is set.

- **The flag** `metadata.import_incomplete`: set by a package import that left the family partly
  loaded ([data-import.md](data-import.md)), or by a small-variant upload that failed after deleting
  the callset it replaced (no import job;
  [What an upload records](data-import.md#what-an-upload-records)). A flag, or an
  `import_unfinished` entry, in a shape no writer writes is never read: the sign-out fails on it
  (`ImportMarkShapeError`, a 500), so the gate stays closed. The flag clears only once an import
  has imported each failed dataset again, or an upload has brought it again, in any mode, for the
  same samples and small-variant source; an import counts a dataset it imports with warnings, or
  registers when its package carries nothing CoGA imports for it. A later failure keeps an earlier
  one's failed datasets, and every callset or set of samples a dataset failed for, each with its
  job (`failed_scopes`). The gate names each dataset with the job of its latest failure
  (`failed_jobs`), or none for a single-file upload's failure.
- **A stopped import.** An import whose process stopped part-way sets no flag: the entry it wrote
  in `metadata.import_unfinished` before its first write of the family gates instead
  (`import_unfinished`, naming the job and the datasets it had not finished, which may be partly
  written or missing). Only an import that completes with `overwrite` and imports those datasets
  again, for that scope, removes the entry.
- **A restore that did not finish.** A failed `overwrite` whose restore failed too (other than by
  refusing to start without its whole backup) may have lost rows of any dataset of the family,
  whichever import or upload wrote them. Its flag names every dataset of the import as failed,
  those it imported too. Its `import_unfinished` entry stays, naming every dataset of the import and
  every dataset the family holds in ClickHouse (what its imports and single-file uploads recorded in
  `metadata.imported_scopes`; Postgres, put back in one transaction, cannot be left partly
  written). The entry is frozen with `whole_family: true`, so the gate and the signed record name it
  as a restore that did not finish. The gate holds until the whole family has been imported again
  with `overwrite`, not only what failed: each import that completes with overwrite, and each upload
  with overwrite, removes from the entry what it brought again, for that scope; an update removes
  nothing.
- **An upload or deletion that did not finish.** Before its first write to ClickHouse, a single-file
  upload marks the family the same way, with an entry with no job keyed `upload-…`; so does a
  deletion of the family's data that deletes or rewrites rows there, keyed `deletion-…` (an admin's
  deletion of a sample, of its structural variants or of the family; a PED upload or manual family
  that replaces it; a structure change that clears its data). A failure leaves the entry listing
  exactly what may be partly written or missing
  ([The mark of an upload that did not finish](data-import.md#the-mark-of-an-upload-that-did-not-finish)),
  and the 409's message names "a single-file upload" or "a deletion of this family's data" that
  "did not finish", with what may be partly written or missing. The entry is frozen with its key,
  from which the signed record names what wrote it. Each upload or import with overwrite removes
  from it what it brought again. Deleting a sample removes that sample's items, and the sample from
  the import-incomplete flag's failures and from a stopped import's entry; each goes once it names
  nothing else.
- **Whose mark, in a family of several analyses.** Each mark records the analysis it is of
  (`analysis_type`): a package import's flag failures and entry, the key of its package's record;
  an upload's or a deletion's mark, none. A sign-out of one analysis is held by that analysis's
  marks and by those of no analysis, never by another analysis's: a failed `snv` of the long-read
  import does not hold the short-read sign-out, whose package carries an `snv` dataset too. A
  restore that did not finish holds every analysis's sign-out, as it rewrote the whole family's
  rows. Only an import of the same analysis, or an upload, completes a mark of an analysis: each
  analysis's sequencing QC, alignments and pipeline record are its own, so another analysis's
  import of the same dataset for the same samples brings none of them again. The gate, its dialog,
  the family pages and the signed record name the analysis of each mark.

**7. Package folder changed after its import** (REQ-TRACE-018; owner decisions of 2026-11-11). A
family holds one package record per analysis it was imported for, and CoGA shows each analysis's
read files (IGV), signal tracks and QC report from the package folder that analysis's record names.
Each such folder must be as its analysis's *reference delivery* was imported: the delivery that
analysis's data was last imported from whole, as a new family or with overwrite (an update skips the
datasets the family holds, so it keeps the reference it had). Each folder is held against its own
analysis's reference, never another's. For each, the sign-out:

- reads what the import watcher last found (the reference is `changed_after_import`, each
  `FAMILY_IMPORT_WATCH_INTERVAL_SECONDS`);
- takes the folder's fingerprint itself, stat-only and off the event loop (`found_at_sign_out`). A
  folder that differs from the reference's fingerprint, that is gone, that cannot be read within 30
  seconds (`SIGN_OUT_FOLDER_CHECK_SECONDS`) or at all, or that CoGA serves no file from (outside
  every import root: it is not listed) is a change, never a pass. In development with no import
  root configured, any local folder is read, as the watcher watches any. A folder too large to list
  in full is still fingerprinted, and one too large to fingerprint has changed.

Either finding refuses the sign-out, with `package_source_changes` (one entry per analysis whose
folder changed, each naming its `analysis_type`) and a message saying, for each analysis by name
(*the package folder the data of this family's monogenic NIPT of pregnancy ZW1 was imported
from*, *the package folder this family's short-read WGS data was imported from*), what changed, or that
the source files are no longer available. It is a warning: the sign-out stays possible. Every family
page shows one *Package folder changed after import* (or *gone*) banner per changed folder, naming
the analysis, while the watcher's finding holds. It ends only when the folder is as the reference
was imported again, when a delivery of that analysis is imported with overwrite, or when the
folder's new delivery is refused with a reason. A gone folder a superuser confirmed as deliberately
gone (`archived`) does not gate: the snapshot freezes it, and the family page says the source files
are archived; a check that finds that folder back otherwise gates again. A folder state a superuser
refused as a delivery after the analysis's last import does not gate either: the snapshot freezes the
change with the refusal (`refused`). A state neither imported nor refused gates, and so does one
refused before that import: the refusal was not of a change to the imported folder.

**8. Unfinished reviews** (REQ-TRACE-016; `unfinished_reviews.py`). A finding of the analysis whose
review is not finished, for one or more `reasons`:

| Reason | The finding |
| --- | --- |
| `no_review` | A repeat locus or Paraphase region with an abnormal call, or a locked NIPT diagnostic candidate (REQ-NIPT-020), without a review: a classification, a tag or a note makes one. In a carrier screen also a small variant that puts the couple *at risk* (`carrier_couple`) by its ClinVar class alone, once even when both partners carry it; its repeats and Paraphase results are listed as any family's are, and an SV puts a couple at risk only by the class of its review. A conventional NIPT's target that is high risk, inconclusive or without a result, without an assessment (REQ-CNIPT-012) |
| `result_changed` | A target of a conventional NIPT whose assessment was made of another result than the one it has now, or a PGT embryo whose conclusion was |
| `no_conclusion` | A PGT embryo nobody concluded on (REQ-PGT-017), called or not |
| `concluded_without_call` | A PGT embryo of which the analyst concluded a genetic result at an indication where CoGA made no call |
| `unreadable` | Repeat or Paraphase calls that could not be read (`key` null) |
| `to_review` | A small variant, SV/CNV, repeat locus or Paraphase region still tagged *Review* |
| `awaiting_validation` | One tagged *Send for validation* without *Validated* or *Validation not confirmed* |
| `validation_not_confirmed` | One tagged *Report* and *Validation not confirmed*: the record would hold a finding the validation did not confirm |
| `clinvar_pathogenic` | In a rare-disease analysis: a small variant `known_pathogenic` names that nobody reviewed. A classification, a tag (*Excluded* too) or a note, of the variant or of its compound-het pair, is a review. One row per variant, with what the check found of each of its alleles; a variant listed for its own tags is reviewed, so it is listed once |
| `clinvar_not_checked` | The check for ClinVar pathogenic variants failed, or CoGA holds no ClinVar release for the assembly (`key` null): the gate never reads that as none |
| `to_confirm` | A region of a child that fits uniparental disomy (`homozygosity`): no review in CoGA finishes it, so the signer gives a reason. A region that fits a deletion, a homozygous stretch and the parents' relatedness never ask for one |

*Excluded* finishes a review, so it closes the tags *Review* and *Send for validation*. A small
variant's tags are those of its own review and of its compound-het pair's.

- A repeat call is abnormal when its status is `pathogenic`, `premutation`, `review` or
  `not_assessed`, or when one of its counts lies near a boundary (a grey zone alone is not).
- A Paraphase call is abnormal when its status is `pathogenic`, `carrier` or `review`.
- The NIPT candidates are those of the de novo, the paternal and the recessive view. The maternal
  view lists every qualifying allele of the mother, whether or not the fetus inherited it, so only
  those ClinVar calls pathogenic count.
- A conventional NIPT's targets count in a plasma that has a result. A target not assessed for its
  resolution does not count.
- NIPT results that could not be read, and a conventional NIPT's plasma without a result, hold the
  sign-out at gate 5.
- Every embryo of a PGT record counts, those of earlier cycles too. One reason acknowledges them all
  with the other findings: an embryo without a conclusion never blocks the sign-out.

The gate's message says in one line what the check for ClinVar pathogenic variants read (the release,
the stars and the genes) and how many variants it left out, by reason, also when it names none beside
the other findings.

The 409 lists each finding in `unreviewed_findings` (kind, key, gene, reasons, for a repeat or
Paraphase finding each abnormal member's sample and status, with `near_boundary` for a repeat, for
a conventional NIPT's target the plasma and the verdict, for a PGT embryo its combined call and its
`conclusion`, so that the signer sees what was concluded, why and by whom, and for a ClinVar pathogenic
variant what the check found of it in `known_pathogenic`), as the record freezes it. The sign-out dialog lists them before the reason, each with a link that opens
its review in a new tab (`UnfinishedReviewList.tsx`).

### An acknowledgement covers the concerns its dialog showed

Each 409 of gates 4 to 8 carries `concerns_fingerprint`: a SHA-256 over the canonical JSON (sorted
keys) of the gate and its concerns as the 409 lists them, each list sorted (`concerns_fingerprint`
in `signout_gates.py`). It holds no time and nothing that changes while the concerns do
not, so the same concerns give the same fingerprint. The dialog sends it back with the
acknowledgement.

| Gate | Concerns | Sent back as |
| --- | --- | --- |
| Evidence drift | `drifted`, `structural_drifted`, `finding_drifted` | `drift_concerns_fingerprint` |
| Sample QC | its five groups (gate 5) | `qc_concerns_fingerprint` |
| Incomplete import | `import_incomplete` and `import_unfinished`, each without its `at` (the message names the time; the jobs and datasets say which failure it is) | `import_incomplete_concerns_fingerprint` |
| Package folder | `package_source_changes`: each change that gates (one per analysis), without `detected_at` (a change found again, as it was, is the same concern; a change the sign-out's own check found has none) | `package_source_change_concerns_fingerprint` |
| Unfinished reviews | `unreviewed_findings` | `unreviewed_findings_concerns_fingerprint` |
| PGT indications (gate 3) | `indications` and `conclusions`, as listed | `indications_confirmation_fingerprint` |

The sign-out reads the gate again and compares the fingerprint it was sent with:

- the fingerprint of the concerns now: the acknowledgement covers them;
- another (a concern arose, went or changed after the dialog listed them): 409 again, with the
  concerns as they are now, their fingerprint and `concerns_changed: true`, and nothing written (no
  signed record, no audit event). The dialog lists them again, says why, and takes a fresh reason,
  sent with the new fingerprint;
- none: 422. The SPA, the only client, always sends the fingerprint its dialog was given. A value
  that is not a SHA-256 in lower-case hex fails the request's own validation (422).

A gate without a concern needs no fingerprint, and an acknowledgement of concerns that went
meanwhile acknowledges nothing. The gates are read in order, so a change at an earlier gate is
refused there first; the acknowledgements already given travel on to the next attempt. The
sign-out's audit event records the fingerprint each acknowledgement and the confirmation carried
(the six fields above; None for a gate without concerns). The snapshot freezes the concerns themselves (the drift
sections, `sample_qc`, the import state, `package_source_changes`) and the audit event the Sample-QC
groups, so each fingerprint can be recomputed from the record. The snapshot holds no fingerprint:
the concerns it freezes are those the sign-out checked the fingerprint against.

**A lookup that fails** while the snapshot is built is frozen as an explicit marker, never an empty
value: missing QC cut-offs as `sequencing_qc.unavailable`; a failed lookup of a reference module as
module version `unavailable`. The audit event lists these as `not_captured`, and the report page
names them.

### The outcome

Once every gate lets the sign-out through, the signer says what the analysis concludes
(REQ-TRACE-031; `signout_outcome.py`; the owner's decision). It is the analytical
outcome; the medical conclusion is made in the EPD.

- **Four outcomes, in the words of the application.**

| Code | Diagnostic analysis | Carrier screen | Monogenic NIPT |
| --- | --- | --- | --- |
| `finding` | Reportable finding | Increased risk for the couple | Reportable finding in the fetus |
| `uncertain` | Only uncertain findings | Uncertain risk for the couple | Only uncertain findings in the fetus |
| `no_finding` | No reportable finding | No increased risk found for the couple | No reportable finding in the fetus |
| `inconclusive` | Inconclusive | Inconclusive | Inconclusive |

- **Not asked for a PGT and a conventional NIPT.** Their record holds a result per embryo and per
  target. An outcome sent for one is a 422, and the record holds null. The analysis signed out decides,
  also when its record holds embryo calls or targets no analysis of the family is of; in a family
  without an analysis, the results its record holds decide.
- **Never proposed.** A sign-out without an outcome gets a 409 (`gate: "outcome"`) with what is on
  the report (`reported`: the small variants, SVs and CNVs, repeat loci and Paraphase regions with
  the Report tag, each with its class) and the four `options`. The dialog (`OutcomeDialog.tsx`)
  shows them with nothing chosen.
- **An outcome that does not fit is never refused.** Each option names in `contradicted_by` what does
  not fit it, and the dialog shows that once the option is chosen and asks for a reason:
  - *finding* and *uncertain*, while nothing is on the report;
  - *no finding*, while something is on the report, each named;
  - *uncertain*, while a class 4 or 5 variant, a repeat locus reviewed as *Pathogenic expansion* or a
    Paraphase region reviewed as *Affected* is on the report, each named. Not in a carrier screen: one
    partner's class 5 variant beside an uncertain one of the other is an uncertain risk;
  - *no finding* and *uncertain*, while a class 4 or 5 variant (`unreported_pathogenic`), a repeat
    locus reviewed as *Pathogenic expansion* or a Paraphase region reviewed as *Affected* is not on
    the report, each named, or while the class 4 and 5 variants could not be read. In a carrier screen
    also a locus reviewed as *Premutation* (*FMR1*, X-linked) or a region reviewed as *Carrier*: the
    review of a region does not say whether one partner carries it or both;
  - in a carrier screen, *no finding* and *uncertain*, while the record's `carrier_couple` lists a gene
    under *At risk* (each named, the report or not), or could not be read. A gene under *To assess*
    asks nothing here: the signed version lists it.
- **The reason.** *Inconclusive* always takes one, an outcome that does not fit too (1 to 2,000
  characters; 422 without it). An outcome that fits takes none: the record holds no free-text
  conclusion. In a carrier screen no reason is asked for a class 4 or 5 variant that one partner only
  carries, X-linked ones aside.
- **The report the dialog showed.** The request sends `outcome` back with the 409's
  `concerns_fingerprint`, as an acknowledgement does. When the report changed meanwhile the 409 comes
  again with the report as it is now and `concerns_changed: true`, nothing is written, and the dialog
  starts with nothing chosen.
- **Frozen.** The snapshot holds `outcome` (the code, the label shown, `contradicted_by` and the
  reason), and so does the audit event of the sign-out, whose summary names it. It belongs to the
  sign-out, not to the report's content, so the sign-out check does not compare it. It is never
  edited: another outcome is a new signed version with its reason (below).

### Signing an analysis out again

A signed version is never changed: signing its analysis out again makes a new version that amends it
(REQ-TRACE-028; `signout_amendment.py`; the owner's decision of 2026-12-22). The clinical report in
the EPD may quote the version before by its report code, so the new version says why there is
another.

- **Asked last.** Once the outcome is chosen, an analysis with a signed version gets
  a 409 (`gate: "amendment"`) that names its latest one in `amends`: the version, its report code,
  signer and time. Of a family of several analyses only the versions of the analysis signed out
  count; the first sign-out of an analysis asks nothing.
- **Category and reason.** The dialog (`AmendmentDialog.tsx`) sends `amendment` back: the `version`
  it amends, a `category` and a `reason` of 1 to 2,000 characters, both required. The categories are
  `correction` (the signed version holds an error), `reclassification` (a finding is classified
  otherwise), `new_data` (data were added, or imported again), `changed_question` (the request, the
  phenotype or an indication changed) and `other` (the reason says it).
- **The version the dialog named.** When another version of the analysis was signed meanwhile, the
  409 comes again with that version and `changed: true`, and nothing is written. The dialog keeps
  what was typed and asks to confirm it. An amendment given for an analysis without a signed version
  is a 422.
- **Frozen.** The snapshot holds `amendment` (the version it amends with its report code, the
  category and the reason; null for the analysis's first version), and so does the audit event of
  the sign-out. It belongs to the sign-out, not to the report's content, so the sign-out check does
  not compare it.

### Handing an analysis over for sign-out

An analyst whose analysis is ready submits it for sign-out on its live report (or its NIPT report),
and a supervisor signs it out there or sends it back (`services/signout_submissions.py`,
`SignoutHandover.tsx`). Submitting is optional (the owner's decision of 2026-12-22): the sign-out
neither needs nor reads a submission.

- **The preview.** Before submitting, the analyst reads each gate the sign-out would have its signer
  acknowledge now, with the checks behind it and each finding whose review is not finished. It is the sign-out's own gates over the same report
  (`read_signable_report`, `build_signout_gate_context`), so what no acknowledgement lets through
  (an assembly out of scope, data being written, an unread relative, an incomplete PGT indication)
  refuses the submission too. It acknowledges nothing: it carries no fingerprint, and the sign-out
  evaluates every gate again.
- **Changed since submitted.** A submission stays in the queue when the analysis changes, marked with
  when it last did: the latest event on the family's clinical audit trail since the submission, of
  that analysis or of no analysis; of any, when the family held no analysis when it was submitted. A
  change of the case's status, assignee or reviewer, a sign-out
  and the hand-over's own events do not count; another purpose of the family does, as the signed
  record states it. The submission's time is taken before its report is
  read, so a change made meanwhile counts.
- **Sent back.** A return needs the right to sign out and a reason, and an analysis that waits. The
  report and the queue show who sent it back, when and why until it is submitted again or signed out.
- **On the trail.** Each submission (`signout_submitted`, with the concerns shown) and each return
  (`signout_returned`, with the reason) is a clinical audit event, written in the same transaction.
- **By mail.** A submission is told to the family's reviewer (*Reviewed by*), a return to who
  submitted the analysis, unless they did it themselves. The mail names the family, the analysis, who
  did it and when, and never the reason (`services/signout_submission_mail.py`).

The queue (`/sign-out-queue`, *Sign-out queue* in the menu) lists what waits and what was sent back in
the families of the user's projects, the longest waiting first. It holds the concerns as they were
submitted and evaluates none.

### Endpoints

| Endpoint | Returns |
| --- | --- |
| `GET /families/{family_id}/report/sign-outs` | the list of signed versions, each with its `report_code`, its `outcome` and the analysis it closes (`analysis_type`); `latest`, the family's newest version, and `latest_per_analysis`, the newest of each analysis signed out; and `submissions`, each analysis handed over for sign-out and not signed since |
| `GET /families/{family_id}/report/sign-outs/{version}` | one signed version, with its `analysis_type`, `report_code`, `verified` (its content hash recomputed on read) and `not_captured` (what its record could not capture) |
| `GET /families/{family_id}/report/sign-out-check?analysis_type=…` | whether the report of that analysis (named as for a sign-out) as it would be signed now matches the analysis's latest version: `analysis_type`, `matches`, `changed_sections`, `changed_indications` (the positions of the indications whose PGT embryo calls changed), `changed_copy_number` (whether the embryos' gains and losses beside them did), `changed_conclusions` (whether an analyst's conclusion of an embryo did; one whose results moved is not a change of the conclusion), `not_captured` |
| `GET /families/{family_id}/report/sign-out-preview?analysis_type=…` | each gate a sign-out of that analysis would have its signer acknowledge now (`concerns`) |
| `POST /families/{family_id}/report/submission` | nothing (204): the analysis waits for sign-out |
| `POST /families/{family_id}/report/submission/return` | nothing (204): the analysis is sent back with `reason` |
| `GET /sign-out-queue` | the analyses submitted for sign-out in the caller's projects, sent back or not |
| `GET /report-codes/{code}` | the family, version and outcome of the signed record a report code names (*The report code*) |
| `GET /projects/{project_id}/clinvar-reanalysis` | the project's signed analyses with a small variant CoGA's current ClinVar release classifies otherwise than the signed version saw (*ClinVar reclassifications since sign-out*) |
| `GET /projects/{project_id}/clinvar-new-pathogenic` | the project's signed analyses with an allele ClinVar classifies (likely) pathogenic since their sign-out, carried and not reviewed (*Newly pathogenic, not reviewed*) |
| `GET /projects/{project_id}/new-gene-candidates?offset=…` | a batch of the project's signed analyses searched for variants in genes linked to a disease since their sign-out (*In genes linked to a disease since*) |

### The report code

The EPD report quotes the signed record by its report code (`services/report_code.py`). The code
is made from fields of the record that never change, so no column holds it:

```
FFFFFF-V-HHHC        e.g. 7KQM2X-2-4PHT
```

- `FFFFFF`: six symbols from the SHA-256 of the family identifier, the same in every version of
  the family's record, so an amendment's code starts like the code of the record it amends;
- `V`: the version, in decimal;
- `HHH`: three symbols from the first 15 bits of the record's content hash, tying the code to the
  content that was signed;
- `C`: a check symbol over all the others, by the Damm algorithm over GF(32) (the operation
  `x * y = 2x + y`, modulo `x^5 + x^2 + 1`). It detects every single mistyped symbol and every
  swap of two neighbouring symbols, so a code copied wrong is refused rather than finding
  another record.

The symbols are Crockford's base 32: the digits and the capitals without I, L, O and U. A code is
read back in any case, with or without hyphens or with spaces, an I or L as 1 and an O as 0. It
is 13 characters for versions 1 to 9, and at most 16 up to version 9999.

**Unique.** Every sign-out holds one lock (`report-code`) from making its code to its commit, and
looks the code up among earlier records. A sign-out whose code another record already has is
signed again a microsecond later: the new time changes its content hash, and so its code. The
lookup includes a deleted family's records, and versions are numbered per family ID (*Sign-out*),
so a family made again under its ID never repeats the deleted family's codes either: their
versions differ. The code is in the sign-out's clinical audit event (its summary and
`after.report_code`) and in every sign-out the API returns.

**Finding a record.** `GET /report-codes/{code}` answers with the family, version, signer, time,
outcome and content hash of the record the code names, and in `superseded_by` the latest signed version
of its analysis when that is a later one. A string that is not a report code (a letter a
code never holds, too short, a version that is not a number, or a check symbol that does not
match) gets 422 `report_code_invalid`, saying why; this is read from the string alone. A
well-formed code no record has, one whose record's family is outside the caller's projects, and
one whose family has been deleted all get the same 404 (*No signed record has this report
code.*). So a code tells nobody whether a record exists outside their projects; only the
request's audit row names the hidden family (REQ-SEC-001). The candidates are read by the code's
version and the content-hash prefix its hash symbols spell, as bound parameters. In the interface
the lookup is *Report codes* in the main menu (`/report-codes`, and `/report-codes/<code>` as a
link from the EPD); it shows the record's family, version, outcome with its reason, signer and
content hash, and opens the signed version. A superseded version says so above its outcome, with a link
to the latest.

### ClinVar reclassifications since sign-out

A signed version never changes; CoGA's ClinVar release, the one ClinVar of a small variant, does
(loaded weekly).
`GET /projects/{project_id}/clinvar-reanalysis` (`services/clinvar_reanalysis.py`) lists the
project's signed analyses with a small variant that the current release classifies otherwise
than the signed version saw (the owner's decision B10). It reads each family analysis of the
project in its latest signed version (the newest version of each `analysis_type`), and in it:

- each variant its record reports, at the ClinVar value the signed version saw: the
  value its drift section names where the classification had drifted or been noted at sign-out
  (`clinvar_coga_to`), else the value frozen with its classification
  (`evidence_snapshot.clinvar_coga`). A reported variant without frozen evidence has nothing to
  compare, and is left out;
- each variant the analysis's review classifies and its record does not report, at the value
  the signed version saw, read the same way. The review is the one the analysis reads, its own
  else the shared one (`effective_reviews`), picked among all the variant's reviews as the drift
  check picks it: an own review without an ACMG classification hides the shared one. A review
  whose classification was frozen after the sign-out (`captured_at`) is not the signed
  version's, and is left out: the next sign-out checks it.

A variant is listed when the assembly's current release gives an ALT another classification,
read by its terms as the drift check reads it (`clinvar_coga_move`): a classification where
there was none, and none where there was one, count. Another review status or other stars of
the same classification is not listed (B5). Each variant is looked up by the locus its ID
spells (`locus_of_variant_id`), all of an assembly's in one query. An assembly without a release
lists nothing; the answer names each assembly's release (`releases`, `null` for none). Each item
names the family, the analysis, the signed version with its time and report code, the variant,
whether its record reports it, its class, and each ALT's value frozen and now.

The list is read only: CoGA changes nothing of the analysis, and a re-analysis is a new
sign-out. Who follows the list up, and how, is the laboratory's procedure; no mail goes out. A
project outside the caller's answers 404, as an unknown one does. In the interface it is
*Re-analysis signals* in the main menu (`/reanalysis?project=<id>`), each item
linked to its signed version.

### Newly pathogenic, not reviewed

The list above follows the variants an analysis reviewed. A variant nobody reviewed, because
ClinVar said nothing of it then, is found by
`GET /projects/{project_id}/clinvar-new-pathogenic` (`services/clinvar_new_pathogenic.py`; the
owner's decision of 2026-12-22). It reads the same signed analyses, each in its latest signed
version (`services/signed_analyses.py`), and lists an allele for one when:

- the assembly's current ClinVar release classifies it (likely) pathogenic with at least two
  stars, and has done so only since a release newer than the one the version was signed with. CoGA
  stores with each allele the release since which every release it loaded classifies it so
  (`pathogenic_since`, [database.md](database.md)). A version signed without a ClinVar release saw
  none, so every such allele is new to it. An allele that was pathogenic already at the sign-out and
  only gained stars since is not listed;
- the analysis's own callsets hold it, imputed ones left out, and an affected member of the signed
  record carries that ALT; any member, where none is affected (a carrier screening);
- the record does not report the variant and the review the analysis reads holds no
  classification of it, whichever way a callset writes the variant. Classifying it, also after the
  sign-out, takes it off the list.

An allele in a gene (ClinVar's, else the annotation's) of the gene panels the version froze is an
item. The others are only counted, per analysis (`off_panel`). Every gene counts for a version
signed without a panel, and for one of whose panel versions CoGA holds no longer
(`gene_panel_versions`). Each item names the family, the analysis, the signed version with its
report code and ClinVar release, the variant, its genes, its carriers with their genotypes, the
filters its call failed, its ClinVar now and since which release it is pathogenic.

`recessive_carrier` marks an item whose carriers hold one heterozygous copy in genes curated for
autosomal recessive disease only (GenCC, ClinGen), with no other item and no reviewed variant of
the analysis in the gene; the page lists them apart. In an analysis without an affected member (a
carrier screening) a variant two people carry is not marked, as a couple's child can inherit it from
both. A second variant nobody reviewed is not looked for. The list is read only and follows the same procedure as the one above.

### In genes linked to a disease since

An analysis's filters find a variant only in a gene known for a disease at that time.
`GET /projects/{project_id}/new-gene-candidates` (`services/new_gene_candidates.py`; the owner's
decisions of 2026-12-22) looks for the variants of the same signed analyses in genes linked to a
disease since:

- **The genes.** CoGA's Mendeliome holds every gene Monarch links to a Mendelian disease, and
  `gene_panel_versions` keeps each of its versions. The current one is compared with the one that
  was current at the sign-out, whatever panel the analysis was signed with; an analysis signed
  before the first version is compared with that one. A gene the earlier version held
  under any of its names is not new, so a renamed gene is not one
  ([data-import.md](data-import.md#gene-names)).
- **The analyses.** Rare-disease analyses with an affected member. A NIPT and a PGT analysis answer
  another question.
- **The search.** The family search itself, on those genes, at the cut-offs of the small-variant
  page's *Phenotype priority* preset, in the pedigree as it is now. The variant must meet them on a
  transcript of the newly linked gene, not of a gene that overlaps it; one that the ClinVar
  pathogenic override alone keeps meets them on none, and counts on each gene it is annotated with.
- **The inheritance.** The variant fits a mode the gene is curated with (GenCC, ClinGen), as the
  ranking reads the modes: one copy no unaffected member carries for a dominant gene, both copies or
  a compound-heterozygous pair for a recessive one, and for an X-linked gene either of these or a
  hemizygous copy in an affected male. A gene without a curated mode is met by any of them. A pair
  is also one with an SV that counts as a second hit
  ([snv-sv-compound-het.md](snv-sv-compound-het.md)); `svs_not_read` names the families whose SVs
  could not be read.
- **The review.** A variant the record reports is left out, and so is one whose review, or whose
  pair's, holds a class or a tag in the analysis. Tagging a candidate *Excluded*, with a note, is
  how it is dismissed.

Each item names the family, the analysis, the signed version with its report code, the gene, the
variant with its consequence, the modes it fits and the affected carriers with their genotypes;
`genes` gives each gene's diseases and curated inheritance, and `mendeliome` the version and the
Monarch release compared with. A search costs a few reads per analysis, so one request searches 20
of them (`analyses` says how many there are, `next` where the following batch starts), and the page
asks for the next batch until it has them all, saying how far it is. The list is read only and
follows the same procedure as the two above.

## The report page and the signed record

`/families/{family_id}/report` has two views. A signed-out family opens on its latest signed
version (of a family that holds several analyses, the latest of the analyses the page signs out);
one never signed out opens on the live report. Both views download the frozen record as JSON.

### The signed version

`?version=N` is rendered from the snapshot that `GET …/report/sign-outs/{version}` returns, and from
nothing else (`frontend/src/pages/families/signedReportRecord.ts` reads it, a reported variant's
frozen evidence through `signedSmallVariantEvidence.ts`, which also words it;
`signedVariantDescriptions.ts` words the reported variants' descriptions, `signedDriftWording.ts`
what moved in their evidence, `signedQcWording.ts` the QC, `signedReferenceWording.ts` the
versions, panels, catalogues and reference releases, `signedCoverageWording.ts` the coverage
tracks, `signedRepeatWording.ts` the repeat calls, whose status and reading `RepeatCallStatus.tsx`
shows as the repeat page does, `signedParaphaseWording.ts` the Paraphase calls,
`signedFindingWording.ts` the findings of either whose review is not finished,
`signedNiptWording.ts` a NIPT family's NIPT results and `signedPgtWording.ts` the PGT embryo
results). It shows:

- of a NIPT, first of all, whether its pregnancy lay within the validated population, with each fact as
  it was at sign-out;
- the outcome in the words the signer chose, with what did not fit it (*Signed although: …*)
  and the reason; a PGT and a conventional NIPT have none;
- the version, signer, time, **report code**, content hash, `verified` and the frozen build, and the
  sentence that says what the record is;
- the analysis the record closes, in its title (*Clinical report — signed version 2 of the
  conventional NIPT*) and, where the family's versions close more than one analysis, beside each
  version in the versions list. Its *latest* and its check are that analysis's;
- each reported variant's description as reviewed, classification, accepted criteria, evidence
  snapshot, tags and note; the reported SVs with their description and ClinGen CNV scoring;
- *Class 4 and 5 variants not on the report*: each with its class, *none*, or that they could not be
  read; in a carrier screen also how many are not listed;
- *Marked searches*: each search marked for the analysis in the words of its filters, with what it
  returned, what it read and whether the family changed after it was marked; or that none was marked;
- *Requested gene panels*, of a rare-disease analysis and a carrier screen: each panel with its version,
  source and who requested it, the marked searches that read it or that none does, the genes not read,
  those not fully assessed and those without coordinates; or that no panel was requested;
- *ClinVar pathogenic variants*, of a rare-disease analysis: the release, the stars and the genes the
  check read; each variant with its carriers, its ClinVar, a possible second hit, its place on the ACMG
  SF list and whether it was reviewed; and how many were left out, by reason. Or that the check could
  not be made;
- in a carrier screen, what the partners carry together (*Carrier couple*), in the layout of its page
  and without links: the panel version, what was not read, the groups and the criteria;
- in a PGT family, the embryo results (*PGT embryo results*). First what the analyst concluded of each
  embryo (*Conclusions*), a row per embryo: the genetic result at each indication, with CoGA's call where
  the two differ, the chromosomes, the note and by whom, beside who signed, also when that is the same
  person; an embryo without a conclusion says so, and one made of an earlier result does not stand in those
  columns: it is told beside CoGA's combined call in the record; *No abnormality seen* with the limits it was
  read under, by embryo where CoGA had no copy-number calls. Then the embryo calls: the ROI, the inheritance model, what the
  indication states of a donor, its causal variants, with the sentence that CoGA gives no genotype of an embryo
  there, each member's statuses and carrier test and whose tests the calls rest on, the disease haplotype with the members it was read from, relatives who
  contradict each other, and per embryo its call, what one side alone tells of it, the homologs it carries at the ROI as the track names
  them (P1, P2, M1, M2), its warnings, its QC at the ROI, that QC's verdict and the thresholds it was
  checked against, the PGT pipeline's own reading of the parent's haplotypes, and the haplotype file
  read; then each embryo's calls read together (*Combined (indications only)*) and its gains and losses
  of more than 10 Mb with the limits they were called with (*Copy number*), or that these could not be
  read;
- in a monogenic NIPT family, its NIPT results (*NIPT results*): the fetal fraction and the quality
  checks with their verdicts; the coverage; without a per-target table, the coverage check's notes
  on each coverage track it did not read as depth, word for word, with what the check ran for
  (*Coverage tracks not read as depth: … The coverage check ran without a gene or panel, over the
  family’s region of interest …*); the funnel and the categories; each reported variant as the NIPT
  analysis classified it; the recessive fetal status; and what the analysis ran with. No other
  family's record shows or mentions PGT or NIPT results;
- in a conventional NIPT family, its results (*Conventional NIPT results*): per maternal plasma the
  verdict of chromosomes 21, 18 and 13, the sex chromosomes and the segmental CNVs, then every other
  autosome that is not low risk and a line for the rest, each target the record does not mark
  `claimed` named *outside the validated claim*, and the claim stated; under each target its
  assessment (*none* where one was asked for and is not there); the fetal fractions, fetal sex and
  sex-chromosome call; the findings; the bounds, each QA's or provisional, with a note when any was
  provisional; and the inputs (the QC file and its digest, the segments read and their digest, and
  the files they were loaded from);
- the gene panels applied; the repeat expansions; the Paraphase results; the coverage tracks
  (*Coverage tracks*: per sample and caller, what the track held, read depth, a log2 ratio or
  unknown, and the file it was loaded from, from where and when); per analysis, the delivered
  package and its corrections (*Package intake*: the analysis, the run, the package file and the
  revision imported, and each correction with what it changed, a change the pipeline used marked,
  why, by whom and when); and the reference-data releases;
- the drift, Sample QC, sequencing QC and import state, with the acknowledgements; beside a pair's
  kinship the PGT pipeline's own (`pipeline_kinship`, REQ-QC-009) with a note where the two differ in
  degree; the sequencing QC per analysis the record holds, named when it holds several, with the profiles its cut-offs
  came from (*judged against the cut-offs of Short-read WGS, else Default, each warning and error
  cut-off on its own*);
- in the footer, with the report code, the frozen modules and beside them the reference-data
  releases and the coverage tracks (*Coverage tracks as signed: S1 coverage BED (package) — read
  depth; S1 WisecondorX (package) — log2 ratio; …*);
- `not_captured`.

**The class.** The classification shown is the class the record froze as shown (`class_shown`),
*Not classified* when it is null. Where the ACMG classification, or an SV's CNV scoring, holds
another class, that is shown beside it as the score, with its points (*VUS - class 3 (ACMG score:
Likely pathogenic - class 4 · 8 pts)*, *Not classified (CNV score: Pathogenic - class 5 · +1.00
pts)*), and the classification motivation names the class the criteria score apart from the class
shown (*The ACMG/AMP criteria PVS1 score this variant Likely pathogenic - class 4; it is classified
as VUS - class 3.*). The sign-out check compares the class shown: a class changed since signing
reads as a change, and so does a small variant's text changed alone (*VUS* beside the tag of class 4
rewritten as *Likely benign*).

**Repeat counts.** Each count near a boundary is marked beside its call (*⚠ Near a boundary: 53 is
within 3 repeats of 55 (Premutation)*); a count QA's correction changed shows TRGT's own in brackets
(*18 (TRGT 19)*); each locus shows its count correction (*TRGT’s count −1*, or none), with the
reason, by whom and when. Where a record holds a correction, one sentence says what the bracketed
count is. After the calls, *Alleles* gives what each count rests on (*PROBAND 40: 120 bp (117–126),
12 reads, purity 98 %, methylation 42 %*).

**A child's repeat alleles and the parents.** The repeat page, the reported findings and every call of
the signed record say it in the same words (`frontend/src/lib/repeatParents.ts`): which parent an
allele from the grey zone on is from (*82: from the mother (82 in her)*, *300: changed from the
mother’s 82*), what does not fit (*40: in neither parent*), and what cannot be told (*40: parent not
told; the mother shows one length (9)*). Nothing is said where all alleles are normal and fit. The
signed record also gives each allele's parent under *Alleles*, and says at how many loci each child's
alleles fitted, with the loci that did not. What a remark leaves open is its hover on the page and a
line of its own on the report, which prints.

**Evidence.** Under *Evidence drift at sign-out* a signed version lists the SV/CNV classifications
whose evidence had moved at sign-out with the small variants', and says when its record holds no
SV/CNV drift check. A small variant's entry names the frozen values that had moved, with the values
(*REVEL 0.412 → 0.951*, *LoF LC → HC*, *gnomAD missense Z 2.95 → 3.52*); a drift entry the check
recomputes holds the values as they are now (`evidence_to`). A moved ClinVar value is named with
its review status and release on each side; the `noted` entries are listed apart (*Noted, not
counted*). Under *Evidence when classified*, each reported small variant shows its ClinVar value
per ALT with its release, and the consequence, frequencies and in-silico scores its snapshot froze
from the primary transcript, and in a sentence of its own a missense variant's gene missense Z with
where PP2 read it (*From its gene's profile: gnomAD missense Z 3.52.*, *From the VCF's MISSENSE_Z,
as its gene's profile held none: …*, or *Neither its gene's profile nor the VCF held a gnomAD
missense Z.*). A group the snapshot did not freeze is left out. A reported SV or CNV shows there what
ClinGen's dosage curation said of it, in the words of the dialog, with what marked no row or could not be
read and the releases (`cnvDosageNotes.ts`). Under the criteria its class rests on stand those CoGA
suggested and the analyst did not apply (*Suggested by CoGA, not applied*).

**What it amends.** A version that amends an earlier one says so under its report code, with that
version, its report code, the category and the reason (*Amends signed version 1 (report code …) —
Reclassification: …*), on screen and on paper.

**What changed since an earlier version** (REQ-TRACE-028; `SignedVersionChanges.tsx`,
`signedRecordComparison.ts`). A version with earlier ones of the same analysis lists what it holds
otherwise than the one before it, or than any earlier one the reader picks. Both sides are read from
the two frozen records alone; no live data enter it.

- First the outcome, when it differs: each side's words with its reason.
- Each reported small variant and SV or CNV, and each repeat or Paraphase review, that one of the two
  records holds alone (*Added*, *No longer in the record*, with its class), or that both hold
  differently (*Changed*), with each changed part before and after: the class shown, the condition,
  the criteria that score it with their points, the compound-het pair, the tags, the note, and who
  classified it and when. A part whose words read the same, or that has none (the frozen evidence),
  is still named as changed.
- Every other section of the report's content that differs, compared and named as the sign-out check
  does; of the PGT embryo results also the indications, and whether the copy number or a conclusion does.
- What else a sign-out adds is not compared: its signer and time, its acknowledgements, the build
  and the amendment.
- When the stored earlier record fails its content hash, the list says it cannot be relied on.

The list is no part of the signed record, so it is not printed.

**What it cannot show, it says:**

- A section frozen as unavailable shows as not captured, with its reason, never as empty. A record
  the detail endpoint cannot serve as `ReportSnapshot` is not rendered at all: the page says the
  record cannot be read here and offers the download, which holds it as stored.
- A record without `carrier_couple`, `pgt_analysis`, `nipt` or `cnipt` is another application's
  family's: it shows no carrier couple, PGT, NIPT or conventional NIPT section. The record of a NIPT or
  a PGT holds no `requested_panels` and shows no such section.
- A repeat or Paraphase section without a call names whose calls it holds: those of the analysis
  the record closes (*The short-read WGS had no repeat-expansion calls.*), or, for a family that
  holds no analysis, its samples'. Another analysis's calls are in that analysis's record (*One
  sign-out per analysis*).
- What no snapshot holds is said on the page: the population frequencies and in silico predictions
  the live report shows, the segregation, the gene and phenotype context, the audit trail and the
  pipeline settings.

**Print and check.** Print prints this view, report code included. A printout starts with a notice
when the record fails its content hash, when a later version supersedes it, or when the version
list could not be loaded. On the latest version the page also runs `sign-out-check` and says, on
screen only, whether the family's data has changed since. Straight after a sign-out it says, on
screen only, *Signed out as version N. Report code …: the EPD report refers to this record by it.*

### The live report

`?view=live` draws live data. It is where a case is signed out, and it is never presented as the
signed record.

- Each reported variant shows the class its review shows, as the family page shows it
  (`reportNarrative.ts`, `reportedSmallVariantClass`, `reportedStructuralVariantClass`), with the
  ACMG or CNV score beside it as on the signed version (`ReportClassification.tsx`, which both views
  use).
- Beside the repeat loci and Paraphase regions marked Report, it names those that gave no answer
  (`UnansweredLoci.tsx`, which the repeat and Paraphase pages and the signed version use too), or says
  that the family has no such calls.
- It lists the searches marked for the analysis it signs out, or says that none is (*Marked
  searches*, above), and the gene panels requested for it with what was read of each (*The gene panels
  requested for an analysis*, above).
- It says what a sign-out is (*Signing out is the analytical sign-off in CoGA, which closes and
  freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers
  to the signed record by its report code.*) and names the latest signed version with its report
  code.
- Of a NIPT it says on top whether the pregnancy lies within the validated population (*The pregnancy
  of a NIPT*, above); of a family that holds several analyses, that of the analysis it signs out.
- It checks itself against the latest sign-out (`sign-out-check`): the content matches the signed
  version (it says so, and is still not the signed report); the content changed after sign-out (the
  changed sections are named); or the check could not be made (treat the page as unsigned). Of a
  family that holds several analyses the page shows every analysis's data, and the record holds
  one analysis's: a match is worded of that analysis's data (*The conventional NIPT data on this
  page still match signed version 2, which holds the conventional NIPT data only: the other
  analyses' data this page shows are not part of it.*).
- Its footer names the modules and versions of each analysis the family holds, each analysis's
  own (*Modules & versions (short-read WGS): …*); the pipeline settings show each analysis's run
  parameters with that analysis's tool versions.
- Every printout starts with a notice ("Draft …", "Not the signed report …", "Not verified …", or
  that the sign-out record is loading or could not be loaded). When the clinical audit trail shows
  only its newest events, the notice says that too ("Incomplete — the audit trail lists the 200 most
  recent of its 450 events …").
- While the sign-out record is loading or could not be loaded, sign-out is not offered. After a
  sign-out the page shows the new version.
- Of a family that holds several analyses, it signs out every analysis but the monogenic NIPT,
  which the NIPT report signs out. With several left (short-read and long-read WGS), *Analysis to
  sign out* chooses one. The button names it (*Sign out the conventional NIPT*, *Amend sign-out of
  the conventional NIPT*), and the page checks itself against that analysis's latest version.
- Of such a family it also lists each analysis (*Sign-out of each analysis*): its latest signed
  version with its report code, signer and date, and whether the family's data still match it; for
  the monogenic NIPT, that it is signed out on the NIPT report.

### The NIPT report

A monogenic NIPT family is signed out from the NIPT report too (`FamilyNiptReportPage.tsx`, *Sign
out NIPT analysis*, or *Amend sign-out* once signed), through the same request, gates and
acknowledgement dialogs as the live report (`reportSignOut.tsx`, which both pages use); the NIPT
page offers no sign-out. Its header says whether the pregnancy lies within the validated population. The NIPT report names the latest signed version with its report code, says
whether the family's data still matches it (`sign-out-check`) and links to it; after a sign-out it
opens the new version on the report page. It offers no sign-out outside the validated assembly
scope, nor while the sign-out record is loading or could not be loaded. Of a family that holds
other analyses too, it signs out its pregnancy's monogenic NIPT (`analysis_type: monogenic_nipt:ZW1`,
the pregnancy the page reads), and names and checks that analysis's latest signed version. The NIPT
report is live too: it says so on screen, beside the latest signed version, it names the reviewed
variants an overwrite import changed in its analysis, and every printout starts with the live
report's notice ("Draft …", "Not the signed report …", "Not verified …").

### Adding a section to the signed record

A new section of what the analysis looked at (as the carrier couple, `carrier_couple`, the PGT embryo
calls, `pgt_analysis`, and the NIPT and conventional NIPT results, `nipt` and `cnipt`, are) is added in the five places below. Without
its model the sign-out refuses the record; without its reading or rendering it is missing from the
signed view without a trace.

A section only one application's families hold names that application in its `RecordSection`
(`application="couple"`, `"pgt"`, `"nipt"`, `"cnipt"`, `"pregnancy"` for either NIPT, `"rare_disease"`).
`build_record_sections` builds
it for those families alone, and sets it null in another family's record. The sign-out check
compares it where the record or the family's current data holds it (one side alone is a change),
and skips it where neither does. The signed view renders it only for a record that holds it
(`SignedCoupleSection`, `PgtAnalysisSection`, `isNiptRecord`, `CniptResults`, `SignedPregnancy`,
`SignedKnownPathogenicSection`). A section of data that one of a family's
analyses may hold reads the sign-out's scope (`SignoutScope`, which `build_record_sections` is
given) for what a sign-out of one analysis freezes of it (*One sign-out per analysis*).

1. **Its builder** in `backend/app/services/signed_record_sections.py`, or in a module of its own
   beside it (as `signed_record_variants.py`, `signed_record_known_pathogenic.py`,
   `signed_record_findings.py`, `signed_record_mito.py`, `signed_record_requested_panels.py`,
   `signed_record_nipt.py` and `signed_record_cnipt.py`): an async function that reads what the analysis showed the
   analyst and constructs its model (step 2), deterministic (lists sorted, no clock, no random
   order: the sign-out check compares it right after sign-out, through the JSONB round trip).
   Give it a `RecordSection` (its key, the words that name it, the fixed sentence frozen when it
   cannot be read, and for one application's section its `application`), add it to
   `RECORD_SECTIONS`, give it its field of `RecordSections` and build it in
   `build_record_sections` through `_guarded`; one application's section is set null for every
   other family. It is then frozen and hashed with the record, compared by `sign-out-check`
   (`REPORT_CONTENT_SECTIONS` holds every key of `RECORD_SECTIONS`), and named in `not_captured`
   when it could not be read.
2. **Its model** in `backend/app/schemas/signed_record.py` (the repeat and Paraphase models in
   `signed_record_findings.py`, the QC ones in `signed_record_qc.py`, the mitochondrial ones in
   `signed_record_mito.py`, the NIPT ones in `signed_record_nipt.py`): a strict model of what
   the builder constructs, and its field of `ReportSnapshotBody`
   (`Union[Unavailable, <its model>]`, with `None` for one application's section), which
   `build_report_snapshot` passes from `RecordSections`. Without it the sign-out refuses the
   record. Then `python scripts/generate-api-types.py`, so the frontend's types carry the section,
   and the section in `backend/tests/_signed_record_fixture.py`, which `test_signed_record_schema.py`
   validates and round-trips; a test's fake of a builder returns the model (`built`), and a test
   reads a builder's result as the record stores it (`json_of`).
3. **Its reading** in `frontend/src/pages/families/signedReportRecord.ts`: a field of
   `SignedReport` read through the generated type (`frontend/src/lib/apiSchema.generated.ts`,
   from the model) with `recordSection`, which gives the unavailable and recorded states (an
   application's section is `absent` from another family's record, where it is null); and its
   label in `REPORT_SECTION_LABELS` (`reportContentSections.ts`), which names the check's changed
   sections. The view renders the generated type as it is; a `Signed*` type is added only where
   the record is read into words, a label or an order.
4. **Its rendering** in `SignedFamilyReport.tsx`, or in a component of its own that view renders
   (`SignedMembersSection.tsx`), through `RecordSectionBlock` (`SignedRecordSectionBlock.tsx`),
   which says what a record could not capture.
5. **Its description** here, under *Sign-out* (*What the analysis looked at*), and in the in-app
   reference and handleiding chapter 11, with tests of each (`test_signed_record_sections.py`,
   `signedReportRecord.test.ts`, `FamilyReportPage.test.tsx`).

## Tamper evidence and its limits

- **Append-only tables.** Database triggers refuse UPDATE and DELETE on `audit_log_events`,
  `ui_events`, `clinical_audit_events`, `report_signouts`, `integrity_anchors`,
  `qc_threshold_changes`, `family_structure_versions` and `import_delivery_revisions` (the
  corrections of a delivered package before its import; see [database.md](database.md)). The
  restricted runtime role `coga_app` also lacks those rights, but only once the deployment has
  switched to it ([db-runtime-role-runbook.md](db-runtime-role-runbook.md)). Until then the
  application connects as the table owner, who can disable a trigger.
- **Hash chains.** Each row of `clinical_audit_events`, `report_signouts` and
  `family_structure_versions` carries a `row_hash` over its content and the previous row's hash,
  per family. A deleted, reordered or edited row breaks the chain.
  `GET /admin/integrity/verify?table=…&family_id=…` walks one family's chain and names the first
  bad row; for sign-outs it also recomputes each content hash. `ui_events` and
  `audit_log_events` are append-only without a chain: a UI event is what the browser reports of
  itself, not the device's record of a clinical action.
- **Signed anchors.** `POST /admin/integrity/anchor` records the head of every chain and signs
  that snapshot with the Ed25519 key in `INTEGRITY_ANCHOR_SIGNING_KEY`, which the database does
  not hold. Outside development the backend refuses to start without the key and never writes an
  unsigned anchor. `GET /admin/integrity/anchor/verify` checks the live chains against the latest
  anchor; `GET /admin/integrity/anchor/verify-chain` checks the anchors themselves, and so
  detects an owner who rebuilds or shortens a chain after an anchor was made.

This is tamper-evident against someone who has only the database, between retained anchors. It
is not tamper-proof: someone holding the signing key can forge anchors, and the most recent
anchors can be deleted without trace unless a copy is kept outside the database.

## Known limitations

**The record**

- The outcome is the signer's judgement. CoGA names what on the report, or left off it, does not fit
  the choice. It does not judge whether what is on the report amounts to a finding: a report with
  uncertain variants alone is signed as *Reportable finding* without a reason. Nor does it name what was
  not covered or not searched beside *No reportable finding*: the record's gene coverage and panels
  say that. In a carrier screen `unreported_pathogenic` reads the class 4 and 5 small variants and SVs
  alone: a variant one partner carries is counted there, not named, also when the other partner's change in
  that gene is a VUS, a repeat or a Paraphase result. The record's `carrier_couple` reads them together
  and lists such a gene under *At risk* or *To assess*.
- A marked search says which filters were run and how many variants they returned, never that a
  variant was looked at, nor that the marked searches are all that was searched: an analyst marks by
  hand, and an analysis without a marked search is signed without a question.
- A requested gene panel is what CoGA was told: the EPD's request is not compared with it. A panel found
  unsearched in the record may have been searched without a mark, and the record says which searches read
  a gene, never that its variants were looked at.
- The check for ClinVar pathogenic variants (`known_pathogenic`) reads small variants alone: no SV,
  repeat or Paraphase result is a finding of it, and a repeat or a Paraphase result is not read as a
  second hit. A variant ClinVar holds no classification of, or a conflicting one, is not in it. It
  names what the callset holds: a variant that was not called, or filtered out before the import, is
  not known to it. In a gene without a curated mode of inheritance one copy is named.
- A second hit must be rare among the families CoGA holds, so another family's import can change whether
  one recessive copy is named. The sign-out check, kept per worker, reads that again only once this
  family's data or the reference data change.
- The variant description holds no population frequency or in silico prediction, and the snapshot
  nothing of what is known of the gene (its description, conditions and panels, and the overlap of the
  phenotype with it): a signed version says what its record lacks, and only the live report shows the
  rest, from current data.
- `variant_descriptions` reads the reported variants from the variant lists with the Report-tag
  filter, after the reviews were read (*The reviews are read once*), and keeps those the reviews
  report: a variant whose Report tag is removed while the sign-out runs is frozen among the
  reported variants without its description.
- There is no byte-stable PDF: a signed version is printed from the browser, laid out by the build
  that renders it (named in its footer).
- The gene reference is frozen for the reported variants' genes only: a record without a reported
  variant names no gene-reference release, but for ClinGen's dosage file, which the findings of a
  conventional NIPT name themselves (`cnipt`, above). The gene loci the panel filters read are in the manifest
  (`gene_loci`).
- The clinical CNV knowledgebase states no release of its own. The record names the files a rebuild
  read: the pinned one, ClinGen's recurrent CNV file, by release and SHA-256; the rest (the ClinGen
  dosage curation, ClinVar, the cytobands, Orphanet and a DECIPHER map, as they were that day) by
  file name and SHA-256.
- The manifest's platform layer covers the assembly, the gene loci and gene names, ClinVar (CoGA),
  Monarch and HPO. The releases of the gene reference, PanelApp and the clinical CNVs are frozen beside it
  (`reference_data`, `gene_panels`), not in it, so `GET …/annotation-manifest` and the live
  report's footer do not show them; `reference_data` names CoGA's ClinVar release too.
- A panel version is recorded the first time a search of an analysis applies it, not at each search;
  one applied in the variant explorer, which searches across families, for no family.
- A repeat-expansion call's and a Paraphase result's status is frozen as CoGA classifies it at
  sign-out, from the catalogue loaded then. The repeat page and the genome tracks classify a call
  alike, against the current catalogue (*TRGT repeat catalogue*, [data-import.md](data-import.md)).
- `coverage_tracks` names each coverage track of the members as their records list it, not the
  chromosomes a depth check read: the mtDNA coverage reads a track only where it has rows on chrM,
  the NIPT coverage check its targets' chromosomes, and a sample with two read-depth tracks is read
  from its coverage BED. For the mtDNA, `mitochondrial` names the source of the depth it judged.
- An analysis's sequencing QC is judged with each warning and error cut-off on its own: each comes
  from the analysis's own profile, else from the profile the family names, else from the default
  profile ([database.md](database.md), *Sequencing-QC limits*). So a cut-off QA set on the family's
  or the default profile still judges an analysis whose own profile sets none for that bound (a
  warning set alone in the analysis's profile keeps the default's error cut-off), and a short-read
  and a long-read analysis of one family can be judged by the same cut-off. The record names the
  profile each bound came from.

**Sign-out and the EPD**

- A supervisor of the family's project, and any superuser or admin, can sign out; an analyst, a
  viewer and a reader cannot (TF-06 H15). CoGA checks the role, not which supervisors the
  laboratory has authorised: an administrator gives the role.
- CoGA does not see the clinical report in the EPD. Nothing in CoGA checks that the report refers
  to a signed version, which one, or that it says what that version holds; whoever drafts the
  report writes the reference into it. The report code makes that reference short and refuses a
  mistyped one, and `GET /report-codes/{code}` finds the version it names, but CoGA does not see
  where a code is quoted.

**Anchors and the runtime role**

- Anchors are made by hand: nothing in the code, CI or Terraform calls
  `POST /admin/integrity/anchor` on a schedule.
- Exporting each anchor to a store outside the database is not implemented (the `export_anchor`
  hook does nothing), so deleting the latest anchors is not detected.
- Verification trusts only the configured signing key. After a key rotation, anchors signed with
  the old key report `unknown_key`; keep the old public key for audits.
- `coga_app` keeps INSERT on the chained tables, so it could append a forged but self-consistent
  row; it cannot rewrite or delete existing ones.

**PGT**

- Three QC measures gate an embryo call; the others only warn. The QC is counted over the ROI and
  1 Mb on each side, each flank apart (left and right of the ROI); the ROI's own sites count on
  neither.
  - **Gate: both homologs.** An embryo whose markers there, on a parental side the call reads, mix
    both of that parent's homologs (a discordance above 10 % over at least 20 markers,
    `mixed_homolog_sides` in `services/pgt_embryo_qc.py`) is not called: it reads as uninformative,
    whatever its blocks say (the owner's decision of 2026-10-30). This is a safety net, not an
    aneuploidy check: two copies of one homolog leave the markers in agreement, and a trisomy away
    from the ROI is not looked at.
  - **Gate: markers off the block.** An embryo whose markers within 250 kb of the ROI, on a
    parental side the call reads, disagree with its block there (more than 10 % of at least 20
    markers off it, `off_block_sides`) is not called either (the owner's decision of 2026-12-18):
    its block may name the wrong homolog at the ROI. With one known parent at least the nearest 20 are
    read (`markers_near`, the owner's decision of 2026-12-25), since a sparse file shows only
    further out that the block reads through a crossover or a switch in that parent's phase; on chrX
    those on the ROI's own side of a PAR's edge alone. A parent without a phased genotype there counts
    as not known (`one_known_parent`).
  - **Gate: no markers.** An embryo without a single marker at the ROI or its flanks, on a parental
    side the call reads, is not called (`sides_without_markers`): the other gates have nothing to
    judge there. On a father's one X, which no marker can show, his daughter's informative sites
    count instead. Nor is an embryo called whose QC was not counted.
  - **Gate: the members the disease haplotype is read from.** Each child it is read from is held to these gates
    (`pgt_analysis._gated_members`): on the side where it is read from them, and under a dominant model on each
    side where they show a homolog (`pgt_disease_haplotype.sides_read`, the owner's decision of 2026-12-23).
    Under X-linked recessive so is one whose X from the mother shows that another X is clear: the mother's other
    one, for a child who is not a carrier and has it, or one affected or a carrier who has the disease haplotype
    instead; or the father's, while his status is not recorded, for a carrier daughter who has the disease
    haplotype from her mother. Where one fails any, no disease haplotype is resolved and no embryo is called at
    that indication: the record names the member and why.
  - **Gate: every reference relative.** Whoever the calls would rest on in that way, a child of the couple or
    another relative but no parent of the embryos, is not used where a flank of the ROI has fewer than
    6 markers for the homologs its block names there, or where more than 10 % of a flank's markers (those within
    250 kb, or the nearest 20) are off its block (`services/pgt_relative_markers.py`, the owner's decision of
    2026-12-23), or, with one known parent, where its block changes in the ROI or within 250 kb of it. With both
    parents known a crossover beside the ROI is no gate: it is named with a warning beside the member
    (`recombinations`, the owner's decision of 2026-12-24). A child is read by the markers the ROI marker review counts for it, another
    relative against the embryos' parent on its side. The disease haplotype is then resolved only as the other
    members tell it: the record names the relative and why.
  - **Warnings.** A call whose phasing QC does not meet the other thresholds of
    `services/pgt_embryo_qc.py` (at least 50 informative sites, a Mendelian error rate of at most
    2 %, at least 6 markers on each flank of the ROI on each parental side the call reads) carries
    a warning beside it on the family page and in the signed version.
    Such a call stands, the sign-out is not held up, and the analyst decides (the owner's decision
    of 2026-10-20).
  - The thresholds are provisional: the laboratory director and QA are to confirm them.

**NIPT**

- A NIPT family's record freezes the NIPT classification of the variants tagged `report`, not every
  candidate the NIPT report or a view of the NIPT page lists, and their recessive fetal status over
  the reported variants alone.
- It freezes the coverage of every capture target and each gene with a weak target, not the
  coverage of a search's gene panel or genes as the NIPT page's coverage card reads it. Without a
  per-target coverage table it holds the coverage check's notes on the plasma's coverage tracks
  (`nipt.coverage_notes`), run without a gene or panel over the family's region of interest, not
  the coverage the check read or its verdict; `coverage_tracks` says which kind of coverage it
  rested on.
- The artifact list and the recurrence counts are shared by every family of the assay: a change to
  the list, or another pregnancy of the assay that carries a reported allele, imported since or whose
  family was given another purpose, makes the sign-out check name `nipt` as changed.
