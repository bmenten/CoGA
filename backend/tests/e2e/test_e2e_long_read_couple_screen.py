"""A long-read couple screened for carriership, from the pipeline's folder to the screen (E2E).

nf-core/lrsvar writes no PED and no joint callset for a couple: each partner has an
annotated SNV VCF (DeepVariant, VEP), a NeedlR SV VCF and a TRGT VCF of their own. The
scanner lists such a package, Discover drafts it without a PED, and validation takes its
per-sample SNV callsets. Here it goes through the front door end to end:

* Discover proposes the couple from the per-sample folders, each partner sexed by the
  karyotype TRGT ran with, and drafts the per-sample callsets; the import needs no PED;
* the two SNV files are one callset: a site both partners carry is one row with both
  calls, a partner's DeepVariant reference record is kept as their call where the other
  has a variant, and reference-only sites are left out;
* the couple's carrier screen keeps the gene both partners carry a variant in and each
  partner's X-linked variant, and nothing else, ranked by phenotype priority or not;
* the *Carrier couple* page puts the partners' small variants, SVs and Paraphase results together, by the
  genes of the BeGECS panel (REQ-CARR-005): the genes that wait for a class are to assess, *SMN1* is at risk;
* sample-integrity QC reads the couple as a couple, sexes both partners, and says that
  the call set was made one sample at a time;
* the sign-out asks what the screen concludes, in a couple's words, and names the class 5 variants
  that are not on the report and put a child at risk, never the one the mother carries alone, and the genes
  the *Carrier couple* page lists as at risk; "no increased risk" is signed beside them only with a reason
  (REQ-TRACE-031), and the record freezes the page;
* a gene panel requested for the screen takes the place of BeGECS in the family's record and on the page,
  which the sign-out check names (REQ-DIAG-018); taken away again, both read BeGECS as before.

Everything runs in ONE event loop, with an in-process ``httpx.ASGITransport`` client for
the API (see test_e2e_api_contract.py for why). All samples and values are synthetic.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

import gzip
import json
import random
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.e2e._harness import ensure_postgres_schema

pytestmark = pytest.mark.integration

_CSQ_FORMAT = "Allele|Consequence|IMPACT|SYMBOL|Gene|MAX_AF|ClinVar_CLNSIG"


# What the analyst classifies as class 5 and leaves off the report: GENE1 in both partners, GENE2 in the
# mother alone, and the father's X-linked GENEY; and the SV of GENEX.
_CLASSIFIED = ("7-117500100-G-A", "7-117600200-C-T", "2-50000100-C-T", "X-40000100-A-G")
_REASON = "e2e: discussed with the couple before"
_ACKNOWLEDGED = {
    "acknowledge_drift": True,
    "drift_acknowledgement_reason": "e2e: no evidence was frozen",
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": "e2e: synthetic genotypes",
    "acknowledge_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": "e2e: the Paraphase calls are not reviewed",
}


def _header(column: str) -> str:
    return (
        "##fileformat=VCFv4.2\n"
        '##FILTER=<ID=PASS,Description="All filters passed">\n'
        '##FILTER=<ID=RefCall,Description="Genotyping model thinks this site is reference.">\n'
        '##FILTER=<ID=NoCall,Description="Site has depth=0 resulting in no call.">\n'
        "##DeepVariant_version=1.10.0\n"
        + "".join(f"##contig=<ID=chr{name}>\n" for name in [*range(1, 23), "X", "Y"])
        + f'##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl VEP. Format: {_CSQ_FORMAT}">\n'
        + '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        + f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{column}\n"
    )


def _record(
    chrom: str,
    pos: int,
    ref: str,
    alt: str,
    gt: str,
    *,
    filt: str = "PASS",
    gene: str = "",
    impact: str = "MODIFIER",
    consequence: str = "intergenic_variant",
    max_af: str = "0.3",
) -> tuple[int, int, str]:
    csq = f"CSQ={alt}|{consequence}|{impact}|{gene}|{'ENSG_' + gene if gene else ''}|{max_af}|"
    order = 23 if chrom == "X" else int(chrom)
    return order, pos, f"chr{chrom}\t{pos}\t.\t{ref}\t{alt}\t30\t{filt}\t{csq}\tGT:GQ:DP:AD:VAF\t{gt}:30:30:15,15:0.5"


def _vcf(column: str, records: list[tuple[int, int, str]]) -> str:
    return _header(column) + "".join(f"{line}\n" for _order, _pos, line in sorted(records))


def _qc_background(rng: random.Random, *, female: bool) -> list[tuple[int, int, str]]:
    """Common variants enough for the QC to read: autosomal genotypes drawn independently
    (an unrelated couple), and chrX ones heterozygous only in the female partner."""
    records = []
    for index in range(1500):
        chrom = str(1 + index % 22)
        pos = 1_000_000 + index * 1_000
        gt = rng.choice(["0/1", "0/1", "1/1", None])
        if gt is not None:
            records.append(_record(chrom, pos, "A", "G", gt))
    for index in range(400):
        pos = 10_000_000 + index * 5_000
        gt = rng.choice(["0/1", "1/1"]) if female else "1/1"
        records.append(_record("X", pos, "C", "T", gt))
    return records


def _write_package(root: Path, mother: str, father: str) -> None:
    rng = random.Random(7)
    mother_snvs = [
        # GENE1: each partner carries a different rare missense variant -> at risk.
        _record("7", 117_500_100, "G", "A", "0/1", gene="GENE1", impact="MODERATE", consequence="missense_variant", max_af="0.001"),
        # GENE2: only the mother -> no finding.
        _record("2", 50_000_100, "C", "T", "0/1", gene="GENE2", impact="HIGH", consequence="stop_gained", max_af="0.0005"),
        # GENEX on chrX outside the PARs: the female partner's variant alone is a finding.
        _record("X", 31_000_100, "T", "C", "0/1", gene="GENEX", impact="MODERATE", consequence="missense_variant", max_af="0.0002"),
        # The father has a DeepVariant reference record here: kept as his call.
        _record("2", 50_000_500, "A", "C", "0/1", gene="GENE2", impact="MODERATE", consequence="missense_variant", max_af="0.0004"),
        # A reference record in both files: no variant, no row.
        _record("3", 60_000_000, "G", "T", "0/0", filt="RefCall"),
        *_qc_background(rng, female=True),
    ]
    father_snvs = [
        _record("7", 117_600_200, "C", "T", "0/1", gene="GENE1", impact="MODERATE", consequence="missense_variant", max_af="0.002"),
        _record("2", 50_000_500, "A", "C", "0/0", filt="RefCall"),
        _record("3", 60_000_000, "G", "T", "./.", filt="NoCall"),
        # GENEY on chrX outside the PARs: the male partner's hemizygous variant alone is a
        # finding too.
        _record("X", 40_000_100, "A", "G", "1/1", gene="GENEY", impact="HIGH", consequence="stop_gained", max_af="0.0001"),
        *_qc_background(rng, female=False),
    ]
    for sample, karyotype, snvs in ((mother, "XX", mother_snvs), (father, "XY", father_snvs)):
        snv = root / "snv" / sample / "annotation" / f"{sample}_annot.vcf.gz"
        snv.parent.mkdir(parents=True)
        with gzip.open(snv, "wt") as handle:
            # The pipeline names the column after its input, not the sample.
            handle.write(_vcf(f"{sample}_3500_4000", snvs))
        (snv.parent / f"{snv.name}.tbi").write_text("index", encoding="utf-8")
        repeats = root / "repeats" / sample / f"{sample}_tr.vcf"
        repeats.parent.mkdir(parents=True)
        repeats.write_text(
            "##fileformat=VCFv4.2\n"
            f"##trgtCommand=trgt genotype --genome ref.fna --reads {sample}_sort.bam --repeats catalog.bed "
            f"--karyotype {karyotype} --threads 4 --output-prefix {sample}\n"
            f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}_sort\n"
            # One normal HTT call: a TRGT file without a record is refused as a failed
            # analysis, as a real sample's never is.
            "chr4\t3074876\t.\tA\t<STR>\t.\tPASS\tEND=3074933;TRID=HD_HTT;MOTIFS=CAG\tGT:MC\t0/1:17_18\n",
            encoding="utf-8",
        )
        needlr = root / "sv" / sample / "needlr" / f"{sample}_sv_phased.needLR.4.0.vcf.gz"
        needlr.parent.mkdir(parents=True)
        with gzip.open(needlr, "wt") as handle:
            handle.write(
                "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
                f"chrX\t31500000\t.\tN\t<DEL>\t.\t.\tSVLEN=-5000;SVTYPE=DEL;End_Pos=31505000;"
                f"Query_ID={sample}_3500_4000_sv_phased;Genotype={'0/1' if karyotype == 'XX' else '1/1'};"
                "Alt_Reads=9;Genes=GENEX\n"
            )
        (needlr.parent / f"{needlr.name}.tbi").write_text("index", encoding="utf-8")
        paraphase = root / "paraphase" / sample / f"{sample}.paraphase.json"
        paraphase.parent.mkdir(parents=True)
        paraphase.write_text(json.dumps({"smn1": {"smn1_cn": 1, "smn2_cn": 2, "phase_region": "38:chr5:70917100-70961220"}}), encoding="utf-8")


async def _exercise(base: Path, suffix: str) -> dict:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.clickhouse import execute_clickhouse, init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.app.schemas import FamilyPackageManifestBuildRequest
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.family_package_discovery import discover_family_package_manifest
    from backend.app.services.family_package_validation import load_validated_family_package
    from backend.app.services.family_package_source import scan_family_import_packages
    from backend.tests.e2e import _harness

    family_id = f"COUPLE_{suffix}"
    mother, father = f"MOTHER_{suffix}", f"FATHER_{suffix}"
    root = base / family_id
    _write_package(root, mother, father)
    out: dict = {"samples": {"mother": mother, "father": father}, "family_id": family_id}

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(_harness.ASSEMBLY)
    sessionmaker = get_postgres_sessionmaker()
    async with sessionmaker() as session:
        admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    out["listed"] = any(package["name"] == family_id for package in scan_family_import_packages())
    draft = discover_family_package_manifest(
        FamilyPackageManifestBuildRequest(folder_path=str(root))
    )
    out["discover"] = {"valid": draft.valid, "errors": [issue.message for issue in draft.errors], "ped_path": draft.ped_path}
    # The manifest a delivery of the folder keeps, as CoGA made it from what Discover proposed.
    validation, _bundle = load_validated_family_package(root, manifest_text=draft.manifest_yaml)
    out["validation_valid"] = validation.valid

    async with sessionmaker() as session:
        result = await package_import.execute_family_package_import(
            session,
            folder_path=str(root),
            project_id=project_id,
            dry_run=False,
            user=admin,
            conflict_mode="cancel",
            manifest_text=draft.manifest_yaml,
        )
    out["import"] = {
        "completed": result.completed,
        "error": result.error,
        "datasets": {
            dataset.dataset_type: {"status": dataset.status, "summary": dataset.summary}
            for dataset in result.datasets
            if dataset.enabled
        },
    }

    async with sessionmaker() as session:
        from sqlalchemy import text

        family_uuid = (
            await session.execute(text("SELECT id::text FROM families WHERE family_id = :f"), {"f": family_id})
        ).scalar_one()
    rows = await execute_clickhouse(
        f"SELECT variantId, `calls.sampleId`, `calls.gt`, `calls.filters` "
        f"FROM {_small_table_name(_harness.ASSEMBLY, 'entries')} "
        "WHERE family_guid = %(family_guid)s AND sign = 1 AND chrom IN ('2', '3', '7') AND pos >= 50000000 "
        "ORDER BY variantId",
        {"family_guid": family_uuid},
    )
    out["rows"] = {
        str(variant_id): {str(sample): (str(gt), list(filters)) for sample, gt, filters in zip(samples, gts, filters_)}
        for variant_id, samples, gts, filters_ in rows
    }

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e", timeout=120) as ac:
        token = await _harness.login_admin_token(ac)
        ac.headers["Authorization"] = f"Bearer {token}"
        family = await ac.get(f"/api/families/{family_id}")
        out["family"] = family.json() if family.status_code == 200 else {"status": family.status_code}
        screen_params = [
            ("expanded_carrier_screening", "true"),
            ("impact", "HIGH"),
            ("impact", "MODERATE"),
            ("max_gnomad_af", "0.01"),
            ("max_gnomad_popmax_af", "0.01"),
            ("clinvar_pathogenic_override", "true"),
            ("exclude_clinvar", "Benign"),
            ("exclude_clinvar", "Likely benign"),
            ("page_size", "100"),
        ]
        screen = await ac.get(f"/api/families/{family_id}/small-variants", params=screen_params)
        out["screen"] = {"status": screen.status_code, "json": screen.json()}
        ranked = await ac.get(
            f"/api/families/{family_id}/small-variants",
            params=[*screen_params, ("prioritize", "true")],
        )
        out["screen_ranked"] = {"status": ranked.status_code, "json": ranked.json()}
        panel = await ac.post("/api/panels", json={"name": "BeGECS v3", "genes": ["GENE1", "GENE2", "GENEX", "GENEY"]})
        assert panel.status_code in (200, 201), panel.text
        try:
            await _screened_and_signed(ac, family_id, out)
        finally:
            await ac.delete(f"/api/panels/{panel.json()['panel']['id']}")
    return out


async def _screened_and_signed(ac: Any, family_id: str, out: dict) -> None:
    """What the couple's pages and its sign-out say while CoGA holds the panel."""
    from backend.tests.e2e import _harness

    couple = await ac.get(f"/api/families/{family_id}/couple-screen")
    out["couple"] = {"status": couple.status_code, "json": couple.json()}
    qc = await ac.get(f"/api/families/{family_id}/qc/sample-integrity")
    out["qc"] = {"status": qc.status_code, "json": qc.json()}
    svs = await ac.get(f"/api/families/{family_id}/structural-variants", params=[("page_size", "10")])
    out["svs"] = {"status": svs.status_code, "json": svs.json()}

    reviews = [("small-variants", variant_id) for variant_id in _CLASSIFIED]
    reviews.append(("structural-variants", svs.json()["variants"][0]["id"]))
    out["reviews"] = [
        (await ac.put(f"/api/families/{family_id}/{kind}/{key}/review", json={"tags": ["acmg_class_5"]})).status_code
        for kind, key in reviews
    ]
    out["couple_reviewed"] = (await ac.get(f"/api/families/{family_id}/couple-screen")).json()
    sign_out = f"/api/families/{family_id}/report/sign-out"
    for key, outcome in (
        ("asked", None),
        ("without_reason", {"code": "no_finding"}),
        ("signed", {"code": "no_finding", "reason": _REASON}),
    ):
        out[key] = _harness.capture(
            await _harness.sign_out(ac, sign_out, {**_ACKNOWLEDGED, "outcome": outcome})
        )
    out["check"] = _harness.capture(await ac.get(f"/api/families/{family_id}/report/sign-out-check"))
    await _screened_on_a_requested_panel(ac, family_id, out)


