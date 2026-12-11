#!/usr/bin/env python3
"""Enforce a shrink-only ratchet on backend modules outside [tool.mypy].

Every Python module under backend/app/ (excluding __init__.py) must either be listed
under [tool.mypy].files in pyproject.toml or appear in UNTYPED_EXCLUSIONS below.
New modules must type-check clean and be added to [tool.mypy].files; entries in
UNTYPED_EXCLUSIONS may only be removed as modules graduate into the mypy gate.
"""

from __future__ import annotations

import pathlib
import sys
import tomllib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

# Shrink-only allowlist of remaining ungated backend/app modules.
UNTYPED_EXCLUSIONS: frozenset[str] = frozenset(
    {
    "backend/app/ancestry_schemas.py",
    "backend/app/core/azure.py",
    "backend/app/core/cas.py",
    "backend/app/core/clickhouse.py",
    "backend/app/core/coga_logging.py",
    "backend/app/core/config.py",
    "backend/app/core/content_disposition.py",
    "backend/app/core/csv_export.py",
    "backend/app/core/family_folders.py",
    "backend/app/core/html_sanitize.py",
    "backend/app/core/http_resilience.py",
    "backend/app/core/pg_storable.py",
    "backend/app/core/postgres.py",
    "backend/app/core/postgres_migrations.py",
    "backend/app/core/sql.py",
    "backend/app/core/url_path.py",
    "backend/app/db_migrate.py",
    "backend/app/dependencies.py",
    "backend/app/main.py",
    "backend/app/middleware/client_disconnect.py",
    "backend/app/middleware/client_ip.py",
    "backend/app/middleware/compression.py",
    "backend/app/middleware/request_logging.py",
    "backend/app/middleware/security_headers.py",
    "backend/app/routers/admin.py",
    "backend/app/routers/ancestry.py",
    "backend/app/routers/assemblies.py",
    "backend/app/routers/auth.py",
    "backend/app/routers/bed.py",
    "backend/app/routers/blacklist.py",
    "backend/app/routers/chromosomes.py",
    "backend/app/routers/cnvs.py",
    "backend/app/routers/cram.py",
    "backend/app/routers/dgv.py",
    "backend/app/routers/families.py",
    "backend/app/routers/families_cnipt.py",
    "backend/app/routers/families_nipt.py",
    "backend/app/routers/families_reports.py",
    "backend/app/routers/families_small_variants.py",
    "backend/app/routers/families_structural_variants.py",
    "backend/app/routers/families_tracks.py",
    "backend/app/routers/family_imports.py",
    "backend/app/routers/family_qc_reports.py",
    "backend/app/routers/gene_penetrance.py",
    "backend/app/routers/genes.py",
    "backend/app/routers/health.py",
    "backend/app/routers/hpo.py",
    "backend/app/routers/lookups.py",
    "backend/app/routers/metrics.py",
    "backend/app/routers/panels.py",
    "backend/app/routers/ped.py",
    "backend/app/routers/product.py",
    "backend/app/routers/projects.py",
    "backend/app/routers/query_params.py",
    "backend/app/routers/raw_file_downloads.py",
    "backend/app/routers/repeat_expansions.py",
    "backend/app/routers/report_codes.py",
    "backend/app/routers/segmental_duplications.py",
    "backend/app/routers/signal_tracks.py",
    "backend/app/routers/species.py",
    "backend/app/routers/structural_variants.py",
    "backend/app/routers/ui_events.py",
    "backend/app/routers/variant_explorer.py",
    "backend/app/schemas/admin.py",
    "backend/app/schemas/auth.py",
    "backend/app/schemas/cnipt.py",
    "backend/app/schemas/common.py",
    "backend/app/schemas/families.py",
    "backend/app/schemas/genes.py",
    "backend/app/schemas/hpo.py",
    "backend/app/schemas/imports.py",
    "backend/app/schemas/mito.py",
    "backend/app/schemas/nipt.py",
    "backend/app/schemas/pgt.py",
    "backend/app/schemas/product.py",
    "backend/app/schemas/projects.py",
    "backend/app/schemas/qc.py",
    "backend/app/schemas/reference.py",
    "backend/app/schemas/reviews.py",
    "backend/app/schemas/sample_integrity.py",
    "backend/app/schemas/traceability.py",
    "backend/app/schemas/tracks.py",
    "backend/app/schemas/variants.py",
    "backend/app/services/account_activation_mail.py",
    "backend/app/services/account_notifications.py",
    "backend/app/services/admin_service.py",
    "backend/app/services/analysis_gene_panel.py",
    "backend/app/services/analysis_scope.py",
    "backend/app/services/ancestry_callsets.py",
    "backend/app/services/ancestry_choices.py",
    "backend/app/services/ancestry_projection.py",
    "backend/app/services/ancestry_service.py",
    "backend/app/services/annotation_table_parser.py",
    "backend/app/services/audit_log_pg.py",
    "backend/app/services/bed_service.py",
    "backend/app/services/bounded_download.py",
    "backend/app/services/clickhouse_column_bounds.py",
    "backend/app/services/clickhouse_coverage_windows.py",
    "backend/app/services/clickhouse_family_snapshot.py",
    "backend/app/services/clickhouse_integrity_monitor.py",
    "backend/app/services/clickhouse_interval_tracks.py",
    "backend/app/services/clickhouse_small_variants.py",
    "backend/app/services/clickhouse_variant_ids.py",
    "backend/app/services/clickhouse_variant_rows.py",
    "backend/app/services/cytoband_labels.py",
    "backend/app/services/data_scope.py",
    "backend/app/services/dgv_load_jobs.py",
    "backend/app/services/ensembl_gene_ids.py",
    "backend/app/services/event_log_paging.py",
    "backend/app/services/family_assignment_mail.py",
    "backend/app/services/family_catalog.py",
    "backend/app/services/family_member_management_service.py",
    "backend/app/services/family_package_bigwig.py",
    "backend/app/services/family_package_common.py",
    "backend/app/services/family_package_long_read.py",
    "backend/app/services/family_package_manifest.py",
    "backend/app/services/family_package_mito_table.py",
    "backend/app/services/family_package_nipt.py",
    "backend/app/services/family_package_pgt.py",
    "backend/app/services/family_package_qc.py",
    "backend/app/services/family_package_source.py",
    "backend/app/services/family_package_variants.py",
    "backend/app/services/family_people.py",
    "backend/app/services/family_record_revision.py",
    "backend/app/services/family_service.py",
    "backend/app/services/family_status_service.py",
    "backend/app/services/family_variant_statistics.py",
    "backend/app/services/gencode_import.py",
    "backend/app/services/gene_constraint_metrics.py",
    "backend/app/services/gene_info_bulk_sources.py",
    "backend/app/services/gene_info_external.py",
    "backend/app/services/gene_info_jobs_pg.py",
    "backend/app/services/gene_lookup_sql.py",
    "backend/app/services/gene_metadata_service.py",
    "backend/app/services/github_releases_service.py",
    "backend/app/services/haplotype_phase_correction.py",
    "backend/app/services/hpo_release_download.py",
    "backend/app/services/hpo_service.py",
    "backend/app/services/import_progress.py",
    "backend/app/services/member_file_access.py",
    "backend/app/services/monarch_ingest.py",
    "backend/app/services/monarch_phenotype_score.py",
    "backend/app/services/operational_metrics.py",
    "backend/app/services/outgoing_mail.py",
    "backend/app/services/package_file_reads.py",
    "backend/app/services/package_folder_sign_out.py",
    "backend/app/services/panel_metadata_service.py",
    "backend/app/services/panelapp_service.py",
    "backend/app/services/ped_service.py",
    "backend/app/services/pedigree_text.py",
    "backend/app/services/per_sample_small_variants.py",
    "backend/app/services/postgres_family_snapshot.py",
    "backend/app/services/project_summaries.py",
    "backend/app/services/raw_file_download_tickets.py",
    "backend/app/services/raw_import_files_pg.py",
    "backend/app/services/reference_auto_load.py",
    "backend/app/services/reference_metadata_service.py",
    "backend/app/services/reference_source_service.py",
    "backend/app/services/repeat_expansion_catalog.py",
    "backend/app/services/sample_tissue.py",
    "backend/app/services/sex_chromosomes.py",
    "backend/app/services/small_variant_called_samples.py",
    "backend/app/services/small_variant_gene_total.py",
    "backend/app/services/small_variant_review_acmg.py",
    "backend/app/services/small_variant_review_presets.py",
    "backend/app/services/small_variant_review_repository.py",
    "backend/app/services/structural_variant_ingest.py",
    "backend/app/services/structural_variant_summary.py",
    "backend/app/services/ui_event_pg.py",
    "backend/app/services/upload_safety.py",
    "backend/app/services/user_accounts.py",
    "backend/app/services/variant_annotation_parser.py",
    "backend/app/services/variant_explorer_service.py",
    "backend/app/services/variant_explorer_views.py",
    "backend/app/services/vcf_call_metrics.py",
    "backend/app/services/vcf_fields.py",
    "backend/app/services/vcf_header_provenance.py",
    }
)


