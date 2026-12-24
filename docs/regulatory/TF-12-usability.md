# TF-12 — Usability Engineering File

| Field | Value |
| --- | --- |
| Document ID | TF-12 |
| Version | v0.1 DRAFT |
| Status | Draft for internal review |
| Owner | ‹CMGG software lead + a clinical lab geneticist (user rep)› |
| Approver | ‹Lab director› |
| Date | 2026-06-25 |
| Standard | IEC 62366-1:2015+A1:2020; supports IVDR Annex I §5 & §16 |

> Usability engineering here targets **use errors that could lead to a wrong clinical
> conclusion**. It shows that intended users can operate CoGA safely, and that the
> safety-critical interactions (acting on QC warnings, sign-out, drift acknowledgment) are not
> error-prone.

---

## 1. Use specification (62366-1 §5.1)

| Element | Specification |
| --- | --- |
| Intended user profile | Trained clinical laboratory geneticists, molecular biologists and clinical scientists; experts in variant interpretation; not patients. |
| Use environment | ISO 15189-accredited clinical genetics laboratory; desktop workstation; professional use, not time-critical (no emergency use). |
| Operating principle | Filter, visualize and interpret validated genomic data; review and confirm pre-evaluations; a supervisor signs out the analysis (the analytical sign-off, which closes and freezes it). The clinical report is drafted and medically signed in the EPD, outside the device. |
| Frequency/training | Routine professional use; users trained and competency-assessed under the ISO 15189 QMS. |

## 2. User interface characteristics & primary operating functions

