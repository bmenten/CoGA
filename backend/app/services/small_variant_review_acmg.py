from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import AcmgClassificationPayload, ClinvarCogaOut
from . import acmg_points
from .variant_query_common import _select_primary_annotation
from .variant_record_builders import _normalize_alpha_missense_class
from .clickhouse_variant_records import (
    _annotation_effect,
    _annotation_float,
    _annotation_gene,
    _annotation_gene_id,
    _annotation_gnomad_af_unread,
    _annotation_gnomad_annotated,
    _annotation_int,
    _annotation_polyphen,
    _annotation_population_frequencies,
    _annotation_sift,
    _annotation_spliceai_max,
    _annotation_text,
)
from .clinvar_coga import clinvar_coga_by_id, clinvar_coga_read
from .data_scope import is_mitochondrial_chromosome
from .gene_constraint_metrics import fetch_gene_constraint_metrics
from .hash_chain import jsonb_float
from .review_pg_utils import _json_payload, _normalize_tags, _read_stored_classification

# The consequence a small-variant classification rests on, read from its primary transcript:
# the consequence term(s) the criteria for a null, missense, synonymous or length-changing
# variant read (PVS1, PM4, PP2, BP7, and the criteria a consequence rules out), the HGVS c.
# description whose intronic position BP7 reads (at or beyond +7 / -21 of the splice sites), the
# impact beside them, and LOFTEE's loss-of-function call the PVS1 strength reads (HC: very strong;
# LC: Consider), with LOFTEE's flags and VEP's NMD prediction, either of which makes PVS1 Consider
# (the owner's choices of 2026-11-06 and 2026-12-24). Frozen like the frequencies, also without a value, so one
# that changes or appears later reads as a change.
EVIDENCE_CONSEQUENCE_FIELDS: tuple[str, ...] = ("effect", "hgvsc", "impact", "lof", "lof_flags", "nmd")
# For a multi-allelic record (ALT ``G,T``) only: the ALT the consequence, frequencies and
# scores are of, frozen in the consequence group. The transcript alone does not say which
# allele's annotation the classification read.
EVIDENCE_ALLELE_FIELD = "alt_allele"
# The population frequencies a small-variant classification rests on, in the order
# a reviewer reads them: the gnomAD allele frequency the frequency criteria read (PM2, BS1,
# BA1) and the gnomAD datasets the variant's callset was annotated with, which say whether a
# variant without that frequency is absent from gnomAD (PM2), then the other frequencies and
# the gnomAD allele, homozygote and hemizygote counts the filters read (BS2 reads the
# homozygote count). Each is frozen, also without a value, so one that appears later reads as
# a change.
EVIDENCE_FREQUENCY_FIELDS: tuple[str, ...] = (
    "gnomad_af",
    "gnomad_annotated",
    "gnomad_exomes_af",
    "gnomad_genomes_af",
    "gnomad_popmax_af",
    # VEP's MAX_AF, which the popmax frequency ceiling reads where gnomAD has no popmax
    # (``clickhouse_variant_rows._popmax_column``).
    "max_af",
    # gnomAD's filtering allele frequency, which BA1 and BS1 read where it is annotated (the
    # owner's choice of 2026-11-06).
    "gnomad_faf95_af",
    "topmed_af",
    "gnomad_ac",
    "gnomad_hom_count",
    "gnomad_hemi_count",
)
# Only where a gnomAD allele-frequency field lists several different values, in the frequencies
# group: those fields with their text, which make PM2 a suggestion to review.
EVIDENCE_GNOMAD_UNREAD_FIELD = "gnomad_af_unread"
# For a chrM variant only, in the frequencies group: the homoplasmic and heteroplasmic
# population frequencies the mtDNA criteria read (gnomAD-MT's, and HelixMTdb's from a mutserve
# table): BA1 and BS1 the highest homoplasmic one, PM2 both (the owner's choice of 2026-11-06).
EVIDENCE_MITO_FREQUENCY_FIELDS: tuple[str, ...] = (
    "gnomad_mt_af_hom",
    "gnomad_mt_af_het",
    "helix_af_hom",
    "helix_af_het",
)
# The in-silico scores: REVEL, SpliceAI and the AlphaMissense class the computational
# criteria read (PP3, BP4, BP7), and CADD, SIFT and PolyPhen beside them.
EVIDENCE_IN_SILICO_FIELDS: tuple[str, ...] = (
    "cadd_phred",
    "revel",
    "spliceai_max",
    "sift",
    "polyphen",
    "alpha_missense_class",
    "alpha_missense_pathogenicity",
)
# The gene's missense constraint the PP2 suggestion reads (missense in a gene with a gnomAD
# missense Z of 3.09 or more), and where it comes from (``pp2_gene_missense_z``): the gene
# profile's, looked up as the variant list looks it up (``evidence_gene_missense_z``), else
# the VCF's own MISSENSE_Z. Frozen only for a missense variant, the one variant PP2
# reads it for (``reads_gene_missense_z``): for any other variant the group is None, so a
# refresh of the gene profiles is never its drift.
EVIDENCE_GENE_CONSTRAINT_FIELDS: tuple[str, ...] = ("gene_missense_z", "gene_missense_z_source")
# The sources ``gene_missense_z_source`` names: the gene's profile (``gene_info``), or the VCF.
MISSENSE_Z_FROM_GENE_PROFILE = "gene_profile"
MISSENSE_Z_FROM_VCF = "vcf"


