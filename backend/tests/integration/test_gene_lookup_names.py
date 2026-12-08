"""A gene is found by the same names as before the lookup read ``gene_lookup_keys`` (real Postgres)."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.services.roi_gene_lookup import roi_gene_region
from backend.tests.integration._datastores import fresh_assembly, fresh_species

pytestmark = pytest.mark.integration

_OLD_PREDICATE = """
    lower(hgnc_symbol) = ANY(CAST(:names AS text[])) OR lower(gene_id) = ANY(CAST(:names AS text[]))
    OR lower(COALESCE(extra->>'ensembl_transcript_id', '')) = ANY(CAST(:names AS text[]))
    OR lower(COALESCE(extra->>'ensembl_gene_id', '')) = ANY(CAST(:names AS text[]))
    OR EXISTS (
        SELECT 1 FROM jsonb_array_elements_text(COALESCE(extra->'refseq_accessions', '[]'::jsonb)) AS accession
        WHERE lower(accession) = ANY(CAST(:names AS text[])) OR lower(split_part(accession, '.', 1)) = ANY(CAST(:names AS text[]))
    )
"""


def test_the_lookup_keys_find_the_genes_the_old_predicate_found() -> None:
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as session:
                species = await fresh_species(session, f"gene-names {uuid4()}")
                assembly = await fresh_assembly(session, species, f"gene-names-{uuid4()}")
                await session.execute(
                    text(
                        "INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, \"end\", strand, "
                        "biotype, description, source, extra) VALUES "
                        "(CAST(:a AS uuid), 'ENST00000000001.4', 'TPX1', '1', 100, 900, 1, 'p', 't', 't', "
                        " CAST(:e1 AS jsonb)), "
                        "(CAST(:a AS uuid), 'ENST00000000002.1', 'TPX1', '1_KI270766v1_alt', 100, 5000, 1, 'p', 't', 't', "
                        " CAST(:e1 AS jsonb)), "
                        "(CAST(:a AS uuid), 'GENEB', 'Tpx2', '2', 1, 2, 1, 'p', 't', 't', '{}')"
                    ),
                    {
                        "a": assembly,
                        "e1": '{"ensembl_transcript_id": "ENST00000000001", "ensembl_gene_id": "ENSG00000000009",'
                        ' "refseq_accessions": ["NM_000001.3", "NP_000001.1"]}',
                    },
                )
                await session.commit()

                for names in (
                    ["tpx1"], ["ensg00000000009"], ["enst00000000001"], ["enst00000000001.4"],
                    ["nm_000001"], ["nm_000001.3"], ["np_000001.1"], ["nm_000001.9"],
                    ["tpx2"], ["geneb"], ["nobody"], ["tpx2", "nm_000001"],
                ):
                    old = (
                        await session.execute(
                            text(f"SELECT id::text FROM genes WHERE assembly_id = CAST(:a AS uuid) AND ({_OLD_PREDICATE}) ORDER BY 1"),
                            {"a": assembly, "names": names},
                        )
                    ).scalars().all()
                    new = (
                        await session.execute(
                            text(
                                "SELECT id::text FROM genes WHERE assembly_id = CAST(:a AS uuid) "
                                "AND gene_lookup_keys(hgnc_symbol, gene_id, extra) && CAST(:names AS text[]) ORDER BY 1"
                            ),
                            {"a": assembly, "names": names},
                        )
                    ).scalars().all()
                    assert new == old, names

                # A list that is no list (the importer never writes one) names nothing, where the
                # earlier predicate failed on it.
                await session.execute(
                    text(
                        "INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, \"end\", strand, "
                        "biotype, description, source, extra) VALUES (CAST(:a AS uuid), 'GENEC', 'TPX3', '3', 1, 2, 1, "
                        "'p', 't', 't', '{\"refseq_accessions\": \"not-a-list\"}')"
                    ),
                    {"a": assembly},
                )
                matched = (
                    await session.execute(
                        text(
                            "SELECT hgnc_symbol FROM genes WHERE assembly_id = CAST(:a AS uuid) AND "
                            "gene_lookup_keys(hgnc_symbol, gene_id, extra) && ARRAY['tpx3', 'not-a-list']"
                        ),
                        {"a": assembly},
                    )
                ).scalars().all()
                assert matched == ["TPX3"]

                # The region of interest takes the gene on its chromosome before an ALT copy.
                for query, expected in (("tpx1", (100, 900)), ("NM_000001", (100, 900)), ("ENSG00000000009", (100, 900))):
                    region = await roi_gene_region(session, assembly_id=assembly, query=query)
                    assert region is not None and (region["start"], region["end"]) == expected
                assert await roi_gene_region(session, assembly_id=assembly, query="nobody") is None
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
