# TF-15 — Instructions for Use & Labelling

| Field | Value |
| --- | --- |
| Document ID | TF-15 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review |
| Owner | ‹CMGG software lead + clinical lead› |
| Approver | ‹Lab director› |
| Date | 2026-06-25 |
| Basis | IVDR Annex I §20 (information supplied with the device) |

> The IFU is the controlled "information for safety." For an internal web application the
> "label" is the in-app identification (version, manufacturer, in-house-IVD statement). This
> IFU is the reference manual; the in-app user guide (`/docs`) and the in-app reference docs
> (`/docs/reference/<slug>`) complement it. Content comes from TF-01, TF-02, TF-06,
> TF-10/11, TF-13.

**In short.** CoGA supports your interpretation; it never replaces it. Its sign-out is the
analytical sign-off; the clinical report is signed in the EPD (§3 item 2).

- **Always:** check the QC signals before you trust a derived call (§3 item 5); review the
  Sample QC before you sign out (§3 item 7); deal with every sign-out warning (§4).
- **Never:** use CoGA outside its validated scope (§3 item 6), use the ancestry PCA clinically
  (§3 item 10), or report a clinical problem on GitHub (§7).

---

## 1. Device identification (label)
- **Name:** CoGA — Comprehensive Genomic Analysis.
- **Version / build:** ‹X.Y.Z (git ‹hash›)›: the version and short commit of the running build, as `/api/version` reports it. The footer of every page and of every report (family and NIPT) shows it: *Software: CoGA X.Y.Z (‹hash›)*. A report fetches it each time it opens, so its footer names the build that produced the page. If the version cannot be loaded, the report footer says so and a printout starts with *Incomplete*. The build that signed a version is frozen into that version and shown in its sign-out block.
- **Manufacturer:** Center for Medical Genetics Ghent (CMGG), Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent — **in-house IVD per IVDR Article 5(5); not CE-marked; for internal CMGG use only.**
- **In-app label:** the footer of every page, the sign-in page included, reads:

  > CoGA, Comprehensive Genomic Analysis · Version X.Y.Z (‹hash›)
  >
  > In-house IVD per IVDR Article 5(5) · Not CE-marked · For internal CMGG use only
  >
  > Manufacturer: Center for Medical Genetics, Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent

  Every report footer repeats the last two lines after its software line. The words *In-house IVD* stand in for the IVD symbol. The wording is set in `frontend/src/lib/deviceLabel.ts`; a change to it is a change to the label ([TF-18](TF-18-change-configuration-management.md)).

## 2. Intended purpose & users
Full statement in [TF-01](TF-01-intended-purpose.md). Decision-support software for genomic
interpretation across seven clinical applications: monogenic NIPT screening, expanded carrier
screening (BeGECS, long-read), PGT for a monogenic disorder (shallow WGS), rare-disorder
diagnostics (long-read), rare-disorder diagnostics (short-read whole-genome sequencing), combined
mtDNA + nuclear mitochondrial-disease testing (ONT long-read adaptive sampling), and conventional
NIPT screening (trisomies 21, 18 and 13 and the sex-chromosome aneuploidies, from the copy number
of maternal plasma): filtering, visualisation and interpretation of the results, and their
traceability up to the closed, frozen analysis. **For use by trained clinical laboratory
professionals only**, in an ISO 15189-accredited laboratory.