def _normalize_acmg_payload(
    payload: AcmgClassificationPayload | None,
) -> tuple[dict[str, Any] | None, int | None, str | None]:
    """Validate the submitted criteria and recompute the class/points server-side.

    Returns ``(blob, point_total, class_key)`` where ``blob`` is the JSON to store
    (or ``None`` to clear). The client-supplied total is ignored.

    Each criterion must be known, listed once and applied at a strength it takes
    (``acmg_points.ALLOWED_STRENGTHS``), and no two criteria that are never applied together
    (``acmg_points.EXCLUSIVE_CRITERIA``) may both be accepted, nor a capped group score more than
    its cap (``acmg_points.CAPPED_CRITERIA``: PM1 and PP3 together at most 4), as the
    classification dialog sends them; any other payload is refused with 400. Only a save is checked: a stored
    classification is read back as it was written.
    """

    if payload is None or not payload.criteria:
        return None, None, None

    normalized_criteria: list[dict[str, Any]] = []
    listed: set[str] = set()
    for criterion in payload.criteria:
        code = (criterion.code or "").strip().upper()
        if not acmg_points.is_valid_code(code):
            raise HTTPException(status_code=400, detail=f"Unknown ACMG criterion: {criterion.code}")
        # Every entry is scored, so a repeated code would count twice (PVS1 sent twice
        # scores +16) and leave the record ambiguous; the dialog holds one entry per code.
        if code in listed:
            raise HTTPException(status_code=400, detail=f"Repeated ACMG criterion: {code}")
        listed.add(code)
        strength = (criterion.strength or "").strip()
        if strength not in acmg_points.VALID_STRENGTHS:
            raise HTTPException(status_code=400, detail=f"Invalid ACMG strength: {criterion.strength}")
        if not acmg_points.is_allowed_strength(code, strength):
            raise HTTPException(status_code=400, detail=f"Invalid ACMG strength for {code}: {strength}")
        normalized_criteria.append(
            {
                "code": code,
                "strength": strength,
                "accepted": bool(criterion.accepted),
                "evidence": (criterion.evidence or "").strip() or None,
                "auto_suggested": bool(criterion.auto_suggested),
                "note": (criterion.note or "").strip() or None,
                "pmids": list(dict.fromkeys(criterion.pmids)),
            }
        )

    both = acmg_points.exclusive_pairs_applied(
        criterion["code"] for criterion in normalized_criteria if criterion["accepted"]
    )
    if both:
        first, second = both[0]
        raise HTTPException(
            status_code=400, detail=f"ACMG criteria {first} and {second} cannot both be applied"
        )
    over = acmg_points.capped_groups_over(
        (criterion["code"], criterion["strength"]) for criterion in normalized_criteria if criterion["accepted"]
    )
    if over:
        codes, cap = over[0]
        raise HTTPException(
            status_code=400,
            detail=f"ACMG criteria {' and '.join(codes)} together count at most {cap} points",
        )

    point_total, class_key, class_label = acmg_points.compute_classification(normalized_criteria)
    blob = {
        "criteria": normalized_criteria,
        "point_total": point_total,
        "classification": class_label,
        "vus_tier": acmg_points.vus_tier_for_points(point_total, class_key),
    }
    return blob, point_total, class_key


