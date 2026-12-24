Tables are for finding candidates; viewers are for checking them in their genomic context. From the
family page:

- **Genome view** — chromosomes 1–22, X and Y with their variants and tracks. The mitochondrion,
  too small to see there, is in the chromosome view (chrM) and on the **mtDNA analysis** page.
- **Chromosome view** — one chromosome with coverage, segments, APCAD, haplotypes and variant tracks.
  Clicking the ROI on the family page opens it here with 1 Mb on each side.
- **Circos plot** — genome-wide structural relationships at a glance, drawn on chromosomes 1–22, X and
  Y of the family's assembly. For an assembly it cannot draw, the page says why and draws nothing.
- **IGV viewer** — the reads at a locus, on the genome of the family's assembly. For an assembly it
  has no genome for, the page says so and opens none, rather than another assembly's genome. A sample
  sequenced short-read and then long-read shows a track of each, named with its analysis. In a family
  of several analyses every track names its analysis. A recorded alignment whose file is gone shows no
  track: CoGA never shows another analysis's reads in its place. Opened with **Reads** beside an embryo's
  call, it shows that embryo's reads alone; **Show every member** adds the others.

In the genome view and the chromosome view each indication's ROI is shaded across the tracks, and a
button per indication at the top, with its name and its ROI, takes you there. The haplotype tracks mark
each indication's risk haplotype on its ROI's chromosome, as the PGT analysis of the family page found it; a
track's border shows the worst of its states, an indication without a region or a model counting as
uninformative, as on the family page. While the PGT analysis loads, or if it could not be read, the tracks
show no risk state.

The **IGV** and **View** links on a variant row or card, and the **Genome** and **Circos** buttons above
the structural-variant table, open in a new browser tab, so your filtered list stays as it was.

### The small-variant track

In the chromosome view each small variant is drawn by its class, with a legend on the track:

| Mark | Meaning |
| --- | --- |
| Red diamond | ClinVar pathogenic or likely pathogenic, whatever the impact |
| Orange diamond | ClinVar conflicting, with a pathogenic or likely pathogenic classification among them, whatever the impact |
| Green dot | ClinVar benign or likely benign |
| Orange dot | HIGH impact |
| Yellow dot | MODERATE impact |
| Grey dot | LOW or MODIFIER impact, or none |

Any other variant with a conflicting or uncertain ClinVar record is drawn by its impact. ClinVar is the
classification in the ClinVar release CoGA loads, never the annotation's: a variant ClinVar reclassified
after the pipeline annotated it is drawn by its newer classification, and a variant that release does
not hold is drawn by its impact. The dots differ by colour only: hover a mark for its impact, ClinVar
status and parental origin. A review tag draws a ring in the tag's colour around the mark; the mark
itself does not change.

In a window of 250 kb or less the track draws every variant of the sample. In a wider window it draws
only the variants that are ClinVar pathogenic or likely pathogenic, or of HIGH or MODERATE impact on a
transcript unless ClinVar calls every allele of them benign or likely benign; its head says so. Zoom in to 250 kb or less to see
the others, such as a review-tagged variant of LOW impact. The small-variant list is not affected.

When the sample shown has a parent in the family, the track has three rows: variants inherited from the
father (top), from the mother (bottom), and of unknown origin (middle: homozygous, de novo or
ambiguous). The origin comes from the parents' genotypes when both are there, otherwise from the phased
genotype. Without a parent in the family there is one row.

### The gene track

The chromosome view draws each gene as its preferred transcript (MANE Select, else the Ensembl canonical one, else the longest):
exons as blocks, introns as a line with chevrons pointing the way the gene is transcribed (› on the +
strand, ‹ on the − strand). Hover a gene for its strand, its transcript and its panels, and, over an
exon or an intron, its number in the transcript (*Exon 3 / 12*), counted from the transcript's start.

> **Viewers show only what was imported.** A coverage, segment, APCAD or haplotype track appears when
> that data was loaded for the sample, so an empty track usually means the layer is missing, not that
> the viewer failed. When a view holds too many variants to draw, the track says so: zoom in or filter.

Coverage is drawn as one track per CNV caller, on the axis of what the track holds:

- The callers' log2 ratios share the log2-ratio axis, with the gain and loss colours and the caller's
  segments. Hover a segment for the values its caller gives (for WisecondorX its z-score).
