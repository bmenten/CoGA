# Semi-automatic ACMG classification — reference

The **ACMG classify** dialog pre-evaluates the ACMG/AMP 2015 criteria for a small variant from the
data CoGA already holds. It scores them on the ClinGen points scale; you confirm or change every
criterion before you save. It is decision support, not an autoclassifier: nothing counts until you
accept it, and the server recomputes the class when you save.

How to use the dialog: [user guide](/docs), section *Interpretation and review*. This page holds the
rules. The ClinGen classifier for copy-number variants is at the end.

---

## From points to a class

Each criterion you accept adds points by its strength; benign criteria subtract them.

| Strength | Pathogenic | Benign |
| --- | ---: | ---: |
| Supporting | +1 | −1 |
| Moderate | +2 | −2 |
| Strong | +4 | −4 |
| Very strong | +8 | — |

| Points | Class (review tag) |
| --- | --- |
| 10 or more | Pathogenic - class 5 |
| 6 to 9 | Likely pathogenic - class 4 |
| 0 to 5 | VUS - class 3 |
| −1 to −6 | Likely benign - class 2 |
| −7 or less | Benign - class 1 |

The labels are written in sentence case. The filters read a class label whatever its case.

The score bar at the top of the form draws this scale as posterior probabilities of pathogenicity
(Tavtigian: a prior of 10%; the odds double with roughly every point). Benign is below 0.1% and
Pathogenic above 99%, so both are short end caps. Each VUS point has its own cell, with a tick at 10%,
18.8%, 32.5%, 50%, 67.5% and 81.2%; likely pathogenic starts at 90%. The arrow sits in the cell of the
current total.

**BA1 overrides the points.** An accepted BA1 (allele frequency 5% or more) makes the variant Benign,
whatever the other criteria say.

**Each criterion counts once, at a strength it allows.** The dialog offers only these strengths, and
the server refuses a classification that lists a criterion twice or at another strength.

| Criteria | Strengths |
| --- | --- |
| PVS1, PS1–PS4, PM1, PM3–PM6, PP1–PP5 | Very strong, Strong, Moderate, Supporting |
| PM2 | Moderate, Supporting |
| BA1 | Stand-alone |
| BS1–BS4, BP4 | Strong, Moderate, Supporting |
| BP1–BP3, BP5–BP7 | Moderate, Supporting |

**Some criteria are never applied together**: they would count one piece of evidence twice, or read it
both ways. Checking one unchecks the other, which then shows ⊘; checking that one swaps them back. The
server refuses a classification that applies both.

| Pair | Why |
| --- | --- |
| PS2 / PM6 | One de novo observation is either confirmed (PS2) or assumed (PM6), never both (ClinGen SVI). |
| PVS1 / PP3 | In silico predictions add nothing to a predicted null variant (ClinGen SVI). |
| PVS1 / PM4 | A null variant's change of protein length is counted by PVS1 (Abou Tayoun et al. 2018). |
| PS1 / PM5 | The pathogenic variants at one residue are counted once. |
| PS3 / BS3 | The functional evidence is weighed to one conclusion (Brnich et al. 2020). |
| BA1 / BS1 | One population frequency is counted once. |
| BA1 / PM2, BS1 / PM2 | A variant is common or rare, not both. |
| PM4 / BP3 | An in-frame change is outside a repeat region (PM4) or in one (BP3). |
| PP2 / BP1 | Missense variants are a mechanism of the gene's disease (PP2) or not (BP1). |
| PP3 / BP4 | One in silico prediction cannot argue both ways. |
| PP5 / BP6 | A reputable source reports one classification. |

Where the pre-evaluation would check both, it keeps the one listed first, unless the other scores
more. PP1 and BS4 can be combined (they may come from different relatives), and so can PP4 and a de
novo criterion, though the de novo points read the same phenotype: weigh that yourself.

**PM1 and PP3 together count at most Strong** (4 points; ClinGen SVI, Pejaver et al. 2022): a hotspot
or critical domain and the in silico predictors read overlapping evidence. Checking or strengthening
one lowers the other to the strongest strength that fits, or unchecks it (⊘) where none does: PM1
Moderate takes PP3 Strong down to Moderate, PM1 Strong leaves no room for PP3. Either alone keeps any
strength it allows. The server refuses a save over the cap.

**What a criterion rests on.** Under the criteria, each checked one takes a short note and the PubMed
IDs of its publications, both optional. They are saved with the criterion, shown in the report as links
to PubMed, and offered with it when the criterion is offered for the same variant in another family.

**The condition the class is for.** A class is given for a condition. *Classified for* takes its name:
pick one of the gene's conditions in Monarch and OMIM, or one an earlier review names, which fills in
the MONDO or OMIM number, or type your own; then choose the inheritance. It changes no point and no
class. It is optional, but the report says so where a class 4 or 5 names no condition.

