Record your interpretation as you go. Review state is kept per family: the same variant in two families
has two separate records. In a family of several analyses (short-read and then long-read WGS of the same
DNA), it is kept per analysis too: a review belongs to the analysis you review the variant in, and is in
that analysis's signed version only. A variant both analyses hold has a review in each you review it in,
each with its own classification, tags and note. A review made before the family held an analysis
counts in each analysis until you review the variant there.

### On each variant

Each row or card has **Review**, **Exclude** and **Report** (one-click tags), **Tags & notes** and **ACMG
classify**. An excluded variant stays in the list. Its card folds to its heading and a bar marked
*Excluded*, with who excluded it and on which day: **Show card** unfolds it, and **Undo exclude** takes the tag
off again. In the table view
its row is dimmed.

To go through the list one card at a time, fold each card when you are done with it: the caret before
the card's heading folds it to that heading and the change (HGVS.c and HGVS.p), and the next card is
the first open one. The caret opens the card again, an excluded card's included; a compound-het gene
or a carrier screen's gene folds from its caret to its heading and the changes of its variants, and
each card in it folds on its own. A fold changes no review and is saved nowhere:
the cards you folded open again when you load the page anew. The small-variant, monogenic NIPT and
structural-variant cards fold alike; a folded SV card shows its locus and caller under its heading.

- **Tags.** The built-in tags are *Review*, *Send for validation*, *Validated*, *Validation did not
  confirm*, *Confident AR single hit*, *Excluded* and *Report*, the ACMG class tags, the VUS tiers and
  *Secondary finding*. The ACMG classification sets the VUS tier, so **Review** does not offer the
  tiers. A superuser or an administrator can add custom tags for one project or for
  everyone. A renamed custom tag stays on every review that holds it. A deleted one stays too, marked
  *(deleted)*: untick it to remove it from a review. It can no longer be added.
- **Class.** A row or card shows the review's class once. A class word typed as the classification
  (*VUS*) gives its class; otherwise the review's class tag gives it, the most severe of two;
  otherwise the classification as typed. A class tag of another class is not shown beside it. The VUS
  tiers and *Secondary finding* are tags, never the class. The filters, the Variant Explorer and
  **Download CSV** read the class the same way; the CSV also gives the classification as typed, in
  *Classification text*.
- **Review**, **Exclude** and **Report** change the tags only: the classification stays as stored.
  **Tags & notes** opens on the class shown. Choosing another class there, or none, replaces the
  classification and every class tag; left alone, the save keeps both as they are.
- **Notes** keep your reasoning with the variant.
- **Who and when.** A card shows its tags and note first, just under its heading, each with who added
  it and on which day; one analyst's tags of one day share one line. **Review** and **Report** show there too, beside
  their pressed buttons; who excluded a variant is on its *Excluded* bar. A note stays its writer's
  until someone changes it: adding a tag or a class does not make it theirs.
- **Report** puts the variant in the family report.

### Classified before in CoGA

A variant that another review in CoGA classifies says so on its card (an SV also in the table, under *In
CoGA*), in the review dialog and in the ACMG or CNV dialog: each class, with how many reviews give it. Open the line to see the newest of them, with
the family, the date, the points, the criteria, the note, and whether the class is signed. *Changed since
signed* means that the review has another class now than its latest signed version.

- It counts the reviews of the patient families in your own projects on the same reference assembly, and those
  you made of this family in another of its analyses. A review in a project you cannot open is not shown
  and not mentioned, so a variant without the line can still be classified elsewhere in the laboratory.
- A small variant is found by its alleles, also when the other VCF writes them in another form.
- An SV is found by the rule that counts its families *In CoGA*: the same kind, overlapping by at least
  80 % of the longer one, or for an insertion or breakend within 1 kb. Each review shows where its own
  family's call lies: compare the two, since a class can rest on a gene only one of them covers. SVs that
  only an embryo carries are left out.
- Another family's class is not evidence of its own: read why it was given before you rely on it.
- When you give the variant another class than one of those reviews, the dialog shows the difference and
  asks for a short reason. The reason goes to the clinical audit trail with your classification. You can
  save without one.

### ACMG classify

**ACMG classify** opens a dialog that pre-evaluates the ACMG/AMP criteria from the variant, the gene and
the family genotypes, and scores them on the ClinGen points scale.

- Each criterion shows as **checked** (the data supports it), **●** (consider), **✕** (the data argues
  against) or **n/a** (cannot apply). Hover it for the evidence; click to change it, and pick its
  strength. Only checked criteria count.
- Some criteria are never applied together, such as PS2 and PM6, or PVS1 and PP3. Checking one
  unchecks the other, which then shows **⊘**; hover it for the reason. PM1 and PP3 together count at
  most Strong: setting one lowers the other to fit.
