Every case starts on its family page.

### The header

The family page, every analysis page (small and structural variants, repeat expansions, Paraphase,
mtDNA, monogenic NIPT, the variant summary), the Sample QC and the report share one header. From any
of them you can work on the case and move between analyses.

- The trail above it (*Dashboard / Families / project / family*) names the family's project: click
  it to open the dashboard with that project's families shown.
- One line gives the members, the assembly and the projects, then the page's own figures.
- **Status**, **Assigned to** and **Reviewed by** track the case's workflow. An analyst of the family's
  project (role analyst or higher), a superuser or an administrator can change them; a viewer and a
  reader only see them.
- **Purpose** says what the family is in CoGA for: *Patient*, *Control* (a reference or validation
  sample), *EQA* (external quality assessment) or *Training*. Whoever changes the status can change it.
  - Only patient families count where CoGA compares families: how often a variant or SV recurs, the
    Variant Explorer, the classes given before, the NIPT artifact list's seeding and the lists of signed
    analyses to look at again.
  - The family's own analysis stays the same, whatever its purpose. A family that is no patient's says
    so at the top of its pages and of its signed record.
- **Request** is the laboratory's request number of the analysis. A family with several analyses has one
  field per analysis, since each answers a request of its own. The import fills it in when the package
  names it. To change it, type the number and press Enter or leave the field; empty the field to clear
  it. The signed report states the number, and the dashboard finds the family by it.
- **Requested panels** are the gene panels the request asks to read the analysis on, each with its version
  and number of genes. **Add** picks one from the panel catalog, **Remove** takes one off. An analysis can
  have several; a carrier screening has one at most. A panel added before the first import is that of each
  analysis imported since. The variant pages then open on the first one, with a
  button for each and one for the Mendeliome. A PGT and a NIPT have none here.
- Each save that changes one of them is on the family's clinical audit trail, with who made it
  and the value before and after. If a colleague changed one of them after you opened the page, your change
  is not saved: the page says so and shows the current values. Check them, then make your change
  again if it still applies.
