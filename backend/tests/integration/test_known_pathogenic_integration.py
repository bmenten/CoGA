"""The sign-out's check for small variants ClinVar calls (likely) pathogenic, on real Postgres and
ClickHouse (``signed_record_known_pathogenic``, REQ-TRACE-016).

A patient and the unaffected mother, on an assembly, a ClinVar release and a gene reference of their own:

- every such variant the patient carries is named, more than any page of the variant list holds, each allele
  of a record on its own; those the mother alone carries and imputed ones are not;
- a carrier only a second callset calls is named, with the filter that callset's record failed;
- a patient without a single call is said not to be checked, whatever the mother's calls hold;
- one copy of a gene known for recessive disease alone is counted, and named with a second small variant, an
  SV or a reviewed variant of the gene, also with a small variant that only a second callset reads well or
  whose call gives no quality; the SVs are read on a session of their own, which leaves the sign-out's
  transaction and its locks as they are;
- a mark of a panel at an earlier version covers that version's genes, until the panel is deleted;
- the check of many variants sends as many queries as the check of a few.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import event, text

from backend.tests._signed_record_fixture import SNAPSHOT_BODY
from backend.tests.e2e._clinvar_release import clinvar_release
from backend.tests.integration._clinvar_source import release_rows
from backend.tests.integration._datastores import (
    admin_account,
    fresh_family,
    run_closing_stores,
    small_variant,
    vep_annotations,
    write_small_variants,
)
from backend.tests.integration._query_log import measured
from backend.tests.integration._signed_analyses import fresh_project, remove_project

pytestmark = pytest.mark.integration

_RELEASE = date(2026, 12, 14)
_TWO_STARS = "criteria provided, multiple submitters, no conflicts"
_CSQ = "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|BIOTYPE|CANONICAL"


@dataclass
class _Family:
    session: Any
    context: Any
    user: Any
    project: str
    tag: str

    def gene(self, name: str) -> str:
        return f"{name}{self.tag}"

    def variant(
        self, variant_id: str, gene: str, patient: str = "0/1", mother: str = "0/0", *,
        source: str = "clair3", filters: Sequence[str] = ("PASS",),
    ) -> Any:
        """A missense variant (of each ALT) in ``gene``, with the two members' genotypes."""
        name = self.gene(gene)
        annotations = vep_annotations(
            _CSQ,
            [
                f"{alt}|missense_variant|MODERATE|{name}|ENSG-{name}|Transcript|TX-{name}|protein_coding|YES"
                for alt in variant_id.rsplit("-", 1)[1].split(",")
            ],
        )
        record = small_variant(variant_id, annotations, source=source)
        [call] = record.calls
        alleles = variant_id.count(",") + 1
        return replace(
            record,
            gene_symbols=[name],
            filters=list(filters),
            calls=[
                replace(call, sample=f"{sample}-{self.tag}", gt=gt, af=[0.4] * alleles, ad=[18, *[12] * alleles])
                for sample, gt in (("PATIENT", patient), ("MOTHER", mother))
            ],
        )

    async def write(self, *records: Any) -> None:
        await write_small_variants(self.context.assembly_name, self.context.family_uuid, [self.project], records)

    async def recessive(self, *genes: str) -> None:
        """The gene reference knows ``genes`` for autosomal recessive disease alone."""
        for gene in genes:
            await self.session.execute(
                text(
                    "INSERT INTO gene_info (assembly_id, hgnc_symbol, extra, source_status) "
                    "VALUES (CAST(:a AS uuid), :gene, CAST(:extra AS jsonb), '{\"acmg_sf\": {\"status\": \"success\"}}'::jsonb)"
                ),
                {
                    "a": self.context.assembly_id,
                    "gene": self.gene(gene),
                    "extra": json.dumps(
                        {"gencc_assertions": [{"moi_title": "Autosomal recessive", "classification_title": "Definitive"}]}
                    ),
                },
            )
        await self.session.commit()

    async def write_deletion(self, gene: str, start: int) -> None:
        """A deletion of the patient's over the two exons of ``gene``, which starts at ``start``."""
        from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
        from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

        assembly = {"a": self.context.assembly_id}
        exons = [{"name": f"exon{n + 1}", "start": start + n * 1_000, "end": start + n * 1_000 + 100} for n in range(2)]
        await self.session.execute(
            text(
                'INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand, biotype, '
                "description, source, extra) VALUES (CAST(:a AS uuid), :id, :gene, '1', :start, :end, "
                "CAST(:exons AS jsonb), 1, 'protein_coding', '', 'test', '{\"gene_type\": \"protein_coding\"}'::jsonb)"
            ),
            {
                **assembly, "id": f"TX-{self.gene(gene)}", "gene": self.gene(gene), "start": start,
                "end": start + 1_100, "exons": json.dumps(exons),
            },
        )
        await self.session.execute(
            text(
                "INSERT INTO reference_dataset_imports (assembly_id, dataset_type, inserted, performed_at) "
                "VALUES (CAST(:a AS uuid), 'genes', 1, clock_timestamp())"
            ),
            assembly,
        )
        await self.session.commit()
        first, last = start - 500, start + 2_000
        record = StructuralVariantRecord(
            variant_key=None, variant_id=f"1-{first}-{last}-DEL", chr="1", start=first, end=last, sv_type="DEL",
            source="hificnv", remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=["PASS"],
            gene_symbols=[], annotations=[{"info": {}}],
            calls=[
                StructuralVariantCall(sample=f"PATIENT-{self.tag}", gt="0/1", qual=None, read_support=12, filter="PASS")
            ],
        )
        await insert_structural_variant_records(
            self.context.assembly_name, self.context.family_uuid, [self.project], [record]
        )

    async def check(self, *, panel: dict[str, Any] | None = None, reviews: Sequence[dict[str, Any]] = ()) -> Any:
        """The section with ``reviews``, and a mark limited to ``panel`` (no mark without one)."""
        from backend.app.schemas.signed_record_searches import SnapshotMarkedSearches
        from backend.app.services.signed_record_known_pathogenic import known_pathogenic_variants

        [mark, *_others] = SNAPSHOT_BODY["marked_searches"]["searches"]
        marks = [] if panel is None else [
            {**mark, "filters": [], "inputs": {**mark["inputs"], "panel": {**mark["inputs"]["panel"], **panel}}}
        ]
        return await known_pathogenic_variants(
            self.session,
            self.context,
            searches=SnapshotMarkedSearches.model_validate({"searches": marks}),
            small_reviews=reviews,
            structural_reviews=[],
        )


