"""The findings a sign-out lists because their review is not finished (REQ-TRACE-016): a small
variant ClinVar calls pathogenic, an abnormal repeat or Paraphase call, a variant that puts a couple
at risk and a locked NIPT candidate nobody reviewed, a conventional NIPT's target nobody assessed, a
review still tagged Review or sent for validation, and a reported finding whose validation failed."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.schemas.signed_record_known_pathogenic import SnapshotKnownPathogenic
from backend.app.services.signed_record_sections import RecordSections
from backend.app.services.signout_reviews import SignoutReviews
from backend.app.services.unfinished_reviews import (
    open_tag_reasons,
    unfinished_reviews,
    unfinished_reviews_message,
)
from backend.tests._finding_calls import (
    NEAR_BOUNDARY,
    paraphase_region,
    paraphase_section,
    repeat_call,
    repeat_locus,
    repeat_section,
    sections_with,
)
from backend.tests._signed_record_fixture import (
    SNAPSHOT_BODY,
    cnipt_section,
    couple_section,
    json_of,
    nipt_section,
    pgt_section,
    record_sections,
)

_HTT = repeat_locus("HTT", "HTT", "pathogenic", [repeat_call("PROBAND", "pathogenic", [18, 42])])


def _small(variant_id: str, **fields: Any) -> dict[str, Any]:
    """A small-variant review row as the sign-out reads it."""
    return {
        "variant_id": variant_id,
        "classification": None,
        "acmg": None,
        "tags": [],
        "note": None,
        "compound_het_group_id": None,
        "compound_het_partner_variant_ids": [],
        "compound_het_classification": None,
        "compound_het_tags": [],
        "compound_het_note": None,
        **fields,
    }


def _finding(**fields: Any) -> dict[str, Any]:
    return {"classification": None, "tags": [], "note": None, **fields}


def _listed(
    sections: RecordSections | None = None,
    *,
    small: list[dict[str, Any]] | None = None,
    structural: list[dict[str, Any]] | None = None,
    **findings: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """What the sign-out lists, of a family whose repeats and Paraphase results are the
    analysis's unless ``findings`` names the kinds that are."""
    reviews = SignoutReviews(
        small=small or [], structural=structural or [], findings=findings or {"repeats": {}, "paraphase": {}}
    )
    return json_of(unfinished_reviews(reviews, sections or sections_with()))


def _reasons(listed: list[dict[str, Any]]) -> dict[tuple[str, str | None], list[str]]:
    return {(finding["kind"], finding["key"]): finding["reasons"] for finding in listed}


@pytest.mark.parametrize(
    ("tags", "reasons"),
    [
        ([], []),
        (["report", "validated", "acmg_class_5"], []),
        (["review"], ["to_review"]),
        # The tag says it is still to look at, whatever else the review holds.
        (["review", "acmg_class_3"], ["to_review"]),
        (["send_for_validation"], ["awaiting_validation"]),
        (["send_for_validation", "validated"], []),
        # The validation is over; that it failed matters once the finding is on the report.
        (["send_for_validation", "validation_not_confirmed"], []),
        (["report", "validation_not_confirmed"], ["validation_not_confirmed"]),
        (["review", "send_for_validation"], ["to_review", "awaiting_validation"]),
        # An excluded finding is finished, unless the report holds it all the same.
        (["excluded", "review", "send_for_validation"], []),
        (["excluded", "report", "validation_not_confirmed"], ["validation_not_confirmed"]),
    ],
)
def test_which_tags_leave_a_review_unfinished(tags: list[str], reasons: list[str]) -> None:
    assert open_tag_reasons(tags) == reasons


def test_a_variant_that_puts_a_couple_at_risk_is_listed_once_until_it_is_reviewed() -> None:
    """GENE1's variant is both partners' and pathogenic by ClinVar alone; the SV beside it is uncertain,
    and SMN1's copies are listed by the Paraphase section."""
    couple = sections_with(carrier_couple=couple_section())
    [listed] = _listed(couple)
    assert (listed["kind"], listed["key"], listed["gene"]) == ("small_variant", "1-2000-C-T", "GENE1")
    assert listed["reasons"] == ["no_review"]
    # Still tagged Review: listed for that, and not a second time.
    assert _reasons(_listed(couple, small=[_small("1-2000-C-T", tags=["review"])])) == {
        ("small_variant", "1-2000-C-T"): ["to_review"]
    }
    assert _listed(couple, small=[_small("1-2000-C-T", classification="Pathogenic")]) == []


