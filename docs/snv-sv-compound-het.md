# SNV + SV compound heterozygosity — developer notes

The small-variant page gives a small variant a badge when a structural variant (SV) overlaps its gene:
the cross-type "second hit". It lists a small variant and an SV as a compound-het pair, offers an "Also hit
by an SV" filter and gives each SV a trans / cis verdict. The SV page names the same pairs from the SV's side,
and the signed record holds those of the reported variants. What lab users see (the badge, the pair, which SVs
count, the filter, the phase rules and their limits) is in the in-app reference [`frontend/src/content/docs/sv-second-hit.md`](../frontend/src/content/docs/sv-second-hit.md)
(shown at `/docs/reference/sv-second-hit`). That page is the canonical home of the rules; this note covers
the implementation.

## Which SVs count: one rule

`sv_second_hit_partners.py` decides whether an SV counts as a second hit in a gene. Every place that asks
calls it, so that no two places can answer differently:

```python
found = await read_second_hit_svs(
    session, context, use=PATIENT, carriers=context.people.affected, genes={"GENEA", "GENEB"}
)
```

- **`use`** says how common the SV may be. There are two: `PATIENT` (a population frequency below 1 %, at
  most 3 other families) and `COUPLE` (up to 5 %, the other families given and not limited).
- **`carriers`** are the people who have to carry the SV: a patient's affected family members, or one
  partner.
- **`genes`** are the genes asked for, or None for every gene. The number of queries does not depend on it.

The answer maps a gene's symbol, in capitals, to its SVs (`SecondHitSv`). Each has its `record` with the
calls the reader may see, what it overlaps of the gene (`overlap`), `copy_change`, `population_af`,
`other_families`, `damages_gene`, and `not_counted`: why it does not count, in a few words, or None when
it does. `damages_gene` with a reason means that its quality or frequency left it out.

The rule reuses the rules of the SV page: what an SV changes of a gene is `sv_prioritization.changes_gene`
on the transcript of `sv_gene_location`, a copy lost or added is `sv_copy_change.copy_change`, the other
families are those of `sv_cohort_recurrence`, a known syndrome is `sv_known_cnv_regions`, and the classes come
from this family's reviews and those of `earlier_sv_classifications`. The callers that see a CNV by depth alone
are `segment_calls.SEGMENT_CALLERS`. A gain leaves a working copy unless it starts and ends inside the
transcript (`SvGeneOverlapBase.within_transcript`), in its first or last exon too; the SV ranking reads a
gain by the same rule.

One SV can stand in several rows: a caller that wrote each sibling's file apart gives one row per file.
Such rows are one SV when the SV page would read one as the relative's own call of the other
(`sv_parent_evidence`: the same caller and type, 80 % overlap, or 1 kb for an insertion or breakend). They
get one verdict, on the calls of all.

A reading that fails raises, `SvGenesUnknown` when the assembly holds no transcripts. A caller says so and
never shows it as no second hit. For a patient, `read_patient_second_hits` turns it into a `SecondHitReading`
with `unavailable` set, which the small-variant search and the list of newly linked genes read.

A small-variant search that pairs, is ranked or filters on "Also hit by an SV" reads the SVs of every gene
once, before it runs (`read_search_second_hits`); its pairs, ranking, filter and badges all read that one
answer. Any other page reads the genes of its own variants, for their badges.

## The index

`sv_gene_index_service.py` keeps which genes the family's SVs overlap, so that a page does not place every
SV again. In baseline `backend/db/schema/postgres/03_assay.sql`:

- `family_sv_gene_index_status`: one row per family, with the SV data version and the gene reference the
  index was built from. Deleting it deletes the rest.
- `family_sv_gene_index_svs`: each SV that overlaps a gene, once, as JSON: its place, every sample's call,
  the other rows it stands in and its population frequency.
- `family_sv_gene_index`: one row per gene and SV, with what the SV overlaps of the gene.

The index holds facts only. What a reader may see, the analysis in view, the frequency limits and the
reviews are read at every page.

`ensure_family_sv_gene_index` builds it when the family's SV data version or the assembly's gene reference
has changed since. `store_sv_gene_index` replaces it under a per-family advisory lock, and `read_gene_svs` reads the
genes asked for in one query, with the genes as one array parameter.

