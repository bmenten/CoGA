# TF-10 — Performance Evaluation Plan

| Field | Value |
| --- | --- |
| Document ID | TF-10 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review |
| Owner | ‹Clinical lead per application + software lead› |
| Approver | ‹Lab director› |
| Date | 2026-06-25 |
| Basis | IVDR (EU) 2017/746 **Annex XIII Part A**; MDCG 2020-1 (clinical evaluation of MDSW) |

> CoGA's performance is established along the three IVDR pillars: **scientific validity,
> analytical performance, clinical performance**. They are adapted to a software-only
> interpretive device: CoGA produces *interpretation/decision support*, not a measured analyte.
> The core method is **concordance of CoGA's outputs with CMGG's already-validated, accredited
> reference assays** (the comparator/predicate methods), on defined validation sample sets, per
> clinical application. The evidence is reported in
> [TF-11 Performance Evaluation Report](TF-11-performance-evaluation-report.md).
>
> **In CMGG QMS terms (H11.1-OP5 §5.2 / H11.1-OP1 §8):** this is the **klinische validatie**,
> done **per analysis/method** that uses CoGA. It is separate from the software's bio-IT
> ingangsvalidatie ([TF-09](TF-09-verification-validation.md)). The **business
> contactpersoon** coordinates it with the bio-IT team. The SOP's performance characteristics
> (accuracy, precision, reportable range, reference interval where applicable, positive/negative
> controls) become the concordance metrics of §2–§3; §7 maps them onto the CMGG form
> (H11.1-F11, report `VAL-Pxx`).

---

## 1. Performance evaluation strategy

| Pillar | For CoGA this means | Evidence |
| --- | --- | --- |
| **Scientific validity** | The scientific community has established the association of the variants/results CoGA surfaces with the clinical conditions (ACMG/AMP 2015, ClinGen, gnomAD, ClinVar, GenCC, established inheritance genetics). CoGA applies these associations; it does not invent them. | Literature and database references; **not** re-established empirically. |
| **Analytical performance** | Does CoGA correctly *process and present* its inputs and correctly *derive* its outputs? Concordance of CoGA's variant lists, classifications and derived calls with the validated comparator; reproducibility/repeatability. | This plan §3–§4; TF-09 software V&V. |
| **Clinical performance** | Does the conclusion of the analysis a supervisor signs out in CoGA (the closed, frozen analysis the clinical report in the EPD refers to, [TF-02 §3](TF-02-device-description.md)) agree with the validated assay's clinical conclusion on real cases? | This plan §3 concordance studies (the validation cases). |

The upstream wet-lab and bioinformatics workflows are separately validated and accredited, so
this evaluation isolates **CoGA's contribution**: given the same validated inputs, does CoGA
lead the analyst to the same clinical conclusion as the established assay?

## 2. Validation design (overview)

**Method:** retrospective/prospective **concordance study** per application. For each
validation case the established (already-validated, accredited) assay/result is the
**comparator ("truth")**. A qualified analyst analyses the case independently in CoGA, following
the intended workflow, and CoGA's outcome is compared with the comparator.

**Validation sample matrix (as specified by CMGG):**

| Application | Validation set | N | Comparator ("truth") |
| --- | --- | --- | --- |
| Expanded carrier screening (BeGECS, long-read) | **BeGECS couples** | **50 couples** | **Current gold standard: WES analysis + FraX + SMA + DMD deletion (MLPA) + CYP21A2 analysis** |
| PGT (shallow WGS) | **PGT embryos** | **100 embryos** | **Current GENType / HOPLA method**, and/or confirmatory testing |
| Rare-disorder diagnostics (long-read) | **WGS trios** | **30 trios** | Validated diagnostic NGS result / established clinical conclusion |
| Rare-disorder diagnostics (short-read WGS) | **🔲 (define)** | **🔲 N (define)** | 🔲 (define) |
| Monogenic NIPT | **Monogenic NIPT samples** | **30 samples** | Validated comparator (‹invasive confirmatory genotype / established NIPT result / known fetal genotype›) |
| Mitochondrial disease (ONT adaptive sampling) | **mtDNA + nuclear mito-gene cases** | **🔲 N (define)** | Validated comparator (‹established mtDNA assay + nuclear mito-gene NGS result; orthogonal heteroplasmy quantitation›) |
| Conventional NIPT | **Maternal plasmas** (singleton and twin pregnancies, > 12 weeks) | **🔲 N (define)** | **The laboratory's current routine NIPT method on the same plasmas**, with the **confirmed diagnosis** (karyotype, array, birth outcome) of the screen-positives |

**Acceptance — carrier screening (C1).** CoGA's **sensitivity and specificity must be at least
equal to the current gold-standard method**. 🔲 To make that criterion testable *before* the
study runs, the current method's numeric sensitivity/specificity, documented in the CMGG
**kwaliteitshandboek (KHB)**, must be cited here with its **document ID and version**. A purely
comparative criterion with no stated baseline cannot be failed, which H11.1-F11 does not permit.

**Analytical baseline (C6).** A run on **GIAB** reference material is included to establish
analytical performance independently of the clinical comparators above. Record the GIAB
sample(s) and truth-set version used. The baseline is captured on the commit the validation
blesses and cannot be reconstructed afterwards.

> **🔲 INPUT NEEDED (per application):** name the exact comparator method, define the unit of
> analysis and the "truth" source, and set the **acceptance criteria** (the §3 tables propose
> defaults to confirm). Also confirm prospective vs retrospective, case selection (consecutive
> vs enriched for positives), and that positive/at-risk cases are represented well enough to
> power agreement on the clinically critical calls.

**Statistics:** report agreement as **PPA** (positive percent agreement), **NPA**, **OPA**
(overall percent agreement) and **Cohen's κ** where applicable, each with **95% confidence
intervals** (Clopper–Pearson / Wilson). All **discordances are adjudicated** and root-caused
(CoGA error · comparator error · upstream-input difference · genuine interpretive
disagreement). Document any enrichment for positive/at-risk cases and note its effect on the
agreement estimates.

## 3. Per-application performance protocols

### 3.1 Expanded carrier screening — BeGECS (50 couples)
- **Unit of analysis:** per-variant carrier calls and the **couple-level at-risk** conclusion (both partners carrying a variant in the same recessive gene / X-linked finding).
- **Inputs:** validated long-read annotated VCFs over the BeGECS gene set, the panel requested for the screening or, without one, *BeGECS v3* (REQ-CARR-001); state the panel and its version per couple. CoGA carrier-screening workflow. The couple-level conclusion is read from the *Carrier couple* page (REQ-CARR-005).
- **Metrics:** variant-level PPA/NPA/OPA of carrier calls vs comparator; couple-level at-risk concordance (the clinically actionable output); concordance of the reported ACMG class for reportable variants.
- **Proposed acceptance (confirm):** ≥99% OPA on carrier variant detection; **100% agreement on couple-level at-risk conclusions** (any discordance investigated and resolved); all clinically reportable (P/LP) carrier variants concordant.
- **Edge cases:** technically difficult genes/regions on long-read; pseudogene/Paraphase-relevant loci; CNV/SV-mediated carrier findings; a couple whose two findings are of different data types; a partner in whom a data type or a locus was not read, which must never read as no finding; FMR1 near 55 repeats.