async def _screened_on_a_requested_panel(ac: Any, family_id: str, out: dict) -> None:
    """The same couple once a panel of one gene is requested for its screen, and once it is taken away."""
    from backend.tests.e2e import _harness

    made = await ac.post("/api/panels", json={"name": f"Couple panel {family_id}", "genes": ["GENE1"]})
    panel_id = made.json()["panel"]["id"]
    asked, removed = ([panel_id], []), ([], [panel_id])
    for key, (panel_ids, replaces) in (("requested", asked), ("not_requested", removed)):
        family = await ac.put(
            f"/api/families/{family_id}/requested-panels",
            json={"analysis": None, "panel_ids": panel_ids, "replaces": replaces},
        )
        couple = await ac.get(f"/api/families/{family_id}/couple-screen")
        check = _harness.capture(await ac.get(f"/api/families/{family_id}/report/sign-out-check"))
        out[key] = {
            "family": family.json()["carrier_panel"],
            "page": couple.json()["panel"],
            "genes": {gene["gene"]: gene["on_panel"] for gene in couple.json()["at_risk"]},
            "changed": check["json"]["changed_sections"],
        }
    await ac.delete(f"/api/panels/{panel_id}")


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict:
    from backend.app.core.config import settings
    from backend.tests.e2e import _harness

    base = tmp_path_factory.mktemp("long_read_couple")
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "family_import_roots", [str(base)])
    try:
        return _harness.run_async(lambda: _exercise(base, uuid4().hex[:8].upper()))
    finally:
        mp.undo()


