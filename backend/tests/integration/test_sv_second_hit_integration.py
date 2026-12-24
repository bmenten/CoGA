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
- the SV page, plain, filtered and ranked, and its export name the same pairs from the SV's side, on each row
  of one SV, and two SVs that hit one gene; without the gene reference's transcripts they say so;
- a record that reports both variants of a pair holds it, read inside the sign-out's transaction, whose
  locks it leaves in place; a common SV that only another family's review classes 5 makes a pair on the page
  and none in the record;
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
_CSQ = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|BIOTYPE|CANONICAL"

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

    async def sv_page(self, *, prioritize: bool = False, **filters: Any) -> Any:
        from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page
        from backend.app.services.family_variant_filters import StructuralVariantQueryFilters

        return await get_family_structural_variants_page(
            self.session, context=self.context, page=1, page_size=100, prioritize=prioritize,
            filters=StructuralVariantQueryFilters(page=1, page_size=100, **filters),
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
        _CSQ, [f"T|missense_variant|MODERATE|{gene}|ENSG-{gene}|Transcript|TX-{gene}|protein_coding|YES"]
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


async def _family_of(session: Any, label: str, project: str, members: dict[str, tuple[str, str]], tag: str) -> str:
    """A family of ``project`` with ``members``, the proband affected."""
    family_uuid = await fresh_family(session, label)
    await session.execute(
        text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
        {"f": family_uuid, "p": project},
    )
    for name, (role, sex) in members.items():
        await session.execute(
            text(
                "WITH sample AS (INSERT INTO samples (sample_id, family_id, sex) "
                "VALUES (:s, CAST(:f AS uuid), :sex) RETURNING id) "
                "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                "SELECT CAST(:f AS uuid), id, :role, :status FROM sample"
            ),
            {
                "s": f"{name}-{tag}", "f": family_uuid, "sex": sex, "role": role,
                "status": "affected" if role == "proband" else "unaffected",
            },
        )
    return family_uuid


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
            family_uuid = await _family_of(session, label, project, _MEMBERS, tag)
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


def _partners(page: Any) -> dict[int, list[tuple[Any, ...]]]:
    """By the start of each SV with a second hit: its second hits, each with its gene, place there and phase."""
    assert page.sv_second_hit_unavailable is False
    return {
        sv.start: [
            (gene.gene, partner.start - _GENES[gene.gene], partner.phase, partner.phase_evidence)
            for gene in sv.second_hit_genes
            for partner in (*gene.small_variants, *gene.structural_variants)
        ]
        for sv in page.variants
        if sv.second_hit_genes
    }


async def _write_two_svs_in_one_gene(family: _Family) -> None:
    """In FREE, whose small variant is the father's: a deletion of the mother's and one of the father's, each
    parent's own call of it 10 bases on."""
    await family.write(
        [
            family.sv("PROBAND", "FREE", (900, 1_200)),
            family.sv("MOTHER", "FREE", (910, 1_200)),
            family.sv("PROBAND", "FREE", (3_900, 4_200)),
            family.sv("FATHER", "FREE", (3_910, 4_200)),
        ]
    )


def test_the_sv_page_and_its_export_name_the_second_hits_of_each_sv() -> None:
    from backend.app.services.clickhouse_family_variants import export_family_structural_variants
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters

    async def scenario(family: _Family) -> None:
        await _write_one_sv_per_case(family)
        await _write_two_svs_in_one_gene(family)

        trans, only, free = (_GENES[gene] for gene in ("TRANS", "ONLY", "FREE"))
        small_in_trans = [("TRANS", 50, "trans", "segregation")]
        # The maternal deletion of FREE hits the other copy than the paternal small variant and deletion.
        of_the_maternal = [("FREE", 50, "trans", "segregation"), ("FREE", 3_900, "trans", "segregation")]
        of_the_paternal = [("FREE", 900, "trans", "segregation")]
        listed = {
            # One SV has a row in the daughter's file and, a little on, in her parent's.
            trans + 1_900: small_in_trans,
            trans + 1_940: small_in_trans,
            only + 1_900: [("ONLY", 2_050, "trans", "only_copy")],
            free + 900: of_the_maternal,
            free + 910: of_the_maternal,
            free + 3_900: of_the_paternal,
            free + 3_910: of_the_paternal,
        }
        plain, ranked = await family.sv_page(), await family.sv_page(prioritize=True)
        assert _partners(plain) == _partners(await family.sv_page(exonic_only=True)) == _partners(ranked) == listed
        assert {
            sv.start for sv in ranked.variants if "compound_het" in sv.priority.segregation_modes
        } == listed.keys()

        export = await export_family_structural_variants(
            family.session, context=family.context, filters=StructuralVariantQueryFilters(page=1, page_size=100)
        )
        assert {sv.id: sv.second_hit_genes for sv in export.rows} == {
            sv.id: sv.second_hit_genes for sv in plain.variants
        }

    _run(scenario)


def test_the_signed_record_holds_the_pairs_of_the_reported_variants_and_lets_no_lock_go() -> None:
    from backend.app.services.signed_record_second_hits import second_hits

    async def scenario(family: _Family) -> None:
        await _write_one_sv_per_case(family)
        await _write_two_svs_in_one_gene(family)

        def sv_id(gene: str, span: tuple[int, int] = _OVER_TWO_EXONS) -> str:
            return str(family.sv("PROBAND", gene, span).variant_id)

        async def holds_the_lock() -> bool:
            return bool(
                (
                    await family.session.execute(
                        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
                    )
                ).scalar_one()
            )

        maternal, paternal = sv_id("FREE", (900, 1_200)), sv_id("FREE", (3_900, 4_200))
        small = [f"1-{_GENES[gene] + _AT.get(gene, 50)}-C-T" for gene in ("TRANS", "COMMON", "INSIDE")]
        reported = {
            "reported_ids": small,
            "structural_ids": [sv_id("TRANS"), sv_id("COMMON"), sv_id("INSIDE"), maternal, paternal],
        }
        # As a sign-out reads it: inside a savepoint of the transaction that holds its locks, the family's SV
        # index not yet built.
        await family.session.execute(text("SELECT pg_advisory_xact_lock(hashtext('sign-out'))"))
        async with family.session.begin_nested():
            signed = await second_hits(family.session, family.context, **reported)
        assert await holds_the_lock()
        await family.session.commit()
        assert not await holds_the_lock()

        assert [
            (pair.gene, pair.variant.variant_id, pair.partner.variant_id, pair.phase, pair.phase_evidence)
            for pair in signed.pairs
        ] == [
            ("FREE", maternal, paternal, "trans", "segregation"),
            ("TRANS", sv_id("TRANS"), small[0], "trans", "segregation"),
        ]
        # The check a second later reads the same.
        assert await second_hits(family.session, family.context, **reported) == signed

    _run(scenario)


def test_the_signed_record_counts_a_common_sv_by_its_own_class_not_by_another_familys() -> None:
    from backend.app.schemas import StructuralVariantReviewUpdate
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.signed_record_second_hits import second_hits
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    async def scenario(family: _Family) -> None:
        session, common = family.session, family.sv("PROBAND", "COMMON", info={"Allele_Freq_ALL_Control": 0.03})
        await family.write([common])
        label = f"OTHER-{family.tag}"
        other = await _family_of(session, label, family.project, {"OTHER": ("proband", "female")}, family.tag)
        await session.commit()
        await family.write([family.sv("OTHER", "COMMON")], other)

        async def classify(context: Any) -> None:
            await upsert_structural_variant_review(
                session, context=context, variant_id=common.variant_id, user=family.user,
                payload=StructuralVariantReviewUpdate(tags=["acmg_class_5"], classification="Pathogenic - class 5"),
            )

        async def signed() -> list[tuple[str, str]]:
            # As the record is built, for whoever signs it (``report_signout_service._report_snapshot``).
            read_for = replace(family.context, user_project_ids=frozenset())
            record = await second_hits(
                session, read_for, reported_ids=[f"1-{_GENES['COMMON'] + 50}-C-T"], structural_ids=[common.variant_id]
            )
            return [(pair.gene, pair.variant.variant_id) for pair in record.pairs]

        # The page counts the class of a review the reader may open; not every reader of the record may.
        await classify(await build_family_metadata_context(session, family_identifier=label, user=family.user))
        assert (await family.badges())["COMMON"] == (True, "unknown", None, [None])
        assert await signed() == []

        await classify(family.context)
        assert await signed() == [("COMMON", common.variant_id)]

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
            svs = await family.sv_page(prioritize=prioritize)
            assert (svs.sv_second_hit_unavailable, [sv.second_hit_genes for sv in svs.variants]) == (True, [None])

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
