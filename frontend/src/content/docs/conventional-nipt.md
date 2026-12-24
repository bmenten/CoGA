# Conventional NIPT (cell-free DNA) — reference

A conventional NIPT screens a pregnancy for aneuploidies and copy-number changes from the
**genome-wide copy number of the maternal plasma**. The plasma's cell-free DNA (cfDNA) is mostly the
mother's, with a small **fetal fraction (FF)** from the placenta. The laboratory's tool, **ccnv**, in
its prenatal mode, measures the copy number in 100 kb bins, segments it, calls gains and losses and
estimates the fetal fraction and the fetal sex. CoGA imports its output, draws it, and gives an
**automatic result per target**.

> **Screening, not diagnosis.** A high-risk result calls for confirmatory diagnostic testing. An
> inconclusive result needs the analyst's judgement and, often, a repeat or a diagnostic test. A
> low-risk result does not exclude an aneuploidy.

---

## What CoGA reads

A conventional NIPT family is imported from a package whose analysis is **cNIPT**
(`analysis_type: conventional_nipt`) and that names its pregnancy (`pregnancy_id`, the laboratory's
ID of it). Its member is the maternal plasma, the mother of the pregnancy; the pregnancy's fetus may be
listed without data (role `fetus`; two or more in a multiple pregnancy).

A family may hold several pregnancies of one woman. Each pregnancy's conventional NIPT is an analysis
of its own (`conventional_nipt:ZW1`), and a monogenic NIPT may stand beside it: a cNIPT and an mNIPT
are one pregnancy only when their packages name the same pregnancy. A plasma belongs to one
pregnancy: a package of another pregnancy that lists it is refused. The cNIPT page shows one
pregnancy at a time: choose it in the analysis list beside the family name
(*conventional NIPT of pregnancy ZW1*). The page opens on the pregnancy imported last.

When the family also holds the monogenic NIPT of the pregnancy under another sample ID for the plasma,
or another pregnancy's plasma, the plasmas are one person: link them as the same individual, in the
package (`same_individual_as`) or with **Edit members** → **Same individual** on the family page. The
pedigree then draws the mother once, labelled with every ID. One person is never one pregnancy: each
pregnancy's results stay its own, and the Sample QC never compares a plasma for identity.

For each plasma, CoGA reads ccnv's four files: the bins, the segments, the gain and loss calls, and
the QC file. They must be one run's result: the calls state the QC file's fetal sex, fetal fraction and
sex-chromosome call, and name the same sample, or the import refuses them.

| CoGA shows | From ccnv |
| --- | --- |
| The plasma's coverage and segments in the genome and chromosome views | the bins and segments (log2 ratios) |
| Gains and losses on the structural-variant page and track | the calls |
| The fetal fractions, fetal sex and sex-chromosome call | the QC file |

## The fetal fraction

CoGA uses ccnv's **effective** fetal fraction for the result and for the expected lines in the
views: the Fisher-weighted fraction ccnv's own expected ratios use. ccnv's other estimates are shown
beside it: the fused *active* fraction with its standard error, and the fractions from chrY (FFY),
chrX (FFX), the autosomes (FFA) and fragment sizes.

## In the genome and chromosome views

A fetal trisomy raises the plasma's log2 ratio by only log2(1 + FF/2): about +0.08 at a fetal
fraction of 12 %. So the plasma's track has an axis of its own (±0.3).

- Each segment is drawn in the colour of ccnv's call: gain, loss, or **purple** where ccnv flags it
  as discordant with the fetal fraction.
- Dashed lines mark where a fetal trisomy (above) and monosomy (below) lie at the fetal fraction, on
  chromosomes 1–22 and X.
- Hover a segment for its values, and the track's head for the fetal-fraction estimates.

## The result

Each target gets one result:

| Result | Means |
| --- | --- |
| **High risk** | a finding concordant with the fetal fraction (below), or ccnv's sex-chromosome call of an aneuploidy at the required confidence |
| **Inconclusive** | a finding that is not concordant, a finding in the grey zone, a sex-chromosome call below the required confidence or of mixed signals, or a claimed target the fetal fraction cannot show, below ccnv's limit of detection of arm-level events |
| **Low risk** | none of these |
| **No result** | the fetal fraction is below its bound, a bound the rule needs is not set, or ccnv gives no segment of the chromosome |
| **Not assessed** | segmental CNVs the fetal fraction cannot show, by ccnv's limits of detection |

