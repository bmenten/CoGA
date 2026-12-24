Tag a variant with **Report** to add it to the family report (the **Report** button on the family page).
The live report drafts text per reported variant — description, ACMG reasoning, gene context and
phenotype overlap — and is where you sign out the analysis. After sign-out, the **Report** button opens
the signed version.

**Sign-out closes the analysis; the medical sign-off is in the EPD.** **Sign out report** is the
analytical sign-off: it closes the analysis and freezes it into a signed version. The clinical
report is drafted and medically signed in the hospital's electronic patient record (EPD), not in CoGA.
It refers to exactly one signed version: the one it rests on.

### What the live report shows

- Every **reported variant**, small and structural. If a list cannot hold them all, an *Incomplete*
  warning says so, on screen and in print, so a printout cannot pass for the whole list.
- Each variant's **class** as the family page shows it: a class word in the classification (*VUS*),
  else its class tag, else the text. When the ACMG classification, or a structural variant's CNV
  scoring, gives another class, that score stands beside it: *VUS - class 3 (ACMG score: Likely
  pathogenic - class 4 · 8 pts)*. A structural variant whose review shows no class reads *Not
  classified*, even with a CNV score.
- The **condition** the class is given for, with its inheritance. A class 4 or 5 without one shows a
  warning: name the condition in the variant's classification before the analysis is signed.
- Each **criterion** behind the class with its note and its publications, as links to PubMed.
- The **repeat expansions and Paraphase findings** marked **Report**: gene and disease, every member's
  call with CoGA's status, your classification and note, and the marks *differs from CoGA's status* and
  *Changed since review* where they apply. A pathogenic repeat call says what its alleles mean at the
  locus's inheritance, as on the repeat page; for *One of two alleles (recessive disease)* a line adds
  that the expansion alone does not explain the disease, and that a second hit on the other allele is
  not looked for. A child's call also says which parent an expanded allele is from, and what does not
  fit the parents, as on the repeat page. Without any such finding, the section says so. Below them it
  names the repeat loci and Paraphase regions **without an answer**, and in whom, as their pages do:
  such a locus is not a normal result. A family without repeat calls or Paraphase results is said to have none.
- In a PGT family, the **Embryo results** as the family page shows them, read only: each embryo's calls,
  its gains and losses of more than 10 Mb, and what the analyst concluded of it.
- A **provenance footer**, printed with the report: the CoGA version that produced the page, the
  in-house IVD statement and the manufacturer, and the versions behind the data: the pipeline tools,
  the *Reference assembly* (the genome the pipeline aligned to, where it names one), the gene loci,
  the Monarch release and the HPO release.
- An **evidence-drift** banner when a classification's evidence changed after it was made: for example
  a new ClinVar classification in the ClinVar release CoGA loads, REVEL score or gnomAD frequency
  (*REVEL 0.412 → 0.951*), consequence or LoF call (*LoF LC → HC*), missense Z for a missense
  variant's gene, or a structural variant that now overlaps other genes. Re-review those variants. A
  new review status or other stars of the same ClinVar classification is listed apart (*Noted, not
  counted at sign-out*). The ClinVar in the callset's annotation is not compared.
- The **reviewed variants an overwrite import changed**, also on the family page: another genotype,
  copy number, filter, gene, impact or structural-variant length than before the first such import since
  the review was saved, a caller that now calls the variant or no longer does, a variant that is not in
  the data now, or one that could not be compared. Reload a page that was open
  during the import, look at each variant again and save its review, also when it stays as it is.
- The **Marked searches**: the small-variant and SV searches marked for the analysis, each with its
  filters in words, what it returned when it was marked, what it read (the ClinVar release, the panel's
  version), by whom and when, and whether the family's variants or pedigree changed since. Without one
  it says *No search is marked for this analysis.* CoGA does not know which of the returned variants
  were looked at. **Open** runs a search again; whoever may review the family can **Remove** one.
- The **Requested gene panels** of the analysis: each with its version, who requested it, the marked
  searches that read it and the genes none of them reads, or that no marked search covers it. A search of a
  region, of one variant or of a review tag does not count as reading a gene, nor does one that stopped at
  its first candidates; a search by the *X-linked recessive* pattern counts for the genes on chrX only, one
  by *Recessive (homozygous)* for all others. It also names the genes not read deep enough, and those
  without coordinates in the assembly: a search of the panel can miss a variant there. Without a panel it
  says *No gene panel was requested for this analysis in CoGA.* The sign-out asks nothing about it.
