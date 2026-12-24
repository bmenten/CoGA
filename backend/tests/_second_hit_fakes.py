"""A synthetic family and its SVs, as the tests of the SV second hit build them.

``family`` makes the context of a family of any shape, ``indexed_sv`` an SV as the SV→gene index keeps it,
and ``in_gene`` what it overlaps of a gene.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from itertools import count
from typing import Any

from backend.app.schemas import SvGeneOverlapBase
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisScope
from backend.app.services.clickhouse_variant_records import (
    RelativeSvCall,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.sv_gene_index_service import IndexedSv
from backend.app.services.sv_second_hit_partners import SecondHitReading

# A family without an SV in any gene.
NO_SVS = SecondHitReading({})


async def no_second_hit_svs(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """``read_second_hit_svs`` of such a family."""
    return {}


_KEYS = count(1)


def family(
    *affected: str,
    parents: Mapping[str, Collection[str]] | None = None,
    unaffected: Collection[str] = (),
    males: Collection[str] = (),
    same: Collection[tuple[str, str]] = (),
    scope: AnalysisScope = WHOLE_FAMILY_SCOPE,
) -> FamilyMetadataContext:
    """A family on GRCh38 of the ``affected`` and ``unaffected`` members and their ``parents`` (by child:
    MOTHER and FATHER, unaffected), the pairs ``same`` one person each."""
    links = {child: tuple(named) for child, named in (parents or {}).items()}
    members = list(dict.fromkeys([*affected, *unaffected, *(parent for named in links.values() for parent in named)]))
    relationships: list[dict[str, Any]] = [
        {
            "relationship_type": "parent_child",
            "sample_id_a": parent,
            "sample_id_b": child,
            "role_a": parent.lower(),
            "role_b": "child",
        }
        for child, named in links.items()
        for parent in named
    ]
    relationships += [
        {"relationship_type": "same_individual", "sample_id_a": one, "sample_id_b": other} for one, other in same
    ]
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[
            {
                "sample_id": sample,
                "clinical_status": "affected" if sample in affected else "unaffected",
                "sex": "male" if sample in males or sample == "FATHER" else "female",
            }
            for sample in members
        ],
        sample_uuid_to_name={f"uuid-{sample}": sample for sample in members},
        sample_name_to_uuid={sample: f"uuid-{sample}" for sample in members},
        affected_sample_names=list(affected),
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=relationships,
        scope=scope,
    )


def sv_call(sample: str, gt: str = "0/1", **fields: Any) -> StructuralVariantCall:
    """A call that passed its caller's filter with 12 reads, but for ``fields``."""
    return StructuralVariantCall(
        **{"sample": sample, "gt": gt, "qual": None, "read_support": 12, "filter": None, **fields}
    )


# NeedlR's "not found" in a parent.
def not_found(sample: str) -> StructuralVariantCall:
    return sv_call(sample, "./.", read_support=0)


def indexed_sv(
    sv_type: str,
    start: int,
    end: int,
    *calls: StructuralVariantCall,
    population_af: float | None = None,
    relatives: Mapping[str, tuple[int, int]] | None = None,
    **fields: Any,
) -> IndexedSv:
    """A NeedlR SV on chromosome 1 with ``calls``; ``relatives`` are the members whose own call of it
    lies at another place."""
    chrom = fields.get("chr", "1")
    values: dict[str, Any] = {
        "variant_key": next(_KEYS),
        "variant_id": f"{chrom}-{start}-{end}-{sv_type}",
        "chr": chrom,
        "start": start,
        "end": end,
        "sv_type": sv_type,
        "source": "needlr",
        "remote_chr": None,
        "remote_start": None,
        "remote_end": None,
        "sv_len": None,
        "filters": [],
        "gene_symbols": [],
        "annotations": [],
        "calls": list(calls),
        "relative_calls": tuple(
            RelativeSvCall(sample=sample, variant_id=f"{chrom}-{first}-{last}-{sv_type}", start=first, end=last)
            for sample, (first, last) in (relatives or {}).items()
        ),
    }
    return IndexedSv(record=StructuralVariantRecord(**{**values, **fields}), population_af=population_af)


def _ends_inside(exons: Collection[int], of: int, within: bool | None) -> int:
    """How many ends of the SV lie inside the gene: both where it lies within the transcript, none
    where it spans it whole, else one."""
    if within is None:
        within = {1, of}.isdisjoint(exons)
    if within:
        return 2
    return 0 if len(exons) == of else 1


def in_gene(
    *exons: int, of: int = 5, introns: Collection[int] = (), gene: str = "GENEA", within: bool | None = None
) -> SvGeneOverlapBase:
    """What an SV overlaps of a gene of ``of`` exons: ``exons``, or without any, ``introns``. It has an end
    outside the gene when it is over the first exon or the last, but where ``within`` says otherwise."""
    return SvGeneOverlapBase(
        gene=gene,
        transcript_id=f"NM_{gene}",
        mane_select=True,
        exon_count=of,
        exons=list(exons),
        introns=list(introns),
        whole_transcript=len(exons) == of and not within,
        ends_inside=_ends_inside(exons, of, within),
        covers_five_prime_end=1 in exons and not within,
    )
