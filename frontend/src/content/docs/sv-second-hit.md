# SNV + SV compound heterozygosity (cross-type second hit) — reference

Recessive disease is often caused by **two different kinds of variant in the same gene**: a small
variant (SNV or indel) on one allele and a **structural variant** (SV) on the other. The most important
case is a **heterozygous SNV plus a deletion**: the deletion removes the other copy, so the SNV is in
fact on the only copy left.

Small and structural variants are filtered on separate pages, so these pairs are easy to miss. CoGA
flags them on the small-variant page and lists them there as compound-het pairs. The structural-variant page
names the same second hits from the SV's side. How to use the filter is in the [user guide](/docs), section
*Small-variant prioritisation*.

---

## What you see

A small variant whose gene **an SV overlaps** carries an **SV badge** next to the gene name:

- the SV type and count, for example `SV: DEL` or `SV: DEL, INS ×2`;
- a **phase chip**, `trans` or `cis`, when a phase was decided; a `✓` on the chip means the phase comes
  from read phasing;
- red styling for a deletion, stronger when it is **in trans with the SNV**, which CoGA calls
  *effectively biallelic*;
- grey, with **not counted**, when none of the SVs counts as a second hit. The explanation says why.

Hover or focus the badge for the explanation: the SV zygosity in the affected members (`het`, `hom` or
`mixed`) and how the phase was decided. When several SVs overlap the gene, it lists up to five, each
with its position, zygosity, phase and, where it does not count, the reason; the most telling first.
The badge links to the family's structural variants over the same span, in a new tab.

---

## The pair in the list

*Compound heterozygous*, *Recessive* and *All, compound het grouped* list a small variant and an SV as a
pair, in the frame of their gene, beside the pairs of two small variants. The presets *Phenotype priority*,
*Compound het*, *Recessive broad* and *Any affected* set one of these. The frame shows the small variant's
card, the SV with a link to it, how common the SV is, and a line for each pair with its phase:

- *Variant 1 + deletion of exons 3–5 of 27 · In trans · by segregation* (or *read-backed*);
- *… · Only copy: the other copy is deleted*, for a small variant called homozygous inside the deletion;
- *… · Not resolved by reads or segregation*, when neither can tell. The two may then sit on one copy, which
  leaves the gene a working copy. This is the usual answer without both parents.

A pair needs an SV that counts as a second hit (below), in the gene that the small variant's card names. Every
affected person has both, and no unaffected person has both. An affected person without a call of one of the
two, as when their SV file is not loaded, counts as not having it, and there is no pair. These are no pair
either:

- the two in **cis**;
- **one change that both callers found**, such as a deletion of 60 bases (below);
- a small variant called **heterozygous inside the deletion**: the calls contradict each other;
- a small variant or an SV on **both copies**, but for the only copy above;
- a male's variant on chrX or chrY outside the pseudo-autosomal regions.

A variant without a pair keeps its SV badge. In the ranking a variant of such a pair weighs
as compound heterozygous.

The pair has no review of its own. Review the small variant here and the SV on the structural-variant page.

When the SVs cannot be read, the page says that pairs with an SV are missing, and so do the name and the
warning of a CSV export of *Compound heterozygous* or *Recessive*. The CSV column *SVs in the gene* gives
each SV with its phase, or the reason it does not count.

---

## From the SV's side

On the structural-variant page, an SV that counts as a second hit (below) has a line such as *Second hit in
BRCA2*, on its card and in the table column *Second hits*. It names what hits the other copy of that gene, or
may:

- the **small variants** that pass the cut-offs of the *Compound het* preset (below);
- any **other SV** that counts in that gene. The same conditions hold as for a small variant: every affected
  person has both SVs, no unaffected person has both, and they are not in cis.

Each has its phase, in the words of the pair above, and a link that opens it in a new tab. Those in trans come
first. The line names three; *+2 more second hits* opens the rest.

An SV without the line has no second hit by these rules, or does not count as one itself. The badge of a small
variant in the gene says which SVs do not count, and why.

The cut-offs of the *Compound het* preset are fixed here, whatever filters you use on the small-variant page:

- HIGH or MODERATE impact on the canonical transcript, or a SpliceAI score of at least 0.2;
- at most 2 % in gnomAD, and at most 1 other family in CoGA;
- or (likely) pathogenic in ClinVar, whatever its impact and frequency;
- in every affected member GQ at least 15, depth at least 6, allele fraction at least 0.18 and 3 ALT reads.

A small variant outside them is not named on the SV, and can still pair with it in a search with wider filters.

**One SV that two callers found** is one hit. CoGA never names it as its own second hit, also when the callers
give it another type. When such an SV is the second hit of another, it is named once per caller; hover over the
name for the place and the caller.

In the ranking, an SV with a second hit weighs as compound heterozygous, as the small variant of a pair does.
The CSV has the column *Second hits*. When the second hits cannot be read, the page says so, and the table and
the CSV say *not read*.

---

## In the signed analysis

When you report both variants of a pair with an SV, the signed analysis holds the pair under *Second hits*: the
gene, both variants, the phase, what the phase rests on, and the cut-offs both passed. A pair of which one
variant is not reported is not in it. The check of a signed version compares the pairs: it reports a change when,
for example, a parent's data show later that the two are in cis, or when a variant has become too common in CoGA.

An SV that is too common counts here only when the review in this analysis gives it class 4 or 5, not by a review
in another family: the signed analysis is the same for everyone who reads it. To have such a pair in it, classify
the SV in this analysis.

---

## Which SVs count as a second hit

An SV counts only when all of this holds. The badge shows an SV that does not count, with the reason.

1. **It damages the gene.** It removes a copy of an exon, breaks the gene, or changes an exon. The gene
   is read on its transcript in CoGA's gene reference, as on the structural-variant page, not from the
   gene list in the caller's file. These do not count:
   - an SV that lies in an intron only, unless it is a breakend, which cuts the gene;
   - a **gain that leaves a working copy**: a duplication of the whole gene, or one with an end outside
     it. A duplication that lies within the gene breaks the copy it is on and counts;
   - an inversion around the whole gene;
   - a CNV whose stored copy number shows no copy lost or gained.
2. **An affected person carries it**, in any of their samples. A parent's own SV does not count.
3. **There is another copy to hit.** Mitochondrial DNA has none, and a male has one copy of the genes on
   chrX and chrY outside the pseudo-autosomal regions.
4. **The call is sure enough.** In at least one affected person it passed its caller's own filter and has
   at least **4 supporting reads**, where the caller gives them. A loss or gain seen by **depth alone**
   (WisecondorX, QDNAseq) is a hint: it is shown, and never makes a pair.
5. **It is rare enough.** Its population frequency is **below 1 %**, and **at most 3 other families** in CoGA have the
   same SV. An SV without a population frequency is judged on the families alone. Two kinds count however
   common they are: a loss or gain that covers at least half of a **known syndrome's region**, and an SV
   classed **4 or 5** in this family or in another family you may open.

Only the SVs of the analysis in view are read. One SV that a caller wrote in the separate files of two
siblings counts once and gets one verdict.

## The filter

In the small-variant filters, the **Structural second hit** section has an **Also hit by an SV**
switch. It keeps the variants in genes with an SV that counts, and combines with every other filter
(for example the Mendeliome panel, a frequency cut-off and a consequence).

A line above the results says how many SVs that is, and how many SVs that damage a gene in an affected
person were left out for their quality or frequency. When the SVs cannot be read, the search is refused
and says so; it never shows an empty list as if no SV hit a gene.

The filter reads genes. A variant it keeps can still have a grey badge, when its own call contradicts the
deletion or the SV is the variant itself (below).

---

## trans or cis

An insertion or deletion of about 50 bases or more can be in both lists: the small-variant caller and the SV
caller each found it. That is **one hit, not two**. The SV then does not count for this variant, and the badge
says *the same change as this small variant*. CoGA reads them as one change by the rule for one SV called
twice: two deletions that overlap by 80 %, or two gains of a like length within 1 kb.

A second hit completes a recessive genotype only if the two variants are on opposite alleles (in
trans). Every other SV that damages the gene gets its own phase, from the first of these that gives one.

**1. By the place**, for a small variant that lies inside a deletion. One copy is left there.

- Called **homozygous**, the variant is on the only copy left: **in trans** with the deletion.
- Called **heterozygous**, it contradicts the deletion, because two alleles need two copies. One of the two
  calls is wrong, or the deletion is not in every cell. The deletion then does not count for this
  variant, and the badge says so. Look at both calls in IGV.
