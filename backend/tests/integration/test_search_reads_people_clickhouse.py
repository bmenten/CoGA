"""The small-variant search reads people, on real ClickHouse (``family_people``).

One family, written through the import's write path (``insert_small_variant_records``): an
affected proband sampled in blood, liver and muscle (linked as the same individual, the liver and
the muscle without a status of their own), an unaffected mother sampled in blood and saliva, and
an unaffected father, the parents linked to the blood. Each variant shows what reading people
changes:

* ``MUSCLE_ONLY``: the muscle alone is heterozygous: de novo / dominant keeps it, as the proband
  carries it in one sample;
* ``MOTHER_SALIVA``: the mother's saliva carries the proband's variant: de novo / dominant
  leaves it out (an unaffected person carries it in none of their samples), dominant with
  incomplete penetrance keeps it;
* ``LIVER_HOM``: homozygous in the liver, heterozygous in the blood: homozygous recessive keeps
  it;
* ``FATHER_ONLY``: carried by the father alone: no mode keeps it;
* ``PAIR_MATERNAL`` and ``PAIR_PATERNAL``: one gene, the muscle heterozygous for both, the blood
  for the maternal one only: compound het pairs them in trans, traced through the blood's
  parents.

A sample filter of the person (``person``) keeps what any of the proband's samples carries; a
filter of the blood alone keeps what the blood carries. The variants sit on chromosome 21 at
33.4 Mb, where no other test writes; the family and project are fresh ones.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from backend.app.services import clickhouse_family_small_items
from backend.app.services import clickhouse_family_small_reads
from backend.tests._second_hit_fakes import NO_SVS

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_BLOOD, _LIVER, _MUSCLE = "PPL_PROBAND_BLOOD", "PPL_PROBAND_LIVER", "PPL_PROBAND_MUSCLE"
_MOTHER, _MOTHER_SALIVA, _FATHER = "PPL_MOTHER", "PPL_MOTHER_SALIVA", "PPL_FATHER1"

# Each variant's gene and calls; a sample without a call has none at the site. Only the pair
# shares a gene.
_VARIANTS: dict[str, tuple[str, dict[str, str]]] = {
    "21-33401101-A-G": ("PPL_GENE1", {_BLOOD: "0/0", _LIVER: "0/0", _MUSCLE: "0/1", _MOTHER: "0/0", _FATHER: "0/0"}),
    "21-33401201-C-T": ("PPL_GENE2", {_BLOOD: "0/1", _MOTHER: "0/0", _MOTHER_SALIVA: "0/1", _FATHER: "0/0"}),
    "21-33401301-G-A": ("PPL_GENE3", {_BLOOD: "0/1", _LIVER: "1/1", _MOTHER: "0/1", _FATHER: "0/1"}),
    "21-33401401-T-C": ("PPL_GENE4", {_BLOOD: "0/0", _MUSCLE: "0/0", _MOTHER: "0/0", _FATHER: "0/1"}),
    "21-33401501-A-C": ("PPL_GENE_CH", {_BLOOD: "0/1", _MUSCLE: "0/1", _MOTHER: "0/1", _FATHER: "0/0"}),
    "21-33401601-G-T": ("PPL_GENE_CH", {_BLOOD: "0/0", _MUSCLE: "0/1", _MOTHER: "0/0", _FATHER: "0/1"}),
}
MUSCLE_ONLY, MOTHER_SALIVA, LIVER_HOM, FATHER_ONLY, PAIR_MATERNAL, PAIR_PATERNAL = _VARIANTS


def _records() -> list[Any]:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    records = []
    for variant_id, (gene, calls) in _VARIANTS.items():
        chrom, pos, ref, alt = variant_id.split("-")
        records.append(
            SmallVariantRecord(
                variant_key=None,
                variant_id=variant_id,
                chr=chrom,
                start=int(pos),
                end=int(pos),
                ref=ref,
                alt=alt,
                source="clair3",
                rsid=None,
                filters=["PASS"],
                gene_symbols=[gene],
                annotations=[{"gene": gene, "impact": "HIGH"}],
                calls=[
                    SmallVariantCall(sample=sample, gt=gt, gq=40.0, dp=30, af=[], ad=[], ps=None)
                    for sample, gt in calls.items()
                ],
                qual=50.0,
            )
        )
    return records


def _context(family_uuid: str, project: str, assembly_id: str) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    members = {
        _BLOOD: ("proband", "affected"),
        _LIVER: ("relative", "unknown"),
        _MUSCLE: ("relative", "unknown"),
        _MOTHER: ("mother", "unaffected"),
        _MOTHER_SALIVA: ("relative", "unknown"),
        _FATHER: ("father", "unaffected"),
    }

    def link(first: str, second: str, kind: str, role_a: str | None = None) -> dict[str, Any]:
        return {
            "relationship_type": kind,
            "sample_id_a": first,
            "sample_id_b": second,
            "role_a": role_a,
            "role_b": "child" if role_a else None,
        }

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=f"PPL-{family_uuid[:8]}",
        project_ids=[project],
        sample_rows=[
            {"sample_id": name, "role": role, "sex": "male" if name == _FATHER else "female", "clinical_status": status}
            for name, (role, status) in members.items()
        ],
        sample_uuid_to_name={f"uuid-{name}": name for name in members},
        sample_name_to_uuid={name: f"uuid-{name}" for name in members},
        affected_sample_names=[_BLOOD],
        assembly_id=assembly_id,
        assembly_name=_ASSEMBLY,
        relationship_rows=[
            link(_BLOOD, _LIVER, "same_individual"),
            link(_BLOOD, _MUSCLE, "same_individual"),
            link(_MOTHER, _MOTHER_SALIVA, "same_individual"),
            link(_MOTHER, _BLOOD, "parent_child", "mother"),
            link(_FATHER, _BLOOD, "parent_child", "father"),
        ],
    )


async def _close_stores() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import close_postgres_engine

    await close_clickhouse_client()
    await close_postgres_engine()


@pytest.fixture(scope="module")
def answers() -> dict[str, Any]:
    """The family written once, and every search through the SQL, in one event loop."""
    from backend.app.services.clickhouse_variant_records import SmallVariantCompoundHetGene
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    family_uuid, project, assembly_id = str(uuid4()), str(uuid4()), str(uuid4())
    context = _context(family_uuid, project, assembly_id)

    async def kept(**filters: Any) -> set[str]:
        rows = await clickhouse_family_small_reads._fetch_small_variant_rows(
            context, SmallVariantQueryFilters(page=1, page_size=100, **filters)
        )
        return {record.variant_id for record in rows}

    async def run() -> dict[str, Any]:
        try:
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            await insert_small_variant_records(_ASSEMBLY, family_uuid, [project], _records())
            out: dict[str, Any] = {"stored": await kept()}
            for mode in ("de_novo_dominant", "dominant_incomplete_penetrance", "recessive_homozygous"):
                out[mode] = await kept(inheritance=mode)
            flagged = await clickhouse_family_small_reads._fetch_small_variant_rows(
                context, SmallVariantQueryFilters(page=1, page_size=100), segregation_flags=True
            )
            out["flags"] = {record.variant_id: record.segregation for record in flagged}
            candidates = await clickhouse_family_small_reads._fetch_small_variant_rows(
                context,
                SmallVariantQueryFilters(page=1, page_size=100, inheritance="compound_het"),
                segregation_flags=True,
            )
            out["compound_het_candidates"] = {record.variant_id for record in candidates}
            out["pairs"] = [
                (sorted(record.variant_id for record in gene.records), [pair.phase for pair in gene.pairs])
                for _kind, gene in clickhouse_family_small_items._small_inheritance_items(
                    context, "compound_het", candidates, NO_SVS
                )
                if isinstance(gene, SmallVariantCompoundHetGene)
            ]
            out["person_filter"] = await kept(sample_filters=[f"{_BLOOD}:0/1|1/0|1/1:::::person"])
            out["blood_filter"] = await kept(sample_filters=[f"{_BLOOD}:0/1|1/0|1/1"])
            return out
        finally:
            await _close_stores()

    return asyncio.run(run())


def test_every_variant_is_stored_and_read_back(answers: dict[str, Any]) -> None:
    assert answers["stored"] == set(_VARIANTS)


def test_an_affected_person_carries_a_variant_one_of_their_samples_carries(answers: dict[str, Any]) -> None:
    assert answers["de_novo_dominant"] == {MUSCLE_ONLY}
    # The liver's homozygous variant is one copy in the blood: the proband carries it.
    assert answers["dominant_incomplete_penetrance"] == {
        MUSCLE_ONLY,
        MOTHER_SALIVA,
        LIVER_HOM,
        PAIR_MATERNAL,
        PAIR_PATERNAL,
    }
    assert answers["recessive_homozygous"] == {LIVER_HOM}


def test_the_segregation_flags_read_people_as_the_filter_does(answers: dict[str, Any]) -> None:
    flags = answers["flags"]
    assert flags[MUSCLE_ONLY].de_novo_dominant
    assert not flags[MOTHER_SALIVA].de_novo_dominant and flags[MOTHER_SALIVA].dominant_incomplete_penetrance
    assert flags[LIVER_HOM].recessive_homozygous
    father_only = flags[FATHER_ONLY]
    assert not (
        father_only.de_novo_dominant
        or father_only.dominant_incomplete_penetrance
        or father_only.recessive_homozygous
        or father_only.x_linked
    )


def test_a_pair_one_tissue_carries_is_a_compound_het_pair_in_trans(answers: dict[str, Any]) -> None:
    assert {PAIR_MATERNAL, PAIR_PATERNAL} <= answers["compound_het_candidates"]
    assert FATHER_ONLY not in answers["compound_het_candidates"]
    assert answers["pairs"] == [(sorted([PAIR_MATERNAL, PAIR_PATERNAL]), ["trans"])]


def test_a_person_sample_filter_reads_every_sample_of_the_person(answers: dict[str, Any]) -> None:
    carried = {MUSCLE_ONLY, MOTHER_SALIVA, LIVER_HOM, PAIR_MATERNAL, PAIR_PATERNAL}
    assert answers["person_filter"] == carried
    # A filter of the blood alone keeps what the blood carries.
    assert answers["blood_filter"] == {MOTHER_SALIVA, LIVER_HOM, PAIR_MATERNAL}