## 3. Warnings, limitations & contraindications (from TF-01 §4)
1. **Decision support only** — every result must be reviewed by a qualified professional; CoGA does not issue an autonomous diagnosis.
2. **Sign-out in CoGA is the analytical sign-off, not the medical one** — **Sign out report** is a supervisor's sign-off: it closes the analysis and freezes it into a signed version. The clinical report is drafted and medically signed in the hospital's electronic patient record (EPD), outside CoGA. It refers 1:1 to the signed version it rests on: one report, one signed version. An amended analysis is a new signed version; a report that rests on it refers to that version. CoGA does not see the EPD report and does not check it against the signed version (TF-01 §4 condition 8, [TF-02 §3](TF-02-device-description.md)).
3. **Validated upstream pipeline required** — CoGA processes outputs of separately validated or accredited wet-lab and bioinformatics workflows; it does not detect all errors in its inputs.
4. **Screening vs diagnosis** — NIPT (monogenic and conventional) and carrier-screening results are screening; at-risk findings require confirmatory diagnostic testing.
5. **Inferred genotypes** — the NIPT fetal genotype and the PGT embryo haplotype are inferred, not observed; a PGT's calls may rest on relatives who were tested, for a recessive disorder and for a dominant one whose affected grandparent was not sequenced; the user checks their reports, and the record of that grandparent, as CoGA cannot see a wrong status, a test for another variant or an exchanged sample; the conventional NIPT reads the fetal copy number from the plasma's, at its fetal fraction. **Check the QC signals** (fetal fraction & CI, informative-marker count, Mendel-error rate, recombination proximity; for the conventional NIPT, the fetal-fraction estimates, the limits of detection and ccnv's warnings) before trusting a call.
6. **Validated scope only** — use CoGA only within the validated panels, assays, assemblies and populations (TF-11); use outside them is off-label. The validated reference assembly is **GRCh38**: a family on any other assembly is labelled *Not validated for clinical use* and its report cannot be signed out.
7. **Sample identity & data integrity** — **review the Sample QC** before sign-out to confirm sample identity and rule out sample swaps (checks listed in TF-01 §4 condition 7). For mitochondrial cases, also compare the samples' mtDNA haplogroups. This review is mandatory for family/trio and combined mtDNA/nuclear (mitochondrial) cases. CoGA blocks sign-out when a Sample QC check fails or cannot be verified, unless you record a reason. The Sample QC shows an estimate of the contamination of each sample with directly called nuclear genotypes (none for imputed genotypes, a maternal plasma or a monogenic NIPT's calls) without judging it (no cut-off is validated): compare it with samples of the same sequencing, depth and caller. A low estimate does not rule contamination out: much foreign DNA reads low, a sample of few reads a site reads low, and a parent's or a child's DNA reads about half. An excess of Mendelian errors, or heterozygous calls on a male's X outside the pseudo-autosomal regions, can be a sign of it, and a pass does not rule it out (TF-01 §4 condition 7).
8. **Authorised personnel only** — sign out an analysis in CoGA only if the laboratory has authorised you to. CoGA lets only a supervisor of the project, a superuser or an administrator sign out (an analyst, a viewer and a reader cannot). An administrator gives the supervisor role to the personnel the laboratory has authorised; CoGA does not check that authorisation itself. It records who signed each version in the signed record and the audit trail (TF-06 H15). The medical sign-off of the clinical report is given in the EPD, under its own signing rights. **Lock your computer when you leave it**, and never work in a colleague's session: whatever is done in an open session is recorded under its user's name, a sign-out included. CoGA locks itself only after an hour without use, in every tab, and then asks for your password again.
9. **Not for** primary variant calling, somatic/oncology use, patient/home use, or non-accredited settings.
10. **Ancestry PCA is exploratory** — the *Ancestry (exploratory)* section of Sample QC shows genetic similarity to public reference populations, not ancestry or ethnicity. It is outside the intended purpose and not validated: do not use it for any clinical interpretation or report. It is never part of the sign-out or the signed record (TF-01 §4).
11. **Conventional NIPT: the claim and the population** (TF-01 §3.7):
    - The validated claim covers **trisomies 21, 18 and 13 and the sex-chromosome aneuploidies**. The other autosomes and the segmental CNVs are shown marked *outside the validated claim*, on the cNIPT page, the report page and the signed record: they are not validated results.
    - The validated population is pregnancies of more than 12 weeks, singleton or twin. Outside it: triplets or more, a vanishing twin, a maternal organ or bone-marrow transplant or a blood transfusion in the months before sampling, and a known maternal malignancy.
    - Read the line on top of the page and of the report before you sign: it says whether the pregnancy is within that population, outside it, or not known to be within it, with each fact that is not stated (REQ-NIPT-022). CoGA only shows it: it asks nothing and holds no sign-out. Egg donation is not mentioned in the validated population, so it reads as not known. Correct a wrong or missing fact on the page (*Correct the facts*); the number of fetuses is the package's.
    - Check a warning that ccnv's twin setting contradicts the number of fetuses in the package against the request (REQ-CNIPT-009).
    - A twin pregnancy gives one fetal fraction and one result, which does not say which fetus a finding concerns.
    - The cfDNA is mostly placental: a result may reflect the placenta rather than the fetus (confined placental mosaicism), and a maternal copy-number change or mosaicism can underlie a finding.
    - A high risk requires confirmatory diagnostic testing; a low risk does not exclude an aneuploidy.
    - The rule's bounds are QA's. A result that rests on a provisional bound says so: provisional bounds are not validated.
