"""How many other families in CoGA carry a family's SV, its breakpoints a little apart.

Two checks, in ClickHouse, on SVs written to the SV tables of an assembly of their own:

* The count (``sv_cohort_recurrence.structural_recurrence_counts``) equals a count by the rule
  itself, pair by pair in Python, over seeded random SVs: spans from 50 bp to 5 Mb with ends
  moved around the 80 % overlap, insertions and breakends around 1 kb, their mates moved too,
  each kind under its subtypes and its other names, carriers, non-carriers and no-calls, and
  embryos, whose calls count for no family. The join only meets SVs in bins near each other:
  this shows it never misses a match.
* The SV search (``get_family_structural_variants_page``): each SV of the list, the ranked
  list and the export carries its count, the genome track none, and ``max_other_families``
  leaves out an SV more other families carry, in the count and in the list alike; a family
  whose only carriers are embryos does not carry it, and an embryo is no sample that does.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any
from uuid import uuid4

import pytest

pytestmark = pytest.mark.integration

# An assembly of its own, so no other test's SVs count.
_ASSEMBLY = "SVRECURRENCE"
_LOSS_TYPES = ("DEL", "DEL:ME", "LOSS", "CNV_LOSS")
_GAIN_TYPES = ("DUP", "DUP:TANDEM", "GAIN", "CNV_GAIN")
_SPAN_TYPES = (*_LOSS_TYPES, *_GAIN_TYPES, "INV", "CNV")
_BREAKEND_TYPES = ("BND", "TRA")


def _sv(
    variant_id: str,
    sv_type: str,
    chrom: str,
    start: int,
    end: int,
    calls: dict[str, str],
    *,
    mate: tuple[str, int] | None = None,
) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    return StructuralVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=start, end=end, sv_type=sv_type,
        source="sniffles", remote_chr=mate[0] if mate else None, remote_start=mate[1] if mate else None,
        remote_end=mate[1] if mate else None, sv_len=None, filters=["PASS"], gene_symbols=[], annotations=[{}],
        calls=[
            StructuralVariantCall(sample=sample, gt=gt, qual=30.0, read_support=10, filter="PASS")
            for sample, gt in calls.items()
        ],
    )


def _kind(sv_type: str) -> str:
    kind = sv_type.strip().upper().split(":")[0]
    if kind in {"DEL", "LOSS", "CNV_LOSS"}:
        return "DEL"
    if kind in {"DUP", "GAIN", "CNV_GAIN"}:
        return "DUP"
    return "BND" if kind in {"BND", "TRA"} else kind


def _same_sv(a: Any, b: Any) -> bool:
    """The rule, as the module states it, for one pair."""
    if a.chr != b.chr or _kind(a.sv_type) != _kind(b.sv_type):
        return False
    if _kind(a.sv_type) in {"INS", "BND"}:
        return (
            abs(a.start - b.start) <= 1_000
            and (a.remote_chr or "") == (b.remote_chr or "")
            and abs((a.remote_start or 0) - (b.remote_start or 0)) <= 1_000
        )
    first_a, last_a = sorted((a.start, a.end))
    first_b, last_b = sorted((b.start, b.end))
    overlap = min(last_a, last_b) - max(first_a, first_b) + 1
    return 5 * overlap >= 4 * max(last_a - first_a + 1, last_b - first_b + 1)


def _carriers(record: Any) -> set[str]:
    return {call.sample for call in record.calls if call.gt in {"0/1", "1/1", "1|0", "1"}}


def _random_cohort(seed: int) -> tuple[list[Any], dict[str, list[Any]]]:
    """The family's SVs and the other families' SVs near them: each a copy of one of the
    family's, its ends, breakpoint or mate moved by up to a third of the span or 1.5 kb, now and
    then of another kind or chromosome, carried or not."""
    rng = random.Random(seed)
    family: list[Any] = []
    for index in range(60):
        chrom = rng.choice(["1", "2", "X"])
        start = rng.randint(1_000, 200_000_000)
        if index % 3:
            sv_type = rng.choice(_SPAN_TYPES)
            length = int(10 ** rng.uniform(1.7, 6.7))
            family.append(_sv(f"f{index}", sv_type, chrom, start, start + length - 1, {"PROBAND": "0/1"}))
        else:
            sv_type = rng.choice(("INS", *_BREAKEND_TYPES))
            mate = (rng.choice(["3", "7"]), rng.randint(1_000, 100_000_000)) if sv_type != "INS" else None
            family.append(_sv(f"f{index}", sv_type, chrom, start, start, {"PROBAND": "0/1"}, mate=mate))
    others: dict[str, list[Any]] = {}
    genotypes = ["0/1", "1/1", "0/0", "./.", "1|0"]
    for name in ("O1", "O2", "O3", "O4", "O5", "O6"):
        rows = []
        for index, base in enumerate(family):
            if rng.random() < 0.3:
                continue
            kind = _kind(base.sv_type)
            sv_type = base.sv_type
            if rng.random() < 0.15:
                sv_type = rng.choice(_SPAN_TYPES if kind not in {"INS", "BND"} else ("INS", *_BREAKEND_TYPES))
            elif kind == "DEL":
                sv_type = rng.choice(_LOSS_TYPES)
            elif kind == "DUP":
                sv_type = rng.choice(_GAIN_TYPES)
            elif kind == "BND":
                sv_type = rng.choice(_BREAKEND_TYPES)
            chrom = base.chr if rng.random() > 0.05 else "2" if base.chr != "2" else "1"
            calls = {sample: rng.choice(genotypes) for sample in rng.sample(["PROBAND", "MOTHER", "FATHER"], rng.randint(1, 3))}
            if kind in {"INS", "BND"}:
                start = max(1, base.start + rng.randint(-1_500, 1_500))
                mate = None
                if base.remote_chr is not None:
                    mate_chrom = base.remote_chr if rng.random() > 0.1 else "8"
                    mate = (mate_chrom, max(1, base.remote_start + rng.randint(-1_500, 1_500)))
                rows.append(_sv(f"{name}-{index}", sv_type, chrom, start, start, calls, mate=mate))
            else:
                length = base.end - base.start + 1
                shift = int(length * 0.34)
                start = max(1, base.start + rng.randint(-shift, shift))
                end = max(start, base.end + rng.randint(-shift, shift))
                rows.append(_sv(f"{name}-{index}", sv_type, chrom, start, end, calls))
        others[name] = rows
    return family, others


def test_the_count_matches_the_rule_pair_by_pair() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client, execute_clickhouse
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        insert_structural_variant_records,
    )
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall
    from backend.app.services.sv_cohort_recurrence import structural_recurrence_counts, uncounted_carrier

    family, others = _random_cohort(seed=20261201)
    family_uuid = str(uuid4())
    other_uuids = {name: str(uuid4()) for name in others}
    project = str(uuid4())
    # O2's and O5's embryo carries each of their SVs: where it is the only carrier, the family
    # carries none, and it is never a sample that does.
    for name in ("O2", "O5"):
        for row in others[name]:
            row.calls.append(StructuralVariantCall(sample="EMB1", gt="0/1", qual=30.0, read_support=10, filter="PASS"))
    uncounted = [uncounted_carrier(other_uuids[name], "EMB1") for name in ("O2", "O5")]

    def counted(record: Any) -> set[str]:
        return _carriers(record) - {"EMB1"}

    expected: dict[str, tuple[int, int]] = {}
    for record in family:
        matching = [
            (name, other) for name, rows in others.items() for other in rows
            if counted(other) and _same_sv(record, other)
        ]
        families = {name for name, _other in matching}
        samples = {(name, sample) for name, other in matching for sample in counted(other)}
        if families:
            expected[record.variant_id] = (len(families), len(samples))
    # The seed leaves SVs matched by several families, by one and by none.
    assert {count for count, _samples in expected.values()} >= {1, 2, 3}
    assert len(expected) < len(family)

    async def _run() -> dict[str, tuple[int, int]]:
        try:
            await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], family)
            for name, rows in others.items():
                # One family under two projects counts once.
                await insert_structural_variant_records(_ASSEMBLY, other_uuids[name], [project, str(uuid4())], rows)
            params: dict[str, Any] = {"family_guid": family_uuid}
            counts = structural_recurrence_counts(
                _ASSEMBLY, ["e.family_guid = %(family_guid)s", "e.sign = 1"], uncounted=uncounted, params=params
            )
            rows = await execute_clickhouse(
                f"SELECT any(e.variantId), c.other_families, c.other_samples FROM ({counts}) AS c"
                f" INNER JOIN {_entries()} AS e ON e.key = c.key GROUP BY c.key, c.other_families, c.other_samples",
                params,
            )
            return {str(variant_id): (int(families), int(samples)) for variant_id, families, samples in rows}
        finally:
            for uuid in (family_uuid, *other_uuids.values()):
                await delete_family_structural_variants(_ASSEMBLY, uuid)
            await close_clickhouse_client()

    assert asyncio.run(_run()) == expected


def _entries() -> str:
    from backend.app.services.clickhouse_variant_ids import _structural_table_name

    return _structural_table_name(_ASSEMBLY, "entries")


def test_the_sv_search_shows_and_filters_on_the_count(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.schemas import SvRecurrenceOut
    from backend.app.services.clickhouse_family_variants import (
        export_family_structural_variants,
        get_family_structural_variants_page,
    )
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        insert_structural_variant_records,
    )
    from backend.app.services.family_metadata_context import FamilyMetadataContext
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.tests._sv_fakes import stub_sv_postgres_lookups

    family_uuid = str(uuid4())
    project = str(uuid4())
    context = FamilyMetadataContext(
        family_uuid=family_uuid, family_id="FAM-SV-RECURRENCE", project_ids=[project],
        sample_rows=[{"sample_id": "PROBAND"}],
        sample_uuid_to_name={"PROBAND": "PROBAND"}, sample_name_to_uuid={"PROBAND": "PROBAND"},
        affected_sample_names=["PROBAND"], assembly_id=str(uuid4()), assembly_name=_ASSEMBLY,
    )
    carrier = {"PROBAND": "0/1"}
    family = [
        # 100 kb: two families carry it (one called a DEL:ME, by two of its samples); a
        # deletion 30 kb longer overlaps it by 77 %, a duplication over it is another kind,
        # and a family without an alt call does not carry it.
        _sv("sv-deletion", "DEL", "1", 1_000_000, 1_100_000, carrier),
        # One family's insertion lies 900 bp away; another's 1.2 kb.
        _sv("sv-insertion", "INS", "2", 500_000, 500_000, carrier),
        # Two families' breakends lie near it with their mates near its mate (one a TRA);
        # another's mate is on another chromosome.
        _sv("sv-breakend", "BND", "3", 2_000_000, 2_000_000, carrier, mate=("7", 9_000_000)),
        # A CNV only another CNV matches.
        _sv("sv-alone", "CNV", "5", 1, 5_000_000, carrier),
        # Matches that start in the bin beside the SV's (``_BIN_KEYS``): an insertion 700 bp
        # away, across the edge of a 1 kb bin (1,049,000), and a 10 kb deletion, in bins of
        # 8,192 bases, across 2,097,152, overlapped by exactly 80 %; one overlapped by a base
        # less is not the same SV.
        _sv("sv-insertion-at-boundary", "INS", "9", 1_048_800, 1_048_800, carrier),
        _sv("sv-deletion-at-boundary", "DEL", "6", 2_096_000, 2_105_999, carrier),
    ]
    others = {
        "O1": [
            # Its embryo, which carries it too, is no sample of theirs that counts.
            _sv("o1-del", "DEL", "1", 1_010_000, 1_105_000, {"PROBAND": "0/1", "EMB1": "0/1"}),
            _sv("o1-ins", "INS", "2", 500_900, 500_900, carrier),
            _sv("o1-ins-boundary", "INS", "9", 1_049_500, 1_049_500, carrier),
            _sv("o1-del-boundary", "DEL", "6", 2_098_000, 2_107_999, carrier),
        ],
        "O2": [
            _sv("o2-del", "DEL", "1", 1_000_000, 1_130_000, carrier),
            _sv("o2-ins", "INS", "2", 501_200, 501_200, carrier),
            _sv("o2-bnd", "BND", "3", 2_000_400, 2_000_400, carrier, mate=("7", 9_000_500)),
            _sv("o2-del-cnv", "DEL", "5", 1, 5_000_000, carrier),
        ],
        "O3": [
            _sv("o3-dup", "DUP", "1", 1_000_000, 1_100_000, carrier),
            _sv("o3-bnd", "BND", "3", 2_000_100, 2_000_100, carrier, mate=("8", 9_000_000)),
            _sv("o3-del-boundary", "DEL", "6", 2_098_001, 2_108_000, carrier),
        ],
        "O4": [
            _sv("o4-del", "DEL:ME", "1", 1_000_000, 1_100_000, {"MOTHER": "0/1", "FATHER": "1/1", "CHILD": "0/0"}),
            _sv("o4-tra", "TRA", "3", 1_999_500, 1_999_500, carrier, mate=("7", 8_999_800)),
        ],
        "O5": [_sv("o5-del", "DEL", "1", 1_000_000, 1_100_000, {"PROBAND": "0/0", "MOTHER": "./."})],
        # Only its embryos carry them: a PGT family's aneuploidy or CNV, which carries nothing for
        # the count.
        "O6": [
            _sv("o6-del", "DEL", "1", 1_000_000, 1_100_000, {"EMB1": "0/1", "EMB2": "0/1", "MOTHER": "0/0"}),
            _sv("o6-ins", "INS", "2", 500_100, 500_100, {"EMB1": "0/1"}),
        ],
    }
    other_uuids = {name: str(uuid4()) for name in others}
    expected = {
        "sv-deletion": SvRecurrenceOut(other_families=2, other_samples=3),
        "sv-insertion": SvRecurrenceOut(other_families=1, other_samples=1),
        "sv-breakend": SvRecurrenceOut(other_families=2, other_samples=2),
        "sv-alone": SvRecurrenceOut(other_families=0, other_samples=0),
        "sv-insertion-at-boundary": SvRecurrenceOut(other_families=1, other_samples=1),
        "sv-deletion-at-boundary": SvRecurrenceOut(other_families=1, other_samples=1),
    }

    from backend.app.services.sv_cohort_recurrence import uncounted_carrier

    embryos = [uncounted_carrier(other_uuids["O1"], "EMB1")] + [
        uncounted_carrier(other_uuids["O6"], sample) for sample in ("EMB1", "EMB2")
    ]
    stub_sv_postgres_lookups(monkeypatch, embryos=embryos)

    async def search(**options: Any) -> Any:
        max_other_families = options.pop("max_other_families", None)
        return await get_family_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=context,
            page=1,
            page_size=100,
            filters=StructuralVariantQueryFilters(page=1, page_size=100, max_other_families=max_other_families),
            **options,
        )

    def shown(page: Any) -> dict[str, SvRecurrenceOut | None]:
        return {str(variant.id): variant.sv_recurrence for variant in page.variants}

    async def _run() -> dict[str, Any]:
        try:
            await insert_structural_variant_records(_ASSEMBLY, family_uuid, [project], family)
            for name, rows in others.items():
                await insert_structural_variant_records(_ASSEMBLY, other_uuids[name], [project], rows)
            export = await export_family_structural_variants(None, context=context)  # type: ignore[arg-type]
            at_most_one = await search(max_other_families=1)
            return {
                "list": shown(await search()),
                "ranked": shown(await search(prioritize=True)),
                "export": {str(variant.id): variant.sv_recurrence for variant in export.rows},
                "track": shown(await search(track_mode=True)),
                "at most one": (at_most_one.total, shown(at_most_one)),
                "at most one, ranked": shown(await search(max_other_families=1, prioritize=True)),
                "none": shown(await search(max_other_families=0)),
            }
        finally:
            for uuid in (family_uuid, *other_uuids.values()):
                await delete_family_structural_variants(_ASSEMBLY, uuid)
            await close_clickhouse_client()

    answers = asyncio.run(_run())
    assert answers["list"] == expected
    assert answers["ranked"] == expected
    assert answers["export"] == expected
    # The genome track reads no count.
    assert answers["track"] == {variant_id: None for variant_id in expected}
    kept = {variant_id: count for variant_id, count in expected.items() if count.other_families <= 1}
    assert answers["at most one"] == (len(kept), kept)
    assert answers["at most one, ranked"] == kept
    assert answers["none"] == {"sv-alone": expected["sv-alone"]}
