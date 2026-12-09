"""The interval-track importers of a package, pinned statement by statement.

Each of the six importers that replace one sample's track from one file (WisecondorX,
delimited copy number, ccnv, bigWig, PCF segments, segregation table) is run over a synthetic
file, and every ClickHouse statement, Postgres statement, commit and progress report it makes
is recorded in order, with the rows and parameters it sends, and what it returns or raises.
Beside the run that succeeds, each importer is run once for every one of those steps with
that step failing, and over an empty file, an unreadable file, a file cut short, a file that
fails part-way through, without an assembly, and with ``check_only``.

The recorded traces are ``fixtures/interval_track_import_trace.json``. Regenerate it only for
an intended change to what an importer writes:

    COGA_REGENERATE_GOLDEN=1 python -m pytest backend/tests/test_interval_track_import_trace.py
"""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import re
from typing import Any, Awaitable, Callable

import pytest

from backend.app.services import clickhouse_interval_tracks, family_package_tracks
from backend.app.services.family_metadata_context import SampleMetadataContext

GOLDEN = Path(__file__).parent / "fixtures" / "interval_track_import_trace.json"


class _Injected(RuntimeError):
    """The failure a scenario makes one step raise."""


class _Trace:
    """The steps an importer takes, in order; step ``fail_at`` (counted from 1) raises."""

    def __init__(self, fail_at: int | None) -> None:
        self.events: list[list[Any]] = []
        self.fail_at = fail_at

    def step(self, *event: Any) -> None:
        self.events.append(list(event))
        if self.fail_at is not None and len(self.events) == self.fail_at:
            raise _Injected(f"step {self.fail_at} failed")


def _sql(statement: Any) -> str:
    return re.sub(r"\s+", " ", str(statement)).strip()


def _jsonable(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


class _Result:
    def scalar_one(self) -> int:
        return 0


class _Session:
    def __init__(self, trace: _Trace) -> None:
        self.trace = trace

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        self.trace.step("postgres", _sql(statement), _jsonable(params))
        return _Result()

    async def commit(self) -> None:
        self.trace.step("commit")


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz: Any = None) -> "_FrozenDatetime":
        return cls(2026, 1, 1, tzinfo=timezone.utc)


def _context(*, assembly: str | None = "GRCh38") -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid="uuid-PROBAND",
        sample_id="PROBAND",
        family_uuid="uuid-FAMILY",
        family_id="FAMILY",
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name=assembly,
    )


def _write_bigwig(path: Path, values: list[float]) -> None:
    import pyBigWig  # the importer's own reader, a pinned dependency

    handle = pyBigWig.open(str(path), "w")
    handle.addHeader([("chr1", 100_000), ("chrUn_x", 10_000)], maxZooms=0)
    handle.addEntries(
        ["chr1"] * len(values),
        [index * 1000 for index in range(len(values))],
        ends=[(index + 1) * 1000 for index in range(len(values))],
        values=values,
    )
    handle.addEntries(["chrUn_x"], [0], ends=[1000], values=[1.0])
    handle.close()


# A block of lines the reader leaves out, long enough that the text after it is decoded by a
# later read than the rows before it.
_PADDING_LINES = 2_000

