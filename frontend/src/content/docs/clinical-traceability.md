# Report traceability & sign-out — reference

The **report** (the **Report** button on the family page) is where a case is traced and signed out. It
ties the reported result to what produced it: the annotation and reference versions, the reported
variants, each classification and its evidence. Sign-out freezes this into a signed record that can
never change.

**Sign-out is the analytical sign-off, not the medical one.** It closes and freezes the
analysis. The clinical report is drafted and medically signed in the hospital's electronic patient
record (EPD), outside CoGA. It refers to exactly one signed version of the analysis, by its **report
code** (below). CoGA does not see the EPD report and does not check that reference.

How to prepare and sign out a report is in the [user guide](/docs), section *Family report and
sign-out*. This page holds the rules.

---

## Why traceability matters

A reported result is defensible only if you can later answer exactly: *which data, which versions and
whose decisions produced this?* Annotation sources move (a new ClinVar or gnomAD release), so last
month's classification may rest on evidence that has since changed. CoGA makes the versions, the
changes and the decisions explicit and permanent.

The report carries four things.

## 1. Provenance footer — which versions

A footer at the end of the report states when it was generated and which versions backed the data:

- the **pipeline** layer: the tools that produced the family's annotated input (for example VEP,
  ClinVar, gnomAD, dbNSFP, SpliceAI, GenCC, PanelApp), and the reference genome the pipeline aligned
  to (*Reference assembly*: the FASTA its VCF headers or package file name);
- the **reference** layer: what CoGA itself loaded — the genome assembly (with its release date),
  where the pipeline names no reference genome; the gene loci (source and import date), the Monarch
  release and the HPO release (with its date and the SHA-256 of the ontology file it was imported
  from).

The pipeline versions come from the import of each analysis; no screen edits them. A family that
holds several analyses (short-read and then long-read WGS of the same DNA) keeps each analysis's
versions apart: importing one never replaces the other's, and the footer names the versions of each
(*Modules & versions (short-read WGS): …*). An upload's versions belong to every analysis. Only an
admin can replace an analysis's versions, through the API. The replacement is written to the audit
trail (section 3), naming the analysis, and a later import leaves it in place. An unknown version is
left out, never guessed. The footer prints with the report, and a signed version holds the versions
of its own analysis.

The footer also names the software: *Software: CoGA X.Y.Z (commit)*, the build that produced the page,
then the in-house IVD statement and the manufacturer. Only a release names a release's version. Any
other build adds `dev` (*CoGA 0.1.0-dev (commit)*, or *0.1.0-rc.1.dev* after the release candidate), so
it is never taken for that release. The report asks for the build each time it opens. A signed
version's footer names two builds: *Signed with* (the build that froze it) and *Rendered by* (the build
that drew the page from its record). After a CoGA update the two can differ.

## 2. Evidence-drift banner — has anything changed

When you save a classification, CoGA freezes the evidence it rests on:

- **ACMG classify** (a small variant):
  - a fingerprint of the variant's annotation;
  - its ClinVar for each ALT: the classification, review status and stars in the ClinVar release
    CoGA loaded, with that release, or why it has none. The ClinVar in the callset's annotation is
    not frozen: CoGA neither shows nor uses it;
  - its consequence, HGVS c. description, impact, LoF call (LOFTEE) with its flags, and VEP's NMD
    prediction;
  - the population frequencies and in-silico scores the dialog read: the gnomAD frequencies (overall,
    exomes, genomes, popmax, FAF95), the gnomAD datasets the variant's callset was annotated with
    (which say whether a variant without a gnomAD frequency is absent from gnomAD, for PM2), a gnomAD
    frequency that lists several values, of which none is read, with those values, VEP's
    MAX_AF, for a chrM variant the gnomAD-MT and HelixMTdb
    homoplasmic and heteroplasmic frequencies, the TOPMed frequency, the gnomAD allele, homozygote and hemizygote counts,
    CADD, REVEL, SpliceAI, SIFT, PolyPhen and AlphaMissense. They are taken from the variant's primary
    transcript, as the dialog shows them, and for a variant with two ALT alleles the ALT they are of;
  - for a missense variant, the gnomAD missense Z of its gene that PP2 reads, and its source: the
    gene's profile, or the VCF's own `MISSENSE_Z` when the profile holds none. PP2 reads it for no
    other variant, so none is frozen for one.
