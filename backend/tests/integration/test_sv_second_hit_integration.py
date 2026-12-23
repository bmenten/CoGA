"""An SV as the second hit to a small variant, on real Postgres and ClickHouse (``sv_second_hit_partners``).

A daughter with both parents, whose callers call each of them apart, and one gene per case:

- a page's badges give each SV of a gene, with the reason of one that does not count: its population
  frequency, the other families that have it, its reads, a gain of the whole gene, a heterozygous call
  inside a deletion; and the parent whose own call the SV page names places the SV's copy;
- "Also hit by an SV" keeps the genes with an SV that counts, and says how many it left out; without the
  gene reference's transcripts it refuses the search, and the badges are said to be missing;
- the presets that look for pairs list the small variant with its SV, and one called homozygous on the
  only copy a deletion leaves; the ranking they are served from is made again once a review makes
  another SV count;
- a class 5 review and a new SV reach the badge at once, as does a new gene reference;
- a page of many variants sends as many queries as a page of one.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.tests.integration._datastores import (
    admin_account,
    drop_assembly_tables,
    fresh_family,
    run_closing_stores,
    small_variant,
    vep_annotations,
    write_small_variants,
)
from backend.tests.integration._query_log import measured
from backend.tests.integration._signed_analyses import fresh_project

pytestmark = pytest.mark.integration

_MEMBERS = {"PROBAND": ("proband", "female"), "MOTHER": ("mother", "female"), "FATHER": ("father", "male")}
_CSQ = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|BIOTYPE"

# Each gene has five exons of 100 bases, the first at its start and one every 1,000 bases on. Its small
# variant is at +50, in the first exon, or where said here.
_GENES = {name: 1_000_000 * number for number, name in enumerate(
    ("TRANS", "COMMON", "KNOWN", "GAIN", "WEAK", "INSIDE", "ONLY", "FREE"), start=1
)}
_AT = {"INSIDE": 2_050, "ONLY": 2_050}
_OVER_TWO_EXONS = (1_900, 3_200)


@dataclass
class _Family:
    session: Any
    context: Any
    user: Any
    project: str
    tag: str

    def sv(
        self, sample: str, gene: str, span: tuple[int, int] = _OVER_TWO_EXONS, sv_type: str = "DEL", *,
        source: str = "hificnv", reads: int | None = 12, info: dict[str, Any] | None = None,
    ) -> Any:
        """The call of ``sample`` over ``span`` of ``gene``, in a row of its own."""
        from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

        start, end = (_GENES[gene] + offset for offset in span)
        return StructuralVariantRecord(
            variant_key=None, variant_id=f"1-{start}-{end}-{sv_type}", chr="1", start=start, end=end, sv_type=sv_type,
            source=source, remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=["PASS"],
            # The caller names a gene of its own, which the badge never reads.
            gene_symbols=["FREE"], annotations=[{"info": info or {}}],
            calls=[
                StructuralVariantCall(sample=f"{sample}-{self.tag}", gt="0/1", qual=None, read_support=reads, filter="PASS")
            ],
        )

    async def write(self, records: Sequence[Any], family_uuid: str | None = None) -> None:
        from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

        await insert_structural_variant_records(
            self.context.assembly_name, family_uuid or self.context.family_uuid, [self.project], list(records)
        )

    async def set_transcripts(self, genes: dict[str, int]) -> None:
        """The assembly's gene reference: ``genes``, by where each starts, loaded now."""
        assembly = {"a": self.context.assembly_id}
        await self.session.execute(text("DELETE FROM genes WHERE assembly_id = CAST(:a AS uuid)"), assembly)
        for gene, start in genes.items():
            exons = [
                {"name": f"exon{number + 1}", "start": start + 1_000 * number, "end": start + 1_000 * number + 100}
                for number in range(5)
            ]
            await self.session.execute(
                text(
                    'INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand, '
                    "biotype, description, source, extra) VALUES (CAST(:a AS uuid), :id, :gene, '1', :start, :end, "
                    "CAST(:exons AS jsonb), 1, 'protein_coding', '', 'test', CAST(:extra AS jsonb))"
                ),
                {
                    **assembly, "id": f"TX-{gene}-{self.tag}", "gene": gene, "start": start, "end": start + 4_100,
                    "exons": json.dumps(exons), "extra": json.dumps({"gene_type": "protein_coding"}),
                },
            )
        await self.session.execute(
            text(
                "INSERT INTO reference_dataset_imports (assembly_id, dataset_type, inserted, performed_at) "
                "VALUES (CAST(:a AS uuid), 'genes', :n, clock_timestamp())"
            ),
            {**assembly, "n": len(genes)},
        )
        await self.session.commit()

    async def page(self, **options: Any) -> Any:
        from backend.app.services.clickhouse_family_variants import get_family_small_variants_page

        return await get_family_small_variants_page(
            self.session, context=self.context, **{"page": 1, "page_size": 100, **options}
        )

    async def badges(self) -> dict[str, tuple[Any, ...] | None]:
        """By gene: whether its badge counts, its phase and evidence, and each SV's reason."""
        page = await self.page()
        assert page.sv_second_hit_unavailable is False
        return {
            variant.gene: variant.sv_second_hit
            and (
                variant.sv_second_hit.counted,
                variant.sv_second_hit.phase,
                variant.sv_second_hit.phase_evidence,
                [sv.not_counted for sv in variant.sv_second_hit.svs],
            )
            for variant in page.variants
        }