_WISECONDORX_ROWS = (
    "chr\tstart\tend\tid\tratio\tzscore\n"
    "1\t0\t1000\tbin1\t0.1\t1.5\n"
    "1\t1000\t2000\tbin2\tnan\t0\n"
    "1\t2000\t3000\tbin3\t-0.2\t-2\n"
    "1\t-5\t4000\tbin4\t0.3\t1\n"
    "1\t4000\t5000\tbin5\t0.4\t0.5\n"
    "1\t5000\t6000\tbin6\t0.5\t0.2\n"
)
_COPY_NUMBER_ROWS = (
    "chromosome,start,end,segmented,zscore,call\n"
    "1,0,1000,0.1,1.5,gain\n"
    "1,1000,2000,,0,\n"
    "1,2000,3000,-0.2,-2,loss\n"
    "1,3000,4000,0.3,1,\n"
    "1,4000,5000,0.4,0.5,\n"
)
_CCNV_HEADER = "#contig\tstart\tend\tratio\tzscore\tweight\tmasked\tbranch\n"
_CCNV_ROWS = (
    _CCNV_HEADER
    + "chr1\t0\t1000\t0.1\t1.5\t0.9\tfalse\tauto\n"
    + "chr1\t1000\t2000\t0.2\t1\t0.8\ttrue\tauto\n"
    + "chr1\t2000\t3000\t-0.2\t-2\t0.7\tfalse\tauto\n"
    + "chr1\t3000\t4000\t0.3\t1\t0.6\tfalse\tauto\n"
    + "chr1\t4000\t5000\t0.4\t0.5\t0.5\tfalse\tauto\n"
)
_PCF_ROWS = (
    "sampleID,chrom,arm,start.pos,end.pos,n.probes,mean\n"
    "EMB1,1,p,1,1000,10,0.1\n"
    "EMB1,1,p,1000,500,10,0.2\n"
    "EMB1,1,q,2000,3000,12,-0.2\n"
    "EMB1,2,p,1,1000,5,0.3\n"
    "EMB1,2,q,1000,2000,7,0.4\n"
)
_SEGREGATION_ROWS = (
    "CHROM,POS,REF,ALT,QUAL,FILTER,Indiv,gt_DP,raw_AF,source\n"
    "chr1,100,A,G,50,PASS,EMB1,30,0.4,2B\n"
    "chr1,200,A,G,50,PASS,EMB1,30,0.4,1A\n"
    "chr1,300,A,G,50,PASS,EMB1,30,0.6,2A\n"
    "chr1,400,A,G,50,PASS,EMB1,30,0.5,3B\n"
    "chr1,500,A,G,50,PASS,EMB1,30,0.25,3A\n"
)


def _text_files(rows: str, empty: str, padding: str, name: str) -> dict[str, Callable[[Path], Path]]:
    """The files a reader of delimited text is run over, by scenario."""

    def write(text: str | bytes, filename: str = name) -> Callable[[Path], Path]:
        def make(root: Path) -> Path:
            path = root / filename
            if isinstance(text, bytes):
                path.write_bytes(text)
            else:
                path.write_text(text, encoding="utf-8")
            return path

        return make

    def cut_short(root: Path) -> Path:
        path = root / f"{name}.gz"
        path.write_bytes(gzip.compress(rows.encode())[:-12])
        return path

    return {
        "file": write(rows),
        "empty": write(empty),
        "fails_part_way": write(rows.encode() + padding.encode() * _PADDING_LINES + b"\xff\xfe\n"),
        "cut_short": cut_short,
        "plain_text_named_gz": write(rows, f"{name}.gz"),
    }


def _bigwig_files() -> dict[str, Callable[[Path], Path]]:
    def bigwig(values: list[float]) -> Callable[[Path], Path]:
        def make(root: Path) -> Path:
            path = root / "PROBAND.depth.bw"
            _write_bigwig(path, values)
            return path

        return make

    def not_a_bigwig(root: Path) -> Path:
        path = root / "PROBAND.depth.bw"
        path.write_text("chr1\t0\t1000\t2\n", encoding="utf-8")
        return path

    return {
        "file": bigwig([2.0, 0.0, 4.0, 8.0, 16.0]),
        "empty": bigwig([0.0, 0.0]),
        "not_a_bigwig": not_a_bigwig,
    }


Importer = Callable[..., Awaitable[Any]]

