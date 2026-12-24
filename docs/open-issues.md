# Open issues

What still has to be done: P1 blocks the release candidate (RC), P2 is due before the RC, P3 after it.
Ideas that are not defects are in [ROADMAP.md](ROADMAP.md).

| ID | Pri | What has to happen | Who | Blocks |
|---|---|---|---|---|
| REG-1 | P1 | Bring the TF-09b statuses and gap texts in line with the software | QA, owner | RC |
| CLIN-57 | P1 | Enter the count corrections of HTT and POLG; word the correction's requirement and hazard | QA, lab director | RC |
| REG-13 | P1 | Review the technical file's signed-record corrections | QA | RC |
| OPS-2 | P1 | Make the CI `images` job a required check; configure Google Cloud so images are pushed | owner, ops | RC |
| OPS-3 | P1 | Apply Terraform; set the deploy trigger to `release` | ops, owner | RC |
| OPS-4 | P1 | Turn on the go-live switches, one change-controlled deployment each | ops | go-live |
| OPS-5 | P1 | Run a restore drill and the rollback across a migration; write a joint Postgres + ClickHouse restore procedure | ops, developer | go-live |
| REG-3 | P1 | Plan and run the RC steps of TF-18 §3a | owner, QA | RC |
| REG-4 | P1 | Complete and sign the technical file (#518) | owner, QA, RA | RC |
| REG-5 | P1 | Complete and sign the risk file | lab director, QA | RC |
| REG-6 | P1 | Fill TF-10's comparators, acceptance criteria and sample sizes (INPUTS C1–C7) | owner, QA | validation |
| REG-7 | P1 | Run the usability evaluation, file the DPIA, settle the national provisions | owner, DPO, RA, QA | go-live |
| REG-8 | P1 | Confirm QA's per-release review; record the first before the RC tag | QA | RC |
| CLIN-70 | P2 | Enter each QC profile's sequencing-QC cut-offs: all ship empty, so nothing is judged (TF-06 H14) | lab director, QA | go-live |
| CLIN-68 | P2 | Add gnomAD's hom, hemi and AC counts to the lab's VEP run; meanwhile decide whether presets rely on them | lab director, owner | validation |
| CLIN-86 | P2 | Decide how a sex-chromosome finding nobody asked for is handled when the Sample QC's depth per chromosome shows it (REQ-QC-010) | lab director | validation |
| CLIN-61 | P2 | Confirm or change the provisional PGT phasing-QC thresholds and window, and the constants the blocks are read with | lab director, QA | validation |
| SEC-6 | P2 | Confirm the retention terms of the request audit (10 years) and the UI-event log (6 months), the settings' defaults (TF-14 §3, INPUTS E5) | DPO, QA | go-live |
| SEC-42 | P2 | Witness on the test server that `login.ugent.be` asks for the password after an idle lock, while the user's session there is open (REQ-SEC-009) | ops, QA | go-live |
| REG-12 | P2 | Confirm or reverse the choices the fix PRs left for the owner or QA | QA, owner | RC |
| REG-14 | P2 | Decide which browser journeys back a TF-09d claim | owner, QA | RC |
| REG-16 | P2 | Confirm the clinical behaviour added to TF-10 §8; validate the Major filter changes with it | QA | RC |
| REG-17 | P2 | Confirm the short-read WGS application's population and SNV/indel scope (TF-01 §3.6); define its TF-10 §3.6 study | owner, QA | validation |
| REG-15 | P2 | Decide whether the variant summary's figures belong in the validation scope: no rule reads them | QA | RC |
| CLIN-9 | P2 | Confirm the carrier-screening preset, the chrM exclusion, and a male partner's X-linked finding as one on its own: a small variant, an SV, a Paraphase result, and an *FMR1* premutation | QA | RC |
| CLIN-97 | P2 | Confirm the provisional limits of the homozygous stretches and the parental origin on a study of known cases, UPDio and AutoMap as yardstick (TF-10 §3.8) | lab director, QA | validation |
| CLIN-98 | P2 | Write the laboratory's policy for the relatedness of a child's parents read from the genotypes: who may see it, who is told, what is reported. Needed before the finding is used clinically | lab director, DPO | validation |
| CLIN-10 | P2 | Check the Sample QC's relationship reading on real families: parent–embryo IBS0 on an imputed PGT family, the GQ 20 floor and the parent–child cut on a raw joint callset, and the kinship of grandparents, aunts or uncles and cousins against the second- and third-degree bands (an embryo with a grandparent on an imputed PGT family, and pairs near the 1,000 shared sites the check needs, included) | owner, lab director | validation |
| CLIN-18 | P2 | Fill in what APCAD stands for (`user-guide/glossary.md`) | lab director | RC |
| OPS-15 | P2 | Fix the clinical build's GitHub links (`build.yml` passes no `VITE_GITHUB_*`) | owner | RC |
| OPS-6 | P2 | Set the problem-report link, SMTP and the reference-data bucket | ops | go-live |
| OPS-24 | P2 | Try the release mechanics at the first configured build | ops, owner | go-live |
| REG-10 | P2 | Build a GIAB / GeT-RM truth set with a concordance harness (INPUTS C6) | developer, QA | RC |
| REG-11 | P2 | Supply the post-market, vigilance and security-process inputs | QA, RA, owner | go-live |
| OPS-9 | P2 | Prove CoGA at genome scale on the real stack | developer, owner | |
| OPS-27 | P2 | Tag the alpha baseline with a GitHub release; name it in every validation record | owner | validation |
| OPS-7 | P3 | Approve the integrity-anchor residual (TF-13 §3) and set how often anchors are made | QA, owner | |
| OPS-22 | P3 | Keep PRs that pass alone from failing together: a merge queue needs an organisation-owned repository | owner | |
| SEC-19 | P3 | Accept in TF-13: best-effort ClickHouse shutdown, bucket-wide grants, VM restart after a certificate reissue | QA | |
| SEC-23 | P3 | Close the HSTS gaps | QA, owner | |
| SEC-41 | P3 | Decide whether CoGA gets a credential for a machine: with organisation sign-in no program can call the API | owner, QA | |
| UI-8 | P3 | Mark a held tag of a project the family left apart from a deleted one; show a detached tag's label in the Explorer | owner, developer | |
| CLIN-79 | P2 | Warn when an embryo's sex chromosomes look abnormal (X0, XXY, another anomaly): choose the source of X dosage and its cut-offs | owner, lab director | validation |
| CLIN-80 | P2 | Settle the NIPT cohort rule before diagnostic use: show that it hides no pathogenic allele, a threshold that grows with the assay, and the recurrent alleles that do have a gnomAD frequency | lab director, QA, owner | validation |
| CLIN-83 | P2 | Settle SpliceAI in the ACMG suggestions: BP4 from a score of 0.1 or less alone, beside BP7, and the pipeline's SpliceAI settings against those the cut-offs were calibrated on | owner, QA, lab director | validation |
| CLIN-85 | P2 | PGT calls under X-linked recessive inheritance: weigh with real families whether an affected son or father of the mother's who was not sequenced, and an affected sister of hers with both her X's, must hold back calls; a parent of the father who is a relative of the mother's, whose X from her line is not seen; daughters withheld without need beside the father's affected son by a carrier; related parents or full siblings who are not recorded as such | owner, developer, lab director | validation |
| CLIN-88 | P2 | Have the pipelines count both parents' reads at each candidate de novo site; check on the laboratory's own trios the limits from which CoGA warns of alternate reads in a parent (2 reads, 2 %) | owner, lab director, QA | validation |
| CLIN-89 | P2 | Validate the inheritance read from a parent's own SV or CNV call: how often an unrelated parent's call matches, and whether 80 % overlap fits this use; check that packages hold the parents' files of the same caller | lab director, QA | validation |
| CLIN-99 | P2 | Confirm on the laboratory's known recurrent CNVs the share of a ClinGen region from which CoGA suggests 2A: 90 %, provisional | lab director, QA | validation |
| CLIN-100 | P2 | Confirm the choices of the conclusion per embryo: which may follow which call, and when a note is asked | lab director, QA | validation |
| CLIN-90 | P2 | Confirm on the laboratory's own trios how far a child's repeat allele may differ from a parent's and still fit it: one repeat unit, provisional | QA, lab director | validation |
| CLIN-95 | P2 | Bring the list of an embryo's gains and losses in line with the analyst's review of mosaicism: set the bounds of the segment calls, or the review's limit, from the TF-10 study | lab director, QA | validation |
| CLIN-94 | P2 | Settle what the validated populations of the two NIPTs leave open, and what ccnv writes when it suspects a malignancy of the mother | lab director, owner | validation |
| CLIN-14 | P3 | Settle the repeat catalogue's open points | QA, owner, developer | |
| CLIN-17 | P3 | Check the CNV criterion catalogue against Riggs et al. 2020; decide on the shared maximum and the unticked suggestions; confirm the gene count and the section 2 rows CoGA suggests, and that one of 4F–4H applies | QA, owner | |
| CLIN-50 | P3 | Decide whether carrier screening reads Ensembl-only genes | owner | |
| CLIN-73 | P3 | Decide whether CoGA splits a multi-allelic record: filters read its alleles together, and a `Number=A` value reads as none | owner, developer | |
| CLIN-74 | P3 | Decide whether the family search lists a variant that only taken-out members carry | owner, developer | |
| CLIN-87 | P3 | Calibrate the contamination estimate (REQ-QC-011) per caller, depth and application on known mixtures; then decide on a cut-off | lab director, QA | |
| CLIN-93 | P3 | Decide whether a gnomAD field that lists several values may count as absent from gnomAD for PM2 | owner | |
| CLIN-101 | P3 | Keep a family mtDNA VCF's FILTER with its members' calls when a later import replaces one member's | developer | |
| CLIN-78 | P3 | Decide which class an Explorer row shows under a class filter: the most severe across families, or the one that matched | owner | |
| CLIN-72 | P3 | Decide whether every reader keeps a VCF's INFO flags: uploads drop them, package imports keep them | owner, developer | |
| TRACE-10 | P3 | Decide how a segments-only BED is drawn and what a segments or APCAD read without `source` returns | owner, developer | |
| TRACE-21 | P3 | Decide whether a family that loses a project link gets a clinical audit event | owner | |
| TRACE-22 | P3 | Decide what deleting a status or a user's account does to the families that name it: the field is emptied with no clinical audit event | owner | |
| TRACE-23 | P3 | Decide whether sign-out still asks about a changed package folder once its new delivery was refused | owner | |
| OPS-12 | P3 | Finish what Dependabot cannot update: the workflow pins, a Terraform lock file, the Cloud Build builder | owner | |
| OPS-26 | P3 | At the first apply, check the ClickHouse VM's certificate refresh runs (`/etc` may be no-exec) | ops | |

## Waiting for a decision

Also tracked in issue [#518](https://github.com/bmenten/CoGA/issues/518).

- **Owner:** REG-1 (wording, REQ-TRACE-007), OPS-2, OPS-3 (separate validation environment?),
  OPS-12 (builder, Terraform lock), OPS-22, REG-14, CLIN-10,
  CLIN-17, CLIN-50, CLIN-68, CLIN-79, CLIN-80, CLIN-85, CLIN-72, CLIN-73, CLIN-74, CLIN-78, CLIN-83, CLIN-88, CLIN-93, CLIN-94, UI-8, TRACE-10, TRACE-21, TRACE-22, TRACE-23, SEC-23 (`/api` fallback), SEC-41, REG-17, OPS-15
  (role mailbox), OPS-24 (pre-migration backup retention).
- **QA:** REG-1, REG-5, REG-8, REG-12, REG-13, REG-14, REG-15, REG-16, REG-17, CLIN-9, CLIN-14, CLIN-17, CLIN-57, CLIN-61,
  CLIN-70, CLIN-80, CLIN-83, CLIN-87, CLIN-88, CLIN-89, CLIN-90, CLIN-95, CLIN-97, CLIN-99, CLIN-100, OPS-7, SEC-19, SEC-41; with RA, REG-11; with the DPO, SEC-6.
- **Lab director:** REG-5, CLIN-10, CLIN-79, CLIN-80, CLIN-83, CLIN-85, CLIN-87, CLIN-88, CLIN-89, CLIN-90, CLIN-95, CLIN-94, CLIN-97, CLIN-99, CLIN-100, CLIN-18, CLIN-57, CLIN-61, CLIN-68, CLIN-70; with the DPO, CLIN-98.

## P1

### REG-1 · TF-09b rows whose status does not match the software

- QA confirms REQ-QC-005 ✅ and REQ-CARR-003 ✅ (the printed NIPT report names only the local panel version).
- QA sets the status of REQ-PGT-008 as the owner worded it (tracks shown, no aneuploidy or mosaicism verdict); it reads ⚠.
- REQ-SEC-002 says every destructive change is admin-only, but a superuser deletes gene panels and variant tags (REQ-SEC-008): the owner rewords it.
- REQ-TRACE-007: the owner answers its 🔲 (freeze frequencies, predictions, gene context too?); QA confirms the gap text.

### CLIN-57 · TRGT's count against the clinical repeat number

- TRGT counts its catalogue region: FMR1 reads 1–3 repeats low, HTT one high, POLG four high (10 reads 14).
- Neither the cut-offs nor TRGT's counting units are validated per locus (owner, 2026-11-16): CoGA marks a count within 3 repeats of a cut-off at every locus.
- QA and the lab director enter the count corrections on the *Repeat catalogue* page, which CoGA adds to TRGT's count before it classifies. None is entered.
- FMR1's difference varies (1–3), so a constant correction is wrong there: it stays at 0.
- QA words the TF-09a requirement and a TF-06 hazard for the correction with the next free number (H17 and H18 are taken), and decides whether the backend refuses a correction at FMR1 and whether ±20 is the right bound.

### REG-13 · QA review of the signed-record corrections

- Review TF-06 H4–H6, H9, §4 item 1; TF-01 §3.3, §4 condition 7; TF-02 §6; TF-03 §16.1; TF-15 §5.
- Reconsider the 🔲 at H5, H6, H9, TF-03 §16.1's ◐ and TF-02 §6's 🔲 OWNER (decided 2026-10-14). TF-02 §6 still signs a NIPT family out from the NIPT page: it is the NIPT report.
- TF-02 §3's boundary diagram calls the sign-out "the analyst's"; sign-out is a supervisor's (REQ-SEC-008), as the rest of the technical file says.
- Decide whether TF-06 §4's embryo-QC example belongs under item 2, and whether TF-12 U2 and TF-15 §3 items 2 and 7 name the controls these corrections describe.

### OPS-3 · Terraform never applied

- No GitHub environment, secret or variable exists: bootstrap per `deployment-gcp.md` §5–7.
- Set `COGA_DEPLOY_TRIGGER` to `release` before clinical use (unset, every push to `main` deploys); decide on a validation environment apart from production (TF-09).

### OPS-4 · The go-live switches are off

- Terraform: `db_runtime_role = "coga_app"`, `cloud_armor_waf_enforce`, `allowed_ingress_cidrs`, `clickhouse_restrict_egress`, `alert_notification_emails`.
- Microsoft sign-in: IT registers the app, single-tenant, limited to the lab's group; go live with `azure_admin_override` off.
- Required reviewers on the `gcp-deploy` environment; TF-13 S-4 (download audit). See `deployment-gcp.md` §12.7–12.11.

### REG-3 · RC steps (TF-18 §3a)

- Feature freeze, the `-rc.N` tag, a risk-based review of the clinical-critical modules, the bio-IT ingangsvalidatie (H11.1-F12.2), the security go-live (OPS-4), QA's confirmation of the TF-10 §8 list, the first per-release review (REG-8).
- QA decides the proposal to freeze the schema baselines at the RC (TF-18 §3a); every later schema change a numbered revision.

### REG-4 · Technical-file sign-off (#518)

- Fill the Owner and Approver fields with roles, not names (the callout in `regulatory/README.md` §4 still offers names).
- Assign the `Sxxxx` identifier; name TF-04's declaring legal person and signatory; set TF-07's role titles.
- QA files dated copies of the BELAC certificate.

### REG-5 · Risk-file confirmations

- QA sets the severity matrix (TF-06 §3).
- Assign a hazard to REQ-DATA-003 (none in TF-09a), and confirm those of REQ-DIAG-004 and REQ-DIAG-005.
- Consider hazards for an EPD report citing the wrong signed version, for taking CoGA's sign-out for the medical sign-off, and for CLIN-57's count correction.
- Add H17 and H18 to TF-06 §6a's triad rollup. The lab director confirms the residuals and signs.

### REG-7 · Usability, DPIA, national provisions

- TF-12: the summative usability evaluation.
- TF-14: the signed DPIA, the DPO's opinion, the processing agreement, the processor and pseudonymisation questions.
- TF-01 (INPUTS A6–A7): the FAMHP provisions; where the public declaration is published.

### REG-8 · QA's per-release review

- QA confirms who performs it, its scope (frontend clinical logic outside the mypy list?) and the departure from SOP H11.1-OP5's per-change approval (TF-18 §6).

## P2

### CLIN-61 · Provisional PGT phasing-QC thresholds

- Warning: under 50 informative sites, Mendelian errors above 2 %, or under 6 markers on a flank, over the ROI ± 1 Mb.
- Gate: an embryo more than 10 % off one homolog, or more than 10 % of its markers within 250 kb of the ROI off its block, over at least 20 markers, is uninformative. So is one without a single marker over the ROI ± 1 Mb on a side its call reads (on a father's one X, without an informative site). A child the disease haplotype is read from that fails one of these leaves the indication without one.
- Gate: a child of the couple or another relative is not used for the disease haplotype where its block changes or is grey in the ROI or within 250 kb of it, where a flank has fewer than 6 markers, or where more than 10 % of a flank's markers (those within 250 kb, or the nearest 20) are off its block (`pgt_relative_markers.py`). Nor is one whose block names one homolog but who is homozygous at no more than 10 % of the sites at which the embryos' parent is heterozygous. Confirm the limits, that they are the embryos', and the site density a file needs. An ROI near a chromosome's end has few markers on one flank.
- What that gate leaves, in 4,320 simulated families with both parents or one (1 % genotype errors, a crossover within 1.5 Mb of the ROI in 40 % of the gametes): of 14,900 blocks used, 7 (a sister's or a cousin's) did not name the homologs shared all over the ROI, each where these changed twice within 500 kb. A relative whose own haplotype happens to look like the one its block names passes too. A grandparent's right block was used in 99 % or more with a site every 10 kb or denser and common alleles (a frequency of 20 to 50 %), and in 71 to 73 % with one every 10 kb and rare ones (up to 20 %); with one every 20 kb in 89 to 93 % and 9 to 10 %.
- A chromosome's end is left unread where at least 6 more of its sites name the other homolog than the end's own (`UNREAD_END_MIN_SITES`).
- A switch in a block counts as 100 disagreeing sites (`SWITCH_PENALTY`, calibrated on two families' embryos), and a short swap in a parent's phase is read where, in all of three children or all but one of four or more, at least 20 more sites name the other homolog than the block's (`PHASE_SWAP_MIN_SITES`, checked on nine families).
- A relative's colours, and the blocks of the embryos of a family with one known parent, switch only after 50 markers over 500 kb on the other homolog (`LINEAGE_SWITCH_MIN_MARKERS`, `LINEAGE_SWITCH_MIN_SPAN`). In simulated one-parent families with a crossover near the ROI in 40 % of the gametes, some crossovers within 700 kb of the ROI were not read, and the embryo's call was wrong without a warning: about 1 in 8 with a site every 10 kb, fewer than 1 in 100 with one every 3 to 5 kb, none with one every 2 kb or denser. A crossover near a chromosome's end can be missed the same way. An embryo with fewer than 20 markers near the ROI that nearly all disagree with its block passes the gate. Set the site density a file needs, or read these blocks as the couples' children's are (`haplotype_segmentation.homolog_segments`).
- The genome overview reads a one-parent family's child over the whole chromosome, and leaves it grey where its own phase switches and the parent's crossovers spread the match over both homologs; the family page reads the ROI's window and calls it.
- A stretch of a few sites without a marker, between two switches of an affected relative inside the ROI, makes that relative uncounted under a dominant model.
- At exactly 2 % the Sample QC warns and the haplotype track does not.
- Validate with an X-linked locus, trisomies of the ROI chromosome, mosaics and an ROI near a chromosome's end.

### CLIN-85 · What a PGT call takes a parent's homolog for

A call reads a homolog that is not the disease haplotype as clear, unless the statuses or a relative say otherwise. Under X-linked recessive inheritance a call may be withheld without need:

- **The father has an affected son by a woman recorded as a carrier, and his own status is not recorded.** She counts as one of his family, as no recorded relation tells otherwise, so the daughters not at risk are uninformative until his status is recorded.

These do not hold back the embryos with the mother's other X (the one that is not the affected son's): they are called (the owner's decision of 2026-12-23). The lab director weighs them with real families in the validation:

- **A second affected son of the mother who was not sequenced.** He may have that X, as an affected daughter who was not sequenced may, and she holds the calls back.
- **The mother's affected father who was not sequenced**, where her own mother is seen to have the affected son's X. The mother's other X is then his only one, and he is affected.
- **An affected sister of the mother who has both of the mother's X's.** She may be ill on either, as an affected mother may, whose other X is held back.

One kind of family is called without a rule:

- **A relative of the father who is one of the mother's too and whose blocks are read against his line alone** (`haplotype_lineage_service`): such as his mother who is her aunt, his brother or sister then, and a child of theirs; and any relative of that mother's where the mother's own parent is not in the phased file. An X they share with the mother is grey. If they have the disease, they do not hold back the embryos with the mother's other X, and the X of an affected man among them is not compared with the son's. The lineage has to read their other lane against the mother's line.

What the pedigree does not record, no rule reads:

- A carrier daughter of the couple recorded with the father alone: the X from her mother is grey, and an embryo with the mother's other X can be called clear although she has the disease on it. Record both parents.
- Related parents who are not recorded as related, and a full sibling of the embryos linked as **Related to** a parent instead of as their child. The Sample QC compares the genotypes with the pedigree and flags most of these. Two parents with one identical homolog at the ROI are a sign of their own: whether it tells related parents from unrelated ones needs real data.

### CLIN-89 · An SV's inheritance from a parent's own call

HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre and a manual file call each sample apart. CoGA shows a child's SV as maternal, paternal or inherited when a parent has a call of the same type by the same caller with at least 80 % reciprocal overlap (an insertion or breakend: 1 kb apart, an insertion of a similar length), and never as de novo (REQ-DIAG-001). The SV second hit to a small variant reads the parents by the same rule (REQ-DIAG-003).

- **The risk.** Another CNV or an artefact in a parent that matches a child's de novo CNV makes it read as inherited. Segmental duplications, centromere edges and common CNVs are where to look.
- **False matches.** Measure, per caller, how often a child's call matches a call of a parent of another family. The matches of true parents beyond that share are the inherited ones. A parent's call counts whatever its FILTER says: count apart the matches with a call its caller flagged.
- **The 80 % rule for this use.** It was set for counting other families (*In CoGA*). Compare what 50 %, 70 % and 80 % give on trios whose inheritance is known: a lower cut finds more inherited CNVs whose breakpoints a caller placed elsewhere, and more false matches. A pair of insertions is held to 80 % of the longer length.
- **The parents' depth.** CoGA shows the median log2 ratio of the caller's bins without a verdict, and *not measured* where they cover less than half of the CNV. Check on known inherited and de novo CNVs, by size, what a reader makes of the number, and whether half is the right cut.
- **The files.** A parent without a VCF or bins of the same caller always reads as *No matching call* and *not measured*. Check with the pipeline that each application's packages hold them: HiFiCNV's VCF and depth, WisecondorX's and QDNAseq's bins and segments, for the parents as for the child.
- Done when: QA and the lab director record the false-match rate and the overlap that holds, and TF-10 §8 names both.

### CLIN-90 · The parent a repeat allele fits

CoGA says which parent each repeat allele of a child fits, by its length (REQ-DIAG-016). An allele fits within one repeat unit of the locus's motif (`TOLERANCE_UNITS` in `repeat_parental_alleles.py`), at every locus and at every length. That limit is provisional.

- **True trios.** Count, on the laboratory's own trios, how far a child's allele lies from the parent's it came from, per motif length and per allele length, and at how many loci the alleles do not fit. A long allele may be measured less precisely than one unit, a motif of five or more bases more so.
- **Exchanged samples.** Count at how many loci the alleles still fit when a parent is exchanged for an unrelated person, for a trio and for one parent. The page gives the number without a verdict: decide whether it needs one, and from which number.
- **Allele that was not read.** Check at which loci a call shows one length because TRGT missed a long allele, and whether *not told* is said there.
- **Changed length.** Check on known families that an expansion passed on at another length is read as changed from the parent who has it (FMR1, DMPK, FXN, RFC1).
- **Regions.** A parent whose file reads a locus over another region than the child's is not compared there. Check that the files of one family use one TRGT catalogue.
- Done when: QA and the lab director record the tolerance, one or one per kind of locus, and TF-10 §8 names it.

### CLIN-99 · The share of a ClinGen region that counts as whole

The CNV classification suggests 2A, the points of Pathogenic, from 90 % of a region ClinGen scores 3 for the event's change, and 2B below it (`COMPLETE_REGION_SHARE` in `sv_known_cnv_regions.py`). The share is always shown and the row is never ticked. CoGA knows of no published percentage for it: the 90 % is provisional.

- **Known recurrent CNVs.** Count, per caller, how many of the laboratory's known recurrent CNVs are suggested 2A, and the share each covers. A caller with coarse bins can place the ends of a small region's CNV below 90 %.
- **What the missing part holds.** For the CNVs between 90 % and 100 %, check whether the critical region or the causative gene was inside.
- **Partial CNVs.** Check that a CNV known to spare the critical region does not reach 90 %.
- The SV search keeps a known CNV from half of a region (`KNOWN_CNV_SHARE`, REQ-DIAG-014): that limit only keeps a row in the list and is not part of this check.
- Done when: QA and the lab director record the share, per caller if they differ, and TF-10 §8 names it.

### CLIN-100 · The choices of the conclusion per embryo

An analyst's conclusion is the same as CoGA's call or more cautious (REQ-PGT-017). `MAY_CONCLUDE` in `pgt_conclusion_rules.py` holds every pair, listed in [haplotype-segregation-analysis.md](haplotype-segregation-analysis.md#the-analysts-conclusion-per-embryo). These are to be confirmed:

- An embryo called at risk becomes *Inconclusive* or *No result* only, not *Carrier or affected*, although that does not clear it either.
- An embryo called a carrier may become *Not affected, carrier status unknown*, for an analyst who doubts the carrier side alone.
- A result that repeats what one parent's side tells is still one CoGA did not call: it asks for a note and is listed at sign-out. *Inconclusive* and *No result* without a call are neither.
- The three results that speak of a carrier are not offered for an embryo that cannot be one: under a dominant model, and for a son under an X-linked recessive one. CoGA never calls such an embryo a carrier either.
- A conclusion made where CoGA made no call is asked for again when the homologs the embryo carries change, not when only the recorded status of a family member does.
- Done when: the lab director and QA record each choice.

### CLIN-79 · An embryo's sex-chromosome anomaly

- An embryo without a recorded sex (PED sex `0`) passes the sex check with the sex its data indicate (the owner's decision of 2026-11-18). The owner also wants a warning when its sex chromosomes look abnormal: monosomy X, XXY, or another anomaly.
- The Sample QC reads an embryo's sex from the ngs-bits chrY/chrX read ratio (no chrX genotypes in an imputed callset). That ratio cannot tell X0 from XX or XXY from XY: it needs the X dosage against the autosomes.
- Possible sources of X dosage: the per-contig coverage in the embryo's Qualimap `genome_results.txt` (not read yet), its ngs-bits chrX reads against Qualimap's mapped reads, or the copy-number segments on chrX and chrY (QDNAseq, WisecondorX). The structural-variant list already holds a QDNAseq chrX gain or loss read against the sex the embryo's chrY gives (REQ-DATA-017), and one of more than 10 Mb stands beside the embryo's results (REQ-PGT-015), but no warning is raised. The owner and the lab director choose one and its cut-offs. REQ-PGT-008 (no automatic aneuploidy detector) and TF-01 §3.3 then name this check.

### CLIN-95 · Mosaicism in an embryo: the review and the list

- The analyst's review of an embryo's aneuploidy covers mosaicism above 35 % (TF-01 §3.3). The list of gains and losses beside the embryo's result (REQ-PGT-015) holds the segments past the bounds of the segment calls, provisionally log2 ±0.35. By calculation that is a third copy from about 55 % of the cells on, and the loss of one of two copies from about 43 % on.
- A mosaic between the two is not listed, and the coverage and segment tracks do not colour it at their standard ±0.35. The analyst sees it only as a segment beside 0, or as a shift on the APCAD track.
- TF-10 §3.2 measures from which share of the cells a gain and a loss are called, how many calls are false, and what the analyst finds on the tracks.
- With that result the lab director and QA choose: lower bounds, which list lower mosaics and more false calls (35 % of the cells lies at about log2 +0.23 and −0.28, by the same calculation); or a higher limit of the review in TF-01. The bounds are QC thresholds, set per profile with a reason, and apply to later imports.

### CLIN-80 · The NIPT cohort rule before diagnostic use

- The report's locked criteria (REQ-NIPT-020) leave out an allele without a population frequency that 3 or more families of the assay carry, unless ClinVar calls it pathogenic (`nipt_diagnostic_filters.is_cohort_common`, `clinvar_override`); the NIPT list's *Recessive (both parents carrier)* preset leaves out any allele more than one other NIPT family carries, with or without a frequency (`max_callset_families`, REQ-NIPT-017). They are counted as the R validation counts them (`cohort_count`): an allele read off the plasma by the plasmas that show it; the father's allele of the recessive pairing by those or the fathers that carry it, whichever are more; the family's own plasma and father only when they show or carry it. A gnomAD frequency filter reads a missing frequency as 0, so without the rule every such allele passes. On the test instance's 22 cfDNA samples of one assay (2026-11-27) most of them were MNVs (gnomAD lists their SNVs), indels in homopolymers or repeats of variable length, and SNVs in regions gnomAD covers poorly; the rule halved the recessive genes per family (median 26 to 12.5).
- It can hide a pathogenic allele when 3 or more pregnancies of the assay carry it and neither gnomAD lists it nor ClinVar calls it pathogenic, or ClinVar's record does not match it (an MNV, or an indel written otherwise): a founder allele of a population gnomAD covers poorly, or an allele of related pregnancies (each family counts on its own).
- The threshold is a count, not a share of the samples: as the assay's samples grow, an allele of 1% carrier frequency reaches 3 carriers at about 300 samples. Decide a threshold that grows with the assay (a share of its cfDNA samples, or a count beyond what a 5% carrier frequency explains), and whether related pregnancies count once.
- Alleles that do have a gnomAD frequency recur too, beyond what that frequency explains: on the test instance 328 alleles of a median frequency of 0.48% in 5 or more of the 22 families (paralogues, repeat-length alleles, clusters present in every sample). The list's callset recurrence filter catches them; the report's rule does not. Decide whether the report applies an assay-wide recurrence rule too (ClinVar pathogenic kept), or the reviewed artifact list should.
- Recurrence is a property of the technology and the assay: the NIPT count reads only the cfDNA samples of the same capture panel. An expanded carrier screen on ONT adaptive sampling has artefacts of its own (homopolymer lengths, paralogues) and needs its own count, never the NIPT's.
- Done when: QA and the lab director record the threshold and the decision on recurrent alleles with a frequency, and the validation (TF-10 §3.4) shows that the rule hides no pathogenic allele of the comparator.

### CLIN-83 · SpliceAI in the ACMG suggestions

- **BP4 from SpliceAI alone.** ClinGen's splicing recommendations (Walker et al. 2023) give BP4 to a variant outside the canonical splice sites with a SpliceAI score of 0.1 or less, and BP7 in addition to a synonymous or deep intronic one, on the condition that BP4 is met. CoGA suggests BP7 there and no BP4: BP4 comes from REVEL or AlphaMissense only, with SpliceAI as its condition. A synonymous or deep intronic variant that is absent from gnomAD (PM2 at Supporting) scores 0 (uncertain significance) with BP7 alone and −1 (likely benign) with both. The owner and QA decide whether the pre-evaluation suggests both.
- **The pipeline's SpliceAI settings.** The cut-offs (0.2 and 0.1) were calibrated on the raw maximum delta score of SpliceAI 1.3.1 over a 10,000-base window. CoGA reads the scores the annotation holds. A masked score, or one computed over a narrower window, is not the calibrated one: it can read 0.1 or less for a variant that changes a splice site farther away. The lab director confirms the pipeline's settings (`data-import.md`), or the validation covers the scores as annotated.

### CLIN-88 · Alternate reads in a parent of a de novo candidate

- **What CoGA does.** A parent called reference with 2 or more reads of the ALT the child carries, that are also at least 2 % of the parent's reads, makes PS2 or PM6 a criterion to confirm, and the variant card marks that parent's AF (`PARENT_ALT_MIN_READS` and `PARENT_ALT_MIN_SHARE` in `frontend/src/lib/acmg/segregation.ts`). Both limits are the owner's choice and provisional.
- **Request to the pipelines, short-read and long-read.** CoGA can only read the depths the callset gives. For a parent called reference these can be missing, or 0 without the reads having been counted, so a parent without a warning is not shown to be clean. Ask that each pipeline counts the reads of both parents at each candidate de novo site from their alignments (forced counts: REF, ALT and depth), whatever the caller's genotype, and delivers them with the callset, with the base and mapping quality from which a read counts. The owner settles the form with the pipelines' developers. CoGA then reads those counts, and can tell a parent counted without such a read from one not counted.
- **Check the limits.** On the laboratory's own trios, per technology and depth: how often the warning shows, for a de novo variant a second test confirmed, a parent with known mosaicism, a site of recurrent read errors and a contaminated sample. The lab director and QA confirm or change both limits.
- Done when: the pipelines deliver the counts and CoGA reads them, and the limits are recorded with the trios they were checked on (TF-10).

### REG-12 · Owner and QA confirmations of the fix rounds

- The choices of the fix rounds up to 2026-10-28 are listed under REG-12 in `git show dbdf9ffc:docs/open-issues.md`; the other fix pull requests name theirs in their description.
- The round of 2026-11-04:
    - The four decision dates and roles the technical file names: TF-06 H15 and §7, TF-02 §10 and TF-14, TF-01 with TF-06 §4 and H5, REQ-DIAG-002.
    - `security-posture.md` says the device owner confirmed the sign-up password policy; the change that set it says the lab director.
    - Class labels in sentence case; a review's classification is free text, stored as sent and compared whatever its case (owner's decision).
    - An unresolved manifest ROI clears the family's (owner's decision).
    - Review saves refuse a field they do not take (owner's decision for the SV save).
    - An in-package `manifest.yaml` link is replaced, not written through.
    - A Monarch download over the size cap answers 502, not 500.
    - The count correction: always applied once recorded; it does not lift the boundary warning, which every locus has.
    - T2T-CHM13's PARs: a man is hemizygous outside them on T2T (T2T is outside the validated scope).
- 2026-11-05 to 2026-11-09:
    - The package file `coga-package.json`'s choices, to confirm with the pipeline owners ([coga-package.md](coga-package.md)): MD5 accepted beside SHA-256, a minimal file accepted (CoGA proposes the members and datasets), `request_id` kept, a pipeline QC `fail` needs attention, an unknown field refused.
    - A review's classification text is audited as stored, trimmed but case-sensitive.
- 2026-11-10:
    - Raw files are read only in the package folder of each analysis's last import and CoGA's upload folder, as IGV reads them (the owner's decision): the files an earlier package of the same analysis recorded show as not read.
    - An error of a class CoGA defines keeps its text where an import or a gene source stores its failure (`own_error_message`); any other is named by its kind. The sign-out tamper alarm's log field is `family_uuid`. A refused raw-file path is logged by its kind (the owner's decision).
    - The import-job service refuses a user below superuser itself, as its routes do.
    - A stored bare class word ("Pathogenic") shows as its label in the Explorer, and a class tag outranks a class label in the text.
    - A deleted project's tags are kept inactive and detached; a family lists the tags its reviews hold (the owner's decision). A held tag of a project the family only left reads "(deleted)" (UI-8).
- 2026-11-11 to 2026-11-18 (the owner's decisions; each PR names its own):
    - A package file's checksums are optional: CoGA computes each file's SHA-256, warns, and the import reuses it.
    - A package folder that changes or goes after its import: only an overwrite ends the notice; a delivery update-imported under a change is approved again to overwrite; a gone folder is archived by a superuser with a reason.
    - The NIPT artifact auto-seed counts unexplained low-VAF calls, at least three samples.
    - PM2: VEP's cache counts as gnomAD-annotated; gnomAD exomes alone do not.
    - The Variant Explorer's gene, transcript and cohort-frequency views (2026-11-12).
    - The family-assignment mail names the family by its ID only.
- 2026-12-22, the Sample QC of relatives beyond the first degree (how the bands hold on real families is CLIN-10):
    - A recorded second-degree pair (grandparent, half-sibling, aunt or uncle) passes on a second- or third-degree reading, warns on a sibling reading and fails on unrelated, parent–child or duplicate.
    - A pair whose recorded lines of descent bring it closer than the second degree, without being parent and child or siblings (half-siblings whose other parents are related, a grandparent of a child of related parents), is compared as second degree: its likely sibling reading warns.
    - A recorded third-degree pair passes on a third- or second-degree reading, and warns, never fails, on unrelated.
    - A recorded pair beyond the third degree passes on a third-degree or unrelated reading and warns on a second-degree one.
    - A member linked by `related_to=` passes on any degree up to the third and warns on unrelated. A blood relative of the one side with a blood relative of the other, and two members linked to the same member, fail only as a duplicate. The two parents of one child stay expected unrelated, also when a link joins their two sides.
    - A third-degree pair or a relative of unknown degree that could not be read gates the sign-out; neither covers a sample whose sex could not be read.
    - Two members a link of unknown degree relates, one that joins them or each of them to the same member, get the checks of a family, not a carrier couple's.
- A point that asks only for a TF-10 §8 phrase lapses where a TF-10 §8 area covers it.
- Approve the drafts written for it: TF-09a REQ-SEC-001 and TF-13 §2; the APCAD definition and contamination wording.
- Done when: one QA record marks each choice confirmed or to change.

### REG-14 · Journeys TF-09d does not list

- `frontend/e2e/` holds `findingReview.spec.ts` and `ancestry.spec.ts` beside the journeys TF-09d §3 lists. Listing them widens the claim; the ancestry journey checks a phone viewport, which TF-09d puts out of scope.
- `findingReview.spec.ts` saves a repeat locus's review from its card and reads it back after a reload; it could also back TF-09b's REQ-DIAG-009.

### REG-16 · Clinical behaviour added to the validation scope

- TF-10 §8 lists the small-variant filters' one definition, *Pass variants only*, the Variant Explorer and its counts, panels by Ensembl gene ID, the annotation reading, the ACMG rules on missing evidence, the Sample QC's genotype limits, the NIPT artifact list's auto-seed, the short-read WGS layout, the watched folders and a new instance's references. Each line was checked against the code.
- QA confirms them with the list at the RC (REG-3).
- Three of them are Major and need a clinical follow-up validation before the RC (the owner's decisions of 2026-11-06 and 2026-11-10): the one filter definition, the phase-set and *Pass variants only* filters that read only the members' calls, and the review-classification filters.

### REG-15 · The variant summary's figures (PROD-1)

- The *Variant summary* counts each kind of variant data a family holds, per member: for small variants the genotypes, types, Ti/Tv, consequences and call quality, and for each child with both parents the Mendelian inconsistencies per autosome and callset. No filter, classification or sign-out reads them, so TF-10 §8 has no line for them.
- The Mendelian table names which parent's allele is missing, and in a callset of one file per sample a site where one member's file holds no record is left out of it, which the page says. For uniparental disomy the summary links to the Sample QC, which reads the genotypes themselves (REQ-QC-012, TF-10 §3.8).
- QA decides whether TF-10 §8 lists the summary's own counts.
- Done when: QA records the decision.

### REG-17 · The short-read WGS application

- The owner added rare-disorder diagnostics from short-read WGS as a clinical application (2026-11-18): TF-01 §3.6, TF-08 B.1 (GATK), TF-10 §2 and §3.6.
- Its input is the family's VEP-annotated joint GATK callset and each sample's alignment ([data-import.md](data-import.md)), so the application covers SNV/indel only.
- The owner confirms the population and that scope; the owner and QA set the validation set, N, comparator and acceptance of TF-10 §3.6 (with REG-6).

### SEC-42 · The sign-in after an idle lock at UGent

- After a lock CoGA sends the browser to the CAS server with `renew=true` and has the ticket checked with `renew=true` (`core/cas.py`). By the CAS protocol the server then asks for the credentials and refuses a ticket of a session that was still open. That `login.ugent.be`, which signs in through Entra ID behind it, really asks for the password is not tested. If it does not, whoever sits down at an unattended computer opens CoGA again as its user.
- Test on the test server, with QA as witness: sign in, leave CoGA until it locks (`SESSION_IDLE_MINUTES=5` shortens the wait), choose *Sign in with UGent* in the same browser, and note whether the password is asked. Then the same with a page that holds unsaved work. Repeat the test after UGent changes its sign-in.
- The password is asked: set REQ-SEC-009 to ✅ in TF-09b, with the record of the test. It is not: the requirement is not met at UGent, and the owner and QA choose another way.

### OPS-6 · Deployment settings

- Terraform sets no `SMTP_*`, so on Google Cloud no mail goes out (account approval, activation, family assignment): add them to `terraform/cloudrun.tf`.
- Set `COGA_PROBLEM_REPORT_URL` (no problem-report link without it, TF-15) and `SMTP_HOST` (with `SMTP_FROM`, and `SMTP_STARTTLS`/`SMTP_USERNAME`/`SMTP_PASSWORD` when the relay needs an account), then send the test mail from *Users*.
- Fill the reference-data bucket: the shipped STRchive file (else the backend does not start), the ACMG SF list then a full gene-reference sync, the vendored `hp.obo` (the backup when HPO's newest release cannot be downloaded); check `hp.obo` and the ClinGen BED with `shasum -a 256`.
- On a fresh database, look for the HPO and segmental-duplication refusal lines in the backend log.

### OPS-24 · Release mechanics

- Grant the deploy account `cogaPreMigrationBackup` first, or every deploy stops at the backup.
- First build: check the digests, the `@sha256:` images and the pre-migration backup. First beta: the release's SBOMs (`release-sbom` needs `contents: write`) and `/api/version`. Keep immutable releases off.

### REG-11 · Post-market, vigilance and security inputs

- PMS cadence and indicators, FAMHP reportability, the support contact (TF-16, TF-17).
- TF-17 §5 item 5: who corrects the EPD report when an amendment in CoGA changes a released result.
- Vulnerability-response targets, threat model, base-image SBOM (TF-13); supported browser (TF-15); form H11.1-F2 or F14 (TF-18); TF-05 market survey; panel versions (TF-01).

### OPS-9 · Scale

- Benchmark import and queries on the real stack; every timing so far is synthetic data on a laptop (`clickhouse-scale-benchmark.md`).
- Terraform: a Cloud Run import-worker service, as Compose has; a ClickHouse disk and VM above the 200 GB and `e2-standard-4` defaults.
- The benchmark's "What would scale better": the cohort-wide annotation scans (the Variant Explorer's broad filters, read window by window; the family search's rsID and HGVS filters), a finer `entries` partition.
- The variant summary's small-variant statistics are counted on each visit, from the family's rows alone: about 2.4 s, and up to 385 MiB for one query, for a synthetic whole-genome trio (6.3 M rows) on a laptop (`clickhouse-scale-benchmark.md`, "Variant statistics"). Time them on a real whole-genome family.
- Each backend container runs one uvicorn process (`backend/Dockerfile`). Set the number of API replicas from a measurement, once every service runs on the VM with the test data.
- The lists after sign-out (`signed_analyses.py`) read the latest signed snapshot of each family, only the paths they use. If it proves slow on the real stack, add an `analysis_type` column to `report_signouts` (a traceability baseline change); the owner decides that only then.

### CLIN-94 · The validated populations of the NIPTs

- **What they leave open** (TF-01 §3.1 and §3.7). CoGA names these as *not said* and never as within the population (REQ-NIPT-022), until the lab director settles them:
  - the monogenic NIPT names no special circumstance: a vanishing twin, an organ or bone-marrow transplant, a recent transfusion or a malignancy of the mother, and egg donation are neither included nor excluded, although foreign or tumour DNA in the plasma can look like the fetus's;
  - the conventional NIPT does not name egg donation;
  - *in the months before sampling*, for a transfusion, gives no number of months, and a transplant no period: the laboratory decides what it states in the package;
  - *more than 12 weeks* leaves 12 weeks + 0 days outside and takes 12 weeks + 1 day in, as CoGA reads it.
- **Twins and the sex chromosomes.** The conventional NIPT claims the sex-chromosome aneuploidies for twins too (TF-01 §3.7). The lab director confirms this for a dizygotic twin pregnancy, where one plasma holds the X and Y of two fetuses.
- **ccnv's suspicion of a malignancy.** ccnv can warn of one (`WARN_CHAOTIC_GENOME_SUSPECTED_MALIGNANCY`). CoGA writes it out, but a finding whose origin ccnv gives as `INDETERMINATE` can still be high risk. Ask the owner of ccnv which origin it gives such a plasma's findings, and its exact words for this warning, a suspected twin and its twin setting; the lab director decides whether the warning must hold a high risk back.

## P3

### SEC-23 · HSTS gaps

- After the first apply, QA checks the load balancer's and Cloud Armor's own answers (refusal, rate limit, 502).
- The frontend's `/api` fallback reaches the backend only through VPC egress (owner).

### SEC-41 · No credential for a machine

- With Microsoft or CAS sign-in every API call needs a person's browser session (`dependencies.py`, `get_current_user`): no API key, no service account, and an Entra application token is refused (`core/azure.py`).
- A pipeline delivers through a watched import folder without one. What cannot be automated: approving a delivery, polling its import job, refreshing reference data through the API, and making integrity anchors on a schedule (OPS-7).
- The owner decides whether a credential is wanted, and for which of these. If so: its own identity in the audit trail, a narrow role, an expiry and revocation; it never signs an analysis out. QA weighs it in TF-13.

### UI-8 · Held tags and detached tags

- A family lists, inactive, the tags its own reviews hold. Every inactive tag reads "Label (deleted)" (`frontend/src/lib/reviewTags.ts`), which is exact for a deleted project's tag and not for a tag of a project the family only left, still active there. A marker of its own needs a flag in the tag list and the interface (owner).
- The cross-family Variant Explorer shows a non-superuser a bare key for a deleted project's tag that was not shared with their projects (`routers/variant_explorer.py` ~96); the family's own list shows its label.

### CLIN-14 · Repeat catalogue

- STRchive's thresholds are the cut-offs as the release states them (owner, 2026-11-16). A count in a gap between its ranges reads by the cut-off below it: between the benign range and the grey zone normal (AR 35, PPP2R2B 33–39, DIP2B 24–138, ZNF713 23–41, FAM193B 51–157), between the grey zone and the pathogenic threshold intermediate (ATXN7 36, PPP2R2B 50, RFC1 201–399, CSNK1E 132–744); ATXN10's grey zone runs to 850, past its pathogenic threshold of 800, which wins.
- RFC1's count is its first pathogenic motif's (AAGGG): an ACAGG or AAAGG expansion is not counted. Beside an expanded AAGGG allele, such an allele reads *Second allele not resolved* once it is as long as the cut-off (2,000 bases).
- The lab director confirms the words *Heterozygous (X-linked)* and *Second allele not resolved* beside a pathogenic call, and that both stay red.
- Motif orientation differs at nine loci; PABPN1's `GCN` is unchecked against the pipeline's TRGT BED; STRchive tags as TRID aliases name no locus.

### CLIN-17 · The CNV criterion catalogue

- **The catalogue against the paper.** CoGA scores a CNV on the loss and gain tables of Riggs et al. 2020, with the 2021 correction of the loss table's 5H (default 0.15): 40 rows a kind, each with its code, points and range (`cnv_acmg_points.py`; `test_cnv_acmg_points.py` holds a second copy). The tables give no maximum for a whole section. QA checks every row against the published tables.
- **A row that names several values.** The tables name several values for 4A to 4C (per proband, confirmed or assumed), for 2E of a loss and for 2I of a gain (by PVS1 strength), and 5A, 5D and 5E refer to another row. CoGA holds such a row at a default of 0 within its range; its label names the values or the row to score it as, and the evaluator types the points. A row the tables score per proband, per family or per study (4A to 4E, 4I to 4N) holds the sum over the cases, so its range runs to that evidence's maximum: 4E to 0.30, where one proband counts at most 0.15. QA confirms both readings.
- **The shared maximum.** The tables print one maximum for 4A–4C together (0.90) and one for 4F–4H together (0.45). CoGA refuses a save whose accepted 4A–4C pass theirs; the 0.45 is the points of 4H, and holds because one of 4F–4H applies. ClinGen's teaching material lets an evaluator pass a category maximum with a justification, where no other kind of evidence can be had. The owner and QA decide whether CoGA allows that, and how the justification is recorded.
- **The unticked suggestions.** CoGA ticks no row that carries points: a new classification opens at 0.00, and every suggestion that is not ticked is named in one list on top of the dialog. A pLI of 0.9 or more is one haploinsufficiency predictor and 2H asks for two or more; CoGA suggests 2H for a loss alone, from the pLI of every gene it hits an exon of, and only where no gene or region of score 3 is hit; a de novo SV's 5A carries 0 points, as its points depend on the phenotype and on confirmed parentage; an inherited SV gets no suggestion in section 5; and 1B's −0.60 asks more than CoGA reads, as it does not read regulatory regions or non-coding genes. An event in introns alone, over no exon, has 1A marked, not ticked, and its row says that 1B applies when the event does not affect the gene: QA confirms that reading, against 1B suggested at once. The owner confirms the rest.
- **The gene count.** The gene content (1A, 1B) and the gene count (section 3) read the protein-coding genes the event overlaps on the assembly's transcripts, one transcript per gene (MANE Select first), and the count is the genes it hits an exon of; the caller's gene list is never read for them. QA checks the count against the reference's protein-coding genes on a few events, readthrough genes among them, and the lab validates it around the tier thresholds (a loss at 25 and 35 genes, a gain at 35 and 50). The published row counts genes wholly or partially included, so a gene the event lies in an intron of alone is the evaluator's to add. Where the genes could not be read (no transcripts for the assembly or the chromosome, a breakend whose mate the call does not name) CoGA suggests neither section and says so. QA confirms both readings.
- **Section 2 from ClinGen's dosage curation.** QA confirms, against the published tables, how CoGA reads them:
  - only ClinGen's score 3 is *established*; a recurrent region without that score suggests nothing;
  - **score 40** (dosage sensitivity unlikely) stands for the tables' *established benign CNV region*, for 2F of a loss and 2D and 2E of a gain. That is CoGA's reading, not a rule taken from the tables;
  - an event wholly inside such a region is suggested the benign row, never on chrX or chrY, for a loss that may leave a carrier no copy, or beside a gene or region of score 3 or one CoGA could not read;
  - a loss with both ends inside a gene is suggested 2E only in a gene of score 3; in any other gene the row is the evaluator's;
  - a loss of the last exon alone is suggested 2D-3, whose row asks for no other pathogenic variants in that exon: CoGA does not look and asks the evaluator (2D-2, 2D-1);
  - a loss cut from its 3' side over more than the last exon is suggested 2D-4 at its +0.90, whose row rests on nonsense-mediated decay being expected: CoGA does not work that out and says so under the row;
  - several section 2 rows can be suggested at once, for different regions and genes, and the points of the ones the evaluator accepts add up;
  - a gain with one end in a gene of score 3 is suggested 2J, never 2K, which rests on the phenotype.
- **The wording of the rows.** The labels of `cnv_acmg_points.py` and the questions under a suggested row (`lib/cnvAcmg/dosage.ts`) are CoGA's own short wording, not quotations. QA compares them with the published rows.
- **One of 4F–4H.** CoGA reads the segregation rows 4F–4H as the tiers of one segregation count, of which one applies, as it reads 1A and 1B and the gene-count tiers 3A–3C: it refuses a save that accepts two of them, 4F with 4G included, which together score the 0.45 the tables print for the segregations. QA confirms this reading of the tables.

### CLIN-72 · INFO flags

- The small-variant upload and the per-sample callsets drop an INFO flag (an item without `=`); the family-package readers keep it as `true` (`vcf_fields.parse_info`'s `flags`). So an INFO-level `CANONICAL` or `MANE_SELECT` sets the canonical or MANE transcript in a package import, not in an upload. Keeping flags everywhere changes stored annotations: a PR of its own.

### OPS-12 · What Dependabot cannot update

- Workflow edits: install `ci/requirements-*.txt` in `ci.yml` and `security.yml`; drop the smoke job's own fake-gcs `docker run`; move `build.yml`'s `terraform_version` with each Terraform bump. CI's Postgres and ClickHouse service images still follow compose by hand. Until the workflows match, Dependabot's `/ci` PRs fail `test_pinned_images.py`, which names the file to move.
- Commit `.terraform.lock.hcl`, generated with Terraform for linux_amd64 and darwin_arm64 (remove its `.gitignore` line).
- `gcr.io/cloud-builders/docker` is frozen at Docker 20.10.24: move the Cloud Build configs to `docker:<version>-cli` by digest.

### CLIN-93 · PM2 and a gnomAD field with several values

- A gnomAD field that lists several different values counts as no frequency. Where the callset was annotated with gnomAD's genomes, PM2 is then applied as *absent from gnomAD*, although gnomAD holds the position. The owner decides whether it is offered for review instead.

### CLIN-97 · The limits of the homozygous stretches and the parental origin

- The Sample QC reads the stretches and the regions of one parent's alleles with limits fixed in the code (`services/homozygosity.py`), not with an acceptance limit an administrator sets: the window and its SNVs, the homozygous share, the shortest stretch, the gap that may be bridged, the depth a window needs, the sites that must tell a parent apart and their share, the depth below which a region fits a deletion, the share of the length on one chromosome from which no relationship is named, and the shares at which a relationship is named and the finding marked sensitive.
- They are provisional. The study of TF-10 §3.8 reads known cases of uniparental isodisomy, heterodisomy, a deletion of one parent's copy and a child of related parents, with UPDio and AutoMap on the same data, and the lab director and QA confirm each limit or set another.
- Uniparental isodisomy of a large chromosome can make the trio's own relatedness check fail, and the parental origin is then not read for that trio; the child's stretches still show. Whether that is the right behaviour is part of the study.
- Done when: the limits are confirmed or changed, with the study's result behind them.

### CLIN-98 · The laboratory's policy for the parents' relatedness

- The share of the autosomes a child's homozygous stretches cover says that its parents are related, and from the share expected of second-degree relatives CoGA marks the reading a sensitive finding (REQ-QC-012, TF-14).
- The laboratory writes who may see such a finding, who tells whom, and what is reported, for the relatedness as well as for a region marked a possible uniparental disomy. CoGA shows it to whoever may read the family's Sample QC and keeps it off every list page, log and audit text.
- Until the policy exists the finding is not used clinically (TF-15 §3 item 15).
- Done when: the policy is written and TF-15 names it.

### CLIN-101 · A family mtDNA VCF, then one member's own

- A family's chrM VCF can be uploaded whole (`source_format` `mito`): its calls keep no FILTER, and the site's is theirs. A package import with overwrite that brings the chrM file of one member then joins that file's FILTER into the site's (`small_variant_entry_rewrite.py`), and the other members' calls are read by both: *Pass variants only* can hold their variant back, and the changes to reviewed variants name them with the member whose filter changed.
- When a stored row is merged with an uploaded one, give each kept call without a FILTER the stored row's, as it was before the two were joined.

### TRACE-23 · Sign-out after a refused delivery

- A changed package folder is no longer shown on the family once a superuser refuses its new delivery with a reason, but sign-out compares the folder itself with the import and still asks for a reason. `docs/clinical-traceability.md` and REQ-TRACE-018 name the refusal among what ends the change. The owner decides which holds.

### CLIN-73 · Multi-allelic records

- A multi-allelic record (ALT `G,T`) is stored as one variant. Each annotation entry names its ALT, but the filters read the record's entries together: one allele's value keeps the record. A `Number=A` INFO value differs per allele, so it reads as no value.
- `data-import.md` asks the pipeline to split such records (`bcftools norm -m -any`). The owner decides whether that stays a pipeline requirement, checked at import, or CoGA splits them; either is a change of its own.

### CLIN-78 · An Explorer row's class under a class filter

- The Explorer's class filter keeps a variant when any family's review shows the class, but its row shows the most severe class across families: a filter on class 3 can list a row shown as class 5. The user guide and handleiding chapter 14 say so. The owner decides whether the row shows the class that matched.

### CLIN-74 · Variants of taken-out members

- A structure edit that takes a member out keeps their calls in the family's rows unless it clears them. The Variant Explorer counts only the members a family shows (the owner's decision of 2026-11-06), but the family page still lists a variant only taken-out members carry, with 0/0 for each member it shows.
- The family search's sample filter, given a taken-out member's name through the API, reads that member's calls; the interface offers only members.
- The owner decides whether the family search leaves such variants out, as the Explorer does: that changes what the search keeps (Major).
