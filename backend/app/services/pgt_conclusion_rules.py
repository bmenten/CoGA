"""What an analyst may conclude of a PGT embryo, and from which reading of CoGA's (REQ-PGT-017).

A conclusion stands beside CoGA's calls and never changes them (``pgt_conclusion_pg`` keeps it). It may be the
same as a call or more cautious; "at risk" is never cleared by hand. Where CoGA made no call the analyst may
conclude one and says why, but never one that contradicts what CoGA tells of the embryo all the same
(``_told_without_call``). ``MAY_CONCLUDE`` holds every pair, and a result that speaks of a carrier is left out
for an embryo that cannot be one (``can_be_carrier``). The page reads the choices from here
(``conclusion_choices``), and a save is checked against the same ones.

A note says why wherever the conclusion differs from the call, and wherever the word alone would mislead on
the chromosomes: for every choice but "No abnormality seen" and "Not part of this request", and for "No
abnormality seen" where CoGA lists a large gain or loss or did not read every chromosome
(``pgt_copy_number``).

``embryo_reading`` is what a conclusion was made of. It holds the embryo's own results and what they rest on,
never another embryo's, so embryos of a later cycle leave the conclusions of earlier ones standing unless they
change how CoGA reads those.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, get_args

from ..schemas.families import InheritanceModel
from ..schemas.pgt import (
    PgtAnalysisOut,
    PgtChromosomesChoiceOut,
    PgtConcludedChromosomes,
    PgtConcludedIndicationOut,
    PgtConcludedResult,
    PgtConclusionChoicesOut,
    PgtCopyNumberOut,
    PgtEmbryoOut,
    PgtIndicationChoicesOut,
    PgtIndicationOut,
    PgtOneSideTold,
    PgtResultChoiceOut,
    PgtRiskState,
)
from ..schemas.pgt_conclusion import PgtEmbryoConclusionIn
from ..schemas.signed_record_base import Unavailable
from .hash_chain import canonical_hash
from .pgt_disease_haplotype import normalize_inheritance
from .pgt_embryo_calls import needs_both_haplotypes
from .pgt_haplotype_blocks import normalize_sex

_NO_DIAGNOSIS: tuple[PgtConcludedResult, ...] = ("inconclusive", "no_result")
# The results that speak of a carrier: one copy of the disease haplotype, without the disorder.
_OF_A_CARRIER: frozenset[PgtConcludedResult] = frozenset(
    {"carrier", "not_affected_carrier_unknown", "carrier_or_affected"}
)

# What may be concluded of an embryo, by what CoGA says of it at the indication: its call, or, without one,
# what it tells all the same. An embryo it did not call reads as uninformative.
MAY_CONCLUDE: Mapping[PgtRiskState | PgtOneSideTold, Sequence[PgtConcludedResult]] = {
    "affected_or_at_risk": ("affected_or_at_risk", *_NO_DIAGNOSIS),
    "carrier": (
        "affected_or_at_risk",
        "carrier",
        "not_affected_carrier_unknown",
        "carrier_or_affected",
        *_NO_DIAGNOSIS,
    ),
    "unaffected_non_carrier": get_args(PgtConcludedResult),
    "uninformative": get_args(PgtConcludedResult),
    "not_affected_carrier_unknown": (
        "carrier",
        "unaffected_non_carrier",
        "not_affected_carrier_unknown",
        *_NO_DIAGNOSIS,
    ),
    "carrier_or_affected": ("affected_or_at_risk", "carrier", "carrier_or_affected", *_NO_DIAGNOSIS),
}


def called(call: PgtRiskState | None) -> bool:
    """Whether CoGA made a call: "uninformative" is none."""
    return call not in (None, "uninformative")


def concluded_without_call(call: PgtRiskState | None, result: PgtConcludedResult) -> bool:
    """Whether the analyst concluded something of the embryo's genetics where CoGA made no call."""
    return not called(call) and result not in _NO_DIAGNOSIS


def can_be_carrier(inheritance_model: InheritanceModel | None, sex: str | None) -> bool:
    """Whether an embryo of this sex can be a carrier under the model. Under a dominant one, and a son under an
    X-linked recessive one, an embryo with the disease haplotype is at risk: "carrier" would read as cleared.
    Without a model the haplotypes trace nothing tells, so it can."""
    mode = normalize_inheritance(inheritance_model)
    return mode == "unknown" or needs_both_haplotypes(mode, sex)


