"""The badge of a small variant whose gene an SV hits as well: each SV of the gene, whether it counts as
a second hit (``sv_second_hit_partners``), and on which copy of the gene it lies against the small variant.

An indel long enough for both callers to find is in both lists. Such an SV is the small variant itself
(``_is_the_same_change``), one hit and not two: it does not count for this variant, and the badge says so.

The phase of a small variant and any other SV (``second_hit_phase``), in the people affected, is read
from the first of these that answers:

1. **The place.** A small variant inside a deletion has one copy left to lie on. Called homozygous
   there, it is on the only copy left, so in trans with the deletion (``only_copy``). Called
   heterozygous it contradicts the deletion, as two alleles need two copies (a half call, ``./1``, does
   not). So does any call of it inside a deletion of both copies. One of the two calls is then wrong,
   or not in every cell: the SV does not count as a second hit to this variant, and the badge says so.
2. **The reads**, where one sample's two calls share a phase set.
3. **The parents**, by the rule of two small variants (``compound_het_phase``). Whether a person carries
   the SV is read as its inheritance on the SV page is (``structural_variant_inheritance.sv_carriage``),
   so the two never contradict each other: NeedlR's "not found" in a parent shows the parent lacks
   the SV, and a missing call of any other caller shows nothing.

The badge's own phase is drawn from the SVs that count: trans when one is in trans, cis when every
one is in cis, else unknown. A deletion in trans leaves the small variant the only copy of the gene
(``deletion_unmasked``), whatever the other SVs show.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import GenotypeOut, SvSecondHitOut, SvSecondHitSvOut, VariantOut
from .clickhouse_variant_records import SmallVariantCall, StructuralVariantRecord
from .compound_het_phase import (
    CARRIER,
    PHASE_CIS,
    PHASE_EVIDENCE_READ,
    PHASE_EVIDENCE_SEGREGATION,
    PHASE_TRANS,
    PHASE_UNKNOWN,
    UNKNOWN_CARRIAGE,
    FamilyPedigree,
    Phase,
    phased_alt_haplotype,
    segregation_phase,
    small_variant_carriage,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_people import Person
from .genotypes import ALT_CLASSES, HET, HOM_ALT, call_alleles, classify_genotype
from .small_variant_inheritance_pairs import _family_pedigree
from .structural_variant_inheritance import sv_carriage
from .sv_cohort_recurrence import INSERTION_KIND, RECIPROCAL_OVERLAP, SAME_SV_MAX_DISTANCE, other_sv_length
from .sv_copy_change import COPY_LOSS, GAIN_KINDS, LOSS_KINDS, sv_kind
from .sv_second_hit_partners import SecondHitReading, SecondHitSv, read_patient_second_hits
from .variant_record_builders import _variant_gene_keys

# The verdict rests on the small variant's place: it is on the only copy a deletion leaves.
PHASE_EVIDENCE_ONLY_COPY = "only_copy"


@dataclass(frozen=True, slots=True)
class SecondHitPhase:
    """The phase of a small variant and an SV, and what it rests on; ``contradiction`` says why the SV
    is no second hit to this variant, as the two calls cannot both be right or are one change, and is
    None when it can be."""

    phase: Phase = PHASE_UNKNOWN
    evidence: str | None = None
    contradiction: str | None = None


@dataclass(frozen=True, slots=True)
class SmallVariantSite:
    """A small variant as its phase reads it: its place and each sample's call."""

    chrom: str
    start: int
    end: int
    alt: str | None
    calls: Mapping[str, GenotypeOut | SmallVariantCall]

    def called_alleles(self, sample: str) -> frozenset[str]:
        """The different alleles ``sample`` is called with; none without a full call. ``*`` in a record of
        several alleles is a deletion that spans the place, no allele of it."""
        spanning = {str(index) for index, alt in enumerate((self.alt or "").split(","), start=1) if alt == "*"}
        call = self.calls.get(sample)
        return frozenset(call_alleles(call.gt) or ()) - spanning if call is not None else frozenset()


def _is_the_same_change(site: SmallVariantSite, record: StructuralVariantRecord) -> bool:
    """Whether the SV is the small variant itself, which the SV caller found as well, by the rule of one SV
    called twice (``sv_cohort_recurrence``): both lose bases or both gain them, of a like length, in two
    losses that overlap by 80 % of the longer or two gains at most 1 kb apart. Of a record of several
    alleles, each has to be the SV."""
    kind = sv_kind(record.sv_type)
    loses = kind in LOSS_KINDS
    if normalize_chromosome(site.chrom) != record.chr or not (loses or kind == INSERTION_KIND or kind in GAIN_KINDS):
        return False
    first, last = sorted((record.start, record.end))
    length = abs(record.sv_len or 0) if kind == INSERTION_KIND else last - first
    span = site.end - site.start + 1
    changes = [len(alt) - span for alt in (site.alt or "").split(",") if alt != "*"]
    if not changes or any(
        bases == 0 or (bases < 0) != loses or other_sv_length(abs(bases), length) for bases in changes
    ):
        return False
    if not loses:
        return abs(site.start - first) <= SAME_SV_MAX_DISTANCE
    numerator, denominator = RECIPROCAL_OVERLAP
    shared = min(site.end, last) - max(site.start, first) + 1
    return shared * denominator >= max(span, last - first + 1) * numerator


