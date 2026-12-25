The **Haplotypes** track (chromosome view and genome overview) is CoGA's PGT tool. It colours each
person's two haplotypes by the parental homolog they descend from, finds the haplotype that carries the
disease allele, and calls each embryo from it.

CoGA does PGT for a **monogenic disorder**. It does not test an embryo for the family's variant itself:
*Unaffected* means that the embryo did not inherit a disease haplotype, not that the variant was looked
for. Where an embryo's alignment was imported, you can look at its reads at the variant: **Reads** beside
its call opens them (below). An embryo is sequenced at a low depth: few reads, or none with
the variant, do not show that it is free of it. Outside CoGA's intended purpose are aneuploidy
screening, a translocation or another structural rearrangement as the request itself, and a disorder of
the mitochondrial DNA.

### What the family needs

- Phased imputed genotypes (GLIMPSE2) for the couple, the embryos and the relatives you want coloured.
- A correct pedigree, including the grandparents, who anchor the disease haplotype. An affected aunt or
  uncle helps find a dominant one when both grandparents are in the phased file, or when linked as
  **Related to** the parent instead of under a grandparent.
- Every member's sex, recorded before the phased genotypes are imported. On chrX a man has one X
  outside the pseudo-autosomal regions, and the haplotypes there are built with the sexes recorded
  at the import.
- Two samples of one parent, or of one child of the couple (an embryo, or a child already born),
  linked as the **Same individual**, also before the import: CoGA then reads the parent from the
  sample the file holds, and counts the child once.
- After a change of a sex or of such a link, the phased genotypes again: an administrator uploads the
  phased VCF on the **Upload family and sample data** page, replacing the stored calls. A package's
  *Update* skips them.
- Affected and carrier status on the members that define the disease haplotype, and on both parents.
  For a recessive disorder without an affected relative: the carrier test of each partner and of both parents of each,
  or of the sequenced one alone where not a carrier (below). For a dominant disorder where one of the embryos' parents
  is the only affected member sequenced: that parent's healthy parent, tested as not a carrier (below). Under a
  recessive model a parent not recorded as affected is read as unaffected; under X-linked recessive a missing status
  can leave embryos *Uninformative*.
- An **inheritance model** and a **region of interest** at the disease locus. CoGA assumes no model:
  without an ROI, or without a model the haplotypes trace (mitochondrial), there are no embryo calls
  and no risk lane.
- The family's **causal variants** on the indication, when they are known, and of each member who was tested the
  report (below). The calls do not wait for them; the sign-out waits for the tests the calls rest on.

### Reading the track

- **P1** and **P2** (blue-violets) are the father's homologs, **M1** and **M2** (greens) the mother's.
  **Untransmitted** (grey) is a relative's homolog that was not passed down, or one CoGA could not
  place.
- The lane of the disease haplotype is highlighted: tinted and edged in **red**, with solid edges
  (*Affected*), for a dominant or X-linked model, and in **orange**, with dashed edges (*Carrier*), for a
  recessive one. The band in the lane keeps its homolog's colour. On the genome overview and in the
  chromosome view the edges appear only on the ROI's chromosome.
- The **marker dots** are the raw phased markers. Use them to check that a colour change is a real
  recombination and not phasing noise. They are drawn in a window of 5 Mb or less; in a wider one the
  track's head says to zoom in.
- Next to the track's name, a child's head gives its **informative sites** in the window. When its
  Mendelian errors point to a sample swap or a wrong pedigree, it gives them instead, in red.

### The embryo calls

Each embryo's call is a badge in the **Embryo results** table on the family page: *Affected / at risk*,
*Carrier*, *Unaffected* or *Uninformative*. To call an embryo free of a disease haplotype, CoGA needs
the embryo's own haplotype across the ROI; without it the embryo reads *Uninformative*. The one exception
is an egg donor's son under X-linked recessive (**⚠ donor's statement**, below). The server
works the calls out from the stored haplotypes. **Sign out report** freezes the same calls into the
signed version (*PGT embryo results*), each with the haplotypes it rests on, its warnings, its QC at the
ROI and that QC's verdict against the thresholds. Next to the badge may be:

