"""What the parents show of a child's SV, on real Postgres and ClickHouse (``sv_parent_evidence``).

A family of a daughter, a son, an embryo and both parents, whose callers call each of them apart:

- the SV list, its ranked order and its export give each SV the parent whose own call of it, by the
  same caller, overlaps it by 80 %, or stands in the child's own row, and no inheritance (never de novo) without one: a base less, another
  caller's call, a call of another kind and another family's call are none;
- a son's X CNV that his father alone carries has no inheritance;
- where no parent has a call, each parent's depth over the CNV is the median of their caller's bins in
  it: not measured without bins, under half of the CNV, or on a track that holds no log2 ratios, and not
  read for an embryo;
- the inheritance filter keeps the SVs, the genome track reads none of it, and a page of all the SVs
  sends as many queries as a page of one;
- a CNV classification freezes what the parents show, and a new call of a parent is drift.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets
it.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import admin_account, drop_assembly_tables, fresh_family, run_closing_stores
from backend.tests.integration._query_log import measured, queries_reading
from backend.tests.integration._signed_analyses import fresh_project

pytestmark = pytest.mark.integration

_MEMBERS = {
    "PROBAND": ("proband", "female", "affected"),
    "SON": ("sibling", "male", "affected"),
    "EMB1": ("embryo", "und", "unknown"),
    "MOTHER": ("mother", "female", "unaffected"),
    "FATHER1": ("father", "male", "affected"),
}


@dataclass
class _Family:
    session: Any
    context: Any
    user: Any
    project: str
    samples: dict[str, str] = field(default_factory=dict)

    def sv(
        self, sample: str, place: str, sv_type: str = "DEL", source: str = "wisecondorx", length: int | None = None
    ) -> Any:
        """The call of ``sample`` at ``place`` (``chrom:start-end``), in a row of its own."""
        from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

        chrom, _, span = place.partition(":")
        start, end = map(int, span.split("-"))
        return StructuralVariantRecord(
            variant_key=None, variant_id=f"{chrom}-{start}-{end}-{sv_type}", chr=chrom, start=start, end=end,
            sv_type=sv_type, source=source, remote_chr=None, remote_start=None, remote_end=None, sv_len=length,
            filters=["PASS"], gene_symbols=[], annotations=[{}],
            calls=[
                StructuralVariantCall(sample=self.samples[sample], gt="./1", qual=None, read_support=None, filter="PASS")
            ],
        )

    async def write(self, records: Sequence[Any], family_uuid: str | None = None) -> None:
        from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

        await insert_structural_variant_records(
            self.context.assembly_name, family_uuid or self.context.family_uuid, [self.project], list(records)
        )

    async def write_bins(
        self, sample: str, chrom: str, values: Sequence[float], *, source: str = "wisecondorx",
        normalization: str | None = None,
    ) -> None:
        """The coverage bins of ``sample``, 10 kb each from 1 Mb on, under the caller's record."""
        from backend.app.services.clickhouse_interval_tracks import insert_interval_track_rows

        sample_uuid = self.context.sample_name_to_uuid[self.samples[sample]]
        await insert_interval_track_rows(
            self.context.assembly_name,
            [
                {
                    "family_id": self.context.family_uuid, "sample_id": sample_uuid, "track_type": "coverage",
                    "source": source, "chr": chrom, "start": 1_000_000 + 10_000 * index,
                    "end": 1_010_000 + 10_000 * index, "value": value,
                }
                for index, value in enumerate(values)
            ],
        )
        await self.session.execute(
            text(
                "INSERT INTO sample_interval_track_sources (sample_id, family_id, track_type, source, filename, metadata) "
                "VALUES (CAST(:s AS uuid), CAST(:f AS uuid), 'coverage', :source, :chrom, CAST(:m AS jsonb))"
            ),
            {
                "s": sample_uuid, "f": self.context.family_uuid, "source": source, "chrom": chrom,
                "m": json.dumps({"normalization": normalization} if normalization else {}),
            },
        )
        await self.session.commit()

    async def page(self, *, page_size: int = 100, inheritance: Any = None, **options: Any) -> dict[str, Any]:
        """The SVs of a page of the list, by id."""
        from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page
        from backend.app.services.family_variant_filters import StructuralVariantQueryFilters

        page = await get_family_structural_variants_page(
            self.session, context=self.context, page=1, page_size=page_size,
            filters=StructuralVariantQueryFilters(page=1, page_size=page_size, inheritance=inheritance), **options,
        )
        return {str(variant.id): variant for variant in page.variants}


