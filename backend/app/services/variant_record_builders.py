"""The API rows built from stored small and structural variants."""

from __future__ import annotations

from typing import Any, Collection, Sequence
from ..schemas import (
    ApiId,
    GenotypeOut,
    SmallVariantFilterTranscriptOut,
    SmallVariantReviewOut,
    SvRecurrenceOut,
    VariantOut,
)
from .clickhouse_variant_rows import _annotation_payload_hash
from .data_scope import normalize_chromosome
from .variant_annotation_parser import MANE_REFSEQ_KEY, _spliceai_delta
from .compound_het_phase import FamilyPedigree
from .sex_chromosomes import hemizygous_chromosome
from .sv_annotation_info import _structural_annotation_extra
from .sv_copy_change import copy_change
from .cytoband_labels import CytobandSpan
from .sv_iscn import segment_log2_ratios, structural_variant_iscn
from .family_variant_filters import is_translocation_sv_type, structural_variant_length
from .structural_variant_inheritance import structural_inheritance_text, structural_parents
from .clickhouse_variant_records import (
    Region,
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantRecord,
    _annotation_text,
    _annotation_float,
    _annotation_gnomad_annotated,
    _annotation_int,
    _annotation_bool,
    _annotation_population_frequencies,
    _annotation_extra,
    _annotation_gene,
    _annotation_gene_id,
    _annotation_effect,
    _annotation_sift,
    _annotation_polyphen,
    _annotation_spliceai_max,
)
from .variant_query_common import _select_primary_annotation, _small_transcript_annotations, _small_type


def _dedupe_regions(regions: Sequence[Region]) -> tuple[Region, ...]:
    deduped: list[Region] = []
    seen: set[tuple[str, int, int]] = set()
    for region in regions:
        key = (normalize_chromosome(region.chr).upper(), int(region.start), int(region.end))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(region)
    return tuple(deduped)


def _normalize_alpha_missense_class(value: str | None) -> str | None:
    """AlphaMissense no-call (``-`` / empty) becomes None for clean display/scoring."""
    text_value = str(value or "").strip()
    if not text_value or text_value == "-":
        return None
    return text_value


def _filter_transcript_annotation(
    annotations: Sequence[dict[str, Any]],
    primary_annotation: dict[str, Any],
    matched_hashes: Collection[int] | None,
) -> dict[str, Any] | None:
    """The annotation a search's annotation filters held on, when the primary one does not
    meet them; None otherwise.

    The annotation filters must all hold on one transcript, while the variant's fields
    describe its primary transcript, which need not be that one: a variant kept by SIFT
    *deleterious* on a second transcript shows its primary transcript's *tolerated*. Which
    transcripts the filters hold on the SQL decides, on the stored rows the search itself
    reads (``_filter_transcript_matches``): ``matched_hashes`` are their hashes
    (``annotationHash``, the hash of the annotation as stored), None where the search asks
    nothing of a transcript. Of those transcripts, the one picked as the primary is picked:
    MANE Select, then canonical, then the most severe impact (``_annotation_rank``). None
    without annotation filters, when the primary transcript meets them, and when no
    transcript of the variant does, rather than a transcript the SQL did not name.
    """
    if matched_hashes is None:
        return None
    if _annotation_payload_hash(primary_annotation) in matched_hashes:
        return None
    matching = [annotation for annotation in annotations if _annotation_payload_hash(annotation) in matched_hashes]
    if not matching:
        return None
    return _select_primary_annotation(matching)


