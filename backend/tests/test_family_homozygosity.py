"""What a family's homozygous stretches and parental origin say (``services/family_homozygosity.py``,
REQ-QC-012): which family is read, what is told apart in words, and that no word concludes. The
genotypes' reading is given; ``integration/test_family_homozygosity_clickhouse.py`` reads it from
ClickHouse. Synthetic families only."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.routers import families_homozygosity as route
from backend.app.schemas.homozygosity import FamilyHomozygosityOut
from backend.app.services import family_homozygosity as service
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_family_homozygosity import GenotypeReading, Trio
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_package_records import SOURCE_KINDS, SOURCES_KEY
from backend.app.services.homozygosity import (
    AUTOSOMES,
    MemberReading,
    OneParentRegion,
    Stretch,
    TrioReading,
)
from backend.app.services.nipt import NIPT_CFDNA_ASSAY
from backend.app.services.sample_integrity_qc import (
    ApplicationKind,
    MendelianCheck,
    PedigreeSpec,
    RelatednessCheck,
    SampleIntegrityReport,
    SexCheck,
    Status,
    sampled_parents,
)
from backend.app.services.sample_integrity_service import GENOTYPES_UNREAD_NOTE

MB = 1_000_000
GENOME = 2_800 * MB
TRIO: Trio = ("PROBAND", "FATHER1", "MOTHER")
# Words that would conclude; none may stand in what a reading says.
CONCLUSIONS = ("excluded", "not consanguineous", "unrelated parents", "no uniparental", "confirmed", "diagnos")


def _context(
    samples: Sequence[str] = TRIO,
    *,
    analyses: Sequence[str] = ("short_read_wgs",),
    links: Sequence[dict[str, str]] = (),
    scope: AnalysisScope | None = None,
    assembly: str | None = "GRCh38",
) -> FamilyMetadataContext:
    context = FamilyMetadataContext(
        family_uuid="fam-uuid",
        family_id="FAM1",
        project_ids=[],
        sample_rows=[{"sample_id": sample, "role": "", "sex": ""} for sample in samples],
        sample_uuid_to_name={sample: sample for sample in samples},
        sample_name_to_uuid={sample: sample for sample in samples},
        affected_sample_names=["PROBAND"],
        assembly_id=None,
        assembly_name=assembly,
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": "FATHER1", "sample_id_b": "PROBAND", "role_a": "father"},
            {"relationship_type": "parent_child", "sample_id_a": "MOTHER", "sample_id_b": "PROBAND", "role_a": "mother"},
            *links,
        ],
        family_metadata={"analyses": list(analyses)},
    )
    return replace(context, scope=scope) if scope else context


def _qc(
    *,
    relatedness: Sequence[Status] = ("pass", "pass"),
    mendelian: Status | None = "pass",
    parents_sex: Sequence[str] = ("male", "female"),
    trio: Trio = TRIO,
    **fields: Any,
) -> SampleIntegrityReport:
    child, *parents = trio
    values: dict[str, Any] = {
        "overall_status": "pass",
        "application": "pedigree",
        "genotype_source": "haplotypecaller",
        "relatedness_checks": [
            RelatednessCheck(*sorted((child, parent)), "parent-child", "parent-child", 0.25, 0.0, 5000, status, "")
            for parent, status in zip(parents, relatedness, strict=False)
        ],
        "mendelian_checks": [MendelianCheck(child, parents, 5000, 1, 0.0002, mendelian, "")] if mendelian else [],
        "sex_checks": [
            SexCheck(parent, recorded, inferred, None, 5000, "pass" if inferred == recorded else "fail", "")
            for parent, recorded, inferred in zip(parents, ("male", "female"), parents_sex, strict=True)
        ],
    }
    return SampleIntegrityReport(**values | fields)


def _reading(*stretches: Stretch, not_read: Sequence[str] = ()) -> MemberReading:
    return MemberReading(stretches=stretches, read_length=GENOME, not_read=tuple(not_read))


def _stretch(chromosome: str, length: int, **fields: Any) -> Stretch:
    return replace(Stretch(chromosome, 1, length, het_share=0.01, depth_ratio=1.0), **fields)


def _region(**fields: Any) -> OneParentRegion:
    region = OneParentRegion("15", 1, 101_991_189, "mother", sites=1200, supporting=1190, depth_ratio=1.0)
    return replace(region, **fields)


def _read(
    monkeypatch: pytest.MonkeyPatch,
    context: FamilyMetadataContext | None = None,
    qc: SampleIntegrityReport | None = None,
    *,
    members: dict[str, MemberReading] | None = None,
    regions: Sequence[OneParentRegion] = (),
    trio_not_read: Sequence[str] = (),
    deletions: Sequence[str] = (),
) -> tuple[FamilyHomozygosityOut, dict[str, Any]]:
    """The reading of the family, and what it asked of the genotypes."""
    asked: dict[str, Any] = {}

    async def read_family_genotypes(_context: Any, **arguments: Any) -> GenotypeReading:
        asked.update(arguments)
        shown = {name: _reading() for name in arguments["members"]} if members is None else members
        return GenotypeReading(
            members=shown,
            trios={trio: TrioReading(tuple(regions), tuple(trio_not_read)) for trio in arguments["trios"]},
        )

    async def deletions_over(_context: Any, sample: str, region: OneParentRegion) -> list[str]:
        asked["deletions_of"] = (sample, region.chromosome)
        return list(deletions)

    monkeypatch.setattr(service, "read_family_genotypes", read_family_genotypes)
    monkeypatch.setattr(service, "deletions_over", deletions_over)
    return asyncio.run(service.family_homozygosity(context or _context(), qc or _qc())), asked


# --- What is read, and what is not assessed ------------------------------------------------------


@pytest.mark.parametrize(
    ("context", "qc", "message"),
    [
        (_context(), _qc(application="pgt"), "Not assessed in PGT: an embryo's genotypes are imputed."),
        (_context(), _qc(application="nipt"), "Not assessed in NIPT: a maternal plasma mixes two genomes."),
        (_context(), _qc(application="cnipt"), "Not assessed in NIPT: a maternal plasma mixes two genomes."),
        (_context(), _qc(application="couple"), "Not assessed for a carrier couple."),
        # Imputed genotypes, no callset, and no assembly to read one on.
        (_context(), _qc(genotype_source="glimpse2"), service._NO_DIRECT_CALLS),
        (_context(), _qc(genotype_source=None), service._NO_DIRECT_CALLS),
        (_context(assembly=None), _qc(), service._NO_DIRECT_CALLS),
        # Enriched targets, alone or beside a whole genome that is not named, and no analysis at all.
        (_context(analyses=["long_read_adaptive_sampling"]), _qc(), service._NOT_A_WHOLE_GENOME),
        (_context(analyses=["long_read_adaptive_sampling", "short_read_wgs"]), _qc(), service._NOT_A_WHOLE_GENOME),
        (_context(analyses=[]), _qc(), service._NOT_A_WHOLE_GENOME),
    ],
)
def test_a_family_the_reading_does_not_cover_is_not_assessed(
    monkeypatch: pytest.MonkeyPatch, context: FamilyMetadataContext, qc: SampleIntegrityReport, message: str
) -> None:
    out, asked = _read(monkeypatch, context, qc)

    assert (out.status, out.message, out.callset) == ("not_assessed", message, None)
    assert (out.members, out.trios) == ([], [])
    # No genotype was read for it.
    assert not asked


def test_a_named_whole_genome_analysis_is_read_beside_another(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context(
        analyses=["long_read_adaptive_sampling", "short_read_wgs"], scope=AnalysisScope(analysis="short_read_wgs")
    )

    assert _read(monkeypatch, context)[0].status == "assessed"


def test_a_failed_read_of_the_genotypes_is_an_error_and_never_a_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HTTPException) as raised:
        _read(monkeypatch, qc=_qc(genotype_source=None, notes=[GENOTYPES_UNREAD_NOTE]))

    assert raised.value.status_code == 503


@pytest.mark.parametrize("application", ["pgt", "nipt", "cnipt", "couple"])
def test_an_application_the_reading_does_not_cover_asks_nothing_of_genotypes_that_could_not_be_read(
    monkeypatch: pytest.MonkeyPatch, application: ApplicationKind
) -> None:
    qc = _qc(application=application, genotype_source=None, notes=[GENOTYPES_UNREAD_NOTE])

    # Not an error: its sign-out would ask for a reason for a reading the family never gets.
    assert _read(monkeypatch, qc=qc)[0].status == "not_assessed"


def test_the_page_reads_the_callset_the_sign_out_of_the_analysis_freezes(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context(analyses=["long_read_wgs", "short_read_wgs"])
    context.family_metadata["package_imports"] = {
        analysis: {SOURCES_KEY: {kind: [callset] if kind == "small_variants" else [] for kind in SOURCE_KINDS}}
        for analysis, callset in (("long_read_wgs", "deepvariant"), ("short_read_wgs", "haplotypecaller"))
    }
    asked: dict[str, Any] = {}

    async def build_family_metadata_context(_session: Any, **_arguments: Any) -> FamilyMetadataContext:
        return context

    async def get_family_sample_integrity_qc(_session: Any, **arguments: Any) -> SampleIntegrityReport:
        asked.update(arguments)
        return _qc(application="pgt")

    monkeypatch.setattr(route, "build_family_metadata_context", build_family_metadata_context)
    monkeypatch.setattr(route, "get_family_sample_integrity_qc", get_family_sample_integrity_qc)
    stores: Any = None
    asyncio.run(route.get_family_homozygosity("FAM1", None, "short_read_wgs", stores, stores))

    scope = asked["signout_scope"]
    assert asked["analysis"] == "short_read_wgs"
    assert [scope.holds("small_variants", [source]) for source in ("haplotypecaller", "deepvariant")] == [True, False]


def test_the_reading_is_of_the_callset_the_sample_qc_read_and_holds_its_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    out, asked = _read(monkeypatch)

    assert (out.status, out.callset) == ("assessed", "haplotypecaller")
    assert (asked["assembly_name"], asked["source"]) == ("GRCh38", "haplotypecaller")
    assert (asked["members"], asked["trios"]) == (list(TRIO), [TRIO])
    assert out.limits.min_length == 5 * MB
    assert list(out.chromosome_lengths) == list(AUTOSOMES)
    assert (out.expected, out.not_shown) == (service.EXPECTED_SHARES, service.NOT_SHOWN)


def test_a_member_only_another_analysis_holds_and_a_plasma_are_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context(
        (*TRIO, "OTHER", "PLASMA"),
        scope=AnalysisScope(analysis="short_read_wgs", left_out_members=frozenset({"OTHER"})),
    )
    context.sample_rows[-1]["sample_metadata"] = {"assays": [NIPT_CFDNA_ASSAY]}

    assert _read(monkeypatch, context)[1]["members"] == list(TRIO)


# --- The members ---------------------------------------------------------------------------------


def test_nothing_marked_is_not_the_same_as_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    out, _ = _read(
        monkeypatch,
        members={"PROBAND": _reading(), "FATHER1": MemberReading((), 0, AUTOSOMES)},
    )
    child, father, mother = out.members

    assert child.message == "No homozygous stretch of 5 Mb or more."
    assert child.relatedness == (
        "Too little to name a relationship of the parents, which does not show that they are unrelated."
    )
    assert father.message == "Not read: the callset holds too few calls of this sample."
    assert mother.message == "Not read: the callset holds no call of this sample."
    assert [(member.share, member.relatedness, member.not_read) for member in (father, mother)] == [
        (None, None, list(AUTOSOMES))
    ] * 2


def test_the_stretches_are_given_with_their_total_and_the_chromosomes_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    reading = _reading(_stretch("7", 159 * MB), not_read=["19", "22"])

    child = _read(monkeypatch, members={"PROBAND": reading})[0].members[0]

    assert child.message == (
        "1 homozygous stretch of 5 Mb or more: 159.0 Mb, 5.7% of the 2,800.0 Mb read. Not read: chromosomes 19, 22."
    )
    assert (child.total_length, child.share) == (159 * MB, 0.0568)
    assert child.stretches[0].model_dump() == {
        "chromosome": "7", "start": 1, "end": 159 * MB, "het_share": 0.01, "depth_ratio": 1.0,
    }


def _related(share: float) -> MemberReading:
    length = round(share * GENOME / 4)
    return _reading(*(_stretch(name, length) for name in ("1", "2", "3", "4")))


def test_a_relationship_is_named_as_a_range_with_a_warning_from_second_degree(monkeypatch: pytest.MonkeyPatch) -> None:
    out, _ = _read(
        monkeypatch, members={"PROBAND": _related(0.13), "FATHER1": _related(0.06), "MOTHER": _related(0.4)}
    )
    child, father, mother = out.members

    assert child.relatedness == (
        "This share fits a child whose parents are first-degree relatives (parent and child, or brother and sister), "
        "or second-degree relatives (half-siblings, uncle and niece, aunt and nephew, or grandparent and grandchild)."
    )
    assert child.warning == service.SENSITIVE_FINDING
    assert father.relationships == ["first cousins", "first cousins once removed"]
    assert father.warning is None
    # One listed relationship alone fits: never named without another reading.
    assert mother.relatedness == (
        "This share fits a child whose parents are first-degree relatives (parent and child, or brother and sister), "
        "or relatives in more than one way."
    )
    assert mother.warning == service.SENSITIVE_FINDING


def test_more_than_any_relationship_lets_expect_asks_to_check_the_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    child = _read(monkeypatch, members={"PROBAND": _related(0.6)})[0].members[0]

    assert child.relationships == []
    assert child.relatedness == "This is more than the child of any two relatives is expected to hold: check the sample."
    assert child.warning == service.SENSITIVE_FINDING


def test_one_long_stretch_names_uniparental_disomy_and_no_relationship(monkeypatch: pytest.MonkeyPatch) -> None:
    child = _read(monkeypatch, members={"PROBAND": _reading(_stretch("7", 159 * MB))})[0].members[0]

    assert (child.relationships, child.warning) == ([], None)
    assert child.relatedness == (
        "No relationship of the parents is named, because half of the length or more lies on one chromosome: related "
        "parents usually leave stretches on several, uniparental disomy on one."
    )


def test_a_small_chromosome_that_is_homozygous_throughout_names_uniparental_disomy_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out, _ = _read(
        monkeypatch,
        members={
            "PROBAND": _reading(_stretch("21", 34 * MB)),
            "FATHER1": _reading(_stretch("21", 34 * MB), not_read=["22"]),
            "MOTHER": _reading(_stretch("4", 6 * MB), _stretch("9", 6 * MB)),
        },
    )
    small, partly_read, on_two = out.members

    alone = "All of it lies on one chromosome: chance, distant relatives or uniparental disomy can leave that."
    assert small.relatedness == (
        f"Too little to name a relationship of the parents, which does not show that they are unrelated. {alone}"
    )
    assert partly_read.relatedness == (
        f"No relationship of the parents is named, because not every autosome was read. {alone}"
    )
    assert on_two.relatedness is not None and "one chromosome" not in on_two.relatedness


def test_a_deletion_of_one_copy_says_nothing_of_the_parents(monkeypatch: pytest.MonkeyPatch) -> None:
    deletion = _stretch("18", 50 * MB, depth_ratio=0.5)
    out, _ = _read(
        monkeypatch,
        members={
            "PROBAND": _reading(deletion),
            "MOTHER": _reading(deletion, replace(deletion, chromosome="13"), *_related(0.06).stretches),
        },
    )
    child, _, mother = out.members

    assert child.message.startswith("1 homozygous stretch of 5 Mb or more: 50.0 Mb")
    assert child.relatedness == (
        "Too little to name a relationship of the parents, which does not show that they are unrelated. "
        "Worked out without the stretch whose depth fits a deletion of one copy."
    )
    assert mother.relationships == ["first cousins", "first cousins once removed"]
    assert mother.relatedness is not None and mother.relatedness.endswith(
        "Worked out without 2 stretches whose depth fits a deletion of one copy."
    )


def test_the_expected_shares_are_those_of_the_relationships() -> None:
    assert "6.25% for a child of first cousins" in service.EXPECTED_SHARES
    assert "12.5% of second-degree relatives" in service.EXPECTED_SHARES
    assert "25% of first-degree relatives" in service.EXPECTED_SHARES


# --- The child of two parents --------------------------------------------------------------------


def test_a_trio_without_a_region_says_both_parents_are_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    (whole,) = _read(monkeypatch)[0].trios
    (partly,) = _read(monkeypatch, trio_not_read=["21"])[0].trios

    assert (whole.read, whole.message) == (True, "Both parents' alleles are seen on all 22 autosomes.")
    assert partly.message == "Both parents' alleles are seen on the 21 autosomes read. Not read: chromosome 21."


def test_a_region_at_a_whole_depth_is_a_possible_uniparental_disomy_to_confirm(monkeypatch: pytest.MonkeyPatch) -> None:
    out, asked = _read(monkeypatch, regions=[_region()])
    (trio,) = out.trios
    (region,) = trio.regions

    assert region.reading == "possible_upd"
    assert region.message == (
        "Chromosome 15, 0.0 to 102.0 Mb: at 1,190 of the 1,200 sites that can tell, PROBAND shows only MOTHER's allele. "
        "This fits uniparental disomy, both copies from the mother, or a deletion of the father's copy. "
        "Depth there: 1.00 of the genome's, which does not fit a deletion. Confirm it by another method."
    )
    assert trio.message == "Both parents' alleles are seen on the other 21 autosomes read."
    assert asked["deletions_of"] == ("PROBAND", "15")


def test_a_region_at_half_the_depth_is_read_as_a_deletion(monkeypatch: pytest.MonkeyPatch) -> None:
    region = _read(monkeypatch, regions=[_region(parent="father", depth_ratio=0.52)])[0].trios[0].regions[0]

    assert region.reading == "deletion"
    assert "Depth there: 0.52 of the genome's, which fits a deletion of the mother's copy and not uniparental disomy." in region.message


def test_a_region_without_depth_says_the_two_are_not_told_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    region = _read(monkeypatch, regions=[_region(depth_ratio=None)])[0].trios[0].regions[0]

    assert region.reading == "possible_upd"
    assert "The callset gives no depth to tell the two apart." in region.message


def test_a_deletion_coga_holds_over_the_region_is_named_beside_the_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    held = ["DEL 15:22,000,000-29,000,000 (manta)"]

    region = _read(monkeypatch, regions=[_region()], deletions=held)[0].trios[0].regions[0]

    assert region.deletions == held
    assert "CoGA holds a deletion over it: DEL 15:22,000,000-29,000,000 (manta)." in region.message


@pytest.mark.parametrize(
    ("qc", "message"),
    [
        (_qc(relatedness=("fail", "pass")), service._TRIO_DOES_NOT_FIT),
        (_qc(mendelian="fail"), service._TRIO_DOES_NOT_FIT),
        (_qc(relatedness=("pass", "skip")), service._TRIO_NOT_CHECKED),
        (_qc(relatedness=("pass",)), service._TRIO_NOT_CHECKED),
        (_qc(mendelian=None), service._TRIO_NOT_CHECKED),
        # The parents' samples exchanged: both are the child's parents, so nothing but their sex shows it.
        (_qc(parents_sex=("female", "male")), service._PARENTS_EXCHANGED),
        (_qc(parents_sex=("indeterminate", "male")), service._PARENTS_EXCHANGED),
        (_qc(parents_sex=("indeterminate", "indeterminate")), service._TRIO_NOT_CHECKED),
        (_qc(sex_checks=[]), service._TRIO_NOT_CHECKED),
    ],
)
def test_a_trio_whose_samples_do_not_fit_or_were_not_checked_is_not_read(
    monkeypatch: pytest.MonkeyPatch, qc: SampleIntegrityReport, message: str
) -> None:
    out, asked = _read(monkeypatch, qc=qc)
    (trio,) = out.trios

    assert (trio.read, trio.message, trio.regions) == (False, message, [])
    assert asked["trios"] == []
    # Its members are read all the same.
    assert [member.sample_id for member in out.members] == list(TRIO)


def test_a_trio_with_a_warning_of_mendelian_errors_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # Isodisomy of a large chromosome gives errors enough for a warning.
    assert _read(monkeypatch, qc=_qc(mendelian="warn"))[0].trios[0].read


def test_the_sex_of_one_parent_tells_which_is_which(monkeypatch: pytest.MonkeyPatch) -> None:
    for parents_sex in (("male", "indeterminate"), ("indeterminate", "female")):
        assert _read(monkeypatch, qc=_qc(parents_sex=parents_sex))[0].trios[0].read


def test_a_trio_without_sites_that_tell_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    (trio,) = _read(monkeypatch, trio_not_read=AUTOSOMES)[0].trios

    assert (trio.read, trio.message) == (False, "Not read: too few sites tell the parents' alleles apart.")


def test_a_child_with_one_sampled_parent_has_no_trio(monkeypatch: pytest.MonkeyPatch) -> None:
    out, asked = _read(monkeypatch, _context(("PROBAND", "MOTHER")))

    assert (out.trios, asked["trios"]) == ([], [])


def test_a_second_tissue_of_the_child_is_read_against_the_same_parents(monkeypatch: pytest.MonkeyPatch) -> None:
    context = _context(
        (*TRIO, "MUSCLE"),
        links=[{"relationship_type": "same_individual", "sample_id_a": "PROBAND", "sample_id_b": "MUSCLE"}],
    )

    trios = {trio.child: trio for trio in _read(monkeypatch, context)[0].trios}

    assert (trios["MUSCLE"].father, trios["MUSCLE"].mother) == ("FATHER1", "MOTHER")
    # The QC here checked the proband's sample alone.
    assert trios["PROBAND"].read and trios["MUSCLE"].message == service._TRIO_NOT_CHECKED


def test_no_sentence_concludes(monkeypatch: pytest.MonkeyPatch) -> None:
    said = [service.NOT_SHOWN, service.EXPECTED_SHARES, service.SENSITIVE_FINDING, *service._NO_RELATIONSHIP_WORDS.values()]
    for regions in ([], [_region()], [_region(depth_ratio=0.5)]):
        out, _ = _read(monkeypatch, regions=regions, members={"PROBAND": _related(0.13), "MOTHER": _reading()})
        said += [member.message for member in out.members] + [member.relatedness or "" for member in out.members]
        said += [trio.message for trio in out.trios]
        said += [region.message for trio in out.trios for region in trio.regions]

    assert not [(word, sentence) for sentence in said for word in CONCLUSIONS if word in sentence.lower()]


# --- Whose child a sample is ----------------------------------------------------------------------


def test_the_parents_a_sample_is_read_against_are_the_persons() -> None:
    spec = PedigreeSpec(
        recorded_sex={},
        parents_of={"C1": {"father": "F1", "mother": "M1"}},
        same_individual=[("C1", "C2"), ("M1", "M2")],
        mixtures=frozenset({"PLASMA"}),
    )

    # The mother's recorded sample is not among those read: another of hers is taken.
    assert sampled_parents(spec, ["C1", "C2", "F1", "M2"]) == {
        "C1": {"father": "F1", "mother": "M2"},
        "C2": {"father": "F1", "mother": "M2"},
    }
    assert sampled_parents(spec, ["C2", "M1", "M2"]) == {"C2": {"mother": "M1"}}
    assert sampled_parents(spec, ["C1"]) == {}


def test_a_plasma_is_no_parent() -> None:
    spec = PedigreeSpec(recorded_sex={}, parents_of={"C1": {"mother": "PLASMA"}}, mixtures=frozenset({"PLASMA"}))

    assert sampled_parents(spec, ["C1"]) == {}
