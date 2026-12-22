"""Case sign-out — frozen, versioned, hashed report snapshot (clinical traceability,
see docs/clinical-traceability.md).

A sign-out is the analyst's analytical sign-off: it closes and freezes the analysis. The
medical sign-off of the patient report happens in the hospital's EPD, which refers to the
frozen record by its report code (``report_code``).

Signing out a case freezes the reported result to exactly what produced it: the
annotation/reference versions (the manifest), the reported variant list, each
classification with its frozen evidence snapshot, and the evidence-drift state at the
moment of sign-out; and what the analysis looked at (``signed_record_sections``): each
reported variant's description, the gene-panel versions its searches applied, the
reference-data releases, the family's repeat-expansion and Paraphase results, what each of
its coverage tracks holds, in a PGT family each embryo's call at the region of interest, and
in a monogenic NIPT family its NIPT
results (``signed_record_nipt``): a NIPT analysis is signed out through this same sign-out,
from the NIPT page or the report page. The snapshot is content-hashed (SHA-256) and written
append-only into ``report_signouts`` as a new version; the sign-out is recorded in the
immutable clinical audit trail.

Sign-out is gated on evidence drift: if any classification's backing annotation has
changed since it was made — a small variant's ACMG classification, or a structural
variant's / CNV's ClinGen classification — the caller must explicitly acknowledge the
drift. It is also
gated on the Sample-integrity QC, on an incomplete import (a family-package import
that partly failed, or that stopped part-way) and on a package folder that changed, or went,
after its import (``package_changed_after_import``); each gate is acknowledged separately, with
a reason that is frozen into the snapshot and recorded in the audit event. An
acknowledgement covers the concerns its dialog showed, no more: it carries the fingerprint
of the concerns the gate's refusal listed (:func:`concerns_fingerprint`), and a sign-out
whose concerns are no longer those is refused with them as they are now.

A family whose data is being written is not signed out at all: not while a package import
of it is queued or runs, nor while another write of its variants holds their lock, and no
such write can start while the snapshot is read (:func:`_refuse_while_family_is_written`).

A record that holds the PGT embryo calls is not signed out while one of the family's indications
is incomplete, and is signed only once the signer confirmed them as exactly the request's
(``signout_indications``). An analysis signed out before is signed again only with the reason
(``signout_amendment``).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..schemas.signed_record import (
    ReportSnapshot,
    ReportSnapshotBody,
    SnapshotClassificationDrift,
    SnapshotDrift,
    SnapshotImportIncomplete,
    SnapshotModule,
    SnapshotPackageSourceChange,
    SnapshotSoftware,
    SnapshotStructuralClassificationDrift,
    SnapshotStructuralDrift,
    SnapshotUnfinishedImport,
)
from ..schemas.traceability import ReportAmendment
from .analysis_request import analysis_request
from .analysis_scope import analysis_scope
from .annotation_manifest_service import (
    analysis_annotation_manifest,
)
from .assembly_scope import is_validated_assembly, off_scope_message, validated_assemblies
from .classification_drift_service import NOTED, classification_drift
from .clinical_audit_service import audit_actor, record_clinical_event
from .clinvar_releases import hold_current_clinvar_release
from .family_analysis_types import family_analyses
from .family_metadata_context import (
    FamilyMetadataContext,
    build_family_metadata_context,
    fetch_family_metadata as _family_metadata,
)
from .finding_review_pg import finding_reviews_for_record
from .family_variant_write_lock import try_share_family_variant_writes
from .hash_chain import canonical_hash, chain_row_hash
from .access_control import CurrentUser, require_sign_out_authority
from .signout_gates import (
    DRIFT_GATE,
    IMPORT_GATE,
    PACKAGE_SOURCE_GATE,
    QC_GATE,
    UNREVIEWED_GATE,
    concerns_fingerprint as concerns_fingerprint,
    evaluate_signout_gates,
)
from .nipt_kept_list import fresh_nipt_reads
from .nipt_service import SharedNiptAnalysis
from .package_changed_after_import import family_package_source_changes
from .package_folder_sign_out import check_family_package_folders, sign_out_source_changes
from .family_package_jobs import active_import_job
from .family_package_records import analysis_label
from .family_purpose import family_purpose
from .report_code import report_code
from .signed_record_findings import finding_kinds_held
from .signed_record_sections import build_record_sections
from .signout_amendment import confirm_amendment
from .signout_indications import confirm_pgt_indications
from .sample_integrity_service import get_family_sample_integrity_qc
from .signout_gate_messages import (
    _canonical_sample_qc,
    _signout_chain_payload,
    build_signout_gate_context,
    frozen_import_flag,
    frozen_unfinished_entries,
    snapshot_gaps,
)
from .signout_queries import (
    _canonical_sequencing_qc,
    _next_version,
    _report_code_taken,
    find_report_signout_by_code,
    get_report_signout,
    list_report_signouts,
    resolve_signout_analysis,
    verify_report_signout_chain,
)
from .signout_reviews import read_signout_reviews, reported_structural_variants, reported_variants
from .signout_scope import SignoutScope, signout_scope
from .signout_submission_pg import close_submission
from .unfinished_reviews import unfinished_reviews

logger = logging.getLogger(__name__)

__all__ = [
    "ANALYTICAL_SIGN_OFF_STATEMENT",
    "DRIFT_GATE",
    "IMPORT_GATE",
    "PACKAGE_SOURCE_GATE",
    "QC_GATE",
    "UNREVIEWED_GATE",
    "build_report_snapshot",
    "concerns_fingerprint",
    "family_signout_analyses",
    "family_signout_scope",
    "find_report_signout_by_code",
    "frozen_import_flag",
    "frozen_unfinished_entries",
    "get_report_signout",
    "list_report_signouts",
    "package_source_changes_of",
    "resolve_signout_analysis",
    "sign_out_report",
    "snapshot_gaps",
    "verify_report_signout_chain",
]


# What a signed record is, frozen into it and said on the report page (owner decision of
# 2026-10-14). The report code is not in the record: it is made from the record's content
# hash.
ANALYTICAL_SIGN_OFF_STATEMENT = (
    "This record is the analytical sign-off in CoGA, which closes and freezes the analysis; "
    "the medical sign-off of the patient report happens in the EPD, which refers to this "
    "record by its report code."
)

# A sign-out whose report code another record already has is signed again this much later:
# the new time changes its content hash, and so its code (report_code.py).
_REPORT_CODE_RESTAMP = timedelta(microseconds=1)
_REPORT_CODE_ATTEMPTS = 8
# One lock for every family's sign-out while it makes its report code unique.
_REPORT_CODE_LOCK = "report-code"

# The head of a family ID's chain: its newest record, which the unique (family_identifier,
# version) index serves.
_SIGNOUT_CHAIN_HEAD = text(
    "SELECT row_hash FROM report_signouts "
    "WHERE family_identifier = :fident "
    "ORDER BY version DESC LIMIT 1"
)



async def _import_incomplete_state(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> SnapshotImportIncomplete | None:
    """What the family's package imports left incomplete of the analysis signed out
    (``scope``), or None when nothing is (``frozen_import_flag``).

    A family-package import that partly fails keeps the family and the datasets that did
    import, and stamps ``families.metadata.import_incomplete`` with when it ran, which
    datasets failed, which imported and the import job whose record holds each dataset's
    error (``family_package_registration._flag_family_import_incomplete``); a later,
    fully successful import of the same analysis removes it. Frozen into the snapshot and
    gating sign-out, so a report on partly loaded data is never released as if it were
    complete. A flag in a shape the import does not write raises ``ImportMarkShapeError``, so
    the sign-out fails and its gate stays closed."""
    raw = (
        await session.execute(
            text(
                "SELECT metadata -> 'import_incomplete' FROM families "
                "WHERE id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid},
        )
    ).scalar_one_or_none()
    return frozen_import_flag(raw, scope)



async def _import_unfinished_state(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> dict[str, SnapshotUnfinishedImport]:
    """The writes of the family's data that began and did not finish, of the analysis signed
    out (``scope``), by their key in ``families.metadata.import_unfinished``; empty when there
    are none (``frozen_unfinished_entries``).

    An import records its entry there before its first write of the family and removes it
    when it ends, completed, failed (and flagged import_incomplete) or put back
    (``family_package_flags.ImportMark``). So an entry outlives only an import whose
    process stopped part-way -- a restart, a crash, running out of memory -- and the
    datasets it had not finished may be partly written or missing. A later import of the
    same analysis removes it only by importing those again with overwrite. Frozen into the
    snapshot beside ``import_incomplete`` and gating sign-out with it, as one gate.

    A single-file upload marks the family the same way before its first ClickHouse write
    (``family_package_marks.FamilyWriteMark``), and so does a deletion of the
    family's data that deletes or rewrites ClickHouse rows: an entry under a key
    that says which (``unfinished_entry_writer``), with no job and of no analysis, listing
    what may be partly written or missing. It reads and gates as an import's, for every
    analysis. An entry in a shape its writer does not write raises ``ImportMarkShapeError``,
    as the flag does."""
    raw = (
        await session.execute(
            text(
                "SELECT metadata -> 'import_unfinished' FROM families "
                "WHERE id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid},
        )
    ).scalar_one_or_none()
    return frozen_unfinished_entries(raw, scope)



async def _package_source_changes_state(session: AsyncSession, family_uuid: str) -> list[SnapshotPackageSourceChange]:
    """The change of each package folder the family's source files are served from, one per
    analysis it was imported for (``family_package_records``), against the delivery that
    analysis's data was last imported from whole (as a new family or with overwrite), each naming
    its analysis (``analysis_type``); empty when each folder is as so imported (or the family was
    not imported from a delivery).

    CoGA serves the family's read files (IGV), signal tracks and QC report from that folder, where
    it lies. The import watcher follows it after the import and marks the reference delivery
    ``changed_after_import`` when the folder's fingerprint differs (the files added, removed and
    changed) or it is gone, or ``archived`` once a superuser confirmed a gone folder as
    deliberately gone (``package_changed_after_import``). The sign-out also takes the folder's
    fingerprint itself (``package_folder_sign_out``), so a change the watcher has not seen
    yet, or a folder that cannot be read now, warns as well (``sign_out_source_change``). Frozen
    into the snapshot, and gating sign-out unless archived, so a record is never signed over source
    files that are no longer those imported without a warning (the owner's decisions of
    2026-11-11). Read outside any savepoint: a read that fails stops the sign-out, never lets the
    gate pass."""
    watcher = await family_package_source_changes(session, family_uuid)
    own = await check_family_package_folders(session, family_uuid)
    return [SnapshotPackageSourceChange.model_validate(change) for change in sign_out_source_changes(watcher, own)]


async def package_source_changes_of(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> list[SnapshotPackageSourceChange]:
    """The record's ``package_source_changes``: the change of each package folder of the analysis
    signed out (``scope``), read now (``_package_source_changes_state``)."""
    return [
        change
        for change in await _package_source_changes_state(session, family_uuid)
        if scope.holds_record(change.analysis_type)
    ]



async def _refuse_while_family_is_written(
    session: AsyncSession, context: FamilyMetadataContext
) -> None:
    """Refuse (409) a sign-out of a family whose data is being written, and keep every
    writer of its variants out until the sign-out's transaction ends.

    A package import writes a family over minutes: its pedigree and samples, then dataset
    after dataset, committing as it goes, and on a failure it restores or flags the
    family. It holds the family's variant-write locks from its first dataset to its end,
    and its job reads ``running`` from before its first write to its end. A snapshot read
    in between would freeze a half-imported family, with no import-incomplete flag yet, as
    a complete signed record. So a sign-out is refused while the family has an import job
    queued or running, or while any writer holds the family's variant-write locks; shares
    those locks for the rest of its transaction, so no write of the family's variants
    starts while the snapshot is read; and checks the import jobs once more after the
    snapshot (:func:`_refuse_if_import_started`). Nothing waits: a sign-out refused here
    can be retried once the write has finished.
    """
    await _refuse_if_import_started(session, context)
    if not await try_share_family_variant_writes(session, context.family_uuid):
        raise HTTPException(
            status_code=409,
            detail={
                "gate": "variant_writes_in_progress",
                "message": (
                    "This family's variants are being written (by an import, an upload or a "
                    "deletion), so the report would be signed out from data that is "
                    "changing. Sign out once the write has finished."
                ),
            },
        )


async def _refuse_if_import_started(
    session: AsyncSession, context: FamilyMetadataContext
) -> None:
    """Refuse (409) while a package import of the family is queued or running.

    Run before the snapshot and again after it: an import whose job was claimed while the
    snapshot was read may already have rewritten the pedigree or samples it read (it
    writes those before it takes the variant-write locks). Its job reads ``running`` on
    the family before it writes anything (an import whose job cannot record that writes
    nothing), and each statement reads what is committed, so the check after the snapshot
    sees every import that wrote during it.
    """
    job = await active_import_job(session, context.family_id)
    if job is None:
        return
    state = "queued" if job["status"] == "queued" else "in progress"
    raise HTTPException(
        status_code=409,
        detail={
            "gate": "import_in_progress",
            "message": (
                f"An import of this family's data is {state} (import job {job['id']}), so "
                "the report would be signed out from data that is incomplete or changing. "
                "Sign out once the import has finished."
            ),
            "import_job": {"id": job["id"], "status": job["status"]},
        },
    )



async def family_signout_analyses(session: AsyncSession, family_uuid: str) -> list[str]:
    """The analyses a family holds, by their keys (``family_analyses``), sorted: each signed out
    on its own, such as the monogenic and the conventional NIPT of each pregnancy, or short-read
    and then long-read WGS of the same DNA."""
    return sorted(family_analyses(await _family_metadata(session, family_uuid)))


async def family_signout_scope(session: AsyncSession, family_uuid: str, asked: str | None) -> SignoutScope:
    """The scope of a sign-out of the family's analysis ``asked`` (``resolve_signout_analysis``):
    the data it freezes and checks, that analysis's own (``signout_scope``)."""
    metadata = await _family_metadata(session, family_uuid)
    analysis = resolve_signout_analysis(sorted(family_analyses(metadata)), asked)
    return signout_scope(metadata, analysis)