### 3.2 PGT (100 embryos)
- **Units of analysis:** per-embryo **ROI segregation call** (affected/at-risk · carrier · unaffected · uninformative); the **aneuploidy** status and the **large (>10 Mb) SV** status as the analyst reads them on CoGA's segment, copy-number and APCAD tracks, with the list of the embryo's gains and losses of more than 10 Mb beside its calls (REQ-PGT-015; CoGA gives no aneuploidy or mosaicism verdict, REQ-PGT-008); the **gain and loss calls** CoGA makes from each embryo's QDNAseq segments (REQ-DATA-017); the **analyst's conclusion** per embryo, its genetic result and its chromosomes (REQ-PGT-017), scored apart from CoGA's calls.
- **Inputs:** shallow-WGS per-embryo and family VCFs, phased/imputed markers, segment/CN/APCAD tracks, pedigree (incl. single-parent/donor).
- **Metrics:**
  - Haplotype segregation: concordance of the per-embryo call with the comparator (and with the born-child/confirmatory outcome where available); rate and handling of **uninformative** calls.
  - Aneuploidy, as the analyst reads it on CoGA's tracks: per-chromosome PPA/NPA/OPA vs comparator, at the limit of that review, **> 35 % mosaicism** (TF-01 §3.3).
  - Large SV, as the analyst reads it on CoGA's tracks and SV calls: concordance at the limit of that review, **> 10 Mb**; characterize the size/type limit of that review.
  - Segment calls: per-chromosome PPA/NPA of the gain and loss calls against the comparator, at the bounds QA proposes (provisional log2 ±0.35, 10 kb), mosaic embryos and the sex chromosomes included; QA and the laboratory director set the bounds from the result. By calculation the provisional bounds call a mosaic gain from about 55 % of the cells and a mosaic loss from about 43 %, both above the 35 % of the analyst's review: the study shows which of the two is to change (CLIN-95).
  - The list of large gains and losses: every aneuploidy and > 10 Mb SV of the comparator that the list lacks, with why (a mosaic below the bounds, a trisomy segmented in pieces of 10 Mb or less, triploidy), and whether the analyst found it on the tracks; the share of mosaic cells from which a gain and a loss are in fact called, against the share the list states.
  - The sex check's warning of an embryo's gains and losses on X and Y: every sex-chromosome anomaly of the comparator it missed, and every embryo with normal sex chromosomes it warned of. The laboratory director confirms the warning from the result (CLIN-79).
  - The analyst's conclusions, made on the pages without the comparator's result. Genetic: against the comparator, once for the conclusions that repeat a call, once for those made more cautious than the call, and once for those made where CoGA made no call; a conclusion never counts as a call of CoGA, nor a call as a conclusion. Chromosomes: each choice against the comparator, per range of mosaicism; every abnormal embryo concluded *No abnormality seen*, with why.
  - **Mosaic embryos** are part of the set: gains and losses in the low range (below 50% of the cells) and in the high range (from 50%), some near 35%, the limit of the review, and some near 50%, where the range is decided. QA and the laboratory director set how many of each; characterized mixtures may stand in where embryos are too few.
- **Proposed acceptance (confirm):** 100% concordance on **informative** embryo segregation calls; no **false "unaffected"** on truly at-risk embryos (the safety-critical error); aneuploidy and >10 Mb SV concordance ≥‹threshold›. No embryo at risk by the comparator concluded *Unaffected*, *Carrier* or *Not affected, carrier status unknown*, CoGA's call or not; agreement of the mosaic range ≥‹threshold›.
- **Edge cases:** recombination near the ROI; sparse informative markers; donor/single-parent families (expected "uninformative" for recessive — verify safe behavior; X-linked recessive with and without the donor stated to be without the disease, a donor's son called on his recorded sex); an affected aunt or uncle with one or both grandparents in the phased file (with one, expected not to be counted in resolving a dominant disease haplotype; at an X-linked locus outside the PARs an uncle, and the father's sister, are read from the grandmother alone and counted); an affected parent under a recessive model (recessive: no embryo "unaffected"; X-linked recessive: "uninformative" where the mother's disease haplotype is not found and she is not recorded as not a carrier, for an affected mother's other X, unless a relative who is not a carrier has it, for the mother's other X where hers is read from affected females only, unless she is recorded as not a carrier or the couple's daughter shows it and her father is recorded as unaffected or not a carrier, for a daughter where a son and a daughter are affected and the father's status is not recorded, also with the mother as the one known parent, and for every embryo where an affected relative's sex is not recorded; a father recorded as a carrier read as an affected one); X-linked recessive families in which a relative may show that a homolog carries the disease, each "uninformative" until the record explains it (an affected man or a carrier in the father's family, his own status not recorded: the daughters; an affected daughter of the mother with her other X, or not in the phased file, or a carrier child of the couple with that X, or the mother's mother or sister, affected or a carrier, with that X and not the disease haplotype, with and without their parents in the phased file, or an affected daughter of the father without a recorded mother, beside an affected son: the embryos with that X, unless a relative who is not a carrier has it; only a daughter of the father affected, her own mother not recorded: every embryo); an affected child that fails a marker check on either side under a dominant model (every embryo "uninformative"); an affected child or another affected relative, or one who is not a carrier, whose haplotype block has a crossover near the ROI (with both parents known used and the crossover named, where at least 6 markers lie between the two: each call compared with the known one; with one known parent not used) or misses it, or a sister of the embryos' parent who has both of that parent's homologs there and one in her block (not used, and named; every embryo "uninformative" unless the other members tell the disease haplotype), in dense and in sparse phased files; a person sampled twice, the status recorded for the sample that is not in the phased file; mosaic embryos; sex chromosomes; embryo data missing at the ROI (expected "uninformative"); X-linked embryos of unrecorded sex (never "carrier" or "unaffected" where a son and a daughter would differ); male embryos at a pseudo-autosomal locus (read on both copies).
- **Recessive, the disease haplotype read from relatives who were tested (REQ-PGT-005):** solved PGT families with an affected child and a sequenced parent of each partner. Hide the affected child, record the carrier tests of the partners and their relatives, and compare on each partner's side the disease haplotype CoGA names with the one the child shows, and each embryo's call with the one made with the child.
  - **Families to include:** partners' parents, brothers and sisters and healthy children of the couple tested as not a carrier; a carrier grandparent with the other one tested as not a carrier, also a carrier, and not tested (the last two expected "uninformative"); one partner's side told alone (every call "uninformative", its line compared with the call made with the child).
  - **Deliberate errors:** a relative's status turned round and two samples exchanged, to record which of them CoGA names as a contradiction and which it cannot see.
  - **The tests asked for (REQ-PGT-016):** in each family, the members whose carrier test the sign-out asks for against those the laboratory rests the haplotypes on; and, in families with a relative tested for the other partner's variant, whether the signer sees it in the list to confirm.
  - **Proposed acceptance (confirm):** the same disease haplotype on every partner side; a side on which the healthy haplotype is named is a safety-critical error. QA and the laboratory director set the number of sides: 30 without an error exclude an error rate above 10 % with 95 % confidence, 60 one above 5 %.
- **Dominant, the disease haplotype read from the healthy grandparent (REQ-PGT-005):** solved PGT families of an autosomal dominant disorder in which the embryos' affected parent, the affected grandparent and the healthy one were sequenced. Leave the affected grandparent out of the phased file, record that one as affected and the healthy one as tested and not a carrier, and compare the disease haplotype and each embryo's call with those made with the affected grandparent.
  - **Families to include:** the disorder on the father's and on the mother's side; the affected grandparent recorded as an obligate carrier; both grandparents recorded as not a carrier, as where the variant is new in the parent, the one who was left out not recorded, and the embryos' other parent recorded as a carrier too (these three expected "uninformative"); a healthy grandparent whose block changes homolog near the ROI, which is a phasing error, as that one gave the parent one homolog whole (with both of the embryos' parents known used, and the change named, where at least 6 markers lie between it and the ROI: the disease haplotype and the calls compared with those made with the affected grandparent; not used, and named, and "uninformative" where fewer do, where the block misses the change, or with one known parent).
  - **Deliberate errors:** the healthy grandparent's sample exchanged with the affected one's, and a new variant with one grandparent recorded as affected: CoGA cannot see either, and the study records it.
  - **Proposed acceptance (confirm):** the same disease haplotype in every family but those expected "uninformative" and the deliberate errors; any other family in which the healthy haplotype is named is a safety-critical error. QA and the laboratory director set the number of families.

### 3.3 Rare-disorder diagnostics — WGS trios (30 trios)
- **Unit of analysis:** the **diagnostic conclusion** (causal/candidate variant(s) identified and their ACMG class) and the set of reported variants.
- **Inputs:** comprehensive long-read trio data: SNV/indel, SV, repeat expansions (TRGT), Paraphase, mtDNA; HPO; pedigree.
- **Metrics:** concordance of the reported causal/candidate variant(s) with the established diagnosis; PPA for known causal variants across **each data type** (SNV/indel, SV, repeat, Paraphase, mtDNA); ACMG-class concordance; de novo / inheritance-mode concordance through the trio logic.
- **Proposed acceptance (confirm):** 100% detection of the known causal variant(s) among CoGA candidates for previously-solved trios; ACMG class within one tier and same actionability; correct inheritance/de-novo assignment.
- **Edge cases:** each non-SNV data type represented; compound-het (SNV+SV second hit); repeat-expansion and Paraphase-resolved loci; mtDNA heteroplasmy.
- **🔲 OWNER (clinical):** TF-01 §3.4 also claims proband-only analysis, but this protocol validates trios only. Add a proband-only arm, or narrow the claim.