- The **Clinical audit trail**: who classified, tagged or annotated what, who reviewed a
  compound-heterozygous pair, who changed the pedigree, the family's phenotypes, its purpose or the
  case's status, assignee or reviewer, and when. Entries can never be changed or deleted. Only analysts, superusers and administrators see it; a viewer, or a
  reader of the family's project, sees on screen and in print that it is not shown. It opens on the
  200 most recent entries; when there are more, it says how many it shows, and **Show older events**
  loads the next 200. A printout of only part of the trail says so.
- The **Analysis pipeline settings** recorded at import.
- An **Import incomplete** warning at the top when a data import left the family partly loaded or has
  not finished (still running, or stopped part-way, for example by a server restart). It names the
  import job and the datasets that failed or were not finished. It also names:
  - a single upload that has not finished, or that failed and could not put back what it deleted, as a
    single-file upload;
  - an unfinished deletion of the family's data, as a deletion of this family's data: an
    administrator's deletion of a sample or of the family, a PED upload that replaces the family, or a
    structure change that clears its data.

  The warning shows on every family page until an import or an upload has brought those datasets again.
  In a family of several analyses it names the analysis each failure or unfinished import was for: the
  sign-out of an analysis is held only by its own imports' marks and by those of an upload, a deletion
  or a package that named no analysis.
- A **Package folder changed after import** warning at the top when a folder the family was imported
  from (one per analysis) has changed since its import, naming the analysis and the files added, removed
  or changed; or **Package folder
  gone** when it is gone or cannot be read, so the read files, signal tracks and QC report shown from it
  are no longer available. It shows until the folder is as it was imported again, or its new delivery is
  imported with overwrite or refused with a reason; an import with update keeps it. A gone folder a
  superuser confirmed as archived shows **Source files archived** instead, which needs no reason.

### Signing out

**Sign out report** freezes the reported result into a numbered version with a unique fingerprint. The
version also holds what the analysis looked at:

- what the family is in CoGA for (its purpose);
- the laboratory's request number of the analysis;
- of a NIPT, what is stated of its pregnancy and whether that lies within the validated population;
- the members whose samples the analysis read: each one's role, sex, affected status and tissue, and
  the other samples of the same person;
- the HPO terms of those members, and the family's indications;
- each reported variant's description as you reviewed it, and who classified it last and when;
- which reported variants are each other's second hit, one of them an SV, with the phase and the cut-offs;
- the gene panels requested for the analysis, with what the marked searches read of each;
- the gene panels this analysis's searches applied;
- the reference-data releases;
- the repeat-expansion and Paraphase results, with each repeat count near a boundary marked, TRGT's own
  count beside a count QA's correction changed, and each locus's correction; and the loci and regions
  without an answer;
- what each coverage track held (read depth, a log2 ratio or unknown), and whether an upload or a
  package loaded it;
- which genes of the panels applied each member was not, or only partly, read deep enough in;
- in a PGT family, each embryo's call at the region of interest as the family page shows it, with its
  phasing QC and that QC's verdict against the thresholds, its gains and losses of more than 10 Mb with
  the limits they were called with, and the analyst's conclusion on it;
- in a monogenic NIPT family, the NIPT results of the pregnancy signed out (the NIPT report uses this
  same sign-out; see the NIPT chapter).

The EPD refers to the signed version by its **report code** (for example `7KQM2X-2-4PHT`). Sign-out
stops for eight things:

1. **An assembly outside the validated scope** (*Not validated for clinical use*): the report cannot be
   signed out.
2. **Data being written**: a data import of the family is queued or running, or an upload, a deletion
   of its variants or the background read of a relative's haplotypes is changing its data. Sign out once
   it has finished; there is no override.
