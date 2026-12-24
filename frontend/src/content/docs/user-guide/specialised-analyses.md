```cards
Structural variants | Filter and review CNVs and other SVs with their genotypes, rank them by phenotype, classify copy-number changes, and tag them for the report.
Repeat expansions | Per-sample repeat calls, scored against the STRchive catalogue of disease loci.
Paraphase | Genes in paralogous or duplicated regions, where standard variant calling is unreliable.
Mitochondrial DNA | mtDNA variants and large chrM deletions and duplications, each with its heteroplasmy per member, and each sample's mtDNA coverage.
Gene coverage | Which genes of a panel each member was read deep enough in, so you know where a negative result rules nothing out.
Carrier couple | What the two partners of a carrier screen carry together, over every kind of data, and what was not read.
```

### Structural variants

The **Structural variants** page opens on the first gene panel requested for the analysis, else on the
Mendeliome panel, with a population frequency below 1%, at
most 3 other families in CoGA carrying the SV (a known CNV syndrome stays however common it is), and the
affected members as carriers. A PGT family's page opens without
filters, so that no embryo's gain or loss is hidden because a parent is affected or other families' embryos carry it
too. With a requested panel, the buttons above the filters search each one or the Mendeliome, as on the
small-variant page. Its filters sit under **Advanced filters**, closed when the page
opens and laid out as on the small-variant page: **Phenotype**, **Inheritance and support**,
**Locations**, **Class and breakpoints**, **Needlr annotations**, **Recurrence and known CNVs** and
**Review**; the presets are
*Mendeliome*, *Dominant*, *Recessive-like* and *Any affected*. **Phenotype prioritization** ranks SVs by
the same phenotype score as small variants, and **Rank by** *Variant score* orders them by the variant
score alone, as on the small-variant page. An SV's variant score reads what it does to the genes it lies
in, not the genes its caller lists beside it: an SV over a gene's exons scores above one in an intron,
and one outside every gene lowest. Its phenotype match reads every gene it lies in, an intronic one too,
and for an SV outside every gene the nearest gene on each side, within 1 Mb. **Clear all filters** removes the default.

The list is in order of position, chromosome 1 to 22, then X, Y and M. In the table, a click on *Chr*
or *Start*, *End*, *Length*, *Type*, *Source*, *Gene* or *Control AF* sorts the whole list by that
column, and a second click the other way; SVs without a value are last either way, and every page and
the CSV export follow the order. The other columns, read for each page as it is shown, do not sort the
list, and a ranked list stays in its ranking's order.

**Inheritance** is read from the calls the SV lists: the child's and its parents'. NeedlR's own
*Inheritance* label is not shown, as it often disagrees with the parents' calls in the same line. A
parent carries the SV with an ALT call; a parent's `./.` with no read supporting the SV is NeedlR's
*not found*. *Maternal* or *Paternal* when that parent carries it, *Inherited (both parents)* when both
do, and *De novo* when neither does and the child is heterozygous, or a son with one copy of chrX
or chrY there. A homozygous call that both parents lack is not de novo. A son has his chrX from his
mother and his chrY from his father: an SV there that only his other parent carries has no
inheritance, and is not de novo. The filter, the ranking, the report and the CNV classification's
de novo suggestion (5A) read the same value.

HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre and a manual file call each sample apart. For their
SVs CoGA looks for the parent's own call: the same type, by the same caller, overlapping the child's by
at least 80 % (an insertion or breakend at most 1 kb away, an insertion also of a similar length). A
parent with such a call carries the SV, and pointing at *Maternal*, *Paternal* or *Inherited* names the
call and its place: check that it is the same event. It also names a parent without a matching call. A
parent without one may still carry the SV, as the caller can miss it, so CoGA never calls these SVs de
novo. When neither parent has a call, the card says *No matching call in the parents. This does not show
it is de novo.*, and for a loss or gain on chromosomes 1 to 22 it gives each parent's depth over it: the
median log2 ratio of the same caller's bins. That number is yours to judge. *Not measured* means that
the parent has no such bins over at least half of the CNV, never that the parent's depth is normal. For
an embryo no depth is given, and *Maternal* means that the mother carries the same CNV, not that an
aneuploidy arose in her.

The filter's *No call in a parent (de novo or not known)* lists the SVs of a child that no parent is
seen to have passed on, whatever their caller; *De novo* lists NeedlR's only.

