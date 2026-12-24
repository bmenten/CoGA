"""Which structural variants can be a second hit in a gene: one rule for every place that asks.

A recessive disorder can come of a small variant on one copy of a gene and an SV on the other. An SV
of the family counts as such a second hit in a gene when all of this holds; else ``not_counted`` says
in a few words why not, and every reader shows the SV with that reason rather than leave it out:

1. **It damages the gene.** The SV changes it by the rule the SV ranking scores
   (``sv_prioritization.changes_gene``, read on the assembly's transcripts): it removes or adds a copy
   of its exons, cuts it with a breakend, or alters its exons otherwise. A gain that holds the gene
   whole, or has an end outside it, leaves a working copy and never counts.
2. **A person it is read for carries it** (``carriers``: a patient's affected family members), by a
   call of their own.
3. **There is another copy to hit.** Mitochondrial DNA has none, nor a male's X or Y outside the
   regions the two share: such a variant is hemizygous, not half of a pair. For a couple a man's X
   counts, as he passes it to every daughter (``SecondHitUse.reads_single_copy``).
4. **The call is sure enough** (the owner's decisions of 2026-12-23): it passed its caller's own
   filter and has at least ``MIN_SUPPORTING_READS`` reads where the caller gives them, in one of
   those people. A loss or gain seen by depth alone (WisecondorX, QDNAseq: ``SEGMENT_CALLERS``) is a hint
   and never counts.
5. **It is rare enough** for the use it is read for (``SecondHitUse``): by the highest population
   frequency its annotation gives and by the number of other families in CoGA with the same SV
   (``sv_cohort_recurrence``). An SV without a population frequency is judged on the families alone. A
   known syndrome's loss or gain (``sv_known_cnv_regions``, at least ``KNOWN_CNV_SHARE`` of the region)
   and an SV that this family's review, or another the reader may open, classes 4 or 5 count however
   common they are; every other condition holds for them too.

Only the analysis in view is read (``AnalysisScope``), and only the calls of the members the reader sees.
A caller run on each sample apart gives one SV a row in every carrier's file, a little apart. Those rows
are one SV here, by the rule that finds a parent's own call of it (``sv_parent_evidence``: the same caller
and type, 80 % overlap or 1 kb), so one SV of two affected siblings has one verdict.

A reading is a fixed number of queries, however many genes it is asked for: the family's index
(``sv_gene_index_service``), the other families of the SVs that pass the rest and, only where one is too
common, the known regions and the reviews.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import chain

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import ClientGone
from ..core.coga_logging import describe_error
from ..schemas import SvGeneOverlapBase, SvSecondHitFilterOut
from ..schemas.common import CopyChange
from .acmg_points import PATHOGENIC_CLASS_LABELS
from .clickhouse_family_sv_annotations import _fetch_structural_recurrence_map
from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .compound_het_phase import FamilyPedigree
from .data_scope import is_mitochondrial_chromosome
from .earlier_sv_classifications import other_structural_variant_reviews
from .family_metadata_context import FamilyMetadataContext
from .family_people import Person
from .family_variant_filters import SmallVariantQueryFilters
from .genotypes import genotype_has_alt
from .review_pg_utils import review_class_label
from .segment_calls import SEGMENT_CALLERS
from .small_variant_inheritance_pairs import _family_pedigree
from .structural_variant_review_pg import get_structural_variant_review_map
from .sv_cohort_recurrence import uncounted_carriers
from .sv_copy_change import COPY_GAIN, copy_change, sv_kind
from .sv_gene_index_service import IndexedSv, ensure_family_sv_gene_index, read_gene_svs
from .sv_gene_location import sv_loci
from .sv_known_cnv_regions import KNOWN_CNV_SHARE, fetch_known_cnv_regions, known_cnv_region_overlaps
from .sv_prioritization import changes_gene
from .variant_query_common import _PAIR_BASED_SMALL_INHERITANCE

logger = logging.getLogger(__name__)

# The reads an SV has at least, where its caller gives them (the owner's decision of 2026-12-23).
MIN_SUPPORTING_READS = 4


@dataclass(frozen=True, slots=True)
class SecondHitUse:
    """What a second hit is read for: who has to carry the SV, as its reason names them, and how
    common it may be."""

    carrier: str
    # The population frequency the SV has to stay under, itself too common unless ``at_limit``.
    population_af: float
    at_limit: bool
    # The other families in CoGA that may have the same SV, at most; None: any number.
    other_families: int | None
    # Whether an SV on the one copy a man has of a gene (his X or Y) counts.
    reads_single_copy: bool

    def too_frequent(self, population_af: float | None) -> bool:
        if population_af is None:
            return False
        return population_af > self.population_af or (population_af == self.population_af and not self.at_limit)


# The owner's two limits of 2026-12-23: a patient's second hit is below 1 % and in at most 3 other
# families; a couple's carriership is up to 5 %, its other families shown and not limited.
PATIENT = SecondHitUse(
    carrier="affected person", population_af=0.01, at_limit=False, other_families=3, reads_single_copy=False
)
COUPLE = SecondHitUse(
    carrier="partner", population_af=0.05, at_limit=True, other_families=None, reads_single_copy=True
)


@dataclass(frozen=True, slots=True)
class SecondHitSv:
    """An SV of the family in one gene, and whether it counts as a second hit there."""

    # The SV with the calls the reader sees, those of its other rows (siblings' own files) among them.
    record: StructuralVariantRecord
    overlap: SvGeneOverlapBase
    # The copy it takes from the carriers, or gives them; None for another change.
    copy_change: CopyChange | None
    population_af: float | None
    # Conditions 1 to 3 hold: it damages the gene in a carrier who has another copy of it, where the
    # use asks for one. Such an SV that does not count was left out for its quality or its frequency alone.
    damages_gene: bool
    # Why it does not count, in a few words; None when it does.
    not_counted: str | None
    # How many other families in CoGA have the same SV; None where that was not read, as the SV does
    # not count for another reason.
    other_families: int | None = None
    # The keys of the family's rows that are this SV: the first row's, and those its caller gave it in
    # another file.
    rows: frozenset[int | None] = frozenset()

    @property
    def variant_ids(self) -> frozenset[str]:
        """What a review may name it by: the place of its row in each file its caller gave it in, which is
        also that of any other caller's SV at the same place."""
        return frozenset({self.record.variant_id, *(call.variant_id for call in self.record.relative_calls)})


