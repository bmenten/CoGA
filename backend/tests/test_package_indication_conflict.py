"""A package of one of a family's analyses does not change the indications the family holds with
another (``family_package_roi.indication_conflict_message``).

As a member's known values (the owner's decision of 2026-11-20), a family that holds another
analysis and an indication with a region keeps its indications, and a package gives them only to a
family without. A package whose indication states otherwise is refused before anything is written
(the owner's decision of 2026-12-21), in the delivery's check and in the registration: a region of
interest that resolves to another locus, another inheritance model, a donor without the disorder, a
member's status, carrier status or role that the indication states or its model derives otherwise, causal
variants or a carrier test the family's indication does not hold (REQ-PGT-016), or an indication the family does not hold. What the package does not state is not compared, so a
package of a new cycle that lists new embryos imports; the check names a donor the family states and
the package does not. All values are synthetic.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import FamilyIndicationMemberOut, FamilyIndicationOut, FamilyRegionOfInterestOut
from backend.app.schemas.causal_variants import CarrierTest, CausalVariant
from backend.app.schemas.families import ClearDonor
from backend.app.services import family_package_members, family_package_roi
from backend.tests._gene_name_fakes import serve_gene_names
from backend.app.services.family_package_common import (
    ManifestIndication,
    ManifestIndicationStatuses,
    PackageManifest,
    ParsedPed,
    PedMember,
)

# The loci the stub assembly knows: GENEA is the family's region, named "7" or "chr7".
_LOCI = {"GENEA": ("7", 100, 200), "GENEB": ("chr9", 500, 900)}


@dataclass
class _Family:
    """What the stubs read of family F1: the analysis it holds beside the package's, and its
    indication 1, GENEA at chr7:100-200, dominant, the father its affected parent and the proband
    its index, both affected. ``own``: the members' own statuses it knows."""

    others: tuple[str, ...] = ("pgt:cycle1",)
    own: dict[str, dict[str, Any]] = field(default_factory=dict)
    indications: list[FamilyIndicationOut] = field(
        default_factory=lambda: [
            FamilyIndicationOut(
                position=1,
                label="GENEA",
                roi_query="GENEA",
                roi=FamilyRegionOfInterestOut(
                    query="GENEA", label="GENEA", source="gene", chr="chr7", start=100, end=200
                ),
                inheritance_model="AD",
                members=[
                    FamilyIndicationMemberOut(sample_id="FATHER", clinical_status="affected", pgt_role="affected_parent"),
                    FamilyIndicationMemberOut(sample_id="PROBAND", clinical_status="affected", pgt_role="index"),
                ],
            )
        ]
    )


@pytest.fixture
def family(monkeypatch: pytest.MonkeyPatch) -> _Family:
    state = _Family()

    async def others(_session: Any, *, family_id: str, analysis: str) -> Any:
        return family_package_members.OtherAnalyses(analyses=state.others)

    async def existing(_session: Any, *, family_id: str) -> Any:
        return {"family_uuid": "fam-uuid"}

    async def held(_session: Any, _family_uuid: str) -> list[FamilyIndicationOut]:
        return state.indications

    async def assembly(_session: Any, *, project_id: Any, family_id: Any) -> tuple[str, str]:
        return "assembly-uuid", "GRCh38"

    async def resolve(_session: Any, *, assembly_id: Any, query: str) -> Any:
        if query not in _LOCI:
            return None
        chrom, start, end = _LOCI[query]
        return {"query": query, "label": query, "chr": chrom, "start": start, "end": end}

    async def own(_session: Any, *, family_id: str, bundle: Any) -> dict[str, dict[str, Any]]:
        return state.own

    monkeypatch.setattr(family_package_roi, "_member_statuses", own)
    monkeypatch.setattr(family_package_roi, "other_analyses_of", others)
    monkeypatch.setattr(family_package_roi, "_fetch_existing_family", existing)
    monkeypatch.setattr(family_package_roi, "read_family_indications", held)
    monkeypatch.setattr(family_package_roi, "package_assembly", assembly)
    monkeypatch.setattr(family_package_roi, "resolve_roi", resolve)
    return state


def _ped_member(iid: str, *, pid: str = "0", mid: str = "0", sex: str = "1", role: str | None = None) -> PedMember:
    return PedMember(
        family_id="F1", iid=iid, pid=pid, mid=mid, sex=sex, phen="0", line_no=1, clinical_status="unknown", role_hint=role
    )


_MEMBERS = [
    _ped_member("FATHER"),
    _ped_member("MOTHER", sex="2"),
    _ped_member("PROBAND", pid="FATHER", mid="MOTHER", sex="2"),
    _ped_member("SIB", pid="FATHER", mid="MOTHER"),
    _ped_member("EMB1", pid="FATHER", mid="MOTHER", role="embryo"),
]


