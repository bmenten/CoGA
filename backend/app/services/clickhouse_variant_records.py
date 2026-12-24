from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Mapping, Sequence


from .variant_annotation_parser import _spliceai_delta
from .vcf_fields import field_int

if TYPE_CHECKING:
    from .sv_second_hit_partners import SecondHitSv


_KNOWN_ANNOTATION_KEYS = {
    # The ALT a multi-allelic record's annotation is of, served as a field of its own.
    "alt_allele",
    # The annotation's ClinVar (its ClinVar file's or VEP's cache's), which no view shows or uses:
    # a small variant's ClinVar is CoGA's release's (``clinvar_coga.attach_clinvar_coga``).
    "clinvar",
    "clinvar_review_status",
    "clinvar_conditions",
    "clinvar_variation_id",
    "clinvar_allele_id",
    "clinvar_vep_cache",
    "clinvar_from_vep_cache",
    # Served as fields of their own: the NMD prediction and SpliceAI's positions.
    "nmd",
    "spliceai_dp_ag",
    "spliceai_dp_al",
    "spliceai_dp_dg",
    "spliceai_dp_dl",
    # The gnomAD datasets the callset's header declares an allele frequency of
    # (``variant_annotation_parser.GNOMAD_ANNOTATED_KEY``), served as a field of its own.
    "gnomad_annotated",
    "gene",
    "gene_id",
    "gene_symbol",
    "hgnc_symbol",
    "impact",
    "effect",
    "consequence",
    "most_severe_consequence",
    "transcript_id",
    "feature_type",
    "transcript_biotype",
    "hgvsc",
    "hgvsp",
    "hgvsg",
    "canonical",
    "mane_select",
    "mane_plus_clinical",
    # VEP's MANE RefSeq transcript (variant_annotation_parser.MANE_REFSEQ_KEY), served
    # as a field of its own.
    "mane_refseq_id",
    "exon",
    "intron",
    "lof",
    "lof_filter",
    "lof_flags",
    "gnomad_af",
    "gnomad_hom_count",
    "cadd_raw",
    "cadd_phred",
    "revel",
    "sift",
    "polyphen",
    "spliceai_ds_ag",
    "spliceai_ds_al",
    "spliceai_ds_dg",
    "spliceai_ds_dl",
    "spliceai_max",
    "population_frequencies",
    "extra",
    "rsid",
}


# Frozen: a panel's resolution, these regions included, is kept and handed to every
# request that applies the panel (clickhouse_family_panels._fetch_panel_constraints).
@dataclass(frozen=True, slots=True)
class Region:
    chr: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class PanelFilterConstraints:
    genes: tuple[str, ...] = ()
    regions: tuple[Region, ...] = ()


@dataclass(slots=True)
class SmallVariantCall:
    sample: str
    gt: str
    gq: float | None
    dp: int | None
    af: list[float]
    ad: list[int]
    ps: int | None
    # The call's own FILTER values and caller metrics (TLOD, FS, MMQ, ...), kept when the
    # VCF holds this one sample: its record's FILTER and INFO then describe this call alone
    # (a per-sample callset, such as the cfDNA and paternal files of a monogenic NIPT).
    # Empty for a call of a multi-sample VCF, whose FILTER and INFO describe the site, unless
    # the file is read for this sample alone, or another file's calls joined its row
    # (``small_variant_entry_rewrite``): its record's FILTER and QUAL are then kept.
    filters: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SmallSegregationFlags:
    """Which single-variant inheritance modes a variant fits in its family, as the SQL decides
    them (``_small_segregation_flag_columns``), with the clauses the search's inheritance
    filter applies: one definition of each mode."""

    de_novo_dominant: bool
    dominant_incomplete_penetrance: bool
    recessive_homozygous: bool
    x_linked: bool


# A stored annotation set: the variant's key, the annotation version and the set's hash.
AnnotationSetIdentity = tuple[int, str, int]


def annotation_set_identity(
    variant_key: int | None, annotation_version: str | None, annotation_set_hash: int | None
) -> AnnotationSetIdentity | None:
    """The stored annotation set a row names; none for a row stored without one."""
    if variant_key is None or annotation_set_hash is None:
        return None
    return (int(variant_key), str(annotation_version or "current"), int(annotation_set_hash))


