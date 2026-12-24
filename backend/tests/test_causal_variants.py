"""An indication's causal variants and its members' carrier tests (REQ-PGT-016): what each may hold
(``schemas/causal_variants``), what they must agree with (``services/causal_variants``), and that an import
never puts its own over the family's (``family_package_causal_variants``). Synthetic variants only.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

from backend.app.schemas import FamilyIndicationMemberOut, FamilyIndicationOut, FamilyRegionOfInterestOut
from backend.app.schemas.causal_variants import CarrierTest, CausalVariant
from backend.app.services.causal_variants import carrier_test_refusal, misplaced_variant, variants_outside
from backend.app.services.family_indications import Indication, IndicationMember
from backend.app.services.family_package_causal_variants import with_the_familys

REGION = {"chr": "7", "start": 1_000, "end": 2_000}


def _variant(pos: int = 1_500, ref: str = "G", alt: str = "A", chr: str = "7", **fields: Any) -> CausalVariant:
    return CausalVariant(chr=chr, pos=pos, ref=ref, alt=alt, **fields)


# --- The models --------------------------------------------------------------------------------


def test_a_variant_is_held_in_its_minimal_form_so_that_two_spellings_are_one() -> None:
    spelled = _variant(1_498, "ccG", "ccA", "chr7", name=" c.10G>A ", carried_by="father")
    assert spelled == _variant(1_500, name="c.10G>A", carried_by="father")
    assert (spelled.chr, spelled.pos, spelled.ref, spelled.alt) == ("7", 1_500, "G", "A")
    assert _variant(chr="chrx").chr == "X"
    # What is held reads back as it is.
    assert CausalVariant.model_validate(spelled.model_dump(mode="json")) == spelled


def test_a_variant_without_one_position_is_named_in_words() -> None:
    named = CausalVariant(name="Deletion of exons 45 to 50")
    assert named.model_dump(exclude_none=True) == {"name": "Deletion of exons 45 to 50"}


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"carried_by": "father"},
        {"name": "  "},
        {"chr": "7", "pos": 1_500, "ref": "G"},
        {"pos": 1_500, "name": "c.10G>A"},
        {"chr": "7", "pos": 1_500, "ref": "G", "alt": "G"},
        {"chr": "7", "pos": 1_500, "ref": "G", "alt": "<DEL>"},
        {"chr": "7", "pos": 0, "ref": "G", "alt": "A"},
        {"name": "c.10G>A", "carried_by": "child"},
        {"name": "c.10G>A", "genotype": "0/1"},
    ],
)
def test_a_variant_that_names_no_allele_and_no_words_is_refused(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CausalVariant(**fields)


def test_a_test_names_each_variant_once_and_its_report() -> None:
    assert CarrierTest(variants=[2, 1], report=" R-1 ") == CarrierTest(variants=[1, 2], report="R-1")
    assert CarrierTest(variants=[2, 2], report="R-1").variants == [2]
    assert CarrierTest(report="R-1").variants == []
    for wrong in ({"variants": [1]}, {"variants": [1], "report": " "}, {"variants": [3], "report": "R-1"}):
        with pytest.raises(ValidationError):
            CarrierTest(**wrong)


# --- What they must agree with -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("variants", "region", "refused"),
    [
        ([], REGION, None),
        ([_variant()], REGION, None),
        # Outside the region, on its chromosome.
        ([_variant(9_000_000)], REGION, None),
        ([CausalVariant(name="A deletion")], REGION, None),
        # The names of one chromosome.
        ([_variant(chr="chrM")], {**REGION, "chr": "MT"}, None),
        ([_variant(chr="MT")], {**REGION, "chr": "chrM"}, None),
        ([_variant()], {**REGION, "chr": "chr7"}, None),
        ([_variant(chr="M")], REGION, "causal variant 1 is not on the chromosome of the region of interest"),
        ([_variant(), _variant(chr="8")], REGION, "causal variant 2 is not on the chromosome of the region of interest"),
        # Without a region nothing tells the chromosome.
        ([_variant(chr="8")], None, None),
        ([_variant(200_000_000)], REGION, "causal variant 1 lies beyond the end of its chromosome"),
        (
            [_variant(), _variant(1_499, "TG", "TA")],
            REGION,
            "causal variant 2 is causal variant 1 again: name it once, carried by both parents",
        ),
        ([_variant(), _variant(alt="C")], REGION, None),
    ],
)
def test_a_variant_lies_on_the_chromosome_of_the_region_of_interest(
    variants: list[CausalVariant], region: dict[str, Any] | None, refused: str | None
) -> None:
    assert misplaced_variant(variants, region, "GRCh38") == refused


def test_a_variant_beside_the_region_is_named_by_its_number() -> None:
    deletion = _variant(998, "CAGT", "C")  # reaches 1,001
    named = CausalVariant(name="A deletion")
    assert variants_outside([_variant(1_000), _variant(2_000)], REGION) == []
    assert variants_outside([_variant(999), deletion], REGION) == [1]
    assert variants_outside([named, _variant(2_001)], REGION) == [2]
    assert variants_outside([_variant(2_001)], None) == []


@pytest.mark.parametrize(
    ("test", "carrier_status", "refused"),
    [
        (CarrierTest(variants=[1], report="R-1"), "carrier", None),
        (CarrierTest(report="R-1"), "not_carrier", None),
        (CarrierTest(report="R-1"), "unknown", "a carrier test, but no carrier status it gave"),
        (CarrierTest(report="R-1"), None, "a carrier test, but no carrier status it gave"),
        (CarrierTest(variants=[1, 2], report="R-1"), "carrier", "a test for causal variant 2, which the indication does not name"),
    ],
)
def test_a_test_belongs_to_a_carrier_status_and_a_variant_the_indication_names(
    test: CarrierTest, carrier_status: str | None, refused: str | None
) -> None:
    assert carrier_test_refusal(test, carrier_status, 1) == refused


# --- What an import does over a family that holds its own ---------------------------------------

FATHERS, MOTHERS = _variant(1_500), _variant(1_600, "C", "T")
R1, R2 = CarrierTest(variants=[1], report="R-1"), CarrierTest(variants=[1], report="R-2")


def _imported(
    *variants: CausalVariant, test: CarrierTest | None = None, status: str = "carrier", **region: Any
) -> Indication:
    return Indication(
        label="GENE1",
        roi={**REGION, **region},
        causal_variants=variants,
        members=(IndicationMember("FATHER", carrier_status=status, carrier_test=test), IndicationMember("MOTHER")),
    )


def _held(*variants: CausalVariant, test: CarrierTest | None = None, status: Any = "carrier") -> FamilyIndicationOut:
    return FamilyIndicationOut(
        position=1,
        label="GENE1",
        roi=FamilyRegionOfInterestOut(query="GENE1", label="GENE1", source="gene", **REGION),
        causal_variants=list(variants),
        members=[FamilyIndicationMemberOut(sample_id="FATHER", carrier_status=status, carrier_test=test)],
    )


def _merged(package: Indication, held: FamilyIndicationOut | None) -> tuple[Any, Any, list[tuple[str, str]]]:
    kept, issues = with_the_familys(package, held, number=1, assembly_name="GRCh38")
    return list(kept.causal_variants), kept.members[0].carrier_test, [(issue.code, issue.message) for issue in issues]


def test_an_import_fills_in_what_the_family_does_not_hold() -> None:
    package = _imported(FATHERS, test=R1)
    assert _merged(package, None) == ([FATHERS], R1, [])
    assert _merged(package, _held()) == ([FATHERS], R1, [])
    # A package that names none leaves the family's.
    assert _merged(_imported(), _held(FATHERS, test=R1)) == ([FATHERS], R1, [])
    assert _merged(package, _held(FATHERS, test=R1)) == ([FATHERS], R1, [])


def test_an_import_keeps_the_familys_and_says_what_it_did_not_take() -> None:
    variants, test, [(code, message)] = _merged(_imported(MOTHERS, test=R2), _held(FATHERS, test=R1))
    assert (variants, test, code) == ([FATHERS], R1, "manifest_causal_variants_kept")
    assert "indication 1 holds: the causal variants, the carrier test of FATHER." in message
    # No value of the family stands in the message.
    assert "1500" not in message and "R-1" not in message and "R-2" not in message
    # A test for variant 1 of a package whose variants are not taken is of another variant; one that names
    # none is taken, and the sign-out asks which it was for.
    assert _merged(_imported(MOTHERS, test=R2), _held(FATHERS))[:2] == ([FATHERS], None)
    unnumbered = CarrierTest(report="R-3")
    variants, test, [(_code, message)] = _merged(_imported(MOTHERS, test=unnumbered), _held(FATHERS))
    assert (variants, test) == ([FATHERS], unnumbered) and "indication 1 holds: the causal variants." in message


def test_an_import_with_another_region_or_carrier_status_removes_what_does_not_belong_and_says_so() -> None:
    elsewhere = _imported(chr="8")
    variants, test, [(code, message)] = _merged(elsewhere, _held(FATHERS, test=R1))
    assert (variants, test, code) == ([], None, "manifest_causal_variants_removed")
    assert "indication 1: the causal variants, the carrier test of FATHER." in message

    # A test of no variant by number stays while the status does.
    unnumbered = CarrierTest(report="R-3")
    variants, test, issues = _merged(elsewhere, _held(FATHERS, test=unnumbered))
    assert (variants, test, [code for code, _ in issues]) == (
        [], unnumbered, ["manifest_causal_variants_removed", "manifest_causal_variants_region"]
    )
    variants, test, [(code, message)] = _merged(_imported(status="not_carrier"), _held(FATHERS, test=R1))
    assert (variants, test, code) == ([FATHERS], None, "manifest_causal_variants_removed")
    assert "indication 1: the carrier test of FATHER." in message
    # The package's own test of the status it gives is taken in its place.
    retested = _imported(FATHERS, test=R2, status="not_carrier")
    variants, test, [(code, _message)] = _merged(retested, _held(FATHERS, test=R1))
    assert (variants, test, code) == ([FATHERS], R2, "manifest_causal_variants_removed")


def test_an_import_says_that_what_it_keeps_now_stands_beside_another_region() -> None:
    in_words = CausalVariant(name="Deletion of exons 45 to 50")
    region_warning = [
        (
            "manifest_causal_variants_region",
            "The package gives the family's indication 1 another region of interest, and the causal variants or "
            "carrier tests it holds are kept: check on the family page that they belong to that region.",
        )
    ]
    # Another gene of the same chromosome, or a variant in words, whose chromosome nothing tells.
    another_gene = _imported(start=50_000, end=60_000)
    assert _merged(another_gene, _held(FATHERS, test=R1)) == ([FATHERS], R1, region_warning)
    assert _merged(_imported(chr="8"), _held(in_words, test=R1)) == ([in_words], R1, region_warning)
    assert _merged(another_gene, _held(test=CarrierTest(report="R-3"))) == ([], CarrierTest(report="R-3"), region_warning)
    # The same locus under another name of its chromosome, or nothing kept, is no other region.
    assert _merged(_imported(chr="chr7"), _held(FATHERS)) == ([FATHERS], None, [])
    assert _merged(another_gene, _held()) == ([], None, [])


def test_an_import_names_the_test_of_a_member_it_no_longer_lists() -> None:
    package = _imported()
    without_the_father = replace(package, members=package.members[1:])
    [issue] = with_the_familys(without_the_father, _held(test=R1), number=1, assembly_name="GRCh38")[1]
    assert issue.code == "manifest_causal_variants_removed"
    assert "indication 1: the carrier test of FATHER." in issue.message and "does not list the member" in issue.message