def test_the_package_is_listed_and_discovered_without_a_ped(run) -> None:
    assert run["listed"] is True
    assert run["discover"] == {"valid": True, "errors": [], "ped_path": None}
    assert run["validation_valid"] is True


def test_the_import_completes_with_every_dataset(run) -> None:
    imported = run["import"]
    assert imported["completed"] is True, imported
    statuses = {name: dataset["status"] for name, dataset in imported["datasets"].items()}
    assert statuses == {"snv": "imported", "sv_needlr": "imported", "repeats_trgt": "imported", "paraphase": "imported"}


def test_the_couple_is_recorded_with_each_partners_sex(run) -> None:
    mother, father = run["samples"]["mother"], run["samples"]["father"]
    members = {member["sample_id"]: (member["sex"], member["role"]) for member in run["family"]["members"]}
    assert members == {mother: ("female", "mother"), father: ("male", "father")}
    couples = [
        {relationship["sample_id_a"], relationship["sample_id_b"]}
        for relationship in run["family"]["relationships"]
        if relationship["relationship_type"] == "couple"
    ]
    assert couples == [{mother, father}]


def test_the_two_files_are_one_callset(run) -> None:
    mother, father = run["samples"]["mother"], run["samples"]["father"]
    rows = run["rows"]
    assert rows == {
        "2-50000100-C-T": {mother: ("0/1", ["PASS"])},
        # The father's reference record is his call where the mother has a variant.
        "2-50000500-A-C": {father: ("0/0", ["RefCall"]), mother: ("0/1", ["PASS"])},
        "7-117500100-G-A": {mother: ("0/1", ["PASS"])},
        "7-117600200-C-T": {father: ("0/1", ["PASS"])},
    }
    snv = run["import"]["datasets"]["snv"]["summary"]
    assert snv["source_format"] == "deepvariant"
    # chr3:60000000 is reference in one file and uncalled in the other: left out.
    assert snv["skipped_filtered"] == 2
    assert snv["excluded_calls_kept"] == 1


