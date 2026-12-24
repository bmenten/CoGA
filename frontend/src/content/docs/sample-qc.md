# Sample-integrity QC — reference

The **Sample QC** page (the **Sample QC** button on the family page) checks that a family's samples are
who the pedigree says they are. Run it **before** you trust any interpretation. It catches sample swaps,
wrong relationships, wrong-sex labels and consanguinity — problems that quietly invalidate a variant
call or a segregation analysis. It also shows an estimate of each sample's contamination, which no
check judges (see *Contamination estimate*).

How to read the page: [user guide](/docs), section *Sample-integrity QC*. This page holds the checks and
their thresholds.

---

## Why it is application-aware

CoGA serves several applications, each with its own notion of integrity. The page first works out the
application, then runs only the checks that fit it:

| Application | How CoGA recognises it | Checks |
| --- | --- | --- |
| **Family with parents** | a pedigree with parent–child links | sex · relatedness · Mendelian errors |
| **Shallow-WGS PGT** | a member with the embryo role (imputed genotypes) | sex · **parentage** (embryos ↔ parents) · Mendelian errors |
| **Monogenic NIPT (cfDNA)** | the family was created as a Monogenic NIPT family; a family of several pregnancies is checked one pregnancy at a time | **paternity** · **fetal sex** · **parent sex** · **cfDNA category check** |
| **Conventional NIPT** | the family was created as a conventional NIPT family | none: ccnv's output holds no genotypes, and the fetal sex is known only from the analysis (ccnv's call, in the cNIPT result), as an embryo's is in PGT |
| **Carrier couple** | two people the pedigree does not relate: no parent–child link, and no link of unknown degree that joins the two, or each of them to the same member | sex · confirmation that the two are unrelated |
| **Single targeted sample** | one person | sex only |

Any other family shape gets sex, relatedness and Mendelian checks where the data allows. The shape
counts people, not samples: two samples linked as the same individual are one person, so one person
sampled twice is a single sample, and a couple with a partner sampled twice a carrier couple. Two
samples of one person, neither a maternal plasma, are compared with each other in every application,
whatever its checks: a single sample's two samples too (see *Relatedness against the pedigree*).

Each call set is named by the caller that made it. The genotypes come from the family's direct calls:
Clair3's, DeepVariant's, GATK HaplotypeCaller's or GATK Mutect2's, in that order, then any other
caller's by name. Failing those, they come from a monogenic NIPT's per-sample calls; failing those,
from the imputed genotypes (GLIMPSE2). The Sample QC of one analysis's sign-out reads only that
analysis's own call sets, so a family sequenced both short-read and long-read checks each analysis
with its own calls.

### Which sites are read

The checks read a fixed sample of that call set's single-base (SNV) sites; an indel's genotype is
called with more error. A genotype with a quality (GQ) below **20** counts as a no-call, so the checks
read only calls the caller is at least 99% sure of. Unfiltered, a raw joint call set's low-depth
homozygous calls can make a parent and child look like opposite homozygotes at close to 1% of the
sites. A call set without a GQ (imputed GLIMPSE2 calls) is read as called.

- **Relatedness and Mendelian errors:** up to **90,000** sites spread over all 22 autosomes.
- **Sex:** up to **20,000** sites on chromosome X outside the pseudo-autosomal regions (the regions
  where a man has two copies). On an assembly other than GRCh37 or GRCh38 the whole X is read.

The sample must cover the whole genome. Siblings share both parental copies over about a quarter of the
genome, one over half and none over a quarter, in stretches tens of megabases long. Sites from only a
few such stretches measure only what the siblings share there, so two siblings could look like
duplicates or like second-degree relatives. The sample is pseudo-random but fixed: the same data always
gives the same sites, so a signed report holds the result the page showed.

---

## The checks

Each check returns **pass**, **warn**, **fail** or **not run**. The overall verdict is the worst of
them. A check that did not run confirmed nothing, so there it counts as a **warn**: the page never reads
*All sample-integrity checks passed* beside it, and a note names each sample whose sex could not be
checked. The overall verdict is **not run** only when no check could run at all.

