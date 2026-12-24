"""T1 end-to-end: import the golden-trio package through the real front door and
assert every stage produced its known-correct output.

Drives ``execute_family_package_import`` against real Postgres + ClickHouse (no
mocks of the pipeline), then reads results back through the same service-layer
queries the API serves. Expected outcomes are pinned in ``fixtures/golden_trio/
EXPECTED.yaml`` (the verification record).

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.integration

_FIXTURE = Path(__file__).parent / "fixtures" / "golden_trio"


@pytest.fixture(scope="module")
def expected() -> dict:
    return yaml.safe_load((_FIXTURE / "EXPECTED.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def facts(tmp_path_factory, request) -> dict:
    """Copy the committed fixture into an authorized temp root and run the import
    once for the whole module."""
    from backend.tests.e2e import _harness

    root, _ = _harness.stage_golden_trio(tmp_path_factory, request, "golden")

    return _harness.run_async(lambda: _harness.import_golden_trio(root))


def test_import_completes_with_all_datasets_imported(facts, expected) -> None:
    assert facts["completed"] is True, facts
    assert facts["error"] is None, facts
    assert facts["family_id"] == expected["family_id"]
    for dataset, status in expected["dataset_status"].items():
        assert facts["dataset_status"].get(dataset) == status, (
            dataset,
            facts["dataset_status"].get(dataset),
            facts["dataset_message"].get(dataset),
        )


def test_pedigree_and_phenotypes_persisted(facts, expected) -> None:
    assert facts["n_samples"] == len(expected["sample_ids"])
    assert facts["n_members"] == len(expected["sample_ids"])
    assert facts["member_roles"] == expected["member_roles"]
    assert facts["n_hpo"] == len(expected["hpo_terms"])


def test_small_variants_ingested(facts, expected) -> None:
    assert facts["n_small_variants"] == expected["snv"]["count"]


def test_compound_het_pair_detected(facts, expected) -> None:
    genes = [g["gene"] for g in facts["comp_het_groups"]]
    assert expected["snv"]["compound_het_gene"] in genes, facts["comp_het_groups"]


def test_compound_het_pair_is_traced_through_the_parents(facts, expected) -> None:
    # One variant from each parent, no read-backed phasing: the same segregation rule as
    # the SNV+SV second hit places the pair in trans.
    group = next(
        g for g in facts["comp_het_groups"] if g["gene"] == expected["snv"]["compound_het_gene"]
    )
    # The gene's one pair, listed with its two variants.
    assert group["n"] == 2, group
    [pair] = group["pairs"]
    assert pair["phase"] == expected["snv"]["compound_het_phase"], group
    assert pair["phase_evidence"] == expected["snv"]["compound_het_phase_evidence"], group


def test_structural_variants_ingested(facts, expected) -> None:
    assert facts["n_structural_variants"] == expected["structural_variants"]["count"]


def test_structural_variants_are_named_by_their_coordinates(facts, expected) -> None:
    # Each NeedlR SV is stored under the id its coordinates and type give it, the
    # breakend's with its mate, not under its record ID, which its annotation keeps.
    assert facts["structural_variant_record_ids"] == {
        variant_id: [record_id] for variant_id, record_id in expected["structural_variants"]["ids"].items()
    }


def test_snv_sv_compound_het_second_hit(facts, expected) -> None:
    hits = facts["brca2_sv_second_hits"]
    assert hits, "expected an SV second-hit overlay on the BRCA2 SNV"
    hit = hits[0]
    exp = expected["sv_second_hit"]
    assert hit["phase"] == exp["phase"], hit
    assert hit["phase_evidence"] == exp["phase_evidence"], hit
    assert hit["has_deletion"] == exp["has_deletion"], hit
    assert hit["deletion_unmasked"] == exp["deletion_unmasked"], hit


def test_the_small_variant_and_the_paternal_deletion_are_listed_as_a_pair(facts, expected) -> None:
    exp = expected["sv_second_hit"]
    pair = {
        "variant_id": exp["pair_variant"], "phase": exp["phase"], "phase_evidence": exp["phase_evidence"],
    }
    listed = (exp["gene"], [exp["pair_variant"]], exp["pair_sv"], exp["pair_sv_inherited_from"], [pair])
    assert facts["brca2_sv_pairs"] == {
        (search, ranked): (1, [listed]) for search in exp["pair_searches"] for ranked in (False, True)
    }


def test_repeat_expansion_pathogenic(facts, expected) -> None:
    proband = [r for r in facts["repeat_rows"] if r["sample_id"] == "PROBAND"]
    assert proband, facts["repeat_rows"]
    row = proband[0]
    assert row["status"] == expected["repeat_expansion"]["proband_status"]
    assert row["gene"] == expected["repeat_expansion"]["gene"]
    assert row["pathogenic_min"] == expected["repeat_expansion"]["pathogenic_min"]


def test_coverage_tracks_registered(facts, expected) -> None:
    # one interval-track source row per sample's coverage BED, summing to all bins
    assert facts["coverage_source_count"] == expected["coverage"]["sources"]
    assert facts["coverage_total_rows"] == expected["coverage"]["total_rows"]


def test_paraphase_results_persisted(facts, expected) -> None:
    assert facts["paraphase_genes"] == expected["paraphase_genes"]
