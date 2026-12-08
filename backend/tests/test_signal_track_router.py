"""Serving CNV caller signal files to the genome browser.

These endpoints hand out file paths that were written into the database by an
import, read in the package folder of the analysis whose import recorded them, so the
containment check is what keeps a crafted path from reaching outside that folder. The
manifest also has to be honest about what exists: an entry for a missing file
gives the browser a broken track instead of no track.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.routers import signal_tracks
from app.services.member_file_access import MemberFiles
from backend.tests._member_files import fake_member_files


@pytest.fixture
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A packages folder ``families`` in ``tmp_path``, the import root, with the package
    ``pacbio`` holding a depth bigWig."""
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path / "families")])
    package = tmp_path / "families" / "pacbio" / "cnv" / "HG002"
    package.mkdir(parents=True)
    (package / "HG002.Sample0.depth.bw").write_bytes(b"bigwig")
    return tmp_path


def _package(data_root: Path) -> str:
    return str(data_root / "families" / "pacbio")


def test_a_recorded_path_resolves_inside_the_package(data_root: Path) -> None:
    resolved = signal_tracks._resolve_track_path("cnv/HG002/HG002.Sample0.depth.bw", _package(data_root))
    assert resolved == data_root / "families/pacbio/cnv/HG002/HG002.Sample0.depth.bw"


def test_a_missing_file_resolves_to_nothing(data_root: Path) -> None:
    # The path was recorded at import; the file can be moved or deleted afterwards.
    assert signal_tracks._resolve_track_path("cnv/HG002/gone.bw", _package(data_root)) is None
    assert signal_tracks._resolve_track_path("", _package(data_root)) is None