def _accepts_a_criterion(acmg: Mapping[str, Any]) -> bool:
    return any(criterion["accepted"] for criterion in acmg["criteria"])


def with_acmg_tier_tag(tags: Sequence[str], acmg: Mapping[str, Any] | None) -> list[str]:
    """``tags`` with the VUS tier tag of the review's ACMG classification in place of any sent:
    its tier's for a VUS that accepts a criterion, else none. The tier is the classification's
    points, which no tag a client sends changes."""
    kept = [tag for tag in tags if tag not in acmg_points.VUS_TIER_TAGS.values()]
    tier = acmg["vus_tier"] if acmg is not None and _accepts_a_criterion(acmg) else None
    return _normalize_tags([*kept, acmg_points.VUS_TIER_TAGS[tier]] if tier else kept)


def classified_by_acmg(
    tags: Sequence[str], acmg: Mapping[str, Any] | None, acmg_class: str | None
) -> tuple[str | None, list[str]]:
    """The class text and the tags a save of an ACMG classification gives its review: the class
    its accepted criteria give (``acmg_class``), by its label and its class tag, with its VUS tier
    tag, beside the tags sent that are neither; no class when it accepts no criterion. As the
    classification dialog sends them, but the class is the server's, as its points are."""
    kept = [tag for tag in tags if tag not in acmg_points.CLASS_LABELS]
    if acmg is None or acmg_class is None or not _accepts_a_criterion(acmg):
        return None, with_acmg_tier_tag(kept, None)
    return acmg_points.CLASS_LABELS[acmg_class], with_acmg_tier_tag([*kept, acmg_class], acmg)


def _json_or_none(value: Any) -> str | None:
    """Serialize a JSONB column value, or None for SQL NULL."""
    return None if value is None else _json_payload(value)


def _frozen_float(annotation: dict[str, Any], *keys: str) -> float | None:
    return jsonb_float(_annotation_float(annotation, *keys))


def _frozen_int(annotation: dict[str, Any], *keys: str) -> int | None:
    """A count the snapshot can hold; None for a value no integer reads (an infinity)."""
    try:
        return _annotation_int(annotation, *keys)
    except OverflowError:
        return None


def _primary_annotation(record: Any) -> dict[str, Any]:
    return _select_primary_annotation(list(getattr(record, "annotations", None) or []))


def reads_gene_missense_z(record: Any) -> bool:
    """Whether a classification of ``record`` reads its gene's missense Z: a missense
    variant, as the ACMG dialog tells one for PP2 (its primary transcript's consequence
    includes missense_variant, ``isMissense`` in lib/acmg/evaluate.ts)."""
    return "missense_variant" in (_annotation_effect(_primary_annotation(record)) or "").lower()


def evidence_gene(record: Any) -> tuple[str | None, str | None]:
    """The gene symbol and gene id whose constraint ``record`` is served with: its primary
    transcript's gene, else the variant's first gene symbol (``_small_variant_out``)."""
    annotation = _primary_annotation(record)
    symbols = list(getattr(record, "gene_symbols", None) or [])
    return (
        _annotation_gene(annotation) or (symbols[0] if symbols else None),
        _annotation_gene_id(annotation),
    )


async def evidence_gene_missense_z(
    session: AsyncSession, records: Mapping[str, Any], *, assembly_id: str | None
) -> dict[str, float | None]:
    """The gene missense Z of each record, by its key: the value the variant list serves it
    with and the PP2 suggestion reads, from the gene profiles of the family's assembly
    (``gene_constraint_metrics``); None when its gene's profile holds none, and for a variant
    that is not a missense variant, whose gene is not looked up."""
    genes: list[tuple[str, str | None, str | None]] = []
    for key, record in records.items():
        if not reads_gene_missense_z(record):
            continue
        symbol, gene_id = evidence_gene(record)
        genes.append((key, symbol, gene_id))
    found = await fetch_gene_constraint_metrics(session, genes, assembly_id=assembly_id)
    return {key: (found.get(key) or {}).get("gene_missense_z") for key in records}


