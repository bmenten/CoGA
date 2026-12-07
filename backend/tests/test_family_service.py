"""The family's region of interest (``family_service``): what an ROI query resolves to.

A query that reads as a region (``chr7:117,480,000-117,670,000``, one position, the bounds
in either order) is stored as that region without a look-up; any other query is a gene,
looked up in the family's assembly with exact symbol matches first, then the largest span,
then the symbol; a gene the assembly lacks is refused (404). The assembly is the requested
project's, which must be one of the family's, or the family's one assembly, as the family's
context reads it (test_family_metadata_context.py): a family with none is refused (400). An
empty query clears the ROI. The ROI drives what a PGT family's lineage and QC read, so a
query never resolves to a guess. Sessions are faked.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.schemas import FamilyRegionOfInterestUpdate
from backend.app.services import family_service
from backend.app.services.roi_gene_lookup import roi_region
from backend.app.services.family_service import _build_family_roi_payload


class _FakeMappingsResult:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _FakeExecuteResult:
    def __init__(self, row):
        self._row = row

    def mappings(self):
        return _FakeMappingsResult(self._row)


class _RecordingSession:
    def __init__(self, row) -> None:
        self.row = row
        self.sql: str | None = None
        self.params = None

    async def execute(self, statement, params=None):
        self.sql = str(statement)
        self.params = params
        return _FakeExecuteResult(self.row)


@pytest.mark.asyncio
async def test_build_family_roi_payload_orders_gene_query_by_span_desc() -> None:
    session = _RecordingSession(
        {
            "hgnc_symbol": "BRCA1",
            "gene_id": "ENSG00000012048",
            "chr": "17",
            "start": 43_044_295,
            "end": 43_125_482,
        }
    )

    payload = await _build_family_roi_payload(
        session,
        assembly_id="assembly-uuid",
        query="BRCA1",
    )

    assert payload == {
        "query": "BRCA1",
        "label": "BRCA1",
        "source": "gene",
        "assembly_id": "assembly-uuid",
        "chr": "17",
        "start": 43_044_295,
        "end": 43_125_482,
    }
    assert session.sql is not None
    # Exact symbol matches rank first, then largest span, then symbol name.
    normalized_sql = " ".join(session.sql.split())
    assert "CASE WHEN" in normalized_sql
    assert '("end" - start) DESC, hgnc_symbol' in normalized_sql
    assert session.params == {"assembly_id": "assembly-uuid", "query": "BRCA1"}


@pytest.mark.parametrize(
    ("query", "region"),
    [
        ("chr7:117,480,000-117,670,000", ("7", 117_480_000, 117_670_000)),
        ("  7:117480000-117670000 ", ("7", 117_480_000, 117_670_000)),
        # The bounds in the other order are the same region.
        ("chrX:2000-1000", ("X", 1000, 2000)),
        # One position is a region of one base.
        ("CHR1:12345", ("1", 12_345, 12_345)),
    ],
)
def test_a_query_that_reads_as_a_region_is_that_region(query: str, region: tuple[str, int, int]) -> None:
    assert roi_region(query) == region


@pytest.mark.parametrize("query", ["CFTR", "chr7", "chr7:", "chr7:12-", "7:-5-10", "chr7:1.5-2"])
def test_a_query_that_is_no_region_is_left_to_the_gene_lookup(query: str) -> None:
    assert roi_region(query) is None


@pytest.mark.asyncio
async def test_a_region_is_stored_as_given_without_a_lookup() -> None:
    session = _RecordingSession(None)

    payload = await _build_family_roi_payload(session, assembly_id="assembly-uuid", query=" chr7:2,000-1,000 ")

    assert payload == {
        "query": "chr7:2,000-1,000",
        "label": "chr7:2,000-1,000",
        "source": "region",
        "assembly_id": "assembly-uuid",
        "chr": "7",
        "start": 1000,
        "end": 2000,
    }
    assert session.sql is None


@pytest.mark.asyncio
async def test_a_gene_the_assembly_lacks_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        await _build_family_roi_payload(_RecordingSession(None), assembly_id="assembly-uuid", query="NOTAGENE")

    assert (refused.value.status_code, refused.value.detail) == (
        404,
        "ROI gene or genomic location could not be resolved",
    )


def _context(assembly_id: str | None) -> Any:
    return type("Context", (), {"family_uuid": "family-uuid", "assembly_id": assembly_id})()


@pytest.mark.asyncio
async def test_the_roi_is_resolved_in_the_assembly_the_family_is_read_in(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Any] = []
    stored: list[Any] = []

    async def context(_session: Any, **kwargs: Any) -> Any:
        asked.append(kwargs["project_id"])
        return _context("assembly-38")

    async def resolve(_session: Any, *, assembly_id: str, query: str) -> dict[str, Any]:
        return {"assembly_id": assembly_id, "query": query}

    async def update_roi(_session: Any, *, family_identifier: str, roi: Any) -> None:
        stored.append((family_identifier, roi))

    async def family_record(*_args: Any, **_kwargs: Any) -> str:
        return "the family"

    monkeypatch.setattr(family_service, "build_family_metadata_context", context)
    monkeypatch.setattr(family_service, "resolve_roi", resolve)
    monkeypatch.setattr(family_service, "update_family_roi_record", update_roi)
    monkeypatch.setattr(family_service, "get_family_record", family_record)

    result = await family_service.update_family_roi_for_admin(
        object(),  # type: ignore[arg-type]
        "FAM1",
        FamilyRegionOfInterestUpdate(query=" CFTR ", project_id="project-1"),
        object(),  # type: ignore[arg-type]
    )

    assert result == "the family"
    # The project asked for is the one the family's context, and so its assembly, is read for.
    assert asked == ["project-1"]
    assert stored == [("FAM1", {"assembly_id": "assembly-38", "query": "CFTR"})]


@pytest.mark.asyncio
async def test_a_family_without_an_assembly_to_resolve_the_roi_in_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def context(*_args: Any, **_kwargs: Any) -> Any:
        return _context(None)

    async def no_lookup(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("nothing is resolved or stored without an assembly")

    monkeypatch.setattr(family_service, "build_family_metadata_context", context)
    monkeypatch.setattr(family_service, "resolve_roi", no_lookup)
    monkeypatch.setattr(family_service, "update_family_roi_record", no_lookup)

    with pytest.raises(HTTPException) as refused:
        await family_service.update_family_roi_for_admin(
            object(),  # type: ignore[arg-type]
            "FAM1",
            FamilyRegionOfInterestUpdate(query="CFTR"),
            object(),  # type: ignore[arg-type]
        )

    assert (refused.value.status_code, refused.value.detail) == (400, "Family does not define an assembly")


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [None, "", "   "])
async def test_an_empty_roi_query_clears_the_roi(monkeypatch: pytest.MonkeyPatch, query: str | None) -> None:
    stored: list[Any] = []

    async def context(*_args: Any, **_kwargs: Any) -> Any:
        return _context(None)

    async def update_roi(_session: Any, *, family_identifier: str, roi: Any) -> None:
        stored.append((family_identifier, roi))

    async def family_record(*_args: Any, **_kwargs: Any) -> str:
        return "the family"

    async def no_lookup(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("an empty query resolves nothing")

    monkeypatch.setattr(family_service, "build_family_metadata_context", context)
    monkeypatch.setattr(family_service, "update_family_roi_record", update_roi)
    monkeypatch.setattr(family_service, "get_family_record", family_record)
    monkeypatch.setattr(family_service, "resolve_roi", no_lookup)

    result = await family_service.update_family_roi_for_admin(
        object(),  # type: ignore[arg-type]
        "FAM1",
        FamilyRegionOfInterestUpdate(query=query),
        object(),  # type: ignore[arg-type]
    )

    assert result == "the family"
    assert stored == [("FAM1", None)]
