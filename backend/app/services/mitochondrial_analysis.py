from __future__ import annotations

import asyncio
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Sequence
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    ClinvarCogaOut,
    FamilyMitoDNAAnalysisOut,
    MitoDNACoverageOut,
    MitoDNAQcOut,
    MitoDNASampleOut,
    MitoDNAStructuralVariantCallOut,
    MitoDNAStructuralVariantOut,
    MitoDNAVariantAnnotationOut,
    MitoDNAVariantOut,
    MitoDNAVariantSampleCallOut,
)
from ..schemas.mito import MitoGeneConsequenceOut
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_family_sv_search import _fetch_structural_variant_rows
from .clickhouse_family_sv_annotations import _with_structural_annotations
from .clickhouse_variant_records import (
    PanelFilterConstraints,
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantRecord,
)
from .clickhouse_interval_tracks import fetch_interval_track_rows
from .small_variant_inheritance_pairs import _parent_child_links
from .variant_query_common import _select_primary_annotation
from .clinical_status import is_affected
from .coverage_read_depth import (
    COVERAGE_TRACK_TYPE,
    SampleCoverageTracks,
    coverage_track_label,
    coverage_tracks_by_sample,
    not_read_as_depth_note,
)
from .clinvar_coga import clinvar_classification, clinvar_coga_of, clinvar_coga_read, clinvar_coga_values
from .family_metadata_context import FamilyMetadataContext
from .family_people import Person
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .genotypes import HET, HOM_ALT, NO_CALL, classify_genotype
from .family_package_common import MITO_SOURCE, MITO_SV_SOURCE
from .family_package_records import analyses_writing
from .qc_threshold_service import evaluate_metric, resolve_analysis_qc_thresholds
from .same_individual import links_per_person, same_individual_pairs
from .earlier_classifications import earlier_small_variant_classifications
from .small_variant_review_pg import get_small_variant_review_map
from .stored_values import dict_or_empty, int_or_none as _int

MT_GENOME_LENGTH = 16_569
# chrM's names in the interval tracks (a file writes chrM or chrMT): a coverage read asks for each.
MT_CHROMOSOMES = ("MT", "M", "chrMT", "chrM")
HETEROPLASMY_THRESHOLD = 0.02
HOMOPLASMY_THRESHOLD = 0.95
MITOMAP_ALLELE_SEARCH_URL = "https://www.mitomap.org/cgi-bin/search_allele"
MAX_MTDNA_VARIANTS = 5_000
# The most chrM coverage rows read for a sample: those of its one track of read depth. A track
# whose rows do not overlap holds at most one row per base of chrM, so this does not cut one
# short. It holds per sample, not for the family's rows together, which would cut per-base
# tracks short.
MAX_MT_COVERAGE_ROWS = 50_000

MT_LOCI: tuple[dict[str, Any], ...] = (
    {"gene": "MT-CR", "region": "control region", "category": "control", "start": 1, "end": 576},
    {"gene": "MT-TF", "region": "MT-TF", "category": "tRNA", "start": 577, "end": 647},
    {"gene": "MT-RNR1", "region": "MT-RNR1", "category": "rRNA", "start": 648, "end": 1601},
    {"gene": "MT-TV", "region": "MT-TV", "category": "tRNA", "start": 1602, "end": 1670},
    {"gene": "MT-RNR2", "region": "MT-RNR2", "category": "rRNA", "start": 1671, "end": 3229},
    {"gene": "MT-TL1", "region": "MT-TL1", "category": "tRNA", "start": 3230, "end": 3304},
    {"gene": "MT-ND1", "region": "MT-ND1", "category": "protein coding", "start": 3307, "end": 4262},
    {"gene": "MT-TI", "region": "MT-TI", "category": "tRNA", "start": 4263, "end": 4331},
    {"gene": "MT-TQ", "region": "MT-TQ", "category": "tRNA", "start": 4329, "end": 4400},
    {"gene": "MT-TM", "region": "MT-TM", "category": "tRNA", "start": 4402, "end": 4469},
    {"gene": "MT-ND2", "region": "MT-ND2", "category": "protein coding", "start": 4470, "end": 5511},
    {"gene": "MT-TW", "region": "MT-TW", "category": "tRNA", "start": 5512, "end": 5579},
    {"gene": "MT-TA", "region": "MT-TA", "category": "tRNA", "start": 5587, "end": 5655},
    {"gene": "MT-TN", "region": "MT-TN", "category": "tRNA", "start": 5657, "end": 5729},
    {"gene": "MT-TC", "region": "MT-TC", "category": "tRNA", "start": 5761, "end": 5826},
    {"gene": "MT-TY", "region": "MT-TY", "category": "tRNA", "start": 5826, "end": 5891},
    {"gene": "MT-CO1", "region": "MT-CO1", "category": "protein coding", "start": 5904, "end": 7445},
    {"gene": "MT-TS1", "region": "MT-TS1", "category": "tRNA", "start": 7446, "end": 7514},
    {"gene": "MT-TD", "region": "MT-TD", "category": "tRNA", "start": 7518, "end": 7585},
    {"gene": "MT-CO2", "region": "MT-CO2", "category": "protein coding", "start": 7586, "end": 8269},
    {"gene": "MT-TK", "region": "MT-TK", "category": "tRNA", "start": 8295, "end": 8364},
    {"gene": "MT-ATP8", "region": "MT-ATP8", "category": "protein coding", "start": 8366, "end": 8572},
    {"gene": "MT-ATP6", "region": "MT-ATP6", "category": "protein coding", "start": 8527, "end": 9207},
    {"gene": "MT-CO3", "region": "MT-CO3", "category": "protein coding", "start": 9207, "end": 9990},
    {"gene": "MT-TG", "region": "MT-TG", "category": "tRNA", "start": 9991, "end": 10058},
    {"gene": "MT-ND3", "region": "MT-ND3", "category": "protein coding", "start": 10059, "end": 10404},
    {"gene": "MT-TR", "region": "MT-TR", "category": "tRNA", "start": 10405, "end": 10469},
    {"gene": "MT-ND4L", "region": "MT-ND4L", "category": "protein coding", "start": 10470, "end": 10766},
    {"gene": "MT-ND4", "region": "MT-ND4", "category": "protein coding", "start": 10760, "end": 12137},
    {"gene": "MT-TH", "region": "MT-TH", "category": "tRNA", "start": 12138, "end": 12206},
    {"gene": "MT-TS2", "region": "MT-TS2", "category": "tRNA", "start": 12207, "end": 12265},
    {"gene": "MT-TL2", "region": "MT-TL2", "category": "tRNA", "start": 12266, "end": 12336},
    {"gene": "MT-ND5", "region": "MT-ND5", "category": "protein coding", "start": 12337, "end": 14148},
    {"gene": "MT-ND6", "region": "MT-ND6", "category": "protein coding", "start": 14149, "end": 14673},
    {"gene": "MT-TE", "region": "MT-TE", "category": "tRNA", "start": 14674, "end": 14742},
    {"gene": "MT-CYB", "region": "MT-CYB", "category": "protein coding", "start": 14747, "end": 15887},
    {"gene": "MT-TT", "region": "MT-TT", "category": "tRNA", "start": 15888, "end": 15953},
    {"gene": "MT-TP", "region": "MT-TP", "category": "tRNA", "start": 15956, "end": 16023},
    {"gene": "MT-CR", "region": "control region", "category": "control", "start": 16024, "end": 16569},
)