@asynccontextmanager
async def _family() -> AsyncIterator[_Family]:
    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.family_metadata_context import build_family_metadata_context

    await init_clickhouse_schema()
    tag = uuid4().hex[:8].upper()
    # An assembly of its own, under a name whose PARs CoGA knows: a son's single X lies outside them.
    assembly, label = f"GRCh38.p{int(tag, 16)}", f"FAM-{tag}"
    async with get_postgres_sessionmaker()() as session:
        project, _assembly_id, _species = await fresh_project(session, f"project {tag}", assembly)
        family_uuid = await fresh_family(session, label)
        await session.execute(
            text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
            {"f": family_uuid, "p": project},
        )
        samples = {name: f"{name}-{tag}" for name in _MEMBERS}
        for name, (role, sex, status) in _MEMBERS.items():
            await session.execute(
                text(
                    "WITH sample AS (INSERT INTO samples (sample_id, family_id, sex) "
                    "VALUES (:s, CAST(:f AS uuid), :sex) RETURNING id) "
                    "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                    "SELECT CAST(:f AS uuid), id, :role, :status FROM sample"
                ),
                {"s": samples[name], "f": family_uuid, "sex": sex, "role": role, "status": status},
            )
        for child in ("PROBAND", "SON", "EMB1"):
            for parent, role in (("MOTHER", "mother"), ("FATHER1", "father")):
                await session.execute(
                    text(
                        "INSERT INTO family_relationships "
                        "(family_id, relationship_type, sample_id_a, sample_id_b, role_a, role_b) "
                        "SELECT CAST(:f AS uuid), 'parent_child', a.id, b.id, :role, 'child' FROM samples a, samples b "
                        "WHERE a.sample_id = :a AND b.sample_id = :b"
                    ),
                    {"f": family_uuid, "role": role, "a": samples[parent], "b": samples[child]},
                )
        user = await admin_account(session, f"admin-{tag}")
        await session.commit()
        await ensure_clickhouse_variant_tables(assembly)
        context = await build_family_metadata_context(session, family_identifier=label, user=user)
        try:
            yield _Family(session, context, user, project, samples)
        finally:
            await drop_assembly_tables(assembly)


def _run(scenario: Callable[[_Family], Awaitable[None]]) -> None:
    async def on_a_family() -> None:
        async with _family() as family:
            await scenario(family)

    run_closing_stores(on_a_family, init_schema=True)


def _shown(family: _Family, variant: Any) -> tuple[Any, ...]:
    """The SV's inheritance, and per parent their call's id and overlap, and their depth."""
    names = {sample: name for name, sample in family.samples.items()}
    return (
        variant.annotation_extra.get("inheritance"),
        {
            names[parent.sample]: (
                parent.call and (parent.call.variant_id, parent.call.overlap_percent),
                parent.depth and (parent.depth.log2, parent.depth.bins),
            )
            for parent in variant.sv_parents
        },
    )


_NONE = (None, None)
_NOT_MEASURED = (None, (None, 0))


