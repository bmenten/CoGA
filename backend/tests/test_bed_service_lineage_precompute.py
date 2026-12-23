"""Unit tests for the upload-time genome-overview lineage precompute in
``bed_service``: the pedigree fingerprint, the origin-packed interval rows, the
hash-guarded read that serves the precompute (and never serves it stale), the state of the blocks
that the haplotype views and the PGT analysis name (``haplotype_blocks_state``), and the family's
write locks the precompute tries for before it reads the stored blocks."""

from dataclasses import replace

import pytest

from app.services import bed_service, haplotype_view_service
from app.services.family_metadata_context import FamilyMetadataContext, IndicationLocus


def _ctx(**overrides) -> FamilyMetadataContext:
    base = dict(
        family_uuid="fam-uuid",
        family_id="FAM001",
        project_ids=[],
        sample_rows=[
            {"sample_uuid": "u-dad", "sample_id": "DAD", "role": "father", "clinical_status": "unaffected"},
            {"sample_uuid": "u-mom", "sample_id": "MOM", "role": "mother", "clinical_status": "unaffected"},
            {"sample_uuid": "u-kid", "sample_id": "KID", "role": "child", "clinical_status": "affected"},
        ],
        sample_uuid_to_name={"u-dad": "DAD", "u-mom": "MOM", "u-kid": "KID"},
        sample_name_to_uuid={"DAD": "u-dad", "MOM": "u-mom", "KID": "u-kid"},
        affected_sample_names=["KID"],
        assembly_id="a1",
        assembly_name="GRCh38",
        relationship_rows=[
            {
                "relationship_type": "parent",
                "sample_id_a": "DAD",
                "sample_id_b": "KID",
                "role_a": "father",
                "role_b": "child",
            }
        ],
    )
    base.update(overrides)
    return FamilyMetadataContext(**base)


def test_lineage_hash_is_deterministic_and_sensitive():
    baseline = bed_service._lineage_hash(_ctx())
    # Stable across calls for unchanged inputs.
    assert baseline == bed_service._lineage_hash(_ctx())
    # Affected-status change -> different fingerprint.
    assert baseline != bed_service._lineage_hash(_ctx(affected_sample_names=["MOM"]))
    # Role change -> different fingerprint.
    rows = [dict(r) for r in _ctx().sample_rows]
    rows[0]["role"] = "child"
    assert baseline != bed_service._lineage_hash(_ctx(sample_rows=rows))
    # Pedigree-edge change -> different fingerprint.
    assert baseline != bed_service._lineage_hash(_ctx(relationship_rows=[]))


def test_lineage_hash_holds_each_members_sex():
    # chrX between the PARs is read by each member's sex: a recorded or corrected
    # sex makes a precompute stale, an unchanged one keeps it, and "M" reads as "male".
    rows = [dict(r) for r in _ctx().sample_rows]
    rows[0]["sex"] = "male"
    recorded = bed_service._lineage_hash(_ctx(sample_rows=rows))
    assert recorded != bed_service._lineage_hash(_ctx())
    rows[0]["sex"] = "M"
    assert recorded == bed_service._lineage_hash(_ctx(sample_rows=rows))
    rows[0]["sex"] = "female"
    assert recorded != bed_service._lineage_hash(_ctx(sample_rows=rows))


def test_lineage_hash_holds_the_rois_only_for_a_family_with_a_relative_of_unknown_degree():
    # A relative of unknown degree is read at the ROI of an indication that records a status
    # for it, so moving the ROI or changing whom it records makes its colours stale; a family
    # without one keeps its fingerprint.
    assert bed_service._lineage_hash(_ctx()) == bed_service._lineage_hash(
        _ctx(indication_loci=(IndicationLocus("chr7", 1_000, 2_000, frozenset({"KID"})),))
    )
    relative = {
        "relationship_type": "relative",
        "sample_id_a": "MOM",
        "sample_id_b": "KID",
        "role_a": "relative",
        "role_b": "relative",
    }
    linked = _ctx().relationship_rows + [relative]
    hashes = {
        bed_service._lineage_hash(_ctx(relationship_rows=linked, indication_loci=loci))
        for loci in (
            (),
            (IndicationLocus("chr7", 1_000, 2_000, frozenset({"KID"})),),
            (IndicationLocus("chr7", 1_000, 3_000, frozenset({"KID"})),),
            (IndicationLocus("chr7", 1_000, 2_000, frozenset()),),
        )
    }
    assert len(hashes) == 4