12. **Monogenic NIPT: multiple pregnancies** (TF-01 §3.1) — the validated population is **singleton pregnancies of more than 12 weeks**; multiple pregnancies are **outside the validated scope**. A twin or higher multiple pregnancy can still be analysed: every result of a pregnancy whose package names two or more fetuses carries the note that a fetal result may be present in one fetus or in more than one, and that the analysis cannot tell which. The note says it does not apply to a monozygotic twin, whose fetuses share one genotype; CoGA is not told the zygosity. The parents' carrier status is read as in a singleton pregnancy (REQ-NIPT-018). In a multiple pregnancy chrX outside the pseudo-autosomal regions is left unclassified: one fetus's signals say nothing of another's X. The line on top of the page and of the report says whether the pregnancy is within the validated population, as for the conventional NIPT (item 11, REQ-NIPT-022). The population does not mention a vanishing twin, a transplant, a transfusion or a malignancy of the mother, or egg donation: a pregnancy with one of them reads as not known to be within it.
13. **Monogenic NIPT: what a result without a finding says** (TF-01 §3.1):
    - It is reliable only when the QC gate on the expected fetal reads passes (median target depth × FF/2 of at least the bound; REQ-NIPT-021). Below it a fetal-specific allele may be missed: consider a redraw. The bound is QA's; until QA sets it, the provisional value applies and CoGA says so.
    - It covers the analysis's diagnostic gene panel. A gene without a capture target is not tested, and a target too thin for the gate is counted in the coverage check.
    - It does not cover large indels and VNTRs, repeat expansions, HLA, paralogous genes or poorly captured targets.
    - The maternal allele's inheritance is the least certain inference, above all at a low fetal fraction: the diagnostic candidates list every rare, protein-altering maternal allele with its probability, rather than narrowing on it. A recessive gene whose inheritance lies between 20 % and 80 % is left undetermined.
14. **PGT: a monogenic disorder only** (TF-01 §3.3):
    - Do not use CoGA for a PGT whose request is aneuploidy screening, or a translocation or other structural rearrangement, without a monogenic disorder. The chromosomes are reviewed in the embryos tested for a monogenic disorder (§4).
    - An embryo's result is derived from the family's haplotypes and pedigree. CoGA does not test the embryo for the family's variant: *Unaffected* says that the embryo did not inherit a disease haplotype, not that the variant was looked for and not found. Name the family's causal variants on the indication. CoGA gives no genotype of an embryo at them. Where the embryo's alignment was imported, you can look at its reads at the variant: **Reads** beside its call opens them. An embryo is sequenced at a low depth: few reads, or none with the variant, do not show that it is free of it.
    - A disease haplotype can rest on the carrier test of a relative or a partner. Enter on the indication the report's number of each such test and which causal variant was tested, from the report itself: the *Embryo results* table lists whose tests the calls rest on, and the sign-out waits until each is recorded. CoGA cannot check what you enter against the report.
    - CoGA gives no result for a mitochondrial DNA disorder in an embryo. The level of a variant that the mtDNA page or the signed record shows for an embryo is not one.

