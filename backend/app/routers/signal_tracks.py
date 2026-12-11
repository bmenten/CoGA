"""Serving CNV caller signal files (bigWig, bedGraph) to the genome browser.

These are the files a depth caller ships alongside its calls: per-bin read depth,
minor allele fraction, and the called copy number. CoGA already imports binned
copies of them into ClickHouse for its own coverage/APCAD tracks, but IGV wants
the files themselves — it does its own windowing, and for read depth it wants the
absolute values, where the imported copy is a log2 ratio against the sample's
baseline.

Two things differ from the alignment endpoints next door:

* **Paths come from the import, not from a naming convention.** A CRAM is always
  ``<sample>.cram``; a HiFiCNV bigWig is named after the caller's own run
  (``HG002.Sample0.depth.bw``, ``HG002.HG002.maf.bw``). What the import found is
  recorded on the sample, with the analysis whose import recorded it, and that is what is
  served. The recorded path is looked up in the package folder that analysis's import read,
  below an import root (a package read where it lies, on a mounted share or bucket too,
  keeps its files there), and only inside that folder, as a recorded alignment or QC report
  is: one that leads out (an edited row holding ``..`` or an absolute path, a symlink into
  another folder) names no file (``core/family_folders.py``). A record whose analysis the
  family holds no package folder of names no file either: nowhere else is looked, where
  another analysis's file of the same name could be.
* **Range requests matter.** A depth bigWig is ~19 MB and a MAF bigWig ~143 MB;
  IGV fetches slices by byte range. Starlette's ``FileResponse`` honours ``Range``,
  which is also how the CRAM endpoints work.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.family_folders import path_in_family_folder
from ..core.postgres import get_postgres_session
from ..core.url_path import url_path
from ..dependencies import get_current_user
from ..schemas import SignalTrackManifestEntryOut
from ..services.family_package_records import package_folder_of
from ..services.family_package_source import local_family_package_folder
from ..services.member_file_access import MemberFiles, accessible_member_files
from ..services.access_control import CurrentUser

router = APIRouter(prefix="/signal-tracks", tags=["signal_tracks"])


class _TrackKind(TypedDict):
    """How a signal file of one kind is drawn (its manifest entry) and served."""

    label: str
    format: Literal["bigwig", "bedgraph"]
    media_type: str
    extensions: tuple[str, ...]
    min: NotRequired[float]
    max: NotRequired[float]


# The signal files a sample may carry, and how each should be drawn. `kind` is the
# URL segment and the key recorded by the import.
#
# Autoscale rather than a fixed range: read depth is unbounded and sample-specific,
# and MAF is 0..0.5 by construction — a shared scale would flatten one or clip the
# other.
_TRACK_KINDS: dict[str, _TrackKind] = {
    "depth_bigwig": {
        "label": "Read depth",
        "format": "bigwig",
        "media_type": "application/octet-stream",
        "extensions": (".bw", ".bigwig"),
    },
    "maf_bigwig": {
        "label": "Minor allele fraction",
        "format": "bigwig",
        "media_type": "application/octet-stream",
        # 0..0.5 by construction; a fixed range keeps the band structure readable
        # instead of rescaling with whatever is in view.
        "min": 0.0,
        "max": 0.5,
        "extensions": (".bw", ".bigwig"),
    },
    "copy_number_bedgraph": {
        "label": "Copy number",
        "format": "bedgraph",
        "media_type": "text/plain",
        "extensions": (".bedgraph", ".bedGraph", ".bg"),
    },
}


def _source_folder(package_records: Any, signal_tracks: dict[str, Any], source: str) -> str | None:
    """The package folder a source's tracks were imported from: that of the analysis its entry
    names, in the family's package records (``family_package_records.package_folder_of``)."""
    entry = signal_tracks.get(source)
    return package_folder_of(package_records, entry if isinstance(entry, dict) else None)


def _track_paths(files: MemberFiles) -> dict[str, dict[str, dict[str, str]]]:
    """``sample_id -> source -> kind -> package-relative path`` of the members' recorded
    ``signal_tracks``, as the import left it."""

    recorded: dict[str, dict[str, dict[str, str]]] = {}
    for sample_id, signal_tracks in files.recorded.items():
        if not isinstance(signal_tracks, dict):
            continue
        by_source = {
            str(source): {
                str(kind): str(path)
                for kind, path in entry.items()
                if kind in _TRACK_KINDS and isinstance(path, str) and path
            }
            for source, entry in signal_tracks.items()
            if isinstance(entry, dict)
        }
        pruned = {source: kinds for source, kinds in by_source.items() if kinds}
        if pruned:
            recorded[sample_id] = pruned
    return recorded


def _resolve_track_path(
    relative_path: str,
    package_folder: str | None,
    *,
    extensions: tuple[str, ...] | None = None,
) -> Path | None:
    """The file a recorded path names in the package folder of the analysis whose import
    recorded it, ``package_folder``, and only there; ``None`` when the record names no such
    folder, or the file is gone or lies outside it.

    Nowhere else is looked: a track gone from its analysis's package, or one whose analysis the
    family holds no package folder of, is missing, never looked for in the family's folders,
    which could hold another analysis's file of the same name.

    The import records the path relative to the package, but it comes back from
    ``samples.metadata`` as data: an edited row can hold ``..`` or an absolute path. It is
    joined to the package folder and normalised as a string, and one that leaves that folder
    (``../F2/cnv/S2.depth.bw``, an absolute path elsewhere) is dropped before anything is
    looked up by it. One that stays is kept only when its real path lies inside that folder
    too, so a symlink leads neither into another package nor anywhere else
    (``core/family_folders.py``). The folder is used only when it lies below an import root
    (``local_family_package_folder``): a package on a mounted share or bucket is read where
    it lies.
    """

    if not relative_path:
        return None
    if extensions is not None and not relative_path.lower().endswith(
        tuple(ext.lower() for ext in extensions)
    ):
        return None
    imported = local_family_package_folder(package_folder)
    if imported is None:
        return None
    path = path_in_family_folder(imported, [imported], relative_path)
    return Path(path) if path is not None and os.path.isfile(path) else None