def _lies_inside(site: SmallVariantSite, record: StructuralVariantRecord) -> bool:
    """Whether the SV holds the whole variant. An SV starts at the base before its first one, as a VCF
    writes it."""
    first, last = sorted((record.start, record.end))
    return normalize_chromosome(site.chrom) == record.chr and first < site.start and site.end <= last


def on_both_copies(record: StructuralVariantRecord, person: Person) -> bool:
    """Whether a call of ``person`` gives them the SV on both copies."""
    return any(
        call.copy_number == 0 or classify_genotype(call.gt) == HOM_ALT
        for call in record.calls
        if call.sample in person
    )


def _inside_a_deletion(site: SmallVariantSite, sv: SecondHitSv, pedigree: FamilyPedigree) -> SecondHitPhase | None:
    """What the place of a variant inside the deletion ``sv`` says; None when it says nothing."""
    affected = pedigree.people.affected
    on_only_copy = 0
    for person in affected:
        called = [alleles for sample in person if (alleles := site.called_alleles(sample)) - {"0"}]
        if not called or sv_carriage(sv.record, person) != CARRIER:
            continue
        if any(len(alleles) > 1 for alleles in called):
            return SecondHitPhase(contradiction="a heterozygous call inside this deletion contradicts it")
        if on_both_copies(sv.record, person):
            return SecondHitPhase(contradiction="a call inside this deletion of both copies contradicts it")
        on_only_copy += 1
    if affected and on_only_copy == len(affected):
        return SecondHitPhase(PHASE_TRANS, PHASE_EVIDENCE_ONLY_COPY)
    return None


def _read_phase(
    site: SmallVariantSite, record: StructuralVariantRecord, affected: Sequence[str]
) -> SecondHitPhase | None:
    """The phase of the affected samples whose two calls share a phase set, by the haplotype each alt
    sits on (``phased_alt_haplotype``); None when no sample's do. In cis in one of them, the SV leaves
    that sample a working copy: it is not the second hit they share."""
    verdicts: set[Phase] = set()
    for sv_call in record.calls:
        call = site.calls.get(sv_call.sample)
        if sv_call.sample not in affected or call is None or call.ps is None or call.ps != sv_call.phase_set:
            continue
        haplotype, sv_haplotype = phased_alt_haplotype(call.gt), phased_alt_haplotype(sv_call.gt)
        if haplotype is not None and sv_haplotype is not None:
            verdicts.add(PHASE_CIS if haplotype == sv_haplotype else PHASE_TRANS)
    if not verdicts:
        return None
    return SecondHitPhase(PHASE_CIS if PHASE_CIS in verdicts else PHASE_TRANS, PHASE_EVIDENCE_READ)


def second_hit_phase(site: SmallVariantSite, sv: SecondHitSv, pedigree: FamilyPedigree) -> SecondHitPhase:
    """The phase of the small variant at ``site`` and ``sv``, an SV that damages its gene in an affected
    person (see the module docstring)."""
    record, people, calls = sv.record, pedigree.people, site.calls
    if _is_the_same_change(site, record):
        return SecondHitPhase(contradiction="the same change as this small variant")
    if sv.copy_change == COPY_LOSS and _lies_inside(site, record):
        placed = _inside_a_deletion(site, sv, pedigree)
        if placed is not None:
            return placed
    read = _read_phase(site, record, people.affected_samples)
    if read is not None:
        return read
    # The family can only place two hits that every affected person carries, the variant on one copy.
    if not people.affected or not all(
        sv_carriage(record, person) == CARRIER
        and any(sample in calls and classify_genotype(calls[sample].gt) == HET for sample in person)
        for person in people.affected
    ):
        return SecondHitPhase()
    phase = segregation_phase(
        affected=people.affected_samples,
        unaffected=people.unaffected_samples,
        first=lambda sample: (
            small_variant_carriage(calls[sample].gt, calls[sample].dp) if sample in calls else UNKNOWN_CARRIAGE
        ),
        second=lambda sample: sv_carriage(record, people.samples_of(sample)),
        pedigree=pedigree,
        loci=[(site.chrom, site.start), (record.chr, record.start), (record.chr, record.end)],
    )
    return SecondHitPhase(phase, None if phase == PHASE_UNKNOWN else PHASE_EVIDENCE_SEGREGATION)


