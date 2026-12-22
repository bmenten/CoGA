"""The phenotype score of a gene in a family, its candidate limit, and the HPO terms the family's
phenotype is read from."""

from __future__ import annotations

from typing import Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyGenePhenotypeScoreOut, PhenotypeTermRefOut
from .family_metadata_context import FamilyMetadataContext
from .hpo_service import list_family_hpo_annotations
from .monarch_phenotype_score import score_genes_for_hpo


# Upper bound on variants pulled into a single prioritization pass. The Exomiser-style
# preset applies strict frequency/impact filters first, so the candidate set is normally
# far smaller than this; when it is exceeded the ranking covers only this many (the
# highest-priority variant could lie outside the window), so the response flags
# `ranking_truncated` to prompt the user to narrow their filters. A ranked compound-het,
# recessive or carrier-screening search pairs within this window, the largest the unranked
# search reads (_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS), and flags `candidates_capped` too.
_PRIORITIZE_CANDIDATE_LIMIT = 5000


async def _affected_present_hpo(
    session: AsyncSession, context: FamilyMetadataContext
) -> tuple[list[str], dict[str, str]]:
    """Present HPO terms for affected individuals (all members if none flagged)."""
    affected_uuids = [
        context.sample_name_to_uuid[name]
        for name in context.people.affected_samples
        if name in context.sample_name_to_uuid
    ]
    clauses = ["family_id = CAST(:family_uuid AS uuid)", "ih.status = 'present'"]
    params: dict[str, Any] = {"family_uuid": context.family_uuid}
    if affected_uuids:
        clauses.append("ih.sample_id::text = ANY(:affected_uuids)")
        params["affected_uuids"] = affected_uuids
    rows = await session.execute(
        text(
            f"""
            SELECT DISTINCT ih.hpo_id AS hpo_id, t.label AS label
            FROM individual_hpo ih
            LEFT JOIN hpo_term t ON t.hpo_id = ih.hpo_id
            WHERE {' AND '.join(clauses)}
            """
        ),
        params,
    )
    terms: list[str] = []
    labels: dict[str, str] = {}
    for row in rows.mappings().all():
        terms.append(row["hpo_id"])
        if row["label"]:
            labels[row["hpo_id"]] = row["label"]
    return terms, labels


async def phenotype_match_terms(
    session: AsyncSession, context: FamilyMetadataContext, *, sample_id: str | None = None
) -> list[str]:
    """The present HPO terms the family's phenotype match is asked on (``GET /phenotype-match``),
    sorted: the terms the ranking reads (``_affected_present_hpo``), so the candidate genes answer
    the phenotype the ranking scores and an unaffected relative's own findings are not sent to the
    matching service. With ``sample_id``, that member's present terms alone.
    """
    if not sample_id:
        terms, _labels = await _affected_present_hpo(session, context)
        return sorted(set(terms))
    annotations = await list_family_hpo_annotations(
        session, family_uuid=context.family_uuid, sample_id=sample_id
    )
    return sorted({row["hpo_id"] for row in annotations if row["status"] == "present"})


async def family_gene_phenotype_score(
    session: AsyncSession, context: FamilyMetadataContext, *, symbol: str
) -> FamilyGenePhenotypeScoreOut:
    """The phenotype score the ranking gives ``symbol`` in this family (``_rank_small_variants``):
    the gene's Monarch phenotypes against the affected members' present HPO terms, with the
    patient terms it matched best.

    The ACMG dialog reads it for PP4 and for the phenotype part of the de novo criteria (PS2,
    PM6) of a variant no ranking scored. The score is None when the family has no present HPO
    terms or the gene no Monarch phenotypes: not assessed, never a score of 0.
    """
    gene = symbol.strip()
    patient_terms, term_labels = await _affected_present_hpo(session, context)
    unscored = FamilyGenePhenotypeScoreOut(symbol=gene, hpo_count=len(patient_terms))
    if not patient_terms or not gene:
        return unscored
    scored = (
        await score_genes_for_hpo(session, gene_symbols=[gene], patient_hpo_ids=patient_terms)
    ).get(gene.upper())
    if scored is None:
        return unscored
    return FamilyGenePhenotypeScoreOut(
        symbol=gene,
        score=round(scored.score, 4),
        hpo_count=len(patient_terms),
        matched=[
            PhenotypeTermRefOut(hpo_id=match["hpo_id"], label=term_labels.get(match["hpo_id"]))
            for match in scored.matched
        ],
    )
