"""The file names Discover looks for in a package folder, by dataset and role
(``DATASET_PATTERNS``), and how it finds the file a pattern names for a family and sample."""

from __future__ import annotations

import glob
from pathlib import Path
import re
from typing import Any


from ..schemas import (
    FamilyManifestFileAvailability,
)

from .family_package_common import _package_path_or_none, package_path_within, path_leaves_package
from .family_package_ccnv import CCNV_FILE_PATTERNS


# Conventional short-read (Illumina) WGS: the joint GATK callset, VEP-annotated, at the top of the
# family folder and named after its assembly, with or without a suffix after `annotated` that names
# what else annotated it (`<family>.GRCh38.annotated.gnomad41j.vcf.gz`). The unannotated callset
# beside it (`<family>.vcf.gz`) is not read, nor is any of two or more annotated ones
# (`_without_ambiguous_short_read_wgs_callsets`).
SHORT_READ_WGS_CALLSET_PATTERNS = (
    "{family_id}.GRCh38.annotated.vcf.gz",
    "{family_id}.GRCh38.annotated.*.vcf.gz",
)


# The file names Discover looks for, by dataset.
DATASET_PATTERNS: dict[str, dict[str, Any]] = {
    "snv": {
        "family_vcf": [
            "snv/{family_id}.annotated.vcf.gz",
            "snv/{family_id}/{family_id}_phased.vcf.gz",
            "snv/{family_id}/{family_id}.vcf.gz",
            "snv/{family_id}_phased.vcf.gz",
            "snv/family.annotated.vcf.gz",
            *SHORT_READ_WGS_CALLSET_PATTERNS,
            # nf-core/lrsvar writes the VEP-annotated callset per sample. For a
            # single-sample family that file *is* the family callset, so these
            # are only rendered when the family has exactly one sample.
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz",
            "snv/annotation/{sample_id}/{sample_id}_annot.vcf.gz",
        ],
        # A family VCF found takes the index beside it (`_index_beside`): these name the
        # index to show as expected when no family VCF is found.
        "index": [
            "snv/{family_id}.annotated.vcf.gz.tbi",
            "snv/{family_id}/{family_id}_phased.vcf.gz.tbi",
            "snv/{family_id}/{family_id}_phased.vcf.gz.csi",
            "snv/{family_id}/{family_id}.vcf.gz.tbi",
            "snv/{family_id}/{family_id}.vcf.gz.csi",
            "snv/{family_id}_phased.vcf.gz.tbi",
            "snv/{family_id}_phased.vcf.gz.csi",
            "snv/family.annotated.vcf.gz.tbi",
            "{family_id}.GRCh38.annotated.vcf.gz.tbi",
            "{family_id}.GRCh38.annotated.vcf.gz.csi",
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.tbi",
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.csi",
            "snv/annotation/{sample_id}/{sample_id}_annot.vcf.gz.tbi",
        ],
        "annotation_tsv": [
            "snv/annotation/{family_id}_annot.tsv.gz",
            "snv/annotation/{family_id}.annot.tsv.gz",
            "snv/{family_id}_annot.tsv.gz",
            "snv/{family_id}.annot.tsv.gz",
        ],
        # A family of two or more samples without a joint VCF: the long-read
        # pipeline's per-sample callsets, read side by side as one callset.
        "sample_vcf": [
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz",
            "snv/annotation/{sample_id}/{sample_id}_annot.vcf.gz",
        ],
        "sample_index": [
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.tbi",
            "snv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.csi",
            "snv/annotation/{sample_id}/{sample_id}_annot.vcf.gz.tbi",
        ],
    },
    "sv_needlr": {
        "family_vcf": [
            "needlr/{family_id}.sv.annotated.vcf.gz",
            "needlr/family.sv.annotated.vcf.gz",
            "sv_needlr/{family_id}.sv.annotated.vcf.gz",
            "sv_needlr/family.sv.annotated.vcf.gz",
            # nf-core/lrsvar: sv/<sample>/annotation/<sample>_sv_phased.needLR.<version>.vcf.gz
            # (sv/<sample>/needlr/ in later runs). The NeedlR release is part of the
            # filename, so only a glob matches.
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz",
            "sv/annotation/{sample_id}/{sample_id}*.needLR.*.vcf.gz",
        ],
        "index": [
            "needlr/{family_id}.sv.annotated.vcf.gz.tbi",
            "needlr/family.sv.annotated.vcf.gz.tbi",
            "sv_needlr/{family_id}.sv.annotated.vcf.gz.tbi",
            "sv_needlr/family.sv.annotated.vcf.gz.tbi",
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz.tbi",
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz.csi",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz.tbi",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz.csi",
            "sv/annotation/{sample_id}/{sample_id}*.needLR.*.vcf.gz.tbi",
        ],
        # Two or more samples: one annotated SV VCF per sample.
        "sample_vcf": [
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz",
            "sv/annotation/{sample_id}/{sample_id}*.needLR.*.vcf.gz",
        ],
        "sample_index": [
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz.tbi",
            "sv/{sample_id}/annotation/{sample_id}*.needLR.*.vcf.gz.csi",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz.tbi",
            "sv/{sample_id}/needlr/{sample_id}*.needLR.*.vcf.gz.csi",
            "sv/annotation/{sample_id}/{sample_id}*.needLR.*.vcf.gz.tbi",
        ],
    },
    "repeats_trgt": {
        # Per-sample roles first: the long-read pipeline never writes a joint
        # TRGT VCF, so a family package usually declares repeats per sample.
        "file": [
            "repeats/{sample_id}/{sample_id}_tr.vcf.gz",
            "repeats/{sample_id}/{sample_id}.trgt.vcf.gz",
            "repeats/{sample_id}/{sample_id}_tr.vcf",
            "repeats/{sample_id}_tr.vcf.gz",
            "repeats/{sample_id}.trgt.vcf.gz",
        ],
        "sample_index": [
            "repeats/{sample_id}/{sample_id}_tr.vcf.gz.csi",
            "repeats/{sample_id}/{sample_id}_tr.vcf.gz.tbi",
            "repeats/{sample_id}/{sample_id}.trgt.vcf.gz.csi",
            "repeats/{sample_id}/{sample_id}.trgt.vcf.gz.tbi",
            "repeats/{sample_id}_tr.vcf.gz.csi",
            "repeats/{sample_id}_tr.vcf.gz.tbi",
        ],
        "family_vcf": [
            "repeats/{family_id}.trgt.vcf.gz",
            "repeats/{family_id}_tr.vcf.gz",
            "repeats/{family_id}.trgt.vcf",
            "repeats/{family_id}_tr.vcf",
            "repeats/family.trgt.vcf.gz",
            "repeats/family.trgt.vcf",
        ],
        "index": [
            "repeats/{family_id}.trgt.vcf.gz.tbi",
            "repeats/{family_id}.trgt.vcf.gz.csi",
            "repeats/{family_id}_tr.vcf.gz.tbi",
            "repeats/{family_id}_tr.vcf.gz.csi",
            "repeats/{family_id}.trgt.vcf.tbi",
            "repeats/{family_id}.trgt.vcf.csi",
            "repeats/{family_id}_tr.vcf.tbi",
            "repeats/{family_id}_tr.vcf.csi",
            "repeats/family.trgt.vcf.gz.tbi",
            "repeats/family.trgt.vcf.gz.csi",
            "repeats/family.trgt.vcf.tbi",
            "repeats/family.trgt.vcf.csi",
        ],
    },
    "wisecondorx": {
        "bins": [
            "wisecondorx/{sample_id}/bins.bed",
            "wisecondorx/{sample_id}/sample_bins.bed",
            "wisecondorx/{sample_id}/{sample_id}_bins.bed",
        ],
        "segments": [
            "wisecondorx/{sample_id}/segments.bed",
            "wisecondorx/{sample_id}/sample_segments.bed",
            "wisecondorx/{sample_id}/{sample_id}_segments.bed",
        ],
    },
    # ccnv's output of a conventional NIPT's maternal plasma (family_package_ccnv.py).
    "ccnv": CCNV_FILE_PATTERNS,
    "qdnaseq": {
        "bins": [
            # nf-core/lrsvar writes QDNAseq output as BED beside the HiFiCNV
            # results rather than as CSV under a QDNAseq/ directory, and names
            # the files after the caller: <sample>_cnv_qdnaseq_<role>.bed.
            # `bins` is the per-bin copy-number (log2 ratio) track; `raw_bins`
            # holds uncorrected read counts and `calls` the discrete call, both
            # of which the interval tracks have no axis for.
            "cnv/{sample_id}/{sample_id}_cnv_qdnaseq_bins.bed",
            # The PGT pipeline (nf-cmgg/copgtm) writes one CSV per sample with
            # both columns: `copynumber` (the per-bin log2 ratio, read as bins)
            # and `segmented` (the bin's segment level, read as segments).
            "qdnaseq/{sample_id}_cnv.csv",
            "QDNAseq/{sample_id}/bins.csv",
            "QDNAseq/{sample_id}/sample_bins.csv",
            "QDNAseq/{sample_id}/{sample_id}_bins.csv",
            "QDNAseq/{sample_id}.bins.csv",
            "QDNAseq/{sample_id}_bins.csv",
            "QDNAseq/{sample_id}_cnv_results.csv",
            "QDNAseq/{sample_id}.csv",
            "qdnaseq/{sample_id}/bins.csv",
            "qdnaseq/{sample_id}/sample_bins.csv",
            "qdnaseq/{sample_id}/{sample_id}_bins.csv",
            "qdnaseq/{sample_id}.bins.csv",
            "qdnaseq/{sample_id}_bins.csv",
            "qdnaseq/{sample_id}_cnv_results.csv",
            "qdnaseq/{sample_id}.csv",
        ],
        "segments": [
            # lrsvar abbreviates this one to `_segs`.
            "cnv/{sample_id}/{sample_id}_cnv_qdnaseq_segs.bed",
            "cnv/{sample_id}/{sample_id}_cnv_qdnaseq_segments.bed",
            "qdnaseq/{sample_id}_cnv.csv",
            "QDNAseq/{sample_id}/segments.csv",
            "QDNAseq/{sample_id}/sample_segments.csv",
            "QDNAseq/{sample_id}/{sample_id}_segments.csv",
            "QDNAseq/{sample_id}.segments.csv",
            "QDNAseq/{sample_id}_segments.csv",
            "QDNAseq/{sample_id}_cnv_results.csv",
            "qdnaseq/{sample_id}/segments.csv",
            "qdnaseq/{sample_id}/sample_segments.csv",
            "qdnaseq/{sample_id}/{sample_id}_segments.csv",
            "qdnaseq/{sample_id}.segments.csv",
            "qdnaseq/{sample_id}_segments.csv",
            "qdnaseq/{sample_id}_cnv_results.csv",
        ],
    },
    "apcad": {
        "family_vcf": [
            "APCAD/{family_id}_embryo_filtered_imp_parent.vcf.gz",
            "APCAD/{family_id}_embryo_filtered_imp_parent.vcf",
            "APCAD/{family_id}.apcad.vcf.gz",
            "APCAD/{family_id}.apcad.vcf",
            "APCAD/{family_id}.vcf.gz",
            "APCAD/{family_id}.vcf",
            "APCAD/family.apcad.vcf.gz",
            "APCAD/family.apcad.vcf",
            "APCAD/family.vcf.gz",
            "APCAD/family.vcf",
            "apcad/{family_id}_embryo_filtered_imp_parent.vcf.gz",
            "apcad/{family_id}_embryo_filtered_imp_parent.vcf",
            "apcad/{family_id}.apcad.vcf.gz",
            "apcad/{family_id}.apcad.vcf",
            "apcad/{family_id}.vcf.gz",
            "apcad/{family_id}.vcf",
            "apcad/family.apcad.vcf.gz",
            "apcad/family.apcad.vcf",
            "apcad/family.vcf.gz",
            "apcad/family.vcf",
        ],
        "index": [
            "APCAD/{family_id}_embryo_filtered_imp_parent.vcf.gz.tbi",
            "APCAD/{family_id}_embryo_filtered_imp_parent.vcf.gz.csi",
            "APCAD/{family_id}.apcad.vcf.gz.tbi",
            "APCAD/{family_id}.apcad.vcf.gz.csi",
            "APCAD/{family_id}.vcf.gz.tbi",
            "APCAD/{family_id}.vcf.gz.csi",
            "APCAD/family.apcad.vcf.gz.tbi",
            "APCAD/family.apcad.vcf.gz.csi",
            "APCAD/family.vcf.gz.tbi",
            "APCAD/family.vcf.gz.csi",
            "apcad/{family_id}_embryo_filtered_imp_parent.vcf.gz.tbi",
            "apcad/{family_id}_embryo_filtered_imp_parent.vcf.gz.csi",
            "apcad/{family_id}.apcad.vcf.gz.tbi",
            "apcad/{family_id}.apcad.vcf.gz.csi",
            "apcad/{family_id}.vcf.gz.tbi",
            "apcad/{family_id}.vcf.gz.csi",
            "apcad/family.apcad.vcf.gz.tbi",
            "apcad/family.apcad.vcf.gz.csi",
            "apcad/family.vcf.gz.tbi",
            "apcad/family.vcf.gz.csi",
        ],
        "bed": [
            "APCAD/{sample_id}.apcad.vcf.gz",
            "APCAD/{sample_id}.apcad.vcf",
            "APCAD/{sample_id}.vcf.gz",
            "APCAD/{sample_id}.vcf",
            "APCAD/{sample_id}.apcad.bed",
            "APCAD/{sample_id}.bed",
            "APCAD/{sample_id}.apcad.tsv",
            "apcad/{sample_id}.apcad.bed",
            "apcad/{sample_id}.bed",
            "apcad/{sample_id}.apcad.tsv",
            "apcad/{sample_id}.apcad.vcf.gz",
            "apcad/{sample_id}.apcad.vcf",
            "apcad/{sample_id}.vcf.gz",
            "apcad/{sample_id}.vcf",
        ],
        # The PGT pipeline (nf-cmgg/copgtm) splits the family into one trio
        # VCF per embryo -- the father's and mother's imputed genotypes beside
        # the embryo's own calls with their allele depths -- and filters it to
        # the biallelic SNVs the embryo was called at. Only embryos have one.
        "vcf": [
            "split_trio/filter_trio/{sample_id}.trio_filtered.vcf.gz",
            "split_trio/filter_trio/{sample_id}.trio_filtered.vcf",
        ],
        "sample_index": [
            "split_trio/filter_trio/{sample_id}.trio_filtered.vcf.gz.tbi",
            "split_trio/filter_trio/{sample_id}.trio_filtered.vcf.gz.csi",
        ],
        # Newer runs of the PGT pipeline also write the sites their APCAD read for
        # each embryo (the parents homozygous for opposite alleles, the embryo read
        # deep enough), with the embryo's allele fraction and the parent each
        # alternate allele came from: read in place of the embryo's trio VCF.
        "parental_table": ["apcad/{sample_id}_APCAD_parental_data.csv"],
        # And the sites where one parent is heterozygous, with the embryo's allele
        # fraction: read beside the APCAD, for the parental-origin view of an
        # aneuploid chromosome.
        "segregation_table": ["apcad/{sample_id}_APCAD_segregation_data.csv"],
    },
    "pcf": {
        # The PGT pipeline (nf-cmgg/copgtm) keeps its PCF output beside the
        # APCAD plots. Only the segment table is read: a PCF drawn in a plot
        # alone is not imported.
        "maternal": [
            "PCF/{sample_id}_pcf_mat_data.csv",
            "PCF/{sample_id}.pcf.mat_data.csv",
            "pcf/{sample_id}_pcf_mat_data.csv",
            "pcf/{sample_id}.pcf.mat_data.csv",
            "apcad/{sample_id}_pcf_mat_data.csv",
            "apcad/{sample_id}.pcf.mat_data.csv",
        ],
        "paternal": [
            "PCF/{sample_id}_pcf_pat_data.csv",
            "PCF/{sample_id}.pcf.pat_data.csv",
            "pcf/{sample_id}_pcf_pat_data.csv",
            "pcf/{sample_id}.pcf.pat_data.csv",
            "apcad/{sample_id}_pcf_pat_data.csv",
            "apcad/{sample_id}.pcf.pat_data.csv",
        ],
    },
    "haplotypes": {
        "family_vcf": [
            # The PGT pipeline (nf-cmgg/copgtm) re-phases the couple, the
            # embryos and the index together with SHAPEIT5, using the pedigree,
            # and keeps the sites where anyone carries the alternate allele.
            "phasing/shapeit_filter/{family_id}_shapeit_rephased_final.vcf.gz",
            "GLIMPSE2/{family_id}_phased_final.vcf.gz",
            "GLIMPSE2/{family_id}_phased_final.vcf",
            "GLIMPSE2/{family_id}.glimpse2.vcf.gz",
            "GLIMPSE2/{family_id}.glimpse2.vcf",
            "GLIMPSE2/{family_id}.vcf.gz",
            "GLIMPSE2/{family_id}.vcf",
            "GLIMPSE2/family.glimpse2.vcf.gz",
            "GLIMPSE2/family.glimpse2.vcf",
            "GLIMPSE2/family.vcf.gz",
            "GLIMPSE2/family.vcf",
            "haplotypes/{family_id}_phased_final.vcf.gz",
            "haplotypes/{family_id}_phased_final.vcf",
            "haplotypes/{family_id}.glimpse2.vcf.gz",
            "haplotypes/{family_id}.glimpse2.vcf",
            "haplotypes/{family_id}.vcf.gz",
            "haplotypes/{family_id}.vcf",
            "haplotypes/family.glimpse2.vcf.gz",
            "haplotypes/family.glimpse2.vcf",
            "haplotypes/family.vcf.gz",
            "haplotypes/family.vcf",
        ],
        "index": [
            "phasing/shapeit_filter/{family_id}_shapeit_rephased_final.vcf.gz.tbi",
            "phasing/shapeit_filter/{family_id}_shapeit_rephased_final.vcf.gz.csi",
            "GLIMPSE2/{family_id}_phased_final.vcf.gz.tbi",
            "GLIMPSE2/{family_id}_phased_final.vcf.gz.csi",
            "GLIMPSE2/{family_id}.glimpse2.vcf.gz.tbi",
            "GLIMPSE2/{family_id}.glimpse2.vcf.gz.csi",
            "GLIMPSE2/{family_id}.vcf.gz.tbi",
            "GLIMPSE2/{family_id}.vcf.gz.csi",
            "GLIMPSE2/family.glimpse2.vcf.gz.tbi",
            "GLIMPSE2/family.glimpse2.vcf.gz.csi",
            "GLIMPSE2/family.vcf.gz.tbi",
            "GLIMPSE2/family.vcf.gz.csi",
            "haplotypes/{family_id}_phased_final.vcf.gz.tbi",
            "haplotypes/{family_id}_phased_final.vcf.gz.csi",
            "haplotypes/{family_id}.glimpse2.vcf.gz.tbi",
            "haplotypes/{family_id}.glimpse2.vcf.gz.csi",
            "haplotypes/{family_id}.vcf.gz.tbi",
            "haplotypes/{family_id}.vcf.gz.csi",
            "haplotypes/family.glimpse2.vcf.gz.tbi",
            "haplotypes/family.glimpse2.vcf.gz.csi",
            "haplotypes/family.vcf.gz.tbi",
            "haplotypes/family.vcf.gz.csi",
        ],
        "file": [
            "GLIMPSE2/{sample_id}.glimpse2.bcf",
            "haplotypes/{sample_id}.glimpse2.bcf",
        ],
        "bcf_index": [
            "GLIMPSE2/{sample_id}.glimpse2.bcf.csi",
            "haplotypes/{sample_id}.glimpse2.bcf.csi",
        ],
        # The PGT pipeline's reading of which haplotype of the affected parent
        # is the affected one. The files are named after that parent.
        "haplotype_origin": ["phasing/haplotype_origin/*_affected_normal_haplotype.csv"],
        "haplotype_conclusion": ["phasing/haplotype_origin/*_haplotype_conclusion.txt"],
    },
    "paraphase": {
        "json": [
            "paraphase/{sample_id}.paraphase.json",
            "paraphase/{sample_id}/{sample_id}.paraphase.json",
            "paraphase/{sample_id}.json",
            # Tolerate a suffixed per-sample directory (e.g. a copy artefact
            # such as "HG002 2") so the package still discovers cleanly.
            "paraphase/{sample_id}*/{sample_id}.paraphase.json",
        ],
        "bam": [
            "paraphase/{sample_id}/{sample_id}.paraphase.bam",
            "paraphase/{sample_id}*/{sample_id}.paraphase.bam",
        ],
    },
    # ---- nf-core/lrsvar long-read datasets (all per-sample) ----------------
    "cnv": {
        "vcf": [
            "cnv/{sample_id}/annotation/{sample_id}_annot.vcf.gz",
            "cnv/annotation/{sample_id}/{sample_id}_annot.vcf.gz",
            "cnv/{sample_id}/{sample_id}*.vcf.gz",
        ],
        "index": [
            "cnv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.tbi",
            "cnv/{sample_id}/annotation/{sample_id}_annot.vcf.gz.csi",
            "cnv/annotation/{sample_id}/{sample_id}_annot.vcf.gz.tbi",
            "cnv/{sample_id}/{sample_id}*.vcf.gz.tbi",
        ],
        "copy_number_bedgraph": [
            "cnv/{sample_id}/{sample_id}*.copynum.bedgraph",
            "cnv/{sample_id}/{sample_id}.copynum.bedgraph",
        ],
        "depth_bigwig": [
            "cnv/{sample_id}/{sample_id}*.depth.bw",
        ],
        # HiFiCNV names this one after both the run and the sample, so the
        # reference package carries `HG002.HG002.maf.bw`; the wildcard after
        # the first {sample_id} absorbs the repeat.
        "maf_bigwig": [
            "cnv/{sample_id}/{sample_id}*.maf.bw",
        ],
        "summary_html": [
            "cnv/{sample_id}/annotation/{sample_id}_annot.vcf.gz_summary.html",
        ],
    },
    "mito": {
        "vcf": [
            "mito/{sample_id}/{sample_id}.vcf.gz",
            "mito/{sample_id}.vcf.gz",
            # nf-cmgg/lrsvar: mitorsaw's chrM calls of the sample.
            "mito/snv/{sample_id}/{sample_id}.vcf.gz",
        ],
        "index": [
            "mito/{sample_id}/{sample_id}.vcf.gz.tbi",
            "mito/{sample_id}/{sample_id}.vcf.gz.csi",
            "mito/{sample_id}.vcf.gz.tbi",
            "mito/snv/{sample_id}/{sample_id}.vcf.gz.tbi",
        ],
        "annotation_tsv": [
            "mito/annotation/{sample_id}/{sample_id}_snv_annot.txt",
            "mito/{sample_id}/annotation/{sample_id}_snv_annot.txt",
            # nf-cmgg/lrsvar names its mutserve annotation of the chrM calls without `snv`.
            "mito/annotation/{sample_id}/{sample_id}_annot.txt",
        ],
        "sv_vcf": [
            "mito/{sample_id}/{sample_id}_sv.vcf.gz",
            "mito/{sample_id}_sv.vcf.gz",
        ],
        "sv_index": [
            "mito/{sample_id}/{sample_id}_sv.vcf.gz.tbi",
            "mito/{sample_id}/{sample_id}_sv.vcf.gz.csi",
        ],
        "sv_annotation_tsv": [
            "mito/annotation/{sample_id}/{sample_id}_sv_annot.txt",
            "mito/{sample_id}/annotation/{sample_id}_sv_annot.txt",
        ],
    },
    "alignments": {
        "file": [
            "bams/{sample_id}.cram",
            "bams/{sample_id}.bam",
            # nf-LRSvar trios: one folder per sample. Literal names, so a sibling
            # (<sample>_phased.bam) is never taken for the sample's alignment.
            "bams/{sample_id}/{sample_id}.cram",
            "bams/{sample_id}/{sample_id}.bam",
            "alignments/{sample_id}.cram",
            "alignments/{sample_id}.bam",
            # The PGT pipeline's per-sample CRAMs; a suffix after the sample id
            # (a depth or tool tag) is allowed after a dot only, so S1 never
            # takes S10's file.
            "cram/{sample_id}.cram",
            "cram/{sample_id}.*.cram",
            # Short-read WGS: one folder per sample at the top of the family folder.
            "{sample_id}/{sample_id}.cram",
            "{sample_id}/{sample_id}.bam",
            "{sample_id}.cram",
            "{sample_id}.bam",
        ],
        "index": [
            "bams/{sample_id}.cram.crai",
            "bams/{sample_id}.bam.bai",
            "bams/{sample_id}/{sample_id}.cram.crai",
            "bams/{sample_id}/{sample_id}.bam.bai",
            "alignments/{sample_id}.cram.crai",
            "alignments/{sample_id}.bam.bai",
            "cram/{sample_id}.cram.crai",
            "cram/{sample_id}.crai",
            "cram/{sample_id}.*.cram.crai",
            "{sample_id}/{sample_id}.cram.crai",
            "{sample_id}/{sample_id}.bam.bai",
            "{sample_id}.cram.crai",
            "{sample_id}.bam.bai",
        ],
    },
    "qc": {
        # The first that exists is the one to link: the pipeline's own report of the
        # sample (nf-cmgg/lrsvar writes <sample>_<family>_qc_report.html, which
        # summarises its NanoPlot and mosdepth), then MultiQC's, then NanoPlot's.
        # A targeted run (LR-AS, adaptive sampling) writes its NanoPlot and mosdepth
        # over the targets to the *_ontarget folders. They come first: their depth is
        # the one read for a targeted analysis (TARGETED_ANALYSIS_TYPES), and a
        # whole-genome run has none.
        "report": [
            "qc/report/{sample_id}/{sample_id}_{family_id}_qc_report.html",
            "qc/multiqc/{sample_id}/multiqc_report.html",
            "qc/multiqc/multiqc_report.html",
            "qc/nanoplot_ontarget/{sample_id}/{sample_id}NanoPlot-report.html",
            "qc/nanoplot/{sample_id}/{sample_id}NanoPlot-report.html",
            "qc/nanoplot/{sample_id}/NanoPlot-report.html",
            "qc/{sample_id}/*report*.html",
            # The PGT pipeline (nf-cmgg/copgtm) runs Qualimap bamqc per sample.
            "qualimap/{sample_id}/qualimapReport.html",
        ],
        "read_stats": [
            "qc/nanoplot_ontarget/{sample_id}/{sample_id}NanoStats.txt",
            "qc/nanoplot/{sample_id}/{sample_id}NanoStats.txt",
            "qc/nanoplot/{sample_id}/NanoStats.txt",
        ],
        "depth_summary": [
            "qc/depth_ontarget/{sample_id}/{sample_id}.mosdepth.summary.txt",
            "qc/depth/{sample_id}/{sample_id}.mosdepth.summary.txt",
            "qc/mosdepth/{sample_id}/{sample_id}.mosdepth.summary.txt",
        ],
        "depth_regions": [
            "qc/depth_ontarget/{sample_id}/{sample_id}.regions.bed.gz",
            "qc/depth/{sample_id}/{sample_id}.regions.bed.gz",
            "qc/mosdepth/{sample_id}/{sample_id}.regions.bed.gz",
        ],
        "depth_global_dist": [
            "qc/depth_ontarget/{sample_id}/{sample_id}.mosdepth.global.dist.txt",
            "qc/depth/{sample_id}/{sample_id}.mosdepth.global.dist.txt",
            "qc/mosdepth/{sample_id}/{sample_id}.mosdepth.global.dist.txt",
        ],
        # ---- PGT pipeline (nf-cmgg/copgtm) QC, per sample ----
        "qualimap_summary": ["qualimap/{sample_id}/genome_results.txt"],
        "mean_coverage": ["mean/{sample_id}_coverage.csv"],
        "sex_check": ["ngsbits/{sample_id}.tsv"],
        # ---- PGT pipeline QC, one table per family ----
        "ado_adi": ["picard/{family_id}_ADO_ADI.csv"],
        "concordance": ["rtgtools/{family_id}_cohort_concordance.csv"],
        "imputed_concordance": ["rtgtools/{family_id}_imputed_concordance.csv"],
        "kinship": ["king/{family_id}.kin0"],
    },
    # Family-level Nextflow run record (traceability, not variant data).
    "pipeline_info": {
        "params": ["pipeline_info/params_*.json", "pipeline_info/params.json"],
        "versions": [
            "pipeline_info/software_versions.yaml",
            "pipeline_info/software_versions.yml",
            # The nf-core template names it after the pipeline
            # (copgtm_software_mqc_versions.yml for nf-cmgg/copgtm).
            "pipeline_info/*software_mqc_versions.yml",
        ],
        "execution_trace": ["pipeline_info/execution_trace_*.txt"],
        "execution_report": ["pipeline_info/execution_report_*.html"],
    },
}