def _small_variant(gene: str, tag: str) -> Any:
    """The daughter's variant in ``gene``, heterozygous as her father's (called homozygous in ONLY); her
    mother lacks it."""
    position = _GENES[gene] + _AT.get(gene, 50)
    annotations = vep_annotations(
        _CSQ, [f"T|missense_variant|MODERATE|{gene}|ENSG-{gene}|Transcript|TX-{gene}|protein_coding"]
    )
    record = small_variant(f"1-{position}-C-T", annotations)
    [call] = record.calls
    return replace(
        record,
        calls=[
            replace(call, sample=f"PROBAND-{tag}", gt="1/1" if gene == "ONLY" else call.gt),
            replace(call, sample=f"FATHER-{tag}"),
            replace(call, sample=f"MOTHER-{tag}", gt="0/0", af=[0.0], ad=[30, 0]),
        ],
    )


def _run(scenario: Callable[[_Family], Awaitable[None]]) -> None:
    async def on_a_family() -> None:
        from backend.app.core.clickhouse import init_clickhouse_schema
        from backend.app.core.postgres import get_postgres_sessionmaker
        from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
        from backend.app.services.family_metadata_context import build_family_metadata_context

        await init_clickhouse_schema()
        tag = uuid4().hex[:8].upper()
        assembly, label = f"GRCh38.p{int(tag, 16)}", f"FAM-{tag}"
        async with get_postgres_sessionmaker()() as session:
            project, _assembly_id, _species = await fresh_project(session, f"project {tag}", assembly)
            family_uuid = await fresh_family(session, label)
            await session.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family_uuid, "p": project},
            )
            for name, (role, sex) in _MEMBERS.items():
                await session.execute(
                    text(
                        "WITH sample AS (INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), :sex) RETURNING id) "
                        "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                        "SELECT CAST(:f AS uuid), id, :role, :status FROM sample"
                    ),
                    {
                        "s": f"{name}-{tag}", "f": family_uuid, "sex": sex, "role": role,
                        "status": "affected" if name == "PROBAND" else "unaffected",
                    },
                )
            for parent in ("MOTHER", "FATHER"):
                await session.execute(
                    text(
                        "INSERT INTO family_relationships "
                        "(family_id, relationship_type, sample_id_a, sample_id_b, role_a, role_b) "
                        "SELECT CAST(:f AS uuid), 'parent_child', a.id, b.id, :role, 'child' FROM samples a, samples b "
                        "WHERE a.sample_id = :a AND b.sample_id = :b"
                    ),
                    {"f": family_uuid, "role": parent.lower(), "a": f"{parent}-{tag}", "b": f"PROBAND-{tag}"},
                )
            user = await admin_account(session, f"admin-{tag}")
            await session.commit()
            await ensure_clickhouse_variant_tables(assembly)
            context = await build_family_metadata_context(session, family_identifier=label, user=user)
            family = _Family(session, context, user, project, tag)
            await family.set_transcripts(_GENES)
            await write_small_variants(
                assembly, family_uuid, [project], [_small_variant(gene, tag) for gene in _GENES]
            )
            try:
                await scenario(family)
            finally:
                await drop_assembly_tables(assembly)

    run_closing_stores(on_a_family, init_schema=True)