- A criterion marked **↺** was applied to this variant in another review in CoGA. It opens with that
  review's strength and evidence but unchecked: hover it to see whose it is, and check it when it holds
  here too. Only criteria about the variant itself that an analyst judges are offered so: PS1, PS3, PS4,
  PM1, PM5, BS3, BP1 and BP3. De novo, segregation, in-trans and phenotype criteria belong to one family
  and are never taken over.
- A de novo variant is **PS2** where the Sample QC confirms the proband's parents, and **PM6** where it
  does not. Its strength follows ClinGen's de novo points: how specific the proband's phenotype is for
  the gene, from the gene–phenotype match score.
- A parent called reference can still have reads of the variant. From 2 such reads that are also at least
  2% of the parent's reads, PS2 or PM6 is ● (consider): look at the reads in IGV before you apply it. No
  such reads in a parent can also mean that they were not counted.
- A variant without a gnomAD frequency is **PM2** (absent from gnomAD) only on chromosomes 1–22, X
  and Y of a callset annotated with gnomAD's genomes or its joint set. Elsewhere, and where the
  annotation lists several gnomAD frequencies, PM2 is offered as ● (consider): check gnomAD before
  you apply it.
- The bar at the top shows the points, the class and, for a VUS, the tier (*hot*, *warm*, *tepid*,
  *cool*, *cold* or *ice cold*).