def _seen(sv: IndexedSv, samples: Collection[str]) -> IndexedSv:
    """``sv`` with the calls of ``samples`` alone."""
    record = replace(
        sv.record,
        calls=[call for call in sv.record.calls if call.sample in samples],
        relative_calls=tuple(call for call in sv.record.relative_calls if call.sample in samples),
    )
    return replace(sv, record=record)


def _carrying_calls(record: StructuralVariantRecord, samples: Collection[str]) -> list[StructuralVariantCall]:
    return [call for call in record.calls if call.sample in samples and genotype_has_alt(call.gt)]


def _one_row_per_sv(svs: Iterable[IndexedSv], carriers: Collection[str]) -> dict[int | None, IndexedSv]:
    """The SV each row of ``svs`` is, by the row's key: the rows that one caller gave one SV in
    several files (``StructuralVariantRecord.relative_calls``) are the SV of the first of them, a
    carrier's before a relative's, with the calls of all."""
    ordered = sorted(
        svs,
        key=lambda sv: (not _carrying_calls(sv.record, carriers), sv.record.start, sv.record.end, sv.record.variant_id),
    )
    first_of: dict[tuple[str | None, str], int | None] = {}
    rows: dict[int | None, list[IndexedSv]] = {}
    for sv in ordered:
        record = sv.record
        key = first_of.setdefault((record.source, record.variant_id), record.variant_key)
        if key == record.variant_key:
            for call in record.relative_calls:
                first_of.setdefault((record.source, call.variant_id), key)
        rows.setdefault(key, []).append(sv)
    found: dict[int | None, IndexedSv] = {}
    for same in rows.values():
        # Each sample's call: one with an ALT allele over one without, a sure one over a weak one, then
        # the first row's.
        calls = {
            call.sample: call
            for call in sorted(
                (call for sv in reversed(same) for call in sv.record.calls),
                key=lambda call: (genotype_has_alt(call.gt), _call_weakness(call) is None),
            )
        }
        # A relative's own call is matched to a carrier's, as the SV's inheritance matches it, never to
        # another relative's.
        carried = [sv for sv in same if _carrying_calls(sv.record, carriers)] or same
        frequencies = [sv.population_af for sv in same if sv.population_af is not None]
        one = IndexedSv(
            record=replace(
                same[0].record,
                calls=list(calls.values()),
                relative_calls=tuple(dict.fromkeys(chain.from_iterable(sv.record.relative_calls for sv in carried))),
            ),
            population_af=max(frequencies, default=None),
        )
        found.update((sv.record.variant_key, one) for sv in same)
    return found


