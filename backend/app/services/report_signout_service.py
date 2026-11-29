"""Case sign-out — frozen, versioned, hashed report snapshot (clinical traceability,
Phase 3; see docs/clinical-traceability.md).

A sign-out is the analyst's analytical sign-off: it closes and freezes the analysis. The
medical sign-off of the patient report happens in the hospital's EPD, which refers to the
frozen record by its report code (``report_code``; owner decision of 2026-10-14).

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
"""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from ..core.config import settings
from ..schemas.reviews import AcmgClassificationPayload, CnvAcmgClassificationPayload
from ..schemas.signed_record import (
    ReportSnapshot,
    ReportSnapshotBody,
    SnapshotClassificationDrift,
    SnapshotCompoundHetPair,
    SnapshotDrift,
    SnapshotImportIncomplete,
    SnapshotModule,
    SnapshotPackageSourceChange,
    SnapshotQcProfile,
    SnapshotQcThreshold,
    SnapshotReportedStructuralVariant,
    SnapshotReportedVariant,
    SnapshotSampleQc,
    SnapshotSequencingQc,
    SnapshotSequencingQcAnalysis,
    SnapshotSequencingQcSample,
    SnapshotSmallVariantEvidence,
    SnapshotSoftware,
    SnapshotStructuralClassificationDrift,
    SnapshotStructuralDrift,
    SnapshotStructuralEvidenceSnapshot,
    SnapshotUnfinishedImport,
)
from .analysis_reviews import effective_reviews, scope_review_clause
from .analysis_scope import AnalysisScope, analysis_scope
from .review_pg_utils import review_class_label
from .annotation_manifest_service import (
    UNAVAILABLE_MODULE_VERSION,
    analysis_annotation_manifest,
)
from .assembly_scope import is_validated_assembly, off_scope_message, validated_assemblies
from .classification_drift_service import NOTED, counted_drift, evaluate_classification_drift
from .clinical_audit_service import audit_actor, compound_het_pair_state, record_clinical_event
from .clinvar_releases import hold_current_clinvar_release
from .family_analysis_types import analysis_type_of, family_analyses
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .finding_review_pg import (
    FINDING_DRIFT_SECTION,
    PARAPHASE_REVIEWS_SECTION,
    REPEAT_REVIEWS_SECTION,
    UNREVIEWED_FINDINGS_SECTION,
    finding_reviews_for_record,
    unreviewed_finding_names,
)
from .family_package_registration import (
    MARK_ANALYSIS_KEY,
    analysis_import_flag,
    is_whole_family_entry,
    read_unfinished_entries,
    unfinished_entry_writer,
)
from .family_variant_write_lock import try_share_family_variant_writes
from .hash_chain import ChainVerification, canonical_hash, canonical_json, chain_row_hash, verify_chain
from .access_control import CurrentUser, RecordNotVisible, require_sign_out_authority
from .nipt import CONVENTIONAL_NIPT_ANALYSIS_TYPE
from .nipt_service import SharedNiptAnalysis
from .package_changed_after_import import (
    check_family_package_folders,
    family_package_source_changes,
    gates_a_sign_out,
    sign_out_source_changes,
)
from .family_package_records import analysis_data_words, analysis_label
from .report_code import (
    ReportCodeError,
    content_hash_prefix,
    parse_report_code,
    report_code,
)
from .signed_record_cnipt import cnipt_signout_concerns
from .signed_record_nipt import nipt_signout_concerns
from .signed_record_sections import (
    CNIPT_RESULTS,
    NIPT_RESULTS,
    RECORD_SECTIONS,
    build_record_sections,
    finding_kinds_held,
    record_section_gaps,
)
from .sample_integrity_qc import (
    MIN_MATERNAL_TRANSMISSION_SITES,
    MIN_MENDEL_SITES,
    paternity_unverifiable,
    MIN_RELATEDNESS_SITES,
    SAME_INDIVIDUAL_RELATION,
    SampleIntegrityReport,
)
from .sample_integrity_service import get_family_sample_integrity_qc
from .signout_scope import SignoutScope, signout_scope

logger = logging.getLogger(__name__)

_REPORT_TAG = "report"

# Sample-integrity QC statuses that BLOCK sign-out unless acknowledged with a reason.
# A hard "fail" is a DETECTED mismatch (a sample/pedigree swap — TF-06 H4, rated S5
# catastrophic). Separately, a swap can manifest as MISSING data (a sample absent from
# the callset, a whole-family genotype-load failure, too few cfDNA sites): that leaves
# the swap-relevant check unable to run, so it stays "warn"/"skip"/"pass" and never
# reaches "fail". _unverifiable_swap_checks() gates those too, so an unverifiable
# ASSERTED pedigree relationship cannot sign out silently. Both are acknowledge-with-
# reason (never a hard lockout); the reason is frozen into the content hash + audit.
_QC_BLOCKING_STATUSES = {"fail"}

# Pedigree-declared relationships (first-degree, and two samples of one person) whose swap
# check, when it cannot run, indicates missing data for an asserted edge (vs a
# non-asserted/"unrelated" pair).
_ASSERTED_RELATIONSHIPS = frozenset({"parent-child", "sibling", SAME_INDIVIDUAL_RELATION})

# The snapshot section holding the SV/CNV evidence drift.
STRUCTURAL_DRIFT_SECTION = "structural_drift"

# The sections of the reported variants, and the key, in each entry, of the class its review
# showed when it was signed (the owner's decision of 2026-11-10): the class the family
# page shows by the one rule (``review_pg_utils.review_class_label``: a bare class word in the
# text, else the most severe ACMG class tag, else the text), worked out here from the review as
# stored, never taken from the request. A small variant's entry freezes its classification text
# beside it (an SV's froze it already), so the record holds what the class was read from. The
# live report and the signed view show this class, "Not classified" when there is none, and the
# ACMG record's (or the CNV scoring's) class beside it as the score when that is another class.
REPORTED_VARIANTS_SECTION = "reported_variants"
REPORTED_STRUCTURAL_SECTION = "reported_structural_variants"
CLASS_SHOWN_KEY = "class_shown"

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

# The 404 a report code gets when no record has it, and when its record is outside the
# caller's projects: the two must read the same.
_UNKNOWN_REPORT_CODE = "No signed record has this report code."


def _canonical_hash(snapshot: dict[str, Any]) -> str:
    """SHA-256 over a canonical (sorted-key) JSON encoding — stable + tamper-evident."""
    return canonical_hash(snapshot)


def _as_snapshot(snapshot: Any) -> Any:
    """The JSONB snapshot decodes to a dict via the asyncpg codec; guard against a
    driver/serialisation change handing back the raw JSON string — which would make
    every on-read content re-verification a false 'tampered' alarm on a signed report."""
    if isinstance(snapshot, str):
        return json.loads(snapshot)
    return snapshot