def _told_without_call(indication: PgtIndicationOut, embryo: PgtEmbryoOut) -> PgtOneSideTold | None:
    """What CoGA tells of an embryo it did not call: what one parent's side tells (``PgtEmbryoOut.one_side``), and
    with a disease haplotype seen in it, the other side open, that it is a carrier or affected. Nothing where
    members of the family contradict each other or no marker was counted, and no haplotype on a side whose markers
    do not bear out the embryo's block: it may then be another."""
    if called(embryo.call) or embryo.one_side is not None:
        return embryo.one_side
    if indication.contradictions or embryo.qc is None:
        return None
    doubted = {*embryo.mixed_homologs, *embryo.markers_off_block, *embryo.sides_without_markers}
    if indication.inheritance_model == "XLR" and normalize_sex(embryo.sex) == "unknown":
        doubted.add("paternal")  # It may be a son, who has no X of his father's.
    disease = {(one.origin, one.homolog) for one in indication.disease_haplotypes if one.origin not in doubted}
    return "carrier_or_affected" if any((one.origin, one.homolog) in disease for one in embryo.inherited) else None


def result_choices(
    call: PgtRiskState | None, told: PgtOneSideTold | None, *, carrier: bool
) -> list[PgtResultChoiceOut]:
    """What may be concluded of an embryo with this call at an indication, or, without one, ``told`` this
    (``_told_without_call``); ``carrier`` where it can be one. A note says why the result differs."""
    return [
        PgtResultChoiceOut(
            result=result,
            needs_note=result != call if called(call) else concluded_without_call(call, result),
        )
        for result in MAY_CONCLUDE[told or call or "uninformative"]
        if carrier or result not in _OF_A_CARRIER
    ]


def _nothing_listed(copy_number: PgtCopyNumberOut | Unavailable, sample: str) -> bool:
    """Whether CoGA read each of the embryo's chromosomes and lists no large gain or loss of it."""
    if isinstance(copy_number, Unavailable):
        return False
    embryo = next(one for one in copy_number.embryos if one.sample == sample)
    unread = [set(caller.unread_chromosomes) for caller in embryo.callers]
    # A chromosome one caller could not read may be read by the other.
    return bool(unread) and not embryo.changes and not set.intersection(*unread)


def chromosome_choices(copy_number: PgtCopyNumberOut | Unavailable, sample: str) -> list[PgtChromosomesChoiceOut]:
    """What may be concluded of the embryo's chromosomes: every choice, as CoGA gives no verdict on them."""
    without_note: set[PgtConcludedChromosomes] = {"not_requested"}
    if _nothing_listed(copy_number, sample):
        without_note.add("no_abnormality_seen")
    return [
        PgtChromosomesChoiceOut(chromosomes=choice, needs_note=choice not in without_note)
        for choice in get_args(PgtConcludedChromosomes)
    ]


# What of an indication and of an embryo's results at it a conclusion rests on: the call, what it was read
# against and the warnings beside it, without the counts behind a warning.
_INDICATION_PARTS: dict[str, Any] = {
    "position": True,
    "label": True,
    "region_of_interest": {"chrom", "start", "end"},
    "inheritance_model": True,
    "clear_donor": True,
    "disease_haplotypes": {"__all__": {"origin", "homolog", "kind"}},
}
# The number of a parent's haplotype follows the order a phased file writes the two in, and may be the other one
# once the family is phased again with new embryos. Beside a call it tells nothing.
_HOMOLOG_NUMBERS: dict[str, Any] = {"disease_haplotypes": {"__all__": {"homolog"}}}
_EMBRYO_PARTS: dict[str, Any] = {
    "sex": True,
    "call": True,
    "one_side": True,
    "sex_dependent": True,
    "roi_not_covered": True,
    "undecided_sides": True,
    "mixed_homologs": True,
    "markers_off_block": True,
    "sides_without_markers": True,
    "qc_verdict": {"status": True, "sides": True, "findings": {"__all__": {"measure", "flank"}}},
}
# The ISCN codes follow the calls and the bands' names.
_COPY_NUMBER_NOT_READ: dict[str, Any] = {
    "sample": True,
    "changes": {"__all__": {"calls": {"__all__": {"iscn"}}}},
}