async def build_report_snapshot(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis_type: str | None = None,
    include_package_source_changes: bool = True,
) -> ReportSnapshotBody:
    """Assemble (but do not persist) the frozen report snapshot of one of the family's
    analyses (``analysis_type``, ``resolve_signout_analysis``; none for a family that holds
    none), as a sign-out of it freezes it: the record names its analysis. The sign-out and its
    drift check both read it within ``fresh_nipt_reads``: never from a kept NIPT list."""
    with fresh_nipt_reads():
        return await _report_snapshot(
            session,
            family_id=family_id,
            user=user,
            project_id=project_id,
            analysis_type=analysis_type,
            include_package_source_changes=include_package_source_changes,
        )


async def _report_snapshot(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis_type: str | None,
    include_package_source_changes: bool = True,
) -> ReportSnapshotBody:
    # One ClinVar release for the whole record: its manifest, drift check, NIPT analysis and
    # reference data each read the current release, and a load makes a newer one current only
    # once this transaction has ended (clinvar_releases).
    await hold_current_clinvar_release(session)
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    # The analysis's data, which its record freezes and its gates check (signout_scope): the
    # whole family, for a family of one analysis or none.
    scope = await family_signout_scope(session, context.family_uuid, analysis_type)
    analysis = scope.analysis
    # Its variants are read, and its reviews frozen and checked, as the analysis's: its own
    # callsets (analysis_scope.py) and its own reviews, else the shared ones (analysis_reviews);
    # every review of a family that holds no analysis.
    context.scope = analysis_scope(await _family_metadata(session, context.family_uuid), analysis)
    # The analysis's own annotation and pipeline versions, never another analysis's: a family
    # sequenced short-read and then long-read keeps each analysis's manifest apart.
    manifest = await analysis_annotation_manifest(session, context, analysis=analysis)
    # The kinds of finding whose calls are the analysis's (the repeat calls, the Paraphase
    # results), by the sources they are stored under: the record of an analysis that holds none
    # of them holds those sections, and their reviews, empty.
    finding_kinds = await finding_kinds_held(session, context, scope)
    # Every review the record freezes is read here, once, before the drift gate is evaluated
    # (signout_reviews): the drift gate checks, and every section freezes, the same rows.
    reviews = await read_signout_reviews(session, context, finding_kinds)
    drift = await classification_drift(
        session, context, small_reviews=reviews.small, structural_reviews=reviews.structural
    )
    # A monogenic NIPT family's analysis, over its whole callset, is computed once: the
    # Sample QC's NIPT checks and the record's NIPT section below read the same values.
    shared_nipt = SharedNiptAnalysis()
    qc_report = await get_family_sample_integrity_qc(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        shared_nipt=shared_nipt,
        # The QC of the analysis signed out, on genotypes of its own callset.
        signout_scope=scope,
        analysis=None if scope.whole else analysis,
    )
    reported = reported_variants(reviews.small)
    reported_structural = reported_structural_variants(reviews.structural)
    sequencing_qc = await _canonical_sequencing_qc(session, context, scope)
    import_incomplete = await _import_incomplete_state(session, context.family_uuid, scope)
    import_unfinished = await _import_unfinished_state(session, context.family_uuid, scope)
    package_source_changes = (
        await package_source_changes_of(session, context.family_uuid, scope)
        if include_package_source_changes
        else []
    )
    # A reported classification with no frozen evidence snapshot cannot be drift-verified
    # (evaluate_classification_drift only checks reviews that HAVE a snapshot), so it would
    # otherwise clear the sign-out drift gate unchallenged. Surface each as a "no_snapshot"
    # drift entry so the gate requires acknowledgement.
    unsnapshotted = [
        SnapshotClassificationDrift(
            variant_id=entry.variant_id,
            acmg_class=entry.acmg_class,
            classified_by=entry.classified_by,
            classified_at=entry.classified_at,
            status="no_snapshot",
            annotation_version_from=None,
            annotation_version_to=None,
            clinvar_coga_from=None,
            clinvar_coga_to=None,
            changed=[],
            evidence_from=None,
            evidence_to=None,
        )
        for entry in reported
        if entry.evidence_snapshot is None
    ]
    # Sorted by the unique, stable variant_id so the hashed snapshot (content_hash) is
    # reproducible for identical content — json.dumps(sort_keys) canonicalizes dict keys but
    # never list-element order. Includes reported classifications with no snapshot
    # ("no_snapshot"), which can't be drift-verified and so must gate. Scoped to the
    # sign-out/hash path only — the live drift endpoint keeps its most-recent-first display
    # order.
    drifted = sorted(
        [*(SnapshotClassificationDrift.model_validate(entry) for entry in drift["drifted"]), *unsnapshotted],
        key=lambda item: item.variant_id,
    )
    # The same for the reported structural variants and CNVs: their classification's
    # frozen evidence against the SV as it is now, and a reported one whose evidence was
    # never frozen (no CNV scoring saved) as "no_snapshot".
    structural = drift["structural"]
    structural_unsnapshotted = [
        SnapshotStructuralClassificationDrift(
            variant_id=entry.variant_id,
            classification=entry.classification,
            cnv_class=entry.cnv_class,
            classified_by=entry.classified_by,
            classified_at=entry.classified_at,
            status="no_snapshot",
            changed=[],
            evidence_from=None,
            evidence_to=None,
        )
        for entry in reported_structural
        if entry.evidence_snapshot is None
    ]
    structural_drifted = sorted(
        [
            *(SnapshotStructuralClassificationDrift.model_validate(entry) for entry in structural["drifted"]),
            *structural_unsnapshotted,
        ],
        key=lambda item: item.variant_id,
    )
    # What the analysis looked at: the members it read, each reported variant's description,
    # the gene-panel versions its searches applied, the reference-data releases, the family's
    # repeat expansions and Paraphase results, what each coverage track holds, a PGT family's
    # embryo calls and a monogenic NIPT family's NIPT results (signed_record_sections, one key
    # each).
    sections = await build_record_sections(
        session,
        context=context,
        reported_ids=[entry.variant_id for entry in reported],
        structural_ids=[entry.variant_id for entry in reported_structural],
        shared_nipt=shared_nipt,
        scope=scope,
        finding_kinds=finding_kinds,
    )
    # The reviews of the repeat loci and Paraphase regions that carry a classification or the
    # Report tag, with whether the calls each froze are still the family's, and those whose calls
    # changed, which the drift gate counts (finding_review_pg, from the reviews read above and
    # the repeat and Paraphase sections just built).
    finding_reviews = finding_reviews_for_record(reviews.findings, sections)
    # The record's one definition (schemas/signed_record.py), composed from what each writer
    # built: a key it does not name, or one it names that is missing, is refused here or by the
    # type checker, so nothing is frozen that the signed view cannot show. What is hashed and
    # stored is the model's JSON.
    return ReportSnapshotBody(
        record_format="coga-signed-record/1",
        # What the record is: the analytical sign-off, to which the EPD's report refers.
        record_statement=ANALYTICAL_SIGN_OFF_STATEMENT,
        family_id=context.family_id,
        family_purpose=await family_purpose(session, context.family_uuid),
        # The analysis it closes (None: a family that holds none, whose record covers it whole).
        analysis_type=analysis,
        request_id=await analysis_request(session, context.family_uuid, analysis),
        assembly=manifest["assembly"],
        modules=[SnapshotModule.model_validate(module) for module in manifest["modules"]],
        # Build identity of the software that produced this snapshot, frozen into the
        # content hash so a signed report is bound to the exact code that made it.
        # These are build-time constants (no per-call/runtime-varying value), so the
        # hash stays deterministic for identical clinical content.
        software=SnapshotSoftware(version=settings.app_version, git_sha=settings.git_sha),
        drift=SnapshotDrift(
            checked=drift["checked"] + len(unsnapshotted),
            # A ``noted`` entry is frozen with the others and not counted.
            drifted_count=sum(1 for entry in drifted if entry.status != NOTED),
            drifted=drifted,
        ),
        # The evidence drift of the structural-variant and CNV classifications, sorted and
        # gated like `drift`.
        structural_drift=SnapshotStructuralDrift(
            checked=structural["checked"] + len(structural_unsnapshotted),
            drifted_count=len(structural_drifted),
            drifted=structural_drifted,
        ),
        # Sample-integrity QC (sample/pedigree-swap detection) frozen into the content
        # hash so the signed record proves QC was run and exactly what it found. A pure
        # function of the deterministically-ordered input genotypes, so it hashes stably.
        sample_qc=_canonical_sample_qc(qc_report),
        # Sequencing QC and, crucially, the cut-offs it was judged against. These are
        # advisory — nothing is withheld from a report because of them — but the chip a
        # reviewer saw beside each sample said "warning" or nothing *relative to limits
        # that can be changed afterwards*. Without freezing them, a signed report cannot
        # say what its own QC display meant at the time.
        sequencing_qc=sequencing_qc,
        # Whether the family's data loaded completely: None, or what a partly failed
        # package import left out. A report on partly loaded data can lack whole datasets,
        # so the signed record says which were missing when it was signed.
        import_incomplete=import_incomplete,
        # The imports that began writing the family and stopped part-way ({}: none), with
        # the datasets each had not finished, which may be partly written or missing.
        import_unfinished=import_unfinished,
        # Each package folder the family's source files are served from (one per analysis it was
        # imported for), changed or gone since that analysis's data was imported whole ([]: each
        # as imported, or no delivery's): the files added, removed and changed, or that the
        # source files are no longer available, or, once a superuser confirmed a gone folder as
        # archived, when, by whom and why; each naming its analysis.
        package_source_changes=package_source_changes,
        reported_variants=reported,
        reported_structural_variants=reported_structural,
        members=sections.members,
        clinical_question=sections.clinical_question,
        variant_descriptions=sections.variant_descriptions,
        gene_panels=sections.gene_panels,
        reference_data=sections.reference_data,
        repeat_expansions=sections.repeat_expansions,
        paraphase=sections.paraphase,
        mitochondrial=sections.mitochondrial,
        coverage_tracks=sections.coverage_tracks,
        gene_coverage=sections.gene_coverage,
        package_intake=sections.package_intake,
        pgt_analysis=sections.pgt_analysis,
        nipt=sections.nipt,
        cnipt=sections.cnipt,
        repeat_expansion_reviews=finding_reviews.repeat_expansion_reviews,
        paraphase_reviews=finding_reviews.paraphase_reviews,
        finding_review_drift=finding_reviews.finding_review_drift,
        # The findings whose review is not finished, which their gate lists (unfinished_reviews).
        unreviewed_findings=unfinished_reviews(reviews, sections),
    )