- Under it, the **Evidence** cards show the data the criteria are weighed on: the consequence and
  transcript, the population frequencies (gnomAD AF and FAF95, homozygotes, the in-house cohort), the
  in silico scores (REVEL, CADD, AlphaMissense, SpliceAI, with the variant card's coloured dots), the
  gene's inheritance and constraint, ClinVar, the proband's HPO terms and the gene–phenotype match,
  each member's genotype with the reads of the ALT and the depth (*ALT/DP*), and what the Sample QC says
  of the proband's parents. Each card names the criteria it informs.
  A value the annotation does not hold shows as —. Fold the cards away to see only the criteria.
- The header links to gnomAD, ClinVar, DECIPHER and a PubMed search on the gene and the patient's HPO
  terms. ClinVar, here and on the variant card, opens the record of the allele in the ClinVar release
  CoGA loads (its VariationID). Without one it searches ClinVar for the variant's rsID; else for the
  change on a RefSeq transcript (`NM_…:c.…`): the variant's own, or the one MANE pairs with its
  Ensembl transcript; else for every record at the variant's position on GRCh38 or GRCh37. ClinVar
  knows no Ensembl transcript.
- **What the checked criteria rest on** takes a short note and the PubMed IDs of the publications for
  each checked criterion. Both are optional.
- **Classified for** names the condition the class is given for, and its inheritance. The list offers the
  conditions known for the gene and those of the earlier reviews; you can also type one. **Tags & notes**
  and **ACMG (CNV)** ask it too. The report warns where a class 4 or 5 names no condition. The card
  then names the condition with who classified the variant last, and on which day; a note or a tag you
  add later leaves that name.
- **Save classification** stores the class as the variant's classification and review tag, with its
  condition, every criterion and your note; the server recomputes the class. It also freezes the evidence the dialog
  read — each ALT's ClinVar in CoGA's release, the consequence and LoF call, the population
  frequencies, the in-silico scores and, for a missense variant, the gene's missense Z — so the report
  can later tell whether it changed, and what.
- Opening a classified variant again shows the criteria as you saved them, marked by what CoGA suggests
  now. A criterion that applies since then shows ● and stays unchecked until you check it.

> **Decision support, not an autoclassifier.** The dialog pre-positions the criteria; you confirm them,
> adjust the strengths and add a note.

A variant opened from the **mtDNA analysis** page gets a mitochondrial rule set.

### Structural variants

The structural-variant page works the same way: **Review**, **Exclude**, **Report**, tags and notes, and
**ACMG (CNV)** for the ClinGen copy-number classifier. It suggests what the SV shows and scores
nothing by itself: every new classification opens at 0.00, with the suggestions that carry points named
on top of the dialog for you to tick. Its gene content (section 1) and gene count (section 3) count
the protein-coding genes the SV hits an exon of, by the assembly's transcripts, not the genes the
caller lists; where CoGA could not read those genes it suggests neither and says so. Section 2 names the
regions and genes ClinGen scores 3 that the SV covers or cuts (2A from 90 % of a region, with the share
shown) and the regions of unlikely dosage sensitivity that hold it whole. It also says when nothing
matched, and what could not be read. Some of these regions have reduced penetrance: Pathogenic by points is
not a prediction for this patient. The signed version lists the suggestions you did not apply under the
criteria you did.
Saving a CNV classification also freezes its evidence, so the report can tell whether it changed.
An event called by more than one caller is listed once per caller, with one shared review; the classification freezes the evidence of the row you opened
it from. Small-variant and SV review are counted separately on the family page.

An SV card is laid out as a small-variant card. An SV over one or two genes is headed by those
genes; an SV over three or more genes, or between genes, by its region: its ISCN code, else its
cytoband, else its locus. The heading then gives where it lies against the genes, its type, its length
and its inheritance as read from the parents' calls. For one gene the location says how many of its
exons the SV overlaps (*Exonic · 3 of 12 exons*), or *Whole gene* where it spans the gene whole; for
three or more genes it gives only their number. An *Exonic* location and the number of genes are red.
Under a gene heading come the first gene's diseases, modes of inheritance and ClinGen dosage curation;
a region heading names no single gene's. A deletion or duplication over a known CNV region names it
there: a microdeletion or microduplication syndrome among ClinGen's recurrent CNV regions, or a region
ClinGen scores 3 for haploinsufficiency (a loss) or triplosensitivity (a gain). Each region links to
its page in the Clinical CNV explorer and states how much of it the SV covers: *whole region* in red,
or its share (*35 % of the region*). A region the knowledgebase holds twice (ClinGen's recurrent
region and its dosage curation) is named once, at the larger share. Up to three are named and the rest
counted; a card on an assembly
without a clinical CNV knowledgebase says so. **ACMG (CNV)** suggests 2A or 2B from the regions with score
3. A recurrent region without that score suggests nothing: weigh it yourself. A ranked SV's card shows its score alone, as a small-variant
card does: point at it for the breakdown. The columns are the variant (region flags, the ISCN code where
the heading names genes, locus and cytoband, the exons or intron of each gene the heading names,
caller), the genotypes and the frequencies (control and population, how many other families in CoGA
carry it). *More annotations & detail* lists every disease link of the first gene, the priority's
breakdown, the Needlr annotation (the genes Needlr lists, and its pLI, MOI, GenCC support, OMIM, GenCC
and HPO for them) and the other annotations: each population's frequency, the control support and the
rest.

The ISCN code is written as for a sequenced CNV, `seq[GRCh38] 16p12.1p11.2(start_end)xN`, for an SV
that gains or loses a copy. Its coordinates are the caller's, as the locus shows them. An SV that
starts within 1 Mb of the start of its chromosome's unique sequence and ends within 1 Mb of its end
is the whole chromosome, written without bands or coordinates: `seq[GRCh38] (21)x3`. The short arm and
centromere of chromosomes 13, 14, 15, 21 and 22 hold no unique sequence and are not read, so a
trisomy 21 read from 21q11.2 on is written `(21)x3`. An SV that leaves out more than 1 Mb at an end
is written with its bands and coordinates, even when it lies in the chromosome's first and last
band. The number of
copies is the one the caller states; a QDNAseq or WisecondorX segment's is read from its log2 ratio,
shown beside the code, and written as a range (`x1~2`) where the ratio lies between two whole numbers,
as a mosaic does; another call's is read from its genotype. Where the carriers differ, or no number
can be read, the code gives the bands and coordinates without one. The live report, the signed version
and the CSV (*ISCN*) carry the code as the card shows it, to copy into the EPD report.

The genes are those the SV overlaps by the assembly's transcripts (see *Gene location* under
[Structural variants, repeats, Paraphase and mtDNA](#specialised-analyses)), ranked, and the first one
or two head its card. Genes whose exons the SV overlaps come before genes it only lies in an intron of.
Then counts ClinGen's dosage score for what the SV does (3, then 2, then 1): triplosensitivity for
a gene an SV adding a copy spans whole, haploinsufficiency for any other, a gene a gain's breakpoint
lies in included. Then a disease with dominant inheritance, then any disease, then gnomAD's pLI. A
line under the heading gives the genes ClinGen scores 3 (for a gain, those it spans whole by
triplosensitivity and those a breakpoint lies in by haploinsufficiency), how many have a disease and
how many have a pLI of 0.9 or more. **Ranked gene list** opens the list of every gene with its exons or
intron, ClinGen curation, pLI, inheritance and diseases. The table's *Gene location* lists up to two
genes, and the CSV's *Exons or introns* all of them, in the same order. An SV between genes is headed
by its region, whatever gene its caller names beside it. The ranking changes no score or filter:
the table's and the CSV's *Gene* and the report keep the genes the caller names. The **ACMG (CNV)**
suggestions read these genes instead of the caller's list, their order no part of it: the gene
content and the gene count read the protein-coding genes the SV hits an exon of. The signed version
holds both: the genes the caller names, and the genes the SV overlaps in the card's order. Where the
card's heading does not name the caller's gene, its *Reported as* names it, and the **ACMG (CNV)**
title marks it as such.

[ACMG classification reference (rules, points, mtDNA, CNV)](/docs/reference/acmg-classification "further-reading")