def test_lineage_interval_rows_pack_lineage_into_origin():
    ctx = _ctx()
    segments = {
        "DAD": [
            {
                "chr": "1",
                "start": 1,
                "end": 100,
                "hap1": "0",
                "hap2": "1",
                "ps": 5,
                "hap1_lineage": "paternal",
                "hap2_lineage": "untransmitted",
            }
        ],
        # A sample not in the family mapping is dropped.
        "GHOST": [{"chr": "1", "start": 1, "end": 2, "hap1": "0", "hap2": "1"}],
    }
    rows = bed_service._lineage_interval_rows(ctx, segments, lineage_hash="HHH")
    assert len(rows) == 1
    row = rows[0]
    assert row["track_type"] == bed_service.LINEAGE_TRACK_TYPE
    assert row["source"] == "glimpse2_lineage"
    assert row["sample_id"] == "u-dad"
    assert row["family_id"] == "fam-uuid"
    assert row["origin"] == "paternal|untransmitted"
    assert '"lineage_hash": "HHH"' in row["metadata_json"]


@pytest.mark.asyncio
async def test_fetch_precomputed_returns_none_when_absent(monkeypatch):
    async def no_hash(*args, **kwargs):
        return None

    monkeypatch.setattr(haplotype_view_service, "get_interval_track_lineage_hash", no_hash)
    assert await bed_service._fetch_precomputed_lineage(_ctx()) is None


@pytest.mark.asyncio
async def test_fetch_precomputed_returns_none_when_stale(monkeypatch):
    """A stale precompute (hash mismatch after a pedigree/status edit) is never
    served, and the (expensive) row fetch is not even attempted."""

    async def wrong_hash(*args, **kwargs):
        return "STALE-DOES-NOT-MATCH"

    async def must_not_fetch(*args, **kwargs):
        raise AssertionError("rows must not be fetched when the hash is stale")

    async def blocks_digest(*args, **kwargs):
        return "2:7"

    monkeypatch.setattr(haplotype_view_service, "get_interval_track_lineage_hash", wrong_hash)
    monkeypatch.setattr(haplotype_view_service, "interval_track_rows_digest", blocks_digest)
    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", must_not_fetch)
    assert await bed_service._fetch_precomputed_lineage(_ctx()) is None


@pytest.mark.asyncio
async def test_fetch_precomputed_parses_origin_when_hash_matches(monkeypatch):
    ctx = _ctx()
    # Computed over the stored haplotype blocks as they are now.
    matching = bed_service._lineage_hash(ctx, blocks="2:7")

    async def good_hash(*args, **kwargs):
        return matching

    async def blocks_digest(*args, **kwargs):
        return "2:7"

    monkeypatch.setattr(haplotype_view_service, "interval_track_rows_digest", blocks_digest)

    async def stored_rows(*args, **kwargs):
        return [
            {
                "sample_uuid": "u-dad",
                "chr": "1",
                "start": 1,
                "end": 100,
                "hap1": "0",
                "hap2": "1",
                "ps": 5,
                "origin": "paternal|untransmitted",
            },
            {
                "sample_uuid": "u-mom",
                "chr": "1",
                "start": 1,
                "end": 100,
                "hap1": "0",
                "hap2": "1",
                "ps": None,
                "origin": "maternal|unknown",
            },
        ]

    monkeypatch.setattr(haplotype_view_service, "get_interval_track_lineage_hash", good_hash)
    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", stored_rows)

    out = await bed_service._fetch_precomputed_lineage(ctx)
    assert out is not None
    assert out["u-dad"][0]["hap1_lineage"] == "paternal"
    assert out["u-dad"][0]["hap2_lineage"] == "untransmitted"
    assert out["u-mom"][0]["hap1_lineage"] == "maternal"
    assert out["u-mom"][0]["hap2_lineage"] == "unknown"


