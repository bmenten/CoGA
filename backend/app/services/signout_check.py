"""The sign-out check: whether the report of one of a family's analyses, as it would be signed now,
still matches that analysis's latest sign-out (``compare_report_with_latest_signout``).

The check builds the record a sign-out would freeze now (``build_report_snapshot``) and compares
it with the signed one, section by section. Built for each view of a signed report, the record
costs seconds, while what it reads changes only when the family's data, the reference data or,
for a monogenic NIPT record, the other families' calls and the artifact list do. So each worker
process keeps what it last built of a few records (``_KEPT_CHECKS``, ``kept_computations``): the
fingerprint of each section, under the versions of every input the record reads
(``_input_versions``). Each version moves when its input changes and never returns to an earlier
value, and every request reads them all again before anything they version, so a kept record is
served only while none of its inputs changed: a change, also one made while the record was being
built, makes the check build it again. The package folders are the exception: the check walks
them itself at every view (``package_folder_sign_out``), and their section is never kept.

How many other families have a variant or an SV has no version. The record of a carrier screen, whose couple
is read on it, and one that reports an SV beside another variant, where it decides whether the two are each
other's second hit, are never kept. In a rare-disease record it decides only whether one recessive copy
ClinVar calls pathogenic is named or counted, by its possible second hit
(``signed_record_known_pathogenic``): a kept record holds that as it was when the record was built.

Only the check keeps records: a sign-out, and the signed record it freezes, are built whole each
time (``report_signout_service.sign_out_report``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..core.postgres import get_postgres_sessionmaker
from ..schemas.pgt import PgtAnalysisOut
from ..schemas.signed_record import ReportSnapshot, ReportSnapshotBody
from ..schemas.signed_record_second_hits import SnapshotSecondHits
from .access_control import CurrentUser
from .clickhouse_interval_tracks import get_family_interval_data_version
from .clickhouse_variant_storage import (
    get_assembly_small_variant_live_version,
    get_family_small_variant_data_version,
    get_family_structural_variant_data_version,
)
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_record_revision import cohort_membership_revision, family_record_revision, reference_revision
from .hash_chain import canonical_hash, canonical_json
from .kept_computations import KeptComputations
from .nipt_artifact_pg import nipt_artifact_list_version
from .report_signout_service import (
    build_report_snapshot,
    family_signout_analyses,
    family_signout_scope,
    resolve_signout_analysis,
    snapshot_gaps,
)
from .sample_integrity_service import READ_FAILURE_NOTES
from .signed_record_findings import paraphase_catalogue_identity
from .signed_record_nipt import is_nipt_family
from .signed_record_sections import RECORD_SECTIONS
from .signout_import_state import package_source_changes_of
from .signout_queries import latest_signout

# The snapshot sections that make up the report's clinical content. The build identity
# ("software") is left out on purpose: a newer build over identical content has not
# changed what was signed. The per-sign-out fields (version, signer, timestamp,
# acknowledgements) are not report content either. The import state is: a family
# re-imported since sign-out, completing it or leaving it incomplete, no longer holds the
# data that was signed.
REPORT_CONTENT_SECTIONS = (
    "family_purpose",
    "request_id",
    "assembly",
    "modules",
    "reported_variants",
    "reported_structural_variants",
    "drift",
    "structural_drift",
    "sample_qc",
    "sequencing_qc",
    "import_incomplete",
    "import_unfinished",
    "package_source_changes",
    # The repeat and Paraphase reviews and their drift (finding_review_pg), and the findings whose
    # review is not finished (unfinished_reviews).
    "repeat_expansion_reviews",
    "paraphase_reviews",
    "finding_review_drift",
    "unreviewed_findings",
    # What the analysis looked at (signed_record_sections): the members it read, the variant
    # descriptions, their second hits, the gene panels applied, the reference-data releases, the repeat
    # expansions, the Paraphase results, the coverage tracks, the delivered package and its
    # corrections at intake and, in a carrier screen, what the couple carries together, in a PGT
    # family, the embryo calls, in a monogenic NIPT family, the NIPT results.
    *(section.key for section in RECORD_SECTIONS),
)
# Each section is compared whole, but for what ``_NOT_COMPARED`` names. A section of one
# application (the carrier couple, the PGT embryo calls, the NIPT results) that neither the record nor
# the family's current data holds is no section of this family and is not compared. The record's
# format and its statement of what it is ("record_format", "record_statement") are not report content
# either: they are the same for every record of one build.

logger = logging.getLogger(__name__)

# The section the check reads at every view, never kept: the package folders, which it walks.
PACKAGE_SOURCE_SECTION = "package_source_changes"
# The PGT embryo calls: each indication's part of them, the embryos' gains and losses beside them and the
# analyst's conclusions are compared on their own too, so the check names what changed.
PGT_SECTION = "pgt_analysis"
_KEPT_SECTIONS = tuple(section for section in REPORT_CONTENT_SECTIONS if section != PACKAGE_SOURCE_SECTION)

# How many records a worker process keeps: one is a fingerprint per section, a few kilobytes.
MAX_KEPT_CHECKS = 128

# What the check for ClinVar pathogenic variants read beside the family's own: the release, which the
# reference data already compares, and what it, the gene reference and the other families say of a
# variant. The variants it names, who carries them and whether they were reviewed are compared.
_KNOWN_PATHOGENIC_REFERENCE = frozenset(
    {"clinvar_release", "clinvar", "left_out", "second_hit", "secondary_finding", "secondary_finding_not_known"}
)

# What the check leaves out of a section, at any depth: the keys that say how or when a value was read,
# not what it is. The list of what changed between two signed versions leaves out the same
# (``NOT_COMPARED`` in ``signedRecordComparison.ts``).
_NOT_COMPARED: dict[str, frozenset[str]] = {
    # Who found a package folder's change and when: one a sign-out's own check found, which the
    # watcher then finds as it was, is the same change.
    PACKAGE_SOURCE_SECTION: frozenset({"detected_at", "found_at_sign_out"}),
    # The release of ClinGen's dosage file a conventional NIPT's genes were looked up in: each file
    # holds the day it was made, and a newer one that names the same genes changes no result.
    "cnipt": frozenset({"dosage_releases"}),
    # What the live evidence of an SV classification was read from (``CnvDosageOut``): a newer release
    # that says the same moves no drift.
    "structural_drift": frozenset({"knowledgebase", "dosage_releases"}),
    # Whether the whole family's variants or pedigree changed since a search was marked: another
    # analysis's import changes both, and is no change of this one.
    "marked_searches": frozenset({"variants_changed", "pedigree_changed"}),
    # How many other families in CoGA have an SV of the couple: each import can move it, and no limit
    # reads it.
    "carrier_couple": frozenset({"other_families"}),
    "known_pathogenic": _KNOWN_PATHOGENIC_REFERENCE,
    "unreviewed_findings": _KNOWN_PATHOGENIC_REFERENCE,
}


def _section_json(record: ReportSnapshotBody, section: str) -> Any:
    """A section of the record as it is stored: the model's JSON of that key."""
    return record.model_dump(mode="json", include={section})[section]


