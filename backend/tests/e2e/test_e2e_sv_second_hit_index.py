"""The SV second-hit badge follows every write to the family's SVs, not only the package import.

The small-variant page flags a variant whose gene is also hit by a structural variant
(the SNV + SV "second hit") from a per-family SV→gene index built on first use. The
index records the storage-level SV data version it was built from (every SV insert,
delete and snapshot restore moves it), and a moved version rebuilds it on the next read,
so after an admin SV delete or a per-sample SV upload the badge describes the family's SVs.

This imports the golden trio into real Postgres + ClickHouse, opens the small variants
(which builds the index), then:

* uploads a per-sample SV file for the mother with a duplication at BRCA2. It is not the
  proband's, so it is listed as not counted, and the paternal deletion stays in trans and
  the badge biallelic.
* deletes the proband's SVs through the admin data endpoint. The BRCA2 badge must stop
  calling the maternal SNV and the paternal deletion biallelic: the father's deletion is
  still stored, but the proband no longer carries it.
* uploads a per-sample SV file for the proband with a deletion over GENE_CH. The GENE_CH
  variants must carry the badge on the next open; the index built before had no GENE_CH
  entry. They lie inside the deletion and are called heterozygous, which contradicts it, so
  the badge lists the deletion and does not count it.

The proband's and the mother's SVs are deleted again, the gene rows the test seeds
removed and the golden trio re-imported at the end, so later modules see the usual
state. Everything runs in one event loop through an in-process ``httpx.ASGITransport``
client (see test_e2e_api_contract.py for why).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.tests.e2e import _harness
from backend.tests.e2e._harness import capture

pytestmark = pytest.mark.integration

FAMILY = "FAM_TRIO"
# The genes the test seeds, by their exons on chr1: the fixture ships none.
_SEEDED_GENES = {"GENE_CH": ((3_900, 4_100), (4_900, 5_100)), "BRCA2": _harness.BRCA2_EXONS}
_DELETE_PROBAND_SVS = "/api/admin/data/samples/PROBAND/structural_variants"
_DELETE_MOTHER_SVS = "/api/admin/data/samples/MOTHER/structural_variants"


def _sniffles_vcf(sample: str, record: list[str]) -> str:
    """A single-sample Sniffles VCF with one record: the shape of a per-sample SV upload."""
    return "\n".join(
        [
            "##fileformat=VCFv4.2",
            "##source=Sniffles2",
            "#" + "\t".join(["CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO", "FORMAT", sample]),
            "\t".join(record),
        ]
    ) + "\n"


# One proband deletion over both GENE_CH variants (chr1:4000 and chr1:5000).
_PROBAND_SV_VCF = _sniffles_vcf(
    "PROBAND",
    ["1", "3600", "svup1", "N", "<DEL>", "60", "PASS", "SVTYPE=DEL;END=5400;SVLEN=-1800;SUPPORT=12", "GT", "0/1"],
)
# A duplication of the mother's own over the BRCA2 SNV (chr1:6000): another SV of the gene
# than the paternal deletion (chr1:7000-12000), which NeedlR did not find in her.
_MOTHER_SV_VCF = _sniffles_vcf(
    "MOTHER",
    ["1", "5800", "svupm1", "N", "<DUP>", "60", "PASS", "SVTYPE=DUP;END=6300;SVLEN=500;SUPPORT=10", "GT", "0/1"],
)


def _second_hits(page: dict) -> list[dict | None]:
    return [variant.get("sv_second_hit") for variant in page["json"]["variants"]]


async def _set_seeded_genes(assembly_id: str, *, remove: bool = False) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        for symbol, exons in _SEEDED_GENES.items():
            await _harness.set_coding_gene(session, assembly_id, symbol, () if remove else exons)


async def _exercise(root: Path) -> dict:
    from httpx import ASGITransport, AsyncClient

    from backend.app.main import app
    from backend.app.services.clickhouse_variant_storage import (
        get_family_structural_variant_data_version,
    )

    facts = await _harness.import_golden_trio(root)
    family_uuid = facts["family_uuid"]
    out: dict = {"facts": facts}

    async def sv_version() -> str:
        return await get_family_structural_variant_data_version(_harness.ASSEMBLY, family_uuid)

    await _set_seeded_genes(facts["assembly_id"])
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://e2e") as ac:
            token = await _harness.login_admin_token(ac)
            ac.headers["Authorization"] = f"Bearer {token}"
            url = f"/api/families/{FAMILY}/small-variants"

            def page(gene: str):
                return ac.get(url, params={"gene": gene, "page": 1, "page_size": 100})

            def upload(sample: str, vcf: str):
                return ac.post(
                    f"/api/structural-variants/upload/{sample}",
                    files={"file": (f"{sample}.sniffles.vcf", vcf.encode(), "text/plain")},
                )

            try:
                # First opens: build the index from the imported SVs.
                out["ch_before"] = capture(await page("GENE_CH"))
                out["brca2_before"] = capture(await page("BRCA2"))
                out["also_hit"] = capture(
                    await ac.get(url, params={"require_sv_second_hit": "true", "page": 1, "page_size": 100})
                )

                out["mother_upload"] = capture(await upload("MOTHER", _MOTHER_SV_VCF))
                out["brca2_with_maternal_dup"] = capture(await page("BRCA2"))

                out["version_before"] = await sv_version()

                out["delete"] = capture(await ac.delete(_DELETE_PROBAND_SVS, params={"confirm": "true"}))
                out["version_after_delete"] = await sv_version()
                out["brca2_after_delete"] = capture(await page("BRCA2"))

                out["upload"] = capture(await upload("PROBAND", _PROBAND_SV_VCF))
                out["version_after_upload"] = await sv_version()
                out["ch_after_upload"] = capture(await page("GENE_CH"))
            finally:
                # Drop the uploaded deletion and duplication (each holds one sample's call);
                # the re-import below restores the two samples' calls in the fixture's SVs.
                out["cleanup_delete"] = capture(
                    await ac.delete(_DELETE_PROBAND_SVS, params={"confirm": "true"})
                )
                out["cleanup_delete_mother"] = capture(
                    await ac.delete(_DELETE_MOTHER_SVS, params={"confirm": "true"})
                )
    finally:
        await _set_seeded_genes(facts["assembly_id"], remove=True)
        # Restore the fixture state (the proband's NeedlR SV calls) for later modules.
        out["restored"] = await _harness.import_golden_trio(root)
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory, request) -> dict:
    from backend.app.services import raw_import_files_pg

    root, mp = _harness.stage_golden_trio(tmp_path_factory, request, "golden_sv_index")
    base = root.parent
    # The upload keeps a managed copy of each file; keep it out of the repository's data/.
    mp.setattr(raw_import_files_pg, "DATA_DIR", base / "data")

    snapshot = _harness.run_async(lambda: _exercise(root))
    assert snapshot["facts"]["completed"] is True, snapshot["facts"]
    return snapshot


def test_the_first_open_sees_the_imported_second_hit_only(run) -> None:
    before = run["ch_before"]
    assert before["status"] == 200, before["text"]
    assert before["json"]["variants"], "the golden trio has two GENE_CH variants"
    assert _second_hits(before) == [None] * len(before["json"]["variants"])

    brca2 = run["brca2_before"]
    assert brca2["status"] == 200, brca2["text"]
    hits = [hit for hit in _second_hits(brca2) if hit]
    assert hits and hits[0]["phase"] == "trans" and hits[0]["deletion_unmasked"] is True


def test_the_filter_keeps_the_genes_an_sv_hits_and_says_how_many_it_read(run) -> None:
    kept = run["also_hit"]
    assert kept["status"] == 200, kept["text"]
    assert {variant["gene"] for variant in kept["json"]["variants"]} == {"BRCA2"}
    assert kept["json"]["sv_second_hit_filter"] == {"svs": 1, "left_out": 0}


def test_a_parents_own_sv_is_listed_and_does_not_hide_the_deletion_in_trans(run) -> None:
    assert run["mother_upload"]["status"] == 200, run["mother_upload"]["text"]
    page = run["brca2_with_maternal_dup"]
    assert page["status"] == 200, page["text"]
    hits = [hit for hit in _second_hits(page) if hit]
    assert hits, "BRCA2 is hit by the paternal deletion and the maternal duplication"
    hit = hits[0]
    # The badge stands for the deletion alone.
    assert (hit["counted"], hit["sv_count"], hit["sv_types"]) == (True, 1, ["DEL"]), hit
    assert (hit["phase"], hit["phase_evidence"], hit["deletion_unmasked"]) == ("trans", "segregation", True), hit
    by_type = {sv["sv_type"]: sv for sv in hit["svs"]}
    deletion, duplication = by_type["DEL"], by_type["DUP"]
    assert (deletion["phase"], deletion["copy_loss"], deletion["not_counted"]) == ("trans", True, None), deletion
    # A gain with an end outside the gene, of the mother alone: no second hit, and no phase.
    assert duplication["not_counted"] == "a gain that leaves a working copy", duplication
    assert (duplication["affected_zygosity"], duplication["phase"]) == (None, "unknown"), duplication


def test_an_admin_sv_delete_moves_the_sv_data_version(run) -> None:
    assert run["delete"]["status"] == 200, run["delete"]["text"]
    assert run["version_after_delete"] != run["version_before"]


def test_the_badge_stops_claiming_a_deletion_the_proband_no_longer_carries(run) -> None:
    after = run["brca2_after_delete"]
    assert after["status"] == 200, after["text"]
    hits = [hit for hit in _second_hits(after) if hit]
    # The father's deletion is still stored, so BRCA2 is still hit by an SV...
    assert hits, "the father's BRCA2 deletion keeps the gene in the index"
    hit = hits[0]
    # ...but not in the proband: it does not count, and has no zygosity and no phase, above
    # all not "biallelic". The index built on the first open is rebuilt once the SV data
    # version moved.
    assert hit["counted"] is False, hit
    assert "no affected person carries it" in [sv["not_counted"] for sv in hit["svs"]], hit
    assert hit["affected_zygosity"] is None, hit
    assert hit["phase"] == "unknown", hit
    assert hit["deletion_unmasked"] is False, hit


def test_a_per_sample_sv_upload_moves_the_sv_data_version(run) -> None:
    assert run["upload"]["status"] == 200, run["upload"]["text"]
    assert run["version_after_upload"] != run["version_after_delete"]


def test_the_uploaded_deletion_reaches_the_second_hit_badge(run) -> None:
    after = run["ch_after_upload"]
    assert after["status"] == 200, after["text"]
    hits = _second_hits(after)
    # The rebuilt index has a GENE_CH entry: every GENE_CH variant carries the badge.
    assert hits and all(hit is not None for hit in hits), hits
    for hit in hits:
        assert hit["gene"] == "GENE_CH"
        assert hit["sv_types"] == ["DEL"]
        assert hit["affected_zygosity"] == "het"
        # Two alleles where the deletion leaves one copy: one of the calls is wrong.
        [deletion] = hit["svs"]
        assert deletion["not_counted"] == "a heterozygous call inside this deletion contradicts it", hit
        assert (hit["counted"], hit["phase"], hit["deletion_unmasked"]) == (False, "unknown", False), hit


def test_golden_trio_is_restored_for_later_modules(run) -> None:
    assert run["cleanup_delete"]["status"] == 200, run["cleanup_delete"]["text"]
    assert run["cleanup_delete_mother"]["status"] == 200, run["cleanup_delete_mother"]["text"]
    assert run["restored"]["completed"] is True
    assert run["restored"]["n_structural_variants"] == run["facts"]["n_structural_variants"]
    assert run["restored"]["brca2_sv_second_hits"] == run["facts"]["brca2_sv_second_hits"]
