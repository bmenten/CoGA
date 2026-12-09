import random

import pytest

from backend.tests._query_results import MappingRows
from backend.app.services import structural_variant_upload as svu
from backend.app.services.variant_upload_files import _text_lines


class _RecordingSession:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, object]] = []

    async def execute(self, statement, params=None):
        self.calls.append((str(statement), params))
        return MappingRows(self.rows)


def test_gene_symbols_for_window_returns_distinct_sorted_overlaps() -> None:
    genes = {
        "1": [(100, 200, "B"), (150, 300, "A"), (400, 500, "C"), (100, 200, "A")],
    }
    # Overlaps B, A, A -> distinct + sorted.
    assert svu._gene_symbols_for_window(genes, chrom="1", start=180, end=250) == ["A", "B"]
    # Half-open: a gene ending exactly at the window start does not overlap.
    assert svu._gene_symbols_for_window(genes, chrom="1", start=200, end=250) == ["A"]
    # Unknown chromosome -> no symbols.
    assert svu._gene_symbols_for_window(genes, chrom="9", start=0, end=10) == []


@pytest.mark.asyncio
async def test_fetch_genes_for_chroms_issues_one_query_grouped_by_chrom() -> None:
    # A gene without a symbol names nothing a variant could be listed under: left out.
    rows = [("1", 100, 200, "A"), ("1", 150, 300, "B"), ("2", 50, 80, "C"), ("2", 90, 95, None), ("2", 96, 99, "")]
    session = _RecordingSession(rows)

    by_chrom = await svu._fetch_genes_for_chroms(
        session, assembly_id="a-uuid", chroms=["1", "2"]
    )

    assert len(session.calls) == 1
    sql = session.calls[0][0]
    assert "FROM genes" in sql and "hgnc_symbol" in sql
    assert by_chrom["1"] == [(100, 200, "A"), (150, 300, "B")]
    assert by_chrom["2"] == [(50, 80, "C")]


@pytest.mark.asyncio
async def test_fetch_genes_for_chroms_skips_query_for_empty_inputs() -> None:
    session = _RecordingSession([])
    assert await svu._fetch_genes_for_chroms(session, assembly_id=None, chroms=["1"]) == {}
    assert await svu._fetch_genes_for_chroms(session, assembly_id="a", chroms=[]) == {}
    assert session.calls == []


def test_gene_index_matches_the_linear_scan_on_random_genes_and_windows() -> None:
    rng = random.Random(20261207)
    for _ in range(50):
        # A few very long genes among short ones: a gene that starts far before a window
        # and ends inside it must not be missed.
        genes = [
            (start, start + rng.choice([1, 50, 400, 5_000, 60_000]), f"G{rng.randrange(40)}")
            for start in (rng.randrange(0, 100_000) for _ in range(rng.randrange(0, 120)))
        ]
        index = svu._GeneIndex(genes)
        for _ in range(100):
            start = rng.randrange(0, 110_000)
            end = start + rng.choice([0, 1, 10, 1_000, 50_000])
            expected = svu._gene_symbols_for_window({"1": genes}, chrom="1", start=start, end=end)
            assert index.symbols_overlapping(start, end) == expected


def test_gene_index_without_genes_finds_nothing() -> None:
    assert svu._GeneIndex(()).symbols_overlapping(0, 100) == []


def test_text_lines_match_splitlines() -> None:
    for text in ["", "a", "a\n", "a\nb", "a\r\nb\r\n", "a\rb\n\nc"]:
        assert list(_text_lines(text)) == text.splitlines()
