"""The second hits among the reported variants of a signed record (``second_hits``, REQ-DIAG-003): two
reported variants, one of them an SV, that hit the two copies of one gene, or may.

The pairs are those the SV page and the small-variants page show (``sv_second_hit_pairs.read_sv_pairs``), of
the analysis signed out. Each holds the two variants, the gene, the phase and what the phase rests on; the
section holds the cut-offs both passed, so a reported variant that did not pass them is in no pair. Without a
reported SV beside another reported variant, or without an affected member, nothing is read.

One thing is read otherwise than on the pages. There, an SV that is too common counts when any review the
reader may open puts it in class 4 or 5. A record reads no other review than those of the analysis signed out
(``report_signout_service``), so only these let such an SV count.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.signed_record_second_hits import (
    SnapshotSecondHitCutOffs,
    SnapshotSecondHitPair,
    SnapshotSecondHits,
    SnapshotSecondHitSmallCutOffs,
    SnapshotSecondHitSvCutOffs,
    SnapshotSecondHitVariant,
)
from .clickhouse_variant_records import SmallVariantSvPair, _annotation_text
from .compound_het_phase import PHASE_TRANS
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import parse_small_variant_sample_filter
from .second_hit_small_variants import second_hit_small_variant_filters
from .signed_record_variants import small_variant_name, structural_variant_name
from .sv_second_hit_pairs import SvPair, SvPairs, read_sv_pairs
from .sv_second_hit_partners import MIN_SUPPORTING_READS, PATIENT, SecondHitSv
from .variant_query_common import _select_primary_annotation


def _cut_offs(context: FamilyMetadataContext) -> SnapshotSecondHitCutOffs:
    """The cut-offs of the reading, taken from its own filters. Validated: a limit the filters no longer
    set is refused, not frozen as none."""
    filters = second_hit_small_variant_filters(context, ())
    # The affected people come first, each with the same cut-offs.
    in_affected, *_ = filter(None, map(parse_small_variant_sample_filter, filters.sample_filters))
    return SnapshotSecondHitCutOffs(
        small_variants=SnapshotSecondHitSmallCutOffs.model_validate(
            {
                "impacts": filters.impact,
                "canonical_transcript_only": filters.canonical_only,
                "min_spliceai": filters.keep_spliceai,
                "max_gnomad_af": filters.max_gnomad_af,
                "max_gnomad_popmax_af": filters.max_gnomad_popmax_af,
                "max_other_families": filters.max_callset_families,
                "clinvar_pathogenic_passes": filters.clinvar_pathogenic_override,
                "min_genotype_quality": in_affected.minimum_genotype_quality,
                "min_depth": in_affected.minimum_depth,
                "min_allele_fraction": in_affected.minimum_allele_frequency,
                "min_alt_reads": in_affected.minimum_alt_depth,
            }
        ),
        structural_variants=SnapshotSecondHitSvCutOffs.model_validate(
            {
                "population_af_below": PATIENT.population_af,
                "max_other_families": PATIENT.other_families,
                "min_supporting_reads": MIN_SUPPORTING_READS,
            }
        ),
    )


def _small(pair: SmallVariantSvPair) -> SnapshotSecondHitVariant:
    record = pair.record
    annotation = _select_primary_annotation(record.annotations)
    hgvsc, hgvsp = (_annotation_text(annotation, key) for key in ("hgvsc", "hgvsp"))
    return SnapshotSecondHitVariant(
        kind="small_variant",
        variant_id=record.variant_id,
        name=small_variant_name(record.variant_id, pair.gene, hgvsc, hgvsp),
    )


def _structural(sv: SecondHitSv, reported: Collection[str]) -> Iterator[SnapshotSecondHitVariant]:
    """The SV under each ID it is reported by, at the place of that ID: one, or one per file its caller gave
    it in."""
    record = sv.record
    places = {call.variant_id: (call.start, call.end) for call in record.relative_calls}
    places[record.variant_id] = (record.start, record.end)
    for variant_id in sorted(places.keys() & set(reported)):
        start, end = sorted(places[variant_id])
        yield SnapshotSecondHitVariant(
            kind="structural_variant",
            variant_id=variant_id,
            name=structural_variant_name(record.sv_type, record.chr, start, end, record.gene_symbols),
        )


def _frozen(
    sv: SecondHitSv,
    pair: SmallVariantSvPair | SvPair,
    variant: SnapshotSecondHitVariant,
    partner: SnapshotSecondHitVariant,
) -> SnapshotSecondHitPair:
    # Validated: a pair with any other phase than the record names is refused, not frozen.
    return SnapshotSecondHitPair.model_validate(
        {
            "gene": sv.overlap.gene,
            "variant": variant,
            "partner": partner,
            "phase": pair.phase,
            "phase_evidence": pair.phase_evidence,
        }
    )


def _reported_pairs(pairs: SvPairs, structural_ids: Collection[str]) -> Iterator[SnapshotSecondHitPair]:
    for pair in pairs.small:
        for variant in _structural(pair.sv, structural_ids):
            yield _frozen(pair.sv, pair, variant, _small(pair))
    for sv_pair in pairs.structural:
        first, second = sv_pair.svs
        for variant in _structural(first, structural_ids):
            for partner in _structural(second, structural_ids):
                yield _frozen(first, sv_pair, variant, partner)


async def second_hits(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    reported_ids: Collection[str],
    structural_ids: Collection[str],
) -> SnapshotSecondHits:
    """The pairs among the reported small variants ``reported_ids`` and SVs ``structural_ids``, by gene and
    ID. Two callers' SVs at one place are one reported SV: of their pairs, one in trans is kept."""
    if not context.people.affected or not structural_ids or len(reported_ids) + len(structural_ids) < 2:
        return SnapshotSecondHits(cut_offs=None, pairs=[])
    read = await read_sv_pairs(session, context, genes=None, small_variant_ids=reported_ids)
    found: dict[tuple[str, str, str], SnapshotSecondHitPair] = {}
    for pair in sorted(
        _reported_pairs(read, structural_ids), key=lambda pair: (pair.phase != PHASE_TRANS, pair.phase_evidence or "")
    ):
        found.setdefault((pair.gene, pair.variant.variant_id, pair.partner.variant_id), pair)
    return SnapshotSecondHits(cut_offs=_cut_offs(context), pairs=[found[key] for key in sorted(found)])