def _format_pattern(pattern: str, *, family_id: str, sample_id: str | None = None) -> str:
    return pattern.format(family_id=family_id, sample_id=sample_id or "")


_GLOB_METACHARACTERS = ("*", "?", "[")


_NATURAL_SORT_SPLIT = re.compile(r"(\d+)")


def _has_glob(value: str) -> bool:
    return any(character in value for character in _GLOB_METACHARACTERS)


def _natural_sort_key(value: str) -> tuple[tuple[int, int | str], ...]:
    """Sort key that orders embedded numbers numerically, so ``needLR.10.0`` sorts
    after ``needLR.4.0`` (plain lexicographic order would put ``10`` first).
    Digit runs sort before text runs at the same position so the tuple elements
    stay mutually comparable."""
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.lower())
        for part in _NATURAL_SORT_SPLIT.split(value)
        if part != ""
    )


def _glob_candidate_paths(root: Path, pattern: str) -> list[str]:
    """Package-relative paths of existing files matching a glob pattern, newest-looking
    last (natural sort).

    Pipeline outputs embed a tool version in the filename (``…needLR.4.0.vcf.gz``) or a
    directory suffix, so a literal candidate path cannot match them. Every hit is put
    back through ``_resolve_package_path`` so the containment guard still applies: a
    match that resolves outside the package root (via a symlink) is dropped rather than
    returned.
    """
    normalized = pattern.strip().lstrip("/")
    if not normalized or ".." in Path(normalized).parts:
        return []
    root_resolved = root.resolve()
    try:
        hits = list(root_resolved.glob(normalized))
    except (OSError, ValueError, NotImplementedError, IndexError):
        return []
    matches: list[str] = []
    for hit in hits:
        try:
            value = str(hit.relative_to(root_resolved))
        except ValueError:
            continue
        resolved = _package_path_or_none(root_resolved, value)
        if resolved is None or not resolved.is_file():
            continue
        matches.append(value)
    return sorted(matches, key=_natural_sort_key)


