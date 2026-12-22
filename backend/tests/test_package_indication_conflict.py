"""A package of one of a family's analyses does not change the indications the family holds with
another (``family_package_roi.indication_conflict_message``).

As a member's known values (the owner's decision of 2026-11-20), a family that holds another
analysis and an indication with a region keeps its indications, and a package gives them only to a
family without. A package whose indication states otherwise is refused before anything is written
(the owner's decision of 2026-12-21), in the delivery's check and in the registration: a region of
interest that resolves to another locus, another inheritance model, a member's status, carrier
status or role that the indication states or its model derives otherwise, or an indication the
family does not hold. What the package does not state is not compared, so a package of a new cycle
that lists new embryos imports. All values are synthetic.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import FamilyIndicationMemberOut, FamilyIndicationOut, FamilyRegionOfInterestOut
from backend.app.services import family_package_members, family_package_roi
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
    its index, both affected."""

    others: tuple[str, ...] = ("pgt:cycle1",)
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

    monkeypatch.setattr(family_package_roi, "other_analyses_of", others)
    monkeypatch.setattr(family_package_roi, "_fetch_existing_family", existing)
    monkeypatch.setattr(family_package_roi, "read_family_indications", held)
    monkeypatch.setattr(family_package_roi, "package_assembly", assembly)
    monkeypatch.setattr(family_package_roi, "resolve_roi", resolve)
    return state


def _ped_member(iid: str, *, pid: str = "0", mid: str = "0", sex: str = "1") -> PedMember:
    return PedMember(family_id="F1", iid=iid, pid=pid, mid=mid, sex=sex, phen="0", line_no=1, clinical_status="unknown")


_MEMBERS = [
    _ped_member("FATHER"),
    _ped_member("MOTHER", sex="2"),
    _ped_member("PROBAND", pid="FATHER", mid="MOTHER", sex="2"),
    _ped_member("SIB", pid="FATHER", mid="MOTHER"),
    _ped_member("EMB1", pid="FATHER", mid="MOTHER"),
]


def _bundle(*indications: ManifestIndication) -> Any:
    ped = ParsedPed(family_ids=["F1"], members=_MEMBERS, sample_ids=[member.iid for member in _MEMBERS], text="")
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
    # An indication the family does not hold.
    assert "an indication 2, which the family does not hold" in (_conflict(_SAME, ManifestIndication(roi="GENEA")) or "")


def test_the_delivery_check_says_what_the_import_does_with_a_region_it_does_not_find(family: _Family) -> None:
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
