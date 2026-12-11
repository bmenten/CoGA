from __future__ import annotations

import random
from datetime import datetime, timezone
from typing import Any, get_args, get_type_hints

import pytest

from backend.app.main import app
from backend.app.routers import families_reports
from backend.app.services import report_signout_service
from backend.app.schemas.signed_record import SnapshotSampleQc
from backend.tests._signed_record_fixture import built, json_of, relatedness_check, sample_qc
from backend.app.services.access_control import CurrentUser
from backend.app.services.sample_integrity_qc import (
    IBS0_PARENT_CHILD_MAX,
    IBS0_PARENT_CHILD_SHARE_OF_UNRELATED,
    Ibs0Cut,
    MIN_MENDEL_SITES,
    MIN_RELATEDNESS_SITES,
    MIN_X_SITES,
    PaternityCheck,
    PedigreeSpec,
    ReadSexCall,
    SampleIntegrityReport,
    SexCheck,
    _evaluate_sex,
    _mendelian_check,
    _relationship_status,
    classify_relatedness,
    evaluate_fetal_sex,
    evaluate_nipt_category_qc,
    evaluate_paternity,
    evaluate_sample_integrity,
    ibs0_parent_child_cut,
    infer_sex,
    king_relatedness,
    mendelian_stats,
    profile_for,
    resolve_application,
    shares_allele,
)

_WGS = profile_for("wgs")

N_SITES = 4_000


def _founder(rng: random.Random, n: int = N_SITES, p: float = 0.5):
    return [(int(rng.random() < p), int(rng.random() < p)) for _ in range(n)]


def _child(rng: random.Random, father, mother):
    # Inherit one allele from each parent at every site.
    return [(rng.choice(f), rng.choice(m)) for f, m in zip(father, mother)]


def _trio(seed: int):
    rng = random.Random(seed)
    father = _founder(rng)
    mother = _founder(rng)
    child = _child(rng, father, mother)
    return father, mother, child


# --- KING relatedness --------------------------------------------------------

def test_king_duplicate_is_half() -> None:
    father, _mother, _child = _trio(1)
    kinship, ibs0, n = king_relatedness(father, father)
    assert n == N_SITES
    assert kinship == 0.5
    assert classify_relatedness(kinship, ibs0, n) == "duplicate"


def test_king_parent_child_is_first_degree_with_zero_ibs0() -> None:
    father, _mother, child = _trio(2)
    kinship, ibs0, n = king_relatedness(father, child)
    assert 0.18 < kinship < 0.32  # ~0.25
    assert ibs0 == 0.0  # a true parent and child are never opposite homozygotes
    assert classify_relatedness(kinship, ibs0, n) == "parent-child"


def test_king_unrelated_parents_are_unrelated() -> None:
    father, mother, _child = _trio(3)
    kinship, ibs0, n = king_relatedness(father, mother)
    assert kinship < 0.0442
    assert classify_relatedness(kinship, ibs0, n) == "unrelated"


def test_king_full_siblings_are_first_degree_with_nonzero_ibs0() -> None:
    rng = random.Random(4)
    father = _founder(rng)
    mother = _founder(rng)
    sib1 = _child(rng, father, mother)
    sib2 = _child(rng, father, mother)
    kinship, ibs0, n = king_relatedness(sib1, sib2)
    assert 0.18 < kinship < 0.32
    assert ibs0 > 0.0  # siblings can be opposite homozygotes
    assert classify_relatedness(kinship, ibs0, n) == "sibling"


def test_classify_relatedness_needs_minimum_sites() -> None:
    assert classify_relatedness(0.25, 0.0, 10) == "indeterminate"


# --- Sex inference -----------------------------------------------------------

def test_infer_sex_male_from_hemizygous_x() -> None:
    # Males call essentially no heterozygotes on the X.
    x = [(1, 1) if i % 2 else (0, 0) for i in range(N_SITES)]
    inferred, het_rate, n = infer_sex(x)
    assert inferred == "male"
    assert het_rate == 0.0
    assert n == N_SITES


def test_infer_sex_female_from_heterozygous_x() -> None:
    rng = random.Random(5)
    x = _founder(rng)  # ~50% het
    inferred, het_rate, _n = infer_sex(x)
    assert inferred == "female"
    assert het_rate is not None and het_rate > 0.15


def test_infer_sex_indeterminate_without_enough_sites() -> None:
    inferred, _rate, n = infer_sex([(0, 1), (1, 1)])
    assert inferred == "indeterminate"
    assert n == 2


# --- Mendelian errors --------------------------------------------------------

def test_mendelian_clean_trio_has_no_errors() -> None:
    father, mother, child = _trio(6)
    informative, errors = mendelian_stats(child, father, mother)
    assert informative == N_SITES
    assert errors == 0


def test_mendelian_swapped_child_has_many_errors() -> None:
    father, mother, _child = _trio(7)
    stranger = _founder(random.Random(99))  # unrelated "child"
    informative, errors = mendelian_stats(stranger, father, mother)
    assert informative == N_SITES
    # An unrelated child violates transmission at a large fraction of sites.
    assert errors / informative > 0.1


def test_mendelian_single_parent_flags_no_shared_allele() -> None:
    # child shares an allele with the parent at every site -> no error.
    parent = [(0, 1)] * 100
    child_ok = [(1, 1)] * 100
    informative, errors = mendelian_stats(child_ok, parent, None)
    assert (informative, errors) == (100, 0)
    # child homozygous for an allele the parent lacks -> error every site.
    child_bad = [(0, 0)] * 100
    parent_alt = [(1, 1)] * 100
    informative, errors = mendelian_stats(child_bad, parent_alt, None)
    assert (informative, errors) == (100, 100)


def test_one_shared_allele_rule_for_allele_indices_and_alleles() -> None:
    # the Sample QC (allele indices) and the phased markers (the alleles) kept a copy
    # each of the single-parent rule.
    from backend.app.services import phased_marker_service

    assert shares_allele((0, 1), (1, 1)) and not shares_allele((0, 0), (1, 1))
    assert shares_allele(("A", "G"), ("G", "G")) and not shares_allele(("A", "A"), ("G", "G"))
    assert phased_marker_service.shares_allele is shares_allele


# --- Orchestration ----------------------------------------------------------

def _trio_spec(sexes: dict[str, str]) -> PedigreeSpec:
    return PedigreeSpec(
        recorded_sex=sexes,
        parents_of={"CHILD": {"father": "FATHER", "mother": "MOTHER"}},
    )


def test_evaluate_clean_trio_passes() -> None:
    father, mother, child = _trio(10)
    autosomal = {"FATHER": father, "MOTHER": mother, "CHILD": child}
    x = {
        "FATHER": [(0, 0)] * N_SITES,
        "MOTHER": _founder(random.Random(11)),
        "CHILD": [(0, 0)] * N_SITES,
    }
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    report = evaluate_sample_integrity(autosomal, x, spec, profile=_WGS)

    assert report.overall_status == "pass"
    pc = [c for c in report.relatedness_checks if c.expected_relationship == "parent-child"]
    assert len(pc) == 2 and all(c.status == "pass" for c in pc)
    assert all(c.status == "pass" for c in report.mendelian_checks)
    assert all(c.status == "pass" for c in report.sex_checks)


def test_evaluate_swapped_child_fails_relatedness_and_mendel() -> None:
    father, mother, _child = _trio(12)
    stranger = _founder(random.Random(123))
    autosomal = {"FATHER": father, "MOTHER": mother, "CHILD": stranger}
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    report = evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)

    assert report.overall_status == "fail"
    pc = [c for c in report.relatedness_checks if c.expected_relationship == "parent-child"]
    assert any(c.status == "fail" for c in pc)
    assert any(c.status == "fail" for c in report.mendelian_checks)


def test_evaluate_sex_mismatch_fails() -> None:
    father, mother, child = _trio(13)
    autosomal = {"FATHER": father, "MOTHER": mother, "CHILD": child}
    # CHILD genotypes on X are heterozygous (female-like) but recorded male.
    x = {"CHILD": _founder(random.Random(14))}
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    report = evaluate_sample_integrity(autosomal, x, spec, profile=_WGS)

    child_sex = next(c for c in report.sex_checks if c.sample_id == "CHILD")
    assert child_sex.inferred_sex == "female"
    assert child_sex.status == "fail"
    assert report.overall_status == "fail"


# --- Sex from the reads (ngs-bits) without chrX genotypes ----------------------