def test_the_list_shows_each_parents_own_call_or_their_depth() -> None:
    async def scenario(family: _Family) -> None:
        await family.write(
            [
                # The mother's breakpoints lie a little apart, then the father's.
                family.sv("PROBAND", "1:1000000-1099999"),
                family.sv("MOTHER", "1:1010000-1104999"),
                family.sv("PROBAND", "2:1000000-1099999"),
                family.sv("FATHER1", "2:1020000-1099999"),
                # Both parents carry it.
                family.sv("PROBAND", "3:1000000-1099999"),
                family.sv("MOTHER", "3:1000001-1099999"),
                family.sv("FATHER1", "3:1000002-1099999"),
                # A base less than 80 %, another caller, another kind.
                family.sv("PROBAND", "4:1000000-1099999"),
                family.sv("FATHER1", "4:1020001-1099999"),
                family.sv("MOTHER", "4:1000001-1099999", source="qdnaseq"),
                family.sv("MOTHER", "4:1000000-1099999", "DUP"),
                # The son's X from his father.
                family.sv("SON", "X:20000000-20099999"),
                family.sv("FATHER1", "X:20000001-20099999"),
                # HiFiCNV, the father's depth stored as read.
                family.sv("PROBAND", "5:1000000-1099999", "DUP", "hificnv"),
                # An embryo's own.
                family.sv("EMB1", "6:1000000-1099999"),
                # Insertions of a similar length, and of another.
                family.sv("PROBAND", "7:500000-500000", "INS", "sniffles", 300),
                family.sv("MOTHER", "7:500040-500040", "INS", "sniffles", 280),
                family.sv("PROBAND", "8:500000-500000", "INS", "sniffles", 300),
                family.sv("MOTHER", "8:500040-500040", "INS", "sniffles", 5000),
                # The mother's breakpoints exactly alike, in the child's row, and another call of hers beside it.
                replace(
                    family.sv("PROBAND", "9:1000000-1099999"),
                    calls=[family.sv(sample, "9:1000000-1099999").calls[0] for sample in ("PROBAND", "MOTHER")],
                ),
                family.sv("MOTHER", "9:1000100-1099999"),
            ]
        )
        other_family = await fresh_family(family.session, f"FAM-OTHER-{uuid4().hex[:8]}")
        await family.session.commit()
        await family.write([family.sv("MOTHER", "4:1000002-1099999")], other_family)
        # Ten bins lie in each CNV. On 4 the mother has them all, and more beside it; the father four.
        await family.write_bins("MOTHER", "4", [0.02, -0.3, 0.02, 0.01, 0.5, 0.03, 0.02, -0.1, 0.02, 0.04, -2.0, -2.0])
        await family.write_bins("FATHER1", "4", [-0.9] * 4)
        await family.write_bins(
            "MOTHER", "5", [0.0] * 5 + [-0.05] * 5, source="hificnv", normalization="log2_ratio_to_autosomal_median"
        )
        await family.write_bins("FATHER1", "5", [31.0] * 10, source="hificnv", normalization="none")
        await family.write_bins("MOTHER", "6", [0.1] * 10)

        expected = {
            "1-1000000-1099999-DEL": ("maternal", {"MOTHER": (("1-1010000-1104999-DEL", 90), None), "FATHER1": _NONE}),
            "2-1000000-1099999-DEL": ("paternal", {"MOTHER": _NONE, "FATHER1": (("2-1020000-1099999-DEL", 80), None)}),
            "3-1000000-1099999-DEL": (
                "inherited",
                {
                    "MOTHER": (("3-1000001-1099999-DEL", 99), None),
                    "FATHER1": (("3-1000002-1099999-DEL", 99), None),
                },
            ),
            "4-1000000-1099999-DEL": (None, {"MOTHER": (None, (0.02, 10)), "FATHER1": _NOT_MEASURED}),
            "X-20000000-20099999-DEL": (
                None, {"MOTHER": _NONE, "FATHER1": (("X-20000001-20099999-DEL", 99), None)}
            ),
            "5-1000000-1099999-DUP": (None, {"MOTHER": (None, (0.0, 10)), "FATHER1": _NOT_MEASURED}),
            "6-1000000-1099999-DEL": (None, {"MOTHER": _NONE, "FATHER1": _NONE}),
            "7-500000-500000-INS": ("maternal", {"MOTHER": (("7-500040-500040-INS", None), None), "FATHER1": _NONE}),
            "8-500000-500000-INS": (None, {"MOTHER": _NONE, "FATHER1": _NONE}),
            "9-1000000-1099999-DEL": ("maternal", {"MOTHER": (("9-1000000-1099999-DEL", 100), None), "FATHER1": _NONE}),
        }

        def shown(variants: dict[str, Any]) -> dict[str, Any]:
            # A parent's row holds no child's call: neither an inheritance nor a parent to show.
            rows = {variant_id: _shown(family, variant) for variant_id, variant in variants.items()}
            assert {rows.pop(variant_id) == (None, {}) for variant_id in set(rows) - set(expected)} <= {True}
            return rows

        assert shown(await family.page()) == expected
        assert shown(await family.page(prioritize=True)) == expected

        from backend.app.services.clickhouse_family_variants import export_family_structural_variants

        export = await export_family_structural_variants(family.session, context=family.context)
        assert shown({str(variant.id): variant for variant in export.rows}) == expected
        # The track shows no inheritance.
        assert {tuple(variant.sv_parents) for variant in (await family.page(track_mode=True)).values()} == {()}

        # The filter.
        kept = {
            wanted: set(await family.page(inheritance=wanted))
            for wanted in ("de_novo", "maternal", "paternal", "inherited", "no_parent_call")
        }
        assert kept["de_novo"] == set()
        for wanted in ("maternal", "paternal", "inherited"):
            assert kept[wanted] == {variant_id for variant_id, row in expected.items() if row[0] == wanted}
        assert kept["no_parent_call"] == {variant_id for variant_id, row in expected.items() if row[0] is None}

        # The ranking: from his affected father the SV fits a dominant model; from an unaffected mother,
        # and without a call in a parent, it gets no mode.
        ranked = await family.page(prioritize=True)
        assert ranked["2-1000000-1099999-DEL"].priority.segregation_modes == ["dominant"]
        assert ranked["1-1000000-1099999-DEL"].priority.segregation_modes == []
        assert ranked["4-1000000-1099999-DEL"].priority.segregation_modes == []

        # One query of the calls and one of the bins, however many SVs the page has: the sites are
        # read by the count over the other families too.
        from backend.app.services.clickhouse_interval_tracks import _interval_table_name
        from backend.app.services.clickhouse_variant_ids import _structural_table_name

        label = f"sv-parents-{family.context.assembly_name}"
        assert len(await measured(label, family.page())) > len(expected)
        tables = (
            _structural_table_name(family.context.assembly_name, "cohort_sites"),
            _interval_table_name(family.context.assembly_name),
        )
        assert [await queries_reading(label, table) for table in tables] == [2, 1]

    _run(scenario)