### 3.4 Monogenic NIPT (30 samples)
- **Development data are not validation data.** CoGA's rules follow the R NIPT-M v0.7.3 validation on 22 families with trio exomes: the fixed cfDNA quality filter, the maternal model's constants, the locked diagnostic criteria (REQ-NIPT-020) and the QC gate's provisional bound (REQ-NIPT-021). Those 22 families set them, so they cannot also validate them. The 30 samples of this protocol are other pregnancies. The assay's artifact list they are read with is built without them, so no sample shapes its own artifact filter.
- **Units of analysis:**
  - the **fetal-fraction estimate** (quantitative QC, vs comparator/known FF);
  - the **QC gate** on the expected fetal reads (pass or fail);
  - the **per-variant zygosity category** and fetal-inheritance probability, on the autosomes and on chrX by the fetal sex;
  - the **locked diagnostic candidates** per view (de novo, paternal, maternal) within the analysis's diagnostic gene panel;
  - the **recessive fetal status** per gene (affected, carrier, unaffected, not affected with the carrier status undetermined, undetermined);
  - the **inheritance-preset conclusions** (de novo, paternal/maternal dominant, recessive at-risk).
- **Inputs:** the NIPT-M pipeline's single-sample cfDNA and paternal annotated VCFs with their per-target coverage tables (or combined two-sample VCFs with coverage), pedigree, and the analysis's diagnostic gene panel; external FF where available.
- **Metrics:**
  - FF: bias and correlation (Pearson/Deming, Bland–Altman) of CoGA's fetal-fraction estimate (from paternally inherited variants, category 7) vs comparator FF (the external FF, where available).
  - QC gate: the recall of fetal-specific alleles (the father's and de novo) per bin of expected fetal reads, and the share of samples that fail the gate.
  - Category assignment & inheritance calls: PPA/NPA/OPA vs the confirmed fetal genotype/comparator, apart for the autosomes, a daughter's chrX and a son's chrX; the accuracy of the maternal inheritance per FF bin (the least certain inference: 92 % in the R validation, and over-confident at a low FF); **false-negative rate** (paternal homozygous variants missing from the cfDNA, category 8).
  - Locked diagnostic candidates: per view, the share of the comparator's diagnostic variants within the panel that the list holds, and the number of candidates per sample (each needs confirmation).
  - Recessive fetal status: concordance with the fetal genotype, and the share of genes left undetermined.
- **Proposed acceptance (confirm):**
  - FF within ‹±X absolute / ±Y%› of the comparator.
  - **No missed at-risk fetal call in a sample that passes the QC gate** (a false negative is the safety-critical error of a screening test).
  - No fetus the comparator shows affected given a recessive status of carrier, unaffected, or not affected with the carrier status undetermined (undetermined is not a miss).
  - Category concordance ≥‹threshold› at adequate FF/coverage.
  - Correct low-confidence behaviour at a low FF or depth: no forced call, and the gate fails below its bound.
- **Edge cases:**
  - A low fetal fraction. The 22 development families had a high FF (10.6–36.8 %, median 14.5 %); below 8 % the R validation simulated, not observed. Include pregnancies below 8 %.
  - Low depth.
  - A son's X-linked gene; a daughter's X-linked allele from one parent; the X-linked alleles of a fetus whose sex is not known, and of twins; a homozygous parent.
  - An allele without a population frequency that 3 or more families of the assay carry (the cohort rule of the locked criteria; the plasmas that show it, and for the father's allele of the recessive pairing those or the fathers that carry it), and an allele that more than one other NIPT family carries (the recessive preset's callset recurrence filter, with or without a frequency): no pathogenic allele of the comparator is left out by either (CLIN-80).
  - A call outside the capture targets (left out of the estimates).
  - A de novo indel in a repeat (low confidence); an allele the ClinVar override admits.
  - Category-8 dropout; FF far from the comparator.
- **Blind spots (stated, not validated):** large indels and VNTRs, repeat expansions, HLA, paralogous genes, and poorly captured targets. A gene of the panel without a capture target is not tested, and the per-target coverage marks the targets too thin for the gate.
- **🔲 OWNER:**
  - The R NIPT-M analysis that CoGA names (v0.7.3) is to be committed and tagged in its repository, so that the model reference names a fixed version.
  - QA and the laboratory director confirm or change the QC gate's provisional bound (40 expected fetal reads) before the release candidate.
  - The comparator, the FF distribution of the 30 samples, and the artifact list built without them (INPUTS C4).
  - The fetal-fraction estimator. CoGA pools the paternal alleles' reads (2 × Σ alt / Σ depth, the father het or hom-alt) and estimates from 5 sites, with a low-confidence warning below 30. The R validation takes 2 × the median allele fraction of the paternal het alleles, and gives no estimate (and classifies nothing) below 25 sites. The median often reads higher, which moves the QC gate. The owner decided on 2026-11-25 to keep CoGA's estimator for now; compare both against R's per-family results on the test VM before deciding.

### 3.5 Mitochondrial disease — ONT adaptive sampling (N to define)
- **Units of analysis:** the **mtDNA variant + heteroplasmy** call set (variant detection and heteroplasmy fraction), the **nuclear mito-gene** variant/diagnostic conclusion, and the combined **diagnostic conclusion**.
- **Inputs:** annotated VCF(s)/tracks from the validated ONT adaptive-sampling run (complete mtDNA + nuclear mito-gene panel); HPO; pedigree (incl. mother where available).
- **Metrics:** mtDNA variant PPA/NPA vs comparator; **heteroplasmy quantitation** agreement (bias/correlation, Bland–Altman) vs an orthogonal method; nuclear mito-gene causal-variant detection + ACMG-class concordance; maternal-inheritance concordance; **sample-swap detection** exercised: the Sample QC and the analyst's haplogroup comparison (deliberate-mismatch controls where feasible).
- **Proposed acceptance (confirm):** 100% detection of known causal mtDNA/nuclear variant(s); heteroplasmy within ‹±X%› of comparator; swaps caught on the mismatch controls; no missed causal variant.
- **Edge cases:** low heteroplasmy near the limit of detection, homoplasmy, mtDNA coverage gaps, nuclear–mtDNA dual findings, single- vs multi-tissue heteroplasmy.
- **🔲 INPUT NEEDED:** validation N, comparator method(s), heteroplasmy-agreement tolerance, and which tissues are validated.

### 3.6 Rare-disorder diagnostics — short-read WGS (N to define)
- **Unit of analysis:** as §3.3, for SNV/indel: the **diagnostic conclusion** and the set of reported variants.
- **Inputs:** the family's VEP-annotated joint GATK callset (HaplotypeCaller, GenotypeGVCFs), each sample's alignment, HPO, pedigree (TF-01 §3.6).
- **Metrics:** concordance of the reported causal/candidate SNV/indel(s) with the established diagnosis; ACMG-class concordance; de novo / inheritance-mode concordance; the callset read as GATK writes it (no FILTER of its own, physical phasing not taken for imputation).
- **🔲 INPUT NEEDED:** validation set and N, comparator, acceptance criteria, and whether proband-only cases are included.

### 3.7 Conventional NIPT (N to define)
- **Units of analysis:** the screening result of each **claimed target** per maternal plasma: trisomy 21, trisomy 18, trisomy 13 and the sex-chromosome aneuploidies (45,X; 47,XXX; 47,XXY; 47,XYY) (TF-01 §3.7); and whether the plasma has a result at all.
- **Inputs:** per maternal plasma, the ccnv pipeline's prenatal output (bins, segments, calls VCF, QC file); pedigree. The ccnv version of each plasma is recorded with the study (🔲 its output carries none yet, TF-01 §5).
- **Design:** 🔲 retrospective, prospective or both, and the case selection (consecutive, or enriched for screen-positives) (INPUTS C5). Each plasma is analysed by the comparator and in CoGA; the analyst reads CoGA's result per target without the comparator's.
- **Comparator ("truth"):** the laboratory's current routine NIPT method on the same plasmas; for the screen-positives, the confirmed diagnosis (karyotype, array, birth outcome) (owner, 2026-11-20; INPUTS C4c). 🔲 How the truth of a screen-negative is set (the comparator's result alone, or a birth outcome where it is known): the sensitivity and the NPV depend on it.
- **Metrics, per claimed target:**
  - sensitivity, specificity, PPV and NPV against the confirmed diagnosis, and agreement (PPA, NPA, OPA) with the comparator's result, each with its 95% CI;
  - the **no-result rate** (a fetal fraction below its bound) and the **inconclusive rate**, beside the comparator's own rate of failed or uncalled samples;
  - agreement of the fetal fraction (ccnv's effective estimate) with the comparator's, where the comparator gives one (bias and correlation, Bland–Altman).
- **The rule's bounds:** the study counts only on bounds QA has set, which QA and the laboratory director confirm before it starts (TF-01 §3.7, §5). A result that rests on a provisional bound is not a study result. The bounds in force are recorded with the study; a later change of a bound is a change under [TF-18](TF-18-change-configuration-management.md).
- **Twins:** in scope, and reported as a stratum of their own. The plasma gives one fetal fraction and one result, which does not say which fetus a finding concerns; an aneuploidy of one fetus lies at about half the fetal fraction.
- **Excluded:** pregnancies outside the validated scope (gestational age ≤ 12 weeks; triplets or more; a vanishing twin; a maternal organ or bone-marrow transplant, or a blood transfusion in the months before sampling; a known maternal malignancy).
- **Targets outside the claim:** the other autosomes and the segmental CNVs are recorded with each case, but not evaluated as claims (TF-01 §3.7).
- **Safety-critical error:** a **low risk** on a claimed target where the confirmed diagnosis shows the aneuploidy. Each is adjudicated (CoGA's rule or bounds, the comparator, the upstream input, or the biology: confined placental mosaicism, a maternal copy-number change). 🔲 Whether a false low risk the comparator shares counts as a failure under §5 is part of the acceptance criteria.
- **Edge cases:** a fetal fraction near its bound; the grey zone; a finding not concordant with the fetal fraction (sub- or super-fetal, of maternal or mosaic origin); a maternal copy-number change; placental or fetal mosaicism; twins; ccnv's warnings; a sex-chromosome call below its confidence bound or of mixed signals.
- **🔲 INPUT NEEDED:** design and case selection, validation N (enough screen-positives per claimed target to estimate its sensitivity), and the acceptance criteria per claimed target (sensitivity, specificity, the no-result and inconclusive rates).

### 3.8 Homozygous stretches and parental origin (N to define)
- **Unit of analysis:** per member, its homozygous stretches and the relationship range CoGA names
  of its parents; per trio, each chromosome CoGA marks as a possible uniparental disomy or as a
  deletion of one parent's copy (TF-01 §3.4, §3.6; REQ-QC-012). CoGA calls neither uniparental
  disomy nor consanguinity, so the study weighs a **pointer**, not a diagnosis.
- **Inputs:** the stored genotypes of families CoGA already holds, long-read and short-read whole
  genome, as the Sample QC reads them.
- **Comparator:** **UPDio** on the same trios for the regions of one parent's alleles, and
  **AutoMap** on the same samples for the homozygous stretches, each in the version the laboratory
  runs, recorded with the study; for a case with a confirmed finding, the confirmed result
  (methylation, microsatellites, array, the clinical conclusion).
- **Cases:** known positives of each kind — uniparental isodisomy, uniparental heterodisomy, a
  deletion of one parent's copy over the same region, and a child of related parents — beside
  negatives of the same sequencing and depth. 🔲 The case set, its N per kind and its source are to
  be defined with the laboratory director.
- **Metrics:**
  - per chromosome, agreement with UPDio on what is marked and on which parent's alleles are seen,
    and the share of confirmed positives CoGA marks;
  - per sample, agreement with AutoMap on the stretches (length and overlap) and on their total;
  - the relationship range named for each child of parents whose relationship is known, and how
    often the true relationship lies in it;
  - what a mark costs: the share of readings that mark a chromosome where no finding is confirmed.
- **The limits are the subject.** The provisional limits of REQ-QC-012 (the window, the homozygous
  share, the shortest stretch, the gap, the depth, the sites that must tell, the share of
  autosomes from which a relationship is named and the share that marks a sensitive finding) are
  fixed in code and confirmed, or changed, on this study's result (open: CLIN-97). Each limit in
  force is recorded with the study.
- **Out of scope:** mosaic uniparental disomy (CoGA does not see it), chromosome X, imprinting and
  methylation, and every application the reading does not cover (imputed genotypes, PGT, NIPT,
  carrier couples, targeted sequencing).
- **Acceptance:** 🔲 to be set with the laboratory director, per kind of finding, before the study
  starts. A missed confirmed uniparental disomy is adjudicated as a safety-critical error (§5): the
  Sample QC is where such a finding is seen, though the diagnosis never rests on it.
- **Before clinical use:** the relatedness of the parents is a sensitive finding and needs the
  laboratory's written policy (open: CLIN-98; [TF-14](TF-14-dpia.md),
  [TF-15](TF-15-instructions-for-use.md)).

## 4. Reproducibility, robustness & cross-cutting checks
- **Reproducibility/repeatability:** the same validated input gives an identical signed report (content-hash equality); a second analyst re-analyses a subset (inter-operator).
- **Robustness:** behavior on degraded inputs (low coverage, missing tracks, malformed VCF) should fail safe / warn, not silently mis-call.
- **Analytical baseline:** the GIAB run of §2 (C6).
- **Software V&V cross-reference:** unit/integration/system tests and requirements traceability are in [TF-09](TF-09-verification-validation.md); this plan covers the *clinical/analytical concordance* layer above them.

## 5. Acceptance, discordance handling & reporting
- A study **passes** when every application meets its confirmed acceptance criteria and all discordances are adjudicated with a documented root cause and, for a CoGA defect, a fix and re-test.
- Safety-critical errors (false-negative at-risk/affected calls in NIPT/PGT/carrier; missed causal variant in diagnostics) trigger **failure** and a CAPA, whatever the aggregate concordance.
- [TF-11](TF-11-performance-evaluation-report.md) documents the results, stratified analyses,
  CIs, discordance adjudication, limitations, and the resulting **claimed performance** and
  **validated scope** (panels, assays, assemblies, populations). These feed the IFU (TF-15),
  the GSPR §9.1 line (TF-03) and the residual-risk review (TF-06).

## 6. Post-market performance follow-up (PMPF)
Ongoing concordance monitoring, drift events and new edge cases seen in clinical use feed back
per [TF-16 PMS](TF-16-post-market-surveillance-plan.md). The validated scope is re-confirmed on
material change (new panel, assay, assembly or algorithm version) through TF-18 change control,
which defines when re-validation is required.

## 7. Mapping to the CMGG report form (H11.1-F11)

Each clinical application's evaluation is reported **per method/analysis** on **template
H11.1-F11** (v6, 05-01-2023) as report `VAL-Pxx` (xx follows the analysis-protocol code
H10.1-Pxx; the form adds the year to the file name). The laboratoriumverantwoordelijke(n) and
the kwaliteitsbeheerder sign it. CoGA's qualitative/interpretive outputs map onto the form's
performance vocabulary:

| H11.1-F11 parameter | For CoGA |
| --- | --- |
| Type test | **Qualitative** (variant/embryo/fetal-risk present or not); NIPT fetal fraction is a derived quantitative QC value. The conventional NIPT's result per target is qualitative, read from ccnv's quantitative values (§3.7). |
| **Analytical performance** — qualitative: **analytische sensitiviteit / specificiteit** | = **PPA / NPA** vs the validated comparator (§2–§3). Genetic-test target: **~100% sensitivity** (no missed at-risk/causal call, the safety-critical error in each §3 protocol). |
| Trueness / precision (quantitative) | NIPT FF bias (Bland–Altman) + repeatability; mtDNA heteroplasmy agreement (§3.5); the conventional NIPT's fetal-fraction agreement with the comparator, where it gives one (§3.7). |
| Herhaalbaarheid / reproduceerbaarheid | Content-hash reproducibility + inter-operator subset (§4). |
| Vergelijking met een 2e onafhankelijke methode; controlemateriaal; **3/n regel**; EKE/interlab | The comparator assay is the independent method; reference material (the GIAB baseline, §2); estimate sens/spec with the **3/n rule** when control counts are small; EKE/interlab where available. |
| Robuustheid, detectielimiet | Degraded-input fail-safe (REQ-PERF-003); the limits of the analyst's >10 Mb SV and aneuploidy review on CoGA's tracks (§3.2); heteroplasmy detection limit (§3.5); the conventional NIPT's fetal-fraction bound, below which there is no result, and its no-result and inconclusive rates (§3.7). |
| Risico op staalverwisseling; subjectiviteit | Sample QC (sample-swap, TF-06 H4); inter-operator/blind re-read on a subset (§4). |
| **Clinical performance** — diagnostische sens/spec, PPV/NPV, likelihood ratio, verwachte waarden | The conclusion of the signed-out analysis vs the established diagnosis (§3); for the conventional NIPT, sensitivity, specificity, PPV and NPV per claimed target against the confirmed diagnosis (§3.7); for new applications, accumulate through PMPF (§6). |
| Risicoanalyse — veiligheidseisen IVDR (§19) | [TF-06](TF-06-risk-management-plan.md) (shared with the bio-IT validation). |
| Gevolgen voor kwaliteitsdocumentatie (§21) | Update the analysis protocol (H10.1-Pxx), IFU ([TF-15](TF-15-instructions-for-use.md)), and CMGGMC. |

The pre-defined **aanvaardingscriteria** (the §3 "proposed acceptance" rows, confirmed with the
clinical leads) go in the form's acceptance column. The **🔲 INPUT NEEDED** items in §2–§3 are
the fields still to fix before the form is signed.

## 8. Clinical behaviour developed before the release candidate

Before the first release candidate no change is recorded one by one
([TF-18 §3a](TF-18-change-configuration-management.md)): the pull request and the git history
are the record. This section lists, by area, the clinical behaviour built during development
that the first validation must exercise beyond the per-application protocols of §3. At the
release candidate QA confirms the list as the validation scope; from then on each change is
assessed and recorded in [TF-18 §8](TF-18-change-configuration-management.md). A pre-release
pull request updates this list only when it adds clinical behaviour that no area below covers.

- **Variant filtering and genotypes**
  - One genotype classification for every filter, inheritance check and count, haploid and
    multi-allelic calls included.
  - Frequency presets that also bound popmax; the ClinVar P/LP override of the frequency,
    consequence and in-silico filters.
  - The splice rescue of the rare-disease presets (SpliceAI 0.2 or more passes the consequence and
    in-silico filters): the variants it adds to the default view, and its cut-off, on known
    splice-altering variants.
  - Unreadable filter values and location filters refused, not dropped.
  - The recurrence filters (the callset's, the *In CoGA* count of an SV, the NIPT's) with their set
    numbers, counting patient families only: a control, an EQA case or a training family counts in
    none.
  - Gene-panel regions per assembly.
  - A gene panel of any size, the Mendeliome included, keeps the variants in its regions as
    well as those annotated with its genes. So the default view also lists a variant inside a
    Mendeliome gene whose annotation names another gene.
  - A gene panel that names a gene by its Ensembl gene ID keeps the small variants annotated
    with that ID or with the symbol the gene reference gives it, the SVs annotated with that
    symbol, and both where they overlap the gene's positions in the family's assembly. The
    positions are looked up by the ID, so another gene of the same symbol with an ID of its own
    adds none. An ID no loaded assembly knows keeps only the variants annotated with it.
  - A gene typed in a filter, or listed by a gene panel, under a former HGNC symbol or an alias: read
    as the one gene that has the name, or as each of several, and searched under every symbol the
    gene alone has or had. Exercise it on genes renamed between the annotation's release and the
    loaded names, in both directions; a region of interest takes the present symbol alone.
  - One definition of the small-variant filters for every view of a family's list (the owner's
    decision of 2026-11-06): the ranked list keeps the variants of the plain list, in another
    order; the compound-het and recessive lists and the expanded carrier screen apply their own
    rule to variants that all pass the same filters, so both variants of a pair pass. A ranked,
    pairing or carrier search reads at most 5,000 candidate variants, and the page says when
    more pass the filters. The phase-set filter reads the calls of the family's members alone.
  - A small variant or SV that only a sample taken out of the family carries is left out of the
    family's lists and their counts (the owner's decision of 2026-12-24), and a classification of
    one is listed as evidence drift at sign-out. One that a member carries, or that nobody carries,
    stays. Exercise it on a family VCF of which one sample was taken out after the import.
  - *Pass variants only* keeps a variant when every member's call that carries the ALT allele
    passed its caller's filters (`PASS`, `.` or none): by the call's own FILTER in a callset of
    one file per sample, so a parent's reference call (DeepVariant's `RefCall`) and a sample
    taken out of the family hold nothing back while a parent's failed call with the ALT allele
    does; by the record's FILTER in a multi-sample VCF, which is every sample's.
  - The Variant Explorer: the filters it shares with the family page (location, type, gene, gene
    panel, consequence, ClinVar, frequency, in-silico scores) follow the family page's rules, on
    each family's own annotation (ClinVar in CoGA's one release), so a variant annotated
    differently in two families counts only the family whose annotation passes. It counts the
    patient families of the reader's projects and the members their family shows; two samples of
    one person are one carrier. A filter on a genotype or a review chooses variants: the row
    still counts every carrier whose family passes the other filters.
  - The Variant Explorer's counts, its gene, transcript and cohort-frequency views and its CSV
    export, read from a summary of the carriers kept as the families' variants are written:
    equal to a count over the families' own calls once it is up to date, and until then the page
    says for how many families it is not.
  - The review-classification filters, on the family page and in the Variant Explorer, keep a
    variant by the class its review shows: a bare class word in the text, else its class tag,
    else the text; the compound-het pair's review alike. Under that filter a row of the Variant
    Explorer shows the class asked for, the most severe of several, and names a more severe class
    another review shows; without it, the most severe class.
