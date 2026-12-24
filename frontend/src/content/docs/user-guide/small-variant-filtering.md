Most candidates are found on the **Small variants** page. The filters take a genome down to a short
list; the *Phenotype priority* preset puts it in order.

### The default view

The page opens with the **Phenotype priority (Exomiser-style)** preset on the **Mendeliome** panel, or on
the first gene panel requested for the analysis:

- HIGH or MODERATE impact;
- gnomAD exome, genome and popmax frequency 1% or below, and at most 10 homozygotes and 10 hemizygotes;
- a ClinVar pathogenic or likely pathogenic record overrides the impact and frequency cut-offs, so a
  pathogenic synonymous or splice-region variant and a common founder variant stay in;
- a variant SpliceAI scores 0.2 or more passes the impact cut-off, so an intronic, synonymous or
  splice-region variant that may alter splicing stays in (the *splice rescue*);
- ClinVar benign and likely benign left out;
- carried (het or hom) by each affected member, with genotype quality (GQ) 20, depth 10, allele
  balance 0.2 and 4 alt reads or more;
- inheritance *All, compound het grouped*: the compound-het pairs among the results are listed by
  gene, each gene where its best-ranked variant ranks, and every other variant on its own;
- a variant two other families carry in the same callset left out (*Other families ≤ 1*), unless
  ClinVar calls it pathogenic or likely pathogenic.

A panel is requested in the top card of the family ([Family workspace](#family-workspace)). **Requested
panels**, above the filters, then has a button for each one and one for the **Mendeliome**: a click searches
that panel with the other filters as they are. A saved search or a link with filters opens on its own
filters, never on the requested panel.

> **The default view hides variants.** A variant outside the panel searched, a common variant, a
> variant two other families carry in the same callset, a low-quality call, or a variant an affected
> member does not carry is not shown. Press **Clear all
> filters** before you conclude that a variant is not in the data.

### A family with several analyses

A family can hold several analyses, on the same DNA or on different samples of one person: short-read
and then long-read WGS, for instance. Each stays apart. When two or more of them have small variants
of their own, the page reads one analysis at a time: pick it in the list beside the family's name (the
analysis imported last is shown first). The list, its counts, the filters, the ranking and the CSV
export are that analysis's alone (a callset filter reads only the analysis's own callsets), and a
review you save is that analysis's review: a variant both callsets hold has a review in each
analysis, and each sign-out freezes its own. An inheritance filter reads the members the analysis's
package lists. The **Variant summary** offers the same list for its small-variant counts, and on the
workspace each curation line names the analysis whose reviews it counts. The **Structural variants**
page reads one at a time the analyses with structural variants of their own (the conventional NIPT of
each pregnancy), from a list of its own. The links between the family's pages keep the analysis you
read, and the genome view reads the analysis the page you came from named.

A member the analysis's package lists can still have no calls in it: long-read WGS of the proband
alone whose package lists the parents. A note above the results names such members. An inheritance
filter reads a call it does not find as reference, so while one is applied the note warns, for
instance: *The parents (MOTHER and FATHER1) have no calls in the long-read WGS analysis: the
inheritance filter reads their missing calls as reference, so it cannot leave out variants inherited
from them.* An affected member without calls leaves the filter no variant at all. The
**Inheritance** row says the same, and the CSV export names those members in its last column,
*Members without calls*.

One person sampled more than once (the blood, liver and muscle of a patient with a mitochondrial
disorder, each linked to the others as the same individual) is read as one person. The inheritance
models read people, not samples: an affected person carries a variant when one of their samples
does, so a variant in one tissue alone is kept, and an unaffected person carries it in none of their
samples. A compound-het pair needs one sample of the affected person to carry both variants. The
presets and the inheritance model's quick choices set an affected person's genotypes once, on the
sample with the clinical status, ticked *Any sample of this person*: any of the person's samples
meets that filter, its call-quality minimums too, and the person's other samples stay free. An
unaffected person's genotypes are set on each of their samples. Untick *Any sample of this person*
to ask one sample alone, such as *in the muscle, not in the blood*. The **Inheritance** row names
the samples it reads as one person, and the chip names them all: *Any of PROBAND_BLOOD,
PROBAND_LIVER, PROBAND_MUSCLE: Het*.