async def read_signable_report(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis_type: str | None,
) -> ReportSnapshotBody:
    """The report of an analysis as a sign-out would freeze it now, for the sign-out and for its
    submission (``signout_submissions``). Refuses (409) an assembly out of scope and a family being
    written, which no acknowledgement lets through. Holds the family as it was read until the
    transaction ends."""
    # Off-scope gate (TF-06 H12), first and not overridable: a report on an assembly the
    # device is not validated on must not become a signed clinical record. The
    # structured detail keeps the report page from offering the drift override for it.
    assembly_name = context.assembly_name
    if not is_validated_assembly(assembly_name):
        raise HTTPException(
            status_code=409,
            detail={
                "gate": "assembly_scope",
                "message": off_scope_message(assembly_name),
                "assembly": assembly_name,
                "validated_assemblies": validated_assemblies(),
            },
        )
    # Nothing of the family is being written, and no write of its variants starts before
    # this transaction ends (TF-06 H16). Not acknowledgeable: the data is not yet what it
    # will be. Before the snapshot, so a refused sign-out costs nothing, and before the
    # sign-out chain and pedigree locks below, as every variant-write lock comes first.
    await _refuse_while_family_is_written(session, context)
    # Lock the sign-out chain and hold the pedigree chain shared BEFORE building the
    # snapshot, so neither a concurrent sign-out nor a concurrent pedigree edit can change
    # the family between snapshot assembly and the signed insert. Global lock order:
    # family-variant-writes -> rs:<family_id> -> fsv:<family_id> -> clinvar-current-release
    # -> report-code -> cae:<family_id>.
    # Partition the chain on the IMMUTABLE family_identifier (not the mutable family_id,
    # which an ON DELETE SET NULL cascade nulls), so a deleted family's signed history
    # stays verifiable. One family ID can name several family rows over time (a family
    # deleted and made again under its ID): the lock, the chain and the version numbers
    # (_next_version) are the family ID's, so the version order is the chain's order.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"rs:{context.family_id}"},
    )
    await session.execute(
        text("SELECT pg_advisory_xact_lock_shared(hashtext(:k))"),
        {"k": f"fsv:{context.family_id}"},
    )
    body = await build_report_snapshot(
        session, family_id=family_id, user=user, project_id=project_id, analysis_type=analysis_type
    )
    # An import claimed while the snapshot was read may have written part of what it read.
    await _refuse_if_import_started(session, context)
    return body


