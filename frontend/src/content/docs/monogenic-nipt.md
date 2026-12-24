# Monogenic NIPT (cell-free DNA) — reference

Monogenic NIPT screens a pregnancy for single-gene disorders from **cell-free DNA (cfDNA) in maternal
plasma**, together with a sample from the father. The plasma cfDNA is mostly maternal DNA with a small
**fetal fraction (FF)**. The fetus is never sequenced: CoGA infers its genotype from how far each cfDNA
allele fraction (VAF) moves away from the maternal values of 0%, 50% and 100%.

How to set up a NIPT family and use the page: [user guide](/docs), section *Monogenic NIPT*. This page
holds the model and the rules. The model's constants come from the lab's R validation of NIPT-M
(version 0.7.3, 22 families with trio exomes); the page's quality panel names it.

> **Screening, not diagnosis.** A NIPT call is decision support derived from cfDNA. Confirm it with an
> invasive diagnostic test before clinical use.

---

## A two-sample trio

CoGA models the case as a trio backed by two physical samples.

| Family member | Sample | What CoGA sees |
| --- | --- | --- |
| Father | germline DNA | observed genotypes |
| Mother | **cfDNA** from plasma (maternal plus fetal DNA) | observed allele fractions |
| Fetus | none | **inferred**, never observed |

A family is a NIPT family when it was created with the Monogenic NIPT option in the family builder, or
imported with a package whose manifest says `analysis_type: monogenic_nipt`. CoGA takes the sample
marked as maternal-plasma cfDNA as the mother's sample (the mother's own sample if none is marked).
The fetus is a member with the role `fetus`: it has no data of its own, and it is neither a proband
nor a PGT embryo. The family builder records the child of a monogenic NIPT family as the fetus.

### Several pregnancies

A family may hold several pregnancies of one woman. Each pregnancy's NIPT is an analysis of its own,
named by its type and its pregnancy (`monogenic_nipt:ZW1`).

- The package names the pregnancy (`pregnancy_id`, the laboratory's ID of it); the family builder
  asks for it (**Pregnancy ID**). A monogenic and a conventional NIPT are one pregnancy only when
  their packages name the same pregnancy.
- A package that names a pregnancy the family holds imports that pregnancy again. One that names
  another pregnancy adds an analysis beside the others and changes nothing of theirs.
- Each pregnancy keeps its own data: its plasma, its fetus or fetuses, its calls and coverage tables,
  and its own copy of the father's calls. A plasma or a fetus belongs to one pregnancy: a package of
  another pregnancy that lists one of them is refused before anything is written.
- The NIPT page, its report and the Sample QC show one pregnancy at a time. Choose it in the
  analysis list beside the family name (*monogenic NIPT of pregnancy ZW1*). The pages open on the
  pregnancy imported last. The coverage page has no choice of its own: **Coverage details** opens it
  on the pregnancy the NIPT page shows.
- Two plasmas of one woman, linked as the same individual, are one person in the pedigree but never
  one pregnancy: their results never merge, and the Sample QC never compares a plasma for identity.

### A multiple pregnancy

When a pregnancy's package lists two or more fetuses, the NIPT page, the NIPT report and the signed
version show a note:

> Multiple pregnancy (N fetuses): a fetal result may be present in one fetus or in more than one, and
> the analysis cannot tell which. This does not apply to a monozygotic twin, whose fetuses share one
> genotype. The parents' carrier status is read as in a singleton pregnancy.

CoGA is not told the zygosity, so the note appears for every multiple pregnancy. In a multiple
pregnancy chrX outside the pseudo-autosomal regions is left unclassified: one fetus's chrY signal or
paternal X alleles say nothing of another's X (see *chrX and the fetal sex*).

### The validated population

The monogenic NIPT is validated for **singleton pregnancies of more than 12 weeks**. The line on top of
the NIPT page, of its report and of the signed version says whether the pregnancy lies within that
population:

| It says | When |
| --- | --- |
| Within the validated population | every fact is stated and none is outside |
| Outside the validated population | at least one fact is outside: 12 weeks + 0 days or less, or two or more fetuses |
| Not known to be within the validated population | nothing is outside, but a fact is not stated, or the population does not say whether a circumstance is included |

The facts are those of this analysis's blood sample:

- the **gestational age at sampling**, in weeks and days (`12+3`);
- the **number of fetuses** the package lists; a package that lists none does not state it;
- the **special circumstances** that can make cell-free DNA misleading: a vanishing twin; an organ or
  bone-marrow transplant, a recent blood transfusion or a malignancy of the mother; egg donation. *None
  known* is a statement; a circumstance left blank is not stated. The validated population mentions none of
  them, so a pregnancy with one reads as not known to be within it.

The package states them (`pregnancy_facts`), and an analyst corrects the age and the circumstances with
**Correct the facts** on the line. Each change is on the family's audit trail. An import gives the analysis
the facts of its own package, but never replaces what an analyst saved: it says so when the package states
others, or none. Check then that the facts are those of this blood sample.

The line is only shown. It changes no result, asks no reason and holds back no sign-out, so read it before
you sign.

### What the input must contain

CoGA takes either input; the analysis is the same for both.

- **Two single-sample VCFs**, as the NIPT-M pipeline writes them: the plasma's calls (Mutect2 in
  tumour-only mode) and the father's (GATK HaplotypeCaller on his gDNA). The package import finds a pair by the PED's sample names and
  imports the plasma first. Each call keeps its own FILTER values and the caller's metrics (TLOD, FS,
  mapping quality, mismatches, repeat units and so on), which the quality filter and the de novo triage
  read. Each file's sample column is read as the sample its manifest entry names, whatever the column
  is called: the laboratory maps its verified tubes to files that can be named after another tube. When
  the column is named neither after the sample nor in the entry (`vcf_sample`), the delivery, the dry
  run and the import show a warning naming the sample, the file and the column. Check that the file
  holds that sample's tube; if it does, record the column as the entry's `vcf_sample` with
  **Correct…**.
- **One combined VCF** with a father column and a cfDNA column, genotyped jointly. The quality is the
  site's QUAL.

Either way the calls need **allele depths (FORMAT/AD)**. The VAF is the alt reads divided by all reads
at the site, never the caller's modelled AF (used only when there is no AD). A record split from a
multi-allelic site keeps only its own allele's reads, so its depth is restored from all the site's
alleles.

The father's single-sample VCF can hold over a million low-level calls, almost all noise. On import
CoGA keeps a paternal record when one of its calls reaches 15% alt reads (below the 20% of a
heterozygous call, so no genotype is lost), when his caller genotyped the call as carrying the allele,
or when it lies on a position where the plasma has a call. It drops the rest and reports how many.

**The per-target coverage tables** (`coverage_<sample>.txt`, one row per capture target with its mean,
median and covered share) belong with the VCFs.

