"""The gain and loss calls CoGA makes from WisecondorX's and QDNAseq's segments (``segment_calls``).

A segment is a run of a sample's stored segment rows on one chromosome at one log2 ratio. It is
called against the level the sample's usual copies read at: 0 on the autosomes; on chrX and chrY
0 for WisecondorX (a same-sex reference), and for QDNAseq (two copies) the level the sample's own
chrY says (XY: −1 on both; XX: 0 on chrX, no chrY call). A segment of at least the minimum length
is a DUP above the gain bound and a DEL below the loss bound, the bounds an admin's QC thresholds
or their provisional values. Synthetic IDs throughout.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.app.schemas import SvGeneOverlapBase
from backend.app.services import family_package_common, family_package_datasets_copy_number, segment_calls
from backend.app.services.family_package_dataset_job import DatasetImportJob
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.segment_calls import (
    GAIN_BOUND,
    LOSS_BOUND,
    MIN_LENGTH_BOUND,
    PROVISIONAL,
    QDNASEQ_SOURCE,
    SEGMENT_CALL_GENOTYPE,
    WISECONDORX_SOURCE,
    Segment,
    SegmentCallBounds,
    expected_log2,
    join_segment_rows,
    karyotype,
    resolve_segment_call_bounds,
    segment_call_extra,
    segment_calls_record,
)

MB = 1_000_000
BIN = MB // 2

BOUNDS = SegmentCallBounds(
    gain_log2=0.35,
    loss_log2=-0.35,
    min_length_kb=10.0,
    profiles={GAIN_BOUND: PROVISIONAL, LOSS_BOUND: PROVISIONAL, MIN_LENGTH_BOUND: PROVISIONAL},
)


def _bins(chrom: str, first: int, count: int, ratio: float) -> list[dict[str, Any]]:
    """QDNAseq's stored segment rows of ``count`` 0.5-Mb bins from bin ``first``, at ``ratio``."""
    return [
        {"chr": chrom, "start": index * BIN + 1, "end": (index + 1) * BIN, "value": ratio}
        for index in range(first, first + count)
    ]


def _segment(chrom: str, start: int, end: int, ratio: float) -> dict[str, Any]:
    """A WisecondorX segment row, one row per segment."""
    return {"chr": chrom, "start": start, "end": end, "value": ratio}


def _called(
    rows: list[dict[str, Any]],
    *,
    source: str = QDNASEQ_SOURCE,
    bounds: SegmentCallBounds = BOUNDS,
    assembly_name: str = "GRCh38",
):
    return [
        (record.chr, record.start, record.end, record.sv_type)
        for record in segment_calls.segment_calls(
            {"EMB1": rows}, source=source, bounds=bounds, assembly_name=assembly_name
        )
    ]


def test_bins_at_one_ratio_are_one_segment_across_a_filtered_gap() -> None:
    # Bins 0-3 at one ratio, 4-5 filtered out (not stored), 6-7 at the same ratio: one segment.
    rows = _bins("1", 0, 4, 0.58) + _bins("1", 6, 2, 0.58)
    assert join_segment_rows(rows) == [Segment("1", 1, 4 * MB, 0.58)]


def test_a_new_ratio_or_chromosome_starts_a_new_segment() -> None:
    rows = _bins("1", 0, 2, 0.0) + _bins("1", 2, 2, -1.0) + _bins("2", 0, 2, -1.0)
    assert [(s.chrom, s.start, s.log2_ratio) for s in join_segment_rows(rows)] == [
        ("1", 1, 0.0),
        ("1", MB + 1, -1.0),
        ("2", 1, -1.0),
    ]


def test_an_autosomal_segment_beyond_a_bound_is_a_dup_or_a_del() -> None:
    rows = _bins("21", 0, 4, 0.58) + _bins("13", 0, 4, -1.0) + _bins("1", 0, 4, 0.2) + _bins("2", 0, 4, -0.2)
    assert sorted(_called(rows)) == [("13", 1, 2 * MB, "DEL"), ("21", 1, 2 * MB, "DUP")]