### Sex

Genetic sex comes from the **heterozygosity rate on chromosome X**: a man (one X) has almost no X
heterozygotes, a woman many.

- 5% or less → **male**; 15% or more → **female**; in between → indeterminate (**warn**).
- At least **200** X sites are needed; with fewer the result is indeterminate (**warn**).
- A haploid call (`0` or `1`, as some callers write a man's X) counts as a homozygous site. A no-call
  or a half call (`./1`) is left out.
- A recorded sex that differs from the genetic sex is a **fail** — most often a sample swap or a
  mislabelled tube. No recorded sex is a **warn**.
- A sample with no called X site is sexed from its reads instead, if the pipeline gave a sex call (see
  *Sex from the reads*). Without one, its sex check is **not run**: its sex is indeterminate, and the
  overall verdict is at least **warn**.

#### Sex from the reads

A PGT family's genotypes are imputed for the autosomes only, so its samples have no X genotypes. The PGT
pipeline also runs ngs-bits *SampleGender*, which reads each sample's sex from the ratio of its reads on
chromosome Y to those on chromosome X. CoGA stores that call with the sample's sequencing QC when the
family is imported, under the analysis the package names. The check reads the call recorded for the
analyses it checks, else that of a package that named no analysis. For a sample without X genotypes, the sex check compares that call with the
recorded sex, graded as above: a match is a **pass**, a different sex a **fail**, and an indeterminate
call or no recorded sex a **warn**. The message says the sex was read from the reads, not the genotypes,
and quotes the ratio and the read counts. A sample with X genotypes is sexed from them, not from the
call.

An embryo's sex is rarely known before it is tested, so the family's PED gives it sex `0`. Such an
embryo **passes** with the sex its data indicate: *Embryo's sex not recorded; the reads indicate …*.
Data that tell no sex still **warn**. An embryo whose PED does record a sex is compared with it, as the
parents and the index are.

Neither the reads' ratio nor the genotypes tell one X from two, or XXY from XY. So an embryo with a gain
or loss of more than 10 Mb called on its X or Y **warns**, whatever sex was read, and the message names
the change: *Its copy-number calls hold a loss of 152.0 Mb on chrX; judge its sex chromosomes on its
tracks.* The calls are those listed beside the embryo's result (see *Each embryo's copy number* in
[Haplotype segregation](/docs/haplotype-segregation#each-embryos-copy-number)). CoGA gives no verdict on
the sex chromosomes. No warning does not mean that they are normal: an embryo without QDNAseq or
WisecondorX segments, a low mosaic and a change called in pieces of 10 Mb or less get none.

### Relatedness against the pedigree

Relatedness uses the **KING-robust kinship** coefficient (φ) with the **IBS0 rate** (the share of sites
where the two samples are opposite homozygotes). The kinship bands:

| Kinship φ | Inferred relationship |
| --- | --- |
| above 0.354 | duplicate or identical twin |
| 0.177 – 0.354 | first degree: **parent–child** when IBS0 is below the family's cut (below), otherwise **sibling** |
| 0.0884 – 0.177 | second degree |
| 0.0442 – 0.0884 | third degree |
| below 0.0442 | unrelated |

Over the whole genome, siblings' kinship stays close to 0.25, like a parent and child's. IBS0 tells
them apart. A parent and child share a copy everywhere, so their IBS0 comes from genotyping errors
alone. Siblings share no parental copy over about a quarter of the genome, and there they are opposite
homozygotes as often as two unrelated people. Their IBS0 is about a quarter of an unrelated pair's on
the same sites, and that depends on the call set: on a short-read genome about 8% for unrelated people,
so about 2% for siblings.

The family's parents are that unrelated pair. A first-degree pair reads as **parent–child** when its
IBS0 is below **an eighth of the parents' IBS0**, half what siblings are expected to show. Each
first-degree pair's message gives the cut, for example *IBS0 0.30% (parent-child below 0.99%, an eighth
of the parents' 7.90%)*. With more than one pair of parents in the pedigree, the median of their IBS0
is used. When there is no such pair, the cut is a fixed **0.8%**: only one parent was sequenced, or the
parents are recorded as relatives or look related (consanguinity), or they share too few sites. A sibling pair below the cut is
inferred as parent–child, and a recorded sibling pair accepts that as first degree.

Each pair's inferred relationship is compared with what the pedigree records of the pair. That is
read from the recorded parents, through every member in between, whether that member has genotypes
or is part of the analysis or not: a grandparent and a grandchild are second degree when the parent
between them was not sequenced too.

| The pedigree records | Pass | Warn | Fail |
| --- | --- | --- | --- |
| **Parent and child** | parent–child | | any other reading (swap or wrong parent) |
| **Siblings** | parent–child, sibling | | any other reading |
| **Second degree**: grandparent, half-sibling, aunt or uncle | second or third degree | sibling (*closer than the second degree; check the pedigree*) | parent–child, duplicate, unrelated (*possible sample swap or wrong pedigree*) |
| **Third degree**: first cousin, great-grandparent, great-aunt or great-uncle | third or second degree | unrelated (*the relationship is not confirmed*) | parent–child, sibling, duplicate |
| **Beyond the third degree** | third degree, unrelated | second degree | parent–child, sibling, duplicate |
| **A relative of unknown degree** (the PED's `related_to=`) | any degree up to the third | unrelated (*a distant relative, or a possible sample swap*) | duplicate |
| **Related through such a link**: a blood relative of the one member with a blood relative of the other, or two members linked to the same member | any reading but a duplicate | | duplicate |
| **The same individual** (two sample IDs of one person, such as a parent sampled twice) | duplicate (*Confirmed the same individual*) | | any other reading (*possible sample swap*) |
| **Nothing**: expected unrelated | unrelated | second or third degree | first degree, duplicate (duplicate, swap or consanguinity) |

Beyond the first degree a true pair can read one band off its own, and the message names the reading
(*Consistent with second-degree relatives — looks third-degree*). Which stretches of the genome two
relatives inherited spreads their kinship around its expected value by a fraction of the distance
between two bands, and the fewer sites the pair shares, the wider the estimate spreads again. A true
grandparent and grandchild read third degree now and then, which passes, and first degree seldom,
which warns; they hardly ever read unrelated, which fails, and then only on few shared sites. A true
first cousin or great-grandparent can
read unrelated, the more often the fewer sites the pair shares. So a second-degree pair is told from
an unrelated person, and a third-degree pair is not: the same reading fails the one and warns on the
other. Kinship does not tell two relatives of a similar degree apart either: an aunt in a
grandmother's place reads second degree too. How these bands hold on the laboratory's own families
is part of the validation (CLIN-10 in `docs/open-issues.md`).

The degree comes from the recorded parents alone. Two children who share a recorded parent and record
no differing other parent are read as full siblings, and their children as cousins; a parent only
one of the two records stays that one's parent alone. Two lines of descent add up: the child of
related parents is closer to the relatives they share. A pair that comes out closer than the second
degree without being parent and child or siblings (half-siblings whose other parents are sisters) is
compared as second degree; it often reads sibling, and the warning asks to check the pedigree, which
shows why. A relative whose connecting parents are not members of the family has no degree: record
the connecting members, or the link `related_to=`, which expects a relative of any degree up to the
third. A pair the pedigree does not relate at all is expected unrelated.

A link of unknown degree says that two members share blood, not how. So nothing is expected between
a blood relative of the one and a blood relative of the other, or between two members linked to the
same member (two relatives of the mother): such a pair passes on any reading but a duplicate. The two
parents of a child are the exception: a link that joins the two sides of a couple leaves them
expected unrelated, so their reading stays a check for consanguinity.

Every pair the pedigree relates is listed with its reading. A pair it does not relate is listed when
it does not read unrelated, and always for a couple and for the two parents of a child (*Parents are
look unrelated*). Two parents the pedigree records as relatives (cousins, say) are
compared with that relationship.

A maternal plasma is in no relatedness or Mendelian check: it is a mixture of the mother's DNA and a
fetus's. So two plasmas of one woman linked as the same individual (the plasmas of a monogenic and a
conventional NIPT, or of two pregnancies) are one person, but they are never compared for identity:
each carries its own pregnancy's fetus.

The pedigree is read per person: what it records between a sample of one person and a sample of
another (parent and child, siblings, a further relative, co-parents) is expected of every pair of
their samples. A mother
and her child each sampled twice give four parent–child pairs, and two children whose recorded
mothers are two samples of one mother are siblings. A maternal plasma has no relatedness check,
because it is a mixture of the mother's DNA and a fetus's, not because it may lack genotypes: its
link adds none.

A pair needs at least **1,000** shared sites; with fewer the result is a **warn**, not a false alarm.

**Parents and consanguinity.** A child's two parents are expected to be unrelated. The matrix always
shows that pair: it says that the *parents look unrelated*, or flags them when they look
related. Kinship does not tell distant relatives from unrelated people, so a pass is no proof. Other expected-unrelated pairs that pass are hidden to keep the matrix readable.

**A call set made one sample at a time.** The long-read pipeline calls a couple screened for
carriership one partner at a time, with no joint VCF. Where one partner's file has a record at a site
and the other partner's has none, the checks read the other partner as reference there, as a joint VCF
calls a covered site. A site without reads is read the same way, which lowers the kinship: on
low-coverage data an *unrelated* result does not exclude a relationship. The page then says so in a
note, with the share of the sites read at which each partner had no record, and the overall verdict is
at least **warn**.

### Mendelian errors

For each child with genotyped parents, the **Mendelian-error rate** is the share of sites where the
child's genotype cannot be made from one allele of each parent. With one genotyped parent, an error is a
child that shares no allele with that parent.

- 5% or more → **fail**; 2% or more → **warn**; otherwise **pass**.
- At least **200** informative sites are needed; with fewer the result is a **warn**.

A clear rate points to a swap, a wrong parent, contamination or genotyping noise. The **Review ROI
markers** page highlights impossible genotypes by the same logic.

### Contamination estimate

The *Contamination (estimate)* column shows how much of a sample's DNA is estimated to be someone
else's. **It has no cut-off yet: no check judges it, it changes no verdict and it stops no sign-out.**

Where a sample is homozygous for the variant allele, a read of the reference allele is an error or
comes from another person's DNA. How often another person carries the reference allele is known
(gnomAD), so the share of such reads gives the share of foreign DNA. The estimate is the average over
the sample's sites (the CHARR method, Lu et al., *American Journal of Human Genetics* 2023):

- **Sites:** up to 30,000 of the family's SNVs on the autosomes with a gnomAD frequency between 5% and
  95%, chosen in the same fixed way as those of the checks. A sample uses those it is homozygous for
  the variant allele at, with a GQ of at least 20, at least 20 reads and at most twice the median depth
  of all its homozygous sites with that GQ.
- **Fewer than 500 usable sites:** *not estimated*, with the number of sites. A callset without read
  depths or gnomAD frequencies has none.
- **No estimate** of a maternal plasma, which is a mixture by nature, of a member without calls, nor from
  imputed genotypes or a monogenic NIPT's per-sample calls. The column is absent when that leaves no
  sample.

Read it with care:

- **A clean sample does not read 0%.** Read errors and misplaced reads count too. How much depends on
  the sequencing, its depth and the caller, so compare a sample with others of the same kind and depth.
  With few reads a site, only the sample's deepest sites count, and misplaced reads weigh more there.
- **A relative's DNA reads low.** A parent or child holds one of the two variant alleles, so their DNA
  reads about half its share.
- **A low estimate does not rule contamination out.** With much foreign DNA, or few reads a site, the
  sites that show it are called heterozygous or with an unsure genotype, and they do not count. Look at
  the signs under *Sign-out and limits* as well. In simulated data the estimate reads:

| True share of an unrelated person's DNA | 2% | 5% | 10% | 50% |
| --- | --- | --- | --- | --- |
| Estimate at a mean of 30 reads a site | 1.9% | 4% | 6% | under 1% |
| Estimate at a mean of 18 reads a site | 1.6% | 3% | 4% | under 1% |

---

## Monogenic NIPT checks

In NIPT there is no clean fetal genome: the mother's sample is a cfDNA mixture (maternal DNA with a
small fetal fraction). CoGA models the case as a trio backed by the father's germline sample and the
cfDNA. So these checks read the cfDNA analysis (the father's alleles in the cfDNA, and the categories),
not genotype relatedness. The analysis is explained in the
[Monogenic NIPT reference](/docs/reference/monogenic-nipt).

A family that holds the monogenic NIPT of several pregnancies is checked one pregnancy at a time:
choose the pregnancy in the analysis list beside the family name. The checks of a
pregnancy read its own plasma, father and fetus or fetuses, never another pregnancy's.

### Paternity (the father's alleles in the cfDNA)

A fetus carries every allele its father is homozygous for, and half of those he is heterozygous for.
CoGA counts the father's alleles at sites where the mother does not carry them (no cfDNA call, or one
at 25% or less) and the cfDNA depth there leaves at least 10 expected alt reads, so a transmitted allele
is almost never missed. That depth must be known whether or not the cfDNA shows the allele: with one VCF
per sample it is the plasma's per-target coverage, so a site outside every target does not count, nor
does any site of a plasma without a coverage table. Counted on the depth of the plasma's own calls,
only the alleles it shows would count, and every rate would read close to 100%. Only usable father calls count: a genotype read off his allele depths at a depth
of 20 or more. An allele counts as seen when the probability that the fetus inherited it is 50% or
more.

- **His homozygous alleles** (all expected): 90% or more seen → **pass**; below 80% → **fail**; between
  → **warn**. Needs at least **20** such sites.
- **His heterozygous alleles** (half expected): 35–65% seen → **pass**; outside 25–75% → **fail**;
  between → **warn**. Needs at least **50** such sites.
- The verdict is the worse of the two. Too few sites of both kinds → **warn** (unverifiable); the
  message then says at how many of the father's sites the plasma's depth is not known.

A fail on too few of his alleles seen means another father, or a sample or file mix-up (for example
the wrong paternal VCF). A fail on too many of his heterozygous alleles seen (above 75%) means more of
his DNA in the plasma than one fetus carries: his own DNA in the plasma (contamination, or a sample or
file mix-up), or more than one fetus. The message says which of the two it is.

### Fetal sex (paternal X transmission)

The father passes his X to a daughter and his Y to a son. So an allele on the father's X (outside the
pseudo-autosomal regions) shows in the cfDNA at about `FF / 2` for a girl and is absent for a boy. An
allele at a maternal level (VAF 30% or more) is the mother's and is ignored.