### ClinVar

> **One ClinVar: the release CoGA loads itself.** For a small variant, CoGA shows and uses one
> ClinVar: the classification in the ClinVar release that CoGA loads from NCBI each week, per
> assembly. The ClinVar in a callset's annotation (the ClinVar file the pipeline annotated with, or
> VEP's cache) is neither shown nor used, anywhere. A variant whose allele that release does not hold
> has no ClinVar.

That one ClinVar is what the card, the table's colours, the filters, the ClinVar P/LP override,
the ranking, the genome track, the ACMG criteria PP5 and BP6, the mtDNA status, the monogenic NIPT
page, the Variant Explorer and the CSV export read, and what a classification freezes as its
evidence. CoGA matches it on
the exact allele, never on the rsID or the position, and each ALT of a multi-allelic variant on its
own. A page reads one release, the one
current when the page was asked for. An assembly without a ClinVar release (T2T-CHM13, or before the
first load) has no ClinVar: the *ClinVar status* filter keeps nothing there and the excluded
statuses leave nothing out.

The import compares the annotation's ClinVar with CoGA's copy of the same release, as a check on
CoGA's allele matching (*ClinVar concordance* on the import page). That check is the only use of the
annotation's ClinVar. Structural variants and CNVs keep their own sources.

### Filters and presets

The filters sit under **Advanced filters**, closed when the page opens, one category to a row across
the page: **Phenotype**, **Structural second hit**, **Inheritance**, **Pathogenicity**, **Annotations**,
**In silico**, **Frequency**, **Call quality**, **Locations**, **Exclude** and **Review and curation**.
Closed, **Advanced filters** says how many categories have a filter set. A row's bar says how many
filters its category holds and carries its quick choice at the right; click the bar for the
category's fields. A category with a filter set is marked red at the left of its bar. **Expand all**
and **Collapse all** open or close every row.

- **Inheritance** has the inheritance model as its quick choice. *All, compound het grouped* keeps
  every variant the other filters keep, as *All* does, and lists the compound-het pairs among them by
  gene, as *Compound heterozygous* does. Every other variant stays a single result. The *Phenotype
  priority* and *Any affected* presets set it. *Dominant, incomplete penetrance* asks one copy of
  every affected member, as *De novo/dominant* does, but does not hold the unaffected members to
  reference: a variant that a healthy parent also carries is kept, for every gene. In the ranking
  such a variant weighs less than a dominant one and more than one that fits no pattern, except in a
  gene known for incomplete penetrance (the chip below), where it weighs as dominant and the score
  breakdown says so.
- **Annotations** groups the VEP consequences as seqr does: nonsense, essential splice site,
  frameshift, missense, in frame, synonymous, extended splice site, other, motif feature and regulatory
  feature. A group's own box ticks or clears all its terms. Beside them are the VEP impacts (HIGH,
  MODERATE, LOW, MODIFIER), and *Canonical only*, *MANE only* and *LoF only*. A
  saved search's term that no box offers is listed under *Other selected terms*, ticked.
  - Its *Quick* choice sets the consequences and the impacts together, and leaves the three
    switches as they are. *All* clears both. *High impact* ticks HIGH, and
    *Moderate to high impact* HIGH and MODERATE, with no consequence. *All coding* ticks the coding
    consequences (missense, frameshift, stop gained, stop lost, start lost, splice acceptor, donor
    and region, in-frame insertion and deletion, protein altering, synonymous and coding sequence
    variant), with no impact. Any other selection shows as *Custom*.
- **Frequency** has a slider per population. In its header, AF sets every population at once; AC and
  H/H set gnomAD's allele count and its homozygote and hemizygote counts. AF shows the maximum shared
  by the populations that have one, or *mixed* when they differ.
  - A maximum count keeps a variant without that count, as absent from gnomAD. When such a variant
    may be in gnomAD after all, a note above the list says how many passed unchecked (*Passed the
    gnomAD count filter unchecked*); hover it for what it counts.
  - *Other families ≤*, under *CoGA callset*, leaves out a variant that more other families carry in
    the same callset (the calls of one caller, such as Clair3 or DeepVariant): the mark of that
    caller's recurrent artefacts. Every patient family on the assembly counts, in any project; a
    control, an EQA case, a training family and a reference call do not; the card's *CoGA cohort* counts differently. The monogenic NIPT list applies it
    too, with the NIPT calls of every pregnancy as one callset; the Variant Explorer does not.