def _run(classified: dict[str, str], scenario: Callable[[_Family], Awaitable[None]]) -> None:
    """``scenario`` on the family, while its assembly's ClinVar release calls each allele of ``classified``
    what it says, with two stars."""

    async def on_a_family() -> None:
        from backend.app.core.clickhouse import init_clickhouse_schema
        from backend.app.core.postgres import get_postgres_sessionmaker
        from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
        from backend.app.services.family_metadata_context import build_family_metadata_context

        await init_clickhouse_schema()
        tag = uuid4().hex[:8].upper()
        assembly, label = f"GRCh38.p{int(tag, 16)}", f"FAM-{tag}"
        sessions = get_postgres_sessionmaker()
        async with sessions() as session:
            project, _assembly_id, species = await fresh_project(session, f"project {tag}", assembly)
            family_uuid = await fresh_family(session, label)
            await session.execute(
                text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                {"f": family_uuid, "p": project},
            )
            for sample, role, status in (("PATIENT", "proband", "affected"), ("MOTHER", "mother", "unaffected")):
                await session.execute(
                    text(
                        "WITH sample AS (INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id) "
                        "INSERT INTO family_members (family_id, sample_id, role, clinical_status) "
                        "SELECT CAST(:f AS uuid), id, :role, :status FROM sample"
                    ),
                    {"s": f"{sample}-{tag}", "f": family_uuid, "role": role, "status": status},
                )
            user = await admin_account(session, f"admin-{tag}")
            await session.commit()
            try:
                await ensure_clickhouse_variant_tables(assembly)
                context = await build_family_metadata_context(session, family_identifier=label, user=user)
                async with clinvar_release(assembly, _RELEASE, classified, review_status=_TWO_STARS):
                    await scenario(_Family(session, context, user, project, tag))
            finally:
                await remove_project(sessions, project, species, assembly)

    run_closing_stores(on_a_family, init_schema=True)


def _named(section: Any) -> list[str]:
    return [variant.variant_id for variant in section.variants]