- **Inheritance**
  - De novo and hemizygous calls on a son's X and Y, and the sex-aware PM6/PS2 rule.
  - Compound-heterozygote pairing with read-backed phasing and informative relatives.
  - The SV second hit to a small variant: which SVs count, the reason shown for one that does not,
    the phase, and the pair in the searches that look for pairs, on the SV page, in both rankings and
    in the signed record. Synthetic cases: a trio in trans and in cis, a duo, a singleton, two affected
    siblings, a small variant called homozygous and one called heterozygous inside a deletion, a
    common SV, a weakly called SV, a loss seen by depth alone, a duplication of the whole gene, and
    two SVs in one gene. The limits (4 supporting reads, 1 % and 3 other families; the owner's
    decisions of 23 December 2026) on solved cases.
  - The label *One of two alleles (recessive disease)* on a single copy of a small variant in genes
    curated for autosomal recessive disease alone. On solved recessive and dominant cases: how many
    causal variants have it, by why (the second variant is deep in an intron, an SV or a repeat, lies in
    a poorly read exon or was filtered out, or the gene's dominant disease is not curated), and whether
    *Look for a second variant* lists the second one. The label filters and ranks nothing.
  - An SV's inheritance in a child (de novo, maternal, paternal, both parents) read from the
    parents' calls: the SV inheritance filter, ranking, report sentence and the CNV classification's
    de novo suggestion read it. NeedlR's calls, a no-call with no supporting read as not found, never
    NeedlR's own label. A parent's own HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre or manual
    call of the same SV: maternal, paternal or inherited, never de novo. Measure how often a call of
    an unrelated parent matches, per caller, and whether 80 % reciprocal overlap fits this use
    (CLIN-89); without a call, what the parents' depth over the CNV, shown without a verdict, says
    on CNVs of known inheritance. A son's SV on X and Y from the parent he has that chromosome from.
  - Expanded carrier screening keeps the genes in which both partners carry a variant and, on
    chrX outside the pseudo-autosomal regions, either partner's variant on its own (never a
    mitochondrial variant). Its preset reads rare high- or moderate-impact variants with the
    ClinVar P/LP override of frequency and impact, so a long-read genome's screen reaches chrX
    within the candidate window, and leaves out ClinVar benign and likely benign variants.
    The *Carrier couple* page (REQ-CARR-005) applies the same rule to the small variants, SVs,
    Paraphase results and repeats together: which genes it lists as at risk and to assess, and
    that it names a data type, a locus or a gene that was not read in a partner.