- At least **8** informative sites are needed; otherwise indeterminate (**warn**).
- 80% or more of the father's X alleles seen → **female**; 10% or less → **male**. In between is
  indeterminate (**warn**): the alleles are not this fetus's father's, or the calls are noisy.
- Only sites where the father is hom-alt count (a man's X), at a depth of 20 or more.
- As for paternity, a site counts only where the plasma's depth is known whether or not it shows the
  allele, and leaves at least 3 expected reads. Otherwise a girl's alleles would count wherever the
  plasma showed them and a boy's missing ones only where its coverage table gave a depth.

The NIPT page adds a second, independent signal, the plasma's chrY coverage, and shows the call of the
two together.

### Parent sex

The father and the cfDNA sample are sexed from X heterozygosity, as above. The cfDNA is mostly maternal
DNA, so it should read female. Because it is a mixture, this catches a gross problem (plasma not from a
woman) but can be indeterminate on sparse data.

No relatedness check covers either sample, so a parent with an indeterminate sex stops sign-out until
someone records a reason. If their genotypes cannot be loaded, both parents read indeterminate (**not
run**), and the page notes that the parents' sex could not be checked and names them.

### cfDNA category check

A sanity check on the shape of the category counts:

- **Excess de novo (category 1):** de novo variants are rare. 15% or more of the classified sites →
  **fail**; 5% or more → **warn** (artifacts or contamination).
- **Maternal transmission:** about half of the mother's heterozygous alleles reach the fetus, so
  `(cat 3 + cat 4) ÷ (cat 2 + cat 3 + cat 4)` should be near 50%. 30 or more percentage points off →
  **fail** (wrong mother or a sample problem); 15 or more → **warn**. Needs at least **20**
  maternal-het sites. The margins are wide because detecting inherited alleles depends on the fetal
  fraction.
- The category-8 count is shown alongside.

---

## Reading the page

**Pedigree with QC overlay.** Each assessed person gets a ring and a badge:

| Verdict | Ring | Badge |
| --- | --- | --- |
| Pass | thin, solid, green | ✓ |
| Warn | dashed, amber | ! |
| Fail | thick, solid, red | ✕ |

The ring shows the worst of the person's checks, and a check that did not run counts as a warning. So a
parent whose relatedness passed but whose sex could not be checked gets the amber ring, not the green
one. A person drawn with several samples (samples linked as the same individual) gets the worst ring
of its samples. A person without a ring was not assessed. Line and badge tell the verdicts apart, not
only colour. The symbol keeps its clinical meaning (black for affected, the carrier half-fill in its
carrier colour). Hover a symbol for the reason.

**Per-sample table.** Recorded sex against genetic sex, and the Mendelian-error rate, coloured by
status. The last column holds the person's verdict, rolled up as the ring is. Hover a cell for the
explanation. The genetic sex carries a mark for its verdict:

| Verdict | Mark | Meaning |
| --- | --- | --- |
| Pass | ✓, green | matches the recorded sex |
| Warn | !, amber | not confirmed: indeterminate, or no recorded sex to compare with |
| Fail | ✗, red | contradicts the recorded sex — a possible swap or mislabelled tube |
| Not run | ?, grey | not checked: no X genotypes, and no sex call from the reads |

**Relatedness matrix.** A sample × sample grid (lower half only; it is symmetric). Each cell shows the
inferred relationship, the kinship φ and the IBS0. A pair that contradicts the pedigree — including
parents who look related — is outlined: red for a fail, amber for a warning (for example parents who
look second or third degree, a recorded cousin who looks unrelated, or a pair with too few shared
sites). The legend reads a duplicate as
*Duplicate / same individual / MZ twin*.

In a PGT family whose package holds the pipeline's kinship table (`king/<family>.kin0`), a cell also
shows **KING φ**, the pipeline's own estimate of the pair. No check judges it: the status is that of
CoGA's reading. Where the two place the pair in a different degree, the cell shows **≠** and a note
under the matrix gives both values. The two may read other sites, so a pair near a cut-off can fall on
either side of it by chance; a clear gap between the values is worth a look at the files. The signed
report holds both values and the note.

**NIPT cards.** For a cfDNA family the page adds *Paternity*, *Fetal sex* and *cfDNA category QC*
cards, and the parent-sex rows appear in the per-sample table.

**Sequencing & embryo QC.** The same per-sample table holds, under its own heading, the sequencing QC
each sample's pipeline reported, one column per measure:

- the mean depth (over its nuclear targets for long-read adaptive sampling) and Qualimap's alignment
  metrics;
- for a PGT embryo, the numbers the PGT pipeline's dashboard shows: its allele drop-out (**ADO**) and
  drop-in (**ADI**), from Picard (`picard/<family>_ADO_ADI.csv`), and its Mendelian concordance with
  its parents before and after imputation, from RTG Tools (`rtgtools/<family>_cohort_concordance.csv`
  and `_imputed_concordance.csv`). They are read when the package's `qc` dataset is imported.

Each analysis's values are judged against that analysis's cut-offs (**Admin → Sequencing QC
thresholds**), each warning and error cut-off on its own: from the analysis's own profile, else from
the profile the family names, else from the default profile. A warning set alone in the analysis's
profile keeps the default's error cut-off. The text above the table names the profiles (*Judged
against the cut-offs of Short-read WGS, else Default, each warning and error cut-off on its own*). A
value outside its cut-offs
shows its verdict beside it (*32.1% · Warning*). The last column (**Seq. QC**) holds the sample's worst
verdict, as the **Seq. QC** chip of the family page does. A sample sequenced in more than one analysis
(short-read and then long-read WGS of the same DNA) shows each analysis's value and verdict, named by
its analysis. A value without a cut-off is shown, not judged (*Not run*); the text above the table
names those measures. These are not sample-integrity checks: they do not change the sample's ring,
its status or the page's overall verdict, and do not stop sign-out. The signed report of an analysis
records every value of that analysis with its verdict.