- **⚠ phasing QC** — the embryo's phasing QC at the ROI does not meet its thresholds, counted over the
  ROI and 1 Mb on each side: at least 50 informative sites, a Mendelian error rate of at most 2%, and
  at least 6 markers on each flank of the ROI on each parent's side the call reads. The tooltip names
  each measure, its value and its threshold. The call stands: check it in the ROI markers before you
  rely on it. These thresholds are provisional, to be confirmed by
  the laboratory director and QA. At an X-linked locus a man is counted with his one X: a son against
  his mother alone.
- **⚠ both homologs** — the embryo's markers at the ROI mix both of a parent's homologs, as where it
  carries both (a trisomy of that chromosome). Its haplotype blocks show only one of them, so the embryo
  is not called: it reads *Uninformative*, and its haplotype tracks show no risk state. The tooltip gives
  the share of markers off one homolog. Read its copy-number and APCAD tracks. The threshold (more than
  10%, over at least 20 markers, on a parent's side the call reads) is provisional too.
- **⚠ markers off block** — the embryo's markers within 250 kb of the ROI (with one known parent, at least the nearest
  20) disagree with its haplotype block there, so the block may name the wrong homolog at the ROI. The embryo is not called: it reads
  *Uninformative*, and its haplotype tracks show no risk state. The tooltip gives the share of markers
  off the block. Read its phased markers at the ROI. The threshold is the same, and provisional too.
- **⚠ no markers** — the embryo has no marker at all at the ROI or within 1 Mb of it on a parent's side
  the call reads, so nothing bears out its haplotype block there. The embryo is not called: it reads
  *Uninformative*, and its haplotype tracks show no risk state. Check that the phased genotypes hold the
  embryo and its parents at the ROI.
- **⚠ reference markers** — a child the calls rest on fails one of those three marker checks at the ROI, so its
  block may name the wrong homolog there: one the disease haplotype is read from (an affected sibling, say), or
  under X-linked recessive one whose X shows that the mother's other X, or the father's, is clear. No disease
  haplotype is resolved and no embryo is called at that indication: each reads *Uninformative*, and the page
  names the member and why. Read that member's phased markers at the ROI. Such a child, or another
  relative the disease haplotype is read from (an affected or tested grandparent, aunt or uncle, say), is not used where
  its own markers do not bear out its block: a flank of the ROI has too few markers for the haplotype it has there,
  or too many that disagree. With one known parent it is not used either where its block changes in the ROI or within
  250 kb of it, which may be a switch in that parent's phase. The page names it and why. The calls then rest on the blocks of the other members. Where
  they tell no disease haplotype, no embryo is called.
- **⚠ QC not counted** — no phasing QC was counted at the ROI, so nothing checks a call there and none
  is made; the tooltip says why.
- **⚠ recombination** — a haplotype change inside the ROI or within 250 kb of it; the call may not hold
  across the locus. The row *Disease haplotype* says so of a member it is read from.
- **⚠ phase corrected** — CoGA undid a phase switch in a parent's haplotypes inside or close to the ROI.
  Where the phase switched is known only roughly, so the call across the locus is less certain: review
  the ROI markers.
- **⚠ uninformative** — no call is made: no disease haplotype could be resolved, the embryo's
  haplotype does not cover the ROI, or the recorded statuses do not say that its homolog is free of the
  disease (below). Near a chromosome's end a crossover too close to it to be read
  leaves the end of the block grey, and a call there is uninformative too. With one known parent no end
  is left grey: review the ROI markers there.
- **⚠ sex unknown** — an X-linked recessive call depends on the embryo's sex, which is not recorded. The
  embryo then reads *Affected / at risk* or *Uninformative*, and the warning gives the call for a son and
  for a daughter. Record the sex and import the phased genotypes again to know which applies.