async def sign_out_report(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    amendment: ReportAmendment | None = None,
    acknowledge_drift: bool = False,
    drift_acknowledgement_reason: str | None = None,
    drift_concerns_fingerprint: str | None = None,
    acknowledge_qc: bool = False,
    qc_acknowledgement_reason: str | None = None,
    qc_concerns_fingerprint: str | None = None,
    acknowledge_import_incomplete: bool = False,
    import_incomplete_acknowledgement_reason: str | None = None,
    import_incomplete_concerns_fingerprint: str | None = None,
    acknowledge_package_source_change: bool = False,
    package_source_change_acknowledgement_reason: str | None = None,
    package_source_change_concerns_fingerprint: str | None = None,
    acknowledge_unreviewed_findings: bool = False,
    unreviewed_findings_acknowledgement_reason: str | None = None,
    unreviewed_findings_concerns_fingerprint: str | None = None,
    indications_confirmation_fingerprint: str | None = None,
    project_id: str | None = None,
    analysis_type: str | None = None,
) -> dict[str, Any]:
    """Sign one of the family's analyses out (``analysis_type``; ``resolve_signout_analysis``):
    freeze, hash and append its report snapshot, past its gates.

    Each gate the signer may acknowledge (evidence drift, Sample QC, an incomplete import, a
    package folder that changed or went after its import, a finding whose review is not finished)
    is acknowledged with a reason and the fingerprint of the concerns its refusal listed
    (``*_concerns_fingerprint``, :func:`concerns_fingerprint`): the acknowledgement covers
    those concerns, and a sign-out whose concerns are no longer those is refused with them as
    they are now. A gate without concerns needs no acknowledgement.

    A record that holds the PGT embryo calls is first refused while an indication is incomplete,
    and signed only once the signer confirmed its indications as they are
    (``indications_confirmation_fingerprint``, ``signout_indications``). An analysis with a signed
    version is signed again only with the ``amendment`` that says why (``signout_amendment``).
    """
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    # Signing out is a supervisor's, a superuser's or an admin's (TF-06 H15). After the
    # family's checkpoint, so a family the user may not see still answers 404 and a viewer or
    # a reader is told they only read; before every gate, so an analyst is not sent through
    # acknowledgements they cannot use.
    require_sign_out_authority(user)
    body = await read_signable_report(
        session, context, family_id=family_id, user=user, project_id=project_id, analysis_type=analysis_type
    )
    # What the PGT embryo calls were made for: refused while an indication is incomplete, and
    # confirmed by the signer as exactly the request's, before any gate the signer acknowledges.
    indications_confirmation = confirm_pgt_indications(body.pgt_analysis, indications_confirmation_fingerprint)

    # Evaluate all five acknowledgable sign-out gates in canonical order: evidence drift,
    # sample-integrity QC, incomplete import, post-import package folder changes, and unreviewed
    # repeat/Paraphase findings.
    gate_ctx = build_signout_gate_context(
        body,
        acknowledge_drift=acknowledge_drift,
        drift_acknowledgement_reason=drift_acknowledgement_reason,
        drift_concerns_fingerprint=drift_concerns_fingerprint,
        acknowledge_qc=acknowledge_qc,
        qc_acknowledgement_reason=qc_acknowledgement_reason,
        qc_concerns_fingerprint=qc_concerns_fingerprint,
        acknowledge_import_incomplete=acknowledge_import_incomplete,
        import_incomplete_acknowledgement_reason=import_incomplete_acknowledgement_reason,
        import_incomplete_concerns_fingerprint=import_incomplete_concerns_fingerprint,
        acknowledge_package_source_change=acknowledge_package_source_change,
        package_source_change_acknowledgement_reason=package_source_change_acknowledgement_reason,
        package_source_change_concerns_fingerprint=package_source_change_concerns_fingerprint,
        acknowledge_unreviewed_findings=acknowledge_unreviewed_findings,
        unreviewed_findings_acknowledgement_reason=unreviewed_findings_acknowledgement_reason,
        unreviewed_findings_concerns_fingerprint=unreviewed_findings_concerns_fingerprint,
    )
    gate_outcomes = evaluate_signout_gates(gate_ctx.gate_inputs)
    # Last, once nothing else holds the sign-out: why an analysis signed out before is signed again.
    amends = await confirm_amendment(session, context.family_uuid, body.analysis_type, amendment)
    drift_outcome = gate_outcomes[DRIFT_GATE]
    qc_outcome = gate_outcomes[QC_GATE]
    import_outcome = gate_outcomes[IMPORT_GATE]
    package_source_outcome = gate_outcomes[PACKAGE_SOURCE_GATE]
    unreviewed_outcome = gate_outcomes[UNREVIEWED_GATE]
    import_acknowledged = import_outcome.acknowledged
    package_source_acknowledged = package_source_outcome.acknowledged
    unreviewed_acknowledged = unreviewed_outcome.acknowledged
    drifted_count = gate_ctx.drifted_count
    structural_drifted_count = gate_ctx.structural_drifted_count
    finding_drifted_count = gate_ctx.finding_drifted_count
    qc_status = gate_ctx.qc_status
    qc_failed = gate_ctx.qc_failed
    qc_unverifiable = gate_ctx.qc_unverifiable
    nipt_failed = gate_ctx.nipt_failed
    cnipt_concerns = gate_ctx.cnipt_concerns
    qc_warnings = gate_ctx.qc_warnings
    import_incomplete = body.import_incomplete
    package_source_archived = gate_ctx.package_source_archived

    prev_hash = (
        await session.execute(_SIGNOUT_CHAIN_HEAD, {"fident": context.family_id})
    ).scalar_one_or_none()

    now = datetime.now(timezone.utc)
    version = await _next_version(session, context.family_id, context.family_uuid)
    actor = audit_actor(user)

    def _snapshot_at(moment: datetime) -> ReportSnapshot:
        # The body as built, with its version, signer and each gate's acknowledgement.
        return ReportSnapshot(
            **dict(body),
            version=version,
            generated_at=moment.isoformat(),
            signed_out_by=actor,
            amendment=amends,
            acknowledged_drift=drift_outcome.acknowledged,
            drift_acknowledgement_reason=drift_outcome.reason,
            acknowledged_qc=qc_outcome.acknowledged,
            qc_acknowledgement_reason=qc_outcome.reason,
            acknowledged_import_incomplete=import_outcome.acknowledged,
            import_incomplete_acknowledgement_reason=import_outcome.reason,
            acknowledged_package_source_change=package_source_outcome.acknowledged,
            package_source_change_acknowledgement_reason=package_source_outcome.reason,
            acknowledged_unreviewed_findings=unreviewed_outcome.acknowledged,
            unreviewed_findings_acknowledgement_reason=unreviewed_outcome.reason,
            indications_confirmed=indications_confirmation is not None,
        )

    # The report code is made from the family, the version and the content hash
    # (report_code.py), and must name this record alone. Every sign-out takes this lock
    # from here to its commit, so two cannot take one code; one whose code another record
    # has is signed a microsecond later, which changes its content hash and so its code.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _REPORT_CODE_LOCK}
    )
    for _attempt in range(_REPORT_CODE_ATTEMPTS):
        snapshot = _snapshot_at(now).model_dump(mode="json")
        content_hash = canonical_hash(snapshot)
        code = report_code(context.family_id, version, content_hash)
        if code is not None and not await _report_code_taken(session, code):
            break
        now += _REPORT_CODE_RESTAMP
    else:  # pragma: no cover - eight codes in a row taken: astronomically unlikely
        raise HTTPException(
            status_code=503,
            detail="No unique report code could be made for this sign-out. Sign out again.",
        )
    row_hash = chain_row_hash(
        prev_hash,
        _signout_chain_payload(
            {
                "version": version,
                "content_hash": content_hash,
                "signed_out_at": now,
                "signed_out_by": actor,
                "family_identifier": context.family_id,
            }
        ),
    )

    await session.execute(
        text(
            """
            INSERT INTO report_signouts
                (family_id, family_identifier, version, signed_out_by, signed_out_by_id,
                 signed_out_at, content_hash, snapshot, row_hash, prev_hash)
            VALUES
                (CAST(:family_id AS uuid), :family_identifier, :version, :signed_out_by,
                 CAST(:signed_out_by_id AS uuid), :signed_out_at, :content_hash,
                 CAST(:snapshot AS jsonb), :row_hash, :prev_hash)
            """
        ),
        {
            "family_id": context.family_uuid,
            "family_identifier": context.family_id,
            "version": version,
            "signed_out_by": actor,
            "signed_out_by_id": getattr(user, "id", None),
            "signed_out_at": now,
            "content_hash": content_hash,
            "snapshot": json.dumps(snapshot, default=str),
            "row_hash": row_hash,
            "prev_hash": prev_hash,
        },
    )
    await close_submission(session, context.family_uuid, body.analysis_type)
    gaps = snapshot_gaps(body)
    # The analysis the record closes, named on the trail as the record names it (none: a family
    # that holds no analysis, signed out whole).
    signed_analysis = body.analysis_type
    analysis_words = (
        f" of the {analysis_label(signed_analysis) or signed_analysis}" if signed_analysis else ""
    )
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=None,
        actor=actor,
        actor_id=getattr(user, "id", None),
        action="sign_out",
        summary=(
            f"Report{analysis_words} signed out (v{version}, report code {code})"
            f"{f', amending v{amends.version} ({amends.category})' if amends else ''} — "
            f"{len(body.reported_variants)} "
            f"reported variant(s), "
            f"{len(body.reported_structural_variants)} reported structural "
            f"variant(s){', drift acknowledged' if snapshot['acknowledged_drift'] else ''}"
            f"{', QC override acknowledged' if snapshot['acknowledged_qc'] else ''}"
            f"{', incomplete import acknowledged' if import_acknowledged else ''}"
            f"{', changed package folder acknowledged' if package_source_acknowledged else ''}"
            f"{', package source files archived' if package_source_archived else ''}"
            f"{', unfinished reviews acknowledged' if unreviewed_acknowledged else ''}"
            f"{', PGT indications confirmed' if indications_confirmation else ''}"
            f"{f', {len(gaps)} part(s) not captured' if gaps else ''}"
        ),
        after={
            "version": version,
            # The analysis the record closes (snapshot.analysis_type).
            "analysis_type": signed_analysis,
            "content_hash": content_hash,
            # The code the EPD report quotes for this record (report_code.py).
            "report_code": code,
            # The version of the analysis it amends, and why (None: the analysis's first).
            "amendment": snapshot["amendment"],
            "software_version": body.software.version,
            "git_sha": body.software.git_sha,
            "reported_count": len(body.reported_variants),
            "reported_structural_count": len(body.reported_structural_variants),
            # The repeat and Paraphase reviews the record marks reported.
            "reported_finding_count": sum(
                1 for review in (*body.repeat_expansion_reviews, *body.paraphase_reviews) if review.reported
            ),
            # Every classification the drift gate counted, and how many are SVs or CNVs.
            "drifted_count": drifted_count,
            "structural_drifted_count": structural_drifted_count,
            "finding_drifted_count": finding_drifted_count,
            "drift_acknowledgement_reason": snapshot["drift_acknowledgement_reason"],
            "qc_status": qc_status,
            "acknowledged_qc": snapshot["acknowledged_qc"],
            "qc_acknowledgement_reason": snapshot["qc_acknowledgement_reason"],
            # Each group of concerns the Sample-QC refusal listed, as its dialog showed them
            # and the QC acknowledgement covered them: the checks that failed, those that
            # could not run, the NIPT quality checks that failed, the conventional NIPT's
            # concerns, and the warnings.
            "qc_failed": qc_failed,
            "qc_unverifiable": qc_unverifiable,
            "nipt_failed_checks": nipt_failed,
            "cnipt_concerns": cnipt_concerns,
            "qc_warnings": qc_warnings,
            # What the family's import left out when it was signed (None: nothing), the
            # imports that stopped part-way ({}: none), and the override of that gate.
            "import_incomplete": snapshot["import_incomplete"],
            "import_unfinished": snapshot["import_unfinished"],
            "acknowledged_import_incomplete": import_acknowledged,
            "import_incomplete_acknowledgement_reason": snapshot[
                "import_incomplete_acknowledgement_reason"
            ],
            # The change after its import of each package folder the family's data came from
            # ([]: each as imported), and the override of that gate.
            "package_source_changes": snapshot["package_source_changes"],
            "acknowledged_package_source_change": package_source_acknowledged,
            "package_source_change_acknowledgement_reason": snapshot[
                "package_source_change_acknowledgement_reason"
            ],
            # The findings whose review is not finished, as the gate listed them, and its override.
            "unreviewed_findings": snapshot["unreviewed_findings"],
            "acknowledged_unreviewed_findings": unreviewed_acknowledged,
            "unreviewed_findings_acknowledgement_reason": snapshot[
                "unreviewed_findings_acknowledgement_reason"
            ],
            # The fingerprint of the concerns each acknowledgement covered, which its dialog
            # showed: the concerns the record froze, which the sign-out checked
            # against it (None: that gate held nothing to acknowledge).
            "drift_concerns_fingerprint": drift_outcome.fingerprint,
            "qc_concerns_fingerprint": qc_outcome.fingerprint,
            "import_incomplete_concerns_fingerprint": import_outcome.fingerprint,
            "package_source_change_concerns_fingerprint": package_source_outcome.fingerprint,
            "unreviewed_findings_concerns_fingerprint": unreviewed_outcome.fingerprint,
            # The fingerprint of the PGT indications the signer confirmed as the request's, as
            # the confirmation listed them (None: the record holds no PGT embryo calls).
            "indications_confirmation_fingerprint": indications_confirmation,
            # What the signed record could not capture (a failed lookup), so the trail
            # says the record is incomplete rather than leaving it to be noticed.
            "not_captured": gaps,
        },
    )
    await session.commit()
    return {
        "version": version,
        "signed_out_by": actor,
        "signed_out_at": now,
        "content_hash": content_hash,
        "report_code": code,
        "amendment": snapshot["amendment"],
        # Surface the frozen identity at top level so the POST response matches the
        # GET list/detail contract (which extracts it from the JSONB snapshot).
        "software_version": body.software.version,
        "git_sha": body.software.git_sha,
        "analysis_type": body.analysis_type,
        "qc_status": qc_status,
        "qc_acknowledged": snapshot["acknowledged_qc"],
        "qc_acknowledgement_reason": snapshot["qc_acknowledgement_reason"],
        "drift_acknowledged": snapshot["acknowledged_drift"],
        "drift_acknowledgement_reason": snapshot["drift_acknowledgement_reason"],
        "import_incomplete_failed_datasets": (
            import_incomplete.failed_datasets if import_incomplete is not None else None
        ),
        "import_incomplete_job_id": import_incomplete.job_id if import_incomplete is not None else None,
        "import_incomplete_acknowledged": import_acknowledged,
        "import_incomplete_acknowledgement_reason": snapshot[
            "import_incomplete_acknowledgement_reason"
        ],
        "unreviewed_findings_acknowledged": unreviewed_acknowledged,
        "unreviewed_findings_acknowledgement_reason": snapshot[
            "unreviewed_findings_acknowledgement_reason"
        ],
        "snapshot": snapshot,
        "verified": True,
        # As a detail read returns it: what the new record could not capture.
        "not_captured": gaps,
    }