**Depth per chromosome.** For each sample with the mosdepth summary of a whole genome (long- or
short-read), a table shows the mean depth of chromosomes 1 to 22, X and Y over the **median of the
sample's autosomes**: about 1 for two copies, 1.5 for three, 0.5 for one. A colour marks how far a value
lies from 1, blue below and orange above; hover a value for the depth itself. A targeted analysis is
left out: its depths follow the targets, not the copies.

A plot sets each sample's X against its Y, with the recorded sex as its symbol. One X with one Y lies at
half an autosome on X; two X's lie at 1, with next to nothing on Y. Y reads lower than its copies,
because no read maps to a large part of it.

- No check judges these values, they do not change the verdict, and the signed report does not hold
  them. A chromosome that stands out is for the supervisor and the lab director to weigh.
- A depth is a mean over the chromosome: a mosaic or a partial gain or loss moves it less than a whole
  copy, and a balanced rearrangement not at all. It is no aneuploidy test, and an even row does not
  exclude one.
- The table can show a sex-chromosome finding nobody asked for (a single X, an extra X or Y). Handle it
  as the lab handles any other incidental finding.

**Homozygous stretches and parental origin.** Under the depth per chromosome, a strip per member
shows chromosomes 1 to 22 with its long homozygous stretches filled in, read from the SNVs of the
callset the checks read (`REQ-QC-012`). It is a pointer, never a conclusion.

