"""HGNC's gene names in Postgres, and the searches that read a gene through them (REQ-DATA-020).

A file in HGNC's own layout is read by its parser and stored as the gene reference sync stores it;
then the family's small-variant and SV searches, the gene suggestions and the gene page are asked
for its genes, on real Postgres and ClickHouse. The variants were annotated by two VEP releases, one
from before the renaming: each name of a gene finds both. So does a panel, whichever symbol it was
saved with, and a region of interest is set by the present symbol alone.

Synthetic genes only. The names are of the whole instance, so the test takes its own out again.
Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.services.access_control import CurrentUser
from backend.tests.integration._datastores import (
    admin_account,
    fresh_assembly,
    fresh_family,
    fresh_species,
    gene_locus,
    proband_context,
    run_closing_stores,
    small_variant,
    write_small_variants,
)
from backend.tests.integration._gene_names import forget_gene_names, hgnc_set, store_gene_names

pytestmark = pytest.mark.integration

# By the columns of the file (``_gene_names``).
# SYNEW was SYOLD and is also called SYALIAS. SYTWO was the symbol of SYONE and is an alias of
# SYOTHER. SYPAIR is a present symbol and an alias of SYOTHER. SYGONE is withdrawn.
_HGNC_ROWS = (
    ("HGNC:900001", "SYNEW", "synthetic gene 1", "Approved", "SYALIAS", '"SYOLD|SYSHARED"', "ENSG00009000001"),
    ("HGNC:900002", "SYONE", "synthetic gene 2", "Approved", "", "SYTWO", "ENSG00009000002"),
    ("HGNC:900003", "SYOTHER", "synthetic gene 3", "Approved", "SYTWO|SYPAIR|SYSHARED", "", "ENSG00009000003"),
    ("HGNC:900004", "SYPAIR", "synthetic gene 4", "Approved", "", "", "ENSG00009000004"),
    ("HGNC:900005", "SYGONE", "synthetic gene 5", "Entry Withdrawn", "", "SYLOST", ""),
)


_VIEWER = CurrentUser(
    id="00000000-0000-4000-8000-0000000000b1",
    username="viewer",
    email="viewer@example.org",
    role="viewer",
    created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
)


def test_a_name_is_read_by_the_register_the_sync_stored() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.gene_names import loaded_gene_names, read_gene_names

    clone = f"SYCLONE{uuid4().hex[:8].upper()}.1"
    accession = f"NM_{uuid4().hex[:8].upper()}.2"

    async def _run() -> Any:
        async with get_postgres_sessionmaker()() as session:
            species = await fresh_species(session, f"gene-names {uuid4()}")
            assembly = await fresh_assembly(session, species, f"gene-names-{uuid4()}")
            await gene_locus(session, assembly, clone, "1", 1, 2)
            await session.execute(
                text(
                    'INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", strand, biotype, '
                    "description, source, extra) VALUES (CAST(:a AS uuid), :gid, :sym, '1', 1, 2, 1, "
                    "'protein_coding', 't', 't', '{}')"
                ),
                {"a": assembly, "gid": accession, "sym": clone},
            )
            await session.commit()

            async def read(*names: str, **options: Any) -> dict[str, Any]:
                return {
                    read.name: (read.state, [(gene.symbol, gene.kind) for gene in read.genes], [gene.symbol for gene in read.also])
                    for read in await read_gene_names(session, names, **options)
                }

            before = await read("SYOLD"), await loaded_gene_names(session)
            try:
                await store_gene_names(hgnc_set(_HGNC_ROWS))
                asked = ("syold", "SYNEW", "SYALIAS", "SYTWO", "SYPAIR", "SYSHARED", "SYLOST", "SYGONE", "ENSG00009000001", clone)
                read_as = await read(*asked, accession)
                terms = {read.name: read.search_terms for read in await read_gene_names(session, ["SYNEW", "SYTWO"])}
                with_accessions = await read(accession, accessions=True)
                loaded = dict(await loaded_gene_names(session) or {})

                # A file that could not be read leaves them; the next one read replaces them whole.
                await store_gene_names(replace(hgnc_set(_HGNC_ROWS), status="error", records_by_symbol={}))
                kept = await loaded_gene_names(session)
                await store_gene_names(hgnc_set(_HGNC_ROWS[1:4], label="2026-12-20"))
                after = await read("SYOLD", "SYONE"), dict(await loaded_gene_names(session) or {})
            finally:
                await forget_gene_names()
            return before, read_as, terms, with_accessions, loaded, kept, after

    before, read_as, terms, with_accessions, loaded, kept, after = run_closing_stores(_run, init_schema=True)
    assert before == ({"SYOLD": ("not_loaded", [], [])}, None)
    assert read_as == {
        "syold": ("read", [("SYNEW", "former")], []),
        "SYNEW": ("read", [("SYNEW", "current")], []),
        "SYALIAS": ("read", [("SYNEW", "alias")], []),
        "SYTWO": ("read", [("SYONE", "former"), ("SYOTHER", "alias")], []),
        # A present symbol means its own gene.
        "SYPAIR": ("read", [("SYPAIR", "current")], ["SYOTHER"]),
        "SYSHARED": ("read", [("SYNEW", "former"), ("SYOTHER", "alias")], []),
        # A withdrawn entry names no gene.
        "SYLOST": ("unknown", [], []),
        "SYGONE": ("unknown", [], []),
        # An Ensembl gene ID is looked up as it is, and so is a clone's symbol of the gene reference.
        "ENSG00009000001": ("as_written", [], []),
        clone: ("as_written", [], []),
        accession: ("unknown", [], []),
    }
    assert with_accessions == {accession: ("as_written", [], [])}
    # A former symbol another gene has as a name too (SYSHARED, SYTWO) is no name to search a gene by.
    assert terms == {
        "SYNEW": ["SYNEW", "SYOLD", "ENSG00009000001"],
        "SYTWO": ["SYTWO", "SYONE", "ENSG00009000002", "SYOTHER", "ENSG00009000003"],
    }
    assert (loaded["release_version"], loaded["source_sha256"], loaded["genes"]) == (
        "2026-12-01", "checksum of 2026-12-01", 4,
    )
    assert kept is not None and kept["release_version"] == "2026-12-01"
    assert after[0] == {"SYOLD": ("unknown", [], []), "SYONE": ("read", [("SYONE", "current")], [])}
    assert (after[1]["release_version"], after[1]["genes"]) == ("2026-12-20", 3)


def _annotated(variant_id: str, gene: str, **annotation: Any) -> Any:
    return small_variant(
        variant_id,
        [{"gene": gene, "transcript_id": "ENST00000000001", "impact": "HIGH", "consequence": "stop_gained", **annotation}],
    )


def _sv(variant_id: str, chrom: str, start: int, end: int, genes: list[str]) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return StructuralVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=start, end=end, sv_type="DEL",
        source="hificnv", remote_chr=None, remote_start=None, remote_end=None, sv_len=end - start,
        filters=["PASS"], gene_symbols=genes, annotations=[{}],
        calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=50.0, read_support=None, filter="PASS")],
    )


def test_each_name_of_a_gene_finds_what_was_annotated_with_any_of_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import gene_metadata_service
    from backend.app.services.clickhouse_family_variants import (
        get_family_small_variants_page,
        get_family_structural_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.gene_info_jobs_pg import HumanGeneContext

    project = str(uuid4())

    async def _run() -> Any:
        async with get_postgres_sessionmaker()() as session:
            family_uuid = await fresh_family(session, "gene-names")
            species = await fresh_species(session, f"gene-search {uuid4()}")
            assembly = await fresh_assembly(session, species, f"gene-search-{uuid4()}")
            # The gene reference holds SYNEW under its former symbol, as an older GENCODE does.
            await gene_locus(session, assembly, "SYOLD", "1", 900_000, 1_100_000, ensembl_gene_id="ENSG00009000001")
            await gene_locus(session, assembly, "SYONE", "2", 900_000, 1_100_000, ensembl_gene_id="ENSG00009000002")
            await session.commit()
            context = proband_context(family_uuid, "GENE-NAMES", project, assembly_id=assembly)

            async def human(_session: Any) -> HumanGeneContext:
                return HumanGeneContext(
                    species={"id": species, "name": "Homo sapiens"}, assemblies=[{"id": assembly, "assembly_name": "GRCh38"}]
                )

            monkeypatch.setattr(gene_metadata_service, "_get_human_context", human)

            async def small(**filters: Any) -> tuple[set[str], list[str]]:
                page = await get_family_small_variants_page(session, context=context, page=1, page_size=50, **filters)
                return {str(variant.id) for variant in page.variants}, [note.text for note in page.gene_name_notes]

            async def svs(gene: str) -> tuple[set[str], list[str]]:
                page = await get_family_structural_variants_page(
                    session, context=context, page=1, page_size=50,
                    filters=StructuralVariantQueryFilters(page=1, page_size=50, gene=gene),
                )
                return {str(variant.id) for variant in page.variants}, [note.text for note in page.gene_name_notes]

            try:
                await store_gene_names(hgnc_set(_HGNC_ROWS))
                await ensure_clickhouse_variant_tables("GRCh38")
                await write_small_variants(
                    "GRCh38", family_uuid, [project],
                    [
                        _annotated("1-1000001-A-G", "SYOLD"),
                        _annotated("1-1000002-A-G", "SYNEW"),
                        _annotated("1-1000003-A-G", "", gene_id="ENSG00009000001"),
                        _annotated("2-1000001-A-G", "SYONE"),
                        _annotated("3-1000001-A-G", "SYOTHER"),
                    ],
                )
                await insert_structural_variant_records(
                    "GRCh38", family_uuid, [project],
                    [
                        _sv("sv-over-the-gene", "1", 1_000_000, 1_010_000, []),
                        _sv("sv-named-old", "7", 1_000, 9_000, ["SYOLD"]),
                        _sv("sv-named-new", "7", 11_000, 19_000, ["SYNEW"]),
                        _sv("sv-elsewhere", "7", 21_000, 29_000, ["SYOTHER"]),
                    ],
                )
                found = {name: await small(gene=name) for name in ("SYOLD", "SYNEW", "syalias", "SYTWO", "SYNONE")}
                left_out = {name: await small(exclude_gene=name) for name in ("SYOLD", "SYTWO")}
                sv_found = {name: await svs(name) for name in ("SYOLD", "SYNEW", "SYALIAS", "SYNONE")}
                suggested = {
                    query: [
                        (gene.symbol, gene.matched_name, gene.matched_kind, gene.start)
                        for gene in await gene_metadata_service.search_genes(session, query=query)
                    ]
                    for query in ("SYOLD", "syne", "SYTWO", "SYO", "SYNONE")
                }
                opened = await gene_metadata_service.build_gene_profile(
                    session, symbol="SYALIAS", assembly_id=None, family_id=None, project_id=None, user=_VIEWER
                )
            finally:
                await forget_gene_names()
                await delete_family_small_variants("GRCh38", family_uuid)
                await delete_family_structural_variants("GRCh38", family_uuid)
            unchecked = await small(gene="SYNEW")
            return found, left_out, sv_found, suggested, opened, unchecked

    found, left_out, sv_found, suggested, opened, unchecked = run_closing_stores(_run, init_schema=True)
    of_the_gene = {"1-1000001-A-G", "1-1000002-A-G", "1-1000003-A-G"}
    # The older name finds what the newer annotation writes, and the present symbol the older one.
    assert found == {
        "SYOLD": (of_the_gene, ["SYOLD is a former name of SYNEW: the search reads SYNEW."]),
        "SYNEW": (of_the_gene, []),
        "syalias": (of_the_gene, ["syalias is another name of SYNEW: the search reads SYNEW."]),
        "SYTWO": (
            {"2-1000001-A-G", "3-1000001-A-G"},
            [
                "SYTWO is a former name of SYONE and another name of SYOTHER: the search reads both. "
                "Type one of them to read it alone."
            ],
        ),
        "SYNONE": (set(), ["SYNONE: no gene has this name, so it is searched as typed only."]),
    }
    assert left_out["SYOLD"] == (
        {"2-1000001-A-G", "3-1000001-A-G"}, ["SYOLD is a former name of SYNEW: the search leaves out SYNEW."]
    )
    assert left_out["SYTWO"][0] == {*of_the_gene, "2-1000001-A-G", "3-1000001-A-G"}
    svs_of_the_gene = {"sv-over-the-gene", "sv-named-old", "sv-named-new"}
    assert {name: kept for name, (kept, _notes) in sv_found.items()} == {
        "SYOLD": svs_of_the_gene, "SYNEW": svs_of_the_gene, "SYALIAS": svs_of_the_gene, "SYNONE": set(),
    }
    # The gene named exactly so first; one found by another name says which, by its present symbol,
    # though the gene reference holds its former one; a gene without a position in a loaded
    # assembly (SYOTHER) is no suggestion.
    assert suggested == {
        "SYOLD": [("SYNEW", "SYOLD", "former", 900_000)],
        "syne": [("SYNEW", None, None, 900_000)],
        "SYTWO": [("SYONE", "SYTWO", "former", 900_000)],
        "SYO": [("SYONE", None, None, 900_000), ("SYNEW", "SYOLD", "former", 900_000)],
        "SYNONE": [],
    }
    assert (opened.symbol, opened.start) == ("SYNEW", 900_000)
    assert opened.name_note.text == "SYALIAS is another name of SYNEW."
    # Without the names: as typed, and said to be unchecked, never "no gene has this name".
    assert unchecked == (
        set(),
        ["The gene names are not loaded, so a former name could not be checked. Searched as typed: SYNEW."],
    )


def test_a_panel_finds_a_renamed_gene_and_a_region_of_interest_needs_its_present_symbol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import GenePanelCreate
    from backend.app.services import gene_metadata_service
    from backend.app.services.clickhouse_family_variants import (
        get_family_small_variants_page,
        get_family_structural_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.family_indication_editor import resolve_indication_roi
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.gene_info_jobs_pg import HumanGeneContext
    from backend.app.services.panel_catalog import get_panel_or_404, panels_by_gene
    from backend.app.services.panel_metadata_service import create_panel_data, delete_panel_data

    project, tag = str(uuid4()), uuid4().hex[:8]

    async def _run() -> Any:
        async with get_postgres_sessionmaker()() as session:
            admin = await admin_account(session, f"gene-names-{tag}")
            family_uuid = await fresh_family(session, "gene-names-panel")
            species = await fresh_species(session, f"gene-panel {uuid4()}")
            assembly = await fresh_assembly(session, species, f"gene-panel-{uuid4()}")
            await gene_locus(session, assembly, "SYOLD", "1", 900_000, 1_100_000, ensembl_gene_id="ENSG00009000001")
            # SYPAIR as this older reference has it: the gene that is now SYOTHER.
            await gene_locus(session, assembly, "SYPAIR", "3", 900_000, 1_100_000, ensembl_gene_id="ENSG00009000003")
            await session.commit()
            context = proband_context(family_uuid, "GENE-NAMES-PANEL", project, assembly_id=assembly)

            async def human(_session: Any) -> HumanGeneContext:
                return HumanGeneContext(
                    species={"id": species, "name": "Homo sapiens"}, assemblies=[{"id": assembly, "assembly_name": "GRCh38"}]
                )

            monkeypatch.setattr(gene_metadata_service, "_get_human_context", human)

            async def saved(name: str, *genes: str) -> Any:
                panel = GenePanelCreate(name=f"{name} {tag}", genes=list(genes))
                return (await create_panel_data(session, panel, admin)).panel

            async def found(panel_id: str) -> tuple[set[str], set[str]]:
                small = await get_family_small_variants_page(
                    session, context=context, page=1, page_size=50, panel_id=panel_id
                )
                svs = await get_family_structural_variants_page(
                    session, context=context, page=1, page_size=50,
                    filters=StructuralVariantQueryFilters(page=1, page_size=50, panel_id=panel_id),
                )
                return {str(variant.id) for variant in small.variants}, {str(variant.id) for variant in svs.variants}

            panels: dict[str, Any] = {}
            try:
                await ensure_clickhouse_variant_tables("GRCh38")
                # None lies at the gene's locus: each is found by the name it is annotated with.
                await write_small_variants(
                    "GRCh38", family_uuid, [project],
                    [
                        _annotated("7-1000001-A-G", "SYOLD"),
                        _annotated("7-1000002-A-G", "SYNEW"),
                        _annotated("7-1000003-A-G", "SYOTHER"),
                    ],
                )
                await insert_structural_variant_records(
                    "GRCh38", family_uuid, [project],
                    [
                        _sv("sv-named-old", "7", 1_000, 9_000, ["SYOLD"]),
                        _sv("sv-named-new", "7", 11_000, 19_000, ["SYNEW"]),
                        _sv("sv-elsewhere", "7", 21_000, 29_000, ["SYOTHER"]),
                    ],
                )
                panels["before"] = await saved("before", "SYOLD")
                before = await found(panels["before"].id)
                await store_gene_names(hgnc_set(_HGNC_ROWS))
                panels["present"] = await saved("present", "SYNEW")
                panels["alias"] = await saved("alias", "SYALIAS")
                after = {name: await found(panel.id) for name, panel in panels.items()}
                with pytest.raises(HTTPException) as several:
                    await saved("several", "SYTWO")
                await session.rollback()
                # The panel saved before the renaming is still the one that was saved.
                kept = (await get_panel_or_404(session, panels["before"].id)).genes
                opened = await gene_metadata_service.build_gene_profile(
                    session, symbol="SYNEW", assembly_id=None, family_id=None, project_id=None, user=_VIEWER
                )
                roi = await resolve_indication_roi(session, assembly_id=assembly, query="SYNEW")
                with pytest.raises(HTTPException) as former:
                    await resolve_indication_roi(session, assembly_id=assembly, query="SYOLD")
                with pytest.raises(HTTPException) as another_gene:
                    await resolve_indication_roi(session, assembly_id=assembly, query="SYPAIR")
                in_panels = (await panels_by_gene(session, ["SYOLD", "SYNEW", "SYOTHER"])).panels_by_gene
            finally:
                await forget_gene_names()
                for panel in panels.values():
                    await delete_panel_data(session, panel.id, admin)
                await delete_family_small_variants("GRCh38", family_uuid)
                await delete_family_structural_variants("GRCh38", family_uuid)
            located = [(region.gene, region.start) for region in panels["alias"].regions if region.assembly_id == assembly]
            return (
                panels, before, after, several.value, kept, opened, roi, former.value, another_gene.value, in_panels,
                located,
            )

    panels, before, after, several, kept, opened, roi, former, another_gene, in_panels, located = run_closing_stores(
        _run, init_schema=True
    )
    # Without the names, by the symbol the panel holds alone.
    assert before == ({"7-1000001-A-G"}, {"sv-named-old"})
    both = ({"7-1000001-A-G", "7-1000002-A-G"}, {"sv-named-old", "sv-named-new"})
    assert after == {"before": both, "present": both, "alias": both}
    assert kept == ["SYOLD"] and panels["alias"].genes == ["SYNEW"]
    # The older gene reference gives the present symbol its coordinates.
    assert located == [("SYNEW", 900_000)]
    assert (several.status_code, several.detail) == (
        400, "SYTWO is a former name of SYONE and another name of SYOTHER: enter the one meant."
    )
    assert {panel.name for panel in opened.panels} == {panel.name for panel in panels.values()}
    assert (roi["label"], roi["start"], roi["end"]) == ("SYNEW", 900_000, 1_100_000)
    # The reference's SYPAIR is another gene than the one HGNC calls so now: its region is not taken.
    assert (another_gene.status_code, "no gene of the assembly has that name" in another_gene.detail) == (404, True)
    # The panels a gene is in, whichever of its symbols the panel and the gene track hold.
    of_the_gene = [f"alias {tag}", f"before {tag}", f"present {tag}"]
    assert in_panels == {"SYOLD": of_the_gene, "SYNEW": of_the_gene}
    assert (former.status_code, former.detail) == (
        404, "The region of interest SYOLD was not found: SYOLD is a former name of SYNEW: enter SYNEW."
    )