def _spares_the_gene(overlap: SvGeneOverlapBase, sv_type: str, change: CopyChange | None) -> str | None:
    if change == COPY_GAIN and not overlap.within_transcript:
        return "a gain that leaves a working copy"
    if changes_gene(overlap, sv_type=sv_type, copy_change=change):
        return None
    if not overlap.exons:
        return "only in an intron"
    return "an inversion around the whole gene" if sv_kind(sv_type) == "INV" else "no copy lost or gained"


def _leaves_no_other_copy(
    record: StructuralVariantRecord, carriers: Collection[Person], pedigree: FamilyPedigree, use: SecondHitUse
) -> str | None:
    if is_mitochondrial_chromosome(record.chr):
        return "mitochondrial DNA has no second copy"
    if use.reads_single_copy:
        return None
    single_copy = [
        pedigree.single_copy_people([(locus.chrom, position)])
        for locus in sv_loci(record)
        for position in (locus.start, locus.end)
    ]
    if all(person in people for person in carriers for people in single_copy):
        return "a male has one copy of this gene"
    return None


def _call_weakness(call: StructuralVariantCall) -> str | None:
    if call.filter not in (None, "PASS"):
        return f"flagged {call.filter} by its caller"
    if call.read_support is not None and call.read_support < MIN_SUPPORTING_READS:
        return f"{call.read_support} supporting read{'' if call.read_support == 1 else 's'}"
    return None


def _weakness(record: StructuralVariantRecord, calls: Sequence[StructuralVariantCall]) -> str | None:
    """Why none of the carriers' ``calls`` is sure enough; None when one is."""
    if record.source in SEGMENT_CALLERS:
        return "seen by depth alone, a hint"
    reasons = [_call_weakness(call) for call in calls]
    return None if None in reasons else reasons[0]


def _read_in_gene(
    sv: IndexedSv,
    overlaps: Sequence[SvGeneOverlapBase],
    *,
    use: SecondHitUse,
    carriers: Sequence[Person],
    pedigree: FamilyPedigree,
) -> SecondHitSv:
    """``sv`` in a gene, by every condition but how common it is. Of the ``overlaps`` its rows have
    with the gene, the one that damages it is read."""
    record = sv.record
    calls = _carrying_calls(record, set(chain.from_iterable(carriers)))
    change = copy_change(
        record.sv_type,
        [(call.sample, call.gt, call.copy_number) for call in calls or record.calls],
        chrom=record.chr,
        start=record.start,
        end=record.end,
        pedigree=pedigree,
    )
    overlap = next(
        (overlap for overlap in overlaps if _spares_the_gene(overlap, record.sv_type, change) is None), overlaps[0]
    )
    carrying = [person for person in carriers if any(call.sample in person for call in calls)]
    no_hit = _spares_the_gene(overlap, record.sv_type, change) or (
        _leaves_no_other_copy(record, carrying, pedigree, use) if carrying else f"no {use.carrier} carries it"
    )
    return SecondHitSv(
        record=record,
        overlap=overlap,
        copy_change=change,
        population_af=sv.population_af,
        damages_gene=no_hit is None,
        not_counted=no_hit or _weakness(record, calls),
    )


