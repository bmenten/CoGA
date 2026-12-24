#!/usr/bin/env python3
"""Enforce per-module coverage floors on clinical-critical backend modules.

Reads a coverage.json (``pytest --cov-report=json:coverage.json``) and fails if any listed
module — or overall — has dropped below its floor, or if a module the type-check gate lists
has no floor. Floors sit a few points under the measured coverage so they RATCHET against
regression without churning on minor edits; raise them when coverage rises.

Modules whose bulk coverage comes from integration tests (skipped in the unit ``backend``
job — e.g. integrity_anchor_service) are floored on the *combined* report instead: the
``coverage`` CI job merges the unit, smoke and e2e runs and checks COMBINED_FLOORS.

Usage: python scripts/check-coverage-floor.py [--combined] [coverage.json]
"""

from __future__ import annotations

import json
import sys
import tomllib

# Floors are set 3 points under the coverage the CI jobs measure at 02a7f73b with greenlets
# followed (in brackets), rounded down and never lowered: the unit job's coverage.json and
# the `coverage` job's combined report. A bracket dated 2026-11-03 is the coverage the
# test-suite review of that date measured, in a local replay of the unit, smoke and e2e jobs;
# its floor was raised to 3 points under it. The local replay reads at most what CI reads.
# A bracket "measured locally" is the module's coverage in a local run of the suites that
# exercise it, its floor 3 points under it.

# Global floor for the whole backend/app package. Keep in step with --cov-fail-under in ci.yml
# (backend/tests/test_ci_workflows.py fails when the two differ).
GLOBAL_FLOOR = 74.0  # (77.6)