On save, CoGA writes the class to the variant as its classification and as the matching review tag,
and stores the condition and every criterion with its strength, note and publications for the audit
trail (see the [traceability reference](/docs/reference/clinical-traceability)). If you accept no
criterion, no class is saved. Saving also freezes the evidence the criteria read, as the dialog shows it:

- the ClinVar of each ALT, in the ClinVar release CoGA loads;
- the consequence, the HGVS c. description, the impact and the LoF call (LOFTEE);
- the gnomAD and other population frequencies and counts;
- the CADD, REVEL, SpliceAI, SIFT, PolyPhen and AlphaMissense values of the variant's primary
  transcript;
- for a missense variant, its gene's gnomAD missense Z that PP2 reads, and where it came from (the
  gene profile or the VCF).

When one of them changes later, the report names it before sign-out.

### VUS tiers: hot to ice cold

The VUS band is split one tier per point by how close the points are to likely pathogenic (6), on the
VUS temperature scale of GeNotes (the Genomics Education Programme). Each tier is a band of the
probability of pathogenicity that the points give.

| Points | Tier (review tag) | Probability of pathogenicity | Reading |
| --- | --- | --- | --- |
| 5 | VUS — hot | 81.2–90% | 1 point short of likely pathogenic. Worth chasing more evidence. |
| 4 | VUS — warm | 67.5–81.2% | 2 points short of likely pathogenic. |
| 3 | VUS — tepid | 50–67.5% | Mixed or partial evidence. |
| 2 | VUS — cool | 32.5–50% | Some pathogenic support. |
| 1 | VUS — cold | 18.8–32.5% | Little pathogenic support. |
| 0 | VUS — ice cold | 10–18.8% | No net pathogenic support. |

The tier shows on the score bar and is saved as a review tag next to *VUS - class 3*, so you can
filter on it. A variant that leaves the VUS band loses its tier tag.

---

## The states of a criterion

| State | On screen | Meaning |
| --- | --- | --- |
| Applied | checked | The data supports it. It counts toward the score. |
| Consider | ● | A relevant but not decisive signal. Left unchecked for you to decide. |
| Argues against | ✕ | The data points the other way. Left unchecked. |
| Not applicable | n/a, greyed | Cannot apply to this variant. Still clickable. |
| Not combined | ⊘, dotted | Unchecked because a criterion it is never applied with is checked, or one that leaves it no room within a cap (PM1 Strong for PP3). Checking it swaps the two. |

Hover a criterion to see the evidence behind its state. You can change every state and every strength.

**A classified variant opens as you saved it.** **ACMG classify**, from any list, shows each saved
criterion checked or unchecked as you left it, with its strength and evidence. The pre-evaluation
checks and unchecks nothing in it, so saving again without changes keeps your criteria and the class
they give. It fills in evidence that is missing, and it marks every criterion (●, ✕, n/a) by what CoGA
suggests **now**, not by what it suggested when you saved. A criterion that applies since then
therefore shows ● and stays unchecked until you check it. The save stores the marks of now, and a mark
that moved goes into the audit trail. While the gene profile, the HPO terms, the Sample QC or the
phenotype score still load, the marks are those you saved.

**When a lookup fails.** If the gene profile or the family's HPO terms cannot be loaded, the dialog
says so and offers **Retry**. PVS1, BS2 and PP4 then read *not assessed* and are offered as Consider,
never scored as negative evidence. If the Sample QC cannot be loaded, parentage is not confirmed and a
de novo variant is offered as PM6; if the gene's phenotype score cannot, the de novo strength is left
to you.

**The evidence cards.** The in silico values carry the coloured dots of the variant card (seqr's
six steps; SpliceAI on the cut-offs of the pre-evaluation). The *Family* card says what the Sample QC
found for the proband and each parent, and the *Phenotype* card gives the gene–phenotype match with
the tier the de novo points read.

---

## What CoGA pre-evaluates

The rules read the variant's annotation (consequence, gnomAD, in-silico scores), its ClinVar (the
classification in the ClinVar release CoGA loads, never the annotation's), the gene profile (ClinGen dosage, GenCC inheritance modes, the gene's HPO terms and gnomAD missense Z), the
family genotypes, the Sample QC's parentage checks and the proband's HPO terms. The proband is the
member with the proband role, otherwise the first affected member.