@pytest.mark.parametrize(
    "couple",
    [
        couple_section(at_risk=[], to_assess=couple_section()["at_risk"]),
        {"unavailable": "The carrier couple could not be read."},
    ],
    ids=["only to assess", "not read"],
)
def test_only_the_genes_at_risk_ask_a_couple_for_a_review(couple: dict[str, Any]) -> None:
    assert _listed(sections_with(carrier_couple=couple)) == []


def test_every_kind_of_review_is_read_for_its_open_tags() -> None:
    listed = _listed(
        small=[
            _small("1-100-A-G", tags=["review"]),
            _small("1-200-C-T", classification="Likely pathogenic", tags=["report"]),
            # The pair's own tags count for each of its two variants.
            _small("2-300-G-A", tags=["report"], compound_het_tags=["send_for_validation"]),
        ],
        structural=[{"variant_id": "DEL-7", "tags": ["report", "validation_not_confirmed"]}],
        repeats={"HTT": _finding(classification="pathogenic_expansion", tags=["send_for_validation"])},
        paraphase={"smn1": _finding(tags=["review"])},
    )
    assert _reasons(listed) == {
        ("paraphase", "smn1"): ["to_review"],
        ("repeat", "HTT"): ["awaiting_validation"],
        ("small_variant", "1-100-A-G"): ["to_review"],
        ("small_variant", "2-300-G-A"): ["awaiting_validation"],
        ("structural_variant", "DEL-7"): ["validation_not_confirmed"],
    }
    assert listed[0] == {
        "kind": "paraphase", "key": "smn1", "gene": None, "reasons": ["to_review"], "status": None, "samples": [],
        "known_pathogenic": [],
        "conclusion": None,
    }


def test_each_abnormal_call_without_a_review_is_listed() -> None:
    sections = sections_with(
        repeat_expansions=repeat_section(
            # Reviewed (excluded): not listed.
            _HTT,
            # A grey zone alone is not abnormal (B12)...
            repeat_locus("ATXN2", "ATXN2", "intermediate", [repeat_call("PROBAND", "intermediate", [22, 30])]),
            # ...but a count near a boundary is, whatever its status.
            repeat_locus("ATXN1", "ATXN1", "normal", [repeat_call("MOTHER", "normal", [30, 34], NEAR_BOUNDARY)]),
            repeat_locus(
                "FXS_FMR1",
                "FMR1",
                "premutation",
                [repeat_call("MOTHER", "premutation", [30, 60]), repeat_call("PROBAND", "normal", [29, 30])],
            ),
        ),
        paraphase=paraphase_section(
            paraphase_region("smn1", {"PROBAND": "carrier", "FATHER": "normal"}),
            paraphase_region("gba", {"PROBAND": "normal"}),
        ),
    )
    assert _listed(sections, repeats={"HTT": _finding(tags=["excluded"])}, paraphase={}) == [
        {
            "kind": "paraphase",
            "key": "smn1",
            "gene": "SMN1",
            "reasons": ["no_review"],
            "status": None,
            "samples": [{"sample": "PROBAND", "status": "carrier", "near_boundary": False}],
            "known_pathogenic": [],
            "conclusion": None,
        },
        {
            "kind": "repeat",
            "key": "ATXN1",
            "gene": "ATXN1",
            "reasons": ["no_review"],
            "status": "normal",
            "samples": [{"sample": "MOTHER", "status": "normal", "near_boundary": True}],
            "known_pathogenic": [],
            "conclusion": None,
        },
        {
            "kind": "repeat",
            "key": "FXS_FMR1",
            "gene": "FMR1",
            "reasons": ["no_review"],
            "status": "premutation",
            "samples": [{"sample": "MOTHER", "status": "premutation", "near_boundary": False}],
            "known_pathogenic": [],
            "conclusion": None,
        },
    ]


def test_calls_that_could_not_be_read_are_listed_as_such() -> None:
    unread = {"unavailable": "The calls could not be read."}
    listed = _listed(sections_with(repeat_expansions=unread, paraphase=unread))
    assert _reasons(listed) == {("paraphase", None): ["unreadable"], ("repeat", None): ["unreadable"]}