async def _write_one_sv_per_case(family: _Family) -> None:
    await family.write(
        [
            family.sv("PROBAND", "TRANS"),
            # The mother's own call of it, 40 bases on, in a file of her own.
            family.sv("MOTHER", "TRANS", (1_940, 3_200)),
            family.sv("PROBAND", "COMMON", info={"Allele_Freq_ALL_Control": 0.03}),
            family.sv("PROBAND", "KNOWN"),
            family.sv("PROBAND", "GAIN", (-500, 4_600), "DUP"),
            family.sv("PROBAND", "WEAK", reads=3),
            family.sv("PROBAND", "INSIDE"),
            family.sv("PROBAND", "ONLY"),
        ]
    )
    for number in range(4):
        other = await fresh_family(family.session, f"OTHER{number}-{family.tag}")
        await family.session.commit()
        await family.write([family.sv(f"OTHER{number}", "KNOWN", (1_910, 3_200))], other)


_LEFT_OUT = (False, "unknown", None)


def test_the_badges_and_the_filter_follow_one_rule() -> None:
    async def scenario(family: _Family) -> None:
        await _write_one_sv_per_case(family)
        assert await family.badges() == {
            "TRANS": (True, "trans", "segregation", [None]),
            "COMMON": (*_LEFT_OUT, ["population frequency 3.0%"]),
            "KNOWN": (*_LEFT_OUT, ["seen in 4 other families"]),
            "GAIN": (*_LEFT_OUT, ["a gain that leaves a working copy"]),
            "WEAK": (*_LEFT_OUT, ["3 supporting reads"]),
            "INSIDE": (*_LEFT_OUT, ["a heterozygous call inside this deletion contradicts it"]),
            "ONLY": (True, "trans", "only_copy", [None]),
            "FREE": None,
        }

        kept = await family.page(require_sv_second_hit=True)
        # The filter reads the gene: that a call contradicts the deletion is the variant's own matter.
        assert {variant.gene for variant in kept.variants} == {"TRANS", "INSIDE", "ONLY"}
        assert kept.sv_second_hit_filter.model_dump() == {"svs": 3, "left_out": 3}
        assert (await family.page()).sv_second_hit_filter is None

        # The SV page reads the same inheritance as the phase.
        from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page

        svs = await get_family_structural_variants_page(family.session, context=family.context, page=1, page_size=100)
        [deletion] = [sv for sv in svs.variants if sv.start == _GENES["TRANS"] + 1_900]
        assert deletion.annotation_extra["inheritance"] == "maternal"

    _run(scenario)