def _without(value: Any, keys: frozenset[str]) -> Any:
    """``value`` without ``keys``, at any depth."""
    if isinstance(value, Mapping):
        return {key: _without(item, keys) for key, item in value.items() if key not in keys}
    if isinstance(value, list):
        return [_without(item, keys) for item in value]
    return value


def section_fingerprint(section: str, value: Any) -> str | None:
    """The fingerprint the check compares a section by: of its JSON as stored (``_section_json``),
    without what the section is not compared by (``_NOT_COMPARED``), normalised through the JSON
    encoding the stored snapshot went through, so a value read back from JSONB and a freshly built
    one compare equal when unchanged; None for a section the record does not hold."""
    if value is None:
        return None
    compared = _without(value, _NOT_COMPARED[section]) if section in _NOT_COMPARED else value
    return canonical_hash(json.loads(json.dumps(compared, default=str)))


def indication_fingerprints(record: ReportSnapshotBody) -> dict[int, str]:
    """The fingerprint of each indication's part of the record's PGT embryo calls, by position:
    none in a record without them."""
    pgt = record.pgt_analysis
    if not isinstance(pgt, PgtAnalysisOut):
        return {}
    return {
        indication.position: canonical_hash(indication.model_dump(mode="json")) for indication in pgt.indications
    }


