# Haplotype segregation analysis — reference

The **Haplotypes** track (chromosome view and genome overview) is CoGA's tool for preimplantation
genetic testing (PGT). It traces the four parental haplotypes through the family, finds the haplotype
that carries the disease allele, and derives for each embryo whether it inherited it. It also shows the
raw markers, so you can catch the recombinations and artifacts that would make a call unsafe.

How to open and read the track: [user guide](/docs), section *Haplotype segregation (PGT)*. This page holds the rules.

**What it is for: PGT for a monogenic disorder.** An embryo's call is derived from the family's haplotypes and
pedigree. CoGA does not test an embryo for the family's variant itself: *Unaffected* means that the embryo did not
inherit a disease haplotype, not that the variant was looked for. Where an embryo's alignment was imported, you can
look at its reads at the variant: **Reads** beside its call opens them ([below](#causal-variants-and-carrier-tests)).
An embryo is sequenced at a low depth: few reads, or none with the variant, do not show that it is free of it. Outside
CoGA's intended purpose are:

- a request for aneuploidy screening, or for a translocation or another structural rearrangement,
  without a monogenic disorder;
- a disorder of the mitochondrial DNA. CoGA gives no result for one in an embryo.

---

## Everything coloured is derived

Nothing on the track is typed in. The founder colours, the relatives' colours, the disease haplotype
and each embryo's call are **computed** from the phased genotypes and the pedigree. Your inputs are:

- the **pedigree**: roles, parentage and sex;
- the family's **indications**, one per disorder tested for and at most five, which an administrator sets on the
  family page, each with its own **Edit** and **Remove** (an import or a PED upload sets them too). The family's only
  indication starts from the members' own statuses; one added beside another starts with every member unknown, and
  none then takes the members' own statuses. Indication 1 keeps the statuses it has, which may be the members' own:
  adding a second lists them, and the save waits until you confirm that they are those of its disorder. A save is made
  from the indications as the page read them: when another save or an import changed them since, it is refused, and
  the page asks you to reload it and make the change again. Each change of the indications, by a save, an import or a
  PED upload, is on the family's audit trail, and an import removes an indication its package does not name, with a
  warning. A member removed from the family is no longer listed. A label left blank is the region's gene, and a label
  that is the region's gene follows the region when you change it. Each indication has:
  - the **affected and carrier status** of the members for the indication's disorder, which can differ from the
    statuses in the *Family members* table: a member the indication does not list is unknown for it;
  - the **inheritance model**. CoGA assumes none: without one, or with one the haplotypes do not trace
    (mitochondrial), no disease haplotype is marked and no embryo is called;
  - under X-linked recessive inheritance, what is known of an **egg or sperm donor**: nothing stated, *Egg donor: not
    a carrier* or *Sperm donor: unaffected* (see [A donor without the disease](#a-donor-without-the-disease));
  - its [**causal variants** and the **carrier tests** of its members](#causal-variants-and-carrier-tests);
- the **region of interest (ROI)** of the indication: the disease locus. The embryo calls on the family page and the
  risk lane need an ROI; without one the embryos are not called and no risk lane is drawn. The risk lane is read at
  the ROI only: no other region stands in for the locus.

---

## The two layers

- **Haplotype blocks** — the cleaned, colour-coded inheritance blocks. Each member shows two lanes, one per homolog; a
  block changes colour at each recombination. This is the layer you read.
- **Raw marker dots** — one dot per informative imputed marker, with no smoothing. This is the layer you check: it
  shows isolated phasing switches, noise at block edges, and the exact marker where a crossover happens. The
  chromosome view draws them in a window of 5 Mb or less, such as the ROI with 1 Mb on each side; over a wider window
  they would hide the blocks, and the track's head says to zoom in.

Use the dots to confirm that a breakpoint is real before you trust an embryo call.

**How the blocks are read.** At each site where it can be read, an embryo's genotype names the homolog it inherited
from a parent; genotyping and imputation noise makes some sites name the other one. So the blocks are not read site by
site: each parent's side is read as the one run of homologs that disagrees with the fewest sites, a switch counting as
100 of them. A switch lies at the first site read on the other homolog, and a stray site, or a short run of them,
neither moves a switch nor makes one. A short stretch on the other homolog (up to about 200 sites) stays inside the
block around it; near the ROI the markers are checked against the block (see [Markers near the ROI off the
block](#markers-near-the-roi-off-the-block)). A crossover within about 100 sites of a chromosome's end (or of the end
of a stretch of chrX) has too few sites past it to be read as a switch. Where at least 6 more of the sites from the
end on name the other homolog than the block's, the block leaves that end unread (grey): an embryo call that reads it
is *Uninformative*, never read on the wrong homolog. A crossover closer to the end than that is not seen; an ROI past
it has few markers on that flank, which **⚠ phasing QC** names when they are fewer than six.

With one known parent the embryos' blocks are read as a relative's: they switch only where 50 markers over 500 kb name
the other homolog, and no end is left unread (see [Known limitations](#known-limitations)).

### Phase switches in a parent

A switch error in a parent's statistical phasing swaps that parent's two haplotypes from one site on.
Every embryo then seems to cross over at the same place on that parent's side. CoGA reads a phase
switch in the parent when the couple's children switch together within 2 Mb — all of three children,
or all but one of four or more — and their other switches make that unlikely by chance. It then swaps
that parent's haplotypes back from there. The spurious crossovers disappear, and a child that did not
switch there turns out to have crossed over there. The swap applies to every child, so no embryo's call
changes. A child sampled twice (two samples linked as the same individual) counts once. The raw dots
follow the corrected phase too; the genotypes in their tooltip stay as called.
CoGA looks for phase switches on the autosomes only: on chrX a parent's phase switch is not undone, and
every embryo still seems to cross over there.

Two switch errors close together swap a parent's haplotypes over a short stretch, too short for an
embryo's block to switch there: each block reads through it, and the embryo's dots there show the other
haplotype. Where as many embryos' blocks read through the same stretch as a phase switch needs, CoGA
swaps that parent's haplotypes back over it, with a correction at each end. The blocks stay as they are,
and the dots then agree with them.

The parent's track marks each correction with a solid line and a small triangle in the warning colour;
hovering it says how many children switched and where. When a correction lies inside or close to the
ROI, or up to 2 Mb after it (the phase may have switched that much before the children's switches show
it), every embryo shows **⚠ phase corrected**. The switch point is known only roughly, so the call
across the locus is less certain, and an embryo's own crossover there may not show. Review the ROI
markers.

### The blocks on chrX

Outside the pseudo-autosomal regions (PARs) a man has one X. The blocks read him by the rule the phasing
QC uses (see [At an X-linked locus](#phasing-qc-at-the-roi)): his call of one allele, or of the same
allele twice, is that one allele; a call of two different alleles is not read.

- A son's X is his mother's. His blocks show the homolog he inherited from her, read where she is
  heterozygous, and none of his father's, who gave him a Y.
- A daughter receives her father's one X and one of her mother's two. Her paternal lane is her father's
  X, the same in every daughter, so it never changes. Her maternal homolog is read where her father's
  allele is known.
- A member whose sex is not recorded is read as having two copies, as on the autosomes.

Each block lies in PAR1, in the X between the PARs, or in PAR2, so a haplotype read in a PAR is not
carried over the X. CoGA takes the PAR bounds from the family's assembly (GRCh38, GRCh37 or
T2T-CHM13v2.0); on an assembly whose PAR bounds it does not have, every member is read as having two
copies.

The blocks are made when the phased genotypes are imported, with the sexes recorded then. Record every
member's sex before the import. After recording or correcting a sex, import the phased genotypes again,
or the blocks on chrX keep the sexes they were made with.

---

## The colours

| Legend | Colour | Meaning |
| --- | --- | --- |
| **P1**, **P2** | dark and light blue-violet | the father's two homologs |
| **M1**, **M2** | dark and light green | the mother's two homologs |
| **Untransmitted** | grey | a relative's homolog that was not passed down to the family, or one CoGA could not place |

Which homolog is P1 and which P2 is arbitrary (it comes from the phasing). What matters: the same
physical haplotype keeps its colour across the whole family, so you can follow it from a grandparent to
an embryo.

**The risk lane.** The lane of the disease haplotype is marked by an edge in the risk colour along its
top and its bottom. In the chromosome view the lane is also tinted in that colour behind its band; the
band keeps its homolog's colour, so its origin stays readable.

| Edges | Legend | Meaning |
| --- | --- | --- |
| Solid, red | Affected | the affected haplotype for a dominant or an X-linked model |
| Dashed, orange | Carrier | a recessive carrier haplotype: an affected member carries two, a carrier one. An affected parent's two homologs are both such haplotypes |

On the genome overview and in the chromosome view each indication's risk lane appears only on its
ROI's chromosome: which homolog carries the disease allele is known only at the ROI. The legend shows
the risk colours of every indication with a region.

---

## How relatives are coloured

Trio phasing anchors only the **nuclear family**: the father, the mother and their children or
embryos. Relatives (grandparents, aunts, uncles, cousins) are not part of that phasing, and their roles
do not say which side of the family they are on (a paternal grandmother is stored as a mother). So CoGA
recolours every relative from the raw phased genotypes:

1. It starts from the nuclear family, already coloured.
2. It walks the pedigree from parent to child and matches each relative's two homologs against the
   member they connect to (identity by descent). The shared homolog takes that member's colour; the
   other homolog is grey.

A paternal grandmother therefore gets one coloured homolog (the one she shares with the father) and one
grey. That shows which paternal haplotype carries a dominant allele.

An aunt or uncle has one homolog from each grandparent. CoGA reads each from the grandparent it came from, so both can
be coloured when both grandparents are in the phased file. With one grandparent in the file, nothing shows which
homolog came from the other one: it may be the one the parent carries. That lane is grey, and the aunt or uncle does
not help find a dominant disease haplotype (see [Finding the disease haplotype](#finding-the-disease-haplotype)). The
same holds of a child of an aunt and the father's brother: each of its parents has to be read. On chrX outside the PARs
an uncle has only his mother's X, so the grandmother alone is enough; and the father's sister is read from the father's
mother alone, whose X is the only one the father has.

The matching follows recombinations: a haplotype keeps its colour but can move to the other lane at a crossover. A
member CoGA cannot place with confidence is shown entirely grey, never in the wrong colour.

### Relatives of unknown degree

A PGT index is often known only to be on the mother's or the father's side. Link it as **Related to** that parent (the
dotted arc in the pedigree). CoGA then tests it one chromosome at a time over the whole genome. If it shares one of the
parent's haplotypes along nearly every chromosome, it is that parent's own parent or child, and it is coloured along
the genome as a parent or child is.

A more distant relative (a sibling, an aunt, a cousin) shares a haplotype with the parent only in stretches. On imputed
low-pass genotypes such a stretch cannot be found marker by marker: it looks too much like what unrelated people share
by chance. So CoGA reads such a relative at the ROI only, as PGT-M reads a distant reference: from the informative
markers on both sides of the ROI of each indication that records a status for the relative.

- When the 3 Mb on each side both show the relative carrying the same one of the parent's haplotypes,
  that haplotype is coloured on the relative across the ROI and those 3 Mb. The relative's other
  haplotype and the rest of the chromosome stay grey.
- When either side does not show it clearly (no haplotype shared, both shared, a crossover near the
  ROI, or too few informative markers), the relative stays grey.
- When it is read at more than one ROI, a lane two readings colour differently stays grey.
- A changed ROI, or a change in the members an indication records, is read again.

A relative linked this way to another member than one of the parents (an aunt, a grandmother) may be the parent's own
brother or sister. The haplotype it does not share with that member may then be the parent's, and the relative does not
help find a dominant disease haplotype.

A grey index does not help find the disease haplotype. To have it coloured, record how it is related through members
that have data, if they are in the family. An aunt or uncle of the embryos needs both grandparents in the phased file
for that; with one of them or none, link the aunt or uncle as **Related to** the parent, and not under the grandparent.

### Single-parent (donor) families

CoGA supports embryos with one known parent (a single woman, or a couple using a donor gamete) when the disorder runs
in the known parent's family. The known parent's two homologs are the founders, named by their order in the phased
file. Each child has the known parent's homolog on that parent's lane, as in a couple's family, and the donor lane is
grey. The marker checks at the ROI read the known parent's side. A donor is not a member of the family. An X-linked
recessive indication states what is known of [the donor](#a-donor-without-the-disease).

### Relatives on chrX

Outside the PARs a man has one X, which he passes to his daughters and never to his sons. CoGA colours the relatives on
chrX by the sexes recorded in the pedigree, one stretch at a time: in PAR1 and PAR2 as on an autosome, and between the
PARs as follows.

- A man's one X takes the colour of the homolog he carries of the woman he connects to, on his one
  band. The mother's father carries her paternal X whole; a woman's son carries her two X's in turn,
  switching at her crossovers.
- A woman connected to a man (his mother, or his daughter) carries his X on one lane, which takes his
  colour; her other lane is grey.
- Two women are matched as on the autosomes.
- Nothing passes from a man to his son: the father's father, and a son reached only through his
  father, stay grey between the PARs.

CoGA reads a man's share from the markers where the woman is heterozygous: his allele names the X it
lies on. The X's he is read to carry must agree with nearly all of them, as only a real parent and
child do.

In a donor family the embryos are coloured the same way: a known mother's son carries her X's in turn;
a known father's daughter carries his X; his son, whose X is the donor's, stays grey.

A member whose sex is not recorded is matched as having two copies. The colours follow the sexes recorded now (on the
genome overview, once its background refresh has run). chrY and the mitochondrion are not coloured, nor is chrX of an
assembly whose PAR bounds CoGA does not have; it has those of GRCh38, GRCh37 and T2T-CHM13v2.0.

---

## Finding the disease haplotype

| Model | How CoGA finds it | Needs |
| --- | --- | --- |
| Dominant, X-linked dominant | The one haplotype that every affected member and obligate carrier shares at the ROI. | At least 2 people, each affected or an obligate carrier, with a haplotype read at the ROI. Dominant: an affected grandparent who was not sequenced may be the second (below). |
| Recessive | On each parent's side, the haplotype shared by the affected members at the ROI. Of an affected parent, both homologs. Without an affected member, the one haplotype of a carrier partner that the relatives who were tested leave ([Relatives who were tested](#relatives-who-were-tested)). | At least 1 affected member, or two partners tested as carriers and a tested relative of each. |
| X-linked recessive | On each parent's side: of a father recorded as affected or as a carrier, his X; else the haplotype shared by the affected males whose X is of that side; where no affected male has one, the haplotype the affected females share. | At least 1 affected member, or a father recorded as a carrier, and the sex of each affected member. |

Two samples linked as the same individual are one person: they count once, and a status or a sex recorded for one of
them holds for both. The one that is in the phased file is read.

In the dominant models, only members recorded as **not a carrier** remove a false candidate. An unaffected member whose
carrier status is unknown is not used. Nor is an affected member or obligate carrier with a lane at the ROI that
nothing tells of, such as an aunt recorded under one grandparent in the file ([how to use
her](#relatives-of-unknown-degree)), or a child whose block there was not read on one side: the disease haplotype may
be on that lane.

**Dominant, an affected grandparent who was not sequenced.** The variant may be new in the embryos' affected parent, on
either haplotype. Where nobody else with the disease is read, the healthy grandparent tells which (the owner's decision
of 2026-12-23): **what that one has is clear, and the parent's other haplotype carries the disease.** It takes the
healthy one tested as *not a carrier* (*unaffected* is not enough), with a haplotype read all over the ROI and borne
out by the markers, and the other one recorded as *affected* or an *obligate carrier*. Without that record, or with the
embryos' other parent recorded as affected or as a carrier too, every embryo stays *Uninformative*. A healthy brother
or sister cannot replace the grandparent, and an X-linked dominant disorder is not read so. Check both records: CoGA
cannot see a wrong status or two samples exchanged, and then takes the healthy haplotype for the disease haplotype.

**Dominant, a member recorded with one parent.** An affected child or cousin recorded with one parent may have the
disease from the parent the pedigree does not name, and that one may be the embryos' other parent or a relative of
theirs. Where all the affected members and obligate carriers may have it from there, no disease haplotype is found and
no embryo is called (the owner's decision of 2026-12-23). Example: an affected child of the couple and an affected
child recorded with the mother alone share a haplotype of hers, but the second child may be the father's too, and have
his. The calls come back once:

- the missing parent is recorded. One who is no member of the couple's families needs no data; where it is one
  of the embryos' parents, import the phased genotypes again; or
- the indication records the embryos' other parent, here the father, as *not a carrier*; or
- it records the parent they share, here the mother, as *affected* or an *obligate carrier*.

Where the embryos themselves have one parent recorded, that parent's affected children may be the other one's too, also
when a partner is recorded as their other parent: the embryos may be his as well. The calls come back once the known
parent is recorded as *affected* or an *obligate carrier*. Recording the embryos' other parent helps only with that
parent in the phased file, the phased genotypes imported again, and the affected children's own other parent recorded
or the embryos' other parent recorded as *not a carrier*.

**An affected parent** passes on the disease with either homolog under a recessive model, so CoGA takes both as disease
haplotypes: an embryo with either one and the other parent's disease haplotype reads *Affected / at risk*, and one with
either one alone *Carrier*, never *Unaffected* (the owner's decision of 2026-12-22). CoGA knows the couple by the
pedigree and reads their status from the indication, so record it there: **under a recessive model a parent not
recorded as affected is read as unaffected.**

**X-linked recessive, each parent apart.** An affected father's X says nothing of the mother's two, and an affected man
on the mother's side nothing of his. So the father's X is read from him, and the mother's disease haplotype from her
own affected relatives (the owner's decision of 2026-12-22). When the family has an affected male too, or the father is
recorded as a *carrier*, affected females are not read on the father's side, nor on the mother's when she is recorded
as *not a carrier*. Otherwise a daughter who is the only affected member is read on both sides, whatever her parents'
statuses. In a pseudo-autosomal region an affected male has two copies, and either may carry the disease: with one read
on both sides, no disease haplotype is found.

A disease haplotype is found on a side only where this leads to exactly one, or to an affected parent's two. With none
on any side the model is **uninformative**: no risk lane is drawn and every embryo reads *Uninformative*. With one on
one side, some embryos may still (see [A side the statuses leave open](#a-side-the-statuses-leave-open)). The model is
uninformative too where a child the haplotype is read from fails one of the embryos' marker checks at the ROI: its
block there may name the wrong homolog. So it is where that child or another relative is not used, as its markers do
not bear out its block (or, with one known parent, as that changes near the ROI), and nobody else tells the disease
haplotype (see [Markers of a member the disease haplotype is read
from](#markers-of-a-member-the-disease-haplotype-is-read-from)).

The row *Disease haplotype* of the **Embryo results** table, signed too, names that of each indication (P1, P2, M1 or
M2) with the members it was read from, their status, their haplotypes and any recombination in or near the ROI, or
says that none was resolved.

### Relatives who were tested

A couple found by carrier screening often has no affected child. Under a recessive model CoGA can then read
each partner's disease haplotype from relatives who were tested, by one rule (the owner's decision of
2026-12-23): **what a relative tested as not a carrier has is clear, and a tested carrier has the variant on
exactly one of its two haplotypes.** Example: the mother is a proven carrier, and her father, MGF, is not a
carrier and has M2. Her disease haplotype is then M1.

- The relatives are the partners' parents, brothers and sisters, and a healthy child of the couple. No embryo is one.
- Record each on the indication as *not a carrier*, or as a *carrier* of type *proven* or *obligate*: the partner too,
  unless an affected relative tells that side. *Reported*, *inferred*, no type and *unaffected* count for nothing.
- A grandparent who is a carrier tells the haplotype only where the other grandparent was tested and is not a
  carrier. Otherwise the partner may have the variant from either.
- A carrier brother, sister or child tells nothing alone: CoGA only checks them against what the others tell.
- A relative counts where its haplotype is read all over the ROI and its markers bear it out ([Markers of a member
  the disease haplotype is read from](#markers-of-a-member-the-disease-haplotype-is-read-from)).

Where the statuses and the haplotypes cannot all be right, no embryo is called, and a note above the table names the
members read on that side, each with its status and its haplotype:

- none of the partner's haplotypes is left, or none the partner's parents can have given, as where neither is a carrier;
- a parent or a child of an affected member is recorded as not a carrier;
- an affected relative has both haplotypes of a partner who is not affected, or another one than the disease haplotype;
- a tested carrier has two of the disease haplotypes, or none and, by the pedigree, nobody else to have the variant
  from (a cousin may have it from a parent outside the family).

**CoGA cannot see that a status is wrong, that a relative was tested for another variant than the partner's, or that
two samples were exchanged**, unless two members contradict each other. It then takes the healthy haplotype for the
disease haplotype, for every embryo. Check each relative's report before you rely on the calls.

**Only one partner's haplotype told.** Every embryo stays *Uninformative*. Beside the badge of one that passes the
marker checks on that side a line says *Not affected, carrier status unknown* where it has that partner's haplotype
without the disease, and *Carrier or affected* where it has the disease haplotype. The line is no call, and **Combined**
does not read it. The tooltip of **⚠ uninformative** says whom to sequence and test to tell the other side.

### Causal variants and carrier tests

An indication names the family's **causal variants**, at most two: place and alleles as in a VCF, the HGVS name and the
parent who carries it; one without a single position, in words alone. One on another chromosome than the ROI is refused.
One outside the ROI has **⚠** wherever the PGT results show it, and none entered reads *not recorded*. **CoGA gives no genotype of an
embryo at them**, and no call reads them: **Reads** beside an embryo's call opens its reads at one with a position.

The row *Carrier tests* of the **Embryo results** table lists the members whose test the haplotypes rest on: recorded
as not a carrier or as a proven carrier, and without whose test the haplotypes would not be told, or another's would
put them in doubt. It lists nobody where the affected relatives tell them whatever the tests say. The calls are shown
at once. The sign-out waits until the indication holds, for each member listed, the report's number and which variant
was tested. An import never puts its own over what the indication holds.

### The PGT pipeline's own reading

The PGT pipeline also works out which haplotype of the affected parent is the affected one. Where its
package holds that reading, the family page gives it under the **Embryo results** table: the pipeline's
sentence, and how many sites each haplotype shares with the index's affected and normal haplotypes. A run
with a sibling as its index gives no such table. The signed version holds the same text.

Use it to check CoGA's disease haplotype, and mind three things:

- it reads the same phased genotypes, so its agreement is not independent proof;
- its names (H1 and H2) are the pipeline's own. CoGA does not match them to P1, P2, M1 and M2, and does not
  compare the two readings for you;
- no call reads it, and a difference does not hold the sign-out back.

---

## The embryo call (at the ROI)

For each embryo, CoGA compares the haplotypes it carries at each indication's ROI with that indication's disease
haplotype(s). The calls appear in the **Embryo results** table on the family page: a row per embryo, a column per
indication (its label and the model applied) with the embryo's call there as a badge, **Combined**, the embryo's calls
read together (see [The combined call](#the-combined-call)), its **Copy number** (see [Each embryo's copy
number](#each-embryos-copy-number)) and your own **Conclusion**. The live report shows the same table. The server works
out the calls from the stored haplotype blocks over an ROI and 1 Mb on each side, with that indication's model and statuses.
The haplotype tracks show the same answer: the disease haplotype(s) the server found at each indication's ROI, and
each member's state there, an embryo's call or what the disease haplotype says of a parent or another relative. A
track's border shows the worst of a member's states, as **Combined** reads an embryo's calls, and its name gives the
state at each indication. An indication called nowhere (no ROI, or no model the haplotypes trace) counts as
uninformative on the border, as in **Combined**. While the PGT analysis loads, if it could not be read, or if it read
other haplotype blocks than the tracks draw, the tracks show no risk state and say why, nor for an embryo the analysis
leaves uninformative because its QC at the ROI was not counted: they never show a call the family page does not give.
After a change to the family, the server reads a relative of unknown degree again in the background: until it has, the
family page says that the calls may still change and asks for them again by itself, the tracks show no risk state, and
the analysis cannot be signed out; a track drawn in the meantime asks you to reload the page. **Sign out report**
freezes the same calls into the signed version, each with:

- the haplotypes it carries at the ROI;
- its warnings;
- its QC at the ROI over the same window (the informative sites, the Mendelian error rate and the
  markers on each flank that the ROI marker review shows), and that QC's verdict against the thresholds
  (see [Phasing QC at the ROI](#phasing-qc-at-the-roi));
- the haplotype file it was read from.

| Badge | Meaning |
| --- | --- |
| **Affected / at risk** | Carries the disease haplotype as the model requires: the dominant haplotype, both recessive haplotypes, or the X-linked combination for its sex. |
| **Carrier** | Recessive: carries one of the two carrier haplotypes, and its other homolog, seen across the ROI, is not the other one. X-linked, female: carries it on one side. |
| **Unaffected** | Carries none of the disease haplotypes, and its own haplotype is seen across the ROI (but for an egg donor's son: [What a call rests on](#what-a-call-rests-on)). |
| **Uninformative** | No call is made: the disease haplotype could not be resolved, the embryo's own haplotype does not cover the ROI, it has a homolog that may carry the disease ([A side the statuses leave open](#a-side-the-statuses-leave-open)), or a check of its markers there holds the call back or could not be made ([Phasing QC at the ROI](#phasing-qc-at-the-roi)). |

### What a call rests on

A call that the embryo carries a disease haplotype needs only that haplotype, seen anywhere in the ROI.
A call that it does not needs the embryo's own haplotype: *Unaffected*, and the clear side of a
*Carrier* call, need a homolog from that parent seen at every position of the ROI. Only the parent
sides a disease haplotype was found on are needed, and those [the statuses leave
open](#a-side-the-statuses-leave-open). So in a single-parent family a dominant call, once the disease
haplotype is found, does not need the
donor side, while a recessive one does and is not made. On chrX outside the PARs a male is called on
his one X, from his mother.

One embryo is called with nothing of it seen at the ROI: the son of an egg donor whom an X-linked
recessive indication states is not a carrier. No haplotype shows his X. He reads *Unaffected* on that
statement, once any haplotype of his was read, with the warning **⚠ donor's statement** (see [A donor
without the disease](#a-donor-without-the-disease)). Only an affected daughter of the father whose own
mother is not recorded leaves him *Uninformative* ([below](#a-side-the-statuses-leave-open)).

#### A side the statuses leave open

A homolog other than the disease haplotype is taken as free of the disease only where the family tells
it. Where it does not, an embryo that would be called clear on that homolog reads *Uninformative*, and
the ⚠ warning says why:

- **Dominant, related parents.** Where the pedigree relates the embryos' parents, one disease haplotype may
  have come down to both. An embryo with the disease haplotype that was found reads *Affected / at risk*, and
  every other one *Uninformative*, until the indication records the other parent as *not a carrier*;
  *unaffected* is not enough, as a carrier of a dominant disorder may be without symptoms (the owner's
  decision of 2026-12-23). See [Related parents](#related-parents).
- **Recessive, one parent's disease haplotype not found.** No embryo is called ([Relatives who were
  tested](#relatives-who-were-tested) says what a line may tell).
- **X-linked recessive, the mother's not found.** She may carry the disease on either X. So with an
  affected father and no affected relative of hers, no embryo is called until the indication records her
  as *not a carrier* (the owner's decision of 2026-12-22). A carrier status that is not recorded counts
  as open too, and so does a mother who is not among the members, unless the indication states that the
  egg donor is not a carrier (see [A donor without the disease](#a-donor-without-the-disease)). Once she
  is recorded as not a carrier, a son of an affected father reads *Unaffected* and a daughter *Carrier*.
- **X-linked recessive, an affected mother.** An affected son tells one of her disease haplotypes. Her
  other X may carry the disease too, or she may be a carrier with symptoms. An embryo with the son's X
  reads *Affected / at risk* (a daughter with a healthy X from her father *Carrier*), and one with her
  other X *Uninformative* (the owner's decision of 2026-12-22).
- **X-linked recessive, the mother's read from affected females only.** An affected female may have the
  disease on both X's, or be a carrier with symptoms through one of them. So the X she shares with the
  mother need not be the one with the disease. An embryo with that X keeps its call, and one with the
  mother's other X reads *Uninformative* (for the daughter of an affected father, the owner's decision
  of 2026-12-22). It is called once an affected male shows the mother's disease haplotype, or she is
  recorded as *not a carrier*. A daughter of the couple shows it too when her father is recorded as
  *unaffected* or *not a carrier*. An affected daughter of the mother may still hold it back (below).
- **X-linked recessive, the father's status not recorded.** Beside an affected son, an affected daughter
  suggests that her father is affected too. No daughter is called until he is recorded as *affected* or
  *unaffected*; sons are (the owner's decision of 2026-12-22). The same goes for any other affected
  female, who may have his X too, but for those of the mother's family: everyone the recorded relations
  join to her other than through her children with him, unless they join her to him as well. A child of
  hers without another father recorded counts as his. Where the embryos have no father recorded, so does
  every child of hers, whoever is recorded as its father: an affected daughter may then have the X of the
  embryos' father, and no daughter is called until he is recorded, or the indication states that the sperm
  donor is unaffected (the owner's decision of 2026-12-22). An affected man who may be the embryos' father
  holds the daughters' calls back the same way: one recorded with their mother as a parent of another
  child, or a member with the role *father* whom no recorded relation joins to her.
- **X-linked recessive, the disease in the father's family, his own status not recorded.** An affected man
  or a carrier who is not of the mother's family, such as the father's brother or his mother, may have the
  same X as he has. No daughter who is not already at risk is called until his status is recorded; sons are
  (the owner's decision of 2026-12-23). It does not go for his father or a son of his, who never have his X
  outside the pseudo-autosomal regions, for a carrier daughter of the mother, unless she shows the mother's
  other X (below), or for a member whose haplotypes at the ROI show another X than his.
- **X-linked recessive, related parents, the father's status not recorded.** He may have the X the mother has
  the disease on. Unless his X is itself read as a disease haplotype, no daughter is called who is not
  already at risk, until he is recorded as *affected* or *unaffected*; sons are (the owner's decision of
  2026-12-23). See [Related parents](#related-parents).
- **X-linked recessive, only females affected, and a daughter's X from her father not seen.** An embryo
  with the same two X's as an affected daughter of the couple (of the mother, where the embryos have no
  father recorded) may be affected too. Where the X she has from her father is not seen at the ROI, no
  daughter is called, also where the father is recorded as *unaffected* or *not a carrier*, or the sperm
  donor is stated to be unaffected.
- **X-linked recessive, only a daughter of the father affected, and her X from her mother not seen.** Where
  the pedigree names no other woman as her mother, she may be the couple's, and an embryo with the same two
  X's as she has may be affected too. No embryo is called, sons included, also where the embryos' mother is
  recorded as *not a carrier* or the egg donor is stated not to be one, until the daughter's own mother is
  recorded, or the father is recorded as *affected* or a *carrier* (the owner's decision of 2026-12-23). A
  daughter recorded as the couple's is to be in the phased file, with her X from her mother read at the ROI.
  Beside another affected daughter whose X of the mother's was seen, an embryo with that X keeps its call,
  and one with the mother's other X is not called, unless that other daughter is the couple's, the father is
  recorded as *unaffected* or *not a carrier*, and the embryos' mother as *unaffected* alone.
- **X-linked recessive, an affected daughter of the mother beside an affected male**, or beside a daughter of
  the couple who shows the mother's disease haplotype. She may have the disease on the mother's other X, not
  the one they have: the mother may have it on both, and an affected daughter may be a carrier with symptoms.
  Whether an embryo with that other X is called depends on what was
  seen of the daughter:
  - She shows the mother's other X. The embryo reads *Uninformative*, unless the daughter's own father is
    recorded as *affected* or a *carrier*, or his status is not recorded and the mother is recorded as
    *unaffected* (the owner's decision of 2026-12-23).
  - Neither X of the mother's was seen in her, as when she is not in the phased file. The embryo reads
    *Uninformative* until she is, or her father is recorded as *affected* or a *carrier*, or the mother as
    *unaffected* (the owner's decision of 2026-12-23).

  An affected daughter recorded with the mother alone may be the embryos' father's or another man's: CoGA
  takes the reading that holds the call back.
- **X-linked recessive, another member with the disease and the mother's other X**, beside the same members.
  An embryo with that X reads *Uninformative* (the owner's decisions of 2026-12-23):
  - for **a daughter of the couple recorded as a carrier** who shows it: she has the disease from one of her
    parents. Her father recorded as *affected* or a *carrier* explains it. Where his status is not recorded, she
    may have it from him too, so no daughter is called clear or a carrier; where the mother is then recorded as
    *unaffected*, only the daughters are held back. A carrier daughter who is not in the phased file changes
    nothing;
  - for **the mother's own mother or sister, affected or a carrier**, who has it and not the disease
    haplotype: she may have the disease on it, or on an X of her own. The mother recorded as *unaffected*
    settles it. So does, for a sister, their father recorded as *unaffected* or *not a carrier*;
  - for **an affected daughter of the father recorded without a mother**, whose X from her mother is not seen:
    she may be the couple's. Record her own mother, or the father as *affected* or a *carrier*, or the embryos'
    mother as *unaffected*.

  The mother recorded as *not a carrier* settles each of these for her own X, but for the father's daughter
  where no male is affected (above). Daughters held back because the father's status is not recorded stay
  *Uninformative* until it is. CoGA also takes the reading that holds the call back for:
  - any other woman among the mother's relatives who is affected or a carrier, and a man among them recorded as a
    carrier, like her mother and her sister. An affected man's X is compared with the son's instead. Where the
    pedigree joins such a relative to the father too, and he is recorded as *unaffected* or *not a carrier*, one
    who shows the mother's other X counts whatever their second X is. The mother recorded as *unaffected* then
    settles it for her own mother and sister alone. A relative CoGA reads against the father's family alone does
    not count (see [Known limitations](#known-limitations));
  - a son of the mother recorded as a carrier who shows it. A man has no X of his father's, so nothing recorded
    of his father explains him, nor does an *unaffected* mother. Nor does she for any other man recorded as a
    carrier who has it, such as her brother: it is his only X. A carrier who shows it, whose sex is not
    recorded and whom no parent-child link names as a mother, is read as one who may be such a man: record the
    sex and import the phased genotypes again;
  - a carrier daughter of the mother by another man who shows it, by that man's status;
  - the father's affected daughter where she is not in the phased file;
  - a sister of the mother's whom the pedigree joins to the father too and whose own father is recorded as
    *unaffected* or *not a carrier*, where the haplotypes show that the mother's other X is not his: he shows
    the disease haplotype himself, or the sisters' mother shows that X and not the disease haplotype. His
    status then settles nothing.

  A relative of the mother's counts otherwise only where the phased file tells that they do not have the disease
  haplotype over the whole ROI. Where it cannot, as for a full sister when their mother is not in the file, the
  sister's other X may be the disease haplotype, and the embryos keep their calls: add the grandparents to the file.
  For a half-sister by the same mother, record her father and the mother's too. Sisters have their father's one X in
  common. So where their mother shows the disease haplotype, the mother's other X is his, and a sister without the
  disease haplotype has it, also where he is not in the file or not recorded. So has a half-sister recorded with the
  same father and with another woman as her mother, also where she is not in the file herself: record that father
  for both.
- **X-linked recessive, what clears the mother's other X.** The mother recorded as *not a carrier* does, but not
  beside an affected daughter of the father recorded without a mother where no male is affected (above). A
  relative recorded as *not a carrier* who has that X does too, such as a brother of the embryos', also where the
  mother is affected (the owner's decision of 2026-12-23). Record it only where the family's variant was looked
  for in the relative and not found. *Unaffected* is not enough: he may still become ill. CoGA asks to see that X
  over the whole ROI, and the disease haplotype in no sample of that relative. An embryo recorded so does not
  count. The relative clears the mother's X alone: where the father's status is not recorded and holds the
  daughters back, they stay *Uninformative* until it is.
- **X-linked recessive, a side that cannot be told**: the affected relatives read there share no single
  haplotype, or no member shows an affected father's X at the ROI (where he has no block it is read from
  his daughters), or in a pseudo-autosomal region two homologs of his are shown.
- **X-linked recessive, an affected relative without a recorded sex.** A son and a daughter tell different
  things of a disease haplotype, so none is found and no embryo is called. Record the sex and import the
  phased genotypes again.

**X-linked recessive, a daughter.** An unaffected father's X is taken as not at risk: an unaffected man
does not carry a fully penetrant X-linked recessive disorder, so a daughter inherits a healthy X from
him. So is the X of a father recorded as *not a carrier*, and of one without a recorded status, unless
an affected member or a carrier may have it, an affected man may be him, or the parents are
[related](#related-parents). A father recorded as a *carrier* has the disease on his one X and is read as an
affected one.

With his X not at risk, a daughter's call rests on her maternal X: *Carrier* with the mother's
risk haplotype, *Unaffected* with the mother's other X seen across the ROI. This is the owner's
confirmed rule for a fully penetrant X-linked recessive disorder (2026-10-14).

The exception is a family with an affected daughter and no affected male. CoGA then takes her father's
X as a disease haplotype too, whatever his status, so an embryo with the same two X's as she has reads
*Affected / at risk*, unless his X explains her disease: he is recorded as a *carrier*, and the mother as
*not a carrier*.

**X-linked recessive, an affected female relative of a parent recorded as clear.** Where no male and no
daughter of the couple is affected, the haplotype she shares with that parent is still taken as the
disease haplotype. So an embryo with it reads *Affected / at risk* or *Carrier*, also when the parent is
recorded as *unaffected* or *not a carrier* (the owner's decision of 2026-12-22). A daughter with such a
haplotype of her father's reads *Carrier* once her mother is recorded as *not a carrier*, and
*Uninformative* until then: her mother's X may carry the disease too.

**Males in the pseudo-autosomal regions.** In PAR1 and PAR2 a male has two copies: his mother's, and
his father's from the father's X or Y. There he is called like any other embryo, on both lanes, so a
paternal risk haplotype at a PAR locus (for example SHOX in PAR1) is seen. At an ROI that crosses a PAR
boundary, and on an assembly whose PAR bounds CoGA does not have, a male is called as having two
copies: a call that then needs his father's side reads *Uninformative* where that side has no data.

If, on a side the call needs, the embryo has no block at the ROI, a block over only part of it, a grey
lane, or a homolog the phasing has not confirmed, it reads *Uninformative*.

**X-linked recessive, sex not recorded.** With the mother's risk haplotype a son is affected and a
daughter a carrier. So an embryo whose sex is not recorded is called both ways. If the two calls agree,
that is the call. If they differ, CoGA assumes neither sex: the embryo reads *Affected / at risk* when
either call is, and *Uninformative* otherwise. Record the embryo's sex and import the phased genotypes
again to know which applies.

These warnings can sit next to the badge:

- **⚠ phasing QC** — the embryo's phasing QC at the ROI does not meet its thresholds (see [Phasing QC
  at the ROI](#phasing-qc-at-the-roi)). Its tooltip names each measure, its value and its threshold.
- **⚠ both homologs** — the embryo's markers at the ROI mix both of a parent's homologs, so it is not
  called (see [Markers that mix both of a parent's homologs](#markers-that-mix-both-of-a-parents-homologs)).
  Its tooltip gives the share of markers off one homolog and the threshold.
- **⚠ markers off block** — the embryo's markers near the ROI disagree with its block there, so it is
  not called (see [Markers near the ROI off the block](#markers-near-the-roi-off-the-block)). Its
  tooltip gives the share of markers off the block and the threshold.
- **⚠ no markers** — the embryo has no marker at the ROI or its flanks on a side the call reads, so it
  is not called (see [A side without a marker](#a-side-without-a-marker)).
- **⚠ QC not counted** — no phasing QC was counted at the ROI (the embryo is not recorded as a child of
  the couple, or the ROI and its flanks hold more sites than the marker review reads). Nothing checks a
  call there, so none is made.
- **⚠ recombination** — a haplotype block boundary lies inside the ROI or within 250 kb of it. The
  embryo's haplotype may change across the locus; use the markers to see where the breakpoint falls.
- **⚠ phase corrected** — a parent's phase switch was undone inside or close to the ROI (see [Phase
  switches in a parent](#phase-switches-in-a-parent)). Its tooltip says how many children switched and
  where.
- **⚠ reference markers** — a member the disease haplotype is read from, or one whose X shows that the mother's
  other X, or the father's, is clear, fails a marker check at the ROI, so no disease haplotype is resolved and
  no embryo is called at that indication (see [Markers of a member the disease haplotype is read
  from](#markers-of-a-member-the-disease-haplotype-is-read-from)). Its tooltip names the member and the check,
  with the share of its markers off where there is one.
- **⚠ donor's statement** — the call of an egg donor's son rests on his recorded sex and on what the
  indication states of the donor: no haplotype or marker shows his X (see [A donor without the
  disease](#a-donor-without-the-disease)).
- **⚠ uninformative** — no call is made. Its tooltip says why: no disease haplotype could be resolved
  at the ROI, or only one parent's for a recessive disorder, the statuses leave the embryo's homolog
  open (see [A side the statuses leave open](#a-side-the-statuses-leave-open)), the embryo's own
  haplotype does not cover it, or the haplotype blocks are outdated (see
  [What the family needs](#what-the-family-needs)).
- **⚠ sex unknown** — an X-linked recessive call depends on the embryo's sex, which is not recorded. Its
  tooltip gives the call for a son and for a daughter.

An indication without an ROI, or one at which no haplotype blocks were read, calls no embryo: its
cell reads *not called*, and the tooltip says why. A family without an indication calls none, and the
card says so; its embryos' copy number is still shown.

If the embryo calls cannot be loaded, the **Embryo results** card says so and shows no table: the
calls and their warnings are then unknown, not absent.

#### Related parents

CoGA takes the embryos' parents as related when the pedigree says so in one of three ways:

- they have a recorded ancestor in common, such as the grandmother of two cousins;
- a **Related to** link joins one of them, or a blood relative of theirs, to the other or a blood relative
  of the other's. Two members linked as partners cannot have this link: use the context of their couple;
- the context of their couple says *consanguineous* or *related* (as in *related, first cousins*), and does
  not deny it (*unrelated*, *no known consanguinity*). Give it as **Couple context** in a member's details
  (press **Edit members**, then click the name), or in the family intake or the package. The couple is then
  drawn with a double line.

A man has none of his father's X. So for a locus on the X outside the PARs a line of descent that passes
from a man to his son does not count: parents related only through the father's father count as related on the autosomes alone.
Siblings recorded with their father alone may have their mother in common too, and with her an X. A child of
both families, such as that of his brother and her sister, does not make the two related.

Parents who are related but not recorded so are called as unrelated ones: check the parents' pair in the
Sample QC, which flags two parents who look related.

### A donor without the disease

A donor is not a member of the family, so no member's status says that a donor is free of the disease.
Under X-linked recessive inheritance the indication can state it: *Egg donor: not a carrier* or *Sperm
donor: unaffected*, under **Egg or sperm donor** in the indication's editor (`clear_donor` in a
package). CoGA then reads the parent the embryos have no record of as recorded so (the owner's decision
of 2026-12-22):

- **Egg donor: not a carrier.** Neither of her X's has the disease. Without the statement no embryo is
  called: either X may have it. With it and an affected father a son reads *Unaffected* and a daughter
  *Carrier*. A son's one X is the donor's, and no haplotype or marker of the family shows it: his call
  rests on the statement and on his recorded sex. It says so (**⚠ donor's statement**). Check his sex in
  the Sample QC. It has **⚠ phasing QC** too, as he has no informative site outside the pseudo-autosomal
  regions. Where the ROI lies within 1 Mb of one, his sites there are counted and that warning may be
  absent: they say nothing of the donor's X.
- **Sperm donor: unaffected.** His X does not have the disease, so a daughter's call rests on her maternal X.
  Without the statement a sperm donor is read as a father without a recorded status: his X is taken as not at
  risk, unless a member suggests that it is. The statement matters beside an affected daughter of the mother, a
  carrier daughter of hers who shows her other X, an affected man who may be the embryos' father, or another
  affected member or a carrier who is not of the mother's family: no daughter is called without it. Where the
  mother's daughter is the only one affected, no daughter is called with it either: her X from her own father
  cannot be compared with the donor's.

State it only when the laboratory knows it of this donor. Three rules hold:

- It is read only where the embryos have no parent recorded on that side. With the mother or the father
  among the members, that parent's own status counts, and the page says that the statement is not read.
- It holds for every embryo of the indication, as the indication's other statuses do.
- Only X-linked recessive inheritance takes it. A recessive call needs the disease haplotype of both
  parents, so a donor who has none leaves it *Uninformative*, as a partner recorded as *not a carrier*
  does. A dominant call does not need the donor's side.

Where the calls read the statement, the signer confirms it with the indication and the signed version
holds it. Each change of it is on the family's audit trail.

### The combined call

An embryo's calls at the family's indications are read together, and the worst wins:

1. **Affected / at risk** at any indication;
2. else **Uninformative**, or not called, at any indication;
3. else **Carrier** at any indication;
4. else **Unaffected** at every indication.

Beside the combined badge CoGA names the indications whose call it is (for *Unaffected*, how many of
the indications called it so: *2 of 2*). An embryo not called at any indication has no combined call.
An embryo not called at one indication and unaffected at the others reads *Uninformative*: a call
missing at one locus never reads as clear. The record freezes the combined calls with the calls they
were read from.

The combined call reads the indications only, as its column says. An embryo that is unaffected at every
indication can still have a trisomy: read its copy number too.

### Each embryo's copy number

The **Copy number** column lists each embryo's gains and losses of more than 10 Mb, as CoGA called them
from the embryo's QDNAseq and WisecondorX segments. No embryo call reads it, and CoGA gives no verdict on
the chromosomes: **genome view** opens the embryo's tracks, on which you judge them for your conclusion
(see *Conclude on each embryo* in the [user guide](/docs/user-guide/haplotype-segregation#conclude-on-each-embryo)).

| The column reads | What it means |
| --- | --- |
| *gain seq[GRCh38] (21)x3 QDNAseq* | a gain or loss by its ISCN code, with the callers that called it. Two callers' calls of one change count once; the tooltip gives each one's place, length and log2 ratio |
| *3 shorter calls* | how many other gains and losses were called; the link opens the embryo's calls on the structural-variant page. A trisomy that the caller cut into pieces of 10 Mb or less is among them |
| *None of more than 10 Mb called* | none was called within the limits under the table. It does not mean normal chromosomes |
| *chr22 not read by QDNAseq* | that caller's segments gave nothing to call on that chromosome |
| *No copy-number data* | no QDNAseq or WisecondorX segments of the embryo were imported |
| *Could not be read* | the calls could not be read, or are not those the import made, as after the family's structural variants were deleted. What the embryo has is unknown, and the live report is marked incomplete. Press **Retry**; if it keeps saying so, import the package again |

Under the table stand the limits the calls were made with: the bounds the import used, each with its QC
profile, and from about which share of the cells they call a mosaic gain or loss. CoGA calculates that
share from the bounds; noise in the data can move it. At the provisional bounds (log2 ±0.35) it is about
55% for a gain and 43% for a loss. A lower mosaic is not listed, and the tracks' standard colours do not
mark it: look for a segment beside 0. The validation is to set these bounds. Triploidy or a balanced
rearrangement cannot be recognised from these calls.

Every such call is listed, whatever its tag and however many families carry it; a sign-out freezes the list.
One on chromosome X or Y also makes the embryo's sex check in the Sample QC warn.

### Phasing QC at the ROI

Each called embryo's phasing QC is checked against three thresholds over the window the call reads: the
ROI and 1 Mb on each side. Counting there matters most when the ROI is the variant itself, as the PGT
pipeline gives it: no marker lies in an ROI that is a single variant, while a Mendelian error or a
missing allele nearby weakens the call. A call that does not meet a threshold gets **⚠ phasing QC**
beside its badge. The call itself is not changed or hidden, and sign-out is not held up: the warning
tells you to check the call in the ROI markers, and you decide. **Sign out report** freezes into the
signed version each embryo's verdict (met; did not meet, with each measure; or not counted) and the
thresholds in force.

| Measure, over the ROI and 1 Mb on each side | Threshold | Why this value |
| --- | --- | --- |
| **Informative sites**: sites where both parents and the embryo have a phased genotype (for a son on chrX outside the PARs: his mother and he) | at least 50 | With fewer, a single Mendelian error already puts the rate above 2%, so the rate cannot tell one genotyping error from a swap. With no error among 50 sites, a rate of 6% or more is ruled out with 95% confidence. |
| **Mendelian error rate**: the share of those sites whose genotype the embryo cannot have from these parents | at most 2% | Where CoGA's Sample QC starts to warn, and what the haplotype track marks. A higher rate at the locus points to a sample swap, a wrong pedigree, contamination, or a deletion or a uniparental segment there. |
| **Markers on each flank of the ROI, on each parent's side the call reads**: sites left of the ROI (below its start) and right of it (above its end) where the homolog inherited from that parent is read; the ROI's own sites count on neither flank | at least 6 on each flank | The ESHRE PGT Consortium's good practice recommendations for monogenic disorders (2020) ask for at least six informative SNPs on each side of the locus when the embryo is read from linked markers alone. Many markers on one flank do not make up for too few on the other. |

**These values are provisional.** The developers proposed them. The laboratory director and QA are to
confirm or change them before clinical use, and the validation is to test them. The laboratory is to
weigh one difference from the ESHRE recommendation: CoGA reads imputed low-pass genotypes, not
amplified loci. The window (1 Mb on each side) is the one the call reads; the owner chose it on
2026-10-30.

Only the parental sides the call reads are checked for markers: the side or sides a disease haplotype
was resolved on (both for a recessive disorder), and for a son on chrX outside the PARs his mother's. A
side the call does not read (the other parent's in a dominant family, a donor's) is not checked, so it
cannot raise a warning about evidence the call does not use. Without a resolved disease haplotype no
side is read, and only the informative sites and the Mendelian error rate are checked. The thresholds
are set in `backend/app/services/pgt_embryo_qc.py`; a change there changes what the family page warns
about and what a signed version freezes.

**At an X-linked locus.** On chrX outside the PARs a man has one X, and the QC counts read him so: his
call, written as one allele (`1`) or as the same allele twice (`1|1`), is that one allele.

- A son's X is his mother's, so he is counted against her alone. His informative sites are those where
  she and he have a genotype. A Mendelian error is an allele she does not carry, or a call of two
  different alleles, which a son cannot have on his one X (a sex mix-up or contamination). His father
  gives him a Y, so a father and son are neither informative nor an error.
- A daughter's paternal X is her father's one X, which tells none of his homologs apart, so it gives
  no marker on his side.
- A man's call of two different alleles is not read: at that site his daughters are not counted.
- A member whose sex is not recorded is read as having two copies, as on the autosomes: record the sex.
- On an assembly whose PAR bounds CoGA does not have, every member is read as having two copies.

The ROI markers shade an impossible transmission by the same rule.

### Markers that mix both of a parent's homologs

An embryo's haplotype blocks show one homolog of each parent wherever it is. Take an embryo that
carries both of one parent's homologs at the ROI, as in a trisomy of that chromosome from an error in
the first meiotic division. Its blocks are just as clean, showing one of the two, and it would be called
as not carrying the other, which it does carry. Its own markers show it. With one homolog of a parent
they agree with it at nearly every site, or with two either side of a crossover. With both, the
imputation, which reads every embryo as two copies, assigns the sites to either homolog, and they mix.

So each side's markers over the ROI and 1 Mb on each side get a **discordance**: the share of them off
the best reading of the window as one homolog, or two with one crossover between (so a crossover alone
does not raise it). Where it is **above 10%, over at least 20 markers, on a parent's side the call
reads**, the embryo is not called: it reads *Uninformative* with **⚠ both homologs**, whatever its
blocks say, and its haplotype tracks show no risk state. This is one of the QC measures that change a
call rather than warn beside it (the owner's decision of 2026-10-30): a call made from one homolog when
the embryo carries both could be a false *Unaffected*. Read the embryo's copy-number and APCAD tracks,
as for any aneuploidy. **Sign out report** freezes each side's discordance and the threshold.

It is a safety net under your aneuploidy review, not an aneuploidy detector:

- a trisomy with two copies of the same homolog (from an error in the second meiotic division near the
  centromere, or after fertilisation) leaves the markers in agreement;
- a trisomy of another chromosome is not looked at;
- a low-level mosaic may stay under the threshold.

The threshold is provisional, like the others. On a real PGT family's embryos, a chromosome with one
homolog of a parent stayed well under 10% wherever it had markers, while a chromosome carrying both of
the mother's homologs read above it nearly everywhere. The laboratory director and QA are to confirm
it.

### Markers near the ROI off the block

The blocks are read from all of an embryo's sites along the chromosome. Where noise misplaces a switch,
or a short stretch on the other homolog is read through, a block can name a homolog at the ROI that the
markers there do not. (A short stretch that enough of the embryos read through together is a swap in the
parent's phase, which CoGA swaps back first: see [Phase switches in a parent](#phase-switches-in-a-parent).) So each side's markers within 250 kb of the ROI are compared with the block over
each of them (a crossover the blocks show there does not count). In a family with one known parent, at least the
nearest 20 are compared: there an embryo's block changes only after 50 markers over 500 kb, and in a sparse file
a crossover or a switch in that parent's phase that it reads through shows only further out. On chrX only those on the
ROI's own side of a PAR's edge count then. A parent without a phased genotype there counts as not known. Where **more than 10% of them, over at
least 20 markers, on a parent's side the call reads**, are off the block, the embryo is not called: it
reads *Uninformative* with **⚠ markers off block**, and its haplotype tracks show no risk state (the
owner's decision of 2026-12-18). The call would otherwise read a homolog its own markers at the ROI do
not bear out. Read its phased markers at the ROI; markers that disagree near the ROI often come from a
noisy sample, so read its copy-number track too. **Sign out report** freezes each side's share and the
number of markers. The threshold is provisional, like the others.

### A side without a marker

The two checks above judge a side by its markers, so where it has none they rule nothing out. An embryo
**without a single marker over the ROI and 1 Mb on each side, on a parent's side the call reads**, is not
called: it reads *Uninformative* with **⚠ no markers**, and its haplotype tracks show no risk state. Its
block there may be right, but nothing at the ROI bears it out. Check that the phased genotypes hold the
embryo and its parents at the ROI. With markers, but fewer than the threshold, the call stands with
**⚠ phasing QC** beside it.

A father has one X on chrX outside the PARs, so no marker can tell which of his homologs a daughter
carries. There her informative sites, checked against his allele, count instead.

### Markers of a member the disease haplotype is read from

The disease haplotype is read from the blocks of the affected members, the carriers that count and those recorded
as not carriers (see [Finding the disease haplotype](#finding-the-disease-haplotype)). A child's block among
them can name the wrong homolog at the ROI just as an embryo's can, and then every call reads against the wrong
haplotype. So each child the haplotype is read from is held to the same three checks as the embryos: its markers
at the ROI mixing both of a parent's homologs, its markers near the ROI off its block, and a side without a
marker. Under a recessive model it is checked on the side where the haplotype is read from it. Under X-linked
recessive inheritance so is a child whose X from the mother shows that another X is clear ([A side the statuses
leave open](#a-side-the-statuses-leave-open)): the mother's other one, for a child who is not a carrier and has
it, or one affected or a carrier who has the disease haplotype instead; or the father's, while his status is not
recorded, for a carrier daughter who has the disease haplotype from her mother. Under a dominant model it is
checked on each side where it has a haplotype (the owner's decision of 2026-12-23): the disease haplotype is the
one homolog the affected members share, so a wrong block on either side can hide that they share another one.
Where a child fails any of them, no disease haplotype is resolved and no embryo is called at that indication:
every embryo reads *Uninformative* with **⚠ reference markers**, the page says which member and why above the
table, and the haplotype tracks draw no risk lane there. A parent's own blocks follow its phase and are not
checked this way. Read that member's phased markers at the ROI. **Sign out report** freezes the member, its QC
at the ROI and the checks it failed.

Such a child and every other relative the haplotype is read from, such as an affected grandparent, aunt or uncle,
or one recorded as not a carrier, must also bear out their own block (the owner's decision of 2026-12-23). A child
is read by its markers in the ROI marker review. Any other relative is read against the embryos' parent on its
side: where that parent is heterozygous, a homozygous relative shows which of the parent's homologs they share, and
one who is hardly ever homozygous has both. CoGA does not use the child or relative where

- a flank of the ROI has fewer than 6 markers for the haplotype it has at the ROI, as when its block changes in the
  ROI or very close to it, the parent on that side is not in the phased file, or the ROI lies near a chromosome's end;
- more than 10% of a flank's markers (those within 250 kb of the ROI, or the nearest 20) are off its block;
- the embryos have one known parent, and the block of the child or relative changes in the ROI or within 250 kb of
  it: that may be a switch in the parent's phase, which the embryos' blocks may not show.

A note above the table names the relative and the reason, and **Sign out report** freezes both. The disease haplotype
is then the one the blocks of the other members tell (a grandparent's status may count still). Where they tell none,
every embryo reads *Uninformative* with **⚠ reference markers**. Under X-linked recessive inheritance the mother's
other X then stays open, as a relative with the disease may have it there, unless one who is not a carrier has that X:
an embryo with it reads *Uninformative*, though the others tell the disease haplotype. The mother's own parents are
checked too where they tell which of her X's came from her father. These limits are provisional, like the embryos'.

With both of the embryos' parents known, a recombination beside the ROI does not by itself leave a relative out, as it
does not leave an embryo uncalled: at least 6 markers have to lie between the two. The row *Disease haplotype* then
says *⚠ recombination in or near the ROI* beside what the relative has, and where: [review the ROI markers](#review-roi-markers) to see that
the haplotype holds at the ROI. A grandparent gave the embryos' parent one haplotype whole: there the change is a
switch in that parent's phase.

---

## Review ROI markers

**Review ROI markers →** on the family page opens a members × markers grid of the raw phased genotypes
across an indication's ROI and 1 Mb on each side (the window its calls and their phasing QC read). The
markers outside the ROI are dimmed. With several indications, the others with a region are listed at
the top: pick one to review its markers. Where another indication's window overlaps this one, the page
says so: their phasing QC counts read some of the same markers. Zoom and pan to narrow or move the window. Where it holds more than 800
informative markers, the 800 nearest the ROI are drawn. Use it to re-check a surprising call against
the genotypes:

- see which markers drive the haplotype assignment, and how many are informative for the embryos;
- spot a single marker that disagrees with its neighbours: phasing or imputation noise, not a real
  recombination;
- see impossible transmissions (Mendelian errors), shaded darker orange.

The markers are computed only for the parents' own children (in a single-parent family, the known
parent's children). Relatives appear on the track but carry no marker dots.

Each member has a row per homolog. A call of one allele, such as a man's one X outside the PARs, shows
its allele once (on the father's first row; on anyone else's second, such as a son's maternal row) and
– on the other row. Where a man has one X, his call of the same allele twice is shown the same way, as
the QC reads it, and a son's Mendelian error follows [At an X-linked locus](#phasing-qc-at-the-roi).
Hovering the marker dots in the chromosome view shows each member's call by the same rule, its two
homologs side by side: a father's one X reads, for example, `A | –` and a son's `– | G`.

### Per-child checks

Per child, CoGA reports two numbers:

- **Informative sites** — the number of sites where the child and the parents all have a phased
  genotype. This counts every such site, not only the sites that tell the haplotypes apart. On chrX
  outside the PARs a son is counted against his mother alone (see [At an X-linked
  locus](#phasing-qc-at-the-roi)).
- **Mendelian error rate** — the share of those sites where the child's genotype cannot come from the
  parents. A clear rate points to a sample swap or a wrong pedigree: resolve it before trusting any
  call. (With one known parent, an error is a child that shares no allele with that parent.)

Both parents and the child heterozygous is consistent, only uninformative, and not an error. Each
embryo call's QC verdict reads these numbers and each parent side's flank markers over the window the
review opens on, against the thresholds of [Phasing QC at the ROI](#phasing-qc-at-the-roi).

In the chromosome view, a child's haplotype track names them after its name, for the window in view:
*N informative sites*, or *⚠ N Mendelian errors in M informative sites* when the rate is above 2%.
In a window wider than 5 Mb it reads *Phased markers: zoom in to 5 Mb or less*.

---

## What the family needs

- **Phased imputed genotypes** (GLIMPSE2) for the couple and the embryos, and for any relatives you
  want coloured.
- A **pedigree** with correct parentage, roles and sex, including the grandparents, who phase the
  parents and so anchor the disease haplotype. On chrX the blocks are made with the sexes recorded
  when the phased genotypes are imported (see [The blocks on chrX](#the-blocks-on-chrx)).
- **Blocks built for the pedigree as it is.** The haplotype blocks are built when the phased genotypes
  are imported, from the couple, the couple's children (with any of their samples linked as the same
  individual) and each member's sex as the pedigree then records them. If any of these changes
  afterwards, the blocks are outdated until the phased genotypes are imported again: the family page
  warns, every embryo reads *Uninformative*, the haplotype tracks of the genome overview and the
  chromosome view show *Outdated blocks: no risk state* and draw no risk haplotype, and a sign-out
  records why. A change of affected status does not outdate them, as the calls read it when they are
  made; nor does a member added who is not in the phased file.
- For a recessive disorder without an affected relative: of each partner **one parent in the phased file**, and both
  parents' carrier tests, or that one's alone where not a carrier ([Relatives who were tested](#relatives-who-were-tested)).
  For a dominant one with the affected parent alone sequenced: that parent's healthy parent, tested as not a carrier.
- The **affected and carrier status** of the members that define the disease haplotype, and of both
  parents: an affected parent, and under X-linked recessive inheritance a mother who is no carrier,
  change what an embryo's homolog means (see [Finding the disease
  haplotype](#finding-the-disease-haplotype)).
- The **inheritance model** and the **ROI**.

---

## Known limitations

- **Recessive single-parent families are uninformative at the ROI.** A recessive call needs both
  parental risk haplotypes, and the donor side is unknown. The known parent's risk haplotype is still
  coloured, and a line says what it tells of an embryo.
- **Recessive, relatives who were tested.** CoGA names the wrong haplotype where the partner's variant arose new on that
  of a parent who is not a carrier, or a test cannot show it, as a copy count with both copies on one chromosome.
- **An egg donor's son, X-linked recessive.** CoGA cannot check his call: it rests on his recorded sex
  and on the statement that the donor is not a carrier (see [A donor without the
  disease](#a-donor-without-the-disease)).
- **One known parent and a sparse phased file.** An embryo's block switches only after 50 markers over
  500 kb on the other homolog, and a chromosome's end is not left unread. So it can read through a crossover
  within about 700 kb of the ROI or near a chromosome's end, or through a switch in that parent's phase. Where its
  nearest 20 markers show this, the embryo is not called. It can still be missed, and the call then be wrong
  without a warning, mostly where fewer than 20 markers lie at the ROI and 1 Mb on each side. The check also
  leaves right calls *Uninformative*, the more so the sparser the file.
- **Children recorded with one parent of a couple.** CoGA colours such a child as a half-sibling of the embryos:
  its other homolog is grey. That this homolog may be the couple's counts under a dominant model (see [Finding
  the disease haplotype](#finding-the-disease-haplotype)) and, under X-linked recessive, for an affected
  daughter of either (see [A side the statuses leave open](#a-side-the-statuses-leave-open)). It does not count
  for a daughter recorded as a carrier with the father alone: an embryo with the mother's other X can then be
  called clear although she has the disease on it. Record both parents of a full sibling. One recorded as
  **Related to** a parent, and not as a child, is not covered: it is read as a relative of that parent alone.
- **Related parents.** One homolog of a common ancestor can have come down to both parents. A relative
  read from both sides who carries it is grey there. So is the X a relative shares with the mother where
  CoGA reads them against the father's family alone, as may be so for any relative of his who is one of
  hers too: where his mother is her aunt, for example that mother, his brother or sister, or his
  grandparent, aunt, uncle or cousin. CoGA does not see that X. It calls the embryos with it although
  that relative has the disease on it, and does not compare the X of an affected man among them with the
  son's. Under a recessive model CoGA reads each parent's side from the affected members and the relatives who were
  tested, whether the parents are related or not: record the status of both parents.
- **X-linked recessive, relatives who hold back no call.** Beside an affected son, an embryo with the mother's
  other X is called although one of these may have the disease on that X:
  - a second affected son of hers who is not in the phased file;
  - her affected father who is not in the phased file, where her mother is seen to have the son's X;
  - an affected sister of hers who has both of the mother's X's.

  Look at the pedigree yourself in such a family before you rely on the call.
- **Relatives stay grey on chrY and the mitochondrion**, and on chrX of an assembly whose PAR bounds
  CoGA does not have. The nuclear family keeps its colours there.
- **Very large regions.** On a very large region the marker dots are hidden and the track asks you to
  zoom in; the blocks still show. Coloured relative blocks may then end at the last site with evidence.
