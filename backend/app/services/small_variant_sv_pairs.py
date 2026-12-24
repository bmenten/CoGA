"""The pairs of a small variant and an SV that can be the recessive cause together: one hit on each
copy of the gene.

An SV of the family that counts as a patient's second hit (``sv_second_hit_partners``) pairs with a
small variant of the gene by the rules of two small variants (``small_variant_inheritance_pairs``),
read per person:

* The gene is the small variant's own, the one its card names.
* Every affected person carries both, each on one copy: a heterozygous call of the small variant, and
  an SV that is not on both copies. A small variant called homozygous inside the deletion is on the
  only copy left (``only_copy``), which is such a pair as well.
* No unaffected person carries both.
* A man has one copy of a gene on X or Y outside the regions the two share: no pair there.
* The two are not on one copy (cis). Where neither the reads nor the family tell, the phase is unknown,
  and the pair is listed as such.
* The SV can be a second hit to this variant (``second_hit_phase``): a heterozygous call inside a
  deletion makes no pair, nor does one indel that both callers found.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..schemas import CompoundHetSvOut, CompoundHetSvPairOut
from .clickhouse_variant_records import SmallVariantRecord, SmallVariantSvPair
from .compound_het_phase import CARRIER, PHASE_CIS, FamilyPedigree, hit_origin
from .family_people import Person
from .genotypes import HET, classify_genotype, genotype_has_alt
from .small_variant_gene_keys import _primary_gene_keys, _small_call_map
from .structural_variant_inheritance import sv_carriage
from .sv_second_hit_partners import SecondHitReading, SecondHitSv
from .sv_second_hit_phase import (
    PHASE_EVIDENCE_ONLY_COPY,
    SecondHitPhase,
    SmallVariantSite,
    on_both_copies,
    second_hit_phase,
)


def _one_copy_of_each(site: SmallVariantSite, sv: SecondHitSv, person: Person) -> bool:
    return (
        any(sample in site.calls and classify_genotype(site.calls[sample].gt) == HET for sample in person)
        and sv_carriage(sv.record, person) == CARRIER
        and not on_both_copies(sv.record, person)
    )


def _carries_both(site: SmallVariantSite, sv: SecondHitSv, person: Person) -> bool:
    return sv_carriage(sv.record, person) == CARRIER and any(
        sample in site.calls and genotype_has_alt(site.calls[sample].gt) for sample in person
    )


def _pair_phase(site: SmallVariantSite, sv: SecondHitSv, pedigree: FamilyPedigree) -> SecondHitPhase | None:
    """The phase of the small variant at ``site`` and ``sv``, None when they are no pair."""
    people = pedigree.people
    if any(_carries_both(site, sv, person) for person in people.unaffected):
        return None
    phase = second_hit_phase(site, sv, pedigree)
    if phase.contradiction is not None or phase.phase == PHASE_CIS:
        return None
    if phase.evidence == PHASE_EVIDENCE_ONLY_COPY:
        return phase
    return phase if all(_one_copy_of_each(site, sv, person) for person in people.affected) else None


def small_variant_sv_pairs(
    records: Sequence[SmallVariantRecord], *, second_hits: SecondHitReading, pedigree: FamilyPedigree
) -> list[SmallVariantSvPair]:
    """The pairs (see the module docstring) of ``records`` with the SVs of ``second_hits`` that count, in
    the order given."""
    pairs: list[SmallVariantSvPair] = []
    for record in records:
        gene, gene_id = _primary_gene_keys(record)
        svs = [sv for sv in second_hits.svs.get((gene or "").upper(), ()) if sv.not_counted is None]
        if not svs or not pedigree.single_copy_people([(record.chr, record.start)]).isdisjoint(
            pedigree.people.affected
        ):
            continue
        site = SmallVariantSite(record.chr, record.start, record.end, record.alt, _small_call_map(record))
        pairs.extend(
            SmallVariantSvPair(
                gene=gene, gene_id=gene_id, record=record, sv=sv, phase=phase.phase, phase_evidence=phase.evidence
            )
            for sv in svs
            if (phase := _pair_phase(site, sv, pedigree)) is not None
        )
    return pairs


def _sv_out(pairs: Sequence[SmallVariantSvPair], pedigree: FamilyPedigree) -> CompoundHetSvOut:
    sv = pairs[0].sv
    record = sv.record
    start, end = sorted((record.start, record.end))
    return CompoundHetSvOut(
        sv_id=record.variant_id,
        source=record.source,
        sv_type=record.sv_type.upper(),
        chr=record.chr,
        start=start,
        end=end,
        copy_change=sv.copy_change,
        overlap=sv.overlap,
        population_af=sv.population_af,
        other_families=sv.other_families,
        inherited_from=hit_origin(
            affected=pedigree.people.affected_samples,
            carriage=lambda sample: sv_carriage(record, pedigree.people.samples_of(sample)),
            pedigree=pedigree,
            locus=(record.chr, record.start),
        ),
        # Validated: a pair with any other phase than the response names is refused, not reported.
        pairs=[
            CompoundHetSvPairOut.model_validate(
                {"variant_id": pair.record.variant_id, "phase": pair.phase, "phase_evidence": pair.phase_evidence}
            )
            for pair in pairs
        ],
    )


def compound_het_svs(pairs: Sequence[SmallVariantSvPair], pedigree: FamilyPedigree) -> list[CompoundHetSvOut]:
    """The SVs of a gene's ``pairs``, by place, each once with the small variants it pairs with and the
    parent it traces to in every affected person."""
    by_sv: dict[int | None, list[SmallVariantSvPair]] = {}
    for pair in pairs:
        by_sv.setdefault(pair.sv.record.variant_key, []).append(pair)
    return sorted(
        (_sv_out(of_sv, pedigree) for of_sv in by_sv.values()),
        key=lambda sv: (sv.start, sv.end, sv.sv_id, sv.source or ""),
    )