- **A stretch** is a run, at least 5 Mb of it read, in which at least 88% of the member's SNVs are
  homozygous.
  A table under the strip lists each one: its region (which opens in the chromosome view), its size,
  the share of its SNVs that are heterozygous, and its depth against the member's own genome.
  Related parents, uniparental isodisomy, a deletion of one copy and chance all leave one.
- **The parents' relatedness.** The page gives the total length of the stretches and their share of
  the autosomes that could be read, and names every relationship of the parents that share can fit
  — never one alone. The shares a child of first cousins, of second-degree relatives (half-siblings,
  an uncle and a niece, a grandparent and a grandchild) and of first-degree relatives is expected to
  hold are worked out from those relationships themselves, and shown beside the reading. From the
  share of second-degree relatives up (about 12.5% of the autosomes), the reading carries the
  sentence that it is a **sensitive finding**: follow the laboratory's written policy before you
  discuss or report it. A child of first cousins is named without that sentence. A share too small
  to name a relationship does not show that the parents are unrelated, and the page says so.
- **One long stretch on one chromosome** fits uniparental disomy better than related parents. No
  relationship is named where one chromosome holds half of the stretches' length or more, so it is
  read from stretches on at least three chromosomes. Where all of the length lies on one
  chromosome the page says so, also when the share is too small to name a relationship: chance,
  distant relatives or uniparental disomy can leave that. No relationship is named either when an
  autosome could not be read.