def _text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, list):
        values = [str(item).strip() for item in value if str(item).strip()]
        return ", ".join(values) if values else None
    text_value = str(value).strip()
    return text_value or None


def _float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _list_texts(*values: Any) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        items = value if isinstance(value, list) else [value]
        for item in items:
            text_value = _text(item)
            if not text_value:
                continue
            for part in text_value.split(";"):
                cleaned = part.strip()
                key = cleaned.lower()
                if cleaned and key not in seen:
                    seen.add(key)
                    result.append(cleaned)
    return result


def _nested(metadata: dict[str, Any], *paths: tuple[str, ...]) -> Any:
    for path in paths:
        value: Any = metadata
        for key in path:
            if not isinstance(value, dict) or key not in value:
                value = None
                break
            value = value[key]
        if value not in (None, ""):
            return value
    return None


def _primary_annotation(record: SmallVariantRecord) -> dict[str, Any]:
    """The annotation the variant is shown and classified by, picked as every small-variant
    view picks it (``_select_primary_annotation``: MANE Select, canonical, then the most
    severe impact), so the mtDNA card, its ACMG dialog and the frozen evidence agree. Before,
    the first entry: where genes overlap, often the other gene's, or a neighbour's
    upstream/downstream one."""
    return _select_primary_annotation([a for a in record.annotations if isinstance(a, dict)])


def _annotation_value(annotation: dict[str, Any], *keys: str) -> Any:
    normalized = {str(key).lower(): value for key, value in annotation.items()}
    for key in keys:
        if key in annotation and annotation[key] not in (None, ""):
            return annotation[key]
        value = normalized.get(key.lower())
        if value not in (None, ""):
            return value
    return None


def _variant_type(ref: str, alt: str) -> str:
    if len(ref) == 1 and len(alt) == 1:
        return "SNV"
    if len(ref) == len(alt):
        return "MNV"
    return "INDEL"


def _mitomap_query(record: SmallVariantRecord) -> str:
    return f"m.{record.start}{record.ref}>{record.alt}"


def _mitomap_url(record: SmallVariantRecord) -> str:
    query = f"{record.start}{record.ref}>{record.alt}"
    return f"{MITOMAP_ALLELE_SEARCH_URL}?variant={quote(query, safe='')}"


_INTERGENIC: dict[str, Any] = {"gene": None, "region": "intergenic", "category": "intergenic"}


def _position_loci(position: int) -> list[dict[str, Any]]:
    """Every locus the position lies in: two where genes overlap (MT-ATP8/MT-ATP6 at
    8527–8572, MT-ND4L/MT-ND4 at 10760–10766)."""
    return [locus for locus in MT_LOCI if int(locus["start"]) <= position <= int(locus["end"])]


def _position_locus(position: int, gene: str | None = None) -> dict[str, Any]:
    """The locus of the position: the one of ``gene`` (the annotation's) where the position
    lies in two, else the first; intergenic in none."""
    loci = _position_loci(position)
    named = [locus for locus in loci if gene and str(locus.get("gene") or "").upper() == gene.upper()]
    return (named or loci or [_INTERGENIC])[0]


_CLINICAL_SIG_SPLIT_RE = re.compile(r"[,;&|/]+")
_PATHOGENIC_SIGS = frozenset({"pathogenic", "likely_pathogenic"})
_BENIGN_SIGS = frozenset({"benign", "likely_benign", "polymorphism"})


MitoClinicalSignificance = Literal[
    "pathogenic",
    "likely_pathogenic",
    "benign",
    "likely_benign",
    "reported",
    "uncertain",
    "polymorphism",
    "unknown",
]
MitoZygosity = Literal["homoplasmic", "heteroplasmic", "low_level", "reference", "no_call", "unknown"]
MitoQcStatus = Literal["pass", "warn", "fail", "skip"]


def _parse_clinical_source(texts: Sequence[str]) -> MitoClinicalSignificance:
    joined = " ".join(texts).strip()
    if not joined:
        return "unknown"
    if "conflict" in joined.lower():
        return "uncertain"
    parts = [
        re.sub(r"[\s_-]+", " ", part).strip()
        for item in texts
        for part in _CLINICAL_SIG_SPLIT_RE.split(item.lower())
        if part.strip()
    ]
    has_path = any("pathogenic" in part and "likely" not in part for part in parts)
    has_likely_path = any("pathogenic" in part and "likely" in part for part in parts)
    has_benign = any("benign" in part and "likely" not in part for part in parts)
    has_likely_benign = any("benign" in part and "likely" in part for part in parts)
    has_poly = any("polymorphism" in part or "common" in part for part in parts)
    has_vus = any("uncertain" in part or "vus" in part for part in parts)
    has_reported = any("reported" in part or "confirmed" in part or "cfrm" in part for part in parts)

    if (has_path or has_likely_path) and (has_benign or has_likely_benign or has_poly):
        return "uncertain"
    if has_path:
        return "pathogenic"
    if has_likely_path:
        return "likely_pathogenic"
    if has_benign:
        return "benign"
    if has_likely_benign:
        return "likely_benign"
    if has_poly:
        return "polymorphism"
    if has_vus:
        return "uncertain"
    if has_reported:
        return "reported"
    return "unknown"