3. **The PGT indications**, in a family whose record holds the PGT embryo calls. While a relative of
   unknown degree is not read yet, an embryo's result may still change, so the report cannot be signed
   out: CoGA starts reading when it refuses, so try again in a moment. An indication without
   a region of interest or without an inheritance model the haplotypes trace, or a family without an
   indication, cannot be signed out: complete it on the family page first. Nor can one whose calls rest on a
   carrier test that is not recorded: the message names the members, and an administrator enters the report number,
   and which causal variant was tested, in the indication's **Edit**. Otherwise the dialog lists
   each indication with its region, model, causal variants, what it states of a donor where the calls read it, and its
   members' statuses and carrier tests, and you
   confirm that these are exactly the indications of the request: CoGA cannot know whether one is missing. **⚠** marks a
   causal variant outside the region. Below them stand the conclusions on the embryos the record will hold: read them, as
   a colleague may have changed one since you opened the page. **Confirm and sign out** goes on; the signed version
   records that you confirmed the indications. When an indication or a conclusion changed after the dialog listed it,
   nothing is signed and the dialog lists them again.
4. **Evidence drift** of a small variant, a structural variant or a CNV, including a reported variant
   never saved through **ACMG classify** or **ACMG (CNV)** (its evidence cannot be checked), and of a
   repeat or Paraphase review with a classification or the **Report** tag whose calls changed since.
   Re-review, or acknowledge with a reason. The dialog lists each classification and what moved.
5. **Sample QC** that failed or could not confirm the pedigree or a sample's identity, and, for a NIPT
   family, a failed NIPT quality check or, for a conventional NIPT, a plasma without a result, a result
   on provisional bounds or a record that holds no result: acknowledge with a reason. Before you write
   it, the dialog lists every concern under its own heading: failed checks, checks that could not run,
   failed NIPT quality checks, the conventional NIPT's concerns (no result, or provisional bounds), and
   warnings (which do not stop sign-out on their own). Each concern names the sample, pair or child it
   is about; your reason covers all of them.
6. **An incomplete import** (*Import incomplete*): import what failed again, or acknowledge with a
   reason. Only what the analysis you sign out failed to import or did not finish, and what names no
   analysis, holds its sign-out.
   - After an import that stopped part-way, re-run it with **overwrite**: an update skips data that is
     already there, partly written data too.
   - After a failed overwrite that could not put the family's data back, import the whole family again
     with **overwrite** (every dataset the warning names, not only the failed ones), and upload again
     with **overwrite** what an upload brought.
   - After an unfinished single upload or deletion, upload or import again with **overwrite** what the
     warning names.
   - After an administrator's unfinished deletion of a sample, deleting the sample again also removes
     what the warning names of it.
7. **A changed package folder** (*Package folder changed after import*, or *gone*): import the
   folder's new delivery with overwrite, or refuse it, or acknowledge with a reason. Signing out also
   checks the folder itself, so a change made just before counts too. The dialog lists the files that
   changed; the signed version keeps them with your reason. A gone folder confirmed as archived needs
   no reason: the signed version says the source files were archived. Nor does a folder whose new
   delivery was refused: the signed version says what changed, and who refused it, when and why.
8. **Unfinished reviews**: finish them, or acknowledge with a reason. The dialog lists each finding
   with why, and opens its review in a new tab:
   - a finding still tagged **Review**;
   - one tagged **Send for validation** without **Validated** or **Validation not confirmed**;
   - one on the report although its validation did not confirm it;
   - an abnormal repeat or Paraphase call nobody reviewed (no tag, note or classification): a repeat
     call reading *Pathogenic*, *Premutation*, *Review* or *Not assessed*, a count *Near a boundary*, or
     a Paraphase call reading *Pathogenic*, *Carrier* or *Review*;
   - a NIPT diagnostic candidate nobody assessed (of the mother's alleles, only those ClinVar calls
     pathogenic);
   - in carrier screening, a small variant under *At risk* on the **Carrier couple** page that nobody
     reviewed;
   - a conventional NIPT's target that is high risk, inconclusive or without a result, not assessed
     yet or assessed on an earlier result;
   - a PGT embryo without a conclusion, concluded on an earlier result, or concluded where CoGA made no
     call, with what was concluded, why and by whom. One reason covers them all;
   - in a rare-disease analysis, a small variant ClinVar calls pathogenic or likely pathogenic, with two
     stars or more, that nobody reviewed. It names those in the genes of the marked searches, on the
     mtDNA, and in every gene when no search is marked. A tag, a note or a classification finishes
     one: tag it **Excluded** when it plays no part.

   For the ClinVar pathogenic variants the dialog says which ClinVar release and which genes were read,
   and how many variants it does not name: with one copy in a recessive gene and no possible second hit,
   with fewer than two stars, or outside the marked searches. *Possible secondary finding* means that
   the gene is on the ACMG SF list. *The small variants could not be checked for ClinVar pathogenic ones*
   does not mean that there are none.

   A grey-zone repeat call alone does not stop sign-out, nor does a **Review** or **Send for
   validation** tag on a finding you excluded.