# Per-module floors (percent of lines covered) for clinical-critical modules. Every module
# the type-check gate lists ([tool.mypy] files in pyproject.toml) needs a floor here or in
# COMBINED_FLOORS; main() fails when one has neither.
MODULE_FLOORS: dict[str, float] = {
    "backend/app/core/config_defaults.py": 95.0,
    # (97.3 measured locally: the import-worker process, which runs the
    # package imports without the API)
    "backend/app/import_worker.py": 94.0,
    "backend/app/routers/admin_clinical.py": 84.0,
    "backend/app/routers/admin_references.py": 80.0,
    "backend/app/routers/families_chromosome_depth.py": 90.0,
    "backend/app/schemas/causal_variants.py": 97.0,
    # The signed record's contract: models only, every line a field.
    "backend/app/schemas/chromosome_depth.py": 97.0,
    "backend/app/schemas/cnv_dosage.py": 97.0,
    # (100.0 measured locally: models only, every line a field)
    "backend/app/schemas/couple_screen.py": 97.0,
    "backend/app/schemas/gene_coverage.py": 97.0,
    # (100.0 measured locally: models only, every line a field)
    "backend/app/schemas/pgt_conclusion.py": 97.0,
    "backend/app/schemas/pregnancy.py": 97.0,
    "backend/app/schemas/homozygosity.py": 97.0,
    "backend/app/schemas/signed_record.py": 97.0,
    "backend/app/schemas/signed_record_base.py": 97.0,
    "backend/app/schemas/signed_record_findings.py": 97.0,
    "backend/app/schemas/signed_record_known_pathogenic.py": 97.0,
    "backend/app/schemas/signed_record_mito.py": 97.0,
    "backend/app/schemas/signed_record_nipt.py": 97.0,
    "backend/app/schemas/signed_record_qc.py": 97.0,
    "backend/app/schemas/signed_record_requested_panels.py": 97.0,
    "backend/app/schemas/signed_record_searches.py": 97.0,
    "backend/app/schemas/signed_record_second_hits.py": 97.0,
    "backend/app/schemas/signout_submissions.py": 97.0,
    # (100.0 measured locally: models only, every line a field)
    "backend/app/schemas/variant_explorer.py": 97.0,
    "backend/app/schemas/variant_summary.py": 97.0,
    "backend/app/schemas/sv_parents.py": 97.0,
    "backend/app/services/access_control.py": 97.0,
    "backend/app/services/acmg_points.py": 97.0,  # (100.0)
    # (100.0 measured locally: which review of a variant a reading for one of a family's
    # analyses reads, and which review a save in it writes)
    "backend/app/services/analysis_reviews.py": 97.0,
    "backend/app/services/annotation_manifest_service.py": 94.0,  # (97.1, 2026-11-03)
    "backend/app/services/assembly_lengths.py": 97.0,
    "backend/app/services/assembly_scope.py": 97.0,  # (100.0)
    "backend/app/services/auth_rate_limit_pg.py": 89.0,
    "backend/app/services/causal_variants.py": 97.0,
    # (89.4 measured locally: a conventional NIPT's ccnv output, read strictly)
    "backend/app/services/ccnv_output.py": 86.0,
    "backend/app/services/chromosome_depth.py": 97.0,
    "backend/app/services/classification_drift_service.py": 97.0,  # (100.0, 2026-11-03)
    # (94.7 measured locally: shared ClickHouse whole-family cleanup helper)
    "backend/app/services/clickhouse_family_cleanup.py": 91.0,
    "backend/app/services/clickhouse_variant_ddl.py": 88.0,
    "backend/app/services/clickhouse_variant_maintenance.py": 95.0,
    "backend/app/services/clickhouse_variant_project_copy.py": 96.0,
    # (93.8 and 91.7 measured locally: the family search's SQL builders, the one definition
    # of its small-variant filters, and the records it reads)
    "backend/app/services/clickhouse_variant_queries.py": 90.0,
    "backend/app/services/clickhouse_variant_records.py": 88.0,
    "backend/app/services/clickhouse_variant_storage.py": 95.0,  # (98.0, 2026-11-03; also floored combined)
    "backend/app/services/clinical_audit_service.py": 96.0,  # (99.7, 2026-11-03)
    "backend/app/services/clinical_cnv_kb_jobs.py": 96.0,  # (99.4, 2026-11-03)
    "backend/app/services/clinical_status.py": 100.0,  # (100.0, 2026-12-08)
    # (96.4 measured locally: each small variant's ClinVar in CoGA's own release, one release
    # per request)
    "backend/app/services/clinvar_coga.py": 93.0,
    # (98.2 measured locally: an import's ClinVar concordance with CoGA's release)
    "backend/app/services/clinvar_concordance.py": 95.0,
    # (97.2 measured locally: NCBI's newest weekly ClinVar VCF found, and downloaded with
    # its MD5 and SHA-256)
    "backend/app/services/clinvar_download.py": 94.0,
    # (100.0 measured locally: the ClinVar releases recorded per assembly, the current first)
    "backend/app/services/clinvar_releases.py": 97.0,
    # (100.0 measured locally: ClinVar's review status as stars, and its
    # conditions as a list)
    "backend/app/services/clinvar_review_status.py": 97.0,
    # (94.7 measured locally: ClinVar's VCF read into a release's rows, its header checked)
    "backend/app/services/clinvar_vcf.py": 91.0,
    # (93.0 measured locally: the daily check for a newer ClinVar release, the mail of a
    # refused one; its Postgres reads run in the integration suite)
    "backend/app/services/clinvar_weekly_load.py": 90.0,
    # (97.6 measured locally: the conventional NIPT's result rule)
    "backend/app/services/cnipt_finding_names.py": 97.0,
    "backend/app/services/cnipt_result.py": 94.0,
    # (96.9 measured locally: the conventional NIPT's result for a family)
    "backend/app/services/cnipt_service.py": 93.0,
    "backend/app/services/cnv_acmg_points.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/cnv_dosage.py": 97.0,  # (100.0, 2026-12-24)
    # (100.0, 98.3, 100.0 and 100.0 measured locally: the format of the package file
    # coga-package.json, the folder checked against it, what is wrong with it, and its reader)
    "backend/app/services/coga_package.py": 97.0,
    "backend/app/services/coga_package_files.py": 97.0,
    "backend/app/services/coga_package_issues.py": 97.0,
    "backend/app/services/coga_package_reader.py": 97.0,
    # (100.0 measured locally: the manifest the import reads for a package file)
    "backend/app/services/coga_package_manifest.py": 97.0,
    "backend/app/services/compound_het_phase.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/contamination_estimate.py": 97.0,
    "backend/app/services/pipeline_kinship.py": 97.0,
    "backend/app/services/segment_calls.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/coverage_content.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/coverage_read_depth.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/event_pipeline.py": 95.0,
    "backend/app/services/family_analysis_types.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/family_homozygosity.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/family_identifiers.py": 97.0,  # (100.0)
    # (100.0, 100.0 and 100.0 measured locally: what a family is analysed for, its region and model
    # and each member's statuses for it, the editor that sets it, and the writer that records each
    # change of it on the clinical audit trail)
    "backend/app/services/family_indication_editor.py": 97.0,
    "backend/app/services/family_indication_writer.py": 97.0,
    "backend/app/services/family_indications.py": 97.0,
    "backend/app/services/family_metadata_context.py": 94.0,
    # (95.2 measured locally: a package's APCAD files stored as the samples' apcad tracks)
    "backend/app/services/family_package_apcad.py": 92.0,
    "backend/app/services/family_package_availability.py": 95.0,  # (98.4, measured locally)
    "backend/app/services/family_package_causal_variants.py": 97.0,
    # (84.5 measured locally: a conventional NIPT package's ccnv entry, its checks and
    # Discover's draft)
    "backend/app/services/family_package_ccnv.py": 81.0,
    "backend/app/services/family_package_content_checks.py": 97.0,
    "backend/app/services/family_package_dataset_check.py": 95.0,  # (98.3, measured locally)
    "backend/app/services/family_package_discovery.py": 91.0,  # (94.9, measured locally)
    # (100.0 measured locally: the package fingerprint an import is queued
    # and checked with)
    "backend/app/services/family_package_fingerprint.py": 97.0,
    "backend/app/services/family_package_import_datasets.py": 90.0,
    "backend/app/services/family_package_import_messages.py": 90.0,
    "backend/app/services/family_package_jobs.py": 94.0,  # (97.3, 2026-11-03; also floored combined)
    "backend/app/services/family_package_patterns.py": 91.0,  # (94.2, measured locally)
    # (98.8 measured locally: a manifest's PGT metadata and the statuses it gives the family)
    "backend/app/services/family_package_pgt_metadata.py": 95.0,
    "backend/app/services/family_package_records.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/family_package_track_checks.py": 94.0,  # (97.7, measured locally)
    # (97.8 and 98.6 measured locally: the readers of a package's interval-track files, and the
    # one flow that replaces a sample's track from one of them)
    "backend/app/services/family_package_track_readers.py": 94.0,
    "backend/app/services/family_package_tracks.py": 95.0,
    "backend/app/services/family_package_validation.py": 92.0,  # (95.1, measured locally)
    "backend/app/services/family_package_variant_checks.py": 95.0,  # (98.7, measured locally)
    # (100.0 measured locally: a family's variants following it between projects)
    "backend/app/services/family_project_variants.py": 97.0,
    # (100.0 measured locally: the one order of a family's Postgres locks)
    "backend/app/services/family_lock_order.py": 97.0,
    "backend/app/services/family_structure_audit.py": 95.0,  # (98.6, 2026-11-03)
    "backend/app/services/family_structure_package_merge.py": 91.0,
    "backend/app/services/family_structure_service.py": 76.0,
    "backend/app/services/family_structure_validation.py": 81.0,
    "backend/app/services/family_variant_filters.py": 96.0,  # (99.3)
    "backend/app/services/family_variant_write_lock.py": 97.0,  # (100.0)
    "backend/app/services/gene_external_links.py": 90.0,
    "backend/app/services/gene_info_acmg_sf.py": 91.0,
    "backend/app/services/gene_info_dbnsfp_parser.py": 79.0,
    # (86.6 measured locally: gene-info refresh worker and reference catalog updates)
    "backend/app/services/gene_info_refresh.py": 83.0,
    # (98.5 measured locally: what the gene penetrance load reads of HPO and PanelApp)
    "backend/app/services/gene_penetrance_sources.py": 95.0,
    "backend/app/services/genotypes.py": 97.0,  # (100.0)
    "backend/app/services/haplotype_block_builder.py": 93.0,
    # (83.3 measured locally: the haplotype blocks and phase corrections a load of imputed
    # genotypes deletes, writes and records)
    "backend/app/services/haplotype_block_storage.py": 80.0,
    "backend/app/services/haplotype_ibd_matching.py": 94.0,
    "backend/app/services/haplotype_lineage_service.py": 91.0,  # (94.6, 2026-11-03)
    "backend/app/services/haplotype_pedigree.py": 95.0,
    "backend/app/services/haplotype_segmentation.py": 97.0,  # (100.0)
    # (89.6 measured locally: haplotype block view assembly, phasing summary, and tracks)
    "backend/app/services/haplotype_view_service.py": 86.0,
    "backend/app/services/hash_chain.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/homozygosity.py": 97.0,  # (99.4, measured locally)
    "backend/app/services/hpo_admin_service.py": 71.0,
    "backend/app/services/hpo_ontology_parser.py": 83.0,
    "backend/app/services/hpo_phenotype_audit.py": 89.0,
    # (90.1 measured locally: approving and refusing a delivery; the e2e tests
    # run the job sync)
    "backend/app/services/import_delivery_review.py": 87.0,
    # (100.0 measured locally: a folder added to the deliveries by hand)
    "backend/app/services/import_manual_delivery.py": 97.0,
    # (100.0 measured locally: the families imported from each listed folder)
    "backend/app/services/imported_package_folders.py": 97.0,
    "backend/app/services/integrity_anchor_service.py": 97.0,  # (100.0, 2026-11-03; also floored combined)
    # (100.0 measured locally: the results a worker process keeps, the NIPT analysis among
    # them, served only from equal inputs)
    "backend/app/services/kept_computations.py": 97.0,
    "backend/app/services/gene_depth.py": 97.0,  # (100.0, measured locally)
    # (what a gene's curated modes of inheritance ask of a variant)
    "backend/app/services/gene_inheritance_fit.py": 97.0,
    "backend/app/services/mito_heteroplasmy.py": 97.0,
    "backend/app/services/mitochondrial_analysis.py": 90.0,  # (93.0, 2026-11-03)
    "backend/app/services/monarch_semsim.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/nipt.py": 96.0,
    "backend/app/services/nipt_analysis.py": 94.0,  # (97.7)
    # (100.0 measured locally: what names a kept NIPT analysis and what it is computed from)
    "backend/app/services/nipt_analysis_cache.py": 97.0,
    "backend/app/services/nipt_artifact_pg.py": 87.0,
    "backend/app/services/nipt_coverage.py": 94.0,
    "backend/app/services/nipt_coverage_service.py": 89.0,
    # (the locked NIPT criteria's outer bound in SQL: every line runs in the unit tests)
    "backend/app/services/nipt_diagnostic_bound.py": 97.0,
    "backend/app/services/nipt_diagnostic_filters.py": 97.0,
    # (what names a kept NIPT list, what it is computed from, and the sign-out's refusal of one)
    "backend/app/services/nipt_kept_list.py": 97.0,
    # (the NIPT list's records annotated where a step reads their annotation)
    "backend/app/services/nipt_list_annotation.py": 97.0,
    "backend/app/services/nipt_loading.py": 97.0,
    "backend/app/services/nipt_observations.py": 96.0,
    "backend/app/services/nipt_qc_gate.py": 97.0,
    # (the NIPT list's search filters)
    "backend/app/services/nipt_query_filters.py": 97.0,
    # (100.0 measured locally: the NIPT quality checks' verdicts, which
    # the NIPT page shows and the signed record freezes)
    "backend/app/services/nipt_quality_checks.py": 97.0,
    "backend/app/services/nipt_service.py": 96.0,  # (99.0, 2026-11-03)
    "backend/app/services/nipt_target_coverage.py": 95.0,  # (98.6, 2026-11-03)
    "backend/app/services/nipt_triage.py": 96.0,  # (99.7, 2026-11-03)
    # (100.0 measured locally: the variant summary's NIPT-M statistics, read
    # from the NIPT analysis run; descriptive, the signed record does not hold them)
    "backend/app/services/nipt_variant_statistics.py": 97.0,
    "backend/app/services/nipt_views.py": 96.0,
    # (the label of one copy of a variant in a gene known for recessive disease alone)
    "backend/app/services/one_of_two_alleles.py": 97.0,
    # (99.5 measured locally: a package folder that changes, or goes, after its
    # import; the e2e tests run its rounds against a database)
    "backend/app/services/package_changed_after_import.py": 96.0,
    # (98.8 measured locally: a panel's genes looked up in the gene reference, per assembly)
    "backend/app/services/panel_gene_regions.py": 95.0,
    "backend/app/services/panel_panelapp_mendeliome.py": 87.0,
    # (100.0 measured locally: the signed analysis record, the gene-panel
    # versions a family's searches applied)
    "backend/app/services/panel_use_audit.py": 97.0,
    "backend/app/services/paraphase_pg.py": 91.0,
    # (85.8 measured locally: shared PED file parser and relationship validation)
    "backend/app/services/ped_parser.py": 82.0,
    # (100.0 measured locally: the relationship the recorded pedigree expects of each pair of
    # samples, which Sample QC grades the genotypes against)
    "backend/app/services/pedigree_relationships.py": 97.0,
    # (100.0 measured locally: the PGT embryo calls the family page
    # shows and a sign-out freezes)
    "backend/app/services/pgt_analysis.py": 97.0,
    "backend/app/services/pgt_carrier_tests.py": 97.0,
    # (100.0 measured locally: which conclusion of an analyst may follow which PGT embryo call)
    "backend/app/services/pgt_conclusion_rules.py": 97.0,
    "backend/app/services/pgt_copy_number.py": 97.0,
    "backend/app/services/pgt_disease_haplotype.py": 97.0,
    "backend/app/services/pgt_embryo_calls.py": 97.0,
    "backend/app/services/pgt_haplotype_blocks.py": 97.0,
    # (100.0 measured locally: the phasing-QC thresholds and verdict of an
    # embryo call, the owner's decision of 2026-10-20)
    "backend/app/services/pgt_embryo_qc.py": 97.0,
    # (100.0 measured locally: a recessive disorder's haplotypes, from the affected and the tested relatives)
    "backend/app/services/pgt_recessive_haplotype.py": 97.0,
    # (100.0 measured locally: the marker check of the relatives a PGT disease haplotype is read from)
    "backend/app/services/pgt_relative_markers.py": 97.0,
    # (100.0 measured locally: the members of a PGT family as the rules read them)
    "backend/app/services/pgt_rule_members.py": 97.0,
    "backend/app/services/phased_marker_service.py": 95.0,
    # (100.0 measured locally)
    "backend/app/services/pregnancy_population.py": 97.0,
    "backend/app/services/qc_threshold_service.py": 96.0,  # (99.5, 2026-11-03)
    # (97.6 measured locally: the repeat count-unit warning and QA's record)
    "backend/app/services/reference_load_jobs.py": 95.0,  # (100.0 measured locally)
    # (84.5 measured locally: GENCODE, cytoband, MANE, and HGNC reference parsers)
    "backend/app/services/reference_parsers.py": 81.0,
    "backend/app/services/repeat_count_units.py": 96.0,  # (99.1, 2026-11-03)
    "backend/app/services/repeat_expansion_classifier.py": 93.0,
    "backend/app/services/repeat_expansion_pg.py": 92.0,
    "backend/app/services/repeat_expansion_queries.py": 90.0,
    "backend/app/services/repeat_expansion_seeding.py": 94.0,
    # (100.0 measured locally: the parent each repeat allele of a child fits, or that CoGA cannot tell)
    "backend/app/services/repeat_parental_alleles.py": 97.0,
    # (100.0 measured locally: the report code the EPD report quotes)
    "backend/app/services/report_code.py": 97.0,
    "backend/app/services/report_signout_service.py": 97.0,  # (100.0 measured locally)
    "backend/app/services/review_pg_utils.py": 97.0,  # (100.0, 2026-11-03)
    # (100.0 measured locally: the gene look-up of a region of interest, which the family
    # page and the package import share)
    "backend/app/services/roi_gene_lookup.py": 97.0,
    # (100.0 measured locally: two samples of one person, the people the same-individual links
    # make, as the structure checks, Sample QC and the carrier screen read them)
    "backend/app/services/same_individual.py": 97.0,
    "backend/app/services/sample_integrity_qc.py": 96.0,  # (99.1, 2026-11-03)
    "backend/app/services/sample_integrity_service.py": 95.0,  # (98.6, 2026-11-03) feeds the sign-out gate
    # (98.2 measured locally: the conventional NIPT section of the signed
    # analysis record, and what of it gates the sign-out)
    "backend/app/services/signed_record_cnipt.py": 95.0,
    # (100.0 measured locally: what the signed analysis record freezes of the repeat calls and
    # the Paraphase results)
    "backend/app/services/signed_record_findings.py": 97.0,
    "backend/app/services/signed_record_known_pathogenic.py": 97.0,
    # (100.0 measured locally: what the signed analysis record freezes of the gene panels requested for
    # the analysis: what the marked searches read of each)
    "backend/app/services/signed_record_requested_panels.py": 97.0,
    # (the mitochondrial section of the signed analysis record)
    "backend/app/services/signed_record_mito.py": 95.0,
    # (100.0 measured locally: the NIPT section of the signed analysis
    # record)
    "backend/app/services/signed_record_nipt.py": 97.0,
    # (the phenotype and the indications the signed analysis record freezes)
    "backend/app/services/signed_record_question.py": 95.0,
    # (100.0 measured locally: which reported variants of the signed analysis record are each other's second
    # hit)
    "backend/app/services/signed_record_second_hits.py": 97.0,
    # (100.0 measured locally: what the signed analysis record freezes of
    # what the analysis looked at)
    "backend/app/services/signed_record_sections.py": 97.0,
    # (100.0 measured locally: the class 4 and 5 variants that are not on the report)
    "backend/app/services/signed_record_unreported.py": 97.0,
    # (100.0 measured locally: what the signed analysis record freezes of the reported
    # variants)
    "backend/app/services/signed_record_variants.py": 97.0,
    # (100.0 measured locally: why an analysis with a signed version is signed out again)
    "backend/app/services/signout_amendment.py": 97.0,
    # (100.0 measured locally: the clinical-audit event of a sign-out)
    "backend/app/services/signout_audit_event.py": 97.0,
    # (100.0 measured locally: what a sign-out of one of a family's analyses freezes and
    # checks)
    "backend/app/services/signout_scope.py": 97.0,
    # (100.0 measured locally: the sign-out check, kept per worker under the versions of its
    # inputs)
    "backend/app/services/signout_check.py": 97.0,
    # (100.0 measured locally: declarative sign-out blocking gates shared by sign-out and its check)
    "backend/app/services/signout_gate_messages.py": 96.0,
    "backend/app/services/signout_gates.py": 97.0,
    # (100.0 measured locally: what the family's imports left incomplete or unfinished, its package
    # folders' changes, and the refusal of a family being written)
    "backend/app/services/signout_import_state.py": 97.0,
    # (100.0 measured locally: the PGT indications a sign-out refuses or has the signer confirm)
    "backend/app/services/signout_indications.py": 97.0,
    # (100.0 measured locally: the analytical outcome the signer chooses, and what does not fit it)
    "backend/app/services/signout_outcome.py": 97.0,
    "backend/app/services/signout_queries.py": 97.0,
    # (100.0 measured locally: the reviews a sign-out freezes, read once before its drift gate, and
    # their evidence drift as frozen)
    "backend/app/services/signout_reviews.py": 97.0,
    # (100.0 measured locally: handing an analysis over for sign-out, and sending it back)
    "backend/app/services/signout_submission_mail.py": 97.0,
    "backend/app/services/signout_submissions.py": 97.0,
    # (100.0 measured locally: each small-variant callset named by its caller)
    "backend/app/services/small_variant_annotation_filters.py": 90.0,
    "backend/app/services/small_variant_callsets.py": 97.0,
    # (100.0 measured locally: a rewrite of a family's small-variant rows inside ClickHouse,
    # its steps and its restore)
    "backend/app/services/small_variant_entry_rewrite.py": 97.0,
    "backend/app/services/small_variant_gene_keys.py": 90.0,
    "backend/app/services/small_variant_inheritance_conditions.py": 90.0,
    "backend/app/services/small_variant_inheritance_pairs.py": 90.0,
    "backend/app/services/small_variant_locus_filters.py": 90.0,
    "backend/app/services/small_variant_review_pg.py": 93.0,
    "backend/app/services/small_variant_review_tags.py": 90.0,  # (93.8, 2026-11-03)
    # (100.0 measured locally: the family's small-variant rows a list reads, a page named
    # and then read by the table's sort key)
    "backend/app/services/small_variant_rows.py": 97.0,
    "backend/app/services/small_variant_sv_pairs.py": 97.0,
    # (100.0 measured locally: the stored-value readers the
    # mitochondrial, repeat and annotation-manifest services share)
    "backend/app/services/stored_values.py": 97.0,
    "backend/app/services/structural_variant_evidence.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/structural_variant_inheritance.py": 97.0,  # (100.0 measured locally)
    "backend/app/services/structural_variant_record_matching.py": 90.0,
    "backend/app/services/structural_variant_review_pg.py": 95.0,  # (98.3, 2026-11-03) CNV ACMG persistence
    # (100.0 measured locally: the per-sample SV upload and its rewrite of the callset's rows)
    "backend/app/services/structural_variant_upload.py": 97.0,
    # (91.0 measured locally: what an SV's annotation says, which the SV page shows and the
    # writer stores for the SV search's annotation filters and ranking)
    "backend/app/services/sv_annotation_info.py": 88.0,
    # (100.0 measured locally: the copy-loss rule of the SV
    # second hit and the SV ranking)
    "backend/app/services/sv_copy_change.py": 97.0,
    "backend/app/services/sv_gene_index_service.py": 96.0,  # (99.6, 2026-11-03)
    # (100.0 measured locally: where an SV lies against the genes, its exons or intron)
    "backend/app/services/sv_gene_location.py": 97.0,
    # (100.0 measured locally: which of the genes an SV overlaps is read first)
    "backend/app/services/sv_gene_ranking.py": 97.0,
    # (which variants the searches marked for an analysis cover)
    "backend/app/services/marked_search_genes.py": 97.0,
    # (100.0 measured locally: which small variants and SVs count as a second hit, and the phase and
    # badge drawn from them)
    "backend/app/services/second_hit_small_variants.py": 97.0,
    "backend/app/services/sv_second_hit_partners.py": 97.0,
    # (100.0, 99.0 and 99.4 measured locally: a carrier screen's couple over every data type)
    "backend/app/services/couple_rule.py": 97.0,
    "backend/app/services/couple_findings.py": 96.0,
    "backend/app/services/couple_screen.py": 96.0,
    # (100.0 measured locally: which two SVs of a gene are a second hit to each other, and the second hits of
    # each SV)
    "backend/app/services/sv_second_hit_pairs.py": 97.0,
    "backend/app/services/sv_second_hit_phase.py": 97.0,
    # (100.0 measured locally: the ISCN code an SV's card names it by, its copies read from the calls)
    "backend/app/services/sv_iscn.py": 97.0,
    # (100.0 measured locally: the known CNV regions an SV's loss or gain matches, and how much of each it covers)
    "backend/app/services/sv_known_cnv_regions.py": 97.0,
    # (100.0 measured locally: the SV ranking's score, by what an SV does to the genes it lies in)
    # (100.0 measured locally: a parent's call of a child's SV by the same caller, and their depth over
    # a CNV none of them has a call of, never as a verdict)
    "backend/app/services/sv_parent_evidence.py": 97.0,
    "backend/app/services/sv_prioritization.py": 97.0,
    # (100.0 measured locally: the repeat loci and Paraphase regions that gave a family's members no answer)
    "backend/app/services/unanswered_loci.py": 97.0,
    # (100.0 measured locally: which findings a sign-out lists as not finished, and why)
    "backend/app/services/unfinished_reviews.py": 97.0,
    # (91.2 measured locally: the Variant Explorer's carrier summary, the per-family
    # contributions, the writers' hook and the reconciler; its counts against the rows are
    # compared on real stores in the smoke job)
    "backend/app/services/variant_carrier_state.py": 88.0,
    "backend/app/services/variant_carrier_summary.py": 88.0,
    "backend/app/services/variant_explorer_carriers.py": 80.0,
    "backend/app/services/variant_explorer_filters.py": 94.0,
    # (100.0 measured locally: the column a family's small-variant or SV list is sorted by,
    # and the ORDER BY of each sort)
    "backend/app/services/variant_list_sort.py": 97.0,
    "backend/app/services/variant_prioritization.py": 97.0,
    # (100.0 measured locally: the Explorer's gene and transcript views a worker keeps,
    # served only for the same projects and inputs at the same cohort version)
    "backend/app/services/variant_query_common.py": 90.0,
    "backend/app/services/variant_record_builders.py": 90.0,
    "backend/app/services/variant_ranking_cache.py": 86.0,  # (89.5, 2026-11-03)
    # (96.6 measured locally: an uploaded file's lines, BGZF end, callset and fields, and its
    # reader off the event loop)
    "backend/app/services/variant_upload_files.py": 93.0,
    # (97.7 measured locally: the small-variant upload and what a failure in each of its
    # phases undoes)
    "backend/app/services/variant_upload_service.py": 94.0,
    # (98.3 measured locally: streaming small-variant VCF record parser)
    "backend/app/services/variant_upload_stream.py": 95.0,
    "backend/app/services/vcf_content.py": 97.0,
    "backend/app/services/wilson_interval.py": 97.0,
    # (100.0 measured locally: the stop of the package-import, import-watcher,
    # gene-reference and ancestry workers, which they share)
    "backend/app/services/worker_tasks.py": 97.0,
}