_AUNT = {
    "relationship_type": "relative",
    "sample_id_a": "MOM",
    "sample_id_b": "AUNT",
    "role_a": "relative",
    "role_b": "relative",
}


def _stored(monkeypatch, *, blocks: str, lineage: str | None) -> None:
    """The digest of the stored blocks and the fingerprint of the stored lineage."""

    async def digest(*args, **kwargs):
        return blocks

    async def lineage_hash(*args, **kwargs):
        return lineage

    monkeypatch.setattr(haplotype_view_service, "interval_track_rows_digest", digest)
    monkeypatch.setattr(haplotype_view_service, "get_interval_track_lineage_hash", lineage_hash)


@pytest.mark.asyncio
async def test_the_blocks_version_changes_with_the_stored_rows_and_with_the_family(monkeypatch):
    """Two answers name the same blocks only while the rows and what they are read with are the same: a
    re-import that has deleted the rows, or written them again, is told apart before its commit."""
    # No relative of unknown degree: nothing waits for the lineage, stored or not.
    _stored(monkeypatch, blocks="2:7", lineage=None)
    state = await haplotype_view_service.haplotype_blocks_state(_ctx())
    assert state == await haplotype_view_service.haplotype_blocks_state(_ctx())
    assert state.version is not None and state.relatives_unread is False
    changed = await haplotype_view_service.haplotype_blocks_state(_ctx(relationship_rows=[]))
    assert changed.version != state.version
    for blocks in ("0:0", "2:8"):
        _stored(monkeypatch, blocks=blocks, lineage=None)
        assert (await haplotype_view_service.haplotype_blocks_state(_ctx())).version != state.version

    assert await haplotype_view_service.haplotype_blocks_state(_ctx(assembly_name=None)) == (None, False)


@pytest.mark.asyncio
async def test_a_relative_of_unknown_degree_is_unread_until_the_lineage_is_of_the_family_as_it_is(monkeypatch):
    ctx = _ctx(relationship_rows=[*_ctx().relationship_rows, _AUNT])
    current = bed_service._lineage_hash(ctx, blocks="2:7")
    _stored(monkeypatch, blocks="2:7", lineage=current)
    read = await haplotype_view_service.haplotype_blocks_state(ctx)
    assert read.relatives_unread is False

    # After an edit, until the background precompute has run: she is grey, and coloured afterwards.
    edited = replace(ctx, affected_sample_names=["KID", "MOM"])
    before = await haplotype_view_service.haplotype_blocks_state(edited)
    assert before.relatives_unread is True
    _stored(monkeypatch, blocks="2:7", lineage=bed_service._lineage_hash(edited, blocks="2:7"))
    after = await haplotype_view_service.haplotype_blocks_state(edited)
    assert after.relatives_unread is False
    assert len({read.version, before.version, after.version}) == 3


@pytest.mark.asyncio
async def test_genomewide_read_serves_precompute_when_present(monkeypatch):
    ctx = _ctx()

    async def precomputed(_context):
        return {
            "u-dad": [
                {
                    "chr": "1",
                    "start": 1,
                    "end": 9,
                    "hap1": "0",
                    "hap2": "1",
                    "ps": None,
                    "hap1_lineage": "paternal",
                    "hap2_lineage": "untransmitted",
                }
            ]
        }

    monkeypatch.setattr(haplotype_view_service, "_fetch_precomputed_lineage", precomputed)
    out = await bed_service._apply_haplotype_lineage_genomewide(
        ctx, segments_by_uuid={"u-dad": []}, chromosomes=["1"]
    )
    assert out["u-dad"][0]["hap1_lineage"] == "paternal"