def main() -> int:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    gated = set(pyproject["tool"]["mypy"]["files"])
    actual = {
        str(path.relative_to(REPO_ROOT))
        for path in (REPO_ROOT / "backend" / "app").rglob("*.py")
        if path.name != "__init__.py"
    }
    failures: list[str] = []

    missing_gated = sorted(gated - actual)
    for mod in missing_gated:
        failures.append(f"{mod}: listed in [tool.mypy].files but does not exist")

    untracked = sorted(actual - gated - UNTYPED_EXCLUSIONS)
    for mod in untracked:
        failures.append(f"{mod}: new untyped backend module; type-check and add to [tool.mypy].files")

    graduated = sorted(UNTYPED_EXCLUSIONS & gated)
    for mod in graduated:
        failures.append(f"{mod}: already in [tool.mypy].files; remove from UNTYPED_EXCLUSIONS")

    stale = sorted(UNTYPED_EXCLUSIONS - actual)
    for mod in stale:
        failures.append(f"{mod}: no longer exists; remove from UNTYPED_EXCLUSIONS")

    if failures:
        print("Mypy ratchet FAILED:")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    print(
        f"Mypy ratchet OK: {len(gated)} gated modules, "
        f"{len(UNTYPED_EXCLUSIONS)} remaining exclusions."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