def _bundle(*indications: ManifestIndication, members: list[PedMember] = _MEMBERS) -> Any:
    ped = ParsedPed(family_ids=["F1"], members=members, sample_ids=[member.iid for member in members], text="")
    return SimpleNamespace(manifest=PackageManifest(analysis_type="pgt", indications=list(indications)), ped=ped)


def _conflict(*indications: ManifestIndication) -> str | None:
    return asyncio.run(
        family_package_roi.indication_conflict_message(None, family_id="F1", bundle=_bundle(*indications), project_id="p1")  # type: ignore[arg-type]
    )


_SAME = ManifestIndication(roi="GENEA", inheritance_model="AD", affected_parents=["FATHER"], indexes=["PROBAND"])


def test_a_package_that_names_another_region_is_refused(family: _Family) -> None:
    refused = _conflict(ManifestIndication(roi="GENEB"))
    assert refused is not None
    assert "the region of interest GENEB (chr9:500-900), the family's GENEA, chr7:100-200" in refused
    # The same locus (named otherwise: 7 or chr7), none, one that does not resolve, or no
    # indication: no conflict.
    assert _conflict(ManifestIndication(roi="GENEA")) is None
    assert _conflict(ManifestIndication()) is None
    assert _conflict(ManifestIndication(roi="NOT_A_GENE")) is None
    assert _conflict() is None


def test_a_family_without_a_region_or_another_analysis_takes_the_packages(family: _Family) -> None:
    family.indications = []
    assert _conflict(ManifestIndication(roi="GENEB")) is None
    family.indications, family.others = _Family().indications, ()
    assert _conflict(ManifestIndication(roi="GENEB")) is None


def test_a_package_that_states_another_indication_is_refused(family: _Family) -> None:
    # A family of two IVF cycles: cycle 1's package gave it its indication. Cycle 2's is refused
    # where its indication states otherwise, as where it names another region: the calls would
    # keep reading the family's.
    # The same indication, with the statuses its model derives among it; or one stating less.
    assert _conflict(_SAME) is None
    assert _conflict(ManifestIndication(roi="GENEA")) is None
    # Another model.
    refused = _conflict(_SAME.model_copy(update={"inheritance_model": "AR"}))
    assert refused is not None
    assert refused.startswith("The package's indication 1 states the inheritance model AR, the family's AD")
    assert "change the indication on the family page first" in refused
    # A status the family's indication does not hold, and another index.
    stated = _SAME.model_copy(update={"members": {"MOTHER": ManifestIndicationStatuses(clinical_status="affected")}})
    assert "MOTHER affected, the family's unknown" in (_conflict(stated) or "")
    another_index = _conflict(_SAME.model_copy(update={"indexes": ["SIB"]}))
    assert another_index is not None
    assert "SIB affected, the family's unknown" in another_index
    assert "SIB an index, the family's no role" in another_index
    # A donor without the disorder: the family's calls would not read it.
    xlr = ManifestIndication(roi="GENEA", inheritance_model="XLR", clear_donor="egg")
    assert "the egg donor without the disorder, the family's none" in (_conflict(xlr) or "")
    family.indications[0].inheritance_model = "XLR"
    family.indications[0].clear_donor = "sperm"
    assert "the egg donor without the disorder, the family's sperm" in (_conflict(xlr) or "")
    family.indications[0].clear_donor = "egg"
    assert _conflict(xlr) is None
    # The package states none: that is not compared.
    assert _conflict(xlr.model_copy(update={"clear_donor": None})) is None
    family.indications = _Family().indications
    # An indication the family does not hold.
    assert "an indication 2, which the family does not hold" in (_conflict(_SAME, ManifestIndication(roi="GENEA")) or "")


def test_a_package_that_states_other_causal_variants_or_another_carrier_test_is_refused(family: _Family) -> None:
    variants = [CausalVariant(chr="7", pos=150, ref="G", alt="A")]
    test = CarrierTest(variants=[1], report="R-1")
    stated = _SAME.model_copy(
        update={
            "causal_variants": variants,
            "members": {
                "MOTHER": ManifestIndicationStatuses(carrier_status="carrier", carrier_type="proven", carrier_test=test)
            },
        }
    )
    refused = _conflict(stated) or ""
    assert "other causal variants than the family's; " in refused
    assert "MOTHER another carrier test than the family's" in refused
    # The refusal names no variant and no report.
    assert "150" not in refused and "R-1" not in refused

    held = family.indications[0]
    held.causal_variants = list(variants)
    held.members.append(
        FamilyIndicationMemberOut(sample_id="MOTHER", carrier_status="carrier", carrier_type="proven", carrier_test=test)
    )
    assert _conflict(stated) is None
    # What the package does not state is not compared.
    assert _conflict(_SAME) is None


