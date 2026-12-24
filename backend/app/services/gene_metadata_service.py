from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from typing import Any, Literal, cast

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid, uuid_list_bindparam, uuid_values
from ..schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneAssemblyLocationOut,
    GeneDiseaseLinksOut,
    GeneDiseaseMonarchOut,
    GeneDiseaseOmimOut,
    GeneDosageSensitivityOut,
    GeneHomologOut,
    GeneInfoSourceStatusOut,
    GeneInheritanceOut,
    GeneMonarchAssociationOut,
    GenePanelMembershipOut,
    GeneProfileOut,
    GeneSearchResultOut,
    GeneSourceReleaseOut,
    GeneTranscriptOut,
    PhenotypeTermRefOut,
)
from ..schemas.genes import InheritanceMode
from .ensembl_gene_ids import ensembl_gene_id
from .gene_lookup_sql import gene_name_match_sql
from .gene_info_jobs_pg import _assembly_priority, _get_human_context
from .gene_names import (
    NAMES_NOT_LOADED,
    NamedGene,
    ReadGeneName,
    gene_names_starting_with,
    opened_gene_note,
    read_gene_names,
)
from .metadata_service import get_accessible_family_mapping
from .access_control import CurrentUser, RecordNotVisible, user_can_access_metadata_projects
from .monarch_ingest import (
    family_observed_phenotype_closure,
    list_monarch_gene_disease,
    summarize_disease_phenotypes,
)
from .stored_values import dict_or_empty, unique_strings


from .gene_external_links import (
    _build_external_links,
    _gene_locus,
    _pick_primary_gene_doc,
    _transcript_count_from_docs,
    _transcript_id_from_doc,
    _transcript_refseq_accessions,
    _transcript_relevance_flags,
    clingen_gene_url,
)



async def _lookup_gene_documents(
    session: AsyncSession,
    *,
    names: list[str],
    assembly_ids: list[str],
) -> list[dict[str, Any]]:
    """The rows of the gene reference held under one of ``names``, in any capitals."""
    candidates = [name.lower() for name in names]
    if not candidates or not assembly_ids:
        return []
    name_match = gene_name_match_sql(alias="g", names="CAST(:candidates AS text[])")
    result = await session.execute(
        text(
            f"""
            SELECT
                g.id::text AS id,
                g.assembly_id::text AS assembly_id,
                g.gene_id,
                g.hgnc_symbol,
                g.chr,
                g.start,
                g."end" AS end,
                g.exons,
                g.strand,
                g.biotype,
                g.description,
                g.source,
                g.extra
            FROM genes g
            WHERE g.assembly_id IN :assembly_ids
              AND (
                {name_match}
                OR lower(COALESCE(g.extra->>'transcript_id', '')) = ANY(CAST(:candidates AS text[]))
              )
            """
        ).bindparams(uuid_list_bindparam("assembly_ids")),
        {"assembly_ids": uuid_values(assembly_ids), "candidates": candidates},
    )
    return [dict(row) for row in result.mappings().all()]


# How many genes the suggestions of one query name at most.
_MAX_SUGGESTIONS = 20
_SUGGESTED_LOCI_SQL = """
    SELECT
        g.hgnc_symbol,
        g.gene_id,
        g.chr,
        g.start,
        g."end" AS end,
        g.exons,
        g.extra,
        g.assembly_id::text AS assembly_id
    FROM genes g
    WHERE g.assembly_id IN :assembly_ids
      AND {matches}
    ORDER BY g.hgnc_symbol, g.start, g."end"
    LIMIT 1200
"""


async def _suggested_loci(
    session: AsyncSession, assembly_ids: list[str], matches: str, params: dict[str, Any]
) -> list[dict[str, Any]]:
    statement = text(_SUGGESTED_LOCI_SQL.format(matches=matches)).bindparams(uuid_list_bindparam("assembly_ids"))
    rows = await session.execute(statement, {"assembly_ids": uuid_values(assembly_ids), **params})
    return [dict(row) for row in rows.mappings().all()]