- **A stretch whose depth fits a deletion** of one copy is listed but does not count for the parents'
  relatedness, and the page says how many were left out.
- **Parental origin.** For each child whose father and mother are both sampled, the page reads the sites where the parents are homozygous for different
  alleles. A region of at least 5 Mb in which the child shows one parent's alleles alone, at 90% of
  at least 20 such sites, is marked, with the parent, the sites that could tell and the depth
  there. Below 0.75 of the member's own genome-wide depth it fits a **deletion** of the other
  parent's copy and not uniparental disomy; otherwise it is a **possible uniparental disomy**, and a
  deletion CoGA holds over the same region is named beside it. Such a region asks for a reason at
  sign-out: no review in CoGA finishes it, and only another method confirms it.
- **Three different things.** *Nothing marked* (the member was read and shows nothing), *not read*
  (with the reason: too few calls, no call of the sample, a trio whose samples do not fit the
  pedigree or could not be checked) and *not assessed* (the reading does not cover this family:
  imputed genotypes, a maternal plasma, a carrier couple, enriched targets) are said apart, on the
  page and in the signed record.
- **Not shown.** Mosaic uniparental disomy, stretches and regions shorter than 5 Mb, chromosome X,
  and, without both parents, uniparental disomy that leaves no homozygous stretch. An empty result
  excludes neither uniparental disomy nor related parents. The sentence stands beside every result.