def test_a_kind_of_finding_of_another_analysis_adds_nothing() -> None:
    # A sign-out of an analysis whose calls are not the repeat calls: its reviews hold no such
    # kind, whatever the section says.
    unread = sections_with(repeat_expansions={"unavailable": "The repeat-expansion calls could not be read."})
    assert _listed(unread, paraphase={}) == []


_KNOWN = SNAPSHOT_BODY["known_pathogenic"]


def _known(*variants: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """The check for ClinVar pathogenic variants with these, each a change of the fixture's."""
    return {**_KNOWN, "variants": [{**_KNOWN["variants"][0], **variant} for variant in variants], **fields}


def test_each_clinvar_pathogenic_variant_nobody_reviewed_is_one_row() -> None:
    known = _known(
        {"variant_id": "1-100-A-G,T", "name": "SYNA c.100A>G", "gene": "SYNA"},
        {"variant_id": "1-100-A-G,T", "name": "SYNA c.100A>T", "gene": "SYNA"},
        {"variant_id": "1-200-A-G", "reviewed": True},
        # Its review only says that it is still to look at: listed for that, once.
        {"variant_id": "1-300-A-G", "reviewed": True},
    )
    listed = _listed(sections_with(known_pathogenic=known), small=[_small("1-300-A-G", tags=["review"])])
    assert _reasons(listed) == {
        ("small_variant", "1-100-A-G,T"): ["clinvar_pathogenic"],
        ("small_variant", "1-300-A-G"): ["to_review"],
    }
    assert (listed[0]["gene"], listed[0]["samples"]) == ("SYNA", [])
    # The row holds what the check found of each allele.
    assert listed[0]["known_pathogenic"] == known["variants"][:2]


@pytest.mark.parametrize(
    ("section", "status"),
    [
        ({"unavailable": "The check could not be made."}, None),
        (_known(status="no_clinvar_release", clinvar_release=None), "no_clinvar_release"),
    ],
)
def test_a_check_that_could_not_be_made_is_listed_and_never_read_as_none(
    section: dict[str, Any], status: str | None
) -> None:
    [listed] = _listed(sections_with(known_pathogenic=section))
    assert (listed["kind"], listed["key"], listed["reasons"], listed["status"]) == (
        "small_variant", None, ["clinvar_not_checked"], status
    )


@pytest.mark.parametrize("section", [None, _known(), _known(status="no_small_variants")])
def test_an_analysis_with_nothing_to_check_or_nothing_found_lists_none(section: dict[str, Any] | None) -> None:
    assert _listed(sections_with(known_pathogenic=section)) == []


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        (
            {"every_gene": None, "left_out": {"fewer_stars": 1, "outside_searches": 3, "recessive_carriers": 2}},
            "in the genes of the marked searches and on the mtDNA. Not reviewed and not named: 2 with one copy in a "
            "recessive gene and no possible second hit, 1 with fewer than 2 stars, 3 outside the marked searches.",
        ),
        (
            {"every_gene": "no_marked_search", "left_out": dict.fromkeys(_KNOWN["left_out"], 0)},
            "in every gene, as no search is marked. Not reviewed and not named: none.",
        ),
        (
            {"every_gene": "marks_not_read", "left_out": dict.fromkeys(_KNOWN["left_out"], 0)},
            "in every gene, as the marked searches could not be read. Not reviewed and not named: none.",
        ),
        (
            {"every_gene": "panel_not_held", "left_out": dict.fromkeys(_KNOWN["left_out"], 0)},
            "in every gene, as CoGA no longer holds the genes of BeGECS v3 v2. Not reviewed and not named: none.",
        ),
        (
            {
                "every_gene": None,
                "left_out": dict.fromkeys(_KNOWN["left_out"], 0),
                "without_calls": ["SIB1", "SIB2"],
            },
            "in the genes of the marked searches and on the mtDNA. Not reviewed and not named: none. "
            "Not checked, without a small-variant call: SIB1, SIB2.",
        ),
    ],
)
def test_the_message_names_the_release_the_stars_the_genes_and_what_was_left_out(
    fields: dict[str, Any], line: str
) -> None:
    known = _known({"variant_id": "1-100-A-G"}, **fields)
    findings = unfinished_reviews(
        SignoutReviews(small=[], structural=[], findings={}), sections_with(known_pathogenic=known)
    )
    message = unfinished_reviews_message(findings, SnapshotKnownPathogenic.model_validate(known))
    assert message == (
        "The review of 1 finding(s) is not finished: 1 ClinVar pathogenic and not reviewed. "
        "Finish them, or acknowledge with a reason to sign out anyway. "
        f"ClinVar 2026-11-01 was read from 2 stars, {line}"
    )