def test_a_segment_at_a_bound_is_not_called() -> None:
    # The views colour a gain above +0.35 and a loss below −0.35; the calls compare alike.
    assert _called(_bins("1", 0, 2, 0.35) + _bins("2", 0, 2, -0.35)) == []
    # Against an XY sample's −1 on chrX too: −1.35 less −1 is the bound, not just past it in
    # floating point.
    chr_y = _bins("Y", 0, 4, -1.1)
    assert _called(_bins("X", 6, 6, -1.35) + chr_y) == []
    assert _called(_bins("X", 6, 6, -0.65) + chr_y) == []
    assert _called(_bins("X", 6, 6, -1.36) + chr_y) == [("X", 3 * MB + 1, 6 * MB, "DEL")]


def test_a_segment_shorter_than_the_minimum_length_is_not_called() -> None:
    # Its length by the SV list's rule, END − POS, as the list shows the call's.
    rows = [_segment("1", 100_000, 109_999, -1.0), _segment("2", 100_000, 110_000, -1.0)]
    assert _called(rows, source=WISECONDORX_SOURCE) == [("2", 100_000, 110_000, "DEL")]


def test_an_admins_bounds_decide_the_calls() -> None:
    strict = SegmentCallBounds(gain_log2=0.5, loss_log2=-0.8, min_length_kb=1500.0, profiles={})
    rows = _bins("21", 0, 4, 0.45) + _bins("13", 0, 4, -1.0) + _bins("18", 0, 2, -1.0)
    assert _called(rows, bounds=strict) == [("13", 1, 2 * MB, "DEL")]


def test_a_qdnaseq_xy_sample_reads_its_sex_chromosomes_at_one_copy() -> None:
    # chrX past PAR1 (GRCh38: to 2,781,479) and chrY at −1 against two copies: one copy each.
    xy = _bins("X", 6, 6, -1.0) + _bins("Y", 0, 4, -1.1)
    assert karyotype(join_segment_rows(xy)) == "XY"
    assert _called(xy) == []
    # 47,XXY: chrX at 0 is one copy more than an XY sample's usual one.
    assert _called(_bins("X", 6, 6, 0.0) + _bins("Y", 0, 4, -1.1)) == [("X", 3 * MB + 1, 6 * MB, "DUP")]


