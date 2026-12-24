- **ACMG class** — the five-tier variant classification: benign, likely benign, VUS, likely pathogenic,
  pathogenic.
- **ACMG SF** — the ACMG list of genes in which a secondary finding is reported (CoGA ships v3.3).
- **Affected versus carrier** — affected status describes the person, carrier status the genotype. They
  are recorded separately: an unaffected person can be a carrier.
- **Analyst / reader** — a member's level in a project. An analyst reads and changes the project's
  records, as far as their role allows; a reader only reads them. A superuser or an administrator has
  every right in every project.
- **APCAD** — *What the abbreviation stands for is to be filled in by the laboratory.* A sample's track
  of allele fractions at single-nucleotide sites. For an embryo, read from the PGT pipeline's VCF, each
  point is the share of the embryo's reads that carry the alternate allele (0 to 1) at a site where only
  one parent carries that allele, drawn in that parent's colour. Where the run wrote PCF segments, each
  parent's segments are drawn over the points. From HiFiCNV the track holds the folded minor allele
  fraction instead (0 to 0.5), with no parent of origin. The analyst judges an embryo's aneuploidy and
  large structural variants partly on this track; CoGA makes no call from it.
- **Assembly** — the reference genome build (for example GRCh38) a project uses, shown without a
  patch. The reference genome a family's data was aligned to (its FASTA) is among the family's
  annotation versions, as its *Reference assembly*.
- **cfDNA** — cell-free DNA. In NIPT: the DNA in maternal plasma, mostly maternal with a small fetal part.
- **ClinVar** — the public archive of variant–condition interpretations.
- **CNV / SV** — a copy-number variant is a deletion or duplication; a structural variant is any larger
  rearrangement, including CNVs, insertions, inversions and translocations.
- **Compound heterozygous** — two different variants in one gene, one on each copy (in trans).
- **De novo** — present in a child and absent in both parents. On a son's X or Y outside the
  pseudo-autosomal regions, only the mother (X) or the father (Y) passes that chromosome on.
- **Delivery** — a family folder a pipeline delivered for import, with its package file
  (`coga-package.json`), waiting on the **Package import** page for approval.
- **Embryo call** — CoGA's derived PGT result for an embryo at the ROI: affected / at risk, carrier,
  unaffected or uninformative.
- **EPD** — the hospital's electronic patient record. The clinical report is drafted and medically
  signed there, not in CoGA, and refers to one signed version of the analysis.
- **Fetal fraction (FF)** — the share of the cfDNA that comes from the fetus.
- **Fetus** — the member of a NIPT family that is the pregnancy's child (role `fetus`). It has no data
  of its own and is neither a proband nor an embryo; a multiple pregnancy has two or more.
- **gnomAD / TOPMed** — population allele-frequency references.
- **Haplotype, homolog** — a homolog is one of a person's two copies of a chromosome; a haplotype is the
  set of alleles on one homolog.
- **Heteroplasmy** — the fraction of mitochondrial genomes that carry a variant.
- **HI / TS** — ClinGen's dosage scores of a gene: the evidence that losing one copy
  (haploinsufficiency) or gaining one (triplosensitivity) causes disease.
- **HPO** — the Human Phenotype Ontology: a hierarchy of clinical phenotype terms, from general to
  specific.
- **IBD** — identity by descent: a stretch of DNA that two relatives inherited from the same ancestor.
- **IBS0** — the share of sites where two samples have opposite homozygous genotypes; near zero for a
  parent and child.
- **In-silico predictors** — CADD, REVEL, SpliceAI, SIFT, PolyPhen and AlphaMissense: scores that
  predict a variant's effect or splice impact.
- **Kinship (φ)** — a measure of relatedness: about 0.25 for parent and child or siblings, 0.125 for
  second-degree relatives (grandparent, half-sibling, aunt or uncle), 0.0625 for third-degree
  relatives (first cousin, great-grandparent).