def test_every_variant_a_patient_carries_is_named() -> None:
    many = [f"3-{1_000 * number}-A-G" for number in range(1, 5_102)]
    classified = {
        **dict.fromkeys(many, "Pathogenic"),
        "1-100-A-C": "Likely_pathogenic",
        "1-100-A-T": "Pathogenic/Likely_pathogenic",
        "1-200-A-G": "Pathogenic",
        "1-300-A-G": "Pathogenic",
        "1-400-A-G": "Conflicting_classifications_of_pathogenicity",
        "M-3243-A-G": "Pathogenic",
    }

    async def scenario(family: _Family) -> None:
        from backend.app.services.clinvar_release_store import insert_clinvar_rows

        assembly = family.context.assembly_name
        await insert_clinvar_rows(assembly, _RELEASE, release_rows(assembly, {"1-500-A-G": "Pathogenic"}))
        await family.write(
            *(family.variant(variant_id, "MANY") for variant_id in many),
            # The patient carries the T, the mother the C.
            family.variant("1-100-A-C,T", "ALLELES", "0/2", "0/1"),
            family.variant("1-200-A-G", "MOTHERS", "0/0", "0/1"),
            family.variant("1-300-A-G", "IMPUTED", source="glimpse2"),
            family.variant("1-400-A-G", "CONFLICT"),
            family.variant("1-500-A-G", "ONESTAR"),
            # Clair3's callset has the mother alone, the mitochondrial caller's the patient, weakly.
            family.variant("M-3243-A-G", "MITO", "0/0", "0/1"),
            family.variant("M-3243-A-G", "MITO", "0/1", "0/1", source="mutserve", filters=["LowAF"]),
        )
        section = await family.check()
        assert (section.status, section.clinvar_release, section.left_out.fewer_stars) == ("checked", "2026-12-14", 1)
        named = {variant.variant_id: variant for variant in section.variants}
        assert len(named) == len(section.variants) == len(many) + 2
        assert set(named) == {*many, "1-100-A-C,T", "M-3243-A-G"}
        patient = f"PATIENT-{family.tag}"
        assert [
            (carrier.sample, carrier.genotype, carrier.failed_filters)
            for name in ("1-100-A-C,T", "M-3243-A-G")
            for carrier in named[name].carriers
        ] == [(patient, "0/2", []), (patient, "0/1", ["LowAF"])]
        assert named["1-100-A-C,T"].clinvar.classification == "Pathogenic/Likely_pathogenic"

    _run(classified, scenario)


def test_a_patient_without_a_call_is_not_checked() -> None:
    async def scenario(family: _Family) -> None:
        patient = [f"PATIENT-{family.tag}"]
        await family.write(family.variant("1-100-A-G", "MOTHERS", "./.", "0/1"))
        section = await family.check()
        assert (section.status, section.without_calls, section.variants) == ("no_small_variants", patient, [])
        # An imputed genotype is no call.
        await family.write(family.variant("1-200-A-G", "IMPUTED", source="glimpse2"))
        section = await family.check()
        assert (section.status, section.without_calls) == ("no_small_variants", patient)
        await family.write(family.variant("1-300-A-G", "REFERENCE", "0/0", "0/1"))
        section = await family.check()
        assert (section.status, section.without_calls, section.variants) == ("checked", [], [])

    _run({"1-100-A-G": "Pathogenic"}, scenario)


# One gene per case, each known for recessive disease alone, with one copy of a pathogenic variant.
_ALONE, _SMALL, _SV, _REVIEWED = "1-1000500-A-G", "1-2000500-A-G", "1-3000500-A-G", "1-4000500-A-G"
_SECOND_CALLSET, _NO_QUALITY = "1-5000500-A-G", "1-6000500-A-G"


def test_one_recessive_copy_is_named_with_each_kind_of_second_hit() -> None:
    async def scenario(family: _Family) -> None:
        genes = {
            _ALONE: "ALONE", _SMALL: "SMALL", _SV: "SV", _REVIEWED: "REVIEWED",
            _SECOND_CALLSET: "CALLSETS", _NO_QUALITY: "NOQUALITY",
        }

        def called(record: Any, **values: Any) -> Any:
            return replace(record, calls=[replace(call, **values) for call in record.calls])

        await family.recessive(*genes.values())
        await family.write(
            *(family.variant(variant_id, gene) for variant_id, gene in genes.items()),
            family.variant("1-2000900-C-T", "SMALL"),
            # Too weakly read for the cut-offs of a second hit, but an analyst kept it.
            called(family.variant("1-4000900-C-T", "REVIEWED"), dp=4, ad=[2, 2]),
            # Too weakly read in the first callset, well in the second.
            called(family.variant("1-5000900-C-T", "CALLSETS"), dp=4, ad=[2, 2]),
            family.variant("1-5000900-C-T", "CALLSETS", source="deepvariant"),
            called(
                family.variant("1-6000900-C-T", "NOQUALITY", mother="./."), gq=None, dp=None, af=[], ad=[]
            ),
        )
        review = {"variant_id": "1-4000900-C-T", "classification": None, "tags": ["report"], "note": None}
        first = await family.check(reviews=[review])
        assert (_named(first), first.left_out.recessive_carriers) == (
            [_SMALL, _REVIEWED, _SECOND_CALLSET, _NO_QUALITY], 2
        )
        assert all(variant.second_hit.structural_variants_read for variant in first.variants)

        await family.write_deletion("SV", 3_001_000)
        # As in a sign-out: its locks are held while the SVs are indexed and that index is kept.
        lock = "SELECT pg_advisory_xact_lock(hashtext(:k))"
        await family.session.execute(text(lock), {"k": f"rs:{family.tag}"})
        transaction = family.session.get_transaction()
        section = await family.check(reviews=[review])
        assert (_named(section), section.left_out.recessive_carriers) == (
            [_SMALL, _SV, _REVIEWED, _SECOND_CALLSET, _NO_QUALITY], 1
        )
        assert [variant.second_hit.variants for variant in section.variants if variant.variant_id == _SV] == [
            ["DEL 1:3000500-3003000"]
        ]
        assert family.session.get_transaction() is transaction
        held = await family.session.execute(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted")
        )
        assert held.scalar_one() >= 1
        await family.session.rollback()

        # The same check again compares equal.
        assert await family.check(reviews=[review]) == section

    _run(
        dict.fromkeys((_ALONE, _SMALL, _SV, _REVIEWED, _SECOND_CALLSET, _NO_QUALITY), "Pathogenic"), scenario
    )