def vcf_gene_missense_z(record: Any) -> float | None:
    """The VCF's own MISSENSE_Z of ``record``, as the ACMG dialog reads it: its primary
    transcript's ``gene_missense_z``, which the import stores from MISSENSE_Z (or MIS_Z,
    missense_Z, GENE_MISSENSE_Z) and the variant list serves in ``annotation_extra``
    (``_annotation_extra``: the annotation's ``extra`` first, then the annotation itself).
    A finite number only, as ``pp2MissenseZ`` in lib/acmg/evaluate.ts reads one; anything
    else is none."""
    annotation = _primary_annotation(record)
    extra = annotation.get("extra")
    if isinstance(extra, dict) and "gene_missense_z" in extra:
        value = extra["gene_missense_z"]
    else:
        value = annotation.get("gene_missense_z")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return jsonb_float(float(value))
    except OverflowError:  # an integer past any float: none the dialog can read either
        return None


def pp2_gene_missense_z(record: Any, *, gene_profile_missense_z: float | None) -> tuple[float | None, str | None]:
    """The gnomAD missense Z the PP2 suggestion reads for ``record``, and where it comes from
    (the owner's decision of 2026-10-28): the gene profile's
    (``gene_profile_missense_z``, as ``evidence_gene_missense_z`` looks it up), else the VCF's
    own MISSENSE_Z (``vcf_gene_missense_z``); ``(None, None)`` when neither holds a finite one.

    The gene profile comes first: it is the value the variant card shows as the gene's
    Missense Z and the ranking reads, from the gene reference of the family's assembly that the
    report's reference-data releases name. The ACMG dialog reads the two in the same order
    (``pp2MissenseZ``), and its PP2 evidence names the source it read.
    """
    profile = jsonb_float(gene_profile_missense_z)
    if profile is not None:
        return profile, MISSENSE_Z_FROM_GENE_PROFILE
    vcf = vcf_gene_missense_z(record)
    if vcf is not None:
        return vcf, MISSENSE_Z_FROM_VCF
    return None, None


def small_variant_evidence(record: Any, *, gene_missense_z: float | None) -> dict[str, Any]:
    """The consequence, population frequencies and in-silico scores a classification of
    ``record`` reads, the transcript they are read from, and, for a missense
    variant, its gene's missense constraint.

    Read from the variant's primary transcript (MANE Select, then canonical, then the most
    severe impact) with the helpers the variant's fields are served with
    (``_small_variant_out``), so the frozen values are the ones the ACMG dialog was given.
    ``gene_missense_z`` is the gene profile's missense Z, which is not in the annotation: the
    caller looks it up in the gene profiles as the variant list does
    (``evidence_gene_missense_z``). The group freezes the missense Z PP2 reads, that one or
    else the VCF's own, with its source (``pp2_gene_missense_z``). Every field is present,
    None without a value; ``gene_constraint`` is None for any variant but a missense one
    (``reads_gene_missense_z``): PP2 reads it for no other variant.
    """
    annotation = _primary_annotation(record)
    population = _annotation_population_frequencies(annotation)

    def _population(key: str) -> float | None:
        return jsonb_float(population.get(key))

    gnomad_af_unread = _annotation_gnomad_af_unread(annotation)
    constraint: dict[str, Any] = {"gene_constraint": None}
    if reads_gene_missense_z(record):
        missense_z, source = pp2_gene_missense_z(record, gene_profile_missense_z=gene_missense_z)
        constraint = {"gene_constraint": {"gene_missense_z": missense_z, "gene_missense_z_source": source}}
    return {
        "transcript_id": _annotation_text(annotation, "transcript_id"),
        "consequence": {
            "effect": _annotation_effect(annotation),
            "hgvsc": _annotation_text(annotation, "hgvsc"),
            "impact": _annotation_text(annotation, "impact"),
            "lof": _annotation_text(annotation, "lof"),
            "lof_flags": _annotation_text(annotation, "lof_flags"),
            "nmd": _annotation_text(annotation, "nmd"),
            **(
                {EVIDENCE_ALLELE_FIELD: _annotation_text(annotation, "alt_allele")}
                if "," in str(getattr(record, "alt", "") or "")
                else {}
            ),
        },
        "frequencies": {
            "gnomad_af": _frozen_float(annotation, "gnomad_af"),
            "gnomad_annotated": _annotation_gnomad_annotated(annotation) or None,
            "gnomad_exomes_af": _population("gnomad_exomes_af"),
            "gnomad_genomes_af": _population("gnomad_genomes_af"),
            "gnomad_popmax_af": _population("gnomad_popmax_af"),
            "max_af": _population("max_af"),
            "gnomad_faf95_af": _population("gnomad_faf95_af"),
            "topmed_af": _population("topmed_af"),
            "gnomad_ac": _frozen_int(annotation, "gnomad_ac"),
            "gnomad_hom_count": _frozen_int(annotation, "gnomad_hom_count"),
            "gnomad_hemi_count": _frozen_int(annotation, "gnomad_hemi_count"),
            **({EVIDENCE_GNOMAD_UNREAD_FIELD: gnomad_af_unread} if gnomad_af_unread else {}),
            **(
                {
                    "gnomad_mt_af_hom": _population("gnomad_mt_af_hom"),
                    "gnomad_mt_af_het": _population("gnomad_mt_af_het"),
                    "helix_af_hom": _frozen_float(annotation, "helix_af"),
                    "helix_af_het": _frozen_float(annotation, "helix_af_het"),
                }
                if is_mitochondrial_chromosome(getattr(record, "chr", None))
                else {}
            ),
        },
        "in_silico": {
            "cadd_phred": _frozen_float(annotation, "cadd_phred"),
            "revel": _frozen_float(annotation, "revel"),
            "spliceai_max": jsonb_float(_annotation_spliceai_max(annotation)),
            "sift": _annotation_sift(annotation),
            "polyphen": _annotation_polyphen(annotation),
            "alpha_missense_class": _normalize_alpha_missense_class(
                _annotation_text(annotation, "alpha_missense_class")
            ),
            "alpha_missense_pathogenicity": _frozen_float(
                annotation, "alpha_missense_pathogenicity"
            ),
        },
        **constraint,
    }


