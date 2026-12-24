"""The label *One of two alleles (recessive disease)* on real Postgres and ClickHouse
(``one_of_two_alleles``).

A patient sampled in blood and liver, with both parents, and genes with curations of their own:

- one copy in a gene curated for recessive disease alone has the label, in the liver alone too; two
  copies, a gene curated for dominant disease as well and a gene without a curated mode have none;
- a search for compound-het pairs takes the label off a pair and says of the rest that it found none,
  and so does a ranked search that lists the pair's variants apart;
- the export writes it, and the label leaves the list as it is.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import (
    admin_account,
    fresh_family,
    run_closing_stores,
    small_variant,
    vep_annotations,
    write_small_variants,
)
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

_MEMBERS = {
    "BLOOD": ("proband", "affected"),
    "LIVER": ("relative", "unknown"),
    "MOTHER": ("mother", "unaffected"),
    "FATHER": ("father", "unaffected"),
}
_RECESSIVE = {"moi_title": "Autosomal recessive", "classification_title": "Definitive"}
_CURATED = {
    "SYNPAIR": [_RECESSIVE],
    "SYNONE": [_RECESSIVE, {"moi_title": "Autosomal dominant", "classification_title": "Limited"}],
    "SYNLIVER": [_RECESSIVE],
    "SYNHOM": [_RECESSIVE],
    "SYNBOTH": [_RECESSIVE, {"moi_title": "Autosomal dominant", "classification_title": "Moderate"}],
    "SYNFREE": [],
}
_READS = {"0/0": ([0.0], [30, 0]), "0/1": ([0.5], [15, 15]), "1/1": ([1.0], [0, 30])}
_FROM_MOTHER, _FROM_FATHER = ("0/1", "0/1", "0/1", "0/0"), ("0/1", "0/1", "0/0", "0/1")


def test_the_label_follows_the_genes_curations_and_the_pairs_the_search_found() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.routers.families_small_variants import _family_export_cell
    from backend.app.services.clickhouse_family_variants import (
        export_family_small_variants,
        get_family_small_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.family_metadata_context import build_family_metadata_context

    tag = uuid4().hex[:12]
    assembly = f"TWOALLELES_{tag}"

    def _call(position: int, genotypes: tuple[str, str, str, str], *genes: str) -> Any:
        """A variant annotated with ``genes``, with the genotypes of ``_MEMBERS`` in their order."""
        entries = [f"A|missense_variant|MODERATE|{gene}|ENSG-{gene}|TX-{gene}" for gene in genes]
        record = small_variant(
            f"1-{position}-G-A", vep_annotations("Allele|Consequence|IMPACT|SYMBOL|Gene|Feature", entries)
        )
        [call] = record.calls
        return replace(
            record,
            gene_symbols=list(genes),
            calls=[
                replace(call, sample=f"{sample}-{tag}", gt=genotype, af=_READS[genotype][0], ad=_READS[genotype][1])
                for sample, genotype in zip(_MEMBERS, genotypes)
            ],
        )

    async def _run() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            admin = await admin_account(s, f"two-alleles-{tag}")
            project, assembly_id, species = await fresh_project(s, f"two-alleles {tag}", assembly)
            for gene, assertions in _CURATED.items():
                await s.execute(
                    text(
                        "INSERT INTO gene_info (assembly_id, hgnc_symbol, ensembl_gene_id, extra) "
                        "VALUES (CAST(:a AS uuid), :s, :g, CAST(:e AS jsonb))"
                    ),
                    {"a": assembly_id, "s": gene, "g": f"ENSG-{gene}", "e": json.dumps({"gencc_assertions": assertions})},
                )
            family = await fresh_family(s, f"FAM-{tag}")
            await s.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family, "p": project},
            )
            for name, (role, status) in _MEMBERS.items():
                await s.execute(
                    text(
                        "WITH sample AS (INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id) "
                        "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                        "SELECT CAST(:f AS uuid), id, :r, :c FROM sample"
                    ),
                    {"s": f"{name}-{tag}", "f": family, "r": role, "c": status},
                )
            for link, one, other, role in (
                ("parent_child", "MOTHER", "BLOOD", "mother"),
                ("parent_child", "FATHER", "BLOOD", "father"),
                ("same_individual", "BLOOD", "LIVER", None),
            ):
                await s.execute(
                    text(
                        "INSERT INTO family_relationships "
                        "(family_id, relationship_type, sample_id_a, sample_id_b, role_a, role_b) "
                        "SELECT CAST(:f AS uuid), :t, a.id, b.id, CAST(:r AS text), CASE WHEN :t = 'parent_child' "
                        "THEN 'child' END FROM samples a, samples b WHERE a.sample_id = :a AND b.sample_id = :b"
                    ),
                    {"f": family, "t": link, "r": role, "a": f"{one}-{tag}", "b": f"{other}-{tag}"},
                )
            await s.commit()
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await write_small_variants(
                assembly,
                family,
                [project],
                [
                    _call(100, _FROM_MOTHER, "SYNPAIR"),
                    _call(110, _FROM_FATHER, "SYNPAIR"),
                    _call(200, _FROM_MOTHER, "SYNONE"),
                    _call(300, ("0/0", "0/1", "0/0", "0/0"), "SYNLIVER"),
                    _call(400, ("1/1", "1/1", "0/1", "0/1"), "SYNHOM"),
                    _call(500, _FROM_MOTHER, "SYNBOTH"),
                    _call(600, _FROM_MOTHER, "SYNONE", "SYNFREE"),
                ],
            )
            async with sm() as s:
                context = await build_family_metadata_context(s, family_identifier=f"FAM-{tag}", user=admin)

                async def _search(**filters: Any) -> tuple[list[str], dict[str, tuple[str, list[str]]]]:
                    """The results outside a pair, and for each labelled one what is said of a second small
                    variant and which curations describe a dominant disease with limited evidence."""
                    page = await get_family_small_variants_page(s, context=context, page=1, page_size=50, **filters)
                    return [variant.id for variant in page.variants], {
                        variant.id: (
                            variant.one_of_two_alleles.second_small_variant,
                            [curation for gene in variant.one_of_two_alleles.genes for curation in gene.limited_dominant],
                        )
                        for variant in page.variants
                        if variant.one_of_two_alleles
                    }

                every = [f"1-{position}-G-A" for position in (100, 110, 200, 300, 400, 500, 600)]
                listed, labelled = await _search()
                assert sorted(listed) == every
                assert labelled == {
                    "1-100-G-A": ("not_sought", []),
                    "1-110-G-A": ("not_sought", []),
                    "1-200-G-A": ("not_sought", ["GenCC Limited"]),
                    "1-300-G-A": ("not_sought", []),
                }

                single, labelled = await _search(inheritance="all_compound_het_grouped")
                assert sorted(single) == every[2:]
                assert labelled == {
                    "1-200-G-A": ("none_found", ["GenCC Limited"]),
                    "1-300-G-A": ("none_found", []),
                }

                # The ranking reads the pairs among the variants it ranks, whatever the mode; so does the
                # cached one that answers the second time.
                for _served in ("computed", "cached"):
                    listed, ranked = await _search(prioritize=True)
                    assert sorted(listed) == every
                    assert ranked == labelled

                export = await export_family_small_variants(s, context=context, inheritance="all_compound_het_grouped")
                assert {row.id: _family_export_cell(row, "one_of_two_alleles") for row in export.rows} == {
                    **dict.fromkeys(every, ""),
                    "1-200-G-A": "yes; dominant disease with limited evidence",
                    "1-300-G-A": "yes",
                }
        finally:
            await remove_project(sm, project, species, assembly)

    run_closing_stores(_run, init_schema=True)