# Each track: its importer, the arguments it is called with, whether it is told the progress,
# and its files by scenario.
TRACKS: dict[str, dict[str, Any]] = {
    "wisecondorx": {
        "importer": "_import_wisecondorx_track",
        "kwargs": {"track_type": "coverage"},
        "progress": True,
        "files": _text_files(
            _WISECONDORX_ROWS, "chr\tstart\tend\tratio\n1\t0\t1000\tnan\n", "1\t0\tx\t1\n", "PROBAND_bins.bed"
        ),
    },
    "copy_number": {
        "importer": "_import_copy_number_track",
        "kwargs": {
            "track_type": "segments",
            "source": "qdnaseq",
            "value_transform": lambda value: value * 2,
            "extra_metadata": {"normalization": "doubled"},
        },
        "progress": True,
        "files": _text_files(_COPY_NUMBER_ROWS, "chromosome,start,end,segmented\n1,0,1000,\n", "1,x,1,1\n", "PROBAND.segments.csv"),
    },
    "ccnv": {
        "importer": "_import_ccnv_track",
        "kwargs": {"track_type": "coverage", "source": "ccnv:PREG1"},
        "progress": True,
        "files": {
            **_text_files(
                _CCNV_ROWS, _CCNV_HEADER + "chr1\t0\t1000\t0.1\t1\t1\ttrue\tauto\n", "# padding\n", "PROBAND.bins.tsv"
            ),
            "not_ccnv_output": lambda root: _write(root / "PROBAND.bins.tsv", "chr1\t0\t1000\t0.1\n"),
        },
    },
    "bigwig": {
        "importer": "_import_bigwig_interval_track",
        "kwargs": {
            "track_type": "coverage",
            "source": "hificnv",
            "origin": "und",
            "skip_zero": True,
            "value_transform": lambda value: value / 4,
            "extra_metadata": {"normalization": "quartered"},
        },
        "progress": False,
        "files": _bigwig_files(),
    },
    "pcf": {
        "importer": "_import_pcf_segment_file",
        "kwargs": {"origin": "maternal"},
        "progress": False,
        "files": _text_files(_PCF_ROWS, "sampleID,chrom,start.pos,end.pos,mean\nEMB1,1,1,1000,\n", "x,y\n", "EMB1.pcf.csv"),
    },
    "segregation": {
        "importer": "_import_segregation_table",
        "kwargs": {},
        "progress": False,
        "files": _text_files(
            _SEGREGATION_ROWS, "CHROM,POS,raw_AF,source\nchr1,1,0.5,1A\n", "x,y\n", "EMB1.segregation.csv"
        ),
    },
}


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _outcome(result: Any = None, error: BaseException | None = None) -> list[Any]:
    if error is not None:
        return ["raised", type(error).__name__, str(error)]
    return ["returned", _jsonable(result)]


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    track: str,
    file_scenario: str,
    *,
    fail_at: int | None = None,
    check_only: bool = False,
    assembly: str | None = "GRCh38",
) -> dict[str, Any]:
    """Run ``track``'s importer over its ``file_scenario`` file: its steps and its outcome."""
    spec = TRACKS[track]
    trace = _Trace(fail_at)

    async def execute(query: str, params: Any = None, *, data: Any = None, **_: Any) -> list[Any]:
        if "family_data_version" in query:
            # Each version token is random: what is pinned is which families it moves.
            data = [[family, "<token>"] for family, _token in data]
        trace.step("clickhouse", _sql(query), _jsonable(params), _jsonable(data))
        return []

    async def ensure(assembly_name: str) -> None:
        trace.step("ensure_interval_table", assembly_name)

    async def progress(stats: dict[str, Any]) -> None:
        trace.step("progress", _jsonable(stats))

    monkeypatch.setattr(clickhouse_interval_tracks, "_execute", execute)
    monkeypatch.setattr(clickhouse_interval_tracks, "ensure_clickhouse_interval_table", ensure)
    monkeypatch.setattr(clickhouse_interval_tracks, "datetime", _FrozenDatetime)
    monkeypatch.setattr(family_package_tracks, "INTERVAL_INSERT_BATCH_ROWS", 2)
    monkeypatch.setattr(family_package_tracks, "TRACK_PROGRESS_LINES", 2)

    folder = root / f"{track}-{file_scenario}-{fail_at}-{check_only}-{assembly}"
    folder.mkdir()
    path = spec["files"][file_scenario](folder)
    kwargs: dict[str, Any] = {
        "sample_context": _context(assembly=assembly),
        "path": path,
        **spec["kwargs"],
    }
    if spec["progress"]:
        kwargs["progress"] = progress
    if check_only:
        kwargs["check_only"] = True
    importer: Importer = getattr(family_package_tracks, spec["importer"])
    try:
        outcome = _outcome(await importer(_Session(trace), **kwargs))
    except Exception as exc:  # noqa: BLE001 - what the importer raises is what is pinned
        outcome = _outcome(error=exc)
    return {"steps": trace.events, "outcome": outcome}