_PGT = profile_for("pgt")
# What the PGT pipeline's ngs-bits SampleGender read off each sample's chrY/chrX read ratio.
_MALE_READS = ReadSexCall("male", reads_chry=10_500, reads_chrx=100_000, ratio_chry_chrx=0.105)
_FEMALE_READS = ReadSexCall("female", reads_chry=150, reads_chrx=125_000, ratio_chry_chrx=0.0012)
_MALE_EVIDENCE = (
    "ngs-bits chrY/chrX read ratio 0.1050, 10,500 chrY and 100,000 chrX reads, from the pipeline; "
    "no chrX genotypes"
)
_FEMALE_EVIDENCE = (
    "ngs-bits chrY/chrX read ratio 0.0012, 150 chrY and 125,000 chrX reads, from the pipeline; "
    "no chrX genotypes"
)


def _pgt_family(sexes: dict[str, str] | None = None):
    """A PGT family's imputed autosomal genotypes (no chrX) and pedigree: the parents, an
    embryo and the index, a child of both."""
    rng = random.Random(30)
    father, mother = _founder(rng), _founder(rng)
    autosomal = {
        "FATHER1": father,
        "MOTHER1": mother,
        "EMB1": _child(rng, father, mother),
        "INDEX1": _child(rng, father, mother),
    }
    spec = PedigreeSpec(
        recorded_sex=sexes or {"FATHER1": "male", "MOTHER1": "female", "EMB1": "female", "INDEX1": "male"},
        parents_of={child: {"father": "FATHER1", "mother": "MOTHER1"} for child in ("EMB1", "INDEX1")},
        roles={"FATHER1": "father", "MOTHER1": "mother", "EMB1": "embryo", "INDEX1": "index"},
    )
    return autosomal, spec


_PGT_READS = {
    "FATHER1": _MALE_READS,
    "MOTHER1": _FEMALE_READS,
    "EMB1": _FEMALE_READS,
    "INDEX1": _MALE_READS,
}


def test_without_chrx_genotypes_the_sex_check_compares_the_ngsbits_sex() -> None:
    # An imputed PGT callset has no chrX: every sex check could not run, so every family
    # warned and every sign-out had to be acknowledged. The pipeline's ngs-bits read each
    # sample's sex off its chrY/chrX read ratio: that is compared with the record instead,
    # and the message says the sex was read from the reads.
    autosomal, spec = _pgt_family()
    report = evaluate_sample_integrity(autosomal, {}, spec, profile=_PGT, read_sex=_PGT_READS)

    checks = {c.sample_id: c for c in report.sex_checks}
    assert {s: (c.status, c.inferred_sex, c.x_sites) for s, c in checks.items()} == {
        "EMB1": ("pass", "female", 0),
        "FATHER1": ("pass", "male", 0),
        "INDEX1": ("pass", "male", 0),
        "MOTHER1": ("pass", "female", 0),
    }
    assert checks["FATHER1"].message == f"Read-inferred sex matches the record ({_MALE_EVIDENCE})."
    assert checks["MOTHER1"].message == f"Read-inferred sex matches the record ({_FEMALE_EVIDENCE})."
    assert checks["INDEX1"].message == f"Read-inferred sex matches the record ({_MALE_EVIDENCE})."
    # An embryo whose PED records a sex is compared with it, as the parents and the index are.
    assert checks["EMB1"].message == f"Read-inferred sex matches the record ({_FEMALE_EVIDENCE})."
    # Every sample was checked: no note names one, and the family passes.
    assert report.notes == []
    assert report.overall_status == "pass"


