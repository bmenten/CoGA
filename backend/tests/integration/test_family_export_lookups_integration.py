"""The family CSV exports past 32,767 rows, on real Postgres and ClickHouse.

A family export reads up to 50,001 rows, its 50,000-row cap and one more to know whether more
matched, and looks each row up in Postgres: its review, its gene's constraint metrics
and the structural variants on its genes (the SV second-hit badge). asyncpg refuses a
statement with more than 32,767 parameters, so the lookups bind their ids as one text[]
parameter, not one parameter per id: an export of more than about 32,766 rows would
otherwise answer 500, and its truncation signal never fire.

On real Postgres, each lookup is run with 50,001 ids and finds exactly the rows seeded for
them, one of them past the 32,767th id and none for an id it was not given. An empty id list
reads no rows, never an expanding IN over no ids, which Postgres refuses (text = integer).

On real ClickHouse and Postgres, one family holds 50,001 small variants and 50,001 SVs, and
both are exported through their routes: each file holds the first 50,000 rows, is named
...-TRUNCATED-first-50000.csv and says so in its X-CoGA-Export-* headers, and its rows carry
their reviews, the row past the 32,767th too. The small variants exported carry their gene
constraint and their SV second hit as well.

The family context is built by hand (one sample); the family, its reviews, the gene
constraint rows and the SV gene index are real Postgres rows, the variants real ClickHouse
rows (the family's rows are deleted afterwards). Synthetic data only. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import csv
import io
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.tests._second_hit_fakes import in_gene, indexed_sv, sv_call
from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SAMPLE = "PROBAND"
# What an export reads: its 50,000-row cap and one row more.
_EXPORT_READ = 50_001
_EXPORT_CAP = 50_000
# A row past the 32,767 parameters asyncpg sends in one statement.
_PAST_THE_LIMIT = 40_000
# The rows the reviews are seeded for: the first, one past the limit, and the one row the
# export reads past its cap.
_REVIEWED = (0, _PAST_THE_LIMIT, _EXPORT_CAP)
# Positions no other real-engine test writes, so no shared variant row is touched.
_FIRST_POS = 50_000_001


def _small_variant_id(index: int) -> str:
    return f"13-{_FIRST_POS + index}-A-G"


def _sv_id(index: int) -> str:
    return f"data3_DEL_13_{_FIRST_POS + 10 * index}"


def _gene(index: int) -> str:
    return f"DATA3G{index:05d}"


def _gene_id(index: int) -> str:
    return f"ENSGDATA3{index:05d}"


async def _seed_postgres(session_factory) -> dict[str, str]:
    """A family with the reviews of ``_REVIEWED`` (small variants and SVs) and of one
    variant no lookup asks for, and an assembly whose gene_info holds the constraint (pLI)
    of the genes of rows 0 and ``_PAST_THE_LIMIT`` (found by symbol), of row 1's gene under
    another symbol (found by its gene id only) and of one gene no lookup asks for."""
    from sqlalchemy import text

    tag = uuid4().hex[:12]
    async with session_factory() as session:
        species = await fresh_species(session, f"family-export {tag}")
        assembly = await fresh_assembly(session, species, f"FAMILYEXPORT{tag}")
        label = f"family-export-{tag}"
        family = (
            await session.execute(
                text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                {"f": label},
            )
        ).scalar_one()
        # A small variant's review names its alleles too, here as its ID does.
        for table, variant_ids, alleles, named in (
            ("small_variant_reviews", [_small_variant_id(i) for i in _REVIEWED] + ["13-1-A-G"], "alleles, ", ":v, "),
            ("structural_variant_reviews", [_sv_id(i) for i in _REVIEWED] + ["data3_DEL_13_1"], "", ""),
        ):
            for variant_id in variant_ids:
                await session.execute(
                    text(
                        f"INSERT INTO {table} (family_id, analysis, variant_id, {alleles}classification, tags, "
                        f"tag_metadata, updated_by) VALUES (CAST(:f AS uuid), '', :v, {named}'VUS - class 3', CAST(:t AS jsonb), "
                        "CAST(:m AS jsonb), 'reviewer')"
                    ),
                    {
                        "f": family,
                        "v": variant_id,
                        "t": json.dumps(["report"]),
                        # As every save records it, per tag it writes.
                        "m": json.dumps({"report": {"updated_by": "reviewer", "updated_at": "2026-01-01T00:00:00+00:00"}}),
                    },
                )
        for symbol, gene_id, pli in (
            (_gene(0), None, 0.11),
            ("DATA3RENAMED", _gene_id(1), 0.22),
            (_gene(_PAST_THE_LIMIT), None, 0.97),
            ("DATA3UNASKED", "ENSGDATA3UNASKED", 0.5),
        ):
            await session.execute(
                text(
                    "INSERT INTO gene_info (assembly_id, hgnc_symbol, gene_id, extra) "
                    "VALUES (CAST(:a AS uuid), :s, :g, CAST(:e AS jsonb))"
                ),
                {"a": assembly, "s": symbol, "g": gene_id, "e": json.dumps({"pLI": pli})},
            )
        # The gene of the small variant past the limit has its one exon under the first SV: its second hit.
        await session.execute(
            text(
                "INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, \"end\", exons, strand, biotype, "
                "description, source, extra) VALUES (CAST(:a AS uuid), :id, :s, '13', :start, :end, "
                "CAST(:exons AS jsonb), 1, 'protein_coding', '', 'test', CAST('{\"gene_type\": \"protein_coding\"}' AS jsonb))"
            ),
            {
                "a": assembly, "id": f"TX{tag}", "s": _gene(_PAST_THE_LIMIT), "start": _FIRST_POS, "end": _FIRST_POS + 5,
                "exons": json.dumps([{"name": "exon1", "start": _FIRST_POS, "end": _FIRST_POS + 5}]),
            },
        )
        await session.commit()
    return {"family": family, "label": label, "assembly": assembly}


def test_the_lookups_take_more_ids_than_a_statement_has_parameters() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker, init_postgres_schema
    from backend.app.services.clickhouse_family_annotations import _fetch_gene_constraint_metric_map
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.small_variant_review_pg import get_small_variant_review_map
    from backend.app.services.structural_variant_review_pg import get_structural_variant_review_map
    from backend.app.services.sv_gene_index_service import GeneSv, read_gene_svs, store_sv_gene_index

    small_ids = [_small_variant_id(i) for i in range(_EXPORT_READ)]
    sv_ids = [_sv_id(i) for i in range(_EXPORT_READ)]
    genes = [_gene(i) for i in range(_EXPORT_READ)]
    # Each row with its gene's symbol and id: two lists of 50,001.
    variants = [
        SimpleNamespace(id=small_ids[i], gene=genes[i], gene_id=_gene_id(i)) for i in range(_EXPORT_READ)
    ]

    async def _scenario() -> None:
        await init_postgres_schema()
        session_factory = get_postgres_sessionmaker()
        seeded = await _seed_postgres(session_factory)
        family = seeded["family"]
        async with session_factory() as session:
            # The SV gene index of the second-hit badge, as the page builds it.
            deletion = GeneSv(sv=indexed_sv("DEL", 1_000, 2_000, sv_call(_SAMPLE)), overlap=in_gene(2))
            await store_sv_gene_index(
                session,
                family_uuid=family,
                genes={_gene(_PAST_THE_LIMIT): [deletion], "DATA3UNASKED": [deletion]},
                sv_data_version="1:1",
                gene_reference="0",
            )

        async with session_factory() as session:
            # A family that holds no analysis: its reviews are read under none.
            reviews = await get_small_variant_review_map(
                session, family_uuid=family, variant_ids=small_ids, scope=AnalysisScope()
            )
            sv_reviews = await get_structural_variant_review_map(
                session, family_uuid=family, variant_ids=sv_ids, scope=AnalysisScope()
            )
            metrics = await _fetch_gene_constraint_metric_map(session, variants, assembly_id=seeded["assembly"])
            second_hits = await read_gene_svs(session, family_uuid=family, genes=set(genes))

        # Exactly the rows seeded for the ids asked for, one past the 32,767th among them.
        assert sorted(reviews) == sorted(small_ids[i] for i in _REVIEWED)
        assert all(review.tags == ["report"] for review in reviews.values())
        assert sorted(sv_reviews) == sorted(sv_ids[i] for i in _REVIEWED)
        assert all(review.classification == "VUS - class 3" for review in sv_reviews.values())
        # Found by symbol, or by gene id where the symbol differs (row 1).
        assert metrics == {
            small_ids[0]: {"gene_pli": 0.11, "gene_missense_z": None},
            small_ids[1]: {"gene_pli": 0.22, "gene_missense_z": None},
            small_ids[_PAST_THE_LIMIT]: {"gene_pli": 0.97, "gene_missense_z": None},
        }
        assert second_hits == {_gene(_PAST_THE_LIMIT): [deletion]}

    run_closing_stores(_scenario)


def test_no_ids_read_no_rows() -> None:
    # The array parameter is typed in the SQL, so an empty list is an empty text[]. An
    # expanding IN over no ids rendered IN (SELECT CAST(NULL AS INTEGER) WHERE 1!=1), which
    # Postgres refuses on the text column (text = integer). The review map never sends an
    # empty list (it answers {} first); the lookup under it takes one as well.
    from backend.app.core.postgres import get_postgres_sessionmaker, init_postgres_schema
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.small_variant_review_repository import _fetch_review_rows_for_variants

    async def _scenario() -> None:
        await init_postgres_schema()
        session_factory = get_postgres_sessionmaker()
        seeded = await _seed_postgres(session_factory)
        async with session_factory() as session:
            # Read for an analysis, so the scope's text[] of the family's analyses is bound too.
            rows = await _fetch_review_rows_for_variants(
                session,
                family_uuid=seeded["family"],
                variant_ids=[],
                scope=AnalysisScope(analysis="long_read_wgs", held=frozenset({"long_read_wgs"})),
            )
        assert rows == []

    run_closing_stores(_scenario)


def _small_record(index: int):
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    pos = _FIRST_POS + index
    return SmallVariantRecord(
        variant_key=None,
        variant_id=_small_variant_id(index),
        chr="13",
        start=pos,
        end=pos,
        ref="A",
        alt="G",
        source="test",
        rsid=None,
        filters=["PASS"],
        gene_symbols=[_gene(index)],
        annotations=[],
        calls=[SmallVariantCall(sample=_SAMPLE, gt="0/1", gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None)],
        qual=100.0,
    )


def _sv_record(index: int):
    from backend.app.services.clickhouse_variant_records import (
        StructuralVariantCall,
        StructuralVariantRecord,
    )

    start = _FIRST_POS + 10 * index
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=_sv_id(index),
        chr="13",
        start=start,
        end=start + 5,
        sv_type="DEL",
        source="test",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-5,
        filters=["PASS"],
        gene_symbols=[],
        annotations=[],
        calls=[StructuralVariantCall(sample=_SAMPLE, gt="0/1", qual=60.0, read_support=12, filter="PASS")],
    )


def _context(family_uuid: str, family_id: str, project: str, assembly_id: str):
    """The family's context; its gene constraint is read from the gene profiles of
    ``assembly_id``, the assembly ``_seed_postgres`` made."""
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=family_id,
        project_ids=[project],
        sample_rows=[{"sample_id": _SAMPLE}],
        sample_uuid_to_name={_SAMPLE: _SAMPLE},
        sample_name_to_uuid={_SAMPLE: _SAMPLE},
        affected_sample_names=[_SAMPLE],
        assembly_id=assembly_id,
        assembly_name=_ASSEMBLY,
    )


async def _csv_rows(response) -> list[dict[str, str]]:
    chunks = [chunk async for chunk in response.body_iterator]
    body = "".join(chunk if isinstance(chunk, str) else chunk.decode() for chunk in chunks)
    return list(csv.DictReader(io.StringIO(body)))


def _capture(monkeypatch, route, name: str) -> dict:
    """Have ``route`` call its real export service, keeping what the service returned."""
    seen: dict = {}
    real = getattr(route, name)

    async def _export(*args, **kwargs):
        seen["export"] = await real(*args, **kwargs)
        return seen["export"]

    monkeypatch.setattr(route, name, _export)
    return seen


def _assert_cut_at_the_cap(response, stem: str) -> None:
    assert response.headers["x-coga-export-truncated"] == "true"
    assert response.headers["x-coga-export-truncated-reason"] == "row-limit"
    assert response.headers["x-coga-export-rows"] == str(_EXPORT_CAP)
    assert response.headers["x-coga-export-limit"] == str(_EXPORT_CAP)
    assert response.headers["content-disposition"] == (
        f'attachment; filename="{stem}-TRUNCATED-first-{_EXPORT_CAP}.csv"'
    )


def test_a_family_export_past_its_cap_is_cut_at_the_cap_and_says_so(monkeypatch) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker, init_postgres_schema
    from backend.app.routers import families_small_variants as small_route
    from backend.app.routers import families_structural_variants as sv_route
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        delete_family_structural_variants,
        insert_small_variant_records,
        insert_structural_variant_records,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters

    async def _scenario() -> None:
        await init_postgres_schema()
        session_factory = get_postgres_sessionmaker()
        seeded = await _seed_postgres(session_factory)
        family, label, project = seeded["family"], seeded["label"], str(uuid4())
        context = _context(family, label, project, seeded["assembly"])

        async def _family_context(*_args, **_kwargs):
            return context

        monkeypatch.setattr(small_route, "build_family_metadata_context", _family_context)
        monkeypatch.setattr(sv_route, "build_family_metadata_context", _family_context)
        small_seen = _capture(monkeypatch, small_route, "export_family_small_variants")
        sv_seen = _capture(monkeypatch, sv_route, "export_family_structural_variants")
        try:
            await insert_small_variant_records(
                _ASSEMBLY, family, [project], [_small_record(i) for i in range(_EXPORT_READ)]
            )
            await insert_structural_variant_records(
                _ASSEMBLY, family, [project], [_sv_record(i) for i in range(_EXPORT_READ)]
            )

            async with session_factory() as session:
                small = await small_route.export_family_small_variants_csv(
                    label, filters={}, sort=None, session=session, user=None
                )
                small_rows = await _csv_rows(small)
            async with session_factory() as session:
                svs = await sv_route.export_family_structural_variants_csv(
                    label,
                    filters=StructuralVariantQueryFilters(page=1, page_size=0),
                    sort=None,
                    session=session,
                    user=None,
                )
                sv_rows = await _csv_rows(svs)
        finally:
            await delete_family_small_variants(_ASSEMBLY, family)
            await delete_family_structural_variants(_ASSEMBLY, family)

        # The small-variant file: the first 50,000 rows, cut at the cap and named so.
        _assert_cut_at_the_cap(small, f"family-{label}-small-variants")
        assert [int(row["Start"]) for row in small_rows] == [_FIRST_POS + i for i in range(_EXPORT_CAP)]
        tagged = [i for i, row in enumerate(small_rows) if row["Tags"] == "report"]
        assert tagged == [0, _PAST_THE_LIMIT]
        assert small_rows[_PAST_THE_LIMIT]["Classification"] == "VUS - class 3"
        assert small_rows[_PAST_THE_LIMIT]["Classification text"] == "VUS - class 3"
        # Each row read was looked up: the gene constraint and the SV second hit reach the
        # row past the limit too (a failed second-hit lookup is only logged: no badge).
        rows = small_seen["export"].rows
        assert (rows[0].gene_pli, rows[_PAST_THE_LIMIT].gene_pli) == (0.11, 0.97)
        assert [i for i, row in enumerate(rows) if row.sv_second_hit] == [_PAST_THE_LIMIT]
        assert rows[_PAST_THE_LIMIT].sv_second_hit.gene == _gene(_PAST_THE_LIMIT)

        # The SV file: the same.
        _assert_cut_at_the_cap(svs, f"family-{label}-structural-variants")
        assert [int(row["Start"]) for row in sv_rows] == [_FIRST_POS + 10 * i for i in range(_EXPORT_CAP)]
        assert [i for i, row in enumerate(sv_rows) if row["Tags"] == "report"] == [0, _PAST_THE_LIMIT]
        assert (sv_rows[_PAST_THE_LIMIT]["Classification"], sv_rows[_PAST_THE_LIMIT]["Classification text"]) == (
            "VUS - class 3",
            "VUS - class 3",
        )
        assert len(sv_seen["export"].rows) == _EXPORT_CAP

    run_closing_stores(_scenario)