def _zygosity(record: StructuralVariantRecord, affected: Sequence[str]) -> str | None:
    """The SV's zygosity in the affected samples: ``het``, ``hom``, ``mixed``, or None when none
    carries it."""
    classes = {classify_genotype(call.gt) for call in record.calls if call.sample in affected} & ALT_CLASSES
    if len(classes) > 1:
        return "mixed"
    return None if not classes else "hom" if HOM_ALT in classes else "het"


def _listed(site: SmallVariantSite, sv: SecondHitSv, pedigree: FamilyPedigree) -> SvSecondHitSvOut:
    phase = second_hit_phase(site, sv, pedigree) if sv.damages_gene else SecondHitPhase()
    return SvSecondHitSvOut(
        sv_id=sv.record.variant_id,
        sv_type=sv.record.sv_type.upper(),
        chr=sv.record.chr,
        start=min(sv.record.start, sv.record.end),
        end=max(sv.record.start, sv.record.end),
        affected_zygosity=_zygosity(sv.record, pedigree.people.affected_samples),
        copy_loss=sv.copy_change == COPY_LOSS,
        phase=phase.phase,
        phase_evidence=phase.evidence,
        not_counted=sv.not_counted or phase.contradiction,
    )


def _badge_phase(counted: Sequence[SvSecondHitSvOut]) -> tuple[str, str | None]:
    """The gene's phase and its evidence, from the SVs that count: a deletion in trans first, then
    another SV in trans, then cis when every one is. The strongest evidence behind a trans verdict, the
    weakest behind a cis one."""
    in_trans = [sv for sv in counted if sv.phase == PHASE_TRANS]
    if in_trans:
        behind = [sv.phase_evidence for sv in in_trans if sv.copy_loss] or [sv.phase_evidence for sv in in_trans]
        order = (PHASE_EVIDENCE_ONLY_COPY, PHASE_EVIDENCE_READ, PHASE_EVIDENCE_SEGREGATION)
        return PHASE_TRANS, min(behind, key=order.index)
    if counted and all(sv.phase == PHASE_CIS for sv in counted):
        by_reads = all(sv.phase_evidence == PHASE_EVIDENCE_READ for sv in counted)
        return PHASE_CIS, PHASE_EVIDENCE_READ if by_reads else PHASE_EVIDENCE_SEGREGATION
    return PHASE_UNKNOWN, None


def second_hit_badge(
    site: SmallVariantSite, gene: str, svs: Sequence[SecondHitSv], pedigree: FamilyPedigree
) -> SvSecondHitOut:
    """The badge of the small variant at ``site`` for the SVs of its ``gene``: it lists every one and
    stands for those that count, or for all of them when none does."""
    listed = [_listed(site, sv, pedigree) for sv in svs]
    counted = [sv for sv in listed if sv.not_counted is None]
    shown = counted or listed
    zygosities = {sv.affected_zygosity for sv in shown} - {None}
    phase, evidence = _badge_phase(counted)
    # The span of the SVs the badge stands for, which its link opens. A breakend may lie on another
    # chromosome than its gene: the span is that of the first SV's.
    on_chromosome = [sv for sv in shown if sv.chr == shown[0].chr]
    return SvSecondHitOut(
        gene=gene,
        counted=bool(counted),
        sv_count=len(shown),
        sv_types=sorted({sv.sv_type for sv in shown}),
        chr=shown[0].chr,
        start=min(sv.start for sv in on_chromosome),
        end=max(sv.end for sv in on_chromosome),
        affected_zygosity=zygosities.pop() if len(zygosities) == 1 else "mixed" if zygosities else None,
        has_deletion=any(sv.copy_loss for sv in shown),
        phase=phase,
        phase_evidence=evidence,
        deletion_unmasked=any(sv.copy_loss and sv.phase == PHASE_TRANS for sv in counted),
        svs=listed,
    )


async def attach_sv_second_hits(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variants: Sequence[VariantOut],
    second_hits: SecondHitReading | None,
) -> bool:
    """Give each of a page's small variants its badge (``sv_second_hit``): of its genes, the first in
    which an SV counts, else the first that an SV overlaps. ``second_hits`` is what the search read of the
    SVs; None where it read none, and the genes of the page are read here.

    Returns True when the SVs could not be read, so that the page says so rather than show variants
    without a badge as if no SV hit their gene."""
    if second_hits is None:
        second_hits = await read_patient_second_hits(
            session, context, genes={gene for variant in variants for gene in _variant_gene_keys(variant)}
        )
    pedigree = _family_pedigree(context)
    for variant in variants:
        site = SmallVariantSite(
            variant.chr, variant.start, variant.end, variant.alt, {call.sample: call for call in variant.genotypes}
        )
        badges = [
            second_hit_badge(site, gene, second_hits.svs[gene], pedigree)
            for gene in _variant_gene_keys(variant)
            if gene in second_hits.svs
        ]
        variant.sv_second_hit = min(badges, key=lambda badge: not badge.counted, default=None)
    return second_hits.unavailable