@dataclass(slots=True)
class SmallVariantRecord:
    variant_key: int | None
    variant_id: str
    chr: str
    start: int
    end: int
    ref: str
    alt: str
    source: str | None
    rsid: str | None
    filters: list[str]
    gene_symbols: list[str]
    annotations: list[dict[str, Any]]
    calls: list[SmallVariantCall]
    # Site-level VCF QUAL (column 6), which the upload path populates; None otherwise.
    qual: float | None = None
    # The inheritance modes the variant fits, when the fetch was asked for them
    # (``_fetch_small_variant_rows(segregation_flags=True)``); None otherwise.
    segregation: SmallSegregationFlags | None = None
    # Its annotation set as stored (the annotation version and the set's hash), by which its
    # transcripts' stored rows are found (``_filter_transcript_matches``); None for a record
    # not read from the store.
    annotation_version: str | None = None
    annotation_set_hash: int | None = None


@dataclass(slots=True)
class SmallVariantCompoundHetPair:
    pair_key: str
    gene: str | None
    gene_id: str | None
    left: SmallVariantRecord
    right: SmallVariantRecord
    # "trans" when the caller placed the two alts on opposite haplotypes of one phase
    # set, or the parents' genotypes trace one to each parent; "unknown" when neither
    # resolves them. Cis pairs are excluded upstream, so they never appear here.
    phase: str = "unknown"
    # How a trans phase was established: "read" (one phase set) or "segregation" (the
    # parents); None while the phase is unknown.
    phase_evidence: str | None = None

    @property
    def records(self) -> tuple[SmallVariantRecord, ...]:
        return self.left, self.right


@dataclass(slots=True)
class SmallVariantSvPair:
    """A small variant and an SV of the family that can be the recessive cause together
    (``small_variant_sv_pairs``)."""

    gene: str | None
    gene_id: str | None
    record: SmallVariantRecord
    sv: SecondHitSv
    # "trans" or "unknown", as for a pair of small variants; "only_copy" is one more evidence for
    # trans: the small variant lies on the only copy the deletion leaves.
    phase: str
    phase_evidence: str | None

    @property
    def records(self) -> tuple[SmallVariantRecord, ...]:
        return (self.record,)


@dataclass(slots=True)
class SmallVariantCompoundHetGene:
    """A gene's compound-het candidates, served as one result: every small variant of its pairs, in
    genomic order, and each pair the search keeps, of two of them or of one and an SV."""

    group_key: str
    gene: str | None
    gene_id: str | None
    records: tuple[SmallVariantRecord, ...]
    pairs: tuple[SmallVariantCompoundHetPair, ...]
    sv_pairs: tuple[SmallVariantSvPair, ...]
    # Per variant id, the parent sample it traces to in every affected individual
    # (``compound_het_phase.hit_origin``); a variant not in it is not traced.
    inherited_from: dict[str, str]


@dataclass(slots=True)
class SmallVariantCarrierGene:
    """A gene of a couple's expanded carrier screen (REQ-CARR-002): every variant the screen
    keeps in it, in the order the search read them, and which partner carries each."""

    group_key: str
    gene: str | None
    gene_id: str | None
    records: tuple[SmallVariantRecord, ...]
    # The couple, each partner as the samples of that person the reading reads.
    partners: tuple[tuple[str, ...], tuple[str, ...]]
    # Per partner, the ids of the gene's variants that partner carries.
    carried: tuple[frozenset[str], frozenset[str]]
    # Both partners carry a variant in the gene.
    both_partners: bool
    # A variant of the gene lies on chrX outside the pseudo-autosomal regions.
    x_linked: bool


@dataclass(slots=True)
class StructuralVariantCall:
    sample: str
    gt: str
    qual: float | None
    read_support: int | None
    filter: str | None
    # Phase set (PS) for read-based cis/trans against a phased SNV; None when unphased.
    phase_set: int | None = None
    # Copy number (FORMAT/CN) for depth-based CNV callers. GT alone cannot distinguish
    # a 3-copy from a 6-copy duplication, and the ClinGen CNV dosage scoring needs the
    # actual copy number. None for callers that do not report one.
    copy_number: int | None = None


@dataclass(frozen=True, slots=True)
class RelativeSvCall:
    """A relative's own call of the SV, which their caller placed a little apart and so under an ID of
    its own (``sv_parent_evidence``)."""

    sample: str
    variant_id: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ParentSvDepth:
    """The median log2 ratio of the bins a parent's sample has over a child's CNV, and how many there
    are; no ratio where it is not measured (``sv_parent_evidence``)."""

    log2: float | None = None
    bins: int = 0