def test_the_presets_that_look_for_pairs_list_a_small_variant_with_its_sv() -> None:
    from backend.app.schemas import StructuralVariantReviewUpdate
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    def pairs(page: Any) -> dict[str, list[tuple[Any, ...]]]:
        """By gene: each of its SVs, the parent it traces to, and its phase with the gene's one variant."""
        assert page.sv_second_hit_unavailable is False
        assert page.total == len(page.variant_groups) + len(page.variants)
        for group in page.variant_groups:
            [variant] = group.variants
            assert [pair.variant_id for sv in group.svs for pair in sv.pairs] == [variant.id] and group.pairs == []
        return {
            group.gene: [
                (sv.sv_type, sv.start - _GENES[group.gene], sv.overlap.exons, sv.inherited_from, pair.phase, pair.phase_evidence)
                for sv in group.svs
                for pair in sv.pairs
            ]
            for group in page.variant_groups
        }

    async def scenario(family: _Family) -> None:
        await _write_one_sv_per_case(family)
        paired = {
            "TRANS": [("DEL", 1_900, [3, 4], f"MOTHER-{family.tag}", "trans", "segregation")],
            "ONLY": [("DEL", 1_900, [3, 4], None, "trans", "only_copy")],
        }
        for mode in ("compound_het", "recessive", "all_compound_het_grouped"):
            assert pairs(await family.page(inheritance=mode)) == paired
            assert pairs(await family.page(inheritance=mode, prioritize=True)) == paired
            cached = await family.page(inheritance=mode, prioritize=True)
            assert cached.ranking_cached is True and pairs(cached) == paired

        # A class 5 review makes the common deletion count: no small variant, filter or SV changed.
        common = family.sv("PROBAND", "COMMON")
        await upsert_structural_variant_review(
            family.session, context=family.context, variant_id=common.variant_id, user=family.user,
            payload=StructuralVariantReviewUpdate(tags=["acmg_class_5"], classification="Pathogenic - class 5"),
        )
        paired["COMMON"] = [("DEL", 1_900, [3, 4], None, "unknown", None)]
        again = await family.page(inheritance="compound_het", prioritize=True)
        assert again.ranking_cached is False and pairs(again) == paired

    _run(scenario)


def test_a_review_a_new_sv_and_a_new_gene_reference_reach_the_badge() -> None:
    from backend.app.schemas import StructuralVariantReviewUpdate
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    async def scenario(family: _Family) -> None:
        common = family.sv("PROBAND", "COMMON", info={"Allele_Freq_ALL_Control": 0.03})
        await family.write([common])
        assert (await family.badges())["COMMON"] == (*_LEFT_OUT, ["population frequency 3.0%"])
        await upsert_structural_variant_review(
            family.session, context=family.context, variant_id=common.variant_id, user=family.user,
            payload=StructuralVariantReviewUpdate(tags=["acmg_class_5"], classification="Pathogenic - class 5"),
        )
        assert (await family.badges())["COMMON"] == (True, "unknown", None, [None])

        assert (await family.badges())["TRANS"] is None
        await family.write([family.sv("PROBAND", "TRANS")])
        assert (await family.badges())["TRANS"] == (True, "unknown", None, [None])

        # The same SV, with the gene's exons elsewhere.
        await family.set_transcripts({**_GENES, "TRANS": _GENES["TRANS"] + 500_000})
        assert (await family.badges())["TRANS"] is None

    _run(scenario)


def test_svs_whose_genes_are_not_known_are_never_shown_as_no_second_hit() -> None:
    async def scenario(family: _Family) -> None:
        await family.write([family.sv("PROBAND", "TRANS")])
        await family.set_transcripts({})
        page = await family.page()
        assert page.sv_second_hit_unavailable is True
        assert len(page.variants) == len(_GENES)
        with pytest.raises(HTTPException) as refused:
            await family.page(require_sv_second_hit=True)
        assert refused.value.status_code == 503
        # The pairs with one are missing, and the page says so.
        for prioritize in (False, True):
            pairs = await family.page(inheritance="compound_het", prioritize=prioritize)
            assert (pairs.sv_second_hit_unavailable, pairs.total) == (True, 0)

    _run(scenario)


def test_a_page_of_many_variants_sends_as_many_queries_as_a_page_of_one() -> None:
    async def scenario(family: _Family) -> None:
        from backend.app.core.clickhouse import execute_clickhouse

        await _write_one_sv_per_case(family)
        await family.page()  # builds the index

        async def queries(page_size: int) -> int:
            label = f"second-hit-{family.tag}-{page_size}"
            page = await measured(label, family.page(page_size=page_size))
            assert len(page.variants) == page_size
            await execute_clickhouse("SYSTEM FLUSH LOGS")
            [(count,)] = await execute_clickhouse(
                "SELECT count() FROM system.query_log WHERE type = 'QueryFinish' AND log_comment = %(label)s "
                "AND arrayExists(name -> position(name, '/SV/') > 0, tables)",
                {"label": label},
            )
            return int(count)

        one, many = await queries(1), await queries(len(_GENES))
        assert 0 < one == many

    _run(scenario)