- **Assigned to** and **Reviewed by** offer the active analysts of the family's projects whose role is
  not viewer, the superusers and the administrators; never a reader or a viewer. Someone chosen before
  they became a reader or a viewer (or left the family's projects) stays shown, marked
  *(not eligible)*, until you change it.
- The one you choose under **Assigned to** gets an e-mail naming the family, with a link to it,
  when a mail server is set; not when you assign the family to yourself.
- *Read-only access* in the header means you only read this family: your role is viewer, or you are a
  reader in its project.
- A *Not validated for clinical use* banner shows when the family is outside the validated scope.
- In a family of several analyses (short-read and then long-read WGS, or the NIPTs of several
  pregnancies of one woman), a page that reads one analysis at a time offers a list of the analyses
  beside the family name, with the analysis imported last shown first.

A row of links at the foot of the header leads to the family's analyses: **Carrier couple** (first, for an
expanded carrier screening), **Small variants**,
**Structural variants**, **Repeat expansions**, **Paraphase**, **mtDNA analysis**, **Gene coverage**
(when the package's QC gave a depth per gene), **Monogenic NIPT**
and, last, **Variant summary** (of all the family's variant data). At the far right of the same row, under
the pedigree, are the family-level functions: **Sample QC** (when the family has small variants) and
**Report** (when it has any variant data: small or structural variants, repeat expansions, Paraphase
results or mtDNA data). A link appears only when the family has that kind of data; a monogenic NIPT
family has **Monogenic NIPT** in place of **Small variants**, as its plasma and father calls are read
there. A PGT family has no **Small variants**: its small variants are the imputed genotypes its
haplotypes are read from, which **Sample QC** reads. The page you are on is marked.

### The analyses and views

- **Curation** gives one line each for the small variants, the structural variants, the repeat loci
  and the Paraphase regions: how many are reviewed, how many carry notes, and the count per review
  tag. For the repeat loci and the Paraphase regions it also counts how many carry your
  classification. A tag's count on the small-variant or structural-variant line opens that list
  searched on that one tag: *Report 1* opens the one variant tagged Report. A monogenic NIPT
  family's small-variant counts open nothing, as its calls are reviewed on the Monogenic NIPT page.
- **Visualization** — **Genome view**, **Chromosome view**, **Circos plot** and **IGV viewer**.

### Region of interest (ROI)

The ROI is the gene or locus the case is about; PGT uses it for the embryo calls. An administrator sets
it (**Save**, **Clear**) by the gene's present symbol, its Ensembl gene ID or a region. CoGA refuses a former
name or an alias and says which symbol to enter. Anyone can click it to open the chromosome view with 1 Mb on each side. In a PGT
family, **Review ROI markers →** opens the marker review.

### Family members

One row per sample: role, parents, partner, **Related to**, status, HPO terms and a **Seq. QC** chip,
**Same individual** when the family links two samples of one person, and **Tissue** when a member's
tissue is recorded (below). The chip shows the sequencing QC verdict and mean depth; hover or focus
it for the metrics.

- A passing chip shows the number alone. Any other state is a word on the chip.
- *Warning* or *Fail*: a metric crossed its limit, which the tooltip names.
- *Not run*: the sample's QC was not assessed (no limit set for any of its metrics, or no verdict
  returned). This is never a pass.
- A long-read adaptive sampling (LR-AS) run shows its depth over its nuclear targets (*32.0x on
  target*). Its genome-wide depth, well below 1x, is not read; its chrM depth is judged apart.
- An embryo whose QC holds only the PGT pipeline's embryo metrics has no depth to show. Its chip gives
  the value of the metric that decided the verdict (*Fail ADO 14.2%*), or *Not run* alone.
- A sample sequenced in more than one analysis (short-read and then long-read WGS) has a chip of each,
  named by its analysis (*Short-read WGS: Pass 35.0x*). Each opens that analysis's QC report.

In a PGT family each embryo also shows its derived call (see
[Haplotype segregation](#haplotype-segregation)). In a NIPT family the pregnancy's fetus has the role
**fetus** and no data of its own; the pedigree draws a **P** in its symbol.

In the pedigree a red dot at a symbol's upper right means the member has HPO terms.

**Related to** names the member through whom a person is related by an unknown degree: for example a
PGT index known to be on the mother's side, or both parents. The pedigree draws the link as a dotted
arc with a **?**. The haplotype track colours such a person:

- along the genome, when they turn out to be that member's own parent or child (they share one of the
  member's haplotypes along nearly every chromosome);
- around the ROI only, when they are a more distant relative: there the markers on both sides show the
  haplotype they share. Elsewhere such a relative stays grey.

**Same individual** names another sample of the same person: for example the plasma of a conventional
NIPT under another sample ID than the monogenic NIPT's plasma of the same pregnancy, or the plasmas of
two pregnancies of one woman. The pedigree draws the person as one symbol labelled with all its IDs
(*PLASMA1 / PLASMA2*), with the sex, status and parents either sample records, and Sample QC expects
the samples' genotypes identical, except a maternal plasma's, which it never compares. Two plasmas of
one woman are one person, never one pregnancy: each pregnancy's results stay its own. The table keeps
a row per sample. The samples of one person must agree on sex, affected and carrier status and parents,
and are never also each other's relatives: a link, an edit or a package import that makes them differ
is refused, and so is a father or mother role that the sex recorded on another of the person's samples
contradicts. In a PGT family, link two samples of one parent, or of one child of the couple, before the
phased genotypes are imported: a link made or removed afterwards can leave every embryo *Uninformative*
until an administrator uploads them again.

**Tissue** is the tissue a sample's DNA was taken from, from a fixed list, and is always optional. A
person sampled from more than one tissue (blood, and a muscle and a liver biopsy for a mitochondrial
disorder) is one sample per tissue, linked as the same individual: hover the person's symbol in the
pedigree to see each sample's tissue. The **mtDNA analysis** page names it beside each sample's
heteroplasmy and compares the levels of a person's tissues. Setting or correcting a tissue is recorded like any member
change, and leaves every analysis as it is. A signed version holds each member's tissue, so the
report page says when a tissue changed after a version was signed.

Only an administrator edits the members, here and in **Admin → Family & sample data**, which shows
this same table:

1. Press **Edit members**. Each row turns into its fields: role, sex, tissue, father, mother, partner,
   **Related to**, **Same individual**, affected status, carrier status and, for a carrier, its type.
   A last row adds a member. **Same individual** offers the members of the same sex or of unknown sex
   (in the last row, of the sex chosen for the new member); a choice replaces the member's link, so
   link a person with three samples one pair at a time.
2. Or click a sample name to open **Family member details**: the same fields, the sample ID and
   the HPO terms. A change there shows in the table at once.
   For a member with a partner it also has the **Couple context**: write *consanguineous* there for
   parents who are related. The pedigree then draws them with a double line, and the PGT calls count it.
3. Press **Save changes**. Everything goes in one change of the family's structure, with one
   entry on its clinical audit trail. **Discard** drops the changes.

A changed row is marked *changed*, a new one *new*. **Remove** marks a member *removed on save*;
**Restore** keeps it. When you save, CoGA shows what the removal affects (linked data, analyses
that become stale) and asks you to confirm. A father is never a member recorded as female, nor a
mother one recorded as male, so the lists do not offer them.

Affected status and carrier status are separate: an unaffected person can be a carrier. An
analyst of the family's project (role analyst or higher) or a superuser adds, changes and removes
HPO terms in the dialog; each term is saved on its own. The other fields are greyed out for them.

Further down are the **Phenotype match (Monarch)** panel and, closed by default, the **Analysis
pipeline settings** recorded at import.