The inheritance reads people, not samples, as the small-variant inheritance models do. Samples linked
as the same individual (a patient's blood and a muscle biopsy, say) are one person, so an SV called
in the muscle alone is the child's. A parent carries an SV when one of their samples' calls does, and
lacks it only when every call of theirs is *not found*: a `./.` with reads supporting the SV in any of
their samples leaves them undecided, and the SV then has no de novo inheritance.

**Gains and losses from WisecondorX's and QDNAseq's segments.** These two callers write segments, not
calls, so CoGA makes the calls when it imports a sample's segments: a segment of at least 10 kb is a
*DUP* where its log2 ratio lies above +0.35 and a *DEL* where it lies below −0.35, the bounds of the
gain and loss colours in the genome and chromosome views. Its *Source* is `wisecondorx` or `qdnaseq`,
its length the end minus the start, and it states no zygosity (`./1`) and no copy number. Its genes are
the protein-coding genes it overlaps by the assembly's own transcripts, as its card places it, so the
CNV classification counts them as for any other call. Each segment
is read against the level a sample's usual copies give there, so QDNAseq's chrX of a male sample,
coloured as a loss, is not called:

- on the autosomes, 0;
- WisecondorX compares a sample with references of its own sex, so on chrX and chrY also 0;
- QDNAseq compares every sample with two copies, so CoGA reads the sample's sex from its own chrY: a
  median log2 ratio above −3 along its chrY segments is a male sample, whose chrX and chrY read −1,
  but chrX's pseudo-autosomal regions 0: a male has them twice, on X and on Y, and the reference
  masks chrY's, so both copies read on chrX. Otherwise a female one, whose chrX reads 0 and whose
  chrY is not called. A sample without chrY segments has no call on chrX or chrY.

A call's card lists, under *Other annotations*, each sample's log2 ratio, the level it was read
against and, on chrX or chrY, the sex read for the sample, with the three bounds and where each comes
from. An administrator sets the bounds as QC thresholds; until then the values above apply, marked
*provisional* ([Administration](#administration)). An import makes the calls with the bounds of that
moment, every time it stores segments: an update that adds an embryo of a next IVF cycle makes every
sample's calls anew, and one that stores no segments leaves them. A new bound thus applies to the next
import that stores segments. As for the other callers but NeedlR, these SVs have
no inheritance.

**Save current** keeps your filters as a saved search: for this family, or, with *Every family I open
(reusable)*, for each family you open. Your saved searches are listed under the presets. Choose one and
**Delete saved search** removes it; a reusable one goes from every family.

**Mark this search for the analysis** keeps the applied search with the analysis, with its filters and
the number of SVs it returned, as on the small-variant page
([Marking a search for the analysis](#marking-a-search-for-the-analysis)).

As on the small-variant page, a gene panel of any size keeps an SV whose annotation names one of its
genes or that overlaps one of its regions. So the Mendeliome also keeps an SV in one of its genes whose
annotation names that gene otherwise, and a small panel an SV annotated with one of its genes that does
not overlap it, such as a gene a few kilobases away. With both a gene panel and a **Gene symbol**
filled in, an SV must meet both. An older name of a gene is read as that gene ([Gene names](#gene-names)).

**Gene location** says where an SV lies against the genes: *Exonic* with the number of exons it
overlaps, *Intronic* when it lies in a gene without reaching an exon, or *Intergenic* when it lies
outside every gene. It is read from the assembly's own transcripts, not from the caller's gene list,
which can also name a gene beside the SV:

- only protein-coding genes count; in a reference that states no gene types, such as T2T's, the
  RefSeq mRNAs (`NM_`) do;
- each gene is read on one transcript of those the SV overlaps: its MANE Select, else its Ensembl
  canonical transcript, else the one with the most exons;
- exons are numbered along the transcript, exon 1 at its 5' end, and intron *n* lies between exon *n*
  and exon *n* + 1;
- a deletion, duplication, inversion or CNV is read over its span; a breakend (BND, TRA) at its own
  breakpoint and its mate's, never over the stretch between them.

The table lists the genes in the order they are ranked
([Interpretation and review](#interpretation-and-review)), each with its exons (*exons 4–6 of 12*) or
the intron the SV lies in; the card also names each gene's transcript. **Download CSV** has a *Gene
location* and an *Exons or introns* column. On an assembly without transcripts the column stays empty: no SV is then
called intergenic. An *Exonic* location is red, on the table and on the card, as is a card's count of
genes for an SV over several.

**Over exons only**, under **Locations**, leaves out the SVs that lie only in an intron or between
genes, by the same location: an SV over an exon of any of its genes stays, and a breakend when either
of its breakpoints lies in an exon. On an assembly without transcripts it leaves no SV out. The table's
**Phenotype** column (Needlr's OMIM or GenCC phenotype and its HPO terms) is off when the page opens, as
its long lines widen the table; tick it under *Columns* to show it.

**Second hits**, a column of the table and a line of the card (*Second hit in BRCA2*), names what hits the
other copy of a gene the SV damages, or may: the small variants that pass the cut-offs of the *Compound het*
preset, and any other SV that counts as a second hit. Each has its phase (*In trans · by segregation*, or *Not
resolved by reads or segregation*) and a link that opens it in a new tab. Three are named; the number behind
them opens the rest. The CSV has the column *Second hits*. When they could not be read, the page says so and
the table says *not read*. Which SVs count, and the cut-offs, are in the
[second-hit reference](/docs/reference/sv-second-hit).

The classification under **Review** keeps an SV by the class its review shows, as on the small-variant
page. A class word typed as the classification (*VUS*) gives its class; otherwise the review's class tag
gives it, the most severe of two; otherwise the classification as typed. A CNV classification counts
with the class it saved as the classification. So *Likely pathogenic - class 4* also finds an SV
classified by its class tag alone, and not one classified as *VUS - class 3* beside the *Pathogenic -
class 5* tag: that SV shows class 5. Capitals do not matter.

A row or card shows its review's class once, by that rule, as on the small-variant page. A class tag of
another class is not shown beside it; the VUS tiers and *Secondary finding* are tags, never the class.
**Download CSV** exports the list: its *Classification* column holds the class shown, *Classification
text* the classification as typed, and *Tags* the review's tags.

**In CoGA**, a column of the list and a line under a card's frequencies, says how many other families
in CoGA carry the SV, and how many of their samples. A caller places an SV's breakpoints a little
differently in every sample, so another family's call counts as the same SV when it is of the same kind
on the same chromosome and:

- for a deletion, duplication, inversion or CNV: the two overlap by at least 80% of the longer one;
- for an insertion or a breakend: the two breakpoints lie at most 1 kb apart, and so do a breakend's
  mates.

A deletion's types (*DEL*, *DEL:ME*, *LOSS*, *CNV_LOSS*) are one kind, a duplication's another, and
*BND* and *TRA* one. A *CNV*, whose direction only its copy numbers give, matches another *CNV*. Every
caller counts, and every patient family on the assembly, in every project, including projects you cannot
open: only the counts are shown, never which families. A family carries the SV when one of its samples has
an alt call of it; this family does not count, and neither does an embryo: an embryo's aneuploidy or
CNV says nothing about an SV being common, and would otherwise hide a patient's matching call. Under **Recurrence and known CNVs**, *Leave out an SV that more
than … other families carry* drops the SVs more families carry. Every preset, and the page as it opens, sets it to 3; clear it to
see the SVs however many families carry them. The
CSV has the two counts as *Other families (CoGA)* and *Other samples (CoGA)*.

**Keep known CNV syndromes**, in the same section, keeps an SV above the maximum population frequency and
the maximum number of other families when its loss or gain covers at least half of a known CNV region: one
of ClinGen's recurrent CNV regions, or one ClinGen scores 3 for that change (haploinsufficiency for a loss,
triplosensitivity for a gain). Such a CNV recurs by nature, so its being common does not speak against it.
Half is enough here, as it only keeps the SV in the list. The **ACMG (CNV)** dialog asks for 90 % of a region
before it suggests 2A, as that row carries the points of Pathogenic.
Every other filter still holds, the gene panel and the genotypes included. Every preset, and the page as it
opens, turns it on. An SV kept this way reads *Kept although common* on its card beside the region, and *Kept:
known CNV* in the table; the CSV has the regions as *Known CNV regions* and *yes* under *Kept as known CNV*.
Where CoGA holds no known CNV regions for the assembly, the page says that none could be kept.

**Min length** and **Exact length**, under **Class and breakpoints**, measure an SV by the **Length**
the list shows, without a deletion's minus sign. That length is:

- the caller's SVLEN;
- for a call written as its sequence without an SVLEN (as VCF 4.4 writes one), the bases it inserts or
  deletes;
- otherwise, the end minus the start.

An insertion is as long as the sequence it inserts, although most callers write its end at its start.
A length typed with a minus sign, as the list writes a deletion's, is read without it. A translocation
(BND, TRA) has no length: the list shows none, every minimum keeps it, and no exact length finds it.

A filtered search reads at most 50,000 SVs of the callset before it applies the filters. With
**Phenotype prioritization** on (the default) it ranks at most 5,000 of the SVs that match. When a
search reaches either limit, a warning says *"Results may be incomplete"* (*"Ranking may be incomplete"*
when the list is ranked), the count shows a `+`, and an SV beyond the limit is not shown. Narrow the
search with a region, a gene panel or a gene. A gene panel of any size (the Mendeliome included) and a
gene are applied before the 50,000 are read, so the limit counts only the SVs they keep. The family
report's list of reported SVs is not cut by this limit: it reads the reported SVs themselves.

**ACMG (CNV)** on a row opens the ClinGen copy-number classifier (Riggs et al. 2020): choose
*Copy-number loss* or *Copy-number gain*, tick what CoGA suggests and holds, and add the rest. It
opens at 0.00: no criterion that carries points is ticked for you.

### Repeat expansions

The **Repeat expansions** page lists each repeat locus with every member's call: the repeat count of
each allele, and a status read against the locus's thresholds in the repeat catalogue (STRchive):

- *Normal*, *Grey zone* (the intermediate range), *Premutation* (an FMR1 allele of 55–200 repeats,
  which can expand in a child) and *Pathogenic*. Where the catalogue gives a locus a benign range
  and a pathogenic threshold but no grey zone, a count between the two reads *Grey zone*: it is
  neither benign nor pathogenic.
- *Review: outside catalogued ranges*: a count the catalogue cannot classify at a locus that is
  pathogenic by contraction.
- *Review: two chrX alleles in a male*: a male's call with two different chrX alleles, where he
  carries one; a note explains it.
- *Not assessed*: a call at a locus without thresholds. No catalogued locus matches its TRID (a locus
  the catalogue lacks, or a TRID spelled differently), or the catalogue gives the locus no threshold.
  CoGA cannot say whether such a count is normal; its cutoff reads *No reference cutoff*. Where the
  catalogue gives a locus a benign range but no threshold (STRchive's POLG: 10 repeats), a count
  inside the range reads *Normal* and any other count *Not assessed*; the cutoff reads
  *normal 10 · no threshold*. The count is the copies TRGT reports of the catalogued motif, in
  every rotation the call lists (GAA and AAG at FXN), across the whole locus, flanking copies
  included, so it can run higher than the count the range describes. In the TRGT catalogue in use
  (TRID `CPEO_POLG`), POLG's common allele of 10 repeats counts 14 and stays *Not assessed*.
- A gene with several repeat tracts, each a locus of its own in STRchive (ARX, HOXA13), has
  thresholds per tract. A call whose TRID is the gene's name is read against the tract its region
  overlaps. If the region overlaps none of the tracts, or more than one, the call reads *Not
  assessed*, and its note names the tracts and says why.
- *Unknown*: no call.

Beside a *Pathogenic* call stands what its alleles say at the locus's inheritance, which STRchive
gives. The status does not change:

- *One of two alleles (recessive disease)*, in amber: one pathogenic allele beside a normal one at a
  recessive locus, such as FXN or RFC1. This expansion alone does not explain the disease. CoGA does
  not look here for a second hit on the other allele, such as another kind of variant or a deletion:
  look for it in the small and structural variants of the gene. TRGT can also miss a second
  expansion, so check the reads of each allele under **Allele evidence**.
- *Both alleles*, in red: both alleles are pathogenic.
- *Hemizygous*, in red: a male's single chrX allele.
- *Heterozygous (X-linked)*, in red: one of a female's two alleles at an X-linked locus.
- *Second allele not resolved*, in red: CoGA cannot tell whether one or both alleles are expanded. The
  other allele has no count or length, is above the normal range, or is as long as an expanded one
  (at RFC1, an allele expanded with another motif than the one CoGA counts). At an X-linked locus it
  also means that the sex is not recorded, or that a male has two different alleles.
- Nothing, in red: one pathogenic allele at a dominant locus, or where STRchive states dominant and
  recessive inheritance, or none.

A locus's card and its chip are amber only when every pathogenic call at the locus is one of two
alleles. The genome tracks colour a call the same way and say the reading in the tooltip.

**Which parent an allele is from.** When a parent of the child is in the analysis, CoGA compares the
lengths of their alleles. A child has one allele from each parent, so one must fit the mother and the
other the father. Under the child's call stands what there is to say, and nothing where all alleles are
normal and fit:

- *82: from the mother (82 in her)*: an allele from the grey zone on, and the parent's allele it fits.
  Lengths fit within one repeat unit, a limit that is provisional until QA confirms it.
- *300: changed from the mother’s 82*: the lengths differ, but both alleles are in the grey zone or
  above. An expanded allele can change length when it is passed on. *27: changed from the mother’s 26*:
  one repeat apart, but only one of the two is above the normal range.
- *40: in neither parent*, or *No allele fits the father*: this is not shown to be a new change. A long
  allele of a parent that was not read is the first thing to think of; a new change, a sample mix-up or
  a wrong pedigree are the others. Check the reads in the child and in both parents.
- *40: parent not told; the mother shows one length (9)*: CoGA cannot tell. A parent who shows one
  length has two equal alleles, or a second one that was not read. *Allele of the father not told; one
  length was read here* says the same of a child who shows one length that only one parent has.
- *300: not in the mother; the father is not compared*: the father is not in the analysis, has no call
  there, or his file reads the locus over another region. It does not say that he has the allele, nor
  that he lacks it.

A son has his chrX from his mother, so at a locus on chrX he is compared with her alone. A child without
a recorded sex, and a male with two different alleles, are not compared there. Two samples of a parent
are read as one person.

The page header gives, for each child, at how many loci the alleles fit: *Alleles fit the parents 76 of
78 loci*, with *(mother only)* or *(father only)* when the other parent was compared at no locus. Hover
over or focus it for the loci that do not fit. It is a check on the repeat file, not a
verdict: many misfits point to a mix-up of that file, but short, common alleles often fit unrelated
people by chance. None of this changes a status, a filter or the sign-out.

The cutoffs are STRchive's thresholds for the locus, as STRchive states them. **STRchive**, beside
IGV, Chromosome view and OMIM on a locus's card, opens the locus's page on STRchive: its disease,
ranges, motifs and references.

**Aberrant only**, ticked when the page opens, keeps every locus whose status is not *Normal* or
*Unknown*, *Not assessed* included. The page header counts the calls not assessed. This page and the
genome tracks classify every call again, against the catalogue as it is now, and the tracks colour
each call as the repeat page does.

**Loci without an answer.** A locus that is not in the file has no card, and **Aberrant only** hides one
without a call. Either could read as a normal result. So the page names, above the cards, each locus of
the catalogue that gave a member no answer, and the filters never hide it. The page header counts them.

- *No call*: the file holds the locus, but TRGT made no call there.
- *Not in the file under a name CoGA knows*: the file holds no record of the locus, or names it in a
  way the catalogue does not.
- The loci with definitive, strong or moderate evidence that they cause disease, as STRchive states it,
  are named. The others are a number that opens to their names.
- A member without any repeat call is named once.
- After adaptive sampling the list can be long: this assay reads only its target regions deeply, so a
  locus outside them can have no call.

Any call counts as an answer, however few reads it rests on: check **Reads** under **Allele evidence**.
The list does not follow the gene panels, and signing out freezes it but asks nothing about it.

**Allele evidence**, under each locus's card, shows what each count rests on, one row per allele. All but
the parent is as TRGT gives it:

- **Parent**: the parent a child's allele fits: *mother*, *father*, *neither*, *not compared*, *either*
  when it fits both or one of them is not compared, or *not told* when that parent shows one length.
- **Length**: the allele's length in bases, with the range of lengths TRGT gives it.
- **Reads**: the reads that span the whole allele. A long allele that few reads span is measured less
  surely.
- **Purity**: how much of the allele matches the locus's motifs.
- **Methylation**: the allele's mean CpG methylation; a dash when the reads carry none.
- **Motifs**: where each motif lies, from the allele's start to its end, so an interruption shows at
  its place. Hover over a stretch for its motif and its bases. Every bar fills the column, whatever
  the allele's length.

None of these values changes the status, and CoGA flags none of them: the laboratory has set no
cut-off for them. Signing out freezes them with the call, except where each motif lies.

**Near a boundary.** TRGT counts the motif across the region its own catalogue gives a locus, which need
not be the clinical repeat number the locus's ranges count:

- at FMR1 it leaves out the AGG interruptions, so an allele reads 1 to 3 below its clinical number (a
  premutation of 55 repeats can read 53, in the grey zone);
- at HTT it also counts the CAG after the CAA interruption, one above the usual count;
- at POLG it counts four flanking GCT copies, so the common 10-repeat allele reads 14.

So at every locus a count within 3 repeats of a boundary the locus's classification uses is marked
*Near a boundary* beside its call. Hover over or focus the mark for the count, the nearest count on
each side that reads another status, and what is known of TRGT's count at the gene. The status
itself is not changed: read the call with the mark in mind. **Aberrant only** keeps such a locus
whatever its status, the page header counts the calls near a boundary, and a genome track says it in
the locus's tooltip.

**Count correction.** QA can have a correction recorded for a locus, in repeats, with a reason: an
administrator enters it on the admin page **Repeat catalogue**. No locus has one until QA enters it.

- CoGA adds it to TRGT's count before the count is classified. The call shows the corrected count with
  TRGT's own in brackets, *17 / 36 (TRGT 18 / 37)*, and the card's **Count correction** line gives the
  correction and its reason.
- The status, the mark, the genome tracks and the signed record all use the corrected count. A
  correction does not lift the mark.
- Signing out freezes, beside each call, the corrected count, TRGT's own count and the mark, and for
  each locus QA's record: the correction, the reason, by whom and when. A correction changed after
  sign-out makes the report say the repeat expansions changed since.

### Paraphase

Some genes lie in regions with nearly identical copies, such as *SMN1/SMN2* or *PMS2*, where standard
variant calling fails. The **Paraphase** page shows, per locus, what Paraphase found there for each
member: the copy number, and a status read from a catalogue of medical regions.

- Where the catalogue has a rule for the locus, the copy number reads as *Normal*, *Carrier* or
  *Pathogenic*, or as *Review* when it fits none of them.
- At a locus without a rule, a copy-number change or a fusion reads as *Review*. A change is a copy
  number outside the normal range the catalogue records for the locus (6 for *NEB*, 4 for a gene with
  its pseudogene).
- On chrX a man has one copy and a woman two, by the sex Paraphase infers, else the pedigree's. Without
  a sex, a chrX value is not called normal.
- A field without a fixed normal value (*highest_total_cn*) and a no-call are no change.
- At the *RCCX module* CoGA also reads Paraphase's label for each chromosome (*annotated_alleles*). A
  label that is not a normal allele, a number of labels other than two, or failed phasing reads as
  *Review*, whatever the copy number. CoGA never calls a carrier or an affected person there. Paraphase's
  own *TNXB* result, TNXB counted apart from its pseudogene TNXA, has a card of its own.
- The *CFH gene cluster* has three cards: one for each of the two segments Paraphase counts there,
  *CFH cluster segment A* and *CFH cluster segment B*, and one for the cluster as a whole, which holds
  both segments' fusions. One deletion or duplication shows on more than one of them, each with its
  own review.

**Copy-number changes and abnormal calls only**, ticked when the page opens, shows the regions with such
a change or with a member's call that reads *Pathogenic*, *Carrier* or *Review*: a fusion, or an RCCX
allele that is not normal, is reviewed without any change in copy number. Untick it to see every region.

Above the cards the page names each region of the catalogue that gave a member no answer: a *No-call*, or
a region that is not in the file under a name CoGA knows. An RCCX result with neither a copy number nor
an allele label is listed as a no-call too, though its card reads *Review*. The filters never hide this
list, and the page header counts the regions. As on the repeat page, any other call counts as an answer.

Each card leads to the region's genes. A region of one gene links its name to the gene page, *SMN1/SMN2*
links each gene in its name, and the *RCCX module* links *CYP21A2*, *TNXB*, *C4A* and *C4B* under
**Genes**. **How to read** opens, under the card, what the region is and how its calls read: what
*Normal*, *Carrier* and *Pathogenic* mean there, the caveat, and what each copy number and extra field
holds. For the RCCX module it adds how the module is built, Paraphase's allele labels, the CYP21A2
variant names with the form of CAH each usually gives, what failed phasing means, TNXB and C4; for the
CFH gene cluster, how its two segments lie and which genes a fusion in each removes. The guide
explains; it calls nothing. **Extra info** shows each member's technical readout, a list one item per
line, such as one RCCX allele per chromosome.

### Reviewing a repeat locus or a Paraphase region

Each repeat locus and Paraphase region has its own review, kept per family and reference assembly.
Its card has the controls of every variant card: **Review**, **Exclude** and **Report** toggle their
tag, and **Tags & notes** opens the review. There you give your classification on the type's own
scale, beside CoGA's status, which it never changes:

- a repeat locus: *Pathogenic expansion*, *Reduced penetrance*, *Premutation*, *Intermediate (grey
  zone)*, *Normal* or *Uncertain significance*;
- a Paraphase region: *Affected*, *Carrier*, *Risk allele*, *Normal* or *Uncertain significance*.

The ACMG class tags and VUS tiers are for small variants and are not offered here. A review that
already holds one lists it, marked, so you can untick it. The card shows your
classification as *Review: …*. It adds *Differs from CoGA's status* when the classification agrees
with none of the members' calls (a *Normal* where every call reads *Pathogenic*, say). A review is of
the locus or region, so a classification that fits one member's call is not marked. **Exclude** folds
the card to its heading; the card stays in the list, **Aberrant only** included.

CoGA freezes the calls a classification, or the **Report** tag, rests on when you save it. When the
calls change after that (a new import, a count correction QA recorded), the card says
*Changed since review*, and the tooltip names what changed. It says *No call since review* when the
family holds no call there any more. A save of tags or a note alone keeps the calls your classification
rests on. Sign-out checks them again (see *Clinical report*).

### mtDNA

On the **mtDNA analysis** page, each sample's row in the family summary gives its mean chrM depth, the
share of chrM covered, and a QC status judged against the lab's limits (**Sequencing QC thresholds**).
The depth comes from one coverage track that holds read depth: the sample's coverage BED when it was
declared as read depth, otherwise HiFiCNV's depth where the import stored it as read. These never
count: WisecondorX's and QDNAseq's bins, HiFiCNV's normalised depth and a coverage BED declared as a
log2 ratio (they hold log2 ratios, not depths), and a coverage BED that does not say what it holds. A
sample without a track of read depth shows the depth of its chrM calls, and the page's QC notes name
each track left out and why.

Each variant's **Transmission** reads the proband's maternal line, with the mother the pedigree
links to the proband: *Maternal transmission* when the proband and that mother carry it, *Not seen in
mother* when a mother with mtDNA data was looked at and does not, and *Mother not assessed* when there
is no such mother. The proband is a person: a variant in one of their tissues alone (samples linked as
the same individual, such as blood, muscle and liver) is the proband's, so in a singleton sampled in
three tissues it reads *Mother not assessed*, not *Family private*.

The genotype grid of each variant puts a person's samples together. With a tissue recorded, or a
person sampled more than once, it names each sample's **Tissue**; ↳ marks another sample of the person
above it. **0–100%** draws every sample's heteroplasmy on one scale: the dot is the level, and the line
its 95% interval at the depth read. That interval covers the sampling of the reads alone, not the bias
of the assay, so a low level can still be an error at any depth.

**Level** says how the samples compare, and two filters list the variants it says it of:

- **Differs between tissues**: two samples of one person whose intervals do not overlap. Two samples
  recorded as the same tissue are not compared.
- **Rises from mother to child**: a sample of the child above every sample of the mother. The mother's
  and the child's tissue can differ, which changes the level by itself: compare the same tissue where
  you can.

Two samples that are both homoplasmic (95% or more), or both below 2%, count as the same. A sample with
mtDNA data and no call of the variant counts as below 2%; a no-call is not compared.

Where the callset was annotated by mutserve, the card also gives **MutPred** (how likely the
amino-acid change is to harm the protein, 0 to 1) with the mtDNA selection score made from it (0 to 3),
**NUMT** (in how many nuclear copies of mtDNA the change was seen; reads from such a copy can look like
a low heteroplasmy) and **Low complexity** (the change lies in a stretch of four or more of the same
base). They are information: no ACMG criterion reads them.

Each mtDNA variant has the same review as a small variant, and its card the same controls:
**Review**, **Exclude**, **Report**, **Tags & notes** and **ACMG classify**. It is one review: the
same variant on the **Small variants** page shows the same tags and note, and **Report** puts it on
the report with the other reported small variants. **ACMG classify** on a variant from the **mtDNA
analysis** page uses the mitochondrial rule set.

A card links to IGV, the chromosome view, OMIM (for a variant in a gene), MITOMAP and VarSome. VarSome
opens the variant on the revised Cambridge Reference Sequence, whatever the family's assembly. A
single-base change that alters the protein of one of the 13 protein-coding genes also links to
MitImpact, which holds only such changes.

[ACMG classification reference (including the CNV classifier)](/docs/reference/acmg-classification "further-reading")

### Gene coverage

A negative result only means something in a gene that was read deep enough. The **Gene coverage** page
lists the genes in which a member was not fully assessed, of every panel this analysis applied, or of one
panel you choose, the panels requested for it listed first. First come the genes in which someone carries a (likely) pathogenic variant while
someone was not fully assessed: for a couple, the genes in which a partner's negative result may not be
one. Tick **Fully assessed genes too** to see the others.

- *Assessed*: every exon base was measured, and every region over the exons reaches the upper depth.
- *Partly assessed*: anything between. The depth of the shallowest region and the measured part of the
  exons say why.
- *Not assessed*: no region over the exons reaches the lower depth, or nothing was measured there.

The page names both depths, and the QC profile each came from. They are *provisional* (20x and 10x) until
the lab sets them under **Sequencing QC thresholds**.

> **What the depth does not show.** Each depth is a mean over a region the pipeline measured, some hundreds
> of bases long in a whole genome: a drop within a region does not show. The exons are those of the gene's
> main transcript, untranslated parts included. A man's one X is not corrected for. A gene CoGA's gene
> reference does not know counts as not assessed. A depth does not judge the result of Paraphase or the
> repeat caller. At a gene one of them reads too, the page says in whom it gave an answer (*Also read by
> the repeat caller in PROBAND*) and in whom it did not (*No repeat result for MOTHER*). A gene with
> several repeat loci or Paraphase regions counts as read only with an answer at each.

The page shows for the packages whose QC holds a depth per region; a member without one is named. It
holds no sign-out, but the signed version freezes it.

### Variant summary

**Variant summary**, the last link of the family's analyses, describes all the variant data the
family holds. It is shown when the family has any. A row of tabs at the top has one tab per kind of
data the family has, and the page shows one kind at a time: the first tab opens, and a click on
another shows that kind instead. The figures describe the calls. No filter, classification or
sign-out reads them.

- **NIPT-M**, first, for a monogenic NIPT family: the plasma's sites as the NIPT analysis classes them,
  with the NIPT page's fetal fraction, filters and categories. The plasma's GT is no genotype (Mutect2
  writes 0/1 on every call, and the plasma holds the mother's and the fetus's DNA), so the genotypes
  come from the allele fractions.
  - The fetal fraction, the sites grouped, the fetal sex, paternity, and what the assay's artefact
    list did: the alleles removed, how many of the alleles it lists are in this family, and those
    kept in because ClinVar may call them pathogenic or they are common. An empty list says so.
  - *Mother and fetus*: the groups one under another, by the mother's genotype and then the fetus's,
    each with its sites and share, the plasma allele fraction its category predicts beside the median
    observed, and the share classified with a confidence of 0.99 or more. Each group can be split by
    the father's genotype or the variant class.
  - *Plasma allele fraction*, in bins of 0.01. *Per group* gives each group a row on its own scale,
    so a small group reads as well as a large one, with a dashed line where its category is expected
    and a triangle at its observed median. *All sites* stacks the groups, with numbered lines where
    the categories are expected; a hom/hom peak far above the rest is cut, its full count beside it,
    so that the other bins can be read (the log scale shows it whole). Peaks off their lines mean the
    fetal fraction or the classes do not fit. Hover a bin for its sites.
  - *Transmission by chromosome*: per autosome, the father's het and hom-alt alleles the fetus
    inherited, the mother's het alleles, and the fetus's hom-alt sites. An autosome where none of a
    parent's alleles reached the fetus over at least 20 sites is marked: it can point to uniparental
    disomy or a deletion. CoGA does not call UPD.
  - *Calls and the father's genotypes*: the plasma calls through the quality filter and the artefact
    list, the caller's own FILTER (Mutect2's somatic filters flag many germline calls; the analysis
    does not use them) and the father's genotype from his allele fraction.
- **Small variants (SNV/indel)**, counted from the family's own callsets. Imputed genotypes (GLIMPSE2)
  and chrM are left out; chrM is under mtDNA. Each variant counts once, even when two callsets hold it.
  In a monogenic NIPT family the plasma's and the father's heterozygous and homozygous counts are left
  out (their GT is no genotype): the NIPT-M tab classes them.
  - *Per sample*: variants, heterozygous and homozygous, the het/hom ratio, SNVs, insertions,
    deletions and other changes, the transition/transversion ratio, and the share that passed the
    caller's FILTER.
  - *Consequences*: each variant under its most severe consequence over all its transcripts, in the
    groups of the small-variant filter, with the total in the coding sequence. The small-variant
    search may name another transcript of the same variant.
  - *Per chromosome*: each member's heterozygous and homozygous variants, and the homozygous share.
    The [Sample QC](/docs/user-guide/sample-qc) lists the homozygous stretches themselves, read from
    the genotypes.
  - *Call quality*: histograms of each member's genotype quality, depth and, for heterozygous calls,
    allele balance. These count calls, so a variant two callsets hold counts twice.
  - *Mendelian inconsistencies*: for each child with both parents in the family, per callset and
    autosome. It counts the sites where all three have a biallelic diploid call, and those no
    transmission explains: the father's allele missing, the mother's, or from neither parent. These
    counts describe the calls; the [Sample QC](/docs/user-guide/sample-qc) reads the genotypes
    themselves for homozygous stretches and parental origin. In a callset of one file per sample a
    site where one member's file holds no record is not counted here.
- **Structural variants**, from every caller, HiFiCNV's copy-number calls included: per member and
  type, per chromosome and type, sharing between members, and length histograms. WisecondorX's
  and QDNAseq's segments count by the gains and losses CoGA calls from them.
- **Repeat expansions**, **Paraphase** and **Mitochondrial DNA**: each member's calls by the status
  its analysis page gives them, and for mtDNA the haplogroup, the mean depth and the heteroplasmy
  classes.

A tab loads when you first open it, and keeps its figures when you switch away and back. One that
could not be loaded says so and offers *Retry*; the other tabs still work.

### Ancestry PCA (exploratory)

**Exploratory — not for clinical use.** The **Ancestry (exploratory)** section, at the end of a
family's **Sample QC**, places its individuals beside public reference populations on four principal
components: genetic similarity, not an ancestry percentage or an ethnic identity. It is outside
CoGA's intended purpose, has not been validated, and is never part of the sign-out or of the signed
record. It reads the family's stored GRCh38 callsets, measures whether each covers a genome, an
exome or only part of the markers, and is calculated again automatically when the genotypes change.
For one individual you can choose another callset, give the regions of a gene panel or a BED file,
include an embryo or leave the individual out.

[Ancestry PCA reference](/docs/reference/ancestry-pca "further-reading")

### Carrier couple

A family with an **Expanded carrier screening** has the **Carrier couple** page. It puts side by side what
the two partners carry: small variants, SVs, Paraphase results and repeats together. It is a fixed screen,
without filters. It reads the genes of the gene panel requested for the screening, else of *BeGECS v3*, in
the version CoGA holds, and *CYP21A2*, *DMD*, *FMR1* and *SMN1* whether the panel lists them or not. The page
names the panel and its version and ends with the criteria it read by. Without a requested panel and
without *BeGECS v3* in CoGA, or without two partners, it says so and shows no result.

Read it from the top:

- **Not everything was read** names, per partner, a kind of data that was not loaded, the number of genes
  without enough depth, and the genes in which Paraphase or the repeat caller gave no answer. It names the
  genes in which no SV is read too, those without a coding transcript, such as an RNA gene. Such a gene is
  not a gene without a finding.
- **At risk**: both partners carry a disease-causing finding in the gene, of one kind or of two (a small
  variant in one, a deletion in the other); or either partner, man or woman, carries one on the X
  chromosome.
- **To assess**: the same once an uncertain finding turns out to cause disease; or one partner carries a
  disease-causing finding and the other was not fully read in the gene, or has an SV there that is not
  counted.
- **Not on the panel**: what was found in a gene the panel does not hold. Only these findings were read
  there, not the whole gene.

A finding of one partner alone, in a gene the other was fully read in without anything found, is no finding
for the couple and is not listed.

| Kind | Disease-causing | Uncertain |
| --- | --- | --- |
| Small variant | Class 4 or 5, or ClinVar (likely) pathogenic without a class of your own | Every other variant the *Expanded carrier screening* preset keeps |
| SV | Class 4 or 5 | Damages the gene and is no more common than 5% in the population |
| Paraphase | *Carrier* or *Pathogenic* | *Review* |
| Repeat, at a recessive or X-linked locus | A pathogenic allele or a premutation (*FMR1*: from 55 repeats) | Up to 3 repeats below one (*FMR1*: 52 to 54), or a call to review |

Click a finding to open it on its own page, and review it there: this page reads the review. A class 1 or
2, or the tag *Exclude*, takes the finding out of the reading but leaves it in view, marked *Not counted*.
The page names the genes that left the lists that way. The review of a repeat locus or a Paraphase region
is of the family and does not say which partner it is of, so *Normal* there sets the results of both aside.

An SV that was seen by depth alone, flagged by its caller or read too few times is *Not counted* either,
with the reason. The number of other families in CoGA with an SV is shown and leaves no SV out. *HBA1* and
*HBA2* have four copies together and are read as one gene: two partners who each miss one copy are no
finding, so one of them must have at most two, or carry another finding there.

Sign-out freezes this page into the signed version, with the panel version, the criteria and what was not
read. A small variant under *At risk* that nobody reviewed is then listed under *Unfinished reviews*, and an
outcome of no or an uncertain risk asks for a reason while a gene is *At risk*.

> **What this page cannot exclude.** Two copies of *SMN1* on one chromosome read as a normal copy number
> while the person is a carrier (2+0). A condition from one variant in each of two genes, such as *GJB2*
> with a deletion of *GJB6*, is not read as a pair. Mitochondrial DNA is not part of the screen. The page
> gives no residual risk.