def _track_url(
    family_id: str,
    sample_id: str,
    source: str,
    kind: str,
    relative_path: str | None,
    package_folder: str | None,
) -> str | None:
    """Where the browser fetches a track, or ``None`` when there is nothing to serve: the
    backend route to the file in the package folder, each value percent-encoded as one
    segment (an ID may hold `?`, `#`, `%` or `..`). Blocking (file checks)."""
    if not relative_path or _resolve_track_path(
        relative_path, package_folder, extensions=_TRACK_KINDS[kind]["extensions"]
    ) is None:
        return None
    return url_path("signal-tracks", family_id, sample_id, source, kind)


@router.get("/{family_id}/manifest", response_model=list[SignalTrackManifestEntryOut])
async def get_signal_track_manifest(
    family_id: str,
    sample_ids: list[str] = Query(default_factory=list, alias="sample"),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> list[SignalTrackManifestEntryOut]:
    """The signal tracks the browser can draw, in a stable per-sample order.

    Only files that are actually present are listed: a manifest entry for a missing
    file makes the browser show a broken track rather than no track.
    """

    # Every member: the manifest lists them all when the request names none of them.
    files = await accessible_member_files(session, family_id, user, "signal_tracks")
    requested = [s for s in sample_ids if s in files.recorded] or list(files.recorded)
    # Preserve request order, drop duplicates.
    ordered = list(dict.fromkeys(requested))
    recorded = _track_paths(files)
    package_folders = {
        sample_id: {source: _source_folder(files.package_records, tracks, source) for source in tracks}
        for sample_id, tracks in files.recorded.items()
        if isinstance(tracks, dict)
    }

    def _build() -> list[SignalTrackManifestEntryOut]:
        entries: list[SignalTrackManifestEntryOut] = []
        for sample_id in ordered:
            paths = recorded.get(sample_id, {})
            for source in sorted(paths):
                for kind, spec in _TRACK_KINDS.items():
                    url = _track_url(
                        family_id,
                        sample_id,
                        source,
                        kind,
                        paths.get(source, {}).get(kind),
                        package_folders.get(sample_id, {}).get(source),
                    )
                    if url is None:
                        continue
                    entries.append(
                        SignalTrackManifestEntryOut(
                            sample_id=sample_id,
                            source=source,
                            kind=kind,
                            name=f"{sample_id} {spec['label']}",
                            format=spec["format"],
                            url=url,
                            min=spec.get("min"),
                            max=spec.get("max"),
                        )
                    )
        return entries

    # is_file() on every candidate is blocking (a share or a mounted bucket answers slowly);
    # keep it off the event loop.
    return await asyncio.to_thread(_build)


async def _requested_track(
    session: AsyncSession,
    family_id: str,
    sample_id: str,
    source: str,
    kind: str,
    user: CurrentUser,
) -> tuple[str, _TrackKind, str | None]:
    """``(recorded path, kind, package folder)`` of a track the user may read, read with the
    access check (``accessible_member_files``); 404 when nothing is recorded for it. The package
    folder is that of the analysis whose import recorded the source's tracks (``_source_folder``)."""
    if kind not in _TRACK_KINDS:
        raise HTTPException(status_code=404, detail="Unknown signal-track kind")
    files = await accessible_member_files(session, family_id, user, "signal_tracks", [sample_id])
    tracks = files.require_member(sample_id)
    relative_path = _track_paths(files).get(sample_id, {}).get(source, {}).get(kind)
    if not relative_path:
        raise HTTPException(status_code=404, detail="Signal track not found")
    # A recorded path means the member's tracks are a mapping.
    return relative_path, _TRACK_KINDS[kind], _source_folder(files.package_records, tracks, source)


async def _resolve_requested_track(
    session: AsyncSession,
    family_id: str,
    sample_id: str,
    source: str,
    kind: str,
    user: CurrentUser,
) -> tuple[Path, _TrackKind]:
    relative_path, spec, package_folder = await _requested_track(
        session, family_id, sample_id, source, kind, user
    )
    path = await asyncio.to_thread(
        _resolve_track_path, relative_path, package_folder, extensions=spec["extensions"]
    )
    if path is None:
        raise HTTPException(status_code=404, detail="Signal track file is missing")
    return path, spec


@router.get("/{family_id}/{sample_id}/{source}/{kind}")
async def get_signal_track(
    family_id: str,
    sample_id: str,
    source: str,
    kind: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    path, spec = await _resolve_requested_track(session, family_id, sample_id, source, kind, user)
    # FileResponse honours Range, which is the whole point: IGV pulls byte slices
    # out of a 143 MB MAF bigWig rather than downloading it.
    return FileResponse(path, media_type=str(spec["media_type"]), filename=path.name)


@router.head("/{family_id}/{sample_id}/{source}/{kind}")
async def head_signal_track(
    family_id: str,
    sample_id: str,
    source: str,
    kind: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    # A HEAD must answer with the headers the GET would send, minus the body: a
    # client sizing the file before it starts ranging would otherwise read
    # `Content-Length: 0` and conclude there is nothing to fetch.
    path, spec = await _resolve_requested_track(session, family_id, sample_id, source, kind, user)
    size = await asyncio.to_thread(lambda: path.stat().st_size)
    return Response(
        status_code=200,
        media_type=str(spec["media_type"]),
        headers={"content-length": str(size), "accept-ranges": "bytes"},
    )
