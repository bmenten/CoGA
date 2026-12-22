"""A PGT family's embryo calls from its phased genotypes, with only the stores stubbed: the real
builder makes the haplotype blocks (``stored_blocks``), and the haplotype view, its lineage tags
and one-copy marks, the phased markers, the QC and the calls run on them as they do for the
family page (``analysed_indication``). Used by ``test_haplotype_block_builder_chrx.py`` and
``test_pgt_parent_sampled_twice.py``. Synthetic genotypes only.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.app.services import haplotype_view_service, pgt_analysis, phased_marker_service
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.haplotype_block_builder import HaplotypeBlockBuilder, haplotype_block_basis
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.tests._pgt_session_fakes import AnsweringSession, indication_answers

# The phased file's records on one chromosome: the position, the file's samples and their calls.
Genotypes = list[tuple[int, list[str], list[str]]]


@dataclass
class _Call:
    sample: str
    gt: str
    ps: int | None = None


def fed_builder(
    context: FamilyMetadataContext, genotypes: Genotypes, *, chrom: str, chrom_size: int
) -> HaplotypeBlockBuilder:
    """The real block builder, fed the records of ``genotypes`` in order as the upload feeds it."""
    sexes = {str(row["sample_id"]): str(row["sex"]) for row in context.sample_rows}
    builder = HaplotypeBlockBuilder(
        context=context,
        sample_contexts={
            name: SampleMetadataContext(
                sample_uuid=uuid, sample_id=name, family_uuid=context.family_uuid, family_id=context.family_id,
                sex=sexes[name], project_ids=context.project_ids, assembly_id=context.assembly_id,
                assembly_name=context.assembly_name,
            )
            for name, uuid in context.sample_name_to_uuid.items()
        },
        chromosome_sizes={chrom: chrom_size},
        metadata_json="{}",
    )
    for name in genotypes[0][1]:
        builder.add_sample(name)
    for pos, names, gts in genotypes:
        calls = {name: _Call(name, gt) for name, gt in zip(names, gts)}
        builder.observe(
            chrom=chrom, start=pos, sample_names=names, calls=list(calls.values()), calls_by_sample=calls
        )
    return builder


def stored_blocks(
    context: FamilyMetadataContext, genotypes: Genotypes, *, chrom: str, chrom_size: int
) -> list[dict[str, Any]]:
    """The blocks the upload of ``genotypes`` stores."""
    return fed_builder(context, genotypes, chrom=chrom, chrom_size=chrom_size).finish()


def analysed_indication(
    monkeypatch: pytest.MonkeyPatch,
    context: FamilyMetadataContext,
    genotypes: Genotypes,
    blocks: list[dict[str, Any]],
    *,
    model: str,
    roi: dict[str, Any],
) -> PgtIndicationOut:
    """``family_pgt_analysis`` at the family's one indication (at ``roi``), with the stores answering
    from the ``genotypes`` and the ``blocks`` the upload made of them."""

    async def fetch_blocks(_assembly: str, *, sample_uuids=None, track_type, start=None, end=None, **_kwargs):
        assert track_type == "haplotype"
        return [
            {"record_id": None, "value": None, "origin": None, **row, "sample_uuid": row["sample_id"]}
            for row in blocks
            if (not sample_uuids or row["sample_id"] in sample_uuids)
            and (start is None or end is None or (row["start"] <= end and row["end"] >= start))
        ]

    async def fetch_genotypes(_context, *, start, end, **_kwargs):
        return [(pos, "A", "G", names, gts) for pos, names, gts in genotypes if start <= pos <= end]

    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", fetch_blocks)
    monkeypatch.setattr(phased_marker_service, "fetch_interval_track_rows", fetch_blocks)
    monkeypatch.setattr(phased_marker_service, "fetch_imputed_phased_genotypes", fetch_genotypes)
    patch_family_variant_name(monkeypatch, "fetch_imputed_phased_genotypes", fetch_genotypes)
    names = genotypes[0][1]
    basis = json.dumps(haplotype_block_basis(context, names))
    session = AnsweringSession(
        {
            **indication_answers(roi, model=model, members=context.sample_rows),
            "FROM sample_interval_track_sources": [
                {"sample": name, "source": "glimpse2", "filename": "family.vcf.gz", "row_count": 1,
                 "uploaded_at": None, "pedigree_basis": basis}
                for name in names
            ],
        }
    )
    [indication] = asyncio.run(pgt_analysis.family_pgt_analysis(session, context)).indications  # type: ignore[arg-type]
    return indication
