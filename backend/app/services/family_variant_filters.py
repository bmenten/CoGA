from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import functools
import math
import re
from typing import TYPE_CHECKING, List

from .genotypes import HET, HOM_ALT, HOM_REF, GenotypeClass, classify_genotype

if TYPE_CHECKING:
    from .structural_variant_inheritance import StructuralInheritanceFilter
    from .variant_list_sort import ListSort, SmallVariantSortColumn, StructuralVariantSortColumn


GENOTYPE_TOKEN_PATTERN = re.compile(r"absent|hom_alt|hom_ref|hom|het|ref|wt|\.\/\.|[0-9.][/|][0-9.]")
# A sample filter names genotype *classes*. Words map to their class; a literal
# genotype such as ``1/1`` stands for its class too, so the UI's Hom group (``1/1|1|1``)
# also matches a haploid ``1`` or a ``2/2``, and its Het group a ``1/2``.
GENOTYPE_ALIASES: dict[str, GenotypeClass] = {
    "het": HET,
    "hom": HOM_ALT,
    "hom_alt": HOM_ALT,
    "ref": HOM_REF,
    "wt": HOM_REF,
    "hom_ref": HOM_REF,
}


class SampleFilterError(ValueError):
    """A sample filter carries a value that cannot be read.

    The app answers it with a 422 naming the value: an unreadable minimum (AF, AD-alt, GQ or
    DP) is neither dropped, which would widen the search without saying so, nor a 500.
    """


@dataclass(slots=True)
class StructuralSampleFilter:
    sample_name: str
    genotype_classes: frozenset[GenotypeClass] = frozenset()
    minimum_quality: float | None = None
    read_support: str | None = None
    filter_text: str | None = None
    include_absent: bool = False


@dataclass(slots=True)
class SmallVariantSampleFilter:
    sample_name: str
    genotype_classes: frozenset[GenotypeClass] = frozenset()
    minimum_genotype_quality: float | None = None
    minimum_depth: int | None = None
    minimum_allele_frequency: float | None = None
    minimum_alt_depth: int | None = None
    include_absent: bool = False
    # Whether the filter is met by any sample of the sample's person (its samples joined by
    # same-individual links, ``FamilyPeople.samples_of``), not by the sample alone.
    person: bool = False


@dataclass(slots=True)
class StructuralVariantQueryFilters:
    page: int
    page_size: int
    chromosome: str | None = None
    start: int | None = None
    end: int | None = None
    # The exact and the minimum length, in bp: what they measure is
    # structural_variant_length_filters_match's to say.
    length: int | None = None
    min_length: int | None = None
    variant_type: str | None = None
    source: str | None = None
    sample_filters: List[str] = field(default_factory=list)
    selected_samples: List[str] = field(default_factory=list)
    remote_chr: str | None = None
    remote_start: int | None = None
    gene: str | None = None
    panel_id: str | None = None
    # Only the SVs over an exon of a protein-coding gene (``sv_gene_location.kept_over_exons``).
    exonic_only: bool = False
    # The SV's inheritance in a child, or that no parent is shown to have passed it on, read from the
    # parents' calls (``structural_variant_inheritance.inheritance_filter_keeps``).
    inheritance: StructuralInheritanceFilter | None = None
    phenotype: str | None = None
    hpo: str | None = None
    moi: str | None = None
    gencc_support: str | None = None
    region_flags: List[str] = field(default_factory=list)
    max_control_af: float | None = None
    max_population_af: float | None = None
    min_pli: float | None = None
    # At most this many other families in CoGA carry the SV (``sv_cohort_recurrence``).
    max_other_families: int | None = None
    # A known CNV syndrome's loss or gain stays above ``max_population_af`` and
    # ``max_other_families`` (``clickhouse_family_sv_rarity``). No effect without either.
    keep_known_cnvs: bool = False
    review_classifications: List[str] = field(default_factory=list)
    review_tags: List[str] = field(default_factory=list)
    exclude_review_tags: List[str] = field(default_factory=list)
    has_notes: bool = False
    overlap: bool = False
    # The column the list is sorted by (``variant_list_sort``); None for its own order.
    sort: ListSort[StructuralVariantSortColumn] | None = None

    def __post_init__(self) -> None:
        # Read every sample filter once, so an unreadable value is refused before any
        # search runs, whichever path the filters take.
        for entry in self.sample_filters:
            parse_structural_sample_filter(entry)