def _combine_clinical_significance(
    clinvar_sig: MitoClinicalSignificance, mitomap_sig: MitoClinicalSignificance
) -> MitoClinicalSignificance:
    if clinvar_sig == "unknown":
        return mitomap_sig
    if mitomap_sig == "unknown":
        return clinvar_sig
    if "uncertain" in (clinvar_sig, mitomap_sig):
        return "uncertain"
    pair = (clinvar_sig, mitomap_sig)
    if (clinvar_sig in _PATHOGENIC_SIGS and mitomap_sig in _BENIGN_SIGS) or (
        mitomap_sig in _PATHOGENIC_SIGS and clinvar_sig in _BENIGN_SIGS
    ):
        return "uncertain"
    if ("reported" in pair) and (clinvar_sig in _BENIGN_SIGS or mitomap_sig in _BENIGN_SIGS):
        return "uncertain"
    if clinvar_sig in _PATHOGENIC_SIGS or mitomap_sig in _PATHOGENIC_SIGS:
        return "pathogenic" if "pathogenic" in pair else "likely_pathogenic"
    if clinvar_sig in _BENIGN_SIGS or mitomap_sig in _BENIGN_SIGS:
        if "benign" in pair:
            return "benign"
        return "likely_benign" if "likely_benign" in pair else "polymorphism"
    return "reported"


def _clinical_significance(
    annotation: dict[str, Any], clinvar_coga: ClinvarCogaOut | None
) -> MitoClinicalSignificance:
    """The variant's status in one word: its ClinVar (CoGA's release, never the annotation's)
    and MITOMAP parsed independently so aggregate labels like ``Pathogenic/Likely_pathogenic``
    stay ``pathogenic`` and cross-source disagreements yield ``uncertain``."""
    clinvar_sig = _parse_clinical_source(_list_texts(clinvar_classification(clinvar_coga)))
    mitomap_sig = _parse_clinical_source(
        _list_texts(
            _annotation_value(annotation, "mitomap_status", "mitomapClinicalSignificance", "status"),
            _annotation_value(annotation, "classification"),
            _annotation_value(annotation, "variant_status", "variantStatus"),
        )
    )
    return _combine_clinical_significance(clinvar_sig, mitomap_sig)


def _consequence_terms(annotation: dict[str, Any]) -> list[str]:
    """Normalised consequence/effect terms used for client-side filtering.

    VEP-style effects can be joined with ``&``/``,``/``;`` (e.g.
    ``missense_variant&splice_region_variant``); split them into individual
    lower-cased tokens so the UI can match ``synonymous_variant`` reliably.
    """

    raw = _annotation_value(
        annotation,
        "consequence",
        "effect",
        "variant_effect",
        "major_consequence",
        "majorConsequence",
        "most_severe_consequence",
    )
    terms: list[str] = []
    seen: set[str] = set()
    for value in raw if isinstance(raw, list) else [raw]:
        text_value = _text(value)
        if not text_value:
            continue
        for part in re.split(r"[&,;]", text_value):
            token = part.strip().lower().replace(" ", "_")
            if token and token not in seen:
                seen.add(token)
                terms.append(token)
    return terms


def _annotation_source_keys(annotation: dict[str, Any]) -> list[str]:
    interesting = (
        "mitomap",
        "disease",
        "phenotype",
        "haplogroup",
        "gnomad",
        "helix",
        "frequency",
        "consequence",
        "impact",
    )
    return sorted(
        str(key)
        for key in annotation
        if any(token in str(key).lower() for token in interesting)
    )


def _annotation_gene(annotation: dict[str, Any]) -> str | None:
    return _text(_annotation_value(annotation, "gene", "gene_symbol", "symbol", "Gene", "SYMBOL"))


def _consequence_text(annotation: dict[str, Any]) -> str | None:
    return _text(
        _annotation_value(
            annotation,
            "consequence",
            "effect",
            "variant_effect",
            "major_consequence",
            "majorConsequence",
            "most_severe_consequence",
            "HGVSp",
            "hgvsp",
            "HGVSc",
            "hgvsc",
        )
    )


def _gene_key(gene: Any) -> str:
    """A gene compared by name, with or without its ``MT-`` prefix (VEP writes ``MT-ATP6``,
    mtDNA-Server ``ATP6``)."""
    name = str(gene or "").strip().upper()
    return name[3:] if name.startswith("MT-") else name


def _gene_consequences(record: SmallVariantRecord) -> list[MitoGeneConsequenceOut]:
    """Each gene's consequence where the variant lies in two overlapping genes: the most
    severe annotation of each gene (as the primary one is picked), so the other gene's
    consequence is shown too."""
    loci = _position_loci(record.start)
    if len(loci) < 2:
        return []
    annotations = [annotation for annotation in record.annotations if isinstance(annotation, dict)]
    consequences: list[MitoGeneConsequenceOut] = []
    for locus in loci:
        gene = _text(locus.get("gene"))
        if not gene:
            continue
        own = [annotation for annotation in annotations if _gene_key(_annotation_gene(annotation)) == _gene_key(gene)]
        consequences.append(
            MitoGeneConsequenceOut(
                gene=gene,
                consequence=_consequence_text(_select_primary_annotation(own)) if own else None,
                category=_text(locus.get("category")),
            )
        )
    return consequences


def _population(annotation: dict[str, Any], key: str) -> float | None:
    frequencies = annotation.get("population_frequencies")
    return _float(frequencies.get(key)) if isinstance(frequencies, dict) else None