@dataclass(slots=True)
class StructuralVariantRecord:
    variant_key: int | None
    variant_id: str
    chr: str
    start: int
    end: int
    sv_type: str
    source: str | None
    remote_chr: str | None
    remote_start: int | None
    # Written by the write paths (the details-table remoteEnd) and read back by the storage
    # read they rewrite from (StoredStructuralVariantRow). The family view does not fetch
    # it (never surfaced by _structural_variant_out), so view-built records leave it None.
    remote_end: int | None
    sv_len: int | None
    filters: list[str]
    gene_symbols: list[str]
    annotations: list[dict[str, Any]]
    calls: list[StructuralVariantCall]
    # What the family shows of the SV beside ``calls``: the relatives' calls of it under another ID,
    # which the readers that show or judge its inheritance read of the parents and the SV→gene index of
    # everyone (``sv_parent_evidence``), and the parents' depth over it by sample.
    relative_calls: tuple[RelativeSvCall, ...] = ()
    parent_depths: Mapping[str, ParentSvDepth] = field(default_factory=dict)


@dataclass(slots=True)
class StoredStructuralVariantRow:
    """One live row of a family's ``SV/entries`` exactly as stored, with its details.

    A write path that rewrites a family's SVs to change one sample's calls (the per-sample
    upload, the admin per-sample delete) starts from these rather than from the family
    view, so everything it does not mean to change is written back as it was: the project
    the row is written under, every call (samples the view does not show included, under
    the sample id they were stored with), each call's phase set and copy number, the
    genotype as stored, and the breakend's remote end.
    """

    project_id: str
    record: StructuralVariantRecord


# What separates the terms of a ClinVar value (``_status_terms``) and of a consequence
# (``_annotation_terms``), compiled once: they are read for every ClinVar record and every
# annotation stored.
_STATUS_TERM_SEPARATORS = re.compile(r"[,;&|/]+")
_ANNOTATION_TERM_SEPARATORS = re.compile(r"[,|&;/]+")


def _casefold(value: Any) -> str:
    return str(value or "").strip().casefold()


def _contains_casefold(value: Any, needle: str | None) -> bool:
    if not needle:
        return True
    return _casefold(needle) in _casefold(value)


def _normalized_status_term(value: Any) -> str:
    return " ".join(_casefold(value).replace("_", " ").split())


# The ClinVar significances that keep a variant past the consequence, in-silico and frequency
# filters when the search asks for it (``clinvar_pathogenic_override``), as the ClickHouse filter
# reads them (``small_variant_annotation_filters._small_annotation_filter_condition``).
CLINVAR_OVERRIDE_TERMS: tuple[str, ...] = ("Pathogenic", "Likely_pathogenic")

# ClinVar's conflict as the import stores it (``_status_terms``), in either wording ClinVar uses.
CLINVAR_CONFLICT_TERMS: tuple[str, ...] = (
    _normalized_status_term("Conflicting_classifications_of_pathogenicity"),
    _normalized_status_term("Conflicting_interpretations_of_pathogenicity"),
)

# ClinVar's qualifier of a classification whose carriers often do not show the disorder
# ("Pathogenic,_low_penetrance", "Likely_pathogenic,_low_penetrance"), as the import stores it.
CLINVAR_LOW_PENETRANCE_TERM = _normalized_status_term("low_penetrance")
# ClinVar's risk alleles, which raise the risk of a disorder rather than cause it, as stored.
CLINVAR_RISK_ALLELE_TERMS: tuple[str, ...] = tuple(
    _normalized_status_term(term)
    for term in ("Established_risk_allele", "Likely_risk_allele", "Uncertain_risk_allele")
)

# The ClinVar filter's options that ClinVar words otherwise, and the stored terms each one
# reads (``_status_filter_terms``): the filter form's "Conflicting classifications" is
# ClinVar's conflict, its "Risk allele" each of ClinVar's risk alleles. Its "Low penetrance"
# is ClinVar's own term.
_CLINVAR_FILTER_OPTION_TERMS: dict[str, tuple[str, ...]] = {
    _normalized_status_term("Conflicting classifications"): CLINVAR_CONFLICT_TERMS,
    _normalized_status_term("Risk allele"): CLINVAR_RISK_ALLELE_TERMS,
}