@pytest.mark.parametrize(
    ("sample_id", "recorded", "call", "status", "message"),
    [
        # A sex the reads contradict fails as a genotype mismatch does, the embryo's too.
        (
            "MOTHER1", "female", _MALE_READS, "fail",
            f"Recorded female but the reads indicate male ({_MALE_EVIDENCE}) — possible sample swap or mislabel.",
        ),
        (
            "EMB1", "female", _MALE_READS, "fail",
            f"Recorded female but the reads indicate male ({_MALE_EVIDENCE}) — possible sample swap or mislabel.",
        ),
        # No recorded sex to compare with: not confirmed.
        (
            "INDEX1", "unknown", _MALE_READS, "warn",
            f"Sex not recorded; the reads indicate male ({_MALE_EVIDENCE}).",
        ),
        # An embryo's sex is rarely known before it is tested (its PED gives sex 0): it passes
        # with the sex the reads indicate, which no record confirms.
        (
            "EMB1", "unknown", _MALE_READS, "pass",
            f"Embryo's sex not recorded; the reads indicate male ({_MALE_EVIDENCE}).",
        ),
        # Reads that tell no sex still warn for an embryo without a recorded sex.
        (
            "EMB1", "unknown",
            ReadSexCall("indeterminate", reads_chry=4_500, reads_chrx=100_000, ratio_chry_chrx=0.045), "warn",
            "Could not infer sex from the reads (ngs-bits chrY/chrX read ratio 0.0450, 4,500 chrY and "
            "100,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
        # ngs-bits read no sex: not confirmed, as an indeterminate genotype sex.
        (
            "FATHER1", "male",
            ReadSexCall("indeterminate", reads_chry=4_500, reads_chrx=100_000, ratio_chry_chrx=0.045), "warn",
            "Could not infer sex from the reads (ngs-bits chrY/chrX read ratio 0.0450, 4,500 chrY and "
            "100,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
        # The pipeline gave the call without its numbers.
        (
            "FATHER1", "male", ReadSexCall("male"), "pass",
            "Read-inferred sex matches the record (ngs-bits chrY/chrX read ratio, from the pipeline; "
            "no chrX genotypes).",
        ),
    ],
)
def test_the_ngsbits_sex_is_graded_as_the_genotype_sex(sample_id, recorded, call, status, message) -> None:
    sexes = {"FATHER1": "male", "MOTHER1": "female", "EMB1": "female", "INDEX1": "male", sample_id: recorded}
    autosomal, spec = _pgt_family(sexes)
    report = evaluate_sample_integrity(
        autosomal, {}, spec, profile=_PGT, read_sex={**_PGT_READS, sample_id: call}
    )

    check = next(c for c in report.sex_checks if c.sample_id == sample_id)
    assert (check.status, check.message) == (status, message)
    assert check.inferred_sex == call.inferred_sex
    assert report.overall_status == status
    # The sample was checked, though not confirmed: the note names no sample.
    assert report.notes == []


def test_genotype_sex_stays_first_when_there_are_chrx_genotypes() -> None:
    # The chrX genotypes say male; ngs-bits, read for the sample, is not consulted.
    autosomal, spec = _pgt_family()
    x = {"FATHER1": [(0, 0)] * N_SITES}
    report = evaluate_sample_integrity(
        autosomal, x, spec, profile=_PGT, read_sex={**_PGT_READS, "FATHER1": _FEMALE_READS}
    )

    father = next(c for c in report.sex_checks if c.sample_id == "FATHER1")
    assert (father.status, father.inferred_sex, father.x_sites) == ("pass", "male", N_SITES)
    assert father.message.startswith("Genotype-inferred sex matches the record")


def test_a_sample_without_a_called_chrx_site_reads_the_ngsbits_sex_and_one_without_it_is_named() -> None:
    # The callset holds chrX sites, but none of them called for the mother: she has no chrX
    # genotypes and is sexed from her reads. The index has no ngs-bits call either: his
    # check could not run, and the note names him alone.
    autosomal, spec = _pgt_family()
    x = {
        "FATHER1": [(0, 0)] * N_SITES,
        "MOTHER1": [None] * N_SITES,
        "EMB1": _founder(random.Random(31)),
    }
    reads = {"MOTHER1": _FEMALE_READS}
    report = evaluate_sample_integrity(autosomal, x, spec, profile=_PGT, read_sex=reads)

    checks = {c.sample_id: c for c in report.sex_checks}
    assert {s: c.status for s, c in checks.items()} == {
        "EMB1": "pass",
        "FATHER1": "pass",
        "INDEX1": "skip",
        "MOTHER1": "pass",
    }
    assert checks["MOTHER1"].message == f"Read-inferred sex matches the record ({_FEMALE_EVIDENCE})."
    # Sexed from its genotypes, the embryo's check carries no note about the ngs-bits call.
    assert checks["EMB1"].message.startswith("Genotype-inferred sex matches the record")
    assert checks["INDEX1"].message == "No chrX genotypes available for sex inference."
    assert report.notes == [f"Sex could not be checked for sample INDEX1. {_NOT_A_PASS}"]
    assert report.overall_status == "warn"


# --- Application resolution + per-profile gating -----------------------------

def test_resolve_application_per_input_shape() -> None:
    assert resolve_application(analysis_types=["monogenic_nipt"], roles={}, parents_of={}, person_count=3) == "nipt"
    assert resolve_application(
        analysis_types=(), roles={"E1": "embryo", "F": "father", "M": "mother"},
        parents_of={"E1": {"father": "F", "mother": "M"}}, person_count=3,
    ) == "pgt"
    assert resolve_application(analysis_types=(), roles={"A": "father", "B": "mother"}, parents_of={}, person_count=2) == "couple"
    assert resolve_application(analysis_types=(), roles={"A": "proband"}, parents_of={}, person_count=1) == "single"
    assert resolve_application(
        analysis_types=(), roles={"P": "proband", "F": "father", "M": "mother"},
        parents_of={"P": {"father": "F", "mother": "M"}}, person_count=3,
    ) == "wgs"
    # Several members and no parent-child edge, not a couple: the shape tells nothing, and
    # every check runs where the data allows.
    unknown = resolve_application(
        analysis_types=(), roles={"A": "proband", "B": "sibling", "C": "relative"}, parents_of={}, person_count=3
    )
    assert unknown == "unknown"
    assert (profile_for(unknown).run_sex, profile_for(unknown).run_relatedness, profile_for(unknown).run_mendelian) == (
        True,
        True,
        True,
    )


def test_single_profile_runs_sex_only() -> None:
    autosomal = {"S": _founder(random.Random(20))}
    x = {"S": [(0, 0)] * N_SITES}
    spec = PedigreeSpec(recorded_sex={"S": "male"}, parents_of={})
    report = evaluate_sample_integrity(autosomal, x, spec, profile=profile_for("single"))
    assert report.application == "single"
    assert report.sex_checks and report.sex_checks[0].status == "pass"
    assert report.relatedness_checks == [] and report.mendelian_checks == []


def test_a_family_holding_both_nipts_gets_the_monogenic_nipts_checks() -> None:
    # The conventional NIPT adds no check; the monogenic NIPT's run whichever came first.
    for types in (["monogenic_nipt", "conventional_nipt"], ["conventional_nipt", "monogenic_nipt"]):
        assert resolve_application(analysis_types=types, roles={}, parents_of={}, person_count=4) == "nipt"


def test_a_conventional_nipt_plasma_gets_no_genotype_check() -> None:
    # Owner decision of 2026-11-19: ccnv's output holds no genotypes, and as for a PGT embryo
    # the fetal sex is known only from the analysis (ccnv's call, in the cNIPT result). One
    # maternal plasma, recorded female, is no "single sample" whose sex is checked.
    application = resolve_application(
        analysis_types=["conventional_nipt"], roles={"CFDNA1": "mother"}, parents_of={}, person_count=1
    )
    assert application == "cnipt"
    profile = profile_for(application)
    assert (profile.run_sex, profile.run_relatedness, profile.run_mendelian, profile.run_paternity) == (
        False,
        False,
        False,
        False,
    )
    spec = PedigreeSpec(recorded_sex={"CFDNA1": "female"}, parents_of={})
    report = evaluate_sample_integrity({"CFDNA1": []}, {"CFDNA1": []}, spec, profile=profile)
    assert (report.application, report.application_label) == ("cnipt", "Conventional NIPT (maternal plasma)")
    # Nothing ran: no check could not run, and the verdict says so without a warning.
    assert report.sex_checks == [] and report.relatedness_checks == [] and report.mendelian_checks == []
    assert report.overall_status == "skip"
    assert report.notes == []


def test_couple_profile_keeps_unrelated_confirmation_and_flags_relatedness() -> None:
    rng = random.Random(21)
    a = _founder(rng)
    b = _founder(rng)  # independent -> unrelated
    spec = PedigreeSpec(recorded_sex={"A": "male", "B": "female"}, parents_of={})
    ok = evaluate_sample_integrity({"A": a, "B": b}, {}, spec, profile=profile_for("couple"))
    # The expected-unrelated confirmation is kept (not suppressed) for couples.
    assert len(ok.relatedness_checks) == 1
    assert ok.relatedness_checks[0].inferred_relationship == "unrelated"
    assert ok.relatedness_checks[0].status == "pass"
    # A secretly-identical couple (sample mixup / consanguinity) is flagged.
    dup = evaluate_sample_integrity({"A": a, "B": a}, {}, spec, profile=profile_for("couple"))
    assert dup.relatedness_checks[0].status == "fail"
    assert dup.overall_status == "fail"


def test_nipt_profile_runs_no_genotype_checks() -> None:
    # NIPT skips genotype sex/relatedness/Mendelian even if genotypes are passed.
    father, mother, child = _trio(22)
    autosomal = {"FATHER": father, "MOTHER": mother, "CHILD": child}
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    report = evaluate_sample_integrity(autosomal, {}, spec, profile=profile_for("nipt"))
    assert report.application == "nipt"
    assert report.sex_checks == []
    assert report.relatedness_checks == []
    assert report.mendelian_checks == []


def test_nipt_profile_summary_names_the_checks_it_runs() -> None:
    # The NIPT page runs fetal sex (from paternal-X transmission, no chrY) and chrX-zygosity
    # sex for the father and the cfDNA sample; its summary said the first was "not yet
    # wired" and that chrX-heterozygosity sex did not apply.
    summary = profile_for("nipt").summary
    lowered = summary.lower()
    assert "not yet wired" not in lowered
    assert "heterozygosity sex do not apply" not in lowered
    assert "fetal sex" in lowered and "paternal-x" in lowered
    assert "chrx" in lowered and "father" in lowered and "cfdna sample" in lowered
    # What genuinely does not run on a maternal/fetal mixture is said.
    assert "relatedness" in lowered and "mendelian" in lowered
    # What the paternity check counts (below): the father's alleles in the plasma,
    # homozygous and heterozygous apart, not the classification's categories 7 and 8.
    assert "categories 7/8" not in summary
    assert "paternal-transmitted" not in summary
    assert "the father's alleles in the plasma" in summary
    assert "homozygous" in summary and "heterozygous" in summary
    # The checks the classification does feed are named.
    assert "the category distribution is checked" in summary


def _paternity(hom: tuple[int, int], het: tuple[int, int]):
    return evaluate_paternity(
        "FATHER",
        hom_alt_transmitted=hom[0],
        hom_alt_not_transmitted=hom[1],
        het_transmitted=het[0],
        het_not_transmitted=het[1],
    )


def test_evaluate_paternity_supported_vs_mixup() -> None:
    # The true father: his homozygous alleles all seen but a few dropouts, half his het ones.
    ok = _paternity((485, 15), (1020, 980))
    assert ok.status == "pass" and ok.transmitted_sites == 485 + 1020 and ok.hom_alt_not_transmitted == 15
    # Another man's file: far from all his homozygous alleles, and a quarter of his het ones.
    # Pooled, a third of its alleles were absent, which the old 40% warning let through.
    bad = _paternity((200, 300), (500, 1500))
    assert bad.status == "fail" and "another father" in bad.message
    # Either signal alone decides when the other has too few sites.
    assert _paternity((40, 30), (0, 0)).status == "fail"
    assert _paternity((0, 0), (20, 80)).status == "fail"
    assert _paternity((36, 2), (0, 0)).status == "pass"
    # A homozygous rate between the two bounds warns.
    assert _paternity((85, 15), (50, 50)).status == "warn"
    # Too few paternal-informative sites -> warn, not a confident verdict.
    thin = _paternity((5, 1), (10, 9))
    assert thin.status == "warn" and "Too few" in thin.message
    assert _paternity((0, 0), (0, 0)).status == "warn"


def test_the_paternity_message_says_which_way_the_rates_miss() -> None:
    # Nearly all his het alleles seen fails as surely as too few, but it does not mean they are
    # absent: one fetus shows only half, so the plasma holds more of his DNA than a fetus's.
    high = _paternity((500, 0), (1996, 4))
    assert high.status == "fail"
    assert "More of the father's het alleles are in the plasma than one fetus inherits" in high.message
    assert "largely absent" not in high.message and "another father" not in high.message
    # One decimal: 1996 of 2000 is 99.8%, not "100%".
    assert "1996 of 2000 (99.8%) of his het alleles seen (half expected)" in high.message
    assert "500 of 500 (100.0%) of his homozygous alleles seen (all expected)" in high.message
    low = _paternity((200, 300), (500, 1500))
    assert low.message.startswith("The father's alleles are largely absent from the plasma")
    # The warnings name their side too.
    assert _paternity((100, 0), (70, 30)).message.startswith("More of the father's het alleles in the plasma than expected")
    assert _paternity((85, 15), (50, 50)).message.startswith("Fewer of the father's alleles in the plasma than expected")
    # His homozygous alleles too few and his het ones too many fits no fetus of his.
    both = _paternity((50, 50), (90, 10))
    assert both.status == "fail" and both.message.startswith("The father's alleles in the plasma fit no fetus of his")


def test_unverifiable_paternity_names_the_sites_without_plasma_depth() -> None:
    check = evaluate_paternity(
        "FATHER", hom_alt_transmitted=0, hom_alt_not_transmitted=0, het_transmitted=0, het_not_transmitted=0,
        without_plasma_depth=152,
    )
    assert check.status == "warn"
    assert "The plasma's depth is not known at 152 of the father's sites" in check.message
    # Without such sites the warning says only that there are too few.
    assert "depth" not in _paternity((5, 1), (10, 9)).message


def test_a_paternity_check_is_pass_warn_or_fail_never_skip() -> None:
    # the check's status allowed "skip", which evaluate_paternity never gives (too few
    # sites warns), so the NIPT route had to silence the type it serves (pass, warn or fail).
    # The signed record freezes it the same way.
    assert set(get_args(get_type_hints(PaternityCheck)["status"])) == {"pass", "warn", "fail"}


# --- The NIPT paternity check's totals say what they count ----------------------
#
# The check reads the father's alleles in the plasma, at the autosomal sites where the mother
# does not carry them and the depth leaves a transmitted allele all but impossible to miss: his
# homozygous alleles must all be seen, about half of his heterozygous ones. Its totals are
# ``transmitted_sites`` (the sites where his allele is seen, homozygous and heterozygous) and
# ``hom_alt_not_transmitted`` (his homozygous sites where it is not), each served once, under
# the name the check's other counts and the signed record share, never as
# ``cat7_transmitted``, ``cat8_absent`` or ``hom_alt_absent_sites``. The NIPT summary does not
# count the classification's categories 7 and 8 (checked with the other NIPT checks it names,
# above). No signed record holds a total: the snapshot keeps the check's four counts, which the
# totals are worked out from.

_OLD_TOTAL_NAMES = {"cat7_transmitted", "cat8_absent", "hom_alt_absent_sites"}


def _nipt_report() -> SampleIntegrityReport:
    """A NIPT family's Sample QC as the service builds it: the true father, his homozygous
    alleles all seen but 15 coverage dropouts, half his heterozygous ones."""
    paternity = _paternity((485, 15), (1020, 980))
    spec = PedigreeSpec(recorded_sex={}, parents_of={})
    return evaluate_sample_integrity({}, {}, spec, profile=profile_for("nipt"), paternity_check=paternity)


@pytest.mark.asyncio
async def test_the_paternity_check_serves_its_totals_under_what_they_count(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sample_qc(*_args: Any, **_kwargs: Any) -> SampleIntegrityReport:
        return _nipt_report()

    monkeypatch.setattr(families_reports, "get_family_sample_integrity_qc", sample_qc)
    admin = CurrentUser(
        id="00000000-0000-0000-0000-000000000001",
        username="admin@example.com",
        email="admin@example.com",
        role="admin",
        created_at=datetime.now(timezone.utc),
    )

    served = await families_reports.get_family_sample_integrity_qc_endpoint(
        "FAM_NIPT_ENG4", None, session=None, user=admin  # type: ignore[arg-type]
    )

    assert served.paternity_check is not None
    check = served.paternity_check.model_dump()
    assert not _OLD_TOTAL_NAMES & set(check)
    assert check["transmitted_sites"] == 485 + 1020
    assert check["hom_alt_not_transmitted"] == 15
    assert check["informative_sites"] == 485 + 15 + 1020 + 980
    assert check["status"] == "pass"

    schema = app.openapi()["components"]["schemas"]["SampleIntegrityPaternityCheckOut"]
    assert not _OLD_TOTAL_NAMES & set(schema["properties"])
    assert "transmitted_sites" in schema["required"]


def test_a_record_signed_now_stores_the_new_summary_and_neither_total() -> None:
    stored = json_of(report_signout_service._canonical_sample_qc(_nipt_report()))

    assert stored["application"] == "nipt"
    assert stored["application_summary"] == profile_for("nipt").summary
    assert "categories 7/8" not in stored["application_summary"]
    # The four counts both totals are worked out from, and neither total, under any name.
    assert set(stored["paternity_check"]) == {
        "father",
        "hom_alt_transmitted",
        "hom_alt_not_transmitted",
        "het_transmitted",
        "het_not_transmitted",
        "status",
        "message",
    }


def test_evaluate_fetal_sex_wraps_the_call() -> None:
    female = evaluate_fetal_sex("female", 12, 0, 12)
    assert female.status == "pass" and "female" in female.message
    male = evaluate_fetal_sex("male", 0, 15, 15)
    assert male.status == "pass" and "male" in male.message
    unknown = evaluate_fetal_sex("indeterminate", 1, 2, 3)
    assert unknown.status == "warn" and "too few" in unknown.message
    # Enough sites, but about as many seen as absent: not this father's X, or noise.
    split = evaluate_fetal_sex("indeterminate", 6, 8, 14)
    assert split.status == "warn" and "check paternity" in split.message


def test_evaluate_nipt_category_qc() -> None:
    # ~50% maternal transmission (30/60), no de-novo excess -> pass.
    ok = evaluate_nipt_category_qc({1: 0, 2: 30, 3: 16, 4: 14, 7: 40, 8: 2})
    assert ok.status == "pass"
    assert ok.maternal_inherited == 30 and ok.maternal_informative == 60
    # De-novo (cat 1) excess -> fail (artifacts / contamination).
    denovo = evaluate_nipt_category_qc({1: 50, 2: 30, 3: 15, 4: 15})
    assert denovo.status == "fail" and "de-novo" in denovo.message
    # Maternal transmission far from 50% -> fail (wrong mother / sample issue).
    skewed = evaluate_nipt_category_qc({2: 90, 3: 5, 4: 5})
    assert skewed.status == "fail" and "maternal transmission" in skewed.message


def test_wgs_keeps_coparent_check_and_flags_consanguinity() -> None:
    father, mother, child = _trio(30)
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})

    # Unrelated parents: the co-parent check is KEPT (visible) and confirms no consanguinity.
    report = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother, "CHILD": child}, {}, spec, profile=_WGS
    )
    coparent = [c for c in report.relatedness_checks if {c.sample_a, c.sample_b} == {"FATHER", "MOTHER"}]
    assert len(coparent) == 1
    assert coparent[0].status == "pass" and "consanguinity" in coparent[0].message.lower()

    # Parents share genotypes (look related) -> flagged as consanguinity.
    report2 = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": father, "CHILD": child}, {}, spec, profile=_WGS
    )
    coparent2 = [c for c in report2.relatedness_checks if {c.sample_a, c.sample_b} == {"FATHER", "MOTHER"}]
    assert len(coparent2) == 1
    assert coparent2[0].status == "fail" and "consanguinity" in coparent2[0].message.lower()