- **ACMG (CNV)** (a structural variant or CNV): what the CNV classifier reads (the type, the genes the
  caller names, how many protein-coding genes the event hits an exon of and the section 3 row that is, what
  ClinGen's dosage curation says of the regions and genes it covers or cuts, and the inheritance the
  parents' calls give it), with the event's caller and position, a fingerprint of its annotation, and the
  annotation versions its genes came from. The clinical CNV knowledgebase and the ClinGen dosage file that
  were read are named by release. The classifier reads no population CNVs (DGV, gnomAD-SV); you score
  those criteria yourself. When
  several callers call the same event (for example a NeedlR call and an uploaded Sniffles call), each
  call is its own row, with its own genes and inheritance. The rows share one review. The
  classification freezes the evidence of the row you opened it from.
- **A repeat-locus or Paraphase-region review** saved with a classification or the **Report** tag:
  the calls it rests on. If they are no longer the family's calls, sign-out stops on it as on
  evidence drift.

When you open the report, each frozen classification is compared with the current data. An amber
banner lists every classification whose evidence changed:

- The ClinVar classification changed in CoGA's current ClinVar release, named with its release and
  review status on each side (for example *ClinVar 2026-11-15: Uncertain significance ★☆☆☆,
  criteria provided, single submitter → ClinVar 2026-11-22: Likely pathogenic ★☆☆☆, criteria
  provided, single submitter*). A new release that only gives the same classification another review status or
  other stars is shown apart, under *Noted, not counted at sign-out*: it needs no re-review and
  sign-out does not stop on it.
- A frozen consequence, LoF call, frequency or in-silico score, or a missense variant's gene missense Z,
  changed, or a value missing then is there now. Each is named with its value then and now (for example
  *REVEL 0.412 → 0.951*, *gnomAD AF 3.10e-5 → 0.012*, *LoF LC → HC* or *gnomAD missense Z 2.95 →
  3.52*). So is a change of the primary transcript they are read from.
  - The missense Z can change when the gene profiles are refreshed, without any change to the
    variant's annotation. Such a refresh never prompts a re-review of another variant's classification
    (a stop gained, for example).
  - When PP2 now reads the missense Z from the other source (the gene's profile gained or lost one),
    both sources are named (*gnomAD missense Z 4.20 (VCF) → 3.52 (gene profile)*).
  - A variant no longer called missense shows its missense Z as gone (*gnomAD missense Z 2.95 → n/a*),
    beside its new consequence.
- The annotation changed in another way, or cannot be compared because a fingerprint is missing
  (*annotation set changed*).
- For a structural variant: what moved in the row of the caller its evidence was frozen from, for
  example *genes TCF4, TXNL1 → TCF4* or *known regions: Covers the whole region … → none*, and likewise
  its inheritance, type or position. Of ClinGen's scores and the gene count, a change counts only when it
  can change what CoGA suggests: another score, a region or gene that now matches or no longer does, the
  part of a gene it takes, or a gene count that reaches another row of section 3. A gene more within the
  same row, or a newer release that says the same, is no change. It says *annotation changed* when only its other annotation changed, and *its frozen
  evidence cannot be compared* when the frozen evidence cannot be read or does not name its caller.
- The variant is no longer in the data, or only a member taken out of the family carries it. For a structural variant: the call of the caller its evidence
  was frozen from, even when another caller still calls the event. The line names that caller (*its
  needlr call is no longer present in the data*).

Re-review a listed variant before sign-out. Saving its classification again freezes the evidence as it
is now.

**Reported variants without frozen evidence.** A variant tagged **Report** but never saved through
**ACMG classify** (or a structural variant never saved through **ACMG (CNV)**) has no frozen evidence to
check. The banner does not list it, but sign-out does: it counts as drift and needs an acknowledgement
(see *The sign-out checks*).

### Marked searches

**Mark this search for the analysis**, on the small-variant and the SV page, keeps a search with the
analysis under a name you give it. It answers a later question: which filters, panel version and
releases the analysis searched with.

A marked search holds:

- its filters and order, in the words of the page's filter chips;
- what it read that can change later: the gene panel with its version, the ClinVar release, the CNV
  knowledgebase, the HPO terms and releases of a ranked list, the members without calls, and the gene
  each typed name was read as;
- how many variants it returned, counted by CoGA when you marked it. The count is never made again.
  A search that leaves out variants seen in other families counted the families CoGA held then;
- who marked it and when.

What it says, and what it does not:

- **Which variants were looked at is not known.** The report says so beside each count.
- **Changed since.** When the family's variants or its pedigree changed after the marking, the list and
  the report say so. An import for another analysis of the family counts too; a new review does not.
- **Only by hand.** CoGA marks nothing by itself, and a sign-out never asks for a marked search, so
  other searches may have been run. A signed version without one says *No search was marked for this
  analysis.*
- **They choose the genes of a sign-out check.** The sign-out of a rare-disease analysis names the ClinVar
  pathogenic variants nobody reviewed in the genes of the marked small-variant searches, and in every
  gene when none is marked (*ClinVar pathogenic variants nobody reviewed*, below). A search on a small
  requested panel covers fewer genes than one on the Mendeliome, so the check then names fewer variants and
  counts more as *outside the marked searches*.

Marking and removing are on the audit trail, and so is the mark that a new one of the same search
replaces. The NIPT, PGT, repeat, Paraphase and mtDNA pages and the Variant Explorer mark no search.

### The gene panels requested for an analysis

Whoever may change the family sets the gene panels a request asks for, per analysis, in the top card of the
family's pages (**Requested panels**). The change is on the audit trail with the panels before and after.
A panel requested before the family's first import is that of each analysis imported since. The variant
pages open on the first one. A carrier screening has one at most: its preset, the **Carrier couple** page
and the signed version all read that one, else *BeGECS v3*.

The live report and the signed version state, of each requested panel:

- its version, its source or the quality handbook's document that lays it down, who requested it and when;
- for small variants and for SVs, the marked searches that read a gene of it, and the genes none of them
  reads; or *No marked small-variant search covers this panel.* A search of a region, of one variant or
  transcript, of a review tag or of a phenotype does not count as reading a gene, nor does one that stopped
  at its first candidates. A search by the *X-linked recessive* pattern counts for the genes on chrX only,
  one by *Recessive (homozygous)* for all others;
- per member, the genes that were partly or not assessed (*Gene coverage*);
- the genes without coordinates in the family's assembly: a search of the panel can miss their variants.

A gene that was searched was read with the filters of that search: this does not say that it holds no
pathogenic variant. These are facts, not a check: a sign-out asks nothing about a panel nobody searched.
A panel that is requested for an analysis cannot be deleted.

### Reviewed variants an import changed

A package import with *Overwrite* replaces the family's data under the reviews you made. CoGA then
compares every small variant and structural variant with a class, a tag or a note, and lists the ones
whose data now differ from the data before the first such import that changed them since the review was
saved, on the family page, the live report and, for a monogenic NIPT, the NIPT report: *An overwrite
import changed the data of 2 reviewed variants*. Each line says what differs, per callset or caller:

- a member's genotype (*clair3: PROBAND 0/1 → 1/1*) or, for a structural variant, copy number. Mutect2
  (a monogenic NIPT's plasma) writes 0/1 at any share of alt reads, and the genotype of an mtDNA call
  does not give its heteroplasmy: for them the line gives the share of alt reads instead, as under
  20 % (for mtDNA under 2 %, or 2 to 20 %), 20 to 80 %, 80 % or more, or *too few reads* (under 10);
- that a callset or caller now calls the variant, or no longer does;
- the caller's filter, with the members whose call it concerns (*clair3: MOTHER, PROBAND filter PASS →
  LowQual*);
- for a small variant the gene it is listed under and its most severe impact; for a structural
  variant its genes, and its length when that is clearly another one;
- that the variant is *not in the data now*. For a structural variant the line also names the call
  that was the same one after that import, when a new run placed its breakpoints a little differently:
  its review does not move to that call, so review the new call.

Depth, quality, phase, a small variant's other genes and a smaller shift in the share of alt reads are not
compared, and neither is the category of a monogenic NIPT variant or the heteroplasmy of a structural
variant of the mtDNA. *Could not be compared* means that
what changed is not known, for example because an import stopped before it ended; the time shown is then
that of the import after it, which recorded this. A variant whose data is back as it was before the
import leaves the list.

A file uploaded on its own is not compared. What it changed after your review counts as the data before
the next import: an import that puts the right data back then lists the variant too.

Reload a page that was already open during the import: it still shows the earlier data, and saving a
review there also takes the variant off the list. Look at each variant again and save its review, also
when it stays as it is: the variant then leaves the list. One that is not in the data now stays listed,
with its review. The list does not stop a sign-out. Every change is also on the clinical audit trail.

## 3. Clinical audit trail — who did what, when

The **Clinical audit trail** lists every clinical action on the family, most recent first: who, when,
and what changed (before → after). It lists:

- classifying, tagging or annotating a small variant, structural variant or CNV, a repeat locus or a
  Paraphase region;
- a change to the criteria behind a class, even when the class stays the same: a criterion accepted or
  rejected, its strength (for a CNV, its points), its evidence, its note or its publications changed, a
  suggestion that appeared or went;
- a change of the condition or the inheritance a class is given for;
- clearing a review;
- a compound-heterozygous pair review: listed under the variant whose review holds it, naming its
  partner, each time the pair is recorded, changed or broken up;
- in a family of several analyses, each review change names the analysis whose review it changed;
- a change to the pedigree or its members (below);
- each change of the family's indications, by the editor, an import or a PED upload;
- each change of an analysis's diagnostic gene panel;
- each search marked for an analysis or removed from it;
- each submission for sign-out and each return, with its reason;
- each sign-out;
- each replacement of the pipeline versions;
- each change to the family's phenotypes: an HPO term added, changed or removed, in the member dialog
  or by an import (one entry per person an import changed, naming who ran it).

A pedigree change lists each member that changed (sex, role, affected status, carrier status, parents,
a new sample ID, a member made inactive or deleted) and each couple or relative link that changed. The
family's creation is listed with its first pedigree. So is a package import that changes a member's
affected or carrier status. Each pedigree change is also kept as a numbered structure version of the
family, which can never be changed or deleted either.

Deleting the family is its last entry: who deleted it, its samples, and the variants and variant
reviews that went with it. The trail and the structure versions stay after the family is gone. A family
made again under a deleted family's ID numbers its structure versions from 1 again, and its first entry
says so: *… Made again under this family ID, after 2 structure versions of a deleted family: its own
start again at 1.*

Example entries:

- *Classification VUS (class 3) → Likely pathogenic (class 4)*
- *ACMG criteria updated (Likely pathogenic (class 4)): PM2 moderate → supporting; total 7 → 6*
- *CNV classification VUS - class 3 → Pathogenic - class 5*
- *Tags added report*
- *Compound-het pair with 1-200-C-T: classification Likely pathogenic → Pathogenic*
- *Pedigree changed: P1 renamed P2: affected status unknown → affected*
- *Annotation manifest replaced (was vcf_header, now manual): VEP 110 → 112*
- *Phenotype changed for S1: HP:0001250 Seizure: status present → absent*
- *Phenotypes imported for S1 by a package import of FAM1 (manifest kept in CoGA (sha256 …)): added HP:0001250 Seizure (present)*
- *Gene panel Epilepsy version 2 (PanelApp panel 402, version 3.1) first applied to the small-variant search of the short-read WGS*
- *Report signed out (v2, report code 7KQM2X-2-4PHT) — 3 reported variant(s)*

A search that applies a gene panel writes the panel to the trail the first time a search of that
analysis applies that version: its name, local version and, for a PanelApp panel, PanelApp's version of
it, and the analysis searched, when the search was of one. Such searches are the small-variant,
structural-variant and NIPT variant lists and their exports, the diagnostic candidates of the NIPT
report, the NIPT coverage and a panel chosen on the *Gene coverage* page. Applying the same
version again writes nothing; a new version is written again. A panel applied in the variant explorer is
not written for any family.

Each entry is written together with the change itself, and entries can never be changed or deleted.
This is the record of clinical actions; the record of who opened what (**Admin → Audit logs**) is
separate. The trail is for analysts, superusers and administrators: a viewer, or a reader of the
family's project, does not see it.

The trail opens on its 200 most recent entries. When it holds more, it says how many it shows
(*Showing the 200 most recent of 450 events; the older ones are not shown.*), and **Show older
events** adds the next 200. A printed report that shows only part of the trail says so at the top of
every page.

## 4. Case sign-out — freeze the result

**Sign out report** freezes the reported result into a numbered version with a unique fingerprint (a
SHA-256 content hash), the version the clinical report in the EPD refers to. It holds:

- the **outcome** the signer chose, with its reason (*The outcome*, below);
- the provenance footer (the versions);
- the reported small variants, each with its classification, the condition the class is given for, its
  ACMG criteria with their notes and publications, its tags, note and frozen evidence. A variant is reported when its own review or its compound-het pair review is tagged
  **Report**, as the live report and the NIPT page's *Show reported* list it. A variant its pair
  reports is frozen with that pair review;
- the reported structural variants and CNVs, with their classification and its condition, CNV criteria,
  tags, note and frozen evidence;
- the reviews of repeat loci and Paraphase regions that carry a classification or the **Report** tag,
  each with the calls it froze;
- the pairs of reported variants that hit the two copies of one gene, or may, one of them an SV: each
  with its phase, what the phase rests on and the cut-offs both passed;
- the class 4 and 5 variants that are not on the report;
- the **searches marked** for the analysis (*Marked searches*, below), as they read at the sign-out;
- the **gene panels requested** for a rare-disease analysis or a carrier screening, with what those searches
  read of each (*The gene panels requested for an analysis*, above);
- for a rare-disease analysis, the check for **ClinVar pathogenic variants** (below): what was read, each
  variant it named with whether it was reviewed, and how many it left out;
- every finding whose review was not finished when the version was signed, with why (*Unfinished
  reviews*, below);
- for each reported variant, the class its review shows, as the family page shows it (a class word in
  its text, else its most severe ACMG class tag, else its text), with that text. CoGA works it out
  from the saved review at sign-out. The ACMG classification and the CNV scoring are kept beside it,
  so a class you chose over the ACMG score keeps that score in the record;
- the drift state, the Sample QC verdict, and the sequencing-QC values and verdicts with the cut-offs
  they were judged against. Each analysis's QC is judged against its own cut-offs, and the record
  names the profiles they came from. The signed version lists every value (a PGT embryo's ADO, ADI
  and concordance included), not only those outside a cut-off;
- whether the family's data imported completely, and if not, which datasets failed;
- the laboratory's **request number** the analysis answers;
- of a monogenic or a conventional NIPT, what is **stated of its pregnancy** (the gestational age at
  sampling, the fetuses, the special circumstances) and whether that lies within the validated population,
  as the NIPT page showed it. A fact corrected afterwards reads as a change of the record;
- what the analysis looked at:
  - the **members** whose samples the analysis read: each one's role, sex, affected status and the
    tissue its DNA was taken from, and the other samples of the same person;
  - the **phenotype and the indications**: the HPO terms of those members, each present, absent or not
    known, and what the family was analysed for (each indication's region, inheritance model, causal variants, what
    it states of the embryos' donor and the members' statuses, each carrier status with the test it rests on);
  - each reported variant's **description** as you reviewed it: gene, transcript, HGVS g. (VEP's,
    where the annotation has it), c. and p.,
    consequence and each sample's genotype; for a structural variant its type, copy change, position,
    genes and each sample's genotype and copy number, its ISCN code and the known CNV regions it
    matches, and for a WisecondorX or QDNAseq call each sample's log2 ratio against the level it was
    read at and the bounds that made the call, each with its profile (an admin's or provisional);
  - the **gene panels** the analysis's searches applied (each version, with PanelApp's version of a
    PanelApp panel);
  - the **reference-data releases**: the gene reference for the reported genes, the clinical CNV
    knowledgebase and the ClinVar release CoGA loaded, the one ClinVar of the small variants;
  - the family's **repeat expansions** (TRGT) and **Paraphase** results, each with its status as CoGA
    reads it at sign-out and the catalogue behind it. Each repeat count as CoGA classified it, with
    QA's count correction for its locus, and TRGT's own count beside it, with what the count rests
    on: the allele's length and its range, the reads that span it, its purity and its methylation.
    Beside each count near a
    classification boundary, its *Near a boundary* warning. Beside a pathogenic call, what its alleles
    say at the locus's inheritance (*One of two alleles (recessive disease)*). For a child with a
    parent in the analysis, which parent each allele fits by its length. For each repeat locus,
    QA's count correction there, with the reason, by whom and when. With both, the repeat loci and the
    Paraphase regions of the catalogue that gave **no answer**, and in whom, so that nothing there reads
    as normal;
- in a carrier screening, what the two partners carry together (*Carrier couple*), as its page shows it:
  the genes *At risk*, those *To assess* and those not on the panel, each with the findings of either
  partner and why they count or not; what was not read; the panel version and the criteria read by;
- in a PGT family, the **embryo calls** at each of the family's indications, as the family page shows
  them:
  - for each indication: its ROI, the inheritance model, its causal variants (with **⚠** at one outside the ROI;
    CoGA gives no genotype of an embryo at them), the members' statuses it lists with their carrier tests, whose tests the calls rest on, what it
    states of an egg or sperm donor where the calls read it, and the disease haplotype with the members it was
    read from and any recombination of theirs near the ROI; for a recessive disorder, the members whose statuses and haplotypes contradict each other;
  - for each embryo there: its call, the haplotypes it inherited at the ROI, and its warnings (missing
    data, a parent's homolog the statuses leave open, what one parent's side alone tells of it, an unrecorded sex, a recombination or a parent's
    phase correction near the ROI);
  - its QC over the ROI and 1 Mb on each side (informative sites, Mendelian error rate and the markers
    on each flank), and that QC's verdict against the thresholds in force: met; not met, with each
    measure, its value and its threshold; or not counted. The thresholds are recorded with it;
  - where a check of its markers holds an embryo's call back, the parent's side: markers that mix both
    homologs, are off its block or are missing. And the members the disease haplotype is read from that
    fail such a check, and the relatives not used for it, with the reason;
  - for each embryo, its calls read together, the worst winning (*Combined (indications only)*), with
    the indications whose call it is;
  - for each embryo, what the analyst concluded of it, apart from CoGA's calls: the genetic result at
    each indication, the chromosomes, the note, by whom and when; or that nobody concluded;
  - for each embryo, its gains and losses of more than 10 Mb (*Copy number*), with each caller's call,
    the number of the shorter calls, the limits they were called with and the chromosomes that were not
    read; or that it has no copy-number data, or that the calls could not be read. An embryo in which
    none was called is not said to have normal chromosomes;
  - the PGT pipeline's own reading of the affected parent's haplotypes, where its package held one.
    It is a second reading of the same genotypes, and no call reads it;
  - the haplotype file the calls were read from;
  - a NIPT pregnancy's fetus (role `fetus`) is no embryo: it has no data of its own, and the record
    holds no embryo calls for it;
- for a monogenic NIPT family, the **NIPT results** of the pregnancy signed out, as the NIPT page
  computes them at sign-out:
  - the pregnancy, its fetuses and, for a multiple pregnancy, the note that a fetal result may be
    present in one fetus or in more than one;
  - the fetal fraction;
  - the quality checks with their verdicts (the expected fetal reads with the bound applied,
    paternity, the fetal sex from both signals, the maternal plasma sample);
  - the coverage of the capture targets. Without a per-target table: the coverage check's notes, word
    for word, on each coverage track it did not read as depth, with what the check ran for. The
    sign-out runs it as the NIPT page does without a gene or panel: over the family's region of
    interest;
  - the category counts and the filter funnel;
  - each variant tagged *report*, as the NIPT analysis classifies it: its category, the reads behind
    it, its recurrence in the assay's other cfDNA samples (the counts), the chance the fetus
    inherited it and, for a de novo candidate, its priority;
  - the recessive fetal status, with its probabilities, of the reported variants' genes;
  - what the analysis ran with (the coverage tables, the artifact list and the model);
- what each **coverage track** of the family's samples held, per sample and caller: read depth, a log2
  ratio or unknown. For a coverage BED this is what it declared when it was loaded; for another
  caller's track, what its import recorded. With it: the file it was loaded from, whether a single-file
  upload or a package import loaded it, and when. Only a read-depth track is read as depth (by the mtDNA
  coverage, and by the NIPT coverage check without a per-target table), so the record says which kind
  of coverage a depth check rested on;
- the **gene coverage**: how many genes of the gene panels applied each member was read deep enough in,
  each gene that was partly or not assessed, and the depths it was judged by. A member without a depth
  per gene is named, and so is a panel whose genes CoGA no longer holds;
- the **mitochondrial DNA**: each sample's tissue, haplogroup, chrM depth and contamination, with the QC
  verdict and the limits it was given by; the level of each reported mtDNA variant in every sample, with
  its 95% interval; and the structural variants of chrM. A family without mtDNA data says so;
- a sentence that says what the record is (the analytical sign-off, referred to by the EPD);
- the CoGA software version that produced it.

A signed version can never change; any later tampering would show as a fingerprint mismatch. A part
that could not be read while the version was frozen is recorded as not captured, never as empty (see
*What a signed version could not capture*).

A monogenic NIPT family can also be signed out from the NIPT report (**Sign out NIPT analysis**): the
same sign-out, with the same checks and report code. What is frozen does not depend on where you sign
out. The NIPT report names the latest signed version with its report code and says whether the
family's data still matches it. Like the live family report, the NIPT report is live: it says so on
screen, and every printout of it starts with *Draft* or *Not the signed report*.

### One sign-out per analysis

A family can hold several analyses, each imported from a package of its own: the monogenic and the
conventional NIPT of each pregnancy of one woman, or short-read and then long-read WGS of the same DNA.
Each pregnancy's NIPT is an analysis of its own, named by its type and its pregnancy (*monogenic NIPT
of pregnancy ZW1*). Each analysis is signed out on its own, and its signed version freezes and checks
that analysis's data only:

- its reported variants, with their evidence drift and their descriptions: the variants its own
  reviews tag for the report. A review is one analysis's: a variant reviewed in the short-read analysis
  is not in the long-read analysis's signed version unless it is reviewed there too, and a variant
  reviewed in both holds its own review in each. A review made while the family held no analysis
  counts in each analysis that has no review of its own of the variant;
- its members and its coverage tracks;
- the gene panels its own searches applied, and its gene coverage over their genes. A panel applied by a
  search that was not tied to one analysis, such as one made before the family held any, is in each
  analysis's record, which says so;
- the repeat expansions and the Paraphase results, with their reviews and the *Findings without a
  review* check, when the calls are the analysis's or no other analysis's. Otherwise the signed version
  holds none of them and says so of its analysis (*The short-read WGS had no repeat-expansion
  calls.*): the other analysis's record freezes them;
- its application's results: the NIPT results for the monogenic NIPT, the cNIPT results for the
  conventional NIPT, each of its own pregnancy, the embryo calls for PGT or the monogenic NIPT, and the
  carrier couple for the carrier screening;
- its Sample QC, on genotypes of its own (the conventional NIPT runs no check);
- its sequencing QC, judged against its own cut-offs;
- its package's delivery and package-folder changes, and what its own imports failed to import or
  did not finish. Both packages of short-read and long-read WGS carry small variants, QC and
  alignments, so CoGA records with each failure and each unfinished import the analysis it was
  for: a failed long-read import does not hold the short-read sign-out;
