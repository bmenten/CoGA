"""The findings of an analysis whose review is not finished, which a sign-out lists (gate 8,
REQ-TRACE-016): the signer finishes them, or acknowledges them with a reason.

A finding is listed for one or more of these reasons:

* ``no_review``: a repeat locus or Paraphase region with an abnormal call, or a locked
  diagnostic candidate of a monogenic NIPT, that nobody reviewed: no classification, tag or
  note. Of the mother's own alleles, listed as candidates whatever the probability that the
  fetus inherited them, only those ClinVar calls pathogenic count here. Also a small variant that
  puts a carrier screen's couple at risk by its ClinVar class alone (an SV does so only by the
  class of its review). Also a conventional NIPT's
  target that is not low risk and that nobody assessed: high risk, inconclusive, or without a
  result in a plasma that has one (a plasma without any result gates the sign-out as a quality
  concern: ``signed_record_cnipt.cnipt_signout_concerns``). Segmental CNVs below the limit of
  detection (``not_assessed``) hold no result to assess;
* ``unreadable``: the repeat or Paraphase calls could not be read, so what they hold is not
  known (NIPT results that could not be read gate the sign-out as a quality concern:
  ``signed_record_nipt.nipt_signout_concerns``);
* ``result_changed``: a conventional NIPT's target whose assessment was made of another result
  than it has now;
* ``to_review``: its review still holds the tag *Review*;
* ``awaiting_validation``: its review holds *Send for validation* and no outcome of it;
* ``validation_not_confirmed``: it is on the report, and its validation did not confirm it.

An excluded finding is finished: neither its *Review* nor its *Send for validation* tag is
open work. The list is read from the reviews and the sections the record freezes, so it says
of them exactly what the record holds, and it is sorted, so identical content hashes
identically.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, get_args

from ..schemas.couple_screen import CoupleScreenOut
from ..schemas.signed_record import Unavailable
from ..schemas.signed_record_findings import (
    SnapshotParaphase,
    SnapshotRepeatExpansions,
    SnapshotUnreviewedFinding,
    SnapshotUnreviewedSample,
    UnfinishedKind,
    UnfinishedReason,
)
from ..schemas.signed_record_nipt import SnapshotCnipt, SnapshotNipt
from .finding_review_pg import has_review_content
from .signed_record_findings import PARAPHASE_FINDINGS, REPEAT_FINDINGS
from .signed_record_sections import RecordSections
from .signout_reviews import SignoutReviews
from .small_variant_review_repository import _review_document_has_any_content

# The statuses that make a call abnormal (docs/repeat-paraphase-review-design.md, B8, B12): a
# grey-zone (intermediate) repeat call does not, unless one of its counts lies near a boundary
# (``count_unit_warning``, at every locus: repeat_count_units).
ABNORMAL_REPEAT_STATUSES = frozenset({"pathogenic", "premutation", "review", "not_assessed"})
ABNORMAL_PARAPHASE_STATUSES = frozenset({"pathogenic", "carrier", "review"})

# The verdicts of a conventional NIPT's target that ask for an analyst's assessment.
ASSESSED_CNIPT_VERDICTS = frozenset({"high_risk", "inconclusive", "no_result"})

# The outcomes that close *Send for validation*.
_VALIDATION_OUTCOMES = frozenset({"validated", "validation_not_confirmed"})

# How the gate's message counts the findings listed for each reason.
_REASON_WORDS: dict[UnfinishedReason, str] = {
    "no_review": "without a review",
    "unreadable": "whose calls could not be read",
    "result_changed": "assessed on another result",
    "to_review": "still tagged Review",
    "awaiting_validation": "sent for validation without an outcome",
    "validation_not_confirmed": "on the report although the validation did not confirm it",
}


def open_tag_reasons(tags: Iterable[str]) -> list[UnfinishedReason]:
    """Why the tags of a review leave it unfinished (none: they do not)."""
    held = set(tags)
    reasons: list[UnfinishedReason] = []
    if "excluded" not in held:
        if "review" in held:
            reasons.append("to_review")
        if "send_for_validation" in held and not held & _VALIDATION_OUTCOMES:
            reasons.append("awaiting_validation")
    if {"report", "validation_not_confirmed"} <= held:
        reasons.append("validation_not_confirmed")
    return reasons


def _finding(
    kind: UnfinishedKind,
    key: str | None,
    reasons: list[UnfinishedReason],
    *,
    gene: str | None = None,
    status: str | None = None,
    samples: Sequence[SnapshotUnreviewedSample] = (),
) -> SnapshotUnreviewedFinding:
    return SnapshotUnreviewedFinding(
        kind=kind, key=key, gene=gene, reasons=reasons, status=status, samples=list(samples)
    )


def _tagged(kind: UnfinishedKind, tags_by_key: Iterable[tuple[str, Iterable[str]]]) -> Iterator[SnapshotUnreviewedFinding]:
    """The reviews of ``kind`` their own tags leave unfinished."""
    for key, tags in tags_by_key:
        if reasons := open_tag_reasons(tags):
            yield _finding(kind, key, reasons)


def _abnormal_repeats(section: SnapshotRepeatExpansions, reviewed: set[str]) -> Iterator[SnapshotUnreviewedFinding]:
    for locus in section.loci:
        samples: list[SnapshotUnreviewedSample] = []
        for call in locus.calls:
            near_boundary = any(allele.count_unit_warning is not None for allele in call.alleles)
            if call.status in ABNORMAL_REPEAT_STATUSES or near_boundary:
                samples.append(
                    SnapshotUnreviewedSample(sample=call.sample, status=call.status, near_boundary=near_boundary)
                )
        if samples and locus.locus_id not in reviewed:
            yield _finding(
                "repeat", locus.locus_id, ["no_review"], gene=locus.gene, status=locus.status, samples=samples
            )


def _abnormal_paraphase(section: SnapshotParaphase, reviewed: set[str]) -> Iterator[SnapshotUnreviewedFinding]:
    for gene in section.genes:
        samples = [
            SnapshotUnreviewedSample(sample=sample.sample, status=sample.status, near_boundary=False)
            for sample in gene.samples
            if sample.status in ABNORMAL_PARAPHASE_STATUSES
        ]
        if samples and gene.gene not in reviewed:
            yield _finding("paraphase", gene.gene, ["no_review"], gene=gene.region or gene.gene, samples=samples)


def _unreviewed_at_risk(couple: CoupleScreenOut, reviewed: set[str]) -> Iterator[SnapshotUnreviewedFinding]:
    """The small variants that put the couple at risk and nobody reviewed, each once whichever partners
    carry it. Its repeats and Paraphase results are listed as every family's are."""
    genes = {
        finding.key: gene.gene
        for gene in couple.at_risk
        for partner in gene.partners
        for finding in partner.findings
        if finding.kind == "small_variant" and finding.weight == "known"
    }
    for variant_id, gene in genes.items():
        if variant_id not in reviewed:
            yield _finding("small_variant", variant_id, ["no_review"], gene=gene)