- **LoF** — loss of function: a variant predicted to abolish the gene product (stop gained, frameshift,
  canonical splice site).
- **MANE Select / MANE Plus Clinical** — agreed reference transcripts for clinical reporting; **RefSeq
  Select** and **Ensembl Canonical** are each database's representative transcript.
- **Mendelian error** — a child's genotype that cannot come from its parents' genotypes; many of them
  point to a sample swap or a wrong pedigree.
- **Mendeliome** — CoGA's built-in panel of every gene that Monarch says causes a disease or is associated
  with one; the default scope of the variant pages when no gene panel was requested.
- **MNV** — multi-nucleotide variant: neighbouring bases changed together.
- **Monarch Initiative** — a knowledge graph that links genes, diseases and HPO phenotypes.
- **Multiple pregnancy** — a pregnancy whose NIPT package lists two or more fetuses. Its NIPT results
  carry a note: a fetal result may be present in one fetus or in more than one, and the analysis cannot
  tell which (not so for a monozygotic twin).
- **NeedLR** — the structural-variant annotation tool of the long-read pipeline; its annotations fill
  the *Needlr annotations* filters.
- **P / LP / B / LB** — pathogenic, likely pathogenic, benign, likely benign.
- **Paraphase** — a caller for genes in paralogous or duplicated regions.
- **PGT** — preimplantation genetic testing: testing embryos before transfer. CoGA does it for a
  monogenic disorder.
- **Phenotype similarity** — a score for how well two sets of HPO terms match, weighting rare, specific
  terms more heavily.
- **pLI / LOEUF** — gene constraint: how intolerant a gene is to loss of function (a high pLI or a low
  LOEUF means constrained).
- **popmax** — the highest allele frequency in any gnomAD sub-population.
- **Pregnancy ID** — the laboratory's ID of a pregnancy, which a NIPT package names (`pregnancy_id`).
  Each pregnancy's NIPT is an analysis of its own (*monogenic NIPT of pregnancy ZW1*); a monogenic and
  a conventional NIPT are one pregnancy only when they name the same pregnancy ID.
- **Priority score** — the Exomiser-style score that ranks candidates within a family; not a probability.
- **Recombination** — a crossover between the two homologs at meiosis; the haplotype an embryo carries
  changes at that point.
- **ROI** — region of interest: the gene or locus a family is about.
- **Role** — what an account may do, lowest first, each with every right of the ones before it:
  *viewer* (reads), *analyst* (also analyses), *supervisor* (also signs out), *superuser* (also every
  project, the configuration the analyses read and package import) and *admin* (the whole
  administration).
- **Same individual** — two samples of one person, each under its own sample ID (a parent sampled
  twice, or the plasmas of a woman's NIPTs). The pedigree draws them as one symbol, and Sample QC
  expects their genotypes identical, but never compares a maternal plasma. Two plasmas of one woman are
  one person, never one pregnancy.
- **Sign-out** — the analytical sign-off in CoGA, by a supervisor, a superuser or an administrator: it
  closes the analysis and freezes it into a signed version that can never change. The medical
  sign-off is given on the clinical report, in the EPD.
- **Sign-out queue** — the analyses submitted for sign-out in your projects: those that wait for a
  supervisor and those sent back with a reason.
- **STRchive** — the catalogue of disease-causing repeat loci whose thresholds the repeat page reads.
- **Trans / cis** — two variants on opposite homologs (trans) or on the same homolog (cis).
- **TRGT** — tandem-repeat genotyping, used for repeat-expansion calls.
- **VAF** — variant allele fraction: the share of reads that carry the alternate allele.
- **Validated population** — the pregnancies a NIPT is validated for. The line on top of each NIPT says
  whether its pregnancy is within it, outside it, or not known to be within it, as when a fact is not stated.
- **VUS tier (hot to ice cold)** — a split of the VUS band by ACMG points, one tier per point: hot 5,
  warm 4, tepid 3, cool 2, cold 1, ice cold 0.
