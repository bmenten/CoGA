"""The PGT pipeline's own kinship of a pair of samples (KING), beside CoGA's in the Sample QC.

The pipeline runs KING on the callset it made; CoGA estimates the kinship on a sample of sites of
the callset it stored (``sample_integrity_qc.classify_relatedness``). They read much the same
genotypes, so both can be wrong together, but two that place a pair in another degree say that one
of the callsets, its sites or a sample's name differs. The pipeline's value is shown with that note
and judged by no check: the pair's verdict stays CoGA's (the owner's decision of 2026-12-22).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from .sample_integrity_qc import PipelineKinship, RelatednessCheck, kinship_degree


def stored_pipeline_kinship(family_metadata: Mapping[str, Any], analyses: Collection[str]) -> list[dict[str, Any]]:
    """The pairs of the pipeline's kinship table (``families.metadata.pipeline_qc``), when the
    package of one of ``analyses`` recorded it."""
    recorded = family_metadata.get("pipeline_qc")
    return recorded["kinship"] if recorded and recorded["analysis"] in analyses else []


def add_pipeline_kinship(checks: Iterable[RelatednessCheck], pairs: Iterable[Mapping[str, Any]]) -> None:
    """Gives each check the pipeline's estimate of its pair, whichever of the two it names first."""
    by_pair = {frozenset((pair["sample_a"], pair["sample_b"])): pair for pair in pairs}
    for check in checks:
        pair = by_pair.get(frozenset((check.sample_a, check.sample_b)))
        if pair is None:
            continue
        degree = kinship_degree(pair["kinship"])
        own = kinship_degree(check.kinship)
        check.pipeline_kinship = PipelineKinship(
            kinship=pair["kinship"],
            ibs0_rate=pair.get("ibs0"),
            sites=pair.get("n_snp"),
            degree=degree,
            note=(
                None
                # CoGA read too few sites to place the pair: there is nothing to compare.
                if check.inferred_relationship == "indeterminate" or own == degree
                else f"The PGT pipeline's KING reads this pair as {degree} (kinship {pair['kinship']:.3f}), "
                f"CoGA as {own} (kinship {check.kinship:.3f}): check the samples' names and the callset "
                "each was read from."
            ),
        )