def test_a_panel_covers_the_genes_of_the_version_marked_until_it_is_deleted() -> None:
    async def scenario(family: _Family) -> None:
        await family.write(family.variant("1-100-A-G", "BEFORE"), family.variant("1-200-A-G", "AFTER"))
        panel = (
            await family.session.execute(
                text("INSERT INTO gene_panels (name, created_by) VALUES (:n, CAST(:u AS uuid)) RETURNING id::text"),
                {"n": f"panel {family.tag}", "u": family.user.id},
            )
        ).scalar_one()
        for version, gene in ((1, "BEFORE"), (2, "AFTER")):
            await family.session.execute(
                text(
                    "INSERT INTO gene_panel_versions (panel_id, version, name, gene_count, genes) "
                    "VALUES (CAST(:p AS uuid), :v, 'panel', 1, CAST(:g AS jsonb))"
                ),
                {"p": panel, "v": version, "g": json.dumps([family.gene(gene)])},
            )
        await family.session.commit()

        section = await family.check(panel={"panel_id": panel, "version": 1})
        assert (section.every_gene, _named(section), section.left_out.outside_searches) == (None, ["1-100-A-G"], 1)

        await family.session.execute(text("DELETE FROM gene_panels WHERE id = CAST(:p AS uuid)"), {"p": panel})
        await family.session.commit()
        section = await family.check(panel={"panel_id": panel, "version": 1})
        assert (section.every_gene, _named(section)) == ("panel_not_held", ["1-100-A-G", "1-200-A-G"])
        assert [(held.panel_id, held.version) for held in section.panels_not_held] == [(panel, 1)]

    _run(dict.fromkeys(("1-100-A-G", "1-200-A-G"), "Pathogenic"), scenario)


@contextmanager
def _statements() -> Iterator[list[str]]:
    """The statements sent to Postgres inside the block."""
    from backend.app.core.postgres import get_postgres_engine

    engine, sent = get_postgres_engine().sync_engine, []

    def send(_connection: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        sent.append(statement)

    event.listen(engine, "before_cursor_execute", send)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", send)


def test_many_variants_take_as_many_queries_as_a_few() -> None:
    number = 40
    variants = [f"1-{1_000_000 * gene + 500}-A-G" for gene in range(1, number + 1)]

    async def scenario(family: _Family) -> None:
        from backend.app.core.clickhouse import execute_clickhouse

        genes = [f"GENE{gene}" for gene in range(1, number + 1)]
        await family.recessive(*genes)
        await family.write_deletion(genes[0], 1_001_000)

        async def queries(count: int) -> tuple[int, int]:
            await family.write(*(family.variant(variants[n], genes[n]) for n in range(count)))
            await family.check()  # builds the SV index
            label = f"known-pathogenic-{family.tag}-{count}"
            with _statements() as sent:
                section = await measured(label, family.check())
            assert (len(section.variants), section.left_out.recessive_carriers) == (1, count - 1)
            await execute_clickhouse("SYSTEM FLUSH LOGS")
            [(read,)] = await execute_clickhouse(
                "SELECT count() FROM system.query_log WHERE type = 'QueryFinish' AND log_comment = %(label)s",
                {"label": label},
            )
            return len(sent), int(read)

        few, many = await queries(2), await queries(number)
        assert few == many
        assert few[0] > 0 and few[1] > 0

    _run(dict.fromkeys(variants, "Pathogenic"), scenario)
