"""The sections of the signed analysis record that describe what the analysis looked at.

A sign-out closes and freezes the family's analysis (owner decision of 2026-10-14: the
medical sign-off of the patient report happens in the EPD, which refers to this record by
its report code). Besides the reported reviews and the checks
(``report_signout_service.build_report_snapshot``), the record freezes, each as a section
of its own:

* ``variant_descriptions`` — each reported variant as the analyst reviewed it: gene,
  transcript, HGVS c. and p., consequence and each sample's genotype for a small variant;
  type, locus, length, the genes its annotation names, the genes it overlaps by the assembly's
  transcripts in its card's order, and each sample's genotype and copy number for a structural
  variant or CNV, one entry per callset or caller that calls it (REQ-TRACE-007);
* ``gene_panels`` — each gene-panel version the family's searches applied, with the release
  of its source (REQ-CARR-003; ``panel_use_audit``);
* ``reference_data`` — beside the manifest's modules, the releases of the reference data
  the analysis read: the gene reference for the reported variants' genes, the clinical CNV
  knowledgebase, and the ClinVar release CoGA loaded itself (``clinvar_coga``), which the
  reported variants' *ClinVar (CoGA)* values are of. PanelApp states a release per panel, which
  ``gene_panels`` holds;
* ``repeat_expansions`` — each TRGT call of the family's samples, with its status as CoGA
  classifies it at sign-out and the thresholds and catalogue behind it; beside each allele its
  near-boundary warning, and per locus QA's record of TRGT's counting units there
  (``repeat_count_units``), each as they stood at sign-out. The record of one of a family's
  analyses holds the calls when they are that analysis's, by the sources they are stored under
  (``finding_kinds_held``), and no call otherwise;
* ``paraphase`` — each Paraphase result of the family's samples, with its status as CoGA
  classifies it at sign-out and the catalogue rule behind it; the record of one analysis, as
  for the repeat calls;
* ``coverage_tracks`` — each coverage track of the family's samples, per sample and caller:
  what it holds as the depth readers read it (read depth, a log2 ratio or unknown: a coverage
  BED what it declared), and the file(s) it was loaded from, from where and when
  (owner decision of 2026-10-20), so it stays traceable which kind of coverage a depth check
  rested on;
* ``package_intake`` — per analysis the family was imported for (the monogenic and the
  conventional NIPT of each pregnancy each have their own), the delivered package its last package import came
  from (its run, the SHA-256 of the pipeline's package file, the revision imported and that
  package's SHA-256) and each correction made to it in CoGA before the import: every field
  changed, its value before and after and whether the pipeline used it (a member's sex or
  parents, the couples), why, by whom and when (``import_delivery_revisions``; owner decision of
  2026-11-10). A family not imported from a delivery holds ``{"deliveries": []}``;
* ``pgt_analysis`` — in a PGT family (one with an embryo) only: the PGT analysis at the ROI,
  each embryo's call with what it rests on, as the family page shows it (``pgt_analysis``,
  REQ-PGT-005). Null for a family without an embryo, and for a monogenic NIPT family none of
  whose embryos has haplotype blocks of its own: its fetus is an embryo member without data of
  its own.
* ``nipt`` — in a monogenic NIPT family only: its NIPT analysis as the NIPT page shows it, the
  reported variants' classification among it, and the inputs it ran with
  (``signed_record_nipt``). Null in another family's record.
* ``cnipt`` — in a family that holds a ccnv output only (a conventional NIPT): each maternal
  plasma's result as the cNIPT page shows it, with the bounds it applied and the inputs it
  read (``signed_record_cnipt``). Null in another family's record.

A section with an ``application`` is held by that application's families alone. Every
section is built inside a savepoint. A section that cannot be read is frozen as
``{"unavailable": <a fixed sentence>}``, never as an empty one that would read as "nothing
there", and ``report_signout_service.snapshot_gaps`` names it. Every record holds
every section (a section of one application, that application's families' records only).

Adding a section (as the PGT and NIPT results were added):

1. write its model in ``schemas/signed_record.py`` and its builder here, ``async (session,
   inputs) -> <its model>``, deterministic (lists sorted, no clock, no random order), reading
   what the analysis showed the analyst;
2. add it to ``RECORD_SECTIONS``, to ``RecordSections`` and to ``build_record_sections``, and to
   ``ReportSnapshotBody``. It is then hashed with the record, compared whole by the sign-out
   check (``REPORT_CONTENT_SECTIONS`` includes every key here) and named in ``not_captured`` when
   it could not be read. A section of one application (``pgt_analysis``, ``nipt``, ``cnipt``) is
   added only for a family of it: the check compares it where the record or the family's current
   data holds it, and skips it where neither does;
3. read it in ``frontend/src/pages/families/signedReportRecord.ts`` (``parseRecordSection``
   gives the unavailable / recorded states, and absent for another application's section)
   and render it in
   ``SignedFamilyReport.tsx`` (``RecordSectionBlock``), with its label in
   ``REPORT_SECTION_LABELS``: a key the view does not render is missing from the signed
   view without a trace;
4. document it in ``docs/clinical-traceability.md`` (*Sign-out*).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Collection, Iterable, Mapping, Sequence, TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyParaphaseTableOut,
    FamilyRepeatExpansionTableOut,
    ParaphaseSampleResultOut,
    RepeatExpansionRowOut,
    SvGeneLocationOut,
    VariantOut,
)
from ..schemas.pgt import PgtAnalysisOut
from ..schemas.signed_record import (
    Number,
    ReportSnapshotBody,
    SnapshotAppliedGenePanel,
    SnapshotClinicalCnvRelease,
    SnapshotClinvarRelease,
    SnapshotCoverageFile,
    SnapshotCoverageTrack,
    SnapshotCoverageTracks,
    SnapshotGenePanels,
    SnapshotGeneReference,
    SnapshotGeneReferenceSource,
    SnapshotIntakeChange,
    SnapshotIntakeCorrection,
    SnapshotIntakeDelivery,
    SnapshotPackageIntake,
    SnapshotReferenceData,
    SnapshotSmallVariantDescription,
    SnapshotSmallVariantGenotype,
    SnapshotStructuralGenotype,
    SnapshotStructuralVariantDescription,
    SnapshotSvGeneLocation,
    SnapshotSvGeneOverlap,
    SnapshotVariantDescriptions,
    Unavailable,
)
from ..schemas.signed_record_findings import (
    SnapshotCountUnits,
    SnapshotParaphase,
    SnapshotParaphaseAlleleReading,
    SnapshotParaphaseCatalogue,
    SnapshotParaphaseCopyNumber,
    SnapshotParaphaseGene,
    SnapshotParaphaseSample,
    SnapshotRepeatAllele,
    SnapshotRepeatCall,
    SnapshotRepeatCatalogue,
    SnapshotRepeatExpansions,
    SnapshotRepeatLocus,
    SnapshotRepeatThresholds,
)
from ..schemas.signed_record_nipt import SnapshotCnipt, SnapshotNipt
from .clickhouse_family_variants import (
    MAX_VARIANT_PAGE_SIZE,
    get_family_small_variants_page,
    get_family_structural_variants_page,
)
from .clinvar_releases import current_clinvar_release
from .coverage_content import COVERAGE_CONTENT_KEY
from .coverage_read_depth import COVERAGE_TRACK_TYPE, coverage_track_content
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import family_package_records
from .family_variant_filters import StructuralVariantQueryFilters
from .nipt_service import SharedNiptAnalysis
from .panel_use_audit import applied_gene_panels
from .pgt_analysis import embryo_has_haplotype_blocks, family_pgt_analysis, is_pgt_family
from .paraphase_pg import (
    _paraphase_region_for_gene,
    get_family_paraphase_table_response,
    load_paraphase_medical_regions,
)
from .repeat_count_units import COUNT_UNIT_MARGIN
from .repeat_expansion_pg import get_family_repeat_expansion_table_response
from .signed_record_cnipt import cnipt_results, holds_ccnv_output
from .signed_record_nipt import is_nipt_family, nipt_results
from .signout_scope import (
    CNIPT_SECTION_ANALYSES,
    NIPT_SECTION_ANALYSES,
    PGT_SECTION_ANALYSES,
    WHOLE_FAMILY,
    SignoutScope,
)

logger = logging.getLogger(__name__)

# The review tag that puts a variant on the report.
REPORT_TAG = "report"

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class RecordSection:
    """A section of the signed record: its snapshot key, the words that name it, and the
    fixed sentence frozen in its place when it cannot be read."""

    key: str
    label: str
    unavailable: str
    # The application whose families alone hold the section ("pgt", "nipt", "cnipt"); None: every
    # family. In the record of a family of another application the section is null.
    application: str | None = None


VARIANT_DESCRIPTIONS = RecordSection(
    "variant_descriptions",
    "Variant descriptions",
    "The reported variants' descriptions could not be read.",
)
GENE_PANELS = RecordSection(
    "gene_panels", "Gene panels applied", "The gene panels the analysis applied could not be read."
)
REFERENCE_DATA = RecordSection(
    "reference_data",
    "Reference-data releases",
    "The reference-data releases could not be read.",
)
REPEAT_EXPANSIONS = RecordSection(
    "repeat_expansions",
    "Repeat expansions",
    "The repeat-expansion calls could not be read.",
)
PARAPHASE = RecordSection(
    "paraphase", "Paraphase results", "The Paraphase results could not be read."
)
# Every family's: one without a coverage track holds none, so a track loaded after sign-out
# reads as a change.
COVERAGE_TRACKS = RecordSection(
    "coverage_tracks", "Coverage tracks", "The coverage tracks could not be read."
)
# Every family's: per analysis, the delivered package its data came from, and each correction made
# to that package in CoGA before its import (import_delivery_revisions): what changed, why, by whom
# and when. A family not imported from a delivery holds it too, with none.
PACKAGE_INTAKE = RecordSection(
    "package_intake",
    "Package intake",
    "The delivered package and its corrections could not be read.",
)
# In a PGT family only (``is_pgt_family``; a monogenic NIPT family's fetus is no PGT embryo
# unless it has haplotype blocks, ``embryo_has_haplotype_blocks``).
PGT_ANALYSIS = RecordSection(
    "pgt_analysis",
    "PGT embryo results",
    "The PGT analysis's embryo results could not be read.",
    application="pgt",
)
# In a monogenic NIPT family only (``is_nipt_family``).
NIPT_RESULTS = RecordSection(
    "nipt", "NIPT results", "The NIPT results could not be read.", application="nipt"
)
# In a family that holds a ccnv output only (``holds_ccnv_output``): a conventional NIPT.
CNIPT_RESULTS = RecordSection(
    "cnipt",
    "Conventional NIPT results",
    "The conventional NIPT results could not be read.",
    application="cnipt",
)

RECORD_SECTIONS: tuple[RecordSection, ...] = (
    VARIANT_DESCRIPTIONS,
    GENE_PANELS,
    REFERENCE_DATA,
    REPEAT_EXPANSIONS,
    PARAPHASE,
    COVERAGE_TRACKS,
    PACKAGE_INTAKE,
    PGT_ANALYSIS,
    NIPT_RESULTS,
    CNIPT_RESULTS,
)

# The parts of ``reference_data``, each frozen as unavailable on its own.
REFERENCE_DATA_PARTS: dict[str, tuple[str, str]] = {
    "gene_reference": ("Gene reference", "The gene reference's releases could not be read."),
    "clinical_cnvs": (
        "Clinical CNV knowledgebase",
        "The clinical CNV knowledgebase's release could not be read.",
    ),
    "clinvar_coga": ("ClinVar (CoGA)", "The ClinVar release CoGA loaded could not be read."),
}


def _text(value: Any) -> str | None:
    text_value = str(value).strip() if value is not None else ""
    return text_value or None


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return _text(value)


def _int_or_none(value: Any) -> int | None:
    """A whole number, or None: a bool, no number and an infinity (``int`` raises
    ``OverflowError`` on one) are none."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _digest(value: Any) -> str:
    """SHA-256 over a canonical JSON encoding, as the record's own content hash is made."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


async def _guarded(
    session: AsyncSession, unavailable: str, build: Callable[[], Awaitable[T]]
) -> T | Unavailable:
    """``build()``, inside a savepoint; the fixed marker when it fails.

    A failed statement inside the savepoint is rolled back to it, so it cannot poison the
    sign-out's transaction. Nothing of the failure is frozen but the fixed sentence: an
    exception's text may quote the values it was reading.
    """
    try:
        async with session.begin_nested():
            return await build()
    except Exception:  # a section that cannot be read must not break the sign-out
        logger.warning("A signed-record section could not be read: %s", unavailable, exc_info=True)
        return Unavailable(unavailable=unavailable)


# --- Variant descriptions ------------------------------------------------------


def _small_description(variant: VariantOut) -> SnapshotSmallVariantDescription:
    return SnapshotSmallVariantDescription(
        variant_id=str(variant.id),
        source=variant.source,
        chrom=variant.chr,
        start=variant.start,
        end=variant.end,
        ref=variant.ref,
        alt=variant.alt,
        gene=variant.gene,
        gene_id=variant.gene_id,
        transcript=variant.transcript_id,
        # VEP's genomic HGVS (its HGVSg), None where the annotation has none.
        hgvsg=variant.hgvsg,
        hgvsc=variant.hgvsc,
        hgvsp=variant.hgvsp,
        consequence=variant.effect,
        impact=variant.impact,
        mane_select=bool(variant.mane_select),
        canonical=bool(variant.canonical),
        genotypes=sorted(
            (
                SnapshotSmallVariantGenotype(
                    sample=genotype.sample,
                    gt=genotype.gt,
                    dp=genotype.dp,
                    gq=genotype.gq,
                    ad=list(genotype.ad) if genotype.ad is not None else None,
                    af=list(genotype.af) if genotype.af is not None else None,
                )
                for genotype in variant.genotypes
            ),
            key=lambda genotype: genotype.sample,
        ),
    )


def _frozen_gene_location(location: SvGeneLocationOut | None) -> SnapshotSvGeneLocation | None:
    """An SV's location and the genes its card counted and ranked, the first heading it, as the SV
    list served them."""
    if location is None:
        return None
    return SnapshotSvGeneLocation(
        location=location.location,
        genes=[
            SnapshotSvGeneOverlap(
                gene=gene.gene,
                transcript_id=gene.transcript_id,
                mane_select=gene.mane_select,
                exon_count=gene.exon_count,
                exons=list(gene.exons),
                introns=list(gene.introns),
                whole_transcript=gene.whole_transcript,
            )
            for gene in location.genes
        ],
    )


def _structural_description(variant: VariantOut) -> SnapshotStructuralVariantDescription:
    extra = variant.annotation_extra or {}
    return SnapshotStructuralVariantDescription(
        variant_id=str(variant.id),
        source=variant.source,
        sv_type=variant.type,
        # Whether it removes or adds a copy of what it spans, as the SV ranking reads it.
        copy_change=variant.copy_change,
        chrom=variant.chr,
        start=variant.start,
        end=variant.end,
        length=variant.length,
        remote_chrom=variant.remote_chr,
        remote_start=variant.remote_start,
        annotated_genes=list(variant.gene_symbols or ([variant.gene] if variant.gene else [])),
        gene_location=_frozen_gene_location(variant.gene_location),
        cytoband=_text(variant.cytoband or extra.get("cytoband")),
        genotypes=sorted(
            (
                SnapshotStructuralGenotype(
                    sample=genotype.sample,
                    gt=genotype.gt,
                    cn=genotype.cn,
                    read_support=genotype.read_support,
                    qual=genotype.qual,
                    filter=genotype.filter,
                )
                for genotype in variant.genotypes
            ),
            key=lambda genotype: genotype.sample,
        ),
    )


def _description_order(
    entry: SnapshotSmallVariantDescription | SnapshotStructuralVariantDescription,
) -> tuple[str, str]:
    return (entry.variant_id, entry.source or "")


async def variant_descriptions(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    small_ids: Iterable[str],
    structural_ids: Iterable[str],
) -> SnapshotVariantDescriptions:
    """Each reported variant as the family's variant lists serve it, the report page's list
    included: one entry per callset or caller that calls it."""
    wanted_small = {str(variant_id) for variant_id in small_ids if variant_id}
    wanted_structural = {str(variant_id) for variant_id in structural_ids if variant_id}
    small: list[SnapshotSmallVariantDescription] = []
    structural: list[SnapshotStructuralVariantDescription] = []
    if wanted_small:
        page = await get_family_small_variants_page(
            session,
            context=context,
            page=1,
            page_size=MAX_VARIANT_PAGE_SIZE,
            review_tags=[REPORT_TAG],
        )
        small = [
            _small_description(variant)
            for variant in page.variants
            if str(variant.id) in wanted_small
        ]
    if wanted_structural:
        page = await get_family_structural_variants_page(
            session,
            context=context,
            page=1,
            page_size=MAX_VARIANT_PAGE_SIZE,
            filters=StructuralVariantQueryFilters(
                page=1, page_size=MAX_VARIANT_PAGE_SIZE, review_tags=[REPORT_TAG]
            ),
        )
        structural = [
            _structural_description(variant)
            for variant in page.variants
            if str(variant.id) in wanted_structural
        ]
    return SnapshotVariantDescriptions(
        small=sorted(small, key=_description_order),
        structural=sorted(structural, key=_description_order),
    )


def described_genes(descriptions: SnapshotVariantDescriptions | Unavailable) -> list[str]:
    """The genes the reported variants' descriptions name: a small variant's gene, and every
    gene a structural variant's annotation names or it overlaps by the assembly's transcripts,
    so the record holds the gene reference's releases for each gene its card read. Empty when
    the descriptions could not be read."""
    if isinstance(descriptions, Unavailable):
        return []
    genes = {gene for entry in descriptions.small if (gene := _text(entry.gene))}
    for entry in descriptions.structural:
        genes.update(gene for symbol in entry.annotated_genes if (gene := _text(symbol)))
        if entry.gene_location is not None:
            genes.update(overlap.gene for overlap in entry.gene_location.genes)
    return sorted(genes)


# --- Reference data --------------------------------------------------------------

_GENE_REFERENCE_SQL = text(
    """
    SELECT gi.hgnc_symbol,
           source.key AS source,
           source.value ->> 'status' AS status,
           source.value ->> 'release' AS release,
           source.value -> 'release_detail' ->> 'checksum' AS checksum
    FROM gene_info gi
    CROSS JOIN LATERAL jsonb_each(COALESCE(gi.source_status, '{}'::jsonb)) AS source(key, value)
    WHERE gi.assembly_id = CAST(:assembly_id AS uuid)
      AND upper(gi.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
    """
)

_CLINICAL_CNV_SQL = text(
    """
    SELECT source, source_version, source_release_date, source_url, performed_at, inserted
    FROM reference_dataset_imports
    WHERE assembly_id = CAST(:assembly_id AS uuid)
      AND dataset_type = 'clinical_cnvs'
    ORDER BY performed_at DESC
    LIMIT 1
    """
)


async def gene_reference_releases(
    session: AsyncSession, assembly_id: str | None, genes: list[str]
) -> SnapshotGeneReference:
    """Which release of each gene-reference source answered for each of ``genes``.

    The gene reference (``gene_info``) is cached per gene and refreshed source by source, and
    each gene's record names the release of each source that answered (or had nothing) and
    the checksum of the file it read. A partial refresh can leave genes on different
    releases, so the record lists them per gene, grouped.
    """
    looked_up = sorted({gene for gene in genes if gene})
    if not looked_up or not assembly_id:
        return SnapshotGeneReference(genes=looked_up, sources=[], not_in_reference=looked_up)
    rows = (
        await session.execute(
            _GENE_REFERENCE_SQL,
            {"assembly_id": assembly_id, "symbols": sorted({gene.upper() for gene in looked_up})},
        )
    ).mappings().all()
    by_symbol = {gene.upper(): gene for gene in looked_up}
    groups: dict[tuple[str, str, str, str], set[str]] = {}
    found: set[str] = set()
    for row in rows:
        gene = by_symbol.get(str(row.get("hgnc_symbol") or "").upper())
        if gene is None:
            continue
        found.add(gene)
        key = (
            str(row.get("source") or ""),
            str(row.get("status") or ""),
            str(row.get("release") or ""),
            str(row.get("checksum") or ""),
        )
        groups.setdefault(key, set()).add(gene)
    return SnapshotGeneReference(
        genes=looked_up,
        sources=[
            SnapshotGeneReferenceSource(
                source=source,
                status=status or None,
                release=release or None,
                checksum=checksum or None,
                genes=sorted(members),
            )
            for (source, status, release, checksum), members in sorted(groups.items())
        ],
        not_in_reference=[gene for gene in looked_up if gene not in found],
    )


async def clinical_cnv_release(
    session: AsyncSession, assembly_id: str | None
) -> SnapshotClinicalCnvRelease | None:
    """The clinical CNV knowledgebase loaded for the assembly: where it came from, the release
    its source states and when it was loaded. A rebuild reads the data current on the day; its
    release is the one pinned file it read, ClinGen's recurrent CNV file, by release and
    SHA-256. None when none is loaded."""
    if not assembly_id:
        return None
    row = (await session.execute(_CLINICAL_CNV_SQL, {"assembly_id": assembly_id})).mappings().first()
    if row is None:
        return None
    return SnapshotClinicalCnvRelease(
        source=_text(row.get("source")),
        release=_text(row.get("source_version")),
        release_date=_iso(row.get("source_release_date")),
        source_url=_text(row.get("source_url")),
        loaded_at=_iso(row.get("performed_at")),
        records=_int_or_none(row.get("inserted")),
    )


async def clinvar_coga_record(
    session: AsyncSession, assembly_name: str | None
) -> SnapshotClinvarRelease | None:
    """The ClinVar release CoGA loaded for the assembly and read at sign-out (its current one):
    the release, the file and its SHA-256, where it came from, when it was loaded and its rows.
    None when the assembly has none (none loaded, or no ClinVar VCF for it)."""
    current = await current_clinvar_release(session, assembly_name) if assembly_name else None
    if current is None:
        return None
    return SnapshotClinvarRelease(
        release=current.release.isoformat(),
        source_version=current.source_version,
        source_url=current.source_url,
        loaded_at=_iso(current.loaded_at),
        records=current.records,
    )


async def reference_data(
    session: AsyncSession, context: FamilyMetadataContext, genes: list[str]
) -> SnapshotReferenceData:
    """The releases of the reference data the analysis read, each part frozen as unavailable
    on its own when it cannot be read."""
    assembly_id = getattr(context, "assembly_id", None)
    return SnapshotReferenceData(
        gene_reference=await _guarded(
            session,
            REFERENCE_DATA_PARTS["gene_reference"][1],
            lambda: gene_reference_releases(session, assembly_id, genes),
        ),
        clinical_cnvs=await _guarded(
            session,
            REFERENCE_DATA_PARTS["clinical_cnvs"][1],
            lambda: clinical_cnv_release(session, assembly_id),
        ),
        clinvar_coga=await _guarded(
            session,
            REFERENCE_DATA_PARTS["clinvar_coga"][1],
            lambda: clinvar_coga_record(session, context.assembly_name),
        ),
    )


# --- Repeat expansions ------------------------------------------------------------

_REPEAT_CATALOGUE_SQL = text(
    """
    SELECT locus_id,
           gene,
           warning_min,
           pathogenic_min,
           metadata ->> 'benign_min' AS benign_min,
           metadata ->> 'benign_max' AS benign_max,
           metadata ->> 'pathogenic_max' AS pathogenic_max,
           metadata ->> 'premutation_min' AS premutation_min,
           metadata ->> 'source' AS source
    FROM repeat_loci
    ORDER BY locus_id
    """
)


async def repeat_catalogue_identity(session: AsyncSession) -> SnapshotRepeatCatalogue:
    """The TRGT catalogue the calls were classified against, as its content: the number of
    loci, the sources they came from, and a digest of every locus's thresholds. STRchive's
    file states no release, so the digest is what tells one catalogue from another."""
    rows = [dict(row) for row in (await session.execute(_REPEAT_CATALOGUE_SQL)).mappings().all()]
    entries = [
        {
            "locus_id": _text(row.get("locus_id")),
            "gene": _text(row.get("gene")),
            "intermediate_min": _int_or_none(row.get("warning_min")),
            "premutation_min": _int_or_none(row.get("premutation_min")),
            "pathogenic_min": _int_or_none(row.get("pathogenic_min")),
            "benign_min": _int_or_none(row.get("benign_min")),
            "benign_max": _int_or_none(row.get("benign_max")),
            "pathogenic_max": _int_or_none(row.get("pathogenic_max")),
            "source": _text(row.get("source")) or "CoGA built-in",
        }
        for row in rows
    ]
    return SnapshotRepeatCatalogue(
        loci=len(entries),
        sources=sorted({str(entry["source"]) for entry in entries}),
        digest=_digest(entries),
    )


def _count_units(locus: RepeatExpansionRowOut) -> SnapshotCountUnits:
    """QA's record of a locus's counting units as the record freezes it: its count correction,
    the reason, by whom and when. The family table read it in the statement that read the
    calls, so the correction frozen here is the one the calls' counts, statuses and warnings
    were made with. A locus without a record has no correction, and the rest is null."""
    return SnapshotCountUnits(
        count_offset=int(locus.count_offset or 0),
        reason=_text(locus.count_units_reason),
        updated_by=_text(locus.count_units_updated_by),
        updated_at=_iso(locus.count_units_updated_at),
    )


def _repeat_locus(locus: RepeatExpansionRowOut) -> SnapshotRepeatLocus:
    return SnapshotRepeatLocus(
        locus_id=locus.locus_id,
        gene=locus.gene,
        disease=locus.disease,
        inheritance=locus.inheritance,
        chrom=locus.chr,
        start=locus.start,
        end=locus.end,
        motif=locus.motif,
        thresholds=SnapshotRepeatThresholds(
            intermediate_min=locus.warning_min,
            premutation_min=locus.premutation_min,
            pathogenic_min=locus.pathogenic_min,
            benign_min=locus.benign_min,
            benign_max=locus.benign_max,
            pathogenic_max=locus.pathogenic_max,
        ),
        status=locus.status,
        count_units=_count_units(locus),
        calls=[
            SnapshotRepeatCall(
                sample=call.sample,
                genotype=call.genotype,
                status=call.status,
                note=call.note,
                alleles=[
                    SnapshotRepeatAllele(
                        repeat_count=allele.repeat_count,
                        trgt_repeat_count=allele.trgt_repeat_count,
                        bp_length=allele.bp_length,
                        support_reads=allele.support_reads,
                        interruption_label=allele.interruption_label,
                        status=allele.status,
                        count_unit_warning=allele.count_unit_warning,
                    )
                    for allele in call.alleles
                ],
            )
            for _sample, call in sorted(locus.calls.items())
        ],
    )


async def repeat_expansion_calls(
    session: AsyncSession,
    context: FamilyMetadataContext,
    table: FamilyRepeatExpansionTableOut | None = None,
) -> SnapshotRepeatExpansions:
    """Every TRGT call of the family's samples as the repeat page classifies it now.

    Per allele the count classified (``repeat_count``: TRGT's count with QA's correction for the
    locus, CLIN-57) and TRGT's own count beside it (``trgt_repeat_count``), and its near-boundary
    warning (``count_unit_warning``: the corrected count, the nearest count within the margin on
    each side that reads another status, and the margin; null when there is none). Per locus
    QA's record of TRGT's counting units there (``count_units``: the correction, the reason, by
    whom and when), with the margin in force (``count_unit_margin``). The
    warning changes no status: the allele's own status is the one on its side of the boundary.

    The calls and QA's record come from one statement of the family table, so the record frozen
    beside the calls is the one they were classified and marked with, whatever an administrator
    commits meanwhile. ``table``: the family's repeat table when the caller has read it already.
    """
    if table is None:
        table = await get_family_repeat_expansion_table_response(session, context=context)
    loci = sorted(
        (_repeat_locus(locus) for locus in table.loci),
        key=lambda entry: (entry.chrom, entry.start, entry.locus_id),
    )
    return SnapshotRepeatExpansions(
        catalogue=await repeat_catalogue_identity(session),
        count_unit_margin=COUNT_UNIT_MARGIN,
        loci=loci,
    )


# --- Paraphase --------------------------------------------------------------------


def paraphase_catalogue_identity() -> SnapshotParaphaseCatalogue:
    """The catalogue of medically relevant Paraphase regions the statuses were read with: the
    number of regions and a digest of their rules and copy-number norms."""
    regions = load_paraphase_medical_regions()
    return SnapshotParaphaseCatalogue(regions=len(regions), digest=_digest(regions))


def _status_rule(region: Mapping[str, Any] | None) -> Any:
    rule = region.get("status_rule") if region else None
    return json.loads(json.dumps(rule, default=str)) if isinstance(rule, Mapping) else None


def _allele_rule(region: Mapping[str, Any] | None) -> Any:
    rule = region.get("allele_rule") if region else None
    return json.loads(json.dumps(rule, default=str)) if isinstance(rule, Mapping) else None


def _allele_reading(
    region: Mapping[str, Any] | None, result: ParaphaseSampleResultOut
) -> SnapshotParaphaseAlleleReading | None:
    """What a region's allele rule read of a call: its labels and whether phasing succeeded, as
    Paraphase gave them (None for a field it did not give). None where the region has no rule."""
    rule = region.get("allele_rule") if region else None
    if not isinstance(rule, Mapping):
        return None
    fields = {field.key: field.value for field in result.extra_fields}
    phasing_field = rule.get("phasing_field")
    return SnapshotParaphaseAlleleReading(
        alleles=fields.get(str(rule.get("field"))),
        phasing_success=fields.get(str(phasing_field)) if phasing_field else None,
    )


def _expected_copy_number(region: Mapping[str, Any] | None) -> dict[str, list[Number]] | None:
    block = region.get("expected_copy_number") if region else None
    if not isinstance(block, Mapping) or not block:
        return None
    expected: dict[str, list[Number]] = {}
    for key, (low, high) in sorted(block.items()):
        expected[str(key)] = [float(low), float(high)]
    return expected


def _paraphase_sample(region: Mapping[str, Any] | None, result: ParaphaseSampleResultOut) -> SnapshotParaphaseSample:
    return SnapshotParaphaseSample(
        sample=result.sample,
        status=result.clinical_status,
        copy_number_signal=result.copy_number_signal,
        total_cn=result.total_cn,
        gene_cn=result.gene_cn,
        highest_total_cn=result.highest_total_cn,
        sample_sex=result.sample_sex,
        copy_number=[
            SnapshotParaphaseCopyNumber(key=metric.key, label=metric.label, value=metric.value)
            for metric in result.copy_number_metrics
        ],
        fusion_count=result.fusion_count,
        allele_reading=_allele_reading(region, result),
        loaded_at=_iso(result.uploaded_at),
    )


async def paraphase_results(
    session: AsyncSession,
    context: FamilyMetadataContext,
    table: FamilyParaphaseTableOut | None = None,
) -> SnapshotParaphase:
    """Every Paraphase result of the family's samples as the Paraphase page reads it now.
    ``table``: the family's Paraphase table when the caller has read it already."""
    if table is None:
        table = await get_family_paraphase_table_response(session, context=context)
    genes: list[SnapshotParaphaseGene] = []
    for gene in table.genes:
        region = _paraphase_region_for_gene(gene.gene_symbol)
        genes.append(
            SnapshotParaphaseGene(
                gene=gene.gene_symbol,
                region_id=region.get("region_id") if region else None,
                region=region.get("display_name") if region else None,
                medically_relevant=gene.is_medically_relevant,
                status_rule=_status_rule(region),
                allele_rule=_allele_rule(region),
                expected_copy_number=_expected_copy_number(region),
                samples=[_paraphase_sample(region, result) for _sample, result in sorted(gene.samples.items())],
            )
        )
    genes.sort(key=lambda entry: entry.gene.lower())
    return SnapshotParaphase(catalogue=paraphase_catalogue_identity(), genes=genes)


# --- Coverage tracks ----------------------------------------------------------------

# Every record of the family's coverage tracks, with what the depth readers read of each: a
# coverage BED's declaration (``content``) and another caller's transform
# (``normalization``), as ``interval_track_contents_by_sample`` and
# ``interval_track_normalizations_by_sample`` read them; and where the file came from.
_COVERAGE_TRACKS_SQL = text(
    """
    SELECT sample_id::text AS sample_uuid,
           source,
           filename,
           row_count,
           uploaded_at,
           metadata ->> CAST(:content_key AS text) AS declared,
           metadata ->> CAST(:normalization_key AS text) AS normalization,
           metadata ->> CAST(:loaded_from_key AS text) AS loaded_from
    FROM sample_interval_track_sources
    WHERE family_id = CAST(:family_uuid AS uuid)
      AND track_type = :track_type
    """
)

# Where a track's record says it was loaded from (``metadata.uploaded_from``), in the record's
# words: a single-file upload, or a package import's dataset. Another value (a demo loader's) is
# frozen as stored; a record that says nothing, as null.
_LOADED_FROM = {"web": "upload", "family_package": "package"}


def _loaded_from(value: Any) -> str | None:
    stored = _text(value)
    return _LOADED_FROM.get(stored, stored) if stored else None


def _distinct(records: Sequence[Mapping[str, Any]], key: str) -> list[str]:
    """The distinct values ``key`` holds in ``records``, sorted, as the depth readers take
    them: two records that disagree are both named, not one picked."""
    return sorted({str(record[key]) for record in records if record.get(key) is not None})


def _coverage_file(record: Mapping[str, Any]) -> SnapshotCoverageFile:
    return SnapshotCoverageFile(
        file=_text(record.get("filename")),
        rows=_int_or_none(record.get("row_count")),
        loaded_at=_iso(record.get("uploaded_at")),
        loaded_from=_loaded_from(record.get("loaded_from")),
        declared=None if record.get("declared") is None else str(record["declared"]),
        normalization=None if record.get("normalization") is None else str(record["normalization"]),
    )


async def coverage_tracks(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope = WHOLE_FAMILY
) -> SnapshotCoverageTracks:
    """Every coverage track of the family's members, one per sample and caller (source), with
    what it holds as the depth readers read it -- ``read_depth``, ``log2_ratio`` or
    ``unknown``, by their one rule (``coverage_read_depth.coverage_track_content``) over the same
    records -- and each file it was loaded from: its name, its rows, when and from where it was
    loaded, what a coverage BED declared and the transform another caller's import recorded.

    Read from the tracks' records in Postgres, as the PGT and NIPT sections read their inputs.
    The depth readers take a track only where its rows cover the chromosomes they read (chrM, the
    NIPT targets'); the record names every track, so a depth check's note that leaves one out,
    and why, can be traced to it. A sign-out of one of the family's analyses names the tracks of
    that analysis's sources (``scope``)."""
    rows = (
        await session.execute(
            _COVERAGE_TRACKS_SQL,
            {
                "family_uuid": context.family_uuid,
                "track_type": COVERAGE_TRACK_TYPE,
                "content_key": COVERAGE_CONTENT_KEY,
                "normalization_key": "normalization",
                "loaded_from_key": "uploaded_from",
            },
        )
    ).mappings().all()
    members = getattr(context, "sample_uuid_to_name", None) or {}
    by_track: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        sample = members.get(str(row.get("sample_uuid") or ""))
        if sample is None or not scope.holds("tracks", [row.get("source")]):
            continue
        by_track.setdefault((str(sample), str(row.get("source") or "")), []).append(dict(row))
    return SnapshotCoverageTracks(
        tracks=[
            SnapshotCoverageTrack(
                sample=sample,
                source=source,
                content=coverage_track_content(
                    source, _distinct(records, "normalization"), _distinct(records, "declared")
                ),
                files=sorted(
                    (_coverage_file(record) for record in records),
                    key=lambda entry: (entry.file or "", entry.loaded_at or ""),
                ),
            )
            for (sample, source), records in sorted(by_track.items())
        ]
    )


# --- The delivered package and its corrections --------------------------------------

_PACKAGE_RECORDS_SQL = text(
    "SELECT metadata -> 'package_imports' AS package_imports FROM families WHERE id = CAST(:family_uuid AS uuid)"
)


def _intake_change(change: Any) -> SnapshotIntakeChange | None:
    if not isinstance(change, Mapping):
        return None
    path = change.get("path")
    return SnapshotIntakeChange(
        path=".".join(str(part) for part in path) if isinstance(path, list) else _text(path),
        kind=_text(change.get("kind")),
        before=change.get("before"),
        after=change.get("after"),
    )


def _intake_correction(correction: Any) -> SnapshotIntakeCorrection | None:
    if not isinstance(correction, Mapping):
        return None
    recorded = correction.get("changes")
    changes: list[Any] = recorded if isinstance(recorded, list) else []
    return SnapshotIntakeCorrection(
        revision=_int_or_none(correction.get("revision")),
        reason=_text(correction.get("reason")),
        by=_text(correction.get("by")),
        at=_iso(correction.get("at")),
        changes=[entry for entry in (_intake_change(change) for change in changes) if entry is not None],
    )


def _intake_delivery(analysis: str, delivery: Mapping[str, Any]) -> SnapshotIntakeDelivery:
    corrections = [
        entry
        for entry in (_intake_correction(correction) for correction in delivery["corrections"])
        if entry is not None
    ]
    return SnapshotIntakeDelivery(
        analysis_type=analysis,
        id=_text(delivery.get("id")),
        run_id=_text(delivery.get("run_id")),
        package_file_sha256=_text(delivery.get("marker_sha256")),
        package_fingerprint=_text(delivery.get("package_fingerprint")),
        revision=_int_or_none(delivery.get("revision")),
        package_sha256=_text(delivery.get("package_sha256")),
        corrections=sorted(corrections, key=lambda entry: entry.revision if entry.revision is not None else -1),
    )


async def package_intake(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope = WHOLE_FAMILY
) -> SnapshotPackageIntake:
    """The delivered package each of the family's analyses was last imported from (one package
    record per analysis, ``family_package_records``; each record's ``delivery``:
    ``import_delivery_review.approve_delivery``), in the order of the analyses, each with every
    correction made to that package in CoGA before the import, in revision order: each field
    changed (its path, its kind, its value before and after), why, by whom and when. No delivery
    for a family no analysis of which was last imported from one. A sign-out of one of the
    family's analyses holds that analysis's delivery (``scope``)."""
    row = (await session.execute(_PACKAGE_RECORDS_SQL, {"family_uuid": context.family_uuid})).mappings().first()
    records = row.get("package_imports") if row is not None else None
    if isinstance(records, str):
        records = json.loads(records)
    return SnapshotPackageIntake(
        deliveries=[
            _intake_delivery(analysis, record["delivery"])
            for analysis, record in sorted(family_package_records({"package_imports": records}).items())
            if isinstance(record.get("delivery"), Mapping) and scope.holds_record(analysis)
        ]
    )


# --- The sections together ----------------------------------------------------------


# The kinds of finding a record holds a section of whole (``SOURCE_KINDS``): the repeat calls
# and the Paraphase results.
REPEAT_FINDINGS = "repeats"
PARAPHASE_FINDINGS = "paraphase"
FINDING_KINDS = frozenset({REPEAT_FINDINGS, PARAPHASE_FINDINGS})
# The one storage source of every Paraphase result (``family_package_records``): the results
# table keeps none of its own.
PARAPHASE_SOURCE = "paraphase"
# The sources the family's repeat calls are stored under (``repeat_expansions.source``).
_REPEAT_SOURCES = text(
    "SELECT DISTINCT source FROM repeat_expansions WHERE family_id = CAST(:family_uuid AS uuid)"
)


async def finding_kinds_held(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope
) -> frozenset[str]:
    """The kinds of finding (``FINDING_KINDS``) whose calls are the analysis's a sign-out is of
    (``scope``): those whose stored calls' sources it holds (``SignoutScope.holds``), each kind
    whole. Every kind, for a sign-out of the whole family, and for a family holding none of a
    kind's calls (a source that cannot be told is every analysis's)."""
    if scope.whole:
        return FINDING_KINDS
    repeat_sources = (
        await session.execute(_REPEAT_SOURCES, {"family_uuid": context.family_uuid})
    ).scalars().all()
    held: set[str] = set()
    if scope.holds(REPEAT_FINDINGS, repeat_sources):
        held.add(REPEAT_FINDINGS)
    if scope.holds(PARAPHASE_FINDINGS, [PARAPHASE_SOURCE]):
        held.add(PARAPHASE_FINDINGS)
    return frozenset(held)


@dataclass(frozen=True, slots=True)
class RecordSections:
    """Every section of ``RECORD_SECTIONS`` as the family's record holds it, by its snapshot
    key: a section that could not be read as :class:`Unavailable`, and the section of an
    application the family is not of as None."""

    variant_descriptions: SnapshotVariantDescriptions | Unavailable
    gene_panels: SnapshotGenePanels | Unavailable
    reference_data: SnapshotReferenceData
    repeat_expansions: SnapshotRepeatExpansions | Unavailable
    paraphase: SnapshotParaphase | Unavailable
    coverage_tracks: SnapshotCoverageTracks | Unavailable
    package_intake: SnapshotPackageIntake | Unavailable
    pgt_analysis: PgtAnalysisOut | Unavailable | None
    nipt: SnapshotNipt | Unavailable | None
    cnipt: SnapshotCnipt | Unavailable | None


async def build_record_sections(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    reported_ids: Sequence[str],
    structural_ids: Sequence[str],
    shared_nipt: SharedNiptAnalysis | None = None,
    scope: SignoutScope = WHOLE_FAMILY,
    finding_kinds: Collection[str] = FINDING_KINDS,
) -> RecordSections:
    """Every section of ``RECORD_SECTIONS`` the family's record holds: each one without an
    application, the PGT section of a PGT family (of a monogenic NIPT family, only where an
    embryo has haplotype blocks of its own), the NIPT section of a monogenic NIPT family (from
    ``shared_nipt``'s analysis, when the sign-out's Sample QC has read it) and the conventional
    NIPT section of a family that holds a ccnv output. ``reported_ids`` names every small variant
    the report tag selects, by the variant's own review or its compound-het pair's
    (``report_signout_service._reported_reviews``), ``structural_ids`` every reported SV.

    A sign-out of one of the family's analyses (``scope``, ``signout_scope``) holds that analysis's
    data only: the repeat and Paraphase sections with their calls when they are the analysis's
    (``finding_kinds``, ``finding_kinds_held``) and without a call otherwise, as in the record of
    a family that holds none, its coverage tracks, its delivery, and the section of its own
    application."""
    descriptions = await _guarded(
        session,
        VARIANT_DESCRIPTIONS.unavailable,
        lambda: variant_descriptions(session, context, small_ids=reported_ids, structural_ids=structural_ids),
    )
    # One application's section each, null in every other family's record. Whether a family
    # is of the application is read outside a savepoint of its own: it cannot be frozen as
    # unavailable. A monogenic NIPT family's fetus is a member of its own role (``fetus``), no
    # embryo; a NIPT family that holds an embryo member too holds the PGT section only where an
    # embryo has haplotype blocks of its own, which every embryo call reads. Every other family
    # with an embryo holds it.
    nipt = await is_nipt_family(session, context)
    pgt = (
        scope.holds_application(PGT_SECTION_ANALYSES)
        and is_pgt_family(context)
        and (not nipt or await embryo_has_haplotype_blocks(session, context))
    )
    cnipt = holds_ccnv_output(context) and scope.holds_application(CNIPT_SECTION_ANALYSES)
    return RecordSections(
        variant_descriptions=descriptions,
        gene_panels=await _guarded(session, GENE_PANELS.unavailable, lambda: _gene_panels(session, context)),
        reference_data=await reference_data(session, context, described_genes(descriptions)),
        # The repeat calls and the Paraphase results are read whole, in the record of an
        # analysis whose calls they are (``finding_kinds``); in another analysis's record the
        # section holds no call, as that of a family without any. Every record holds both
        # sections, so the record of an analysis signed out whole and its check once the family
        # holds another analysis compare the same sections.
        repeat_expansions=await _guarded(
            session,
            REPEAT_EXPANSIONS.unavailable,
            lambda: repeat_expansion_calls(
                session,
                context,
                None if REPEAT_FINDINGS in finding_kinds else FamilyRepeatExpansionTableOut(),
            ),
        ),
        paraphase=await _guarded(
            session,
            PARAPHASE.unavailable,
            lambda: paraphase_results(
                session, context, None if PARAPHASE_FINDINGS in finding_kinds else FamilyParaphaseTableOut()
            ),
        ),
        coverage_tracks=await _guarded(
            session, COVERAGE_TRACKS.unavailable, lambda: coverage_tracks(session, context, scope)
        ),
        package_intake=await _guarded(
            session, PACKAGE_INTAKE.unavailable, lambda: package_intake(session, context, scope)
        ),
        pgt_analysis=(
            await _guarded(session, PGT_ANALYSIS.unavailable, lambda: pgt_embryo_results(session, context))
            if pgt
            else None
        ),
        nipt=(
            await _guarded(
                session,
                NIPT_RESULTS.unavailable,
                lambda: nipt_results(session, context, reported_ids=reported_ids, shared_nipt=shared_nipt),
            )
            if nipt and scope.holds_application(NIPT_SECTION_ANALYSES)
            else None
        ),
        cnipt=(
            await _guarded(session, CNIPT_RESULTS.unavailable, lambda: cnipt_results(session, context))
            if cnipt
            else None
        ),
    )


async def _gene_panels(session: AsyncSession, context: FamilyMetadataContext) -> SnapshotGenePanels:
    """Each gene-panel version the family's searches applied (``panel_use_audit``)."""
    return SnapshotGenePanels(
        applied=[
            SnapshotAppliedGenePanel.model_validate(panel)
            for panel in await applied_gene_panels(session, context.family_uuid)
        ]
    )


async def pgt_embryo_results(session: AsyncSession, context: FamilyMetadataContext) -> PgtAnalysisOut:
    """The PGT analysis as the family page shows it: the same object, from the same code."""
    return await family_pgt_analysis(session, context)


def record_section_gaps(snapshot: ReportSnapshotBody) -> list[dict[str, str]]:
    """The sections of ``snapshot`` frozen as unavailable, with the sentence frozen for each."""
    gaps: list[dict[str, str]] = []
    for section in RECORD_SECTIONS:
        value = getattr(snapshot, section.key)
        if isinstance(value, Unavailable):
            gaps.append({"section": section.key, "item": section.label, "reason": value.unavailable})
            continue
        if section is REFERENCE_DATA:
            for part, (label, _sentence) in REFERENCE_DATA_PARTS.items():
                part_value = getattr(value, part)
                if isinstance(part_value, Unavailable):
                    gaps.append(
                        {"section": f"{section.key}.{part}", "item": label, "reason": part_value.unavailable}
                    )
    return gaps