# --- Two samples of one person (same-individual links) ------------------------


def _trio_with_second_mother_sample(second_mother):
    """A trio whose mother has a second sample, MOTHER2, linked as the same individual."""
    father, mother, child = _trio(40)
    spec = PedigreeSpec(
        recorded_sex={"FATHER": "male", "MOTHER": "female", "MOTHER2": "female", "CHILD": "male"},
        parents_of={"CHILD": {"father": "FATHER", "mother": "MOTHER"}},
        same_individual=[("MOTHER2", "MOTHER")],
    )
    autosomal = {"FATHER": father, "MOTHER": mother, "MOTHER2": second_mother(mother), "CHILD": child}
    return evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)


def _pair(report, a: str, b: str):
    [check] = [c for c in report.relatedness_checks if {c.sample_a, c.sample_b} == {a, b}]
    return check


def test_two_samples_of_one_person_are_expected_identical_and_in_each_others_place() -> None:
    report = _trio_with_second_mother_sample(lambda mother: list(mother))

    same = _pair(report, "MOTHER", "MOTHER2")
    assert (same.expected_relationship, same.status) == ("same-individual", "pass")
    assert same.message.startswith("Confirmed the same individual")
    # What the pedigree records of the mother is expected of her second sample too: the child's
    # parent, and the father's co-parent (no consanguinity).
    child = _pair(report, "CHILD", "MOTHER2")
    assert (child.expected_relationship, child.status) == ("parent-child", "pass")
    coparent = _pair(report, "FATHER", "MOTHER2")
    assert coparent.status == "pass" and "consanguinity" in coparent.message.lower()
    assert all(check.status == "pass" for check in report.relatedness_checks)


