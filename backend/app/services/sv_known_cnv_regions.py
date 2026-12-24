"""The known CNV regions an SV overlaps, and how much of each it covers.

The clinical CNV knowledgebase (``clinical_cnvs``) holds ClinGen's dosage-curated regions and
its recurrent CNV regions, the named microdeletion and microduplication syndromes. A loss is
matched to a region ClinGen scores 3 for haploinsufficiency, or to a recurrent one; a gain to a
region it scores 3 for triplosensitivity, or to a recurrent one. An SV that changes no copy is
matched to none. Each match states the fraction of the region the SV covers, so a deletion of
the whole 22q11.2 region reads apart from one of a small part of it. An assembly without a
knowledgebase gives no answer (None), never an empty list, which would read as no known region.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import KnownCnvRegionOut
from ..schemas.common import CopyChange
from ..schemas.signed_record_base import SnapshotClinicalCnvRelease
from .data_scope import normalize_chromosome
from .stored_values import iso_or_text, strict_int_or_none, text_or_none
from .sv_copy_change import COPY_LOSS

# ClinGen's score for sufficient evidence of dosage sensitivity: an established region, as the
# ClinGen CNV criteria 2A and 2B name it.
ESTABLISHED_DOSAGE_SCORE = 3
# The share of a region a loss or gain covers, at least, for the SV search to keep it as that
# known CNV however common it is (``keep_known_cnvs``): half, the owner's choice of 2026-12-22.
KNOWN_CNV_SHARE = (1, 2)


@dataclass(frozen=True)
class KnownCnvRegion:
    """One knowledgebase region, its chromosome without a ``chr`` prefix."""

    id: str
    label: str
    chr: str
    start: int
    end: int
    cytoband: str | None
    recurrent: bool
    hi_score: int | None
    ts_score: int | None

    def matches(self, change: CopyChange) -> bool:
        """Whether a ``change`` over this region is the known syndrome's: a recurrent region
        either way, a curated one by its score for that change."""
        score = self.hi_score if change == COPY_LOSS else self.ts_score
        return self.recurrent or score == ESTABLISHED_DOSAGE_SCORE


async def fetch_known_cnv_regions(
    session: AsyncSession, *, assembly_id: str | None
) -> list[KnownCnvRegion] | None:
    """Every region of the assembly's knowledgebase, a few hundred; None where the assembly has
    none, so no SV of it can be said to overlap no known region."""
    if not assembly_id:
        return None
    result = await session.execute(
        text(
            """
            SELECT id::text AS id, chr, start, "end", label, cytoband, recurrent, hi_score, ts_score
            FROM clinical_cnvs
            WHERE assembly_id = CAST(:assembly_id AS uuid)
            """
        ),
        {"assembly_id": assembly_id},
    )
    regions = [
        KnownCnvRegion(
            id=row["id"],
            label=row["label"],
            chr=normalize_chromosome(row["chr"]),
            start=int(row["start"]),
            end=int(row["end"]),
            cytoband=row["cytoband"],
            recurrent=bool(row["recurrent"]),
            hi_score=row["hi_score"],
            ts_score=row["ts_score"],
        )
        for row in result.mappings().all()
    ]
    return regions or None


_CLINICAL_CNV_SQL = text(
    """
    SELECT source, source_version, source_release_date, source_url, performed_at, inserted
    FROM reference_dataset_imports
    WHERE assembly_id = CAST(:assembly_id AS uuid)
      AND dataset_type = 'clinical_cnvs'
    ORDER BY performed_at DESC
    LIMIT 1
    """
)


async def clinical_cnv_release(
    session: AsyncSession, assembly_id: str | None
) -> SnapshotClinicalCnvRelease | None:
    """The clinical CNV knowledgebase loaded for the assembly: where it came from, the release
    its source states and when it was loaded. A rebuild reads the data current on the day; its
    release is the one pinned file it read, ClinGen's recurrent CNV file, by release and
    SHA-256. None when none is loaded."""
    if not assembly_id:
        return None
    row = (await session.execute(_CLINICAL_CNV_SQL, {"assembly_id": assembly_id})).mappings().first()
    if row is None:
        return None
    return SnapshotClinicalCnvRelease(
        source=text_or_none(row.get("source")),
        release=text_or_none(row.get("source_version")),
        release_date=iso_or_text(row.get("source_release_date")),
        source_url=text_or_none(row.get("source_url")),
        loaded_at=iso_or_text(row.get("performed_at")),
        records=strict_int_or_none(row.get("inserted")),
    )


def known_cnv_region_overlaps(
    *,
    chrom: str,
    start: int,
    end: int,
    change: CopyChange | None,
    regions: Sequence[KnownCnvRegion] | None,
) -> list[KnownCnvRegionOut] | None:
    """The regions an SV from ``start`` to ``end`` matches (``KnownCnvRegion.matches``), the
    most covered first, each with the fraction of it the SV covers; None without a
    knowledgebase, and none for an SV that changes no copy."""
    if regions is None:
        return None
    if change is None:
        return []
    chrom = normalize_chromosome(chrom)
    overlaps = []
    for region in regions:
        overlap = min(end, region.end) - max(start, region.start) + 1
        if region.chr != chrom or overlap <= 0 or not region.matches(change):
            continue
        overlaps.append(
            KnownCnvRegionOut(
                id=region.id,
                label=region.label,
                chr=region.chr,
                start=region.start,
                end=region.end,
                cytoband=region.cytoband,
                recurrent=region.recurrent,
                hi_score=region.hi_score,
                ts_score=region.ts_score,
                covered=min(overlap / (region.end - region.start + 1), 1.0),
            )
        )
    return sorted(overlaps, key=lambda region: (-region.covered, region.start, region.end, region.id))