- Any call inside a deletion of **both copies** contradicts it too.

**2. By read phasing**, when the SVs were phased upstream (for example long-read calling with Sniffles2
and HiPhase or LongPhase). If the SNV and the SV share a phase set in an affected member, CoGA reads
trans or cis directly. A cis in any affected member wins: it leaves that member an intact copy. A call
with one allele missing (a half call such as `.|1`) does not show which copy carries the variant, so the
phase then comes from the family.

**3. By segregation**, from the family's genotypes. Every affected member must be heterozygous for the
SNV and carry the SV. Then:

- **cis** when an unaffected member carries both variants: either both sit on one copy in this family,
  or that member has the same genotype without the disease.
- Otherwise CoGA traces each affected member's two variants through their parents in the pedigree. A
  parent who lacks a variant did not pass it on, so the child's copy came from the other parent. Failing
  that, a variant goes to the only parent known to carry it.
  - One variant from each parent gives **trans**. One sequenced parent who carries one of the two and
    lacks the other is enough: the other variant then came from the other parent.
  - Both from the same parent gives **cis**, but only when both parents are known for both variants.
- **unknown** in every other case. A sibling or other relative who carries neither variant says
  nothing about the phase. Neither does a variant that both parents lack (de novo): it may sit on
  either copy.

The tracing follows these rules:

- For the small variant, a reference call counts only with at least 8 reads behind it, where the call
  reports its depth. A missing call or a no-call is not a reference call.
- For the SV, a parent is read as the *Inheritance* on the structural-variant page reads them, so the two
  never contradict each other. A parent carries it with a call in the same row, or with a call of their
  own by the same caller and of the same type that overlaps it by 80 % (an insertion or breakend: within
  1 kb). A parent lacks it only where NeedlR looked for it and found no read (`./.` with no supporting
  read). A missing call of any other caller says nothing.
- Each SV is traced on its own: the gene's other SVs say nothing about it.
- A male is not traced on chrX or chrY outside the pseudo-autosomal regions, where he has a single copy.

Two small variants in the same gene (SNV + SNV) are phased the same way, half calls included: by read
phasing first, and otherwise by segregation. The pair's line in its gene says *In trans · read-backed* or
*In trans · by segregation*. A pair in cis is not shown: it cannot be the recessive cause.

### The gene's phase

The chip sums up the SVs that count:

- a **deletion in trans** with the SNV makes the gene *effectively biallelic*, whatever the other SVs
  are: a duplication in cis beside it does not hide it;
- otherwise the chip says `trans` when any of them is in trans (a compound-heterozygous candidate), and
  `cis` only when every one is in cis, with a `✓` only when every one is in cis by read phasing;
- otherwise there is no chip: an SV whose phase is unknown may sit on either copy.

A **deletion** is an SV that removes a copy: a `DEL`, with any subtype (`DEL:ME`), a `LOSS` or
`CNV_LOSS`, or a `CNV` unless the copy number stored for its carriers shows no copy lost. A CNV with no
stored copy number may be a loss and counts as one. The structural-variant ranking reads a deletion the
same way.

---

## How matching works

- A small variant is matched against **every gene it overlaps**, not only its main annotation, so the
  badge and the filter agree. The badge names the first of them in which an SV counts. A pair reads only
  the gene the variant's card names.
- CoGA works out *which genes the family's SVs hit* the first time you open the family's small variants or SVs.
  Any change to the family's SVs (a package import, an SV file uploaded for one sample, a deletion) or to
  the gene reference makes the next open work it out again.
- Reviews and the number of other families are read at every open, so a class 4 or 5 or a new family
  changes the badge and the pair at once.

---

## Caveats

- A badge that counts, or a pair, is a lead, not a conclusion. Review the SV itself (type, size, quality,
  breakpoints) on the structural-variant page before acting.
- Only protein-coding genes are read. An SV over a non-coding RNA gene gives no badge.
- An `unknown` verdict does not rule a pair out: it reflects the evidence available, which is limited
  in small families, duos and singletons.
- A `cis` from an unaffected member who carries both variants assumes that member is truly unaffected.
  For a late-onset or incompletely penetrant disorder, check the variants yourself: such an SNV + SNV
  pair is not listed as a pair.
