A conventional NIPT screens a pregnancy for aneuploidies and copy-number changes from the genome-wide
copy number of the **maternal plasma**. The laboratory's tool, ccnv, measures it; CoGA draws it and gives
an **automatic screening result per target**. A high-risk result calls for confirmatory diagnostic
testing; a low-risk result does not exclude an aneuploidy.

The validated claim covers **trisomies 21, 18 and 13 and the sex-chromosome aneuploidies**, in
pregnancies of more than 12 weeks, singleton or twin. Triplets or more, a vanishing twin, a maternal
organ or bone-marrow transplant or a blood transfusion in the months before sampling, and a known
maternal malignancy are outside the validated scope. A twin pregnancy gets one result, which does not
say which fetus a finding concerns.

### Setting up a conventional NIPT family

A package import makes the family when its package says `analysis_type: conventional_nipt` (**cNIPT**
in *Deliveries*) and names the pregnancy (`pregnancy_id`), with ccnv's bins, segments, calls and QC
file for the plasma. A folder of ccnv output added by hand is read the same way: give its **Pregnancy
ID**, and CoGA proposes the plasma as the mother of the pregnancy. The family page then shows a
**cNIPT** tab.

A family may hold the NIPTs of several pregnancies of one woman, each an analysis of its own. A cNIPT
and an mNIPT are one pregnancy only when their packages name the same pregnancy ID. The cNIPT page
shows one pregnancy at a time: choose it in the analysis list beside the family name
(*conventional NIPT of pregnancy ZW1*). The page opens on the pregnancy imported last. When the
pregnancy's package lists two or more fetuses, the page, the report and the signed version show the
**multiple-pregnancy note**: a fetal result may be present in one fetus or in more than one, and the
analysis cannot tell which (not so for a monozygotic twin).

One line on top of the page, the report and the signed version says whether the pregnancy lies within the
validated population above, with every fact it is read from. A fact nobody stated reads **not stated**,
and the pregnancy is then *not known to be within* the population; egg donation is not mentioned in it and
reads the same way. The line is a warning unless the pregnancy is within the population, but it holds back
no sign-out: read it before you sign. **Correct the facts** works as in the monogenic NIPT chapter (*The
validated population*).

### The cNIPT page

- **Result**, headed with the plasma's sample ID, lists chromosomes 21, 18 and 13, the sex chromosomes
  and the segmental CNVs first, each **High risk**, **Inconclusive**, **Low risk**, **No result** or
  **Not assessed**, with why. When the fetal fraction is below ccnv's limit of detection of
  arm-level events, chromosomes 21, 18 and 13 and the sex chromosomes are **Inconclusive** rather
  than low risk. Another autosome is listed with them when it is not low risk; every
  autosome is under *Every other autosome*. The segmental CNVs and every autosome other than 21, 18
  and 13 are marked **outside the validated claim**, here, on the report page and in the signed
  version: screen them as findings outside the claim.
- **Assessment**, in the same table, is what you make of a target's result. Click **Assess** and choose
  *Agreed with the result*, *Maternal or mosaic signal*, *Technical artefact* or *Repeat or new sample
  needed*; each but the first needs a note. It never changes the automatic result. Assess every target
  that is high risk, inconclusive or without a result: the sign-out asks for these. An assessment
  made of an earlier result says so, and is asked for again.
- **Maternal plasma** gives the fetal fraction the result uses (ccnv's effective one) and every other
  estimate, the fetal sex and the sex-chromosome call, the resolution (from which size segmental CNVs are
  assessed at this fetal fraction), and ccnv's warnings. *Read by ccnv as* says whether ccnv was run for a
  singleton or a twin pregnancy; when the package lists another number of fetuses, a warning says so.
- **Findings**, with their count, list every segment ccnv called and every segment in the grey zone,
  each with its size, log2 ratio, z-score, implied fetal fraction, origin and result. Click a region to open it in the
  chromosome view; under it stand its cytogenetic bands. A segmental CNV also shows how many
  protein-coding genes it overlaps, those ClinGen scores 3 for its loss (*HI 3*) or gain (*TS 3*) by
  name, and the known CNV regions it matches. The result reads none of these names.
- **Bounds of the rule** show the values the result applied. A bound QA has not set yet is marked
  **provisional**: provisional values are not validated. QA sets each bound in **Admin → Sequencing QC
  thresholds**, profile *Conventional NIPT*, each change with its reason.

In the genome and chromosome views the plasma's track has an axis of its own. Each segment takes the
colour of ccnv's call (purple where ccnv calls it discordant with the fetal fraction), and dashed lines
mark where a fetal trisomy and monosomy lie at the fetal fraction.

### Signing out

Sign the family out from its **Report** page, which shows the result above the reported findings. The
signed version keeps the result and your assessments as the cNIPT page showed them, with the bounds and
the files it was read from. A target without the assessment it needs asks for an acknowledgement with a
reason (*Unfinished reviews*). A plasma without a result, a result on provisional bounds, or a result that could not be read
at sign-out asks for an acknowledgement with a reason. When the family also holds another analysis (the monogenic NIPT of the pregnancy, or another
pregnancy's NIPT), each is signed out on its own: the **Report** page signs out the conventional NIPT
(of several pregnancies, the one you pick under *Analysis to sign out*; the button names it, **Sign out
the conventional NIPT of pregnancy ZW1**), and its record freezes and checks that analysis's data only.

[Conventional NIPT reference (the fetal fraction, the rule, the targets and the bounds)](/docs/reference/conventional-nipt "further-reading")