def _annotation_for_record(record: SmallVariantRecord, *, clinvar_coga: ClinvarCogaOut | None) -> MitoDNAVariantAnnotationOut:
    annotation = _primary_annotation(record)
    annotated_gene = _annotation_gene(annotation)
    locus = _position_locus(record.start, annotated_gene)
    gene = annotated_gene or _text(locus.get("gene"))
    consequence = _consequence_text(annotation)
    consequence_terms = _consequence_terms(annotation)
    gnomad_af = _float(
        _annotation_value(
            annotation,
            "gnomad_af",
            "gnomadAf",
            "gnomad_genomes_af",
            "gnomadGenomesAf",
        )
    )
    disorders = _list_texts(
        _annotation_value(annotation, "disease", "diseases", "associated_disease"),
        _annotation_value(annotation, "mitomap_disease", "mitomapDisorder", "disorder"),
        _annotation_value(annotation, "phenotype", "phenotypes", "clinical_phenotype"),
    )
    polymorphism_notes = _list_texts(
        _annotation_value(annotation, "polymorphism", "polymorphism_notes"),
        _annotation_value(annotation, "population_frequency", "frequency", "helix_af", "gnomad_af"),
    )
    return MitoDNAVariantAnnotationOut(
        region=str(locus.get("region") or gene or "mitochondrial genome"),
        gene=gene,
        consequence=consequence,
        consequence_terms=consequence_terms,
        gnomad_af=gnomad_af,
        gnomad_mt_af_hom=_population(annotation, "gnomad_mt_af_hom"),
        gnomad_mt_af_het=_population(annotation, "gnomad_mt_af_het"),
        gnomad_mt_max_hl=_float(_annotation_value(annotation, "gnomad_mt_max_hl")),
        helix_af_hom=_float(_annotation_value(annotation, "helix_af")),
        helix_af_het=_float(_annotation_value(annotation, "helix_af_het")),
        gene_consequences=_gene_consequences(record),
        category=_text(locus.get("category")),
        clinical_significance=_clinical_significance(annotation, clinvar_coga),
        clinvar_coga=clinvar_coga,
        disorders=disorders,
        polymorphism_notes=polymorphism_notes,
        mitomap_query=_mitomap_query(record),
        mitomap_url=_mitomap_url(record),
        source_keys=_annotation_source_keys(annotation),
    )


def _alt_depth(call: SmallVariantCall) -> int | None:
    if len(call.ad) > 1:
        return sum(value for value in call.ad[1:] if value is not None)
    return None


def _read_depth(call: SmallVariantCall) -> int | None:
    if call.dp is not None:
        return int(call.dp)
    depths = [int(value) for value in call.ad if value is not None]
    if depths:
        return sum(depths)
    return None


def _allele_fraction(call: SmallVariantCall) -> float | None:
    af_values = [float(value) for value in call.af if value is not None]
    if af_values:
        return max(af_values)
    depth = _read_depth(call)
    alt_depth = _alt_depth(call)
    if depth and alt_depth is not None:
        return alt_depth / depth
    return None


def _zygosity(call: SmallVariantCall) -> MitoZygosity:
    af = _allele_fraction(call)
    if af is not None:
        if af >= HOMOPLASMY_THRESHOLD:
            return "homoplasmic"
        if af >= HETEROPLASMY_THRESHOLD:
            return "heteroplasmic"
        if af > 0:
            return "low_level"
        return "reference"
    genotype_class = classify_genotype(call.gt)
    if genotype_class == NO_CALL:
        return "no_call"
    if genotype_class == HOM_ALT:  # "1", "1/1", and a "2/2" at a multi-allelic site
        return "homoplasmic"
    if genotype_class == HET:
        return "heteroplasmic"
    return "reference"


def _call_display(call: SmallVariantCall) -> str:
    zygosity = _zygosity(call)
    af = _allele_fraction(call)
    if af is not None:
        return f"{af * 100:.1f}%"
    if zygosity == "reference":
        return "ref"
    if zygosity == "no_call":
        return "no-call"
    return call.gt or zygosity.replace("_", " ")


def _member_meta(context: FamilyMetadataContext) -> dict[str, dict[str, Any]]:
    return {
        sample_id: {
            "person_id": context.people.samples_of(sample_id)[0],
            "role": row.get("role"),
            "affected": is_affected(row.get("clinical_status")),
            "sex": row.get("sex"),
        }
        for row in context.sample_rows
        if (sample_id := str(row.get("sample_id") or "").strip())
    }


def _call_out(
    call: SmallVariantCall,
    *,
    member_by_sample: dict[str, dict[str, Any]],
    maternal_line_members: frozenset[str] = frozenset(),
) -> MitoDNAVariantSampleCallOut:
    meta = member_by_sample.get(call.sample, {})
    return MitoDNAVariantSampleCallOut(
        sample=call.sample,
        person_id=meta.get("person_id") or call.sample,
        maternal_line=call.sample in maternal_line_members,
        role=meta.get("role"),
        affected=meta.get("affected"),
        sex=meta.get("sex"),
        genotype=call.gt,
        allele_fraction=_allele_fraction(call),
        depth=_read_depth(call),
        alt_depth=_alt_depth(call),
        zygosity=_zygosity(call),
        display=_call_display(call),
    )


def _has_alt_call(call: MitoDNAVariantSampleCallOut | None) -> bool:
    return call is not None and call.zygosity in {"homoplasmic", "heteroplasmic", "low_level"}


MaternalTransmission = Literal[
    "maternal_shared",
    "maternal_not_observed",
    "mother_not_assessed",
    "no_proband",
    "maternal_only",
    "father_only",
    "family_private",
    "no_alt_calls",
]


@dataclass(frozen=True, slots=True)
class _MaternalLine:
    """The samples whose calls place a variant in the proband's maternal line, empty without a
    proband (``_maternal_line``)."""

    # The proband, a person: their every sample, each tissue's.
    proband: Person = ()
    # The samples of the mother and of the father the pedigree links to the proband.
    mothers: frozenset[str] = frozenset()
    fathers: frozenset[str] = frozenset()
    # The samples of every child of that mother, the proband's among them.
    children: frozenset[str] = frozenset()
    # Every sample in the proband's matrilineal lineage (connected via mother-child edges).
    members: frozenset[str] = frozenset()