- **Call quality** sets the minimum genotype quality, allele balance, depth and alt reads of the
  members' calls, for all members at once or per member.
  - With *Affected only* on, only the affected members' calls are held to them, so a parent's
    reference call is not held to an allele balance it cannot have. Switched off, every member gets
    the minimums the affected members share.
  - A variant that only a member taken out of the family carries is not listed, here or among the
    structural variants. The total beside *All variants* counts every stored variant, these too.
  - *Pass variants only*, under *Filter value*, keeps a variant when every member's call that carries
    it passed its caller's FILTER (PASS, or no filter set), whatever *Affected only* says. Only the
    family's members count: a sample taken out of the family, or not yet added, holds nothing back. A callset
    of one file per sample gives each call its own FILTER, so a parent's reference call (DeepVariant's
    *RefCall*) holds nothing back. A multi-sample VCF gives the FILTER of the site.
  - The quick choices *High quality* and *Passing* turn it on, as in seqr; *All variants* turns it
    off.
- **Review and curation** keeps a variant by the class its review, or its compound-het pair's review,
  shows. A class word typed as the classification (*VUS*) gives its class; otherwise the review's class
  tag gives it, the most severe of two; otherwise the classification as typed. So *Likely pathogenic -
  class 4* also finds a variant classified by its class tag alone, and not one classified as *VUS -
  class 3* beside the *Pathogenic - class 5* tag: that variant shows class 5. Capitals do not
  matter.

For de novo and dominant, a male's call on chrX or chrY outside the pseudo-autosomal regions (`1` or
`1/1`) counts as one copy. A location entry that cannot be read (for example an end before its start)
is named under its field, and nothing is searched until you fix it. A per-sample minimum (GQ, DP, AF or
AD alt) that is not a number fails the search, and the message names it.

The annotation filters must all hold on one transcript of the variant: impact and consequence, the
transcript, HGVS, *Canonical only*, *MANE only* and *LoF only*, the in-silico scores and the
frequencies. So with *MANE only* and HIGH impact, a variant whose HIGH-impact transcript is not
its MANE transcript is left out.

- Under **In silico**, one of the predictors you set is enough; the SpliceAI minimum is one of them.
  A SpliceAI score at that minimum also passes the impact and consequence filter under
  **Annotations**.
- The **splice rescue** (*Splice rescue: also keep SpliceAI ≥*, under **In silico**) keeps a variant
  SpliceAI scores that much or more past the impact, consequence and in-silico filters, and leaves the
  other variants to those filters: unlike the SpliceAI minimum, it never drops a missense variant for
  want of a splice score. Every other filter still applies to the variant: frequency, callset
  recurrence, ClinVar, genotypes, *Canonical only*, *MANE only* and *LoF only*. A variant the rescue
  alone kept says **Kept by SpliceAI**, on its card, in the table and in the CSV. The scores are the
  pipeline's: a variant it gave no SpliceAI score, such as most larger insertions and deletions, is not
  kept this way.
- A SIFT or PolyPhen choice keeps a transcript whose prediction is exactly that one, whatever score VEP
  wrote after it. *deleterious* keeps `deleterious(0.01)` but not `deleterious_low_confidence(0.03)`,
  which is a choice of its own; *tolerated* leaves out `tolerated_low_confidence`.
