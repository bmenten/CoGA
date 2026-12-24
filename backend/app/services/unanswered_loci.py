"""The loci of a catalogue that gave a family's members no answer (REQ-DIAG-004, REQ-DIAG-005).

The repeat and the Paraphase table hold the calls the pipeline's files gave. A locus a file holds
no record of, or a record without a call, shows nothing abnormal there: it would read as a normal
result. So each table names, beside its calls, the loci of its catalogue without an answer
(``unanswered_loci``): the repeat loci of STRchive, the medically relevant regions of Paraphase.
Any call is an answer, however few reads it rests on.

The signed record freezes the list with the calls. It asks nothing at sign-out.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ..schemas.tracks import UnansweredLociOut, UnansweredLocusOut
from .analysis_scope import analysis_holding
from .family_analysis_types import TARGETED_ANALYSIS_TYPES, analysis_type_of, family_analysis_types
from .family_metadata_context import FamilyMetadataContext


@dataclass(frozen=True, slots=True)
class CatalogueLocus:
    """A locus a file of calls should answer: a repeat locus or a Paraphase region."""

    locus_id: str
    name: str
    genes: tuple[str, ...]
    disease: str
    # Whether the evidence that it causes the disease is weak: such a locus is counted, the
    # others are named (the owner's decision).
    weak_evidence: bool = False
    # A repeat locus's inheritance, as STRchive states it ("AR", "XR", "AD, AR").
    inheritance: str | None = None


@dataclass(frozen=True, slots=True)
class MemberCall:
    """A member's call in a table: the catalogue's locus it is of (None: of none), and whether it
    gives an answer."""

    sample: str
    locus_id: str | None
    answers: bool


def unanswered_loci(
    context: FamilyMetadataContext,
    catalogue: Iterable[CatalogueLocus],
    calls: Iterable[MemberCall],
    *,
    stored_as: tuple[str, str],
) -> UnansweredLociOut | None:
    """The loci of ``catalogue`` without an answer in a member that has ``calls``, and the members
    without any call, named once; None for a family without a call. A locus several calls of a
    member are of is answered when one of them is.

    ``stored_as``: the kind and the source the calls are stored under (``family_package_records``),
    which name the analysis they are of."""
    answers: dict[str, dict[str, bool]] = {}
    for call in calls:
        loci = answers.setdefault(call.sample, {})
        if call.locus_id is not None:
            loci[call.locus_id] = call.answers or loci.get(call.locus_id, False)
    if not answers:
        return None
    named: list[UnansweredLocusOut] = []
    weak: list[UnansweredLocusOut] = []
    for locus in sorted(catalogue, key=lambda entry: (entry.name.casefold(), entry.locus_id)):
        no_call = [sample for sample in sorted(answers) if answers[sample].get(locus.locus_id) is False]
        not_in_file = [sample for sample in sorted(answers) if locus.locus_id not in answers[sample]]
        if no_call or not_in_file:
            (weak if locus.weak_evidence else named).append(
                UnansweredLocusOut(
                    locus_id=locus.locus_id,
                    name=locus.name,
                    genes=list(locus.genes),
                    disease=locus.disease,
                    no_call=no_call,
                    not_in_file=not_in_file,
                )
            )
    return UnansweredLociOut(
        loci=named,
        weak_evidence_loci=weak,
        without_calls=sorted(set(context.sample_uuid_to_name.values()) - set(answers)),
        targeted=_reads_targets(context, *stored_as),
    )


def _reads_targets(context: FamilyMetadataContext, kind: str, source: str) -> bool:
    """Whether the calls are of an assay that reads only its target regions deeply. Calls no
    package record lists (an upload's) may be of any analysis the family holds."""
    holder = analysis_holding(context.family_metadata, kind, source)
    types = family_analysis_types(context.family_metadata) if holder is None else {analysis_type_of(holder)}
    return not types.isdisjoint(TARGETED_ANALYSIS_TYPES)


def samples_without_answer(unanswered: UnansweredLociOut | None, gene: str, samples: Iterable[str]) -> list[str]:
    """Which of ``samples`` have no answer at a locus of ``gene`` (its symbol in any case): all of
    them in a family without a call."""
    if unanswered is None:
        return list(samples)
    without = set(unanswered.without_calls)
    for locus in (*unanswered.loci, *unanswered.weak_evidence_loci):
        if gene.casefold() in {name.casefold() for name in locus.genes}:
            without.update(locus.no_call, locus.not_in_file)
    return [sample for sample in samples if sample in without]