The targets are each autosome (chromosomes 21, 18 and 13 are read first), the sex chromosomes and
the segmental CNVs.

**Findings.** CoGA looks at every segment ccnv called and every segment whose |z-score| reaches the
grey zone.

- Findings of one direction (gains, or losses) that together span at least half of their
  chromosome are an **aneuploidy** of that chromosome, however many segments ccnv cut it into.
- Any other finding is a **segmental CNV**. Segmental CNVs are assessed from 3 Mb, or from 35 Mb
  where the fetal fraction is below ccnv's limit of detection of 3 Mb events. None is assessed where
  the fetal fraction is below ccnv's limit for arm-level events.
- A finding is **high risk** when its |z-score| reaches the call bound (3) and it is concordant with
  the fetal fraction:
  - its implied fetal fraction lies within 0.5 to 1.5 times the plasma's;
  - ccnv does not flag it discordant;
  - its origin is not maternal or mosaic.
- It is **inconclusive** when it reaches the call bound but is not concordant: sub-fetal (a mosaic,
  or the mother's own mosaic event), super-fetal (the mother's own CNV), maternal or mosaic by its
  fragment sizes. It is inconclusive too when its |z-score| lies in the grey zone (2.5 to 3).

**What a finding overlaps.** The table of findings names each one; the verdict reads none of these
names.

- Every finding shows the **cytogenetic bands** it lies in.
- A segmental CNV shows **how many protein-coding genes** it overlaps, and names those with
  sufficient evidence at ClinGen (score 3) for its change: *HI 3* (haploinsufficiency) for a loss,
  *TS 3* (triplosensitivity) for a gain. The other genes are counted, not named. *ClinGen dosage not read* means that
  CoGA could not read ClinGen's own dosage file for these genes, so look them up at ClinGen.
- A segmental CNV shows the **known CNV regions** it matches, as the card of a structural variant
  does: ClinGen's recurrent microdeletion and microduplication regions, and those ClinGen scores 3
  for its change, each with how much of the region it covers.

The ends of a finding are those of ccnv's 100-kb bins: a gene or region at its edge may lie just
outside the CNV itself. A known region says what the CNV may cause, not that the fetus carries it:
segmental CNVs are outside the validated claim.

**The sex chromosomes** follow ccnv's sex-chromosome call. At a confidence of 99 % or more, a
euploid call (XX, XY) is low risk, and any other call (XO, XXX, XXY, XYY…), or one ccnv marks
aneuploid, is high risk. A call below that confidence, or of mixed signals, is inconclusive. An
aneuploidy finding on X or Y raises the verdict.

**Below ccnv's limit of detection.** When the fetal fraction is below ccnv's limit of detection of
arm-level events, chromosomes 21, 18 and 13 and the sex chromosomes are never low risk: a target
that would be is **inconclusive**, because the plasma cannot show its aneuploidy. A finding the
plasma does show keeps its verdict.

**Twins.** In a twin pregnancy an aneuploidy of one fetus lies at about half the fetal fraction, at
the edge of the concordant band. The page says when ccnv reads a twin pregnancy. The laboratory runs
ccnv for a singleton or for a twin pregnancy: when that contradicts the number of fetuses the package
lists, a warning of the plasma says so, on the page, the report and the signed version. Check ccnv's twin
setting against the request; the result itself does not change.

**What ccnv suspects.** ccnv can warn that it suspects a twin pregnancy of a boy and a girl, or a
malignancy of the mother. The page writes both out among the plasma's warnings.

**A multiple pregnancy.** When the pregnancy's package lists two or more fetuses, the cNIPT page, the
report's cNIPT summary and the signed version show a note: a fetal result may be present in one fetus
or in more than one, and the analysis cannot tell which. It does not apply to a monozygotic twin,
whose fetuses share one genotype. CoGA is not told the zygosity, so the note appears for every
multiple pregnancy.

## The validated claim and population

The validated claim covers **trisomies 21, 18 and 13 and the sex-chromosome aneuploidies** (45,X;
47,XXX; 47,XXY; 47,XYY). CoGA also gives a result for every other autosome and for the segmental
CNVs, but these are **outside the validated claim**. The cNIPT page, the report page and the signed
version mark each of them *outside the validated claim* and state the claim. Screen them as
findings outside the claim.