def _embryo_at(indication: PgtIndicationOut, sample: str) -> PgtEmbryoOut:
    return next(embryo for embryo in indication.embryos if embryo.sample == sample)


def _homologs_read(embryo: PgtEmbryoOut) -> list[list[str]] | None:
    """The parental homologs an embryo that was not called carries at the ROI: what the analyst reads in place of a
    call, beside the disease haplotypes' own. None for a called one, whose call says what matters of them
    (``_HOMOLOG_NUMBERS``)."""
    if called(embryo.call):
        return None
    return [list(homolog) for homolog in sorted({(one.origin, one.homolog) for one in embryo.inherited})]


def _indication_reading(indication: PgtIndicationOut, sample: str) -> dict[str, Any]:
    embryo = _embryo_at(indication, sample)
    return {
        **indication.model_dump(
            mode="json", include=_INDICATION_PARTS, exclude=_HOMOLOG_NUMBERS if called(embryo.call) else None
        ),
        "contradicting_sides": [contradiction.side for contradiction in indication.contradictions],
        "disease_haplotype_withheld": bool(indication.gated_members),
        "phase_corrected": sorted({correction.side for correction in indication.phase_corrections}),
        "embryo": {
            **embryo.model_dump(mode="json", include=_EMBRYO_PARTS),
            "recombination_near": bool(embryo.recombinations),
            "homologs": _homologs_read(embryo),
        },
    }


def embryo_reading(analysis: PgtAnalysisOut, sample: str) -> dict[str, Any]:
    """What a conclusion of the embryo is made of: CoGA's reading of it at each indication and its large
    gains and losses. Kept with the conclusion, which is of an earlier result once this differs."""
    copy_number = analysis.copy_number
    return {
        "indications": [_indication_reading(indication, sample) for indication in analysis.indications],
        "copy_number": None
        if isinstance(copy_number, Unavailable)
        else {
            "longer_than": copy_number.longer_than,
            **next(one for one in copy_number.embryos if one.sample == sample).model_dump(
                mode="json", exclude=_COPY_NUMBER_NOT_READ
            ),
        },
    }


def conclusion_choices(analysis: PgtAnalysisOut) -> list[PgtConclusionChoicesOut]:
    """What an analyst may conclude of each embryo as CoGA reads it now."""
    return [
        PgtConclusionChoicesOut(
            sample=embryo.sample,
            reading=canonical_hash(embryo_reading(analysis, embryo.sample)),
            indications=[
                PgtIndicationChoicesOut(
                    position=indication.position,
                    results=result_choices(
                        at.call,
                        _told_without_call(indication, at),
                        carrier=can_be_carrier(indication.inheritance_model, at.sex),
                    ),
                )
                for indication in analysis.indications
                for at in [_embryo_at(indication, embryo.sample)]
            ],
            chromosomes=chromosome_choices(analysis.copy_number, embryo.sample),
        )
        for embryo in analysis.combined
    ]


def why_refused(conclusion: PgtEmbryoConclusionIn, choices: PgtConclusionChoicesOut) -> str | None:
    """Why ``conclusion`` may not be saved for the embryo whose ``choices`` these are; None: it may."""
    if [one.position for one in conclusion.results] != [one.position for one in choices.indications]:
        return "Conclude a genetic result at each of the family's indications."
    needs_note = next(one.needs_note for one in choices.chromosomes if one.chromosomes == conclusion.chromosomes)
    for concluded, at in zip(conclusion.results, choices.indications):
        choice = next((one for one in at.results if one.result == concluded.result), None)
        if choice is None:
            return f"This result may not be concluded from what CoGA reads at indication {at.position}."
        needs_note = needs_note or choice.needs_note
    if needs_note and conclusion.note is None:
        return "This conclusion needs a note that says why."
    return None


def concluded_results(
    analysis: PgtAnalysisOut, sample: str, conclusion: PgtEmbryoConclusionIn
) -> list[PgtConcludedIndicationOut]:
    """What is concluded at each indication, beside what CoGA says of the embryo there."""
    concluded = {one.position: one.result for one in conclusion.results}
    return [
        PgtConcludedIndicationOut(
            position=indication.position,
            label=indication.label,
            call=at.call,
            one_side=at.one_side,
            result=concluded[indication.position],
        )
        for indication in analysis.indications
        for at in [_embryo_at(indication, sample)]
    ]