def _screen_genes(page: dict, samples: dict) -> list[tuple[str | None, list[str], dict[str, list[str]], bool, bool]]:
    """A carrier screen's genes as the page lists them: each gene's variants, those each
    partner carries (by role, whichever the couple link names first), whether both
    partners carry one, and X-linked."""
    role_of = {samples["mother"]: "mother", samples["father"]: "father"}

    def locus(variant: dict) -> str:
        return f"{variant['chr']}-{variant['start']}-{variant['ref']}-{variant['alt']}"

    genes = []
    for group in page["json"]["variant_groups"]:
        assert group["group_type"] == "carrier_gene", group
        loci = {variant["id"]: locus(variant) for variant in group["variants"]}
        genes.append(
            (
                group["gene"],
                sorted(loci.values()),
                {
                    role_of[sample]: sorted(loci[variant_id] for variant_id in partner["variant_ids"])
                    for partner in group["partners"]
                    for sample in partner["samples"]
                },
                group["both_partners_carry"],
                group["x_linked"],
            )
        )
    return sorted(genes, key=lambda gene: str(gene[0]))


# GENE1, which both partners carry a variant in, with each partner's; each partner's
# X-linked gene on its own.
_SCREEN_GENES = [
    (
        "GENE1",
        ["7-117500100-G-A", "7-117600200-C-T"],
        {"mother": ["7-117500100-G-A"], "father": ["7-117600200-C-T"]},
        True,
        False,
    ),
    ("GENEX", ["X-31000100-T-C"], {"mother": ["X-31000100-T-C"], "father": []}, False, True),
    ("GENEY", ["X-40000100-A-G"], {"mother": [], "father": ["X-40000100-A-G"]}, False, True),
]