Primary functions (those users perform to reach a clinical conclusion): apply and adjust
filters; review candidate variants and annotations; run and read the application-specific
analysis (NIPT categories, the conventional NIPT's result per target, PGT embryo calls, SV/CNV);
read QC signals; classify (ACMG, overridable); tag and note; **sign out / amend**; acknowledge
evidence drift.

## 3. Hazard-related use scenarios (62366-1 §5.3–5.5)

Derived from the risk file (TF-06): the scenarios where a **use error** could cause harm.
The summative evaluation must cover each of them.

| ID | Hazard-related use scenario | Linked hazard | UI risk control |
| --- | --- | --- | --- |
| U1 | Analyst overlooks a low fetal-fraction / wide-CI warning and trusts a NIPT category call | H6 | FF gauge, CI and low-confidence flag shown prominently; a fetal fraction that could not be loaded is reported as such on the NIPT page and report, never shown as "no estimate" or a count of 0 |
| U2 | Analyst trusts a PGT embryo call despite recombination near the ROI, sparse informative markers, or missing embryo data at the ROI | H5 | Raw-marker overlay, informative-marker count, recombination warning, explicit "uninformative"; an embryo without its own haplotype across the ROI reads "uninformative", with a missing-data warning; the one exception, the son of an egg donor stated not to be a carrier (X-linked recessive), carries a warning that no haplotype or marker shows his X and his call rests on the statement; the risk haplotype is distinguished by line style, not colour alone, and drawn only on the ROI's chromosome; embryo calls that could not be loaded show the load failure and no table of calls, never calls without warnings |
| U3 | Supervisor signs out while evidence has drifted, without realizing it | H8 | Drift badge; sign-out is blocked until the drift is acknowledged with a reason; a drift check that could not be made is reported as such, not shown as "no drift" |
| U4 | Analyst misreads the filter funnel and believes nothing was dropped when variants were filtered out | H1 | Explicit drop counts at each funnel stage; a track with more than it can draw says "too many to display" instead of drawing part of the view; an empty view says "no region in view"; an unreadable location filter is refused, never partly applied; the NIPT search applies the filters it shows |
| U5 | Analyst signs out the wrong variant / wrong candidate set | H10 | Clear "report"-tagged set; a signed version is shown and printed from its record; the live report is labelled as not the signed version and says whether it matches the latest; audit trail; a report whose family or reported variants could not be loaded is not shown; a part that could not be loaded marks the printout incomplete |
| U6 | Analyst misreads a Mendel-error/QC flag indicating sample swap | H4 | Mendel-error rate per child with guidance; on the pedigree each sample's QC verdict is a ring whose line and badge (✓ ! ✕) distinguish pass, warn and fail, keeping the affected and carrier fills; sign-out blocked on a failed or unverifiable Sample QC until a reason is recorded (REQ-TRACE-012) |
| U7 | Analyst acts on data from the wrong assembly/panel/assay scope | H12 | Assembly/assay context displayed; sign-out refused off the validated assembly (GRCh38), with a "Not validated for clinical use" label on the family and report pages; panel coordinates scoped per assembly; if the project catalogue cannot be loaded, the pages say the validated scope is unconfirmed and the report is not prepared |
| U8 | Analyst loses half-finished review or ACMG input through a stray backdrop click or Escape, a reload, another page or an expired or locked session, or two reviewers overwrite each other's classification | H3, H9 | Clinical dialogs (review, ACMG, family-member and QC cut-off among them) ask before discarding unsaved input, respond to Escape as soon as they are drawn, trap focus and ignore a text-selection drag onto the backdrop; leaving a page with unsaved work asks first, and an expired or locked session keeps it to be saved after a new sign-in (REQ-UI-010, REQ-SEC-009); a save against a review changed since it was loaded is refused and the current review shown, and so is a save of a case's status, assignee or reviewer made from a case a colleague has changed since (REQ-TRACE-010) |
| U9 | Two workstations colour the same coverage differently (per-browser gain/loss thresholds) and the analyst reads a CNV call from the colour | H1, H7 | The chart always shows the thresholds in use and marks custom (this-browser) values; Settings explains the scope and resets them |
| U10 | Analyst misjudges how strong an ACMG total is, reading the points as a linear probability (a VUS of 5 points as nearly pathogenic) | H3, H10 | The ACMG score bar places the points on the Tavtigian model's posterior-probability scale (prior 0.10): Benign and Pathogenic as end caps at 0.1% and 99%, one cell per VUS point, ticks at the class boundaries and at each VUS point's probability, and the arrow in the current total's cell (REQ-UI-003) |
| U11 | Analyst reads a conventional-NIPT result of a target outside the claim (another autosome, a segmental CNV) as validated, trusts a result on a provisional bound, or overlooks a low fetal fraction, a twin pregnancy, or a pregnancy that is outside the validated population or not known to be within it | H19 | Each target outside the claim marked *outside the validated claim*, with the claim stated, on the cNIPT page, the report page and the signed record (REQ-CNIPT-007); chromosomes 21, 18 and 13, the sex chromosomes and the segmental CNVs read first, the other autosomes folded; each provisional bound marked on the page and the report, and the sign-out held until it is acknowledged with a reason (REQ-CNIPT-008, REQ-CNIPT-011); the warnings of a low fetal fraction, ccnv's own and a twin pregnancy shown with the plasma (REQ-CNIPT-009); one line on top of the page, the report and the signed version says whether the pregnancy lies within the validated population, a warning unless it does, with each fact that is not stated named (REQ-NIPT-022); a plasma without a result says why (REQ-CNIPT-010) |
| U12 | Analyst reads a monogenic-NIPT result without a fetal-specific allele as reassuring when too few fetal reads were expected, trusts a QC gate on a provisional bound, or overlooks that the pregnancy is outside the validated population or not known to be within it | H1, H6 | The QC gate on the expected fetal reads is a row of the NIPT page's quality checks, with the bound it applied and whether it is provisional; on a failed gate the report says that a result without such an allele is not reliable, set apart as a disclaimer; the sign-out is held until a failed gate, or one on the provisional bound, is acknowledged with a reason (REQ-NIPT-021); one line on top of the page, the report and the signed version says whether the pregnancy lies within the validated population, a warning unless it does, with each fact that is not stated named (REQ-NIPT-022) |
| U13 | Supervisor picks an outcome that does not match the report (no reportable finding while a pathogenic variant was left off it), or a reader takes *No reportable finding* for *no disease* | H1, H9 | No outcome is proposed or selected beforehand; the dialog lists what is on the report, names what does not fit the choice and asks for a reason, which the signed version shows under the outcome; the dialog says that this is the analytical outcome and that the medical conclusion is made in the EPD (REQ-TRACE-031) |
| U14 | Supervisor takes a marked search for proof that each variant it returned was assessed, takes an outdated count for the present one, or takes the marked searches for all that was searched | H1, H9 | Each count is followed by *CoGA does not know which were looked at*; a search marked before the family's variants or pedigree changed says so in bold, on the live report and in the signed version; the button says **Mark this search for the analysis** and nothing is marked by itself; an analysis without one says *No search is marked for this analysis* (REQ-TRACE-032) |
| U15 | Supervisor takes the sign-out's list of ClinVar pathogenic variants for every pathogenic variant of the patient, or acknowledges a long list unread | H1, H10 | The gate's text says in one line which ClinVar release, from how many stars and in which genes was read, and how many variants it does not name, by reason; a check that could not be made is listed as such, never as none; each line names who carries the variant, its reads and the filters it failed, and opens the gene's variants; one copy in a recessive gene without a possible second hit is counted, not listed; the acknowledgement needs a reason (REQ-TRACE-016) |
| U16 | Analyst picks the wrong conclusion for an embryo or concludes on the wrong embryo, passes over a listed trisomy, or a reader takes the analyst's conclusion for a call of CoGA, *No abnormality seen* for normal chromosomes, or a conclusion made of an earlier result for the present one | H5, H7 | The dialog is headed by the embryo and shows CoGA's call, its warnings and the embryo's gains and losses beside each choice; nothing is chosen beforehand, and a choice that would clear an embryo at risk, or name a carrier where the disorder has none, is not in the list; a note is asked where the conclusion differs from CoGA; the column is headed *Conclusion (analyst)* and gives CoGA's call where the two differ; *No abnormality seen* stands with what it does not say; a conclusion made of an earlier result is not shown as standing, in the signed record neither, where CoGA's call stands beside it, and nothing of it is chosen again; the sign-out lists such embryos, those without a conclusion and those concluded without a call, with who concluded (REQ-PGT-017) |

## 4. User interface specification & risk controls
The UI-level risk controls above are requirements, traced in the TF-09 RTM. Design principles:

- Safety-critical signals are **visible without extra navigation**.
- Destructive or irreversible actions (sign-out) require confirmation and are gated.
- Derived calls always display their QC basis.
- **A clinical state is not conveyed by colour alone** (WCAG 1.4.1): a shape, line style,
  glyph or text carries it too. It is applied to the pedigree QC ring, the
  risk-haplotype line, the ClinVar P/LP small-variant diamond and the Review, Exclude and
  Report toggles, whose pressed state carries a check mark and is announced as pressed to screen
  readers. Two colour codes are the exceptions, each named in a tooltip: the pedigree's carrier-type
  half-fill, and the small-variant dots, whose colour alone tells ClinVar benign or likely benign,
  HIGH, MODERATE and LOW impact apart; the small-variant track's text name counts its ClinVar
  P/LP and HIGH variants.
- Every chart, track, ideogram and the pedigree is an image with a **text name that states
  what it shows now** (WCAG 1.1.1): the counts and the salient items, or that it is loading or
  failed to load; a failure never reads as "none".
- The charts' pointer-only interactions have **keyboard or text equivalents** (WCAG 2.1.1):

| Pointer interaction | Equivalent |
| --- | --- |
| Dragging to zoom, or selecting on the ideogram | The chromosome view's start/end fields, gene or locus jump, and pan/zoom buttons |
| Clicking a chromosome on the genome overview, the APCAD chart or the Circos plot | The overview's chromosome buttons |
| Track tooltips, and clicks through to a variant or CNV | The small-variant and SV tables, with their IGV and View links, and the clinical CNV explorer |

The point values of the coverage and APCAD charts have no text equivalent beyond the charts'
names; they are read from the chart. In-app guidance (the user guide at `/docs` and the
reference docs at `/docs/reference/<slug>`) is part of the information for safety (TF-15).

## 5. Evaluation plan

- **Formative evaluation** (iterative, during development): heuristic review and walkthroughs of the hazard-related scenarios with one or more user reps; findings feed UI changes. ‹Record sessions/findings.›
- **Summative evaluation** (validation): representative intended users (target **n ≥ 15** per distinct user group, **🔲 confirm**) perform the hazard-related use scenarios (U1–U12) on realistic cases without coaching; **use errors and difficulties are recorded and risk-assessed**. Acceptance: no uncontrolled use error that could lead to a wrong clinical conclusion; residual use-related risk acceptable (TF-06).
- Conducted on the release candidate; re-evaluated when a safety-critical UI element changes (TF-18).

## 6. Known use problems & field feedback
Use-related complaints and near-misses from clinical use come back through PMS (TF-16) and
are re-assessed here. Any new use error → risk file + (if needed) UI change + CAPA (TF-17).

## 7. Records
Use specification, scenario list, formative findings, summative protocol + results, and the
use-error analysis are retained per the CMGG QMS. **🔲 ACTION:** schedule and run the
summative evaluation before clinical go-live.
