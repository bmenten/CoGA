"""The variants of the signed analyses in genes linked to a disease since their sign-out (the
owner's decisions of 2026-12-22): a read-only list per project, beside the two of ClinVar
(``clinvar_reanalysis``, ``clinvar_new_pathogenic``).

A gene is newly linked for an analysis when CoGA's Mendeliome (every gene Monarch links to a
Mendelian disease, ``panel_panelapp_mendeliome``) holds it now and did not at the sign-out,
whatever panel the analysis was signed with. An analysis signed before the first Mendeliome is
compared with that one.

In those genes each analysis is searched by the family search itself, with the cut-offs of the
*Phenotype priority* preset (``_preset_filters``), in the pedigree as it is now. A variant is a
candidate when it also fits a mode of inheritance its gene is curated with
(``_VARIANT_MODES``), as the family's ranking reads the modes (``_segregation_modes_by_variant``):
one copy no unaffected member carries for a dominant gene, both copies or a compound-het pair for
a recessive one. A gene without a curated mode is met by either. One an unaffected member carries
too (dominant with incomplete penetrance) is no candidate, and neither is one whose effect lies in
another gene that overlaps the new one (``_effects_in``).

A variant the analysis reported, or whose review classifies or tags it or its pair (*Excluded*
too), is off the list: that is how a candidate is dismissed. It still counts as the partner of a
pair.

A NIPT and a PGT analysis answer another question, and are not searched; neither is a family
without an affected member. The search costs a few reads per analysis, so the list is served
``ANALYSES_AT_ONCE`` analyses at a time. Nothing of an analysis changes and no mail goes out.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    GeneDiseaseLinksOut,
    MendeliomeVersionOut,
    NewGeneCandidateOut,
    NewGeneCandidatesOut,
    NewGeneOut,
    SignedVariantCarrierOut,
)
from ..schemas.genes import InheritanceMode
from .access_control import CurrentUser
from .analysis_reviews import read_scoped_reviews
from .clickhouse_family_annotations import _filter_transcript_matches, _matched_annotation_hashes
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_variant_queries import _segregation_modes_by_variant
from .clickhouse_variant_records import (
    SmallVariantRecord,
    _annotation_effect,
    _annotation_gene,
    _annotation_gene_id,
    _annotation_text,
)
from .clickhouse_variant_rows import _annotation_payload_hash
from .clinvar_coga import clinvar_coga_read
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, analysis_type_of, family_analysis_types
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_purpose import uncounted_families
from .family_variant_filters import PERSON_SAMPLE_FILTER_SCOPE, SmallVariantQueryFilters
from .gene_metadata_service import list_gene_disease_links
from .genotypes import genotype_has_alt
from .panel_panelapp_mendeliome import MENDELIOME_SOURCE
from .signed_analyses import SignedAnalysis, latest_signed_analyses, require_visible_project
from .variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_HOM_RECESSIVE,
    MODE_X_LINKED,
)
from .variant_query_common import _select_primary_annotation

# The signed analyses one request searches.
ANALYSES_AT_ONCE = 20
_NOT_RARE_DISEASE = frozenset({*PREGNANCY_ANALYSIS_TYPES, "pgt"})

_ONE_COPY = frozenset({MODE_DE_NOVO, MODE_DOMINANT})
_BOTH_COPIES = frozenset({MODE_HOM_RECESSIVE, MODE_COMPOUND_HET})
_ANY_MODE = _ONE_COPY | _BOTH_COPIES | {MODE_X_LINKED}
# The modes a variant fits in its family that a gene's curated mode of inheritance is met by.
_VARIANT_MODES: Final[Mapping[InheritanceMode, frozenset[str]]] = {
    "AD": _ONE_COPY,
    "AR": _BOTH_COPIES,
    "SD": _ONE_COPY | _BOTH_COPIES,
    "XLD": _ANY_MODE,
    "XLR": _ANY_MODE,
    "XL": _ANY_MODE,
    "MT": _ONE_COPY,
    "YL": _ONE_COPY,
}


@dataclass(frozen=True, slots=True)
class _Mendeliome:
    """A version of the Mendeliome: each gene's symbol by the name the panel holds it under, its
    Ensembl gene ID or the symbol itself."""

    version: int
    release: str | None
    created_at: datetime
    genes: Mapping[str, str]

    def added_since(self, earlier: _Mendeliome) -> dict[str, str]:
        """The genes this version holds and ``earlier`` did not, under either name."""
        known = {name.upper() for name in (*earlier.genes, *earlier.genes.values())}
        return {
            name: symbol for name, symbol in self.genes.items() if known.isdisjoint((name.upper(), symbol.upper()))
        }


async def _mendeliomes(session: AsyncSession) -> list[_Mendeliome]:
    """The Mendeliome's versions, oldest first; none before one is built."""
    rows = (
        await session.execute(
            text(
                """
                SELECT v.version, v.external_version, v.created_at, v.genes, v.gene_symbols
                FROM gene_panel_versions v
                JOIN gene_panels p ON p.id = v.panel_id
                WHERE p.source = :source
                ORDER BY v.version
                """
            ),
            {"source": MENDELIOME_SOURCE},
        )
    ).mappings().all()
    return [
        _Mendeliome(
            version=row["version"],
            release=row["external_version"],
            created_at=row["created_at"],
            genes={name: row["gene_symbols"].get(name, name) for name in row["genes"]},
        )
        for row in rows
    ]