def test_the_delivery_check_says_what_the_import_does_with_a_region_it_does_not_find(
    family: _Family, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve_gene_names(monkeypatch)
    # The family's region kept when it holds another analysis, else no region.
    def warning() -> str:
        issues = asyncio.run(
            family_package_roi.manifest_indication_issues(
                None,  # type: ignore[arg-type]
                bundle=_bundle(ManifestIndication(roi="NOT_A_GENE")),
                project_id="p1",
                family_id="F1",
            )
        )
        assert len(issues) == 1
        return issues[0].message

    assert "keeps its indications and their regions of interest" in warning()
    family.others = ()
    assert "gives the indication no region of interest" in warning()


def test_the_delivery_check_and_the_import_name_a_donor_the_family_states_and_the_package_does_not(family: _Family) -> None:
    # The family keeps its indications, so its calls read the donor of an earlier cycle for this one's
    # embryos too.
    def named(*donors: ClearDonor | None, members: list[PedMember] = _MEMBERS) -> list[str]:
        stated = [ManifestIndication(roi="GENEA", inheritance_model="XLR", clear_donor=donor) for donor in donors]
        bundle = _bundle(*stated, members=members)
        ahead = asyncio.run(
            family_package_roi.manifest_indication_issues(None, bundle=bundle, project_id="p1", family_id="F1")  # type: ignore[arg-type]
        )
        # The import's result says the same, and it writes no indication.
        context: Any = SimpleNamespace(family_uuid="fam-uuid", family_id="F1")
        applied = asyncio.run(
            family_package_roi._apply_manifest_indications(
                None, bundle=bundle, context=context, actor="user", actor_id=None, keep_family_roi=True  # type: ignore[arg-type]
            )
        )
        assert applied == ahead
        assert {issue.code for issue in ahead} <= {family_package_roi.MANIFEST_CLEAR_DONOR_KEPT}
        return [issue.message for issue in ahead]

    first = family.indications[0]
    assert named(None) == []
    first.inheritance_model, first.clear_donor = "XLR", "egg"
    assert named("egg") == []
    assert named(None) == [
        "The family's indication 1 (GENEA) states that the egg donor is not a carrier, which the package does not "
        "state. The family keeps its indications, so the calls read it for this package's embryos too: change the "
        "indication on the family page if they have another donor."
    ]
    # The family keeps an indication the package does not name, and all of them where it names none.
    family.indications.append(first.model_copy(update={"position": 2, "label": "GENEB", "clear_donor": "sperm"}))
    [second] = named("egg")
    assert second.startswith("The family's indication 2 (GENEB) states that the sperm donor is unaffected, ")
    assert len(named()) == 2
    # No embryo reads it.
    assert named(None, members=[member for member in _MEMBERS if member.role_hint != "embryo"]) == []


def test_a_family_that_takes_the_packages_indications_keeps_no_donor_of_its_own(family: _Family) -> None:
    family.others = ()
    family.indications[0].inheritance_model, family.indications[0].clear_donor = "XLR", "egg"
    bundle = _bundle(ManifestIndication(roi="GENEA", inheritance_model="XLR"))
    assert (
        asyncio.run(
            family_package_roi.manifest_indication_issues(None, bundle=bundle, project_id="p1", family_id="F1")  # type: ignore[arg-type]
        )
        == []
    )


def test_the_delivery_check_names_an_indication_of_the_family_s_the_import_removes(family: _Family) -> None:
    # A family's indication beyond the package's: kept by a family that holds another analysis and
    # a region, removed from one that does not, which the check says ahead of the import.
    family.indications.append(FamilyIndicationOut(position=2, label="Disorder B"))

    def warnings() -> list[tuple[str, str]]:
        issues = asyncio.run(
            family_package_roi.manifest_indication_issues(
                None,  # type: ignore[arg-type]
                bundle=_bundle(ManifestIndication(roi="GENEA")),
                project_id="p1",
                family_id="F1",
            )
        )
        return [(issue.code, issue.message) for issue in issues]

    assert warnings() == []
    family.others = ()
    assert warnings() == [
        (
            family_package_roi.MANIFEST_INDICATION_REMOVED,
            "The family's indication 2 (Disorder B) is not among the package's indications: the import "
            "removes it. Set it again on the family page if the family is still analysed for it.",
        )
    ]


@pytest.mark.parametrize("carrier_status", ["carrier", "not_carrier"])
def test_a_package_is_compared_with_what_its_own_import_stored(family: _Family, carrier_status: str) -> None:
    # The family knows its index as tested, which the package leaves out: the import recorded no affected index, so
    # the next delivery of the same package states nothing else.
    family.own = {"PROBAND": {"clinical_status": "unknown", "carrier_status": carrier_status}}
    family.indications[0].members[1] = FamilyIndicationMemberOut(
        sample_id="PROBAND", clinical_status="unknown", carrier_status=carrier_status, pgt_role="index"
    )
    assert _conflict(_SAME) is None
    # An index of whom the family knows nothing is still stated as affected.
    family.own = {}
    refused = _conflict(_SAME)
    assert refused is not None and "PROBAND affected, the family's unknown" in refused