def changed_indications(signed: Mapping[int, str], current: Mapping[int, str]) -> list[int]:
    """The positions of the indications whose part of the PGT embryo calls differs, or that only
    one of the two records holds."""
    return sorted(position for position in signed.keys() | current.keys() if signed.get(position) != current.get(position))


def copy_number_fingerprint(record: ReportSnapshotBody) -> str | None:
    """The fingerprint of the embryos' large gains and losses in the record's PGT embryo calls: None in
    a record without them."""
    pgt = record.pgt_analysis
    return canonical_hash(pgt.copy_number.model_dump(mode="json")) if isinstance(pgt, PgtAnalysisOut) else None


def conclusions_fingerprint(record: ReportSnapshotBody) -> str | None:
    """The fingerprint of what the analyst concluded of the embryos in the record's PGT embryo calls: None
    in a record without them. A changed result, which the check names by itself, changes no conclusion."""
    pgt = record.pgt_analysis
    if not isinstance(pgt, PgtAnalysisOut):
        return None
    return canonical_hash(
        {
            embryo.sample: embryo.conclusion.model_dump(mode="json", exclude={"current"})
            for embryo in pgt.combined
            if embryo.conclusion
        }
    )


@dataclass(frozen=True, slots=True)
class _RecordPrints:
    """What the check compares of a record: the fingerprint of each section
    (``section_fingerprint``), of each indication's PGT results (``indication_fingerprints``), of
    the embryos' gains and losses (``copy_number_fingerprint``) and of their conclusions
    (``conclusions_fingerprint``)."""

    sections: Mapping[str, str | None]
    indications: Mapping[int, str]
    copy_number: str | None
    conclusions: str | None


@dataclass(frozen=True, slots=True)
class _CheckKey:
    """Whose record: the family's, of one analysis, read in the projects the caller sees."""

    family_uuid: str
    project_ids: tuple[str, ...]
    analysis: str | None


@dataclass(frozen=True, slots=True)
class _CheckInputs:
    """What a kept record was built from, compared whole: the versions of everything it reads
    (``_input_versions``) and the family's metadata context, as the caller reads it."""

    data_version: str
    context: FamilyMetadataContext


_KEPT_CHECKS: KeptComputations[_CheckKey, _CheckInputs, _RecordPrints] = KeptComputations(MAX_KEPT_CHECKS)


def forget_kept_checks() -> None:
    """Forget the records this worker keeps: the next check builds its own."""
    _KEPT_CHECKS.clear()


async def _input_versions(context: FamilyMetadataContext, nipt: bool) -> str:
    """The versions of every input of the family's record but its package folders
    (``_versions_now``), read before the record is built and once more after
    (``kept_computations``). A read that fails gives a value no other read gives, so the record is
    built and nothing is kept: the check still answers, as a build degrades a section it cannot
    read (``signed_record_sections``)."""
    try:
        return await _versions_now(context, nipt)
    except Exception as exc:  # noqa: BLE001 — never fail the check: keep nothing instead
        logger.warning(
            "The sign-out check's input versions could not be read for family %s: %s",
            context.family_uuid,
            describe_error(exc),
        )
        return f"unread:{secrets.token_hex(8)}"


