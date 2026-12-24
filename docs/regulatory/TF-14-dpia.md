# TF-14 — Data Protection Impact Assessment (DPIA)

| Field | Value |
| --- | --- |
| Document ID | TF-14 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review. A DPIA signed with the UZ Gent DPO exists outside this repository (owner, 2026-09-29); this draft is to be reconciled with it and filed, an open owner and DPO action tracked in the [technical-file sign-off issue](https://github.com/bmenten/CoGA/issues/518). |
| Owner | ‹CMGG software lead + UZ Gent DPO› |
| Approver | ‹UZ Gent Data Protection Officer› |
| Date | 2026-06-25 |
| Basis | GDPR (EU) 2016/679 Art. 9 (special-category data), Art. 35 (DPIA); Belgian data-protection law |

> A DPIA is **required** (GDPR Art. 35): CoGA processes **genetic and health data** (special
> category) on a large scale in a clinical setting. The signed DPIA and this draft's
> reconciliation with it: see Status.

---

## 1. Processing overview
| Item | Description |
| --- | --- |
| Purpose | Clinical genomic interpretation and reporting (diagnosis, screening, PGT, carrier screening) within CMGG. |
| Controller | Ghent University Hospital (UZ Gent) / CMGG. |
| Data subjects | Patients, pregnant individuals + partner, prospective parents/couples, embryos (and, via family/pedigree, relatives). |
| Categories of data | **Special category:** genetic data (variants, genotypes, haplotypes, and the genome-wide copy number of maternal plasma in the conventional NIPT), health/clinical status, phenotype (HPO), reproductive/pregnancy data (the fetal fraction, the fetal sex and the fetal findings of the NIPT; the gestational age at sampling, in weeks and days, and of a closed list the circumstances that can make cell-free DNA misleading: a vanishing twin, an organ or bone-marrow transplant, a recent transfusion or a malignancy of the mother, egg donation); identifiers/pedigree metadata, with the laboratory's request number of each analysis, which links it to the patient in the laboratory system; user account data (staff), and who did what: the searches a staff member marked for an analysis hold their user name, the time, the filters and a name they typed. |
| Processing operations | Ingestion of validated genomic files, storage (Postgres + ClickHouse + file/object store), filtering/analysis/visualization, classification, reporting, audit logging. |
| Hosting / processors | Production target: **Google Cloud**, deployed with Terraform (owner decision of 2026-09-29). The configuration is in `terraform/` and not yet applied, so no patient data is processed yet. Google Cloud will store and process the data as a **processor** for the institution: Cloud SQL, a ClickHouse VM and CMEK-encrypted storage buckets in the configured region (default `europe-west1`), behind an HTTPS load balancer that go-live restricts to institutional networks ([TF-13 §3](TF-13-cybersecurity.md)). Local development uses Docker Compose on synthetic data only. The data-processing agreement with Google is being signed (owner, 2026-09-29). **🔲 OWNER/DPO:** file the signed DPIA and the executed agreement with this file; record the region, any sub-processors and transfers; settle whether Google is a *processor* (this file, TF-02) or a *sub-processor*. |
| Scale & duration | All CMGG cases across the seven applications; retention per clinical/legal record requirements. |

## 2. Lawful basis & special-category condition
- **Lawful basis (Art. 6):** ‹typically Art. 6(1)(e) public-interest task / (c) legal obligation for healthcare — confirm with DPO›.
- **Art. 9 condition:** ‹Art. 9(2)(h) — medical diagnosis, provision of health care/treatment, management of health systems, under EU/Member-State law and subject to professional secrecy — confirm; reproductive screening/PGT specifics to review with DPO.›
- Processing is by/under the responsibility of professionals bound by **professional secrecy**.

## 3. Necessity & proportionality
- **Data minimization:** CoGA processes only the data interpretation needs; of a NIPT's pregnancy and of the mother's health it holds no date, no diagnosis and no free text, only the gestational age and that closed list, which say whether the test is validated for her (REQ-NIPT-022); a search is recorded for an
  analysis only when an analyst marks it, never by itself; project-scoped access limits exposure; query strings and log bodies are minimized or masked ([security-posture.md](../security-posture.md)).
- **Accuracy & integrity:** version-pinned provenance, evidence snapshots, immutable audit and content-hashed sign-out keep records accurate and intact ([clinical-traceability.md](../clinical-traceability.md)).
- **Storage limitation:** the clinical records (the signed analyses, the clinical audit trail,
  the pedigree's versions) are kept and never removed by CoGA. A signed analysis holds the HPO terms
  of the members it read and the family's indications, coded and without the free text typed with
  them, because the classification rests on them. An indication holds the family's causal variants and,
  of a relative or partner who was tested for them, the number of that report and which variant was
  tested, and nothing else of the report (REQ-PGT-016). Their period follows the
  clinical-record obligations ‹define with DPO›. The request audit (`audit_log_events`) is kept
  10 years and the UI-event log (`ui_events`) 6 months: the owner's terms, the defaults of
  `AUDIT_LOG_RETENTION_MONTHS` and `UI_EVENT_RETENTION_MONTHS`, which the DPO and QA confirm
  (SEC-6); a term below its floor (12 and 3 months) is refused at start. A month past its term is
  exported to a checksummed file and then removed by the retention command, run monthly as the
  database owner, which records each removal on the hash-chained clinical audit trail; nothing
  is removed unless it runs ([security-posture.md](../security-posture.md) §2, "Retention").
- **Pseudonymization:** **🔲 INPUT NEEDED** — state how far records in CoGA are pseudonymized or identifiable.

## 4. Data subjects' rights
‹How access, rectification, erasure and restriction are handled, given that signed reports and
audit trails are **immutable** by design, for medico-legal reasons. Reconcile erasure rights with
record-keeping obligations with the DPO. The append-only design has a documented user-unlink
cascade: it nulls `user_id` and keeps the actor record.›

## 5. Security measures
Per [TF-13 Cybersecurity](TF-13-cybersecurity.md): RBAC, append-only audit, authentication,
PHI download scoping, refuse-to-start on default secrets. The open deployment items and
go-live switches of [TF-13 §3](TF-13-cybersecurity.md) are **prerequisites** for processing real
patient data.

## 6. Risk assessment to rights & freedoms
| Risk | Mitigation | Residual |
| --- | --- | --- |
| Unauthorized access to genetic data | RBAC, audit, encryption (S-1..S-8 in TF-13) | ‹…› |
| Re-identification from genomic data | Access control, minimization, professional-secrecy context | ‹…› |
| Incidental findings / familial implications (in the conventional NIPT also the fetal sex, a maternal copy-number change and the targets outside the claim) | Clinical governance, reporting policy ‹CMGG SOP›; the targets outside the conventional NIPT's claim are marked so (TF-01 §3.7) | ‹…› |
| **The relatedness of a child's parents, read from the genotypes** (Sample QC, REQ-QC-012): the share of the autosomes a child's homozygous stretches cover says that its parents are related, and from the share expected of second-degree relatives up (about an eighth of the autosomes) the range of relationships CoGA names holds close relatives. The finding concerns the parents as much as the patient, it is told to nobody by the analysis itself, and it can touch a family far beyond the question asked. The same reading can mark a chromosome as a possible uniparental disomy, which bears on the patient alone. | CoGA names a **range** of relationships and never one, marks the finding sensitive from the second degree and says so on the page and in the signed record, and concludes nothing: *not consanguineous* is never shown. It is seen by whoever may read the family's Sample QC (its project's members), stands on no list page, in no log and in no export of its own, the UI events record a click on it by a fixed name, and the audit trail records only that a reading was shown or that a possible uniparental disomy was acknowledged, with the reason as the signer wrote it: never the region, the child or the relationship, which the signer is told not to name in the reason. The reading is not computed for an application it does not cover. **The laboratory needs a written policy — who may see such a finding, who tells whom, and what is reported — before it is used clinically** (open: CLIN-98; [TF-15 §3](TF-15-instructions-for-use.md) item 15). | ‹… — lab director/DPO› |
| Data integrity / wrong record | Immutable audit, content-hash, provenance | ‹…› |
| Breach (confidentiality) | TF-13 controls + incident process (TF-17) + breach notification per GDPR Art. 33/34 | ‹…› |
| Processing by a cloud provider | Data-processing agreement, EU region, CMEK encryption at rest, TLS in transit, least-privilege service accounts, audit logging (TF-13; `terraform/`) | ‹… — owner/DPO› |

## 7. Consultation & sign-off
- **UZ Gent DPO opinion:** copied from the signed DPIA when it is filed. The governing SOP **H11.1-OP5 §4.2** requires the DPO's advice in the **functional-analysis** phase whenever personal data is processed, so DPO consultation is a standing step of CoGA's lifecycle, not a one-off.
- Prior consultation with the supervisory authority (Belgian DPA) **only if** a high residual risk cannot be mitigated (Art. 36) — ‹assess with DPO›.
- Review on material change to processing or device (TF-18) and at the PMS cadence (TF-16).