Every SV insert and delete in `clickhouse_variant_storage.py`, and the snapshot restore in
`clickhouse_family_snapshot.py`, appends a token to ClickHouse `SV/family_data_version`
(`bump_family_structural_variant_data_version`), so every write path moves the version: package import,
per-sample upload, admin delete, or a structure edit that clears the family's genomic data. A write that
bypasses those helpers must bump the version itself. Nothing deletes an index but the build that replaces
it, in one transaction, so a page never reads a missing index as "no SV in this gene".

## The badge and the filter

- **Badge.** `attach_sv_second_hits` (`sv_second_hit_phase.py`) gives each
  variant `sv_second_hit` (`second_hit_badge`): every SV of the gene in `svs`, and the fields of the badge
  from those that count. It returns True when the SVs could not be read, which the page shows
  (`sv_second_hit_unavailable`).
- **Filter.** `resolve_sv_hit_genes` puts the genes with an SV that counts in the search's filters, before
  the ranking's cache key is made. The page returns how many SVs count and how many were
  left out (`sv_second_hit_filter`). When the SVs cannot be read, the search is refused (503).

- **CSV.** The family's export has the column *SVs in the gene*, with the phase or reason of each SV, or *not
  read* on every row.

## The pair

`small_variant_sv_pairs` (`small_variant_sv_pairs.py`) pairs each candidate of the search with the SVs that
count in the gene its card names, by the rules of two small variants, read per person:

- every affected person has both, each on one copy: a heterozygous call and an SV that is not on both copies.
  A homozygous call inside the deletion (`only_copy`) is on the one copy left and makes such a pair too;
- no unaffected person has both;
- no pair for a man's single copy of a gene on X or Y, in cis, where the call contradicts the deletion, or
  where the SV is the small variant itself;
- an unknown phase is listed as unknown.

`_compound_het_genes` (`small_variant_inheritance_pairs.py`) puts these pairs in one result per gene with the
pairs of two small variants. *Compound het*, *Recessive* and *All, compound het grouped* so list, count, page
and export them alike. The response carries each SV once per gene (`CompoundHetSvOut`), with the small variants
it pairs with, their phase, and the parent the SV comes from.

- **SQL.** The prefilter of *Compound het* and *Recessive* asks an ALT allele of every affected person, so a
  homozygous call reaches the pairing; without a pair *Compound het* does not list it.
- **Ranking.** `_segregation_modes_by_variant` gives a variant of such a pair the compound-het weight, whatever
  its phase, as for two small variants. The cache key holds a digest of the SVs that count
  ([variant-ranking-cache.md](variant-ranking-cache.md)).
- **SVs not read.** The page says that pairs with an SV are missing (`sv_second_hit_unavailable`). The CSV of
  *Compound het* and *Recessive*, which keep a heterozygous variant for its pair alone, is marked incomplete
  (reason `svs-not-read`).
- **New genes.** The list of newly linked genes ([clinical-traceability.md](clinical-traceability.md)) reads
  the same function and names the families whose SVs could not be read.
- **Review.** The pair has none: the small variant and the SV each keep their own.

## From the SV's side

`sv_second_hit_pairs.py` reads the second hits of an SV, once for the SV page, its ranking, its CSV and the
signed record (`read_sv_pairs`):

- **Small variants.** Those that pass the cut-offs of the *Compound het* preset, one definition in
  `second_hit_small_variants.py`, which a test holds to the preset. They pair by `small_variant_sv_pairs`, so
  the same two variants pair on both pages. A search on the small-variant page can use other cut-offs, and then
  lists other pairs.
- **Other SVs.** Two SVs that count in one gene pair by the same conditions (`structural_variant_pairs`): every
  affected person has both, no unaffected person has both, no single copy, not in cis. An SV inside a deletion
  is read by its place, as a small variant is. A breakend is read at both places it joins, as its record can
  name the one outside the gene.
- **One SV found by two callers** is one hit and no pair with itself (`_is_one_sv`): the rule of
  `sv_cohort_recurrence`, 80 % overlap or breakpoints within 1 kb. The two callers may name it differently: a
  breakend is held against any other type by its two breakpoints, an insertion against a duplication of a like
  length.

What each place does with them:

- **Page and CSV.** `attach_page_second_hits` reads the genes of the page's SVs only and gives each row
  `second_hit_genes`: empty for an SV without one, null when they could not be read, with
  `sv_second_hit_unavailable` on the page. The CSV column *Second hits* then says *not read*. The genome track
  reads none.
