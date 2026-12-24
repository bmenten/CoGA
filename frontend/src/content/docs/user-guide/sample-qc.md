Open a family and press **Sample QC** to check that the samples are who the pedigree says. A swapped
tube, a wrong parent, a mislabelled sex or unexpected relatedness quietly invalidates everything
downstream, so run it before you interpret.

It estimates the contamination of each sample whose own genotypes were called (not of imputed genotypes, a
maternal plasma or a monogenic NIPT's calls) but does not judge it: no cut-off is set yet. Some results
can be a sign of it, among other causes: a high Mendelian-error rate, or heterozygous calls on a man's X
that leave his genetic sex indeterminate or female. Neither a pass nor a low estimate rules contamination
out.

The page first works out what kind of case it is and runs only the checks that fit:

- **Family with parents** — sex, relatedness against the pedigree, Mendelian errors.
- **Shallow-WGS PGT** — embryo sex and parentage (each embryo a child of both parents), Mendelian
  errors.
- **Monogenic NIPT** — paternity, fetal sex, parent sex and a check of the cfDNA categories, one
  pregnancy at a time: in a family of several, choose it in the analysis list beside the family name.
- **Conventional NIPT** — no check: ccnv's output holds no genotypes, and the fetal sex is known only
  from the analysis, as an embryo's is in PGT.
- **Carrier couple** — sex per partner, and that the two are unrelated.
- **Single sample** — sex only.

Two samples linked as the same individual count as one person here: one person sampled twice is a
single sample, a couple with a partner sampled twice a carrier couple. The two samples of one person
are compared in every kind of case, a single sample's included (see *Relatedness vs pedigree*).

The checks read the family's genotypes (*Read from* in the header names the call set and the number
of sites). A genotype with a quality (GQ) below 20 counts as a no-call.

### Reading the page

- **The verdict** at the top — the worst of the checks. A check that could not run counts as a
  warning, never as a pass. A note names each sample whose sex could not be checked.
- **Pedigree & sample integrity** — each person's symbol carries a ring and a badge: green ✓ pass,
  amber ! warning, red ✕ fail. A check that could not run counts as a warning here too. A person drawn
  with several samples (linked as the same individual) carries the worst of its samples. Hover a symbol
  for the reason.