Your acknowledgement covers exactly what its dialog lists. If the concerns change before you click
**Sign out anyway**, nothing is signed out: the dialog shows the current concerns, says they changed,
and asks for your reason again. Your confirmation of the PGT indications likewise covers the
indications its dialog lists: if one changes first, the dialog lists them again.

A PGT embryo call whose phasing QC does not meet its thresholds (*⚠ phasing QC* on the family page)
does not stop sign-out: the call stands, you decide on it, and the signed version records the warning.

**The outcome.** Then CoGA asks **What does this analysis conclude?** Choose a reportable finding, only
uncertain findings, no reportable finding, or inconclusive; carrier screening and monogenic NIPT say it
in their own words. CoGA proposes none. This is the analytical outcome; the medical conclusion is made
in the EPD.

- A choice that does not fit the report is never refused: the dialog says what does not fit, such as a
  class 4 or 5 variant that is not on the report, and asks for a reason. In carrier screening a variant
  that only one partner carries asks for none, unless it is X-linked. *No increased risk* and *Uncertain
  risk* do not fit while the **Carrier couple** page lists a gene under *At risk*: the dialog names it.
- **Inconclusive** always asks for a reason.
- *No reportable finding* does not say that there is no disease: read it with the gene coverage and the
  panels.
- The signed version opens with the outcome. PGT and conventional NIPT are not asked: their results are
  per embryo and per target.

Every reason you give is frozen into the signed version and written to the audit trail. Signing out
again (**Amend sign-out**) creates a new version; earlier versions are never overwritten. It asks for a
category (*Correction*, *Reclassification*, *New data*, *Changed question* or *Other*) and a reason,
which the new version states with the version it amends. A clinical
report that rests on the amended analysis refers to the new version. The new version also lists **What
changed since signed version N**, on screen only: use it to see what to revise in the EPD report. After sign-out the page shows the
signed version and its report code: quote that code in the EPD report. A mistyped code is refused as a
typo, never taken for another record's. **Report codes** in the main menu finds the signed version a
code names, with its outcome, and says when a later version supersedes it.

**Re-analysis signals** in the main menu shows what has changed for a project's signed analyses. Its
first list, **ClinVar reclassifications**, holds those with a small variant that CoGA's current ClinVar
release classifies otherwise than the signed version saw: a reported variant, or one the analysis
classified and did not report. Another review status or other stars of the same classification is not
listed. Each line links to its signed version. The lists change nothing of the analysis; follow them up
as the laboratory's procedure says.

Below it, **Newly pathogenic, not reviewed** lists the variants nobody reported or classified that
became pathogenic or likely pathogenic in ClinVar (two stars or more) since the analysis was signed, and
that an affected member carries (any member, where none is affected). Carriers of one recessive variant are
listed apart, but not a variant both partners of a couple carry. Variants outside the gene panels the
analysis was signed with are only counted. Open the gene to see and classify the variant; a classified
variant leaves the list.

**In genes linked to a disease since** lists the rare, damaging variants in genes that were linked to no
Mendelian disease when the analysis was signed, and that fit the gene's inheritance in the family. The
search uses the cut-offs of the *Phenotype priority* preset and runs in batches: wait until the page says
that it has searched every analysis. A class or a tag takes a variant off this list; tag one you dismiss
*Excluded*.

**A family of several analyses.** A family that holds more than one analysis (the monogenic and the
conventional NIPT of each pregnancy of one woman, or short-read and then long-read WGS) signs each out
on its own.
Its signed version freezes that analysis's data only, and the checks read that analysis's data only.
Data no analysis claims as its own, such as an upload, count for every analysis. Its reported variants
are those its own reviews tag *Report*: a variant reported in one analysis is not in another's signed
version unless you review it there too. Sign out a
pregnancy's monogenic NIPT on its NIPT report and every other analysis here. When several remain, pick
one under *Analysis to sign out*; the button names it (**Sign out the conventional NIPT of pregnancy
ZW1**). *Sign-out of each
analysis* lists each analysis with its latest signed version, report code, signer and date, and
whether the family's data still match it.