15. **Homozygous stretches and parental origin are a pointer** (TF-01 §3.4, §3.6) — for an
    analysis of a whole genome the Sample QC shows each member's long homozygous stretches, the
    relationships of that member's parents their share can fit, and the regions where a child
    shows one parent's alleles alone. Read it as a pointer and nothing more:
    - CoGA names a **range** of relationships, never one, and never says that parents are
      unrelated. From the share expected of second-degree relatives (about 12.5% of the
      autosomes) the reading is marked a **sensitive finding**: follow the laboratory's written
      policy on who may see it, who is told and what is reported. **Until that policy is written,
      do not use the finding clinically** (TF-14).
    - A region marked **possible uniparental disomy** is confirmed by another method; CoGA asks
      you for a reason at sign-out because no review in CoGA finishes it. The audit trail keeps the
      reason as you write it, so name neither the region nor the child in it. Where the depth is low
      the same region fits a **deletion** of the other parent's copy, and CoGA says so.
    - An empty result rules out neither uniparental disomy nor related parents. Mosaic uniparental
      disomy is not seen, stretches and regions under 5 Mb and chromosome X are not read, and a reading that
      was **not read** (with its reason) or **not assessed** is not the same as one that marked
      nothing. The sentence beside each result says which it is.
    - The limits are **provisional** until the study of known cases confirms them (TF-10 §3.8).
      They change no QC verdict and no status.

## 4. Instructions for safe use (per application)

**Every application, before you sign out** (*Sample-integrity QC*, `/docs/reference/sample-qc`;
*Report traceability & sign-out*, `/docs/reference/clinical-traceability`):

- Review the Sample QC (§3 item 7). For a whole genome it also holds the homozygous stretches and
  the parental origin, a pointer the laboratory's policy governs (§3 item 15).
- Where the package delivered a depth per gene, read *Gene coverage*: a negative result in a gene
  that was partly or not assessed does not rule a variant out there. The depths are means per region,
  so a drop within a region does not show. Until the laboratory sets the limits, they are provisional.
- Read the repeat loci and Paraphase regions *without an answer*, named on their pages and in the report:
  the absence of a finding there is not a normal result. A locus of the catalogue that is not listed
  has a call in every member with calls, however few reads it rests on.
- After typing a gene in a filter, read the line above the results: it says which gene a former name
  was read as. *No gene has this name* means that only that exact name was searched: an empty list then
  says nothing about a gene.
- Deal with each warning the sign-out shows. It holds the sign-out until you acknowledge it with
  a reason, which the signed record keeps: evidence drift; a failed or unverifiable Sample QC
  (for monogenic NIPT, also a failed quality check; for the conventional NIPT, a maternal plasma
  without a result or a result that rests on a provisional bound); an incomplete import; a
  package folder changed after its import, unless a superuser refused its new delivery; a finding
  whose review is not finished (or finish it): an abnormal repeat or Paraphase call, a NIPT
  diagnostic candidate, or a small variant that puts a
  screened couple at risk, that nobody reviewed; a conventional NIPT's target that is not low risk and
  nobody assessed; a finding still tagged *Review* or sent for validation without an outcome; or a
  reported one whose validation did not confirm it.
- In a rare-disease analysis the sign-out also lists each small variant ClinVar calls pathogenic or likely
  pathogenic, with two stars or more, that nobody reviewed, in the genes of the marked searches and on
  the mtDNA. Open each one and classify it, tag it (*Excluded* when it plays no part) or add a note. Read
  what the dialog says it does not name: one copy in a recessive gene, variants with fewer than two stars,
  and those outside the marked searches. A *possible secondary finding* lies in a gene of the ACMG SF
  list; what is reported of it is the laboratory's policy. The list does not hold SVs, repeats,
  Paraphase results, or variants ClinVar does not know or the callset does not hold. *Could not be checked*
  and *Not checked* do not mean that there are none.