async def _known_or_classed(
    session: AsyncSession, context: FamilyMetadataContext, svs: Collection[SecondHitSv]
) -> set[int | None]:
    """The keys of those of ``svs`` that count however common they are: a known syndrome's loss or
    gain, and an SV classed 4 or 5 in this family's review or in another the reader may open."""
    if not svs:
        return set()
    regions = await fetch_known_cnv_regions(session, assembly_id=context.assembly_id)
    numerator, denominator = KNOWN_CNV_SHARE
    known = {
        sv.record.variant_key
        for sv in svs
        for region in known_cnv_region_overlaps(
            chrom=sv.record.chr, start=sv.record.start, end=sv.record.end, change=sv.copy_change, regions=regions
        )
        or ()
        if region.covered * denominator >= numerator
    }
    # A review holds for every caller's SV at its place.
    asked = sorted(set(chain.from_iterable(sv.variant_ids for sv in svs)))
    own = await get_structural_variant_review_map(
        session, family_uuid=context.family_uuid, scope=context.scope, variant_ids=asked
    )
    others = await other_structural_variant_reviews(session, context=context, variant_ids=asked)
    classes = [(name, review_class_label(review.classification, review.tags)) for name, review in own.items()]
    classes += [(name, review.out.classification) for name, reviews in others.items() for review in reviews]
    classed = {name for name, label in classes if label in PATHOGENIC_CLASS_LABELS}
    return known | {sv.record.variant_key for sv in svs if sv.variant_ids & classed}


async def _judged_by_frequency(
    session: AsyncSession, context: FamilyMetadataContext, svs: Collection[SecondHitSv], use: SecondHitUse
) -> dict[int | None, tuple[str | None, int | None]]:
    """By key, why each of ``svs`` is too common for ``use`` (None when it is not), and how many
    other families have it, read of those the population frequency lets through."""
    rare = [sv.record for sv in svs if not use.too_frequent(sv.population_af)]
    families = (
        await _fetch_structural_recurrence_map(context, rare, await uncounted_carriers(session)) if rare else {}
    )
    judged: dict[int | None, tuple[str | None, int | None]] = {}
    for sv in svs:
        count = families[sv.record.variant_id].other_families if sv.record.variant_id in families else None
        reason = None
        if use.too_frequent(sv.population_af):
            reason = f"population frequency {sv.population_af:.1%}"
        elif count is not None and use.other_families is not None and count > use.other_families:
            reason = f"seen in {count} other families"
        judged[sv.record.variant_key] = (reason, count)
    exempt = await _known_or_classed(session, context, [sv for sv in svs if judged[sv.record.variant_key][0]])
    return {key: (None if key in exempt else reason, count) for key, (reason, count) in judged.items()}


async def read_second_hit_svs(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    use: SecondHitUse,
    carriers: Sequence[Person],
    genes: Collection[str] | None,
) -> dict[str, list[SecondHitSv]]:
    """The family's SVs in ``genes`` (None: in every gene), by the gene's symbol in capitals and in the
    order of their place, each with whether it counts as a second hit for ``use`` in the people
    ``carriers`` and, when not, why (see the module docstring). A gene without an SV is left out.

    Raises when the SVs cannot be read, ``SvGenesUnknown`` where the assembly holds no transcripts: a
    caller says so and never shows it as no second hit."""
    await ensure_family_sv_gene_index(session, context)
    stored = await read_gene_svs(session, family_uuid=context.family_uuid, genes=genes)
    pedigree = _family_pedigree(context)
    shown = context.sample_name_to_uuid.keys()
    other_analyses = context.scope.left_out.get("structural_variants", frozenset())
    rows = {hit.sv.record.variant_key: hit.sv for hit in chain.from_iterable(stored.values())}
    in_view = [_seen(sv, shown) for sv in rows.values() if sv.record.source not in other_analyses]
    one_row = _one_row_per_sv(
        [sv for sv in in_view if _carrying_calls(sv.record, shown)], set(chain.from_iterable(carriers))
    )

    rows_of: dict[int | None, set[int | None]] = defaultdict(set)
    for key, one in one_row.items():
        rows_of[one.record.variant_key].add(key)

    found: dict[str, list[SecondHitSv]] = {}
    for gene, hits in stored.items():
        overlaps: dict[int | None, list[SvGeneOverlapBase]] = {}
        for hit in hits:
            sv = one_row.get(hit.sv.record.variant_key)
            if sv is not None:
                overlaps.setdefault(sv.record.variant_key, []).append(hit.overlap)
        if overlaps:
            found[gene] = [
                replace(
                    _read_in_gene(one_row[key], in_gene, use=use, carriers=carriers, pedigree=pedigree),
                    rows=frozenset(rows_of[key]),
                )
                for key, in_gene in overlaps.items()
            ]
    passing = {sv.record.variant_key: sv for sv in chain.from_iterable(found.values()) if sv.not_counted is None}
    judged = await _judged_by_frequency(session, context, passing.values(), use)

    def by_frequency(sv: SecondHitSv) -> SecondHitSv:
        if sv.not_counted is not None:
            return sv
        reason, families = judged[sv.record.variant_key]
        return replace(sv, not_counted=reason, other_families=families)

    return {
        gene: sorted(
            map(by_frequency, svs),
            key=lambda sv: (sv.record.start, sv.record.end, sv.record.variant_id, sv.record.source),
        )
        for gene, svs in found.items()
    }