- The plasma's table drives the coverage check and the sex profile. It also gives the plasma's depth
  where its VCF has no call, which tells whether a missing paternal allele would have shown (see *The
  fetal inheritance probabilities*).
- The father's table gives his depth where his VCF has none.

Without the tables, CoGA falls back on the plasma's coverage BED declared as read depth, or another
coverage track of read depth (see *Coverage*), over the family's region of interest; and an allele the
plasma does not show cannot be read, so paternity cannot be checked.

### The father's genotype

CoGA reads the father's genotype as the R pipeline does. The lab calls his gDNA with GATK
HaplotypeCaller, which writes a genotype (GT) with a genotype quality (GQ) for every call: CoGA reads
such a call from its GT.

| Class | Rule for a HaplotypeCaller call (a GQ, no TLOD) |
| --- | --- |
| het | GT with one copy of the allele (`0/1`, `1/2`) |
| hom-alt | GT with only this allele (`1/1`, or `1` on a man's X outside the pseudo-autosomal regions) |
| too thin to class | fewer than 20 reads, fewer than 5 alt reads, a QUAL below 50, a GQ below 20, or no called genotype |
| reference | GT `0/0`, at 20 reads or more |

A call without a GQ (Mutect2, which writes `0/1` for every call, or VarDict) is read from its allele
depths; the GT only when the call has no AD.

| Class | Rule for any other call |
| --- | --- |
| het | 20% or more alt reads, below 80% |
| hom-alt | 80% or more alt reads |
| low-level signal | below 20% alt reads (noise, mosaicism, or an artefact both samples share) |
| too thin to class | fewer than 20 reads, fewer than 5 alt reads, or a quality (TLOD, else QUAL) below 20 |
| reference | no alt read, at 20 reads or more |

| Either caller | Rule |
| --- | --- |
| no call | his single-sample VCF has no call at the site: read as reference, unless his coverage there is below 20× |
| no data | a combined VCF's missing genotype |

A low-level signal, a call too thin to class and no data all count as **no usable father call**: at
such a site a de novo allele and a paternal one cannot be told apart.

### One allele, two representations

Mutect2 writes adjacent phased SNVs as one multi-nucleotide variant (MNV). The plasma and the father
are called apart, so one VCF can hold an MNV where the other holds its SNVs, or another MNV. When a
record lacks the other sample's call, CoGA looks for it base by base:

| Flag | Meaning |
| --- | --- |
| `father_call_other_representation` | The father's calls carry every base of the plasma's allele (an MNV holding this SNV, say). His genotype is read off them. |
| `father_call_overlaps` | They carry some of its bases. He stays without a call; the de novo triage counts it as a paternal signal. |
| `plasma_call_other_representation` | The plasma's calls carry every base of the father's allele. Its reads are theirs. Those calls are sites of their own, so this one does not count again toward the fetal fraction, paternity or the fetal sex. |
| `plasma_call_overlaps` | They carry some of its bases. Whether the fetus inherited the allele is uncertain: it is not paternity evidence, and the paternal view always lists it. |

An indel written differently in the two files (trimmed or aligned another way) is not matched.

---

## The quality filter

A cfDNA call passes the quality filter (the setting the R validation fixed) when it has:

- a quality of 15 or more (Mutect2's TLOD; otherwise the call's QUAL; for a combined VCF the site's QUAL);
- at least 5 alt reads and an allele fraction of 1% or more;
- a strand-bias score (FS) of 20 or less;
- once the fetal fraction is known, an allele fraction of at least a quarter of `FF / 2`.

A value the call does not have passes. The funnel on the NIPT page counts the cfDNA calls that fail,
and the quality panel lists why. A failed call is left out of the fetal fraction, the category counts
and the de novo candidates. The variant list still shows it, flagged `quality:` with the reason
(`low_quality`, `few_alt_reads`, `low_vaf`, `strand_bias`, `below_fetal_vaf_floor`).

---

## The fetal fraction

For a biallelic site, with `m` and `f` the maternal and fetal alt-allele fractions (0, ½ or 1), the
expected cfDNA allele fraction is `VAF = m · (1 − FF) + f · FF`.

**Which sites.** FF is estimated from category-7 sites: the mother is reference, the father carries the
alt allele, and the fetus inherited it. The alt signal then comes from the fetus alone and sits at
`FF / 2`. CoGA selects these sites:

- autosomal, with a cfDNA call of the site's own;
- inside a capture target of the plasma's per-target coverage table, when it has one (the R
  validation restricts every call to the capture target);
- the father's genotype is het or hom-alt, at a depth of 20 or more;
- cfDNA depth 20 or more, and the call passes the quality filter;
- cfDNA VAF from 0.5% to 25%. 25% is midway between `FF / 2` and the `50% − FF / 2` of a maternal
  allele the fetus did not inherit, so a site both parents carry stays out even at a high FF.

**The estimate.** `FF = 2 × (sum of alt reads ÷ sum of depth)` over those sites, with a 95% confidence
interval (Wilson). The quality panel also gives the per-site median (the R pipeline's estimate), and
the 5th and 95th percentiles of the sites' allele fractions, which bound the de novo window.

- **Low-confidence FF** appears with fewer than 30 sites, or an interval wider than ±3 percentage
  points.
- With fewer than 5 sites no FF is estimated: the badge reads 0% with *Low-confidence FF*, and no
  fetal call can be trusted.
- If the estimate cannot be loaded, the badge says *Fetal fraction could not be loaded* and the counts
  read "—". Do not read the category calls until it loads (**Retry**).

With the per-target coverage, the plasma's chrY depth gives an indicative second estimate for a male
fetus: `2 × (chrY ÷ autosomal depth) ÷ 1.2`. It rests on the panel's few chrY targets.

---

## The eight categories

Once FF is known, each category has a fixed expected VAF. Each cfDNA variant is assigned to the
category that best explains its reads.

| Cat | Maternal / fetal state | Expected cfDNA VAF | Clinical meaning |
| --- | --- | --- | --- |
| 1 | De novo in the fetus (absent in both parents) | FF / 2 | Candidate de novo dominant variant |
| 2 | Mother het, not inherited | 50% − FF/2 | A maternal allele the fetus did not receive |
| 3 | Mother het, fetus het | 50% | Whose allele the fetus has depends on the father (see below) |
| 4 | Mother het, fetus hom-alt | 50% + FF/2 | Fetus homozygous: recessive risk |
| 5 | Mother hom-alt, fetus het | 100% − FF/2 | Fetus received a reference allele from the father |
| 6 | Mother and fetus hom-alt | 100% | Both homozygous (often a common variant) |
| 7 | Paternal allele transmitted (mother reference) | FF / 2 | Used for the FF estimate |
| 8 | Father hom-alt, absent in cfDNA | ≈ 0 (expected FF/2) | Quality signal: an allele the fetus must carry, not seen |

Categories 1 and 7 have the same expected VAF. Only the father's genotype tells them apart: reference
means de novo, a carried allele means paternal transmission.

Category 3 means the mother's allele was transmitted only when the father is reference. When he is
hom-alt, the fetus has his alt allele and the mother's reference allele. When he is het, either
parent's alt allele can make the fetus het. The probabilities below take this into account; the
category alone does not.

On the variant card, **Maternal** shows `hom_ref`, `het`, `hom` or `unknown`, and **Fetal** shows the
inheritance of the chosen category (for example `paternal_transmitted` or `maternal_inherited_het`).
`unknown` means CoGA withheld the fetal call.

### chrX and the fetal sex

The pseudo-autosomal regions of chrX are diploid in both sexes and classified as an autosome. Outside
them chrX is classified by the **fetal sex** the quality checks read from the two signals (the father's
X alleles and the plasma's chrY coverage), as the R validation (version 0.7.3) does:

- **A daughter** has an X from each parent: her chrX is classified as an autosome. Her father has one
  X, so his allele always reaches her (category 7 at a near-certain prior; absent at good depth, the
  false-negative category 8), and a het call of his there is an artefact, read as no call
  (`father_het_call_on_x`).
- **A son** has his mother's X only (`x_nonpar_male_fetus`). A maternal het allele sits at
  `(1 − FF) / (2 − FF)` when he did not inherit it (category 2) and at `1 / (2 − FF)` when he did
  (category 4: his one X carries it), half and half whatever the father carries; a hom-alt mother's
  always reaches him (category 6). A fetal allele beside a reference mother is de novo, at
  `FF / (2 − FF)`. He never inherits his father's X: the probability that he inherited a paternal X
  allele is 0, and a call his father also has is a de novo candidate of low confidence
  (`paternal_x_allele_in_male_fetus`).
- **A fetal sex that is not known** (indeterminate or discordant) leaves chrX outside the
  pseudo-autosomal regions unclassified (`sex_chromosome_unsupported`), as chrY and the mitochondrion
  always are. So does a **multiple pregnancy**, whatever the call: one fetus's signals say nothing of
  another's X. The quality checks still show the call.

The pseudo-autosomal bounds are conservative, spanning GRCh37's and GRCh38's (PAR1 up to 2.8 Mb, PAR2
from 154.9 Mb), the same bounds the fetal-sex check reads.

### How a category is chosen

Each variant is scored against the candidate categories with a beta-binomial model of its alt reads
and depth. The model's overdispersion (0.0037) and the reference bias of a maternal heterozygous site
(its allele fraction sits 1.1 percentage points below the expected value) were fitted on the R
validation. The most probable category wins; its probability is the **confidence** (0 to 1). The
runner-up is kept.

The fetus has one allele from each parent, so the father's genotype limits the candidates to the fetal
states it allows, with Mendelian prior weights. A reference father passes no alt allele; a hom-alt
father always passes one.

| Site | Candidate categories |
| --- | --- |
| In the cfDNA, father reference (or no call) | 1, 2, 3, 5 (the fetus has his reference allele) |
| In the cfDNA, father het | 2–7 (maternal or paternal) |
| In the cfDNA, father hom-alt | 3, 4, 6, 7 (the fetus has his alt allele) |
| In the cfDNA, no usable father call | 1–7, flagged `father_no_coverage` |
| Not in the cfDNA, father hom-alt | category 8, or no category (see the flags) |
| Not in the cfDNA, father het | no category: the paternal allele was not transmitted, or not seen |

A site counts as present in the cfDNA from 5 alt reads. Category 1 has a low prior weight of 0.02
(1 in 50), so it wins only on clearly stronger evidence than the alternatives.

### The fetal inheritance probabilities

Next to the category, each variant gives the probability of what matters clinically:

- **Paternal allele inherited.** At a site the mother does not carry, a transmitted allele sits at
  `FF / 2` and an untransmitted one at the noise level (0.2%). The prior is ½ for a het father and 0.99
  for a hom-alt one. Where the plasma has no call, its depth comes from the target coverage: no alt
  read at a depth where `FF / 2` would give many is strong evidence the allele was not inherited.
- **Maternal allele inherited.** At a site the mother carries, from her band of categories alone
  (2, 3 and 4): categories 3 and 4 beside a reference father; category 4 and half of category 3 beside
  a het father; category 4 out of 3 and 4 beside a hom-alt father. A hom-alt mother always passes her
  allele.
- **Fetus homozygous.** The probability of category 4 (or 6).

The maternal probability is given at every site the mother carries, as in the R validation. It needs
depth: resolving the shift of `FF / 2` around 50% takes depth in the order of `1 / FF²`. The R
validation's maternal model was 95% accurate on SNVs and 74% on indels, so an indel carries the flag
`maternal_inference_indel`. A site whose allele fraction fits no fetal genotype (more than 4 standard
deviations off; site-specific capture bias or a copy-number change) carries `allele_balance_outlier`.

### Flags

Flags appear as chips on the variant card.

| Flag | Meaning |
| --- | --- |
| `ambiguous` | The confidence is below 0.90: a neighbouring category is close. |
| `ff_low_confidence` | The fetal-fraction estimate is low-confidence. Set on every autosomal site. |
| `ff_too_low` | FF is below 1%. The maternal state is given; the fetal call is withheld (categories 2–6). |
| `father_no_call` | The father's VCF has no call at the site (read as reference). |
| `father_low_level_signal` | The father has a call below 20% alt reads (not a genotype). |
| `father_no_coverage` | The father has no usable call at the site, so de novo and paternal cannot be told apart. |
| `low_depth` | cfDNA depth below 20 at a site present in the cfDNA. |
| `quality:…` | The cfDNA call fails the quality filter, with the reason. |
| `few_alt_reads` | Fewer than 5 alt reads at a paternal allele where few were expected: read as transmitted. |
| `false_negative` | Category 8: the father is hom-alt, the cfDNA depth was enough to expect at least 3 alt reads, and the allele was not seen. |
| `undetectable_at_ff` | The father carries the allele and it is absent, but too few alt reads were expected at this FF to see it. Not a quality failure. |
| `low_depth_dropout` | As above, but the cfDNA depth is below 20. |
| `no_plasma_depth` | The father carries the allele, the plasma has no call, and its depth there is unknown (no target covers the site). |
| `no_alt_signal` | The allele is not present in the cfDNA, and the father does not carry it or has no usable call. |
| `maternal_inference_indel`, `allele_balance_outlier` | See the maternal probability above. |
| `father_call_…`, `plasma_call_…` | The other sample's call was looked up in another representation (see above). |
| `artifact_list_protected` | The site is on the assay's artifact list, but the family's own annotation marks it common, ClinVar calls it pathogenic or likely pathogenic, or the family's father carries it, so it stays in (see *Artifact list*). |
| `off_target` | The site lies outside every capture target of the plasma's per-target coverage table: off-target reads. It is listed and classified, but it is no fetal-fraction site and no de novo candidate (paternity and the fetal sex count no site without the plasma's target depth either). |
| `x_nonpar_female_fetus`, `x_nonpar_male_fetus` | chrX outside the pseudo-autosomal regions, classified for a daughter or a son (see *chrX and the fetal sex*). |
| `father_het_call_on_x` | The father has a het call on chrX outside the pseudo-autosomal regions, where he has one X: an artefact, read as no call. |
| `paternal_x_allele_in_male_fetus` | A son's fetal allele that his father also calls: he never inherits his father's X, so a low-confidence de novo candidate. |
| `sex_chromosome_unsupported` | chrX outside the pseudo-autosomal regions of a fetus whose sex is not known, chrY or the mitochondrion: not classified. |

---

## The views

The **Inheritance** control in the NIPT filters picks one of four views. Each works on the variants that
match the other filters, so set the gene panel, consequence and frequency filters first.

A saved search or a link can carry filters that only the other page applies:

- **On the NIPT list**: an inheritance mode from the small-variant list that is none of these views
  (*De novo / dominant*, for one). The page does not send it, shows no chip for it, and names it under
  the active filters, with the search's other filters the list does not apply.
- **On the small-variant page**: a search saved here carries a view and filters that list does not
  apply (the categories, the minimum confidence, the alleles the fetus did not inherit, the lowest de
  novo priority). That page does not send them either, and names them. *De novo in the fetus* is not
  the small-variant list's *De novo / dominant*, which reads the family members' own genotypes; the
  small-variant list refuses it rather than read it as that mode.

### De novo in the fetus

A candidate is a cfDNA call of the site's own that passes the quality filter, on an autosome or on a
chrX the fetal sex lets CoGA classify, inside a capture target of the plasma's coverage table (when it
has one), where the father has no supported call (no call, reference, a low-level signal, too thin, or
no data). On a son's X the father's call does not count: he passes no X. CoGA then triages it as the R
pipeline does.

**The fetal window.** A fetal allele the mother lacks sits where the paternal alleles the fetus
inherited sit. The strict window runs from the 5th to the 95th percentile of the FF sites' allele
fractions (at most 35%); the loose window is a quarter wider on each side (at least 0.5%). A call above
the window is a maternal allele, one below it noise: both are left out (*outside the fetal window*).

**The score** adds up:

| Part | Points |
| --- | --- |
| Window | strict 8, loose 6 |
| Annotation | HIGH impact +4, MODERATE +2; SpliceAI 0.2 or more +2; novel (no rsID) +1; population frequency 0.1% or less, or none, +1; above 1% −3 |
| Technical, +1 each when met and −1 when not | caller FILTER PASS; mapping quality of the alt reads 55 or more; strand bias FS 10 or less; 2 mismatches or fewer per read; 2 repeat units or fewer; no other cfDNA sample of the assay carries it |
| Paternal signal | −2 when the father has a low-level, thin or missing call, or calls part of the allele |
| Variant class | SNV +1, indel −1, MNV −2; an indel in a repeat of 3 units or more a further −2 |

The caller's FILTER counts only when the plasma has a VCF of its own. In one combined VCF of the father
and the plasma it describes the whole record, so every plasma call counts as passed, and the same
variant can score 2 points higher there than from two files.

**The priority.**

- *High*: in the strict window, a score of 10 or more, an SNV or an indel not in a repeat, and no
  paternal signal.
- *Medium*: a score of 7 or more.
- *Low*: the rest in the window.

A candidate in the window that a cfDNA sample of another family of the assay carries is *recurrent in
other samples* and left out, as the R pipeline does. That sample's call must have at least 5 alt reads
and 1% of the reads, so a few reads crossed over between the samples of a run do not count. A
candidate ClinVar calls pathogenic or likely pathogenic is never left out this way: a de novo hotspot
recurs between pregnancies tested on one panel. **List de novo candidates of priority** sets the lowest
priority listed. Candidates are ranked by score.

Confirm a candidate's absence in the father and its allele fraction in the reads before acting on it.

### Paternal, inherited by the fetus

The father's alleles (het or hom-alt) that the mother does not carry: no plasma call, or a call at 25%
or less. Each shows the probability that the fetus inherited it. By default only alleles inherited with
a probability of 50% or more are listed. **Also list the alleles the fetus did not inherit** adds the
rest, for example to see that a paternal pathogenic allele was *not* inherited. An allele the plasma
calls in part in another representation is always listed.

### Maternal, inherited by the fetus

The mother's alleles (categories 2 to 6, on a plasma call of 25% or more), with the probability that the
fetus inherited each. By default those inherited with a probability of 50% or more; the same check box adds
the rest. A lower plasma call is no allele of the mother's (see *Recessive: both parents carriers*).

### Recessive: both parents carriers

The genes where the mother and the father each carry an allele among the matching variants, and the
X-linked genes read by the fetal sex. A parent may be heterozygous or homozygous: a homozygous parent
(or a father with the allele on his one X) always passes it on. A variant counts in its card's gene, as
the expanded carrier screen reads it: a gene its annotation names otherwise (one it lies up- or
downstream of) makes no pair.

On chrX outside the pseudo-autosomal regions:

- a **son** inherits his X from his mother alone: her allele makes him affected, and his father's X
  never reaches him;
- a **daughter**'s gene is paired as an autosome, her father's X always reaching her; one parent's
  allele alone makes her a carrier at most (her father's always, her mother's by its inheritance);
- of a fetus whose **sex is not known** (indeterminate, discordant, or twins), every X-linked allele of
  the mother's (a plasma call of 25% or more) and of the father's is listed, nothing told: a son would
  inherit his mother's X alone, a daughter her father's.

The mother carries an allele only where the plasma calls it in her band (categories 2 to 6) at an
allele fraction of 25% or more. Her heterozygous allele sits near 50% in the plasma; a lower call that
the model places in her band is a low-level artefact or the fetus's allele, never hers, and makes no
gene one both parents carry. The maternal and recessive views therefore read only the variants a
parent's allele can come from: a plasma call of 25% or more, or a call of the father's.

Each gene is a card, as in the expanded carrier screen: its carrier variants, what each parent carries
with each allele's category and the probability that the fetus inherited it, the pair most likely to
make the fetus affected (the pair the status rests on), which of its variants the fetus inherited
(**both**, **one of the two**, **neither**) and three probabilities: **affected** (the fetus inherited a maternal and a paternal allele), **carrier**
(one of the two) and **unaffected** (neither). An inheritance between 20% and 80%, or one the cfDNA did
not tell, is not told: the status is then **undetermined**, or **not affected (carrier status
undetermined)** when one of the two alleles was surely not inherited (20% or less), since the fetus
cannot have inherited both. The mother's inheritance is the hard one to tell: her allele sits near 50%
in the plasma whether the fetus inherited it or not, the difference half the fetal fraction.

The genes are listed by status, **affected** first, then **undetermined** (an X-linked gene of a fetus
whose sex is not known among them), then the carriers and the unaffected, and by the probability that
the fetus is affected within each. The pairing reads every carrier variant of the search, as the
report and the signed record do: the category and recurrence filters choose which genes are listed
(those with a carrier variant they keep), and never change a gene's status.

- For a maternal allele and a paternal allele at different sites, the two inheritances are independent:
  affected is their product, carrier the chance of exactly one.
- For a site both parents carry, the probabilities are the fetal genotype's: homozygous, heterozygous
  and reference. With a homozygous mother the site is **undetermined**, as the R validation reads it:
  the plasma cannot tell a heterozygous father's allele beside two of hers. Two homozygous parents make
  the fetus homozygous.
- A heterozygous father's allele that the mother carries too has no inheritance of its own across two
  sites (the R validation's *maternal also carrier*): it is read at its 50% prior, so its pair is
  undetermined.
- For a son's X-linked gene, affected is the probability that he inherited his mother's allele. He is
  never a carrier.
- A carrier couple's prior is 25%.

The status follows the R validation's rule. An inheritance of 80% or more counts as inherited, one of
20% or less as not inherited. The fetus is affected when both alleles were inherited, a carrier when
one was, and unaffected when neither was. An inheritance between 20% and 80% leaves the status
**undetermined**: a coin flip must not drop a gene. So does one the cfDNA could not tell; its
probability is then read at its 50% prior, and the table says so.

The status assumes both alleles are pathogenic and, for two sites, that the maternal and paternal
alleles are in trans. An allele without any population frequency is noted: the frequency filters let it
through. An MNV never has one (gnomAD lists its SNVs) and is often a common haplotype. Each card holds
every carrier variant of its gene.

### Built-in presets

The presets combine the views with the usual filters:

- **De novo**: the de novo view, HIGH or MODERATE impact, gnomAD 1% or below, a ClinVar pathogenic or
  likely pathogenic record overriding the impact and the frequency, ClinVar benign and likely benign
  left out;
- **Paternal, inherited**: the paternal view with HIGH or MODERATE impact and the same frequency and
  ClinVar rules;
- **Recessive (both parents carrier)**: the recessive view as the expanded carrier screen reads a couple:
  the gene panel named *BeGECS v3* (every gene without one), HIGH or MODERATE impact, gnomAD below 5%,
  at most one other NIPT family carrying the allele (*Leave out an allele that more than 1 other NIPT
  families carry*, under *Recurrence in the assay*: the plasma and father calls of every pregnancy, of
  any family, are one callset, `nipt`), ClinVar pathogenic or likely pathogenic overriding the impact,
  the frequency and that recurrence, and ClinVar benign and likely benign left out.

The page opens on **De novo**, on the analysis's diagnostic gene panel (without one, on the **Mendeliome**), unless its link carries a search of its own.

---

## What can and cannot be resolved

The calls are not equally reliable.

- **Robust at any FF or depth:** a de novo allele and a paternal allele (present at `FF / 2` or absent),
  and the coarse maternal state (reference, het, hom).
- **Limited by FF and depth:** whether the fetus inherited a *maternal* allele (category 2 versus 3
  versus 4, and 5 versus 6). Watch the probability and the confidence; only an FF below 1% withholds
  the fetal call (`ff_too_low`).

> **Out of scope.** A local CNV or aneuploidy breaks the `0, ½, 1` dosage assumption. chrY and the
> mitochondrion are not classified, nor chrX outside the pseudo-autosomal regions when the fetal sex is
> not known (see *chrX and the fetal sex*). On a son's X the maternal inference rests on the same small
> allele-fraction shift as on an autosome.

---

## Quality checks

The NIPT page opens with the checks to confirm before reading any variant, folded into one verdict:
*Pass* when every check with a verdict passed, *Fail* as soon as one failed, *Warning* otherwise (a
check that could not run included). A click shows each check.

- **Fetal fraction**, with its interval, the per-site median, the chrY estimate and the de novo window.
- **Expected fetal reads**, the QC gate. A fetal-specific allele (the father's, or a de novo one) has
  about *median target depth × FF/2* reads in the plasma. The gate asks for at least 40: at an FF of 4%,
  that is a median depth of 2,000×. In the R validation's simulation, fetal-specific recall fell to 93%
  at an FF of 4%.
  - Below the bound the check **fails**: a fetal-specific allele may be missed, so a result without
    one is not reliable. Consider a redraw. An allele that was found stays a finding.
  - Without a fetal-fraction estimate or a per-target coverage table the gate cannot be told, and fails.
  - QA sets the bound on the QC thresholds page (profile *Monogenic NIPT*, metric *mNIPT: expected
    fetal reads*), with a warning bound if wanted. Until QA sets it, the provisional value of 40
    applies and the page says so.
  - The same bound marks thin capture targets: a target whose mean depth is below *2 × bound / FF*
    expects fewer reads of a fetal-specific allele. The target coverage counts them.
- **Fetal sex**, from two independent signals:
  - *Paternal X*: at the father's X alleles (outside the pseudo-autosomal regions, where he is hom-alt
    and the plasma's allele fraction is below 30%), a daughter shows the allele and a son does not.
    As for paternity, a site counts only where the target coverage gives the plasma's depth, shown or
    not. From at least 8 informative sites, 80% or more seen is female and 10% or less male. A share in
    between is indeterminate: the alleles are not this fetus's father's, or the calls are noisy.
  - *chrY coverage*: a chrY signal above the noise (2% of the autosomal depth) means a male fetus; none,
    at an FF of 4% or more, a female one.

  The call is the signal(s) that tell, and *discordant* when they disagree.
- **Paternity.** The father's alleles that the fetus must or may carry, at sites where the mother does
  not carry them and the plasma depth there leaves at least 10 expected alt reads. That depth is the
  target coverage's, known whether or not the plasma shows the allele, so a site outside every target
  does not count. Every allele of a hom-alt father must show: 90% or more seen passes, below 80% fails.
  Half of a het father's alleles show: 35–65% seen passes, outside 25–75% fails. A check needs 20
  hom-alt or 50 het sites. Too few of his alleles seen means another father, or a sample or file
  mix-up; too many of his het ones, his own DNA in the plasma or more than one fetus. On a fail, do not
  read the variants.
- **Maternal plasma sample**, from the chrX and chrY depth: female plasma passes; a chrY near the
  autosomal level with a low chrX is male DNA, which cannot be maternal plasma (fail).
- **Target coverage** and the **cfDNA quality filter** (see *Coverage*, and above). The target coverage
  also counts the targets too thin for the expected fetal reads at the estimated FF.

---

## Summary and variant list

The **Summary** (the FF badge, the filter funnel and the category counts) removes the cfDNA calls that
fail the quality filter and the artifact-list sites, then estimates FF and classifies what is left. A
paternal allele without a cfDNA call is counted apart (*paternal only*).

The **variant list** and the report classify against that same FF and leave artifact-list sites out.
The variant list also shows sites that fail the quality filter, flagged with the reason, so its
category counts can be higher than the Summary's.

The variant list classifies the first 5,000 variants of its search, in genomic order. When more
match, the page says so: the list stops part-way through the genome and its count is a lower bound.
Narrow the search with a gene panel, a gene or a region.

A variant's **Genotypes** show each sample as the analysis read it, not as its caller wrote it:

- The plasma's row is named *plasma (cfDNA)*, often under the mother's sample. The plasma is a mixture
  of the mother's and the fetus's DNA, so it has no genotype: the row shows *mixture* and the reads the
  classification used (the caller writes 0/1 for every call).
- The father's row shows his genotype class from his allele depths, as in the classification above.
- Where a sample's call was read off another representation of the allele (see *One allele, two
  representations*), its row shows those reads and names the record they come from: the variant's
  own record holds no call of that sample.
- The fetus has no sample, so it has no row. What the analysis infers of the fetus is in the
  classification above the genotypes.

The table view gives the plasma's allele fraction and the father's genotype class.

**Download CSV** exports the variant list as the page shows it, with the same search and in the same
order. The file has the small-variant export's columns except the genotypes: the plasma's genotype
call is not a genotype (it mixes the mother's and the fetus's DNA), and there is no fetal sample.
After them come the NIPT columns: the fetal fraction the list was classified against (on every
row), the category and its confidence, the plasma's and the father's reads (with the record a call
was read off), the fetal-inheritance probabilities, the de novo triage and the recurrence in the
other cfDNA samples. When the list stops at the 5,000 limit, the file is named
*…-TRUNCATED-partial-search.csv* and the page says the file is incomplete.

---

## The diagnostic gene panel

Each pregnancy's analysis is read and reported within a **diagnostic gene panel**: the indication's
panel, or the clinical exome's. The panels are CoGA's own gene panels, which an administrator edits and
versions as for every other analysis (*Admin → Gene panels*).

- **Set it** in the *Diagnostic gene panel* card of the NIPT page, and change it when the indication
  changes. Each change is a clinical audit event of the family (`diagnostic_panel_set`), with the panel
  before and after: its version and a digest of its gene list.
- **The page and the report open on it.** Without one, the page opens on the Mendeliome. The panel
  filter still lets you look at other panels; the card offers to show the diagnostic panel's variants
  again. A report opened from the page reads the page's panel, and says when that is not the
  diagnostic panel; its diagnostic candidates are always the diagnostic panel's.
- **The sign-out freezes it:** the panel's name, version, source release and the digest of its gene
  list, and the **coverage of its capture targets**: how many targets its genes have, how many fall
  below 300×, each gene with a weak target, and each gene of the panel without a capture target. Such
  a gene is **not tested**. A panel edited since the sign-out (a new version) shows as a change of the
  NIPT results.
- **Without a diagnostic panel** the sign-out stops until you record a reason, as for a failed NIPT
  quality check: the analysis then states no scope.
- A panel that is an analysis's diagnostic panel cannot be deleted.

Systematically poorly captured targets (the R validation's capture classes A and B, such as SMN1/2,
CYP21A2, HBA1/2 and STRC) have no list of their own: the coverage check names them per sample, as weak
targets of the genes they belong to.

---

## Diagnostic candidates (locked criteria)

The NIPT report lists the variants the R validation's blinded diagnostic analysis (NIPT-M version
0.7.3) leaves for further investigation, by criteria that are fixed in CoGA and named with their
version, over the analysis's **diagnostic panel** (every variant without one): the list the sign-out
freezes, whatever panel or gene the report's other sections read. The NIPT page's own filters stay
adjustable, for exploring; the report and the sign-out use these.

| View | A candidate |
| --- | --- |
| De novo in the fetus | A de novo candidate in the fetal window, at most 25%, that no other cfDNA sample of the assay carries (unless ClinVar calls it pathogenic), rare and protein-altering |
| Paternal, inherited | The father's allele the fetus inherited (probability 50% or more), rare and protein-altering |
| Maternal | Each of the mother's alleles (a plasma call of 25% or more), rare and protein-altering, with the probability that the fetus inherited it: the maternal inference is the least certain, so it does not narrow the list |
| Recessive | A gene in which both parents carry an allele that is rare at 1% and protein-altering (on chrX, read by the fetal sex as the recessive view reads it), the mother's from a plasma call of 25% or more, with the fetal status and its probabilities |

- **Technical filter**, as in the R validation: the de novo, paternal and maternal lists, and the
  mother's alleles of the recessive pairing, hold only plasma calls that pass the cfDNA quality filter
  inside a capture target. A father's allele stays in the recessive pairing, from his own genotype;
  where its plasma call fails the filter, its inheritance is not told, so its pair is undetermined.
- **Rare:** the highest population frequency CoGA holds for the allele (VEP's MAX_AF, which the R
  validation reads, and gnomAD's own, its exomes and genomes, popmax, TopMed) is 0.1% or less (1% for
  the recessive pairing). An allele without a
  population frequency is rare, unless 3 families of the assay or more carry it: then it is an
  unannotated common allele (a paralogue, a VNTR). As the R validation counts them, an allele read
  off the plasma counts the plasmas that show it; the father's allele of the recessive pairing, those
  or the fathers that carry it, whichever are more. This pregnancy's plasma and father count only
  when they show or carry it. An allele common only by the fathers' count can still be the mother's.
- **Protein-altering:** a HIGH or MODERATE impact, or a SpliceAI score of 0.2 or more.
- **ClinVar:** the allele's classification in the ClinVar release CoGA loads, the one the analysis
  read (the callsets' annotated ClinVar is not read). A record calling the allele pathogenic or
  likely pathogenic, with no benign or conflicting assertion and a population frequency of 5% or
  less, passes the protein-effect filter and counts as rare for the recessive pairing (carrier
  frequencies of 1–5%). A de novo or dominant candidate must still be rare itself: the wider override
  filled those lists with common alleles.
- **Low confidence:** a de novo indel in a repeat (a repeat-unit count of 3 or more, or an inserted
  or deleted sequence that is itself a tandem repeat): most such candidates were artefacts.

Every candidate needs orthogonal confirmation, and an assessment: the report shows under each what
its review says (its class and tags, or *not assessed yet*), and a tag or **Assess** writes that
review, the same one the variant's card on the NIPT page shows. The sign-out freezes the criteria and
the candidates of the analysis's diagnostic panel (see *Sign-out*). It asks for a reason while a
candidate has no class, tag or note; of the mother's alleles it asks this only of those ClinVar calls
pathogenic, since the list holds each of them, inherited or not.

---

## The report

The report uses only the gene panel and the gene of the NIPT page's search; without a panel in the
link from the NIPT page, the analysis's diagnostic panel. It says whether its scope is the diagnostic
panel, the one the sign-out freezes, and warns when it is not. Its **Scope** section names
them, with the panel's version, and says that no other filter of the page applies: not the categories,
the inheritance view, the confidence, the regions, or the frequency and consequence filters. With both
a panel and a gene, a variant is listed when it matches both. Artifact-list sites are left out; sites
that fail the quality filter are listed with the reason, as in the variant list. The report states the
fetal fraction, the quality checks (the expected fetal reads with its bound, fetal sex, paternity, the
plasma sample) and the coverage of the targets in scope, with the targets too thin for the gate's fetal
reads at this fetal fraction. Its **Diagnostic candidates** are always the diagnostic panel's, as the
sign-out freezes them, and say so; a report that could not load them says so, on screen and in print.

A report lists at most 500 candidates, the first ones in genomic order. When its scope holds more, or
more variants match than the variant list classifies, the report says so on screen, above the list and
at the top of a printout: how many it lists of how many, where the list stops, and why. Each group then
counts only the candidates it lists. Narrow the scope with a gene panel or a gene, then open the report
again.

Its header says whether the pregnancy lies within the validated population (*The validated population*,
above), on screen and in print. It carries the warnings of every family page when they apply, *Import incomplete* and
*Not validated for clinical use*, and prints them: the report itself prints without a sign-out to
stop on a partly imported family. It is a live report: beside the latest signed version it says
*This is the live report, not signed version N*, or that the analysis has not been signed out. It
names the reviewed variants whose data an overwrite import changed (see *Report traceability &
sign-out*, *Reviewed variants an import changed*). Every printout starts with *Draft* or *Not the signed report*, as the live family report's does.

---

## Sign-out

**Sign out NIPT analysis** on the NIPT report signs the analysis out. This is the analytical sign-off,
by a supervisor, a superuser or an administrator: it closes and freezes the analysis into the family's
signed record. The medical sign-off of the patient report happens in the EPD, which refers to the
record by its report code. It is the family sign-out, with its checks and report code, whether signed
out here or from the family report. The NIPT page itself offers no sign-out. Once signed, the button
reads **Amend sign-out**, and the NIPT report names the latest signed version, its report code, and
whether the family's data still matches it.

A family that also holds another analysis (the conventional NIPT of the pregnancy, or the NIPT of
another pregnancy) signs out each analysis on its own. The NIPT report then signs out the monogenic
NIPT of the pregnancy it shows, and names and checks that analysis's latest signed version; its record
freezes that pregnancy's monogenic NIPT data only. The family's **Report** page signs out the
conventional NIPT of each pregnancy (see *Report traceability & sign-out*, *One sign-out per
analysis*).

For a NIPT family the record also holds the **NIPT results**, as CoGA computes them at sign-out. The
signed version shows them:

- the pregnancy, its fetuses and, for a multiple pregnancy, the note above;
- the fetal fraction and the quality checks with their verdicts;
- the coverage of the capture targets (without a per-target table, the coverage check's notes on the
  coverage tracks it did not read as depth, over the diagnostic panel's genes; see *Coverage*);
- the diagnostic gene panel and the coverage of its targets (see *The diagnostic gene panel*);
- the locked criteria and the diagnostic candidates of that panel (see *Diagnostic candidates*);
- the filter funnel and the category counts;
- each variant tagged *report*, as this analysis classifies it (its category, reads, inheritance
  probabilities, how its allele recurred in the assay's other cfDNA samples and, for a de novo
  candidate in the fetal window, its priority);
- the recessive fetal status, with its probabilities, of the reported variants' genes;
- what the analysis ran with (the coverage tables, the artifact list and the model).

Sign-out stops at the family's checks. Besides the Sample QC, a failed NIPT quality check stops it until
you record a reason: no fetal-fraction estimate, too few expected fetal reads (or a gate on the
provisional bound QA has not set), a fetal sex whose two signals disagree, male DNA given as the
maternal plasma, no diagnostic gene panel, a diagnostic candidate list that may be incomplete (the
panel held more variants than the analysis classifies at once: narrow it), or NIPT results the
record could not read (it would then verify none of these). Tag the variants you report before you sign out: a variant without the
*report* tag is not frozen with its classification.

**Show reported (N)**, in the page's header, lists what a sign-out would freeze: the
variants tagged *report*, with every other filter cleared (the inheritance view, the categories and the
minimum confidence too), each as this analysis classifies it. N counts the variants tagged *report*.

- A variant counts as tagged when its own review or its compound-het pair review holds the tag. This
  holds here, in the live report and in what the sign-out freezes, and so in the recessive fetal status
  the record computes from them.
- A tagged variant the analysis does not classify is in no list: not in the family's NIPT data, on the
  assay's artifact list, or without a call in the plasma. The page names it above the list with that
  reason, as the signed record does.
- The review tags are a filter like any other, as on the small-variant page (*Review and curation*, its
  tags only; *Exclude* for the excluded tags), so they also narrow a view: the reported de novo
  candidates, for one.

---

## Artifact list

Recurrent artifacts are capture-specific, so each cfDNA assay has its own artifact list (the panel
recorded on the cfDNA sample, otherwise one shared list). Listed sites are removed from the Summary and
the variant list, and counted as *Artifact-filtered* in the funnel.

An administrator maintains the list on *Admin → NIPT artefact list*: choose the assembly and the assay
(the default list, or a capture panel recorded on a cfDNA sample), see its entries with their source,
recurrence and label, and change it. Each change asks for a confirmation first. Three ways fill it:

- **Import the R pipeline's recurrent list** (`recurrent_cfdna_artifact_filter_*.tsv`): the rows it marks
  `filter_as_recurrent_artifact`, each with the number of cfDNA families that carry it. The page then
  shows how many rows were read, imported and refused.
- **Seed it from CoGA's own cfDNA samples:** the variants that are an *unexplained low-VAF* call (see
  *Recurrence in other cfDNA samples*) in at least 3 cfDNA samples of the same assay, in the patient
  families of every project (samples marked as maternal-plasma cfDNA; the administrator can set another number). Each is
  listed with that number. A maternal het or the fetus's allele from the father does not count,
  however many pregnancies carry it: those are the sites the FF estimate relies on. *Preview* shows
  what the seed would list, and which of those alleles are on the list already, without changing the
  list; the seed then shows what it listed.
- **Add one allele by hand**, with a label (a curated entry). *Remove* takes an entry off the list.

Neither the import nor the seed ever lists:

- a common variant (a population frequency above 5% recorded at import): the FF estimate relies on
  these sites;
- a variant with a ClinVar pathogenic or likely pathogenic record (a conflicting record is no
  pathogenic call: ClinVar's aggregate says that its submitters disagree). A familial founder variant
  recurs in a disease-focused panel, and a listed variant is left out of every analysis of the assay.

The protections are checked when an allele is imported or seeded: the frequency on the annotation of
the families on the assembly, ClinVar in the ClinVar release CoGA loads. An allele no family carried
then has no frequency to check, and one added by hand is listed unchecked. So each family's analysis
checks its listed alleles again: one its own annotation marks common, or that ClinVar may call
pathogenic, stays in, flagged `artifact_list_protected`.

A listed allele **the family's father carries** stays in too, flagged the same way, when the plasma
shows it at an allele fraction of at most 30% (or not at all) and the list records it in at most 3
cfDNA samples. It is his allele (a founder allele in the lab's population), not an artefact: the R
validation's diagnostic rule. An allele in more plasmas is a paralogue or an unannotated common
variant, and stays filtered. His call must be het or hom-alt by the classes above. The signed record
names why each allele stayed in (`clinvar`, `common`, `paternal_carrier`).

**Review the list before use.** It can still hold real variants:

- a site with no population frequency, and no ClinVar in CoGA's release, is not protected;
- a real recurrent variant that ClinVar does not call pathogenic can be listed;
- a pregnancy without the father's sample, or whose father's call is too weak, cannot explain the
  fetus's paternal allele, so with many such pregnancies a polymorphism can still be seeded.

Every change to the list is a clinical audit event.

---

## Recurrence in other cfDNA samples

Each variant on the NIPT page says how its allele recurs in the other cfDNA samples of the same assay,
in the patient families of every project (*Other cfDNA samples* on the card, *recurrent N/M* in the table). Only counts are
shown, never which family. A sample counts when its call has at least 5 alt reads and 1% of the reads,
and each such call is read as one of three:

- **maternal**: an allele fraction of 25% or more: that mother carries the allele;
- **father's allele**: lower, and that family's father carries the allele (a het or hom-alt call by the
  classes of *The father's genotype*): the fetus inherited it;
- **unexplained low-VAF**: lower, and no parent explains it. This is the mark of a recurrent artefact,
  shown with the median allele fraction of these calls. A real polymorphism is almost never
  unexplained, however many pregnancies carry it.

**Recurrence in the assay**, the NIPT page's own filter section, holds the two filters that leave out
an allele other pregnancies carry; the artifact list (see *Artifact list*) is applied before either.
Both keep an allele ClinVar calls pathogenic or likely pathogenic in the release CoGA loads (a
conflicting record is no pathogenic call): the card says *kept by the recurrence filter*. Both only
narrow the list: the fetal fraction, the funnel and every classification stay the artifact list's, and
the report does not apply them.

**Leave out an allele that more than … other NIPT families carry** is the small-variant page's callset
recurrence filter (*Other families ≤*, under *Frequency* there), read over the `nipt` callset: the
plasma and father calls of every pregnancy, of any family, in every project, are one callset, and a
family carries the allele when any of them has a call of it, whatever the allele fraction. An allele
many pregnancies carry is a polymorphism or an artefact of the capture assay (an MNV gnomAD lists as
its SNVs, an indel in a homopolymer or a repeat whose length varies, a paralogue), not a rare one,
whether or not gnomAD lists it. The *Recessive (both parents carrier)* preset sets 1: an allele 3
pregnancies carry is left out, the page's reading of the report's cohort rule (*The locked diagnostic
candidates*), which the report applies by its own count to the alleles without a population frequency.

> **The filter can hide a pathogenic allele.** An allele ClinVar does not call pathogenic (or does not
> match, as for an MNV or an indel written otherwise) is left out as soon as 3 pregnancies carry it,
> related pregnancies included: a founder allele of a population gnomAD covers poorly. The count is
> fixed, so the filter grows stricter as the assay's samples grow. Turn it off to check a gene that
> matters; the threshold is still to be settled before diagnostic use.

**Leave out an allele that is an unexplained low-VAF call in more than … other plasmas** is narrower:
it counts only the other cfDNA samples in which the allele is a call below 25% that no parent of that
family explains, the mark of a recurrent artefact in the fetal window (above). A maternal call, or an
allele that family's father carries, never counts, however many plasmas hold it. The filter also keeps
an allele common in the population (above 5%). The count grows as more pregnancies of the assay are
imported: use it to find artefacts, and to propose candidates for the artifact list, which stays the
reviewed, audited filter of the analysis.
The signed record holds each reported variant's recurrence counts as they were at sign-out.

Limits: a father's call written as another representation of the allele (an MNV over it, or its
SNVs) is not matched, so such an allele counts as unexplained; the number of other samples counts
every sample of the assay with data, not only those that covered the site.

---

## Coverage

With the per-target coverage table, the coverage check reads the plasma's capture targets: in the
selected gene panel or genes, otherwise every target. A target is **weak** when its mean depth is below
300× or a base of it has no coverage; a fetal variant there can be missed. The panel also reports how
many targets are below 1000×, without flagging them. The coverage card on the NIPT page counts the
genes with a weak target, including a selected gene that is not a target at all. Its **Coverage
details** link opens the coverage page over the same genes: the genes below target, where a fetal
variant can be missed, and those above it, each opening to its targets with their depth, the share
covered and why a target is weak. When the fetal fraction was estimated, the page also counts the
targets below the depth this plasma needs for the QC gate's expected fetal reads, and lists apart, as
**Too thin at this fetal fraction**, the genes that pass the target depth with a target below it: a
fetal-specific allele there is less likely to be found. Open such a gene and the thin target is marked
among its targets. The lower the fetal fraction, the higher that depth.

Without the table, on-target coverage is the median depth of the cfDNA sample's coverage track over the
selected genes, otherwise over the family's region of interest. A region is flagged when it has no
coverage, a median below 20×, or less than 90% of its length covered. The card counts the flagged
regions; the coverage page lists the regions below and above target.

The coverage track read here must hold read depth: the plasma's coverage BED when it was declared as
read depth (the upload's *Coverage BED holds*, the manifest's `content: read_depth`), otherwise
HiFiCNV's depth when the import stored it as read (untransformed). These hold log2 ratios, not depths,
and are never read here, not even beside a BED: WisecondorX's and QDNAseq's bins, HiFiCNV's normalised
depth, and a BED declared as a log2 ratio. Nor is a coverage BED that does not say what it holds. The
card, the coverage page and the printed report name each track left out and why. A plasma without such
a depth track shows every region as without coverage. A sign-out freezes these notes word for word in
the signed record, with what the check ran for: it runs the check as the card does without a gene or
panel, over the family's region of interest, since it is not told the page's search.

NIPT has its own sample-integrity checks on the Sample QC page as well (paternity, fetal sex, parent
sex and the category distribution), one pregnancy at a time: see the [Sample-integrity QC reference](/docs/reference/sample-qc).