> **Only a supervisor signs out.** **Sign out report** is for a supervisor of the family's project, a
> superuser or an administrator. For an analyst, a viewer or a reader the button is disabled and says
> why, and CoGA refuses the sign-out. The laboratory decides who gets the supervisor role; CoGA records
> who signed. The medical sign-off is given in the EPD.

### Handing an analysis over for sign-out

When the report is ready and a supervisor is to sign it out, choose **Submit for sign-out** under the
report's header. CoGA first runs the sign-out's checks and lists what the signer will have to
acknowledge: solve what you can, then submit. Where the sign-out would be refused outright, CoGA says
why and does not submit.

- The analysis is then in the **Sign-out queue** (in the menu), which lists what waits and what was sent
  back in your projects, the longest waiting first. The family's reviewer (**Reviewed by**) gets a mail.
- **Changed since submitted** marks an analysis whose reviews, pedigree, phenotypes or data changed
  after it was submitted, with the time of the last change. It stays in the queue; submit it again to
  clear the mark.
- A supervisor signs the analysis out, or chooses **Send back** and gives a reason. The report and the
  queue show the reason, and whoever submitted it gets a mail.

> **Submitting is optional and signs nothing.** A supervisor can sign out an analysis that nobody
> submitted. The sign-out runs all its checks again and asks for each reason itself.

### Is this the signed report?

Only the signed version is. A signed case opens on its **latest signed version**, drawn from the frozen
record: *Signed version N — signed out by … on …*, with its report code and fingerprint. It shows what
was signed:

- each reported variant's description, classification, criteria, evidence and note. The class is the
  one its review showed when you signed, with the ACMG or CNV score beside it as on the live report,
  and the condition it was given for;
- two reported variants of one gene, one of them an SV, that lie on different copies of it, or may
  (*Second hits*), with their phase and the cut-offs both passed;
- in a PGT family, the embryo results (*PGT embryo results*): the conclusion on each embryo, with who
  concluded and who signed, then its calls, with each call's QC verdict and the thresholds, and its large
  gains and losses;
- in a monogenic NIPT family, the pregnancy's NIPT results (*NIPT results*), with the
  multiple-pregnancy note when it has two or more fetuses;
- the gene panels applied;
- the repeat expansions (beside a pathogenic call, what its alleles say at the locus's inheritance;
  beside a child's, which parent an expanded allele is from and what does not fit the parents;
  each count near a boundary marked beside its call, *⚠ Near a boundary*; a
  corrected count with TRGT's own in brackets, *18 (TRGT 19)*; each locus's correction as QA had
  recorded it; and what each count rests on, *Alleles*) and Paraphase results, each with the loci or
  regions that gave no answer, and in whom;
- the mtDNA (*Mitochondrial DNA*): each sample's tissue, haplogroup, depth and QC with its limits, the
  heteroplasmy of each reported mtDNA variant in every sample, and the structural variants of chrM;
- the coverage tracks (*Coverage tracks*: what each held, and from which file);
- the gene panels requested for the analysis (*Requested gene panels*), as on the live report;
- the genes of the panels applied that were partly or not assessed, per member, with the depths they
  were judged by (*Gene coverage*);
- the reference-data releases and the checks at sign-out.

It says what the record does not hold — the population frequencies and predictions, the gene and
phenotype context, the audit trail — and never fills that in from current data.

Of a family of several analyses, the page opens on the latest signed version of the analyses it signs
out. A signed version names its analysis (*Clinical report — signed version 2 of the conventional
NIPT of pregnancy ZW1*), and its *latest* and its check are that analysis's, as are its annotation versions. Where
the repeat expansions or Paraphase results are another analysis's, the section holds none and says so
of its analysis (*The short-read WGS had no repeat-expansion calls.*): the other analysis's record
freezes them.
**Print signed version N** prints it; **Download signed version N (JSON)** returns the record itself.
*Signed versions* lists the earlier ones.

**Open the live report** shows the current data. It says *This is the live report, not signed version
N*, and whether it still matches: amber when something changed since (it names what), grey when the
check could not be made (*treat it as unsigned*). Its printout starts with *Not the signed report*.

[Report traceability and sign-out reference (footer, drift, audit, the sign-out checks)](/docs/reference/clinical-traceability "further-reading")
