# Haplotype segregation analysis — developer notes

The PGT haplotype track colours each family member's two homologs by founder, infers the disease
haplotype and derives an embryo call at the region of interest (ROI). What the lab needs to know
(the colours, the inference rules, the embryo calls, their warnings and the known limitations) is in
the in-app reference
[`frontend/src/content/docs/haplotype-segregation.md`](../frontend/src/content/docs/haplotype-segregation.md)
(shown at `/docs/reference/haplotype-segregation`). That page is the canonical home; keep it in step
with the code. This note covers the implementation.

## How the colours are served

Pedigree IBD matching reads every phased site and re-derives each relative's colour: too slow for
the genome overview on every page load. So:

- **Genome overview** — served from a precompute. After a family import, an upload of phased
  genotypes, a PED upload, a structure save, a member edit or a change of the ROI, CoGA runs the
  genome-wide IBD once in the background and stores it as a `haplotype_lineage` interval track (the
  two lane tags packed into the `origin` column). The track is rewritten under the family's write
  locks ("One write at a time per family" in [database.md](database.md)), tried without waiting:
  while an import, upload, delete or sign-out holds them, the run is skipped, and the next edit, the
  import itself at its end, or a PGT sign-out refused for want of it, makes the track again.
- **Chromosome view and ROI** — computed on demand for the visible window only: cheap, with
  untruncated breakpoints where the clinical call is made.

**Staleness is guarded.** The precompute records a fingerprint of what decides the colours
(`bed_service._lineage_hash`): the pedigree, each member's role and sex, the affected set, the
parents' phase corrections, a digest of the stored haplotype blocks, and, for a family with a
relative of unknown degree, each indication's ROI with the members it records a status for. When any
of these change, the stored colours are not served:
the overview falls back to the role-coloured nuclear family with grey relatives until the
background refresh has run. An edit can briefly grey the relatives, but never shows stale colours.

## Algorithm constants

`backend/app/services/haplotype_lineage_service.py`:

| Constant | Value | Role |
| --- | --- | --- |
| `MIN_SHARED_CONSISTENCY` | 0.90 | share of informative sites at which the shared homolog must agree |
| `MIN_INFORMATIVE_SITES` | 10 | informative sites needed to trust a match |
| `MIN_HOMOLOG_MARGIN` | 0.30 | how much the shared homolog must out-score its sibling homolog |
| `MIN_INFORMATIVE_PER_MB` | 0.5 | informative-site density floor over the matched span |
| `LINEAGE_SWITCH_MIN_MARKERS` / `LINEAGE_SWITCH_MIN_SPAN` | 50 / 500 kb | a lane switch (crossover) is committed only after a run this long and this wide |

A relative linked by a `relative` edge (related through that member by an unknown degree) is
coloured along the genome when it turns out to be that member's parent or child. That is, the
parent-child share test above (`match_shared_homolog`) finds it sharing one of the member's
haplotypes along at least 90% of the autosomes it could read, and it could read at least 15
(`RELATIVE_PARENT_OR_CHILD_MIN_FRACTION`, `RELATIVE_PARENT_OR_CHILD_MIN_CHROMOSOMES`). It is then
coloured as a parent or child is (`_segment_relative_blocks`; linked to both parents, a lane from
each, `_merge_lane_claims`), and nothing is coloured through it. Linked to another member than one of
the embryos' parents, it may be the parent's own brother, sister or parent, so the lane it does not
share with that member is unknown.

A lane is grey for one of two reasons, and the calls tell them apart:

- `untransmitted`: the lane holds none of the parents' homologs, such as the homolog a grandmother did
  not pass on, or a half-sibling's from the mother's other partner.
- `unknown`: nothing tells what the lane holds. A member without a match, a stretch of a chromosome
  that was not read, and a lane that two readings colour differently are unknown.

An aunt or uncle has one homolog from each grandparent, and each grandparent tells of that one alone.
So a relative is read from every coloured parent and child of its own, and the readings are put
together (`_merge_lane_claims`). A lane from a grandparent who is not read is unknown: it may be the
homolog the embryos' parent has from the same grandparent (`_unshared_homolog`). So is every lane from
a parent who is not read and is kin to the embryos' parents (`Pedigree.kin_of`): a great-aunt's from a
great-grandparent, or a cousin's from the father's brother where the aunt is the other parent. A
half-aunt recorded with a father from outside the family has none of the mother's homologs from him,
and that lane is untransmitted. On chrX between the PARs a
son's one X is his mother's alone, so the other lane of the father's sister is untransmitted.

Parents who are related can both have one homolog of a common ancestor. A member read from both sides
gets two colours for it, and its lane is unknown. A common ancestor read from one of its children alone
has its other lane tagged `untransmitted`, though the other parent may have that homolog. Whether the
parents are related the calls read from the pedigree (*An open pedigree*, below), not from these lanes.
But a relative of the father's who is one of the mother's too may be read against his line alone: such
as his mother who is her aunt, and his brother or sister then; and any relative of that mother's where
the mother's own parent is not in the phased file. They are not seen to have an X of hers then, and do
not hold back the embryos with it (CLIN-85).

A more distant relative (a sibling, an aunt, a cousin) shares a haplotype only in stretches. On
low-pass imputed genotypes such a stretch cannot be found site by site: it cannot be told from the
long runs unrelated people share by state. In an example family, a model that read such stretches
site by site called a share at most sites of an unrelated pair, and called both haplotypes shared at
a third of a parent and child's sites. The whole-chromosome test read the index as the mother's
parent or child on 22 of 22 autosomes, and the unrelated father on none.

Such a relative is read at the ROI only, as PGT-M reads a distant reference: from the informative
sites on both sides of the ROI (`relative_share_at_locus`), at the ROI of each indication that records
a status for it (`haplotype_view_service._relative_loci`). Each reading claims a lane; a lane that two
readings colour differently is unknown (`_merge_lane_claims`).

- On each flank, the *pins* (sites where the member is heterozygous and the relative homozygous) say
  which of the member's haplotypes the relative carries there. Where it carries both, nearly no site
  is a pin.
- Both flanks must name the same haplotype, and the member's colour of it must not change across the
  window (`_colour_across`, for a member that is itself a relative).
- The relative's lane that carries that haplotype then takes its colour across the ROI and both
  flanks. Its other lane, and the rest of the chromosome, is grey (`_locus_share_blocks`):

| Constant | Value | Role |
| --- | --- | --- |
| `RELATIVE_LOCUS_FLANK` | 3 Mb | width of each flank read, and of the colour beyond the ROI |
| `RELATIVE_LOCUS_MIN_PINS` | 100 | pins a flank needs |
| `RELATIVE_LOCUS_MIN_PIN_FRACTION` | 0.15 | pins as a share of the member's heterozygous sites on the flank (a relative carrying both haplotypes has nearly none) |
| `RELATIVE_LOCUS_MIN_CONSISTENCY` | 0.96 | share of the pins that must name the one haplotype |

On the phased genotypes of an example family's embryo pairs (siblings, whose sharing the trios
give), read at every megabase far from their crossovers, this found the shared haplotype at 84% of
the loci where one was shared (never the other one) and none where none was. It read one at 9 of
5,768 loci where the trios give both shared, and at one locus of an unrelated pair.

Both decisions need the precompute: the parent-or-child one the whole genome
(`bed_service._compute_genomewide_lineage`, a first pass over every autosome,
`relative_link_matches` and `parent_or_child_links`); the ROI one each indication's ROI and the members it records
(`FamilyMetadataContext.indication_loci`; in the lineage fingerprint for a family with such a link,
and read again when they change). A window takes the relative's colours from the current precompute,
grey while there is none.

### How a child's blocks are read