| Criterion | State | Rule |
| --- | --- | --- |
| **PVS1** | Applied or Consider | Predicted null: stop gained, frameshift, canonical splice acceptor or donor, start lost, transcript ablation. Applied only when ClinGen scores the gene's haploinsufficiency as *Sufficient evidence* (3), read from ClinGen's own file or, where that file does not list the gene, from dbNSFP's copy: Very strong with a LOFTEE high-confidence call, Strong without. Offered as Consider (Strong) when LOFTEE calls it low confidence (`LC`) or flags it (for example `SINGLE_EXON`, `NAGNAG_SITE`), or VEP's NMD plugin predicts it escapes nonsense-mediated decay; the evidence says which. A lost start codon is offered as Consider at Moderate, the most it counts. Otherwise offered as Consider. |
| **PM2** | Applied or Consider (Supporting) | Applied: gnomAD allele frequency below 0.01%, or none in a callset annotated with gnomAD genomes (absent from gnomAD). Consider: no gnomAD frequency otherwise, or one that lists several values (see *Frequency* below). |
| **BA1** | Applied (Stand-alone) | gnomAD FAF95 (else allele frequency) 5% or more. |
| **BS1** | Applied (Strong) | gnomAD FAF95 (else allele frequency) from 1% up to 5%. |
| **BS2** | Applied (Strong) or Consider | Homozygotes in gnomAD. Applied when GenCC lists a recessive inheritance mode for the gene, otherwise Consider (Supporting). Always Consider (Supporting), with the reason, when the gene is known for incomplete penetrance (HPO, PanelApp) or ClinVar classifies the variant with low penetrance: a homozygote without the disorder is then not unexpected. Not marked when the annotation holds no gnomAD homozygote count: check gnomAD. |
| **PM4** | Consider (Moderate) | In-frame insertion or deletion, stop lost, or another protein-length change. Check that it lies outside a repeat region. |
| **PP2** | Consider (Supporting) | Missense, in a gene with a gnomAD missense Z of 3.09 or more. See *Missense constraint (PP2)* below. |
| **PP3 / BP4** | Applied, strength scaled | See *In-silico evidence* below. |
| **BP7** | Applied or Consider (Supporting) | Synonymous or intronic, with no predicted splice effect. See *Silent and intronic variants (BP7)* below. |
| **PP5** | Consider (Supporting) | ClinVar lists this variant as pathogenic or likely pathogenic, in the ClinVar release CoGA loads; a variant that release does not hold has no ClinVar, so neither PP5 nor BP6 is offered. Never applied: ClinGen's SVI advises against counting another lab's assertion. The evidence gives ClinVar's review status, its stars and the conditions. BP6 is then marked argues against. |
| **BP6** | Consider (Supporting) | ClinVar lists this variant as benign or likely benign, as for PP5. PP5 is then marked argues against. |
| **PP4** | Applied (Supporting or Moderate) | See *Phenotype (PP4)* below. |
| **PS2 / PM6** | Applied or Consider, strength from the phenotype | Called in the proband and reference in both parents: PS2 where the Sample QC confirms the parents, PM6 where it does not. See *De novo (PS2, PM6)* below. |
| **PP1** | Consider (Supporting) | Carried by 2 or more affected family members. |
| **BS4** | Consider (Strong) | An affected family member is genotyped and does not carry the variant. |

PP1 and BS4 count people, not samples: two samples linked as the same individual are one family
member, a carrier when one of them carries the variant.

A ClinVar record with *Conflicting classifications of pathogenicity* is neither pathogenic nor benign,
so it pre-applies neither PP5 nor BP6. Neither does a value that lists classifications that disagree (*uncertain significance & likely pathogenic*). The
variant marks read ClinVar the same way; the ranking gives a list that names pathogenic its full ClinVar
score.

### Frequency (PM2, BS1, BA1)

PM2 reads the overall gnomAD allele frequency from the annotated VCF. When the VCF carries only the
exome and genome frequencies, CoGA uses the higher of the two. BA1 and BS1 read gnomAD's filtering
allele frequency (FAF95, the highest over its genetic ancestry groups), as ClinGen's SVI advises, where
the annotation has it, else the same allele frequency. The table names the frequency each criterion reads.
The highest sub-population frequency (popmax) is not used.

A variant with two ALT alleles (ALT `G,T`) is one record: the dialog then names the ALT whose
annotation the pre-evaluation reads (the one the card shows).

Only the criterion that fits the frequency stays active; the other two are greyed:

| gnomAD allele frequency | Active | Greyed |
| --- | --- | --- |
| 5% or more | BA1 | PM2, BS1 |
| 1% up to 5% | BS1 | BA1, PM2 |
| below 0.01% | PM2 | BA1, BS1 |
| 0.01% up to 1% | none | BA1, BS1, PM2 |
| none, absent from gnomAD | PM2 | BA1, BS1 |
| none, otherwise | PM2 as Consider | none |