- The limits above are **provisional**: they are fixed in the code, not in the QC thresholds, frozen
  with the signed record, and confirmed by the lab director on a study of known cases
  (`docs/open-issues.md` CLIN-97). The reading changes no Sample QC verdict and no status.
- A trio is read only when the relatedness check passes for both parents and the Mendelian check did
  not fail: a wrong or swapped sample looks like uniparental disomy everywhere. Uniparental disomy of
  a large chromosome can itself fail the relatedness check; the child's stretches are then on that
  chromosome. Nor is a trio read when a parent's sample has the other parent's sex, or when neither
  parent's sex could be told: the samples of two parents exchanged with each other pass both checks,
  and the page would name the wrong parent.
- **Several analyses.** Where a family holds short-read and long-read WGS, each is read on its own: a
  list beside the title chooses the analysis, and each is signed out with its own reading.
- The finding is **sensitive**. It is shown to whoever may read the Sample QC, it is in no log and on
  no list page, and the audit trail holds no more of it than that one was shown or acknowledged, with
  the reason as the signer wrote it. The
  laboratory needs a written policy before it is used clinically.

---

## Sign-out and limits

- **Sample QC gates sign-out.** Sign-out stops until someone acknowledges with a reason (see the
  [traceability reference](/docs/reference/clinical-traceability)) when Sample QC failed, or when a
  check of the pedigree or of a sample's identity could not run for lack of data (such as a NIPT
  parent's sex, see *Parent sex*).