def test_the_carrier_screen_keeps_the_shared_gene_and_each_partners_x_linked_variant(run) -> None:
    screen = run["screen"]
    assert screen["status"] == 200, screen["json"]
    assert screen["json"]["variants"] == []
    assert _screen_genes(screen, run["samples"]) == _SCREEN_GENES
    assert screen["json"]["total"] == 3
    assert not screen["json"].get("candidates_capped")


def test_the_ranked_carrier_screen_keeps_the_same_findings(run) -> None:
    # Phenotype prioritization orders the screen and keeps what it keeps: never the
    # mother's two GENE2 variants, a gene only she carries a variant in.
    screen, ranked = run["screen"], run["screen_ranked"]
    assert ranked["status"] == 200, ranked["json"]
    assert ranked["json"]["variants"] == []
    assert _screen_genes(ranked, run["samples"]) == _screen_genes(screen, run["samples"]) == _SCREEN_GENES
    assert ranked["json"]["total"] == screen["json"]["total"] == 3
    ranks = [
        variant["priority"]["rank"] for group in ranked["json"]["variant_groups"] for variant in group["variants"]
    ]
    assert sorted(ranks) == [1, 2, 3, 4]
    assert not ranked["json"].get("candidates_capped")
    assert not ranked["json"].get("ranking_truncated")


