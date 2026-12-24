"""The second hit of an SV, read from its side: the small variants and the other SVs of the family that hit the
other copy of a gene it damages, or may.

One reading (``read_sv_pairs``) for the SV page, its ranking and its CSV, and for the signed record
(``signed_record_second_hits``):

* The SVs are those that count as a patient's second hit (``sv_second_hit_partners``).
* A small variant passes the cut-offs of the *Compound het* preset (``second_hit_small_variants``), and
  pairs with an SV as on the small-variants page (``small_variant_sv_pairs``).
* Two SVs pair by the same rules (``_sv_pair_phase``), read per person: every affected person carries
  both, each on one copy; no unaffected person carries both; a man's single copy of X or Y makes no pair;
  and they are not on one copy (cis). Where neither the reads nor the family tell, the phase is unknown,
  and the pair is listed as such.
* An SV inside a deletion is read as a small variant there: called homozygous, it is on the only copy
  left; called heterozygous, it contradicts the deletion and makes no pair.
* Two callers' calls of one SV are one hit, not two (``_is_one_sv``). One caller's calls of it in several
  files are one SV already.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import combinations

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import ClientGone
from ..core.coga_logging import describe_error
from ..schemas import SvSecondHitGeneOut, SvSmallVariantPartnerOut, SvStructuralPartnerOut, VariantOut
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantSvPair,
    StructuralVariantRecord,
    _annotation_text,
)
from .clinvar_coga import clinvar_coga_read
from .compound_het_phase import (
    CARRIER,
    PHASE_CIS,
    PHASE_EVIDENCE_SEGREGATION,
    PHASE_TRANS,
    PHASE_UNKNOWN,
    FamilyPedigree,
    segregation_phase,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_purpose import uncounted_families
from .family_variant_filters import is_translocation_sv_type
from .second_hit_small_variants import second_hit_small_variant_filters
from .small_variant_inheritance_pairs import _family_pedigree
from .small_variant_sv_pairs import small_variant_sv_pairs
from .structural_variant_inheritance import sv_carriage
from .sv_cohort_recurrence import INSERTION_KIND, RECIPROCAL_OVERLAP, SAME_SV_MAX_DISTANCE, other_sv_length
from .sv_copy_change import COPY_GAIN, COPY_LOSS, sv_kind
from .sv_gene_location import sv_loci
from .sv_gene_ranking import gene_key
from .sv_second_hit_partners import PATIENT, SecondHitReading, SecondHitSv, read_second_hit_svs
from .sv_second_hit_phase import (
    SecondHitPhase,
    SmallVariantSite,
    _inside_a_deletion,
    _lies_inside,
    _read_phase,
    on_both_copies,
)
from .variant_query_common import _select_primary_annotation

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SvPair:
    """Two SVs of one gene that can be the recessive cause together, in the order of their place."""

    svs: tuple[SecondHitSv, SecondHitSv]
    # "trans" or "unknown", and what it rests on, as for a small variant and an SV.
    phase: str
    phase_evidence: str | None


@dataclass(frozen=True, slots=True)
class SvPairs:
    """The pairs of the family with an SV: of a small variant and an SV, and of two SVs."""

    small: Sequence[SmallVariantSvPair] = ()
    structural: Sequence[SvPair] = ()


def _breakpoints(record: StructuralVariantRecord) -> list[tuple[str | None, int | None]]:
    """The two places an SV joins: a breakend's own and its mate's, any other SV's two ends."""
    if is_translocation_sv_type(sv_kind(record.sv_type)):
        mate = normalize_chromosome(record.remote_chr) if record.remote_chr else None
        return [(record.chr, record.start), (mate, record.remote_start)]
    return [(record.chr, position) for position in sorted((record.start, record.end))]


def _near(one: tuple[str | None, int | None], other: tuple[str | None, int | None]) -> bool:
    """Whether two breakpoints may be one: a mate the caller does not name can be any."""
    if None in (*one, *other):
        return True
    return one[0] == other[0] and abs(int(one[1] or 0) - int(other[1] or 0)) <= SAME_SV_MAX_DISTANCE


def _length(record: StructuralVariantRecord) -> int | None:
    if sv_kind(record.sv_type) == INSERTION_KIND:
        return None if record.sv_len is None else abs(record.sv_len)
    return abs(record.end - record.start)


def _is_one_sv(first: SecondHitSv, second: SecondHitSv) -> bool:
    """Whether the two are one SV that two callers found, by the rule of the "In CoGA" count
    (``sv_cohort_recurrence``): spans that overlap by 80 % of the longer one, breakpoints at most 1 kb
    apart. Two callers may name one SV by another type, so a breakend is held against any SV by its two
    breakpoints, in either order, and an insertion against a duplication of a like length."""
    records = first.record, second.record
    kinds = [sv_kind(record.sv_type) for record in records]
    if any(map(is_translocation_sv_type, kinds)):
        one, other = map(_breakpoints, records)
        return any(all(map(_near, one, ends)) for ends in (other, other[::-1]))
    if records[0].chr != records[1].chr:
        return False
    if INSERTION_KIND in kinds:
        if any(kind != INSERTION_KIND and sv.copy_change != COPY_GAIN for kind, sv in zip(kinds, (first, second))):
            return False
        lengths = _length(records[0]), _length(records[1])
        return (None in lengths or not other_sv_length(*lengths)) and any(
            _near(one, other) for one in _breakpoints(records[0]) for other in _breakpoints(records[1])
        )
    if (first.copy_change or kinds[0]) != (second.copy_change or kinds[1]):
        return False
    spans = [sorted((record.start, record.end)) for record in records]
    numerator, denominator = RECIPROCAL_OVERLAP
    shared = min(last for _, last in spans) - max(start for start, _ in spans) + 1
    return shared * denominator >= max(last - start + 1 for start, last in spans) * numerator