- **Family members & per-sample checks** — recorded sex against genetic sex, and the Mendelian-error
  rate. The genetic sex carries green ✓ when it matches the record, red ✗ when it does not, amber !
  when it could not be confirmed and grey ? when it was not checked. Hover a cell for the reason. A
  sample without X genotypes (for example in a PGT family) is sexed from its reads by the pipeline's
  ngs-bits; the reason says so. An embryo has sex `0` (unknown) in the family's PED: its genetic sex
  shows the sex its data indicate, with ✓ (*Embryo's sex not recorded*), and amber ! when the
  data tell no sex or when a gain or loss of more than 10 Mb was called on its X or Y (X0 and XXY read
  as an ordinary female and male otherwise): judge its sex chromosomes on its tracks. *Contamination
  (estimate)* is the share of the sample's DNA estimated to be someone else's. It counts read errors too,
  so compare it with samples of the same sequencing, depth and caller. A low estimate does not rule
  contamination out: with much foreign DNA, or few reads a site, the sites that show it do not count, and
  the DNA of a parent or child reads about half. *Not estimated* means that the sample has fewer than 500
  usable sites. The sample's status leaves it out.
- **Relatedness vs pedigree** (**Parentage (embryos ↔ parents)** in a PGT family) — each pair's
  inferred relationship, kinship and IBS0. A pair that contradicts the pedigree, including parents who
  look related, is outlined: red for a fail, amber for a warning. A first-degree pair reads as
  parent–child when its IBS0 is below an eighth of the IBS0 of the family's unrelated parents, or
  below a fixed 0.8% without them; otherwise as siblings. The pair's message gives the cut. Two samples
  recorded as the same individual pass when their genotypes look a duplicate (*Duplicate / same
  individual / MZ twin* in the legend), and fail otherwise: a possible sample swap. Too few shared
  sites to compare them is a warning that stops sign-out until someone records a reason. A maternal plasma is
  never compared: it is a mixture of the mother's DNA and a fetus's, so two plasmas of one woman are one
  person but are never expected identical. What the pedigree
  records of a person (its parents, children, siblings, co-parent) is expected of each of its samples,
  with each sample of the other person. Further relatives are compared by their degree, read from
  the recorded parents: a grandparent, half-sibling, aunt or uncle as second degree, a first cousin
  or great-grandparent as third. A recorded second-degree relative passes when it looks second or
  third degree, is a warning when it looks like a sibling and fails when it looks unrelated. A
  recorded third-degree relative passes when it looks third or second degree and is a warning when
  it looks unrelated. The message names the reading. A member joined by `related_to=` passes as any
  relative up to the third degree and is a warning when unrelated.
- **Paternity**, **Fetal sex** and **cfDNA category QC** — for a cfDNA family.
- **Sequencing & embryo QC** — under its own heading in the per-sample table: each sample's sequencing
  QC as its pipeline reported it, one column per measure. These are mean depth (over the targets for
  long-read adaptive sampling) and alignment and, for a
  PGT embryo, its allele drop-out (ADO) and drop-in (ADI) and its Mendelian concordance with its parents
  before and after imputation: the numbers of the pipeline's dashboard. A value outside the lab's
  cut-off shows its verdict; a value without a cut-off is shown, not judged. **Seq. QC** is the
  sample's worst. A sample sequenced in more than one analysis (short-read and then long-read WGS)
  shows each analysis's value, named, each judged against that analysis's cut-offs. These values do
  not change the sample's status or the overall verdict, and do not stop sign-out. The signed report
  records every value.
- **KING φ** — in a PGT family, the pipeline's own kinship of a pair, in the cell of the relatedness
  matrix. No check judges it. **≠** marks a pair the pipeline places in another degree than CoGA, and a
  note under the matrix gives both values.
- **Depth per chromosome** — for a whole genome, each chromosome's mean depth over the median of the
  sample's autosomes: about 1 for two copies, 1.5 for three, 0.5 for one. A plot sets X against Y, with
  the recorded sex as symbol. No check judges these values and the signed report does not hold them. An
  even row does not exclude an aneuploidy. The plot can show a sex-chromosome finding nobody asked for:
  handle it as an incidental finding.

- **Homozygous stretches and parental origin** — under the depth per chromosome, a strip per member
  with its long homozygous stretches (at least 5 Mb) along chromosomes 1 to 22, and a table that
  opens each one in the chromosome view. The share of the autosomes they cover is read for the
  relatedness of the member's parents: the page names every relationship that share can fit, never
  one alone, beside the shares a child of first cousins, of second-degree relatives and of
  first-degree relatives is expected to hold. From the share of second-degree relatives (about
  12.5%) the page marks it a **sensitive finding**: follow the laboratory's written policy before
  you discuss or report it. A child of first cousins is named without that mark. For a child whose
  father and mother are both sampled, a region where it shows one parent's alleles alone is marked
  as a **possible uniparental disomy**, or as a **deletion** of the other parent's copy when the
  depth there is low; a possible uniparental disomy asks for a reason at sign-out, since only
  another method confirms it. Nothing here is a conclusion: no check reads it, no verdict changes,
  and the sentence beside every result says what it cannot show (mosaic uniparental disomy, short
  stretches, chromosome X). An empty result excludes neither uniparental disomy nor related parents,
  and *not read* and *not assessed* are said apart from it. The limits are provisional, and the
  signed report holds the reading with them.

> **What to do with a warning or a fail.** A fail points to a real problem: re-check the sample sheet,
> the pedigree and the genotypes before you interpret. A warning usually means too little data to decide
> (few informative sites, a low fetal fraction, a check that could not run); it weakens the analysis but
> does not invalidate it. A fail, or a check of the pedigree or of a sample's identity that could not run
> (a NIPT parent's sex, for example), also stops sign-out until someone records a reason.

[Sample-integrity QC reference (checks, thresholds)](/docs/reference/sample-qc "further-reading")