def _maternal_line(context: FamilyMetadataContext, samples: Sequence[MitoDNASampleOut] | None = None) -> _MaternalLine:
    """The proband's maternal line. mtDNA passes from a mother to each of her children, so the
    calls that decide transmission are those of the proband's mother and father and of the children:
    the proband and every member the pedigree gives the same mother. ``members`` spans the full
    matrilineal connected component via mother-child edges (excluding fathers and paternal relatives).

    The proband is a person (``FamilyMetadataContext.people``): a variant in one of their tissues
    is theirs, with or without a mother in the pedigree. The parents are the ones the pedigree
    links to the proband (read by ``_parent_child_links`` as the de novo mode reads them, per
    person), not the members with the role "mother" or "father": a PED import gives everyone
    with a child that role, so a paternal grandmother who carried the variant would read as a
    carrier mother."""
    if samples is not None:
        proband_sample = next((sample.sample_id for sample in samples if sample.role == "proband"), None)
    else:
        proband_sample = next(
            (
                str(row.get("sample_id") or "").strip()
                for row in context.sample_rows
                if row.get("role") == "proband" and str(row.get("sample_id") or "").strip()
            ),
            None,
        )
    if proband_sample is None:
        return _MaternalLine()
    proband = context.people.samples_of(proband_sample)
    links = links_per_person(_parent_child_links(context), same_individual_pairs(context.relationship_rows))
    mothers = frozenset(parent for child, parent, role in links if child in proband and role == "mother")
    siblings = (child for child, parent, role in links if role == "mother" and parent in mothers)
    mother_adj: dict[str, set[str]] = {}
    for child, parent, role in links:
        if role != "mother":
            continue
        mother_adj.setdefault(child, set()).add(parent)
        mother_adj.setdefault(parent, set()).add(child)
    visited: set[str] = set(proband)
    queue: deque[str] = deque(proband)
    while queue:
        current = queue.popleft()
        for neighbor in mother_adj.get(current, ()):
            for sample_id in context.people.samples_of(neighbor):
                if sample_id not in visited:
                    visited.add(sample_id)
                    queue.append(sample_id)
    return _MaternalLine(
        proband=proband,
        mothers=mothers,
        fathers=frozenset(parent for child, parent, role in links if child in proband and role == "father"),
        children=frozenset({*proband, *siblings}),
        members=frozenset(visited),
    )


def _maternal_transmission(
    calls: dict[str, MitoDNAVariantSampleCallOut],
    line: _MaternalLine,
    mtdna_samples: set[str] | None = None,
) -> MaternalTransmission:
    """How the variant sits in the proband's maternal ``line``.

    "Not seen in mother" needs a mother who was looked at: one the pedigree links to the
    proband, with mtDNA data (``mtdna_samples``: members with a chrM coverage track of read
    depth or call depth; None trusts every member) and not a no-call at this site. Without
    one -- a singleton, a father-child duo, a mother whose mtDNA was not sequenced -- the
    proband's variant is ``mother_not_assessed``, not read as not seen in her. Without
    a proband (a couple in carrier screening) there is no maternal line to read:
    ``no_proband``.
    """
    mother_alt = any(_has_alt_call(calls.get(sample_id)) for sample_id in line.mothers)
    father_alt = any(_has_alt_call(calls.get(sample_id)) for sample_id in line.fathers)
    child_alt = any(_has_alt_call(calls.get(sample_id)) for sample_id in line.children)
    any_alt = any(_has_alt_call(call) for call in calls.values())
    if not any_alt:
        return "no_alt_calls"
    if not line.proband:
        return "no_proband"
    if child_alt and mother_alt:
        return "maternal_shared"
    if child_alt and not mother_alt:
        mother_assessed = any(
            (mtdna_samples is None or mother in mtdna_samples)
            and (calls.get(mother) is None or calls[mother].zygosity != "no_call")
            for mother in line.mothers
        )
        return "maternal_not_observed" if mother_assessed else "mother_not_assessed"
    if mother_alt and not child_alt:
        return "maternal_only"
    if father_alt and not mother_alt and not child_alt:
        return "father_only"
    return "family_private"


def _variant_out(
    record: SmallVariantRecord,
    *,
    member_by_sample: dict[str, dict[str, Any]],
    line: _MaternalLine,
    clinvar_coga: ClinvarCogaOut | None,
    mtdna_samples: set[str] | None = None,
) -> MitoDNAVariantOut:
    calls = {
        call.sample: _call_out(
            call,
            member_by_sample=member_by_sample,
            maternal_line_members=line.members,
        )
        for call in record.calls
        if call.sample in member_by_sample
    }
    label = f"m.{record.start}{record.ref}>{record.alt}"
    return MitoDNAVariantOut(
        variant_id=record.variant_id,
        position=record.start,
        ref=record.ref,
        alt=record.alt,
        label=label,
        type=_variant_type(record.ref, record.alt),
        rsid=record.rsid,
        annotation=_annotation_for_record(record, clinvar_coga=clinvar_coga),
        calls=calls,
        maternal_transmission=_maternal_transmission(calls, line, mtdna_samples),
    )


def _dedupe_records(records: Iterable[SmallVariantRecord]) -> list[SmallVariantRecord]:
    deduped: dict[str, SmallVariantRecord] = {}
    for record in records:
        deduped.setdefault(record.variant_id, record)
    return sorted(deduped.values(), key=lambda record: (record.start, record.ref, record.alt, record.variant_id))


async def _fetch_mt_records(context: FamilyMetadataContext, *, annotated: bool = True) -> list[SmallVariantRecord]:
    """The family's chrM small variants; without ``annotated``, their calls alone, which is
    what a count of them reads."""
    if not context.assembly_name:
        return []
    filters = SmallVariantQueryFilters(
        page=1,
        page_size=MAX_MTDNA_VARIANTS,
        chromosome="MT",
    )
    return _dedupe_records(
        await _fetch_small_variant_rows(
            context,
            filters,
            panel_constraints=PanelFilterConstraints(),
            limit=MAX_MTDNA_VARIANTS,
            annotated=annotated,
        )
    )


async def _fetch_mt_structural_variants(context: FamilyMetadataContext) -> list[StructuralVariantRecord]:
    """The family's chrM SVs through the SV view's project- and member-scoped read, with their
    annotations, which hold each sample's heteroplasmy."""
    if not context.assembly_name:
        return []
    records = await _fetch_structural_variant_rows(
        context,
        StructuralVariantQueryFilters(page=1, page_size=MAX_MTDNA_VARIANTS, chromosome="MT"),
        limit=MAX_MTDNA_VARIANTS,
    )
    return await _with_structural_annotations(context, records)