def _small_filter_transcript_out(annotation: dict[str, Any]) -> SmallVariantFilterTranscriptOut:
    """A transcript's values as the variant's own fields read them for its primary one."""
    return SmallVariantFilterTranscriptOut(
        gene=_annotation_gene(annotation),
        transcript_id=_annotation_text(annotation, "transcript_id"),
        alt_allele=_annotation_text(annotation, "alt_allele"),
        impact=_annotation_text(annotation, "impact"),
        effect=_annotation_effect(annotation),
        hgvsc=_annotation_text(annotation, "hgvsc"),
        hgvsp=_annotation_text(annotation, "hgvsp"),
        lof=_annotation_text(annotation, "lof"),
        cadd_phred=_annotation_float(annotation, "cadd_phred"),
        revel=_annotation_float(annotation, "revel"),
        spliceai_max=_annotation_spliceai_max(annotation),
        sift=_annotation_sift(annotation),
        polyphen=_annotation_polyphen(annotation),
    )


def _small_call_qual(call: SmallVariantCall, record: SmallVariantRecord) -> float | None:
    """A small-variant call's QUAL: that of the VCF record it was read from.

    A per-sample VCF's call keeps its own record's FILTER and caller metrics, QUAL among them
    (``vcf_call_metrics.single_sample_call_metrics``); its site's ``qual`` is the highest of the
    samples' records, which is no one call's. A multi-sample VCF's call keeps neither: its record
    is the site's, whose QUAL is every sample's alike. A site any call of which keeps either is
    read from per-sample VCFs, so a call of it that keeps none (a record with no QUAL, FILTER or
    metric, or none in the sample's file) has no QUAL of its own, never another sample's.
    """
    if any(other.metrics or other.filters for other in record.calls):
        return call.metrics.get("QUAL")
    return record.qual


