"""The mtDNA workspace's maternal line (``mitochondrial_analysis._maternal_line``).

Each chrM variant's maternal transmission is read along the proband's maternal line: the mother
and father the pedigree links to the proband, not the members with those roles, and the children
of that mother. "Not seen in mother" needs a mother who was looked at; without one the proband's
variant is "not assessed", and without a proband there is no line to read. The proband is a
person: every sample linked to theirs as the same individual (blood, muscle, liver) is theirs, so
a singleton's variant in one tissue alone is the proband's, its mother not assessed. A mother's
second sample is the mother. A level is compared between a person's tissues and from the mother to
her child. All samples and values are synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._mtdna_fakes import mtdna_response, parent_link


def _context(rows: list[tuple[str, str, str, bool]], links: list[dict[str, str]]) -> FamilyMetadataContext:
    """A family of ``rows`` (sample, role, sex, affected), PROBAND affected, and ``links``."""
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="maternal_line",
        project_ids=["project-uuid"],
        sample_rows=[
            {
                "sample_uuid": f"uuid-{sample_id}",
                "sample_id": sample_id,
                "role": role,
                "affected": affected,
                "sex": sex,
                "sample_metadata": {},
            }
            for sample_id, role, sex, affected in rows
        ],
        sample_uuid_to_name={f"uuid-{sample_id}": sample_id for sample_id, *_ in rows},
        sample_name_to_uuid={sample_id: f"uuid-{sample_id}" for sample_id, *_ in rows},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=links,
    )


def _three_generation_context() -> FamilyMetadataContext:
    """A proband, a brother, the parents and the paternal grandparents, with the roles a PED
    import gives them: everyone who has a child is a "father" or a "mother"."""
    return _context(
        [
            ("PROBAND", "proband", "female", True),
            ("SIB", "sibling", "male", False),
            ("MOM", "mother", "female", False),
            ("DAD", "father", "male", False),
            ("PGM", "mother", "female", False),
            ("PGF", "father", "male", False),
        ],
        [
            parent_link("DAD", "PROBAND", "father"),
            parent_link("MOM", "PROBAND", "mother"),
            parent_link("DAD", "SIB", "father"),
            parent_link("MOM", "SIB", "mother"),
            parent_link("PGF", "DAD", "father"),
            parent_link("PGM", "DAD", "mother"),
        ],
    )


def _tissues_context(*, with_parents: bool) -> FamilyMetadataContext:
    """A proband sampled in blood (PROBAND), muscle (PROBAND_M) and liver (PROBAND_L), linked as
    the same individual, the muscle and the liver relatives without a status of their own; with
    the parents, MOM and DAD linked to the blood alone."""
    parents = [("MOM", "mother", "female", False), ("DAD", "father", "male", False)] if with_parents else []
    return _context(
        [
            ("PROBAND", "proband", "female", True),
            ("PROBAND_M", "relative", "female", False),
            ("PROBAND_L", "relative", "female", False),
            *parents,
        ],
        [
            {"relationship_type": "same_individual", "sample_id_a": "PROBAND", "sample_id_b": "PROBAND_M"},
            {"relationship_type": "same_individual", "sample_id_a": "PROBAND_M", "sample_id_b": "PROBAND_L"},
            *([parent_link("MOM", "PROBAND", "mother"), parent_link("DAD", "PROBAND", "father")] if parents else []),
        ],
    )


def _call(sample_id: str, gt: str, *, dp: int | None = 400) -> SmallVariantCall:
    if gt == "0/1":
        return SmallVariantCall(sample=sample_id, gt=gt, gq=None, dp=dp, af=[0.4], ad=[240, 160], ps=None)
    if gt == "0/0":
        return SmallVariantCall(sample=sample_id, gt=gt, gq=None, dp=dp, af=[0.0], ad=[400, 0], ps=None)
    return SmallVariantCall(sample=sample_id, gt=gt, gq=None, dp=dp, af=[], ad=[], ps=None)


def _variant(*calls: SmallVariantCall, position: int = 3243) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=1,
        variant_id=f"M-{position}-A-G",
        chr="MT",
        start=position,
        end=position,
        ref="A",
        alt="G",
        source="mutserve",
        rsid=None,
        filters=[],
        gene_symbols=["MT-TL1"],
        annotations=[{"gene": "MT-TL1"}],
        calls=list(calls),
    )


def _carried_by(context: FamilyMetadataContext, carriers: set[str]) -> SmallVariantRecord:
    """A variant every member has a call of: heteroplasmic in ``carriers``, reference in the rest."""
    return _variant(*(_call(sample, "0/1" if sample in carriers else "0/0") for sample in context.sample_name_to_uuid))


async def _transmissions(
    monkeypatch: pytest.MonkeyPatch, context: FamilyMetadataContext, records: list[SmallVariantRecord]
) -> list[str]:
    response = await mtdna_response(monkeypatch, context, records)
    return [variant.maternal_transmission for variant in response.variants]


# By role, the paternal grandmother is a "mother" too: a variant she and the proband carry is
# not maternally transmitted, and the mt ACMG evaluator may not offer PP1 for it.
@pytest.mark.parametrize(
    ("carriers", "expected"),
    [
        ({"PROBAND", "PGM"}, "maternal_not_observed"),
        ({"PROBAND", "DAD", "PGM"}, "maternal_not_observed"),
        # Nor is the paternal grandfather the father.
        ({"PGF"}, "family_private"),
        ({"PROBAND", "MOM"}, "maternal_shared"),
        # A child of the same mother shares her mtDNA.
        ({"SIB", "MOM"}, "maternal_shared"),
        ({"MOM"}, "maternal_only"),
        ({"DAD"}, "father_only"),
    ],
)
@pytest.mark.asyncio
async def test_maternal_transmission_follows_the_mother_the_pedigree_links_to_the_proband(
    monkeypatch: pytest.MonkeyPatch, carriers: set[str], expected: str
) -> None:
    context = _three_generation_context()

    assert await _transmissions(monkeypatch, context, [_carried_by(context, carriers)]) == [expected]


@pytest.mark.asyncio
async def test_the_mothers_second_sample_is_read_as_the_mother(monkeypatch: pytest.MonkeyPatch) -> None:
    # MOM2 is a second sample of the mother (a same-individual link), of another tissue whose
    # heteroplasmy the first sample does not show: the proband's variant is seen in her.
    base = _three_generation_context()
    mom = next(row for row in base.sample_rows if row["sample_id"] == "MOM")
    context = replace(
        base,
        sample_rows=[*base.sample_rows, {**mom, "sample_uuid": "uuid-MOM2", "sample_id": "MOM2"}],
        sample_uuid_to_name={**base.sample_uuid_to_name, "uuid-MOM2": "MOM2"},
        sample_name_to_uuid={**base.sample_name_to_uuid, "MOM2": "uuid-MOM2"},
        relationship_rows=[
            *base.relationship_rows,
            {"relationship_type": "same_individual", "sample_id_a": "MOM2", "sample_id_b": "MOM"},
        ],
    )

    assert await _transmissions(monkeypatch, context, [_carried_by(context, {"PROBAND", "MOM2"})]) == [
        "maternal_shared"
    ]


# --- "not seen in mother" needs a mother who was looked at ----------------------------------------


@pytest.mark.asyncio
async def test_proband_variant_without_a_linked_mother_is_not_assessed(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _three_generation_context()
    # A father-child duo: the pedigree links no mother to the proband.
    context.relationship_rows = [row for row in context.relationship_rows if "MOM" not in str(row)]

    assert await _transmissions(monkeypatch, context, [_variant(_call("PROBAND", "0/1"), _call("DAD", "0/0"))]) == [
        "mother_not_assessed"
    ]


@pytest.mark.asyncio
async def test_proband_variant_with_an_unsequenced_mother_is_not_assessed(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _three_generation_context()
    # MOM is linked but has no mtDNA data at all: no calls, no coverage.
    record = _variant(_call("PROBAND", "0/1"), _call("DAD", "0/0"))

    assert await _transmissions(monkeypatch, context, [record]) == ["mother_not_assessed"]


@pytest.mark.asyncio
async def test_mother_no_call_at_the_site_is_not_assessed_but_her_absence_elsewhere_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _three_generation_context()
    other = _variant(_call("PROBAND", "0/1"), _call("MOM", "0/1"), position=100)
    no_call_site = _variant(_call("PROBAND", "0/1"), _call("MOM", "./.", dp=None))
    # Sequenced (she has depth on the other site) but no call here: not seen in her.
    absent_site = _variant(_call("PROBAND", "0/1"), position=9000)

    transmissions = await _transmissions(monkeypatch, context, [other, no_call_site, absent_site])

    assert sorted(transmissions) == sorted(["maternal_shared", "mother_not_assessed", "maternal_not_observed"])


@pytest.mark.asyncio
async def test_couple_without_a_proband_has_no_maternal_line(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _three_generation_context()
    context.sample_rows = [
        {**row, "role": "sibling"} for row in context.sample_rows if row["sample_id"] in {"MOM", "DAD"}
    ]
    context.relationship_rows = []

    assert await _transmissions(monkeypatch, context, [_variant(_call("MOM", "0/1"), _call("DAD", "0/0"))]) == [
        "no_proband"
    ]


@pytest.mark.asyncio
async def test_a_variant_nobody_carries_has_no_transmission_to_read(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _three_generation_context()

    assert await _transmissions(monkeypatch, context, [_carried_by(context, set())]) == ["no_alt_calls"]


# --- the proband is a person: each tissue's call is theirs ------------------------------------


@pytest.mark.parametrize("tissue", ["PROBAND_M", "PROBAND_L"])
@pytest.mark.asyncio
async def test_a_singletons_variant_in_one_tissue_alone_is_the_probands_mother_not_assessed(
    monkeypatch: pytest.MonkeyPatch, tissue: str
) -> None:
    # A singleton sampled in three tissues: heteroplasmic in one, reference in the other two. The
    # proband carries it, and no mother was looked at.
    context = _tissues_context(with_parents=False)

    assert await _transmissions(monkeypatch, context, [_carried_by(context, {tissue})]) == ["mother_not_assessed"]


@pytest.mark.parametrize(
    ("carriers", "expected"),
    [
        ({"PROBAND_M", "MOM"}, "maternal_shared"),
        ({"PROBAND_L"}, "maternal_not_observed"),
        ({"DAD"}, "father_only"),
    ],
)
@pytest.mark.asyncio
async def test_with_the_parents_linked_to_the_blood_each_tissue_is_the_probands(
    monkeypatch: pytest.MonkeyPatch, carriers: set[str], expected: str
) -> None:
    context = _tissues_context(with_parents=True)

    assert await _transmissions(monkeypatch, context, [_carried_by(context, carriers)]) == [expected]


@pytest.mark.asyncio
async def test_response_exposes_maternal_line_and_person_id_per_sample_and_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    three_gen = _three_generation_context()
    response = await mtdna_response(monkeypatch, three_gen, [_carried_by(three_gen, {"PROBAND", "MOM"})])
    by_sample = {sample.sample_id: sample for sample in response.samples}
    assert {sid for sid, sample in by_sample.items() if sample.maternal_line} == {"PROBAND", "SIB", "MOM"}
    assert by_sample["DAD"].maternal_line is False
    assert by_sample["PGM"].maternal_line is False
    assert by_sample["PGF"].maternal_line is False
    calls = response.variants[0].calls
    assert calls["MOM"].maternal_line is True
    assert calls["PGM"].maternal_line is False
    assert calls["DAD"].maternal_line is False

    tissues = _tissues_context(with_parents=True)
    tissue_resp = await mtdna_response(monkeypatch, tissues, [_carried_by(tissues, {"PROBAND_M", "MOM"})])
    tissue_samples = {sample.sample_id: sample for sample in tissue_resp.samples}
    assert tissue_samples["PROBAND"].person_id == "PROBAND"
    assert tissue_samples["PROBAND_M"].person_id == "PROBAND"
    assert tissue_samples["PROBAND_L"].person_id == "PROBAND"
    assert tissue_samples["PROBAND_M"].maternal_line is True
    assert tissue_samples["DAD"].maternal_line is False
    assert tissue_resp.variants[0].calls["PROBAND_M"].person_id == "PROBAND"


# --- a level compared between tissues and from mother to child -------------------------------------


@pytest.mark.parametrize(
    ("fractions", "differs", "rises"),
    [
        # In the muscle above the blood and above the mother.
        ({"PROBAND": 0.2, "PROBAND_M": 0.7, "PROBAND_L": 0.2, "MOM": 0.2}, True, True),
        # The mother's level in every tissue.
        ({"PROBAND": 0.4, "PROBAND_M": 0.4, "PROBAND_L": 0.4, "MOM": 0.4}, False, False),
        # The father's level is compared with nobody's.
        ({"DAD": 0.4}, False, False),
        # Sequenced and not called in the mother; the liver has no record of the variant either.
        ({"PROBAND": 0.4, "PROBAND_M": 0.4}, True, True),
    ],
)
@pytest.mark.asyncio
async def test_a_level_is_compared_between_a_persons_tissues_and_with_the_mothers(
    monkeypatch: pytest.MonkeyPatch, fractions: dict[str, float], differs: bool, rises: bool
) -> None:
    context = _tissues_context(with_parents=True)
    tissues = {"PROBAND": "blood", "PROBAND_M": "muscle", "PROBAND_L": "liver"}
    context = replace(
        context, sample_rows=[{**row, "tissue": tissues.get(row["sample_id"])} for row in context.sample_rows]
    )
    # Every sample has a call of another variant, so each has mtDNA data.
    seen = _variant(*(_call(sample, "0/0") for sample in context.sample_name_to_uuid), position=73)
    compared = _variant(*(replace(_call(sample, "0/1"), af=[af]) for sample, af in fractions.items()))

    response = await mtdna_response(monkeypatch, context, [seen, compared])

    assert {sample.sample_id: sample.tissue for sample in response.samples} == {**tissues, "MOM": None, "DAD": None}
    by_position = {variant.position: variant for variant in response.variants}
    assert (by_position[73].differs_between_tissues, by_position[73].rises_from_mother) == (False, False)
    variant = by_position[3243]
    assert (variant.differs_between_tissues, variant.rises_from_mother) == (differs, rises)
    for sample, call in variant.calls.items():
        assert call.interval is not None
        assert call.interval.low < fractions[sample] < call.interval.high
