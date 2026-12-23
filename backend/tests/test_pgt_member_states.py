"""What the haplotype tracks take from the PGT analysis (REQ-PGT-005): each parent's and
relative's state at an indication, read against the disease haplotypes the embryos are called against,
in a family with embryos and in one without, and the version of the blocks it read, as the tracks' own
blocks name it.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from backend.app.schemas import PgtAnalysisOut
from backend.app.services import haplotype_view_service, pgt_analysis
from backend.app.services.haplotype_view_service import (
    HaplotypeBlocksState,
    get_family_haplotypes_batch_response,
    get_family_haplotypes_response,
)
from backend.tests.test_pgt_analysis import MEMBERS, _context, _interleaved, _patch_reads, _session, _with_markers

AT_RISK, WITHHELD = "affected_or_at_risk", "uninformative"
RELATIVES = [row for row in MEMBERS if row["role"] != "embryo"]


def _states(out: PgtAnalysisOut) -> dict[str, str | None]:
    [indication] = out.indications
    return {member.sample: member.risk_state for member in indication.members}


def _analysed(monkeypatch: pytest.MonkeyPatch, *, rows: list[dict[str, Any]] = MEMBERS, **reads: Any) -> tuple[PgtAnalysisOut, dict[str, Any]]:
    """The analysis of the family of ``rows``, and what it asked the stores for."""
    asked = _patch_reads(monkeypatch, **reads)
    return asyncio.run(pgt_analysis.family_pgt_analysis(_session(members=rows), _context(sample_rows=rows))), asked


def test_each_relative_has_its_state_and_an_embryo_its_call_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    out, _ = _analysed(monkeypatch)
    # The father and the index share his homolog 1; the mother has no homolog of his.
    assert _states(out) == {"E_CLEAR": None, "E_RISK": None, "FATHER": AT_RISK, "INDEX": AT_RISK, "MOTHER": WITHHELD}
    assert [embryo.call for embryo in out.indications[0].embryos] == ["unaffected_non_carrier", AT_RISK]


def test_a_family_without_an_embryo_has_the_same_states_and_no_marker_read(monkeypatch: pytest.MonkeyPatch) -> None:
    out, asked = _analysed(monkeypatch, rows=RELATIVES)
    assert _states(out) == {"FATHER": AT_RISK, "INDEX": AT_RISK, "MOTHER": WITHHELD}
    [at] = out.indications
    assert [(h.origin, h.homolog) for h in at.disease_haplotypes] == [("paternal", "1")]
    # The marker gates hold the embryos' calls: with none to hold, they are not applied.
    assert "markers" not in asked
    assert (at.embryos, at.gated_members, at.markers_truncated, out.combined) == ([], [], False, [])


def test_a_withheld_disease_haplotype_leaves_every_relative_uninformative(monkeypatch: pytest.MonkeyPatch) -> None:
    mixed = _with_markers("INDEX", _interleaved(paternal=True, maternal=False))
    out, _ = _analysed(monkeypatch, markers=mixed)
    assert [member.sample for member in out.indications[0].gated_members] == ["INDEX"]
    assert _states(out) == {"E_CLEAR": None, "E_RISK": None, "FATHER": WITHHELD, "INDEX": WITHHELD, "MOTHER": WITHHELD}


@pytest.mark.parametrize("unread", [{"roi": None}, {"model": "mitochondrial"}, {"model": None}], ids=str)
def test_where_no_disease_haplotype_is_looked_for_no_member_has_a_state(
    monkeypatch: pytest.MonkeyPatch, unread: dict[str, Any]
) -> None:
    _patch_reads(monkeypatch)
    out = asyncio.run(pgt_analysis.family_pgt_analysis(_session(**unread), _context()))
    assert set(_states(out).values()) == {None}


@pytest.mark.parametrize("unread", [False, True])
def test_the_tracks_blocks_and_the_served_analysis_name_the_same_version(
    monkeypatch: pytest.MonkeyPatch, unread: bool
) -> None:
    async def none_stored(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def no_rows(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return []

    async def state(_context: Any) -> HaplotypeBlocksState:
        return HaplotypeBlocksState(version="v1", relatives_unread=unread)

    _patch_reads(monkeypatch)
    monkeypatch.setattr(pgt_analysis, "haplotype_blocks_state", state)
    monkeypatch.setattr(haplotype_view_service, "haplotype_blocks_state", state)
    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", no_rows)
    monkeypatch.setattr(haplotype_view_service, "_fetch_precomputed_lineage", none_stored)
    served = asyncio.run(pgt_analysis.served_pgt_analysis(_session(), _context()))
    region = asyncio.run(get_family_haplotypes_response(_session(), context=_context(), chr="7"))
    genome = asyncio.run(get_family_haplotypes_batch_response(_session(), context=_context(), chromosomes=["7"]))
    assert served.blocks_version == region.blocks_version == genome.blocks_version == "v1"
    assert served.relatives_unread is unread
    # The analysis itself is the one a sign-out freezes.
    analysis = asyncio.run(pgt_analysis.family_pgt_analysis(_session(), _context()))
    assert served.model_dump(exclude={"blocks_version", "relatives_unread"}) == analysis.model_dump()

    # A family without blocks waits for no relative.
    without = _session()
    without.answers["FROM sample_interval_track_sources"] = []
    assert asyncio.run(pgt_analysis.served_pgt_analysis(without, _context())).relatives_unread is False