With both parents in the callset, a child's blocks follow, on each parental side, which of that
parent's homologs it inherited (`haplotype_block_builder.py`). At each site where it can be read,
the child's genotype names one; genotyping and imputation noise makes some sites name the other. So
the homolog is not read site by site: the reading is the one sequence of homologs that disagrees
with the fewest sites, each switch between them (a crossover, or a switch in the parent's phase)
counted as `SWITCH_PENALTY` disagreeing sites (`haplotype_segmentation.py`, a two-state least-cost
path). A switch lies at the first site read on the other homolog. A stray site, or a short run of
them, neither moves a switch nor stops one being read.

A switch within `SWITCH_PENALTY` sites of either end of a chromosome, or of a stretch of chrX, is
not read: the sites past it do not outweigh a switch, so the reading keeps the homolog of the sites
before it up to the end. Where, from an end on, the sites that name the other homolog lead those
that name the end's own by `UNREAD_END_MIN_SITES` or more, the child's blocks leave that end unread
(`?`; `haplotype_segmentation.unread_ends`), for every child of the couple. An embryo call that
reads it is uninformative, as for missing data (`roi_not_covered`), never read on the wrong
homolog; an affected child's block there gives no disease haplotype. A crossover closer to the end
than that is not seen: an ROI past it has few markers on that flank, which the QC's
`MIN_MARKERS_PER_FLANK` warning names when they are fewer than six.

| Constant | Value | Role |
| --- | --- | --- |
| `SWITCH_PENALTY` | 100 | the disagreeing sites a switch counts as |
| `UNREAD_END_MIN_SITES` | 6 | how many more of an end's sites must name the other homolog than the end's own for the end to be left unread; sites that name it by error lead by that many, from the end on, at a rate of (e / (1 − e))⁶ for a share e of them: under two ends in a million at 10%, the share above which the marker gate leaves an embryo uncalled (`MAX_MARKER_DISCORDANCE`) |

The penalty was calibrated on two PGT families' embryos (five each) against the per-site reading
of the laboratory's PGT pipeline, over every autosome, in the 250 kb bins where at least 10 of its
sites read one homolog by 80% or more. Over both families, a penalty of 100 to 200 read the fewest
of those bins on the other homolog (0.84 to 0.89%); 20 read 1.4% and 500 read 1.5%. Of 100 to 200,
100 reads the family whose embryos are clean best (0.50%).

### How a parent's phase switch is read

A parent's phase switch (`haplotype_phase_correction.py`) is read from the couple's children
(`couple_children`: the children of both, whichever samples of a parent or child the pedigree links,
`Pedigree.children_of_couple`; where it names none, as when only the roles name the couple, everyone
in the file but the couple), one chromosome at a time. A child counts once however often it was
sampled: samples linked as the same individual show one child's crossovers. On each parent's side the child is read from the sample whose sites bear their reading out
best (`haplotype_segmentation.reading_support`: the sites that name the homolog read, less those that
name the other, less `SWITCH_PENALTY` a switch). The number of sites would not tell: allele dropout
makes more of a sample's sites readable, some of them on the wrong homolog. The correction is applied
to all the child's samples. The constants are in
`haplotype_phase_correction.py`, except `PHASE_SWITCH_MIN_CHILD_MARKERS`, which is in
`haplotype_block_builder.py`:

| Constant | Value | Role |
| --- | --- | --- |
| `PHASE_SWITCH_MIN_CHILD_MARKERS` | 101 (`SWITCH_PENALTY` + 1) | sites with a known inherited homolog a child needs on that parent's side to count (with fewer it can show no switch) |
| `required_switching_children` | all of 3; all but one of 4 or more | children that must switch together (none read with fewer than 3) |
| `PHASE_SWITCH_CLUSTER_SPAN` | 2 Mb | how far apart their switches may lie (each child's switch lies at its own first site read on the other homolog, which noise moves; in two example families the clusters spread a median of 41 and 319 kb, and up to 1.3 and 1.6 Mb) |
| `PHASE_SWITCH_MAX_CHANCE_CLUSTERS` | 0.05 | clusters of that size and spread expected by chance from the children's switches, each counted at its own rate; at or above, no correction |

The correction sits at the cluster's earliest switch and flips every child's transmissions from
there, the same for all: the children's sharing (and every embryo call) is unchanged, only where a
crossover shows moves. It runs on the autosomes only. A chromosome an unsorted file splits keeps the
corrections its first part found, so the blocks and the views swap the same sites. The parent's
phase may have switched up to 2 Mb before the correction (`PHASE_SWITCH_UNCERTAINTY` in
`backend/app/services/pgt_embryo_calls.py`), so the embryo warning covers that stretch too.

### How a short swap in a parent's phase is read

Two switch errors close together swap a parent's phase over a short stretch. Where its sites do
not outweigh two switches (`SWITCH_PENALTY` each), no child's blocks switch there: each reads
through it, and its sites there read the other homolog, so the switches above never show it. Each
child's stretches read through (`haplotype_segmentation.read_through_stretches`: within a block,
the run of sites on the other homolog that outnumbers the block's by the most, and by at least
`PHASE_SWAP_MIN_SITES`, 20) are compared across the couple's children
(`haplotype_phase_correction.find_phase_swaps`). Where as many children's stretches overlap as a
phase switch needs (`required_switching_children`), and as many overlapping ones are not expected
by chance (`expected_chance_clusters` on the stretches' starts), the parent's phase is swapped back
over it by two corrections: one at the earliest start of their stretches, one just after the last
site any of them reads through, so that it covers all of them. A child that crossed over inside the
swap reads through only the part on one side of its crossover, so its stretch starts later or ends
earlier than the others': the swap is still swapped back over its whole length, and that child's
crossover is read where it lies. A stretch one child reads through alone (noise, or two crossovers
close together) stays its own.

The children's blocks, which read through the swap, stay as they are. The raw markers, the lineage
colouring and the matching of a relative read the parent's phase swapped back, so they agree with
the blocks there, and the markers of a side near the ROI no longer read off the block
([Phasing QC at the ROI](#phasing-qc-at-the-roi)). That matters most at the ROI: there a swap on
a side the call reads would put every embryo's markers off its block, and leave it uncalled. Such
swaps are common: in nine PGT families, 1 to 45 per genome. Of the minimums tried there, 10, 20 and
40 sites each found the two swaps that lay at a family's ROI; 5 missed one, as that many small
stretches make overlaps likely by chance.

### Other constants

- The embryo recombination warning uses a 250 kb flank around the ROI (`ROI_RECOMBINATION_FLANK`,
  `backend/app/services/pgt_embryo_calls.py`).
- The embryo calls read the haplotype blocks over the ROI and 1 Mb on each side
  (`ROI_WINDOW_FLANK`).
- The phased-marker fetch is capped at 500,000 sites (`PHASED_FETCH_LIMIT`,
  `phased_marker_service.py`); beyond that the marker overlay is hidden.
- The chromosome view asks for the markers, and shows a child's informative sites, only in a window
  of 5 Mb or less (`PHASED_MARKER_MAX_SPAN`, `frontend/src/lib/trackSampling.ts`), which holds the
  ROI with 1 Mb on each side; over a whole chromosome the ticks would hide the blocks.

### Phasing QC at the ROI

An embryo call's phasing QC at the ROI is checked in one place
(`backend/app/services/pgt_embryo_qc.py`) against three warning thresholds and three gates. It is
counted over the window the call reads: the ROI and `ROI_WINDOW_FLANK` (1 Mb) on each side. Each
parent's markers left and right of the ROI are counted apart (the owner's decision of 2026-10-30: a
PGT pipeline run gives the variant itself as its ROI, in which no marker lies). A call that misses
one of the three thresholds gets a warning beside it, never a gate (the owner's decision of
2026-10-20). The values are **provisional**, to be confirmed by the laboratory director and QA; the
in-app reference lists them for the lab (*Phasing QC at the ROI*):

| Constant | Value | Role |
| --- | --- | --- |
| `MIN_INFORMATIVE_SITES` | 50 | sites in the window where both parents and the embryo are genotyped (a son on chrX outside the PARs: his mother and he); fewer is a warning (1 / `MAX_MENDEL_RATE`: with fewer, one Mendelian error is above the maximum rate) |
| `MAX_MENDEL_RATE` | 0.02 | a Mendelian error rate in the window above it is a warning (the Sample QC's warning rate, and the haplotype track's) |
| `MIN_MARKERS_PER_FLANK` | 6 | sites where the homolog inherited from a parent is read, on each flank of the ROI (left, below its start; right, above its end; the ROI's own sites on neither), on each side the call reads (`pgt_embryo_calls.call_sides`); fewer on either flank is a warning (ESHRE PGT Consortium 2020: six informative SNPs on each side of the locus for markers-only testing) |
| `MAX_MARKER_DISCORDANCE` | 0.10 | the share of a side's markers in the window off the best reading of them as one homolog, or two with one crossover between (`marker_discordance`); above it, over at least `MIN_DISCORDANCE_MARKERS` (20) markers on a side the call reads, the markers mix both of that parent's homologs and the embryo is **not called** (`mixed_homolog_sides`; `PgtEmbryoOut.mixed_homologs`): the first gate, the owner's decision of 2026-10-30, since an embryo that carries both of a parent's homologs (a trisomy) gets blocks of one of them |
| `MAX_MARKER_DISCORDANCE`, near the ROI | 0.10 | the share of a side's markers within `ROI_RECOMBINATION_FLANK` (250 kb) of the ROI (with one known parent, at least the nearest `MIN_DISCORDANCE_MARKERS`, on chrX on the ROI's own side of a PAR's edge: `markers_near`) off the homolog the embryo's block over each names (`block_discordance`, so a crossover the blocks show there does not count); above it, over at least `MIN_DISCORDANCE_MARKERS` (20) markers on a side the call reads, the block may name the wrong homolog at the ROI and the embryo is **not called** (`off_block_sides`; `PgtEmbryoOut.markers_off_block`): the second gate, the owner's decision of 2026-12-18 |

The third gate has no threshold: an embryo without a single marker in the window, on a side the call
reads its block on, is **not called** (`sides_without_markers`; `PgtEmbryoOut.sides_without_markers`).
The first two judge a side by its markers, so without any they rule nothing out, and nothing bears out
the block. From one marker up to `MIN_MARKERS_PER_FLANK` the call stands with its warning. A father's
one X (chrX outside the PARs) has no second homolog a marker could tell it from: there his daughter's
informative sites, whose genotypes are checked against his allele, count instead. An ROI across a PAR's
boundary lies partly in the PAR, where he has two copies, and needs a marker. An embryo without a
QC (not a child of the couple, or a window with more sites than the marker read takes) is not called
either.

The members the disease haplotype is read from (`pgt_disease_haplotype.reference_members`: under a dominant
model the affected members, the obligate carriers and those recorded as not carriers, an affected grandparent who
was not sequenced by its record alone; under X-linked recessive
the affected males whose X is of the side, where none has one the affected females, and none on the side of an
affected parent whose homologs all carry the disease; `pgt_recessive_haplotype.read_sides`: under a recessive
model the affected members and the relatives who were tested) are held to
these gates too, with their phasing QC counted as an embryo's, each on the sides `sides_read` gives: under a
recessive model those where the disease haplotype is read from them, or where they contradict each other; under a dominant one each side where they
show a homolog (the owner's decision of 2026-12-23), as the one homolog they share is looked for on both. Under
X-linked recessive so is one who is not read, on the mother's side, where the X they show is why another one is
clear (`_clearing_an_x`): the mother's other one, for a relative who is not a carrier and has it, or a child
affected or a carrier who has the disease haplotype instead; or the father's, while his status is not recorded,
for a carrier daughter who has the disease haplotype from her mother. Each such child is held to them, also
where a relative who is not a carrier clears the same X. A child of the couple has one; a parent has none, as
its blocks follow its own phase, and is not judged. Where a child fails a gate, its block may name the wrong
homolog at the ROI, and the disease haplotype read from it the wrong one: none is resolved, and no embryo is
called at that indication (`PgtIndicationOut.gated_members`, with each such member's QC and the gates it fails).
The family page, the haplotype tracks and the signed record name the member and why.

Every relative the disease haplotype is read from (such a child, an affected grandparent, aunt, uncle or cousin,
or one recorded as not a carrier), or whose X clears another one, is checked by its own markers besides
(`pgt_relative_markers.failing_relatives`, the owner's decision of 2026-12-23). A child of the couple is read by
the markers the ROI marker review counts for it. Any other relative is read against the embryos' parent whose
homolog its block names. Where that parent is heterozygous, a homozygous relative, or a man with one X, has the
allele of one homolog only and names the one the two share. This rests on what they share and not on how they are
related: it holds for the parent's own parent, a brother or sister, and a relative of unknown degree alike. A
father's one X has no other homolog: a homozygous relative with another allele has not got it, and his daughter is
not judged on it. The markers are those read for the embryos' QC, once for all, with the parents' phase corrected
as in the blocks. The relative is not used where

- a flank of the ROI has fewer than 6 markers (`MIN_MARKERS_PER_FLANK`) under the homologs the block names at the
  ROI: those past a crossover bear out another one. One whose block changes, or turns grey, in the ROI itself has
  none on a flank, and so has a relative whose parent on that side is not in the phased file;
- more than 10 % (`MAX_MARKER_DISCORDANCE`) of a flank's markers are off its block: those within 250 kb of the
  ROI or, where they are fewer than 20 (`MIN_DISCORDANCE_MARKERS`), the nearest 20. Each flank is judged apart.
  Where the block names one homolog, a relative who is homozygous at no more than 10 % of the sites at which that
  parent is heterozygous, read over the same stretch, has both homologs and is off its block too;
- one parent of the embryos alone is in the phased file, and the relative's block changes in the ROI or within
  250 kb of it (`ROI_RECOMBINATION_FLANK`). The change may be a switch in that parent's phase, which only a couple's
  children correct, and the blocks of the embryos may read through the same switch (CLIN-61).

With both parents in the file, a crossover beside the ROI does not by itself leave a relative out, as it does not
leave an embryo uncalled (the owner's decision of 2026-12-24): enough markers between the two tell what the relative
has at the ROI. It is named as an embryo's is: each member read for a disease haplotype comes with the places where
its blocks on that side change in the ROI or within 250 kb of it (`PgtReadMemberOut.recombinations`,
`pgt_relative_markers.changes_near`), and the family page, the live report and the signed record show them with
*⚠ recombination* beside what the member has. A child's block that is grey up to its first marker does not change
there; an end left grey for the markers that name the other homolog does.

`pgt_disease_haplotype.infer_from_checked` then reads the disease haplotype without the blocks of the relatives
not used, and a failure only takes away. A disease haplotype stands where the others tell the same one without
them; a side is undecided, and one whose members contradict each other is not told, where it is so with them or
without them; and under X-linked recessive so is the side of
each of them, for they may have the disease on the other X, or tell which X came from whom, unless a relative who
is not a carrier has the mother's other X. To that end it counts whoever's block, naming another X, would leave a
side open: also the mother's own parents, whatever their status (`_clearing_an_x`).
`PgtIndicationOut.unused_relatives` gives each with its side, reason and measure, a child that fails a gate in
`gated_members` alone. The family page and the signed record name them; the haplotype tracks do where no disease
haplotype is resolved without them. Nothing is checked in a family without an embryo.

`embryo_qc_verdict` makes the verdict: `pass`; `warning`, with each measure outside its threshold
(and, for a parent's markers, the `flank`); or `not_counted` when no QC was counted. `pgt_analysis`
adds it to each called embryo and serves the thresholds in `rules.qc_thresholds`; a sign-out freezes
both.

## The analyst's conclusion per embryo

An analyst says of each embryo what they conclude: a genetic result at each indication and a result for the
chromosomes (REQ-PGT-017). It stands beside CoGA's calls and never changes them; CoGA proposes none. Which one may
follow which call is one table on the server, `MAY_CONCLUDE` in `backend/app/services/pgt_conclusion_rules.py`: the
page gets the choices with the analysis (`conclusion_choices`), and a save is checked against the same ones.

| CoGA at the indication | May be concluded |
| --- | --- |
| Affected / at risk | Affected / at risk; Inconclusive; No result |
| Carrier | Affected / at risk; Carrier; Not affected, carrier status unknown; Carrier or affected; Inconclusive; No result |
| Unaffected | each choice |
| Uninformative or not called | each choice |
| Uninformative, one side telling *Not affected, carrier status unknown* | Carrier; Unaffected; Not affected, carrier status unknown; Inconclusive; No result |
| Uninformative, one side telling *Carrier or affected* | Affected / at risk; Carrier; Carrier or affected; Inconclusive; No result |
| Uninformative, a disease haplotype seen in the embryo and the other side open | the same as under *Carrier or affected* |

An embryo that cannot be a carrier is offered none of *Carrier*, *Not affected, carrier status unknown* and *Carrier or
affected* (`can_be_carrier`): each embryo under a dominant model, and a son under an X-linked recessive one. With the
disease haplotype it is at risk, as its call would say, and *Carrier* would read as cleared.

An embryo may stay uninformative with a disease haplotype seen in it, where its own haplotype from the other parent
does not cover the ROI or that parent's side is undecided. The page gives it no line, but it is a carrier or affected,
so *Unaffected* and *Not affected, carrier status unknown* are not offered (`_told_without_call`). Every choice stays
where the haplotype may not be the embryo's: the family's members contradict each other, no marker was counted, or the
markers of that side do not bear out the embryo's block. The same holds for the father's X in an embryo whose sex is
not recorded, who may be a son.

- **The chromosomes** (`chromosome_choices`): *No abnormality seen*, *Abnormal*, *Not assessable*, *Suggestive of
  mosaicism, low range* (below 50% of the cells) or *high range* (from 50%), *Not part of this request*. Each may be
  chosen, as CoGA gives no verdict on them. *No abnormality seen* stands beside the limits it was read under: more than
  10 Mb, the bounds of the calls, and that a biopsy is not the whole embryo.
- **The note** says why. It is asked where the genetic result differs from the call; where CoGA made no call, unless
  the result is *Inconclusive* or *No result*; for each chromosome choice but *No abnormality seen* and *Not part of
  this request*; and for *No abnormality seen* where CoGA lists a gain or loss of more than 10 Mb in the embryo, could
  not read its copy number, or did not read each chromosome.
- **What it was made of** (`embryo_reading`) is kept with it: at each indication the region, the model, the stated donor,
  the parent each disease haplotype comes from, the embryo's sex, its call and its warnings, and, of an embryo that was
  not called, which homologs the disease haplotypes are and which it carries, which the analyst reads in place of a
  call; and the embryo's copy number. The number of a homolog follows the order a phased file writes a parent's two
  haplotypes in, so one that writes them in the other order leaves a called embryo's conclusion standing. When CoGA
  reads the embryo otherwise now, the conclusion is no longer `current`: the page says so, the sign-out asks for the
  embryo again, and a record signed with it tells it beside CoGA's call, not as the embryo's conclusion. It
  holds nothing of another embryo, so the embryos of a later cycle leave the conclusions of earlier ones standing unless
  they change an earlier embryo's reading. A count behind a warning is not part of it, nor is another member's status
  that changes none of these.
- **A save** (`PUT /api/families/{family_id}/pgt-analysis/conclusion`, `pgt_conclusion_pg.py`, table
  `pgt_embryo_conclusions`) names the `reading` the form was opened with and the version it replaces. It is refused
  (`409`) when a colleague concluded meanwhile or CoGA reads the embryo otherwise by then. A null `conclusion` removes the
  one there is. Each change is a clinical audit event (action `pgt_embryo_conclusion`, `variant_id` `pgt:<sample>`).
- **At sign-out** three kinds of embryo are listed among the unfinished reviews (gate 8 of
  [clinical-traceability.md](clinical-traceability.md)): one without a conclusion, one whose conclusion was made of an
  earlier result, and one of which the analyst concluded a genetic result where CoGA made no call. One reason
  acknowledges them. Before that, the confirmation of the indications (gate 3) lists every conclusion the record will
  hold, and the sign-out is refused when one was replaced after the signer saw it.
- Nothing here says whether an embryo is transferred: that is the clinical report's.

`EmbryoConclusion.tsx` and `EmbryoConclusionDialog.tsx` show and make it in the *Embryo results* table,
`SignedEmbryoConclusions.tsx` opens the signed embryo results with it, and `pgtConclusionWording.ts` words it for all.

## Where this lives

- **Pedigree IBD colouring** — `backend/app/services/haplotype_lineage_service.py`
  (`annotate_lineage`): builds the pedigree, finds the embryo-anchored nuclear core, propagates
  founder colour by IBD matching and splits each relative at recombinations. The core's parents are
  the embryos' parents (`identify_core`); of a parent sampled twice (linked as the same individual) the
  sample that holds the data is read, whichever the embryos name, else the one most of them name. That is
  the file's samples when the blocks are built, the samples with blocks when they are coloured, and
  the samples of the genotypes read for the phased markers, so all three read the same couple. The
  couple's children are the persons' (`Pedigree.children_of_couple`), whichever sample of a parent
  each is recorded under. Another sample of a parent in the file is no relative of the family: it stays
  grey, for a relative shares one homolog with it, and read by that one alone it would count as a
  person who carries no other. An upload of phased genotypes replaces the family's, so the blocks and
  markers of one family come from one file and name the same homologs. It reads chrX one
  stretch at a time by the PARs of the family's assembly (`_lineage_stretches`). Between
  the PARs a man recorded as male is one copy; a man and a member with two copies are read from the
  runs of her homolog he carries (`one_copy_share_runs` and `_one_copy_relative_blocks`); two men
  are not read at all. It greys chrY, chrM, unplaceable members and truncation tails.
  With one known parent, that parent's homologs are named by their number in the phased file, by the
  blocks and the markers alike (`phased_marker_service._parent_block_shade_maps`). A child's block has
  the known parent's homolog on that parent's lane, `hap1` for a father and `hap2` for a mother, as a
  couple's child has it, whichever of the child's own phased alleles carries it (`_on_parental_lanes`).
  So the marker gates, the recombinations near the ROI and the tracks read one lane, and a switch in
  the child's own phase is no crossover. The family page reads the child over the ROI's window; the
  whole-chromosome read of the genome overview needs one parental homolog shared along the chromosome
  and can leave grey a child the page calls (CLIN-61). It is pure: the
  callers in `bed_service.py` fetch the data, including the genome-wide `/haplotypes/batch` path,
  and pass the family's assembly. The precompute's fingerprint holds each member's sex.
- **Genome-overview precompute** — `backend/app/services/bed_service.py`
  (`precompute_family_haplotype_lineage`; the hash-guarded read `_fetch_precomputed_lineage`, used
  by `_apply_haplotype_lineage_genomewide`; the best-effort background refresh
  `precompute_family_lineage_safe`). Triggered by `family_package_import.py`, `routers/families.py`
  (member, structure and region-of-interest edits), `routers/families_small_variants.py` (an upload of
  phased genotypes), `routers/ped.py`, and `main.py` after a PGT sign-out it refused
  (`signout_indications.RelativesUnread`). It reads the phased genotypes for the family, whichever of
  its analyses holds them.
- **Raw phased markers and per-child QC** — `backend/app/services/phased_marker_service.py`
  (`compute_phased_markers`: per-site lane values for the couple's children, trio and single-parent
  modes, the informative-site count and Mendel-error rate, the fetch cap). On chrX outside the PARs
  of the family's assembly (`is_one_copy_x_site`, from `sex_chromosomes.hemizygous_chromosome`;
  defined with the block builder, which reads chrX by the same rule):
  - A member recorded as male is read as one copy: a call of one allele (`1`) or of one allele twice
    (`1|1`) is `(1, 1)`; a call of two different alleles is no genotype he can have.
  - A son is counted against his mother alone (his father, or a donor, passes him a Y; with no known
    mother he is not counted). His call of two different alleles is a Mendelian error.
  - A daughter is counted against her father's one X and her mother's two.
  - A father's call of two different alleles is read as no call.
  - A member whose sex is not recorded, and every member on an assembly whose PAR bounds the table
    does not hold (it holds GRCh38's, GRCh37's and T2T-CHM13v2.0's), is read as two copies.

  The response serves the window's one-copy ranges (`hemizygous_x_ranges`). The ROI marker review
  (`FamilyRoiMarkersPage.tsx`) shades its Mendelian errors by the same rule. The review's
  rows and the haplotype track's marker tooltip show a man's call there, and any call of one allele,
  as that one allele (`rowAlleles` in `frontend/src/lib/phasedMarkers.ts`).
- **Disease haplotype and embryo call** — the backend finds the disease haplotype in
  `backend/app/services/pgt_disease_haplotype.py`: `infer_disease_haplotypes` (under a dominant model an
  affected member or obligate carrier with a lane at the ROI of `unknown` lineage or without a homolog read
  is not counted, as it may carry the haplotype there: `pgt_haplotype_blocks.tells_each_lane`; a grandparent without
  blocks may count by the record, *Dominant: an affected grandparent who was not sequenced*, below; the PGT pipeline's own
  reading is served beside the calls as `PgtAnalysisOut.pipeline_reading` and never read here), called by
  `infer_from_checked`. The recessive rule is `pgt_recessive_haplotype.read_sides` (*Recessive: the relatives who
  were tested*, below), and `pgt_rule_members.py` holds what the models share: what is recorded of a person, and
  who is whose parent. `infer_from_checked` leaves out whoever's markers do not bear out their block
  (`pgt_relative_markers.py`). It makes the embryo
  calls against it in `backend/app/services/pgt_embryo_calls.py`: `assess_member` (the call
  and, when it is uninformative or depends on the sex, why); `call_embryos` (each embryo's call with
  the homologs it carries at the ROI and the recombinations near it). Both read the blocks through
  `backend/app/services/pgt_haplotype_blocks.py`, of which `lane_signature` treats
  the lineage tags as authoritative over the flat `role`; `call_sides` (the parental sides a call
  reads).
  `pgt_analysis.py` reads, for each of the family's indications, what its calls rest on (its ROI,
  its inheritance model, of which none is assumed: without one the haplotypes trace no embryo is
  called; the members' statuses it lists, the blocks as `/haplotypes` serves them,
  the phase corrections) and each embryo's phasing QC at its ROI (`phased_marker_service`). It checks
  that QC against the thresholds (`pgt_embryo_qc.py`), reads each embryo's calls together, the worst
  winning (`combined_call`), puts each embryo's gains and losses of more than 10 Mb beside them, which no
  call reads (`pgt_copy_number.py`, REQ-PGT-015), puts the analyst's conclusion of each embryo beside them
  ([below](#the-analysts-conclusion-per-embryo)), and serves the result at `GET /families/{family_id}/pgt-analysis`. The
  family page and the live report show it in the *Embryo results* table (`EmbryoResultsCard.tsx`, through
  `frontend/src/lib/usePgtAnalysis.ts`; `embryoSegregation.ts` reads and words them), and a
  sign-out freezes the same analysis (`pgt_analysis` in `signed_record_sections.py`), without
  `blocks_version`, `relatives_unread` (below) and `conclusion_choices`, which are for the pages; while a relative is unread
  it is refused.
  The haplotype tracks show the same answer, and hold no rule of their own: the disease haplotypes it found
  at each indication's ROI, and each member's state there, an embryo's call or what `assess_member` read of a
  parent or another relative (`PgtMemberOut.risk_state`). `useViewerIndications` in
  `frontend/src/pages/genome/viewerIndications.ts` takes each indication's reading from it, and
  `readIndicationRisks` in `frontend/src/lib/haplotypeIndicationRisk.ts` what a track shows of it; the risk is
  drawn on the lanes that name a disease haplotype's homolog, by the tag their colour is read from
  (`getHaplotypeLaneSignature` in `haplotypeBlocks.ts`). On
  another chromosome, or without a model the haplotypes trace, an indication draws no risk haplotype
  and shows no risk state (`riskLocus`). Where the analysis leaves an embryo uncalled for its
  markers, or withholds an indication's disease haplotype for a member's markers, the tracks show that
  embryo, or at that indication every member, as uninformative with the family page's reason, and draw no
  risk haplotype where it is withheld. An answer the tracks do not have never shows as no risk: while the
  analysis loads, after it failed, where it answers for an indication otherwise than the family's record
  has it, or where the blocks drawn are not those it read, every member is uninformative, with the reason.
  The blocks are compared by their version (`blocks_version` of `HaplotypeResponse` and of
  `ServedPgtAnalysisOut`, from `haplotype_view_service.haplotype_blocks_state`): a digest of the stored rows
  and of what of the family they are read with. So a homolog's label in one import is never read in another,
  nor while an import is deleting or writing the rows, which its record in Postgres does not tell yet.
  Whether the pedigree or a sex has changed since the blocks were built is `blocks_outdated`.
  A save clears the analysis, and a package import the family's record shows asks for it again
  (`usePgtAnalysis`): neither the tracks nor the family page show the answer of before meanwhile, nor after
  that failed. A relative of unknown degree is grey until the lineage precompute, which an edit or an upload
  of phased genotypes starts after its answer and an import job at its end, has read the family as it is
  (`relatives_unread`): until then the family page says that the calls may still change, the tracks show no
  risk state and say why, and the analysis is asked for again every 15 seconds. A track drawn before that is
  of another version, and asks for a reload. A sign-out, its preview and its submission are refused
  meanwhile and start the precompute, in the project the request named, once their transaction has ended
  ([clinical-traceability.md](clinical-traceability.md), *The gates*). Once it has run, no relative is
  unread, whatever it found: one without blocks, or one that fits nobody, stays grey.
  A family none of whose members has a block gives it nothing to read, and no relative is unread there. A run
  that fails is logged, and the next refused sign-out starts it again. The statuses, the ROI and the model
  are those saved: one being edited changes no call and no track until it is saved.
  A track's border shows the worst of a member's states, in
  the order `combined_call` reads an embryo's calls (`worstIndicationState`), and its name gives the
  state at each indication.
  The rules are pinned by the cases of `backend/tests/fixtures/pgt_embryo_call_cases.json`
  (`test_pgt_embryo_calls.py`), and `test_pgt_member_states.py` pins the state served for each member; the
  frontend's tests pin that the tracks show what the analysis said.
- **A family without an embryo** — the analysis names the disease haplotypes and each member's state all the
  same, for the tracks. The marker gates hold the embryos' calls back: with no embryo they are not applied,
  and the markers are not read.
- **X-linked recessive, a female embryo** — `assess_member` reads
  her only on the sides a disease haplotype was found on and those left undecided (*A parent's status*,
  below). An unaffected father's side is neither: his X is taken as not at risk and her call rests on
  her maternal X, *Carrier* with the mother's risk haplotype and *Unaffected* with the mother's other X
  seen across the ROI. The exception is a family with an affected daughter and no affected male: both
  her homologs are disease haplotypes there, her father's X too, unless he is recorded as a carrier and
  the mother as not a carrier. The rule for an unaffected father is the
  owner's confirmed rule for a fully penetrant X-linked recessive disorder (2026-10-14; TF-09a
  REQ-PGT-005). It is pinned by the shared case *X-linked recessive from an affected son*.
- **An open pedigree** — what the record does not say of the pedigree is not read as said
  (`haplotype_pedigree.member_places`, each member's `open_sides` and `parents_related`). The owner decided on
  2026-12-23:
  - dominant, an affected child or cousin recorded with one parent (`haplotype_pedigree.open_sides`): the
    lane tagged `untransmitted` may hold a homolog of the embryos' other parent. `_dominant` resolves no
    disease haplotype where the contributing members may all have the disease from that parent: those who are
    not open to that side share a homolog of it that no member recorded as not a carrier has
    (`_may_share_an_unseen_homolog`), and that parent is not recorded as not a carrier;
  - dominant, one parent of the embryos recorded: a partner recorded with that parent may be the embryos'
    other parent, so that parent's children are open to the other side whoever is recorded as their other
    parent;
  - dominant, related parents (`haplotype_pedigree.shared_ancestry`): the side the disease haplotype is not
    read on is undecided until its parent is recorded as not a carrier. A member at risk keeps its call, and
    every other one is uninformative;
  - X-linked recessive, parents related through the X: the father's side is undecided until his status is
    recorded (`_may_have_a_risk_x`), unless his X is itself read as a disease haplotype.

  CoGA reads these alike: a link of unknown degree between a blood relative of the one parent and one of the
  other, and a couple whose context says that they are related (`marks_related`, the couples the drawn
  pedigree gives a double line, `lib/coupleContext.ts`), as related parents; a member linked by an unknown
  degree to the embryos' other parent, or to a relative of that one's, as open to that side; a relative of
  both parents, or of an ancestor of both, who is recorded with one parent as open to both sides; the
  relatives of both parents where the blocks read one of the two alone, as when the embryos name two
  fathers, as open to the other's side, for no lane names that one's homologs; a line of descent that passes
  from a man to his son, such as through the father's father, as one on the autosomes and in the PARs alone,
  and siblings recorded with their father alone as having their mother's X in common too; and an X-linked
  dominant son of related parents as undecided like a daughter: an affected daughter may have the disease on
  her father's X, and the haplotype read as the mother's disease haplotype then be another one than the
  disease's. The recessive model needs no such rule: it reads each parent's side from the affected members and
  the relatives who were tested, and calls none without a disease haplotype on both. Without a disease haplotype,
  `DiseaseModel.undecided_sides` names the side that keeps one from being told, and `unseenHomologReason` in
  `embryoSegregation.ts` what to record. `test_pgt_open_pedigree.py` goes from the genotypes to the calls;
  the shared cases hold each rule.
- **Dominant: an affected grandparent who was not sequenced** — two people with the disease are needed, for a variant
  may be new in the embryos' affected parent, on either homolog. Under an autosomal dominant model that parent's own
  parent may be the second one by the record alone (`_gave_it_unread`; the owner's decision of 2026-12-23). What the
  healthy grandparent has is clear, so the parent's other homolog carries the disease. All of this has to hold:
  - the embryos' parent, affected or an obligate carrier, is the only person whose homologs are compared;
  - one grandparent on that side is recorded as affected or as an obligate carrier, and has no block at the ROI.
    A carrier of another type or of none does not count, nor does one who was sequenced and is grey there;
  - the other one is recorded as not a carrier, which *unaffected* is not, and shows one of the parent's homologs all
    over the ROI (`homologs_throughout`);
  - the embryos' other parent is not recorded as affected or as a carrier, of whatever type: the calls read the one
    side alone, and an embryo clear there may have the disease from the other.

  Without such a record of the one grandparent the variant may be new, and every embryo stays *Uninformative*:
  `dominantRemedy` in `pgtRelativeReadings.ts` says so and what to record, or whom to sequence. A brother or sister
  who is not a carrier does not tell it in the healthy grandparent's place; as in every dominant family, the homolog of
  anyone recorded as not a carrier is taken away, so one with the parent's other homolog leaves none. The healthy
  grandparent passes the marker check, and its test is asked for at the sign-out (`whose_tests_count`). Both are named
  with the disease haplotype, the affected one without a homolog. An affected grandparent who was sequenced and whose
  markers do not bear out its block is read, and named, as one without blocks. The X-linked dominant model has no
  such rule. `test_pgt_healthy_grandparent.py` goes from the genotypes to the calls; the shared cases hold each
  condition.
- **Recessive: the relatives who were tested** — `pgt_recessive_haplotype.py` reads each parent's side by one
  sentence (the owner's decision of 2026-12-23): what a relative tested as not a carrier has is clear, and a
  tested carrier has the variant on exactly one of its two homologs. So a carrier couple without an affected child
  can be read from the partners' parents, brothers and sisters and from a healthy child of the couple's.
  - *Not a carrier* is a test's result, and so is *carrier* of type *proven* or *obligate* (`carrier_type`). A
    carrier of another type or of none, and *unaffected*, count for nothing. An embryo is no reference.
  - The disease haplotype of a side is the one homolog left (`_read_side`) of those each affected member seen there
    has or, where none is, the two of the embryos' parent, when that parent is a tested carrier and shows both; of
    these, the one a grandparent has who is a tested carrier, where the other grandparent was tested and is not a
    carrier; without those a relative who is not a carrier has. Any other carrier grandparent tells nothing: the
    parent may have the variant from either.
  - A tested relative counts where it shows one homolog, or two, all over the ROI (`homologs_throughout`).
  - The record and the haplotypes may contradict each other:
    - no homolog is left;
    - an affected member shows, all over the ROI, another homolog than the disease haplotype, or both of a parent's
      who is not affected;
    - a parent or a child of an affected member is recorded as not a carrier, and one of the two is read on the side,
      also where the other is not in the phased file (`_at_odds_by_descent`);
    - the embryos' parent, who is not affected, cannot have the disease on the haplotype that is left as its own
      parents are recorded (`_may_be_from`): both are recorded as not a carrier; one is and gave it; or one is
      affected and the other gave it. Who gave it the blocks of either show, those of one who was not tested too;
    - a relative who is a tested carrier (a grandparent, a brother or sister of a partner's, a child of the couple)
      has none of the disease haplotypes or two (`_contradicts`).

    Then no disease haplotype is told on that side, no embryo is called, and the analysis, the family page and the
    record name the members with their statuses and homologs (`PgtIndicationOut.contradictions`).
  - A tested carrier with the partner's other homolog alone contradicts nobody where the record leaves the variant
    on a homolog the partner has not got (`_may_have_it_on_another`): the child of someone affected; a grandparent,
    where the other one has the disease or an affected brother or sister of the partner's shows that both have it;
    and one with other parents than the partner's, such as a cousin or a half-sister, of whom one may be a carrier.
    Otherwise it does, also where a grandparent who was not tested may be a carrier too: that one's test settles it.
  - A grandparent whose status does not count tells nothing, and is no reference named in `read_from`. Where the
    side is held against that one's block (`_may_be_from`), the block passes the marker check like the others'.
  - Where one side alone is told, the calls stay *Uninformative*. An embryo that passes the marker gates on that
    side gets a line beside its call (`PgtEmbryoOut.one_side`, `pgt_embryo_calls._one_side`): *Not affected, carrier
    status unknown* with that parent's homolog without the disease all over the ROI, *Carrier or affected* with the
    disease haplotype. No embryo gets it where the members contradict each other on either side. It is no call:
    `combined_call` does not read it, and an embryo with it counts as uninformative at that indication.
  - Each disease haplotype, under every model, comes with the members it is read from, their statuses and their
    homologs there (`PgtDiseaseHaplotypeOut.read_from`), by the blocks that were read in the end: a relative not used
    is named, if at all, as one who was not sequenced is, by its status alone. Nor is an affected female who was not
    sequenced named under an X-linked recessive model, as her status does not tell which X has the disease. `frontend/src/lib/pgtRelativeReadings.ts` words them for
    the family page, the live report, the signed view and the tracks (*M1 (recessive, the mother's side): MGF is not
    a carrier and has M2*), and says what would tell a side that is not told (`recessiveRemedies`).
  - The package import makes an index affected, under this model or another, only where no status was recorded for
    the disorder: one recorded as a carrier or as not a carrier is not made affected, and the import says so
    (`pgt_index_tested_relative`).

  CoGA cannot see a status that is wrong, a relative tested for another variant than the partner's, or two samples
  exchanged, unless two of the members contradict each other. `test_pgt_carrier_relatives.py` goes from the
  genotypes to the calls; the shared cases hold each rule.
- **A parent's status** — under the recessive models each parent's side is read apart (`_read_side` in
  `pgt_recessive_haplotype.py`; `_x_linked_side`). The owner decided on 2026-12-22:
  - recessive: both homologs of an affected parent carry the disease, so `DiseaseModel.signatures`
    holds each one a member shows on that side;
  - X-linked recessive: the one X of a father recorded as affected tells his side alone, and the
    affected males with an X of the mother's hers, or where none has one the affected females. Without
    one, her side is undecided until she is recorded as not a carrier;
  - X-linked recessive, an affected female may be a carrier with symptoms (`_her_other_x_in_doubt`). So an
    affected mother's other X stays open, and so does the mother's other X where hers was read from the
    affected daughter of an affected father. With an affected son and daughter the father's side is
    undecided until his status is recorded.

  And on 2026-12-23, under X-linked recessive inheritance:
  - an affected man or a carrier who is not of the mother's family leaves the father's side undecided while
    his status is not recorded (`_may_have_his_x`), unless the blocks show another X than his
    (`_shows_another_x`) or the links rule his X out: a carrier daughter of the mother's, but for one who shows
    the mother's other X than the disease haplotype; and where a man has one X, his father, a son of his and a
    son of the mother's;
  - beside an affected male, or a daughter of the couple who shows the mother's disease haplotype and whose
    father is recorded as without the disease, an affected daughter of the mother leaves the mother's other X
    undecided (`_may_be_ill_on_her_other_x`). One who shows it does, unless her recorded father has the disease, or
    nothing is recorded of his status and the mother is recorded as unaffected; one in whom neither X of the
    mother's was seen does, unless her recorded father has the disease or the mother is recorded as
    unaffected. A mother recorded as not a carrier settles both;
  - beside the same members, a daughter of the couple recorded as a carrier who shows the mother's other X
    leaves it undecided by the rule of the affected daughter who shows it. One who was not read does not;
  - so does the mother's own mother or a sister of hers, affected or a carrier, who has the mother's other X
    and not the disease haplotype (`_has_only_her_other_x`), until the embryos' mother is recorded as
    unaffected or, for a sister, their father as unaffected or not a carrier;
  - so does an affected daughter of the father recorded without a mother, until that mother is recorded, the
    father recorded as affected or a carrier, or the embryos' mother as unaffected;
  - a relative recorded as not a carrier who has the mother's other X shows that it is free of the disease,
    whatever else leaves it undecided, an affected mother included (`_non_carriers_with_her_other_x`). One
    recorded as unaffected alone does not: he may still become ill;
  - where the disease haplotype is read from an affected daughter of the father whose X from her mother was
    not seen, and no other woman is recorded as her mother (`_may_be_the_couples`), the mother's side is
    undecided although the mother is recorded, or the egg donor stated, as not a carrier. CoGA reads it so
    beside another daughter in whom the mother's X was seen, too.

  CoGA reads these alike, under X-linked recessive inheritance:
  - a father recorded as a carrier as an affected one (`_every_homolog_diseased`), so with a mother recorded
    as not a carrier an affected daughter tells nothing of her X's (`reference_members`);
  - any affected female the mother's disease haplotype is read from as the daughter of an affected father,
    unless the mother is recorded as not a carrier, or the couple's daughter shows it and her father is
    recorded as unaffected or not a carrier;
  - a relative of the mother's whom the pedigree joins to the embryos' father too also where she shows both
    X's of the mother's, or that one beside a lane nothing tells of, where he is recorded as unaffected or not
    a carrier, or the donor stated to be unaffected: she is not of the mother's family alone. The mother
    recorded as unaffected then settles it for her own mother and sisters alone. A daughter of the mother's
    without a father recorded may be his or another man's, and the reading that holds the call back is taken;
  - any other relative who is no child of the mother's, affected or a carrier, as her mother and her sister;
    an affected man apart, whose X is compared with the other affected males'. What such a member has is told
    by a sample of theirs in which every lane at the ROI is told: one nothing tells of may be the disease
    haplotype. One who has the disease haplotype wherever a sample of theirs was read at the ROI does not
    count; in a part of what was read is not enough;
  - of a sister also from their father's one X, which sisters have in common (`_has_their_fathers_x`): where
    the mother's own mother shows the disease haplotype, the mother's other X is his, seen in the sister or
    not, and the sister has it alone where a lane of hers is told to hold neither X of the mother's, or another
    woman is recorded as her mother, though the sister herself was not read. A father recorded for one of two
    sisters by the same mother may be the other's; a half-sister by another woman needs him recorded for both.
    His status settles nothing where the blocks show that the mother's other X is not his: he shows the disease
    haplotype himself, or their mother shows that X and not the disease haplotype. Which parent is the father
    and which the mother is told by the parent-child link, whatever role and sex the member is recorded with
    (`haplotype_pedigree.Pedigree.parent_role`);
  - a son of the mother's recorded as a carrier who shows her other X as having the disease on it, whatever is
    recorded of his father or of her being unaffected: where a man has one X, it is hers. Nor does her being
    unaffected settle it for any other man recorded as a carrier who has it, such as her brother. A carrier
    who shows it and whose sex nothing tells may be such a man (`_may_have_one_x`), whose one X is read as two
    copies: a lane of theirs that nothing tells of does not then keep them from counting. A carrier daughter
    of hers by another man goes by that man's status;
  - the father's affected daughter recorded without a mother also where she was not read;
  - a relative who is not a carrier as clearing the mother's other X only where that X is read over the whole
    ROI and the disease haplotype in no sample of the person's;
  - an embryo recorded as not a carrier as telling nothing of the mother's other X: its status is what the
    calls are to tell;
  - any affected female who is not of the mother's family as one who may have the father's X
    (`haplotype_pedigree.mothers_family`: she and everyone the recorded links join to her but through her
    children with him, or she alone where they join her to him too). Where the embryos have no father
    recorded, each child of hers counts as his, whoever is recorded as its father (the owner's decision of
    2026-12-22);
  - where the embryos have no father recorded, an affected man who may be him
    (`haplotype_pedigree.possible_fathers`: recorded with their mother as a parent of another child, or a
    father by his role whom no recorded link joins to her) as one whose X the embryos may have;
  - an affected female who is not of the mother's family and from whom the disease haplotype is read, no
    male being affected, as one whose X from her father counts also where the embryos' father is recorded
    as unaffected or not a carrier, or their donor stated to be unaffected: where it is not seen at the
    ROI, his side stays open (`_may_have_a_risk_x`);
  - an affected male with a homolog of each side (a PAR) and an affected relative whose sex is not recorded
    as telling neither side (`_tells_no_x`).

  What the calls do with it:
  - `DiseaseModel.undecided_sides` names each side on which a homolog other than the disease haplotype
    may still carry the disease. `assess_member` calls no member clear there: where the side has a
    disease haplotype, one whose own homolog is seen to be the other, else every member. An embryo whose
    homolog there is not seen has missing data (`roi_not_covered`);
  - the embryo says which sides held its call back (`PgtEmbryoOut.undecided_sides`,
    `undecidedSideReason` in `frontend/src/lib/embryoSegregation.ts`);
  - under recessive inheritance a parent not recorded as affected is read as unaffected, and as a carrier where a
    test's result is recorded (above).

  Two samples of one person are read as that person, under every model: a status or a sex recorded for one
  holds for both (`rule_members`), the disease over a status without it, and what
  the person's X shows is read from any of the samples (`_shown_by_person`).

  The two parents are the members with a `parent_side`, each sample of a parent sampled twice included
  (`haplotype_pedigree.core_parent_sides`): the role does not tell them, as a grandparent is a father or
  a mother too. The PGT analysis names it on each member of an indication
  (`PgtMemberOut.parent_side`), with the member's recorded `parents`, `open_sides` and `parents_related` (all
  from `haplotype_pedigree.member_places`). Where the embryos name one of the two and two people as the other, each of those
  has that other side: the blocks read them as a donor's, but the recorded statuses count.
  `test_pgt_parent_status.py` and `test_pgt_x_linked_relatives.py` go from the genotypes to the calls; the
  shared cases hold each rule.
- **A donor without the disease** — a donor is no member and has no status, so an X-linked recessive
  indication states that the egg donor is not a carrier or the sperm donor unaffected
  (`family_indications.clear_donor`; the owner's decision of 2026-12-22). `rule_members`
  adds the donor to the members the rules read, as the embryos' parent
  on that side, recorded as not a carrier and without a sample. It adds none where a parent is recorded
  there, and the analysis then serves `PgtIndicationOut.clear_donor` as null. So an egg donor beside an
  affected father leaves no side undecided, and a sperm donor beside an affected son holds no daughter's
  call open.
  - An egg donor's son has one X, the donor's, which no block shows outside the PARs. Unless an affected
    daughter of the father leaves the donor's side undecided (above), when he is uninformative, `_one_x_side`
    reads him on no side (`DiseaseModel.clear_donor_side`), from his own blocks at the ROI or, as he has none
    there, from the family's. He is called *Unaffected* once he was read at all: a homolog at the ROI, or
    a stored block of his on any chromosome (`HaplotypeSample.has_blocks`). Else he is *Uninformative*
    (`roi_not_covered`).
  - No marker gate reads his call. His phasing QC counts no informative site outside the PARs, so it
    warns unless the window of the QC reaches into one.
    `embryoSegregation.ts` says that the call rests on his recorded sex and the statement
    (`restsOnDonor`, `DONOR_SON_WARNING`).
  - `test_pgt_donor_status.py` goes from the genotypes to the calls; the shared cases hold the rule.
- **The carrier tests the calls rest on** — `backend/app/services/pgt_carrier_tests.py`
  (`whose_tests_count`; REQ-PGT-016, the owner's decision of 2026-12-23). A member recorded as not a carrier or
  as a proven carrier was tested; an obligate carrier follows from the pedigree, and a reported or inferred
  status is no test. The module reads the members again by the rules above with the tests of some alone, and names
  everyone of whom this holds: some of the tests give the same `DiseaseModel` as all of them (the same haplotypes and
  the same sides left open), and no longer do once that person's is taken away. So nobody is named where the affected
  relatives tell them whatever is recorded of the others, and both are of whom either would do. Named too is the one
  whose test only takes away the doubt another's brings, such as a grandmother whose record as a carrier keeps the
  grandfather's from contradicting an affected child. It adds no rule: the calls are those of `infer_from_checked`,
  and where no relative fails the marker check `infer_disease_haplotypes` tells the same without working out whom
  they rest on. It tries every set, so a family with more than `MOST_TESTED` tested people has all of them named, and
  it runs in a thread, as it may take seconds.
  - `PgtIndicationOut.carrier_tests_of` gives them by sample. A sign-out is refused until each one's test is
    recorded (`services/signout_indications.py`); the calls are made and shown without it.
  - The indication's causal variants (`family_indications.causal_variants`,
    `backend/app/schemas/causal_variants.py`) are named beside them, and no rule reads them. One outside the region
    of interest (`causal_variants.variants_outside`, `PgtIndicationOut.causal_variants_outside`) is marked **⚠**
    on the family page, the live report, the sign-out's confirmation and the signed record: the calls hold at the
    region, and a crossover is warned of only within `ROI_RECOMBINATION_FLANK` of it. **Reads** beside an
    embryo's call opens that embryo's reads at one (`EmbryoReadsLinks.tsx`, the read viewer's `sample`); CoGA
    gives no genotype of an embryo there, imputed or read.
  - `test_pgt_carrier_tests.py` holds whose tests count, over the families of
    `test_pgt_carrier_relatives.py`.
- **Phase switches in a parent** — `backend/app/services/haplotype_phase_correction.py`
  (`find_phase_switches`: the densest clusters of the couple's children switching on one parent's
  side, one switch per child; `find_phase_swaps`: the short swaps the children's blocks read through
  together, each as its two switches; `expected_chance_clusters`: the chance gate;
  `corrected_genotype_rows`: the swap the readers apply). `haplotype_block_builder.py` keeps a
  chromosome's transmissions (`_ChildTransmissions`), reads each child's switches and the stretches
  it reads through with the blocks' own rule (`_child_readings`), and replays the corrected
  transmissions into the blocks (`_build_child_blocks`). The upload keeps the corrections
  in `families.metadata.haplotype_phase_corrections` (`record_haplotype_phase_corrections`). The
  lineage (`bed_service.py`) and the markers (`phased_marker_service.py`) read the parents' phase
  through them, via `FamilyMetadataContext.phase_corrections`. The precompute fingerprint includes
  them.
- **One copy in males** — `haplotype_view_service._mark_hemizygous_blocks` marks each block it serves
  `hemizygous_in_males` with `sex_chromosomes.hemizygous_interval`, the PAR table the variant queries
  use. A block over a PAR edge of chrX is cut there first, also a grey one of a member the lineage
  does not read, so that each block has one copy in males or two. The calls
  (`pgt_haplotype_blocks.renderable_lanes`) and the tracks (`getRenderableHaplotypeLanes` in
  `haplotypeBlocks.ts`) read a male on one lane only on the first, so in a PAR he is read on both. The per-child QC and the block builder read the
  same table site by site (`is_one_copy_x_site`).
- **chrX in the blocks** — `haplotype_block_builder.py` reads chrX outside the PARs by the phasing
  QC's rule, with the same helpers (`genotypes.one_copy_alleles`, and
  `_transmitted_single_parent_haplotype`, which `phased_marker_service.py` imports from it):
  - A parent recorded as male is one allele, written once or twice; a call of two different alleles
    is no call (`_parent_alleles`, which keeps his own blocks there whichever way his calls are
    written).
  - A son's maternal homolog is read against his mother alone, where she is heterozygous; he has no
    paternal side.
  - A daughter's maternal homolog is read with her father's one allele, and her paternal side is his
    one X (`_FATHER_ONE_X`, his `hap1`). It is set in `_build_child_blocks` rather than read, so it does
    not count towards orienting his labels by the affected child.
  - Unrecorded sex is read as two copies.

  Every block lies in one stretch of chrX (`sex_chromosomes.x_stretches`, by which the lineage reads
  chrX too: before PAR1, PAR1, between the PARs, PAR2, after PAR2). At a PAR edge a member's open
  block ends with its stretch (`end_limit`, also at the chromosome's end), and a child's segregation
  states start afresh. So no homolog read in a PAR runs over the X, and `hemizygous_in_males` marks
  exactly the blocks between the PARs. A block reaches past its first site, to the next block's first
  site or to the end of its chromosome or stretch. One opened at a stretch's last position could not
  do so without leaving its stretch and would end where it began, so none is kept there
  (`_append_haplotype_state_row`); the member's block before it in the stretch, where there
  is one, already reaches that site. No stretch is cut on an assembly without PAR bounds. On
  T2T-CHM13v2.0 PAR1 starts at the first base, so chrX has no stretch before it.

  The blocks are built at import with the sexes recorded then. A sex recorded or corrected later
  needs the phased genotypes imported again (a package import also refreshes the genome-overview
  precompute).
- **Outdated blocks** — beside each member's blocks, the loader keeps what they were built for
  besides the genotypes: the index couple, the couple's children in the file (each child as its
  samples, from the same-individual links), and each sample's recorded sex
  (`haplotype_block_builder.haplotype_block_basis`, kept as `pedigree_basis` in the haplotype
  track's `sample_interval_track_sources.metadata`). The PGT analysis compares it with the family's
  pedigree (`pgt_analysis.blocks_outdated`).
  - Blocks built for another couple, other children or other sexes, or whose record cannot be
    read, are outdated. Linking two of the children's samples as the same individual, or removing
    such a link, makes them other children. Without both parents no phase switch is read and no
    children are recorded, so such a link changes nothing. A link between two samples of a parent
    makes another couple when it changes which of them is read: the file holds only the one the
    embryos do not name, or the embryos name both.
  - The analysis then reads them for the inputs' digest only: it calls every embryo
    *Uninformative* and says why (`inputs.blocks_outdated`), as the family page and the signed
    record do, until the phased genotypes are imported again (the owner's choice of 2026-10-27).
  - The haplotypes endpoints answer the same flag (`HaplotypeResponse.blocks_outdated`, from
    `bed_service.haplotype_source_rows`). The genome overview's and chromosome view's tracks
    (`GenomeHaplotypeTrack`, `HaplotypePhasedTrack`) then draw no risk haplotype, show each member's risk state as uninformative and say why.
  - The affected statuses are not part of the record: the calls read them when they are made, and
    at import they only orient the parents' labels. A member added who is not in the phased file
    changes nothing either.
- **The genome overview's lineage precompute** is fingerprinted with a digest of the stored
  haplotype blocks too (`clickhouse_interval_tracks.interval_track_rows_digest`, in
  `bed_service._lineage_hash`). A single-file re-upload rewrites the blocks, so a precompute made
  before it is not served.