def test_a_maternal_plasma_of_the_same_woman_is_never_compared_as_her_duplicate() -> None:
    # Two plasmas of one woman (or her germline sample and a plasma), linked as the same
    # individual: each is a mixture of her DNA and one pregnancy's fetus, never her duplicate
    # (the owner's decision of 2026-11-21). No relatedness or Mendelian check reads a plasma.
    father, mother, child = _trio(42)
    plasma = _founder(random.Random(43))
    spec = PedigreeSpec(
        recorded_sex={"FATHER": "male", "MOTHER": "female", "PLASMA": "female", "CHILD": "male"},
        parents_of={"CHILD": {"father": "FATHER", "mother": "MOTHER"}},
        same_individual=[("PLASMA", "MOTHER")],
        mixtures=frozenset({"PLASMA"}),
    )
    autosomal = {"FATHER": father, "MOTHER": mother, "PLASMA": plasma, "CHILD": child}
    report = evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)
    assert not [check for check in report.relatedness_checks if "PLASMA" in (check.sample_a, check.sample_b)]
    assert all(check.status == "pass" for check in report.relatedness_checks)
    # The plasma's own child: no Mendelian check reads it as a parent either.
    as_parent = PedigreeSpec(
        recorded_sex=spec.recorded_sex,
        parents_of={"CHILD": {"father": "FATHER", "mother": "PLASMA"}},
        mixtures=frozenset({"PLASMA"}),
    )
    mendel = evaluate_sample_integrity(autosomal, {}, as_parent, profile=_WGS).mendelian_checks
    assert [check.parents for check in mendel] == [["FATHER"]]


def test_a_second_sample_that_is_not_the_person_fails_as_a_possible_swap() -> None:
    report = _trio_with_second_mother_sample(lambda _mother: _founder(random.Random(41)))

    same = _pair(report, "MOTHER", "MOTHER2")
    assert (same.expected_relationship, same.status) == ("same-individual", "fail")
    assert "Recorded as the same individual but genotypes look unrelated" in same.message
    assert "possible sample swap" in same.message
    assert _pair(report, "CHILD", "MOTHER2").status == "fail"
    assert report.overall_status == "fail"


def _two_people_sampled_twice():
    """A trio whose mother (M1 = M2) and child (C1 = C2) each have two samples, and whose father
    has two (F1 = F2): the pedigree records F1 and M1 as C1's parents only."""
    father, mother, child = _trio(42)
    spec = PedigreeSpec(
        recorded_sex={"F1": "male", "F2": "male", "M1": "female", "M2": "female", "C1": "male", "C2": "male"},
        parents_of={"C1": {"father": "F1", "mother": "M1"}},
        same_individual=[("M1", "M2"), ("C2", "C1"), ("F2", "F1")],
    )
    autosomal = {
        "F1": father, "F2": list(father), "M1": mother, "M2": list(mother), "C1": child, "C2": list(child),
    }
    return evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)


def test_two_people_sampled_twice_each_expect_their_relationship_of_every_pair_of_their_samples() -> None:
    report = _two_people_sampled_twice()

    for parent in ("F1", "F2", "M1", "M2"):
        for child in ("C1", "C2"):
            check = _pair(report, parent, child)
            assert (check.expected_relationship, check.status) == ("parent-child", "pass"), (parent, child)
    # Co-parents: every pair of a sample of the father and a sample of the mother.
    for father in ("F1", "F2"):
        for mother in ("M1", "M2"):
            check = _pair(report, father, mother)
            assert check.status == "pass" and "consanguinity" in check.message.lower(), (father, mother)
    for a, b in (("F1", "F2"), ("M1", "M2"), ("C1", "C2")):
        assert _pair(report, a, b).expected_relationship == "same-individual"
    # Nothing fails (the sex checks, without chrX genotypes, could not run: a warning).
    assert all(check.status == "pass" for check in [*report.relatedness_checks, *report.mendelian_checks])
    assert report.overall_status == "warn"


def test_children_whose_recorded_mothers_are_two_samples_of_one_person_are_siblings() -> None:
    rng = random.Random(43)
    father, mother = _founder(rng), _founder(rng)
    first, second = _child(rng, father, mother), _child(rng, father, mother)
    spec = PedigreeSpec(
        recorded_sex={"F": "male", "M1": "female", "M2": "female", "S1": "male", "S2": "female"},
        parents_of={"S1": {"father": "F", "mother": "M1"}, "S2": {"father": "F", "mother": "M2"}},
        same_individual=[("M1", "M2")],
    )
    autosomal = {"F": father, "M1": mother, "M2": list(mother), "S1": first, "S2": second}

    report = evaluate_sample_integrity(autosomal, {}, spec, profile=_WGS)

    siblings = _pair(report, "S1", "S2")
    assert (siblings.expected_relationship, siblings.status) == ("sibling", "pass")
    assert _pair(report, "M2", "S1").expected_relationship == "parent-child"
    assert all(check.status == "pass" for check in report.relatedness_checks)


def test_the_application_counts_people_not_samples() -> None:
    # One person sampled twice is a single; a couple with a partner sampled twice is a couple.
    assert resolve_application(analysis_types=(), roles={"A": "proband", "A2": "relative"}, parents_of={}, person_count=1) == "single"
    assert resolve_application(
        analysis_types=(), roles={"A": "relative", "A2": "relative", "B": "relative"}, parents_of={}, person_count=2
    ) == "couple"


def _one_person_sampled_twice(second):
    """A family whose only person is sampled twice (PROBAND and PROBAND2, linked as the same
    individual), with PROBAND2's genotypes ``second(PROBAND's)``: a single."""
    proband = _founder(random.Random(50))
    spec = PedigreeSpec(
        recorded_sex={"PROBAND": "female", "PROBAND2": "female"},
        parents_of={},
        same_individual=[("PROBAND2", "PROBAND")],
    )
    autosomal = {"PROBAND": proband, "PROBAND2": second(proband)}
    application = resolve_application(analysis_types=(), roles={"PROBAND": "proband"}, parents_of={}, person_count=1)
    return evaluate_sample_integrity(autosomal, {}, spec, profile=profile_for(application))


def test_one_person_sampled_twice_is_a_single_whose_two_samples_are_compared() -> None:
    report = _one_person_sampled_twice(list)

    assert report.application == "single" and not profile_for("single").run_relatedness
    same = _pair(report, "PROBAND", "PROBAND2")
    assert (same.expected_relationship, same.status) == ("same-individual", "pass")
    assert same.message.startswith("Confirmed the same individual")
    assert report.mendelian_checks == []


def test_a_single_whose_second_sample_is_another_person_fails_as_a_possible_swap() -> None:
    report = _one_person_sampled_twice(lambda _proband: _founder(random.Random(51)))

    same = _pair(report, "PROBAND", "PROBAND2")
    assert (same.expected_relationship, same.status) == ("same-individual", "fail")
    assert "Recorded as the same individual but genotypes look unrelated" in same.message
    assert report.overall_status == "fail"


def test_a_single_whose_two_samples_share_too_few_sites_gates_the_sign_out() -> None:
    # The second sample has no call at the sites read (absent from the callset, say): the pair
    # cannot be compared, which is no pass.
    report = _one_person_sampled_twice(lambda proband: [None] * len(proband))

    same = _pair(report, "PROBAND", "PROBAND2")
    assert (same.expected_relationship, same.status, same.informative_sites) == ("same-individual", "warn", 0)
    from backend.app.services import signout_gate_messages

    assert signout_gate_messages._unverifiable_swap_checks(signout_gate_messages._canonical_sample_qc(report)) == [
        "Samples PROBAND and PROBAND2: too few shared sites to assess relatedness "
        "(kinship 0.000, IBS0 0.00%, 0 sites)."
    ]