def _structural_variant_out(
    record: StructuralVariantRecord,
    *,
    member_by_sample: dict[str, dict[str, Any]],
) -> MitoDNAStructuralVariantOut:
    heteroplasmy_by_sample = {
        str(annotation.get("sample")): _float(annotation.get("heteroplasmy"))
        for annotation in record.annotations
        if annotation.get("sample")
    }
    length = abs(record.sv_len) if record.sv_len is not None else None
    if length is None and record.end > record.start:
        length = record.end - record.start
    return MitoDNAStructuralVariantOut(
        variant_id=record.variant_id,
        sv_type=record.sv_type,
        start=record.start,
        end=record.end,
        length=length,
        genes=list(record.gene_symbols),
        source=record.source,
        filters=list(record.filters),
        calls={
            call.sample: MitoDNAStructuralVariantCallOut(
                sample=call.sample,
                role=member_by_sample.get(call.sample, {}).get("role"),
                genotype=call.gt,
                heteroplasmy=heteroplasmy_by_sample.get(call.sample),
                read_support=call.read_support,
            )
            for call in record.calls
        },
    )


def _coverage_from_rows(rows: Sequence[dict[str, Any]], source: str) -> MitoDNACoverageOut:
    """A sample's chrM coverage from the rows of its one coverage track of read depth, stored
    under ``source`` (``_coverage_by_sample``), named after that track.

    A row is stored as a BED line states it, half-open and 0-based: it covers the
    ``end - start`` bases from ``start``, cut to chrM's length, and a row that covers no base
    of chrM counts for nothing: a row counted one base more would have a per-base track read
    about twice its breadth, and a row past chrM's end one base. The mean depth is over the
    bases the rows cover. The breadth is the share of chrM's bases a row gives a depth above
    0: a coverage BED's row of depth 0 counts no more than the bins without reads that
    HiFiCNV's track leaves out (``skip_zero``), not as covered.
    """
    if not rows:
        return MitoDNACoverageOut()
    weighted_total = 0.0
    measured_bases = 0
    covered_bases = 0
    values: list[float] = []
    for row in rows:
        value = _float(row.get("value"))
        if value is None:
            continue
        start = max(_int(row.get("start")) or 0, 0)
        end = min(_int(row.get("end")) or 0, MT_GENOME_LENGTH)
        width = end - start
        if width <= 0:
            continue
        measured_bases += width
        weighted_total += value * width
        if value > 0:
            covered_bases += width
        values.append(value)
    if not values:
        return MitoDNACoverageOut(regions=len(rows))
    return MitoDNACoverageOut(
        mean_depth=weighted_total / measured_bases,
        min_depth=min(values),
        max_depth=max(values),
        breadth=min(covered_bases / MT_GENOME_LENGTH, 1.0),
        source=coverage_track_label(source),
        regions=len(rows),
    )


async def _mt_coverage_tracks(
    session: AsyncSession, context: FamilyMetadataContext
) -> dict[str, SampleCoverageTracks]:
    """Sample name → its chrM coverage tracks and what each holds.

    A sample's coverage can come from several callers, and only some hold read depth
    (``coverage_read_depth``): a coverage BED declared as read depth, and a HiFiCNV depth
    track stored as read. WisecondorX's and QDNAseq's bins and HiFiCNV's normalised depth
    are log2 ratios, and merged with depths they would give a mean chrM depth that is
    neither; a coverage BED that does not declare what it holds is of unknown kind. A sample without a
    depth track has its calls' depth as its coverage, as without any track.
    """
    if not context.assembly_name or not context.sample_uuid_to_name:
        return {}
    return await coverage_tracks_by_sample(
        session,
        assembly_name=context.assembly_name,
        family_uuid=context.family_uuid,
        sample_uuid_to_name=context.sample_uuid_to_name,
        chromosomes=MT_CHROMOSOMES,
    )


def _mt_depth_sources(tracks: dict[str, SampleCoverageTracks]) -> dict[str, str]:
    """Sample name → its chrM coverage track of read depth; a sample without one is left out."""
    return {
        sample_name: source
        for sample_name, sample_tracks in tracks.items()
        if (source := sample_tracks.depth_source) is not None
    }


def _not_read_as_depth_notes(tracks: dict[str, SampleCoverageTracks]) -> list[str]:
    """A note for each chrM coverage track not read as depth, with the reason: a
    log2 ratio, or a coverage BED that does not declare what it holds. The page shows them
    with the family's QC notes, so a mean depth from the calls, or none, says why."""
    return [
        not_read_as_depth_note(sample_name, source, content)
        for sample_name, sample_tracks in sorted(tracks.items())
        for source, content in sample_tracks.not_read_as_depth()
    ]


async def _has_mt_coverage(session: AsyncSession, context: FamilyMetadataContext) -> bool:
    """Cheap presence check: does a sample have a chrM coverage track of read depth?

    Used by the count-only path so the family dashboard can decide whether to show the
    mtDNA workspace without streaming the coverage track (up to tens of thousands of
    interval rows): one query for the sources with chrM rows, and one for their records.
    It counts the tracks the full response reads (``_coverage_by_sample``), so the two
    agree on whether a family has coverage.
    """
    return bool(_mt_depth_sources(await _mt_coverage_tracks(session, context)))


async def _coverage_by_sample(
    session: AsyncSession, context: FamilyMetadataContext
) -> tuple[dict[str, MitoDNACoverageOut], list[str]]:
    """Each sample's chrM coverage from its one coverage track of read depth
    (``_mt_depth_sources``), a sample without one left out; and a note for each chrM coverage
    track not read as depth, with the reason (``_not_read_as_depth_notes``)."""
    tracks = await _mt_coverage_tracks(session, context)
    notes = _not_read_as_depth_notes(tracks)
    depth_sources = _mt_depth_sources(tracks)
    if not depth_sources or not context.assembly_name:
        return {}, notes
    assembly_name = context.assembly_name
    samples = [
        (sample_name, context.sample_name_to_uuid[sample_name], source)
        for sample_name, source in depth_sources.items()
        if sample_name in context.sample_name_to_uuid
    ]
    fetched = await asyncio.gather(
        *(
            fetch_interval_track_rows(
                assembly_name,
                family_uuid=context.family_uuid,
                sample_uuid=sample_uuid,
                track_type=COVERAGE_TRACK_TYPE,
                chromosomes=MT_CHROMOSOMES,
                source=source,
                limit=MAX_MT_COVERAGE_ROWS,
            )
            for _sample_name, sample_uuid, source in samples
        )
    )
    return {
        sample_name: _coverage_from_rows(rows, source)
        for (sample_name, _sample_uuid, source), rows in zip(samples, fetched)
        if rows
    }, notes