def _suggestion(
    symbol: str, docs: list[dict[str, Any]], *, name: str | None = None, kind: Literal["former", "alias"] | None = None
) -> GeneSearchResultOut:
    primary = _pick_primary_gene_doc(docs)
    return GeneSearchResultOut(
        symbol=symbol,
        gene_id=str(primary.get("gene_id")),
        chr=str(primary.get("chr")),
        start=int(primary.get("start", 0)),
        end=int(primary.get("end", 0)),
        transcript_count=_transcript_count_from_docs(docs),
        assembly_count=len({doc["assembly_id"] for doc in docs}),
        matched_name=name,
        matched_kind=kind,
    )


async def _named_loci(
    session: AsyncSession, assembly_ids: list[str], genes: list[NamedGene]
) -> dict[str, list[dict[str, Any]]]:
    """The gene reference's rows of each of ``genes``, by its symbol, under any name it is held by."""
    if not genes:
        return {}
    docs = await _suggested_loci(
        session,
        assembly_ids,
        "(upper(g.hgnc_symbol) = ANY(CAST(:names AS text[])) "
        "OR (g.extra ->> 'ensembl_gene_id') = ANY(CAST(:names AS text[])))",
        {"names": unique_strings(name.upper() for gene in genes for name in gene.search_names)},
    )
    held = {
        gene.symbol: [
            doc
            for doc in docs
            if not {name.upper() for name in gene.search_names}.isdisjoint(
                (str(doc["hgnc_symbol"]).upper(), dict_or_empty(doc["extra"]).get("ensembl_gene_id"))
            )
        ]
        for gene in genes
    }
    return {symbol: rows for symbol, rows in held.items() if rows}


async def search_genes(
    session: AsyncSession,
    *,
    query: str,
) -> list[GeneSearchResultOut]:
    """The genes a loaded assembly places whose present symbol, former symbol or alias starts with
    ``query``: one named exactly so first, then those found by their symbol. A gene found by another
    name says which (``gene_names``), and is listed by its present symbol also where the gene
    reference holds a former one."""
    term = query.strip().upper()
    if len(term) < 2:
        return []
    assembly_ids = [assembly["id"] for assembly in (await _get_human_context(session)).assemblies]
    by_symbol: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in await _suggested_loci(
        session, assembly_ids, "upper(g.hgnc_symbol) LIKE :prefix", {"prefix": f"{term}%"}
    ):
        by_symbol[str(doc["hgnc_symbol"])].append(doc)
    suggestions = {symbol.upper(): _suggestion(symbol, docs) for symbol, docs in sorted(by_symbol.items())}

    names = await gene_names_starting_with(session, term, limit=_MAX_SUGGESTIONS)
    loci = await _named_loci(session, assembly_ids, [gene for _, gene in names])
    for name, gene in names:
        docs = loci.get(gene.symbol)
        if not docs or (gene.symbol.upper() in suggestions and (gene.kind == "current" or name != term)):
            continue
        for doc in docs:
            suggestions.pop(str(doc["hgnc_symbol"]).upper(), None)
        suggestions[gene.symbol.upper()] = (
            _suggestion(gene.symbol, docs)
            if gene.kind == "current"
            else _suggestion(gene.symbol, docs, name=name, kind=gene.kind)
        )

    def order(found: GeneSearchResultOut) -> tuple[bool, bool, str]:
        return term not in (found.symbol.upper(), found.matched_name), found.matched_name is not None, found.symbol

    return sorted(suggestions.values(), key=order)[:_MAX_SUGGESTIONS]


# How many genes one disease-link lookup may ask for: a result page shows at most 100 cards.
MAX_DISEASE_LINK_SYMBOLS = 200

_OMIM_ID_PATTERN = re.compile(r"\d{5,}")


def _omim_disease_entries(value: Any) -> list[GeneDiseaseOmimOut]:
    """The OMIM diseases the gene reference holds, each with a label, in their stored order.

    The link is built from the OMIM number, as the Monarch link is from the MONDO id.
    """
    if not isinstance(value, list):
        return []
    entries: list[GeneDiseaseOmimOut] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "").strip()
        if not label:
            continue
        omim_id = str(entry.get("omim_id") or "").strip() or None
        href = (
            f"https://www.omim.org/entry/{omim_id}"
            if omim_id is not None and _OMIM_ID_PATTERN.fullmatch(omim_id)
            else None
        )
        entries.append(GeneDiseaseOmimOut(label=label, omim_id=omim_id, href=href))
    return entries