A variant with no gnomAD frequency is absent from gnomAD only where its callset was annotated with
gnomAD. Each variant's annotation names the gnomAD datasets its VCF header declares an allele
frequency of (from VEP's cache or a gnomAD file alike): exomes, genomes, the joint set, or a combined
frequency whose set the header does not name. The variant is absent from gnomAD, and PM2 is applied,
when:

- those datasets include gnomAD's genomes or its joint set;
- it lies on chromosome 1–22, X or Y;
- the annotation holds no gnomAD FAF95 or popmax of it, and no gnomAD allele frequency that lists
  several values.

Anywhere else PM2 is offered as Consider, and BA1 and BS1 stay open. The evidence says why:

- a gnomAD allele-frequency field lists several different values, for example one per record at the
  position. gnomAD holds the position, but CoGA cannot tell which value is this variant's and reads
  none of them. The evidence shows the values; PM2 is Consider too when the frequency CoGA does read,
  from the other gnomAD dataset, is below 0.01%;
- gnomAD was not annotated for the callset;
- the callset was annotated with gnomAD exomes alone, which cover only the exome capture regions,
  or with a combined frequency whose set it does not name;
- a chrM variant: gnomAD-MT is a dataset of its own;
- a contig gnomAD does not hold.

Check gnomAD before you apply PM2 there. CoGA does not read gnomAD's coverage at the position:
check it for a variant in a region gnomAD covers poorly. A classification freezes the gnomAD datasets
with its evidence.

### In-silico evidence (PP3, BP4)

REVEL decides first, with the ClinGen 2022 calibrated thresholds:

- **REVEL 0.644 or more** → PP3: Supporting from 0.644, Moderate from 0.773, Strong from 0.932. A
  SpliceAI score of 0.2 or more is named in the evidence and adds no strength. BP4 is marked argues
  against.
- **REVEL 0.290 or less, with SpliceAI 0.1 or less** → BP4: Supporting up to 0.290, Moderate up to
  0.183, Strong up to 0.016. PP3 is marked argues against. With no SpliceAI score, BP4 is offered as
  Consider at the same strength: check the splice effect.

When REVEL does not decide:

- **SpliceAI** 0.2 or more → PP3 Supporting, whatever the score.
- Otherwise the **AlphaMissense** class: likely pathogenic → PP3 Supporting; likely benign, with
  SpliceAI 0.1 or less → BP4 Supporting, as Consider with no SpliceAI score.

SpliceAI is read as ClinGen's splicing recommendations calibrate it (Walker et al. 2023): a maximum
delta score of 0.2 or more predicts a splice effect, 0.1 or less predicts none, and a score in
between says neither. A prediction of a splice effect is Supporting evidence, however high the
score. A score of 0.1 or less gives no BP4 of its own: it lets BP4 from REVEL or AlphaMissense
apply, and BP7 (below).

The cut-offs were calibrated on SpliceAI's raw maximum delta score over the tool's widest window
(10,000 bases), for the usual GT-AG introns. CoGA reads the score the annotation holds, as the
pipeline computed it. CoGA holds no RNA results: where a splicing assay of the variant exists, it
outweighs the prediction, and you set the criteria by hand.

Only a REVEL-based call marks the opposite criterion as argues against. With no REVEL, SpliceAI or
AlphaMissense value, PP3 and BP4 are not applicable. A REVEL value between the thresholds, or an
*ambiguous* AlphaMissense class, with no other signal leaves both open.

### Silent and intronic variants (BP7)

BP7 is for a variant that changes no amino acid and is predicted not to affect splicing, as ClinGen's
splicing recommendations apply it (Walker et al. 2023). Conservation is not read. The first row
that fits decides:

| Variant | BP7 |
| --- | --- |
| Intronic, nearer a splice site than +7 or −21 | Not applicable. |
| SpliceAI above 0.1 | Argues against. |
| No SpliceAI score | Consider: check the splice effect. |
| Synonymous, within 3 bases of an exon's edge (VEP's splice region) | Consider: BP7 does not apply at the first base or the last 3 bases of an exon, and the annotation does not say which edge. |
| Intronic, with no HGVS c. position to read | Consider: check the distance to the splice sites. |
| Synonymous, or intronic at or beyond +7 or −21 | Applied (Supporting). |

The intronic position is read from the HGVS c. description of the variant's primary transcript:
`c.100+7A>G` lies 7 bases after the donor site, `c.101-21T>C` 21 bases before the acceptor site.
VEP's splice-region terms are not read for it: their bounds differ. For a deletion, duplication or
insertion over a range, both ends must lie at or beyond +7 or −21, counted from the same exon edge;
one end nearer a splice site makes BP7 not applicable. A non-coding transcript (an `n.`
description), and a range counted from two exon edges with both ends beyond the bounds, give no
position.

### Missense constraint (PP2)

