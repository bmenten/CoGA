"""Pure concern extraction, gate refusal messaging, and snapshot helpers for report sign-out."""

from __future__ import annotations

import dataclasses
from typing import Any, Iterable, Iterator, Mapping, Sequence, Union

from ..schemas.signed_record import (
    ReportSnapshotBody,
    SnapshotImportIncomplete,
    SnapshotPackageSourceChange,
    SnapshotUnfinishedImport,
)
from ..schemas.signed_record_qc import (
    SnapshotFetalSexCheck,
    SnapshotMendelianCheck,
    SnapshotNiptCategoryQc,
    SnapshotPaternityCheck,
    SnapshotRelatednessCheck,
    SnapshotSampleQc,
    SnapshotSexCheck,
)
from .annotation_manifest_service import UNAVAILABLE_MODULE_VERSION
from .classification_drift_service import NOTED
from .family_analysis_types import analysis_type_of
from .family_package_flags import (
    MARK_ANALYSIS_KEY,
    analysis_import_flag,
    is_whole_family_entry,
    read_unfinished_entries,
)
from .family_package_marks import unfinished_entry_writer
from .family_package_records import analysis_data_words, analysis_label
from .hash_chain import canonical_timestamp
from .nipt import CONVENTIONAL_NIPT_ANALYSIS_TYPE
from .signout_gates import (
    DRIFT_GATE_SPEC,
    IMPORT_GATE_SPEC,
    PACKAGE_SOURCE_GATE_SPEC,
    QC_GATE_SPEC,
    UNREVIEWED_GATE_SPEC,
    GateEvaluationInput,
)
from .pedigree_relationships import SAME_INDIVIDUAL_RELATION
from .sample_integrity_qc import (
    MIN_MATERNAL_TRANSMISSION_SITES,
    MIN_MENDEL_SITES,
    MIN_RELATEDNESS_SITES,
    SampleIntegrityReport,
    paternity_unverifiable,
)
from .signed_record_cnipt import cnipt_signout_concerns
from .signed_record_nipt import nipt_signout_concerns
from .signed_record_sections import record_section_gaps
from .signout_scope import SignoutScope
from .unfinished_reviews import unfinished_reviews_message

_QC_BLOCKING_STATUSES = {"fail"}
# The recorded relationships whose reading confirms who a sample is: an unrelated person in
# the sample's place fails each of them.
_ANCHORING_RELATIONSHIPS = frozenset({"parent-child", "sibling", "second-degree", SAME_INDIVIDUAL_RELATION})
# The relationships the pedigree asserts, which gate when they could not be read. A true
# third-degree relative, or one of unknown degree, can read as unrelated: there an unrelated
# reading warns, and the pair anchors no sample.
_ASSERTED_RELATIONSHIPS = _ANCHORING_RELATIONSHIPS | {"third-degree", "relative"}