@pytest.mark.asyncio
async def test_genomewide_read_falls_back_to_grey_when_no_precompute(monkeypatch):
    """With no precompute, relatives must NOT be coloured (the fast grey fallback)."""
    ctx = _ctx()

    async def absent(_context):
        return None

    monkeypatch.setattr(haplotype_view_service, "_fetch_precomputed_lineage", absent)
    # A grandmother (relative, not in the nuclear core) with a stored block.
    ctx.sample_rows.append(
        {"sample_uuid": "u-gma", "sample_id": "GMA", "role": "grandmother", "clinical_status": "unaffected"}
    )
    ctx.sample_uuid_to_name["u-gma"] = "GMA"
    ctx.sample_name_to_uuid["GMA"] = "u-gma"
    out = await bed_service._apply_haplotype_lineage_genomewide(
        ctx,
        segments_by_uuid={"u-gma": [{"chr": "1", "start": 1, "end": 9, "hap1": "0", "hap2": "1"}]},
        chromosomes=["1"],
    )
    # Served (its stored block kept), grey on both lanes.
    assert out["u-gma"] == [
        {"chr": "1", "start": 1, "end": 9, "hap1": "0", "hap2": "1", "hap1_lineage": "unknown", "hap2_lineage": "unknown"}
    ]


_SEGMENTS = {
    "DAD": [
        {
            "chr": "1",
            "start": 1,
            "end": 100,
            "hap1": "0",
            "hap2": "1",
            "ps": 5,
            "hap1_lineage": "paternal",
            "hap2_lineage": "untransmitted",
        }
    ]
}


def _patch_precompute(monkeypatch, events: list[str], *, granted: bool) -> None:
    async def try_lock(session, family_uuid, variant_types):
        events.append(f"lock {family_uuid} {list(variant_types)}")
        return granted

    async def stored_blocks(*args, **kwargs):
        events.append("read blocks")
        return []

    async def blocks_digest(*args, **kwargs):
        return "2:7"

    async def lineage(context, *, segments_by_name):
        return _SEGMENTS

    async def delete(*args, **kwargs):
        events.append("delete lineage")

    async def insert(*args, **kwargs):
        events.append("insert lineage")

    monkeypatch.setattr(haplotype_view_service, "try_lock_family_variant_writes", try_lock)
    monkeypatch.setattr(haplotype_view_service, "fetch_interval_track_rows", stored_blocks)
    monkeypatch.setattr(haplotype_view_service, "interval_track_rows_digest", blocks_digest)
    monkeypatch.setattr(haplotype_view_service, "_compute_genomewide_lineage", lineage)
    monkeypatch.setattr(haplotype_view_service, "delete_interval_tracks", delete)
    monkeypatch.setattr(haplotype_view_service, "insert_interval_track_rows", insert)


@pytest.mark.asyncio
async def test_the_precompute_takes_the_familys_write_locks_before_it_reads_the_blocks(monkeypatch):
    """The lineage track is rewritten under both of the family's write locks, taken before
    the stored blocks are read: a package import's restore and the interval-track uploads
    rewrite the family's tracks under the same locks."""
    events: list[str] = []
    _patch_precompute(monkeypatch, events, granted=True)

    stored = await bed_service.precompute_family_haplotype_lineage(object(), _ctx())

    assert stored == 1
    assert events == [
        "lock fam-uuid ['small_variants', 'structural_variants']",
        "read blocks",
        "delete lineage",
        "insert lineage",
    ]


@pytest.mark.asyncio
async def test_the_precompute_skips_its_run_while_a_writer_holds_the_family(monkeypatch):
    """A writer (an import, an upload, a delete) holds the family's locks for its whole run.
    The precompute neither waits for it nor reads or writes beside it: the next edit runs it
    again, and an import runs it itself at its end."""
    events: list[str] = []
    _patch_precompute(monkeypatch, events, granted=False)

    assert await bed_service.precompute_family_haplotype_lineage(object(), _ctx()) is None
    assert events == ["lock fam-uuid ['small_variants', 'structural_variants']"]