def _small_variant_out(
    record: SmallVariantRecord,
    *,
    assembly_name: str | None,
    filter_annotation_hashes: Collection[int] | None,
) -> VariantOut:
    """A small variant as the API serves it: its fields from its primary transcript.

    ``filter_annotation_hashes`` are the stored transcripts the search's annotation filters
    held on (``_filter_transcript_matches``), or None where no search asked anything of a
    transcript: then the variant names no ``filter_transcript``. Every field read from a
    transcript is the primary transcript's whatever the filters, so the ranking, the ACMG
    suggestions and the report read the same values in every view.
    """
    annotation = _select_primary_annotation(record.annotations)
    population_frequencies = _annotation_population_frequencies(annotation)
    transcripts = _small_transcript_annotations(record.annotations, annotation)
    filter_annotation = _filter_transcript_annotation(record.annotations, annotation, filter_annotation_hashes)
    return VariantOut(
        id=ApiId(record.variant_id),
        chr=record.chr,
        start=record.start,
        end=record.end,
        length=record.end - record.start,
        hemizygous_in_males=hemizygous_chromosome(assembly_name, record.chr, record.start) is not None,
        type=_small_type(record.ref, record.alt),
        source=record.source,
        # The site's QUAL as the callset gave it (of a callset merged from per-sample files, the
        # highest of its samples' records).
        qual=record.qual,
        ref=record.ref,
        alt=record.alt,
        ps=next((call.ps for call in record.calls if call.ps is not None), None),
        gene=_annotation_gene(annotation) or (record.gene_symbols[0] if record.gene_symbols else None),
        gene_id=_annotation_gene_id(annotation),
        # Every gene the variant overlaps (not just the primary annotation's gene) — lets the
        # SV second-hit overlay match the same genes the require_sv_second_hit filter uses.
        gene_symbols=list(record.gene_symbols),
        impact=_annotation_text(annotation, "impact"),
        effect=_annotation_effect(annotation),
        # Its ClinVar is CoGA's release's, served with the page (clinvar_coga.attach_clinvar_coga):
        # the annotation's ClinVar is neither shown nor used.
        rsid=record.rsid or _annotation_text(annotation, "rsid"),
        transcript_id=_annotation_text(annotation, "transcript_id"),
        alt_allele=_annotation_text(annotation, "alt_allele"),
        feature_type=_annotation_text(annotation, "feature_type"),
        transcript_biotype=_annotation_text(annotation, "transcript_biotype"),
        hgvsc=_annotation_text(annotation, "hgvsc"),
        hgvsp=_annotation_text(annotation, "hgvsp"),
        hgvsg=_annotation_text(annotation, "hgvsg"),
        canonical=_annotation_bool(annotation, "canonical"),
        mane_select=_annotation_bool(annotation, "mane_select"),
        mane_plus_clinical=_annotation_bool(annotation, "mane_plus_clinical"),
        mane_refseq_id=_annotation_text(annotation, MANE_REFSEQ_KEY),
        exon=_annotation_text(annotation, "exon"),
        intron=_annotation_text(annotation, "intron"),
        lof=_annotation_text(annotation, "lof"),
        lof_filter=_annotation_text(annotation, "lof_filter"),
        lof_flags=_annotation_text(annotation, "lof_flags"),
        nmd=_annotation_text(annotation, "nmd"),
        gnomad_af=_annotation_float(annotation, "gnomad_af"),
        gnomad_annotated=_annotation_gnomad_annotated(annotation),
        gnomad_hom_count=_annotation_int(annotation, "gnomad_hom_count"),
        population_frequencies=population_frequencies,
        cadd_raw=_annotation_float(annotation, "cadd_raw"),
        cadd_phred=_annotation_float(annotation, "cadd_phred"),
        revel=_annotation_float(annotation, "revel"),
        sift=_annotation_sift(annotation),
        polyphen=_annotation_polyphen(annotation),
        spliceai_ds_ag=_spliceai_delta(_annotation_float(annotation, "spliceai_ds_ag")),
        spliceai_ds_al=_spliceai_delta(_annotation_float(annotation, "spliceai_ds_al")),
        spliceai_ds_dg=_spliceai_delta(_annotation_float(annotation, "spliceai_ds_dg")),
        spliceai_ds_dl=_spliceai_delta(_annotation_float(annotation, "spliceai_ds_dl")),
        spliceai_max=_annotation_spliceai_max(annotation),
        spliceai_dp_ag=_annotation_int(annotation, "spliceai_dp_ag"),
        spliceai_dp_al=_annotation_int(annotation, "spliceai_dp_al"),
        spliceai_dp_dg=_annotation_int(annotation, "spliceai_dp_dg"),
        spliceai_dp_dl=_annotation_int(annotation, "spliceai_dp_dl"),
        alpha_missense_pathogenicity=_annotation_float(
            annotation, "alpha_missense_pathogenicity"
        ),
        alpha_missense_class=_normalize_alpha_missense_class(
            _annotation_text(annotation, "alpha_missense_class")
        ),
        annotation_extra=_annotation_extra(annotation),
        transcripts=transcripts,
        filter_transcript=(
            _small_filter_transcript_out(filter_annotation) if filter_annotation is not None else None
        ),
        genotypes=[
            GenotypeOut(
                sample=call.sample,
                gt=call.gt,
                gq=int(call.gq) if call.gq is not None else None,
                qual=_small_call_qual(call, record),
                dp=call.dp,
                ad=call.ad or None,
                af=call.af or None,
                ps=call.ps,
            )
            for call in record.calls
        ],
    )


def _group_review_for_pair(
    left: VariantOut,
    right: VariantOut,
):
    for variant, partner in ((left, right), (right, left)):
        review = variant.review
        compound_het_review = review.compound_het if review else None
        if compound_het_review and str(partner.id) in compound_het_review.partner_variant_ids:
            return compound_het_review
    return None


def _variant_gene_keys(variant: VariantOut) -> list[str]:
    """Upper-cased genes a variant hits, primary gene first (for SV second-hit matching)."""
    keys: list[str] = []
    if variant.gene:
        keys.append(variant.gene.upper())
    for symbol in variant.gene_symbols or []:
        upper = str(symbol).upper()
        if upper and upper not in keys:
            keys.append(upper)
    return keys