def _signout_chain_payload(row: dict[str, Any]) -> dict[str, Any]:
    """Immutable identity a report_signouts row's hash chain binds. Excludes the FK
    columns the SET-NULL carve-out may null (family_id/signed_out_by_id); content_hash
    already binds the snapshot, so the snapshot itself is not re-serialised here."""
    signed_out_at = row["signed_out_at"]
    return {
        "version": row["version"],
        "content_hash": row["content_hash"],
        "signed_out_at": canonical_timestamp(signed_out_at),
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


def _sample_named(check: SnapshotSexCheck) -> str:
    return f"Sample {check.sample_id}"


def _pair_named(check: SnapshotRelatednessCheck) -> str:
    return f"Samples {check.sample_a} and {check.sample_b}"


def _child_named(check: SnapshotMendelianCheck) -> str:
    parents = [parent for parent in check.parents if parent]
    return f"Sample {check.child} (child of {_join_ids(parents)})" if parents else f"Sample {check.child}"


def _father_named(check: SnapshotPaternityCheck) -> str:
    return f"Sample {check.father} (father)"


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


# A Sample-QC check, each with a verdict and a message (``sample_integrity_qc``).
_QcCheck = Union[
    SnapshotSexCheck,
    SnapshotRelatednessCheck,
    SnapshotMendelianCheck,
    SnapshotPaternityCheck,
    SnapshotFetalSexCheck,
    SnapshotNiptCategoryQc,
]


def _qc_checks(qc: SnapshotSampleQc) -> Iterator[tuple[_QcCheck, str | None, str]]:
    """Each Sample-QC check, in the order the Sample QC page lists them, with what names its
    subject and what it is called. Fetal sex and the category distribution are read from the
    cfDNA as a whole: their checks hold no sample to name."""
    for sex_check in qc.sex_checks:
        yield sex_check, _sample_named(sex_check), "Sex check"
    for relatedness_check in qc.relatedness_checks:
        yield relatedness_check, _pair_named(relatedness_check), "Relatedness check"
    for mendelian_check in qc.mendelian_checks:
        yield mendelian_check, _child_named(mendelian_check), "Mendelian check"
    if qc.paternity_check is not None:
        yield qc.paternity_check, _father_named(qc.paternity_check), "NIPT paternity check"
    if qc.fetal_sex_check is not None:
        yield qc.fetal_sex_check, None, "NIPT fetal-sex check"
    if qc.category_qc_check is not None:
        yield qc.category_qc_check, None, "NIPT category-distribution check"


def _qc_failure_summary(
    qc: SnapshotSampleQc, nipt_failed: list[str], cnipt_concerns: list[str]
) -> dict[str, Any]:
    """Compact summary of the concerning QC checks, for the 409 acknowledge prompt, each
    naming its sample, pair or child; then the NIPT quality checks that failed and the
    conventional NIPT's concerns."""
    messages = [
        _named(subject, check.message)
        for check, subject, _kind in _qc_checks(qc)
        if check.status in ("warn", "fail") and check.message
    ]
    messages.extend(nipt_failed)
    messages.extend(cnipt_concerns)
    return {
        "overall_status": qc.overall_status,
        "application_label": qc.application_label,
        "messages": messages,
    }


def _failed_qc_checks(qc: SnapshotSampleQc) -> list[str]:
    """The Sample-QC checks that failed (a detected mismatch), each named as the gate lists
    it. One without a message of its own is listed all the same, by what it is: no failure
    is left out of the list the sign-out dialog shows."""
    return [
        _named(subject, check.message or f"{kind} failed.")
        for check, subject, kind in _qc_checks(qc)
        if check.status == "fail"
    ]


def _warning_qc_checks(qc: SnapshotSampleQc, unverifiable: list[str]) -> list[str]:
    """The Sample-QC checks that warn, each named as the gate lists it, but for those that
    are among the checks that could not run (``unverifiable``, named the same way): each
    concern is listed once, in its own group. A warning does not gate on its own."""
    could_not_run = set(unverifiable)
    warnings: list[str] = []
    for check, subject, _kind in _qc_checks(qc):
        if check.status == "warn" and check.message:
            named = _named(subject, check.message)
            if named not in could_not_run:
                warnings.append(named)
    return warnings


def _nipt_failed_checks(body: ReportSnapshotBody) -> list[str]:
    """The NIPT quality checks of a NIPT family's record that failed (no fetal-fraction
    estimate, too few expected fetal reads or a QC gate on the provisional bound, fetal-sex
    signals that disagree, male DNA given as the maternal plasma, no diagnostic gene panel, a
    diagnostic candidate list that may be incomplete),
    each as the gate lists it. A NIPT family is signed out with its NIPT results, and a check that
    failed gates the sign-out like a failed Sample QC check; [] for any other family."""
    return [_named(subject, message) for subject, message in nipt_signout_concerns(body.nipt)]


def _cnipt_concerns(body: ReportSnapshotBody) -> list[str]:
    """What of a conventional NIPT family's record gates the sign-out (signed_record_cnipt): a
    maternal plasma without a result, a result that rests on provisional bounds QA has not set,
    and a conventional NIPT's record that froze no result, each as the gate lists it. Signed out
    with its cNIPT results, the family is gated by them like a failed Sample QC check, under the
    same acknowledgement; [] for any other family."""
    of_cnipt = analysis_type_of(body.analysis_type) == CONVENTIONAL_NIPT_ANALYSIS_TYPE
    return [_named(subject, message) for subject, message in cnipt_signout_concerns(body.cnipt, of_cnipt=of_cnipt)]


def _unverifiable_swap_checks(qc: SnapshotSampleQc) -> list[str]:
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
    for relatedness in qc.relatedness_checks:
        if (
            relatedness.expected_relationship in _ASSERTED_RELATIONSHIPS
            and relatedness.informative_sites < MIN_RELATEDNESS_SITES
        ):
            reasons.append(
                _named(
                    _pair_named(relatedness),
                    relatedness.message
                    or f"Relatedness (expected {relatedness.expected_relationship}) could not be verified.",
                )
            )
    # Mendelian checks are only generated for asserted child+parent(s), so any with too
    # few informative sites is an unverifiable asserted trio — distinct from an elevated
    # but measurable error rate, which is a ran-and-concerning "warn" we leave alone.
    for mendelian in qc.mendelian_checks:
        if mendelian.informative_sites < MIN_MENDEL_SITES:
            reasons.append(
                _named(_child_named(mendelian), mendelian.message or "Mendelian consistency could not be verified.")
            )
    paternity = qc.paternity_check
    if paternity is not None and paternity_unverifiable(
        hom_alt_informative=paternity.hom_alt_transmitted + paternity.hom_alt_not_transmitted,
        het_informative=paternity.het_transmitted + paternity.het_not_transmitted,
    ):
        reasons.append(
            _named(
                _father_named(paternity),
                paternity.message
                or "NIPT paternity could not be verified (too few paternal-informative sites).",
            )
        )
    category = qc.category_qc_check
    if category is not None and category.maternal_informative < MIN_MATERNAL_TRANSMISSION_SITES:
        reasons.append(
            (category.message if category.status != "pass" and category.message else None)
            or "NIPT maternal lineage could not be verified (too few maternal-informative "
            "sites) — possible wrong mother."
        )

    # Samples anchored by a relatedness edge an unrelated person fails
    # (``_ANCHORING_RELATIONSHIPS``) or by a Mendelian edge have their identity covered
    # there. Sex is the ONLY identity signal for a sample with no such edge (the
    # single/couple profiles, or a relative of the third or of unknown degree), so a sex
    # call that could not be made for such a sample — the sample absent from its callset,
    # or no usable chrX — is an otherwise-ungated swap gap. (A sex MISmatch already rolls
    # up to "fail".)
    anchored: set[str] = set()
    for relatedness in qc.relatedness_checks:
        if relatedness.expected_relationship in _ANCHORING_RELATIONSHIPS:
            anchored.update((relatedness.sample_a, relatedness.sample_b))
    for mendelian in qc.mendelian_checks:
        anchored.add(mendelian.child)
        anchored.update(mendelian.parents)
    for sex_check in qc.sex_checks:
        if sex_check.inferred_sex == "indeterminate" and sex_check.sample_id not in anchored:
            reasons.append(
                _named(
                    _sample_named(sex_check),
                    sex_check.message
                    or "Sex/identity could not be verified, and no relatedness check anchors this sample.",
                )
            )

    # NIPT integrity rests entirely on the cfDNA paternity + category-QC checks. If
    # NEITHER ran — the maternal/paternal trio could not be resolved, or the cfDNA
    # analysis failed — a prenatal report would otherwise sign out with no identity
    # evidence at all (the checks are None and nothing rolls up to "fail").
    if qc.application == "nipt" and qc.paternity_check is None and qc.category_qc_check is None:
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
    ``family_package_flags.analysis_import_flag``): of one of the family's analyses, the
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
    another shape (``family_package_flags.read_import_flag``)."""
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



def frozen_unfinished_entries(raw: Any, scope: SignoutScope) -> dict[str, SnapshotUnfinishedImport]:
    """The family's stored ``import_unfinished`` map (``raw``) as a sign-out of ``scope``
    freezes it: each entry of the analysis signed out or of no analysis
    (``SignoutScope.holds_mark``), by its key, and each entry a failed overwrite's restore
    left, whichever analysis's import it was: the restore rewrote the whole family's rows.

    Frozen: its job, when it began (``at``), the analysis it is of (``analysis_type``: an
    import's package record, None for an upload's or a deletion's mark), its datasets and
    those it finished, sorted for a stable hash; and ``whole_family`` true for a restore's
    entry (``family_package_flags.whole_family_entry``), so the gate, its dialog and
    the signed record describe it as that restore, not as an import that stopped. Only then
    is the key set. Raises ``ImportMarkShapeError`` for an entry in another shape
    (``family_package_flags.read_unfinished_entries``)."""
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


def _unfinished_import_clause(entry: SnapshotUnfinishedImport, key: str = "") -> str:
    """One unfinished import, as the gate message names it, with the analysis it was of. An
    entry a single-file upload, or a deletion of the family's data, left is named for what
    wrote it, which its key says (``family_package_marks.unfinished_entry_writer``):
    the snapshot freezes the key with the entry."""
    when = f" ({entry.at})"
    pending = [name for name in entry.datasets if name not in entry.finished_datasets]
    writer = unfinished_entry_writer(key)
    if writer != "import":
        what = "a single-file upload" if writer == "upload" else "a deletion of this family's data"
        what += f"{when} did not finish"
        if pending:
            what += f", so {', '.join(pending)} may be partly written or missing"
        return f"{what}."
    job_id = entry.job_id
    if entry.whole_family:
        # A failed overwrite whose restore did not finish: it rewrites the family's rows table
        # by table, whichever import or upload wrote them.
        what = (
            f"{_import_words(entry.analysis_type)}{when} failed, and putting this "
            "family's data back did not finish"
        )
        if pending:
            what += (
                f", so {', '.join(pending)} may be partly written or missing, whichever import or "
                f"upload wrote {'it' if len(pending) == 1 else 'them'}"
            )
        return f"{what}." + (f" Import job {job_id} records its failure." if job_id else "")
    what = f"{_import_words(entry.analysis_type)}{when} stopped before it finished"
    if pending:
        what += f", so {', '.join(pending)} may be partly written or missing"
        if entry.finished_datasets:
            what += f" ({', '.join(entry.finished_datasets)} had finished)"
    return f"{what}." + (f" Import job {job_id} records how far it got." if job_id else "")


def _import_gate_message(
    state: SnapshotImportIncomplete | None,
    unfinished: Mapping[str, SnapshotUnfinishedImport] | None = None,
) -> str:
    stopped = sorted((unfinished or {}).items(), key=lambda item: (item[1].at, item[1].job_id or ""))
    findings: list[str] = []
    if state is not None:
        failed = list(state.failed_datasets)
        when = f" ({state.at})"
        if failed:
            named = [_failed_dataset_words(name, state.failed_analysis_types.get(name) or ()) for name in failed]
            what = f"the package import{when} failed for {', '.join(named)}"
            if state.imported_datasets:
                what += f" ({', '.join(state.imported_datasets)} did import)"
        else:
            what = (
                f"a package import{when} did not complete, and which datasets it left out "
                "was not recorded"
            )
        by_job: dict[str, list[str]] = {}
        without_job: list[str] = []
        for name in failed:
            job_of_failure = state.failed_jobs.get(name)
            if job_of_failure:
                by_job.setdefault(job_of_failure, []).append(name)
            else:
                without_job.append(name)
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
        elif state.job_id:
            job = f" Each dataset's error is recorded in import job {state.job_id}."
        else:
            job = ""
        findings.append(f"{what}. The report may lack data from what failed.{job}")
    findings.extend(_unfinished_import_clause(entry, key) for key, entry in stopped)
    writers = {unfinished_entry_writer(key) for key, _entry in stopped}
    remedies: list[str] = []
    if any(entry.whole_family for _key, entry in stopped):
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



def _count_phrase(count: int | None, noun: str) -> str | None:
    return f"{count} {noun}" if count else None


def _package_source_gate_message(change: SnapshotPackageSourceChange) -> str:
    folder = f" ({change.folder})" if change.folder else ""
    data = analysis_data_words(change.analysis_type)
    found = (
        " This sign-out's own check of the folder found it; the import watcher has not yet."
        if change.found_at_sign_out
        else ""
    )
    if change.kind == "gone":
        return (
            f"The package folder {data} was imported from{folder} is gone, or cannot "
            "be read, since its import: the source files CoGA serves from it (the read files IGV "
            "shows, the signal tracks and the QC report) are no longer available. Put the folder "
            "back as it was imported, or, if it was archived on purpose, have a superuser confirm "
            "it as archived in Deliveries, or acknowledge with a reason to sign out anyway."
            f"{found}"
        )
    if change.listed:
        parts = [
            part
            for part in (
                _count_phrase(change.added_count, "file(s) added"),
                _count_phrase(change.removed_count, "removed"),
                _count_phrase(change.changed_count, "changed in size or time"),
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


def _package_source_concerns(changes: Sequence[SnapshotPackageSourceChange]) -> dict[str, Any]:
    """What the gate of the changed package folders lists: each change, as gating, without when
    it was found."""
    return {
        "package_source_changes": [change.model_dump(mode="json", exclude={"detected_at"}) for change in changes]
    }


# What a drift entry holds of the review rather than of its drift: who classified it last, and
# when. A condition named for a drifted classification changes them; its drift stays.
_CLASSIFIER = {"classified_by", "classified_at"}


def _drift_concerns(body: ReportSnapshotBody) -> dict[str, Any]:
    """The classifications the drift gate lists, the small variants' and the SVs'/CNVs' apart,
    each as the snapshot freezes it but for who classified it last and when; a ``noted``
    small-variant entry is frozen and not listed. The repeat and Paraphase reviews whose
    frozen calls are no longer the family's (REQ-TRACE-015) hold no time of their review."""
    return {
        "drifted": [
            entry.model_dump(mode="json", exclude=_CLASSIFIER)
            for entry in body.drift.drifted
            if entry.status != NOTED
        ],
        "structural_drifted": [
            entry.model_dump(mode="json", exclude=_CLASSIFIER) for entry in body.structural_drift.drifted
        ],
        "finding_drifted": [entry.model_dump(mode="json") for entry in body.finding_review_drift.drifted],
    }


def _import_concerns(
    import_incomplete: SnapshotImportIncomplete | None, import_unfinished: Mapping[str, SnapshotUnfinishedImport]
) -> dict[str, Any]:
    """What the import gate lists: the flag of an import that partly failed and the entries of
    those that did not finish, each without the time it was written. The gate's message names
    the time; the jobs and the datasets say which failure it is."""
    return {
        "import_incomplete": (
            None if import_incomplete is None else import_incomplete.model_dump(mode="json", exclude={"at"})
        ),
        "import_unfinished": {
            key: entry.model_dump(mode="json", exclude={"at"}) for key, entry in import_unfinished.items()
        },
    }



def _dataset_list(value: Any) -> list[str] | None:
    """A dataset list from the sign-out row (None when it has none)."""
    if not isinstance(value, list):
        return None
    return [str(item) for item in value]



def snapshot_gaps(snapshot: ReportSnapshotBody) -> list[dict[str, str]]:
    """The parts a report snapshot records as unavailable, with the reason.

    A lookup that failed while the snapshot was built is frozen as an explicit marker,
    never as an empty block that reads like "nothing there". This lists those markers so
    the audit event and the report page can say what the signed record lacks, a section of
    what the analysis looked at included (``signed_record_sections``).
    """
    gaps: list[dict[str, str]] = []
    if snapshot.sequencing_qc.unavailable:
        gaps.append(
            {
                "section": "sequencing_qc",
                "item": "Sequencing-QC cut-offs",
                "reason": snapshot.sequencing_qc.unavailable,
            }
        )
    for module in snapshot.modules:
        if module.version == UNAVAILABLE_MODULE_VERSION:
            gaps.append(
                {
                    "section": "modules",
                    "item": module.label or module.key,
                    "reason": module.detail or "version could not be read",
                }
            )
    gaps.extend(record_section_gaps(snapshot))
    return gaps


@dataclasses.dataclass(frozen=True, slots=True)
class SignoutGateContext:
    """Computed gate concerns and refusal details for all five sign-out gates."""

    drifted_count: int
    structural_drifted_count: int
    finding_drifted_count: int
    qc_status: str
    qc_failed: list[str]
    qc_unverifiable: list[str]
    nipt_failed: list[str]
    cnipt_concerns: list[str]
    qc_warnings: list[str]
    package_source_archived: bool
    package_source_refused: bool
    gate_inputs: tuple[GateEvaluationInput, ...]


def build_signout_gate_context(
    body: ReportSnapshotBody,
    *,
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
) -> SignoutGateContext:
    """Build evaluation inputs and audit metadata for all five acknowledgable sign-out gates:
    without the acknowledgements, what a sign-out of ``body`` has to acknowledge."""
    structural_drifted_count = body.structural_drift.drifted_count
    finding_drifted_count = body.finding_review_drift.drifted_count
    drifted_count = body.drift.drifted_count + structural_drifted_count + finding_drifted_count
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
    drift_concerns = _drift_concerns(body)
    drift_refusal = {
        "message": (
            f"{drifted_count} classification(s){structural_part} have evidence that "
            "changed, or that cannot be verified (no frozen snapshot), since they were "
            "made. Re-review, or acknowledge the drift to sign out anyway."
        ),
        **drift_concerns,
    }

    sample_qc = body.sample_qc
    qc_status = sample_qc.overall_status
    qc_hard_fail = qc_status in _QC_BLOCKING_STATUSES
    qc_unverifiable = _unverifiable_swap_checks(sample_qc)
    nipt_failed = _nipt_failed_checks(body)
    cnipt_concerns = _cnipt_concerns(body)
    qc_blocks = qc_hard_fail or bool(qc_unverifiable) or bool(nipt_failed) or bool(cnipt_concerns)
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

    import_incomplete = body.import_incomplete
    import_unfinished = body.import_unfinished
    import_gated = import_incomplete is not None or bool(import_unfinished)
    import_concerns = _import_concerns(import_incomplete, import_unfinished)
    import_refusal = {
        "message": _import_gate_message(import_incomplete, import_unfinished),
        **body.model_dump(mode="json", include={"import_incomplete", "import_unfinished"}),
    }

    package_source_changes = body.package_source_changes
    # A superuser settled an archived folder and a refused folder state: the record says so.
    package_source_gating = [
        change for change in package_source_changes if change.archived is None and change.refused is None
    ]
    package_source_concerns = _package_source_concerns(package_source_gating)
    package_source_refusal = {
        "message": " ".join(_package_source_gate_message(change) for change in package_source_gating),
        "package_source_changes": [change.model_dump(mode="json") for change in package_source_gating],
    }

    unreviewed = body.unreviewed_findings
    unreviewed_concerns = {
        "unreviewed_findings": [finding.model_dump(mode="json") for finding in unreviewed]
    }
    unreviewed_refusal = {
        "message": unfinished_reviews_message(unreviewed, body.known_pathogenic),
        **unreviewed_concerns,
    }

    return SignoutGateContext(
        drifted_count=drifted_count,
        structural_drifted_count=structural_drifted_count,
        finding_drifted_count=finding_drifted_count,
        qc_status=qc_status,
        qc_failed=qc_failed,
        qc_unverifiable=qc_unverifiable,
        nipt_failed=nipt_failed,
        cnipt_concerns=cnipt_concerns,
        qc_warnings=qc_warnings,
        package_source_archived=any(change.archived is not None for change in package_source_changes),
        package_source_refused=any(change.refused is not None for change in package_source_changes),
        gate_inputs=(
            GateEvaluationInput(
                spec=DRIFT_GATE_SPEC,
                gated=bool(drifted_count),
                concerns=drift_concerns,
                refusal_detail=drift_refusal,
                acknowledge=acknowledge_drift,
                reason=drift_acknowledgement_reason,
                fingerprint=drift_concerns_fingerprint,
            ),
            GateEvaluationInput(
                spec=QC_GATE_SPEC,
                gated=qc_blocks,
                concerns=qc_concerns,
                refusal_detail=qc_refusal,
                acknowledge=acknowledge_qc,
                reason=qc_acknowledgement_reason,
                fingerprint=qc_concerns_fingerprint,
            ),
            GateEvaluationInput(
                spec=IMPORT_GATE_SPEC,
                gated=import_gated,
                concerns=import_concerns,
                refusal_detail=import_refusal,
                acknowledge=acknowledge_import_incomplete,
                reason=import_incomplete_acknowledgement_reason,
                fingerprint=import_incomplete_concerns_fingerprint,
            ),
            GateEvaluationInput(
                spec=PACKAGE_SOURCE_GATE_SPEC,
                gated=bool(package_source_gating),
                concerns=package_source_concerns,
                refusal_detail=package_source_refusal,
                acknowledge=acknowledge_package_source_change,
                reason=package_source_change_acknowledgement_reason,
                fingerprint=package_source_change_concerns_fingerprint,
            ),
            GateEvaluationInput(
                spec=UNREVIEWED_GATE_SPEC,
                gated=bool(unreviewed),
                concerns=unreviewed_concerns,
                refusal_detail=unreviewed_refusal,
                acknowledge=acknowledge_unreviewed_findings,
                reason=unreviewed_findings_acknowledgement_reason,
                fingerprint=unreviewed_findings_concerns_fingerprint,
            ),
        ),
    )