# The combined unit + smoke + e2e report (the ``coverage`` CI job), for the modules the unit
# job alone under-reports because real datastores exercise them.
COMBINED_GLOBAL_FLOOR = 89.0  # (92.7, 2026-11-03)
COMBINED_FLOORS: dict[str, float] = {
    # (98.0 measured locally: the event logs' retention, whose export and removal the smoke
    # job's real Postgres runs)
    "backend/app/event_log_retention.py": 95.0,
    "backend/app/routers/families_gene_coverage.py": 90.0,
    "backend/app/routers/families_homozygosity.py": 97.0,  # (100.0, measured locally)
    "backend/app/routers/families_marked_searches.py": 97.0,  # (100.0, measured locally)
    # (100.0 measured locally: the couple of a carrier screen, whose page the e2e job requests)
    "backend/app/routers/families_couple_screen.py": 97.0,
    # (100.0 measured locally: the gene panels requested for an analysis, whose rows, locks and audit
    # events the smoke and e2e jobs' real Postgres keeps)
    "backend/app/routers/families_requested_panels.py": 97.0,
    "backend/app/services/requested_panel_update.py": 97.0,
    "backend/app/services/requested_panels.py": 97.0,
    "backend/app/services/analysis_gene_panel.py": 93.0,  # (95.9 measured locally)
    "backend/app/routers/families_submissions.py": 90.0,  # (92.0, measured locally)
    "backend/app/routers/signout_queue.py": 97.0,
    "backend/app/services/analysis_pregnancy.py": 97.0,  # (100.0 measured locally)
    "backend/app/services/analysis_request.py": 97.0,  # (100.0 measured locally)
    "backend/app/services/annotation_manifest_service.py": 95.0,  # (98.8, 2026-11-03)
    "backend/app/services/clickhouse_family_annotations.py": 90.0,
    "backend/app/services/clickhouse_family_cfdna.py": 90.0,
    "backend/app/services/clickhouse_family_genotypes.py": 90.0,
    "backend/app/services/clickhouse_family_homozygosity.py": 97.0,  # (100.0, measured locally)
    "backend/app/services/clickhouse_family_panels.py": 90.0,
    "backend/app/services/clickhouse_family_phenotype.py": 90.0,
    "backend/app/services/clickhouse_family_ranking.py": 90.0,
    "backend/app/services/clickhouse_family_shared.py": 90.0,
    "backend/app/services/clickhouse_family_small_items.py": 90.0,
    "backend/app/services/clickhouse_family_small_pages.py": 90.0,
    "backend/app/services/clickhouse_family_small_prioritized.py": 90.0,
    "backend/app/services/clickhouse_family_small_reads.py": 90.0,
    "backend/app/services/clickhouse_family_sv_annotations.py": 90.0,
    "backend/app/services/clickhouse_family_sv_rarity.py": 95.0,
    "backend/app/services/clickhouse_family_sv_search.py": 90.0,
    "backend/app/services/clickhouse_family_variants.py": 90.0,  # (93.9 before the split, 2026-11-03)
    "backend/app/services/clickhouse_variant_storage.py": 96.0,  # (99.2, 2026-11-03)
    "backend/app/services/clinical_audit_service.py": 96.0,  # (99.7, 2026-11-03)
    # (93.1 and 100.0 measured locally: a ClinVar release's load, whose job rows, release and
    # partitions the smoke job's real Postgres and ClickHouse run)
    "backend/app/services/clinvar_load_jobs.py": 90.0,
    # (measured locally with the end-to-end run, whose real Postgres runs its save)
    "backend/app/services/cnipt_assessment_pg.py": 95.0,
    # (100.0 measured locally: how other reviews classify a variant, whose reads the smoke job's
    # real Postgres and ClickHouse run)
    "backend/app/services/earlier_classifications.py": 97.0,
    "backend/app/services/earlier_sv_classifications.py": 97.0,
    # (95.2 measured locally: the current gene penetrance list as the variant list, the ranking
    # and the manifest read it, on the smoke job's real Postgres)
    "backend/app/services/family_purpose.py": 97.0,
    "backend/app/services/gene_names.py": 96.0,  # (99.4, measured locally)
    "backend/app/services/gene_penetrance.py": 92.0,
    # (93.9 measured locally: the gene penetrance list's loads and daily check, whose job rows and
    # lists the smoke job's real Postgres runs)
    "backend/app/services/gene_penetrance_jobs.py": 90.0,
    # (100.0 measured locally: the signed analyses CoGA's current ClinVar release classifies
    # otherwise, per project)
    "backend/app/services/clinvar_reanalysis.py": 97.0,
    # (100.0 measured locally: the alleles that became pathogenic since the sign-out, whose stored
    # calls the smoke job's real ClickHouse reads)
    "backend/app/services/clinvar_new_pathogenic.py": 97.0,
    # (100.0 measured locally: the names of a couple's genes, read from the smoke job's real Postgres)
    "backend/app/services/couple_genes.py": 97.0,
    # (98 measured locally: the depth of the panels' genes, whose rows and carriers the e2e job's
    # real Postgres and ClickHouse read)
    "backend/app/services/gene_coverage.py": 95.0,
    "backend/app/services/gene_depth_pg.py": 95.0,
    # (99.4 measured locally: the searches marked for an analysis, whose rows, locks and audit
    # events the e2e job's real Postgres keeps)
    "backend/app/services/marked_searches.py": 96.0,
    # (100.0 measured locally: the variants in genes linked to a disease since the sign-out, whose
    # search the smoke job's real ClickHouse runs)
    "backend/app/services/new_gene_candidates.py": 97.0,
    # (96.8 measured locally: the gene panels as stored and shown, whose list, detail and versions
    # the smoke and e2e jobs' real Postgres reads)
    "backend/app/services/panel_catalog.py": 93.0,
    # (100.0 measured locally: the analyst's conclusion of a PGT embryo, whose saves the smoke job's
    # real Postgres runs)
    "backend/app/services/pgt_conclusion_pg.py": 97.0,
    # (100.0 measured locally: the reviewed variants an overwrite import changed, whose stored
    # calls the smoke job's real Postgres and ClickHouse read)
    "backend/app/services/reviewed_variant_changes.py": 97.0,
    "backend/app/services/signed_analyses.py": 97.0,
    "backend/app/services/clinvar_release_store.py": 97.0,
    "backend/app/services/family_package_dataset_job.py": 83.0,
    "backend/app/services/family_package_datasets.py": 83.0,
    "backend/app/services/family_package_datasets_copy_number.py": 83.0,
    "backend/app/services/family_package_datasets_mito.py": 83.0,
    "backend/app/services/family_package_datasets_pgt_nipt.py": 83.0,
    "backend/app/services/family_package_datasets_qc.py": 83.0,
    "backend/app/services/family_package_datasets_repeats.py": 83.0,
    "backend/app/services/family_package_datasets_small_variants.py": 83.0,
    "backend/app/services/family_package_datasets_structural_variants.py": 83.0,
    "backend/app/services/family_package_import.py": 93.0,  # (96.0)
    "backend/app/services/family_package_jobs.py": 96.0,  # (99.3, 2026-11-03)
    "backend/app/services/family_package_registration.py": 85.0,  # (88.6, 2026-11-03)
    "backend/app/services/family_package_deletions.py": 85.0,
    "backend/app/services/family_package_flags.py": 85.0,
    "backend/app/services/family_package_marks.py": 85.0,
    "backend/app/services/family_package_provenance.py": 85.0,
    "backend/app/services/family_package_members.py": 85.0,
    "backend/app/services/family_package_raw_files.py": 85.0,
    "backend/app/services/family_package_roi.py": 85.0,
    # (95.4 measured locally: the reviews of repeat loci and Paraphase
    # regions, whose saves and record the e2e tests exercise)
    "backend/app/services/finding_review_pg.py": 93.0,  # (96.0, 2026-11-03)
    # (99.3 measured locally: the corrections of a delivery's package, whose
    # stored revisions and checks again the e2e tests run)
    "backend/app/services/import_delivery_revisions.py": 96.0,
    # (94.4 measured locally: the import watcher, whose rounds the e2e tests run)
    "backend/app/services/import_watcher.py": 91.0,
    "backend/app/services/import_watcher_assess.py": 91.0,
    "backend/app/services/import_watcher_checks.py": 91.0,
    "backend/app/services/import_watcher_common.py": 91.0,
    "backend/app/services/import_watcher_deliveries.py": 91.0,
    "backend/app/services/import_watcher_folders.py": 91.0,
    "backend/app/services/import_watcher_store.py": 91.0,
    "backend/app/services/integrity_anchor_service.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/metadata_service.py": 65.0,
    "backend/app/services/project_metadata_service.py": 55.0,
    "backend/app/services/report_signout_service.py": 97.0,  # (100.0, 2026-11-03)
    # (the sign-out queue's statements run on the smoke and e2e jobs' real Postgres)
    "backend/app/services/signout_submission_pg.py": 97.0,
    "backend/app/services/small_variant_review_tags.py": 94.0,  # (97.9, 2026-11-03)
    "backend/app/services/structural_variant_evidence.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/structural_variant_inheritance.py": 97.0,  # (100.0 measured locally)
    "backend/app/services/structural_variant_review_pg.py": 95.0,  # (98.3, 2026-11-03) CNV ACMG persistence
    # (the unit job alone measures 87.3: the rest of the structural-variant SQL filters runs on the
    # smoke and e2e jobs' real ClickHouse)
    "backend/app/services/structural_variant_sql_filters.py": 90.0,
    # (100.0 measured locally: how many other families carry an SV, the count and the filter
    # whose SQL the smoke job runs on its real ClickHouse)
    "backend/app/services/sv_cohort_recurrence.py": 97.0,
    "backend/app/services/sv_gene_index_service.py": 97.0,  # (100.0, 2026-11-03)
    "backend/app/services/user_account_service.py": 36.0,
    "backend/app/services/variant_ranking_cache.py": 97.0,  # (100.0, 2026-11-03)
}


