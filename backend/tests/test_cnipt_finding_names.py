"""What a conventional NIPT's findings are named by (``cnipt_finding_names``), its lookups faked:
bands for every finding, genes and known CNV regions for a segmental CNV only, and None where the
assembly cannot answer. All values are synthetic."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    GeneDosageSensitivityOut,
    GeneSourceReleaseOut,
)
from backend.app.services import cnipt_finding_names as names
from backend.app.services.sv_gene_location import Locus
from backend.app.services.sv_known_cnv_regions import KnownCnvRegion

_REGION = KnownCnvRegion(
    id="r1", label="REGION_A", chr="7", start=1, end=4_000_000, cytoband="7p22", recurrent=False, hi_score=3, ts_score=1
)

_RELEASE = GeneSourceReleaseOut(release="2026-12-01", checksum="sha-1")


def _finding(kind: str, direction: str, start: int = 0, end: int = 4_000_000) -> dict[str, Any]:
    return {"chrom": "7", "start": start, "end": end, "kind": kind, "direction": direction, "verdict": "high_risk"}


def _install(
    monkeypatch: pytest.MonkeyPatch,
    *,
    genes: list[str] | None = ["GENE_HI", "GENE_NONE", "GENE_TS"],
    regions: list[KnownCnvRegion] | None = [_REGION],
    unread: tuple[str, ...] = (),
    copied: tuple[str, ...] = (),
    scores: dict[str, tuple[int, int]] = {"GENE_HI": (3, 0), "GENE_TS": (1, 3)},
) -> list[Any]:
    asked: list[Any] = []

    async def labels(_session: Any, *, assembly_id: str | None, loci: Any) -> dict[str, str]:
        asked.append(("bands", assembly_id, list(loci)))
        return {key: "7p22" for key, *_locus in loci}

    async def by_locus(_session: Any, *, assembly_id: str | None, loci: Any) -> dict[str, list[str]] | None:
        asked.append(("genes", assembly_id, dict(loci)))
        return None if genes is None else {key: list(genes) for key in loci}

    async def links(_session: Any, *, symbols: list[str]) -> list[GeneDiseaseLinksOut]:
        return [
            GeneDiseaseLinksOut(
                symbol=symbol,
                monarch=[],
                omim=[],
                inheritance=[],
                dosage=GeneDosageSensitivityOut(
                    source="dbnsfp" if symbol in copied else "clingen",
                    haploinsufficiency_score=scores[symbol][0],
                    triplosensitivity_score=scores[symbol][1],
                    gene_url="https://example.test",
                )
                if symbol in scores
                else None,
                dosage_release=None if symbol in unread else _RELEASE,
                acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_consulted"),
            )
            for symbol in {symbol.upper(): symbol for symbol in reversed(symbols)}.values()
        ]

    async def known(_session: Any, *, assembly_id: str | None) -> list[KnownCnvRegion] | None:
        asked.append(("regions", assembly_id))
        return regions

    monkeypatch.setattr(names, "fetch_cytoband_labels", labels)
    monkeypatch.setattr(names, "fetch_genes_by_locus", by_locus)
    monkeypatch.setattr(names, "list_gene_disease_links", links)
    monkeypatch.setattr(names, "fetch_known_cnv_regions", known)
    return asked


async def _named(*findings: dict[str, Any]) -> list[dict[str, Any]]:
    return await names.named_cnipt_findings(None, assembly_id="assembly-uuid", findings=findings)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_segmental_cnv_is_named_by_its_bands_genes_and_known_regions(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _install(monkeypatch)

    loss, gain = await _named(_finding("segmental", "loss"), _finding("segmental", "gain", start=1_999_999))

    # Its values stand as the rule gave them.
    assert {key: loss[key] for key in _finding("segmental", "loss")} == _finding("segmental", "loss")
    assert (loss["cytoband"], loss["genes"].count, loss["genes"].dosage_sensitive) == ("7p22", 3, ["GENE_HI"])
    assert [(region.label, region.covered) for region in loss["known_cnv_regions"]] == [("REGION_A", 1.0)]
    # A gain reads triplosensitivity, and the region ClinGen curates for its loss is not its own.
    assert (gain["genes"].dosage_sensitive, gain["known_cnv_regions"]) == (["GENE_TS"], [])
    # ccnv's zero-based start is the base before the segment's first.
    assert asked[0] == ("bands", "assembly-uuid", [("0", "7", 1, 4_000_000), ("1", "7", 2_000_000, 4_000_000)])
    assert asked[1] == ("genes", "assembly-uuid", {"0": Locus("7", 1, 4_000_000), "1": Locus("7", 2_000_000, 4_000_000)})


@pytest.mark.asyncio
async def test_a_gene_two_findings_spell_in_another_case_is_named_for_both(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, genes=["GENE_HI", "gene_hi"])
    (loss,) = await _named(_finding("segmental", "loss"))
    assert loss["genes"].count == 2


@pytest.mark.asyncio
async def test_a_gene_clingens_dosage_file_was_not_read_for_is_counted_never_read_as_not_sensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch)
    (read,) = await _named(_finding("segmental", "loss"))
    assert (read["genes"].dosage_unread, read["genes"].dosage_releases) == (0, [_RELEASE])

    # One gene is new to the gene reference; the others name the release they were looked up in.
    _install(monkeypatch, unread=("GENE_NONE",))
    (partly,) = await _named(_finding("segmental", "loss"))
    assert (partly["genes"].dosage_unread, partly["genes"].dosage_releases) == (1, [_RELEASE])

    # No sync read the file: every gene counts as unread, and dbNSFP's copy of a score names none.
    _install(monkeypatch, unread=("GENE_HI", "GENE_NONE", "GENE_TS"), copied=("GENE_HI", "GENE_TS"))
    (unread,) = await _named(_finding("segmental", "loss"))
    assert unread["genes"].model_dump() == {
        "count": 3, "dosage_sensitive": [], "dosage_unread": 3, "dosage_releases": []
    }

    # The file was read and leaves out a gene dbNSFP's copy scores 3: no name beside a release without it.
    _install(monkeypatch, copied=("GENE_HI",))
    (left_out,) = await _named(_finding("segmental", "loss"))
    assert (left_out["genes"].dosage_sensitive, left_out["genes"].dosage_releases) == ([], [_RELEASE])


@pytest.mark.asyncio
async def test_an_aneuploidy_holds_its_bands_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _install(monkeypatch)

    (trisomy,) = await _named(_finding("chromosome", "gain"))

    assert (trisomy["cytoband"], trisomy["genes"], trisomy["known_cnv_regions"]) == ("7p22", None, None)
    assert [question[0] for question in asked] == ["bands"]


@pytest.mark.asyncio
async def test_an_assembly_that_cannot_answer_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, genes=None, regions=None)

    (loss,) = await _named(_finding("segmental", "loss"))

    assert (loss["genes"], loss["known_cnv_regions"]) == (None, None)
    assert await _named() == []