# The structural-variant types that name a translocation, a breakend joining two loci: BND,
# as VCF writes one, and TRA, as older callers do. The SV type filter offers both, and the
# SV ranking scores them alike. A type is stored as its caller wrote it, so it is compared
# in upper case, without surrounding spaces.
TRANSLOCATION_SV_TYPES: frozenset[str] = frozenset({"BND", "TRA"})


def is_translocation_sv_type(sv_type: str | None) -> bool:
    """Whether an SV type names a translocation: ``BND`` or ``TRA``, in any capitals."""
    return (sv_type or "").strip().upper() in TRANSLOCATION_SV_TYPES


def structural_variant_length(*, sv_len: int | None, start: int, end: int) -> int:
    """An SV's length as the SV list shows it: the call's SVLEN as stored, negative for a
    deletion as VCF writes it, or END − POS when the call has no SVLEN. A call written as a
    sequence allele without SVLEN is stored with the length its alleles state, len(ALT) −
    len(REF) (``structural_variant_ingest.record_sv_len``)."""
    return sv_len if sv_len is not None else end - start


def structural_variant_length_filters_match(
    *,
    sv_type: str | None,
    sv_len: int | None,
    start: int,
    end: int,
    length: int | None,
    min_length: int | None,
) -> bool:
    """Whether an SV passes the exact-length (``length``) and minimum-length (``min_length``)
    filters, the one rule of every SV search, track and export that applies them.

    Both measure the length the SV list shows (:func:`structural_variant_length`), as a
    positive number: the call's SVLEN, and END − POS only when it has none. Most callers
    write an insertion with END at its POS and its length in SVLEN; measured as END − POS,
    such an insertion would read as 0 bp, dropped by a minimum and never found by an exact
    length. A call written as a sequence allele without SVLEN, as VCF 4.4 writes one, is
    stored with the length its alleles state, so an insertion is as long as the bases it
    inserts (the owner's decision, 2026-10-14). A translocation
    (:func:`is_translocation_sv_type`) has no length and is never a small event: it passes
    any minimum and matches no exact length, whatever SVLEN or END its caller wrote (the
    owner's decision, 2026-10-13). Another SV without SVLEN whose END is its POS measures
    0 bp, as the list shows it: any minimum above 0 drops it.

    Both filters are read without their sign, as they measure: the list writes a deletion's
    length with a minus sign, and an exact length copied from it (``-5000``) finds that
    deletion.
    """
    if length is None and min_length is None:
        return True
    if is_translocation_sv_type(sv_type):
        return length is None
    measured = abs(structural_variant_length(sv_len=sv_len, start=start, end=end))
    if length is not None and measured != abs(length):
        return False
    return min_length is None or measured >= abs(min_length)


# SIFT and PolyPhen name a prediction, where the other in-silico predictors give a score.
# VEP writes the prediction with its score, ``deleterious(0.01)`` or
# ``probably_damaging(0.998)``, or alone when it is run to write no score; the import stores
# the value as written, trimmed and case-folded (the ``sift`` and ``polyphen`` columns of the
# ``annotations`` table). A SIFT or PolyPhen filter keeps a transcript whose value names the
# prediction the filter names, whatever its score: ``deleterious`` keeps
# ``deleterious(0.01)`` and ``deleterious``, never ``deleterious_low_confidence(0.03)``, which
# the filter form offers as a choice of its own: the filter's text found anywhere in the
# value would have ``deleterious`` keep ``deleterious_low_confidence`` too, and a reading of
# the whole value would not take ``deleterious(0.01)`` for ``deleterious``. The SQL
# condition applies in_silico_prediction_pattern, the filter's one test.
_IN_SILICO_PREDICTION_SCORE = re.compile(r"\([^()]*\)\s*$")
# What separates two predictions in one value, as it separates two terms of a ClinVar value.
_IN_SILICO_PREDICTION_SEPARATOR = "[,;&|/]"


def in_silico_prediction(value: object) -> str:
    """The prediction a SIFT or PolyPhen filter value names: in lower case, without the
    score in parentheses that may follow it, its words joined by one ``_`` whether spaces or
    underscores separate them (``Deleterious low confidence (0.03)`` names
    ``deleterious_low_confidence``). Empty when it names none: a blank value, or a score
    alone."""
    text = _IN_SILICO_PREDICTION_SCORE.sub("", str(value or "").casefold())
    return "_".join(text.replace("_", " ").split())