def _structural_variant_out(
    record: StructuralVariantRecord,
    selected_samples: Sequence[str],
    review: SmallVariantReviewOut | None = None,
    cytoband: CytobandSpan | None = None,
    *,
    sv_recurrence: SvRecurrenceOut | None = None,
    track_mode: bool = False,
    pedigree: FamilyPedigree,
) -> VariantOut:
    """One SV row as the API serves it, with the calls of ``selected_samples`` (every call
    when it is empty) and ``sv_recurrence``, how many other families in CoGA carry it, as the
    page looked it up (``sv_cohort_recurrence``). The page adds where it lies against the genes
    (``gene_location``), ranked for the copy change the row serves, and how many it hits an exon
    of (``gene_count``).

    ``copy_change`` reads the calls the row lists, so a track, which asks for one sample,
    gets that sample's change: a CNV with one copy in the mother and three in her son is a
    loss on her track and a gain on his. ``pedigree`` names the males, who carry one copy
    of chrX and chrY outside the PARs, and each child's parents, whose calls give the SV its
    inheritance (``structural_inheritance_text``, read over every call of the SV, and what each
    parent shows beside it, ``structural_parents``). Its ISCN
    code (``sv_iscn``) reads the same calls, with the ``cytoband`` the page looked up.
    """
    allowed_samples = set(selected_samples)
    calls = [call for call in record.calls if not allowed_samples or call.sample in allowed_samples]
    # A translocation has no length (its END − POS, 0 or 1 bp, is none), as the length
    # filters read it.
    length = (
        None
        if is_translocation_sv_type(record.sv_type)
        else structural_variant_length(sv_len=record.sv_len, start=record.start, end=record.end)
    )
    annotation_extra = _structural_annotation_extra(record, track_mode=track_mode)
    log2_ratios = segment_log2_ratios(record)
    # Drawn by the genome, chromosome and Circos views, for every SV type a gain or loss can be
    # read from (DEL:ME, DUP:TANDEM and CNV among them), not only exact type names.
    change = copy_change(
        record.sv_type,
        [(call.sample, call.gt, call.copy_number) for call in calls],
        chrom=record.chr,
        start=record.start,
        end=record.end,
        pedigree=pedigree,
    )
    if not track_mode:
        inheritance = structural_inheritance_text(record, pedigree)
        if cytoband is not None:
            annotation_extra["cytoband"] = cytoband.label
        if inheritance:
            annotation_extra["inheritance"] = inheritance
    population_frequencies = annotation_extra.get("population_frequencies")
    return VariantOut(
        id=ApiId(record.variant_id),
        chr=record.chr,
        start=record.start,
        end=record.end,
        length=length,
        type=record.sv_type,
        source=record.source,
        qual=calls[0].qual if calls else None,
        read_support=calls[0].read_support if calls else None,
        filter=calls[0].filter if calls else None,
        remote_chr=record.remote_chr,
        remote_start=record.remote_start,
        gene=record.gene_symbols[0] if record.gene_symbols else None,
        gene_symbols=list(record.gene_symbols),
        gene_pli=annotation_extra.get("pli") if isinstance(annotation_extra.get("pli"), (int, float)) else None,
        population_frequencies=population_frequencies if isinstance(population_frequencies, dict) else {},
        annotation_extra=annotation_extra,
        sv_recurrence=sv_recurrence,
        sv_parents=[] if track_mode else structural_parents(record, pedigree),
        review=review,
        genotypes=[
            GenotypeOut(
                sample=call.sample,
                gt=call.gt,
                qual=call.qual,
                read_support=call.read_support,
                filter=call.filter,
                ps=call.phase_set,
                cn=call.copy_number,
                log2_ratio=log2_ratios.get(call.sample),
            )
            for call in calls
        ],
        copy_change=change,
        # A track reads no cytoband, so it has no code.
        iscn=structural_variant_iscn(
            record, calls, change=change, cytoband=cytoband, log2_ratios=log2_ratios, pedigree=pedigree
        ),
    )