def test_a_profile_without_relatedness_compares_only_the_samples_of_one_person() -> None:
    # A monogenic NIPT (no genotype relatedness) whose father is sampled twice: his two samples
    # are compared, no other pair, and never a plasma, linked to the mother's second plasma.
    rng = random.Random(52)
    father, plasma = _founder(rng), _founder(rng)
    spec = PedigreeSpec(
        recorded_sex={"FATHER1": "male", "FATHER2": "male", "PLASMA": "female", "PLASMA2": "female"},
        parents_of={},
        same_individual=[("FATHER1", "FATHER2"), ("PLASMA", "PLASMA2")],
        mixtures=frozenset({"PLASMA", "PLASMA2"}),
    )
    autosomal = {"FATHER1": father, "FATHER2": list(father), "PLASMA": plasma, "PLASMA2": list(plasma)}

    report = evaluate_sample_integrity(autosomal, {}, spec, profile=profile_for("nipt"))

    assert [(c.sample_a, c.sample_b, c.expected_relationship, c.status) for c in report.relatedness_checks] == [
        ("FATHER1", "FATHER2", "same-individual", "pass")
    ]
    assert report.mendelian_checks == []
    # Without a same-individual link the profile compares nothing.
    unlinked = PedigreeSpec(recorded_sex=spec.recorded_sex, parents_of={}, mixtures=spec.mixtures)
    assert evaluate_sample_integrity(autosomal, {}, unlinked, profile=profile_for("nipt")).relatedness_checks == []


def test_a_same_individual_pair_with_too_few_sites_gates_the_sign_out() -> None:
    qc = built(
        SnapshotSampleQc,
        sample_qc(
            relatedness_checks=[
                relatedness_check(
                    "MOTHER",
                    "MOTHER2",
                    expected_relationship="same-individual",
                    informative_sites=MIN_RELATEDNESS_SITES - 1,
                    message="Too few shared sites to assess relatedness.",
                )
            ]
        ),
    )

    from backend.app.services import signout_gate_messages

    assert signout_gate_messages._unverifiable_swap_checks(qc) == [
        "Samples MOTHER and MOTHER2: too few shared sites to assess relatedness."
    ]


# --- The overall verdict: a check that could not run is a warning ------------

# The sentence that closes the note naming the samples whose sex was not checked.
_NOT_A_PASS = "A check that could not run counts as a warning, not a pass."


def test_a_sex_check_that_could_not_run_makes_the_overall_a_warning_and_names_the_sample() -> None:
    # The father has no chrX genotypes, so his sex check could not run ("skip"), and every
    # other check passes. A skip ranked below a pass, so the family read "All
    # sample-integrity checks passed", and that pass was frozen into the signed report.
    father, mother, child = _trio(10)
    x = {"MOTHER": _founder(random.Random(11)), "CHILD": [(0, 0)] * N_SITES}
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    report = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother, "CHILD": child}, x, spec, profile=_WGS
    )

    assert {c.sample_id: c.status for c in report.sex_checks} == {
        "CHILD": "pass",
        "FATHER": "skip",
        "MOTHER": "pass",
    }
    ran = report.relatedness_checks + report.mendelian_checks
    assert ran and all(c.status == "pass" for c in ran)
    assert report.overall_status == "warn"
    assert report.notes == [f"Sex could not be checked for sample FATHER. {_NOT_A_PASS}"]


def test_the_note_names_every_sample_whose_sex_could_not_be_checked() -> None:
    # A call set without chrX: no sample is sexed, while relatedness and the Mendelian
    # check confirm the trio. A single sample whose only check could not run warns too
    # (it does not read "not run", as if nothing had been asked of it).
    father, mother, child = _trio(10)
    spec = _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"})
    trio = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother, "CHILD": child}, {}, spec, profile=_WGS
    )
    assert all(c.status == "skip" for c in trio.sex_checks)
    assert all(c.status == "pass" for c in trio.relatedness_checks + trio.mendelian_checks)
    assert trio.overall_status == "warn"
    assert trio.notes == [
        f"Sex could not be checked for samples CHILD, FATHER and MOTHER. {_NOT_A_PASS}"
    ]

    single = evaluate_sample_integrity(
        {"S": _founder(random.Random(20))},
        {},
        PedigreeSpec(recorded_sex={"S": "male"}, parents_of={}),
        profile=profile_for("single"),
    )
    assert [c.status for c in single.sex_checks] == ["skip"]
    assert single.overall_status == "warn"
    assert single.notes == [f"Sex could not be checked for sample S. {_NOT_A_PASS}"]


def test_a_nipt_parent_sex_check_that_could_not_run_makes_the_overall_a_warning() -> None:
    # Paternity, fetal sex and the category check pass, and the cfDNA sample reads female;
    # the father's sex check could not run (no chrX genotypes). The family read pass.
    report = evaluate_sample_integrity(
        {},
        {},
        PedigreeSpec(recorded_sex={}, parents_of={}),
        profile=profile_for("nipt"),
        paternity_check=_paternity((485, 15), (1020, 980)),
        fetal_sex_check=evaluate_fetal_sex("female", 12, 0, 12),
        category_qc_check=evaluate_nipt_category_qc({1: 0, 2: 30, 3: 16, 4: 14, 7: 40, 8: 2}),
        extra_sex_checks=[
            SexCheck("FATHER", "male", "indeterminate", None, 0, "skip",
                     "No chrX genotypes available for sex inference."),
            SexCheck("CFDNA", "female", "female", 0.3, 400, "pass",
                     "Genotype-inferred sex matches the record (30.0% chrX het over 400 sites)."),
        ],
    )

    assert report.paternity_check is not None and report.paternity_check.status == "pass"
    assert report.overall_status == "warn"
    assert report.notes == [f"Sex could not be checked for sample FATHER. {_NOT_A_PASS}"]


def test_the_overall_is_not_run_only_when_no_check_ran_at_all() -> None:
    # A NIPT family whose trio could not be resolved has no check: the overall stays "skip"
    # (not run), and no sample is named. The sign-out gate holds that case on its own.
    report = evaluate_sample_integrity(
        {}, {}, PedigreeSpec(recorded_sex={}, parents_of={}), profile=profile_for("nipt")
    )
    assert report.overall_status == "skip"
    assert report.notes == []
    # A fail still outranks a check that could not run.
    father, mother, _child = _trio(12)
    stranger = _founder(random.Random(123))
    swapped = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother, "CHILD": stranger},
        {},
        _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"}),
        profile=_WGS,
    )
    assert swapped.overall_status == "fail"
    assert swapped.notes == [
        f"Sex could not be checked for samples CHILD, FATHER and MOTHER. {_NOT_A_PASS}"
    ]


# --- The bands each genotype check reads ---------------------------------------------
#
# The relatedness, sex and Mendelian checks each read a measure against fixed bands, and
# the cfDNA category check two rates against theirs. These pin each band at its edges and
# the verdict and sentence each reading gets.


@pytest.mark.parametrize(
    ("kinship", "ibs0", "sites", "expected"),
    [
        (0.25, 0.0, MIN_RELATEDNESS_SITES - 1, "indeterminate"),
        (0.36, 0.0, MIN_RELATEDNESS_SITES, "duplicate"),
        (0.354, 0.0, 5_000, "parent-child"),  # at the duplicate bound: first degree
        (0.25, IBS0_PARENT_CHILD_MAX - 0.0001, 5_000, "parent-child"),
        (0.25, IBS0_PARENT_CHILD_MAX, 5_000, "sibling"),
        (0.178, 0.0, 5_000, "parent-child"),
        (0.177, 0.0, 5_000, "second-degree"),
        (0.0885, 0.0, 5_000, "second-degree"),
        (0.0884, 0.0, 5_000, "third-degree"),
        (0.0443, 0.0, 5_000, "third-degree"),
        (0.0442, 0.0, 5_000, "unrelated"),
        (-0.2, 0.3, 5_000, "unrelated"),
    ],
)
def test_the_relatedness_bands_and_their_edges(kinship: float, ibs0: float, sites: int, expected: str) -> None:
    assert classify_relatedness(kinship, ibs0, sites) == expected