@functools.lru_cache(maxsize=64)
def in_silico_prediction_pattern(prediction: str | None) -> str | None:
    """The regular expression a stored SIFT or PolyPhen value matches when it names the
    prediction the filter value ``prediction`` names (:func:`in_silico_prediction`), or None
    when that value names none: the filter then asks nothing.

    It is the filter's one test, which the ClickHouse condition applies with ``match`` to the
    stored value (trimmed and case-folded by the import). It holds literal text, ``[...]``
    classes, the ``*``, ``+`` and ``?`` quantifiers, non-capturing groups and the ``^`` and
    ``$`` anchors only, which RE2 and Python read alike. A value matches when it names the prediction, its words joined by spaces or
    underscores, with or without a score in parentheses after it; a value that lists several
    predictions (separated by ``,`` ``;`` ``&`` ``|`` or ``/``) matches when one of them
    does.
    """
    term = in_silico_prediction(prediction)
    if not term:
        return None
    words = "[ _]+".join(re.escape(word) for word in term.split("_"))
    separator = _IN_SILICO_PREDICTION_SEPARATOR
    return f"(?:^|{separator})[ _]*{words}[ _]*(?:[(][^()]*[)][ _]*)?(?:{separator}|$)"


@dataclass(slots=True)
class SmallVariantQueryFilters:
    page: int
    page_size: int
    chromosome: str | None = None
    start: int | None = None
    end: int | None = None
    intervals: str | None = None
    inheritance: str | None = None
    expanded_carrier_screening: bool = False
    phase_set: int | None = None
    variant_type: str | None = None
    source: str | None = None
    gene: str | None = None
    transcript: str | None = None
    impact: List[str] = field(default_factory=list)
    effect: List[str] = field(default_factory=list)
    # The ClinVar statuses an allele of the variant must have, and those that leave the variant
    # out where every allele has one; ClinVar is CoGA's release's (``clinvar_coga_release``),
    # never the annotation's.
    clinvar: List[str] = field(default_factory=list)
    exclude_clinvar: List[str] = field(default_factory=list)
    # When set, a variant with an allele ClinVar holds pathogenic or likely pathogenic passes
    # the consequence filter (impact, consequence, the SpliceAI minimum), the in-silico filter
    # (CADD, REVEL, SIFT, PolyPhen, SpliceAI) and the frequency filter (population frequencies,
    # gnomAD AC / hom / hemi counts) whatever its values: the ClinVar P/LP override.
    clinvar_pathogenic_override: bool = False
    # CoGA's ClinVar release the request reads (``clinvar_coga.clinvar_coga_read``), set
    # server-side once per request and not a request field: every ClinVar filter and the P/LP
    # override read it. None when the assembly has no release: no variant has ClinVar.
    clinvar_coga_release: date | None = None
    exclude_gene: str | None = None
    exclude_intervals: str | None = None
    rsid: str | None = None
    hgvsc: str | None = None
    hgvsp: str | None = None
    canonical_only: bool = False
    mane_only: bool = False
    lof_only: bool = False
    max_gnomad_af: float | None = None
    max_gnomad_exomes_af: float | None = None
    max_gnomad_genomes_af: float | None = None
    max_gnomad_popmax_af: float | None = None
    max_topmed_af: float | None = None
    max_gnomad_ac: int | None = None
    max_gnomad_hom_count: int | None = None
    max_gnomad_hemi_count: int | None = None
    # The callset recurrence filter: leave out a row whose allele more than this many other
    # families carry in the same callset (an alt call of any of their samples, every project):
    # the mark of the callset's recurrent artefacts. The ClinVar P/LP override lifts it with
    # the frequency filter (``_small_callset_recurrence_clause``; the owner's decisions of
    # 2026-11-28).
    max_callset_families: int | None = None
    # The families that count in no recurrence (``family_purpose.uncounted_families``), as the
    # request read them; the filter above is not applied without them.
    uncounted_families: list[str] | None = None
    min_cadd: float | None = None
    min_revel: float | None = None
    min_spliceai: float | None = None
    # The splice rescue: a transcript SpliceAI scores this or more passes the consequence block
    # and the in-silico block whatever its impact and its other scores, and every other filter
    # still holds on it. Unlike ``min_spliceai``, it asks nothing of the other transcripts.
    keep_spliceai: float | None = None
    sift: str | None = None
    polyphen: str | None = None
    panel_id: str | None = None
    sample_filters: List[str] = field(default_factory=list)
    # "Pass variants only": keep a variant only when every call that carries its ALT allele
    # passed its caller's FILTER (PASS, or none set). A callset of one file per sample gives
    # each call its own FILTER; a multi-sample VCF's record FILTER is every call's
    # (``_small_pass_only_condition``; the owner's decision of 2026-11-03).
    pass_only: bool = False
    overlap: bool = False
    # Restrict to variants whose gene is also hit by a structural variant (the cross-type
    # "second hit"). ``sv_hit_genes`` is resolved server-side from the family's SV→gene index
    # (not a request field) and intersected with the other gene/panel constraints.
    require_sv_second_hit: bool = False
    sv_hit_genes: List[str] = field(default_factory=list)
    # The salient variants alone: ClinVar (likely) pathogenic, or of HIGH or MODERATE impact
    # on a transcript unless ClinVar holds every allele (likely) benign. The chromosome view's small-variant
    # track asks for these in a wide window, where it draws no other mark
    # (``_small_salient_condition``).
    salient_only: bool = False
    # The column the list is sorted by (``variant_list_sort``); None for its own order.
    sort: ListSort[SmallVariantSortColumn] | None = None

    def __post_init__(self) -> None:
        # Read every sample filter once, so an unreadable value is refused before any
        # search runs, whichever path the filters take.
        for entry in self.sample_filters:
            parse_small_variant_sample_filter(entry)