- A conventional NIPT's maternal plasma (**ccnv**) has an axis of its own (±0.3): a fetal trisomy raises
  the plasma by only about +0.08 at a 12 % fetal fraction, which the gain and loss colours would never
  show. Each segment takes the colour of ccnv's call: gain, loss, or purple where ccnv calls it
  discordant with the fetal fraction (a maternal or mosaic event, say). The dashed lines are where a
  fetal trisomy (above) and monosomy (below) lie at the plasma's fetal fraction, on chromosomes 1–22
  and X. The track's header gives that fetal fraction (ccnv's effective one), the fetal sex and the
  sex-chromosome call; hover it for every estimate, and a segment for ccnv's values: its call, z-score,
  bins, expected ratio, implied fetal fraction, discordance and origin.
- Read depth is drawn on a depth axis from 0, without those colours or segments. This covers a coverage
  BED declared as read depth, and a HiFiCNV depth file without autosomal depth: that file gives no
  baseline to take a ratio against, so its depths are kept as read (the track's header says so).
- A coverage BED says what it holds when it is loaded. One that does not is drawn on its own range
  without an axis, and its header warns that it is read as neither depth nor a log2 ratio.

In a PGT family, judge each embryo's aneuploidy and large (>10 Mb) structural variants yourself, on its
segment, copy-number (coverage) and APCAD tracks. CoGA shows the tracks and lists the gains and losses
it calls from the QDNAseq segments among the structural variants, and those of more than 10 Mb beside each
embryo's calls in the family page's **Embryo results**, but gives no aneuploidy or mosaicism verdict:
record there what you conclude (**Conclude**).

For an aneuploidy, tick **Parental origin (aneuploidy)** under *Tracks* in the genome and chromosome
views. It is offered for an embryo whose PGT pipeline run wrote its segregation table, and is
off until you tick it. It draws the embryo's sites as the pipeline's own plots do, in two panels:
**Mother heterozygous** (the pipeline's group 2: the mother heterozygous, the father homozygous) and
**Father heterozygous** (group 3). Each site is at the embryo's allele fraction, from 0 to 1, coloured by
the other parent's homozygous allele: amber for the reference (2B, 3B), the heterozygous parent's
colour for the alternate (2A, 3A). The genome view draws every chromosome side by side, so an aneuploid
one stands out against the others; the chromosome view draws the region in view. Read each panel against
its guide lines:

| On a parent's panel | Reading |
| --- | --- |
| bands at 0, ½ and 1 | one of that parent's homologs (disomy) |
| only ⅓ and ⅔, nothing at 0 or 1 | both of that parent's homologs (heterodisomy) |
| 0, ⅓, ⅔ and 1 | two copies of one of its homologs (isodisomy), or, in a trisomy, the panel of the parent who gave one copy of three |

Read the result against the centromere on the chromosome view's ideogram:

- heterodisomy at the centromere points to an error in meiosis I;
- isodisomy at the centromere, turning to heterodisomy past a crossover, points to meiosis II;
- isodisomy along the whole chromosome points to a mitotic error, usually as a mosaic, where the bands
  sit between those of a disomy and a trisomy.

The APCAD track shows which parent gave the extra copy of an isodisomic trisomy. The pipeline keeps only
sites the embryo was read deeply at, so a trisomic chromosome has many more sites than the others, and a
monosomy almost none. CoGA draws the sites and makes no call from them.

The PGT haplotype track is explained under [Haplotype segregation](#haplotype-segregation).

### The structural-variant tracks

The genome and chromosome views draw every SV that the structural-variant list shows, in one of six
rows:

| Row | SVs drawn there |
| --- | --- |
| DEL | Deletions of any subtype (`DEL:ME`), and CNVs that remove a copy |
| DUP | Duplications of any subtype (`DUP:TANDEM`), and CNVs that add a copy |
| INV | Inversions |
| INS | Insertions of any subtype (`INS:ME`) |
| BND | Breakends and translocations (`TRA`) |
| Other | Any other type, and CNVs that change no copy number, in grey |

A CNV is placed by the copy number stored for the sample's call, as the SV ranking scores it: a male
has one copy of chrX and chrY outside the pseudo-autosomal regions, and a CNV without a stored copy
number counts as a loss. Hover an SV for its type as the caller wrote it, a CNV's copy-number change,
and the call's copy number (`CN`). The Circos plot draws each SV the same way, from the calls of the
whole family.
