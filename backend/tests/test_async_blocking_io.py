"""The CRAM manifest resolves samples concurrently, off the event loop, while preserving order
and dropping duplicates.
"""
import threading
from types import SimpleNamespace

import pytest

from app.routers import cram
from backend.tests._member_files import fake_member_files


# --------------------------------------------------------------------------- #
# cram manifest                                                               #
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_get_alignment_manifest_dedups_preserves_order_and_filters(monkeypatch):
    # S4 is not part of the family; no sample records where its import put its reads.
    fake_member_files(monkeypatch, {"FAM1": ["S1", "S2", "S3"]}, cram)

    resolved: list[str] = []
    resolved_lock = threading.Lock()

    def fake_resolve(family_id, sample_id, recorded=None, analysis=None):
        with resolved_lock:
            resolved.append(sample_id)
        if sample_id == "S2":
            return None  # sample has no alignment data
        return SimpleNamespace(sample_id=sample_id)

    monkeypatch.setattr(cram, "_resolve_alignment_manifest_entry", fake_resolve)

    result = await cram.get_alignment_manifest(
        "FAM1",
        sample_ids=["S3", "S1", "S1", "S2", "S4"],
        session=object(),
        user=object(),
    )

    # asyncio.gather preserves input order; S4 (out of family) dropped, S1 deduped,
    # S2 (resolved to None) filtered out.
    assert [entry.sample_id for entry in result] == ["S3", "S1"]
    # Each retained, in-family, deduped sample is resolved exactly once (order across
    # threads is non-deterministic, so compare as a set).
    assert set(resolved) == {"S1", "S2", "S3"}
    assert len(resolved) == 3


@pytest.mark.asyncio
async def test_get_cram_header_offloads_blocking_read(monkeypatch):
    async def nothing_recorded(*_args, **_kwargs):
        """The sample may be read; no import recorded its reads."""
        return None

    read_args: dict[str, tuple[str, str]] = {}

    def fake_read(family_id, sample_id, recorded=None):
        read_args["args"] = (family_id, sample_id)
        return {"SQ": [{"SN": "chr1", "LN": 1000}]}

    offloaded: list[str] = []
    real_to_thread = cram.asyncio.to_thread

    async def spy_to_thread(func, *args, **kwargs):
        offloaded.append(getattr(func, "__name__", repr(func)))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(cram, "_accessible_recorded_alignment", nothing_recorded)
    monkeypatch.setattr(cram, "_read_alignment_header", fake_read)
    monkeypatch.setattr(cram.asyncio, "to_thread", spy_to_thread)

    header = await cram.get_cram_header(
        family_id="F1",
        sample_id="S1",
        session=object(),
        user=object(),
        analysis=None,
    )

    assert header == cram.AlignmentHeaderOut(SQ=[{"SN": "chr1", "LN": 1000}])
    assert read_args["args"] == ("F1", "S1")
    # The blocking pysam read is offloaded off the event loop via asyncio.to_thread,
    # not awaited inline (the offloaded callable is the patched _read_alignment_header).
    assert offloaded == ["fake_read"]
