"""Which small variants can be a second hit in a gene: the cut-offs of the small-variant page's *Compound
het* preset, one definition for every place that asks. An SV that can be one is
``sv_second_hit_partners``' to say."""

from __future__ import annotations

from collections.abc import Collection

from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import PERSON_SAMPLE_FILTER_SCOPE, SmallVariantQueryFilters


def second_hit_small_variant_filters(
    context: FamilyMetadataContext, genes: Collection[str]
) -> SmallVariantQueryFilters:
    """The *Compound het* preset (``smallVariantPresets.ts``, which
    ``test_second_hit_small_variants.py`` holds these cut-offs to) on ``genes``, without its
    inheritance mode: the variants that may be half of a pair, whatever the other half is."""
    affected = context.people.affected
    others = (person for person in context.people.people if person not in affected)
    return SmallVariantQueryFilters(
        page=1,
        page_size=1,
        gene=", ".join(sorted(genes)),
        impact=["HIGH", "MODERATE"],
        canonical_only=True,
        max_gnomad_af=0.02,
        max_gnomad_popmax_af=0.02,
        max_callset_families=1,
        clinvar_pathogenic_override=True,
        keep_spliceai=0.2,
        # Every affected person carries it, at GQ 15, DP 6, AF 0.18 and 3 ALT reads: homozygous too, as a
        # variant called on the only copy a deletion leaves. Nobody else has two copies.
        sample_filters=[
            *(f"{person[0]}:het|hom:15:6:0.18:3:{PERSON_SAMPLE_FILTER_SCOPE}" for person in affected),
            *(f"{sample}:ref|het" for person in others for sample in person),
        ],
    )