@dataclass(frozen=True, slots=True)
class SecondHitReading:
    """A family's SVs as a patient's second hits (``read_second_hit_svs``): ``svs`` by gene, empty and
    ``unavailable`` when they could not be read."""

    svs: Mapping[str, Sequence[SecondHitSv]]
    unavailable: bool = False


async def read_patient_second_hits(
    session: AsyncSession, context: FamilyMetadataContext, *, genes: Collection[str] | None
) -> SecondHitReading:
    """The SVs in ``genes`` (None: in every gene) as second hits of the family's affected people. When
    they cannot be read, the reading says so, and the page with it, rather than hold none."""
    try:
        return SecondHitReading(
            await read_second_hit_svs(session, context, use=PATIENT, carriers=context.people.affected, genes=genes)
        )
    except ClientGone:
        raise
    except Exception as exc:  # noqa: BLE001 - the page says that the SVs could not be read
        logger.warning("Second-hit SVs not read for family %s (%s)", context.family_uuid, describe_error(exc))
        return SecondHitReading({}, unavailable=True)


async def read_search_second_hits(
    session: AsyncSession, context: FamilyMetadataContext, filters: SmallVariantQueryFilters, *, ranked: bool
) -> SecondHitReading | None:
    """The SVs a small-variant search reads before it runs, once, in every gene: for its pairs, its
    ranking (``ranked``) and the filter "Also hit by an SV". None for any other search, whose page reads
    the genes of its own variants (``attach_sv_second_hits``)."""
    if ranked or filters.require_sv_second_hit or filters.inheritance in _PAIR_BASED_SMALL_INHERITANCE:
        return await read_patient_second_hits(session, context, genes=None)
    return None


def resolve_sv_hit_genes(
    filters: SmallVariantQueryFilters, second_hits: SecondHitReading | None
) -> SvSecondHitFilterOut | None:
    """Put the genes that the small-variant filter "Also hit by an SV" keeps in ``filters``: those with an
    SV that counts as a patient's second hit. Returns how many SVs count, and how many that damage a
    gene in an affected person were left out for their quality or frequency; None without the filter.

    Refuses the search (503) when the SVs cannot be read, rather than answer that no variant matches."""
    filters.sv_hit_genes = []
    if not filters.require_sv_second_hit:
        return None
    if second_hits is None or second_hits.unavailable:
        raise HTTPException(
            status_code=503,
            detail='The structural variants of this family could not be read, so "Also hit by an SV" has no answer.',
        )
    found = second_hits.svs
    filters.sv_hit_genes = sorted(gene for gene, svs in found.items() if any(sv.not_counted is None for sv in svs))
    damaging = [sv for sv in chain.from_iterable(found.values()) if sv.damages_gene]
    counted = {sv.record.variant_key for sv in damaging if sv.not_counted is None}
    return SvSecondHitFilterOut(
        svs=len(counted), left_out=len({sv.record.variant_key for sv in damaging} - counted)
    )