async def _versions_now(context: FamilyMetadataContext, nipt: bool) -> str:
    """The versions of every input of the family's record but its package folders, on a session
    of their own: they are read again once the record is built, which may outlive the request.

    - the family's Postgres rows, its pedigree's structure versions and its clinical audit trail
      included: its record revision (``family_record_changes``);
    - the reference data, ClinVar's current release included: the reference revision
      (``reference_changes``);
    - the family's small variants, SVs and interval rows: their data versions (each read while a
      write of the family's variants runs gives a value of its own);
    - the Paraphase catalogue: its identity, which a worker reads once;
    - a monogenic NIPT record (``nipt``) also reads the other families' cfDNA calls on its assembly,
      their cfDNA samples and fathers, and the NIPT artifact list: the assembly's settled
      small-variant version, the revision of every family's samples, members and purpose, and the
      head of the artifact list's audit chain.

    The build identity is the worker's own, which keeps the records."""
    family_uuid = context.family_uuid
    async with get_postgres_sessionmaker()() as session:
        versions: dict[str, Any] = {
            "record": await family_record_revision(session, family_uuid),
            "reference": await reference_revision(session),
        }
        if nipt:
            versions["cohort"] = await cohort_membership_revision(session)
            versions["artifacts"] = await nipt_artifact_list_version(session)
    assembly = context.assembly_name
    if assembly:
        versions["small"], versions["structural"], versions["interval"] = await asyncio.gather(
            get_family_small_variant_data_version(assembly, family_uuid),
            get_family_structural_variant_data_version(assembly, family_uuid),
            get_family_interval_data_version(assembly, family_uuid),
        )
        if nipt:
            versions["settled"] = await get_assembly_small_variant_live_version(assembly)
    versions["paraphase"] = paraphase_catalogue_identity().digest
    return canonical_json(versions)


async def _record_fingerprints(
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis: str | None,
    *,
    not_to_keep: list[bool],
) -> _RecordPrints:
    """The fingerprint of each section of the record a sign-out of ``analysis`` would freeze now
    (``section_fingerprint``) but the package folders', and of the parts of its PGT results
    (``_RecordPrints``), on a session of its own: the requests that ask for it meanwhile share the
    build, which goes on when the request that began it ends."""
    async with get_postgres_sessionmaker()() as session:
        record = await build_report_snapshot(
            session,
            family_id=family_id,
            user=user,
            project_id=project_id,
            analysis_type=analysis,
            include_package_source_changes=False,
        )
    if (
        record.carrier_couple is not None
        or (isinstance(record.second_hits, SnapshotSecondHits) and record.second_hits.cut_offs is not None)
        or snapshot_gaps(record)
        or READ_FAILURE_NOTES.intersection(record.sample_qc.notes)
    ):
        not_to_keep.append(True)
    return _RecordPrints(
        sections={section: section_fingerprint(section, _section_json(record, section)) for section in _KEPT_SECTIONS},
        indications=indication_fingerprints(record),
        copy_number=copy_number_fingerprint(record),
        conclusions=conclusions_fingerprint(record),
    )


async def _kept_record_fingerprints(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis: str | None,
) -> _RecordPrints:
    """``_record_fingerprints``, as this worker kept them from equal inputs or built now. The
    versions are read before any row they version."""
    nipt = await is_nipt_family(session, context)
    inputs = _CheckInputs(data_version=await _input_versions(context, nipt), context=context)
    key = _CheckKey(
        family_uuid=context.family_uuid, project_ids=tuple(sorted(context.project_ids)), analysis=analysis
    )
    not_to_keep: list[bool] = []

    async def _after_version() -> str:
        # A build one of whose reads failed (a section frozen as unavailable, a Sample QC
        # note of a failed read), a carrier screen's and one that read the second hits are answered
        # and never kept: a value no other read gives.
        if not_to_keep:
            return f"not-kept:{secrets.token_hex(8)}"
        return await _input_versions(context, nipt)

    return await _KEPT_CHECKS.result(
        key,
        inputs,
        lambda: _record_fingerprints(family_id, user, project_id, analysis, not_to_keep=not_to_keep),
        _after_version,
    )