- its own annotation and pipeline versions, never another analysis's.

Data that no analysis claims as its own (an upload, an analyst's addition, a package that named no
analysis) count in every analysis's sign-out, and so does what such a write failed to bring or did
not finish. An overwrite whose putting back did not finish counts in every analysis's sign-out: it
rewrote the whole family's data. Importing another analysis
afterwards leaves the check of an analysis already signed out matching: its versions, its data and
its repeat and Paraphase sections stay its own.
Each sign-out check reads the analysis's own data, so a drifted classification, a Sample QC concern
or a failed dataset of another analysis does not stop it.

Where you sign out:

- a pregnancy's monogenic NIPT on its NIPT report (choose the pregnancy in **Analysis whose data are
  shown**);
- every other analysis on the family's Report page. When several remain, pick one under *Analysis to
  sign out*. The button names it: **Sign out the conventional NIPT of pregnancy ZW1**, or **Amend
  sign-out of the conventional NIPT of pregnancy ZW1** once it is signed out.

The Report page lists each analysis under *Sign-out of each analysis*: its latest signed version, with
the report code, signer and date, and whether the family's data still match it. It opens on the latest
signed version of the analyses it signs out. A signed version names its analysis (*Clinical report —
signed version 2 of the conventional NIPT of pregnancy ZW1*), and its *latest* and its check are that analysis's. The
versions of all the family's analyses are numbered in one series. The live report pages show the
family's current data whole; a sign-out freezes the analysis's part of it.

A family of one analysis, or of none, is signed out whole.

### The report code

Each signed version has a **report code**, for example `7KQM2X-2-4PHT`:

- six characters that every version of the family's record shares;
- the version number;
- three characters tied to the signed content, then a check character.

Quote it in the EPD report. A code is unique. The check character catches typos: a mistyped character or
two swapped neighbours is refused as a typo, never taken for another record's code. Upper or lower case
and the hyphens do not matter; an I or L reads as 1, an O as 0.

The code is on the signed version, on screen and in print (top card and footer), on the live report
next to the latest signed version, and in the sign-out's audit trail entry. Straight after you sign out,
the page confirms *Signed out as version N. Report code …*.