def test_a_track_its_analysis_recorded_is_read_in_that_analysis_s_folder_alone(
    data_root: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A family of two analyses: the long-read package folder recorded the track. Gone from
    # there, it is missing, never taken from the family's folder, which holds a file of the same
    # name (another analysis's).
    imports = tmp_path_factory.mktemp("imports")
    long_read = imports / "LR" / "pacbio"
    (long_read / "cnv" / "HG002").mkdir(parents=True)
    (long_read / "cnv" / "HG002" / "HG002.Sample0.depth.bw").write_bytes(b"long-read bigwig")
    monkeypatch.setattr(signal_tracks, "local_family_package_folder", lambda folder: str(folder) if folder else None)
    relative = "cnv/HG002/HG002.Sample0.depth.bw"
    assert signal_tracks._resolve_track_path(relative, str(long_read)) == long_read / relative
    (long_read / relative).unlink()
    assert signal_tracks._resolve_track_path(relative, str(long_read)) is None
    # A record that names no package folder finds no file, though the family's folder holds one.
    assert (data_root / "families/pacbio" / relative).is_file()
    assert signal_tracks._resolve_track_path(relative, None) is None


@pytest.mark.parametrize(
    "relative_path",
    [
        "../../../etc/passwd",
        "cnv/../../../../etc/passwd",
        "/etc/passwd",
    ],
)
def test_a_path_escaping_the_package_is_refused(
    data_root: Path, relative_path: str
) -> None:
    assert signal_tracks._resolve_track_path(relative_path, _package(data_root)) is None


def test_a_package_folder_outside_the_import_roots_is_refused(data_root: Path) -> None:
    # The folder comes back from the family's package record as data.
    outside = data_root / "outside" / "cnv" / "HG002"
    outside.mkdir(parents=True)
    (outside / "HG002.Sample0.depth.bw").write_bytes(b"bigwig")
    relative = "cnv/HG002/HG002.Sample0.depth.bw"
    assert signal_tracks._resolve_track_path(relative, str(data_root / "outside")) is None
    assert signal_tracks._resolve_track_path(relative, "families/pacbio") is None


def test_every_track_kind_declares_how_to_draw_it() -> None:
    for kind, spec in signal_tracks._TRACK_KINDS.items():
        assert spec["format"] in {"bigwig", "bedgraph"}, kind
        assert spec["label"], kind
        assert spec["media_type"], kind

    # MAF is 0-0.5 by construction and gets a fixed axis; read depth is unbounded
    # and sample-specific, so it must autoscale rather than clip.
    assert signal_tracks._TRACK_KINDS["maf_bigwig"]["min"] == 0.0
    assert signal_tracks._TRACK_KINDS["maf_bigwig"]["max"] == 0.5
    assert "max" not in signal_tracks._TRACK_KINDS["depth_bigwig"]


def test_only_known_kinds_are_read_out_of_the_recorded_metadata() -> None:
    files = MemberFiles(
        package_records=None,
        recorded={
            "HG002": {
                "hificnv": {
                    "depth_bigwig": "cnv/HG002/HG002.Sample0.depth.bw",
                    # Not a track kind this router serves.
                    "summary_html": "cnv/HG002/annotation/summary.html",
                    # Recorded but empty.
                    "maf_bigwig": "",
                },
                # Not a mapping.
                "broken": "nonsense",
            },
            # No usable entries at all: must not appear.
            "OTHER": {"hificnv": {"unknown_kind": "x"}},
            # A member with no signal tracks recorded.
            "NONE": None,
        },
    )

    recorded = signal_tracks._track_paths(files)

    # sample -> source -> kind -> package-relative path. The unknown kind, the empty
    # path and the non-mapping source are all dropped, and a sample left with
    # nothing usable does not appear at all.
    assert recorded == {
        "HG002": {"hificnv": {"depth_bigwig": "cnv/HG002/HG002.Sample0.depth.bw"}}
    }


# ---------------------------------------------------------------------------
# The importer and the endpoints
# ---------------------------------------------------------------------------

from typing import Any  # noqa: E402

from app.services import family_package_datasets_structural_variants  # noqa: E402
from app.services.family_package_common import FamilyPackageBundle, PackageManifest, ParsedPed  # noqa: E402

DEPTH = "cnv/HG002/HG002.Sample0.depth.bw"


def _members(monkeypatch: pytest.MonkeyPatch, signal_tracks_of: dict[str, Any], package_records: Any) -> None:
    """The family ``pacbio`` with the members of ``signal_tracks_of``, each recording those
    ``signal_tracks``, and the family's ``package_records``."""
    fake_member_files(
        monkeypatch,
        {"pacbio": list(signal_tracks_of)},
        signal_tracks,
        recorded=lambda _family, sample: {"signal_tracks": signal_tracks_of[sample]},
        package_records=lambda _family: package_records,
    )


def test_the_importer_records_the_package_relative_path_of_each_file_present(tmp_path: Path) -> None:
    depth = tmp_path / DEPTH
    depth.parent.mkdir(parents=True)
    depth.write_bytes(b"bigwig")
    paths = {"depth_bigwig": depth, "maf_bigwig": None, "copy_number_bedgraph": tmp_path / "cnv/HG002/gone.bedgraph"}
    bundle = FamilyPackageBundle(
        root=tmp_path,
        manifest=PackageManifest(schema_version=1),
        ped=ParsedPed(family_ids=["pacbio"], members=[], sample_ids=["HG002"], text=""),
        kept_manifest_text='{"schema_version": 1}',
    )

    assert family_package_datasets_structural_variants._signal_track_entry(bundle, paths) == {"depth_bigwig": DEPTH}


@pytest.mark.asyncio
async def test_the_endpoints_serve_the_recorded_file_with_its_size(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The track names the analysis whose import recorded it, the family's record of it the folder.
    tracks = {"HG002": {"hificnv": {"depth_bigwig": DEPTH, "package": "long_read_wgs"}}}
    _members(monkeypatch, tracks, {"long_read_wgs": {"folder_path": _package(data_root)}})
    session: Any = None

    entries = await signal_tracks.get_signal_track_manifest("pacbio", sample_ids=["HG002"], session=session, user=object())
    response = await signal_tracks.get_signal_track("pacbio", "HG002", "hificnv", "depth_bigwig", session=session, user=object())
    head = await signal_tracks.head_signal_track("pacbio", "HG002", "hificnv", "depth_bigwig", session=session, user=object())

    assert [entry.url for entry in entries] == ["/signal-tracks/pacbio/HG002/hificnv/depth_bigwig"]
    assert Path(response.path) == data_root / "families/pacbio" / DEPTH
    # A HEAD answers the headers the GET would send: a client sizes the file before it ranges.
    assert head.status_code == 200
    assert head.headers["content-length"] == str(len(b"bigwig"))
    assert head.headers["accept-ranges"] == "bytes"
    # Without the family's record of that analysis there is no folder to read: nothing is listed.
    _members(monkeypatch, tracks, {})
    assert await signal_tracks.get_signal_track_manifest("pacbio", sample_ids=["HG002"], session=session, user=object()) == []