def _site(record: StructuralVariantRecord) -> SmallVariantSite:
    """An SV as the place and calls the phase of a small variant is read from. It starts at the base after
    the one its record names, as a VCF writes the base before."""
    first, last = sorted((record.start, record.end))
    return SmallVariantSite(
        record.chr,
        first + 1,
        max(first + 1, last),
        None,
        {
            call.sample: SmallVariantCall(
                sample=call.sample, gt=call.gt, gq=None, dp=None, af=[], ad=[], ps=call.phase_set
            )
            for call in record.calls
        },
    )


def _shared_ends(first: StructuralVariantRecord, second: StructuralVariantRecord) -> list[tuple[str, int]]:
    """The ends of the two on the chromosomes both touch, one of which holds the gene both hit: a breakend's
    record names one of the two places it joins, and the gene can lie at the other."""
    one, other = sv_loci(first), sv_loci(second)
    shared = {locus.chrom for locus in one} & {locus.chrom for locus in other}
    return [(locus.chrom, end) for locus in (*one, *other) if locus.chrom in shared for end in (locus.start, locus.end)]


def _sv_pair_phase(first: SecondHitSv, second: SecondHitSv, pedigree: FamilyPedigree) -> SecondHitPhase | None:
    """The phase of two SVs that count in one gene; None when they are no pair, whatever their phase (see
    the module docstring)."""
    people = pedigree.people
    records = first.record, second.record
    ends = _shared_ends(*records)
    if (
        _is_one_sv(first, second)
        or any(all(sv_carriage(record, person) == CARRIER for record in records) for person in people.unaffected)
        or not pedigree.single_copy_people(ends).isdisjoint(people.affected)
    ):
        return None
    for inner, outer in ((first, second), (second, first)):
        site = _site(inner.record)
        if outer.copy_change == COPY_LOSS and _lies_inside(site, outer.record):
            placed = _inside_a_deletion(site, outer, pedigree)
            if placed is not None:
                return placed
    if not all(
        sv_carriage(record, person) == CARRIER and not on_both_copies(record, person)
        for record in records
        for person in people.affected
    ):
        return None
    read = _read_phase(_site(first.record), second.record, people.affected_samples)
    if read is not None:
        return read
    phase = segregation_phase(
        affected=people.affected_samples,
        unaffected=people.unaffected_samples,
        first=lambda sample: sv_carriage(first.record, people.samples_of(sample)),
        second=lambda sample: sv_carriage(second.record, people.samples_of(sample)),
        pedigree=pedigree,
        loci=ends,
    )
    return SecondHitPhase(phase, None if phase == PHASE_UNKNOWN else PHASE_EVIDENCE_SEGREGATION)


def structural_variant_pairs(svs: Mapping[str, Sequence[SecondHitSv]], pedigree: FamilyPedigree) -> list[SvPair]:
    """The pairs of two SVs that count in one gene of ``svs`` (by gene, in the order of their place)."""
    return [
        SvPair((one, other), phase.phase, phase.evidence)
        for gene in sorted(svs)
        for one, other in combinations([sv for sv in svs[gene] if sv.not_counted is None], 2)
        if (phase := _sv_pair_phase(one, other, pedigree)) is not None
        and phase.contradiction is None
        and phase.phase != PHASE_CIS
    ]


async def read_sv_pairs(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    genes: Collection[str] | None,
    small_variant_ids: Collection[str] | None = None,
) -> SvPairs:
    """The family's pairs with an SV in ``genes`` (None: in every gene), of the analysis in view; with
    ``small_variant_ids``, of those small variants alone. Raises when they cannot be read, as
    ``read_second_hit_svs`` does: a caller says so and never shows it as no pair."""
    # The analysis was chosen by its SVs, where the reading names none: its small variants are its own too.
    context = replace(context, scope=replace(context.scope, asked=True))
    svs = await read_second_hit_svs(session, context, use=PATIENT, carriers=context.people.affected, genes=genes)
    counting = [gene for gene, in_gene in svs.items() if any(sv.not_counted is None for sv in in_gene)]
    pedigree = _family_pedigree(context)
    small: list[SmallVariantSvPair] = []
    if counting and context.assembly_name and (small_variant_ids is None or small_variant_ids):
        filters = second_hit_small_variant_filters(context, counting)
        filters.clinvar_coga_release = (await clinvar_coga_read(session, context.assembly_name)).release
        filters.uncounted_families = await uncounted_families(session)
        records = await _fetch_small_variant_rows(
            context, filters, include_variant_ids=None if small_variant_ids is None else sorted(small_variant_ids)
        )
        small = small_variant_sv_pairs(records, second_hits=SecondHitReading(svs), pedigree=pedigree)
    return SvPairs(small, structural_variant_pairs(svs, pedigree))


