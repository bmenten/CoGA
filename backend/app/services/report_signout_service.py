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
after its import (``package_changed_after_import``), unless a superuser confirmed the folder as
archived or refused its state as a delivery; each gate is acknowledged separately, with
a reason that is frozen into the snapshot and recorded in the audit event. An
acknowledgement covers the concerns its dialog showed, no more: it carries the fingerprint
of the concerns the gate's refusal listed (:func:`concerns_fingerprint`), and a sign-out
whose concerns are no longer those is refused with them as they are now.

A family whose data is being written is not signed out at all: not while a package import
of it is queued or runs, nor while another write of its variants holds their lock, and no
such write can start while the snapshot is read (``signout_import_state``).

A record that holds the PGT embryo calls is not signed out while a relative of unknown degree is
not read yet or one of the family's indications is incomplete, and is signed only once the signer
confirmed the indications as exactly the request's (``signout_indications``). Every analysis but a
PGT and a conventional NIPT is signed with the analytical outcome the signer chose
(``signout_outcome``), and an analysis signed out before again only with the reason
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
    SnapshotModule,
    SnapshotSoftware,
)
from ..schemas.traceability import ReportAmendment, ReportOutcome
from .analysis_request import analysis_request
from .analysis_scope import analysis_scope
from .annotation_manifest_service import (
    analysis_annotation_manifest,
)
from .assembly_scope import is_validated_assembly, off_scope_message, validated_assemblies
from .classification_drift_service import classification_drift
from .clinical_audit_service import audit_actor, record_clinical_event
from .clinvar_releases import hold_current_clinvar_release
from .family_analysis_types import family_analyses
from .family_metadata_context import (
    FamilyMetadataContext,
    build_family_metadata_context,
    fetch_family_metadata as _family_metadata,
)
from .finding_review_pg import finding_reviews_for_record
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
from .family_purpose import family_purpose
from .report_code import report_code
from .signed_record_findings import finding_kinds_held
from .signed_record_sections import build_record_sections
from .signed_record_unreported import is_carrier_screen
from .signout_amendment import confirm_amendment
from .signout_audit_event import sign_out_event
from .signout_indications import confirm_pgt_indications, refuse_unread_relatives
from .signout_outcome import confirm_outcome
from .sample_integrity_service import get_family_sample_integrity_qc
from .signout_gate_messages import (
    _canonical_sample_qc,
    _signout_chain_payload,
    build_signout_gate_context,
    snapshot_gaps,
)
from .signout_import_state import (
    import_incomplete_state,
    import_unfinished_state,
    package_source_changes_of,
    refuse_if_import_started,
    refuse_while_family_is_written,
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
from .signout_reviews import (
    frozen_drift,
    frozen_structural_drift,
    pathogenic_reviews,
    read_signout_reviews,
    reported_structural_variants,
    reported_variants,
)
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
    "get_report_signout",
    "list_report_signouts",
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
    # The record is the same for every reader: it reads no review of another family or analysis,
    # which one reader may open and another not.
    context.user_project_ids = frozenset()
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
    import_incomplete = await import_incomplete_state(session, context.family_uuid, scope)
    import_unfinished = await import_unfinished_state(session, context.family_uuid, scope)
    package_source_changes = (
        await package_source_changes_of(session, context.family_uuid, scope)
        if include_package_source_changes
        else []
    )
    # What the analysis looked at: the members it read, each reported variant's description, which
    # of them are each other's second hit, the class 4 and 5 variants that are not reported, the
    # searches marked for it, the panels requested for it, the ClinVar pathogenic variants a rare-disease analysis holds, the
    # gene-panel versions its searches applied, the reference-data releases, the family's repeat
    # expansions and Paraphase results, what each coverage track holds, what a carrier screen's couple
    # carries together, a PGT family's embryo calls and a monogenic NIPT family's NIPT results
    # (signed_record_sections, one key each).
    sections = await build_record_sections(
        session,
        context=context,
        qc_report=qc_report,
        reported_ids=[entry.variant_id for entry in reported],
        structural_ids=[entry.variant_id for entry in reported_structural],
        pathogenic_small=pathogenic_reviews(reviews.small),
        pathogenic_structural=pathogenic_reviews(reviews.structural),
        small_reviews=reviews.small,
        structural_reviews=reviews.structural,
        carrier_screen=is_carrier_screen(analysis, qc_report.application),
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
        # The evidence drift of the reported small variants, and of the structural-variant and CNV
        # classifications, each sorted and gated.
        drift=frozen_drift(drift, reported),
        structural_drift=frozen_structural_drift(drift["structural"], reported_structural),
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
        second_hits=sections.second_hits,
        unreported_pathogenic=sections.unreported_pathogenic,
        marked_searches=sections.marked_searches,
        requested_panels=sections.requested_panels,
        known_pathogenic=sections.known_pathogenic,
        gene_panels=sections.gene_panels,
        reference_data=sections.reference_data,
        repeat_expansions=sections.repeat_expansions,
        paraphase=sections.paraphase,
        mitochondrial=sections.mitochondrial,
        homozygosity=sections.homozygosity,
        coverage_tracks=sections.coverage_tracks,
        gene_coverage=sections.gene_coverage,
        package_intake=sections.package_intake,
        carrier_couple=sections.carrier_couple,
        pregnancy=sections.pregnancy,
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
    submission (``signout_submissions``). Refuses (409) an assembly out of scope, a family being
    written and a PGT family with a relative that is not read yet, which no acknowledgement lets
    through. Holds the family as it was read until the transaction ends."""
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
    await refuse_while_family_is_written(session, context)
    # Lock the sign-out chain and hold the pedigree chain shared BEFORE building the
    # snapshot, so neither a concurrent sign-out nor a concurrent pedigree edit can change
    # the family between snapshot assembly and the signed insert. Global lock order
    # (family_lock_order): family-variant-writes -> rs:<family_id> -> fsv:<family_id> ->
    # clinvar-current-release -> sv_gene_index:<family_uuid> -> report-code -> the families row,
    # shared -> cae:<family_id>.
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
    await refuse_if_import_started(session, context)
    refuse_unread_relatives(body.pgt_analysis, family_id=family_id, user=user, project_id=project_id)
    return body


async def sign_out_report(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    outcome: ReportOutcome | None = None,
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
    and signed only once the signer confirmed its indications as they are, with the analyst's conclusions
    listed below them (``indications_confirmation_fingerprint``, ``signout_indications``). Every analysis but a PGT and
    a conventional NIPT is signed with its ``outcome`` (``signout_outcome``), and one with a signed
    version again only with the ``amendment`` that says why (``signout_amendment``).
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
    # sample-integrity QC, incomplete import, post-import package folder changes, and findings whose
    # review is not finished.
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
    # Once no gate holds the sign-out: what the signer concludes of the report as it is now, and why
    # an analysis signed out before is signed again.
    concluded = confirm_outcome(body, outcome)
    amends = await confirm_amendment(session, context.family_uuid, body.analysis_type, amendment)
    drift_outcome = gate_outcomes[DRIFT_GATE]
    qc_outcome = gate_outcomes[QC_GATE]
    import_outcome = gate_outcomes[IMPORT_GATE]
    package_source_outcome = gate_outcomes[PACKAGE_SOURCE_GATE]
    unreviewed_outcome = gate_outcomes[UNREVIEWED_GATE]
    import_incomplete = body.import_incomplete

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
            outcome=concluded,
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
    summary, after = sign_out_event(
        body,
        snapshot,
        content_hash=content_hash,
        report_code=code,
        gates=gate_ctx,
        outcomes=gate_outcomes,
        indications_confirmation=indications_confirmation,
        gaps=gaps,
    )
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=None,
        actor=actor,
        actor_id=getattr(user, "id", None),
        action="sign_out",
        summary=summary,
        after=after,
    )
    await session.commit()
    return {
        "version": version,
        "signed_out_by": actor,
        "signed_out_at": now,
        "content_hash": content_hash,
        "report_code": code,
        "outcome": snapshot["outcome"],
        "amendment": snapshot["amendment"],
        # Surface the frozen identity at top level so the POST response matches the
        # GET list/detail contract (which extracts it from the JSONB snapshot).
        "software_version": body.software.version,
        "git_sha": body.software.git_sha,
        "analysis_type": body.analysis_type,
        "qc_status": gate_ctx.qc_status,
        "qc_acknowledged": snapshot["acknowledged_qc"],
        "qc_acknowledgement_reason": snapshot["qc_acknowledgement_reason"],
        "drift_acknowledged": snapshot["acknowledged_drift"],
        "drift_acknowledgement_reason": snapshot["drift_acknowledgement_reason"],
        "import_incomplete_failed_datasets": (
            import_incomplete.failed_datasets if import_incomplete is not None else None
        ),
        "import_incomplete_job_id": import_incomplete.job_id if import_incomplete is not None else None,
        "import_incomplete_acknowledged": snapshot["acknowledged_import_incomplete"],
        "import_incomplete_acknowledgement_reason": snapshot[
            "import_incomplete_acknowledgement_reason"
        ],
        "unreviewed_findings_acknowledged": snapshot["acknowledged_unreviewed_findings"],
        "unreviewed_findings_acknowledgement_reason": snapshot[
            "unreviewed_findings_acknowledgement_reason"
        ],
        "snapshot": snapshot,
        "verified": True,
        # As a detail read returns it: what the new record could not capture.
        "not_captured": gaps,
    }

