"""The SV gene filter keeps an SV by the panel rule: in the gene's locus or named by its annotation.

By the owner's decision, the structural-variant gene filter applies the rule of a gene panel
(``_StructuralPanelMatch``, ``_structural_panel_filter_condition``) to the genes its terms name:
an SV that overlaps one of the gene's loci in the assembly's gene reference, or whose annotation
names the gene's symbol, is kept. A term is resolved in the gene reference first (by symbol, by
transcript accession or by Ensembl gene ID), so a search by the gene's Ensembl ID or by one of its transcripts
finds what its symbol finds; and a former symbol is read as its gene (``gene_names``).

Here, on a synthetic gene ``GENEX`` and synthetic SVs: each term finds the SV in the locus whose
annotation names no gene, the SV beside the locus whose annotation names the gene and the SV
that is both, and not the SV elsewhere naming another gene, on the list, the ranked list and the
CSV export; the SQL holds the gene's symbol and loci whichever way it is typed; a name no gene
has finds the SV annotated with it alone; and the pages of a gene search add up to its total.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.tests._query_results import MappingRows
from backend.app.services.clickhouse_family_variants import (
    export_family_structural_variants,
    get_family_structural_variants_page,
)
from backend.app.services.clickhouse_family_panels import read_structural_gene_filter
from backend.app.services.clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._sv_fakes import serve_stored_sv_rows, stub_sv_postgres_lookups

_ENSEMBL_ID = "ENSG00000000001"
# The gene reference: GENEX on two transcripts, and another gene on chr3.
_GENE_ROWS = [
    {"chr": "1", "start": 1_000_000, "end": 1_100_000, "hgnc_symbol": "GENEX", "gene_id": "NM_000001.1", "ensembl": _ENSEMBL_ID},
    {"chr": "1", "start": 1_000_000, "end": 1_080_000, "hgnc_symbol": "GENEX", "gene_id": "NM_000002.1", "ensembl": _ENSEMBL_ID},
    {"chr": "3", "start": 6_900_000, "end": 7_200_000, "hgnc_symbol": "OTHER", "gene_id": "NM_000003.1", "ensembl": "ENSG00000000003"},
]


class _GeneReference:
    """Postgres's ``genes`` table as the gene lookup reads it: a row whose symbol or transcript
    accession is one of the terms, or whose Ensembl gene ID is one of the IDs."""

    async def execute(self, _statement: Any, params: dict[str, Any]) -> MappingRows:
        terms = set(params.get("terms", []))
        ids = set(params.get("ensembl_gene_ids", []))
        return MappingRows(
            [
                {**{key: row[key] for key in ("chr", "start", "end", "hgnc_symbol", "gene_id")}, "ensembl_gene_id": row["ensembl"]}
                for row in _GENE_ROWS
                if row["hgnc_symbol"].upper() in terms or row["gene_id"].upper() in terms or row["ensembl"] in ids
            ]
        )


def _sv(variant_id: str, chrom: str, start: int, end: int, genes: list[str]) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=start,
        end=end,
        sv_type="DEL",
        source="sniffles",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=start - end,
        filters=["PASS"],
        gene_symbols=genes,
        annotations=[{}],
        calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=None, read_support=None, filter="PASS")],
    )


_CALLSET = [
    # In GENEX's locus, its annotation naming no gene.
    _sv("sv-locus-only", "1", 1_050_000, 1_060_000, []),
    # 10 kb before the locus, its annotation naming GENEX (VEP's upstream gene).
    _sv("sv-name-only", "1", 985_000, 990_000, ["GENEX"]),
    # In the locus and naming the gene, in other capitals.
    _sv("sv-both", "1", 1_010_000, 1_020_000, ["genex"]),
    # Elsewhere, naming another gene.
    _sv("sv-unrelated", "3", 7_000_000, 7_100_000, ["OTHER"]),
]
_KEPT = {"sv-locus-only", "sv-name-only", "sv-both"}


def _family() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": "PROBAND"}],
        sample_uuid_to_name={"sample-proband": "PROBAND"},
        sample_name_to_uuid={"PROBAND": "sample-proband"},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


async def _page(gene: str, *, path: str = "list", page: int = 1, page_size: int = 100) -> tuple[int, set[str]]:
    query = StructuralVariantQueryFilters(page=page, page_size=page_size, gene=gene)
    if path == "export":
        export = await export_family_structural_variants(_GeneReference(), context=_family(), filters=query)  # type: ignore[arg-type]
        return len(export.rows), {str(row.id) for row in export.rows}
    result = await get_family_structural_variants_page(
        _GeneReference(),  # type: ignore[arg-type]
        context=_family(),
        page=page,
        page_size=page_size,
        filters=query,
        prioritize=path == "ranked",
    )
    return result.total, {str(variant.id) for variant in result.variants}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["list", "ranked", "export"])
@pytest.mark.parametrize("term", ["GENEX", "genex", _ENSEMBL_ID, "NM_000002.1"])
async def test_a_gene_term_keeps_the_svs_in_its_locus_or_named_by_its_annotation(
    monkeypatch: pytest.MonkeyPatch, term: str, path: str
) -> None:
    serve_gene_names(monkeypatch)
    serve_stored_sv_rows(monkeypatch, _CALLSET)
    stub_sv_postgres_lookups(monkeypatch)

    total, kept = await _page(term, path=path)

    assert kept == _KEPT
    assert total == len(_KEPT)


@pytest.mark.asyncio
@pytest.mark.parametrize("term", [_ENSEMBL_ID, "NM_000001.1"])
async def test_the_sql_holds_the_genes_symbol_and_loci_however_it_is_typed(
    monkeypatch: pytest.MonkeyPatch, term: str
) -> None:
    serve_gene_names(monkeypatch)
    sent = serve_stored_sv_rows(monkeypatch, _CALLSET)
    stub_sv_postgres_lookups(monkeypatch)

    await _page(term)

    query, params = next((query, params) for query, params in sent if "chrom ASC, start ASC, key ASC" in query)
    assert "arrayExists(gene -> lower(gene) IN %(sv_gene_gene_terms)s, e.gene_symbols)" in query
    assert set(params["sv_gene_gene_terms"]) == {"genex", term.lower()}
    # The two transcripts' loci, the shorter inside the longer: one region.
    assert (params["sv_gene_region_chromosomes"], params["sv_gene_region_starts"], params["sv_gene_region_ends"]) == (
        ["1"],
        [1_000_000],
        [1_100_000],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("loaded", [True, False], ids=["no gene's name", "names not loaded"])
async def test_a_name_no_gene_has_finds_only_the_sv_annotated_with_it(
    monkeypatch: pytest.MonkeyPatch, loaded: bool
) -> None:
    serve_gene_names(monkeypatch, unknown=["NOTAGENE"], loaded=loaded)
    serve_stored_sv_rows(monkeypatch, _CALLSET)
    stub_sv_postgres_lookups(monkeypatch)
    assert await _page("NOTAGENE") == (0, set())

    serve_stored_sv_rows(monkeypatch, [*_CALLSET, _sv("sv-named-so", "7", 100, 900, ["NOTAGENE"])])
    assert await _page("NOTAGENE") == (1, {"sv-named-so"})


@pytest.mark.asyncio
async def test_the_pages_of_a_gene_search_add_up_to_its_total(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)
    serve_stored_sv_rows(monkeypatch, _CALLSET)
    stub_sv_postgres_lookups(monkeypatch)

    first_total, first = await _page(_ENSEMBL_ID, page=1, page_size=2)
    second_total, second = await _page(_ENSEMBL_ID, page=2, page_size=2)

    assert first_total == second_total == len(_KEPT)
    assert len(first) == 2 and len(second) == 1
    assert first | second == _KEPT


@pytest.mark.asyncio
async def test_the_gene_filter_is_the_genes_symbols_and_loci(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)
    gene = await read_structural_gene_filter(_GeneReference(), gene_query=f"{_ENSEMBL_ID}, OTHER", assembly_id="assembly-uuid")  # type: ignore[arg-type]

    assert gene.notes == []
    assert gene.constraints == PanelFilterConstraints(
        genes=("GENEX", "OTHER", _ENSEMBL_ID),
        regions=(Region("1", 1_000_000, 1_100_000), Region("1", 1_000_000, 1_080_000), Region("3", 6_900_000, 7_200_000)),
    )


@pytest.mark.asyncio
async def test_a_former_name_reads_the_same_gene_and_says_which(monkeypatch: pytest.MonkeyPatch) -> None:
    # GENEX was OLDX: the gene reference and the annotations here write the present symbol, and an
    # SV annotated with the old one is kept by it too.
    old_name = _sv("sv-old-name", "7", 100, 900, ["OLDX"])
    serve_stored_sv_rows(monkeypatch, [*_CALLSET, old_name])
    stub_sv_postgres_lookups(monkeypatch)
    genex = {"former": ["OLDX"], "ensembl_gene_id": _ENSEMBL_ID}
    serve_gene_names(monkeypatch, {"OLDX": [named("GENEX", "former", **genex)], "GENEX": [named("GENEX", **genex)]})

    for typed, notes in {
        "OLDX": ["OLDX is a former name of GENEX: the search reads GENEX."],
        "GENEX": [],
    }.items():
        page = await get_family_structural_variants_page(
            _GeneReference(),  # type: ignore[arg-type]
            context=_family(),
            page=1,
            page_size=100,
            filters=StructuralVariantQueryFilters(page=1, page_size=100, gene=typed),
        )
        assert {variant.id for variant in page.variants} == {*_KEPT, "sv-old-name"}, typed
        assert [note.text for note in page.gene_name_notes] == notes


@pytest.mark.asyncio
async def test_a_gene_without_a_position_in_the_assembly_is_said_to_be_found_by_its_annotation_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serve_gene_names(monkeypatch, {"OLDY": [named("GENEY", "former", former=["OLDY"])]}, unknown=["FOO1"])
    gene = await read_structural_gene_filter(_GeneReference(), gene_query="OLDY GENEX FOO1", assembly_id="assembly-uuid")  # type: ignore[arg-type]

    assert set(gene.constraints.genes) == {"OLDY", "GENEY", "GENEX", "FOO1"}
    assert [(note.text, note.warning) for note in gene.notes] == [
        ("OLDY is a former name of GENEY: the search reads GENEY.", False),
        ("FOO1: no gene has this name, so it is searched as typed only.", True),
        ("No position in this assembly for GENEY: only an SV whose annotation names the gene is found.", True),
    ]