def _unassessed_candidates(section: SnapshotNipt, reviewed: set[str]) -> Iterator[SnapshotUnreviewedFinding]:
    """The locked diagnostic candidates (REQ-NIPT-020) nobody reviewed, each once however many
    views list it."""
    candidates = section.diagnostic_candidates
    if candidates is None:
        return
    counted = {
        candidate.variant_id: candidate
        for candidate in (
            *candidates.de_novo,
            *candidates.paternal,
            *candidates.recessive_variants,
            *(candidate for candidate in candidates.maternal if candidate.clinvar_pathogenic),
        )
    }
    for variant_id, candidate in counted.items():
        if variant_id not in reviewed:
            yield _finding("nipt_candidate", variant_id, ["no_review"], gene=", ".join(candidate.genes) or None)


def _unassessed_targets(section: SnapshotCnipt) -> Iterator[SnapshotUnreviewedFinding]:
    """The targets of a conventional NIPT whose result asks for an assessment they do not hold, or
    hold of another result."""
    for sample in section.samples:
        if sample.status == "no_result":
            continue
        for target in sample.targets:
            if target.verdict not in ASSESSED_CNIPT_VERDICTS or (target.assessment and target.assessment.current):
                continue
            yield _finding(
                "cnipt_target",
                target.target,
                ["result_changed" if target.assessment else "no_review"],
                samples=[
                    SnapshotUnreviewedSample(sample=sample.sample_id, status=target.verdict, near_boundary=False)
                ],
            )