Under the embryos, the row *Disease haplotype* names it at each indication, with the members it was read from, their
status and their haplotypes: *M1 (recessive, the mother's side): MGF is not a carrier and has M2*. Below the table stands
the PGT pipeline's own reading of the affected parent's haplotypes, where its package held one. It is a second reading of
the same genotypes, not independent proof, and no call reads it.

### Causal variants and carrier tests

An administrator enters both in the indication's **Edit** on the family page:

- **Causal variants**, at most two: the chromosome, position, reference and alternate allele as in a VCF, the HGVS name
  and the parent who carries it, when known. Name a variant without a single position, such as a large deletion or a
  repeat expansion, in words alone. A variant on another chromosome than the region of interest is refused. One
  outside the region gets **⚠** here, on the report, at sign-out and in the signed version: the embryos are called at
  the region, so check the variant and the region.
- **Tested for** and **Report number** of each member with a carrier status: which of the variants was looked for, and
  the number of the report. A healthy child can have been tested for both.

The **Embryo results** table then shows:

- **Reads** (or **Reads 1** and **Reads 2**) beside an embryo's call: that embryo's reads at the variant, in the read
  viewer. **CoGA gives no genotype of an embryo at a causal variant**, and no call reads one: what you see in the reads
  is yours to judge. A variant named in words has no link.
- *Carrier tests*: the members whose test the calls rest on, each with the variant tested and the report. **⚠** marks
  what is not recorded yet. The calls stand, but the analysis cannot be signed out until it is entered. Where the
  affected relatives tell the haplotypes whatever the tests say, no test is asked for.
- *Causal variants*, or *not recorded*. Nothing waits for these.

An import takes the variants and tests of a package only where the indication holds none: it never puts its own over
what you entered. It removes what you entered only where the package gives a region on another chromosome or another
carrier status, or no longer lists the member. A warning says what it did not take, what it removed, and to check the
rest where the package gives another region.

**Combined** reads the indications only. Beside it, **Copy number** lists each embryo's gains and losses
of more than 10 Mb, called from its QDNAseq and WisecondorX segments, each by its ISCN code: an embryo that
is *Unaffected* can still have a trisomy. *None of more than 10 Mb called* does not mean normal
chromosomes: read the limits under the table, open the *shorter calls* (a trisomy may be cut into pieces),
and judge the embryo's tracks in its **genome view**. *No copy-number data* and *Could not be read* say
that nothing is known of them. The last column is for [your conclusion](#conclude-on-each-embryo).

**Review ROI markers →** shows the phased genotypes of every member across an indication's ROI, with
each child's Mendelian-error rate; with several indications, pick another at the top. Use it to re-check a surprising call. A single marker that disagrees with its
neighbours is noise, not a crossover. A clearly raised Mendelian-error rate points to a swap or a wrong
pedigree.

Under a recessive model relatives who were tested can tell a carrier partner's disease haplotype, so no affected
child is needed. What a relative who is not a carrier has is clear, and a tested carrier has the variant on exactly
one of its two haplotypes:

- **Whom to sequence**: a parent of each partner; a brother or sister who is not a carrier, or a healthy child of
  the couple who is not, may tell it too. Record on the indication each one's test: *not a carrier*, or *carrier* of
  type *proven* or *obligate*, the partners' own too. *Reported*, *inferred* and *unaffected* count for nothing.
- **A parent of a partner who is a carrier** tells the haplotype only where the partner's other parent was tested and
  is not a carrier.
- **Before you rely on the calls**, check in each relative's report that the partner's own variant was tested, and
  not found or found as recorded. CoGA cannot see a wrong status or two samples exchanged: it then takes the healthy
  haplotype for the disease haplotype.
- **A note that the statuses and the haplotypes contradict each other** names the members who cannot all be right. No
  embryo is called: check their statuses, tests and samples.
- **One partner's haplotype told, the other's not**: every embryo stays *Uninformative*. A line beside the badge
  says what the one side tells: *Not affected, carrier status unknown* or *Carrier or affected*. It is no call, and
  **Combined** does not read it. The tooltip of **⚠ uninformative** says what would tell the other side.

A parent recorded as affected changes what an embryo's homologs mean:

- **Recessive, an affected parent**: both of that parent's homologs carry the disease. An embryo
  that is called reads *Affected / at risk* or *Carrier*, never *Unaffected*.
- **X-linked recessive, an affected father** (or one recorded as a carrier): his X tells nothing about
  the mother's. Without an affected relative on her side, every embryo reads *Uninformative* until the
  indication records her as *not a carrier*. With only an affected daughter, see below.
- **X-linked recessive, an affected mother**: her affected son tells one of her disease haplotypes. An
  embryo that has her other X reads *Uninformative*, unless a relative who is not a carrier clears that X
  (see below).

Under a dominant model that is not X-linked, a healthy grandparent can stand in for an affected one who cannot be
sequenced. What the healthy one has is clear, so the affected parent's other haplotype carries the disease:

- **Whom to sequence**: the healthy parent of the embryos' affected parent. Record that one as *not a carrier*, with
  the test; *unaffected* is not enough.
- **What to record of the other grandparent**: *affected*, or *carrier* of type *obligate*. Without it the variant may be
  new in the embryos' parent, on either haplotype, and every embryo stays *Uninformative*. The tooltip of
  **⚠ uninformative** says what is missing.
- **The embryos' other parent**: with that one recorded as affected or as a carrier too, no embryo is called, since it
  may have the disease from either.
- **Before you rely on the calls**, check both records and the healthy grandparent's report. CoGA cannot see a wrong
  status or two samples exchanged: it then takes the healthy haplotype for the disease haplotype.

Under a dominant model, X-linked or not, the pedigree must tell which parent the disease comes from:

- **An affected child or cousin recorded with one parent**: the disease may come from the parent who is not
  recorded. Where that leaves open which parent of the embryos it comes from, every embryo reads
  *Uninformative*. Record the missing parent (and, where that is one of the embryos' parents, import the
  phased genotypes again), or on the indication that the embryos' other parent is *not a carrier*, if so.
- **Embryos with one recorded parent**: that parent's affected children may have the disease from the other
  one. Record the known parent as *affected* or an *obligate carrier*, if so.
- **Related parents**: both may have the disease haplotype. An embryo that has it reads *Affected / at
  risk*, and every other one *Uninformative* until the other parent is recorded as *not a carrier*;
  *unaffected* is not enough. Under X-linked recessive, with related parents, no daughter is called clear or
  a carrier until the father is recorded as *affected* or *unaffected*, unless his X is itself read as a
  disease haplotype. Record that the parents are related as their **Couple context** (see
  [Family members](#family-members)), or by their common ancestor.

Under X-linked recessive an affected female may be a carrier with symptoms:

- **The mother's disease haplotype read from affected females only**, as from the daughter of an affected
  father: an embryo that has the mother's other X, not the one they share with her, reads *Uninformative*.
  An affected male relative of hers in the phased file tells which X it is. So does recording the father
  of an affected daughter as *unaffected*, if he is. Where the mother is recorded as *not a carrier*, her
  other X is free of the disease, and beside an affected father both of hers are.
- **An affected son and daughter, the father's status not recorded**: no daughter is called until he is
  recorded as *affected* or *unaffected*. Where the embryos have no father recorded, any affected daughter
  of the mother counts so, whoever is recorded as her father, and so does an affected man who may be the
  embryos' father, such as the recorded father of another child of hers.
- **An affected man or a carrier in the father's family, his own status not recorded**, such as his brother
  or his mother: they may have the same X, so no daughter is called clear or a carrier until he is recorded
  as *affected* or *unaffected*.
- **An affected daughter of the mother beside an affected son**: when she has the mother's other X, or is not
  in the phased file, an embryo with that X reads *Uninformative*. Record her father's status, the mother's
  if she is *unaffected* or *not a carrier*, and add the daughter to the phased file.
- **A daughter of the couple who is a carrier and has the mother's other X**, beside an affected son: an
  embryo with that X reads *Uninformative*, unless the father is recorded as *affected* or a *carrier*. While
  his status is not recorded, no daughter is called clear or a carrier either. The mother recorded as
  *unaffected*, if she is, then brings the sons' calls back. A son recorded as a carrier who has that X holds it
  back whatever is recorded of his parents, but for a mother who is *not a carrier*.
- **The mother's own mother or sister, affected or a carrier, who has the mother's other X and not the son's**:
  an embryo with that X reads *Uninformative*, whatever is recorded of the embryos' father, until the mother is
  recorded as *unaffected* or, for a sister, their father as *unaffected* or *not a carrier*, if they are. For
  a full sister or a half-sister by the same mother, add the mother's own mother to the phased file; for that
  half-sister, record her father and the mother's too. For a half-sister by the same father, record her own
  mother and the mother's, and have that father or the mother's own mother in the phased file. Without them
  CoGA cannot tell that she lacks the son's X, and she changes nothing.
- **An affected daughter of the father recorded without a mother, beside an affected son**: an embryo with
  the mother's other X reads *Uninformative*. Record her own mother, or the father as *affected* or a
  *carrier*, or the embryos' mother as *unaffected*, if so.
- **A relative who is not a carrier and has the mother's other X**, such as a brother of the embryos', clears
  that X, also where the mother is affected. Record *not a carrier* only where the family's variant was looked
  for in him and not found. *Unaffected* is not enough: he may still become ill. Daughters held back because the
  father's status is not recorded stay *Uninformative* until it is. The mother recorded as *not a carrier* clears
  it too.
- **Only a daughter of the couple affected, and her X from her father not seen**: no daughter is called,
  also where he is recorded as *unaffected* or *not a carrier*. An embryo with the same two X's as she has
  may be affected too. Where the embryos have no father recorded, it is so for any daughter of the mother.
- **Only a daughter of the father affected, recorded without a mother**: she may be the couple's, so no
  embryo is called, also where the embryos' mother is recorded as *not a carrier*. Record the daughter's own
  mother.

An affected relative whose sex is not recorded leaves every embryo of an X-linked recessive disorder
*Uninformative*: record it and import the phased genotypes again. Record it for a carrier too: one
without a recorded sex who has the mother's other X is read as one who may be a man, with that X as
his only one.

In a single-parent (donor) family the donor lane stays grey, and a recessive call is uninformative
because the donor side is unknown; a line may say what the known parent's side tells (above). Under X-linked recessive, state on the indication what is known of the
donor (**Egg or sperm donor**):

- **Egg donor: not a carrier**: with an affected father the sons read *Unaffected* and the daughters
  *Carrier*; without it no embryo is called. A son's call then rests on his recorded sex and on this
  statement (**⚠ donor's statement**): no marker shows his X.
- **Sperm donor: unaffected**: beside an affected son a daughter's call rests on her maternal X. Without it
  none is called where the mother also has an affected daughter, or a carrier daughter with her other X, where
  an affected man may be the embryos' father, or where another affected member or a carrier is not of the mother's family.

State it only when you know it of this donor. CoGA does not read an egg donor's where the embryos' mother
is among the members, nor a sperm donor's where their father is: record that parent's status instead.

### Conclude on each embryo

In the last column, **Conclusion (analyst)**, click **Conclude** (or **Change**) and choose a genetic result at each
indication and a result for the chromosomes. CoGA proposes nothing. Your conclusion stands beside its calls and never
changes them.

- **The genetic result** can be the same as CoGA's call or more cautious; the list offers no other. An embryo called
  *Affected / at risk* can only stay so or become *Inconclusive* (results, but no diagnosis) or *No result* (such as a
  failed amplification). Where CoGA made no call you may conclude one, but none that contradicts the line beside the
  badge (*Not affected, carrier status unknown* or *Carrier or affected*). An embryo in which CoGA sees a disease
  haplotype while the other parent's side is open has no such line, but it is a carrier or affected: the list offers
  neither *Unaffected* nor *Not affected, carrier status unknown*, unless the family's members contradict each other
  or that side's markers do not bear the haplotype out. For a dominant disorder, and for a son in an
  X-linked recessive one, the list names no carrier: with the disease haplotype such an embryo is at risk.
- **The chromosomes**: *No abnormality seen*, *Abnormal*, *Not assessable*, *Suggestive of mosaicism, low range*
  (below 50% of the cells) or *high range* (from 50%), or *Not part of this request*. *No abnormality seen* means that
  you saw no gain or loss of more than 10 Mb on the tracks, within the limits under the table. It does not mean normal
  chromosomes, and a biopsy is not the whole embryo.
- **The note** says why. It is needed where your result differs from CoGA's or CoGA made no call, for what you saw of
  the chromosomes, and for *No abnormality seen* while CoGA lists a large gain or loss or did not read them all.

**⚠ made of an earlier result** means that CoGA reads the embryo otherwise since: conclude again. New embryos of a
later cycle leave your earlier conclusions standing, unless they change how CoGA reads an earlier embryo. A save is
refused when a colleague changed the conclusion, or CoGA's results changed, while your dialog was open.

The live report shows the conclusions, and the signed version opens its embryo results with them, naming who concluded
and who signed. One made of an earlier result is told there beside CoGA's call, not as the embryo's conclusion. The
sign-out first lists every conclusion the record will hold, then asks a reason for each embryo without a conclusion, each
one concluded on an earlier result, and each one concluded where CoGA made no call.

[Haplotype segregation reference (colours, inference rules, embryo calls)](/docs/reference/haplotype-segregation "further-reading")