# The modes a card names, in the order it names them, with their words.
_INHERITANCE_LABELS: dict[InheritanceMode, str] = {
    "AD": "Autosomal dominant",
    "AR": "Autosomal recessive",
    "SD": "Semidominant",
    "XLD": "X-linked dominant",
    "XLR": "X-linked recessive",
    "XL": "X-linked",
    "MT": "Mitochondrial",
    "YL": "Y-linked",
}

# A gene–disease relationship counts for its mode only at one of these classifications,
# strongest first: a Limited, Disputed, Refuted or animal-model-only relationship, or one
# without a classification, does not.
_COUNTED_CLASSIFICATIONS = ("definitive", "strong", "moderate", "supportive")


def _inheritance_mode(value: Any) -> InheritanceMode | None:
    """The mode a curation's inheritance names: ClinGen writes AD/AR/XL/SD/MT, GenCC words
    ("Autosomal recessive", "X-linked"). An unknown, undetermined or other mode is none."""
    words = " ".join(str(value or "").lower().replace("_", " ").replace("-", " ").split())
    code = words.upper()
    if code in _INHERITANCE_LABELS:
        return cast(InheritanceMode, code)
    if "semidominant" in words or "semi dominant" in words:
        return "SD"
    for phrase, mode in (
        ("autosomal dominant", "AD"),
        ("autosomal recessive", "AR"),
        ("x linked dominant", "XLD"),
        ("x linked recessive", "XLR"),
        ("x linked", "XL"),
        ("mitochondrial", "MT"),
        ("y linked", "YL"),
    ):
        if phrase in words:
            return cast(InheritanceMode, mode)
    return None


def _mode_curations(gencc: Any, clingen_validity: Any) -> Iterator[tuple[InheritanceMode, str, str]]:
    """GenCC's and ClinGen's gene–disease curations that name a mode: the mode, the source and the
    classification, in lower case."""
    for source, assertions, mode_key, class_key in (
        ("GenCC", gencc, "moi_title", "classification_title"),
        ("ClinGen", clingen_validity, "moi", "classification"),
    ):
        if not isinstance(assertions, list):
            continue
        for assertion in assertions:
            if not isinstance(assertion, dict):
                continue
            mode = _inheritance_mode(assertion.get(mode_key))
            if mode is not None:
                yield mode, source, " ".join(str(assertion.get(class_key) or "").split()).lower()


def _inheritance_entries(gencc: Any, clingen_validity: Any) -> list[GeneInheritanceOut]:
    """The modes of inheritance GenCC's and ClinGen's gene–disease curations name for the gene.

    One entry per mode, in the card's order, each naming the curations that state it (source
    and classification, strongest first).
    """
    evidence: dict[InheritanceMode, set[tuple[int, str]]] = defaultdict(set)
    for mode, source, classification in _mode_curations(gencc, clingen_validity):
        if classification in _COUNTED_CLASSIFICATIONS:
            rank = _COUNTED_CLASSIFICATIONS.index(classification)
            evidence[mode].add((rank, f"{source} {classification.capitalize()}"))
    return [
        GeneInheritanceOut(
            mode=mode,
            label=label,
            evidence=[text for _rank, text in sorted(evidence[mode])],
        )
        for mode, label in _INHERITANCE_LABELS.items()
        if evidence.get(mode)
    ]


def _limited_dominant_curations(gencc: Any, clingen_validity: Any) -> list[str]:
    """The curations that describe a dominant or semidominant disease of the gene with limited
    evidence, which counts for no mode (``_COUNTED_CLASSIFICATIONS``)."""
    return sorted(
        {
            f"{source} Limited"
            for mode, source, classification in _mode_curations(gencc, clingen_validity)
            if mode in ("AD", "SD") and classification == "limited"
        }
    )


# ClinGen's dosage scores by the words its curations use, the more specific first.
_DOSAGE_SCORE_WORDS = (
    ("unlikely", 40),
    ("recessive", 30),
    ("no evidence", 0),
    ("little evidence", 1),
    ("emerging evidence", 2),
    ("some evidence", 2),
    ("sufficient evidence", 3),
)
_DOSAGE_SCORES = {0, 1, 2, 3, 30, 40}
_WEB_URL_PATTERN = re.compile(r"https?://\S+")


