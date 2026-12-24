# CoGA Technical File — Consolidated Inputs Questionnaire

| Field | Value |
| --- | --- |
| Purpose | Collect every open input (the **🔲 INPUT NEEDED** items) across the technical file in one place, for the CMGG clinical and RA/quality teams to complete. |
| Version | v0.1 DRAFT |
| Owner | ‹CMGG software lead› |
| Date | 2026-06-25 |

> Each group A–F feeds the documents named in its heading; answers are folded into those
> controlled documents. ✅ = answered · ◐ = partly answered · "—" = not yet answered.
>
> The governing SOP `H11.1-OP5` already answers the identifier scheme, the roles, the change
> control and the validation split; the TF documents hold those answers
> ([README §1a](README.md)). What remains is mostly **names and dates** and the
> **per-application clinical comparators and thresholds**.

---

## A. Regulatory & institutional identity → TF-04, TF-05, README
| # | Question | Answer |
| --- | --- | --- |
| A1 | Exact legal manufacturer name & address (CMGG / UZ Gent) for the declaration | ✅ **Center for Medical Genetics, Ghent University Hospital, C. Heymanslaan 10, 9000 Ghent**. 🔲 RA: the accreditation certificate is issued to Universiteit Gent, so confirm which legal person declares ([TF-04 §1](TF-04-declaration-of-conformity.md)). |
| A2 | BELAC ISO 15189 accreditation number and the relevant scope reference | ✅ **351-MED** (ISO 15189 — Medical laboratories). Scope: [351-MED scope PDF](https://ng3.economie.fgov.be/NI/belac/medilabs/scope_pdf/351-MED.pdf). ✅ TF-04 §1 cites the renewed certificate, version 9 (2026-09-11 → 2031-09-10), and scope annex V. 21 (owner, 2026-09-30). 🔲 QA: file a dated copy of both in the CMGG QMS. |
| A3 | Named responsible persons: device owner, quality/RA lead, lab director, (Art. 15 PRRC-equivalent if used) | ✅ Named in the CMGG QMS (KHB, organigram), not in this public repository: the developer and project lead, who is also the lab director; the IT-coördinator; the head of department; the QC-verantwoordelijke (kwaliteitsbeheerder) (confirmed by the owner, 2026-09-30). The independent reviewer is QA, which reviews the changes per release (owner's decision of 2026-10-14, D2). [TF-07 §3](TF-07-software-lifecycle-plan.md) records the developer/lab-director concentration. 🔲 OWNER: TF-07 §3 calls the lab director "Lab director / Head of CMGG"; confirm the titles, and who signs [TF-04 §6](TF-04-declaration-of-conformity.md) as "Head of Center for Medical Genetics". |
| A4 | Confirm device scope: **one device, five applications** (recommended) vs separate files | ✅ **One device, seven applications**: the owner added rare-disorder diagnostics from short-read WGS on 2026-11-18 (TF-01 §3.6) and the conventional NIPT on 2026-11-19 (TF-01 §3.7). |
| A5 | Confirm IVDR Annex VIII risk class to state for transparency (expected Class C) | ✅ **Class C** |
| A6 | Confirm Belgian in-house transitional dates & any national provisions with FAMHP | 🔲 **Open** — to confirm with FAMHP / RA. |
| A7 | Where will the public Art. 5(5)(f) declaration be published? | 🔲 **Open** — publication location not yet decided. |

## B. Intended purpose specifics → TF-01
| # | Question | Answer |
| --- | --- | --- |
| B1 | Monogenic NIPT: gestational-age window & indication criteria | ✅ Gestational age **> 12 weeks**; the validated scope is **singleton pregnancies**. A twin pregnancy can be analysed, outside the validated scope, with the note on every result that a fetal result may be present in one fetus or in more than one (owner, 2026-11-21; [TF-01 §3.1](TF-01-intended-purpose.md), REQ-NIPT-018). |
| B2 | Carrier screening (BeGECS): reproductive vs general indication; gene-list/panel scope & its version source | ✅ **Reproductive** indication. Gene list is a controlled document in the **CMGG kwaliteitshandboek (KHB)**; cite its document ID + version in TF-01/TF-10 when the study is run. |
| B3 | PGT: which sub-scopes are claimed — PGT-M / PGT-A / PGT-SR? | ✅ **PGT-M: PGT for a monogenic disorder**, with the analyst's review of aneuploidy and large structural variants in the embryos tested for it. **Outside the scope:** aneuploidy screening (PGT-A) or a structural rearrangement (PGT-SR) as the request itself, the direct detection of the variant in an embryo, and PGT for a mitochondrial DNA disorder (owner, 2026-12-23; [TF-01 §3.3](TF-01-intended-purpose.md)). |
| B4 | PGT: the exact claims for aneuploidy resolution and structural-variant size (≥10 Mb) | ✅ Aneuploidy: **mosaicism > 35%**. Structural variants: **> 10 Mb**. Both are limits of the review the analyst performs on CoGA's segment, copy-number and APCAD tracks: CoGA has no automatic aneuploidy detector (owner, 2026-10-14; REQ-PGT-008, [TF-01 §3.3](TF-01-intended-purpose.md)). The list of gains and losses beside an embryo's result holds a mosaic only from a higher share of the cells at its provisional bounds (TF-01 §3.3). 🔲 QA and the laboratory director bring the two in line from the TF-10 study (CLIN-95). |
| B5 | Rare-disorder: proband-only and/or trio/family modes in scope? | ✅ **Both** — proband-only and family (trio) analysis. |
| B6 | Supported reference assemblies (e.g. GRCh38 only?) | ✅ **GRCh38 only** for the validated scope. T2T is a future extension and is **out of scope** until separately validated. |
| B7 | Mitochondrial (ONT adaptive sampling): nuclear mito-gene panel & version source; proband-only vs trio/maternal modes; single- vs multi-tissue heteroplasmy scope | ✅ Panel is a controlled document in the **CMGG KHB** (cite ID + version). **Proband-only**, with **maternal/trio** analysis also possible; **multiple tissues** may be analysed. Governed by the CMGG-specific validation dossier. |
| B8 | Conventional NIPT: gestational-age window, singleton/multiple pregnancies, the claims, pregnancies outside the validated scope | ✅ Gestational age **> 12 weeks**; **singleton or twin** pregnancies, one result per plasma (in a twin pregnancy it does not say which fetus a finding concerns). **Claims: trisomies 21, 18 and 13 and the sex-chromosome aneuploidies** (45,X; 47,XXX; 47,XXY; 47,XYY); the other autosomes and the segmental CNVs are shown, marked *outside the validated claim*. **Outside the validated scope:** triplets or more; a vanishing twin; a maternal organ or bone-marrow transplant, or a blood transfusion in the months before sampling; a known maternal malignancy (owner, 2026-11-20; [TF-01 §3.7](TF-01-intended-purpose.md)). 🔲 QA and the laboratory director confirm the rule's provisional bounds before the release candidate. |

## C. Performance evaluation → TF-10, TF-11
| # | Question | Answer |
| --- | --- | --- |
| C1 | Carrier (50 couples): exact validated comparator method + "truth" source; acceptance thresholds | ✅ Comparator = **current gold standard: WES + FraX + SMA + DMD deletions (MLPA) + CYP21A2**. Acceptance: **sensitivity and specificity at least equal to the current method**. 🔲 The current method's figures are in the **CMGG KHB**: cite the document ID, version and figures in TF-10, so the criterion is falsifiable before the study starts. |
| C2 | PGT (100 embryos): comparator (SNP-array / current PGT method) + confirmatory source; acceptance thresholds; aneuploidy & SV detection-limit claims | ✅ Comparator = **current GENType / HOPLA method**. The limits of the analyst's review: those of B4 (mosaicism > 35%; SV > 10 Mb). 🔲 Acceptance thresholds still to be stated numerically. |
| C3 | WGS trios (30): comparator/established-diagnosis source; per-data-type acceptance | — |
| C4 | Monogenic NIPT (30): comparator/known-fetal-genotype source; FF agreement tolerance; concordance threshold; the 30 samples independent of the 22 families of the R NIPT-M v0.7.3 development, with pregnancies below 8 % FF and an artifact list built without them; the QC gate's bound (provisional 40 expected fetal reads); the R NIPT-M version committed and tagged (TF-10 §3.4) | — |
| C4b | Mitochondrial (ONT adaptive sampling): **validation N**; comparator method(s) for mtDNA + nuclear; heteroplasmy-agreement tolerance; tissue scope | — |
| C4c | Conventional NIPT: comparator and its "truth" source; validation N; acceptance criteria per claimed target | ◐ Comparator = **the laboratory's current routine NIPT method on the same plasmas**, with the **confirmed diagnosis** (karyotype, array, birth outcome) of the screen-positives (owner, 2026-11-20; [TF-10 §3.7](TF-10-performance-evaluation-plan.md)). 🔲 The study size N and the acceptance criteria. |
| C5 | Per application: prospective vs retrospective; consecutive vs enriched-for-positives case selection | — |
| C6 | Will an analytical baseline run against a reference material (GIAB/GeT-RM) be included? | ✅ **Yes** — GIAB will be included for analysis and comparison. |
| C7 | PMPF: ongoing concordance sampling frequency & sample size per application | — |

## D. Software lifecycle, V&V, configuration → TF-07, TF-08, TF-09, TF-18
| # | Question | Answer |
| --- | --- | --- |
| D1 | Confirm IEC 62304 safety class (C) and any justified lower-class decomposition | ✅ **Class C**; no lower-class decomposition claimed. |
| D2 | Named role holders incl. **independent reviewer** for Class C | ✅ Holders are from the **CMGG bio-IT group** (authoritative register: KHB + organigram); CoGA's roles are in [TF-07 §3](TF-07-software-lifecycle-plan.md). **Independent reviewer:** **QA** (owner's decision of 2026-10-14). Per release, before the tag, QA reviews every change to the clinical-critical modules and a sample of the rest, and signs off (owner decision; QA to confirm it and record the first review before the RC tag, REG-8; [TF-18 §6](TF-18-change-configuration-management.md)). |
| D3 | Device version / UDI-equivalent scheme & where reference-data versions attach | ✅ Answered by H11.1-OP5: CMGGMC software number **`Sxxxx`** + semantic `x.y.z`; reference-data versions attach via the per-case manifest. Still needed: the **assigned `Sxxxx`**. |
| D4 | Approval to **pin all backend runtime dependencies** to exact versions | ✅ **Approved and implemented.** `backend/requirements.txt` pins every package to an exact, hash-verified version; because the file carries hashes, pip installs it in its hash-checking mode ([TF-08 §A.1](TF-08-soup-register.md)). |
| D5 | Production Postgres & ClickHouse versions; pin container base-image digests | ✅ PostgreSQL 16 (Cloud SQL `POSTGRES_16` on Google Cloud) and ClickHouse 26.8 LTS; every container image is pinned by digest ([TF-08 §A.3](TF-08-soup-register.md)). |
| D6 | Confirm SRS will be produced as a controlled document / requirements register | ✅ Yes — [TF-09a](TF-09a-software-requirements-specification.md) is the SRS, revised under change control (TF-18). |
| D7 | Enforce CI gates as **required status checks** on `main`? (owner + date) | ✅ **Done**: twelve required checks in the ruleset `CoGA_branch_protect`, without the up-to-date requirement. Still open: an administrator can change the ruleset. By the owner's decision of 2026-10-14, a pull request needs no approving review: QA's signed review of the changes per release meets the four-eyes principle instead (a compensating measure for the one-developer team). See [TF-18 §6](TF-18-change-configuration-management.md). |

## E. Security, usability & data protection → TF-12, TF-13, TF-14
| # | Question | Answer |
| --- | --- | --- |
| E1 | Production deployment topology (managed PG/CH, TLS, secrets manager, network isolation, download audit) — owner & target date for S-1…S-8 | ◐ Decided: Google Cloud, codified in `terraform/` and not yet applied ([TF-02 §10](TF-02-device-description.md)); open items and go-live switches in [TF-13 §3](TF-13-cybersecurity.md). Open: owner and target date for the first apply and for each go-live switch. |
| E2 | Vulnerability-disclosure handling with UZ Gent IT security | — |
| E3 | Summative usability evaluation: participant count per user group, schedule, facilitator | — |
| E4 | DPO consultation date; lawful basis & Art. 9 condition confirmation | ◐ A DPIA signed with the UZ Gent DPO exists outside this repository (owner, 2026-09-29). [TF-14](TF-14-dpia.md) is to be reconciled with it, including the lawful basis and the Art. 9 condition, and filed: an open owner and DPO action ([TF-14](TF-14-dpia.md) Status). |
| E5 | Pseudonymization extent within CoGA; retention period; erasure-vs-record-keeping policy | Retention of the request audit and the UI-event log: 10 years and 6 months, the owner's terms, for the DPO and QA to confirm (SEC-6). The rest: — |
| E6 | Supported browser(s) for the IFU minimum-requirements section | — (proposal to confirm: a current Chrome or Edge — the browser tests run in Chromium only, [TF-09d](TF-09d-browser-e2e-verification.md)) |

## F. Post-market & vigilance → TF-16, TF-17
| # | Question | Answer |
| --- | --- | --- |
| F1 | PMS review cadence (e.g. annual) and PMS-report owner | — |
| F2 | PMS quantitative indicators & action thresholds | — |
| F3 | FAMHP in-house-device serious-incident reportability criteria, timelines & channel | — |
| F4 | User intake/support & incident-reporting contact for the IFU | ◐ Problems and incidents are reported as a CMGGMC probleemmelding ([TF-17 §2](TF-17-vigilance-capa.md)); the support contact is still to be named ([TF-15 §7](TF-15-instructions-for-use.md)). |
