"""Pure monogenic NIPT site observation building, counterpart matching, and artifact-list protection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator, Literal, Mapping, Sequence

from ..schemas import ClinvarCogaOut
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    _annotation_population_frequencies,
    _coerce_float,
)
from .clinvar_coga import clinvar_classification
from .genotypes import classify_genotype
from .nipt_analysis import (
    FATHER_CALL_OTHER_REPRESENTATION,
    FATHER_CALL_OVERLAPS,
    PLASMA_CALL_OTHER_REPRESENTATION,
    PLASMA_CALL_OVERLAPS,
    NiptQualityThresholds,
    NiptSiteObservation,
    is_genotyped_call,
)
from .nipt_diagnostic_filters import IMPACT_RANK, clinvar_strictly_pathogenic
from .nipt_target_coverage import TargetDepthLookup
from .nipt_triage import DeNovoAnnotation
from .small_variant_callsets import is_nipt_callset

_AUTOSOMES = {str(index) for index in range(1, 23)}
# VEP's MAX_AF (``max_af``, its highest frequency over every population it reads) is the
# frequency the R validation's rarity reads; gnomAD's own and TOPMed's are read beside it.
_POPULATION_AF_KEYS = (
    "max_af",
    "gnomad_af",
    "gnomad_exomes_af",
    "gnomad_genomes_af",
    "gnomad_popmax_af",
    "topmed_af",
)
_SPLICEAI_KEYS = ("spliceai_ds_ag", "spliceai_ds_al", "spliceai_ds_dg", "spliceai_ds_dl")


def _is_autosomal(chrom: str) -> bool:
    return chrom.lower().removeprefix("chr") in _AUTOSOMES


# --------------------------------------------------------------------------- #
# A call's reads and the father's genotype class
# --------------------------------------------------------------------------- #


def _alt_reads(call: SmallVariantCall) -> int | None:
    if call.ad and len(call.ad) > 1:
        return call.ad[1]
    return None


def _ad_depth(call: SmallVariantCall) -> int | None:
    """Every read at the record: the sum of its allele depths, else DP."""
    if call.ad:
        total = sum(depth for depth in call.ad if depth is not None)
        if total > 0:
            return total
    return call.dp


def _call_vaf(call: SmallVariantCall, depth: int | None) -> float | None:
    """The consensus-read allele fraction, alt reads over every read at the site (never
    the caller's model-corrected AF, which the R validation does not use); AF when there is
    no AD."""
    alt = _alt_reads(call)
    if alt is not None and depth:
        return alt / depth
    if call.af:
        return call.af[0]
    return None


def _call_quality(call: SmallVariantCall) -> float | None:
    metrics = call.metrics or {}
    for key in ("TLOD", "QUAL"):
        if metrics.get(key) is not None:
            return metrics[key]
    return None


def derive_father_state(
    call: SmallVariantCall | None,
    qc: NiptQualityThresholds | None = None,
    *,
    depth: int | None = None,
    uncalled: str = "missing",
) -> str:
    """The father's genotype class (``nipt_analysis.FATHER_STATES``), as the R NIPT-M
    paternal classes read a paternal sample.

    A call its caller genotyped (``is_genotyped_call``: HaplotypeCaller, the lab's paternal
    caller) is read from its GT: ``het`` (one copy of the allele), ``hom_alt`` (every copy,
    a haploid ``1`` on a male's X too) or ``hom_ref`` (at 20 reads or more); ``low_support``
    when it has fewer than 20 reads, fewer than 5 alt reads, a QUAL below 50 or a GQ below
    20, or no called genotype.

    Any other call (Mutect2, VarDict) is read from its allele depths: a call with fewer
    than 20 reads, fewer than 5 alt reads or a quality (TLOD, else QUAL) below 20 is
    ``low_support``; then a VAF of 0.80 or more is ``hom_alt``, 0.20 or more ``het``,
    less ``low_vaf``. A call without an alt read is ``hom_ref`` at 20 reads or more. A call
    without allele depths falls back on its GT (the shared genotype classes: a haploid
    ``1`` is ``hom_alt``, ``./0`` no call). No call is ``uncalled``: ``missing`` in a joint
    VCF, ``absent`` in a per-sample callset.

    ``depth`` overrides the call's own read count: the site depth of a record split from a
    multi-allelic one.
    """
    if call is None:
        return uncalled
    qc = qc or NiptQualityThresholds()
    reads = depth if depth is not None else _ad_depth(call)
    if is_genotyped_call(call.gq, call.metrics):
        return _genotyped_father_state(call, reads, qc)
    vaf = _call_vaf(call, reads)
    if vaf is None or not call.ad:
        genotype_class = classify_genotype(call.gt)
        return "missing" if genotype_class == "no_call" else genotype_class
    alt = _alt_reads(call) or 0
    if alt == 0:
        return "hom_ref" if (reads or 0) >= qc.min_father_dp else "low_support"
    quality = _call_quality(call)
    if (
        (reads is not None and reads < qc.min_father_dp)
        or alt < qc.min_father_alt_reads
        or (quality is not None and quality < qc.min_father_qual)
    ):
        return "low_support"
    if vaf >= qc.father_hom_alt_min_vaf:
        return "hom_alt"
    if vaf >= qc.father_het_min_vaf:
        return "het"
    return "low_vaf"


def _genotyped_father_state(call: SmallVariantCall, reads: int | None, qc: NiptQualityThresholds) -> str:
    """The father's class from the genotype his caller called (``derive_father_state``). A
    missing read count, alt-read count, QUAL or GQ passes, as in the R pipeline."""
    genotype_class = classify_genotype(call.gt)
    if genotype_class == "no_call":
        return "low_support"
    if genotype_class == "hom_ref":
        return "hom_ref" if (reads or 0) >= qc.min_father_dp else "low_support"
    alt = _alt_reads(call)
    quality = (call.metrics or {}).get("QUAL")
    if (
        (reads is not None and reads < qc.min_father_dp)
        or (alt is not None and alt < qc.min_father_alt_reads)
        or (quality is not None and quality < qc.min_father_genotyped_qual)
        or (call.gq is not None and call.gq < qc.min_father_gq)
    ):
        return "low_support"
    return genotype_class


def restored_site_depths(records: Iterable[SmallVariantRecord], sample_id: str) -> dict[str, int]:
    """The site depth of each record a VCF split from a multi-allelic one (``bcftools norm
    -m-``), for one sample: ``variant_id -> AD[ref] + the alt reads of every sibling``.

    A split record keeps only its own allele's reads, so its alt fraction leaves out the
    reads of the other alleles. Siblings share the position, the reference depth and DP
    (the R NIPT-M adapter's rule). Records that are not split are not listed.
    """
    # Each record's site, and the sites of two records or more: a list only for a split site,
    # as a whole callset is read through here.
    first: dict[tuple[str, int, int, int | None], tuple[str, int]] = {}
    split: dict[tuple[str, int, int, int | None], list[tuple[str, int]]] = {}
    for record in records:
        call = _sample_call(record, sample_id)
        if call is None or len(call.ad) != 2 or call.ad[0] is None or call.ad[1] is None:
            continue
        site = (record.chr, record.start, int(call.ad[0]), call.dp)
        member = (record.variant_id, int(call.ad[1]))
        if site not in first:
            first[site] = member
        else:
            split.setdefault(site, [first[site]]).append(member)
    depths: dict[str, int] = {}
    for (_chrom, _pos, ref_depth, _dp), members in split.items():
        site_depth = ref_depth + sum(alt for _variant, alt in members)
        for variant_id, _alt in members:
            depths[variant_id] = site_depth
    return depths


def _sample_call(record: SmallVariantRecord, sample_id: str) -> SmallVariantCall | None:
    """The record's call of ``sample_id`` (its first), None without one."""
    for call in record.calls:
        if call.sample == sample_id:
            return call
    return None


# The longest REF span the capture-target check walks base by base; a longer deletion is in
# the target when one of its first bases is.
_MAX_TARGET_SPAN = 1000


def _in_capture_target(lookup: TargetDepthLookup, record: SmallVariantRecord) -> bool:
    """Whether the record's REF span overlaps a capture target of the plasma's coverage table
    (the R pipeline's rule: a variant is in the target when its REF span overlaps an interval)."""
    span = min(max(len(record.ref or ""), 1), _MAX_TARGET_SPAN)
    return any(lookup.target_at(record.chr, record.start + offset) is not None for offset in range(span))


def _lookup_depth(lookup: TargetDepthLookup | None, chrom: str, position: int) -> int | None:
    if lookup is None:
        return None
    depth = lookup.depth_at(chrom, position)
    return int(round(depth)) if depth is not None else None


def _allele_bases(chrom: str, pos: int, ref: str, alt: str) -> list[tuple[str, int, str, str]]:
    """The single-base substitutions an SNV or an MNV (REF and ALT of one length) is made
    of; [] for an indel."""
    if not ref or len(ref) != len(alt):
        return []
    return [
        (chrom, pos + offset, ref_base, alt_base)
        for offset, (ref_base, alt_base) in enumerate(zip(ref.upper(), alt.upper()))
        if ref_base != alt_base
    ]


@dataclass(slots=True)
class _BaseCall:
    record: SmallVariantRecord
    call: SmallVariantCall
    alt_reads: int


class _BaseCallIndex:
    """One sample's calls by the single-base substitutions they carry: where its VCF wrote
    an allele in another representation than the other sample's (an MNV for SNVs, or the
    reverse), the call is found base by base. Only the calls over ``bases`` are indexed: the
    bases of the records ``cover`` is asked about."""

    def __init__(
        self, records: Iterable[SmallVariantRecord], sample_id: str, bases: set[tuple[str, int, str, str]]
    ) -> None:
        self._calls: dict[tuple[str, int, str, str], list[_BaseCall]] = {}
        for record in records:
            call = _sample_call(record, sample_id)
            alt_reads = _alt_reads(call) if call is not None else None
            if call is None or not alt_reads:
                continue
            for base in _allele_bases(record.chr, record.start, record.ref, record.alt):
                if base in bases:
                    self._calls.setdefault(base, []).append(_BaseCall(record, call, alt_reads))

    def cover(self, record: SmallVariantRecord) -> tuple[_BaseCall | None, bool]:
        """The sample's calls of other records over ``record``'s bases: the call that best
        carries its weakest base (None when no base is carried), and whether every base is."""
        bases = _allele_bases(record.chr, record.start, record.ref, record.alt)
        weakest: _BaseCall | None = None
        covered = 0
        for base in bases:
            calls = [item for item in self._calls.get(base, ()) if item.record.variant_id != record.variant_id]
            if not calls:
                continue
            covered += 1
            best = max(calls, key=lambda item: item.alt_reads)
            if weakest is None or best.alt_reads < weakest.alt_reads:
                weakest = best
        return weakest, bool(bases) and covered == len(bases)


@dataclass(frozen=True, slots=True)
class _BorrowedCall:
    """A sample's call of another record over a record's bases (``_BaseCallIndex.cover``): the
    call, the record it is read off, and whether it carries every base of the record."""

    call: SmallVariantCall
    variant_id: str
    complete: bool


@dataclass(frozen=True, slots=True)
class NiptCounterparts:
    """What a site's observation reads of the family's other records, kept without them: each
    sample's site depth of the records split from a multi-allelic one (``restored_site_depths``),
    and, for each per-sample record without one sample's call, that sample's call of another
    record over its bases (``_BorrowedCall``), where one carries a base of it. Read from the
    family's every record (``nipt_counterparts``), they observe any of its records as the whole
    family would."""

    plasma_depths: Mapping[str, int]
    father_depths: Mapping[str, int]
    plasma_covers: Mapping[str, _BorrowedCall]
    father_covers: Mapping[str, _BorrowedCall]


def nipt_counterparts(
    records: Sequence[SmallVariantRecord], *, father_sample_id: str, cfdna_sample_id: str
) -> NiptCounterparts:
    """The counterparts ``records`` give each other (``NiptCounterparts``)."""
    without_father: list[SmallVariantRecord] = []
    without_plasma: list[SmallVariantRecord] = []
    for record in records:
        if not is_nipt_callset(record.source):
            continue
        plasma_call = _sample_call(record, cfdna_sample_id)
        father_call = _sample_call(record, father_sample_id)
        if plasma_call is not None and father_call is None:
            without_father.append(record)
        elif father_call is not None and plasma_call is None:
            without_plasma.append(record)
    return NiptCounterparts(
        plasma_depths=restored_site_depths(records, cfdna_sample_id),
        father_depths=restored_site_depths(records, father_sample_id),
        plasma_covers=_covers(records, cfdna_sample_id, without_plasma),
        father_covers=_covers(records, father_sample_id, without_father),
    )


def _covers(
    records: Sequence[SmallVariantRecord], sample_id: str, without: Sequence[SmallVariantRecord]
) -> dict[str, _BorrowedCall]:
    """Each of ``without`` (records without ``sample_id``'s call) whose bases a call of
    ``sample_id``'s in another of ``records`` carries: the call that best carries its weakest
    base, and whether every base is carried (``_BaseCallIndex.cover``)."""
    if not without:
        return {}
    bases = {base for record in without for base in _allele_bases(record.chr, record.start, record.ref, record.alt)}
    index = _BaseCallIndex(records, sample_id, bases)
    covers: dict[str, _BorrowedCall] = {}
    for record in without:
        borrowed, complete = index.cover(record)
        if borrowed is not None:
            covers[record.variant_id] = _BorrowedCall(borrowed.call, borrowed.record.variant_id, complete)
    return covers


def build_nipt_observations(
    records: Sequence[SmallVariantRecord],
    *,
    father_sample_id: str,
    cfdna_sample_id: str,
    qc: NiptQualityThresholds | None = None,
    plasma_depth: TargetDepthLookup | None = None,
    father_depth: TargetDepthLookup | None = None,
    counterparts: NiptCounterparts | None = None,
) -> Iterator[NiptSiteObservation]:
    """Each record's per-site NIPT observation, one at a time: the family's whole callset is
    observed without its observations being held together.

    A joint VCF's record without a cfDNA call is skipped. In the per-sample ``nipt``
    callset, a record with only the father's call is a paternal allele the plasma did not
    show: it is kept, with the plasma's depth there from its per-target coverage
    (``plasma_depth``; None outside every target), and a record without the father's call
    reads his genotype as ``absent``, with his depth there from his coverage when known.
    Every per-sample site, called by the plasma or not, also carries that coverage depth
    as ``cf_coverage_dp``, the depth paternity and the fetal sex judge a site at; a joint
    VCF's site carries its plasma call's depth.

    The two per-sample VCFs can write one allele in two representations (an MNV in one,
    its SNVs in the other), so a call missing from a record is first looked up base by
    base among the sample's other calls (``nipt_analysis.REPRESENTATION_FLAGS``), and a split
    record's depth is restored from its siblings: both from ``counterparts``, those ``records``
    give each other unless given (the family's every record's when ``records`` is a filtered
    subset).
    """
    qc = qc or NiptQualityThresholds()
    counterparts = counterparts or nipt_counterparts(
        records, father_sample_id=father_sample_id, cfdna_sample_id=cfdna_sample_id
    )
    for record in records:
        calls = {call.sample: call for call in record.calls}
        cf_call = calls.get(cfdna_sample_id)
        father_call = calls.get(father_sample_id)
        per_sample = is_nipt_callset(record.source)
        if cf_call is None and (not per_sample or father_call is None):
            continue
        representation: str | None = None
        represented_by: str | None = None
        cf_record_id = record.variant_id
        father_record_id = record.variant_id
        if per_sample and father_call is None:
            borrowed = counterparts.father_covers.get(record.variant_id)
            if borrowed is not None and borrowed.complete:
                father_call, father_record_id = borrowed.call, borrowed.variant_id
                representation, represented_by = FATHER_CALL_OTHER_REPRESENTATION, father_record_id
            elif borrowed is not None:
                representation = FATHER_CALL_OVERLAPS
        elif per_sample and cf_call is None:
            borrowed = counterparts.plasma_covers.get(record.variant_id)
            if borrowed is not None and borrowed.complete:
                cf_call, cf_record_id = borrowed.call, borrowed.variant_id
                representation, represented_by = PLASMA_CALL_OTHER_REPRESENTATION, cf_record_id
            elif borrowed is not None:
                representation = PLASMA_CALL_OVERLAPS
        father_reads = counterparts.father_depths.get(father_record_id)
        if father_call is not None:
            father_dp = father_reads if father_reads is not None else _ad_depth(father_call)
        else:
            father_dp = _lookup_depth(father_depth, record.chr, record.start)
        father_state = derive_father_state(
            father_call, qc, depth=father_reads, uncalled="absent" if per_sample else "missing"
        )
        father_vaf = _call_vaf(father_call, father_dp) if father_call is not None else None
        father_alt = _alt_reads(father_call) if father_call is not None else None
        plasma_coverage = _lookup_depth(plasma_depth, record.chr, record.start) if per_sample else None
        in_target = _in_capture_target(plasma_depth, record) if per_sample and plasma_depth is not None else None
        if cf_call is None:
            yield NiptSiteObservation(
                variant_id=record.variant_id,
                chrom=record.chr,
                pos=record.start,
                is_autosomal=_is_autosomal(record.chr),
                cf_present=False,
                cf_dp=plasma_coverage,
                cf_alt_reads=0,
                cf_vaf=None,
                cf_qual=None,
                cf_coverage_dp=plasma_coverage,
                father_state=father_state,
                father_dp=father_dp,
                father_qual=_call_quality(father_call) if father_call is not None else None,
                father_vaf=father_vaf,
                father_alt_reads=father_alt,
                ref=record.ref,
                alt=record.alt,
                cf_depth_estimated=True,
                representation=representation,
                represented_by=represented_by,
                in_target=in_target,
            )
            continue
        alt_reads = _alt_reads(cf_call)
        depth = counterparts.plasma_depths.get(cf_record_id) or _ad_depth(cf_call)
        if alt_reads is not None:
            present = alt_reads > 0
        else:
            present = classify_genotype(cf_call.gt) in ("het", "hom_alt")
        yield NiptSiteObservation(
            variant_id=record.variant_id,
            chrom=record.chr,
            pos=record.start,
            is_autosomal=_is_autosomal(record.chr),
            cf_present=present,
            cf_dp=depth,
            cf_alt_reads=alt_reads,
            cf_vaf=_call_vaf(cf_call, depth),
            cf_qual=record.qual if not per_sample else None,
            cf_coverage_dp=plasma_coverage if per_sample else depth,
            father_state=father_state,
            father_dp=father_dp,
            father_qual=_call_quality(father_call) if father_call is not None else None,
            father_vaf=father_vaf,
            father_alt_reads=father_alt,
            ref=record.ref,
            alt=record.alt,
            cf_fs=(cf_call.metrics or {}).get("FS"),
            cf_filters=list(cf_call.filters or []),
            cf_metrics=dict(cf_call.metrics or {}),
            representation=representation,
            represented_by=represented_by,
            in_target=in_target,
        )


def clinvar_read(clinvar_coga: ClinvarCogaOut | None) -> list[str]:
    """An allele's ClinVar as the NIPT readers read it: its classification in CoGA's release
    (``clinvar_classification``); none where the release does not hold it. The annotation's
    ClinVar is not read (the owner's decision of 2026-11-27)."""
    classification = clinvar_classification(clinvar_coga)
    return [classification] if classification else []


def triage_annotation(record: SmallVariantRecord, clinvar_coga: ClinvarCogaOut | None) -> DeNovoAnnotation:
    """What the de novo triage reads of a record's annotation: its most severe impact,
    its highest SpliceAI delta score and population frequency (the parser keeps all but
    ``gnomad_af`` under ``population_frequencies``; VEP MAX_AF is ``gnomad_popmax_af``),
    whether it is known (an rsID), and whether ClinVar calls it pathogenic or likely pathogenic
    with no benign or conflicting assertion (``clinvar_strictly_pathogenic``), read in CoGA's
    release (``clinvar_read``; ``clinvar_coga`` the value of its ALT)."""
    impact: str | None = None
    spliceai: float | None = None
    population_af: float | None = None
    known = bool(record.rsid)
    clinvar_pathogenic = clinvar_strictly_pathogenic(clinvar_read(clinvar_coga))
    for annotation in record.annotations or []:
        value = str(annotation.get("impact") or "").upper()
        if value in IMPACT_RANK and (impact is None or IMPACT_RANK[value] > IMPACT_RANK[impact]):
            impact = value
        for key in _SPLICEAI_KEYS:
            score = _coerce_float(annotation.get(key))
            if score is not None and (spliceai is None or score > spliceai):
                spliceai = score
        frequencies = _annotation_population_frequencies(annotation)
        for key in _POPULATION_AF_KEYS:
            frequency = frequencies.get(key, _coerce_float(annotation.get(key)))
            if frequency is not None and (population_af is None or frequency > population_af):
                population_af = frequency
        if annotation.get("rsid"):
            known = True
    return DeNovoAnnotation(
        impact=impact,
        spliceai_max=spliceai,
        max_population_af=population_af,
        is_novel=not known,
        clinvar_pathogenic=clinvar_pathogenic,
    )


# The artifact list's protections (nipt_artifact_pg): an allele common in the population
# or that ClinVar calls pathogenic or likely pathogenic (``clinvar_strictly_pathogenic``: never
# a conflicting record) is never an artefact. They are checked on the assembly's annotation
# when an allele is listed, but an allele no family carried then went unchecked, and an
# annotation can change: each family's analysis checks its listed alleles again with its own
# annotation.
ARTIFACT_PROTECTION_COMMON_AF = 0.05
ARTIFACT_LIST_PROTECTED_FLAG = "artifact_list_protected"
# A listed allele the family's father carries is his allele, not an artefact, when the
# plasma shows it at most at a fetal-like allele fraction and it recurs in few cfDNA
# samples (the R NIPT-M v0.7.3 diagnostic rule: a founder allele, where an allele in many
# plasmas is a paralogue or an unannotated common variant and stays an artefact).
PATERNAL_CARRIER_PROTECTION_MAX_VAF = 0.30
PATERNAL_CARRIER_PROTECTION_MAX_RECURRENCE = 3


NiptProtection = Literal["clinvar", "common"]
NiptNotClassifiedReason = Literal["not_in_data", "artifact_list", "no_plasma_call"]
NiptCandidateConfidence = Literal["standard", "low"]


def artifact_protection(record: SmallVariantRecord, clinvar_coga: ClinvarCogaOut | None) -> NiptProtection | None:
    """Why the artifact list may not remove ``record`` from the family's analysis:
    ``clinvar`` or ``common`` (a population frequency above 5%); None when nothing does."""
    annotation = triage_annotation(record, clinvar_coga)
    if annotation.clinvar_pathogenic:
        return "clinvar"
    if annotation.max_population_af is not None and annotation.max_population_af > ARTIFACT_PROTECTION_COMMON_AF:
        return "common"
    return None


def paternal_carrier_protection(
    record: SmallVariantRecord,
    recurrence: int,
    *,
    father_sample_id: str,
    cfdna_sample_id: str,
    qc: NiptQualityThresholds,
    counterparts: NiptCounterparts | None = None,
) -> bool:
    """Whether a listed allele is the family's father's own: his call of it is het or
    hom-alt (``derive_father_state``, reading alternate representations and restored site
    depths from ``counterparts`` when provided), the plasma has no call of it or one at an
    allele fraction of at most ``PATERNAL_CARRIER_PROTECTION_MAX_VAF``, and the list records
    it in at most ``PATERNAL_CARRIER_PROTECTION_MAX_RECURRENCE`` cfDNA samples (``recurrence``)."""
    if recurrence > PATERNAL_CARRIER_PROTECTION_MAX_RECURRENCE:
        return False
    calls = {call.sample: call for call in record.calls}
    per_sample = is_nipt_callset(record.source)
    father_call = calls.get(father_sample_id)
    father_record_id = record.variant_id
    if per_sample and father_call is None and counterparts is not None:
        borrowed = counterparts.father_covers.get(record.variant_id)
        if borrowed is not None and borrowed.complete:
            father_call, father_record_id = borrowed.call, borrowed.variant_id
    father_reads = counterparts.father_depths.get(father_record_id) if counterparts is not None else None
    if derive_father_state(father_call, qc, depth=father_reads) not in ("het", "hom_alt"):
        return False
    plasma = calls.get(cfdna_sample_id)
    cf_record_id = record.variant_id
    if per_sample and plasma is None and counterparts is not None:
        borrowed = counterparts.plasma_covers.get(record.variant_id)
        if borrowed is not None and borrowed.complete:
            plasma, cf_record_id = borrowed.call, borrowed.variant_id
    if plasma is None or not _alt_reads(plasma):
        return True
    depth = (
        counterparts.plasma_depths.get(cf_record_id)
        if counterparts is not None and cf_record_id in counterparts.plasma_depths
        else _ad_depth(plasma)
    )
    vaf = _call_vaf(plasma, depth)
    return vaf is not None and vaf <= PATERNAL_CARRIER_PROTECTION_MAX_VAF


def family_artifact_ids(
    records: Iterable[SmallVariantRecord],
    listed: Mapping[str, int],
    *,
    clinvar_coga: Mapping[str, ClinvarCogaOut | None],
    father_sample_id: str,
    cfdna_sample_id: str,
    qc: NiptQualityThresholds,
    counterparts: NiptCounterparts | None = None,
) -> tuple[set[str], dict[str, str]]:
    """The listed artefacts of the family's records its analysis removes, and those that
    stay in (``variant_id -> reason``): the family's own annotation protects them
    (``artifact_protection``: ``clinvar``, ``common``), or the family's father carries them
    (``paternal_carrier_protection``: ``paternal_carrier``). ``listed`` maps each listed
    allele to the number of cfDNA samples the list records it in."""
    removed: set[str] = set()
    protected: dict[str, str] = {}
    if not listed:
        return removed, protected
    for record in records:
        recurrence = listed.get(record.variant_id)
        if recurrence is None:
            continue
        reason = listed_artifact_protection(
            record,
            recurrence,
            clinvar_coga=clinvar_coga.get(record.variant_id),
            father_sample_id=father_sample_id,
            cfdna_sample_id=cfdna_sample_id,
            qc=qc,
            counterparts=counterparts,
        )
        if reason is None:
            removed.add(record.variant_id)
        else:
            protected[record.variant_id] = reason
    return removed, protected


def listed_artifact_protection(
    record: SmallVariantRecord,
    recurrence: int,
    *,
    clinvar_coga: ClinvarCogaOut | None,
    father_sample_id: str,
    cfdna_sample_id: str,
    qc: NiptQualityThresholds,
    counterparts: NiptCounterparts | None = None,
) -> str | None:
    """Why a listed allele stays in the family's analysis: ``clinvar`` or ``common``
    (``artifact_protection``), or ``paternal_carrier`` (``paternal_carrier_protection``);
    None when the list removes it."""
    reason: str | None = artifact_protection(record, clinvar_coga)
    if reason is None and paternal_carrier_protection(
        record,
        recurrence,
        father_sample_id=father_sample_id,
        cfdna_sample_id=cfdna_sample_id,
        qc=qc,
        counterparts=counterparts,
    ):
        reason = "paternal_carrier"
    return reason