To find a signed record from its code, open **Report codes** in the main menu (the arrow at the right of
the header), enter the code, and open the signed version it names. The page shows its outcome too, and
says when a later signed version of the analysis supersedes it. The EPD can link to
`/report-codes/<code>` directly. A code that no record you can open has gets the same answer whether no
record has it or it belongs to a family outside your projects.

### Re-analysis signals since sign-out

A signed version never changes, but what is known of its variants does. **Re-analysis signals** in the
main menu shows, for the project you choose, three lists. The first, **ClinVar reclassifications**, holds
the signed analyses with a small variant that CoGA's current ClinVar release, loaded every week,
classifies otherwise than the signed version saw:

- a variant the signed version reports, compared with the ClinVar value the signed version
  showed;
- a variant the analysis classified before the sign-out and did not report, compared with the
  value the signed version saw.

Only the analyses of patient families are listed, each read in its latest signed version. Another
classification of an ALT is listed; another review status or other stars of the same classification is
not. Each line names the family and analysis, the signed version with its date and report code (linked
to the signed version), the variant, whether it was reported, its class, and the ClinVar value as
signed and now. The page names the release it read; with no release loaded, nothing is listed.

Below it, **Newly pathogenic, not reviewed** lists the variants of the signed analyses that nobody
reported or classified, and that ClinVar classifies as pathogenic or likely pathogenic, with two stars
or more, only since a release newer than the one the analysis was signed with:

- An affected member must carry the variant; any member, where none is affected.
- Imputed variants are left out. A filter the call failed is named beside the variant.
- Variants in genes outside the gene panels the analysis was signed with are only counted, per
  analysis. Without a signed panel, or when a panel version is no longer in CoGA, every gene counts.
- A carrier of one heterozygous variant in a gene known for recessive disease only is listed apart, as
  long as no other variant of the gene is on the list or reviewed in the analysis.

The gene opens the family's small variants in it. A variant you classify there leaves the list, also
when you do so after the sign-out.

The third list, **In genes linked to a disease since**, holds the variants in genes that were linked to no
Mendelian disease when the analysis was signed. CoGA compares its Mendeliome (the genes Monarch links to a
Mendelian disease) with the version of the sign-out date, whatever gene panel the analysis was signed
with:

- The variant meets the cut-offs of the **Phenotype priority** preset, and its effect lies in the newly
  linked gene.
- It fits the gene's known inheritance in the family as it is now: one copy that no unaffected member
  carries for a dominant gene, both copies or a compound heterozygous pair for a recessive one, with a
  structural variant as the partner too. When no inheritance is known, either fits. The list names the
  families whose structural variants could not be read: a pair with one is missing there.
- NIPT and PGT analyses, and families without an affected member, are not searched.

CoGA searches the analyses in batches; the page says how many it has searched. Any class or tag you save on
a variant takes it off this list. To dismiss one, tag it **Excluded** and say why in the note.

The lists change nothing: a signed version stays as it was signed, and a re-analysis is a new
sign-out. Who follows the lists up, and how, is the laboratory's procedure; CoGA sends no mail.

### The sign-out checks

Sign-out stops at each of these, in this order:

