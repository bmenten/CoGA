"""The rare, damaging variants of the signed analyses in genes linked to a disease since their
sign-out, on real Postgres and ClickHouse (``new_gene_candidates``).

Two versions of the Mendeliome are stored: the second adds two recessive genes and a dominant one.
A trio signed between them lists one recessive gene's compound-heterozygous pair and homozygous
variant, the other's maternal variant beside the father's deletion, and the dominant gene's de novo
ones, of which one is a synonymous variant SpliceAI keeps. It leaves out the dominant variant an unaffected parent carries, the common one, the one
tagged *Excluded*, the one reported, the one whose effect lies in an overlapping gene and the one
in a gene the first version held. A family signed after the second version has nothing to search.
Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests._signed_record_fixture import reported_variant
from backend.tests.e2e._harness import set_coding_gene
from backend.tests.integration._datastores import (
    admin_account,
    run_closing_stores,
    small_variant,
    vep_annotations,
    write_small_variants,
)
from backend.tests.integration._signed_analyses import fresh_project, remove_project, signed_family

pytestmark = pytest.mark.integration

_FIRST, _SIGNED, _SECOND, _LATER = (datetime(2026, month, 1, tzinfo=timezone.utc) for month in (8, 9, 10, 11))
_CSQ = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature|HGVSc|gnomADe_AF|SpliceAI_pred_DS_AG"
_RECESSIVE = ("SYNREC", "ENSG00000000101")
_DOMINANT = ("SYNDOM", "ENSG00000000102")
_KNOWN = ("SYNOLD", "ENSG00000000103")
_OVERLAPPING = ("SYNOVR", "ENSG00000000104")
_DELETED = ("SYNDEL", "ENSG00000000105")


def _transcript(
    gene: tuple[str, str], consequence: str = "missense_variant", impact: str = "MODERATE", af: str = "", splice: str = ""
) -> str:
    symbol, gene_id = gene
    return f"A|{consequence}|{impact}|{symbol}|{gene_id}|ENST{gene_id[4:]}|c.1G>A|{af}|{splice}"


def test_a_project_lists_the_variants_in_genes_linked_since_each_sign_out() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.new_gene_candidates import new_gene_candidates

    tag = uuid4().hex[:12]
    assembly = f"NEWGENES_{tag}"
    proband, mother, father = trio = tuple(f"{name}-{tag}" for name in ("PROBAND", "MOTHER", "FATHER"))

    def _call(position: int, genotypes: tuple[str, str, str], *transcripts: str) -> Any:
        """A variant with the trio's genotypes, each covered 30-fold."""
        record = small_variant(f"1-{position}-G-A", vep_annotations(_CSQ, list(transcripts)))
        [call] = record.calls
        reads = {"0/0": ([0.0], [30, 0]), "0/1": ([0.5], [15, 15]), "1/1": ([1.0], [0, 30])}
        return replace(
            record,
            gene_symbols=[transcript.split("|")[3] for transcript in transcripts],
            calls=[
                replace(call, sample=sample, gt=genotype, af=reads[genotype][0], ad=reads[genotype][1])
                for sample, genotype in zip(trio, genotypes)
            ],
        )

    def _deletion(carriers: tuple[str, ...]) -> Any:
        """A deletion of the second exon of the gene ``_DELETED``."""
        return StructuralVariantRecord(
            variant_key=None, variant_id="1-990-1200-DEL", chr="1", start=990, end=1_200, sv_type="DEL",
            source="hificnv", remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=["PASS"],
            gene_symbols=[], annotations=[],
            calls=[
                StructuralVariantCall(sample=sample, gt="0/1", qual=None, read_support=12, filter="PASS")
                for sample in carriers
            ],
        )

    async def _run() -> None:
        sm = get_postgres_sessionmaker()

        async def _mendeliome(s: Any, user_id: str) -> str:
            panel = (
                await s.execute(
                    text(
                        "INSERT INTO gene_panels (name, source, external_id, version, created_by) "
                        "VALUES (:n, 'mendeliome', :n, 2, CAST(:u AS uuid)) RETURNING id::text"
                    ),
                    {"n": f"Mendeliome {tag}", "u": user_id},
                )
            ).scalar_one()
            known, both, dominant, deleted = _KNOWN[1], _RECESSIVE[1], _DOMINANT[0], _DELETED[0]
            for version, at, genes in ((1, _FIRST, [known]), (2, _SECOND, [known, both, dominant, deleted])):
                await s.execute(
                    text(
                        "INSERT INTO gene_panel_versions "
                        "(panel_id, version, name, external_version, gene_count, genes, gene_symbols, created_at) "
                        "VALUES (CAST(:p AS uuid), :v, 'Mendeliome', :r, :c, CAST(:g AS jsonb), CAST(:s AS jsonb), :at)"
                    ),
                    {
                        "p": panel, "v": version, "r": f"release-{version}", "c": len(genes), "g": json.dumps(genes),
                        "s": json.dumps({gene_id: symbol for symbol, gene_id in (_KNOWN, _RECESSIVE) if gene_id in genes}),
                        "at": at,
                    },
                )
            return str(panel)

        async with sm() as s:
            await s.execute(text("DELETE FROM gene_panels WHERE source = 'mendeliome'"))
            admin = await admin_account(s, f"new-genes-{tag}")
            panel = await _mendeliome(s, admin.id)
            project, assembly_id, species = await fresh_project(s, f"new-genes {tag}", assembly)
            for (symbol, gene_id), mode in (
                (_RECESSIVE, "Autosomal recessive"),
                (_DELETED, "Autosomal recessive"),
                (_DOMINANT, "Autosomal dominant"),
            ):
                assertions = [{"moi_title": mode, "classification_title": "Definitive"}]
                await s.execute(
                    text(
                        "INSERT INTO gene_info (assembly_id, hgnc_symbol, ensembl_gene_id, extra) "
                        "VALUES (CAST(:a AS uuid), :s, :g, CAST(:e AS jsonb))"
                    ),
                    {"a": assembly_id, "s": symbol, "g": gene_id, "e": json.dumps({"gencc_assertions": assertions})},
                )
                await s.execute(
                    text(
                        "INSERT INTO monarch_gene_disease (hgnc_id, gene_symbol, mondo_id, disease_label, predicate, causal) "
                        "VALUES (:h, :s, :m, :d, 'causes', true)"
                    ),
                    {"h": f"TEST:{gene_id}-{tag}", "s": symbol, "m": f"MONDO:{gene_id}", "d": f"{symbol} disorder"},
                )
            await set_coding_gene(s, assembly_id, _DELETED[0], ((850, 950), (1_000, 1_100), (1_500, 1_600)))
            family = await signed_family(
                s, project, f"TRIO-{tag}", assembly=assembly, signed_at=_SIGNED,
                reported_variants=[reported_variant("1-800-G-A")],
            )
            await signed_family(s, project, f"LATER-{tag}", assembly=assembly, signed_at=_LATER)
            # A signed EQA family is no patient to look at again.
            eqa = await signed_family(s, project, f"EQA-{tag}", assembly=assembly, signed_at=_SIGNED)
            await s.execute(text("UPDATE families SET purpose = 'eqa' WHERE id = CAST(:f AS uuid)"), {"f": eqa})
            uuids = {}
            for sample, role, sex, status in (
                (proband, "proband", "male", "affected"),
                (mother, "mother", "female", "unaffected"),
                (father, "father", "male", "unaffected"),
            ):
                uuids[role] = (
                    await s.execute(
                        text(
                            "INSERT INTO samples (sample_id, family_id, sex) "
                            "VALUES (:s, CAST(:f AS uuid), :x) RETURNING id::text"
                        ),
                        {"s": sample, "f": family, "x": sex},
                    )
                ).scalar_one()
                await s.execute(
                    text(
                        "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                        "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), :r, :c)"
                    ),
                    {"f": family, "s": uuids[role], "r": role, "c": status},
                )
            for parent in ("mother", "father"):
                await s.execute(
                    text(
                        "INSERT INTO family_relationships "
                        "(family_id, relationship_type, sample_id_a, sample_id_b, role_a, role_b) "
                        "VALUES (CAST(:f AS uuid), 'parent_child', CAST(:a AS uuid), CAST(:b AS uuid), :r, 'child')"
                    ),
                    {"f": family, "a": uuids[parent], "b": uuids["proband"], "r": parent},
                )
            await s.execute(
                text(
                    "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, tags, updated_by) "
                    "VALUES (CAST(:f AS uuid), '', :v, :v, CAST(:t AS jsonb), 'reviewer')"
                ),
                {"f": family, "v": "1-700-G-A", "t": json.dumps(["excluded"])},
            )
            await s.commit()

        async def _list(offset: int = 0) -> Any:
            async with sm() as s:
                return await new_gene_candidates(s, project_id=project, user=admin, offset=offset)

        de_novo, from_mother, from_father = ("0/1", "0/0", "0/0"), ("0/1", "0/1", "0/0"), ("0/1", "0/0", "0/1")
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await write_small_variants(
                assembly,
                family,
                [project],
                [
                    _call(100, from_mother, _transcript(_RECESSIVE)),
                    _call(110, from_father, _transcript(_RECESSIVE, "stop_gained", "HIGH")),
                    _call(120, ("1/1", "0/1", "0/1"), _transcript(_RECESSIVE)),
                    _call(200, de_novo, _transcript(_DOMINANT), _transcript(_OVERLAPPING, "intron_variant", "MODIFIER")),
                    _call(210, de_novo, _transcript(_DOMINANT, "synonymous_variant", "LOW", splice="0.5")),
                    _call(300, from_mother, _transcript(_DOMINANT)),
                    _call(400, de_novo, _transcript(_DOMINANT, af="0.02")),
                    _call(500, de_novo, _transcript(_DOMINANT, "intron_variant", "MODIFIER"), _transcript(_OVERLAPPING)),
                    _call(600, de_novo, _transcript(_KNOWN)),
                    _call(700, de_novo, _transcript(_DOMINANT)),
                    _call(800, de_novo, _transcript(_DOMINANT)),
                    _call(900, from_mother, _transcript(_DELETED)),
                ],
            )
            await insert_structural_variant_records(assembly, family, [project], [_deletion((proband, father))])
            out = await _list()
            assert out.mendeliome is not None
            assert (out.mendeliome.version, out.mendeliome.monarch_release) == (2, "release-2")
            assert (out.analyses, out.next, out.svs_not_read) == (1, None, [])
            assert [(item.variant_id, item.gene, item.inheritance) for item in out.items] == [
                ("1-100-G-A", "SYNREC", ["compound_het"]),
                ("1-110-G-A", "SYNREC", ["compound_het"]),
                ("1-120-G-A", "SYNREC", ["homozygous_recessive"]),
                ("1-200-G-A", "SYNDOM", ["de_novo"]),
                ("1-210-G-A", "SYNDOM", ["de_novo"]),
                ("1-900-G-A", "SYNDEL", ["compound_het"]),
            ]
            splice = out.items[-2]
            assert (splice.family_id, splice.version, splice.consequence, splice.hgvsc) == (
                f"TRIO-{tag}", 1, "synonymous_variant", "c.1G>A",
            )
            assert [(carrier.sample_id, carrier.genotype) for carrier in splice.carriers] == [(proband, "0/1")]
            assert {gene.symbol: (gene.diseases, gene.inheritance) for gene in out.genes} == {
                "SYNREC": (["SYNREC disorder"], ["AR"]),
                "SYNDEL": (["SYNDEL disorder"], ["AR"]),
                "SYNDOM": (["SYNDOM disorder"], ["AD"]),
            }
            past = await _list(offset=1)
            assert (past.items, past.next) == ([], None)
        finally:
            await remove_project(sm, project, species, assembly)
            async with sm() as s:
                await s.execute(text("DELETE FROM gene_panels WHERE id = CAST(:p AS uuid)"), {"p": panel})
                await s.execute(text("DELETE FROM monarch_gene_disease WHERE hgnc_id LIKE :h"), {"h": f"TEST:%-{tag}"})
                await s.commit()

    run_closing_stores(_run, init_schema=True)