def test_a_check_that_was_not_made_adds_no_line_to_the_message() -> None:
    known = SnapshotKnownPathogenic.model_validate(_known(status="no_clinvar_release", clinvar_release=None))
    findings = unfinished_reviews(
        SignoutReviews(small=[], structural=[], findings={}), sections_with(known_pathogenic=json_of(known))
    )
    assert unfinished_reviews_message(findings, known) == (
        "The review of 1 finding(s) is not finished: 1 check for ClinVar pathogenic variants that could not be made. "
        "Finish them, or acknowledge with a reason to sign out anyway."
    )


def _candidate(variant_id: str, *, gene: str = "CFTR", pathogenic: bool = False) -> dict[str, Any]:
    [template] = nipt_section()["diagnostic_candidates"]["de_novo"]
    return {**template, "variant_id": variant_id, "genes": [gene], "clinvar_pathogenic": pathogenic}


def _nipt_sections(**views: list[dict[str, Any]]) -> RecordSections:
    section = nipt_section()
    empty = {"de_novo": [], "paternal": [], "maternal": [], "recessive_genes": [], "recessive_variants": []}
    section["diagnostic_candidates"] = {**section["diagnostic_candidates"], **empty, **views}
    return sections_with(nipt=section)


def test_each_locked_nipt_candidate_nobody_reviewed_is_listed_once() -> None:
    sections = _nipt_sections(
        de_novo=[_candidate("1-1-A-G"), _candidate("1-2-A-G")],
        paternal=[_candidate("7-3-A-G", gene="CFTR")],
        # Every one of the mother's qualifying alleles is a candidate: only ClinVar's count.
        maternal=[_candidate("7-4-A-G"), _candidate("7-5-A-G", pathogenic=True)],
        recessive_variants=[_candidate("7-3-A-G"), _candidate("7-6-A-G")],
    )
    listed = _listed(
        sections,
        small=[
            _small("1-1-A-G", note="Seen in IGV: an artefact."),
            # A review of the pair is a review of each of its variants.
            _small(
                "7-6-A-G",
                compound_het_group_id="pair",
                compound_het_partner_variant_ids=["7-3-A-G"],
                compound_het_note="Both parents carry one.",
            ),
        ],
    )
    assert _reasons(listed) == {
        ("nipt_candidate", "1-2-A-G"): ["no_review"],
        ("nipt_candidate", "7-3-A-G"): ["no_review"],
        ("nipt_candidate", "7-5-A-G"): ["no_review"],
    }
    assert {finding["gene"] for finding in listed} == {"CFTR"}


def test_a_candidate_tagged_review_is_listed_for_its_tag() -> None:
    listed = _listed(_nipt_sections(de_novo=[_candidate("1-1-A-G")]), small=[_small("1-1-A-G", tags=["review"])])
    assert _reasons(listed) == {("small_variant", "1-1-A-G"): ["to_review"]}


@pytest.mark.parametrize(
    "nipt",
    [None, {"unavailable": "The NIPT results could not be read."}, nipt_section(diagnostic_candidates=None)],
)
def test_a_record_without_nipt_candidates_lists_none(nipt: dict[str, Any] | None) -> None:
    # NIPT results that could not be read gate the sign-out as a quality concern.
    assert _listed(sections_with(nipt=nipt)) == []


def test_identical_content_is_listed_identically() -> None:
    atxn1 = repeat_locus("ATXN1", "ATXN1", "pathogenic", [repeat_call("PROBAND", "pathogenic", [30, 50])])
    one, two = (sections_with(repeat_expansions=repeat_section(*loci)) for loci in ((_HTT, atxn1), (atxn1, _HTT)))
    small = [_small("2-1-A-G", tags=["review"]), _small("1-1-A-G", tags=["review"])]
    assert _listed(one, small=small) == _listed(two, small=small[::-1])