def _small_partner(pair: SmallVariantSvPair) -> SvSmallVariantPartnerOut:
    record = pair.record
    annotation = _select_primary_annotation(record.annotations)
    # Validated: a pair with any other phase than the response names is refused, not reported.
    return SvSmallVariantPartnerOut.model_validate(
        {
            "variant_id": record.variant_id,
            "chr": record.chr,
            "start": record.start,
            "end": record.end,
            "phase": pair.phase,
            "phase_evidence": pair.phase_evidence,
            "hgvsc": _annotation_text(annotation, "hgvsc"),
            "hgvsp": _annotation_text(annotation, "hgvsp"),
        }
    )


def _structural_partner(partner: SecondHitSv, pair: SvPair) -> SvStructuralPartnerOut:
    record = partner.record
    start, end = sorted((record.start, record.end))
    return SvStructuralPartnerOut.model_validate(
        {
            "variant_id": record.variant_id,
            "chr": record.chr,
            "start": start,
            "end": end,
            "phase": pair.phase,
            "phase_evidence": pair.phase_evidence,
            "source": record.source,
            "sv_type": record.sv_type.upper(),
            "copy_change": partner.copy_change,
            "overlap": partner.overlap,
        }
    )


# The second hits of each SV, by the key of each of its rows: the genes with one, those with one in trans
# first, then by symbol.
SecondHitsByRow = Mapping[int | None, Sequence[SvSecondHitGeneOut]]


def second_hits_by_row(pairs: SvPairs) -> SecondHitsByRow:
    """``pairs`` from the side of each SV: its genes, and the partners in each, those in trans first."""
    found: dict[int | None, dict[str, SvSecondHitGeneOut]] = {}

    def add(sv: SecondHitSv, partner: SvSmallVariantPartnerOut | SvStructuralPartnerOut) -> None:
        for row in sv.rows:
            gene = found.setdefault(row, {}).setdefault(
                gene_key(sv.overlap.gene),
                SvSecondHitGeneOut(gene=sv.overlap.gene, small_variants=[], structural_variants=[]),
            )
            if isinstance(partner, SvSmallVariantPartnerOut):
                gene.small_variants.append(partner)
            else:
                gene.structural_variants.append(partner)

    for pair in pairs.small:
        add(pair.sv, _small_partner(pair))
    for sv_pair in pairs.structural:
        one, other = sv_pair.svs
        add(one, _structural_partner(other, sv_pair))
        add(other, _structural_partner(one, sv_pair))
    for genes in found.values():
        for gene in genes.values():
            for partners in (gene.small_variants, gene.structural_variants):
                partners.sort(key=lambda partner: (partner.phase != PHASE_TRANS, partner.start, partner.variant_id))

    def in_trans(gene: SvSecondHitGeneOut) -> bool:
        return any(partner.phase == PHASE_TRANS for partner in (*gene.small_variants, *gene.structural_variants))

    return {
        row: sorted(genes.values(), key=lambda gene: (not in_trans(gene), gene_key(gene.gene)))
        for row, genes in found.items()
    }


async def read_second_hits_by_row(
    session: AsyncSession, context: FamilyMetadataContext, *, genes: Collection[str] | None
) -> SecondHitsByRow | None:
    """``second_hits_by_row`` of the pairs in ``genes`` (None: in every gene); None when they cannot be
    read, which the page says."""
    try:
        return second_hits_by_row(await read_sv_pairs(session, context, genes=genes))
    except ClientGone:
        raise
    except Exception as exc:  # noqa: BLE001 - the page says that the second hits could not be read
        logger.warning("Second hits of the SVs not read for family %s (%s)", context.family_uuid, describe_error(exc))
        return None


def attach_second_hits(
    records: Sequence[StructuralVariantRecord], rows: Sequence[VariantOut], second_hits: SecondHitsByRow | None
) -> bool:
    """Give each of an SV page's ``rows``, the served ``records``, its second hits. Returns True when they
    could not be read, so that the page says so rather than show SVs without one."""
    if second_hits is None:
        return True
    for record, row in zip(records, rows, strict=True):
        row.second_hit_genes = list(second_hits.get(record.variant_key, ()))
    return False


async def attach_page_second_hits(
    session: AsyncSession,
    context: FamilyMetadataContext,
    records: Sequence[StructuralVariantRecord],
    rows: Sequence[VariantOut],
) -> bool:
    """``attach_second_hits`` of a page no ranking read them for, in the genes its SVs overlap."""
    if not rows:
        return False
    genes = {gene_key(gene.gene) for row in rows if row.gene_location for gene in row.gene_location.genes}
    return attach_second_hits(records, rows, await read_second_hits_by_row(session, context, genes=genes))