PP2 asks two things: the gene has few benign missense variants, and missense variants are a common
mechanism of disease in it. CoGA reads the first from the gene's gnomAD missense Z. At 3.09 or more
(the threshold ClinGen's Sequence Variant Interpretation working group discusses for PP2), it offers
PP2 as Consider (Supporting) for a missense variant. The second is your judgement, so CoGA never
applies PP2 for you: tick it once you have checked the gene's disease mechanism.

The missense Z comes from the gene profile. When the gene profile holds none, CoGA reads the VCF's own
`MISSENSE_Z`. The variant card shows the value PP2 reads as *Missense Z*, and pointing at the name says
where it comes from; where the gene profile holds one, the VCF's own is under *Other scores &
annotations* as *Missense Z (gnomAD, from the VCF)*. The evidence says which one PP2 read, for example
*gnomAD missense Z 3.52 (from the gene profile)*. A gene profile below 3.09 decides, even when the VCF
holds a higher value. Without a missense Z from either, PP2 is left unmarked.

### Phenotype (PP4)

PP4 reads a Monarch phenotype-match score from 0 to 1 (see the
[Monarch reference](/docs/reference/monarch-integration)): the gene's phenotypes against the affected
members' HPO terms. A variant from a list ranked with the **Phenotype priority** preset carries it;
for any other the dialog asks the server for the gene's score in the family, the same number.

- **0.6 or more** → PP4 Moderate.
- **0.3 or more** → PP4 Supporting.

Without a usable score (none, or below 0.3), CoGA applies PP4 Supporting when an HPO term is on both
the proband's list and the gene's list. CoGA never pre-applies PP4 above Moderate: raise it to Strong
yourself for a highly specific, single-gene phenotype.

### De novo (PS2, PM6)

The de novo criteria compare the proband with the proband's own parents: the father and mother the
pedigree links to the proband. The member roles do not decide it, because a grandparent can hold the
father or mother role too. The rules for the calls are those of the de novo inheritance filter.

- Both parents called reference with 8 reads or more, and the proband heterozygous → de novo. A call
  without a reported depth counts as enough.
- Both parents reference, but a parent has fewer than 8 reads → Consider. At that depth a parent can
  carry the variant without it being called: check the parents' reads.
- Both parents reference, but a parent has reads of the variant → Consider. See *Reads of the variant in
  a parent* below.
- Both parents reference, but the proband is homozygous → Consider. A de novo event changes one copy,
  so something else explains the second: a deletion of the other allele, uniparental disomy or a
  genotyping error.
- A parent carries it → PS2 and PM6 not applicable (inherited).
- A parent's genotype is missing → PS2 and PM6 not applicable (cannot be assessed).
- The pedigree does not link the proband to both parents → PS2 and PM6 not applicable (cannot be
  assessed).
- For a son on chrX or chrY outside the pseudo-autosomal regions, only the parent who passes on that
  chromosome counts: the mother for the X, the father for the Y. That parent must be called reference,
  with 8 reads or more, and the variant not called in the other. The son's own call can be `1`, `1/1` or
  `0/1`.

**Reads of the variant in a parent.** A parent called reference can still have a few reads of the
variant. CoGA warns from 2 alternate reads that are also at least 2% of the parent's reads. Alternate
reads are the reads of the ALT the proband carries. Both limits are provisional until they are checked on
the laboratory's own trios.

- PS2 or PM6 is then offered as Consider. The evidence gives the count, for example *3 alternate reads of
  40 (7.5%)*. The variant card marks the parent's AF.
- Such reads can be a missed call (the parent carries the variant, and the child inherited it),
  mosaicism in the parent, contamination or a read error. Look at them in IGV and at the contamination
  estimate in the Sample QC, and confirm with a deeper test of the parent. For a father on his son's X,
  or a mother on her son's Y, they do not explain the son's variant: that parent does not pass the
  chromosome on.
- A parent without a warning is not shown to be clean. A count of 0, or —, can also mean that the reads
  were not counted. Blood does not show mosaicism that is in the germline alone.

The warning changes no filter, ranking or de novo label. The **Family** card of the dialog shows them for
each member as *ALT/DP*: the reads of the ALT and the depth.

**Confirmed or assumed.** The [Sample QC](/docs/reference/sample-qc) checks each proband–parent pair
the pedigree records with KING kinship and IBS0. Where it passes for both parents (for a son's X or Y,
for the parent who passes it on), and the proband's Mendelian check does not warn or fail, parentage is
confirmed: **PS2**, and PM6 is greyed. Otherwise the de novo is assumed: **PM6**, and PS2 is greyed,
with the reason (no check, a warning, the Sample QC not loaded). A failed check (the genotypes are not
those of parent and child) marks both as argues against: resolve the Sample QC first.

**The strength** follows ClinGen's de novo points (SVI recommendation for PS2 and PM6). The phenotype
tier comes from the gene–phenotype match score, on PP4's cut-offs:

| Phenotype (match score) | Confirmed (PS2) | Assumed (PM6) |
| --- | --- | --- |
| Highly specific for the gene (0.6 or more) | 2 points, Strong | 1 point, Moderate |
| Consistent, not highly specific (0.3 to 0.6) | 1 point, Moderate | 0.5 points, Supporting |
| Matches only in general terms, as a genetically heterogeneous phenotype does (above 0, below 0.3) | 0.5 points, Supporting | 0.25 points, Consider |
| Not shown consistent (0) | 0 points, Consider | 0 points, Consider |

0.5 points is Supporting, 1 Moderate, 2 Strong and 4 Very strong. One proband reaches Strong at most:
further de novo cases in unrelated patients add their points, so raise the strength yourself when the
literature has them. The score weighs each matched HPO term by how few diseases share it, so generic
terms (intellectual disability, seizures) score low. Without a score (the proband has no HPO terms, or
the gene no Monarch phenotypes) the criterion is offered as Consider and the strength is yours.

The de novo criteria assume a patient with the disease and no family history. A proband not recorded
as affected, or a parent recorded as affected, makes the criterion Consider.

---

## Greyed as not applicable

Criteria that cannot apply to the variant are greyed, so the working set stays honest. They stay
clickable.

| When… | Greyed |
| --- | --- |
| Missense | PVS1, PM4, BP3, BP7 |
| Loss of function | PP2, PM5, BP1, BP3, BP7 |
| Synonymous | PVS1, PM4, PP2, PM5, BP1, BP3 |
| In-frame or other length change | PVS1, PP2, PM5, BP1, BP7 |
| Splice region or intronic | PVS1, PM4, PP2, PM5, BP1 |
| Intronic, nearer a splice site than +7 or −21 | BP7 |
| Frequency outside a criterion's band | the frequency criteria that do not fit (table above) |
| gnomAD counts no homozygotes (a count of 0) | BS2 |
| No REVEL, SpliceAI or AlphaMissense value | PP3, BP4 |
| A parent's genotype is missing | PS2, PM6 |
| The pedigree does not link the proband to both parents | PS2, PM6 |
| Inherited from a parent | PS2, PM6 |
| De novo, parentage confirmed by the Sample QC | PM6 |
| De novo, parentage not confirmed | PS2 |
| Fewer than 2 affected carriers | PP1 |
| No genotyped affected member without the variant | BS4 |

---

## Left for you

CoGA never pre-evaluates these: it does not hold the evidence. Apply them by hand:

- **PS1 / PM5** — the same or a different change at an amino-acid residue known to be pathogenic.
  CoGA stores only the variant's own ClinVar status, not a residue-level index.
- **PS3 / BS3** — functional studies.
- **PS4** — prevalence in affected individuals versus controls.
- **PM1** — mutational hotspot or functional domain.
- **PM3 / BP2** — in trans or in cis with a known pathogenic variant.
- **BP1** — missense in a gene where truncating variants cause disease.
- **BP3** — in-frame change in a repeat region without known function.
- **BP5** — an alternative molecular cause of disease was found.

---

## Mitochondrial (mtDNA) variants

**ACMG classify** on a variant from the family's **mtDNA analysis** page uses an mtDNA rule set, after
the ClinGen mtDNA specifications (McCormick et al. 2020). The mitochondrial genome is haploid and
maternally inherited, so the nuclear rules do not fit. The points, classes and VUS tiers are the same;
only the pre-evaluation differs.

| Criterion | mtDNA rule |
| --- | --- |
| **PVS1** | Very strong for a predicted-null change in a protein-coding mt gene. Not applicable at tRNA, rRNA and control-region loci. Consider when the locus type is unknown. |
| **PM2 / BS1 / BA1** | mtDNA thresholds: BA1 0.5% or more (stand-alone), BS1 0.02% or more, PM2 below 0.002%. With gnomAD-MT or HelixMTdb annotated, BA1 and BS1 read the highest homoplasmic frequency, and PM2 is applied only when the heteroplasmic frequency is below 0.002% too (else Consider). Without them, the annotation's gnomAD frequency; with none at all, PM2 is Consider and BA1 / BS1 stay open. A MITOMAP polymorphism or haplogroup marker goes to BS1. |
| **PP5 / BP6** | From the MITOMAP or ClinVar status (ClinVar from the release CoGA loads, MITOMAP from the mutserve annotation): pathogenic → PP5; benign or polymorphism → BP6, both offered as Consider, never applied. A conflicting ClinVar record reads as uncertain: neither. |
| **PP3 / BP4** | Not applicable: the mtDNA predictors (MitoTIP, APOGEE, HmtVar) are not loaded. Assess by hand. |
| **PM1** | Consider (Moderate) at tRNA loci. |
| **PS2 / PM6** | Not applicable: maternally inherited. |
| **PP1 / BS4** | Maternal segregation. Consider PP1 when 2 or more affected family members carry it and the mtDNA page reads *Maternal transmission*: the proband's mother, as the pedigree links her, carries it, and so does the proband or a sibling of the same mother. Consider BS4 when an affected member does not carry it. Both count every affected member, also relatives outside the maternal line: check that they share the proband's mtDNA. |
| **PP4** | Supporting when an HPO term is on both the proband's and the gene's list; the evidence text notes the proband's heteroplasmy. |
| PP2, PM3, PM4, PM5, BP1, BP2, BP3, BP7, BS2 | Not applicable. |

---

## External evidence links

The dialog header links the variant to **gnomAD**, **ClinVar** and **DECIPHER**, and to a **PubMed**
search that combines the gene (or protein change) with the proband's HPO terms. Use it to check whether
the gene–phenotype link is published.

---

## Copy-number variants (ClinGen CNV classifier)

On the structural-variant page, **ACMG (CNV)** opens a separate classifier that follows the ClinGen /
ACMG technical standard for copy-number variants (Riggs et al. 2020). Choose **Copy-number loss** or
**Copy-number gain** at the top: the two have different criteria and point values. CoGA opens on the copy
change it reads from the SV: loss for a deletion and gain for a duplication, whatever the subtype
(`DEL:ME`, `DUP:TANDEM`), and for a `CNV` what the copy numbers of its carriers say. A `CNV` opens on
loss when a carrier has fewer copies than usual, also when another carrier has more, and when no copy
number is stored for its carriers: check the kind before you score. An SV that changes no copy number
opens on gain when it is an insertion and on loss otherwise. A saved classification opens on the kind it
was saved as.

Each criterion carries the point value of the published tables (with the 2021 correction), some with
an adjustable range, and counts once. Some rows open at 0 points, and ticking one scores nothing until
you enter its points: the rows for which the tables name several values (4A to 4C per confirmed or
assumed de novo case, 2E of a loss and 2I of a gain by PVS1 strength), the rows that refer to another
row (5A, 5D, 5E), and the rows the tables themselves start at 0 (4D, 2C-2 of a loss). A row the tables
score per case, per family or per study (4A to 4E, 4I to 4N) takes the sum over all of them, up to its
maximum. Points are read to two decimals. A points field shows what it recorded when you leave it,
and an emptied one keeps the points it had.

Of some rows only one applies: 1A or 1B, the two answers to one question; one of 3A to 3C, the tiers
of one gene count; and one of 4F to 4H, the tiers of one segregation count. The highest of those, 4H,
is the +0.45 the tables give the segregations at most. The de novo rows 4A–4C share a maximum: they
count at most +0.90 together. Each section names its rule. While two rows of which one applies are
ticked, or 4A–4C are over their maximum, the dialog says so beside **Save classification** and does not
save. It unticks no row itself: untick the tier CoGA suggests when you tick another. On save, the
server keeps each value within its allowed range,
to two decimals, refuses a classification that lists a criterion twice, accepts two rows of which one
applies or passes the shared maximum, and recomputes the total. A ticked criterion takes the PubMed IDs
of its publications beside its note, and *Classified for* the condition the class is given for, as in
the ACMG dialog. Saving also freezes the evidence the
suggestions read, so the report can tell when it changes (see the
[traceability reference](/docs/reference/clinical-traceability)). An event called by several callers is
a row per caller, each with its own genes and inheritance: the classifier reads, and the save
freezes, the row you opened it from.

| Points | Class |
| --- | --- |
| 0.99 or more | Pathogenic - class 5 |
| 0.90 to 0.98 | Likely pathogenic - class 4 |
| −0.89 to 0.89 | VUS - class 3 |
| −0.98 to −0.90 | Likely benign - class 2 |
| −0.99 or less | Benign - class 1 |

CoGA suggests only what the structural-variant record, the assembly's transcripts and ClinGen's dosage
curation show, and it scores nothing: **a new classification opens at 0.00, with no criterion that
carries points ticked**. Every suggestion that is not ticked is named in one list on top of the dialog,
under *Suggested by CoGA, not scored until you tick it*, so that none is overlooked; the list says of
each what CoGA read, and marks the ones you have ticked. A row's note holds what CoGA read, and what the
criterion asks beyond that stands under the row and is not saved. If you tick one, add what you found to
its note.

| Suggested | When | Ticked |
| --- | --- | --- |
| 1A (0) | The event hits an exon of a protein-coding gene. | Yes |
| 1A (0), marked | The event lies in introns alone, over no exon. Check whether it affects the gene: if it holds no functionally important element, 1B applies. | No |
| 1B (−0.60) | The event overlaps no protein-coding gene. 1B also asks for no other known functionally important element, such as a regulatory region or a non-coding gene, which CoGA does not read. | No |
| Section 3 gene count | The genes the event hits an exon of: for a loss 0–24 is 3A, 25–34 +0.45, 35 or more +0.90; for a gain 0–34 is 3A, 35–49 +0.45, 50 or more +0.90. For an event that changes no copy number (an inversion, a translocation, an insertion, a complex event) only the genes a breakpoint disrupts count, so the tier is 3A whatever it spans. | Only 3A, which carries no points |
| Section 2 | What ClinGen's dosage curation says of the regions and genes the event covers or cuts: *Regions and genes ClinGen scored*, below. | No |
| 5A (0) | The SV is de novo by the parents' calls. Its points are those of the row of 4A to 4D that fits the phenotype, confirmed or assumed. | No |

The gene content (1A, 1B) and the gene count read the protein-coding genes the event overlaps on the
assembly's transcripts, one transcript per gene. The published row counts genes wholly or partially
within the event: a gene the event lies only in an intron of is not in CoGA's number. The genes its
caller lists are not counted: that list names non-coding genes and genes beside the event. Where CoGA
could not read the genes over the whole event, it suggests neither section and says so at the top of
the dialog: count the genes yourself. That is so when it holds no transcripts for the assembly or the
chromosome, and when the call of a breakend does not say where its other end lies.

### Regions and genes ClinGen scored (section 2)

ClinGen scores genes and regions for haploinsufficiency (HI: losing a copy causes disease) and for
triplosensitivity (TS: an extra copy does). A loss is read by HI. A gain is read by TS, and by HI for the
genes it holds or breaks. **Only score 3, sufficient evidence, counts as established.** The
regions come from the clinical CNV knowledgebase of the assembly, the gene scores from ClinGen's own
dosage file.

| Suggested | For a loss | For a gain |
| --- | --- | --- |
| 2A (+1.00) | It covers at least 90 % of an HI 3 region, or a whole HI 3 gene. | It covers at least 90 % of a TS 3 region, or a whole TS 3 gene. |
| 2B (0) | It covers less of an HI 3 region. If the causative gene or critical region is inside, score 2A. | It covers less of a TS 3 region. The same question. |
| An HI 3 gene, taken in part | The 5' end: 2C-1 (+0.90). The 3' end: 2D-4 (+0.90), or 2D-3 (+0.30) for the last exon alone. Both ends inside the gene, over an exon: 2E, its points by the PVS1 strength. | One end inside the gene: 2J (0), or 2K if the phenotype is highly specific for loss of the gene. Both ends inside: 2I, its points by the PVS1 strength. |
| An HI 3 gene, whole | 2A | 2H (0) |
| Benign | 2F (−1.00) | 2D (−1.00) when neither end lies in a protein-coding gene, else 2E (0) |
| 2H (+0.15) | No HI 3 gene or region is hit, and the event hits an exon of a gene with a gnomAD pLI of 0.9 or more. That is one haploinsufficiency predictor, where 2H asks for two or more. | Not suggested from the pLI |

A row is marked once. Where a region and a gene both support it, its note names both.

**Check the call and its breakpoints before you tick a row.** A score 3 says what losing or gaining
the region or gene can do, not that this call is real or that its ends are exact. Some score 3 regions
have reduced penetrance: not every carrier becomes ill. So **a class of Pathogenic that rests on 2A is not
a prediction for this patient**: weigh the region's penetrance and the phenotype, and note what you found.

**Why 90 % of the region.** Known syndrome CNVs have their ends in repeats, so a caller often places them a
little inside the region. From 90 % CoGA counts the region as whole, and the note always gives the share
covered. The part that is missed can still hold the gene that matters: check it. The 90 % is a
provisional limit: the laboratory has yet to confirm it on its own CNVs. **Keep known CNV syndromes** in
the structural-variant search uses half of the region, because it answers another question. There a low
limit only keeps one more SV in the list for you to look at; here it would propose the points of
Pathogenic for half a region, which may lack the gene that causes the disease.

**Benign regions.** ClinGen's score 40 means that dosage sensitivity is unlikely. CoGA suggests a benign row
only for an event that lies wholly inside such a region, and never:

- on chrX or chrY;
- for a loss that leaves a carrier no copy (a homozygous loss), or whose calls do not say whether a copy is
  left;
- when the event hits a gene or region scored 3 for its change, or when CoGA could not read whether it does.

A loss that is benign in itself can still uncover a recessive variant on the other copy.

**What CoGA says when it suggests nothing.** Section 2 of the dialog states:

- that no region or gene with score 3 overlaps the event, with the knowledgebase and the dosage file it
  read and their dates; where part of it could not be read, the sentence claims no more than CoGA read;
- that the assembly has no clinical CNV knowledgebase, that the genes could not be read, or for how many
  genes ClinGen's dosage file was not read;
- each recurrent CNV region without score 3, and each region whose records in the knowledgebase give
  different scores. They are named and suggest nothing;
- an HI 3 gene the loss touches in an intron alone, and a TS 3 gene a gain takes in part: no row of
  section 2 reads either;
- a benign region, with the reason its row is not suggested.

CoGA suggests nothing from scores 1, 2 and 30. It does not work out the reading frame or the strength of
PVS1, and does not read the CNVs of population databases (DGV, gnomAD-SV): 2G, 4O and a gain's 2C and
2F are yours to judge. For an event that changes no copy number (an inversion, an insertion, a
translocation, a complex event) it suggests nothing in section 2.

An inherited SV gets no suggestion in section 5: its row depends on the carrier parent's phenotype.
For an SV of a caller that calls each sample apart (HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre or
a manual file), the section shows the parent's own call, or that no parent has one and how deep each
was read over it. A missing call does not show that the SV is de novo, so 5A is not suggested.

Each kind has its own suggestions. Switching from loss to gain suggests the gain's own section-3 tier;
section 2 is read for the event's own change alone, and says so for the other. None of the loss's
criteria, points or notes come along, and the same holds the other way round. What you change in one
kind stays with that kind: switch back and it is as you left it; it never appears in the other kind.
Only the kind shown when you save is saved.