- **Structural variants, CNVs and repeats**
  - SV gene and panel filters before the candidate cap. A gene panel of any size, the
    Mendeliome included, keeps the SVs whose annotation names one of its genes as well as
    those overlapping one of its regions.
  - The SV review-classification filter keeps an SV by the class its review shows on the SV
    page: a bare class word in the text, else its class tag, else the text; a CNV
    classification through the class label it saves as the text.
  - SV length filters measure a call's SVLEN (without one, the length its alleles state for a
    call written as its sequence, END − POS otherwise), include an insertion written with END
    at POS, and let a translocation pass any minimum but no exact length.
  - Every reader reads SV records written without END or SVTYPE as VCF 4.4 defines them (a
    deletion over its SVLEN, a breakend as a BND), and a breakend's mate alike (a TRA's from
    INFO/CHR2 and END). A deletion, duplication, inversion or CNV that states neither END nor
    SVLEN is left out and counted.
  - An uploaded CNV's copy number, which gives it its gain or loss.
  - Where an SV lies against the genes, read from the assembly's transcripts: exonic with its
    exons numbered along the gene's transcript (its MANE Select, else its Ensembl canonical one,
    else the one with the most exons), intronic with its intron, or intergenic; protein-coding
    genes only; a breakend at its two breakpoints; no location on an assembly without
    transcripts. The exon filter leaves out the intronic and intergenic SVs by that location,
    never an SV without one.
  - The genes an SV overlaps, ranked for reading (owner's decisions of 1 December 2026): genes
    whose exons it overlaps before genes it lies in an intron of, then ClinGen's
    triplosensitivity score for a gene a gain spans whole and its haploinsufficiency score
    otherwise, then a dominant disease, any disease, then pLI. The first one or two head its
    card, one gene with how many of its exons the SV overlaps; an SV over three or more genes,
    or none, is headed by its region and counts its genes (owner's decisions of 16 December
    2026). The card names those ClinGen scores 3 and lists them all, ranked. The table's and
    the CSV's Gene and the report keep reading the genes the caller names; the card names that
    gene where its heading does not. The signed record
    freezes both the genes the caller names and the genes the SV overlaps, in the card's order.
  - An SV's ISCN code (`seq[GRCh38] 16p12.1p11.2(start_end)xN`) and the number of copies it
    reads from the call: the caller's copy number; a segment call's log2 ratio, within 0.2 copy
    of a whole number as that number and otherwise as a range (`x1~2`); another call's
    genotype, a male's X and Y outside the PAR on one copy; no number where the carriers differ
    or none can be read. An SV from within 1 Mb of the first base of its chromosome's unique
    sequence to within 1 Mb of its last is written as the whole chromosome
    (`seq[GRCh38] (21)x3`).
  - The known CNV regions an SV's loss or gain matches (owner's decision of 16 December 2026):
    ClinGen's recurrent CNV regions either way, its regions of HI score 3 for a loss and TS
    score 3 for a gain, each with the share of it the SV covers; none for an SV that changes no
    copy, and no answer on an assembly without a clinical CNV knowledgebase; a region held twice
    (recurrent and dosage-curated) named once.
  - The CNV classification: every criterion at the points and range of the published loss and
    gain tables (Riggs et al. 2020, with its 2021 correction), its points held to two decimals,
    so a total is the sum of its criteria; a classification that accepts two rows of which
    one applies (1A or 1B; the gene-count tiers 3A–3C; the segregation tiers 4F–4H; owner's
    decision of 22 December 2026) or passes the maximum the de novo rows share (4A–4C, 0.90)
    refused, of a loss and of a gain, and saved once one row of the group is left, the dialog
    unticking none itself; the gene content (1A, 1B) and the gene count (section 3) read from
    the protein-coding genes the event overlaps on the assembly's transcripts, the count being
    the genes it hits an exon of, never from the caller's gene list, and neither suggested where
    those genes could not be read; 1A marked, not ticked, for an event in introns alone; no
    suggestion that carries points ticked, so that a new classification opens at 0.00 with its
    suggestions named on top of the dialog (owner's decision of 23 December 2026), nothing
    suggested in section 5 for an inherited SV.
  - Section 2 of the CNV classification, from ClinGen's dosage curation (owner's decision of 23
    December 2026), per caller: the laboratory's known recurrent CNVs suggested 2A, with the
    share of the region covered at the provisional 90 % (CLIN-99); losses at the 5' end, at the
    3' end, of the last exon and inside a gene of haploinsufficiency score 3, and gains over,
    into and inside such a gene and over one of triplosensitivity score 3, each suggested its
    row; benign CNVs wholly inside a region of score 40 suggested the benign row and no
    pathogenic one so, nor a homozygous loss, a CNV on chrX or chrY or one over a gene or region
    of score 3; 2H from the pLI alone where nothing of score 3 is hit; an assembly without a
    knowledgebase and genes not read stated.
  - The known CNV syndromes the SV presets and the default view keep above their population
    frequency and other-families cut-offs: the share of the region asked for (half), and the
    low-penetrance regions it adds to the list.
  - Two events on one position are two SVs, by an order of the events, in an upload as in a
    NeedlR import. NeedlR calls are stored one SV per event, named by its coordinates as an
    uploaded call is; two calls under one record ID are never one SV; each sample keeps its own
    call where one event's lines merge.
  - The clinical CNV knowledge base (ClinGen curation and recurrent regions, ClinVar support,
    GRCh37 and GRCh38 builds).
  - Repeat-expansion status, including contraction loci, unclassifiable alleles and an FMR1
    premutation told from the grey zone; and what a pathogenic call's alleles say at the locus's
    inheritance: one of two alleles at a recessive locus against both, a male's single chrX allele, a
    female's one of two, and each case CoGA leaves unresolved (an RFC1 allele expanded with a motif
    it does not count among them).
  - The parent each repeat allele of a child fits (CLIN-90), on the laboratory's own trios: the
    tolerance of one repeat unit, per motif length and allele length; the loci that do not fit in
    true trios, and why; how many fit when a parent is exchanged for an unrelated person; and that
    an expansion passed on is read from the parent who has it, at the same or another length.
  - The repeat loci and Paraphase regions named as without an answer, on a delivery of each type and
    of each Paraphase version in use: none that the file does answer, under another name than the
    catalogue's, and none left out.
  - CNV caller ingestion (HiFiCNV, WisecondorX, QDNAseq) and their signal tracks; the gain and
    loss calls CoGA makes from WisecondorX's and QDNAseq's segments, against the level a sample's
    usual copies give on chrX and chrY (the sex read from a QDNAseq sample's chrY).
- **Interpretation**
  - The ACMG suggestions: conflicting ClinVar; parents from the pedigree; PP2 offered for
    review, never applied, at a gnomAD missense Z of 3.09 or more (the gene profile's or, when
    it holds none, the VCF's own); a de novo variant as PS2 where the Sample QC confirms the
    parents and PM6 where it does not, at the strength of ClinGen's de novo points, the phenotype
    tier read from the gene–phenotype match score (its cut-offs to calibrate on solved trios),
    and offered for review where a parent called reference has reads of the variant (the limits,
    2 reads and 2%, to check on the laboratory's own trios: CLIN-88);
    SpliceAI in PP3, BP4 and BP7 on the cut-offs of ClinGen's splicing recommendations, and BP7
    for an intronic variant at or beyond +7 / −21 of the splice sites.
  - The ACMG suggestions on missing or doubtful evidence (the owner's decisions of 2026-11-06
    and 2026-12-24): without a SpliceAI score BP4 and BP7 offered for review, not applied;
    without a gnomAD homozygote count BS2 left unmarked; PP5 and BP6 only ever offered for
    review; PVS1 applied outside the mtDNA only in a gene of ClinGen's sufficient evidence for
    haploinsufficiency (score 3, from ClinGen's own file or, where that file does not list the
    gene, from dbNSFP's copy), and offered for review there where LOFTEE calls the variant low
    confidence or flags it, it is predicted to escape nonsense-mediated decay, or it loses the
    start codon (offered at Moderate). BA1 (5 % or more) and BS1 (1 % or more) read gnomAD's
    FAF95, or its allele frequency where the annotation has no FAF95.
  - The mtDNA page's frequency criteria: BA1 (0.5 % or more) and BS1 (0.02 % or more) on the
    highest homoplasmic frequency of gnomAD-MT and HelixMTdb; PM2 applied only where the
    homoplasmic and the heteroplasmic frequency are both below 0.002 %. Without them the
    annotation's gnomAD frequency is read, and with none PM2 is offered for review.
  - PM2 for a variant without a gnomAD allele frequency (the owner's decision of 2026-11-13):
    applied, as absent from gnomAD, on chromosomes 1–22, X and Y where the header of the
    callset's annotation declares the frequencies of gnomAD's genomes or joint set (VEP's cache
    counts) and the annotation holds no gnomAD popmax or FAF95 of the variant. Where gnomAD was
    not annotated, or its exomes alone, or on another contig, or a gnomAD allele-frequency field
    lists several different values (the owner's decision of 2026-12-24), it is offered for review
    with the reason. gnomAD's coverage at the position is not read.
  - The reading of a VCF's annotation: in a multi-allelic record each annotation tied to the ALT
    allele it names, the small-variant card and the ACMG dialog naming the allele they read,
    while a filter keeps the record when any of its alleles passes. A score, frequency or count
    whose field lists several different values is read as none, except a score listed per
    transcript with the transcripts' IDs. VEP's `MAX_AF` is shown and frozen apart from gnomAD's
    popmax; the popmax filter reads it only where the annotation has no gnomAD popmax.
  - Criteria never applied together (PS2 and PM6, PVS1 and PP3, …): the dialog keeps one, the
    server refuses both; PM1 and PP3 together at most Strong.
  - The classes other reviews in CoGA give a small variant: the same alleles found across
    families, only of the reader's projects, and their variant-level criteria offered unchecked.
    The same for an SV, found by the overlap rule of the *In CoGA* count.
  - Classifications that reopen with their saved criteria; CNV classifications preserved by
    review edits.
  - The prioritised ranking and its cache keys.
  - ClinVar from CoGA's own weekly release, and never from the callset's annotation (the owner's
    decision of 2026-11-27, B13 of the ClinVar design): the card and the export, the *ClinVar
    status* filter and its exclusion (a variant left out only when every allele of it has an
    excluded status), the P/LP override, the ranking, the genome track, PP5/BP6, the mtDNA status,
    the monogenic NIPT's triage, diagnostic candidates, recurrence filter and artifact list; an
    allele the release does not hold has no ClinVar. The NIPT diagnostic candidates and triage then
    differ from the R NIPT-M v0.7.3 pipeline's, which reads the annotation, where the release does:
    validated again against it (the owner's decisions B11 and B13; QA's V4 sets the scope).
  - The three lists after sign-out (the owner's decisions B10 and of 2026-12-22): the reviewed
    variants ClinVar reclassified since; the variants nobody reviewed that became (likely)
    pathogenic since (two stars or more, in an affected member, within the signed gene panels),
    with those outside the panels counted and the carriers of one recessive variant apart; and
    the variants in genes the Mendeliome gained since, at the cut-offs of the *Phenotype
    priority* preset and fitting the gene's inheritance.
  - The ClinVar (likely) pathogenic small variants nobody reviewed that hold a rare-disease sign-out
    (the owner's decisions of 2026-12-23, REQ-TRACE-016): two stars or more, in an affected member, in
    the genes of the marked searches or on the mtDNA; one copy in a recessive gene without a possible
    second hit, the one-star variants and those outside the marked searches counted. Before the
    validation, count the variants it names per analysis on the laboratory's own data.
  - The gene panels requested for an analysis (the owner's decisions of 2026-12-23, REQ-DIAG-018): the
    page's opening search on the first requested panel; the statement, per panel, of which marked
    searches read which of its genes, against the filters of those searches; the genes named without
    coordinates, against the variants a search of the panel misses; and the one panel of a carrier
    screening in the preset, on the couple page and in the record.
- **Application logic**
  - Monogenic NIPT:
    - **The model:** one fetal fraction; paternally allowed fetal states; the R NIPT-M v0.7.3
      validation's fixed quality filter and model constants; a father called by HaplotypeCaller
      read from his genotype.
    - **The checks:** paternity from how many of the father's homozygous and of his heterozygous
      alleles the plasma shows; the fetal sex from the father's X alleles and the plasma's chrY
      coverage; the maternal-plasma sex profile and the per-target coverage check; the QC gate on
      the expected fetal reads, its bound QA's or provisional, with the targets too thin for it.
    - **The scope:** the analysis's diagnostic gene panel, saved per analysis; calls outside the
      capture targets left out of the estimates; chrX classified by the fetal sex (a son's by the
      hemizygous model), and left unclassified when the sex is not known.
    - **The calls:** the fetal-inheritance probabilities; the de novo triage; the locked
      diagnostic candidates frozen with their criteria; the per-gene recessive fetal status
      (homozygous parents; a son's X-linked genes, one parent's allele of a daughter, and either
      parent's when the fetal sex is not known; the 20–80 % band left undetermined, or not affected
      beside an allele surely not inherited; a variant in its card's gene); an
      allele written as an MNV in one sample and as SNVs in the other.
    - **The artifacts and the report:** the audited artifact list and its import from the
      pipeline's recurrent table, a father's allele protected from it; the list's auto-seed,
      which takes an allele that is an unexplained low-level call (at least 5 alt reads and 1 % of
      the reads, below 25 %) in at least three of the assay's cfDNA samples, an administrator's
      setting, and never one CoGA's ClinVar release calls (likely) pathogenic; each allele's
      recurrence in the assay's other cfDNA samples and the filter on it; a report that says when
      it is incomplete.
  - PGT embryo calls that are uninformative without supporting data; that carry a warning when
    their phasing QC at the ROI falls below its provisional thresholds over the ROI and 1 Mb on
    each side (informative sites, Mendelian error rate, markers on each flank of the ROI on
    each side the call reads); and that are not called where their markers at the ROI mix both
    of a parent's homologs (a trisomy the blocks cannot show), where their markers within
    250 kb of the ROI (with one known parent, at least the nearest 20) disagree with their block there, or where a side the call reads has no
    marker over the ROI and 1 Mb on each side (on a father's one X: his daughter no informative
    site); read from blocks that follow the fewest disagreeing sites, a switch counting as 100.
  - The embryos of a parent sampled twice, recorded under either sample, called from the sample
    the phased file holds.
  - The analyst's conclusion per embryo beside the calls: the same as a call or more cautious, one
    where CoGA made no call with a note, the result for the chromosomes with its range of
    mosaicism, and what the sign-out lists of them (§3.2).
  - The risk-haplotype display: a parent's phase switches undone where the embryos switch
    together, and a short swap in a parent's phase undone where their blocks read through the
    same stretch; a relative of unknown degree coloured along the genome when it is the linked
    member's parent or child, and otherwise at the ROI where both flanks name the haplotype it
    shares; an aunt's or uncle's homolog read from the grandparent it came from, and unknown
    where that one gave the parent one too and is not read; relatives and a donor family's embryos coloured on chrX by their
    recorded sex (a man's one X between the PARs, none passed from a man to his son); the affected
    parent's and the index's statuses from the inheritance model.
  - The mtDNA haplogroup and per-sample mitochondrial imports.
  - Conventional NIPT: a result per target by z-score and fetal-fraction concordance over ccnv's
    segments and QC, with ccnv's effective fetal fraction; no result below the fetal-fraction
    bound; a finding not concordant with the fetal fraction, or of maternal or mosaic origin,
    inconclusive, never high risk; segmental CNVs assessed within ccnv's limits of detection, and a
    claimed target inconclusive rather than low risk below ccnv's arm-level limit of detection; the
    sex chromosomes from ccnv's sex-chromosome call; QA's bounds in the profile
    `nipt_conventional`, a provisional bound named on the result; the warnings of a low fetal
    fraction, ccnv's own and a twin pregnancy; each target marked whether the intended purpose
    claims it, the others shown *outside the validated claim*; the analyst's assessment beside the
    result, asked for at sign-out of each target that is not low risk; the ccnv tracks drawn with the
    lines where a fetal trisomy and monosomy lie at the fetal fraction.
  - Whether the pregnancy of a monogenic or a conventional NIPT lies within the validated population
    (TF-01 §3.1, §3.7): said to be within it only when every fact is stated and none is outside, each
    fact that is not stated named; shown with the result and frozen, without an effect on either.
  - The Sample QC read from sites across every autosome, so sibling embryos read as siblings,
    and its sex check from chrX outside the pseudo-autosomal regions; an embryo's sex check that
    warns of a gain or loss of more than 10 Mb called on its X or Y; each pair compared with
    the relationship the recorded parents give it, to the third degree, and a member linked by
    `related_to=` as a relative of unknown degree. A genotype below GQ 20 is read as a no-call,
    one without a GQ as called. A first-degree pair reads as parent and child where the share of
    sites at which the two are opposite homozygotes (IBS0) is below an eighth of that of the
    family's couples with a child, or below 0.8 % where no couple can serve as that measure, and as
    siblings otherwise.
- **Data integrity**
  - Package imports:
    - the long-read layout;
    - the long-read couple without a PED: its members and their sex from the pipeline's
      folders and TRGT's karyotype, and its one SNV VCF per partner read as one callset, a
      partner without a record at the other's variant read as reference;
    - the PGT pipeline layout, its pedigree the PED at the top of the folder (embryos, the
      index, a relative linked by `related_to=`), and each embryo's segregation table, drawn as
      the parental-origin view of an aneuploid chromosome;
    - the monogenic NIPT pair: one VCF per sample with the father's noise left out, and the
      per-target coverage tables;
    - the conventional NIPT's ccnv output (bins, segments, calls VCF, QC file), refused unless
      the files are one run's result; its plasma, under another sample ID than the monogenic
      NIPT's plasma of the same pregnancy, linked to it as the same individual;
    - the short-read WGS layout: the small variants from the VEP-annotated joint GATK
      HaplotypeCaller callset at the top of the folder (`<family>.GRCh38.annotated.vcf.gz`),
      never from the unannotated callset beside it, stored as direct calls, not as imputed ones,
      with VEP's highest population frequency read under the name this annotation gives it
      (`MAX_AF_VEP_ALL_POPULATIONS`);
    - a package read where it lies, on a share or a bucket mounted as a folder; snapshot/restore.
  - Imports from a watched folder: a package delivered with its package file is imported once a
    superuser has approved it, its warnings acknowledged; only an administrator overwrites a
    family CoGA holds. A file that is missing or of another size keeps the delivery waiting, and
    one whose checksum differs keeps it from approval. The import reads the manifest CoGA makes
    from the package and keeps it with the family's files. A package that changed after its
    check is refused with nothing written; one that changes while it is imported is undone, a
    new family removed and an existing one's data put back, though not a change of its pedigree,
    which stays on the audit trail.
  - A package folder that changes, or goes, after its import: every page of the family names
    what changed, and the sign-out of that analysis, which looks at the folder itself, asks for
    a reason the signed record keeps. An overwrite import ends it, an update does not. Refusing
    the folder's new delivery settles it: the sign-out asks nothing, and the signed record states
    the change with the refusal and its reason. A superuser may confirm a gone folder as archived,
    with a reason; the family page and the signed record then say so.
  - Coverage BEDs that declare whether they hold read depth or a log2 ratio: read as depth
    only when declared so; an undeclared one drawn without an axis.
  - Serialised per-family variant writes.
  - Per-sample and per-source rewrites and deletes that keep every other call; calls from two
    callsets or sources both kept.
  - Concurrent review saves refused when stale.
- **Homozygous stretches and parental origin**
  - Each member's stretches, their total and their share of the autosomes that could be read, on a
    joint callset and on one of one file per sample, where a member without a record at a site has
    a call in the callset and where it has none.
  - The relationships a share can fit, their expected shares computed from the coefficients, the
    sensitive-finding mark from the share of second-degree relatives, no relationship named where
    one chromosome holds half of the length or more, and a stretch that fits a deletion left out.
  - A child's regions of one parent's alleles: a possible uniparental disomy, a region whose depth
    fits a deletion instead, with the SV deletions CoGA holds over it, and a heterodisomy that
    leaves no stretch of its own.
  - Nothing marked, not read (too few calls, no call of the sample, a trio whose Sample QC failed
    or could not confirm it, the parents' samples exchanged with each other) and not assessed (an imputed, plasma,
    carrier-couple or targeted analysis) said apart, each with the fixed sentence.
  - The sign-out gate: a possible uniparental disomy asks for a reason as an unfinished review, a
    stretch or a relationship never does, and the audit trail holds the kind, not the region or the child.
  - The reading frozen in the signed record with its provisional limits, and the Variant summary's
    counts pointing to it.
- **Coverage of the panels' genes**
  - Each gene's status per member (assessed, partly, not assessed) from the per-region depth of a
    whole-genome and of a targeted run, at the lab's or the provisional limits, against the depth
    per base of the same alignments; the order that puts a couple's genes with a pathogenic variant
    in one partner and an incomplete reading in the other first; the reading frozen at sign-out.
- **Review of repeat expansions and Paraphase findings**
  - One review per family and assembly per repeat locus and Paraphase region, with tags, a
    note and a classification on the type's own scale, beside the unchanged automatic status.
  - The calls a classification or the Report tag rests on, frozen and compared at sign-out (a
    re-import, a catalogue threshold or a count correction changes them), and
    counted in the evidence-drift gate.
  - An abnormal call without a review acknowledged with a reason (a count near a boundary
    included, a grey zone alone not), as is any finding whose review is not finished at sign-out:
    still tagged *Review*, sent for validation without an outcome, reported although not confirmed,
    or a locked NIPT candidate nobody assessed.
  - The reviews frozen into the record beside every call
    (docs/repeat-paraphase-review-design.md).
- **Sign-out and the signed record**
  - Who may sign out: a supervisor of the family's project, a superuser or an admin; an
    analyst, a viewer and a reader are refused before any gate, and nothing is written (TF-06
    H15).
  - The frozen snapshot and its drift gates (small variants, SVs and CNVs); the
    sample-integrity, sample-QC, incomplete-import and assembly-scope gates.
  - The analytical outcome the signer chooses, in the words of each application: what is named as
    not fitting each choice (something or nothing on the report; a class 4 or 5 variant, a pathogenic
    expansion or an affected Paraphase region on it or left off it), when a reason is asked, and in a
    carrier screen that a variant one partner carries is not named while a gene both carry one in, an *FMR1*
    premutation, a carrier's Paraphase region and every gene the *Carrier couple* page lists as at risk
    are; that the signed version holds that page as it was at sign-out.
  - The signed view rendered and printed from its frozen record alone.
  - Each reported variant's class, frozen at sign-out as its review shows it on the family page
    (a bare class word in the text, else its class tag, else the text) and shown so on the live
    report and the signed version, with the ACMG or CNV score beside it when that is another
    class; an SV's CNV scoring never shown as its class; a class changed since sign-out, by its
    text alone too, named by the check.
  - The software, annotation, reference, HPO and QC-limit versions it binds.
  - What the analysis looked at, frozen with it: each reported variant's description and
    genotypes; the gene-panel versions the analysis's searches applied; the reference-data
    releases; the repeat-expansion and Paraphase calls with their status; in a PGT family, each
    embryo's call at the ROI as the family page shows it; in a monogenic NIPT family, its NIPT
    results as the NIPT page computes them, signed out from the NIPT report too, with a failed
    NIPT quality check gating the sign-out with the Sample QC; in a conventional NIPT family,
    each plasma's result as the cNIPT page shows it, with its bounds and inputs, a plasma
    without a result or a result on a provisional bound gating the sign-out with the Sample QC;
    and what each coverage track held (read depth, a log2 ratio or unknown) and where it was
    loaded from.
  - A family that holds several analyses (the monogenic and the conventional NIPT of one
    pregnancy; the NIPTs of several pregnancies of one woman, one NIPT analysis per pregnancy,
    keyed by the pregnancy its package names; short-read and then long-read WGS of the same DNA)
    signs each out on its own, its record freezing and checking that analysis's data. Each
    pregnancy keeps its own data, the father's calls among them, so an import of one pregnancy
    replaces nothing of another's, and a package of one pregnancy that lists another's maternal
    plasma or fetus is refused.
  - The report code the EPD report quotes, its check symbol and its lookup.
  - The device label and the build identity.
  - Every review, classification and phenotype change on the clinical audit trail, a
    compound-het pair review, every change of a family's pedigree and members and a family's
    deletion included, and the pedigree's structure versions, append-only and hash-chained per
    family.
- **Reference data** — the gene reference (HGNC register, GENCODE loci, per-source releases),
  dbNSFP 5.4, HPO releases, and T2T-CHM13v2.0 as an optional assembly outside the validated
  scope. A new instance loads HPO's newest release (the one shipped with CoGA where it cannot be
  had) and Monarch's; the annotation manifest names both, HPO's with the SHA-256 of its file, and a
  later start leaves a loaded release as it is.
- **Failures shown as failures** — viewers, tracks, reports, searches and exports show a
  failed or capped request as such, never as empty or complete data. A sample whose sequencing
  QC was not assessed (no limit configured, or no verdict served) reads *Not run* in the
  family members table, never as a pass.
- **Platform** — Python 3.12 and ClickHouse 26.8 LTS under the validated build.
