"""A PGT family's embryo calls from its phased genotypes, with only the stores stubbed: the real
builder makes the haplotype blocks (``stored_blocks``), and the haplotype view, its lineage tags
and one-copy marks, the phased markers, the QC and the calls run on them as they do for the
family page (``analysed_indication``). Synthetic genotypes only.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import Collection, Mapping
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


def pgt_context(
    members: Mapping[str, tuple[str, str]],
    links: list[dict[str, Any]],
    *,
    affected: Collection[str],
    carrier_status: Mapping[str, str] | None = None,
    carrier_type: Mapping[str, str] | None = None,
) -> FamilyMetadataContext:
    """A family of ``members`` (each one's role and sex), its relationship rows ``links``, the
    members recorded as affected, and the ``carrier_status`` and ``carrier_type`` recorded of some;
    every other status is unknown."""
    carriers, types = carrier_status or {}, carrier_type or {}
    return FamilyMetadataContext(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM_PGT",
        project_ids=["p1"],
        sample_rows=[
            {"sample_id": name, "role": role, "sex": sex,
             "clinical_status": "affected" if name in affected else "unknown",
             "carrier_status": carriers.get(name, "unknown"), "carrier_type": types.get(name)}
            for name, (role, sex) in members.items()
        ],
        sample_uuid_to_name={f"u-{name}": name for name in members},
        sample_name_to_uuid={name: f"u-{name}" for name in members},
        affected_sample_names=[name for name in members if name in affected],
        assembly_id="a1",
        assembly_name="GRCh38",
        relationship_rows=links,
    )


def phased_genotypes(homologs: Mapping[str, tuple[str, ...]], *, start: int, end: int, step: int) -> Genotypes:
    """The phased file of members who each hold the named ``homologs`` (one where a man has one X):
    at each site every homolog has an allele of its own, by chance."""
    rng = random.Random(13)
    names = list(homologs)
    drawn = sorted({homolog for held in homologs.values() for homolog in held})
    rows: Genotypes = []
    for pos in range(start, end, step):
        allele = {homolog: rng.randint(0, 1) for homolog in drawn}
        rows.append((pos, names, ["|".join(str(allele[homolog]) for homolog in homologs[name]) for name in names]))
    return rows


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
    clear_donor: str | None = None,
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

    async def blocks_digest(*_args, **_kwargs):
        return "1:1"

    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", fetch_blocks)
    monkeypatch.setattr(haplotype_view_service, "interval_track_rows_digest", blocks_digest)
    monkeypatch.setattr(phased_marker_service, "fetch_interval_track_rows", fetch_blocks)
    monkeypatch.setattr(phased_marker_service, "fetch_imputed_phased_genotypes", fetch_genotypes)
    patch_family_variant_name(monkeypatch, "fetch_imputed_phased_genotypes", fetch_genotypes)
    names = genotypes[0][1]
    basis = json.dumps(haplotype_block_basis(context, names))
    session = AnsweringSession(
        {
            **indication_answers(roi, model=model, members=context.sample_rows, clear_donor=clear_donor),
            "FROM sample_interval_track_sources": [
                {"sample": name, "source": "glimpse2", "filename": "family.vcf.gz", "row_count": 1,
                 "uploaded_at": None, "pedigree_basis": basis}
                for name in names
            ],
        }
    )
    [indication] = asyncio.run(pgt_analysis.family_pgt_analysis(session, context)).indications  # type: ignore[arg-type]
    return indication