- Mark the searches the analysis rests on (**Mark this search for the analysis**, on the small-variant
  and the SV page) and read them on the report before you sign out: the genes of the small-variant ones are
  those in which the sign-out names a ClinVar pathogenic variant nobody reviewed. CoGA marks nothing by
  itself and does not ask for a marked search. A marked search says what was searched and how many variants that
  returned, not that they were looked at. When it says that the family's variants or pedigree changed
  after it was marked, open it, look again and mark it again.
- When the request asks for a gene panel, set it under **Requested panels** in the top card of the family. The
  variant pages then open on it: a variant outside it is not shown until you search the **Mendeliome** or
  clear the filters. Read **Requested gene panels** on the report before you sign out: which marked searches
  read the panel, the genes none of them reads, those not read deep enough, and those without coordinates,
  where a panel search can miss a variant. The sign-out does not ask about it. A gene that was searched was
  read with that search's filters: it is not shown to be without a pathogenic variant.
- Choose the outcome of the analysis yourself: CoGA proposes none. It is the analytical outcome; the
  medical conclusion is made in the EPD. When CoGA names something that does not fit your choice, such
  as a class 4 or 5 variant that is not on the report, or a gene *At risk* on the *Carrier couple* page,
  check it before you give a reason. *No reportable finding* does not exclude a disease: read it with the
  gene coverage and the gene panels. When the data do not support a conclusion, choose *Inconclusive*. A
  PGT and a conventional NIPT are not asked.
- In a PGT, the sign-out lists the embryos without a conclusion, those whose conclusion was made of an
  earlier result, and those the analyst concluded on where CoGA made no call, with what was concluded and
  by whom. Look at each of the last before you give the reason: CoGA has nothing there to check it against.
- Signing an analysis out again makes a new version, for which you give a category and a reason. Its
  page lists what changed since the version before it: use the list to see what to revise in the EPD
  report, and refer there to the new report code.
- A family on an assembly outside the validated set, or with an import queued or running,
  cannot be signed out at all.

**Per application:**