def test_a_qdnaseq_xy_sample_reads_chrx_s_pars_at_two_copies() -> None:
    # The reference masks chrY's PARs, so a male's two copies of PAR1 read on chrX at 0, the
    # rest of chrX at −1. The bin across PAR1's edge goes with either segment: no call.
    chr_y = _bins("Y", 0, 4, -1.1)
    assert _called(_bins("X", 0, 5, 0.0) + _bins("X", 5, 7, -1.0) + chr_y) == []
    assert _called(_bins("X", 0, 6, 0.0) + _bins("X", 6, 6, -1.0) + chr_y) == []
    # 47,XXY: three copies of PAR1, two of the rest.
    assert _called(_bins("X", 0, 5, 0.58) + _bins("X", 5, 7, 0.0) + chr_y) == [
        ("X", 1, 5 * MB // 2, "DUP"),
        ("X", 5 * MB // 2 + 1, 6 * MB, "DUP"),
    ]
    # A loss of one copy of PAR1 (SHOX): chrX at −1 throughout, cut at PAR1's edge.
    assert _called(_bins("X", 0, 12, -1.0) + chr_y) == [("X", 1, 2_781_479, "DEL")]


def test_a_qdnaseq_xy_sample_gets_no_chrx_call_where_the_pars_are_not_known() -> None:
    xxy = _bins("X", 0, 5, 0.58) + _bins("X", 5, 7, 0.0) + _bins("Y", 0, 4, -1.1) + _bins("21", 0, 4, 0.58)
    assert _called(xxy, assembly_name="CanFam3.1") == [("21", 1, 2 * MB, "DUP")]


def test_a_qdnaseq_xx_sample_reads_its_chrx_at_two_copies_and_no_chry() -> None:
    xx = _bins("X", 0, 6, 0.0) + _bins("Y", 0, 4, -12.0)
    assert karyotype(join_segment_rows(xx)) == "XX"
    assert _called(xx) == []
    # 45,X: chrX at −1 with no chrY is one copy less than an XX sample's two.
    assert _called(_bins("X", 0, 6, -1.0) + _bins("Y", 0, 4, -12.0)) == [("X", 1, 3 * MB, "DEL")]


def test_the_karyotype_reads_the_median_of_the_chry_bases() -> None:
    # A short present stretch does not make a sample XY: most of its chrY is absent.
    rows = _bins("Y", 0, 1, -1.0) + _bins("Y", 1, 5, -11.0)
    assert karyotype(join_segment_rows(rows)) == "XX"
    assert karyotype(join_segment_rows(_bins("X", 0, 2, 0.0))) is None


def test_a_qdnaseq_sample_without_chry_gets_no_sex_chromosome_call() -> None:
    assert _called(_bins("X", 0, 6, -1.0) + _bins("21", 0, 4, 0.58)) == [("21", 1, 2 * MB, "DUP")]


def test_wisecondorx_reads_the_sex_chromosomes_against_its_same_sex_reference() -> None:
    rows = [_segment("X", 0, 3 * MB, -0.05), _segment("Y", 0, 2 * MB, 0.1), _segment("X", 4 * MB, 6 * MB, -0.9)]
    assert _called(rows, source=WISECONDORX_SOURCE) == [("X", 4 * MB, 6 * MB, "DEL")]


@pytest.mark.parametrize(
    ("chrom", "source", "sex", "in_par", "level"),
    [
        ("7", QDNASEQ_SOURCE, None, False, 0.0),
        ("X", QDNASEQ_SOURCE, "XY", False, -1.0),
        ("X", QDNASEQ_SOURCE, "XY", True, 0.0),
        ("Y", QDNASEQ_SOURCE, "XY", False, -1.0),
        ("X", QDNASEQ_SOURCE, "XX", False, 0.0),
        ("X", QDNASEQ_SOURCE, "XX", True, 0.0),
        ("Y", QDNASEQ_SOURCE, "XX", False, None),
        ("X", QDNASEQ_SOURCE, None, False, None),
        ("X", WISECONDORX_SOURCE, None, False, 0.0),
        ("Y", WISECONDORX_SOURCE, None, False, 0.0),
        ("MT", QDNASEQ_SOURCE, "XY", False, None),
        ("GL000220.1", WISECONDORX_SOURCE, None, False, None),
    ],
)
def test_the_level_each_chromosome_is_read_against(
    chrom: str, source: str, sex: Any, in_par: bool, level: float | None
) -> None:
    assert expected_log2(chrom, reference=segment_calls.SEGMENT_CALLERS[source], sex=sex, in_par=in_par) == level


def test_a_call_states_no_zygosity_and_keeps_its_segment_and_bounds() -> None:
    [record] = segment_calls.segment_calls(
        {"EMB1": _bins("X", 6, 6, 0.0) + _bins("Y", 0, 4, -1.1)},
        source=QDNASEQ_SOURCE,
        bounds=BOUNDS,
        assembly_name="GRCh38",
    )
    assert (record.source, record.sv_len, record.gene_symbols) == (QDNASEQ_SOURCE, None, [])
    [call] = record.calls
    assert (call.sample, call.gt, call.copy_number) == ("EMB1", SEGMENT_CALL_GENOTYPE, None)
    assert record.annotations == [
        {
            "source": QDNASEQ_SOURCE,
            "sample": "EMB1",
            "segment": {
                "log2_ratio": 0.0,
                "expected_log2": -1.0,
                "karyotype": "XY",
                "gain_log2": 0.35,
                "loss_log2": -0.35,
                "min_length_kb": 10.0,
                "bound_profiles": dict(BOUNDS.profiles),
            },
        }
    ]


_EVERY_AUTOSOME = [row for number in range(1, 23) for row in _bins(str(number), 0, 4, 0.0)]


@pytest.mark.parametrize(
    ("source", "sex_chromosomes", "karyotype_read", "unread"),
    [
        # A male's and a female's own chrY tell QDNAseq what to read chrX against.
        (QDNASEQ_SOURCE, _bins("X", 0, 4, -1.0) + _bins("Y", 0, 4, -1.0), "XY", []),
        (QDNASEQ_SOURCE, _bins("X", 0, 4, 0.0) + _bins("Y", 0, 4, -6.0), "XX", []),
        # Without a chrY, neither sex chromosome can be read.
        (QDNASEQ_SOURCE, _bins("X", 0, 4, 0.0), None, ["X", "Y"]),
        # WisecondorX reads an embryo against its own sex, and a female's file holds no chrY.
        (WISECONDORX_SOURCE, _bins("X", 0, 4, 0.0), None, []),
        (WISECONDORX_SOURCE, [], None, ["X", "Y"]),
    ],
)
def test_the_record_names_the_chromosomes_no_call_could_be_made_on(
    source: str, sex_chromosomes: list[dict[str, Any]], karyotype_read: str | None, unread: list[str]
) -> None:
    def record(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return segment_calls_record(rows, source=source, bounds=BOUNDS, assembly_name="GRCh38", calls=2)

    assert record(_EVERY_AUTOSOME + sex_chromosomes) == {
        "calls": 2,
        "karyotype": karyotype_read,
        "unread_chromosomes": unread,
        "gain_log2": 0.35,
        "loss_log2": -0.35,
        "min_length_kb": 10.0,
        "bound_profiles": BOUNDS.profiles,
    }
    # A chromosome the caller's file leaves out, in karyotype order.
    without = [row for row in _EVERY_AUTOSOME if row["chr"] not in ("2", "10")] + sex_chromosomes
    assert record(without)["unread_chromosomes"] == ["2", "10", *unread]


def test_a_male_on_an_assembly_whose_pars_are_not_known_has_an_unread_chrx() -> None:
    rows = _EVERY_AUTOSOME + _bins("X", 0, 4, -1.0) + _bins("Y", 0, 4, -1.0)
    record = segment_calls_record(rows, source=QDNASEQ_SOURCE, bounds=BOUNDS, assembly_name="CanFam3.1", calls=0)
    assert record["unread_chromosomes"] == ["X"]


def test_the_sv_row_shows_each_samples_segment_and_the_bounds() -> None:
    records = segment_calls.segment_calls(
        {"EMB1": _bins("13", 0, 4, -1.0), "EMB2": _bins("13", 0, 4, -0.98)},
        source=QDNASEQ_SOURCE,
        bounds=BOUNDS,
        assembly_name="GRCh38",
    )
    annotations = [annotation for record in records for annotation in record.annotations]
    assert segment_call_extra(annotations) == {
        "segment_calls": ["EMB1: log2 ratio -1.00 against 0", "EMB2: log2 ratio -0.98 against 0"],
        "segment_call_bounds": (
            "DUP above +0.35 (provisional); DEL below -0.35 (provisional); at least 10 kb (provisional)"
        ),
    }
    assert segment_call_extra([{"source": "hificnv", "info": {}}]) == {}


@pytest.mark.asyncio
async def test_the_bounds_are_the_admins_where_set_and_provisional_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    async def thresholds(_session: Any, *, family_uuid: str, analysis: str | None) -> dict[str, Any]:
        seen.update(family_uuid=family_uuid, analysis=analysis)
        return {
            "profiles": [],
            "thresholds": {
                GAIN_BOUND: {"warn_value": None, "error_value": 0.5, "error_profile_key": "pgt"},
                LOSS_BOUND: {"warn_value": -0.2, "error_value": None, "error_profile_key": None},
            },
        }

    monkeypatch.setattr(segment_calls, "resolve_analysis_qc_thresholds", thresholds)
    bounds = await resolve_segment_call_bounds(object(), family_uuid="fam-uuid", analysis="pgt")  # type: ignore[arg-type]
    assert seen == {"family_uuid": "fam-uuid", "analysis": "pgt"}
    # Only an error bound makes a call; a warning bound alone leaves the provisional value.
    assert bounds == SegmentCallBounds(
        gain_log2=0.5,
        loss_log2=-0.35,
        min_length_kb=10.0,
        profiles={GAIN_BOUND: "pgt", LOSS_BOUND: PROVISIONAL, MIN_LENGTH_BOUND: PROVISIONAL},
    )


class _FamilyContext:
    family_uuid = "fam-uuid"
    assembly_id = "assembly-uuid"
    assembly_name = "GRCh38"
    project_ids = ["p1"]
    sample_uuid_to_name = {"uuid-MOTHER": "MOTHER"}


class _SampleContext:
    def __init__(self, sample_uuid: str) -> None:
        self.sample_uuid = sample_uuid


def _job() -> DatasetImportJob:
    return DatasetImportJob(
        session=object(),  # type: ignore[arg-type]
        bundle=family_package_common.FamilyPackageBundle(
            root=Path("."),
            manifest=family_package_common.PackageManifest(schema_version=1),
            ped=family_package_common.ParsedPed(family_ids=[], members=[], sample_ids=[], text=""),
            kept_manifest_text="{}",
        ),
        dataset=None,  # type: ignore[arg-type]
        summary=None,  # type: ignore[arg-type]
        family_context=_FamilyContext(),  # type: ignore[arg-type]
        sample_contexts={"EMB1": _SampleContext("uuid-EMB1")},  # type: ignore[dict-item]
        conflict_mode="update",
    )


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The stores the import's calls read and write, faked: every family sample's segments, the
    family's stored calls, the lock, the assembly's transcripts (none) and the replace."""
    state: dict[str, Any] = {"stored_calls": 0, "replaced": None, "locked": None, "fetched": None, "genes": {}, "records": {}}

    async def count(*_args: Any, **kwargs: Any) -> int:
        return state["stored_calls"]

    async def lock(_session: Any, family_uuid: str, kinds: Any, *, samples: Any) -> None:
        state["locked"] = (family_uuid, list(kinds), sorted(samples))

    async def fetch(assembly: str, **kwargs: Any) -> list[dict[str, Any]]:
        state["fetched"] = kwargs
        return [
            {"sample_uuid": "uuid-EMB1", **row} for row in _bins("21", 0, 4, 0.58)
        ] + [{"sample_uuid": "uuid-MOTHER", **row} for row in _bins("21", 0, 4, 0.0)]

    async def bounds(_session: Any, *, family_uuid: str, analysis: str | None) -> SegmentCallBounds:
        state["bounds_for"] = (family_uuid, analysis)
        return BOUNDS

    async def locations(_session: Any, *, assembly_id: str, records: Any) -> dict[str, SvGeneLocation]:
        state["located"] = (assembly_id, [record.variant_id for record in records])
        return {
            record.variant_id: SvGeneLocation("exonic", [_overlap(gene) for gene in state["genes"][record.chr]])
            for record in records
            if record.chr in state["genes"]
        }

    async def replace(assembly: str, family_uuid: str, project_ids: Any, records: Any, *, source: str) -> None:
        state["replaced"] = (family_uuid, list(project_ids), [(r.chr, r.sv_type) for r in records], source)
        state["gene_symbols"] = [record.gene_symbols for record in records]

    async def keep(_session: Any, *, sample_uuid: str, source: str, record: Any) -> None:
        state["records"][sample_uuid] = (source, record["calls"], record["gain_log2"])

    module = family_package_datasets_copy_number
    monkeypatch.setattr(module, "count_family_structural_variants", count)
    monkeypatch.setattr(module, "lock_family_variant_writes", lock)
    monkeypatch.setattr(module, "fetch_interval_track_rows", fetch)
    monkeypatch.setattr(module, "resolve_segment_call_bounds", bounds)
    monkeypatch.setattr(module, "fetch_sv_gene_locations", locations)
    monkeypatch.setattr(module, "replace_family_structural_variants", replace)
    monkeypatch.setattr(module, "store_segment_calls_record", keep)
    return state


def _overlap(gene: str) -> SvGeneOverlapBase:
    return SvGeneOverlapBase(
        gene=gene, transcript_id=f"{gene}-201", mane_select=True, exon_count=3, exons=[1, 2, 3], whole_transcript=True,
        ends_inside=0, covers_five_prime_end=True,
    )


@pytest.mark.asyncio
async def test_an_import_calls_every_family_samples_stored_segments(store: dict[str, Any]) -> None:
    assert await family_package_datasets_copy_number._replace_segment_calls(_job(), source=QDNASEQ_SOURCE, segments_stored=True) == 1
    # The family's samples and the package's, under the lock, before the read.
    assert store["locked"] == ("fam-uuid", ["structural_variants"], ["uuid-EMB1", "uuid-MOTHER"])
    assert store["fetched"]["track_type"] == "segments"
    assert store["fetched"]["source"] == QDNASEQ_SOURCE
    assert sorted(store["fetched"]["sample_uuids"]) == ["uuid-EMB1", "uuid-MOTHER"]
    assert store["replaced"] == ("fam-uuid", ["p1"], [("21", "DUP")], QDNASEQ_SOURCE)
    # With the bounds of the analysis the package is of.
    assert store["bounds_for"] == ("fam-uuid", _job().analysis)
    # Every sample keeps what its calls were made with: also the mother, in whom nothing was called.
    assert store["records"] == {
        "uuid-EMB1": (QDNASEQ_SOURCE, 1, 0.35),
        "uuid-MOTHER": (QDNASEQ_SOURCE, 0, 0.35),
    }


@pytest.mark.asyncio
async def test_a_call_names_the_genes_the_assemblys_transcripts_place_it_over(store: dict[str, Any]) -> None:
    # A segment caller annotates no gene: without the genes, the CNV classification would read a
    # trisomy as overlapping none (ClinGen 1B).
    store["genes"] = {"21": ["APP", "SOD1"]}
    assert await family_package_datasets_copy_number._replace_segment_calls(_job(), source=QDNASEQ_SOURCE, segments_stored=True) == 1
    assert store["located"][0] == "assembly-uuid"
    assert store["gene_symbols"] == [["APP", "SOD1"]]
    # An assembly that holds no transcripts names none.
    store["genes"] = {}
    assert await family_package_datasets_copy_number._replace_segment_calls(_job(), source=QDNASEQ_SOURCE, segments_stored=True) == 1
    assert store["gene_symbols"] == [[]]


@pytest.mark.asyncio
async def test_an_import_that_stores_no_segments_leaves_the_calls_a_family_holds(store: dict[str, Any]) -> None:
    store["stored_calls"] = 3
    call = family_package_datasets_copy_number._replace_segment_calls
    assert await call(_job(), source=WISECONDORX_SOURCE, segments_stored=False) is None
    assert (store["locked"], store["replaced"]) == (None, None)
    # Without calls stored, it makes them.
    store["stored_calls"] = 0
    assert await call(_job(), source=WISECONDORX_SOURCE, segments_stored=False) == 1


@pytest.mark.asyncio
async def test_an_update_that_stores_a_samples_segments_makes_the_calls_anew(store: dict[str, Any]) -> None:
    # A next IVF cycle's embryo, delivered as an update: the family's calls are stored, and its
    # segments are new. Every sample's calls are made anew, the new embryo's among them.
    store["stored_calls"] = 3
    call = family_package_datasets_copy_number._replace_segment_calls
    assert await call(_job(), source=WISECONDORX_SOURCE, segments_stored=True) == 1
    assert store["replaced"] == ("fam-uuid", ["p1"], [("21", "DUP")], WISECONDORX_SOURCE)
