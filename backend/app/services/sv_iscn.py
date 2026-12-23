"""The ISCN code of a structural variant that changes the copy number, as its card names it.

ISCN writes a copy-number change found by sequencing as it writes one found by microarray:
``seq[GRCh38] 16p12.1p11.2(21512000_29567296)x1``, the assembly, the chromosome with the bands
of the SV's first base and its last, its coordinates as its caller gives them (the card's locus)
and the copies its carriers have of it. An SV that spans its chromosome
(``cytoband_labels.spans_chromosome``: within ``WHOLE_CHROMOSOME_MARGIN``, 1 Mb, of each end of
its unique sequence) is the whole chromosome, which ISCN writes without bands or coordinates:
``seq[GRCh38] (21)x3``.

The copies are read from each carrier's call, never assumed:

* a copy number the caller states (HiFiCNV's ``CN``);
* for a segment call (``segment_calls``: QDNAseq, WisecondorX), the log2 ratio of the segment it
  was made of: the copies it reads, two copies times 2^ratio, as a whole number within
  ``WHOLE_COPY_TOLERANCE`` of one, else as the two whole numbers around it (``x1~2``), as ISCN
  writes a mosaic. WisecondorX reads chrX and chrY against a reference of the sample's own sex,
  which does not say how many copies that is: none there;
* for any other SV, its genotype, against the copies the carrier usually has (one for a male on
  chrX or chrY outside the PARs): a heterozygous loss leaves one copy, a homozygous loss or a
  male's none; a heterozygous gain makes three, a male's two. A homozygous gain does not say how
  many copies it adds, a call with a missing allele not whether the other copy is changed, and
  one with two ALT alleles (``1/2``) not what each does.

Where the carriers have different copies, or one carrier's copies cannot be read, the code names
none. An SV that changes no copy, or whose bands are not known (a chromosome without named bands,
the mitochondrion, an assembly without cytobands), has no code.
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence

from ..schemas.common import CopyChange
from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .cytoband_labels import CytobandSpan
from .compound_het_phase import FamilyPedigree
from .data_scope import AUTOSOMES, normalize_chromosome
from .genotypes import call_alleles, genotype_has_alt
from .segment_calls import SEGMENT_CALLERS
from .sv_copy_change import COPY_LOSS

# How far from a whole number of copies a segment's level may read and still be that number:
# two copies times 2^ratio, so a loss at −0.85 (1.11 copies) is one copy and one at −0.5 (1.41)
# a mosaic between one and two.
WHOLE_COPY_TOLERANCE = 0.2
_TWO_COPIES = 2


def segment_log2_ratios(record: StructuralVariantRecord) -> dict[str, float]:
    """Each sample's log2 ratio of the segment a segment call was made of, from the call's
    annotation (``segment_calls.segment_annotation``); none for another caller's SV."""
    return {
        str(annotation["sample"]): float(annotation["segment"]["log2_ratio"])
        for annotation in record.annotations
        if isinstance(annotation.get("segment"), dict) and annotation.get("sample")
    }


def iscn_bands(chrom: str, cytoband: str) -> str:
    """The bands of a cytoband label (``cytoband_labels.format_cytoband_label``) as ISCN writes
    them: the chromosome once, then the first band and the last, ``16p12.1-16p11.2`` as
    ``16p12.1p11.2``; one band as it is."""
    first, _, last = cytoband.partition("-")
    return first + last.removeprefix(normalize_chromosome(chrom))


def segment_copies(log2_ratio: float, *, source: str, chrom: str) -> str | None:
    """The copies a segment call's log2 ratio reads (see the module docstring)."""
    if SEGMENT_CALLERS[source] == "own_sex" and normalize_chromosome(chrom) not in AUTOSOMES:
        return None
    copies = _TWO_COPIES * 2**log2_ratio
    whole = round(copies)
    if abs(copies - whole) <= WHOLE_COPY_TOLERANCE:
        return str(whole)
    return f"{math.floor(copies)}~{math.ceil(copies)}"


def genotype_copies(gt: str, change: CopyChange, *, single_copy: bool) -> str | None:
    """The copies a carrier of a loss or gain has, by its genotype (see the module docstring)."""
    alleles = call_alleles(gt)
    if alleles is None:
        return None
    if single_copy:
        return "0" if change == COPY_LOSS else "2"
    if len(alleles) != 2 or len(set(alleles) - {"0"}) != 1:
        return None
    if "0" in alleles:
        return "1" if change == COPY_LOSS else "3"
    return "0" if change == COPY_LOSS else None


def _carrier_copies(
    record: StructuralVariantRecord,
    call: StructuralVariantCall,
    change: CopyChange,
    *,
    log2_ratios: Mapping[str, float],
    single_copy: frozenset[str],
) -> str | None:
    if call.copy_number is not None:
        return str(call.copy_number)
    if record.source in SEGMENT_CALLERS:
        ratio = log2_ratios.get(call.sample)
        return None if ratio is None else segment_copies(ratio, source=record.source, chrom=record.chr)
    return genotype_copies(call.gt, change, single_copy=call.sample in single_copy)


def structural_variant_iscn(
    record: StructuralVariantRecord,
    calls: Sequence[StructuralVariantCall],
    *,
    change: CopyChange | None,
    cytoband: CytobandSpan | None,
    log2_ratios: Mapping[str, float],
    pedigree: FamilyPedigree,
) -> str | None:
    """The SV's ISCN code (see the module docstring), read over the carriers among ``calls``;
    ``change`` is its copy change (``sv_copy_change.copy_change``), ``cytoband`` its bands and
    ``log2_ratios`` its segment calls' ratios (``segment_log2_ratios``)."""
    if change is None or cytoband is None or not pedigree.assembly_name:
        return None
    located = (
        f"({normalize_chromosome(record.chr)})"
        if cytoband.whole_chromosome
        else f"{iscn_bands(record.chr, cytoband.label)}({record.start}_{record.end})"
    )
    region = f"seq[{pedigree.assembly_name}] {located}"
    single_copy = pedigree.single_copy_samples([(record.chr, record.start), (record.chr, record.end)])
    copies = {
        _carrier_copies(record, call, change, log2_ratios=log2_ratios, single_copy=single_copy)
        for call in calls
        if genotype_has_alt(call.gt)
    }
    if len(copies) != 1 or None in copies:
        return region
    return f"{region}x{copies.pop()}"