# The transcripts *MANE only* keeps: MANE Select and MANE Plus Clinical. Each flag is an
# annotation key and a column of the ``annotations`` table; the ``annotation_index`` holds
# it per variant as ``has_<flag>``. The family search, in SQL and in Python, and the
# Variant Explorer read this one list, so they cannot disagree on a variant whose MANE
# transcript is MANE Plus Clinical.
MANE_ONLY_TRANSCRIPT_FLAGS: tuple[str, ...] = ("mane_select", "mane_plus_clinical")


def mane_only_condition(column_prefix: str) -> str:
    """*MANE only* as a ClickHouse condition: one of the MANE flags is set.

    ``column_prefix`` precedes each flag's name: ``"a."`` for a transcript row of the
    ``annotations`` table, ``"ai.has_"`` for a variant row of the ``annotation_index``.
    """
    columns = (f"{column_prefix}{flag}" for flag in MANE_ONLY_TRANSCRIPT_FLAGS)
    return f"({' OR '.join(columns)})"


def _status_terms(value: Any) -> set[str]:
    """Normalised status terms of a ClinVar value, as a ClinVar release stores them for the SQL
    to read (``classification_terms``, ``clinvar_vcf``).

    Multiple values are separated by ``,`` ``;`` ``&`` ``|`` or ``/``. The ``/`` is
    ClinVar's own aggregate form (``Pathogenic/Likely_pathogenic``,
    ``Benign/Likely_benign``) as carried in CLNSIG: without splitting it, such a variant
    would match neither a "Pathogenic" / "Likely pathogenic" filter nor the ClinVar P/LP
    override.
    """
    if isinstance(value, (list, tuple, set)):
        terms: set[str] = set()
        for item in value:
            terms.update(_status_terms(item))
        return terms
    return {
        normalized
        for part in _STATUS_TERM_SEPARATORS.split(str(value or ""))
        if (normalized := _normalized_status_term(part))
    }


def clinvar_low_penetrance(classification: str | None) -> bool:
    """Whether a ClinVar classification is qualified with low penetrance: a carrier without the
    disorder is expected, which the ranking's segregation weight reads."""
    return CLINVAR_LOW_PENETRANCE_TERM in _status_terms(classification)


def _status_filter_terms(values: Sequence[str]) -> tuple[str, ...]:
    """The stored terms (``_status_terms``) a ClinVar filter's values match: each value
    normalised as the import normalises it, an option ClinVar words otherwise as the terms
    it names (``_CLINVAR_FILTER_OPTION_TERMS``)."""
    return tuple(
        dict.fromkeys(
            term
            for value in values
            if (normalized := _normalized_status_term(value))
            for term in _CLINVAR_FILTER_OPTION_TERMS.get(normalized, (normalized,))
        )
    )


def _coerce_float(value: Any) -> float | None:
    if type(value) is float:
        return value
    if value in (None, "", "."):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _call_metrics(value: Any) -> dict[str, float]:
    """A stored call's caller metrics (a ClickHouse map) as name -> float; {} for none."""
    if not isinstance(value, dict):
        return {}
    metrics: dict[str, float] = {}
    for name, raw in value.items():
        number = _coerce_float(raw)
        if number is not None and str(name):
            metrics[str(name)] = number
    return metrics


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return _casefold(value) in {"1", "true", "yes", "y"}