| Check | Stops when | To go on |
| --- | --- | --- |
| **Assembly scope** | The family is on an assembly outside the validated scope (GRCh38 unless the laboratory set otherwise). The pages carry *Not validated for clinical use*. | No override: the report cannot be signed out. |
| **Data being written** | A data import of the family is queued or running, or its data are being written (an upload, a deletion of its variants, or the background read of a relative's haplotypes). | No override: sign out once it has finished. |
| **PGT indications** | The record holds the PGT embryo calls, and a relative of unknown degree is not read yet, the family has no indication, an indication has no region of interest or no inheritance model the haplotypes trace, or the calls rest on a carrier test without its report number or, where the indication names its causal variants, without which one was tested. Otherwise it stops once, to have you confirm the indications. | A relative not read yet: no override; try again in a moment, as CoGA starts reading when it refuses. An incomplete indication or a test that is not recorded: no override; an administrator completes it on the family page (the message names the members). Otherwise confirm that the indications listed, each with its region, model, causal variants, stated donor and members' statuses and carrier tests, are exactly those of the request (*Confirm the indications*): CoGA cannot know whether one is missing. Below them stand the conclusions the record will hold. One that a colleague changes meanwhile stops the sign-out again and is listed as it is now. |
| **Evidence drift** | A reported classification (small variant, structural variant or CNV) drifted (banner above), or has no frozen evidence; or the calls a repeat-locus or Paraphase-region review froze are no longer the family's. | Re-review, or acknowledge with a reason (*Evidence drift — acknowledgement required*). |
| **Sample QC** | Sample QC failed, or a check that confirms the pedigree or a sample's identity could not run for lack of data: a relationship the pedigree records (parent and child, siblings, a second- or third-degree relative, a relative of unknown degree, two samples recorded as the same individual), a Mendelian check, NIPT paternity or maternal lineage, or the sex of a sample no relatedness check covers (such as a NIPT parent, or a member whose only recorded relatives are of the third degree or of unknown degree). For a NIPT family, also a failed NIPT quality check: no fetal-fraction estimate, too few expected fetal reads (or a QC gate on the provisional bound QA has not set), fetal-sex signals that disagree, male DNA given as the maternal plasma, no diagnostic gene panel, a diagnostic candidate list that may be incomplete (the scope held more variants than the analysis classifies at once), or NIPT results the record could not read. For a conventional NIPT family, a maternal plasma without a result, a result that rests on provisional bounds, or a record of the conventional NIPT that holds no result (its results could not be read, or no plasma of the analysis holds one). | Acknowledge with a reason (*Sample-integrity QC — acknowledgement required*). |
| **Incomplete import** | A data import for the family partly failed or stopped part-way, so some of its data is missing or partly written. The pages carry *Import incomplete* (below). | Import what failed again, or acknowledge with a reason (*Incomplete import — acknowledgement required*). |
| **Package folder changed** | A package folder the family was imported from (one per analysis it was imported for) changed, or is gone, since its import, as the watcher or the sign-out's own check of the folder found. The pages carry *Package folder changed after import* (below). | Import the folder's new delivery with overwrite, or refuse it, or acknowledge with a reason (*Package folder changed after import — acknowledgement required*). A gone folder confirmed as archived, or a folder whose new delivery was refused, needs no reason. |
| **Unfinished reviews** | A finding still needs work: its tag *Review* is still on; it was tagged *Send for validation* and has neither *Validated* nor *Validation not confirmed*; it is on the report although its validation did not confirm it; or nobody reviewed it (no classification, tag or note) and it is an abnormal repeat call (*Pathogenic*, *Premutation*, *Review* or *Not assessed*, or a count *Near a boundary*), an abnormal Paraphase call (*Pathogenic*, *Carrier* or *Review*) or a NIPT diagnostic candidate (of the mother's alleles, only those ClinVar calls pathogenic) or, in carrier screening, a small variant listed under *At risk* on the **Carrier couple** page; or a conventional NIPT's target that is high risk, inconclusive or without a result has no assessment, or one made of an earlier result; or a PGT embryo has no conclusion, one made of an earlier result, or one the analyst made where CoGA made no call; or, in a rare-disease analysis, nobody reviewed a small variant ClinVar calls pathogenic, or that could not be checked (*ClinVar pathogenic variants nobody reviewed*, below); or a region of a child shows one parent's alleles alone at a depth that fits uniparental disomy, which only another method confirms. A grey-zone repeat call alone does not stop, nor does the tag *Review* or *Send for validation* on an excluded finding. | Finish the review, assess the target or conclude on the embryo, or acknowledge with a reason (*Unfinished reviews — acknowledgement required*). A region that fits uniparental disomy has no review in CoGA: give the reason. The audit trail and the sign-out list keep the reason as you write it, but not the region or the child: do not name them in it. |

#### ClinVar pathogenic variants nobody reviewed

The sign-out of a rare-disease analysis, the mitochondrial test included, looks up every small variant
the affected members carry (every member, where none is affected) in CoGA's ClinVar release. Under
*Unfinished reviews* it names each one that

- ClinVar calls pathogenic or likely pathogenic, with two stars or more. A conflicting classification does
  not count;
- lies in the genes of the searches marked for the analysis, or anywhere when none is marked. A variant
  on the mtDNA always counts. When CoGA no longer holds the genes of a marked panel version, every gene
  counts, and the dialog says so;
- nobody gave a classification, a tag or a note.

Each line gives who carries it, with the genotype, the share of the reads, the depth and the filters the
call failed, and what ClinVar says. No frequency, quality or filter hides one. An affected member without
a small-variant call is named as not checked. The dialog also says which
release was read, and how many variants nobody reviewed it does **not** name, and why:

- *with one copy in a recessive gene and no possible second hit*: the gene is known for recessive disease
  alone. With a second small variant or SV in the gene that could hit the other copy, the variant is named,
  with that second hit;
- *with fewer than 2 stars*;
- *outside the marked searches*.

*Possible secondary finding* means that the gene is on the ACMG SF list. The line gives the list's version
and which variants it asks to report; CoGA does not judge whether the variant meets that where the
list asks for truncating variants.

To finish one, open it, then classify it, tag it (*Excluded* when it plays no part) or add a note. *The
small variants could not be checked for ClinVar pathogenic ones* means that the check failed or that CoGA
holds no ClinVar release for the assembly: it does not mean that there are none. The check reads small
variants only: no SV, repeat or Paraphase finding is in it.

An acknowledgement and its reason are frozen into the signed version and written to the audit trail.
So "signed out over a known problem, and why" is part of the permanent record. So is your confirmation
of the PGT indications: the signed version says the signer confirmed them.

The Sample QC dialog lists every concern before you write the reason, each group under its own
heading:

- *Sample QC checks that failed*;
- *Checks that could not run*;
- *NIPT quality checks that failed*;
- *Conventional NIPT: no result, or provisional bounds*;
- *Warnings, which do not stop the sign-out on their own*.

A failure does not hide a check that could not run, and each concern is listed once. Each concern
starts with the sample, the pair, the child with its parents or the NIPT father it is about, for
example *Sample X: no chrX genotypes available for sex inference.* Fetal sex and the NIPT maternal
lineage are read from the cfDNA as a whole and name no sample. Your reason covers every concern listed,
and the audit trail records each group as the dialog showed it.

The evidence drift dialog lists each classification it stops for, as the signed version lists it: the
variant and what moved, or that its evidence was never frozen.

Your acknowledgement covers exactly the concerns its dialog lists. If they change before you click
**Sign out anyway** (another check fails, another classification drifts, another dataset fails to
import), nothing is signed out. The dialog then lists the concerns as they are now, says *Nothing was
signed out: the concerns changed after this dialog listed them*, and asks for your reason again. The
audit trail records a fingerprint of the concerns each acknowledgement covered. The confirmation of
the PGT indications works the same way: an indication changed after its dialog listed them is listed
again, and nothing is signed out.

An import or upload that starts while a sign-out records the family either waits for the sign-out to
finish or refuses the sign-out. So a signed version never mixes the family's data from before and after
a write.

If the family's project cannot be loaded, the assembly, and so the scope, is not known. The pages say
*Validated scope not confirmed*, with **Retry**, and the report waits until it loads. While it is still
loading, every family page shows that it is loading instead of the family's data, which would otherwise
show a moment before *Not validated for clinical use*. If the family itself cannot be loaded, neither
its import state nor its assembly is known. A family page then shows only *Family could not be loaded*,
with **Retry**, and none of the family's data (a report: *Report could not be loaded*).

### Package folder changed after import

CoGA shows a family's read files (IGV), signal tracks and QC report from the package folder of the
analysis whose import recorded them: a family imported for two analyses, such as the monogenic and the
conventional NIPT of a pregnancy, or the NIPTs of two pregnancies, has a folder for each. After the import it keeps watching each folder,
against the import that read that analysis's data whole (as a new family or with overwrite):

- A file added, removed or changed in size or time: every family page shows *Package folder changed
  after import*, naming the analysis and the files.
- The folder gone or unreadable: *Package folder gone*; the source files are no longer available.
- The warning prints with the report. Signing out meanwhile asks for a reason, which the signed
  version keeps with what had changed. The sign-out also checks the folder itself, so a change made
  just before it counts too.
- It ends only when the folder is as it was imported again, or when the folder's new delivery is
  imported with overwrite or refused with a reason under *Deliveries*. An import with update keeps
  it: an update skips the datasets the family holds, so the changed files are not the ones imported.
- Once the folder's new delivery is refused, signing out asks for no reason: the signed version says
  what had changed, and who refused the delivery, when and why. A folder that changes again is
  warned of again.

When a superuser confirms a gone folder as archived on purpose (*Confirm archived…* under
*Deliveries*, with a reason), every family page says *Source files archived* instead: the read files,
signal tracks and QC report are no longer available. Signing out then needs no reason, and the signed
version says the source files were archived, by whom, when and why. A folder that comes back changed is
a change again.

### Import incomplete

If a data import fails for some datasets and leaves the family partly loaded, CoGA keeps what did load
and marks the family as incomplete. Every family page, the reports included, then shows *Import
incomplete*: the datasets that failed and those that did import, when, and the import job whose record
holds each dataset's error. The warning prints with the report. It also prints with the NIPT report, a
live report that prints without a sign-out to stop on it.

Results on such a family can lack whole datasets, for example all its structural variants. To complete
the family, import the failed datasets again: the warning goes once each has been imported again, and an
import without them leaves it.

- A family small-variant upload that fails after deleting the calls it replaced marks the family the
  same way, for those calls and with no import job. Uploading or importing them again removes the
  warning.
- If a later import fails too, the warning names both, each with its import job. A dataset that fails
  again for another callset or other samples stays named until each has been imported again.
- A failed overwrite is put back as it was before the import. Only an annotation manifest that an
  administrator replaced stays as it is, also when it was replaced while the import ran: check that it
  fits the data put back. If putting the family back fails too, any dataset of the family may have
  lost data, whichever import or upload it came from. The warning then names every dataset of that
  import as failed (the ones that imported too) and every dataset the family holds as possibly partly
  written or missing. It stays until the whole family has been imported again with **overwrite** (not
  only what failed), and what an upload brought has been uploaded again with **overwrite**.

Signing out before then needs an acknowledgement with a reason, and the signed version records which
datasets were missing.

Three kinds of write also mark the family before they write, and remove the mark when they end:

- **An import**, before it writes anything of the family. While it runs, the pages carry *Import
  incomplete* too. If it stops part-way (the server restarted or ran out of memory), the mark stays:
  the warning names the import job and the datasets it had not finished, which may be partly written.
  Re-import those with **overwrite**: an update skips data that is already there, partly written data
  too, so only an overwrite removes the warning.
- **A single upload** of small variants, structural variants or a track, before it first writes to the
  variant store. If the server stops in the middle of it, or it fails and cannot put back what it had
  deleted, the warning names "a single-file upload" and what may be partly written or missing. So does
  the refusal at sign-out, and a version signed over it records the upload.
- **A deletion of the family's data** ("a deletion of this family's data"), before it first writes to
  the variant store: an administrator's deletion of a sample, of a sample's structural variants or of
  the family; a PED upload or a family built by hand that replaces the family; a structure change that
  clears its data. If it fails or the server stops, the warning names exactly what may be partly
  written or missing.

Upload or import again, with **overwrite**, what the warning names: each part goes as it is brought
again. Deleting a sample also removes that sample's items from the warning, and what a failed or
stopped import's warning names of that sample alone: nothing of a sample that is gone can be missing.

In a family of several analyses, *Import incomplete* names the analysis each failed dataset and each
unfinished import was for (*failed for snv (long-read WGS)*, and *an upload* beside it when an upload
failed for it too; *A family-package import of the long-read WGS data*), and says that each analysis's sign-out is held only by what its own imports
left and by what names no analysis. Only an import of the same analysis, or an upload, completes
what an analysis's import left: another analysis's import brings its own QC and alignments, not that
analysis's.

CoGA writes each of these marks in one shape. If a family's marks are not in that shape, *Import
incomplete* says so and names nothing: the family's data may be missing or partly written, and signing
out fails until the marks are put right. Report it as a defect.

### The outcome

After the last warning CoGA asks **What does this analysis conclude?** This is the analytical outcome;
the medical conclusion is made in the EPD. CoGA proposes none and selects none beforehand.

| Diagnostic analysis | Carrier screening | Monogenic NIPT |
| --- | --- | --- |
| Reportable finding | Increased risk for the couple | Reportable finding in the fetus |
| Only uncertain findings | Uncertain risk for the couple | Only uncertain findings in the fetus |
| No reportable finding | No increased risk found for the couple | No reportable finding in the fetus |
| Inconclusive | Inconclusive | Inconclusive |

- The dialog lists what is on the report. When your choice does not fit it, the dialog says why and asks
  for a reason. It never refuses a choice.
- A finding, or only uncertain findings, does not fit while nothing is on the report. No finding does
  not fit while something is.
- Only uncertain findings does not fit while the report holds a class 4 or 5 variant, a repeat locus
  classified *Pathogenic expansion* or a Paraphase region classified *Affected*. In carrier screening it
  does: one partner's class 5 variant beside an uncertain one of the other is an uncertain risk.
- Neither no finding nor only uncertain findings fits while a class 4 or 5 variant, a repeat locus
  classified *Pathogenic expansion* or a Paraphase region classified *Affected* is not on the report. In
  carrier screening that holds for a *Premutation* and a *Carrier* region too: the review of a region does
  not say whether one partner carries it or both.
- In carrier screening, neither fits while the **Carrier couple** page lists a gene under *At risk*,
  whether its findings are on the report or not, or while the couple could not be read. The dialog names
  the genes. A gene under *To assess* asks for no reason: look at it before you choose.
- In carrier screening, a class 4 or 5 variant that only one partner carries asks for no reason, unless
  it is X-linked. That holds for a dominant gene too.
- **Inconclusive** always asks for a reason. An outcome that fits takes none.
- *No reportable finding* does not say that there is no disease. Read it with the gene coverage and the
  gene panels of the signed version.
- If the report changes before you sign out, nothing is signed out: the dialog shows the report as it is
  now, and you choose again.
- A PGT and a conventional NIPT are not asked: their record holds a result per embryo or per target.

The outcome is frozen in the signed version and written to the audit trail. It is never edited: another
outcome is a new signed version.

### Who may sign out

A supervisor of the family's project, a superuser or an administrator. For an analyst, a viewer or a
reader, **Sign out report** is disabled and says why, and CoGA refuses the sign-out. The laboratory
still decides who gets the supervisor role: an administrator gives it only to those it authorises to
sign out an analysis. CoGA records who signed each version, in the signed record and in the audit
trail. The medical sign-off of the clinical report is given in the EPD, under its own signing rights.

### Handing an analysis over

An analyst can submit an analysis for sign-out from its live report; it then waits in the **Sign-out
queue** until a supervisor signs it out or sends it back with a reason. Before submitting, CoGA runs the
sign-out's own checks and lists what the signer will have to acknowledge. A submission acknowledges
nothing and the sign-out does not need it: the sign-out runs every check again. An analysis that
changes after its submission stays in the queue, marked with the time of its last change.

### Amendments

Signing out again creates a new version (v2, v3, …); earlier versions are never overwritten. Once a
case is signed out, the button on the live report reads **Amend sign-out** (of a family of several
analyses, **Amend sign-out of the …**, naming the analysis). A clinical report that rests on the amended
analysis refers to the new version.

Signing out again asks why, after the outcome: a category and a reason, both required. They are
frozen in the new version, which states them under its report code with the version it amends.

| Category | When |
| --- | --- |
| Correction | The signed version holds an error |
| Reclassification | A finding is classified otherwise |
| New data | Data were added, or imported again |
| Changed question | The request, the phenotype or an indication changed |
| Other | The reason says it |

A version with earlier ones of the same analysis shows **What changed since signed version N**: first
the outcome when it differs, then each reported variant and each repeat or Paraphase review that was added, is no longer in the record or
changed, with its class, condition, criteria, tags, note and classifier before and after, and the
other sections that differ. It compares the two signed records themselves, never the family's current
data. You can pick an earlier version to compare with. The list is not printed: it is no part of the
signed record.

Versions are numbered per family ID. A family deleted and made again under the same ID (for example by
replacing it with **overwrite**) continues the numbering: after a deleted family's versions 1 and 2,
its first signed version is version 3. So a family ID and a version, and so a report code, always name
one signed record. The family's pages show only its own versions. The deleted family's versions stay on
record, but no page or report code opens them.

---

## The signed version and the live report

The report page has two views. Only the signed version is the signed report.

### The signed version

A signed-out case opens on its **latest signed version**. The page is drawn from the frozen record
alone; nothing on it is read from the family's current data. Its top card opens with the outcome, what
did not fit it and the reason. Then it says *Signed version 2 — signed out by … on …*, with the report code, the sentence that says what the record is, the
fingerprint (content hash), the build that signed it, and whether the stored record still matches its
fingerprint.

It shows what the record holds (section 4):

- what the family is in CoGA for: a patient, a control, an EQA case or training. A record that is no
  patient's says so at the top;
- the laboratory's request number the analysis answers, or that it had none;
- of a NIPT, above all else, whether its pregnancy lay within the validated population, with each fact as it
  was stated then;
- the members whose samples the analysis read (*Members*), each with its role, sex, affected status
  and tissue, and the other samples of the same person;
- their HPO terms and the family's indications (*Phenotype and indications*), or that none was
  recorded;
- each reported small variant, named by its variant ID, with its description as you reviewed it, its
  classification and points, who classified it last and when, the accepted ACMG criteria and their
  evidence, its tags and its note. Its
  frozen evidence is the annotation version, each ALT's ClinVar with its release, the consequence,
  impact and LoF call, the frequencies and in-silico scores and,
  for a missense variant, the gene's missense Z with its source (section 2), as they were then. A variant its compound-het pair review reports shows that review (*Compound-het pair*: the
  partner, the gene, the phase, the pair's tags and classification, and its note);
- each reported structural variant or CNV, with its description, classification and ClinGen CNV
  criteria, then those CoGA suggested and the analyst did not apply (*Suggested by CoGA, not applied*), and
  what ClinGen's dosage curation said of it when it was classified;
- the pairs of reported variants with an SV in one gene (*Second hits*), each with its phase, and the
  cut-offs, or that there was none to look for;
- the class 4 and 5 variants that were not on the report (*Class 4 and 5 variants not on the report*);
- the searches that were marked for the analysis (*Marked searches*), each with its filters, what it
  returned and what it read, or *No search was marked for this analysis.*;
- the gene panels that were requested (*Requested gene panels*) and what was read of each, or *No gene panel
  was requested for this analysis in CoGA.*;
- in a rare-disease analysis, the check for *ClinVar pathogenic variants*: the release, the stars and the
  genes it read, each variant it named and whether it was reviewed, and how many it left out and why;
- the repeat loci and Paraphase regions tagged **Report** (*Reported repeat expansions and Paraphase
  findings*), and, with the checks, the *Findings whose review was not finished*;
- as each variant's class, the class its review showed when the version was signed, *Not classified*
  when it showed none, and beside it the ACMG (or CNV) score when that is another class: *VUS - class
  3 (ACMG score: Likely pathogenic - class 4 · 8 pts)*, *Not classified (CNV score: Pathogenic - class
  5 · +1.00 pts)*;
- in a carrier screening, the *Carrier couple* as its page showed it when the version was signed, without
  links;
- in a PGT family, the embryo results (*PGT embryo results*). They open with *Conclusions*: per embryo
  what the analyst concluded, with the note and by whom, beside who signed; a conclusion made of an earlier
  result is told there beside CoGA's call, not as the embryo's conclusion. CoGA's calls follow: under
  each indication (*Indication 1: GENE1*) the calls there, with the haplotypes named as the track names
  them (P1, P2, M1, M2), then
  each embryo's calls read together (*Combined (indications only)*) and its large gains and losses
  (*Copy number*). CoGA checks the QC against thresholds, and the
  verdict shows too (*⚠ The phasing QC at the ROI did not meet its thresholds …*), with the
  thresholds in force. A call that did not meet them stands as called: the warning is not a gate;
- the gene panels applied, the repeat expansions, the Paraphase results and the reference-data
  releases. A pathogenic repeat call says what its alleles mean at the locus's inheritance, in the
  words and the colours of the repeat page, and the section says once what *One of two alleles
  (recessive disease)* and *Second allele not resolved* leave open. A child's call says which parent an
  expanded allele is from (*82: from the mother (82 in her)*) and what does not fit the parents (*40:
  in neither parent*), and the section says at how many loci each child's alleles fitted. A repeat
  count near a boundary is marked beside its call (*⚠ Near a boundary: 53 is within
  3 repeats of 55 (Premutation)*). A count QA's correction changed shows TRGT's own in brackets, *18
  (TRGT 19)*. Each locus says QA's count correction there (*TRGT’s count −1*, or none), with the
  reason, by whom and when, and *Alleles* gives what each count rests on (*PROBAND 40: 120 bp
  (117–126), 12 reads, purity 98 %*). Under the calls stand the loci and regions without an answer
  (*No answer at 4 repeat loci. This is not a normal result.*);
- the **homozygous stretches and parental origin** read from the family's genotypes, as the Sample QC
  shows them: each member's long homozygous stretches and what their share says of its parents, each
  child's regions that show one parent's alleles alone, and the limits they were read with. A family
  the reading does not cover holds the sentence that says why instead;
- what each coverage track held (*Coverage tracks*);
- how deep each member was read over the panels' genes (*Gene coverage*): the genes that were partly
  assessed, each with its depth, and those that were not;
- the delivered package the family's data came from and each correction made to it in CoGA before
  its import (*Package intake*): what changed, why, by whom and when, a change to a member's sex or
  parents, which the pipeline used, marked. The family page lists the same corrections (*Corrected at
  intake*);
- for a monogenic NIPT family, its **NIPT results**, with the coverage tracks the coverage check did not
  read as depth in its words (*Coverage tracks not read as depth: …*). Another family's record has no
  NIPT results, and the page says nothing of them;
- the evidence drift, the Sample QC, the sequencing QC and the import state at sign-out, with any
  acknowledgement and its reason. The Sample QC holds the PGT pipeline's own kinship of a pair beside
  CoGA's, with a note where they differ in degree, and each sample's contamination estimate, which no
  check judges. The sequencing QC is listed per analysis, named when the record
  holds several, with the profiles its cut-offs came from;
- in the footer, with the report code: the versions it was signed with, the reference-data releases and
  the coverage tracks on one line (*Coverage tracks as signed: S1 coverage BED (package) — read depth;
  S1 WisecondorX (package) — log2 ratio; …*).

The record does not hold the rest of what the live report shows: the population frequency and the in
silico predictions, the segregation, the gene description, conditions and
panels, the phenotype match, the audit trail and the pipeline settings. The page says so, once for the
report and on each variant, and never fills them in from current data.

**Print signed version N** prints this view. The printout starts with a notice when the version is not
the latest, intact record:

- *Do not use — …* when the stored record does not match its fingerprint;
- *Superseded — …* when a later version replaces it;
- *Not confirmed as the latest signed version — …* when the versions could not be listed.

*Signed versions* at the top lists every version; an earlier one names the version that replaces it.
On the latest version the page says whether the family's current data still matches it, or what has
changed since (a review, a report tag, a re-import, a QC cut-off, QA's count correction of a repeat
locus; for a NIPT family also a change to the artifact list, or another pregnancy of the assay that
carries a reported variant; for a PGT family the embryo results, naming the indications whose results
changed, the copy number or the conclusions). That line is not printed: the version stays what was signed. Sign out
again to issue a new version.

**Download signed version N (JSON)** returns the frozen record itself, under `snapshot`. The record
names the format it is written in (`coga-signed-record/1`), whose JSON Schema CoGA publishes
(`docs/schemas/coga-signed-record-1.schema.json`), so another program can read and check it.

### The live report

**Open the live report** shows the current data: the variant descriptions, the gene context, the
phenotype match, the drift banner and the audit trail. Each variant's class is the class its review
shows on the family page, with the ACMG (or CNV) score beside it when that is another class, as on the
signed version. The case is signed out here, but it is never the
signed report. Its top card says *This is the live report, not signed version 2*, and whether it still
matches that version:

- *This page still matches signed version 2* — even then, print the signed version for the record. Of
  a family of several analyses the page shows every analysis's data, so it says which part matches
  (*The short-read WGS data on this page still match signed version 2, which holds the short-read WGS
  data only: …*);
- amber — something changed after sign-out, and the card names what;
- grey — *This page could not be checked against signed version N — treat it as unsigned.*

Every printout of the live report starts with a notice: *Not the signed report — …*, or *Draft — this
report has not been signed* for a case never signed out. After **Sign out report**, the page shows the
version you signed.

**What a signed version could not capture.** If a lookup fails while the version is frozen (the QC
cut-offs, or the version of the assembly, the gene loci, Monarch or HPO), sign-out still goes ahead.
That part is recorded as unavailable, not as empty, and the signed version says so: *Not captured in
signed version 2: …*. The audit trail lists the same parts.

**When part of the report cannot be loaded.** The page never shows a part it could not load as empty:

- A signed version cannot be loaded: the page shows only *Signed version N could not be loaded*, with
  **Retry**.
- The family or a list of reported variants cannot be loaded: the live report shows only *Report could
  not be loaded*, with **Retry**.
- The sign-out record cannot be loaded: the live report says it is not known whether the case is
  signed. Until that record is known, sign-out is not offered.
- Any other part failed (a gene description, the HPO terms, the drift check, a PGT family's embryo
  results or their copy number, the audit trail, the annotation versions, the CoGA version): it is
  marked where it belongs, and a printout starts with *Incomplete — … could not be loaded*.
- A list of reported variants holds more than the report reads (10,000 of each kind): it is marked
  *Incomplete* too, on screen and in print.

The NIPT report does the same for the fetal fraction, the coverage check, the name of its gene panel and
the CoGA version.