@pytest.mark.parametrize(
    ("stats", "cut"),
    [
        # The co-parents read as unrelated: an eighth of their IBS0. Another unrelated
        # pair is no baseline: only co-parents are recorded as unrelated.
        (
            {("FATHER", "MOTHER"): (0.01, 0.08, 5_000), ("FATHER", "STRANGER"): (0.0, 0.2, 5_000)},
            Ibs0Cut(0.01, 0.08),
        ),
        # Two co-parent pairs (grandparents and parents): an eighth of their median.
        ({("FATHER", "MOTHER"): (0.0, 0.08, 5_000), ("GF", "GM"): (0.0, 0.06, 5_000)}, Ibs0Cut(0.00875, 0.07)),
        # No co-parents with genotypes, co-parents read as related (consanguinity), too few
        # shared sites, or no IBS0 at all: the fixed cut.
        ({}, Ibs0Cut()),
        ({("FATHER", "MOTHER"): (0.06, 0.05, 5_000)}, Ibs0Cut()),
        ({("FATHER", "MOTHER"): (0.0, 0.08, MIN_RELATEDNESS_SITES - 1)}, Ibs0Cut()),
        ({("FATHER", "MOTHER"): (0.0, 0.0, 5_000)}, Ibs0Cut()),
    ],
)
def test_the_parent_child_cut_is_an_eighth_of_the_coparents_ibs0(stats, cut: Ibs0Cut) -> None:
    found = ibs0_parent_child_cut(stats, {("FATHER", "MOTHER"), ("GF", "GM")})
    assert found.parent_child_max == pytest.approx(cut.parent_child_max)
    if cut.unrelated_ibs0 is None:
        assert found.unrelated_ibs0 is None
    else:
        assert found.unrelated_ibs0 == pytest.approx(cut.unrelated_ibs0)


def test_the_cut_as_a_first_degree_pairs_message_gives_it() -> None:
    assert Ibs0Cut(0.01, 0.08).describe() == "parent-child below 1.00%, an eighth of the parents' 8.00%"
    assert Ibs0Cut().describe() == "parent-child below 0.80%"
    assert Ibs0Cut().parent_child_max == IBS0_PARENT_CHILD_MAX
    assert IBS0_PARENT_CHILD_SHARE_OF_UNRELATED == 1 / 8


def test_a_parent_and_child_are_read_against_their_familys_own_unrelated_ibs0() -> None:
    # Genotype error makes a parent and child opposite homozygotes at 1.2% of the sites,
    # above the fixed cut: on that cut they read as siblings, a fail. The parents are
    # opposite homozygotes at about 12.5% of these sites, and an eighth of that is the
    # family's cut: the pair reads as parent-child, and full siblings, at about a quarter
    # of the parents' IBS0, still as siblings.
    rng = random.Random(21)
    n = 20_000
    father, mother = _founder(rng, n), _founder(rng, n)
    child = _child(rng, father, mother)
    sib = _child(rng, father, mother)
    homozygous = [i for i, gt in enumerate(father) if gt[0] == gt[1]]
    for i in rng.sample(homozygous, n * 12 // 1_000):
        allele = 1 - father[i][0]
        child[i] = (allele, allele)
    parents = {"father": "FATHER", "mother": "MOTHER"}
    spec = PedigreeSpec(recorded_sex={}, parents_of={"CHILD": parents, "SIB": dict(parents)})

    report = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother, "CHILD": child, "SIB": sib}, {}, spec, profile=_WGS
    )

    checks = {(c.sample_a, c.sample_b): c for c in report.relatedness_checks}
    parents_ibs0 = checks[("FATHER", "MOTHER")].ibs0_rate
    cut = parents_ibs0 * IBS0_PARENT_CHILD_SHARE_OF_UNRELATED
    father_child = checks[("CHILD", "FATHER")]
    assert IBS0_PARENT_CHILD_MAX < father_child.ibs0_rate < cut
    assert (father_child.inferred_relationship, father_child.status) == ("parent-child", "pass")
    assert father_child.message == (
        f"Confirmed parent-child (kinship {father_child.kinship:.3f}, IBS0 {father_child.ibs0_rate:.2%} "
        f"(parent-child below {cut:.2%}, an eighth of the parents' {parents_ibs0:.2%}), {n} sites)."
    )
    siblings = checks[("CHILD", "SIB")]
    assert siblings.ibs0_rate > cut
    assert (siblings.inferred_relationship, siblings.status) == ("sibling", "pass")
    # The cut tells the two first-degree readings apart; another reading does not give it.
    assert "below" not in checks[("FATHER", "MOTHER")].message

    # With one parent sequenced there are no co-parents: the fixed cut reads the same pair
    # as siblings.
    alone = evaluate_sample_integrity(
        {"FATHER": father, "CHILD": child},
        {},
        PedigreeSpec(recorded_sex={}, parents_of={"CHILD": {"father": "FATHER"}}),
        profile=_WGS,
    )
    (single,) = alone.relatedness_checks
    assert (single.inferred_relationship, single.status) == ("sibling", "fail")
    assert "(parent-child below 0.80%)" in single.message


_REL = "metrics"


@pytest.mark.parametrize(
    ("expected", "inferred", "coparents", "status", "message"),
    [
        ("parent-child", "parent-child", False, "pass", f"Confirmed parent-child ({_REL})."),
        (
            "parent-child", "sibling", False, "fail",
            f"Recorded parent-child but genotypes look sibling ({_REL}) — possible sample swap or wrong parent.",
        ),
        (
            "parent-child", "unrelated", False, "fail",
            f"Recorded parent-child but genotypes look unrelated ({_REL}) — possible sample swap or wrong parent.",
        ),
        # Siblings read as parent-child below the IBS0 cut: first degree either way.
        ("sibling", "parent-child", False, "pass", f"Consistent with full siblings ({_REL})."),
        ("sibling", "sibling", False, "pass", f"Consistent with full siblings ({_REL})."),
        ("sibling", "second-degree", False, "fail", f"Recorded siblings but genotypes look second-degree ({_REL})."),
        ("unrelated", "unrelated", False, "pass", f"Unrelated, as expected ({_REL})."),
        ("unrelated", "unrelated", True, "pass", f"Parents are unrelated — no consanguinity ({_REL})."),
        ("unrelated", "third-degree", False, "warn", f"Unexpected relatedness — looks third-degree ({_REL})."),
        ("unrelated", "second-degree", True, "warn", f"Parents look second-degree — possible consanguinity ({_REL})."),
        (
            "unrelated", "parent-child", False, "fail",
            f"Recorded unrelated but genotypes look parent-child ({_REL}) — possible duplicate or swap.",
        ),
        (
            "unrelated", "duplicate", True, "fail",
            f"Parents look duplicate ({_REL}) — consanguinity or a sample duplication.",
        ),
        ("parent-child", "indeterminate", False, "warn", f"Too few shared sites to assess relatedness ({_REL})."),
    ],
)
def test_each_relatedness_reading_is_graded_against_the_recorded_relationship(
    expected: str, inferred: str, coparents: bool, status: str, message: str
) -> None:
    assert _relationship_status(expected, inferred, 5_000, _REL, coparents=coparents) == (status, message)
    # Too few shared sites warns whatever the reading.
    assert _relationship_status(expected, inferred, MIN_RELATEDNESS_SITES - 1, _REL, coparents=coparents)[0] == "warn"


def _x_calls(het: int, total: int) -> list[tuple[int, int]]:
    return [(0, 1)] * het + [(1, 1)] * (total - het)


@pytest.mark.parametrize(
    ("het", "total", "inferred"),
    [
        (0, MIN_X_SITES - 1, "indeterminate"),  # too few sites, however clear
        (0, MIN_X_SITES, "male"),
        (50, 1_000, "male"),  # 5%: at the male bound
        (51, 1_000, "indeterminate"),
        (149, 1_000, "indeterminate"),
        (150, 1_000, "female"),  # 15%: at the female bound
    ],
)
def test_the_chrx_heterozygosity_bands(het: int, total: int, inferred: str) -> None:
    assert infer_sex(_x_calls(het, total))[0] == inferred


def test_a_sex_the_genotypes_do_not_tell_or_the_record_lacks_warns() -> None:
    between = _evaluate_sex("S", "male", _x_calls(100, 1_000))
    assert (between.inferred_sex, between.status, between.message) == (
        "indeterminate", "warn", "Could not infer sex (10.0% chrX het over 1000 sites)."
    )
    unrecorded = _evaluate_sex("S", "unknown", _x_calls(0, 1_000))
    assert (unrecorded.inferred_sex, unrecorded.status, unrecorded.message) == (
        "male", "warn", "Sex not recorded; genotypes indicate male (0.0% chrX het over 1000 sites)."
    )