def test_a_classification_freezes_what_the_parents_show_and_a_new_call_of_a_parent_is_drift() -> None:
    from backend.app.schemas import CnvAcmgClassificationPayload, CnvAcmgCriterion, StructuralVariantReviewUpdate
    from backend.app.services.classification_drift_service import evaluate_classification_drift
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    async def scenario(family: _Family) -> None:
        async def drift() -> list[Any]:
            found = await evaluate_classification_drift(
                family.session, family_id=family.context.family_id, user=family.user
            )
            assert found["structural"]["checked"] == 1
            return found["structural"]["drifted"]

        child = family.sv("PROBAND", "4:1000000-1099999")
        await family.write([child])
        await family.write_bins("MOTHER", "4", [0.02] * 10)
        await upsert_structural_variant_review(
            family.session, context=family.context, variant_id=child.variant_id, user=family.user,
            payload=StructuralVariantReviewUpdate(
                cnv_acmg=CnvAcmgClassificationPayload(
                    kind="loss", criteria=[CnvAcmgCriterion(code="2A", points=1.0, accepted=True)]
                )
            ),
        )
        assert await drift() == []

        # The mother is imported again, and her caller now has it.
        await family.write([family.sv("MOTHER", "4:1000100-1099999")])
        [moved] = await drift()
        assert moved["changed"] == ["inheritance", "parents"]
        assert (moved["evidence_from"]["inheritance"], moved["evidence_to"]["inheritance"]) == (None, "maternal")
        mother, father = family.samples["MOTHER"], family.samples["FATHER1"]
        assert moved["evidence_from"]["parents"] == [
            {"role": "mother", "sample": mother, "call": None, "depth": {"log2": 0.02, "bins": 10}},
            {"role": "father", "sample": father, "call": None, "depth": {"log2": None, "bins": 0}},
        ]
        assert moved["evidence_to"]["parents"] == [
            {
                "role": "mother",
                "sample": mother,
                "call": {
                    "variant_id": "4-1000100-1099999-DEL", "start": 1_000_100, "end": 1_099_999, "overlap_percent": 99,
                },
                "depth": None,
            },
            {"role": "father", "sample": father, "call": None, "depth": None},
        ]

    _run(scenario)