def _mendeliome_at(versions: Sequence[_Mendeliome], moment: datetime) -> _Mendeliome:
    """The version current at ``moment``, else the first."""
    return next((version for version in reversed(versions) if version.created_at <= moment), versions[0])


def _rare_disease(signed: SignedAnalysis) -> bool:
    types = {analysis_type_of(signed.analysis)} if signed.analysis else family_analysis_types(signed.family_metadata)
    return _NOT_RARE_DISEASE.isdisjoint(types)


def _preset_filters(context: FamilyMetadataContext, genes: Collection[str]) -> SmallVariantQueryFilters:
    """The *Phenotype priority* preset of the small-variant page (``smallVariantPresets.ts``, which
    ``test_new_gene_candidates.py`` holds these cut-offs to) on ``genes``."""
    return SmallVariantQueryFilters(
        page=1,
        page_size=1,
        gene=", ".join(sorted(genes)),
        impact=["HIGH", "MODERATE"],
        max_gnomad_exomes_af=0.01,
        max_gnomad_genomes_af=0.01,
        max_gnomad_popmax_af=0.01,
        max_gnomad_hom_count=10,
        max_gnomad_hemi_count=10,
        exclude_clinvar=["Benign", "Likely benign"],
        max_callset_families=1,
        clinvar_pathogenic_override=True,
        keep_spliceai=0.2,
        # Every affected person carries the variant, at GQ 20, DP 10, AF 0.2 and 4 ALT reads.
        sample_filters=[
            f"{person[0]}:het|hom:20:10:0.2:4:{PERSON_SAMPLE_FILTER_SCOPE}" for person in context.people.affected
        ],
    )


async def _reviewed_variants(session: AsyncSession, signed: SignedAnalysis) -> set[str]:
    """The variants the analysis reported, and those whose review it reads holds a class or a tag,
    of the variant or of its pair."""
    marks = ("classification", "tags", "compound_het_classification", "compound_het_tags")
    reviews = await read_scoped_reviews(
        session,
        table="small_variant_reviews",
        columns=", ".join(("variant_id", *marks)),
        family_uuid=signed.family_uuid,
        scope=signed.scope,
    )
    return {entry.variant_id for entry in signed.reported_variants} | {
        review["variant_id"] for review in reviews if any(review[mark] for mark in marks)
    }


def _effects_in(
    record: SmallVariantRecord, matched: Collection[int] | None, genes: Mapping[str, NewGeneOut]
) -> dict[str, dict[str, Any]]:
    """By its symbol, each of ``genes`` on a transcript of which the search's filters hold
    (``matched``, their hashes), with the transcript shown for it. A variant the ClinVar override
    alone keeps meets the filters on none, and is shown on every gene it is annotated with."""
    meeting = [entry for entry in record.annotations if _annotation_payload_hash(entry) in (matched or ())]
    transcripts: dict[str, list[dict[str, Any]]] = {}
    for annotation in meeting or record.annotations:
        for name in (_annotation_gene_id(annotation), _annotation_gene(annotation)):
            if name and (gene := genes.get(name.upper())):
                transcripts.setdefault(gene.symbol, []).append(annotation)
                break
    return {symbol: _select_primary_annotation(entries) for symbol, entries in sorted(transcripts.items())}