The result is validated for pregnancies of **more than 12 weeks**, **singleton or twin**. In a twin
pregnancy the plasma gives one fetal fraction and one result, which does not say which fetus a
finding concerns. Outside the validated scope:

- triplets or more;
- a vanishing twin;
- a maternal organ or bone-marrow transplant, or a blood transfusion in the months before
  sampling;
- a known maternal malignancy.

One line on top of the page, of the report and of the signed version says whether the pregnancy lies within
this population, and names every fact it is read from: the gestational age at sampling (12 weeks + 0 days is
not more than 12 weeks), the number of fetuses the package lists and the special circumstances known. It
says *within the validated population* only when every fact is stated and none is outside. A fact nobody
stated reads **not stated**; it, and an egg donation, which the population does not mention, make the
pregnancy *not known to be within* it. The line is only shown: it changes no result, asks no reason and
holds back no sign-out. An analyst corrects the facts with **Correct the facts** on the line (see the
monogenic NIPT reference, *The validated population*).

## The bounds

The bounds of the rule are QA's to set: *Admin → Sequencing QC thresholds*, profile **Conventional
NIPT**, each change with its reason in the append-only history. Until QA sets a bound, CoGA applies
a **provisional** value, and the page marks it so:

| Bound | Provisional value |
| --- | --- |
| Fetal fraction (no result below) | 4 % |
| Segment \|z-score\| (grey zone from, finding from) | 2.5, 3 |
| Implied fetal fraction, concordant band | 0.5 to 1.5 × the fetal fraction |
| Sex-chromosome call confidence | 99 % |
| Smallest segmental CNV assessed | 3 Mb |

The provisional values are not validated: QA and the laboratory director confirm or change them
before clinical use.

## Your assessment

The automatic result is the rule's. Beside it you say what you make of a target, with **Assess** in the
*Assessment* column of the cNIPT page:

| Assessment | Meaning |
| --- | --- |
| Agreed with the result | The automatic result stands. |
| Maternal or mosaic signal | The signal is the mother's own, or of a mosaic (placental or fetal). |
| Technical artefact | The signal is of the analysis, not of the pregnancy. |
| Repeat or new sample needed | This plasma does not decide it. |

Every assessment but *Agreed with the result* needs a note that says why. An assessment never changes
the automatic result: the report page and the signed version show both, with who assessed it and when.

The sign-out asks for an assessment of each target that is high risk, inconclusive or without a result;
a low risk needs none. When the result of a target changes after you assessed it (QA changed a bound,
or a new ccnv output was imported), the assessment says which result it was made of, and the sign-out
asks for it again.

## Sign-out

The family is signed out from its **Report** page, which shows the result above the reported
findings. The signed version freezes the result of each plasma of the pregnancy as the cNIPT page showed it:
the verdicts, each target in or outside the validated claim, its assessment, the findings with their names, the fetal fractions, the
bounds (each QA's or provisional) and the files it was read from, with the pregnancy's fetuses and the
multiple-pregnancy note. A family that also holds another analysis (the monogenic NIPT of the
pregnancy, or another pregnancy's NIPT) signs out each analysis on its own: the **Report** page then
signs out the conventional NIPT of the pregnancy you choose, and its record freezes and checks that
analysis's data only (see *Report traceability & sign-out*, *One sign-out per analysis*).

The sign-out asks for an acknowledgement with a reason while a target that needs an assessment has
none (*Unfinished reviews*), and, in the Sample QC's dialog, when a plasma has
no result or its result rests on provisional bounds. The Sample QC runs no check of its own here:
ccnv's output holds no genotypes, and, as for a PGT embryo, the fetal sex is known only from the
analysis (ccnv's call, in the result).

## Limits

- CoGA judges ccnv's segments and calls: it does not segment the bins again, and it cannot see an
  event ccnv's segmentation did not separate.
- A mosaic fetal aneuploidy, confined placental mosaicism and a maternal CNV can each look like
  another; the origin and the implied fetal fraction help tell them apart, but an inconclusive
  result is the analyst's to judge.
- ccnv's limits of detection, as fetal fractions, are its own estimates for the sample.