def _candidate_paths(root: Path, pattern: str, *, family_id: str, sample_id: str | None = None) -> list[str]:
    """The files in the package that ``pattern`` names for the family and sample, newest-looking
    last (``_glob_candidate_paths``).

    The IDs are names. A pattern's own wildcards match, but an ID's ``*``, ``?`` or ``[``
    matches only itself, so sample ``S?`` never takes ``S1``'s file; and a path an ID leads
    out of the package is not looked up (``package_path_within``)."""
    if _has_glob(pattern):
        # Only the discovery scanner understands globs; a written manifest always holds the
        # concrete path a glob resolved to, so validation and import keep treating manifest
        # values as literal paths.
        escaped = _format_pattern(
            pattern,
            family_id=glob.escape(family_id),
            sample_id=glob.escape(sample_id) if sample_id else sample_id,
        )
        return _glob_candidate_paths(root, escaped)
    value = _format_pattern(pattern, family_id=family_id, sample_id=sample_id)
    path = package_path_within(root, value)
    return [value] if path is not None and path.is_file() else []


def _choose_candidate_path(
    root: Path,
    patterns: list[str],
    *,
    family_id: str,
    sample_id: str | None = None,
) -> tuple[str, bool]:
    """The first of ``patterns`` that names a file in the package for the family and
    sample (``_candidate_paths``; of a glob's files the newest-looking), and True; else the
    path to show as expected, and False."""
    literal: list[str] = []
    for pattern in patterns:
        matches = _candidate_paths(root, pattern, family_id=family_id, sample_id=sample_id)
        if matches:
            return matches[-1], True
        if not _has_glob(pattern):
            literal.append(_format_pattern(pattern, family_id=family_id, sample_id=sample_id))
    # Nothing matched: fall back to a literal candidate for the "expected path" display
    # so a glob pattern is never written into a manifest, and to one in the package
    # when an ID leads the first ones out of it.
    expected = next((value for value in literal if not path_leaves_package(value)), None)
    if expected is None:
        expected = literal[0] if literal else _format_pattern(patterns[0], family_id=family_id, sample_id=sample_id)
    return expected, False


def _index_beside(root: Path, vcf_value: str) -> tuple[str, bool]:
    """The index of the package's VCF ``vcf_value``: the file beside it named after it
    (``<vcf>.tbi``, else ``<vcf>.csi``), and True; else the ``.tbi`` to show as expected, and
    False. Never another file's index, which an index pattern of its own could find (a glob's
    newest-looking index beside an older VCF)."""
    for suffix in (".tbi", ".csi"):
        value = f"{vcf_value}{suffix}"
        path = package_path_within(root, value)
        if path is not None and path.is_file():
            return value, True
    return f"{vcf_value}.tbi", False


def _availability_file(
    *,
    root: Path,
    role: str,
    path_value: str,
    sample_id: str | None = None,
    exists: bool | None = None,
) -> FamilyManifestFileAvailability:
    """The file ``path_value`` as Discover lists it. ``exists`` is what a caller's own look-up
    of this path found (``_choose_candidate_path``, ``_index_beside``); without it the path is
    looked up here."""
    if exists is None:
        path = package_path_within(root, path_value)
        exists = path is not None and path.is_file()
    return FamilyManifestFileAvailability(role=role, path=path_value, exists=exists, sample_id=sample_id)