def _signout_chain_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Immutable identity a report_signouts row's hash chain binds. Excludes the FK
    columns the SET-NULL carve-out may null (family_id/signed_out_by_id); content_hash
    already binds the snapshot, so the snapshot itself is not re-serialised here."""
    signed_out_at = row["signed_out_at"]
    return {
        "version": row["version"],
        "content_hash": row["content_hash"],
        "signed_out_at": (
            signed_out_at.isoformat()
            if hasattr(signed_out_at, "isoformat")
            else str(signed_out_at)
        ),
        "signed_out_by": row["signed_out_by"],
        "family_identifier": row.get("family_identifier"),
    }


def _canonical_sample_qc(report: SampleIntegrityReport) -> SnapshotSampleQc:
    """The Sample-integrity QC as the snapshot freezes it.

    The report is a pure function of the deterministically-ordered input genotypes
    (counts/rates/inferred labels — no timestamps, no RNG), so its fields content-hash
    reproducibly for identical clinical content.
    """
    return SnapshotSampleQc.model_validate(dataclasses.asdict(report))


# Each concern the Sample-QC gate lists, in its 409 and in the sign-out's audit event, names
# the sample, the pair or the child (with its parents) its check read: a check's
# message does not, and two samples without chrX calls read as the same sentence twice. The
# checks themselves are frozen into the snapshot's ``sample_qc`` as they are, each beside
# its sample fields, which the signed view labels them with.
def _join_ids(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else f"{', '.join(ids[:-1])} and {ids[-1]}"


def _sample_named(check: Mapping[str, Any]) -> str | None:
    sample = check.get("sample_id")
    return f"Sample {sample}" if sample else None


def _pair_named(check: Mapping[str, Any]) -> str | None:
    sample_a, sample_b = check.get("sample_a"), check.get("sample_b")
    return f"Samples {sample_a} and {sample_b}" if sample_a and sample_b else None


def _child_named(check: Mapping[str, Any]) -> str | None:
    child = check.get("child")
    if not child:
        return None
    parents = [str(parent) for parent in check.get("parents") or [] if parent]
    return f"Sample {child} (child of {_join_ids(parents)})" if parents else f"Sample {child}"


def _father_named(check: Mapping[str, Any]) -> str | None:
    father = check.get("father")
    return f"Sample {father} (father)" if father else None


def _nothing_named(check: Mapping[str, Any]) -> None:
    """Fetal sex and the category distribution are read from the cfDNA as a whole; their
    checks hold no sample to name."""
    return None


# A first word that stays capitalised after the name: a name, not a sentence's capital.
_KEEP_CAPITALISED = ("Mendelian",)


def _named(subject: str | None, message: str) -> str:
    """A concern as the gate lists it: the message after what it is about, its first word
    lower-cased unless that is an abbreviation or a name ("Sample X: no chrX genotypes
    available for sex inference."). With nothing to name, the message as it is."""
    if not subject:
        return message
    if (
        message[:1].isupper()
        and message[1:2].islower()
        and not message.startswith(_KEEP_CAPITALISED)
    ):
        message = message[0].lower() + message[1:]
    return f"{subject}: {message}"


# The Sample-QC checks in the order the Sample QC page lists them: where the snapshot's
# ``sample_qc`` holds them, what names each one's subject, and what a failed one is called
# when it holds no message of its own.
_QC_CHECK_LISTS = (
    ("sex_checks", _sample_named, "Sex check"),
    ("relatedness_checks", _pair_named, "Relatedness check"),
    ("mendelian_checks", _child_named, "Mendelian check"),
)
_QC_SINGLE_CHECKS = (
    ("paternity_check", _father_named, "NIPT paternity check"),
    ("fetal_sex_check", _nothing_named, "NIPT fetal-sex check"),
    ("category_qc_check", _nothing_named, "NIPT category-distribution check"),
)


def _qc_checks(
    qc: Mapping[str, Any],
) -> Iterator[tuple[Mapping[str, Any], Callable[[Mapping[str, Any]], str | None], str]]:
    """Each Sample-QC check, with what names its subject and what it is called."""
    for key, subject, kind in _QC_CHECK_LISTS:
        for check in qc.get(key) or []:
            yield check, subject, kind
    for key, subject, kind in _QC_SINGLE_CHECKS:
        check = qc.get(key)
        if check:
            yield check, subject, kind


def _qc_failure_summary(
    qc: dict[str, Any],
    nipt_failed: list[str] | None = None,
    cnipt_concerns: list[str] | None = None,
) -> dict[str, Any]:
    """Compact summary of the concerning QC checks, for the 409 acknowledge prompt, each
    naming its sample, pair or child; then the NIPT quality checks that failed and the
    conventional NIPT's concerns."""
    messages = [
        _named(subject(check), check["message"])
        for check, subject, _kind in _qc_checks(qc)
        if check.get("status") in ("warn", "fail") and check.get("message")
    ]
    messages.extend(nipt_failed or [])
    messages.extend(cnipt_concerns or [])
    return {
        "overall_status": qc.get("overall_status"),
        "application_label": qc.get("application_label"),
        "messages": messages,
    }


def _failed_qc_checks(qc: Mapping[str, Any]) -> list[str]:
    """The Sample-QC checks that failed (a detected mismatch), each named as the gate lists
    it. One without a message of its own is listed all the same, by what it is: no failure
    is left out of the list the sign-out dialog shows."""
    return [
        _named(subject(check), check.get("message") or f"{kind} failed.")
        for check, subject, kind in _qc_checks(qc)
        if check.get("status") == "fail"
    ]


def _warning_qc_checks(qc: Mapping[str, Any], unverifiable: list[str]) -> list[str]:
    """The Sample-QC checks that warn, each named as the gate lists it, but for those that
    are among the checks that could not run (``unverifiable``, named the same way): each
    concern is listed once, in its own group. A warning does not gate on its own."""
    could_not_run = set(unverifiable)
    warnings: list[str] = []
    for check, subject, _kind in _qc_checks(qc):
        if check.get("status") == "warn" and check.get("message"):
            named = _named(subject(check), check["message"])
            if named not in could_not_run:
                warnings.append(named)
    return warnings


def _nipt_failed_checks(snapshot: Mapping[str, Any]) -> list[str]:
    """The NIPT quality checks of a NIPT family's record that failed (no fetal-fraction
    estimate, too few expected fetal reads or a QC gate on the provisional bound, fetal-sex
    signals that disagree, male DNA given as the maternal plasma, no diagnostic gene panel),
    each as the gate lists it. A NIPT family is signed out with its NIPT results, and a check that
    failed gates the sign-out like a failed Sample QC check; [] for any other family."""
    return [
        _named(subject, message)
        for subject, message in nipt_signout_concerns(snapshot.get(NIPT_RESULTS.key))
    ]


def _cnipt_concerns(snapshot: Mapping[str, Any]) -> list[str]:
    """What of a conventional NIPT family's record gates the sign-out (signed_record_cnipt): a
    maternal plasma without a result, a result that rests on provisional bounds QA has not set,
    and a conventional NIPT's record that froze no result, each as the gate lists it. Signed out
    with its cNIPT results, the family is gated by them like a failed Sample QC check, under the
    same acknowledgement; [] for any other family."""
    of_cnipt = analysis_type_of(snapshot.get("analysis_type")) == CONVENTIONAL_NIPT_ANALYSIS_TYPE
    return [
        _named(subject, message)
        for subject, message in cnipt_signout_concerns(snapshot.get(CNIPT_RESULTS.key), of_cnipt=of_cnipt)
    ]


def _unverifiable_swap_checks(qc: dict[str, Any]) -> list[str]:
    """Asserted swap-relevant QC checks that COULD NOT RUN (too few informative sites).

    A genuine mismatch rolls up to "fail" (which already blocks). But a swap that
    manifests as MISSING data — a sample absent from the callset, a whole-family
    genotype-load failure, too few cfDNA sites — leaves the relevant check unable to
    run, so it stays "warn"/"skip"/"pass" and would otherwise sign out silently. Flag
    each ASSERTED (pedigree-declared) relationship whose swap check has too few
    informative sites to verify it. Scoped to asserted edges: non-asserted pairs and
    donor/unknown-parent edges never trigger.

    Each reason names the sample, the pair or the child it is about (:func:`_named`). The
    NIPT maternal lineage, read from the cfDNA category distribution, and a NIPT family
    none of whose cfDNA checks ran name no sample: neither holds one.
    """
    reasons: list[str] = []
    for check in qc.get("relatedness_checks") or []:
        if (
            check.get("expected_relationship") in _ASSERTED_RELATIONSHIPS
            and int(check.get("informative_sites") or 0) < MIN_RELATEDNESS_SITES
        ):
            reasons.append(
                _named(
                    _pair_named(check),
                    check.get("message")
                    or (
                        f"Relatedness (expected {check.get('expected_relationship')}) could "
                        "not be verified."
                    ),
                )
            )
    # Mendelian checks are only generated for asserted child+parent(s), so any with too
    # few informative sites is an unverifiable asserted trio — distinct from an elevated
    # but measurable error rate, which is a ran-and-concerning "warn" we leave alone.
    for check in qc.get("mendelian_checks") or []:
        if int(check.get("informative_sites") or 0) < MIN_MENDEL_SITES:
            reasons.append(
                _named(
                    _child_named(check),
                    check.get("message") or "Mendelian consistency could not be verified.",
                )
            )
    paternity = qc.get("paternity_check")
    if paternity and paternity_unverifiable(
        hom_alt_informative=int(paternity.get("hom_alt_transmitted") or 0)
        + int(paternity.get("hom_alt_not_transmitted") or 0),
        het_informative=int(paternity.get("het_transmitted") or 0)
        + int(paternity.get("het_not_transmitted") or 0),
    ):
        reasons.append(
            _named(
                _father_named(paternity),
                paternity.get("message")
                or "NIPT paternity could not be verified (too few paternal-informative sites).",
            )
        )
    # The NIPT category QC silently reports "pass" when the maternal-transmission block
    # is skipped for too few maternal-informative sites — i.e. a wrong/absent mother is
    # not caught. Treat that unverifiable maternal lineage as gating.
    category = qc.get("category_qc_check")
    if (
        category
        and int(category.get("maternal_informative") or 0) < MIN_MATERNAL_TRANSMISSION_SITES
    ):
        reasons.append(
            "NIPT maternal lineage could not be verified (too few maternal-informative "
            "sites) — possible wrong mother."
        )

    # Samples anchored by an asserted relatedness/Mendelian edge have their identity
    # covered there. Sex is the ONLY identity signal for a sample with no asserted edge
    # (the single/couple profiles, or an added relative), so a sex call that could not be
    # made for such a sample — the sample absent from its callset, or no usable chrX — is
    # an otherwise-ungated swap gap. (A sex MISmatch already rolls up to "fail".)
    anchored: set[str] = set()
    for check in qc.get("relatedness_checks") or []:
        if check.get("expected_relationship") in _ASSERTED_RELATIONSHIPS:
            anchored.add(check.get("sample_a"))
            anchored.add(check.get("sample_b"))
    for check in qc.get("mendelian_checks") or []:
        anchored.add(check.get("child"))
        anchored.update(check.get("parents") or [])
    for check in qc.get("sex_checks") or []:
        if check.get("inferred_sex") == "indeterminate" and check.get("sample_id") not in anchored:
            reasons.append(
                _named(
                    _sample_named(check),
                    check.get("message")
                    or (
                        "Sex/identity could not be verified, and no relatedness check "
                        "anchors this sample."
                    ),
                )
            )

    # NIPT integrity rests entirely on the cfDNA paternity + category-QC checks. If
    # NEITHER ran — the maternal/paternal trio could not be resolved, or the cfDNA
    # analysis failed — a prenatal report would otherwise sign out with no identity
    # evidence at all (the checks are None and nothing rolls up to "fail").
    if (
        qc.get("application") == "nipt"
        and qc.get("paternity_check") is None
        and qc.get("category_qc_check") is None
    ):
        reasons.append(
            "NIPT sample integrity could not be assessed — the trio could not be resolved "
            "or the cfDNA analysis did not run (no paternity or maternal-lineage check)."
        )
    return reasons


def _qc_gate_message(
    qc_status: str,
    hard_fail: bool,
    unverifiable: list[str],
    nipt_failed: list[str] | None = None,
    cnipt_concerns: list[str] | None = None,
) -> str:
    """The Sample-QC refusal's message: a sentence for each kind of concern the gate holds
    (a failed check, a check that could not run, a NIPT quality check that failed, a
    conventional NIPT's concern), so a failure never hides a check that could not run. The
    concerns themselves are in the refusal's own lists, which the sign-out dialog shows under
    the message, each group under its heading; the message does not repeat them."""
    parts: list[str] = []
    if hard_fail:
        parts.append(
            f"Sample-integrity QC status is '{qc_status}' (possible sample or pedigree swap "
            "— TF-06 H4)."
        )
    if unverifiable:
        parts.append(
            "A sample-integrity check that confirms the pedigree or a sample's identity could "
            "not run. A sample swap can present as missing data rather than a mismatch."
        )
    if nipt_failed:
        parts.append("A NIPT quality check failed.")
    if cnipt_concerns:
        parts.append(
            "A conventional NIPT has no result, or its result rests on provisional bounds."
        )
    parts.append(
        "Resolve each concern listed, or acknowledge them with a reason to sign out anyway."
    )
    return " ".join(parts)


def frozen_import_flag(raw: Any, scope: SignoutScope) -> SnapshotImportIncomplete | None:
    """The family's stored ``import_incomplete`` flag (``raw``) as a sign-out of ``scope``
    freezes it, or None when it holds nothing of that scope.

    A sign-out freezes the failures of its scope (``SignoutScope.holds_mark``,
    ``family_package_registration.analysis_import_flag``): of one of the family's analyses, the
    failures of that analysis and of no analysis -- each failure records the analysis of the
    import it failed in (an upload's none), as analyses share dataset types --; of the whole
    family, every failure. Its time, job and imported datasets are those of its latest failure,
    so another analysis's failure, or the striking of one, leaves it as it is, and a record
    signed out whole reads the same once the family holds another analysis.

    Frozen: when (``at``), the failed and the imported datasets (sorted, for a stable hash),
    the flag's job, the job of each failed dataset's latest failure (``failed_jobs``: None for
    one that failed outside an import job -- in a single-file upload, or an import run
    outside a job -- whose error the flag's own job does not hold) and the analyses its
    failures are of (``failed_analysis_types``). A dataset that failed for more than one scope
    (another callset, other samples) is named once; the flag keeps every scope
    (``failed_scopes``), which is not frozen. Raises ``ImportMarkShapeError`` for a flag in
    another shape (``family_package_registration.read_import_flag``)."""
    flag = analysis_import_flag(raw, scope.holds_mark)
    if flag is None:
        return None
    failed = sorted(set(flag["failed_datasets"]))
    return SnapshotImportIncomplete(
        at=flag["at"],
        failed_datasets=failed,
        imported_datasets=sorted(set(flag["imported_datasets"])),
        job_id=flag["job_id"],
        # None: it failed outside an import job.
        failed_jobs={name: flag["failed_jobs"][name] for name in failed},
        failed_analysis_types={name: list(flag["failed_analysis_types"][name]) for name in failed},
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


def frozen_unfinished_entries(raw: Any, scope: SignoutScope) -> dict[str, SnapshotUnfinishedImport]:
    """The family's stored ``import_unfinished`` map (``raw``) as a sign-out of ``scope``
    freezes it: each entry of the analysis signed out or of no analysis
    (``SignoutScope.holds_mark``), by its key, and each entry a failed overwrite's restore
    left, whichever analysis's import it was: the restore rewrote the whole family's rows.

    Frozen: its job, when it began (``at``), the analysis it is of (``analysis_type``: an
    import's package record, None for an upload's or a deletion's mark), its datasets and
    those it finished, sorted for a stable hash; and ``whole_family`` true for a restore's
    entry (``family_package_registration.whole_family_entry``), so the gate, its dialog and
    the signed record describe it as that restore, not as an import that stopped. Only then
    is the key set. Raises ``ImportMarkShapeError`` for an entry in another shape
    (``family_package_registration.read_unfinished_entries``)."""
    frozen: dict[str, SnapshotUnfinishedImport] = {}
    for key, entry in read_unfinished_entries(raw).items():
        # An upload's or a deletion's mark lists its items the same way, but is no restore.
        restore = unfinished_entry_writer(key) == "import" and is_whole_family_entry(entry)
        if not restore and not scope.holds_mark(entry[MARK_ANALYSIS_KEY]):
            continue
        frozen[key] = SnapshotUnfinishedImport(
            job_id=entry["job_id"],
            at=entry["at"],
            analysis_type=entry[MARK_ANALYSIS_KEY],
            datasets=sorted(set(entry["datasets"])),
            finished_datasets=sorted(set(entry["finished_datasets"])),
            whole_family=restore,
        )
    return frozen


async def _import_unfinished_state(
    session: AsyncSession, family_uuid: str, scope: SignoutScope
) -> dict[str, SnapshotUnfinishedImport]:
    """The writes of the family's data that began and did not finish, of the analysis signed
    out (``scope``), by their key in ``families.metadata.import_unfinished``; empty when there
    are none (``frozen_unfinished_entries``).

    An import records its entry there before its first write of the family and removes it
    when it ends, completed, failed (and flagged import_incomplete) or put back
    (``family_package_registration.ImportMark``). So an entry outlives only an import whose
    process stopped part-way -- a restart, a crash, running out of memory -- and the
    datasets it had not finished may be partly written or missing. A later import of the
    same analysis removes it only by importing those again with overwrite. Frozen into the
    snapshot beside ``import_incomplete`` and gating sign-out with it, as one gate.

    A single-file upload marks the family the same way before its first ClickHouse write
    (``family_package_registration.FamilyWriteMark``), and so does a deletion of the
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


def _import_words(analysis_type: object) -> str:
    """An import of a package of ``analysis_type`` (the analysis an import mark records), as
    the gate message names it: "an import of this family's long-read WGS data", or "an
    import" for one it has no label for (a package that named no analysis)."""
    label = analysis_label(analysis_type)
    return f"an import of {analysis_data_words(analysis_type)}" if label else "an import"


def _failed_dataset_words(name: str, analyses: Iterable[Any]) -> str:
    """A failed dataset as the gate message names it: with the analyses whose imports it
    failed in, those it has a label for ("snv (long-read WGS)"), and an upload (a failure of no
    analysis) beside them ("snv (long-read WGS, an upload)"). A dataset only uploads failed in
    is named alone."""
    analyses = list(analyses)
    labels = [label for analysis in analyses if analysis is not None and (label := analysis_label(analysis))]
    if labels and any(analysis is None for analysis in analyses):
        labels.append("an upload")
    return f"{name} ({', '.join(labels)})" if labels else name


def _unfinished_import_clause(entry: Mapping[str, Any], key: str = "") -> str:
    """One unfinished import, as the gate message names it, with the analysis it was of. An
    entry a single-file upload, or a deletion of the family's data, left is named for what
    wrote it, which its key says (``family_package_registration.unfinished_entry_writer``):
    the snapshot freezes the key with the entry."""
    when = f" ({entry['at']})" if entry.get("at") else ""
    finished = list(entry.get("finished_datasets") or [])
    pending = [name for name in entry.get("datasets") or [] if name not in finished]
    writer = unfinished_entry_writer(key)
    if writer != "import":
        what = "a single-file upload" if writer == "upload" else "a deletion of this family's data"
        what += f"{when} did not finish"
        if pending:
            what += f", so {', '.join(pending)} may be partly written or missing"
        return f"{what}."
    job_id = entry.get("job_id")
    if entry.get("whole_family"):
        # A failed overwrite whose restore did not finish: it rewrites the family's rows table
        # by table, whichever import or upload wrote them.
        what = (
            f"{_import_words(entry.get(MARK_ANALYSIS_KEY))}{when} failed, and putting this "
            "family's data back did not finish"
        )
        if pending:
            what += (
                f", so {', '.join(pending)} may be partly written or missing, whichever import or "
                f"upload wrote {'it' if len(pending) == 1 else 'them'}"
            )
        return f"{what}." + (f" Import job {job_id} records its failure." if job_id else "")
    what = f"{_import_words(entry.get(MARK_ANALYSIS_KEY))}{when} stopped before it finished"
    if pending:
        what += f", so {', '.join(pending)} may be partly written or missing"
        if finished:
            what += f" ({', '.join(finished)} had finished)"
    return f"{what}." + (f" Import job {job_id} records how far it got." if job_id else "")


def _import_gate_message(
    state: Mapping[str, Any] | None,
    unfinished: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    stopped = sorted(
        (unfinished or {}).items(),
        key=lambda item: (str(item[1].get("at") or ""), str(item[1].get("job_id") or "")),
    )
    findings: list[str] = []
    if state is not None:
        failed = list(state.get("failed_datasets") or [])
        imported = list(state.get("imported_datasets") or [])
        analyses = state.get("failed_analysis_types") or {}
        when = f" ({state['at']})" if state.get("at") else ""
        if failed:
            named = [_failed_dataset_words(name, analyses.get(name) or ()) for name in failed]
            what = f"the package import{when} failed for {', '.join(named)}"
            if imported:
                what += f" ({', '.join(imported)} did import)"
        else:
            what = (
                f"a package import{when} did not complete, and which datasets it left out "
                "was not recorded"
            )
        jobs = state.get("failed_jobs")
        by_job: dict[str, list[str]] = {}
        without_job: list[str] = []
        if isinstance(jobs, Mapping):
            for name in failed:
                if jobs.get(name):
                    by_job.setdefault(str(jobs[name]), []).append(str(name))
                else:
                    without_job.append(str(name))
        if by_job and without_job:
            # A failure no import job records beside one a job does: the flag's job is not
            # its. Only then is it named: with no job beside it, no job is named
            # that could be taken for its.
            job = (
                f" No import job records the error of {', '.join(without_job)}, which failed "
                "in a single-file upload or in an import run outside a job."
            )
            if len(by_job) > 1:
                job += " Each other dataset's error is recorded in its import job: " + "; ".join(
                    f"{', '.join(names)} in import job {job_id}"
                    for job_id, names in sorted(by_job.items(), key=lambda item: item[1])
                ) + "."
            else:
                job += f" Each other dataset's error is recorded in import job {next(iter(by_job))}."
        elif len(by_job) > 1:
            # An earlier import's failure kept with a later one's: name each one's job.
            job = " Each dataset's error is recorded in its import job: " + "; ".join(
                f"{', '.join(names)} in import job {job_id}"
                for job_id, names in sorted(by_job.items(), key=lambda item: item[1])
            ) + "."
        elif state.get("job_id"):
            job = f" Each dataset's error is recorded in import job {state['job_id']}."
        else:
            job = ""
        findings.append(f"{what}. The report may lack data from what failed.{job}")
    findings.extend(_unfinished_import_clause(entry, str(key)) for key, entry in stopped)
    writers = {unfinished_entry_writer(str(key)) for key, _entry in stopped}
    remedies: list[str] = []
    if any(entry.get("whole_family") for _key, entry in stopped):
        # A restore that did not finish lists every dataset of the family, those of an import
        # that stopped included.
        remedies.append(
            "Import this family again in full, with overwrite: every dataset named here, not only "
            "those that failed, and upload again with overwrite what a single-file upload "
            "brought (an update keeps the data already there)"
        )
    elif "import" in writers:
        # An update skips a dataset that already holds data, partly written data included.
        remedies.append(
            "Import again, with overwrite, what an import that stopped did not finish (an "
            "update keeps the data already there)"
        )
    if writers - {"import"}:
        # A single-file upload's or a deletion's mark goes item by item as each dataset is
        # brought again with overwrite.
        remedies.append(
            "Upload or import again, with overwrite, what a single-file upload or a "
            "deletion did not finish"
        )
    if stopped:
        complete = ". ".join(remedies)
        if state is not None:
            complete = f"Re-run the import to complete it. {complete}"
    else:
        complete = "Re-run the import to complete it"
    return (
        f"This family's data is incomplete: {' Also, '.join(findings)} {complete}, or "
        "acknowledge with a reason to sign out anyway."
    )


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
    fingerprint itself (``check_family_package_folder``), so a change the watcher has not seen
    yet, or a folder that cannot be read now, warns as well (``sign_out_source_change``). Frozen
    into the snapshot, and gating sign-out unless archived, so a record is never signed over source
    files that are no longer those imported without a warning (the owner's decisions of
    2026-11-11). Read outside any savepoint: a read that fails stops the sign-out, never lets the
    gate pass."""
    watcher = await family_package_source_changes(session, family_uuid)
    own = await check_family_package_folders(session, family_uuid)
    return [SnapshotPackageSourceChange.model_validate(change) for change in sign_out_source_changes(watcher, own)]


def _count_phrase(count: Any, noun: str) -> str | None:
    return f"{count} {noun}" if isinstance(count, int) and count else None


def _package_source_gate_message(change: Mapping[str, Any]) -> str:
    folder = f" ({change['folder']})" if change.get("folder") else ""
    data = analysis_data_words(change.get("analysis_type"))
    found = (
        " This sign-out's own check of the folder found it; the import watcher has not yet."
        if change.get("found_at_sign_out")
        else ""
    )
    if change.get("kind") == "gone":
        return (
            f"The package folder {data} was imported from{folder} is gone, or cannot "
            "be read, since its import: the source files CoGA serves from it (the read files IGV "
            "shows, the signal tracks and the QC report) are no longer available. Put the folder "
            "back as it was imported, or, if it was archived on purpose, have a superuser confirm "
            "it as archived in Deliveries, or acknowledge with a reason to sign out anyway."
            f"{found}"
        )
    if change.get("listed"):
        parts = [
            part
            for part in (
                _count_phrase(change.get("added_count"), "file(s) added"),
                _count_phrase(change.get("removed_count"), "removed"),
                _count_phrase(change.get("changed_count"), "changed in size or time"),
            )
            if part
        ]
        what = f": {', '.join(parts)}" if parts else ""
    else:
        what = ", in more files than CoGA lists"
    return (
        f"The package folder {data} was imported from{folder} has changed since its "
        f"import{what}. CoGA serves the family's read files (IGV), signal tracks and QC report "
        "from that folder, so they may no longer be the ones imported and analysed. Import the "
        "folder's new delivery with overwrite (an update skips the datasets the family holds, so "
        "this warning stays), or refuse it with a reason, or acknowledge with a reason to sign out "
        f"anyway.{found}"
    )


def _package_source_concerns(changes: list[Mapping[str, Any]]) -> dict[str, Any]:
    """What the gate of the changed package folders lists: each change, as gating, without when
    it was found."""
    return {
        "package_source_changes": [
            {key: value for key, value in change.items() if key != "detected_at"} for change in changes
        ]
    }


# The gates an analyst acknowledges, each in its own dialog (reportSignOut.tsx), and the
# request field that carries the fingerprint of the concerns that dialog showed.
DRIFT_GATE = "evidence_drift"
QC_GATE = "sample_qc"
IMPORT_GATE = "import_incomplete"
PACKAGE_SOURCE_GATE = "package_source_change"
UNREVIEWED_GATE = "unreviewed_findings"
_FINGERPRINT_FIELDS = {
    DRIFT_GATE: "drift_concerns_fingerprint",
    QC_GATE: "qc_concerns_fingerprint",
    IMPORT_GATE: "import_incomplete_concerns_fingerprint",
    PACKAGE_SOURCE_GATE: "package_source_change_concerns_fingerprint",
    UNREVIEWED_GATE: "unreviewed_findings_concerns_fingerprint",
}

# What a drift entry holds of the review rather than of its drift: who saved it last, and
# when. A note or a tag saved on a drifted classification changes them; its drift stays.
_REVIEW_SAVED = ("classified_by", "classified_at")


def _as_json(value: Any) -> Any:
    """``value`` as JSON reads it back: as the refusal carries it, and as the record holds it."""
    return json.loads(json.dumps(value, default=str))


def concerns_fingerprint(gate: str, concerns: Mapping[str, Any]) -> str:
    """The fingerprint of the concerns a gate's refusal lists for its dialog.

    SHA-256 over the canonical JSON of the gate and its concerns, each list of concerns in a
    stable order (sorted by its items' canonical JSON), so the same concerns read in another
    order give the same fingerprint. The concerns hold no time, and nothing that changes
    while they do not (:func:`_drift_concerns`, :func:`_import_concerns`). The dialog sends
    it back with the acknowledgement, and a sign-out whose concerns no longer have it is
    refused with them as they are now: an acknowledgement covers the concerns it was shown.
    """
    canonical = {
        key: sorted(value, key=canonical_json) if isinstance(value, list) else value
        for key, value in _as_json(concerns).items()
    }
    return canonical_hash({"gate": gate, "concerns": canonical})


def _drift_concerns(snapshot_body: Mapping[str, Any]) -> dict[str, Any]:
    """The classifications the drift gate lists, the small variants' and the SVs'/CNVs' apart,
    each as the snapshot freezes it but for who saved its review last and when."""
    return _as_json(
        {
            "drifted": [
                {key: value for key, value in entry.items() if key not in _REVIEW_SAVED}
                for entry in counted_drift(snapshot_body["drift"]["drifted"])
            ],
            "structural_drifted": [
                {key: value for key, value in entry.items() if key not in _REVIEW_SAVED}
                for entry in snapshot_body[STRUCTURAL_DRIFT_SECTION]["drifted"]
            ],
            # The repeat and Paraphase reviews whose frozen calls are no longer the family's
            # (REQ-TRACE-015). They hold no time of their review.
            "finding_drifted": list(snapshot_body[FINDING_DRIFT_SECTION]["drifted"]),
        }
    )


def _import_concerns(
    import_incomplete: Mapping[str, Any] | None, import_unfinished: Mapping[str, Any]
) -> dict[str, Any]:
    """What the import gate lists: the flag of an import that partly failed and the entries of
    those that did not finish, each without the time it was written. The gate's message names
    the time; the jobs and the datasets say which failure it is."""
    return {
        "import_incomplete": (
            None
            if import_incomplete is None
            else {key: value for key, value in import_incomplete.items() if key != "at"}
        ),
        "import_unfinished": {
            str(key): {field: value for field, value in dict(entry).items() if field != "at"}
            for key, entry in import_unfinished.items()
        },
    }


def _gate_refusal(
    gate: str, detail: Mapping[str, Any], concerns: Mapping[str, Any], *, changed: bool = False
) -> HTTPException:
    """The 409 of a gate: what its dialog shows, with the fingerprint of its concerns, which
    the dialog sends back with the acknowledgement. ``changed``: the request acknowledged
    other concerns than the gate's now, which the refusal gives for a fresh acknowledgement."""
    return HTTPException(
        status_code=409,
        detail={
            "gate": gate,
            **detail,
            "concerns_fingerprint": concerns_fingerprint(gate, concerns),
            "concerns_changed": changed,
        },
    )


def _refuse_unless_shown(
    gate: str,
    acknowledged: str | None,
    detail: Mapping[str, Any],
    concerns: Mapping[str, Any],
) -> None:
    """Refuse an acknowledgement of ``gate`` that does not cover its concerns as they are now.

    Without a fingerprint it says nothing of what it covers (422; the SPA, the only client,
    always sends the one its dialog was given). One that is not the fingerprint of the
    concerns now (one arose, went, or changed after the dialog listed them) gets the gate's
    refusal again (409) with the concerns as they are now. Neither writes anything.
    """
    if not acknowledged:
        raise HTTPException(
            status_code=422,
            detail=(
                f"An acknowledgement must carry the fingerprint of the concerns its dialog "
                f"showed ({_FINGERPRINT_FIELDS[gate]}, from the refusal that listed them)."
            ),
        )
    if acknowledged != concerns_fingerprint(gate, concerns):
        raise _gate_refusal(gate, detail, concerns, changed=True)


# The family's package import that is queued, or is validating or writing its data. A job
# names its family (``family_id``, committed with ``running``) before its import writes
# anything of it, and an import whose job cannot record that stops without writing
# (family_package_import); or the request named it (``metadata.requested_family_id``,
# which the import requires the package to match). A job whose worker stopped keeps its
# status until a worker claims it again, and counts: the family it left behind may be half
# imported, with no import-incomplete flag. A dry run writes nothing.
_ACTIVE_IMPORT_JOB = text(
    """
    SELECT id::text AS id, status
    FROM family_import_jobs
    WHERE status IN ('queued', 'validating', 'running')
      AND NOT dry_run
      AND (family_id = :family_identifier
           OR metadata ->> 'requested_family_id' = :family_identifier)
    ORDER BY requested_at
    LIMIT 1
    """
)


async def _active_import_job(session: AsyncSession, family_identifier: str) -> dict[str, Any] | None:
    row = (
        await session.execute(_ACTIVE_IMPORT_JOB, {"family_identifier": family_identifier})
    ).mappings().first()
    return dict(row) if row is not None else None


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
    job = await _active_import_job(session, context.family_id)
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


def _dataset_list(value: Any) -> list[str] | None:
    """A dataset list extracted from the JSONB snapshot (None when it has none)."""
    value = _as_snapshot(value)
    if not isinstance(value, list):
        return None
    return [str(item) for item in value]


async def _scoped_reviews(
    session: AsyncSession, *, table: str, columns: str, family_uuid: str, scope: AnalysisScope
) -> list[dict[str, Any]]:
    """The family's reviews of ``table`` the analysis ``scope`` reads, one per variant: its own,
    else the shared one (``analysis_reviews``), in variant order. ``table`` and ``columns`` are
    this module's own identifiers."""
    params: dict[str, Any] = {"family_uuid": family_uuid}
    belongs = scope_review_clause(scope, params)
    rows = (
        await session.execute(
            text(
                f"""
                SELECT analysis, updated_at, {columns}
                FROM {table}
                WHERE family_id = CAST(:family_uuid AS uuid)
                  AND variant_id IS NOT NULL
                  AND {belongs}
                """
            ),
            params,
        )
    ).mappings().all()
    reviews = effective_reviews((dict(row) for row in rows), scope)
    return [reviews[variant_id] for variant_id in sorted(reviews)]


async def _reported_reviews(
    session: AsyncSession, family_uuid: str, scope: AnalysisScope
) -> list[SnapshotReportedVariant]:
    """The small variants tagged for the report in the analysis signed out (``scope``), each
    with its review as frozen.

    Each variant's review is the analysis's (``analysis_reviews``): its own review, else the
    shared one, made while the family held no analysis. A review of another analysis is not
    its, whether or not that analysis's callset holds the variant (the owner's decision of
    2026-11-20): the report in the EPD refers 1:1 to one analysis's signed record.

    A variant is reported when its review or its compound-het pair review holds the report
    tag: the rule of the review-tag filter (``list_matching_small_variant_review_ids``), by
    which the live report lists its variants and the NIPT page's *Show reported* lists what a
    sign-out freezes: a tag held on the pair only is frozen among the reported variants,
    their descriptions, and the NIPT section's variants and the recessive fetal risk it
    computes from them.
    The pair review that holds the tag is frozen with the variant (``compound_het``: the
    partner, the gene, the pair's classification, tags and note, and its phase), so the record
    says why a variant is reported whose own tags do not; a variant reported by its own tag
    alone holds none. Each holds its classification text as stored and the class its review
    shows (``class_shown``, :func:`review_pg_utils.review_class_label` over that text and the
    tags, as the family page, the Variant Explorer and the classification filters read it; None
    when the review shows no class: the report says *Not classified*). The ACMG record stays in
    the entry as it was, shown beside the class as the score.
    """
    reported: list[SnapshotReportedVariant] = []
    for row in await _scoped_reviews(
        session,
        table="small_variant_reviews",
        columns=(
            "variant_id, classification, acmg_class, acmg, tags, note, acmg_evidence_snapshot, "
            "compound_het_group_id, compound_het_partner_variant_ids, compound_het_gene, "
            "compound_het_classification, compound_het_tags, compound_het_note, compound_het_phase_status"
        ),
        family_uuid=family_uuid,
        scope=scope,
    ):
        tags = sorted(row["tags"] or [])
        if _REPORT_TAG not in tags and _REPORT_TAG not in (row["compound_het_tags"] or []):
            continue
        pair = compound_het_pair_state(row)
        evidence = row["acmg_evidence_snapshot"]
        reported.append(
            SnapshotReportedVariant(
                variant_id=row["variant_id"],
                # The classification text as stored, which the class shown is read from.
                classification=row["classification"],
                acmg_class=row["acmg_class"],
                acmg=AcmgClassificationPayload.model_validate(row["acmg"]) if row["acmg"] is not None else None,
                tags=tags,
                note=row["note"],
                evidence_snapshot=(
                    SnapshotSmallVariantEvidence.model_validate(evidence) if evidence is not None else None
                ),
                compound_het=(
                    SnapshotCompoundHetPair.model_validate(pair)
                    if pair is not None and _REPORT_TAG in pair["tags"]
                    else None
                ),
                class_shown=review_class_label(row["classification"], tags),
            )
        )
    return reported


async def _reported_structural_reviews(
    session: AsyncSession, family_uuid: str, scope: AnalysisScope
) -> list[SnapshotReportedStructuralVariant]:
    """Structural variants / CNVs tagged for the report in the analysis signed out
    (``scope``: its own reviews, else the shared ones, as for small variants), with their
    classification and the evidence its CNV scoring froze.

    The report page renders these beside the small variants, so the signed record freezes
    them too, each with the class the review shows (``class_shown``), as for the small
    variants.
    """
    reported: list[SnapshotReportedStructuralVariant] = []
    for row in await _scoped_reviews(
            session,
            table="structural_variant_reviews",
            columns=(
                "variant_id, classification, cnv_class, cnv_point_total, cnv_acmg, tags, note, "
                "cnv_evidence_snapshot"
            ),
            family_uuid=family_uuid,
            scope=scope,
    ):
        tags = sorted(row["tags"] or [])
        if _REPORT_TAG not in tags:
            continue
        evidence = row["cnv_evidence_snapshot"]
        reported.append(
            SnapshotReportedStructuralVariant(
                variant_id=row["variant_id"],
                classification=row["classification"],
                cnv_class=row["cnv_class"],
                cnv_point_total=row["cnv_point_total"],
                cnv_acmg=(
                    CnvAcmgClassificationPayload.model_validate(row["cnv_acmg"]) if row["cnv_acmg"] is not None else None
                ),
                tags=tags,
                note=row["note"],
                evidence_snapshot=(
                    SnapshotStructuralEvidenceSnapshot.model_validate(evidence) if evidence is not None else None
                ),
                class_shown=review_class_label(row["classification"], tags),
            )
        )
    return reported


async def _canonical_sequencing_qc(
    session: AsyncSession,
    context: FamilyMetadataContext,
    scope: SignoutScope,
) -> SnapshotSequencingQc:
    """The sequencing-QC verdicts and the cut-offs in force, for freezing: per analysis that
    recorded the family's QC (``samples.metadata.sequencing_qc``, keyed as the package records
    are), of the analysis signed out (``scope``: its own, and that of a package that named
    none), each judged against its analysis's cut-offs (``resolve_analysis_qc_thresholds``:
    its own profile, else the family's named one, else the default, metric by metric).

    Deterministic: analyses, profiles and metrics are sorted, and the values are the same
    numbers the workspace showed. Best-effort — a family imported without QC outputs simply
    has nothing here, and a QC display has never been allowed to break sign-out.
    """

    from .qc_threshold_service import evaluate_sequencing_qc, resolve_analysis_qc_thresholds

    recorded: dict[str, dict[str, Any]] = {}
    for row in context.sample_rows:
        # `sample_metadata`, not `metadata` — the context query aliases it, and reading
        # the wrong key yields an empty map with no error at all.
        metadata = row.get("sample_metadata") or {}
        by_analysis = metadata.get("sequencing_qc") if isinstance(metadata, dict) else None
        if row.get("sample_id") and isinstance(by_analysis, dict):
            recorded[str(row["sample_id"])] = by_analysis
    analyses = sorted(
        {str(analysis) for by_analysis in recorded.values() for analysis in by_analysis if scope.holds_record(analysis)}
    )
    frozen: dict[str, SnapshotSequencingQcAnalysis] = {}
    for analysis in analyses:
        try:
            resolved = await resolve_analysis_qc_thresholds(
                session, family_uuid=context.family_uuid, analysis=analysis
            )
        except Exception:  # see the docstring
            logger.exception("Could not resolve QC thresholds for the report snapshot")
            # Frozen as explicitly unavailable, so the signed record does not read like a
            # family imported without QC outputs. The marker appears only on failure, so the
            # hash of an ordinary snapshot is unchanged.
            return SnapshotSequencingQc(analyses={}, unavailable="QC thresholds could not be resolved")
        thresholds = resolved["thresholds"]
        samples: dict[str, SnapshotSequencingQcSample] = {}
        for sample_id, by_analysis in recorded.items():
            metrics = by_analysis.get(analysis)
            evaluation = evaluate_sequencing_qc(metrics if isinstance(metrics, dict) else None, thresholds)
            if evaluation is not None:
                samples[sample_id] = SnapshotSequencingQcSample.model_validate(evaluation)
        frozen[analysis] = SnapshotSequencingQcAnalysis(
            profiles=[SnapshotQcProfile.model_validate(profile) for profile in resolved["profiles"]],
            # Only the metrics that actually had a cut-off: an unconfigured metric gated
            # nothing, and listing it would imply otherwise.
            thresholds={key: SnapshotQcThreshold.model_validate(thresholds[key]) for key in sorted(thresholds)},
            samples={key: samples[key] for key in sorted(samples)},
        )
    return SnapshotSequencingQc(analyses=frozen, unavailable=None)


def snapshot_gaps(snapshot: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The parts a report snapshot records as unavailable, with the reason.

    A lookup that failed while the snapshot was built is frozen as an explicit marker,
    never as an empty block that reads like "nothing there". This lists those markers so
    the audit event and the report page can say what the signed record lacks, a section of
    what the analysis looked at included (``signed_record_sections``).
    """
    if not isinstance(snapshot, Mapping):
        return []
    gaps: list[dict[str, str]] = []
    sequencing_qc = snapshot.get("sequencing_qc")
    if isinstance(sequencing_qc, Mapping) and sequencing_qc.get("unavailable"):
        gaps.append(
            {
                "section": "sequencing_qc",
                "item": "Sequencing-QC cut-offs",
                "reason": str(sequencing_qc["unavailable"]),
            }
        )
    for module in snapshot.get("modules") or []:
        if isinstance(module, Mapping) and module.get("version") == UNAVAILABLE_MODULE_VERSION:
            gaps.append(
                {
                    "section": "modules",
                    "item": str(module.get("label") or module.get("key") or "module"),
                    "reason": str(module.get("detail") or "version could not be read"),
                }
            )
    gaps.extend(record_section_gaps(snapshot))
    return gaps


_FAMILY_METADATA = text("SELECT metadata FROM families WHERE id = CAST(:family_uuid AS uuid)")


async def _family_metadata(session: AsyncSession, family_uuid: str) -> Mapping[str, Any] | None:
    metadata = (await session.execute(_FAMILY_METADATA, {"family_uuid": family_uuid})).scalar_one_or_none()
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return metadata if isinstance(metadata, Mapping) else None


async def family_signout_analyses(session: AsyncSession, family_uuid: str) -> list[str]:
    """The analyses a family holds, by their keys (``family_analyses``), sorted: each signed out
    on its own (the owner's decisions of 2026-11-19 and 2026-11-21), such as the monogenic and the
    conventional NIPT of each pregnancy, or short-read and then long-read WGS of the same DNA."""
    return sorted(family_analyses(await _family_metadata(session, family_uuid)))


async def family_signout_scope(session: AsyncSession, family_uuid: str, asked: str | None) -> SignoutScope:
    """The scope of a sign-out of the family's analysis ``asked`` (``resolve_signout_analysis``):
    the data it freezes and checks, that analysis's own (``signout_scope``)."""
    metadata = await _family_metadata(session, family_uuid)
    analysis = resolve_signout_analysis(sorted(family_analyses(metadata)), asked)
    return signout_scope(metadata, analysis)


def resolve_signout_analysis(held: Sequence[str], asked: str | None) -> str | None:
    """The analysis a sign-out (or its check) is of: ``asked``, which the family must hold
    (``held``); without one, the family's only analysis, or None for a family that holds none
    (its record covers the whole family). A family holding two or more must be asked which:
    422 otherwise, as for an analysis it does not hold."""
    if asked is not None:
        if asked not in held:
            raise HTTPException(
                status_code=422,
                detail="This family holds no such analysis to sign out"
                + (f"; it holds {', '.join(held)}." if held else "."),
            )
        return asked
    if len(held) > 1:
        raise HTTPException(
            status_code=422,
            detail=f"This family holds several analyses ({', '.join(held)}): name the one to sign out.",
        )
    return held[0] if held else None


async def build_report_snapshot(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis_type: str | None = None,
) -> ReportSnapshotBody:
    """Assemble (but do not persist) the frozen report snapshot of one of the family's
    analyses (``analysis_type``, ``resolve_signout_analysis``; none for a family that holds
    none), as a sign-out of it freezes it: the record names its analysis."""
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
    drift = await evaluate_classification_drift(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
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
        genotype_source_held=None if scope.whole else lambda source: scope.holds("small_variants", [source]),
        analysis=None if scope.whole else analysis,
    )
    reported = await _reported_reviews(session, context.family_uuid, context.scope)
    reported_structural = await _reported_structural_reviews(session, context.family_uuid, context.scope)
    sequencing_qc = await _canonical_sequencing_qc(session, context, scope)
    import_incomplete = await _import_incomplete_state(session, context.family_uuid, scope)
    import_unfinished = await _import_unfinished_state(session, context.family_uuid, scope)
    package_source_changes = [
        change
        for change in await _package_source_changes_state(session, context.family_uuid)
        if scope.holds_record(change.analysis_type)
    ]
    # A reported classification with no frozen evidence snapshot cannot be drift-verified
    # (evaluate_classification_drift only checks reviews that HAVE a snapshot), so it would
    # otherwise clear the sign-out drift gate unchallenged. Surface each as a "no_snapshot"
    # drift entry so the gate requires acknowledgement.
    unsnapshotted = [
        SnapshotClassificationDrift(
            variant_id=entry.variant_id,
            acmg_class=entry.acmg_class,
            classified_by=None,
            classified_at=None,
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
            classified_by=None,
            classified_at=None,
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
    # The kinds of finding whose calls are the analysis's (the repeat calls, the Paraphase
    # results), by the sources they are stored under: the record of an analysis that holds none
    # of them holds those sections, and their reviews, empty.
    finding_kinds = await finding_kinds_held(session, context, scope)
    # What the analysis looked at: each reported variant's description, the gene-panel
    # versions its searches applied, the reference-data releases, the family's repeat
    # expansions and Paraphase results, what each coverage track holds, a PGT family's embryo
    # calls and a monogenic NIPT family's NIPT results (signed_record_sections, one key each).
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
    # Report tag, with whether the calls each froze are still the family's; those whose calls
    # changed, which the drift gate counts; and each locus or region with an abnormal call and
    # no review, which the gate of unreviewed findings lists (finding_review_pg, from the
    # repeat and Paraphase sections just built).
    finding_reviews = await finding_reviews_for_record(session, context, sections, kinds=finding_kinds)
    # The record's one definition (schemas/signed_record.py), composed from what each writer
    # built: a key it does not name, or one it names that is missing, is refused here or by the
    # type checker, so nothing is frozen that the signed view cannot show. What is hashed and
    # stored is the model's JSON.
    return ReportSnapshotBody(
        # What the record is: the analytical sign-off, to which the EPD's report refers.
        record_statement=ANALYTICAL_SIGN_OFF_STATEMENT,
        family_id=context.family_id,
        # The analysis it closes (None: a family that holds none, whose record covers it whole).
        analysis_type=analysis,
        assembly=manifest["assembly"],
        modules=[SnapshotModule.model_validate(module) for module in manifest["modules"]],
        # Build identity of the software that produced this snapshot, frozen into the
        # content hash so a signed report is bound to the exact code that made it.
        # These are build-time constants (no per-call/runtime-varying value), so the
        # hash stays deterministic for identical clinical content.
        software=SnapshotSoftware(version=settings.app_version, git_sha=settings.git_sha),
        drift=SnapshotDrift(
            checked=drift["checked"] + len(unsnapshotted),
            # A ``noted`` entry is frozen with the others and not counted (B5).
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
        variant_descriptions=sections.variant_descriptions,
        gene_panels=sections.gene_panels,
        reference_data=sections.reference_data,
        repeat_expansions=sections.repeat_expansions,
        paraphase=sections.paraphase,
        coverage_tracks=sections.coverage_tracks,
        package_intake=sections.package_intake,
        pgt_analysis=sections.pgt_analysis,
        nipt=sections.nipt,
        cnipt=sections.cnipt,
        repeat_expansion_reviews=finding_reviews.repeat_expansion_reviews,
        paraphase_reviews=finding_reviews.paraphase_reviews,
        finding_review_drift=finding_reviews.finding_review_drift,
        unreviewed_findings=finding_reviews.unreviewed_findings,
    )


# The highest version the family's ID has signed, in every family made under that ID, and
# in this family's own row (a row stored without the ID counts too).
_LAST_SIGNED_VERSION = text(
    "SELECT COALESCE(MAX(version), 0) FROM report_signouts "
    "WHERE family_identifier = :family_identifier "
    "OR family_id = CAST(:family_uuid AS uuid)"
)


async def _next_version(session: AsyncSession, family_identifier: str, family_uuid: str) -> int:
    """The version the family's next sign-out gets: one past every version its family ID
    has signed.

    A family ID's sign-outs are one hash chain, in version order, whichever family row
    signed them: a family deleted and made again under its ID signs on the chain of the
    one it replaced, so the chain's order never ties. A version and its report code name one
    signed record of the family ID for good: a family never deleted has only its own row's
    versions.
    """
    result = await session.execute(
        _LAST_SIGNED_VERSION,
        {"family_identifier": family_identifier, "family_uuid": family_uuid},
    )
    return int(result.scalar_one() or 0) + 1


# The records a report code can belong to: its version, and a content hash starting with the
# hex its hash symbols spell. Few rows; the code itself is compared in Python.
_REPORT_CODE_CANDIDATES = text(
    """
    SELECT family_id::text AS family_uuid, family_identifier, version, content_hash,
           signed_out_at, signed_out_by
    FROM report_signouts
    WHERE version = :version
      AND lower(left(content_hash, 3)) = :prefix
    """
)


async def _report_code_records(
    session: AsyncSession, *, version: int, hash_symbols: str, code: str
) -> list[dict[str, Any]]:
    """The signed records whose report code is ``code``: one, or none."""
    rows = (
        await session.execute(
            _REPORT_CODE_CANDIDATES,
            {"version": version, "prefix": content_hash_prefix(hash_symbols)},
        )
    ).mappings().all()
    return [
        dict(row)
        for row in rows
        if report_code(row.get("family_identifier"), row.get("version"), row.get("content_hash"))
        == code
    ]


async def _report_code_taken(session: AsyncSession, code: str) -> bool:
    """Whether a signed record already has the report code ``code``."""
    parsed = parse_report_code(code)
    return bool(
        await _report_code_records(
            session, version=parsed.version, hash_symbols=parsed.hash_part, code=parsed.code
        )
    )


def _serialize_signout(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": row["version"],
        "analysis_type": row.get("analysis_type"),
        "signed_out_by": row["signed_out_by"],
        "signed_out_at": row["signed_out_at"],
        "content_hash": row["content_hash"],
        # Made from the record's immutable fields; no column holds it (report_code.py).
        "report_code": report_code(
            row.get("family_identifier"), row.get("version"), row.get("content_hash")
        ),
        "software_version": row.get("software_version"),
        "git_sha": row.get("git_sha"),
        "qc_status": row.get("qc_status"),
        "qc_acknowledged": row.get("qc_acknowledged"),
        "qc_acknowledgement_reason": row.get("qc_acknowledgement_reason"),
        "drift_acknowledged": row.get("drift_acknowledged"),
        "drift_acknowledgement_reason": row.get("drift_acknowledgement_reason"),
        "import_incomplete_failed_datasets": _dataset_list(
            row.get("import_incomplete_failed_datasets")
        ),
        "import_incomplete_job_id": row.get("import_incomplete_job_id"),
        "import_incomplete_acknowledged": row.get("import_incomplete_acknowledged"),
        "import_incomplete_acknowledgement_reason": row.get(
            "import_incomplete_acknowledgement_reason"
        ),
        "unreviewed_findings_acknowledged": row.get("unreviewed_findings_acknowledged"),
        "unreviewed_findings_acknowledgement_reason": row.get(
            "unreviewed_findings_acknowledgement_reason"
        ),
        "verified": row.get("verified"),
        "snapshot": row.get("snapshot"),
    }


async def sign_out_report(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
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
    project_id: str | None = None,
    analysis_type: str | None = None,
) -> dict[str, Any]:
    """Sign one of the family's analyses out (``analysis_type``; ``resolve_signout_analysis``):
    freeze, hash and append its report snapshot, past its gates.

    Each gate the signer may acknowledge (evidence drift, Sample QC, an incomplete import, a
    package folder that changed or went after its import, an abnormal repeat or Paraphase call
    without a review)
    is acknowledged with a reason and the fingerprint of the concerns its refusal listed
    (``*_concerns_fingerprint``, :func:`concerns_fingerprint`): the acknowledgement covers
    those concerns, and a sign-out whose concerns are no longer those is refused with them as
    they are now. A gate without concerns needs no acknowledgement.
    """
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    # Signing out is a supervisor's, a superuser's or an admin's (TF-06 H15). After the
    # family's checkpoint, so a family the user may not see still answers 404 and a viewer or
    # a reader is told they only read; before every gate, so an analyst is not sent through
    # acknowledgements they cannot use.
    require_sign_out_authority(user)
    # Off-scope gate (TF-06 H12), first and not overridable: a report on an assembly the
    # device is not validated on must not become a signed clinical record. The
    # structured detail keeps the report page from offering the drift override for it.
    assembly_name = getattr(context, "assembly_name", None)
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
    # sign-out chain's lock below, as every variant-write lock comes first.
    await _refuse_while_family_is_written(session, context)
    body = await build_report_snapshot(
        session, family_id=family_id, user=user, project_id=project_id, analysis_type=analysis_type
    )
    # The gates read the record as it is stored: the model's JSON.
    snapshot_body = body.model_dump(mode="json")
    # An import claimed while the snapshot was read may have written part of what it read.
    await _refuse_if_import_started(session, context)

    # One gate, one acknowledgement: the small-variant, the SV/CNV and the repeat and Paraphase
    # review drift together (REQ-TRACE-015).
    structural_drifted_count = snapshot_body[STRUCTURAL_DRIFT_SECTION]["drifted_count"]
    finding_drifted_count = snapshot_body[FINDING_DRIFT_SECTION]["drifted_count"]
    drifted_count = (
        snapshot_body["drift"]["drifted_count"] + structural_drifted_count + finding_drifted_count
    )
    drift_parts = [
        f"{structural_drifted_count} of them structural-variant or CNV classifications"
        if structural_drifted_count
        else "",
        f"{finding_drifted_count} of them repeat or Paraphase reviews, whose calls changed"
        if finding_drifted_count
        else "",
    ]
    structural_part = (
        f" ({'; '.join(part for part in drift_parts if part)})" if any(drift_parts) else ""
    )
    # The refusal lists the classifications it counts, as the other gates' refusals list
    # their concerns, and as the acknowledgement covers them.
    drift_concerns = _drift_concerns(snapshot_body)
    drift_refusal = {
        "message": (
            f"{drifted_count} classification(s){structural_part} have evidence that "
            "changed, or that cannot be verified (no frozen snapshot), since they were "
            "made. Re-review, or acknowledge the drift to sign out anyway."
        ),
        **drift_concerns,
    }
    if drifted_count and not acknowledge_drift:
        raise _gate_refusal(DRIFT_GATE, drift_refusal, drift_concerns)
    # Overriding the drift gate is attested like the QC override: with a reason that is
    # frozen into the content hash and the audit event.
    drift_reason = (drift_acknowledgement_reason or "").strip()
    if drifted_count and acknowledge_drift and not drift_reason:
        raise HTTPException(
            status_code=422,
            detail="A reason is required to acknowledge evidence drift.",
        )
    if drifted_count:
        _refuse_unless_shown(DRIFT_GATE, drift_concerns_fingerprint, drift_refusal, drift_concerns)

    # Sample-QC gate (after the drift gate; each gate guards an independent concern and
    # is acknowledged independently). Only a hard "fail" blocks (TF-06 H4 sample/pedigree
    # swap, S5 catastrophic); acknowledging requires a non-empty reason, which — like the
    # QC verdict itself — is frozen into the content hash below.
    sample_qc = snapshot_body["sample_qc"]
    qc_status = sample_qc["overall_status"]
    qc_hard_fail = qc_status in _QC_BLOCKING_STATUSES
    # A swap that manifests as MISSING data leaves the swap-relevant check unable to run
    # (it never becomes "fail"); gate those unverifiable asserted-pedigree checks too so
    # they cannot sign out silently.
    qc_unverifiable = _unverifiable_swap_checks(sample_qc)
    # A NIPT family's NIPT quality checks that failed (signed_record_nipt): its record holds
    # the NIPT results, and male DNA as the maternal plasma or fetal-sex signals that
    # disagree are sample-integrity concerns (TF-06 H4) the same acknowledgement covers.
    nipt_failed = _nipt_failed_checks(snapshot_body)
    # A conventional NIPT family's plasmas without a result, and results that rest on
    # provisional bounds (signed_record_cnipt): the same acknowledgement covers them.
    cnipt_concerns = _cnipt_concerns(snapshot_body)
    qc_blocks = qc_hard_fail or bool(qc_unverifiable) or bool(nipt_failed) or bool(cnipt_concerns)
    # Every concern of the refusal, each in its own group, as the sign-out dialog lists them
    # before the reason is written, and as the audit event records what the acknowledgement
    # covered: the checks that failed, those that could not run, the NIPT quality
    # checks that failed, and the warnings beside them, which do not gate on their own.
    qc_failed = _failed_qc_checks(sample_qc)
    qc_warnings = _warning_qc_checks(sample_qc, qc_unverifiable)
    qc_concerns = {
        "failed_checks": qc_failed,
        "unverifiable_checks": qc_unverifiable,
        "nipt_failed_checks": nipt_failed,
        "cnipt_concerns": cnipt_concerns,
        "warning_checks": qc_warnings,
    }
    qc_refusal = {
        "message": _qc_gate_message(
            qc_status, qc_hard_fail, qc_unverifiable, nipt_failed, cnipt_concerns
        ),
        "qc_summary": _qc_failure_summary(sample_qc, nipt_failed, cnipt_concerns),
        **qc_concerns,
    }
    if qc_blocks and not acknowledge_qc:
        raise _gate_refusal(QC_GATE, qc_refusal, qc_concerns)
    qc_reason = (qc_acknowledgement_reason or "").strip()
    if qc_blocks and acknowledge_qc and not qc_reason:
        raise HTTPException(
            status_code=422,
            detail="A reason is required to acknowledge a sample-integrity QC concern.",
        )
    if qc_blocks:
        _refuse_unless_shown(QC_GATE, qc_concerns_fingerprint, qc_refusal, qc_concerns)

    # Incomplete-import gate (after the QC gate, and like it acknowledged independently
    # with a reason frozen into the content hash). A family-package import that partly
    # failed keeps the family, and the datasets that did import, flagged import_incomplete,
    # so a report that could lack whole datasets is never signed out without a warning. An
    # import that stopped part-way (its process ended) left
    # no flag, only its import_unfinished entry: the same gate, one acknowledgement.
    import_incomplete: Mapping[str, Any] | None = snapshot_body.get("import_incomplete")
    import_unfinished: Mapping[str, Any] = snapshot_body.get("import_unfinished") or {}
    import_gated = import_incomplete is not None or bool(import_unfinished)
    import_concerns = _import_concerns(import_incomplete, import_unfinished)
    import_refusal = {
        "message": _import_gate_message(import_incomplete, import_unfinished),
        "import_incomplete": import_incomplete,
        "import_unfinished": import_unfinished,
    }
    if import_gated and not acknowledge_import_incomplete:
        raise _gate_refusal(IMPORT_GATE, import_refusal, import_concerns)
    import_acknowledged = import_gated and acknowledge_import_incomplete
    import_reason = (import_incomplete_acknowledgement_reason or "").strip()
    if import_acknowledged and not import_reason:
        raise HTTPException(
            status_code=422,
            detail="A reason is required to acknowledge an incomplete import.",
        )
    if import_gated:
        _refuse_unless_shown(
            IMPORT_GATE, import_incomplete_concerns_fingerprint, import_refusal, import_concerns
        )
    # Package-folder gate (the owner's decisions of 2026-11-11): the folder the family's source
    # files are served from is no longer as its data was imported whole, or is gone or cannot be
    # read, so the read files, signal tracks and QC report CoGA serves from it may not be those
    # imported. A warning to acknowledge with a reason, frozen into the content hash; the sign-out
    # stays possible. A gone folder a superuser confirmed as archived does not warn: the snapshot
    # records it.
    package_source_changes: list[Mapping[str, Any]] = list(snapshot_body.get("package_source_changes") or [])
    # One per analysis whose folder changed (a gone folder confirmed as archived does not gate).
    package_source_gating = [change for change in package_source_changes if gates_a_sign_out(change)]
    package_source_gated = bool(package_source_gating)
    package_source_archived = len(package_source_gating) < len(package_source_changes)
    package_source_concerns = _package_source_concerns(package_source_gating)
    package_source_refusal = {
        "message": " ".join(_package_source_gate_message(change) for change in package_source_gating),
        "package_source_changes": package_source_gating,
    }
    if package_source_gated and not acknowledge_package_source_change:
        raise _gate_refusal(PACKAGE_SOURCE_GATE, package_source_refusal, package_source_concerns)
    package_source_acknowledged = package_source_gated and acknowledge_package_source_change
    package_source_reason = (package_source_change_acknowledgement_reason or "").strip()
    if package_source_acknowledged and not package_source_reason:
        raise HTTPException(
            status_code=422,
            detail="A reason is required to acknowledge a package folder that changed after its import.",
        )
    if package_source_gated:
        _refuse_unless_shown(
            PACKAGE_SOURCE_GATE,
            package_source_change_concerns_fingerprint,
            package_source_refusal,
            package_source_concerns,
        )
    # Unreviewed-findings gate (REQ-TRACE-016, TF-06 H1): each repeat locus and Paraphase region
    # with an abnormal call and no review, which the analyst acknowledges with a reason. Its
    # concerns are the record's own list, which holds no time.
    unreviewed = list(snapshot_body[UNREVIEWED_FINDINGS_SECTION])
    unreviewed_concerns = {"unreviewed_findings": unreviewed}
    unreviewed_refusal = {
        "message": (
            f"{len(unreviewed)} repeat locus/loci or Paraphase region(s) hold an abnormal call "
            "without a review: "
            + "; ".join(unreviewed_finding_names(unreviewed))
            + ". Review them, or acknowledge with a reason to sign out anyway."
        ),
        **unreviewed_concerns,
    }
    if unreviewed and not acknowledge_unreviewed_findings:
        raise _gate_refusal(UNREVIEWED_GATE, unreviewed_refusal, unreviewed_concerns)
    unreviewed_acknowledged = bool(unreviewed) and acknowledge_unreviewed_findings
    unreviewed_reason = (unreviewed_findings_acknowledgement_reason or "").strip()
    if unreviewed_acknowledged and not unreviewed_reason:
        raise HTTPException(
            status_code=422,
            detail="A reason is required to acknowledge findings without a review.",
        )
    if unreviewed:
        _refuse_unless_shown(
            UNREVIEWED_GATE,
            unreviewed_findings_concerns_fingerprint,
            unreviewed_refusal,
            unreviewed_concerns,
        )

    # Per-family advisory lock: makes version selection + chain-head read + insert
    # atomic for this family (also closes a latent version race). Transaction-scoped;
    # released on the commit/rollback below.
    # Partition the chain on the IMMUTABLE family_identifier (not the mutable family_id,
    # which an ON DELETE SET NULL cascade nulls), so a deleted family's signed history
    # stays verifiable. One family ID can name several family rows over time (a family
    # deleted and made again under its ID): the lock, the chain and the version numbers
    # (_next_version) are the family ID's, so the version order is the chain's order.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"rs:{context.family_id}"},
    )
    prev_hash = (
        await session.execute(
            text(
                "SELECT row_hash FROM report_signouts "
                "WHERE family_identifier IS NOT DISTINCT FROM :fident "
                "ORDER BY version DESC LIMIT 1"
            ),
            {"fident": context.family_id},
        )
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
            acknowledged_drift=bool(drifted_count) and acknowledge_drift,
            drift_acknowledgement_reason=drift_reason if (drifted_count and acknowledge_drift) else None,
            acknowledged_qc=qc_blocks and acknowledge_qc,
            qc_acknowledgement_reason=qc_reason if (qc_blocks and acknowledge_qc) else None,
            acknowledged_import_incomplete=import_acknowledged,
            import_incomplete_acknowledgement_reason=import_reason if import_acknowledged else None,
            acknowledged_package_source_change=package_source_acknowledged,
            package_source_change_acknowledgement_reason=(
                package_source_reason if package_source_acknowledged else None
            ),
            acknowledged_unreviewed_findings=unreviewed_acknowledged,
            unreviewed_findings_acknowledgement_reason=unreviewed_reason if unreviewed_acknowledged else None,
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
        content_hash = _canonical_hash(snapshot)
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
    gaps = snapshot_gaps(snapshot_body)
    # The analysis the record closes, named on the trail as the record names it (none: a family
    # that holds no analysis, signed out whole).
    signed_analysis = snapshot_body["analysis_type"]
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
            f"Report{analysis_words} signed out (v{version}, report code {code}) — "
            f"{len(snapshot_body['reported_variants'])} "
            f"reported variant(s), "
            f"{len(snapshot_body['reported_structural_variants'])} reported structural "
            f"variant(s){', drift acknowledged' if snapshot['acknowledged_drift'] else ''}"
            f"{', QC override acknowledged' if snapshot['acknowledged_qc'] else ''}"
            f"{', incomplete import acknowledged' if import_acknowledged else ''}"
            f"{', changed package folder acknowledged' if package_source_acknowledged else ''}"
            f"{', package source files archived' if package_source_archived else ''}"
            f"{', findings without a review acknowledged' if unreviewed_acknowledged else ''}"
            f"{f', {len(gaps)} part(s) not captured' if gaps else ''}"
        ),
        after={
            "version": version,
            # The analysis the record closes (snapshot.analysis_type).
            "analysis_type": signed_analysis,
            "content_hash": content_hash,
            # The code the EPD report quotes for this record (report_code.py).
            "report_code": code,
            "software_version": snapshot_body["software"]["version"],
            "git_sha": snapshot_body["software"]["git_sha"],
            "reported_count": len(snapshot_body["reported_variants"]),
            "reported_structural_count": len(snapshot_body["reported_structural_variants"]),
            # The repeat and Paraphase reviews the record marks reported.
            "reported_finding_count": sum(
                1
                for section in (REPEAT_REVIEWS_SECTION, PARAPHASE_REVIEWS_SECTION)
                for entry in snapshot_body[section]
                if entry.get("reported")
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
            "import_incomplete": import_incomplete,
            "import_unfinished": import_unfinished,
            "acknowledged_import_incomplete": import_acknowledged,
            "import_incomplete_acknowledgement_reason": snapshot[
                "import_incomplete_acknowledgement_reason"
            ],
            # The change after its import of each package folder the family's data came from
            # ([]: each as imported), and the override of that gate.
            "package_source_changes": package_source_changes,
            "acknowledged_package_source_change": package_source_acknowledged,
            "package_source_change_acknowledgement_reason": snapshot[
                "package_source_change_acknowledgement_reason"
            ],
            # The abnormal repeat and Paraphase calls without a review, as the gate listed them,
            # and its override.
            "unreviewed_findings": unreviewed,
            "acknowledged_unreviewed_findings": unreviewed_acknowledged,
            "unreviewed_findings_acknowledgement_reason": snapshot[
                "unreviewed_findings_acknowledgement_reason"
            ],
            # The fingerprint of the concerns each acknowledgement covered, which its dialog
            # showed: the concerns the record froze, which the sign-out checked
            # against it (None: that gate held nothing to acknowledge).
            "drift_concerns_fingerprint": (
                concerns_fingerprint(DRIFT_GATE, drift_concerns) if snapshot["acknowledged_drift"] else None
            ),
            "qc_concerns_fingerprint": (
                concerns_fingerprint(QC_GATE, qc_concerns) if snapshot["acknowledged_qc"] else None
            ),
            "import_incomplete_concerns_fingerprint": (
                concerns_fingerprint(IMPORT_GATE, import_concerns) if import_acknowledged else None
            ),
            "package_source_change_concerns_fingerprint": (
                concerns_fingerprint(PACKAGE_SOURCE_GATE, package_source_concerns)
                if package_source_acknowledged
                else None
            ),
            "unreviewed_findings_concerns_fingerprint": (
                concerns_fingerprint(UNREVIEWED_GATE, unreviewed_concerns)
                if unreviewed_acknowledged
                else None
            ),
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
        # Surface the frozen identity at top level so the POST response matches the
        # GET list/detail contract (which extracts it from the JSONB snapshot).
        "software_version": snapshot_body["software"]["version"],
        "git_sha": snapshot_body["software"]["git_sha"],
        "drift_acknowledged": snapshot["acknowledged_drift"],
        "drift_acknowledgement_reason": snapshot["drift_acknowledgement_reason"],
        "import_incomplete_failed_datasets": (
            import_incomplete.get("failed_datasets") if import_incomplete is not None else None
        ),
        "import_incomplete_job_id": (
            import_incomplete.get("job_id") if import_incomplete is not None else None
        ),
        "import_incomplete_acknowledged": import_acknowledged,
        "import_incomplete_acknowledgement_reason": snapshot[
            "import_incomplete_acknowledgement_reason"
        ],
        "unreviewed_findings_acknowledged": unreviewed_acknowledged,
        "unreviewed_findings_acknowledgement_reason": snapshot[
            "unreviewed_findings_acknowledgement_reason"
        ],
        "snapshot": snapshot,
        # As a detail read returns it: what the new record could not capture.
        "not_captured": gaps,
    }


async def list_report_signouts(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    rows = (
        await session.execute(
            text(
                """
                SELECT version, signed_out_by, signed_out_at, content_hash, family_identifier,
                       snapshot->>'analysis_type' AS analysis_type,
                       snapshot->'software'->>'version' AS software_version,
                       snapshot->'software'->>'git_sha'  AS git_sha,
                       snapshot->'sample_qc'->>'overall_status' AS qc_status,
                       (snapshot->>'acknowledged_qc')::boolean   AS qc_acknowledged,
                       snapshot->>'qc_acknowledgement_reason'    AS qc_acknowledgement_reason,
                       (snapshot->>'acknowledged_drift')::boolean AS drift_acknowledged,
                       snapshot->>'drift_acknowledgement_reason' AS drift_acknowledgement_reason,
                       snapshot->'import_incomplete'->'failed_datasets'
                           AS import_incomplete_failed_datasets,
                       snapshot->'import_incomplete'->>'job_id' AS import_incomplete_job_id,
                       (snapshot->>'acknowledged_import_incomplete')::boolean
                           AS import_incomplete_acknowledged,
                       snapshot->>'import_incomplete_acknowledgement_reason'
                           AS import_incomplete_acknowledgement_reason,
                       (snapshot->>'acknowledged_unreviewed_findings')::boolean
                           AS unreviewed_findings_acknowledged,
                       snapshot->>'unreviewed_findings_acknowledgement_reason'
                           AS unreviewed_findings_acknowledgement_reason
                FROM report_signouts
                WHERE family_id = CAST(:family_uuid AS uuid)
                ORDER BY version DESC
                """
            ),
            {"family_uuid": context.family_uuid},
        )
    ).mappings().all()
    signouts = [_serialize_signout(dict(row)) for row in rows]
    # Each analysis is signed out on its own: its latest version, in the order of the analyses
    # (a record of no analysis first).
    latest_per_analysis: dict[str | None, dict[str, Any]] = {}
    for signout in signouts:
        latest_per_analysis.setdefault(signout.get("analysis_type"), signout)
    return {
        "family_id": context.family_id,
        "latest": signouts[0] if signouts else None,
        "latest_per_analysis": [
            latest_per_analysis[key] for key in sorted(latest_per_analysis, key=lambda key: (key is not None, key or ""))
        ],
        "signouts": signouts,
    }


async def get_report_signout(
    session: AsyncSession,
    *,
    family_id: str,
    version: int,
    user: CurrentUser,
    project_id: str | None = None,
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    row = (
        await session.execute(
            text(
                """
                SELECT version, signed_out_by, signed_out_at, content_hash, snapshot,
                       snapshot->>'analysis_type' AS analysis_type,
                       family_identifier,
                       snapshot->'software'->>'version' AS software_version,
                       snapshot->'software'->>'git_sha'  AS git_sha,
                       snapshot->'sample_qc'->>'overall_status' AS qc_status,
                       (snapshot->>'acknowledged_qc')::boolean   AS qc_acknowledged,
                       snapshot->>'qc_acknowledgement_reason'    AS qc_acknowledgement_reason,
                       (snapshot->>'acknowledged_drift')::boolean AS drift_acknowledged,
                       snapshot->>'drift_acknowledgement_reason' AS drift_acknowledgement_reason,
                       snapshot->'import_incomplete'->'failed_datasets'
                           AS import_incomplete_failed_datasets,
                       snapshot->'import_incomplete'->>'job_id' AS import_incomplete_job_id,
                       (snapshot->>'acknowledged_import_incomplete')::boolean
                           AS import_incomplete_acknowledged,
                       snapshot->>'import_incomplete_acknowledgement_reason'
                           AS import_incomplete_acknowledgement_reason,
                       (snapshot->>'acknowledged_unreviewed_findings')::boolean
                           AS unreviewed_findings_acknowledged,
                       snapshot->>'unreviewed_findings_acknowledgement_reason'
                           AS unreviewed_findings_acknowledgement_reason
                FROM report_signouts
                WHERE family_id = CAST(:family_uuid AS uuid) AND version = :version
                """
            ),
            {"family_uuid": context.family_uuid, "version": version},
        )
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Sign-out version not found")
    record = dict(row)
    # Served as the object it was verified as, even from a driver that hands back text.
    record["snapshot"] = _as_snapshot(record["snapshot"])
    # Re-verify the stored content hash against the snapshot on read (tamper-evidence).
    # A mismatch means the immutable snapshot was altered out-of-band; surface it as a
    # non-fatal flag — the record must still be returned so an auditor can inspect it.
    recomputed = _canonical_hash(record["snapshot"])
    record["verified"] = recomputed == record["content_hash"]
    if not record["verified"]:
        # Every field names the stored record, never the request: the version is the row's.
        logger.error(
            "report_signout content hash mismatch on read (possible tampering)",
            extra={
                "family_uuid": context.family_uuid,
                "signout_version": record["version"],
                "stored_content_hash": record["content_hash"],
                "recomputed_content_hash": recomputed,
            },
        )
    detail = _serialize_signout(record)
    # The report page renders a signed version from its snapshot alone, so it must be able
    # to say what that record lacks — for any version, not only the latest.
    detail["not_captured"] = snapshot_gaps(record["snapshot"])
    return detail


async def find_report_signout_by_code(
    session: AsyncSession, *, code: str, user: CurrentUser
) -> dict[str, Any]:
    """The signed record a report code names, for a user who may open its family.

    The EPD report refers to the signed record by its code; this finds it again. A string
    that is not a report code (a symbol mistyped, two swapped, a letter a code never holds)
    is refused with 422 and says so: that is read from the string alone. A well-formed code
    that no record has, and one whose record's family is outside the caller's projects or
    has been deleted, all get the same 404, so a code tells nobody whether a record exists
    outside their projects (REQ-SEC-001); the audit row names the hidden one.
    """
    try:
        parsed = parse_report_code(code)
    except ReportCodeError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "report_code_invalid", "message": error_text(exc)},
        ) from exc
    records = await _report_code_records(
        session, version=parsed.version, hash_symbols=parsed.hash_part, code=parsed.code
    )
    if not records:
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    record = records[0]
    family_identifier = record.get("family_identifier")
    if not record.get("family_uuid") or not family_identifier:
        # The family was deleted: its signed history stays, but nobody opens it through it.
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    try:
        context = await build_family_metadata_context(
            session, family_identifier=family_identifier, user=user
        )
    except RecordNotVisible as exc:
        raise RecordNotVisible(exc.kind, _UNKNOWN_REPORT_CODE) from exc
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE) from exc
    if context.family_uuid != record["family_uuid"]:
        # A family made since under the identifier of a deleted one does not own its record.
        raise HTTPException(status_code=404, detail=_UNKNOWN_REPORT_CODE)
    return {
        "report_code": parsed.code,
        "family_id": context.family_id,
        "version": record["version"],
        "signed_out_at": record["signed_out_at"],
        "signed_out_by": record["signed_out_by"],
        "content_hash": record["content_hash"],
    }


# The snapshot sections that make up the report's clinical content. The build identity
# ("software") is left out on purpose: a newer build over identical content has not
# changed what was signed. The per-sign-out fields (version, signer, timestamp,
# acknowledgements) are not report content either. The import state is: a family
# re-imported since sign-out, completing it or leaving it incomplete, no longer holds the
# data that was signed.
REPORT_CONTENT_SECTIONS = (
    "assembly",
    "modules",
    REPORTED_VARIANTS_SECTION,
    REPORTED_STRUCTURAL_SECTION,
    "drift",
    STRUCTURAL_DRIFT_SECTION,
    "sample_qc",
    "sequencing_qc",
    "import_incomplete",
    "import_unfinished",
    "package_source_changes",
    # The repeat and Paraphase reviews, their drift, and the abnormal calls without a review
    # (finding_review_pg).
    REPEAT_REVIEWS_SECTION,
    PARAPHASE_REVIEWS_SECTION,
    FINDING_DRIFT_SECTION,
    UNREVIEWED_FINDINGS_SECTION,
    # What the analysis looked at (signed_record_sections): the variant descriptions, the
    # gene panels applied, the reference-data releases, the repeat expansions, the
    # Paraphase results, the coverage tracks, the delivered package and its corrections at
    # intake and, in a PGT family, the embryo calls, in a monogenic NIPT family, the NIPT
    # results.
    *(section.key for section in RECORD_SECTIONS),
)
# Each section is compared whole. A section of one application (the PGT embryo calls, the
# NIPT results) that neither the record nor the family's current data holds is no section of
# this family and is not compared. The record's statement of what it is ("record_statement")
# is not report content either: it is the same sentence for every record of one build.


def _section_fingerprint(value: Any) -> str:
    # Normalise through the JSON encoding the stored snapshot went through, so a value
    # read back from JSONB and a freshly built one compare equal when unchanged.
    return _canonical_hash(json.loads(json.dumps(value, default=str)))


# The keys of a package folder's change that say who found it and when, not what changed: a
# change a sign-out's own check found, which the watcher then finds as it was, is the same change.
_PACKAGE_SOURCE_FINDING_KEYS = frozenset({"detected_at", "found_at_sign_out"})


def _comparable(section: str, value: Any) -> Any:
    """A section as the sign-out check compares it: the package folder's change without who
    found it and when; every other section whole."""
    if section == "package_source_changes" and isinstance(value, list):
        return [
            {key: item for key, item in change.items() if key not in _PACKAGE_SOURCE_FINDING_KEYS}
            if isinstance(change, Mapping)
            else change
            for change in value
        ]
    return value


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
    version; on that version, whether the family's data changed since. This
    rebuilds the snapshot body and compares it, section by section and each section whole,
    with the frozen one: a section that differs, or that only one of the two holds, is
    changed. A section of one application that neither holds (``pgt_analysis`` of a family
    without an embryo, or of a monogenic NIPT family whose embryo, its fetus, has no haplotype
    blocks; ``nipt`` of a family that is no monogenic NIPT family) is not compared. Both
    snapshots are of the analysis's own data (``signout_scope``), its annotation manifest
    included, so a change to another analysis's leaves its check matching.
    """
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    checked_at = datetime.now(timezone.utc)
    analysis = resolve_signout_analysis(
        await family_signout_analyses(session, context.family_uuid), analysis_type
    )
    # The analysis's latest record (each analysis is signed out on its own, in one series of
    # versions per family).
    row = (
        await session.execute(
            text(
                """
                SELECT version, content_hash, snapshot
                FROM report_signouts
                WHERE family_id = CAST(:family_uuid AS uuid)
                  AND snapshot ->> 'analysis_type' IS NOT DISTINCT FROM CAST(:analysis AS text)
                ORDER BY version DESC
                LIMIT 1
                """
            ),
            {"family_uuid": context.family_uuid, "analysis": analysis},
        )
    ).mappings().first()
    if row is None:
        return {
            "family_id": context.family_id,
            "analysis_type": analysis,
            "version": None,
            "content_hash": None,
            "matches": None,
            "changed_sections": [],
            "not_captured": [],
            "checked_at": checked_at,
        }
    signed = _as_snapshot(row["snapshot"]) or {}
    current = (
        await build_report_snapshot(
            session, family_id=family_id, user=user, project_id=project_id, analysis_type=analysis
        )
    ).model_dump(mode="json")
    changed: list[str] = []
    for section in REPORT_CONTENT_SECTIONS:
        signed_value = signed.get(section)
        current_value = current.get(section)
        if signed_value is None and current_value is None:
            # Another application's section (the PGT embryo calls of a family without an
            # embryo or of a NIPT family's fetus, the NIPT results of a family that is no
            # NIPT family): nothing to compare.
            continue
        if (
            signed_value is None
            or current_value is None
            or _section_fingerprint(_comparable(section, signed_value))
            != _section_fingerprint(_comparable(section, current_value))
        ):
            changed.append(section)
    return {
        "family_id": context.family_id,
        "analysis_type": analysis,
        "version": row["version"],
        "content_hash": row["content_hash"],
        "matches": not changed,
        "changed_sections": changed,
        "not_captured": snapshot_gaps(signed),
        "checked_at": checked_at,
    }


async def verify_report_signout_chain(
    session: AsyncSession, family_identifier: str
) -> ChainVerification:
    """Re-walk a family's report-signout hash chain AND re-verify each row's content
    hash against its snapshot; report whether the signed-report history is intact.

    Partitioned on the immutable ``family_identifier`` so a family's signed history
    stays verifiable after the family row is deleted (the cascade nulls ``family_id``). A
    family made again under the ID signs on the same chain, its versions numbered on from
    the deleted family's (:func:`_next_version`), so the walk covers both, in version order.
    Every sign-out of the family ID is on it: one without a ``row_hash`` does not verify.
    """
    rows = [
        dict(row)
        for row in (
            await session.execute(
                text(
                    "SELECT version, version::text AS id, content_hash, signed_out_at, "
                    "signed_out_by, family_identifier, snapshot, row_hash, prev_hash "
                    "FROM report_signouts "
                    "WHERE family_identifier IS NOT DISTINCT FROM :fident "
                    "ORDER BY version ASC"
                ),
                {"fident": family_identifier},
            )
        )
        .mappings()
        .all()
    ]
    result = verify_chain(rows, _signout_chain_payload)
    if not result.verified:
        return result
    for position, row in enumerate(rows, start=1):
        if _canonical_hash(_as_snapshot(row["snapshot"])) != row["content_hash"]:
            return ChainVerification(
                False,
                position,
                str(row["version"]),
                "content_hash does not match snapshot (snapshot tampered)",
            )
    return result