def _sample_filter_number(sample_name: str, label: str, value: str) -> float | None:
    """One numeric field of a sample filter: blank restricts nothing; anything else must be a
    finite number, or the filter is refused."""
    if not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        raise SampleFilterError(
            f"Sample filter for {sample_name}: {label} {value!r} is not a number."
        )
    return number


def _optional_int(value: float | None) -> int | None:
    return int(value) if value is not None else None


def split_filter_entry(entry: str, expected_parts: int) -> List[str]:
    parts = entry.split(":")
    if len(parts) < expected_parts:
        parts.extend([""] * (expected_parts - len(parts)))
    return parts


def parse_genotype_filter(raw_value: str | None) -> tuple[frozenset[GenotypeClass], bool]:
    """The genotype classes a sample filter asks for, and whether "not called" counts.

    Returns ``(classes, include_absent)``; empty classes mean "any genotype". Asking for
    reference also admits a sample with no call at the site, as before.
    """
    if not raw_value:
        return frozenset(), False

    matches = GENOTYPE_TOKEN_PATTERN.findall(raw_value.lower())
    tokens = matches if matches else raw_value.split("|")
    classes: set[GenotypeClass] = set()
    for token in tokens:
        if token == "absent":
            continue
        classes.add(GENOTYPE_ALIASES.get(token) or classify_genotype(token))
    include_absent = "absent" in tokens or HOM_REF in classes
    return frozenset(classes), include_absent


def parse_structural_sample_filter(entry: str) -> StructuralSampleFilter | None:
    parts = split_filter_entry(entry, expected_parts=5)
    sample_name = parts[0]
    if not sample_name:
        return None

    genotype_classes, include_absent = parse_genotype_filter(parts[1] or None)
    return StructuralSampleFilter(
        sample_name=sample_name,
        genotype_classes=genotype_classes,
        minimum_quality=_sample_filter_number(sample_name, "QUAL", parts[2]),
        read_support=parts[3] or None,
        filter_text=parts[4] or None,
        include_absent=include_absent,
    )


# The last part of a small-variant sample filter that reads the sample's person.
PERSON_SAMPLE_FILTER_SCOPE = "person"


def parse_small_variant_sample_filter(entry: str) -> SmallVariantSampleFilter | None:
    """``sample:genotypes:GQ:DP:AF:AD-alt[:person]``: the filter of one sample, or with
    ``person``, of any sample of the sample's person."""
    parts = split_filter_entry(entry, expected_parts=7)
    sample_name = parts[0]
    if not sample_name:
        return None
    if parts[6] not in ("", PERSON_SAMPLE_FILTER_SCOPE):
        raise SampleFilterError(
            f"Sample filter for {sample_name}: {parts[6]!r} is not {PERSON_SAMPLE_FILTER_SCOPE!r}."
        )

    genotype_classes, include_absent = parse_genotype_filter(parts[1] or None)
    return SmallVariantSampleFilter(
        sample_name=sample_name,
        genotype_classes=genotype_classes,
        minimum_genotype_quality=_sample_filter_number(sample_name, "GQ", parts[2]),
        minimum_depth=_optional_int(_sample_filter_number(sample_name, "DP", parts[3])),
        minimum_allele_frequency=_sample_filter_number(sample_name, "AF", parts[4]),
        minimum_alt_depth=_optional_int(_sample_filter_number(sample_name, "AD alt", parts[5])),
        include_absent=include_absent,
        person=parts[6] == PERSON_SAMPLE_FILTER_SCOPE,
    )
