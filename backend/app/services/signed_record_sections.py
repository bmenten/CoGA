"""The sections of the signed analysis record that describe what the analysis looked at.

A sign-out closes and freezes the family's analysis (owner decision of 2026-10-14: the
medical sign-off of the patient report happens in the EPD, which refers to this record by
its report code). Besides the reported reviews and the checks
(``report_signout_service.build_report_snapshot``), the record freezes, each as a section
of its own:

* ``members`` — each member whose sample the analysis read: its role, sex and affected status,
  the tissue its DNA was taken from and the other samples of its person, so that the record says
  which sample of whom, and of which tissue, each result is of (``analysis_members``);
* ``variant_descriptions`` — each reported variant as the analyst reviewed it, one entry per
  callset or caller that calls it (``signed_record_variants``, REQ-TRACE-007);
* ``second_hits`` — the reported variants that hit the two copies of one gene, or may, one of them an
  SV: each pair with its phase and what the phase rests on, and the cut-offs both passed
  (``signed_record_second_hits``, REQ-DIAG-003);
* ``unreported_pathogenic`` — each variant the review classifies as class 4 or 5 that is not on the
  report; in a carrier screen, those that put the couple's children at risk
  (``signed_record_unreported``, REQ-TRACE-031);
* ``marked_searches`` — each search of the variant pages an analyst marked for the analysis: its
  filters, what it read and how many variants it returned when it was marked, and whether the
  family's variants or its pedigree changed since (``marked_searches``, REQ-TRACE-032);
* ``requested_panels`` — in a rare-disease analysis and a carrier screen: the gene panels the analysis
  was asked to be read on, each with who requested it and when, its genes without a place in the
  assembly, those no marked search reads, and those a member was not read deep enough in
  (``signed_record_requested_panels``, REQ-DIAG-018). Null in the record of a NIPT and a PGT;
* ``known_pathogenic`` — in a rare-disease analysis only: the check for small variants ClinVar calls
  (likely) pathogenic, in the genes of the marked searches: the release and the stars it asked, each
  one carried with who carries it and whether it was reviewed, and how many were left out and why
  (``signed_record_known_pathogenic``, REQ-TRACE-016). Null in the record of a carrier screen, a NIPT
  and a PGT;
* ``gene_panels`` — each gene-panel version the family's searches applied, with the release
  of its source: the searches of the analysis the record is of, and those of no analysis the
  family holds, each named so (REQ-CARR-003; ``panel_use_audit``);
* ``reference_data`` — beside the manifest's modules, the releases of the reference data
  the analysis read: the gene reference for the reported variants' genes, the clinical CNV
  knowledgebase, and the ClinVar release CoGA loaded itself (``clinvar_coga``), which the
  reported variants' *ClinVar (CoGA)* values are of. PanelApp states a release per panel, which
  ``gene_panels`` holds;
* ``repeat_expansions`` — each TRGT call of the family's samples, with its status as CoGA
  classifies it at sign-out and the thresholds and catalogue behind it; beside each allele its
  near-boundary warning, and per locus QA's record of TRGT's counting units there
  (``repeat_count_units``), each as they stood at sign-out (``signed_record_findings``). The
  record of one of a family's analyses holds the calls when they are that analysis's, by the
  sources they are stored under (``finding_kinds_held``), and no call otherwise;
* ``paraphase`` — each Paraphase result of the family's samples, with its status as CoGA
  classifies it at sign-out and the catalogue rule behind it (``signed_record_findings``); the
  record of one analysis, as for the repeat calls;
* ``mitochondrial`` — the mtDNA analysis as its page shows it: each sample's tissue, haplogroup,
  chrM depth and contamination with the verdict and its limits, each reported chrM variant's level
  per sample, and chrM's structural variants (``signed_record_mito``). Without a sample for a
  family that holds no mtDNA data;
* ``homozygosity`` — each member's long homozygous stretches with what they say of its parents'
  relatedness, and each child's regions that show one parent's alleles alone, as the Sample QC page
  shows them, with the limits they were read with (``family_homozygosity``, REQ-QC-012). A family it
  does not cover holds why it was not assessed;
* ``coverage_tracks`` — each coverage track of the family's samples, per sample and caller:
  what it holds as the depth readers read it (read depth, a log2 ratio or unknown: a coverage
  BED what it declared), and the file(s) it was loaded from, from where and when
  (owner decision of 2026-10-20), so it stays traceable which kind of coverage a depth check
  rested on;
* ``gene_coverage`` — how deep each member with a delivered per-gene depth was read over the
  genes of the panels the analysis applied: how many genes were assessed, each that was partly or
  not, and the depths they were read against (``gene_coverage``);
* ``package_intake`` — per analysis the family was imported for (the monogenic and the
  conventional NIPT of each pregnancy each have their own), the delivered package its last package import came
  from (its run, the SHA-256 of the pipeline's package file, the revision imported and that
  package's SHA-256) and each correction made to it in CoGA before the import: every field
  changed, its value before and after and whether the pipeline used it (a member's sex or
  parents, the couples), why, by whom and when (``import_delivery_revisions``; owner decision of
  2026-11-10). A family not imported from a delivery holds ``{"deliveries": []}``;
* ``carrier_couple`` — in a carrier screen only: what the two partners carry together over the small
  variants, SVs, Paraphase results and repeats, with the panel version, the fixed criteria and what
  was not read, as the *Carrier couple* page shows it (``couple_screen``, REQ-CARR-005). A couple the
  page refuses holds its reason. Null in another family's record;
* ``pregnancy`` — in the record of a monogenic or a conventional NIPT only: what is stated of its
  pregnancy, and whether that lies within the population the test is validated for
  (``analysis_pregnancy``), as its page shows it. Null in another analysis's record;
* ``pgt_analysis`` — in a PGT family (one with an embryo) only: the PGT analysis at the ROI,
  each embryo's call with what it rests on, its gains and losses of more than 10 Mb with the bounds
  they were called with, and the analyst's conclusion on it, as the family page shows them
  (``pgt_analysis``, REQ-PGT-005, REQ-PGT-015, REQ-PGT-017). Null for a family without an embryo,
  and for a monogenic NIPT family none of whose embryos has haplotype blocks of its own: its fetus
  is an embryo member without data of its own.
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

1. write its model in ``schemas/signed_record.py`` and its builder here (or in a module of its
   own beside this one, as ``signed_record_variants``, ``signed_record_second_hits``,
   ``signed_record_unreported``, ``signed_record_requested_panels``,
   ``signed_record_known_pathogenic``, ``signed_record_findings``,
   ``signed_record_mito``,
   ``signed_record_nipt`` and ``signed_record_cnipt``), ``async (session, inputs) -> <its model>``, deterministic (lists
   sorted, no clock, no random order), reading what the analysis showed the analyst;
2. add it to ``RECORD_SECTIONS``, to ``RecordSections`` and to ``build_record_sections``, and to
   ``ReportSnapshotBody``. It is then hashed with the record, compared whole by the sign-out
   check (``REPORT_CONTENT_SECTIONS`` includes every key here) and named in ``not_captured`` when
   it could not be read. A section of one application (``carrier_couple``, ``pregnancy``,
   ``pgt_analysis``, ``nipt``, ``cnipt``, ``known_pathogenic``, ``requested_panels``) is added only for a
   family of it: the check compares it where the record or the family's current data holds it, and
   skips it where neither does;
3. read it in ``frontend/src/pages/families/signedReportRecord.ts`` (``recordSection``
   gives the unavailable / recorded states, and absent for another application's section)
   and render it in
   ``SignedFamilyReport.tsx`` (``RecordSectionBlock``), with its label in
   ``REPORT_SECTION_LABELS`` (``reportContentSections.ts``): a key the view does not render is missing from the signed
   view without a trace;
4. document it in ``docs/clinical-traceability.md`` (*Sign-out*).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Collection, Mapping, Sequence, TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyParaphaseTableOut, FamilyRepeatExpansionTableOut
from ..schemas.couple_screen import CoupleScreenOut
from ..schemas.homozygosity import FamilyHomozygosityOut
from ..schemas.pgt import PgtAnalysisOut
from ..schemas.pregnancy import PregnancyOut
from ..schemas.signed_record import (
    ReportSnapshotBody,
    SnapshotAppliedGenePanel,
    SnapshotClinicalQuestion,
    SnapshotClinvarRelease,
    SnapshotCoverageFile,
    SnapshotCoverageTrack,
    SnapshotCoverageTracks,
    SnapshotGeneCoverage,
    SnapshotGenePanels,
    SnapshotGeneReference,
    SnapshotGeneReferenceSource,
    SnapshotIntakeChange,
    SnapshotIntakeCorrection,
    SnapshotIntakeDelivery,
    SnapshotMember,
    SnapshotMembers,
    SnapshotPackageIntake,
    SnapshotReferenceData,
    SnapshotUnreportedPathogenic,
    SnapshotVariantDescriptions,
    Unavailable,
)
from ..schemas.signed_record_findings import SnapshotParaphase, SnapshotRepeatExpansions
from ..schemas.signed_record_known_pathogenic import SnapshotKnownPathogenic
from ..schemas.signed_record_mito import SnapshotMitochondrial
from ..schemas.signed_record_nipt import SnapshotCnipt, SnapshotNipt
from ..schemas.signed_record_requested_panels import SnapshotRequestedPanels
from ..schemas.signed_record_searches import SnapshotMarkedSearches
from ..schemas.signed_record_second_hits import SnapshotSecondHits
from .analysis_pregnancy import analysis_pregnancy
from .clinvar_releases import current_clinvar_release
from .couple_screen import couple_screen_record
from .coverage_content import COVERAGE_CONTENT_KEY
from .coverage_read_depth import COVERAGE_TRACK_TYPE, coverage_track_content
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, analysis_type_of
from .family_analysis_types import pregnancy_of
from .family_homozygosity import family_homozygosity
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import family_package_records
from .gene_coverage import gene_coverage_record
from .haplotype_view_service import haplotype_blocks_state
from .marked_searches import marked_searches_record
from .nipt_service import SharedNiptAnalysis
from .panel_use_audit import applied_gene_panels
from .pgt_analysis import embryo_has_haplotype_blocks, family_pgt_analysis, is_pgt_family
from .pgt_copy_number import UNAVAILABLE as COPY_NUMBER_UNAVAILABLE
from .sample_integrity_qc import SampleIntegrityReport
from .signed_record_cnipt import cnipt_results, holds_ccnv_output
from .signed_record_known_pathogenic import known_pathogenic_variants
from .signed_record_mito import mitochondrial_results
from .signed_record_question import clinical_question
from .signed_record_findings import (
    FINDING_KINDS,
    PARAPHASE_FINDINGS,
    REPEAT_FINDINGS,
    paraphase_results,
    repeat_expansion_calls,
)
from .signed_record_nipt import is_nipt_family, nipt_results
from .signed_record_requested_panels import requested_panels_read
from .signed_record_second_hits import second_hits
from .signed_record_unreported import unreported_pathogenic
from .signed_record_variants import described_genes, variant_descriptions
from .signout_scope import (
    CNIPT_SECTION_ANALYSES,
    NIPT_SECTION_ANALYSES,
    PGT_SECTION_ANALYSES,
    WHOLE_FAMILY,
    SignoutScope,
)
from .stored_values import iso_or_text as _iso, strict_int_or_none as _int_or_none, text_or_none as _text
from .sv_known_cnv_regions import clinical_cnv_release

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class RecordSection:
    """A section of the signed record: its snapshot key, the words that name it, and the
    fixed sentence frozen in its place when it cannot be read."""

    key: str
    label: str
    unavailable: str
    # The application whose families alone hold the section ("couple", "pgt", "nipt", "cnipt",
    # "pregnancy": either NIPT, "rare_disease", or two of them); None: every family. In the record of a
    # family of another application the section is null.
    application: str | None = None


# Every family's: a pedigree or tissue edit after sign-out reads as a change.
MEMBERS = RecordSection("members", "Members", "The members the analysis read could not be read.")
CLINICAL_QUESTION = RecordSection(
    "clinical_question",
    "Phenotype and indications",
    "The phenotype and the indications could not be read.",
)
VARIANT_DESCRIPTIONS = RecordSection(
    "variant_descriptions",
    "Variant descriptions",
    "The reported variants' descriptions could not be read.",
)
# Every family's: one without a reported SV beside another reported variant holds no pair.
SECOND_HITS = RecordSection(
    "second_hits", "Second hits", "The second hits of the reported variants could not be read."
)
# Every family's: what was classified as class 4 or 5 and left off the report.
UNREPORTED_PATHOGENIC = RecordSection(
    "unreported_pathogenic",
    "Class 4 and 5 variants not on the report",
    "The class 4 and 5 variants that are not on the report could not be read.",
)
# Every family's: one without a marked search says so.
MARKED_SEARCHES = RecordSection(
    "marked_searches", "Marked searches", "The searches marked for the analysis could not be read."
)
# In a rare-disease analysis and a carrier screen (``requested_panels.takes_requested_panels``): one
# without a requested panel says so.
REQUESTED_PANELS = RecordSection(
    "requested_panels",
    "Requested gene panels",
    "The gene panels requested for the analysis could not be read.",
    application="rare_disease, couple",
)
# In a rare-disease analysis only, the mitochondrial test among them.
KNOWN_PATHOGENIC = RecordSection(
    "known_pathogenic",
    "ClinVar pathogenic variants",
    "The check for ClinVar pathogenic variants could not be made.",
    application="rare_disease",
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
# Every family's: one without mtDNA data holds it without a sample.
MITOCHONDRIAL = RecordSection(
    "mitochondrial", "Mitochondrial DNA", "The mitochondrial analysis could not be read."
)
# Every family's: one the reading does not cover holds why it was not assessed.
HOMOZYGOSITY = RecordSection(
    "homozygosity",
    "Homozygous stretches and parental origin",
    "The homozygous stretches and the parental origin could not be read.",
)
# Every family's: one without a coverage track holds none, so a track loaded after sign-out
# reads as a change.
COVERAGE_TRACKS = RecordSection(
    "coverage_tracks", "Coverage tracks", "The coverage tracks could not be read."
)
# Every family's: one whose package delivered no per-gene depth holds it without a sample.
GENE_COVERAGE = RecordSection(
    "gene_coverage", "Gene coverage", "The depth over the panels' genes could not be read."
)
# Every family's: per analysis, the delivered package its data came from, and each correction made
# to that package in CoGA before its import (import_delivery_revisions): what changed, why, by whom
# and when. A family not imported from a delivery holds it too, with none.
PACKAGE_INTAKE = RecordSection(
    "package_intake",
    "Package intake",
    "The delivered package and its corrections could not be read.",
)
# In a carrier screen only (``is_carrier_screen``).
CARRIER_COUPLE = RecordSection(
    "carrier_couple", "Carrier couple", "The carrier couple could not be read.", application="couple"
)
# In the record of a monogenic or a conventional NIPT only (``pregnancy_of`` its key).
PREGNANCY = RecordSection(
    "pregnancy",
    "Pregnancy and validated population",
    "What is stated of the pregnancy could not be read.",
    application="pregnancy",
)
# In a PGT family only (``is_pgt_family``; a monogenic NIPT family's fetus is no PGT embryo
# unless it has haplotype blocks, ``embryo_has_haplotype_blocks``).
PGT_ANALYSIS = RecordSection(
    "pgt_analysis",
    "PGT embryo results",
    "The PGT analysis's embryo results could not be read.",
    application="pgt",
)
# The PGT section while a relative of unknown degree is not read yet. No record holds it: a sign-out
# is refused then (``signout_indications.refuse_unread_relatives``). The sign-out check reads it as a
# change, never as embryo calls that still match.
PGT_RELATIVES_UNREAD = Unavailable(
    unavailable="A relative's haplotypes are still being read, so an embryo's result may still change."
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
    MEMBERS,
    CLINICAL_QUESTION,
    VARIANT_DESCRIPTIONS,
    SECOND_HITS,
    UNREPORTED_PATHOGENIC,
    MARKED_SEARCHES,
    REQUESTED_PANELS,
    KNOWN_PATHOGENIC,
    GENE_PANELS,
    REFERENCE_DATA,
    REPEAT_EXPANSIONS,
    PARAPHASE,
    MITOCHONDRIAL,
    HOMOZYGOSITY,
    COVERAGE_TRACKS,
    GENE_COVERAGE,
    PACKAGE_INTAKE,
    CARRIER_COUPLE,
    PREGNANCY,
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

# Every section with parts that are frozen as unavailable on their own.
SECTION_PARTS: dict[str, dict[str, tuple[str, str]]] = {
    REFERENCE_DATA.key: REFERENCE_DATA_PARTS,
    PGT_ANALYSIS.key: {"copy_number": ("Embryos' gains and losses", COPY_NUMBER_UNAVAILABLE)},
}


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


# --- The members the analysis read --------------------------------------------------------


async def analysis_members(context: FamilyMetadataContext) -> SnapshotMembers:
    """Each member whose sample the analysis read (``FamilyMetadataContext.people``: not a sample
    only another analysis's package lists), in the family's order of samples: its role, sex and
    affected status, the tissue its DNA was taken from, and the other samples of its person the
    analysis read. A person sampled in several tissues is several members, told apart by tissue."""
    person_of = {sample: person for person in context.people.people for sample in person}
    return SnapshotMembers(
        members=[
            SnapshotMember(
                sample_id=row["sample_id"],
                role=row["role"],
                sex=row["sex"],
                clinical_status=row["clinical_status"],
                tissue=row["tissue"],
                same_individual_as=[sample for sample in person if sample != row["sample_id"]],
            )
            for row in context.sample_rows
            if (person := person_of.get(row["sample_id"])) is not None
        ]
    )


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
    assembly_id = context.assembly_id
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
    return SnapshotPackageIntake(
        deliveries=[
            _intake_delivery(analysis, record["delivery"])
            for analysis, record in sorted(family_package_records({"package_imports": records}).items())
            if isinstance(record.get("delivery"), Mapping) and scope.holds_record(analysis)
        ]
    )


# --- The sections together ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RecordSections:
    """Every section of ``RECORD_SECTIONS`` as the family's record holds it, by its snapshot
    key: a section that could not be read as :class:`Unavailable`, and the section of an
    application the family is not of as None."""

    members: SnapshotMembers | Unavailable
    clinical_question: SnapshotClinicalQuestion | Unavailable
    variant_descriptions: SnapshotVariantDescriptions | Unavailable
    second_hits: SnapshotSecondHits | Unavailable
    unreported_pathogenic: SnapshotUnreportedPathogenic | Unavailable
    marked_searches: SnapshotMarkedSearches | Unavailable
    requested_panels: SnapshotRequestedPanels | Unavailable | None
    known_pathogenic: SnapshotKnownPathogenic | Unavailable | None
    gene_panels: SnapshotGenePanels | Unavailable
    reference_data: SnapshotReferenceData
    repeat_expansions: SnapshotRepeatExpansions | Unavailable
    paraphase: SnapshotParaphase | Unavailable
    mitochondrial: SnapshotMitochondrial | Unavailable
    homozygosity: FamilyHomozygosityOut | Unavailable
    coverage_tracks: SnapshotCoverageTracks | Unavailable
    gene_coverage: SnapshotGeneCoverage | Unavailable
    package_intake: SnapshotPackageIntake | Unavailable
    carrier_couple: CoupleScreenOut | Unavailable | None
    pregnancy: PregnancyOut | Unavailable | None
    pgt_analysis: PgtAnalysisOut | Unavailable | None
    nipt: SnapshotNipt | Unavailable | None
    cnipt: SnapshotCnipt | Unavailable | None


async def build_record_sections(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    qc_report: SampleIntegrityReport,
    reported_ids: Sequence[str],
    structural_ids: Sequence[str],
    pathogenic_small: Mapping[str, str],
    pathogenic_structural: Mapping[str, str],
    small_reviews: Sequence[dict[str, Any]],
    structural_reviews: Sequence[dict[str, Any]],
    carrier_screen: bool,
    shared_nipt: SharedNiptAnalysis | None = None,
    scope: SignoutScope = WHOLE_FAMILY,
    finding_kinds: Collection[str] = FINDING_KINDS,
) -> RecordSections:
    """Every section of ``RECORD_SECTIONS`` the family's record holds: each one without an
    application, the requested panels and the ClinVar check of a rare-disease analysis, the requested
    panels and the carrier couple of a ``carrier_screen``, the pregnancy section of a NIPT, the PGT
    section of a PGT family (of a monogenic NIPT family, only where an embryo has haplotype blocks of
    its own), the NIPT section of a monogenic NIPT family (from ``shared_nipt``'s analysis, when the
    sign-out's Sample QC has read it) and the conventional NIPT section of a family that holds a ccnv
    output. ``qc_report`` is the sign-out's Sample QC, whose callset and checks the homozygosity section
    rests on. ``reported_ids`` names every small variant the report tag selects, by the variant's own
    review or its compound-het pair's (``signout_reviews.reported_variants``), ``structural_ids`` every
    reported SV;
    ``pathogenic_small`` and ``pathogenic_structural`` hold the class of each variant and SV whose
    review shows class 4 or 5, reported or not (``signout_reviews.pathogenic_reviews``), read as a
    couple's in a ``carrier_screen``. ``small_reviews`` and ``structural_reviews`` are every review of
    the analysis (``SignoutReviews``), which the check for ClinVar pathogenic variants reads.

    A sign-out of one of the family's analyses (``scope``, ``signout_scope``) holds that analysis's
    data only: the repeat and Paraphase sections with their calls when they are the analysis's
    (``finding_kinds``, ``finding_kinds_held``) and without a call otherwise, as in the record of
    a family that holds none, its coverage tracks, its per-gene depths, its delivery, and the section of its own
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
    rare_disease = not carrier_screen and (
        analysis_type_of(scope.analysis) not in {*PREGNANCY_ANALYSIS_TYPES, "pgt"}
        if scope.analysis
        else not (nipt or pgt or cnipt)
    )
    marked = await _guarded(session, MARKED_SEARCHES.unavailable, lambda: marked_searches_record(session, context))
    nipt_key = scope.analysis if pregnancy_of(scope.analysis) is not None else None
    return RecordSections(
        members=await _guarded(session, MEMBERS.unavailable, lambda: analysis_members(context)),
        clinical_question=await _guarded(
            session, CLINICAL_QUESTION.unavailable, lambda: clinical_question(session, context)
        ),
        variant_descriptions=descriptions,
        second_hits=await _guarded(
            session,
            SECOND_HITS.unavailable,
            lambda: second_hits(session, context, reported_ids=reported_ids, structural_ids=structural_ids),
        ),
        unreported_pathogenic=await _guarded(
            session,
            UNREPORTED_PATHOGENIC.unavailable,
            lambda: unreported_pathogenic(
                context,
                small=pathogenic_small,
                structural=pathogenic_structural,
                reported_ids=reported_ids,
                structural_ids=structural_ids,
                carrier_screen=carrier_screen,
            ),
        ),
        marked_searches=marked,
        requested_panels=(
            await _guarded(
                session, REQUESTED_PANELS.unavailable, lambda: requested_panels_read(session, context, marked)
            )
            if rare_disease or carrier_screen
            else None
        ),
        known_pathogenic=(
            await _guarded(
                session,
                KNOWN_PATHOGENIC.unavailable,
                lambda: known_pathogenic_variants(
                    session,
                    context,
                    searches=marked,
                    small_reviews=small_reviews,
                    structural_reviews=structural_reviews,
                ),
            )
            if rare_disease
            else None
        ),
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
        mitochondrial=await _guarded(
            session,
            MITOCHONDRIAL.unavailable,
            lambda: mitochondrial_results(session, context, reported_ids=reported_ids),
        ),
        homozygosity=await _guarded(
            session, HOMOZYGOSITY.unavailable, lambda: family_homozygosity(context, qc_report)
        ),
        coverage_tracks=await _guarded(
            session, COVERAGE_TRACKS.unavailable, lambda: coverage_tracks(session, context, scope)
        ),
        gene_coverage=await _guarded(
            session, GENE_COVERAGE.unavailable, lambda: gene_coverage_record(session, context, scope)
        ),
        package_intake=await _guarded(
            session, PACKAGE_INTAKE.unavailable, lambda: package_intake(session, context, scope)
        ),
        carrier_couple=(
            await _guarded(
                session, CARRIER_COUPLE.unavailable, lambda: couple_screen_record(session, context, scope)
            )
            if carrier_screen
            else None
        ),
        pregnancy=(
            await _guarded(session, PREGNANCY.unavailable, lambda: analysis_pregnancy(session, context, nipt_key))
            if nipt_key is not None
            else None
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
    """Each gene-panel version the analysis's searches applied (``panel_use_audit``)."""
    return SnapshotGenePanels(
        applied=[
            SnapshotAppliedGenePanel.model_validate(panel)
            for panel in await applied_gene_panels(session, context)
        ]
    )


async def pgt_embryo_results(
    session: AsyncSession, context: FamilyMetadataContext
) -> PgtAnalysisOut | Unavailable:
    """The PGT analysis as the family page shows it: the same object, from the same code. While a
    relative of unknown degree is not read yet it is not the family's result (``PGT_RELATIVES_UNREAD``)."""
    if (await haplotype_blocks_state(context)).relatives_unread:
        return PGT_RELATIVES_UNREAD
    return await family_pgt_analysis(session, context)


def record_section_gaps(snapshot: ReportSnapshotBody) -> list[dict[str, str]]:
    """The sections of ``snapshot`` frozen as unavailable, with the sentence frozen for each, and the
    parts of a section that could not be read."""
    gaps: list[dict[str, str]] = []
    for section in RECORD_SECTIONS:
        value = getattr(snapshot, section.key)
        if isinstance(value, Unavailable):
            gaps.append({"section": section.key, "item": section.label, "reason": value.unavailable})
            continue
        for part, (label, _sentence) in SECTION_PARTS.get(section.key, {}).items():
            # None: the section of an application the family is not of.
            part_value = getattr(value, part, None)
            if isinstance(part_value, Unavailable):
                gaps.append({"section": f"{section.key}.{part}", "item": label, "reason": part_value.unavailable})
    known = snapshot.known_pathogenic
    if isinstance(known, SnapshotKnownPathogenic) and any(
        variant.second_hit is not None and not variant.second_hit.structural_variants_read
        for variant in known.variants
    ):
        gaps.append(
            {
                "section": f"{KNOWN_PATHOGENIC.key}.second_hit",
                "item": "Structural variants as a second hit",
                "reason": "The SVs could not be read; the ClinVar pathogenic variants they concern stay named.",
            }
        )
    return gaps