async def _candidates(
    session: AsyncSession, user: CurrentUser, project: str, signed: SignedAnalysis, genes: Mapping[str, NewGeneOut]
) -> list[NewGeneCandidateOut]:
    """The analysis's candidates in ``genes``, its newly linked ones, each by its Ensembl gene ID
    and its symbol (in capitals)."""
    context = await build_family_metadata_context(
        session,
        family_identifier=signed.family_identifier,
        user=user,
        project_id=project,
        analysis=signed.analysis,
    )
    if not context.people.affected or not context.assembly_name:
        return []
    filters = _preset_filters(context, genes)
    filters.clinvar_coga_release = (await clinvar_coga_read(session, context.assembly_name)).release
    filters.uncounted_families = await uncounted_families(session)
    records = await _fetch_small_variant_rows(context, filters, segregation_flags=True)
    modes = _segregation_modes_by_variant(records, context=context)
    reviewed = await _reviewed_variants(session, signed)
    affected = set(context.people.affected_samples)
    matches = await _filter_transcript_matches(context, filters, records)
    candidates: list[NewGeneCandidateOut] = []
    for record in records:
        if record.variant_id in reviewed:
            continue
        effects = _effects_in(record, _matched_annotation_hashes(matches, record), genes)
        for symbol, annotation in effects.items():
            curated = genes[symbol.upper()].inheritance
            fits = _ANY_MODE if not curated else frozenset().union(*(_VARIANT_MODES[mode] for mode in curated))
            fitting = [mode for mode in modes[record.variant_id] if mode in fits]
            if not fitting:
                continue
            candidates.append(
                NewGeneCandidateOut(
                    family_id=signed.family_identifier,
                    analysis=signed.analysis,
                    version=signed.version,
                    signed_out_at=signed.signed_out_at,
                    report_code=signed.report_code,
                    gene=symbol,
                    variant_id=record.variant_id,
                    consequence=_annotation_effect(annotation),
                    hgvsc=_annotation_text(annotation, "hgvsc"),
                    hgvsp=_annotation_text(annotation, "hgvsp"),
                    inheritance=fitting,
                    carriers=[
                        SignedVariantCarrierOut(sample_id=call.sample, genotype=call.gt)
                        for call in record.calls
                        if call.sample in affected and genotype_has_alt(call.gt)
                    ],
                )
            )
    return candidates


def _new_gene(links: GeneDiseaseLinksOut) -> NewGeneOut:
    return NewGeneOut(
        symbol=links.symbol,
        diseases=[disease.disease_label for disease in links.monarch],
        inheritance=[entry.mode for entry in links.inheritance],
    )


async def new_gene_candidates(
    session: AsyncSession, *, project_id: str, user: CurrentUser, offset: int
) -> NewGeneCandidatesOut:
    """The candidates of the project's signed rare-disease analyses from the ``offset``-th on,
    ``ANALYSES_AT_ONCE`` of them, in order of family; 404 for a project outside the caller's, as
    for an unknown one."""
    project = await require_visible_project(session, project_id, user)
    versions = await _mendeliomes(session)
    if not versions:
        return NewGeneCandidatesOut(project_id=project, mendeliome=None, analyses=0, next=None, genes=[], items=[])
    current = versions[-1]
    added = {version.version: current.added_since(version) for version in versions}
    # An analysis signed with the current Mendeliome's genes has none to search.
    analyses = sorted(
        (
            (signed, genes)
            for signed in await latest_signed_analyses(session, project)
            if _rare_disease(signed) and (genes := added[_mendeliome_at(versions, signed.signed_out_at).version])
        ),
        key=lambda entry: (entry[0].family_identifier, entry[0].analysis or ""),
    )
    page = analyses[offset : offset + ANALYSES_AT_ONCE]
    links = await list_gene_disease_links(
        session, symbols=sorted({symbol for _, genes in page for symbol in genes.values()})
    )
    linked = {entry.symbol.upper(): _new_gene(entry) for entry in links}
    items = [
        candidate
        for signed, genes in page
        for candidate in await _candidates(
            session,
            user,
            project,
            signed,
            {key.upper(): linked[symbol.upper()] for name, symbol in genes.items() for key in (name, symbol)},
        )
    ]
    listed = {item.gene for item in items}
    following = offset + len(page)
    return NewGeneCandidatesOut(
        project_id=project,
        mendeliome=MendeliomeVersionOut(
            version=current.version, monarch_release=current.release, created_at=current.created_at
        ),
        analyses=len(analyses),
        next=following if following < len(analyses) else None,
        genes=[gene for gene in linked.values() if gene.symbol in listed],
        items=items,
    )