async def _scenarios(monkeypatch: pytest.MonkeyPatch, root: Path, track: str) -> dict[str, Any]:
    """Every scenario of ``track``: its file run through, each of its steps failing in turn,
    each file of the track's other scenarios, without an assembly, and with ``check_only``."""
    observed: dict[str, Any] = {}
    succeeds = await _run(monkeypatch, root, track, "file")
    assert succeeds["outcome"][0] == "returned", succeeds
    observed["succeeds"] = succeeds
    for step in range(1, len(succeeds["steps"]) + 1):
        fails = await _run(monkeypatch, root, track, "file", fail_at=step)
        # Up to the step that fails, a run takes the steps of the run that succeeds: what is
        # kept is what it does once that step has failed.
        assert fails["steps"][:step] == succeeds["steps"][:step], (track, step)
        observed[f"step_{step}_fails"] = {
            "steps_after_the_failure": fails["steps"][step:],
            "outcome": fails["outcome"],
        }
    for file_scenario in TRACKS[track]["files"]:
        if file_scenario != "file":
            observed[file_scenario] = await _run(monkeypatch, root, track, file_scenario)
    observed["without_assembly"] = await _run(monkeypatch, root, track, "file", assembly=None)
    observed["check_only"] = await _run(monkeypatch, root, track, "file", check_only=True)
    return observed


def _dump(observed: dict[str, Any]) -> str:
    """One step per line keeps the fixture readable and its diffs small."""
    lines = ["{"]
    tracks = list(observed.items())
    for track_index, (track, scenarios) in enumerate(tracks):
        lines.append(f"  {json.dumps(track)}: {{")
        items = list(scenarios.items())
        for index, (name, run) in enumerate(items):
            lines.append(f"    {json.dumps(name)}: {{")
            key = "steps" if "steps" in run else "steps_after_the_failure"
            lines.append(f'      "{key}": [')
            steps = run[key]
            for step_index, step in enumerate(steps):
                comma = "," if step_index < len(steps) - 1 else ""
                lines.append(f"        {json.dumps(step, sort_keys=True)}{comma}")
            lines.append("      ],")
            lines.append(f'      "outcome": {json.dumps(run["outcome"], sort_keys=True)}')
            lines.append("    }" + ("," if index < len(items) - 1 else ""))
        lines.append("  }" + ("," if track_index < len(tracks) - 1 else ""))
    lines.append("}")
    return "\n".join(lines) + "\n"


@pytest.mark.asyncio
async def test_interval_track_importers_take_the_recorded_steps(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    observed = {}
    for track in TRACKS:
        with monkeypatch.context() as patch:
            observed[track] = await _scenarios(patch, tmp_path, track)
    # Through JSON, as recorded: tuples read back as lists.
    observed = json.loads(json.dumps(observed))
    if os.environ.get("COGA_REGENERATE_GOLDEN"):
        GOLDEN.write_text(_dump(observed), encoding="utf-8")
    recorded = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert list(observed) == list(recorded)
    for track in TRACKS:
        assert list(observed[track]) == list(recorded[track]), track
        for name, run in observed[track].items():
            assert run == recorded[track][name], f"{track}: {name}"


def test_the_recorded_traces_exercise_every_step() -> None:
    """The fixture is only a check if each importer's recorded run deletes, stores in more
    than one batch, records and commits, and each of its failures is a different trace."""
    recorded = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(recorded) == set(TRACKS)
    for track, scenarios in recorded.items():
        kinds = [step[0] for step in scenarios["succeeds"]["steps"]]
        inserts = [
            step for step in scenarios["succeeds"]["steps"]
            if step[0] == "clickhouse" and step[1].startswith("INSERT INTO") and "entries" in step[1]
        ]
        assert len(inserts) >= 2, track
        assert kinds[-1] in {"commit", "progress"}, track
        assert "postgres" in kinds, track
        failures = [name for name in scenarios if name.startswith("step_")]
        assert len(failures) == len(kinds), track
        # An insert or a delete that fails still moves the family's interval data version.
        assert any(scenarios[name]["steps_after_the_failure"] for name in failures), track
        for name in failures:
            assert scenarios[name]["outcome"][:2] == ["raised", "_Injected"], f"{track}: {name}"
        assert scenarios["empty"]["outcome"][1] == "EmptyTrackFileError", track
        assert scenarios["without_assembly"]["outcome"][1] == "ImportRefused", track
        assert scenarios["check_only"] == {"steps": [], "outcome": ["returned", {}]}, track