def _sample_variant_depth_coverage(records: Sequence[SmallVariantRecord]) -> dict[str, MitoDNACoverageOut]:
    depths: dict[str, list[int]] = {}
    for record in records:
        for call in record.calls:
            depth = _read_depth(call)
            if depth is not None:
                depths.setdefault(call.sample, []).append(depth)
    return {
        sample: MitoDNACoverageOut(
            mean_depth=sum(values) / len(values),
            min_depth=min(values),
            max_depth=max(values),
            source="variant calls",
            regions=len(values),
        )
        for sample, values in depths.items()
        if values
    }


def _sample_haplogroup(metadata: dict[str, Any]) -> str | None:
    """The haplogroup the import took from the sample's mtDNA-Server calls
    (``mtdna.haplogroup``), else the one the package manifest gives the sample."""
    return _text(
        _nested(
            metadata,
            ("mtdna", "haplogroup"),
            ("package_sample_metadata", "mtdna", "haplogroup"),
            ("package_sample_metadata", "haplogroup"),
        )
    )


def _sample_contamination(metadata: dict[str, Any]) -> float | None:
    return _float(_nested(metadata, ("package_sample_metadata", "mtdna", "contamination")))


def _explicit_qc_status(metadata: dict[str, Any]) -> str | None:
    status = _text(_nested(metadata, ("package_sample_metadata", "mtdna", "qc_status")))
    if not status:
        return None
    normalized = status.strip().lower()
    if normalized in {"pass", "passed", "ok"}:
        return "pass"
    if normalized in {"fail", "failed", "error"}:
        return "fail"
    if normalized in {"warn", "warning", "review"}:
        return "warn"
    if normalized in {"skip", "skipped", "not_run", "not run", "n/a"}:
        return "skip"
    return None


def _qc_notes(metadata: dict[str, Any]) -> list[str]:
    return _list_texts(_nested(metadata, ("package_sample_metadata", "mtdna", "qc_notes")))


def _sample_qc(
    metadata: dict[str, Any],
    coverage: MitoDNACoverageOut,
    thresholds: dict[str, dict[str, float | None]] | None = None,
) -> MitoDNAQcOut:
    """Mitochondrial QC verdict for one sample.

    The depth and contamination cut-offs come from the QC threshold profiles (**Admin →
    Sequencing QC Thresholds**, metric keys ``mtdna.mean_depth`` and ``mtdna.contamination``;
    each bound from the profile of the analysis that holds the mtDNA calls, else the family's,
    else the default: ``_mtdna_analysis``), not from constants: a QC cut-off is lab configuration, and
    one hard-coded here while every other cut-off is admin-settable would mean two
    mitochondrial-depth rules, one of them invisible and unchangeable.

    With no cut-off configured a metric contributes nothing — the sample is not claimed
    to pass on account of a gate that does not exist.
    """
    notes = _qc_notes(metadata)
    contamination = _sample_contamination(metadata)
    explicit_status = _explicit_qc_status(metadata)
    mean_depth = coverage.mean_depth if coverage.mean_depth is not None else _float(
        _nested(metadata, ("package_sample_metadata", "mtdna", "mean_depth"))
    )
    min_mean_depth = coverage.min_depth if coverage.min_depth is not None else _float(
        _nested(metadata, ("package_sample_metadata", "mtdna", "min_mean_depth"))
    )
    configured = thresholds or {}
    status: MitoQcStatus = "skip"
    if explicit_status == "pass":
        status = "pass"
    elif explicit_status == "warn":
        status = "warn"
    elif explicit_status == "fail":
        status = "fail"
    gated = False

    def _apply(
        metric_key: str,
        value: float | None,
        direction: Literal["higher_is_worse", "lower_is_worse"],
        describe,
    ) -> None:
        nonlocal status, gated
        bounds = configured.get(metric_key) or {}
        warn_value = bounds.get("warn_value")
        error_value = bounds.get("error_value")
        verdict = evaluate_metric(
            value,
            direction=direction,
            warn_value=warn_value,
            error_value=error_value,
        )
        if verdict == "skip":
            return
        gated = True
        if verdict == "fail":
            status = "fail"
            notes.append(describe(error_value))
        elif verdict == "warn":
            if status != "fail":
                status = "warn"
            notes.append(describe(warn_value))

    _apply(
        "mtdna.contamination",
        contamination,
        "higher_is_worse",
        lambda bound: f"Contamination estimate is at or above the configured limit of {bound}.",
    )
    _apply(
        "mtdna.mean_depth",
        mean_depth,
        "lower_is_worse",
        lambda bound: f"Mean mtDNA depth is below the configured limit of {bound}x.",
    )
    if status == "skip" and gated:
        status = "pass"
    return MitoDNAQcOut(
        status=status,
        notes=list(dict.fromkeys(notes)),
        contamination=contamination,
        mean_depth=mean_depth,
        min_mean_depth=min_mean_depth,
    )


def _sample_outs(
    context: FamilyMetadataContext,
    *,
    records: Sequence[SmallVariantRecord],
    coverage_map: dict[str, MitoDNACoverageOut],
    qc_thresholds: dict[str, dict[str, float | None]] | None = None,
    maternal_line_members: frozenset[str] = frozenset(),
) -> list[MitoDNASampleOut]:
    variant_depth_map = _sample_variant_depth_coverage(records)
    samples: list[MitoDNASampleOut] = []
    for row in context.sample_rows:
        sample_id = str(row.get("sample_id") or "").strip()
        if not sample_id:
            continue
        metadata = dict_or_empty(row.get("sample_metadata"))
        coverage = coverage_map.get(sample_id) or variant_depth_map.get(sample_id) or MitoDNACoverageOut()
        samples.append(
            MitoDNASampleOut(
                sample_id=sample_id,
                person_id=context.people.samples_of(sample_id)[0],
                maternal_line=sample_id in maternal_line_members,
                role=row.get("role"),
                affected=is_affected(row.get("clinical_status")),
                sex=row.get("sex"),
                haplogroup=_sample_haplogroup(metadata),
                coverage=coverage,
                qc=_sample_qc(metadata, coverage, qc_thresholds),
            )
        )
    return samples


