"""The small-variant search reads people, not samples (``family_people``).

A person sampled more than once (blood, liver and muscle, linked as the same individual) carries
a variant when one of their samples does: the inheritance modes, the segregation flags, compound
het and the review's pair check read the person, and a sample filter of the person reads any of
the person's samples. An unaffected person carries a variant in none of their samples. Two
families, synthetic IDs only: an affected proband sampled three times with an unaffected mother
sampled twice, and a trio whose parent is sampled twice.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_small_variants import SmallVariantFamilyRecord, has_affected_het_call
from backend.app.services.small_variant_annotation_filters import _small_native_sample_filter_clauses
from backend.app.services.small_variant_inheritance_conditions import (
    _small_native_inheritance_clauses,
    _small_segregation_flag_columns,
)
from backend.app.services.small_variant_inheritance_pairs import _compound_het_pair_verdict, _family_pedigree
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_people import FamilyPeople, family_people
from backend.app.services.family_variant_filters import (
    SampleFilterError,
    SmallVariantQueryFilters,
    parse_small_variant_sample_filter,
)
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_genotypes

_BLOOD, _LIVER, _MUSCLE = "PROBAND_BLOOD", "PROBAND_LIVER", "PROBAND_MUSCLE"
_MOTHER, _MOTHER_SALIVA, _FATHER = "MOTHER", "MOTHER_SALIVA", "FATHER1"


def _link(first: str, second: str, kind: str = "same_individual", **roles: str) -> dict[str, Any]:
    return {"relationship_type": kind, "sample_id_a": first, "sample_id_b": second, **roles}


def _context(scope: AnalysisScope = AnalysisScope()) -> FamilyMetadataContext:
    """The proband sampled in blood (affected), liver and muscle (no status of their own), the
    mother in blood (unaffected) and saliva, and the father; the parents linked to the blood."""
    members = {
        _BLOOD: ("female", "affected"),
        _FATHER: ("male", "unaffected"),
        _LIVER: ("female", "unknown"),
        _MOTHER: ("female", "unaffected"),
        _MOTHER_SALIVA: ("female", "unknown"),
        _MUSCLE: ("female", "unknown"),
    }
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": name, "sex": sex, "clinical_status": status} for name, (sex, status) in members.items()
        ],
        sample_uuid_to_name={f"uuid-{name}": name for name in members},
        sample_name_to_uuid={name: f"uuid-{name}" for name in members},
        affected_sample_names=[_BLOOD],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            _link(_BLOOD, _LIVER),
            _link(_LIVER, _MUSCLE),
            _link(_MOTHER, _MOTHER_SALIVA),
            _link(_MOTHER, _BLOOD, "parent_child", role_a="mother", role_b="child"),
            _link(_FATHER, _BLOOD, "parent_child", role_a="father", role_b="child"),
        ],
        scope=scope,
    )


def _record(variant_id: str, start: int, **gts: str) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=start,
        ref="A",
        alt="G",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=["GENE1"],
        annotations=[{"gene": "GENE1"}],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=30, af=[], ad=[], ps=None) for sample, gt in gts.items()
        ],
    )


def test_the_samples_of_one_person_are_read_as_one_person() -> None:
    people = _context().people
    assert people.affected == ((_BLOOD, _LIVER, _MUSCLE),)
    # The mother's saliva has no status of its own: it is the unaffected mother's.
    assert people.unaffected == ((_FATHER,), (_MOTHER, _MOTHER_SALIVA))
    assert people.affected_samples == (_BLOOD, _LIVER, _MUSCLE)
    assert people.samples_of(_MUSCLE) == (_BLOOD, _LIVER, _MUSCLE)
    assert people.samples_of("UNKNOWN") == ("UNKNOWN",)


def test_a_sample_another_analysis_holds_is_not_read() -> None:
    people = _context(AnalysisScope(left_out_members=frozenset({_LIVER, _MOTHER_SALIVA}))).people
    assert people.affected == ((_BLOOD, _MUSCLE),)
    assert people.unaffected == ((_FATHER,), (_MOTHER,))


def test_a_person_of_unknown_status_is_neither_affected_nor_unaffected() -> None:
    people = family_people(
        [{"sample_id": "SIB1", "clinical_status": "unknown"}, {"sample_id": "SIB1_SALIVA"}],
        [_link("SIB1", "SIB1_SALIVA")],
        affected=[],
    )
    assert people == FamilyPeople(people=(("SIB1", "SIB1_SALIVA"),))


def test_every_affected_person_is_asked_for_one_carrying_sample() -> None:
    context = _context()
    clauses, params = _small_native_inheritance_clauses(
        context, SmallVariantQueryFilters(page=1, page_size=10, inheritance="de_novo_dominant")
    )
    # One clause per person: the proband's three samples, any of which may carry it; none of
    # the father's or the mother's two samples may.
    assert params["inheritance_affected_het_0_samples"] == (_BLOOD, _LIVER, _MUSCLE)
    assert params["inheritance_unaffected_alt_0_samples"] == (_FATHER,)
    assert params["inheritance_unaffected_alt_1_samples"] == (_MOTHER, _MOTHER_SALIVA)
    assert sum("affected_het" in clause and "unaffected" not in clause for clause in clauses) == 1
    columns, flag_params = _small_segregation_flag_columns(context)
    assert flag_params["segregation_recessive_homozygous_affected_hom_alt_0_samples"] == (_BLOOD, _LIVER, _MUSCLE)
    assert len(columns) == 4


@pytest.mark.parametrize("mode", ["compound_het", "recessive"])
def test_the_pairing_modes_prefilter_per_person(mode: str) -> None:
    clauses, params = _small_native_inheritance_clauses(
        _context(), SmallVariantQueryFilters(page=1, page_size=10, inheritance=mode)
    )
    assert len(clauses) == 1
    assert [value for name, value in params.items() if name.endswith("_samples")] == [(_BLOOD, _LIVER, _MUSCLE)]


def test_a_pair_carried_in_one_tissue_alone_is_a_compound_het_candidate() -> None:
    context = _context()
    # The muscle is het for both; the blood missed the father's variant.
    maternal = _record("1-100-A-G", 100, PROBAND_BLOOD="0/1", PROBAND_MUSCLE="0/1", MOTHER="0/1", FATHER1="0/0")
    paternal = _record("1-200-A-G", 200, PROBAND_BLOOD="0/0", PROBAND_MUSCLE="0/1", MOTHER="0/0", FATHER1="0/1")
    verdict = _compound_het_pair_verdict(maternal, paternal, people=context.people, pedigree=_family_pedigree(context))
    # Traced through the blood's parents: one hit from each.
    assert verdict == ("trans", "segregation")


def test_two_hits_in_two_tissues_are_no_pair() -> None:
    context = _context()
    # Each hit in another tissue: no sample shows both, so nothing says the person carries both.
    first = _record("1-100-A-G", 100, PROBAND_LIVER="0/1", PROBAND_MUSCLE="0/0")
    second = _record("1-200-A-G", 200, PROBAND_LIVER="0/0", PROBAND_MUSCLE="0/1")
    assert _compound_het_pair_verdict(first, second, people=context.people) is None


def test_an_unaffected_person_carrying_both_in_a_second_sample_rules_the_pair_out() -> None:
    context = _context()
    first = _record("1-100-A-G", 100, PROBAND_BLOOD="0/1", MOTHER="0/0", MOTHER_SALIVA="0/1")
    second = _record("1-200-A-G", 200, PROBAND_BLOOD="0/1", MOTHER="0/0", MOTHER_SALIVA="0/1")
    assert _compound_het_pair_verdict(first, second, people=context.people) is None


def test_a_person_sample_filter_reads_any_sample_of_the_person() -> None:
    parsed = parse_small_variant_sample_filter(f"{_BLOOD}:0/1|1/0:20::::person")
    assert parsed is not None and parsed.person and parsed.minimum_genotype_quality == 20
    assert not parse_small_variant_sample_filter(f"{_BLOOD}:0/1").person
    filters = SmallVariantQueryFilters(
        page=1, page_size=10, sample_filters=[f"{_BLOOD}:0/1:::::person", f"{_MOTHER}:0/0"]
    )
    clauses, params = _small_native_sample_filter_clauses(_context(), filters)
    assert len(clauses) == 2
    assert params["sample_filter_0_samples"] == (_BLOOD, _LIVER, _MUSCLE)
    # A filter of the sample alone stays the sample's: "in muscle, not in blood" can be asked.
    assert params["sample_filter_1_samples"] == (_MOTHER,)


def test_a_sample_filter_of_another_scope_is_refused() -> None:
    with pytest.raises(SampleFilterError, match="person"):
        SmallVariantQueryFilters(page=1, page_size=10, sample_filters=[f"{_BLOOD}:0/1:::::tissue"])


def test_the_review_s_pair_check_reads_every_sample_of_the_affected_people() -> None:
    record = SmallVariantFamilyRecord(
        variant_key=1,
        variant_id="1-100-A-G",
        chrom="1",
        pos=100,
        ref="A",
        alt="G",
        gene_symbols=["GENE1"],
        sample_calls={_BLOOD: "0/0", _MUSCLE: "0/1"},
        annotations=[],
    )
    assert has_affected_het_call(record, _context().people.affected_samples)
    assert not has_affected_het_call(record, [_BLOOD])


def test_a_second_sample_without_calls_is_read_through_its_person(monkeypatch: pytest.MonkeyPatch) -> None:

    async def execute(_query: str, _params: dict[str, Any]) -> list[Any]:
        # The blood and the father hold calls; the liver, the muscle and the mother's samples none.
        return [(100, [_BLOOD, _FATHER])]

    async def version(_context: object) -> str:
        return "1:1"

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", execute)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", version)
    members = asyncio.run(clickhouse_family_genotypes.family_members_without_calls(_context(), source=None))
    readings = {member.sample_id: member.inheritance_reading for member in members}
    # The proband is read through the blood: the liver and the muscle are not read on their own.
    # The mother has no sample with calls: the filter reads her missing calls as reference.
    assert readings == {_LIVER: None, _MOTHER: "unaffected", _MOTHER_SALIVA: "unaffected", _MUSCLE: None}