def test_an_embryo_without_a_recorded_sex_passes_with_the_sex_its_genotypes_indicate() -> None:
    # An embryo's PED gives sex 0: no record to confirm, and no warning for it.
    embryo = _evaluate_sex("EMB1", "unknown", _x_calls(400, 1_000), embryo=True)
    assert (embryo.recorded_sex, embryo.inferred_sex, embryo.status, embryo.message) == (
        "unknown", "female", "pass",
        "Embryo's sex not recorded; genotypes indicate female (40.0% chrX het over 1000 sites).",
    )
    # Genotypes that tell no sex still warn.
    between = _evaluate_sex("EMB1", "unknown", _x_calls(100, 1_000), embryo=True)
    assert (between.inferred_sex, between.status) == ("indeterminate", "warn")


def _mendel(errors: int, informative: int) -> list[tuple[int, int]]:
    """A child of two hom-ref parents: ``errors`` sites where it carries an allele neither has."""
    return [(1, 1)] * errors + [(0, 0)] * (informative - errors)


@pytest.mark.parametrize(
    ("errors", "informative", "status", "message"),
    [
        (19, 1_000, "pass", "Mendelian-error rate within tolerance (19/1000 sites (1.90%))."),
        (20, 1_000, "warn", "Elevated Mendelian-error rate 20/1000 sites (2.00%)."),
        (49, 1_000, "warn", "Elevated Mendelian-error rate 49/1000 sites (4.90%)."),
        (50, 1_000, "fail", "High Mendelian-error rate 50/1000 sites (5.00%) — likely swap or wrong parent."),
        (
            0, MIN_MENDEL_SITES - 1, "warn",
            f"Too few informative sites for a reliable estimate (0/{MIN_MENDEL_SITES - 1} sites (0.00%)).",
        ),
    ],
)
def test_the_mendelian_error_rate_bands(errors: int, informative: int, status: str, message: str) -> None:
    parent = [(0, 0)] * informative
    check = _mendelian_check(
        "CHILD", {"father": "FATHER", "mother": "MOTHER"},
        {"FATHER": parent, "MOTHER": parent, "CHILD": _mendel(errors, informative)},
    )
    assert check is not None
    assert (check.parents, check.informative_sites, check.mendel_errors, check.status, check.message) == (
        ["FATHER", "MOTHER"], informative, errors, status, message
    )


def test_a_child_is_checked_against_the_parents_with_genotypes() -> None:
    # One parent with genotypes: the single-parent check (a shared allele at every site).
    child = [(0, 1)] * 300
    lone = _mendelian_check(
        "CHILD", {"father": "FATHER", "mother": "MOTHER"}, {"FATHER": [(1, 1)] * 300, "CHILD": child}
    )
    assert lone is not None and (lone.parents, lone.informative_sites, lone.mendel_errors) == (["FATHER"], 300, 0)
    # A site where a parent has no genotype is not informative.
    gaps = _mendelian_check(
        "CHILD",
        {"father": "FATHER", "mother": "MOTHER"},
        {"FATHER": [None, *[(0, 0)] * 299], "MOTHER": [(0, 0)] * 300, "CHILD": [(0, 0)] * 300},
    )
    assert gaps is not None and gaps.informative_sites == 299
    # Neither parent has genotypes: no check.
    assert _mendelian_check("CHILD", {"father": "FATHER", "mother": "MOTHER"}, {"CHILD": child}) is None
    # Nor for a child without genotypes, in the report.
    father, mother, _child = _trio(40)
    report = evaluate_sample_integrity(
        {"FATHER": father, "MOTHER": mother}, {}, _trio_spec({"FATHER": "male", "MOTHER": "female"}), profile=_WGS
    )
    assert report.mendelian_checks == []


def test_an_unrelated_pair_reading_unrelated_is_listed_only_for_a_couple_or_co_parents() -> None:
    # A member the pedigree does not link: its pairs read unrelated as expected, which is
    # noise in the report; the co-parents' "no consanguinity" stays (and a couple's, above).
    father, mother, child = _trio(50)
    autosomal = {"FATHER": father, "MOTHER": mother, "CHILD": child, "OTHER": _founder(random.Random(51))}
    report = evaluate_sample_integrity(
        autosomal, {}, _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male", "OTHER": "female"}), profile=_WGS
    )
    assert {(c.sample_a, c.sample_b, c.status) for c in report.relatedness_checks} == {
        ("CHILD", "FATHER", "pass"),
        ("CHILD", "MOTHER", "pass"),
        ("FATHER", "MOTHER", "pass"),
    }


def test_a_family_without_genotypes_says_its_checks_could_not_run() -> None:
    report = evaluate_sample_integrity(
        {}, {}, _trio_spec({"FATHER": "male", "MOTHER": "female", "CHILD": "male"}), profile=_WGS
    )
    assert report.notes == ["No genotypes were available; QC could not run."]
    # No check ran at all: not run, which the sign-out gate holds on its own.
    assert (report.sex_checks, report.relatedness_checks, report.mendelian_checks) == ([], [], [])
    assert report.overall_status == "skip"


@pytest.mark.parametrize(
    ("counts", "status", "message"),
    [
        # 5% de novo: elevated, not yet an excess.
        ({1: 5, 2: 45, 3: 25, 4: 25}, "warn", "elevated de-novo (cat 1) 5/100 (5%)."),
        ({1: 15, 2: 45, 3: 20, 4: 20}, "fail", "de-novo (cat 1) excess 15/100 (15%) — artifacts/contamination."),
        # 30% of the maternal alleles inherited: off 50%, not yet far from it.
        ({2: 35, 3: 15}, "warn", "maternal transmission 30% off 50% (15/50 maternal-het sites)."),
        (
            {2: 40, 3: 10},
            "fail",
            "maternal transmission 20% far from 50% (10/50 maternal-het sites) — wrong mother or sample issue.",
        ),
        # Fewer than 20 maternal-het sites: maternal lineage is unverifiable, never a pass.
        (
            {2: 19},
            "warn",
            "NIPT maternal lineage could not be verified (19/20 maternal-informative sites) — possible wrong mother.",
        ),
        (
            {},
            "warn",
            "NIPT category QC could not be verified (no cfDNA category sites).",
        ),
    ],
)
def test_the_nipt_category_qc_bands(counts: dict[int, int], status: str, message: str) -> None:
    qc = evaluate_nipt_category_qc(counts)
    assert (qc.status, qc.message) == (status, message)


def test_half_siblings_are_expected_second_degree_not_full_siblings() -> None:
    rng = random.Random(77)
    father1, father2, mother = _founder(rng), _founder(rng), _founder(rng)
    c1, c2 = _child(rng, father1, mother), _child(rng, father2, mother)
    spec = PedigreeSpec(
        recorded_sex={"F1": "male", "F2": "male", "M": "female", "C1": "female", "C2": "male"},
        parents_of={"C1": {"father": "F1", "mother": "M"}, "C2": {"father": "F2", "mother": "M"}},
    )
    report = evaluate_sample_integrity(
        {"F1": father1, "F2": father2, "M": mother, "C1": c1, "C2": c2},
        {},
        spec,
        profile=_WGS,
    )
    half_sibs = _pair(report, "C1", "C2")
    assert half_sibs.expected_relationship == "second-degree"
    assert half_sibs.status == "pass"
    assert _relationship_status("second-degree", "unrelated", 2000, "m")[0] == "fail"


def test_mendelian_check_resolves_child_and_parent_across_same_individual_links() -> None:
    father, mother, child = _trio(88)
    spec = PedigreeSpec(
        recorded_sex={"F": "male", "M_A": "female", "M_B": "female", "C_A": "female", "C_B": "female"},
        parents_of={"C_A": {"father": "F", "mother": "M_A"}},
        same_individual=[("C_A", "C_B"), ("M_A", "M_B")],
    )
    # Genotypes live on C_B and M_B (the linked second samples) plus F.
    report = evaluate_sample_integrity(
        {"F": father, "M_B": mother, "C_B": child},
        {},
        spec,
        profile=_WGS,
    )
    assert len(report.mendelian_checks) == 1
    check = report.mendelian_checks[0]
    assert check.child == "C_B"
    assert set(check.parents) == {"F", "M_B"}
    assert check.status == "pass"