def test_the_message_counts_the_findings_by_reason() -> None:
    reviews = SignoutReviews(
        small=[
            _small("1-1-A-G", tags=["review", "send_for_validation"]),
            _small("1-2-A-G", tags=["review"]),
            _small("1-3-A-G", tags=["report", "validation_not_confirmed"]),
        ],
        structural=[],
        findings={"repeats": {}},
    )
    findings = unfinished_reviews(reviews, sections_with(repeat_expansions=repeat_section(_HTT)))
    assert unfinished_reviews_message(findings, None) == (
        "The review of 4 finding(s) is not finished: 1 without a review, 2 still tagged Review, "
        "1 sent for validation without an outcome, 1 on the report although the validation did not confirm it. "
        "Finish them, or acknowledge with a reason to sign out anyway."
    )


def _plasma(status: str = "result", **targets: tuple[str, bool | None]) -> dict[str, Any]:
    """A maternal plasma's result: each target's verdict, and whether its assessment was made of
    that result (None: no assessment)."""
    (sample,) = cnipt_section()["samples"]
    assessment = sample["targets"][0]["assessment"]
    return {
        **sample,
        "status": status,
        "targets": [
            {
                "target": name.removeprefix("chr"),
                "verdict": verdict,
                "reasons": [],
                "claimed": True,
                "assessment": None if current is None else {**assessment, "current": current},
            }
            for name, (verdict, current) in targets.items()
        ],
    }


def test_each_conventional_nipt_target_that_is_not_low_risk_asks_for_an_assessment() -> None:
    plasma = _plasma(
        chr21=("high_risk", None),
        chr18=("high_risk", True),
        chr13=("inconclusive", False),
        chr2=("no_result", None),
        chr1=("low_risk", None),
        # Below the limit of detection: there is no result to assess.
        segmental=("not_assessed", None),
    )
    listed = _listed(sections_with(cnipt=cnipt_section(samples=[plasma])))
    assert _reasons(listed) == {
        ("cnipt_target", "13"): ["result_changed"],
        ("cnipt_target", "2"): ["no_review"],
        ("cnipt_target", "21"): ["no_review"],
    }
    assert listed[-1]["samples"] == [{"sample": "PLASMA2", "status": "high_risk", "near_boundary": False}]
    assert unfinished_reviews_message(
        unfinished_reviews(
            SignoutReviews(small=[], structural=[], findings={}),
            sections_with(cnipt=cnipt_section(samples=[plasma])),
        ),
        None,
    ).startswith("The review of 3 finding(s) is not finished: 2 without a review, 1 assessed on another result.")


# --- A region that fits uniparental disomy ------------------------------------------------------


def _homozygosity(**overrides: Any) -> dict[str, Any]:
    """A family read for its homozygous stretches, whose trio holds the regions given."""
    return {**record_sections()["homozygosity"], "status": "assessed", **overrides}


def _trio(*regions: dict[str, Any]) -> dict[str, Any]:
    return {
        "child": "PROBAND",
        "father": "FATHER1",
        "mother": "MOTHER",
        "read": True,
        "message": "Both parents' alleles are seen on the other 21 autosomes read.",
        "regions": list(regions),
        "not_read": [],
    }


def _region(reading: str = "possible_upd", **overrides: Any) -> dict[str, Any]:
    return {
        "chromosome": "15",
        "start": 1,
        "end": 101_991_189,
        "parent": "mother",
        "sites": 1200,
        "supporting": 1190,
        "depth_ratio": 1.0,
        "reading": reading,
        "deletions": [],
        "message": "Chromosome 15: PROBAND shows only MOTHER's allele.",
        **overrides,
    }


def test_a_region_that_fits_uniparental_disomy_asks_for_a_reason_at_sign_out() -> None:
    listed = _listed(sections_with(homozygosity=_homozygosity(trios=[_trio(_region())])))

    assert _reasons(listed) == {("uniparental_disomy", "15:1-101991189"): ["to_confirm"]}
    assert listed[0]["samples"] == [
        {"sample": "PROBAND", "status": "possible_uniparental_disomy", "near_boundary": False}
    ]
    assert unfinished_reviews_message(
        unfinished_reviews(
            SignoutReviews(small=[], structural=[], findings={}),
            sections_with(homozygosity=_homozygosity(trios=[_trio(_region())])),
        ),
        None,
    ).startswith("The review of 1 finding(s) is not finished: 1 to confirm by another method.")


