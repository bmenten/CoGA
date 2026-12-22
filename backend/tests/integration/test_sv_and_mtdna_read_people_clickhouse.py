"""An SV's inheritance and the mtDNA maternal line read people, on real ClickHouse.

Two families, written through the import's write paths (``insert_structural_variant_records``,
``insert_small_variant_records``) to tables of an assembly of their own, and read back by the
SV search (``get_family_structural_variants_page``) and the mtDNA workspace
(``get_family_mitochondrial_analysis_response``):

* a trio whose proband is sampled in blood and muscle, and whose mother in blood and saliva, each
  second tissue a relative without a status of its own linked as the same individual, the parents
  linked to the blood alone. Its NeedlR SVs: ``MUSCLE_ONLY``, in the proband's muscle alone, both
  parents' calls lacking it, is de novo, in the list, its filter and the ranking;
  ``MOTHER_SALIVA``, in the proband's blood and the mother's saliva, her blood's call lacking it,
  is maternal;
* a singleton sampled in blood, muscle and liver, without parents: a heteroplasmic chrM variant
  in the muscle alone is the proband's, its mother not assessed, not private to the family. The
  signed record (``mitochondrial_results``) freezes its level in each of the three tissues.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

pytestmark = pytest.mark.integration

# An assembly of its own, so no other test's variants count.
_ASSEMBLY = "PEOPLETISSUES"
_BLOOD, _MUSCLE, _LIVER = "TIS_PROBAND", "TIS_PROBAND_MUSCLE", "TIS_PROBAND_LIVER"
_MOTHER, _MOTHER_SALIVA, _FATHER = "TIS_MOTHER", "TIS_MOTHER_SALIVA", "TIS_FATHER1"
# NeedlR's "not found" in a parent: no genotype, no read supporting the SV.
_NOT_FOUND = ("./.", 0)

MUSCLE_ONLY, MOTHER_SALIVA = "sv-muscle-only", "sv-mother-saliva"
_SVS: dict[str, tuple[int, dict[str, tuple[str, int]]]] = {
    MUSCLE_ONLY: (1_000_000, {_MUSCLE: ("0/1", 9), _MOTHER: _NOT_FOUND, _FATHER: _NOT_FOUND}),
    MOTHER_SALIVA: (
        2_000_000,
        {_BLOOD: ("0/1", 8), _MOTHER: _NOT_FOUND, _MOTHER_SALIVA: ("0/1", 5), _FATHER: _NOT_FOUND},
    ),
}


def _structural_records() -> list[Any]:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return [
        StructuralVariantRecord(
            variant_key=None,
            variant_id=variant_id,
            chr="7",
            start=start,
            end=start + 5_000,
            sv_type="DEL",
            source="needlr",
            remote_chr=None,
            remote_start=None,
            remote_end=None,
            sv_len=-5_000,
            filters=["PASS"],
            gene_symbols=[],
            annotations=[{"source": "needlr"}],
            calls=[
                StructuralVariantCall(sample=sample, gt=gt, qual=60.0, read_support=reads, filter="PASS")
                for sample, (gt, reads) in calls.items()
            ],
        )
        for variant_id, (start, calls) in _SVS.items()
    ]


def _mt_record() -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    calls = {_BLOOD: ("0/0", [0.0], [400, 0]), _MUSCLE: ("0/1", [0.4], [240, 160]), _LIVER: ("0/0", [0.0], [400, 0])}
    return SmallVariantRecord(
        variant_key=None,
        variant_id="MT-3243-A-G",
        chr="MT",
        start=3243,
        end=3243,
        ref="A",
        alt="G",
        source="mutserve",
        rsid=None,
        filters=["PASS"],
        gene_symbols=["MT-TL1"],
        annotations=[{"gene": "MT-TL1", "consequence": "non_coding_transcript_exon_variant"}],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=400, af=af, ad=ad, ps=None)
            for sample, (gt, af, ad) in calls.items()
        ],
        qual=50.0,
    )


def _link(first: str, second: str, kind: str, role_a: str | None = None) -> dict[str, Any]:
    return {
        "relationship_type": kind,
        "sample_id_a": first,
        "sample_id_b": second,
        "role_a": role_a,
        "role_b": "child" if role_a else None,
    }


def _context(family_uuid: str, project: str, members: dict[str, tuple[str, str]], links: list[dict[str, Any]]) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=f"TIS-{family_uuid[:8]}",
        project_ids=[project],
        sample_rows=[
            {
                "sample_id": name,
                "role": role,
                "sex": "male" if name == _FATHER else "female",
                "clinical_status": status,
                "affected": status == "affected",
                "sample_metadata": {},
            }
            for name, (role, status) in members.items()
        ],
        sample_uuid_to_name={f"uuid-{name}": name for name in members},
        sample_name_to_uuid={name: f"uuid-{name}" for name in members},
        affected_sample_names=[_BLOOD],
        assembly_id=str(uuid4()),
        assembly_name=_ASSEMBLY,
        relationship_rows=links,
    )


def _trio_context(family_uuid: str, project: str) -> Any:
    members = {
        _BLOOD: ("proband", "affected"),
        _MUSCLE: ("relative", "unknown"),
        _MOTHER: ("mother", "unaffected"),
        _MOTHER_SALIVA: ("relative", "unknown"),
        _FATHER: ("father", "unaffected"),
    }
    links = [
        _link(_BLOOD, _MUSCLE, "same_individual"),
        _link(_MOTHER, _MOTHER_SALIVA, "same_individual"),
        _link(_MOTHER, _BLOOD, "parent_child", "mother"),
        _link(_FATHER, _BLOOD, "parent_child", "father"),
    ]
    return _context(family_uuid, project, members, links)


def _singleton_context(family_uuid: str, project: str) -> Any:
    members = {_BLOOD: ("proband", "affected"), _MUSCLE: ("relative", "unknown"), _LIVER: ("relative", "unknown")}
    links = [_link(_BLOOD, _MUSCLE, "same_individual"), _link(_MUSCLE, _LIVER, "same_individual")]
    return _context(family_uuid, project, members, links)


@pytest.fixture(scope="module")
def answers() -> dict[str, Any]:
    """Both families written once, and every read, in one event loop."""
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        delete_family_structural_variants,
        insert_small_variant_records,
        insert_structural_variant_records,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.mitochondrial_analysis import get_family_mitochondrial_analysis_response
    from backend.app.services.signed_record_mito import mitochondrial_results
    from backend.tests._mtdna_fakes import stub_mtdna_postgres_lookups
    from backend.tests._sv_fakes import stub_sv_postgres_lookups

    project = str(uuid4())
    trio = _trio_context(str(uuid4()), project)
    singleton = _singleton_context(str(uuid4()), project)

    async def sv_page(**options: Any) -> Any:
        inheritance = options.pop("inheritance", None)
        return await get_family_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=trio,
            page=1,
            page_size=100,
            filters=StructuralVariantQueryFilters(page=1, page_size=100, inheritance=inheritance),
            **options,
        )

    async def run() -> dict[str, Any]:
        try:
            await insert_structural_variant_records(_ASSEMBLY, trio.family_uuid, [project], _structural_records())
            await insert_small_variant_records(_ASSEMBLY, singleton.family_uuid, [project], [_mt_record()])
            listed = await sv_page()
            ranked = await sv_page(prioritize=True)
            mtdna = await get_family_mitochondrial_analysis_response(None, context=singleton)  # type: ignore[arg-type]
            signed = await mitochondrial_results(None, singleton, reported_ids=["MT-3243-A-G"])  # type: ignore[arg-type]
            return {
                "mtdna": mtdna,
                "signed_mtdna": signed,
                "inheritance": {
                    str(variant.id): variant.annotation_extra.get("inheritance") for variant in listed.variants
                },
                "de_novo_filter": {str(variant.id) for variant in (await sv_page(inheritance="de_novo")).variants},
                "maternal_filter": {str(variant.id) for variant in (await sv_page(inheritance="maternal")).variants},
                "segregation": {
                    str(variant.id): variant.priority.segregation_modes if variant.priority else None
                    for variant in ranked.variants
                },
                "transmission": {variant.variant_id: variant.maternal_transmission for variant in mtdna.variants},
            }
        finally:
            await delete_family_structural_variants(_ASSEMBLY, trio.family_uuid)
            await delete_family_small_variants(_ASSEMBLY, singleton.family_uuid)
            await close_clickhouse_client()

    with pytest.MonkeyPatch.context() as monkeypatch:
        stub_sv_postgres_lookups(monkeypatch)
        stub_mtdna_postgres_lookups(monkeypatch)
        return asyncio.run(run())


def test_an_sv_in_one_tissue_alone_is_the_persons_and_a_parent_carries_one_her_saliva_does(
    answers: dict[str, Any],
) -> None:
    assert answers["inheritance"] == {MUSCLE_ONLY: "de_novo", MOTHER_SALIVA: "maternal"}
    assert answers["de_novo_filter"] == {MUSCLE_ONLY}
    assert answers["maternal_filter"] == {MOTHER_SALIVA}


def test_the_sv_ranking_reads_the_same_people(answers: dict[str, Any]) -> None:
    from backend.app.services.variant_prioritization import MODE_DE_NOVO, MODE_DOMINANT_INCOMPLETE_PENETRANCE

    assert answers["segregation"] == {
        MUSCLE_ONLY: [MODE_DE_NOVO],
        # From the unaffected mother: the weaker mode.
        MOTHER_SALIVA: [MODE_DOMINANT_INCOMPLETE_PENETRANCE],
    }


def test_a_singletons_mtdna_variant_in_one_tissue_is_the_probands(answers: dict[str, Any]) -> None:
    assert answers["transmission"] == {"MT-3243-A-G": "mother_not_assessed"}


def test_the_record_freezes_the_mtdna_the_page_shows(answers: dict[str, Any]) -> None:
    page, signed = answers["mtdna"], answers["signed_mtdna"]
    [shown], [variant] = page.variants, signed.reported_variants

    assert {level.sample_id: (level.heteroplasmy, level.interval, level.zygosity) for level in variant.levels} == {
        sample: (call.allele_fraction, call.interval, call.zygosity) for sample, call in shown.calls.items()
    }
    assert {level.sample_id: level.zygosity for level in variant.levels} == {
        _BLOOD: "reference",
        _MUSCLE: "heteroplasmic",
        _LIVER: "reference",
    }
    assert (variant.maternal_transmission, variant.differs_between_tissues) == ("mother_not_assessed", True)
    assert [(sample.sample_id, sample.mean_depth, sample.depth_source) for sample in signed.samples] == [
        (sample.sample_id, sample.qc.mean_depth, sample.coverage.source) for sample in page.samples
    ]
    assert signed.small_variant_count == 1