def _tags(row: Mapping[str, Any]) -> Iterable[str]:
    return row["tags"] or []


def _reviewed_findings(rows: Mapping[str, Mapping[str, Any]]) -> set[str]:
    return {key for key, row in rows.items() if has_review_content(row)}


def _all_unfinished(reviews: SignoutReviews, sections: RecordSections) -> Iterator[SnapshotUnreviewedFinding]:
    yield from _tagged(
        "small_variant",
        # A variant's own review and its compound-het pair's.
        ((row["variant_id"], [*_tags(row), *(row["compound_het_tags"] or [])]) for row in reviews.small),
    )
    yield from _tagged("structural_variant", ((row["variant_id"], _tags(row)) for row in reviews.structural))
    # A kind of finding whose calls are another analysis's is absent from the reviews read, and
    # adds nothing.
    if (repeats := reviews.findings.get(REPEAT_FINDINGS)) is not None:
        yield from _tagged("repeat", ((key, _tags(row)) for key, row in repeats.items()))
        if isinstance(sections.repeat_expansions, Unavailable):
            yield _finding("repeat", None, ["unreadable"])
        else:
            yield from _abnormal_repeats(sections.repeat_expansions, _reviewed_findings(repeats))
    if (regions := reviews.findings.get(PARAPHASE_FINDINGS)) is not None:
        yield from _tagged("paraphase", ((key, _tags(row)) for key, row in regions.items()))
        if isinstance(sections.paraphase, Unavailable):
            yield _finding("paraphase", None, ["unreadable"])
        else:
            yield from _abnormal_paraphase(sections.paraphase, _reviewed_findings(regions))
    reviewed_small = {row["variant_id"] for row in reviews.small if _review_document_has_any_content(row)}
    if isinstance(sections.carrier_couple, CoupleScreenOut):
        yield from _unreviewed_at_risk(sections.carrier_couple, reviewed_small)
    if isinstance(sections.nipt, SnapshotNipt):
        yield from _unassessed_candidates(sections.nipt, reviewed_small)
    if isinstance(sections.cnipt, SnapshotCnipt):
        yield from _unassessed_targets(sections.cnipt)


def unfinished_reviews(reviews: SignoutReviews, sections: RecordSections) -> list[SnapshotUnreviewedFinding]:
    """The findings whose review is not finished (this module's docstring), from the reviews a
    sign-out read and the record's own sections."""
    return sorted(_all_unfinished(reviews, sections), key=lambda item: (item.kind, item.key or ""))


def unfinished_reviews_message(findings: Sequence[SnapshotUnreviewedFinding]) -> str:
    """The gate's message: how many findings, and for which reasons. The refusal carries the
    findings themselves."""
    counted = Counter(reason for finding in findings for reason in finding.reasons)
    reasons = ", ".join(
        f"{counted[reason]} {_REASON_WORDS[reason]}" for reason in get_args(UnfinishedReason) if counted[reason]
    )
    return (
        f"The review of {len(findings)} finding(s) is not finished: {reasons}. "
        "Finish them, or acknowledge with a reason to sign out anyway."
    )