- **Missing data gives a warning, not an error.** If the genotypes or the cfDNA analysis cannot be
  loaded, the page says so and shows what it could compute. A check that did not run makes the overall
  verdict a warning, which the signed report records. It stops sign-out only in the cases of the point
  above. A contamination estimate that could not be read only adds a note, as no check reads it.
- **A screening check, not an identity test.** Relatedness and Mendelian errors read up to 90,000 sites
  from all autosomes, sex up to 20,000 X sites (see *Which sites are read*). A call set that covers
  only part of the genome (a few chromosomes or a region) cannot give a genome-wide sample; there,
  siblings can read as more or less related than first degree. When the sampled sites lie on fewer
  than 20 of the 22 autosomes, the checks still run and the report warns: *The callset covers part of
  the genome: its sites lie on N of the 22 autosomes, so the checks read only that part.* The warning
  makes the verdict a warning, and the signed report records it.
- **Contamination is not judged.** The page shows an estimate without a cut-off (see *Contamination
  estimate*), so a pass does not rule contamination out. Some results fit it, among other causes:
  - a child's Mendelian-error rate at warn or fail (*Mendelian errors*);
  - heterozygous calls on a man's X outside the pseudo-autosomal regions, which raise his X
    heterozygosity so that his sex can read indeterminate, or female against the record (*Sex*);
  - in a NIPT family, an excess of de novo sites (*cfDNA category check*).

  The **mtDNA analysis** page shows a mitochondrial contamination estimate where one was imported with
  the sample, judged against the lab's limits (**Sequencing QC thresholds**).