- Monogenic NIPT — see the in-app reference *Monogenic NIPT (cfDNA)* (`/docs/reference/monogenic-nipt`). Read the quality checks first (FF and CI, the expected fetal reads, paternity, fetal sex, the maternal-plasma sample, target coverage). After a failed QC gate, read a result without a fetal-specific allele as not reliable. After a failed paternity check, do not read the variants (another father, or a sample or file mix-up). Then read each variant's inheritance probability, not only its category, and the category-8 dropout. Before acting on a de novo candidate, confirm that it is absent in the father and check its reads.
- Conventional NIPT — see the in-app reference *Conventional NIPT (cell-free DNA)* (`/docs/reference/conventional-nipt`). Read the fetal fraction and the warnings first (a low fetal fraction, ccnv's warnings, a twin pregnancy), and any bound marked provisional. Then read chromosomes 21, 18 and 13 and the sex chromosomes, the claimed targets, each with its reasons and findings; read the other autosomes and the segmental CNVs as findings outside the claim. Before acting on a finding, check it in the chromosome view (its implied fetal fraction and origin against a maternal copy-number change or mosaicism). Assess each target that is high risk, inconclusive or without a result (**Assess**, on the cNIPT page): agreed, a maternal or mosaic signal, a technical artefact, or a repeat needed, with why. A high risk calls for confirmatory diagnostic testing (§3 item 11).
- PGT — see *Haplotype segregation analysis* (`/docs/reference/haplotype-segregation`). Read informative markers, Mendel errors, recombination near the ROI, "uninformative" results and donor-family limits. Judge each embryo's aneuploidy and large (>10 Mb) structural variants yourself, on its segment, copy-number and APCAD tracks in the genome overview and the chromosome view: CoGA makes no automatic aneuploidy call (TF-01 §3.3). The *Embryo results* table, on the family page and on the live report, lists each embryo's gains and losses of more than 10 Mb beside its calls (*Copy number*). *Combined* reads the indications only: read the copy number of an embryo that is *Unaffected* too. *None of more than 10 Mb called* does not mean normal chromosomes. Read the limits under the table, open the shorter calls, among which a trisomy cut into pieces stands, and look at the tracks: triploidy, a balanced rearrangement and a mosaic below the limits are not listed. At the provisional bounds the list holds a third copy from about 55% of the cells on and the loss of one of two copies from about 43% on, by calculation: look for a lower mosaic on the tracks, whose standard colours do not mark it either. What CoGA does not test in an embryo: §3 item 14. Then conclude on each embryo (**Conclude**, in the *Conclusion* column on the family page): a genetic result at each indication and a result for the chromosomes. CoGA proposes neither, and offers only a result that is the same as its call or more cautious; an embryo called at risk cannot be concluded unaffected. Say in the note why, where you differ from the call or where CoGA made none, and what you saw of the chromosomes. *Suggestive of mosaicism* is by its range: below 50% of the cells, or from 50%. *No abnormality seen* holds within the limits stated beside it only, and a biopsy is not the whole embryo. A conclusion marked *made of an earlier result* no longer stands: conclude again. Whether an embryo is transferred is decided in the clinical report, not in CoGA.
- Carrier screening — couple-wise at-risk interpretation; reportable-variant confirmation. The *Expanded carrier screening* preset lists, on the gene panel requested for the screening, else on the one named *BeGECS v3* in CoGA (its current version), the genes in which both partners carry a high- or moderate-impact variant below 5% in gnomAD, popmax included (ClinVar P/LP whatever its frequency or impact), and either partner's X-linked variant on its own; it leaves out ClinVar benign and likely benign variants. Check the *Gene panel* chip: without a requested panel and without a panel of that name the preset sets none and the screen reads every gene. That list reads small variants only: read the couple on the *Carrier couple* page, which adds the SVs, Paraphase results and repeats. Read first what was not read in each partner: a gene named there is not a gene without a finding. *At risk* rests on findings known to cause disease; judge each gene *To assess* on its findings' own pages, and complete what was not read or state it in the report. The page does not see two copies of *SMN1* on one chromosome (2+0), nor a condition from one variant in each of two genes (*GJB2* with a deletion of *GJB6*), and gives no residual risk.
- Rare-disorder — multi-data-type review (SNV/SV/repeat/Paraphase/mtDNA); ACMG classification is overridable (*Semi-automatic ACMG classification*, `/docs/reference/acmg-classification`). An inheritance filter reads a member without calls in the analysis as reference: when the small-variant list names members without calls (a proband-only long-read analysis beside its parents), a variant the de novo / dominant filter keeps may be inherited from them. Before acting on a de novo variant, look at the reads of both parents in IGV: CoGA warns of reads of the variant in a parent called reference, but a parent without a warning is not shown to be clean. An SV or CNV without a matching call in the parents is not shown to be de novo, whatever its caller, unless its inheritance says *de novo* (NeedlR only): read each parent's depth over it and look at their tracks before you score section 5 of the CNV classification. Before you tick a row CoGA suggests from a region or gene ClinGen scores 3, check the call, its ends and the share of the region it covers: a region covered for 90 % can lack the gene that matters. Some of these regions have reduced penetrance, so a class of Pathogenic that rests on one is not a prediction for the patient. Read what section 2 says it could not match or read. Before you read a CNV as inherited, compare the place of the parent's call with the child's. A small variant marked *One of two alleles (recessive disease)* is one copy in a gene known for recessive disease alone: do not set it aside for that, but look for a second change (*Look for a second variant*, then the gene's SVs, repeats and poorly read exons), and check whether a dominant disease of the gene is described. No mark does not mean that one copy is enough. A pathogenic repeat call marked *One of two alleles (recessive disease)*, in amber, does not explain the disease on its own: look for a second hit in the gene's small and structural variants, which the repeat page does not do, and check the reads of each allele, since a second expansion can go uncalled. A repeat allele of a child *in neither parent* is not shown to be new: a long allele of a parent can go unread, so check the reads in the child and both parents, and then the samples and the pedigree. Two variants of a gene, one of them an SV, paired as *Not resolved by reads or segregation* may lie on one copy of it, and two SVs may be parts of one event: check the SV in its tracks and establish the phase before you read the two as a recessive cause. The SV page names a small variant only within the cut-offs of the *Compound het* preset: an SV without a second hit there does not show that the gene has none. The number of loci at which the alleles fit the parents is a check on the repeat file, not a proof of parentage.
- Mitochondrial (ONT adaptive sampling) — review the complete mtDNA (heteroplasmy %, maternal transmission, haplogroup) **and** the nuclear mito-gene panel together; **review the Sample QC and compare the samples' haplogroups** before sign-out.