- **Ranking.** `_prioritized_structural_variants_page` reads every gene once. An SV with a second hit weighs as
  compound heterozygous, whatever the phase, as the small variant of the pair does.
- **Signed record.** `signed_record_second_hits.py` makes the section `second_hits`
  ([clinical-traceability.md](clinical-traceability.md)). It reads no review of another family or analysis, which
  not every reader may open: only this analysis's own class lets a common SV count there.
- **Links.** A link to a partner names the analysis whose SVs the list holds (`listedAnalysis`), also where the
  page names none, as the family can hold small variants of another analysis too.

A sign-out reads the index inside its own transaction. `store_sv_gene_index` commits only outside a savepoint, so
an index built during a sign-out is kept or dropped with it and the sign-out's locks hold.

## Phase

`second_hit_phase` (`sv_second_hit_phase.py`) phases one small variant (`SmallVariantSite`) against one SV.
An SV that is the small variant itself, which both callers found, is a `contradiction` before anything else:
the SV does not count for this variant (`_is_the_same_change`, by the rule of one SV called twice in
`sv_cohort_recurrence.py`). Of any other SV, the first of these that answers decides:

1. **The place** (`_inside_a_deletion`): the variant lies inside a deletion. Homozygous gives trans, with the
   evidence `only_copy`. Heterozygous, or any call inside a deletion of both copies, is a `contradiction`:
   the SV does not count for this variant.
2. **The reads** (`_read_phase`): the haplotype of each call within a shared phase set, in an affected
   sample. Each call is read with `phased_alt_haplotype` (`compound_het_phase.py`), as for an SNV + SNV
   pair. A call places its alt only when it is phased, both alleles are called and exactly one is an alt; a
   half call (`.|1`, `1|.`) places nothing.
3. **The family**: `segregation_phase` (`compound_het_phase.py`) on the SNV genotypes and, for the SV,
   `structural_variant_inheritance.sv_carriage`. That is the reading of a parent that gives the SV its
   inheritance on the SV page, so the phase and the inheritance cannot contradict each other.

`_badge_phase` draws the gene's verdict from the SVs that count:

- a copy loss in trans sets `deletion_unmasked` and trans, whatever the other SVs say;
- otherwise trans when one SV is in trans;
- cis only when every one is.

SNV + SNV pairs go through the same `segregation_phase` after read phasing, in
`_compound_het_pair_verdict` (`small_variant_inheritance_pairs.py`), which also sets `phase_evidence`
(`read` or `segregation`); a pair traced to one parent is dropped.

## One of two alleles

`one_of_two_alleles.py` gives a small variant the label *One of two alleles (recessive disease)*
(`VariantOut.one_of_two_alleles`): one copy in genes known for recessive disease alone.
`get_family_small_variants_page` calls it once, on the finished page of every list and export, never for a
genome track. A cached ranking holds nothing of it, so a new gene reference shows at once.

- **Which variants.** The single results of the page (`VariantPage.variants`). A variant of a compound-het
  gene (`variant_groups`) has its second hit beside it, so any pair takes the label off. So does a pair
  the list does not group: one the ranking found (`compound_het` in `priority.segregation_modes`), or one
  an analyst reviewed (`review.compound_het`).
- **One copy.** Each call of an affected person that holds the variant has the variant beside a reference
  allele (`0/1`; not `1/1`, `1/2`, `./1` or a haploid `1`), on an autosome.
- **The genes.** `gene_inheritance_fit.recessive_only` holds for every gene the variant is annotated with.
  The same module tells the lists of new genes (`new_gene_candidates.py`) and of alleles ClinVar newly holds
  pathogenic (`clinvar_new_pathogenic.py`) what a gene's curated modes ask of a variant.
- **What it says.** The curations of each gene, those of a dominant disease with limited evidence, whether
  the search looked for a pair (`second_small_variant`: a mode that pairs does, and so does a ranking, among
  the variants it ranks), and whether the SVs could not be read. The words are in
  `frontend/src/lib/oneOfTwoAlleles.ts`, shared with the repeat page.

A carrier screening, a NIPT, a PGT (by its analysis type; without an analysis, by an embryo among the
members) and a family without an affected member have no label.
