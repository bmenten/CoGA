"""Imports one dataset of a package: the dispatch to the importer registered for its type
(the importers live in the ``family_package_dataset*`` modules) and the phenotypes."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping
from sqlalchemy.ext.asyncio import AsyncSession
from ..schemas import FamilyImportDatasetSummary
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .hpo_service import PhenotypeImport, import_family_hpo_annotations
from .family_package_common import DatasetProgressCallback, FamilyPackageBundle, ImportRefused
from .family_package_registration import _register_only
from .family_package_validation import _manifest_hpo_rows
from .family_package_dataset_job import (
    DATASET_IMPORTERS,
    DatasetImportJob,
)
# Importing the dataset modules registers their importers.
from . import (
    family_package_datasets_copy_number,
    family_package_datasets_mito,
    family_package_datasets_pgt_nipt,
    family_package_datasets_qc,
    family_package_datasets_repeats,
    family_package_datasets_small_variants,
    family_package_datasets_structural_variants,
)

_REGISTERED_DATASET_MODULES = (
    family_package_datasets_small_variants,
    family_package_datasets_structural_variants,
    family_package_datasets_copy_number,
    family_package_datasets_pgt_nipt,
    family_package_datasets_repeats,
    family_package_datasets_mito,
    family_package_datasets_qc,
)


async def _import_phenotypes_dataset(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    summary: FamilyImportDatasetSummary,
    family_context: FamilyMetadataContext,
    sample_contexts: dict[str, SampleMetadataContext],
    phenotype_import: PhenotypeImport | None = None,
) -> FamilyImportDatasetSummary:
    """Import the package's phenotypes (the HPO terms its manifest gives members). What they
    change is recorded on the family's clinical audit trail as made by ``phenotype_import``, the
    import that runs this: without it nothing is written."""
    rows = _manifest_hpo_rows(bundle.manifest, family_context.family_id)
    if not rows:
        # Nothing to import: registered, as a dataset that carries nothing is, which an
        # import counts as brought again (not skipped, as an update's skip is).
        return await _register_only(summary, "No HPO phenotype annotation rows were imported")
    if phenotype_import is None:
        # A clinical audit event names who changed a family's phenotypes: none is written
        # without one.
        raise RuntimeError("A phenotype import needs the import that runs it, for its audit events")
    result = await import_family_hpo_annotations(
        session,
        family_uuid=family_context.family_uuid,
        family_id=family_context.family_id,
        sample_uuids_by_id={
            sample_id: sample_context.sample_uuid
            for sample_id, sample_context in sample_contexts.items()
        },
        rows=rows,
        # The manifest CoGA kept for the import's job: no file of the package.
        origin=replace(phenotype_import, files=(f"manifest kept in CoGA (sha256 {bundle.manifest_sha256})",)),
    )
    status = "imported" if result["imported"] else "skipped"
    if result["errors"]:
        status = "warning" if result["imported"] else "skipped"
    return summary.model_copy(
        update={
            "status": status,
            "message": (
                f"Imported {result['imported']} HPO phenotype annotation row(s)"
                if result["imported"]
                else "No HPO phenotype annotation rows were imported"
            ),
            "summary": {
                **result,
                "assumption": "PED phenotype remains coarse affected/unaffected status; detailed HPO phenotypes are stored in individual_hpo.",
            },
        }
    )


async def _import_dataset(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    summary: FamilyImportDatasetSummary,
    family_context: FamilyMetadataContext,
    sample_contexts: dict[str, SampleMetadataContext],
    conflict_mode: str = "overwrite",
    progress: DatasetProgressCallback | None = None,
    skipped_samples: set[str] | None = None,
    scope: Mapping[str, Any] | None = None,
    phenotype_import: PhenotypeImport | None = None,
) -> FamilyImportDatasetSummary:
    """Import one dataset of the package through its registered importer. Each sample an
    update leaves as it was, its rows being there, is added to ``skipped_samples``
    (``DatasetImportJob.skipped_samples``); ``scope`` is what the import records the
    dataset as replacing (``DatasetImportJob.scope``); ``phenotype_import`` is the import
    the phenotypes' audit events name."""
    if summary.dataset_type == "phenotypes":
        # Not a manifest dataset: the phenotypes come from the package's HPO rows.
        return await _import_phenotypes_dataset(
            session,
            bundle=bundle,
            summary=summary,
            family_context=family_context,
            sample_contexts=sample_contexts,
            phenotype_import=phenotype_import,
        )
    dataset = bundle.manifest.datasets.get(summary.dataset_type)
    if dataset is None or not dataset.enabled:
        return summary
    importer = DATASET_IMPORTERS.get(summary.dataset_type)
    if importer is None:
        # A validated, enabled dataset with no importer would otherwise report success
        # while importing nothing. Fail loudly instead: adding a dataset type to
        # SUPPORTED_DATASETS without an importer is a bug, not a runtime condition.
        raise ImportRefused(
            f"No importer is registered for dataset type '{summary.dataset_type}'"
        )
    return await importer(
        DatasetImportJob(
            session=session,
            bundle=bundle,
            dataset=dataset,
            summary=summary,
            family_context=family_context,
            sample_contexts=sample_contexts,
            conflict_mode=conflict_mode,
            progress=progress,
            skipped_samples=skipped_samples if skipped_samples is not None else set(),
            scope=scope,
        )
    )