def test_a_region_that_fits_a_deletion_and_a_family_without_one_ask_for_nothing() -> None:
    assert _listed(sections_with(homozygosity=_homozygosity(trios=[_trio(_region("deletion"))]))) == []
    assert _listed(sections_with(homozygosity=_homozygosity(trios=[_trio()]))) == []
    # A member's homozygous stretches and its parents' relatedness never ask for a reason.
    assert _listed(sections_with(homozygosity=record_sections()["homozygosity"])) == []


def test_a_reading_that_could_not_be_made_asks_for_a_reason_without_a_key() -> None:
    listed = _listed(sections_with(homozygosity={"unavailable": "The homozygous stretches could not be read."}))

    assert _reasons(listed) == {("uniparental_disomy", None): ["unreadable"]}
    assert unfinished_reviews_message(
        unfinished_reviews(
            SignoutReviews(small=[], structural=[], findings={}), sections_with(homozygosity={"unavailable": "x"})
        ),
        None,
    ).startswith("The review of 1 finding(s) is not finished: 1 whose calls could not be read.")


def test_a_plasma_without_any_result_is_a_quality_concern_and_no_list_of_targets() -> None:
    plasma = _plasma(status="no_result", chr21=("no_result", None), chr18=("no_result", None))
    assert _listed(sections_with(cnipt=cnipt_section(samples=[plasma]))) == []


# --- A PGT's embryos ----------------------------------------------------------------------------


def _embryos(*conclusions: dict[str, Any] | None) -> RecordSections:
    """A PGT whose embryos EMB1, EMB2, … hold these conclusions, each CoGA's call "carrier"."""
    analysis = pgt_section()
    [embryo] = analysis["combined"]
    analysis["combined"] = [
        {**embryo, "sample": f"EMB{number}", "conclusion": conclusion} for number, conclusion in enumerate(conclusions, 1)
    ]
    return sections_with(pgt_analysis=analysis)


def _conclusion(*results: tuple[str | None, str], current: bool = True) -> dict[str, Any]:
    """A conclusion whose result at each indication stands beside the call given with it."""
    [embryo] = pgt_section()["combined"]
    return {
        **embryo["conclusion"],
        "results": [
            {"position": position, "label": f"GENE{position}", "call": call, "one_side": None, "result": result}
            for position, (call, result) in enumerate(results, 1)
        ],
        "current": current,
    }


@pytest.mark.parametrize(
    ("conclusion", "reasons"),
    [
        (None, ["no_conclusion"]),
        (_conclusion(("carrier", "carrier")), None),
        # More cautious than the call: the analyst says why, and the signer is not asked.
        (_conclusion(("carrier", "inconclusive")), None),
        (_conclusion(("carrier", "carrier"), current=False), ["result_changed"]),
        (_conclusion(("uninformative", "inconclusive"), (None, "no_result")), None),
        (_conclusion(("carrier", "carrier"), ("uninformative", "unaffected_non_carrier")), ["concluded_without_call"]),
        (_conclusion((None, "carrier")), ["concluded_without_call"]),
        (_conclusion((None, "carrier"), current=False), ["result_changed", "concluded_without_call"]),
    ],
)
def test_which_embryos_a_signer_has_to_look_at(conclusion: dict[str, Any] | None, reasons: list[str] | None) -> None:
    listed = _listed(_embryos(conclusion))
    assert _reasons(listed) == ({} if reasons is None else {("pgt_embryo", "EMB1"): reasons})


def test_an_embryo_is_listed_with_its_call_and_what_was_concluded_by_whom() -> None:
    sections = _embryos(None, _conclusion(("uninformative", "carrier")), _conclusion(("carrier", "carrier")))
    without, concluded = _listed(sections)
    assert (without["key"], without["status"], without["conclusion"]) == ("EMB1", "carrier", None)
    assert (concluded["key"], concluded["conclusion"]["updated_by"], concluded["conclusion"]["note"]) == (
        "EMB2",
        "analyst",
        "Trisomy 21.",
    )
    assert unfinished_reviews_message(
        unfinished_reviews(SignoutReviews(small=[], structural=[], findings={}), sections), None
    ).startswith(
        "The review of 2 finding(s) is not finished: 1 without a conclusion, 1 concluded where CoGA made no call."
    )


def test_embryo_calls_that_could_not_be_read_ask_nothing_here() -> None:
    # The sign-out refuses them on its own (signout_indications).
    assert _listed(sections_with(pgt_analysis={"unavailable": "The PGT analysis could not be read."})) == []
