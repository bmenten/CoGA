# Semi-automatic ACMG classification — developer notes

CoGA pre-evaluates the ACMG/AMP 2015 criteria for small variants and the ClinGen / ACMG criteria for
copy-number variants, and scores them on a points scale. The design stance:

> **Decision support, not an autoclassifier — every criterion is overridable.** Suggestions are
> pre-set from the data; the analyst confirms strengths, adds a rationale note and saves. The class
> and points are **recomputed on the server** on save, so a stored classification never depends on
> the browser.

The clinical rules (points and class bands, VUS tiers, every pre-evaluation and exclusion rule, the
mtDNA rule set and the CNV classifier) are documented for lab users in the in-app reference
[`frontend/src/content/docs/acmg-classification.md`](../frontend/src/content/docs/acmg-classification.md)
(at `/docs/reference/acmg-classification`). That page is canonical; keep it in step with the code.
This note covers the implementation.

## Where the code lives

| Part | Files |
| --- | --- |
| Small-variant engine (pure, unit-tested) | `frontend/src/lib/acmg/` — `criteria.ts` (criterion catalogue, `EXCLUSIVE_CRITERIA`, `CAPPED_CRITERIA`), `evaluate.ts` (nuclear pre-evaluation, the de novo points), `evaluateMito.ts` (mtDNA rules), `pedigree.ts` (the proband's parents from the pedigree links, their parentage from the Sample QC), `score.ts` (points, class, VUS tier), `index.ts` (`buildInitialSelections`, `markSuggestions`, one criterion of each exclusive pair, `fitCappedCriteria`, `criteriaBlocking`); `frontend/src/lib/clinvar.ts` (the ClinVar reading for PP5 / BP6) |
| Small-variant dialog | `frontend/src/pages/families/AcmgClassificationModal.tsx`, `AcmgEvidencePanel.tsx`, `AcmgScaleBar.tsx`; `PredictorMark.tsx` and `inSilicoTones.ts` (the in silico dots it shares with the variant card) |
| Small-variant server scoring | `backend/app/services/acmg_points.py` (codes, strengths, the strengths each criterion takes, `EXCLUSIVE_CRITERIA`, `CAPPED_CRITERIA`, class bands, `vus_tier_for_points`), `small_variant_review_acmg.py` (payload normalisation, evidence snapshot) |
| The gene's phenotype score in a family | `GET /families/{family_id}/gene-phenotype-score?symbol=` (`family_gene_phenotype_score` in `clickhouse_family_phenotype.py`): the score the phenotype-prioritised ranking gives the gene, for a variant no ranking scored |
| CNV engine | `frontend/src/lib/cnvAcmg/` (`criteria.generated.ts`, the loss and gain tables and the gene-count tiers written from the server's catalogue; `evaluate.ts`, the suggestions, those of section 2 in `dosage.ts`; scorer, `CNV_GROUP_RULES`: the rows of which one applies and the shared maximum, as the dialog reads them) |
| CNV section 2, the facts | `backend/app/services/cnv_dosage.py` (what ClinGen's dosage curation says of an SV's own loss or gain, served as `VariantOut.cnv_dosage` and frozen with the classification), `sv_known_cnv_regions.py` (the regions, `COMPLETE_REGION_SHARE`), `sv_gene_location.py` (`ends_inside`, `covers_five_prime_end`) |
| CNV dialog | `frontend/src/pages/families/CnvAcmgClassificationModal.tsx`, `CnvSuggestionList.tsx`, `cnvDosageNotes.ts` (what section 2 states without marking a row, and what the signed view says of the frozen facts), `CnvPointsInput.tsx` (a points field that keeps the text as typed and records the number in range, to two decimals), `CnvScaleBar.tsx` |
| CNV server scoring | `backend/app/services/cnv_acmg_points.py` (the criterion catalogue: codes, labels, points and allowed ranges per kind, `ONE_OF_GROUPS`, `GROUP_MAXIMA`, points kept in range and to two decimals, class bands), `structural_variant_review_pg.py` (a save refused for two rows of which one applies or over the shared maximum); `scripts/generate-cnv-criteria.py` writes the dialog's tables from the catalogue |

The frontend and backend scorers must agree. Each side has its own tests (listed in
[testing.md](testing.md)); change both together. The small-variant criterion tables exist twice:
the codes, directions, points, `allowedStrengths` and exclusive pairs of `lib/acmg/criteria.ts` are
mirrored in `acmg_points.py` (`CRITERION_DIRECTION`, `STRENGTH_POINTS`, `ALLOWED_STRENGTHS`,
`EXCLUSIVE_CRITERIA`, `CAPPED_CRITERIA`). `backend/tests/test_acmg_frontend_parity.py` reads the
TypeScript file and fails when a table differs.

The CNV catalogue exists once, in `cnv_acmg_points.py`: every row of the published loss and gain
tables (Riggs et al. 2020, with the 2021 correction of the loss table's 5H) with its code, label,
default points and range, the rows of which one applies (`ONE_OF_GROUPS`: 1A and 1B, the two
answers to one question; 3A–3C, the tiers of one gene count; 4F–4H, the tiers of one segregation
count) and the maximum several rows share (`GROUP_MAXIMA`: 4A–4C at 0.90). The 0.45 the tables
print for 4F–4H together is the points of 4H, their highest tier: with one of those rows
accepted, no classification passes it. The tables give no maximum for a whole section. A row's
default is the one
value the table suggests, and 0 where the table names several values or refers to another row; a
row the table scores per proband, per family or per study holds the sum over the cases, so its
range runs to that evidence's maximum. Both sides hold a criterion's points to two decimals,
a half rounded away from zero (`clamp_points`, `cnvPointsInRange`), so a total is the sum of the
points its criteria show. A suggestion's note (`evidence`) holds what CoGA read from the SV; what
the criterion asks beyond that (`asks`) is shown under its row and never saved.

CoGA ticks no row that carries points: a new classification opens at 0.00, and every suggestion
that does not open ticked is named in one list on top of the dialog (`CnvSuggestionList.tsx`), so
that none is overlooked. A suggestion opens ticked only when it carries no points and asks nothing
(`cnvSuggestionOpensTicked`: 1A over an exon and the 3A of a small gene count). The gene content
(1A, 1B) and the gene count (section 3) read the protein-coding genes the SV overlaps on the
assembly's transcripts: the count is the genes it hits an exon of
(`sv_gene_location.exon_hit_gene_count`). An SV over an exon is suggested 1A, one outside every gene
1B; for one in introns alone 1A is marked unticked, and the row asks whether the event affects the
gene, as 1B applies when it does not. The caller's own gene list never stands in for the count, as
that list names non-coding and neighbouring genes. There is no number (`gene_count` is null) where
the genes could not be read at all of the SV (`SvGeneLocation.complete`): the assembly or the
chromosome holds no transcripts, or the call does not name a breakend's mate. CoGA then
suggests neither section and says so in the dialog. The SV page serves that number as
`VariantOut.gene_count` and `read_structural_evidence` freezes it with the same function, so the
dialog, the snapshot and the drift check hold one number.

Section 2 is suggested from ClinGen's dosage curation (`cnv_dosage`, one object: `CnvDosageOut`). The
server reads the facts and scores nothing; `lib/cnvAcmg/dosage.ts` maps each fact to a row and its words.

- **Its own change alone.** The `copy_change` the SV's row serves, read over the calls that row lists,
  as its known regions are: a loss is read by haploinsufficiency (HI), a gain by triplosensitivity (TS)
  and, for the genes it holds or breaks, by HI. An SV that changes no copy has no facts (`cnv_dosage`
  null), and the dialog's section 3 counts the genes a breakpoint disrupts for it, as the snapshot's
  tier does (`cnvGeneCountMode`, `_section_3_tier`). Whether a carrier of a loss has a copy left is read
  over every call of the SV.
- **Established is score 3** (`ESTABLISHED_DOSAGE_SCORE`), a gene's by ClinGen's own dosage file, never by
  dbNSFP's copy. A recurrent region without it is named and suggests nothing; where the knowledgebase
  holds the syndrome twice, as the recurrent region and as its dosage curation, the record that has a
  score is the one named.
- **A region is covered whole from `COMPLETE_REGION_SHARE`**, 9/10 and provisional (CLIN-99): 2A, else 2B.
  The share is served and written whichever it is, and a 2A that rests on a region short of 100 % asks
  the evaluator to confirm that the critical region is inside. The search keeps a known CNV from half of a region
  (`KNOWN_CNV_SHARE`), which adds a row to a list and no points.
- **The part of a gene** is read from how many ends of the SV lie inside the gene (`ends_inside`) and from
  its strand, never guessed from the exons: `whole`, `five_prime`, `three_prime`, `last_exon`, `inside`,
  `intron`. `SvGeneOverlapBase.within_transcript` (both ends inside) is also what the second hit and the SV
  ranking read for a gain.
- **Benign** (2F of a loss, 2D or 2E of a gain) for an SV wholly inside a region of score 40. The server names
  why it is withheld (`withheld`): on chrX or chrY, a carrier without a copy left or whose call does not
  say, a gene or region of score 3 for the change hit, or one CoGA could not read.
- **2H of a loss** reads the pLI of every gene the SV hits an exon of (`gene_info`), and only where no gene
  or region of score 3 is hit. The caller's own pLI is not read.
- **Nothing is left out in silence.** `regions` is null without a knowledgebase for the assembly, `genes`
  null where the genes could not be read, `genes_not_read` counts those ClinGen's file was not read for,
  and a region whose merged records disagree is `disputed`. The dialog states each, and *nothing found*
  with the releases it read; where a gene or a region could not be read, that sentence claims no more
  than CoGA read.

After changing the catalogue,
run `python scripts/generate-cnv-criteria.py`: it writes `lib/cnvAcmg/criteria.generated.ts`, which
the dialog and the signed view read. `test_acmg_frontend_parity.py` fails when that
file is out of date, and `test_cnv_acmg_points.py` holds a second copy of every published value,
so a point value changes only together with it.

## Persistence

- Small variants: `small_variant_reviews.acmg` (JSONB, the per-criterion record), `acmg_point_total`,
  `acmg_class` and `acmg_evidence_snapshot` (baseline `backend/db/schema/postgres/03_assay.sql`). The
  save reuses `PUT /families/{family_id}/small-variants/{variant_id}/review`. The server refuses
  (`400`):
  - an unknown criterion or strength;
  - a criterion listed twice (every entry is scored, so PVS1 sent twice would score +16);
  - a strength the criterion does not take (`ALLOWED_STRENGTHS`, the dialog's `allowedStrengths`:
    BS1 at very strong would score −8);
  - two accepted criteria of one exclusive pair (`EXCLUSIVE_CRITERIA`: PS2 and PM6 together would
    score one de novo observation 6 points). The dialog unchecks one when the other is checked, and
    `resolveExclusiveCriteria` keeps one of each pair in the initial selections;
  - a capped group over its cap when two or more of it are accepted (`CAPPED_CRITERIA`: PM1 and PP3
    together at most 4 points, ClinGen SVI). The dialog lowers the others of the group to fit, or
    unchecks them (`fitCappedCriteria`); either alone keeps its strength.

  The route takes no `cnv_acmg`, a structural variant's classification: a request that sends it,
  or any other field the save does not take, is refused (`422`) naming the field
  (`SmallVariantReviewUpdate`).

  It then recomputes the points and class, stores the VUS tier in the JSON record, and freezes the
  evidence snapshot (`build_evidence_snapshot`) that the report's drift check later compares
  against. The snapshot holds, as the dialog reads them from the variant's primary transcript
  (`small_variant_evidence`):
  - the annotation version and set hash, and each ALT's ClinVar in CoGA's release (`clinvar_coga`;
    the annotation's ClinVar is not frozen);
  - the consequence, HGVS c. description, impact and LOFTEE call (read by PVS1, PM4, PP2, BP7 and
    the consequence's not-applicable criteria; BP7 reads an intronic variant's distance to the
    splice sites from the HGVS c. description, `lib/acmg/bp7.ts`);
  - the population frequencies and in-silico scores the criteria read: gnomAD and the other
    frequencies and counts the filters read, the gnomAD datasets the callset was annotated with
    (`gnomad_annotated`, which PM2 reads for a variant without a gnomAD frequency), the gnomAD
    frequencies that list several values, where there are any (`gnomad_af_unread`, for which PM2 is
    offered, never applied), CADD, REVEL, SpliceAI, SIFT, PolyPhen and AlphaMissense;
  - for a missense variant only, the gene's gnomAD missense Z that PP2 reads, with its source
    (`gene_missense_z_source`: `gene_profile` or `vcf`; `pp2_gene_missense_z`). It comes
    from the gene's profile through the variant list's own lookup (`evidence_gene_missense_z`),
    else from the VCF's own `MISSENSE_Z`. `reads_gene_missense_z` tells a missense variant as the
    dialog's `isMissense` does.

  A later change of any of these is drift that names the value
  ([clinical-traceability.md](clinical-traceability.md#evidence-drift)). A refresh of the gene
  profiles is never drift for a classification of a variant that is not a missense variant.
- CNVs: `structural_variant_reviews.cnv_acmg` (JSONB), `cnv_point_total`, `cnv_class` and
  `cnv_evidence_snapshot`. The save reuses
  `PUT /families/{family_id}/structural-variants/{variant_id}/review`. The server refuses a
  criterion listed twice (`400`; the range caps one entry, and a repeat would count past it), two
  accepted rows of which one applies (`400`, `ONE_OF_GROUPS`; a 3B beside a 3C would count one
  gene count twice) and accepted criteria that together pass the maximum they share (`400`,
  `GROUP_MAXIMA`), keeps each
  submitted point value within the criterion's allowed range, to two decimals, before summing,
  and freezes the evidence the classification reads (`build_structural_evidence_snapshot` in
  `backend/app/services/structural_variant_evidence.py`) for the same drift check. The save names
  in `source` the caller of the row the classification was made on: callers that call one event
  under one id share its review, and the frozen evidence is that caller's row. A save that names no
  caller takes the SV's one row; it is refused (`422`) when several callers call the SV. The route
  takes no `acmg` or `compound_het` (a small variant's fields; `StructuralVariantReviewUpdate`): a
  save that sends one is refused (`422`), naming it.
- Only a save is checked: a save that leaves `acmg` or `cnv_acmg` out keeps the stored
  classification.
- Every list of small variants serves each review with the columns of a single-review read
  (`_fetch_review_rows_for_variants` in `small_variant_review_repository.py`), the ACMG record
  included. The dialog opened from a list is seeded from that record. Without it, a classified
  variant would reopen with the pre-evaluation alone, and saving would replace the stored criteria
  with it.
- Both dialogs reopen a saved classification as the analyst decided it, and read what CoGA suggests
  afresh: `auto_suggested` says what CoGA suggested at the save that stored it, the save that freezes
  the evidence. For a small variant (`markSuggestions`), a criterion the record does not hold is never
  checked for the analyst, whatever its disposition, and a criterion the record holds stays in it when
  CoGA no longer suggests it. The dialog's lookups (gene profile, HPO terms, Sample QC, phenotype
  score) load after it opens: until each has loaded or failed, the marks stay as saved, so a save in
  between records no change of a suggestion. A mark that moved is a change of the stored record, which
  the clinical audit names (*now suggested*, *no longer suggested*).
- The class and VUS-tier tags (`acmg_class_*`, `acmg_vus_*`) are built-in tags defined in
  `DEFAULT_SMALL_VARIANT_TAGS` (`backend/app/services/small_variant_review_tags.py`). The dialog sets
  them from the selected criteria; the analyst cannot toggle them by hand.

## Scope

The small-variant dialog runs on the family small-variant page, the NIPT variant list and the family
mtDNA page (with the mt rule set, chosen for chromosome MT variants that carry mt context). The CNV
dialog runs on the family structural-variant page. The global Variant Explorer has no classifier.

## Rules shared with the backend

Some pre-evaluation rules repeat a backend rule. Change both sides together:

- **ClinVar for PP5 / BP6** is the shown ALT's classification in the ClinVar release CoGA loads,
  and only that: the variant's own ClinVar fields, which the server fills from that release
  (`clinvar_coga.attach_clinvar_coga`), read in `evaluate.ts` (`describeClinvar`). An allele the
  release does not hold has no ClinVar, so neither criterion is offered. For an mtDNA variant the
  status `mitochondrial_analysis.py` serves reads its ClinVar part in the release
  (`_clinical_significance`, `MitoDNAVariantAnnotationOut.clinvar_coga`), MITOMAP's beside it from
  the annotation. The annotation's ClinVar is read by neither.
- **ClinVar.** `lib/clinvar.ts` is the one frontend reading of a ClinVar significance, for PP5 / BP6
  (nuclear and mtDNA), the colours of the ClinVar chip, card and table row, and the small-variant
  track marks. A *Conflicting classifications of pathogenicity* record is neither pathogenic nor
  benign, as in the prioritiser (`variant_prioritization.py`) and the mtDNA status
  (`mitochondrial_analysis.py`). So is a list of classifications that disagree; those two read a list
  by its words, so one that names pathogenic counts as pathogenic there. The track's salient set
  (`_small_salient_condition` in `small_variant_annotation_filters.py`) reads a list as `clinvarClass` does.
- **De novo (PM6 / PS2).** `evaluateFamily` in `segregation.ts` follows the de novo filter in
  `small_variant_inheritance_pairs.py` and `small_variant_inheritance_conditions.py`:
  - the parents come from the pedigree links (`pedigree.ts` reads them as `_parent_child_links`
    does), never from the flat `father` / `mother` role, which a grandparent also holds;
  - a reference parent needs `_DE_NOVO_MIN_PARENT_DP` reads;
  - the proband must be heterozygous, except on a son's hemizygous X or Y.

  The dialog offers a candidate the filter drops for depth or zygosity as Consider.

  It also offers as Consider a candidate with a parent who is called reference and still has reads
  of the ALT the proband carries (`parentAltReads` in `segregation.ts`): at least
  `PARENT_ALT_MIN_READS` (2) reads that are also at least `PARENT_ALT_MIN_SHARE` (2%) of the parent's
  reads. Both limits are provisional (CLIN-88). The rule reads the AD of every sample of the linked
  parents, by the record's allele numbers, over the DP or the sum of the AD, whichever is more. The
  variant card marks the AF of the same parents, for the proband and each affected child, and not on
  mtDNA or the NIPT list. The rule changes no filter, ranking or de novo label, so the backend has no
  counterpart.
  A parent below the limits is not shown to be clean: an AD the file does not give is stored as 0
  beside the depths of the other alleles.

  Whether the observation is PS2 or PM6 reads the Sample QC (`GET /families/{id}/qc/sample-integrity`,
  `sample_integrity_qc.py`): `parentageFromSampleQc` in `pedigree.ts` takes a proband–parent pair
  whose relatedness check passes as parent-child, with no warning or failing Mendelian check beside
  it, as confirmed, and a failing pair as refuted. The strength follows ClinGen's de novo points
  (`DE_NOVO_POINTS`, `deNovoStrength`), the phenotype tier read from the gene–phenotype match on
  PP4's cut-offs (`deNovoPhenotypeTier`).
- **Cosegregation counts people.** PP1 and BS4 in `evaluate.ts` count each person once:
  `personOfSamples` in `pedigree.ts` reads the family's same-individual links, and two samples of
  one person are one family member, a carrier when one of them carries the variant. The mtDNA
  evaluator counts its calls by sample.
- **mtDNA maternal transmission.** `_maternal_transmission` in `mitochondrial_analysis.py` reads the
  proband's mother and father from the same links, per person (`same_individual.links_per_person`): a link
  one sample of the proband records to one sample of the mother holds for every sample of each, so
  the mother sampled twice (two tissues) is looked at in both. The mtDNA PP1 needs
  `maternal_shared`.
- **The missense Z PP2 reads.** `pp2MissenseZ` in `evaluate.ts` reads the served `gene_missense_z`
  (the gene profile's) first, else `annotation_extra.gene_missense_z` (the VCF's own `MISSENSE_Z`);
  only a finite number counts. `pp2_gene_missense_z` in `small_variant_review_acmg.py` freezes the
  same value and its source with the classification (the owner's decision of 2026-10-28);
  `test_acmg_frontend_parity.py` checks the source names and their order. PP2 is offered as
  Consider at a Z of 3.09 or more (`PP2_MISSENSE_Z`) and never applied: whether missense variants
  are a common mechanism of disease in the gene is the analyst's judgement.