def test_the_couple_page_reads_every_data_type_of_both_partners(run) -> None:
    couple = run["couple"]
    assert couple["status"] == 200, couple["json"]
    page = couple["json"]
    assert (page["panel"]["name"], page["panel"]["version"], page["panel"]["gene_count"]) == ("BeGECS v3", 1, 4)
    role_of = {run["samples"]["mother"]: "mother", run["samples"]["father"]: "father"}
    roles = [role_of[partner["samples"][0]] for partner in page["partners"]]

    def carried(group: str) -> dict[str, dict[str, list[str]]]:
        return {
            gene["gene"]: {
                role: [finding["kind"] for finding in partner["findings"]]
                for role, partner in zip(roles, gene["partners"], strict=True)
            }
            for gene in page[group]
        }

    # One copy of SMN1 in both. Nothing else has a class or a ClinVar classification yet; GENE2, which
    # the mother alone carries, is in no list.
    assert carried("at_risk") == {"SMN1": {"mother": ["paraphase"], "father": ["paraphase"]}}
    assert carried("to_assess") == {
        gene: {role: ["small_variant"] * len(partners[role]) for role in roles}
        for gene, _, partners, _, _ in _SCREEN_GENES
    }
    # The assembly holds no transcripts here, so the page says that no SV was read.
    assert "No SV was read: the assembly holds no coding transcript of the genes." in page["not_read"]


def test_qc_reads_a_couple_from_one_file_per_partner(run) -> None:
    qc = run["qc"]
    assert qc["status"] == 200, qc["json"]
    body = qc["json"]
    mother, father = run["samples"]["mother"], run["samples"]["father"]
    assert body["application"] == "couple"
    assert {check["sample_id"]: (check["inferred_sex"], check["status"]) for check in body["sex_checks"]} == {
        mother: ("female", "pass"),
        father: ("male", "pass"),
    }
    [relatedness] = body["relatedness_checks"]
    assert relatedness["inferred_relationship"] == "unrelated"
    assert any("made one sample at a time" in note for note in body["notes"])