def _dosage_score(value: Any) -> int | None:
    """ClinGen's score for a curation, written as the score ("3") or in its words."""
    words = " ".join(str(value or "").lower().split())
    if not words:
        return None
    if words.isdigit():
        return int(words) if int(words) in _DOSAGE_SCORES else None
    # From a word's start: "insufficient evidence" is not "sufficient evidence".
    return next((score for phrase, score in _DOSAGE_SCORE_WORDS if re.search(rf"\b{phrase}", words)), None)


def _clean_text(value: Any) -> str | None:
    return " ".join(str(value or "").split()) or None


def _dosage_entry(symbol: str, value: Any) -> GeneDosageSensitivityOut | None:
    """ClinGen's dosage curation of the gene, from ClinGen's own file where the gene reference
    holds it (both curations, the report page), else dbNSFP's copy of its haploinsufficiency
    score, each with ClinGen's page of the gene. None when neither states a curation."""
    if not isinstance(value, list):
        return None
    entries = [entry for entry in value if isinstance(entry, dict)]
    clingen_file = [
        entry
        for entry in entries
        if any(key in entry for key in ("hgnc_id", "triplosensitivity", "online_report", "date"))
    ]
    for entry in clingen_file or entries:
        haploinsufficiency = _clean_text(entry.get("haploinsufficiency"))
        triplosensitivity = _clean_text(entry.get("triplosensitivity"))
        hi_score = _dosage_score(haploinsufficiency)
        ts_score = _dosage_score(triplosensitivity)
        # dbNSFP's copy writes the score, with ClinGen's words beside it.
        if haploinsufficiency is not None and haploinsufficiency.isdigit():
            haploinsufficiency = _clean_text(entry.get("description"))
        if hi_score is None and ts_score is None and haploinsufficiency is None and triplosensitivity is None:
            continue
        report = _clean_text(entry.get("online_report"))
        return GeneDosageSensitivityOut(
            source="clingen" if clingen_file else "dbnsfp",
            haploinsufficiency_score=hi_score,
            haploinsufficiency=haploinsufficiency,
            triplosensitivity_score=ts_score,
            triplosensitivity=triplosensitivity,
            gene_url=clingen_gene_url(symbol, _clean_text(entry.get("hgnc_id"))),
            report_url=report if report is not None and _WEB_URL_PATTERN.fullmatch(report) else None,
        )
    return None


def _acmg_secondary_finding_entry(entry: Any, status: Any) -> GeneAcmgSecondaryFindingOut:
    """The gene's place on the ACMG SF list: its entry where the gene reference holds one, else
    what the reference's reading of the list for the gene says (``source_status.acmg_sf``): a
    list read without the gene is ``not_listed``, a list that could not be read ``unread``. A
    missing chip on the card must never stand for a list nobody read."""
    if isinstance(entry, dict):
        source_url = _clean_text(entry.get("source_url"))
        return GeneAcmgSecondaryFindingOut(
            status="listed",
            version=_clean_text(entry.get("version")),
            phenotype=_clean_text(entry.get("phenotype")),
            category=_clean_text(entry.get("category")),
            inheritance=_clean_text(entry.get("inheritance")),
            variants_to_report=_clean_text(entry.get("variants_to_report")),
            source_url=source_url if source_url is not None and _WEB_URL_PATTERN.fullmatch(source_url) else None,
        )
    read = status.get("status") if isinstance(status, dict) else None
    if read == "missing":
        return GeneAcmgSecondaryFindingOut(status="not_listed")
    if read in ("error", "success"):
        # "success" without the entry it writes is a reading the card cannot state either way.
        return GeneAcmgSecondaryFindingOut(status="unread")
    return GeneAcmgSecondaryFindingOut(status="not_consulted")


def _dosage_release(status: Any) -> GeneSourceReleaseOut | None:
    """The release of ClinGen's dosage file the gene was looked up in, from the source's status
    in the gene reference: None where no sync read the file for the gene."""
    if not isinstance(status, dict) or status.get("status") not in ("success", "missing"):
        return None
    return GeneSourceReleaseOut(
        release=_clean_text(status.get("release")),
        checksum=_clean_text((status.get("release_detail") or {}).get("checksum")),
    )


async def list_gene_disease_links(
    session: AsyncSession,
    *,
    symbols: list[str],
) -> list[GeneDiseaseLinksOut]:
    """The diseases each gene is linked to, in Monarch and in OMIM, for a page of variant cards.

    One entry per symbol asked, in the order asked and matched without regard to case; a
    symbol asked twice gets one entry. A gene with no link has empty lists. Monarch's links are
    read as the gene profile reads them (causal first, then by name). OMIM's come from the gene
    reference of the first human assembly that holds the gene, GRCh38 first, and so do the
    gene's modes of inheritance (GenCC, ClinGen gene–disease validity), its ClinGen dosage
    curation and its place on the ACMG SF list.
    """
    asked: dict[str, str] = {}
    for symbol in symbols:
        cleaned = symbol.strip()
        if cleaned and cleaned.upper() not in asked:
            asked[cleaned.upper()] = cleaned
    if not asked:
        return []
    keys = list(asked)

    monarch_result = await session.execute(
        text(
            """
            SELECT upper(gene_symbol) AS symbol_key, mondo_id, disease_label, sources, causal
            FROM monarch_gene_disease
            WHERE upper(gene_symbol) = ANY(CAST(:symbols AS text[]))
              AND coalesce(disease_label, '') <> ''
            ORDER BY upper(gene_symbol), causal DESC, lower(disease_label), mondo_id
            """
        ),
        {"symbols": keys},
    )
    monarch: dict[str, list[GeneDiseaseMonarchOut]] = defaultdict(list)
    for row in monarch_result.mappings().all():
        monarch[str(row["symbol_key"])].append(
            GeneDiseaseMonarchOut(
                mondo_id=str(row["mondo_id"]),
                disease_label=str(row["disease_label"]),
                causal=bool(row["causal"]),
                sources=[str(source) for source in row.get("sources") or []],
                monarch_url=f"https://monarchinitiative.org/{row['mondo_id']}",
            )
        )

    reference_result = await session.execute(
        text(
            """
            SELECT
                upper(g.hgnc_symbol) AS symbol_key,
                a.assembly_name,
                g.extra->'omim_diseases' AS omim_diseases,
                g.extra->'gencc_assertions' AS gencc_assertions,
                g.extra->'clingen_validity_assertions' AS clingen_validity_assertions,
                g.extra->'clingen_dosage_assertions' AS clingen_dosage_assertions,
                g.extra->'acmg_secondary_finding' AS acmg_secondary_finding,
                g.source_status->'clingen_dosage' AS clingen_dosage_status,
                g.source_status->'acmg_sf' AS acmg_sf_status
            FROM gene_info g
            JOIN assemblies a ON a.id = g.assembly_id
            WHERE upper(g.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
            """
        ),
        {"symbols": keys},
    )
    reference_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in reference_result.mappings().all():
        reference_rows[str(row["symbol_key"])].append(dict(row))
    reference: dict[str, dict[str, Any]] = {
        key: min(rows, key=lambda row: _assembly_priority(str(row["assembly_name"])))
        for key, rows in reference_rows.items()
    }

    return [
        GeneDiseaseLinksOut(
            symbol=symbol,
            monarch=monarch.get(key, []),
            omim=_omim_disease_entries(reference.get(key, {}).get("omim_diseases")),
            inheritance=_inheritance_entries(
                reference.get(key, {}).get("gencc_assertions"),
                reference.get(key, {}).get("clingen_validity_assertions"),
            ),
            limited_dominant=_limited_dominant_curations(
                reference.get(key, {}).get("gencc_assertions"),
                reference.get(key, {}).get("clingen_validity_assertions"),
            ),
            dosage=_dosage_entry(symbol, reference.get(key, {}).get("clingen_dosage_assertions")),
            dosage_release=_dosage_release(reference.get(key, {}).get("clingen_dosage_status")),
            acmg_secondary_finding=_acmg_secondary_finding_entry(
                reference.get(key, {}).get("acmg_secondary_finding"),
                reference.get(key, {}).get("acmg_sf_status"),
            ),
        )
        for key, symbol in asked.items()
    ]


def _no_gene_page(name: ReadGeneName) -> str:
    """Why a name opens no gene: no gene has it, it could not be checked, or the gene it means has
    no position in any loaded assembly."""
    if name.renamed:
        return f"{name.meaning}, which has no position in a loaded assembly."
    if name.state == "not_loaded":
        return f"Gene not found. {NAMES_NOT_LOADED}"
    return f"{name.name}: no gene of a loaded assembly has this name."


async def build_gene_profile(
    session: AsyncSession,
    *,
    symbol: str,
    assembly_id: str | None,
    family_id: str | None,
    project_id: str | None,
    user: CurrentUser,
) -> GeneProfileOut:
    requested_assembly_id = None if assembly_id is None else require_uuid(assembly_id, "Assembly id is invalid")
    requested_project_id = None if project_id is None else require_uuid(project_id, "Project id is invalid")
    family_row: dict[str, Any] | None = None
    if family_id:
        family_row = await get_accessible_family_mapping(session, family_id, user)

    project_row: RowMapping | None = None
    if requested_project_id is not None:
        project_result = await session.execute(
            text(
                """
                SELECT id::text AS id, assembly_id::text AS assembly_id
                FROM projects
                WHERE id = CAST(:project_id AS uuid)
                """
            ),
            {"project_id": requested_project_id},
        )
        project_row = project_result.mappings().first()
        if project_row is None:
            raise HTTPException(status_code=404, detail="Project not found")
        # A project outside the user's projects answers exactly like an unknown one (REQ-SEC-001).
        if not user_can_access_metadata_projects([project_row["id"]], user):
            raise RecordNotVisible("project", "Project not found")
        if family_row is not None and requested_project_id not in (family_row.get("project_ids") or []):
            raise HTTPException(status_code=400, detail="Project is not linked to this family")
    elif family_row is not None:
        # The first of the family's projects the caller may see: another of its projects tells
        # them nothing, not even its assembly.
        visible_project_ids = [
            project
            for project in family_row.get("project_ids") or []
            if user_can_access_metadata_projects([project], user)
        ]
        if visible_project_ids:
            project_result = await session.execute(
                text(
                    """
                    SELECT id::text AS id, assembly_id::text AS assembly_id
                    FROM projects
                    WHERE id = CAST(:project_id AS uuid)
                    """
                ),
                {"project_id": visible_project_ids[0]},
            )
            project_row = project_result.mappings().first()

    preferred_assembly_id = project_row["assembly_id"] if project_row is not None else None
    human = await _get_human_context(session)
    species_row, assemblies = human.species, human.assemblies
    human_assembly_ids = [assembly["id"] for assembly in assemblies]
    if preferred_assembly_id and preferred_assembly_id not in human_assembly_ids:
        preferred_assembly_id = None
    if requested_assembly_id and requested_assembly_id not in human_assembly_ids:
        requested_assembly_id = None

    # An older or another name of one gene opens that gene; one of several opens none of them.
    named = next(iter(await read_gene_names(session, [symbol])), None)
    if named is None:
        raise HTTPException(status_code=404, detail="Gene not found")
    if len(named.genes) > 1:
        raise HTTPException(status_code=404, detail=f"{named.meaning}. Open the one meant.")
    gene_docs = await _lookup_gene_documents(session, names=named.search_terms, assembly_ids=human_assembly_ids)
    if not gene_docs:
        raise HTTPException(status_code=404, detail=_no_gene_page(named))

    grouped_docs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in gene_docs:
        grouped_docs[doc["assembly_id"]].append(doc)

    primary_assembly = None
    selected_assembly_id = requested_assembly_id or preferred_assembly_id
    if selected_assembly_id and selected_assembly_id in grouped_docs:
        primary_assembly = next(
            (assembly for assembly in assemblies if assembly["id"] == selected_assembly_id),
            None,
        )
    if primary_assembly is None:
        for assembly in assemblies:
            if assembly["id"] in grouped_docs:
                primary_assembly = assembly
                break
    if primary_assembly is None:
        raise HTTPException(status_code=404, detail="Gene not found")

    primary_docs = grouped_docs[primary_assembly["id"]]
    primary = _pick_primary_gene_doc(primary_docs)
    # The gene's present symbol, where the gene reference still holds it under a former one.
    gene_symbol = named.genes[0].symbol if named.genes else str(primary["hgnc_symbol"])

    cached_result = await session.execute(
        text(
            """
            SELECT
                assembly_id::text AS assembly_id,
                hgnc_symbol,
                gene_id,
                display_name,
                summary,
                aliases,
                previous_symbols,
                ensembl_gene_id,
                ncbi_gene_id,
                hgnc_id,
                omim_gene_id,
                gene_type,
                location,
                homologs,
                source_status,
                extra,
                updated_at
            FROM gene_info
            WHERE assembly_id = CAST(:assembly_id AS uuid)
              AND upper(hgnc_symbol) = :symbol
            LIMIT 1
            """
        ),
        {"assembly_id": primary_assembly["id"], "symbol": gene_symbol.upper()},
    )
    cached_info = cached_result.mappings().first()
    if cached_info is None:
        fallback_result = await session.execute(
            text(
                """
                SELECT
                    assembly_id::text AS assembly_id,
                    hgnc_symbol,
                    gene_id,
                    display_name,
                    summary,
                    aliases,
                    previous_symbols,
                    ensembl_gene_id,
                    ncbi_gene_id,
                    hgnc_id,
                    omim_gene_id,
                    gene_type,
                    location,
                    homologs,
                    source_status,
                    extra,
                    updated_at
                FROM gene_info
                WHERE assembly_id IN :assembly_ids
                  AND upper(hgnc_symbol) = :symbol
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ).bindparams(uuid_list_bindparam("assembly_ids")),
            {"assembly_ids": uuid_values(human_assembly_ids), "symbol": gene_symbol.upper()},
        )
        cached_info = fallback_result.mappings().first()

    # A panel holds the gene by its symbol, the present one or the one it had when the panel was
    # saved, or by its Ensembl gene ID (which carries the symbol the gene reference gave it).
    gene_ensembl_ids = sorted(
        {
            gene_id
            for doc in gene_docs
            if (gene_id := ensembl_gene_id(dict_or_empty(doc.get("extra")).get("ensembl_gene_id")))
        }
    )
    panel_result = await session.execute(
        text(
            """
            SELECT
                p.id::text AS panel_id,
                p.name,
                COUNT(gpg.gene) AS gene_count
            FROM gene_panels p
            JOIN gene_panel_genes gpg ON gpg.panel_id = p.id
            WHERE upper(gpg.gene) = ANY(CAST(:symbols AS text[]))
               OR upper(gpg.symbol) = ANY(CAST(:symbols AS text[]))
               OR gpg.gene = ANY(CAST(:ensembl_gene_ids AS text[]))
            GROUP BY p.id, p.name
            ORDER BY lower(p.name)
            """
        ),
        {
            "symbols": [name.upper() for name in (gene_symbol, *(name for gene in named.genes for name in gene.symbols))],
            "ensembl_gene_ids": gene_ensembl_ids,
        },
    )
    panels = [
        GenePanelMembershipOut(
            panel_id=row["panel_id"],
            name=row["name"],
            gene_count=int(row["gene_count"]),
        )
        for row in panel_result.mappings().all()
    ]

    transcripts = [
        GeneTranscriptOut(
            transcript_id=_transcript_id_from_doc(doc),
            start=int(doc.get("start", 0)),
            end=int(doc.get("end", 0)),
            exon_count=len(doc.get("exons", [])),
            strand=int(doc.get("strand", 0)),
            biotype=doc.get("biotype"),
            source=doc.get("source"),
            refseq_accessions=_transcript_refseq_accessions(doc),
            ccds_id=(str((doc.get("extra") or {}).get("ccds_id") or "").strip() or None),
            **_transcript_relevance_flags(doc),
        )
        for doc in sorted(
            primary_docs,
            key=lambda doc: (
                -(int(doc.get("end", 0)) - int(doc.get("start", 0))),
                -len(doc.get("exons", [])),
                _transcript_id_from_doc(doc),
            ),
        )
    ]

    assembly_locations = []
    for assembly in assemblies:
        docs_for_assembly = grouped_docs.get(assembly["id"])
        if not docs_for_assembly:
            continue
        primary_for_assembly = _pick_primary_gene_doc(docs_for_assembly)
        assembly_locations.append(
            GeneAssemblyLocationOut(
                assembly_id=assembly["id"],
                assembly_name=assembly["assembly_name"],
                assembly_version=assembly.get("version"),
                chr=str(primary_for_assembly["chr"]),
                start=int(primary_for_assembly["start"]),
                end=int(primary_for_assembly["end"]),
                transcript_count=_transcript_count_from_docs(docs_for_assembly),
                is_primary=assembly["id"] == primary_assembly["id"],
                is_family_context=preferred_assembly_id == assembly["id"],
            )
        )

    cached_mapping = dict(cached_info) if cached_info is not None else {}
    info_source_status = {
        key: GeneInfoSourceStatusOut(**value)
        for key, value in (cached_mapping.get("source_status") or {}).items()
    }
    extra = dict(cached_mapping.get("extra") or {})
    external_links = _build_external_links(
        symbol=gene_symbol,
        gene_doc=primary,
        assembly_name=str(primary_assembly["assembly_name"]),
        ensembl_gene_id=cached_mapping.get("ensembl_gene_id"),
        ncbi_gene_id=cached_mapping.get("ncbi_gene_id"),
        hgnc_id=cached_mapping.get("hgnc_id"),
        omim_gene_id=cached_mapping.get("omim_gene_id"),
        extra=extra,
    )

    monarch_rows = await list_monarch_gene_disease(session, symbol=gene_symbol)
    observed_closure: set[str] | None = None
    if family_row is not None:
        observed_closure = await family_observed_phenotype_closure(
            session, family_uuid=str(family_row["id"])
        )
    phenotype_summary = await summarize_disease_phenotypes(
        session,
        mondo_ids=[row["mondo_id"] for row in monarch_rows],
        observed_closure=observed_closure,
    )
    monarch_associations = [
        GeneMonarchAssociationOut(
            mondo_id=row["mondo_id"],
            disease_label=row.get("disease_label"),
            predicate=row["predicate"],
            predicates=list(row.get("predicates") or []),
            sources=list(row.get("sources") or []),
            causal=bool(row.get("causal")),
            monarch_url=f"https://monarchinitiative.org/{row['mondo_id']}",
            phenotype_count=phenotype_summary[row["mondo_id"]]["phenotype_count"],
            matched_phenotypes=[
                PhenotypeTermRefOut(hpo_id=match["hpo_id"], label=match["label"])
                for match in phenotype_summary[row["mondo_id"]]["matched"]
            ],
        )
        for row in monarch_rows
    ]

    # The annotation behind the loci and transcripts is recorded per assembly at import
    # time, so it comes from the import log rather than the gene row.
    annotation_result = await session.execute(
        text(
            """
            SELECT source, performed_at
            FROM reference_dataset_imports
            WHERE assembly_id = CAST(:assembly_id AS uuid)
              AND dataset_type = 'genes'
            ORDER BY performed_at DESC
            LIMIT 1
            """
        ),
        {"assembly_id": primary_assembly["id"]},
    )
    annotation_row = annotation_result.mappings().first()

    return GeneProfileOut(
        assembly_id=str(primary_assembly["id"]),
        assembly_name=str(primary_assembly["assembly_name"]),
        assembly_version=primary_assembly.get("version"),
        gene_annotation_source=annotation_row.get("source") if annotation_row is not None else None,
        gene_annotation_imported_at=annotation_row.get("performed_at") if annotation_row is not None else None,
        species_name=str(species_row["name"]),
        symbol=gene_symbol,
        name_note=opened_gene_note(named),
        gene_id=str(primary["gene_id"]),
        display_name=cached_mapping.get("display_name") or primary.get("description"),
        summary=cached_mapping.get("summary") or primary.get("description"),
        chr=str(primary["chr"]),
        start=int(primary["start"]),
        end=int(primary["end"]),
        strand=int(primary["strand"]),
        biotype=primary.get("biotype"),
        transcript_count=len(transcripts),
        transcripts=transcripts,
        aliases=list(cached_mapping.get("aliases") or []),
        previous_symbols=list(cached_mapping.get("previous_symbols") or []),
        ensembl_gene_id=cached_mapping.get("ensembl_gene_id"),
        ncbi_gene_id=cached_mapping.get("ncbi_gene_id"),
        hgnc_id=cached_mapping.get("hgnc_id"),
        omim_gene_id=cached_mapping.get("omim_gene_id"),
        gene_type=cached_mapping.get("gene_type") or primary.get("biotype"),
        location=cached_mapping.get("location") or _gene_locus(primary),
        assembly_locations=assembly_locations,
        homologs=[GeneHomologOut(**entry) for entry in (cached_mapping.get("homologs") or [])],
        panels=panels,
        source_status=info_source_status,
        external_links=external_links,
        monarch_associations=monarch_associations,
        dosage=_dosage_entry(str(primary["hgnc_symbol"]), extra.get("clingen_dosage_assertions")),
        extra=extra,
        updated_at=cached_mapping.get("updated_at"),
    )
