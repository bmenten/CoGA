"""Shared ClickHouse cleanup helper for whole-family deletion and replacement.

Deletes a family's small variants, structural variants, and interval tracks across
all of its assemblies in ClickHouse while recording each store reach on the
caller's :class:`FamilyDeletion` tracker (when supplied).
"""

from __future__ import annotations

from collections.abc import Iterable

from .clickhouse_interval_tracks import delete_interval_tracks
from .clickhouse_variant_storage import (
    delete_family_small_variants,
    delete_family_structural_variants,
)
from .family_package_deletions import DataReach, FamilyDeletion
from .family_package_flags import INTERVAL_TRACK_DATA, SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA


async def delete_family_clickhouse_data(
    family_uuid: str,
    assembly_names: Iterable[str],
    deletion: FamilyDeletion | None = None,
) -> None:
    """Delete a family's small variants, structural variants, and interval tracks in ClickHouse."""
    for assembly_name in assembly_names:
        if not assembly_name:
            continue
        if deletion is not None:
            deletion.reach(DataReach(SMALL_VARIANT_DATA))
        await delete_family_small_variants(assembly_name, family_uuid)
        if deletion is not None:
            deletion.reach(DataReach(STRUCTURAL_VARIANT_DATA))
        await delete_family_structural_variants(assembly_name, family_uuid)
        if deletion is not None:
            deletion.reach(DataReach(INTERVAL_TRACK_DATA))
        await delete_interval_tracks(assembly_name, family_uuid=family_uuid)