def build_evidence_snapshot(
    record: Any,
    captured_at: datetime,
    *,
    gene_missense_z: float | None,
    clinvar_coga: Sequence[ClinvarCogaOut],
) -> dict[str, Any]:
    """Freeze the evidence a classification was based on (clinical traceability).

    The annotation-set identity (``annotation_set_hash``) is the cheap drift key — it
    changes whenever any annotation changes — alongside the variant's ClinVar, the most
    decision-relevant value: each ALT's value in the ClinVar release CoGA loaded
    (``clinvar_coga``, as ``clinvar_coga.clinvar_coga_values`` gives it: the release, the
    classification, the review status and stars, the VariationID, or why there is none; the
    annotation's ClinVar is neither shown nor used), and the consequence, population
    frequencies and in-silico scores the classification reads, with the transcript they are
    read from, and, for a missense variant, the gene's missense Z PP2 reads with its source
    (``small_variant_evidence``; ``gene_missense_z`` is the gene profile's, as
    ``evidence_gene_missense_z`` reads it). The drift check compares each value the snapshot
    froze, so it names what moved.
    """
    return {
        "annotation_version": getattr(record, "annotation_version", None),
        "annotation_set_hash": getattr(record, "annotation_set_hash", None),
        # Each ALT's ClinVar in CoGA's release, as the page showed it.
        "clinvar_coga": [value.model_dump(mode="json") for value in clinvar_coga],
        **small_variant_evidence(record, gene_missense_z=gene_missense_z),
        "captured_at": captured_at.isoformat(),
    }


async def freeze_evidence_snapshot(
    session: AsyncSession,
    record: Any,
    captured_at: datetime,
    *,
    assembly_id: str | None,
    assembly_name: str | None,
) -> dict[str, Any]:
    """The evidence snapshot a classification of ``record`` saved now freezes, a missense
    variant's gene missense Z looked up as the variant list looks it up, in the family's
    assembly (``assembly_id``), else read from the VCF (``pp2_gene_missense_z``), and its
    ClinVar in the current release CoGA loaded for the assembly (``assembly_name``)."""
    gene_missense_z = (
        await evidence_gene_missense_z(session, {"record": record}, assembly_id=assembly_id)
    )["record"]
    clinvar_coga = await clinvar_coga_by_id(await clinvar_coga_read(session, assembly_name), {"record": record})
    return build_evidence_snapshot(
        record, captured_at, gene_missense_z=gene_missense_z, clinvar_coga=clinvar_coga["record"]
    )


def _deserialize_acmg(value: Any) -> AcmgClassificationPayload | None:
    """The stored ACMG classification, or None (see ``_read_stored_classification``)."""
    return _read_stored_classification(value, AcmgClassificationPayload, "ACMG classification")
