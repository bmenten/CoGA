"""The family context the single-proband tests build their queries on."""

from __future__ import annotations

from backend.app.services.family_metadata_context import FamilyMetadataContext


def proband_context() -> FamilyMetadataContext:
    """The family ``F1`` of one affected proband, ``S1``, on GRCh38, read whole."""
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="F1",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_uuid": "uuid-S1", "sample_id": "S1", "role": "proband", "clinical_status": "affected"}],
        sample_uuid_to_name={"uuid-S1": "S1"},
        sample_name_to_uuid={"S1": "uuid-S1"},
        affected_sample_names=["S1"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )
