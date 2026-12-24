"""Which genes of an analysis's panels each member was read deep enough in, end to end (REQ-QC-008).

A long-read WGS package names each sample's per-region depth (mosdepth's ``regions.bed.gz``). Here a
mother and child (a new family each run) go through the package import into real Postgres and
ClickHouse, on a gene reference of six synthetic genes, and through the API this:

* reads the presence check, which names the members with a depth per gene and no gene;
* reads the page before any panel was applied (no gene), then with a panel (its genes that a member
  was not fully assessed in, one never measured and one the reference does not hold among them; the
  worst first), which puts the panel on the family's audit trail, and then without one (every panel
  the analysis applied);
* gives the member who carries a likely pathogenic variant of a gene someone was not assessed in,
  and puts that gene first;
* moves a limit and reads a gene's status again;
* signs the family out: the record holds each member's genes partly and not assessed, against the
  limits and with the profile that set them, and a check matches;
* imports the package again without the mother's regions: the check names the gene coverage as
  changed, and the page names her as without a depth per gene;
* reads the depth of each chromosome from the child's mosdepth summary, over the median of the
  autosomes (REQ-QC-010);
* reads the homozygous stretches and the parental origin of the same package's genotypes, which are
  too few for any (REQ-QC-012), and finds them in the signed record;
* answers a panel CoGA does not hold, and a family outside the caller's projects, 404.

Everything runs in one event loop, with an in-process ``httpx.ASGITransport`` client (see
test_e2e_api_contract.py for why). Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI
``e2e`` job sets it. Synthetic data only.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests._kept_manifest import kept_manifest
from backend.tests.e2e._harness import (
    CLINVAR_NOT_LOADED,
    capture,
    ensure_postgres_schema,
    ok_json,
    place_file,
    write_file,
)

pytestmark = pytest.mark.integration

ANALYSIS = "long_read_wgs"
SIGN_OUT_BODY = {
    **CLINVAR_NOT_LOADED,
    "acknowledge_drift": True,
    "drift_acknowledgement_reason": "e2e: nothing is reported",
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: the synthetic family's genotypes are too few to check",
}

# Each gene's exons, 1-based and inclusive, on chr21, in the windows below.
GENES = {
    "GCDEEP": [(1_000_001, 1_000_400)],
    "GCPART": [(1_010_001, 1_010_200), (1_020_001, 1_020_200)],
    "GCTHIN": [(1_030_001, 1_030_200)],
    "GCCARRIED": [(1_040_001, 1_040_200)],
    # No window lies over it.
    "GCUNREAD": [(1_050_001, 1_050_200)],
    # On no panel: never listed.
    "GCOTHER": [(1_060_001, 1_060_200)],
}
# On the panel, in no gene reference.
NO_REFERENCE = "GCUNKNOWN"
WINDOWS = {
    "CHILD": [(1_000_000, 30), (1_010_000, 30), (1_020_000, 15), (1_030_000, 5), (1_040_000, 30), (1_060_000, 1)],
    "MOTHER": [(1_000_000, 25), (1_010_000, 25), (1_020_000, 25), (1_030_000, 9), (1_040_000, 12), (1_060_000, 1)],
}

# The child's depth per chromosome: 30x over the autosomes, 45x over chr21, one X and one Y.
_SUMMARY = "chrom\tlength\tbases\tmean\tmin\tmax\n" + "".join(
    f"{chrom}\t1000\t{int(depth * 1000)}\t{depth}\t0\t100\n"
    for chrom, depth in [*((f"chr{number}", 30.0) for number in range(1, 21)), ("chr21", 45.0), ("chr22", 30.0),
                         ("chrX", 15.0), ("chrY", 7.5), ("total", 30.0)]
)

VCF_HEADER = [
    "##fileformat=VCFv4.2",
    "##DeepVariant_version=1.6.1",
    "##contig=<ID=chr21,length=46709983>",
    '##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl VEP. Format: '
    'Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|BIOTYPE|CANONICAL|CLIN_SIG">',
    '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
    '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read depth">',
    '##FORMAT=<ID=GQ,Number=1,Type=Integer,Description="Genotype quality">',
    '##FORMAT=<ID=AD,Number=R,Type=Integer,Description="Allelic depths">',
]


def _vcf(samples: dict[str, str]) -> str:
    """The mother heterozygous for a stop gain in GCCARRIED, which the child does not carry."""
    header = "\t".join(["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO", "FORMAT", *samples.values()])
    genotypes = {"CHILD": "0/0:30:60:30,0", "MOTHER": "0/1:12:60:6,6"}
    csq = "CSQ=T|stop_gained|HIGH|GCCARRIED|ENSGCARRIED|Transcript|TXGCCARRIED|protein_coding|YES|"
    row = ["chr21", "1040050", ".", "C", "T", "60", "PASS", csq, "GT:DP:GQ:AD", *(genotypes[role] for role in samples)]
    return "\n".join([*VCF_HEADER, header, "\t".join(row)]) + "\n"


def _package(root: Path, family_id: str, samples: dict[str, str], *, with_regions: list[str]) -> None:
    child, mother = samples["CHILD"], samples["MOTHER"]
    write_file(root, "family.ped", f"{family_id}\t{child}\t0\t{mother}\t2\t2\n{family_id}\t{mother}\t0\t0\t2\t1\n")
    write_file(root, "snv/family.vcf", _vcf(samples))
    lines = [
        "schema_version: 1",
        f"family_id: {family_id}",
        f"analysis_type: {ANALYSIS}",
        "ped: family.ped",
        "datasets:",
        "  snv:",
        "    family_vcf: snv/family.vcf",
        "  qc:",
        "    per_sample:",
    ]
    for role, sample in samples.items():
        stats = write_file(root, f"qc/nanoplot/{sample}NanoStats.txt", "General summary:\nMean read length: 9000.0\n")
        lines += [f"      {sample}:", f"        read_stats: {stats}"]
        if role == "CHILD":
            lines.append(f"        depth_summary: {write_file(root, f'qc/depth/{sample}.mosdepth.summary.txt', _SUMMARY)}")
        if role in with_regions:
            rows = "".join(f"chr21\t{start}\t{start + 500}\t{depth}\n" for start, depth in WINDOWS[role])
            name = f"qc/depth/{sample}/{sample}.regions.bed.gz"
            place_file(root / name, gzip.compress(rows.encode()))
            lines.append(f"        depth_regions: {name}")
    write_file(root, "manifest.yaml", "\n".join(lines) + "\n")


async def _seed_genes(session: Any, assembly_id: str) -> None:
    for gene, exons in GENES.items():
        await session.execute(
            text(
                'INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand, biotype, '
                "description, source, extra) VALUES (CAST(:a AS uuid), :id, :gene, '21', :start, :end, "
                "CAST(:exons AS jsonb), 1, 'protein_coding', '', 'e2e', CAST(:extra AS jsonb)) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "a": assembly_id,
                "id": f"TX{gene}",
                "gene": gene,
                "start": exons[0][0],
                "end": exons[-1][1],
                "exons": json.dumps([{"start": start, "end": end} for start, end in exons]),
                "extra": json.dumps({"gene_type": "protein_coding"}),
            },
        )


async def _exercise(base: Path, family_id: str) -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, project_id, assembly_id = await _harness.ensure_e2e_project(session)
        await _seed_genes(session, assembly_id)
        await session.commit()

    samples = {"CHILD": f"{family_id}_CHILD", "MOTHER": f"{family_id}_MOTHER"}
    root = base / family_id
    root.mkdir()
    out: dict[str, Any] = {"samples": samples, "responses": {}, "imports": []}

    async def imported(with_regions: list[str]) -> None:
        _package(root, family_id, samples, with_regions=with_regions)
        async with sessionmaker() as session:
            result = await package_import.execute_family_package_import(
                session,
                folder_path=str(root),
                manifest_text=kept_manifest(root),
                project_id=project_id,
                dry_run=False,
                user=admin,
                conflict_mode="overwrite",
            )
        out["imports"].append(
            {
                "completed": result.completed,
                "error": result.error,
                "issues": [issue.message for issue in result.validation.errors],
                "datasets": {
                    dataset.dataset_type: (dataset.status, dataset.message)
                    for dataset in result.datasets
                    if dataset.status != "skipped"
                },
            }
        )

    await imported(["CHILD", "MOTHER"])
    if not out["imports"][0]["completed"]:
        return out  # the first test names the dataset that failed

    r = out["responses"]
    url = f"/api/families/{family_id}/gene-coverage"
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        ac.headers["Authorization"] = f"Bearer {await _harness.login_admin_token(ac)}"

        async def read(key: str, **params: Any) -> None:
            r[key] = capture(await ac.get(url, params=params))

        await read("presence", count_only=True)
        await read("before_a_panel")

        panel = capture(
            await ac.post(
                "/api/panels",
                json={
                    "name": f"Coverage {family_id}",
                    "genes": ["GCDEEP", "GCPART", "GCTHIN", "GCCARRIED", "GCUNREAD", NO_REFERENCE],
                },
            )
        )
        out["panel"] = panel
        panel_id = panel["json"]["panel"]["id"]
        await read("panel", panel_id=panel_id)
        await read("applied", include_assessed=True)

        # The mother's variant classified likely pathogenic.
        variants = capture(await ac.get(f"/api/families/{family_id}/small-variants", params={"gene": "GCCARRIED"}))
        out["variants"] = variants
        variant_id = variants["json"]["variants"][0]["id"]
        r["classified"] = capture(
            await ac.put(
                f"/api/families/{family_id}/small-variants/{variant_id}/review",
                # As the reviewer writes it: the class is read off the text (``review_class_label``).
                json={"classification": "Likely pathogenic - class 4"},
            )
        )
        await read("carried")

        # The lower limit moved in the analysis's own profile, and back at the end of the run.
        r["limit"] = capture(
            await ac.put(
                f"/api/admin/qc-thresholds/{ANALYSIS}",
                json={
                    "metric_key": "gene_coverage.region_depth",
                    "warn_value": 20,
                    "error_value": 5,
                    "reason": "e2e: the lower limit",
                },
            )
        )
        await read("lower_limit")

        family = f"/api/families/{family_id}"
        r["signout"] = capture(await _harness.sign_out(ac, f"{family}/report/sign-out", SIGN_OUT_BODY))
        version = (r["signout"]["json"] or {}).get("version")
        r["detail"] = capture(await ac.get(f"{family}/report/sign-outs/{version}"))
        r["check"] = capture(await ac.get(f"{family}/report/sign-out-check"))

        await imported(["CHILD"])
        r["check_after_import"] = capture(await ac.get(f"{family}/report/sign-out-check"))
        await read("after_import")

        r["depth"] = capture(await ac.get(f"/api/families/{family_id}/qc/chromosome-depth"))
        r["depth_of_no_family"] = capture(await ac.get(f"/api/families/{family_id}_X/qc/chromosome-depth"))
        r["homozygosity"] = capture(await ac.get(f"/api/families/{family_id}/qc/homozygosity"))
        r["homozygosity_of_no_family"] = capture(await ac.get(f"/api/families/{family_id}_X/qc/homozygosity"))
        await read("no_such_panel", panel_id=str(uuid4()))
        await read("no_uuid", panel_id="not-a-uuid")
        r["no_such_family"] = capture(await ac.get(f"/api/families/{family_id}_X/gene-coverage"))
    async with sessionmaker() as session:
        out["panel_uses"] = [
            dict(row)
            for row in (
                await session.execute(
                    text(
                        "SELECT e.after ->> 'panel_id' AS panel_id, e.after ->> 'search' AS search "
                        "FROM clinical_audit_events e JOIN families f ON f.id = e.family_id "
                        "WHERE f.family_id = :family AND e.after ? 'panel_id'"
                    ),
                    {"family": family_id},
                )
            ).mappings()
        ]
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("gene_coverage")
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    try:
        return _harness.run_async(lambda: _exercise(base, f"GENECOV_{uuid4().hex[:8].upper()}"))
    finally:
        mp.undo()


def _statuses(body: dict[str, Any]) -> list[tuple[str, list[str]]]:
    return [(gene["gene"], [cell["status"] for cell in gene["samples"]]) for gene in body["genes"]]


def test_the_package_imports_with_its_regions(run: dict[str, Any]) -> None:
    assert run["imports"][0]["completed"] is True, run["imports"]
    assert {name: status for name, (status, _message) in run["imports"][0]["datasets"].items()} == {
        "snv": "imported",
        "qc": "imported",
    }
    assert run["panel"]["status"] in (200, 201), run["panel"]


def test_the_presence_check_names_the_members_with_a_depth_and_no_gene(run: dict[str, Any]) -> None:
    body = ok_json(run, "presence")
    child, mother = run["samples"]["CHILD"], run["samples"]["MOTHER"]
    assert [sample["sample_id"] for sample in body["samples"]] == [child, mother]
    assert (body["genes"], body["gene_count"], body["without_depth"]) == ([], 0, [])


def test_no_gene_is_listed_before_a_panel_was_applied(run: dict[str, Any]) -> None:
    body = ok_json(run, "before_a_panel")
    assert (body["panels"], body["genes"], body["gene_count"]) == ([], [], 0)


def test_a_panels_genes_are_read_per_member_the_least_assessed_first(run: dict[str, Any]) -> None:
    body = ok_json(run, "panel")
    child, mother = run["samples"]["CHILD"], run["samples"]["MOTHER"]
    assert body["limits"] == {
        "assessed_from": 20.0,
        "not_assessed_below": 10.0,
        "assessed_profile": None,
        "not_assessed_profile": None,
    }
    assert len(body["panels"]) == 1 and body["missing_panels"] == []
    assert body["gene_count"] == 6
    assert _statuses(body) == [
        # Never measured, one of them in no gene reference; then the shallowest.
        (NO_REFERENCE, ["not_assessed", "not_assessed"]),
        ("GCUNREAD", ["not_assessed", "not_assessed"]),
        ("GCTHIN", ["not_assessed", "not_assessed"]),
        ("GCCARRIED", ["assessed", "partly"]),
        ("GCPART", ["partly", "assessed"]),
    ]
    part = next(gene for gene in body["genes"] if gene["gene"] == "GCPART")
    assert part["samples"][0] == {
        "sample_id": child,
        "status": "partly",
        "mean": 22.5,
        "lowest": 15.0,
        "measured_percent": 100.0,
    }
    assert [
        (sample["sample_id"], sample["assessed"], sample["partly"], sample["not_assessed"], sample["region_length"])
        for sample in body["samples"]
    ] == [(child, 2, 1, 3, 500), (mother, 2, 1, 3, 500)]
    # Read with the panel's use on the family's audit trail, once.
    assert run["panel_uses"] == [{"panel_id": run["panel"]["json"]["panel"]["id"], "search": "gene_coverage"}]


def test_without_a_panel_every_panel_the_analysis_applied_is_read(run: dict[str, Any]) -> None:
    applied, panel = ok_json(run, "applied"), ok_json(run, "panel")
    assert applied["panels"] == panel["panels"]
    # With the genes everyone was assessed in, last; never a gene on no panel.
    assert _statuses(applied) == [*_statuses(panel), ("GCDEEP", ["assessed", "assessed"])]


def test_a_gene_someone_carries_a_pathogenic_variant_in_comes_first(run: dict[str, Any]) -> None:
    ok_json(run, "classified")
    body = ok_json(run, "carried")
    assert (body["genes"][0]["gene"], body["genes"][0]["pathogenic_in"]) == ("GCCARRIED", [run["samples"]["MOTHER"]])
    assert all(gene["pathogenic_in"] == [] for gene in body["genes"][1:])


def test_a_moved_limit_moves_the_statuses(run: dict[str, Any]) -> None:
    ok_json(run, "limit")
    body = ok_json(run, "lower_limit")
    assert (body["limits"]["not_assessed_below"], body["limits"]["not_assessed_profile"]) == (5.0, ANALYSIS)
    # 5x and 9x: at or above the moved limit.
    assert dict(_statuses(body))["GCTHIN"] == ["partly", "partly"]


def test_the_record_freezes_the_genes_not_fully_assessed_against_the_limits(run: dict[str, Any]) -> None:
    detail = ok_json(run, "detail")
    child, mother = run["samples"]["CHILD"], run["samples"]["MOTHER"]
    section = detail["snapshot"]["gene_coverage"]
    assert section["limits"] == {
        "assessed_from": 20.0,
        "not_assessed_below": 5.0,
        "assessed_profile": ANALYSIS,
        "not_assessed_profile": ANALYSIS,
    }
    assert (section["gene_count"], section["missing_panels"], section["without_depth"]) == (6, [], [])
    first, second = section["samples"]
    assert (first["sample"], first["file"], first["region_length"]) == (child, f"{child}.regions.bed.gz", 500)
    assert first["loaded_at"]
    assert (first["assessed"], first["not_assessed"]) == (2, [NO_REFERENCE, "GCUNREAD"])
    assert first["partly"] == [
        {"gene": "GCPART", "mean": 22.5, "lowest": 15.0, "measured_percent": 100.0},
        {"gene": "GCTHIN", "mean": 5.0, "lowest": 5.0, "measured_percent": 100.0},
    ]
    assert second["sample"] == mother
    assert [gene["gene"] for gene in second["partly"]] == ["GCCARRIED", "GCTHIN"]
    assert detail["verified"] is True
    check = ok_json(run, "check")
    assert check["matches"] is True, check


def test_an_import_without_a_members_regions_takes_the_earlier_ones_away(run: dict[str, Any]) -> None:
    assert run["imports"][1]["completed"] is True, run["imports"]
    check = ok_json(run, "check_after_import")
    assert check["matches"] is False and "gene_coverage" in check["changed_sections"]
    body = ok_json(run, "after_import")
    assert [sample["sample_id"] for sample in body["samples"]] == [run["samples"]["CHILD"]]
    assert body["without_depth"] == [run["samples"]["MOTHER"]]


def test_the_depth_of_each_chromosome_is_read_over_the_median_autosome(run: dict[str, Any]) -> None:
    [child] = ok_json(run, "depth")["samples"]
    assert (child["sample_id"], child["analysis"], child["autosome_depth"]) == (run["samples"]["CHILD"], ANALYSIS, 30.0)
    ratios = {row["chromosome"]: row["ratio"] for row in child["chromosomes"]}
    assert len(ratios) == 24
    assert (ratios["1"], ratios["21"], ratios["X"], ratios["Y"]) == (1.0, 1.5, 0.5, 0.25)
    assert run["responses"]["depth_of_no_family"]["status"] == 404


def test_a_panel_or_a_family_coga_does_not_show_the_caller_is_unknown(run: dict[str, Any]) -> None:
    responses = run["responses"]
    assert (responses["no_such_panel"]["status"], responses["no_such_panel"]["json"]) == (404, {"detail": "Panel not found"})
    assert (responses["no_uuid"]["status"], responses["no_uuid"]["json"]) == (404, {"detail": "Panel not found"})
    assert responses["no_such_family"]["status"] == 404


def test_the_homozygous_stretches_are_read_and_too_few_genotypes_are_told_apart(run: dict[str, Any]) -> None:
    body = ok_json(run, "homozygosity")
    child, mother = run["samples"]["CHILD"], run["samples"]["MOTHER"]

    # The package's genotypes are too few to read any chromosome: said per member, never as a
    # member without a finding.
    assert body["status"] == "assessed"
    assert {member["sample_id"]: member["message"] for member in body["members"]} == {
        child: "Not read: the callset holds too few calls of this sample.",
        mother: "Not read: the callset holds too few calls of this sample.",
    }
    assert all(member["relationships"] == [] and member["warning"] is None for member in body["members"])
    assert body["not_shown"].startswith("Not shown:")
    # The mother is the child's only sampled parent: no trio is read.
    assert body["trios"] == []
    # A family outside the caller's projects answers as an unknown one.
    assert run["responses"]["homozygosity_of_no_family"]["status"] == 404


def test_the_signed_record_freezes_the_homozygous_stretches(run: dict[str, Any]) -> None:
    section = ok_json(run, "detail")["snapshot"]["homozygosity"]

    assert section["callset"] == ok_json(run, "homozygosity")["callset"]
    assert [member["sample_id"] for member in section["members"]] == [
        member["sample_id"] for member in ok_json(run, "homozygosity")["members"]
    ]
    assert section["limits"]["min_length"] == 5_000_000