def test_each_partners_needlr_calls_are_theirs(run) -> None:
    svs = run["svs"]
    assert svs["status"] == 200, svs["json"]
    mother, father = run["samples"]["mother"], run["samples"]["father"]
    [deletion] = svs["json"]["variants"]
    called = {genotype["sample"]: genotype["gt"] for genotype in deletion["genotypes"]}
    assert called == {mother: "0/1", father: "1/1"}


def test_the_sign_out_names_the_class_5_variants_that_put_a_child_at_risk(run) -> None:
    assert run["reviews"] == [200] * 5
    assert run["asked"]["status"] == 409, run["asked"]
    detail = run["asked"]["json"]["detail"]
    assert (detail["gate"], detail["reported"]) == ("outcome", [])
    options = {option["code"]: option for option in detail["options"]}
    assert options["no_finding"]["label"] == "No increased risk found for the couple"
    named, at_risk = options["no_finding"]["contradicted_by"]
    # The page lists GENE1, the father's X-linked GENEY, and SMN1 by Paraphase; the SV of GENEX was not read.
    assert at_risk == "At risk on the Carrier couple page: GENE1, GENEY, SMN1."
    # GENE1, which both partners carry one in, and the X-linked genes; never GENE2, the mother's alone.
    assert [gene in named for gene in ("GENE1", "GENEX", "GENEY", "GENE2")] == [True, True, True, False]
    assert options["inconclusive"] == {
        "code": "inconclusive",
        "label": "Inconclusive",
        "contradicted_by": [],
        "asks_reason": True,
    }


def test_the_record_freezes_the_couple_as_its_page_shows_it(run) -> None:
    assert run["signed"]["json"]["snapshot"]["carrier_couple"] == run["couple_reviewed"]
    assert [gene["gene"] for gene in run["couple_reviewed"]["at_risk"]] == ["GENE1", "GENEY", "SMN1"]


def test_no_increased_risk_is_signed_beside_them_only_with_a_reason(run) -> None:
    assert run["without_reason"]["status"] == 422, run["without_reason"]
    assert run["signed"]["status"] == 200, run["signed"]["text"][:2000]
    [named] = [
        option["contradicted_by"]
        for option in run["asked"]["json"]["detail"]["options"]
        if option["code"] == "no_finding"
    ]
    snapshot = run["signed"]["json"]["snapshot"]
    # The folder names no analysis: its Sample QC reads the two as a couple.
    assert (snapshot["analysis_type"], snapshot["sample_qc"]["application"]) == (None, "couple")
    assert snapshot["outcome"] == {
        "code": "no_finding",
        "label": "No increased risk found for the couple",
        "contradicted_by": named,
        "reason": _REASON,
    }
    listed = {(item["kind"], item["variant_id"]) for item in snapshot["unreported_pathogenic"]["variants"]}
    assert {key for kind, key in listed if kind == "small_variant"} == set(_CLASSIFIED) - {"2-50000100-C-T"}
    assert sum(kind == "structural_variant" for kind, _key in listed) == 1
    assert snapshot["unreported_pathogenic"]["one_partner_only"] == 1
    # The outcome is the sign-out's own: the check compares the report, which has not changed.
    assert run["check"]["json"]["matches"] is True, run["check"]


def test_the_couple_is_read_on_the_panel_requested_for_the_screen(run) -> None:
    requested, again = run["requested"], run["not_requested"]
    assert requested["family"] == requested["page"]
    assert requested["page"]["name"] == f"Couple panel {run['family_id']}"
    # GENEY is no longer a gene of the panel; its class 5 variant keeps it on the page.
    assert requested["genes"] == {"GENE1": True, "GENEY": False, "SMN1": False}
    # The page read the panel, so it is one the family's analysis applied, and stays one.
    assert requested["changed"] == ["requested_panels", "gene_panels", "carrier_couple"]
    assert again["family"] == again["page"] == run["couple"]["json"]["panel"]
    assert again["genes"] == {"GENE1": True, "GENEY": True, "SMN1": False}
    assert again["changed"] == ["gene_panels"]