def _family_qc_notes(
    samples: Sequence[MitoDNASampleOut],
    variants: Sequence[MitoDNAVariantOut],
    coverage_notes: Sequence[str] = (),
) -> list[str]:
    notes: list[str] = []
    if not variants:
        notes.append("No MT/chrM small variants are loaded for this family.")
    if not any(sample.haplogroup for sample in samples):
        notes.append("No per-sample mtDNA haplogroup metadata is available.")
    if not any(sample.coverage.mean_depth is not None for sample in samples):
        # A track of log2 ratios (WisecondorX or QDNAseq bins, HiFiCNV's normalised depth),
        # or a coverage BED that does not declare what it holds, is not read as depth
        # (_mt_depth_sources), so "no track" would not be true of it.
        notes.append(
            "No MT coverage track with read depth was found; variant-call depth is used when available."
        )
    # Each chrM coverage track not read as depth, and why: a sample's mean depth
    # then comes from its calls, or there is none.
    notes.extend(coverage_notes)
    if any(sample.qc.status in {"warn", "fail"} for sample in samples):
        notes.append("One or more samples have mtDNA QC warnings.")
    return notes


async def _attach_reviews(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    variants: Sequence[MitoDNAVariantOut],
) -> None:
    """Attach the shared small-variant review (ACMG/tags/notes) to MT variants, and what CoGA's
    other reviews make of each.

    MT variants live in the small-variant store, so their reviews are keyed by
    the same ``variant_id`` and read through the same Postgres review map.
    """

    if not variants:
        return
    variant_ids = [variant.variant_id for variant in variants]
    review_map = await get_small_variant_review_map(
        session, family_uuid=context.family_uuid, variant_ids=variant_ids, scope=context.scope
    )
    earlier_map = await earlier_small_variant_classifications(session, context=context, variant_ids=variant_ids)
    for variant in variants:
        variant.review = review_map.get(variant.variant_id)
        variant.earlier_classifications = earlier_map.get(variant.variant_id)


def _mtdna_analysis(family_metadata: dict[str, Any]) -> str | None:
    """The analysis whose import holds the family's mtDNA calls: the one whose package record, in
    the family's metadata (``FamilyMetadataContext.family_metadata``), lists the mitochondrial
    callsets among the sources it wrote (``mito`` small variants, ``mito_sv`` structural variants).
    Its QC profile judges the ``mtdna.*`` metrics, bound by bound with the family's and the default
    profile (``resolve_analysis_qc_thresholds``), and the page names it. None when no package
    record lists them (no package import, or none with the mitochondrial dataset) or more than one
    does, which leaves the family's profile and the default."""
    analyses = sorted(
        {
            *analyses_writing(family_metadata, "small_variants", MITO_SOURCE),
            *analyses_writing(family_metadata, "structural_variants", MITO_SV_SOURCE),
        }
    )
    return analyses[0] if len(analyses) == 1 else None


async def get_family_mitochondrial_analysis_response(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    count_only: bool = False,
) -> FamilyMitoDNAAnalysisOut:
    records = await _fetch_mt_records(context, annotated=not count_only)
    if count_only:
        # Presence check only: don't stream the full coverage track or build the
        # per-sample / per-variant payloads. Coverage is "present" when a sample
        # carries variant-call depth or a chrM coverage track of read depth — the same
        # two sources `_sample_outs` merges, but probed without reading the track.
        has_coverage = bool(_sample_variant_depth_coverage(records)) or await _has_mt_coverage(
            session, context
        )
        return FamilyMitoDNAAnalysisOut(
            variant_count=len(records),
            has_coverage=has_coverage,
            heteroplasmy_threshold=HETEROPLASMY_THRESHOLD,
            homoplasmy_threshold=HOMOPLASMY_THRESHOLD,
        )
    member_by_sample = _member_meta(context)
    coverage_map, coverage_notes = await _coverage_by_sample(session, context)
    # Resolved once per request, not per sample: the family's mtDNA calls are one analysis's,
    # judged by that analysis's cut-offs, as its sequencing QC is.
    # The analysis read (named, or the one holding the mtDNA calls), else the one whose package
    # record lists the mtDNA calls.
    analysis = context.scope.analysis or _mtdna_analysis(context.family_metadata)
    resolved_thresholds = await resolve_analysis_qc_thresholds(
        session, family_uuid=context.family_uuid, analysis=analysis
    )
    line = _maternal_line(context)
    samples = _sample_outs(
        context,
        records=records,
        coverage_map=coverage_map,
        qc_thresholds=resolved_thresholds["thresholds"],
        maternal_line_members=line.members,
    )
    # Coverage can derive from a coverage track or from variant-call depth, so it
    # is read off the resolved sample outs (same logic the full response uses).
    has_coverage = any(
        sample.coverage.source is not None or sample.coverage.mean_depth is not None
        for sample in samples
    )
    # Members with any mtDNA data: a coverage track of read depth or call depth on some MT
    # record. A track of log2 ratios alone does not count (_mt_depth_sources).
    mtdna_samples = {
        sample.sample_id
        for sample in samples
        if sample.coverage.source is not None or sample.coverage.mean_depth is not None
    }
    # Each variant's ClinVar in CoGA's release, read once for them all (the MT records as chrM).
    coga_values = await clinvar_coga_values(
        await clinvar_coga_read(session, context.assembly_name),
        [(record.chr, record.start, record.ref, record.alt) for record in records],
    )
    variant_rows = [
        _variant_out(
            record,
            member_by_sample=member_by_sample,
            line=line,
            clinvar_coga=clinvar_coga_of(record.alt, None, values),
            mtdna_samples=mtdna_samples,
        )
        for record, values in zip(records, coga_values)
    ]
    await _attach_reviews(session, context=context, variants=variant_rows)
    structural_variants = [
        _structural_variant_out(record, member_by_sample=member_by_sample)
        for record in await _fetch_mt_structural_variants(context)
    ]
    return FamilyMitoDNAAnalysisOut(
        samples=samples,
        variants=variant_rows,
        structural_variants=structural_variants,
        variant_count=len(variant_rows),
        has_coverage=has_coverage,
        qc_notes=_family_qc_notes(samples, variant_rows, coverage_notes),
        heteroplasmy_threshold=HETEROPLASMY_THRESHOLD,
        homoplasmy_threshold=HOMOPLASMY_THRESHOLD,
        analysis_type=analysis,
    )