- The gene, the rsID, the ClinVar status and the excluded ClinVar statuses apply to the variant as a
  whole. A gene keeps every variant annotated with it, including one VEP places just outside the gene
  (upstream or downstream), ranked or not. You can type an older name of a gene ([Gene names](#gene-names)).
- *ClinVar pathogenic / likely pathogenic overrules the frequency, consequence and in-silico
  filters*, under **Frequency** and on by default: a variant with an allele ClinVar calls pathogenic
  or likely pathogenic passes the impact, consequence and SpliceAI filter, the in-silico filter and
  every frequency and gnomAD count on every one of its transcripts, whatever their values, and the
  callset recurrence (*Other families ≤*). The other filters still apply to it: the transcript,
  HGVS, *Canonical only*, *MANE only*, *LoF only*, the ClinVar status, the genotypes. So a variant ClinVar classified pathogenic after the pipeline
  annotated the callset is not left out.
- The *ClinVar status* filter, under **Pathogenicity**, keeps a variant with an allele ClinVar gives
  a status you ticked. Its *ClinVar qualifier* options keep a variant ClinVar classifies with *Low
  penetrance* (whatever classification it qualifies) or as a *Risk allele* (established, likely or
  uncertain); they are offered to keep, not to leave out, as a pathogenic allele with low penetrance
  would go too. The excluded ClinVar statuses, under **Exclude**, leave a variant out only when
  ClinVar gives every one of its alleles an excluded status: a multi-allelic variant with one
  pathogenic allele is never hidden for another allele's benign status. The monogenic NIPT page reads
  them the same way, with the ClinVar P/LP override.

A card, a table row and a CSV row describe one transcript of the variant: MANE Select, else the
canonical one, else the most severe. The filters may have held on another. For example, *deleterious*
keeps a variant whose MANE transcript SIFT calls tolerated when a second transcript is deleterious;
HIGH or MODERATE impact keeps one that is synonymous on its MANE transcript and missense on another.
In that case:

- the card (under its transcript) and the table row (under its effect) say **Filters met on**, with
  the transcript the filters held on and its consequence, LoF and in-silico predictions that differ
  from the row's. The row's own values stay as they are;
- the card's transcript list marks that transcript *Filters met*;
- the CSV gives it in its columns *Filter-matched transcript* to *Filter-matched PolyPhen*.

**Filters met on** names a transcript whose own impact, consequence and scores meet the filters: a
variant that only the ClinVar override keeps names none. The ranking and **ACMG classify** read the
transcript the row describes.

> **MANE only needs GRCh38.** *MANE only* keeps a variant with a MANE Select or MANE Plus Clinical
> transcript. VEP sets these flags on GRCh38 only, so on a GRCh37 or T2T family *MANE only* keeps
> nothing.

The built-in presets are *Phenotype priority*, *Dominant strict*, *Dominant relaxed*, *Expanded carrier
screening*, *Compound het*, *Recessive hom*, *Recessive broad*, *Any affected* and *ClinVar review*.
All but *ClinVar review* leave out a variant two other families carry in the same callset and turn
the ClinVar override on. All but *Expanded carrier screening* and *ClinVar review* set the splice
rescue to SpliceAI 0.2. A preset saves the recipe, not the result; save your own to standardise a search. Compound-heterozygous
candidates, also under *All, compound het grouped*, and the findings of *Expanded carrier screening*
are listed by gene. Results show as cards, however many there are; *Table* above the list switches to
the table, and *Cards* back. A gene counts as one result.

The list is in order of position. In the table, a click on *Chr* or *Start* reverses that order for
the whole list, and a second click turns it back; every page and the CSV export follow it, and genes
listed as one result stay above the single variants. The gene and
the impact are those of the transcript each row shows, so they do not sort the list, and a ranked list
stays in its ranking's order. In a gene's frame, and on the NIPT page, the table's headers sort only
the rows shown.

At the top of the page, *Showing* counts the results, and *Variants* and *Genes* count what the
filters keep: the variants, and the genes they are in. Each variant counts toward the gene its card
names; a variant without a gene counts toward none. A count with a + is a lower bound. Above the
list, *Results* gives the number of variants and of the genes they are in (for example *151 variants
in 124 genes*).

A gene is a frame headed by the gene, as a single card is, with its diseases and inheritance once, and
holds each of its variants as the list of single variants shows it: as its full card, headed by its
place (*Variant 1 of 3*) and its change, or as a row of the table. Fold the frame to its heading and the
changes of its variants, or fold one card inside it.

A compound-het gene holds every variant of its pairs once. Its lines say which parent each variant came
from (*Paternal*, *Maternal*; *Parent not traced* where the parents' genotypes cannot tell), and each
card carries the same label. Then each pair that can be the recessive cause has a line of its own: its
phase, as the reads or the parents place it, and the pair review it holds, with the phase recorded
there. Two variants from the father and three from the mother are one gene with five variants and six
pairs: each paternal variant with each maternal one. Two variants from one parent are in cis and form
no pair.

A pair can also be a small variant and a structural variant, such as a deletion. The SV has a line of its
own with a link to it, and the pair reads for example *Variant 1 + deletion of exons 3–5 of 27 · In trans ·
by segregation*. *Not resolved by reads or segregation* means the two may sit on one copy. *Only copy: the
other copy is deleted* is a variant called homozygous inside the deletion. The pair has no review of its
own: review the variant here and the SV on its own page.

A card takes its colour from ClinVar, here and on the monogenic NIPT page: light red when ClinVar calls
the variant pathogenic or likely pathogenic, light green when it calls it benign or likely benign.
Classifications that disagree, such as *uncertain significance & likely pathogenic*, are a conflict:
light orange when one of them is pathogenic or likely pathogenic. Any other conflicting, uncertain or
other ClinVar status, or none, leaves the card white. In the table a row is tinted the same way, more
faintly, and the ClinVar chip takes the same colour. Beside it, a *Low penetrance* chip says that
ClinVar classifies the allele with low penetrance, so a carrier without the disorder is expected, and a
*Risk allele* chip that ClinVar classifies it as a risk allele. In the ranking, dominant with
incomplete penetrance weighs as dominant for a variant ClinVar classifies with low penetrance, as it
does in a gene known for incomplete penetrance.

A card shows one ClinVar value, labelled **ClinVar**: the classification of the ALT the card
describes, with its stars, in the release CoGA loaded (see *ClinVar*, above). It links to its
ClinVar record (the VariationID). Point at it and a box shows at once, as for the score, with each
ALT's ClinVar: its classification, review status and conditions, and for a record with conflicting
classifications each classification with its number of submitters (*Submitted as Pathogenic (3),
Uncertain significance (2)*). A variant the release does not hold has no ClinVar chip. **More
annotations & detail** has the same ClinVar section on every card, and says why an ALT has no
classification: *not in this release*, *no release loaded*, *not available for this assembly*, or
*only as part of a combination*.

Under its heading, a card names up to three diseases its gene is linked to: Monarch's causal links,
those more sources back first; else the gene's OMIM diseases; else Monarch's associations. The line
names the diseases alone: point at a name to see where it comes from (*Monarch (causal)*, *OMIM*, or
*Monarch (associated only, not causal)*). Each name opens the disease there. **+N more** opens
**More annotations & detail**, which lists every Monarch and OMIM link. *No gene–disease link cached*
means CoGA's copy of Monarch and OMIM holds none for the gene.

The line below names the gene's **Inheritance**: each mode a GenCC or ClinGen curation classified
Definitive, Strong, Moderate or Supportive gives it, dominant and recessive each in a colour of its
own. Hover a mode for the curations behind it. *None curated in GenCC or ClinGen* means the gene has a
disease but no such curation. Where ClinGen has curated the gene's dosage, **ClinGen** opens the gene's
page in ClinGen, and the haploinsufficiency (HI) and triplosensitivity (TS) chips beside it open the
dosage curation. A gene on the ACMG
secondary-findings list has a chip such as *ACMG SF v3.3*; hover it for the list's phenotype, category,
inheritance and variants to report. *The ACMG SF list could not be read* means no chip does not tell
you the gene is off the list; the gene page says which. A gene known for incomplete penetrance has an
*Incomplete penetrance* chip: HPO links it to a disease with incomplete penetrance, or a PanelApp panel
rates it green and Incomplete; hover it for those diseases and panels. Neither source is complete, so
no chip is no sign of full penetrance.

The card's columns:

- **Variant** opens with the transcript the card describes, then gives HGVS.g, HGVS.c and HGVS.p, the
  protein change in bold. HGVS.c and HGVS.p are on that transcript, without its accession. HGVS.g is
  VEP's (its HGVSg) where the annotation has it; otherwise it is written from the VCF record and is
  not HGVS-normalised. Hover the label to see which. Under them, **QUAL** is the call's quality in
  the callset; for a callset merged from per-sample files it is the highest of the samples' records.
  Each member's genotype gives the QUAL of their own record; from per-sample files a member whose
  record has none, or whose file lacks the variant, shows none.
  The gene's Ensembl ID, the alleles (REF → ALT) and the dbSNP IDs are under **More annotations &
  detail**.
- **Genotypes**: each member's call, its **GQ** (genotype quality) and its **AF** (allele fraction).
  Point at an AF for the reads behind it: the depth (DP) and the allelic depth (AD).
  A bold, amber AF is of a parent called reference who still has reads of a variant that the proband or
  another affected child of theirs carries: 2 or more, and at least 2% of the parent's reads. Point at it
  for what they can be.
- **Frequencies**: a *filter* row under a gnomAD frequency means the site fails gnomAD's own QC (AC0,
  RF …): gnomAD itself does not trust that frequency.
- **In silico**: a dot before each prediction shows how it reads, in seqr's colours: green and olive
  benign, grey indeterminate, yellow, red and dark red pathogenic (supporting, moderate, strong). The
  thresholds are seqr's, from ClinGen's calibration of the predictors; SpliceAI uses the cut-offs of
  CoGA's ACMG evaluation: olive up to 0.1, yellow from 0.2 however high the score, grey in between. pLI and Missense Z describe the gene and have no dot. On GRCh38 and GRCh37
  the SpliceAI score opens the variant in SpliceAI Lookup, which scores each transcript.

*Expanded carrier screening* is for couples only. The couple is the two partners the family links as a
couple, else its mother and father, else its two people. Two samples linked as the same individual are
one person, never a couple: a family of one person sampled twice has no couple. A partner sampled twice
carries what either of their samples in the analysis you read carries. It reads the gene panel requested
for the carrier screening, else *BeGECS v3*, as the **Carrier couple** page does. It keeps:

- the genes where both partners carry a high- or moderate-impact variant below 5% in gnomAD that at
  most one other family of the callset carries;
- the variants either partner carries on chrX outside the pseudo-autosomal regions, each on its own:
  a woman's carrier status alone puts a son at risk of an X-linked condition, and a man passes his X
  to every daughter.

Each gene is one result, with every variant either partner carries there: two, three or more. Its
frame says why the gene is a finding (*Both partners*, *X-linked*) and which variants each partner
carries; each variant's card names the partner who carries it, in that partner's colour.

A ClinVar pathogenic or likely pathogenic call overrides the frequency, callset recurrence and impact
cut-offs, so a common founder variant and a pathogenic synonymous or splice-region variant stay in. A ClinVar benign or
likely benign variant is left out, so it never makes a gene one both partners carry a variant in. The
X-linked rule does not read the partners' recorded sex. Mitochondrial variants are not part of it, as
mtDNA passes from the mother alone.

This list reads small variants only. In a family with an expanded carrier screening, the note above the
results links to the **Carrier couple** page, which reads the same small variants by the same rule together
with the couple's SVs, Paraphase results and repeats
([Specialised analyses](#specialised-analyses)).

Your saved searches are shared with the monogenic NIPT page. A search saved there can carry filters
that only the NIPT list applies: an inheritance view such as *De novo in the fetus*, the maternal/fetal
categories, the minimum confidence. This page does not send them and shows no chip for them; it names
them once under the active filters. *De novo in the fetus* is not
*De novo / dominant*, which reads the family members' own genotypes.

> **A search can stop part-way.** Compound-het and recessive pairing, *All, compound het grouped* and
> *Expanded carrier screening* read at most 5,000 candidates before they filter, ranked or not. When a search reaches that limit, a
> warning above the results says *"Results may be incomplete"* and after how many candidates the search
> stopped. The count is then a lower bound (for example *12+*), and a match beyond the limit is not
> shown. Narrow the filters with a region, a gene panel or a gene until the warning is gone.

### Gene names

Genes get new names, and papers, requests and older annotations keep the earlier ones. Wherever you type
a gene, CoGA reads its name by the names HGNC publishes, in any capitals:

- a present symbol always means its own gene: AGT is AGT, though it is another name of AGXT too;
- a former name or an alias of one gene means that gene: GBA is GBA1;
- a name of several genes means each of them: MLL2 is KMT2D and KMT2B.

A search then looks for the gene under all its symbols, so it also finds a variant whose annotation has
another one than you typed. **Above the results** CoGA says what it read, for example *GBA is a former name
of GBA1: the search reads GBA1.* The CSV file says it in its last column, and a marked search keeps it.
Look out for these lines, in amber:

- *no gene has this name*: a typing error, most often. CoGA then searches exactly that name alone, and
  an empty list says nothing about a gene.
- *The gene names are not loaded*: a former name could not be checked. An administrator runs the gene
  reference sync.
- A name of several genes among the genes to leave out leaves out none of them. Type the one you mean.

The structural variants, the variant explorer, the monogenic NIPT, the gene page and the chromosome
view's jump box read a name the same way. A [gene panel](#phenotype-matching) keeps the present symbol. A
region of interest takes the present symbol only: CoGA refuses any other name and says which to enter.

### Marking a search for the analysis

**Mark this search for the analysis**, above the results, keeps the applied search with the analysis:
which filters were set, what they read, and how many variants the search returned. Mark the searches
your conclusion rests on. CoGA marks none by itself and never asks for one. At the sign-out of a
rare-disease analysis their genes are those in which CoGA names a ClinVar pathogenic variant nobody
reviewed; without a marked search it does so in every gene ([Clinical report](#clinical-report)). A search
marked on a small requested panel covers few genes, so the sign-out then names fewer and counts the rest.

- Give the search a name. CoGA starts with the preset's and the gene panel's.
- CoGA runs the search itself and counts the variants. Where the list shows a lower bound, the mark
  says so: *more than 10,000 variants*, or *at least 12 variants, among the first 5,000 candidates it
  read*.
- The mark keeps the panel's version, the ClinVar release and, for a ranked list, the HPO terms of that
  moment. They stay as they were when the panel or the phenotype changes later.
- **Marked searches** under the button lists the analysis's marks of this page. **Open** runs one again
  on the data as they are now; **Remove** takes it off.
- Marking the same filters and order again replaces the earlier mark. An analysis holds 20 at most.
- *The family's variants changed after this search was marked*, or its pedigree, means that the count
  is from before that change: open the search, look again and mark it again. An import for another
  analysis of the family counts too.
- While an import or an upload of the family's variants runs, or after an import stopped part-way, CoGA
  refuses the mark and says so.

A marked search says what was searched, not which variants you looked at. Whoever may review the family
marks and removes; others see the list. The live report lists every marked search of the analysis, and
the sign-out freezes them ([Clinical report](#clinical-report)).

### The phenotype ranking

With *Phenotype priority* on, a **Score** column appears and the rows are ranked, best first. The score
combines the variant's own evidence (impact and predictors, ClinVar, rarity, fit with the pedigree) with
how well its gene matches the affected members' HPO terms. A ✦ marks a gene that matches. A card
shows the score alone. Point at it, in the table or on a card, for the breakdown: *Variant*,
*Pathogenicity*, *Rarity* and *Phenotype*, the compatible inheritance modes and the matched phenotypes.
On a card **More annotations & detail** lists it too. Tab to the score for the same box. The box stays
while the pointer rests on it, moves with the page as you scroll, and closes on **Escape**; so do the
boxes of the ClinVar chip and of an AF.

- A gene without Monarch data gets no phenotype credit and ranks lower; its *Variant* score is not
  affected. To find such novel-gene candidates, set **Rank by** in the **Phenotype** filters to
  *Variant score*: the whole ranking, not only the page shown, is then ordered by the variant score,
  the phenotype match left out of the order. The scores stay the same; the **Score** column and each
  card show the variant score and the rank in that order, and a note above the list says it is ranked
  so. The CSV export of a ranked list writes both scores and the rank.
- Without HPO terms on the affected members, the ranking uses the variant evidence only.
- The ranking changes the order of a search, not what it finds. With an inheritance mode or
  *Expanded carrier screening* it ranks the same variants and compound-het pairs the search finds
  without it. A gene is listed where its best-ranked variant ranks; each variant shows its own rank.
- The score orders candidates within the family; it is not a probability of pathogenicity.
- A warning that *"Ranking may be incomplete"* means more candidates matched than CoGA ranks at once
  (it says how many were ranked), so the best one may be missing. Narrow the filters: a region, a
  panel, a gene, or a tighter frequency or impact.

**Why the ranking can be instant.** CoGA stores a ranking once computed; a later open shows
*⚡ Prioritised ranking served from cache* and when it was computed. It is recomputed automatically
when anything it depends on changes: the phenotypes, the pedigree, the panel's genes and regions, the
filters (including review-tag filters), the family's variant data, the structural variants that count
as a second hit, or the reference data (the Monarch release, each import of the HPO ontology, gene
constraint, and the gene positions a panel or an excluded gene uses).

Narrowing from the Mendeliome to a smaller panel reuses the broader ranking, ranked from 1 within the
smaller panel, as long as the Mendeliome's genes and regions have not changed since that ranking was
computed. The smaller panel gets its own ranking instead when it reaches a variant the broader ranking
lacks (through a region of its own, such as the position PanelApp gives for a gene), or keeps one
variant of a compound-het pair without the other.

**Download CSV** exports the list in the order it shows, with *Priority*, *Variant score* and *Rank*
columns when the ranking is on, in the order it was ranked by. Its
*Classification* column holds the class each review shows on the page, *Classification text* the
classification as typed, and *Tags* the review's tags. *HGVSg* is VEP's HGVS.g; it is empty where
the annotation has none, since the CSV gives the position and alleles in their own columns.
*ClinVar* and *ClinVar stars* are those of the ALT the row shows, in CoGA's ClinVar release.

### One of two alleles

One copy of a variant does not explain a disease that needs two. A variant in such a gene says
*One of two alleles (recessive disease)*, in amber: on its card beside the gene's inheritance, in the
table under the gene, and in a column of the CSV export. It has the label when:

- every affected member who carries it has one copy, in each of their samples that holds it;
- every gene it is annotated with is curated autosomal recessive in GenCC or ClinGen, and in no other
  mode;
- it lies on an autosome;
- it is in no compound-het pair: the search and its ranking pair it with no other variant, and it holds
  no pair review.

Point at the words for the gene's curations and for what the search did about a second small variant:
it did not look for one, it found no pair among its results, or it stopped at its limit. An SV that
counts as a second hit is named there, with the allele it lies on. *Dominant disease described too,
limited evidence* means that GenCC or ClinGen also describes a dominant disease of the gene, with
limited evidence.

**Look for a second variant** opens the family's small variants of the gene in a new tab, up to 2 % in
the population and whatever their consequence. The second change can still lie where the list does not
show it: deep in an intron, an SV, a repeat, a poorly read exon.

The label hides nothing and changes no filter, no ranking and no ACMG criterion, so it is no reason to
set a variant aside. No label does not mean that one copy is enough: the gene may have no curated mode.
A carrier screening, a NIPT, a PGT and a family without an affected member have no label.

### Also hit by a structural variant

A small variant whose gene an SV overlaps carries an **SV badge** (for example `SV: DEL`), with a
`trans` or `cis` chip when a phase was decided. A deletion in trans with the SNV marks the gene
*effectively biallelic*, whatever the other SVs are. The badge's explanation lists each SV of the gene
with its own phase.

When an SV counts and the family's genotypes allow it, the inheritance models *Compound heterozygous*,
*Recessive* and *All, compound het grouped* list the two as a pair in the gene's frame. The structural-variant
page names the small variant on the SV ([Specialised analyses](#specialised-analyses)).

The badge is grey, with **not counted**, when no SV can be a second hit, and its explanation says why.
An SV counts when it damages the gene in an affected person and is:

- **sure enough**: it passed its caller's filter and has at least 4 supporting reads, where the caller
  gives them. A loss or gain seen by depth alone (WisecondorX, QDNAseq) is a hint and never counts;
- **rare enough**: a population frequency below 1 %, and at most 3 other families in CoGA. A known
  syndrome's loss or gain, and an SV classed 4 or 5, count however common they are.

A duplication of the whole gene leaves a working copy and never counts.

**Also hit by an SV**, under *Structural second hit*, keeps the genes with an SV that counts. A line above
the results says how many SVs that is and how many were left out, or the search says that the SVs could
not be read.

The phase comes from the SNV's place inside a deletion, from read phasing or from the parents. A small
variant called heterozygous inside a deletion contradicts it: the badge then says so, does not count
the deletion, and there is no pair. Nor does an SV that is the small variant itself, found by both callers.
When the SVs could not be read, a warning says that the badges and the
pairs with an SV are missing. The reference gives every rule.

[SNV + SV compound heterozygosity reference (the badge, trans or cis)](/docs/reference/sv-second-hit "further-reading")