def type_checked_modules(pyproject: str = "pyproject.toml") -> list[str]:
    """The modules the type-check gate lists: the clinical-critical set (AGENTS.md)."""
    with open(pyproject, "rb") as handle:
        return list(tomllib.load(handle)["tool"]["mypy"]["files"])


def main(path: str, *, combined: bool = False) -> int:
    with open(path) as handle:
        data = json.load(handle)
    files = data.get("files", {})
    failures: list[str] = []
    global_floor = COMBINED_GLOBAL_FLOOR if combined else GLOBAL_FLOOR
    module_floors = COMBINED_FLOORS if combined else MODULE_FLOORS

    overall = data.get("totals", {}).get("percent_covered", 0.0)
    status = "OK " if overall >= global_floor else "LOW"
    print(f"[{status}] overall {overall:5.1f}%  (floor {global_floor:.0f}%)")
    if overall < global_floor:
        failures.append(f"overall {overall:.1f}% < {global_floor:.0f}%")

    unfloored = sorted(set(type_checked_modules()) - set(MODULE_FLOORS) - set(COMBINED_FLOORS))
    for module in unfloored:
        failures.append(f"{module}: type-checked as clinical-critical but has no coverage floor")
        print(f"[ERR] {module}: no coverage floor")

    for module, floor in sorted(module_floors.items()):
        info = files.get(module)
        if info is None:
            failures.append(f"{module}: NOT FOUND in coverage report")
            print(f"[ERR] {module}: not found in coverage report")
            continue
        covered = info["summary"]["percent_covered"]
        status = "OK " if covered >= floor else "LOW"
        print(f"[{status}] {covered:5.1f}%  (floor {floor:4.0f}%)  {module}")
        if covered < floor:
            failures.append(f"{module}: {covered:.1f}% < {floor:.0f}%")

    if failures:
        print("\nCoverage floor FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        print("\nAdd tests, or (if intentional) adjust the floor in scripts/check-coverage-floor.py.")
        return 1
    print("\nAll coverage floors met.")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    combined = "--combined" in args
    paths = [arg for arg in args if arg != "--combined"]
    sys.exit(main(paths[0] if paths else "coverage.json", combined=combined))