‹To add: step-by-step operating instructions per application, referencing the in-app user
guide. For each: required inputs, how to set up the family/pedigree, how to run and read the
analysis, and **how to interpret each QC/warning signal and what to do when it fires.**›

## 5. Interpretation of results & residual risks
Outputs are candidates and pre-evaluations with QC. TF-06 lists the residual risks the user
must know (e.g. a missed variant if a filter is too aggressive, uninformative or ambiguous
calls, drift if reference data changed). The provenance footer and drift indicators support
correct interpretation.

A signed case opens on its signed version, rendered and printed from the frozen record. That
version is the signed-out analysis, which the clinical report in the EPD refers to
(§3 item 2). It holds:

- each reported variant's description as the analyst reviewed it (gene, HGVS, consequence,
  genotypes);
- in a PGT family, the analyst's conclusion on each embryo, with who concluded; then the embryo
  calls, with each embryo's gains and losses of more than 10 Mb and the limits they were called with;
- in a monogenic NIPT family, the NIPT results (of its candidates, those tagged for the report);
- in a conventional NIPT family, each maternal plasma's result per target as the cNIPT page
  showed it, each target outside the claim marked so and with its assessment, with the bounds it
  applied and its inputs.

It does not hold the population frequencies and in silico predictions the live report shows,
the segregation, or the gene and phenotype context; the page says so. The live report shows
those from current data. It is labelled as not the signed version, on screen and in print,
and says when it no longer matches the signed version.

## 6. Minimum IT & security requirements (IVDR Annex I §16.4)
Operate CoGA only in the UZ Gent/CMGG Google Cloud project built from `terraform/`
([TF-02 §10](TF-02-device-description.md)), with the go-live switches of
[TF-13 §3](TF-13-cybersecurity.md) on. That gives: TLS at the load balancer and to the
datastores; encrypted datastores; secrets in a secrets manager; datastores on a private
network with no public address; access only from institutional networks, with institutional
identity; and operational logging. **Supported browser:** 🔲 to confirm (INPUTS E6) — proposed:
a current Chrome or Edge, the Chromium browsers the browser tests use
([TF-09d](TF-09d-browser-e2e-verification.md)).

## 7. Manufacturer & support
- Report a problem or incident as a **CMGGMC probleemmelding** ([TF-17 §2](TF-17-vigilance-capa.md)): **Report a problem**, in the footer of every page and on the *New features* page, opens that route. Do not report a clinical problem on GitHub ([SECURITY.md](../../SECURITY.md)).
- The route is set at frontend build time: `VITE_PROBLEM_REPORT_URL`, which the Google Cloud build takes from the repository variable `COGA_PROBLEM_REPORT_URL` ([deployment-gcp.md §10](../deployment-gcp.md#10-cicd-the-normal-path)). A clinical build never links the public GitHub issue form: without the route, it shows no problem-report link. **🔲 OWNER:** give the CMGGMC route for `COGA_PROBLEM_REPORT_URL`, and name the CMGG support contact: ‹contact›.
- Reference: the in-app user guide (`/docs`), the in-app reference docs and this technical file.

## 8. Revision
The IFU is updated on any change to intended purpose, limitations, validated scope or
operating requirements (TF-18). Its version tracks the device version.