async def _package_source_fingerprint(session: AsyncSession, family_uuid: str, analysis: str | None) -> str | None:
    """The fingerprint of the record's package-folder section as a sign-out would freeze it now:
    the folders walked now (``package_source_changes_of``)."""
    scope = await family_signout_scope(session, family_uuid, analysis)
    changes = await package_source_changes_of(session, family_uuid, scope)
    return section_fingerprint(PACKAGE_SOURCE_SECTION, [change.model_dump(mode="json") for change in changes])


async def compare_report_with_latest_signout(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis_type: str | None = None,
) -> dict[str, Any]:
    """Does the report of one of the family's analyses (``analysis_type``,
    ``resolve_signout_analysis``), as it would be signed now, still match that analysis's latest
    sign-out?

    The report page renders a signed version from its frozen snapshot and the live report
    from current data. A change after sign-out (a review edit, a new report tag, a
    re-import, a QC cut-off change) leaves the signed version as it was, so the page uses
    this check to say so: on the live report, whether it still matches the latest signed
    version; on that version, whether the family's data changed since. The check compares the
    record a sign-out would freeze now (kept by this worker while its inputs are unchanged: the
    module's docstring) with the frozen one, section by section and each section whole: a section
    that differs, or that only one of the two holds, is changed, and in the PGT embryo calls each
    indication whose part of them differs is named, and the embryos' gains and losses when they do.
    A section of one application that neither holds (``pgt_analysis`` of a family without an
    embryo, or of a monogenic NIPT family whose embryo, its fetus, has no haplotype blocks;
    ``nipt`` of a family that is no monogenic NIPT family) is not compared. Both records are of the analysis's own data (``signout_scope``),
    its annotation manifest included, so a change to another analysis's leaves its check matching.
    """
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    checked_at = datetime.now(timezone.utc)
    analysis = resolve_signout_analysis(
        await family_signout_analyses(session, context.family_uuid), analysis_type
    )
    row = await latest_signout(session, context.family_uuid, analysis)
    if row is None:
        return {
            "family_id": context.family_id,
            "analysis_type": analysis,
            "version": None,
            "content_hash": None,
            "matches": None,
            "changed_sections": [],
            "changed_indications": [],
            "changed_copy_number": False,
            "changed_conclusions": False,
            "not_captured": [],
            "checked_at": checked_at,
        }
    # The record as stored is the model's JSON: read as the model, compared as the JSON.
    signed = ReportSnapshot.model_validate(row["snapshot"])
    prints = await _kept_record_fingerprints(
        session, context, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    current = {
        **prints.sections,
        PACKAGE_SOURCE_SECTION: await _package_source_fingerprint(session, context.family_uuid, analysis),
    }
    changed: list[str] = []
    for section in REPORT_CONTENT_SECTIONS:
        signed_print = section_fingerprint(section, _section_json(signed, section))
        if signed_print is None and current[section] is None:
            # Another application's section (the PGT embryo calls of a family without an
            # embryo or of a NIPT family's fetus, the NIPT results of a family that is no
            # NIPT family): nothing to compare.
            continue
        if signed_print != current[section]:
            changed.append(section)
    return {
        "family_id": context.family_id,
        "analysis_type": analysis,
        "version": row["version"],
        "content_hash": row["content_hash"],
        "matches": not changed,
        "changed_sections": changed,
        # The indications whose PGT results changed, named when that section did.
        "changed_indications": (
            changed_indications(indication_fingerprints(signed), prints.indications) if PGT_SECTION in changed else []
        ),
        "changed_copy_number": PGT_SECTION in changed and copy_number_fingerprint(signed) != prints.copy_number,
        "changed_conclusions": PGT_SECTION in changed and conclusions_fingerprint(signed) != prints.conclusions,
        "not_captured": snapshot_gaps(signed),
        "checked_at": checked_at,
    }