def _annotation_value(annotation: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in annotation:
            return annotation[key]
    extra = annotation.get("extra")
    if isinstance(extra, dict):
        for key in keys:
            if key in extra:
                return extra[key]
    return None


def _annotation_terms(value: Any) -> set[str]:
    if value in (None, "", "."):
        return set()
    if isinstance(value, (list, tuple, set)):
        terms: set[str] = set()
        for item in value:
            terms.update(_annotation_terms(item))
        return terms
    return {
        _casefold(term)
        for term in _ANNOTATION_TERM_SEPARATORS.split(str(value))
        if term.strip() and term.strip() != "."
    }


def _annotation_text(annotation: dict[str, Any], *keys: str) -> str | None:
    value = _annotation_value(annotation, *keys)
    text_value = str(value or "").strip()
    return text_value or None


def _annotation_float(annotation: dict[str, Any], *keys: str) -> float | None:
    return _coerce_float(_annotation_value(annotation, *keys))


def _annotation_int(annotation: dict[str, Any], *keys: str) -> int | None:
    return field_int(_annotation_value(annotation, *keys))


def _annotation_bool(annotation: dict[str, Any], *keys: str) -> bool:
    return _coerce_bool(_annotation_value(annotation, *keys))


def _annotation_rank(annotation: dict[str, Any]) -> tuple[int, int, int]:
    impact_order = {"HIGH": 4, "MODERATE": 3, "MEDIUM": 3, "LOW": 2, "MODIFIER": 1}
    return (
        1 if _annotation_bool(annotation, "mane_select") else 0,
        1 if _annotation_bool(annotation, "canonical") else 0,
        impact_order.get(
            _casefold(_annotation_text(annotation, "impact") or "").upper(),
            0,
        ),
    )


def _annotation_population_frequencies(annotation: dict[str, Any]) -> dict[str, float]:
    payload = _annotation_value(annotation, "population_frequencies")
    result: dict[str, float] = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            parsed = _coerce_float(value)
            if parsed is not None:
                result[str(key)] = parsed
    for key in ("gnomad_exomes_af", "gnomad_genomes_af", "gnomad_popmax_af", "topmed_af"):
        parsed = _annotation_float(annotation, key)
        if parsed is not None:
            result[key] = parsed
    return result


def _annotation_gnomad_annotated(annotation: dict[str, Any]) -> list[str]:
    """The gnomAD datasets whose allele frequency the header of the annotation's callset
    declares (``variant_annotation_parser.GNOMAD_ANNOTATED_KEY``); none when it declares none."""
    value = annotation.get("gnomad_annotated")
    return [str(dataset) for dataset in value] if isinstance(value, list) else []


# The fields the gnomAD allele frequency is read from, as a reviewer names them.
_GNOMAD_AF_LABELS = {
    "gnomad_af": "gnomAD",
    "gnomad_exomes_af": "gnomAD exomes",
    "gnomad_genomes_af": "gnomAD genomes",
}


def _annotation_gnomad_af_unread(annotation: dict[str, Any]) -> list[str]:
    """The gnomAD allele-frequency fields of the annotation that list several different values, of
    which none is read, each with its text (``gnomAD genomes 0.2&0.00001``). gnomAD then holds the
    position, and which of the frequencies is the variant's is not known."""
    extra = _annotation_extra(annotation)
    read = _annotation_population_frequencies(annotation)
    return [
        f"{label} {extra[f'{field}_values']}"
        for field, label in _GNOMAD_AF_LABELS.items()
        if f"{field}_values" in extra and field not in read
    ]


def _annotation_extra(annotation: dict[str, Any]) -> dict[str, Any]:
    payload = _annotation_value(annotation, "extra")
    result: dict[str, Any] = payload if isinstance(payload, dict) else {}
    for key, value in annotation.items():
        if key in _KNOWN_ANNOTATION_KEYS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            result.setdefault(key, value)
    return result


def _annotation_gene(annotation: dict[str, Any]) -> str | None:
    return _annotation_text(
        annotation,
        "gene",
        "gene_symbol",
        "hgnc_symbol",
    )


def _annotation_gene_id(annotation: dict[str, Any]) -> str | None:
    return _annotation_text(annotation, "gene_id")


def _annotation_effect(annotation: dict[str, Any]) -> str | None:
    return _annotation_text(
        annotation,
        "effect",
        "consequence",
        "most_severe_consequence",
    )


def _annotation_sift(annotation: dict[str, Any]) -> str | None:
    return _annotation_text(annotation, "sift")


def _annotation_polyphen(annotation: dict[str, Any]) -> str | None:
    return _annotation_text(annotation, "polyphen")


def _annotation_spliceai_max(annotation: dict[str, Any]) -> float | None:
    explicit = _spliceai_delta(_annotation_float(annotation, "spliceai_max"))
    if explicit is not None:
        return explicit
    values = [
        _spliceai_delta(_annotation_float(annotation, "spliceai_ds_ag")),
        _spliceai_delta(_annotation_float(annotation, "spliceai_ds_al")),
        _spliceai_delta(_annotation_float(annotation, "spliceai_ds_dg")),
        _spliceai_delta(_annotation_float(annotation, "spliceai_ds_dl")),
    ]
    present = [value for value in values if value is not None]
    return max(present) if present else None


