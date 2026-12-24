"""The check of a delivery (``import_watcher``): what its package file, its files, its project, its
family and its members say, as issues and warnings, and the check again of an open delivery when
what CoGA holds has changed."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..core.coga_logging import describe_error
from ..schemas import FamilyPackageManifestBuildRequest, FamilyPackageValidationOut
from .analysis_pregnancy import PREGNANCY_FACTS_NOT_TAKEN, package_facts_not_taken
from .coga_package import PACKAGE_FILE_NAME, CogaPackage, package_document
from .coga_package_files import check_package_files, read_unlisted_files
from .coga_package_issues import package_issues
from .coga_package_manifest import package_manifest, proposed_package, proposed_sections
from .coga_package_reader import PackageRead, read_package_file
from .family_identifiers import identifier_problem
from .family_package_discovery import _detect_ped_path, discover_family_package_manifest
from .family_package_manifest import (
    _manifest_member_overrides,
    _parse_ped_text_strict,
    _ped_members_for_import,
)
from .family_package_members import (
    SAME_INDIVIDUAL_NOT_MADE,
    SAME_INDIVIDUAL_OUTSIDE,
    FamilySamplesHeld,
    _fetch_existing_family,
    family_member_differences,
    family_samples_held,
    member_values_conflict_message,
    members_added_message,
    members_differ_message,
    members_filled_message,
    package_same_individual_links,
    same_individual_not_made,
    same_individual_not_made_message,
    same_individual_outside,
)
from .family_package_nipt import NIPT_VCF_COLUMN_WARNING
from .family_package_provenance import (
    SHARED_WITH_ANOTHER_ANALYSIS,
    _package_members,
    shared_with_another_analysis,
)
from .family_package_registration import _existing_package_entity_warnings
from .family_package_roi import (
    CAUSAL_VARIANT_MISPLACED,
    INDICATION_CONFLICT,
    causal_variant_issues,
    indication_conflict_message,
    manifest_indication_issues,
)
from .family_purpose import PURPOSE_CONFLICT, purpose_conflict_message
from .import_watcher_common import (
    DeliveryAssessment,
    DeliveryIssue,
    _as_issue,
    _issue,
    _json_object,
    _package_issue,
    _text,
)
from .import_watcher_folders import project_folder_of
from .package_file_reads import validated_package
from .sex_chromosomes import same_assembly
from .stored_values import dict_or_empty, list_or_empty

logger = logging.getLogger(__name__)


# The issues a check takes from what CoGA holds, not from the folder: the project the package
# file names, and the family and samples the package holds.
_PROJECT_ISSUES = frozenset({"package_project_unknown", "package_assembly_differs"})


_EXISTING_ISSUES = frozenset({"existing_family", "existing_samples"})


# How many unlisted files, or members, a warning names.
_UNLISTED_NAMED = 5


# The issue of a file the import reads that the package file does not list.
FILE_NOT_LISTED = "package_file_not_listed"


_PED_SEX = {"1": "male", "2": "female"}


def _project_folder_issue(project_folder: str | None, project: str | None) -> DeliveryIssue | None:
    """Why a delivery's place in its watched folder is not the folder of its project: it lies
    directly in the watched folder, or in the folder of another project than its package names (the
    owner's decision of 2026-11-10). None when it lies in the folder of its project, and when the
    package names no project (``package_issues`` says so)."""
    if project_folder is None:
        return _issue(
            "package_not_in_project_folder",
            "The package folder lies directly in the watched import folder, not in the folder of its "
            "project: move it into <watched folder>/<project>/, or refuse the delivery.",
        )
    if project is not None and project != project_folder:
        return _issue(
            "package_project_folder_differs",
            f"The package lies in the folder of project '{project_folder}', and {PACKAGE_FILE_NAME} "
            f"names project '{project}': correct the project, or move the package into the folder of "
            "its project.",
        )
    return None


async def _project(session: AsyncSession, name: str) -> tuple[str, str | None] | None:
    row = (
        await session.execute(
            text(
                """
                SELECT p.id::text AS id, a.assembly_name
                FROM projects p
                LEFT JOIN assemblies a ON a.id = p.assembly_id
                WHERE p.name = :name
                """
            ),
            {"name": name},
        )
    ).mappings().first()
    return (str(row["id"]), row["assembly_name"]) if row is not None else None


async def _project_issues(
    session: AsyncSession, name: str | None, assembly: str | None
) -> tuple[str | None, list[DeliveryIssue]]:
    """The project the package file names (``name``, with its ``assembly``) as CoGA holds it now:
    the project's id, None when CoGA has no such project, and the issues: a project CoGA lacks, or
    one of another assembly (``same_assembly``: ``GRCh38.p14`` or ``hg38`` is a GRCh38 project's)."""
    if not name:
        return None, []
    project = await _project(session, name)
    if project is None:
        return None, [
            _issue(
                "package_project_unknown",
                f"{PACKAGE_FILE_NAME} names the project '{name}', which CoGA does not have. Once it does, "
                "CoGA checks the delivery again.",
            )
        ]
    if assembly and project[1] and not same_assembly(assembly, project[1]):
        return project[0], [
            _issue("package_assembly_differs", f"{PACKAGE_FILE_NAME} gives the assembly {assembly}; the project's is {project[1]}.")
        ]
    return project[0], []


def _relative(root: Path, path: str | None) -> str | None:
    if not path:
        return None
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _files_the_import_reads(folder: Path, validation: FamilyPackageValidationOut) -> list[str]:
    """The files the import reads, as paths in the package: each file an enabled dataset names (a
    folder it names, every file in it)."""
    paths: set[str] = set()
    for dataset in validation.datasets:
        if not dataset.enabled:
            continue
        for written in dataset.files:
            target = folder / written
            if target.is_dir():
                paths.update(
                    path.relative_to(folder).as_posix() for path in target.rglob("*") if path.is_file()
                )
            else:
                paths.add(Path(written).as_posix())
    return sorted(paths)


def _folder_ped_differences(folder: Path, package: CogaPackage) -> DeliveryIssue | None:
    """A warning when the folder holds a PED, which the pipeline's own tools may have read (to
    phase, to filter trios), that says otherwise than the package file's members: a member of the
    PED the file does not name, or one whose sex or parents differ. The import reads the file's
    members, never the PED. None when there is no PED, or it agrees."""
    if package.members is None or package.family is None:
        return None
    ped_path, _errors, _warnings = _detect_ped_path(
        folder, family_id=package.family.family_id, pipeline_ped_folder=True
    )
    if ped_path is None:
        return None
    try:
        ped, _ped_errors = _parse_ped_text_strict(ped_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        ped = None
    if ped is None:
        return None
    members = {member.sample_id: member for member in package.members}
    differing: list[str] = []
    for row in ped.members:
        member = members.get(row.iid)
        if member is None:
            differing.append(row.iid)
            continue
        ped_sex = _PED_SEX.get(row.sex)
        sex_differs = ped_sex is not None and member.sex != "unknown" and ped_sex != member.sex
        parents = (row.pid if row.pid not in {"", "0"} else None, row.mid if row.mid not in {"", "0"} else None)
        if sex_differs or parents != (member.father, member.mother):
            differing.append(row.iid)
    if not differing:
        return None
    named = ", ".join(sorted(differing)[:_UNLISTED_NAMED])
    more = len(differing) - _UNLISTED_NAMED
    return _issue(
        "package_ped_differs",
        f"The folder's PED ({_relative(folder, str(ped_path)) or ped_path.name}) says otherwise than "
        f"{PACKAGE_FILE_NAME} of {named}" + (f", and {more} more" if more > 0 else "") + ": a member it "
        "does not name, or another sex or parents. The import reads the package file's members; a "
        "dataset the pipeline computed with the PED may not match them.",
    )


def _pedigree_change_issue(base: CogaPackage, effective: CogaPackage) -> DeliveryIssue | None:
    """An issue when the package was corrected in CoGA in what the pipeline used (a member's sex or
    parents, a member added with parents or removed, the couples) while a dataset the pipeline computed with them (its
    ``pipeline_used_pedigree``) is still in the import: the correction does not change what the
    pipeline computed (H4). None when nothing such changed, or none of those datasets is read."""
    base_members = {member.sample_id: member for member in base.members or []}
    effective_ids = {member.sample_id for member in effective.members or []}
    # A member corrected in its sex or parents, one added with parents, and one removed.
    changed = sorted(
        {
            member.sample_id
            for member in effective.members or []
            if (
                (previous := base_members.get(member.sample_id)) is not None
                and (member.sex, member.father, member.mother) != (previous.sex, previous.father, previous.mother)
            )
            or (previous is None and (member.father or member.mother))
        }
        | (set(base_members) - effective_ids)
    )
    couples_changed = [sorted(couple.partners) for couple in base.couples] != [
        sorted(couple.partners) for couple in effective.couples
    ]
    if not changed and not couples_changed:
        return None
    datasets = effective.datasets or {}
    used = [
        name
        for name in effective.pipeline_used_pedigree
        if name in datasets and datasets[name].get("enabled", True) is not False
    ]
    if not used:
        return None
    what = ", ".join(changed) if changed else "the couples"
    return _issue(
        "package_pedigree_changed",
        f"The pedigree was corrected in CoGA ({what}), but the pipeline computed "
        f"{', '.join(used)} with the pedigree it was given: leave those datasets out of the import, "
        "or run the pipeline again.",
    )


async def assess_content(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    assessment: DeliveryAssessment,
    *,
    base: CogaPackage,
    effective: CogaPackage,
) -> DeliveryAssessment:
    """Check the delivery ``assessment`` describes with the package ``effective`` (the package as
    checked, ``base``, as corrected since): what reading its folder found
    (``assessment.package_check``, kept from its first check), the package itself, the pipeline's
    QC, the project, a correction of what the pipeline used, the manifest made from the package
    and its validation, the files the import reads, the family and samples CoGA holds, and the
    region of interest. Sets the assessment's state, issues, warnings, manifest and validation."""
    check = assessment.package_check or {}
    # A folder added by hand lists no files with checksums: the folder's fingerprint guards it until
    # the import, which records each file's SHA-256 (import_manual_delivery).
    by_hand = check.get("origin") == "manual"
    issues: list[DeliveryIssue] = [
        _package_issue(issue)
        for issue in package_issues(effective)
        if not (by_hand and issue.code == "package_field_missing" and issue.location == "files")
    ]
    issues.extend(DeliveryIssue.model_validate(item) for item in check.get("issues") or [])
    warnings: list[DeliveryIssue] = [DeliveryIssue.model_validate(item) for item in check.get("warnings") or []]
    place = check.get("project_folder")
    if isinstance(place, dict):
        # Delivered into the folder of a project: that project and the package's must agree.
        place_issue = _project_folder_issue(place.get("name"), effective.project)
        if place_issue is not None:
            issues.append(place_issue)
    if effective.qc is not None and effective.qc.status == "fail":
        issues.append(_issue("package_qc_failed", f"The pipeline's QC failed ({PACKAGE_FILE_NAME}, qc.status)."))
    elif effective.qc is not None and effective.qc.status == "warn":
        warnings.append(_issue("package_qc_warned", f"The pipeline's QC warned ({PACKAGE_FILE_NAME}, qc.status)."))
    async with session_factory() as session:
        project_id, project_issues = await _project_issues(session, effective.project, effective.assembly)
    assessment.project_id = project_id
    issues.extend(project_issues)
    assessment.manifest_text = None
    assessment.validation = None
    if effective.family is None or (check.get("proposal_issues") and proposed_sections(effective)):
        # A complete file names its family (package_issues), and what it leaves out could not be
        # proposed, nor has a correction given it since (the JSON of a folder added by hand):
        # nothing more is read.
        issues.extend(DeliveryIssue.model_validate(item) for item in check.get("proposal_issues") or [])
        assessment.issues, assessment.warnings = issues, warnings
        assessment.state = "needs_attention"
        return assessment
    pedigree_changed = _pedigree_change_issue(base, effective)
    if pedigree_changed is not None:
        issues.append(pedigree_changed)
    # JSON, read as YAML: every ID stays text.
    assessment.manifest_text = json.dumps(package_manifest(effective), indent=2, ensure_ascii=False)
    ped_differs = await asyncio.to_thread(_folder_ped_differences, folder, effective)
    if ped_differs is not None:
        warnings.append(ped_differs)

    validation, bundle = await validated_package(
        folder, manifest_text=assessment.manifest_text, assembly=effective.assembly
    )
    assessment.validation = {
        "valid": validation.valid,
        "family_id": validation.family_id,
        "sample_ids": validation.sample_ids,
        "datasets": [
            {"dataset_type": dataset.dataset_type, "status": dataset.status}
            for dataset in validation.datasets
            if dataset.enabled
        ],
        "package_fingerprint": validation.package_fingerprint,
    }
    issues.extend(_as_issue(issue) for issue in validation.errors)
    warnings.extend(_as_issue(issue) for issue in validation.warnings)
    if bundle is not None and not by_hand:
        # Each file the import reads is one whose SHA-256 the check computed: listed (with a
        # checksum that matched, or none), or listed by CoGA (``assess_delivery``). A listed file
        # whose checksum differs, or that could not be read, has its own issue.
        read_files = check.get("sha256") or {}
        not_listed = [path for path in _files_the_import_reads(folder, validation) if path not in read_files]
        issues.extend(
            _issue(
                FILE_NOT_LISTED,
                f"The import reads a file {PACKAGE_FILE_NAME} does not list: name a file the package lists, "
                "or leave its dataset out.",
                path,
            )
            for path in not_listed
            if not any(issue.path == path for issue in issues)
        )
    async with session_factory() as session:
        # A family or samples that already exist: an approver chooses update or overwrite.
        issues.extend(
            _as_issue(issue)
            for issue in await _existing_package_entity_warnings(
                session, family_id=validation.family_id, sample_ids=validation.sample_ids
            )
        )
        # The package's members are the pedigree the import reads: an update adds the members the
        # family in CoGA lacks (a warning), and one that changes or lacks a member the family holds
        # is corrected first, or overwrites the family's pedigree (an administrator's choice). A
        # family that holds another analysis keeps every value it knows of a member: a package that
        # states one otherwise is corrected first, or the member in the members editor (no choice
        # imports it); the values it fills are a warning.
        if bundle is not None and validation.family_id:
            differences = await family_member_differences(
                session,
                family_id=validation.family_id,
                ped=bundle.ped,
                analysis=bundle.manifest.analysis_key,
                members=_package_members(bundle),
            )
            if differences.conflicting:
                issues.append(
                    _issue(
                        "package_member_values_conflict",
                        member_values_conflict_message(
                            validation.family_id, differences.others, differences.conflicting
                        ),
                    )
                )
            if not differences.kept_by_an_update:
                issues.append(
                    _issue("package_members_differ_from_family", members_differ_message(validation.family_id, differences))
                )
            elif differences.added:
                warnings.append(
                    _issue("package_adds_members", members_added_message(validation.family_id, differences))
                )
            if differences.filled and not differences.conflicting:
                warnings.append(
                    _issue("package_fills_member_values", members_filled_message(validation.family_id, differences))
                )
        links = package_same_individual_links(bundle) if bundle is not None else []
        if bundle is not None and links:
            # The package's same-individual links: one naming a sample the family does not hold
            # is an issue, one an update does not make a warning. Checked again when the family
            # changes (_coga_side_changed).
            issue, warning = _same_individual_issues(
                links,
                package_ids=set(bundle.ped.sample_ids),
                held=await family_samples_held(session, family_id=validation.family_id),
            )
            issues.extend([issue] if issue is not None else [])
            warnings.extend([warning] if warning is not None else [])
        if bundle is not None:
            # A package of one of a family's analyses does not change the indications another holds.
            indication_conflict = await indication_conflict_message(
                session, family_id=validation.family_id, bundle=bundle, project_id=project_id
            )
            if indication_conflict is not None:
                issues.append(_issue(INDICATION_CONFLICT, indication_conflict))
            misplaced, beside_region = await causal_variant_issues(
                session, bundle=bundle, project_id=project_id, family_id=validation.family_id
            )
            if misplaced is not None:
                issues.append(_issue(CAUSAL_VARIANT_MISPLACED, misplaced))
            warnings.extend(_as_issue(issue) for issue in beside_region)
        if bundle is not None and validation.family_id:
            # Nor does it store data under another analysis's source, or list another pregnancy's
            # plasma or fetus: named here, before an approver approves what the import refuses.
            existing = await _fetch_existing_family(session, family_id=validation.family_id)
            if existing is not None:
                shared = shared_with_another_analysis(existing.get("metadata"), bundle)
                if shared is not None:
                    issues.append(_issue(SHARED_WITH_ANOTHER_ANALYSIS, shared))
                purpose_conflict = purpose_conflict_message(
                    validation.family_id, held=existing["purpose"], stated=bundle.manifest.purpose
                )
                if purpose_conflict is not None:
                    issues.append(_issue(PURPOSE_CONFLICT, purpose_conflict))
                facts_not_taken = await package_facts_not_taken(
                    session, family_identifier=validation.family_id, manifest=bundle.manifest
                )
                if facts_not_taken is not None:
                    warnings.append(_issue(PREGNANCY_FACTS_NOT_TAKEN, facts_not_taken))
        # What the checks above read of the family in CoGA, as a digest: a change of it (a member's
        # values in the members editor, the region on the family page, another analysis imported)
        # checks the delivery again (``_coga_side_changed``).
        assessment.validation["family_state"] = await family_state(session, validation.family_id)
        if project_id is not None and bundle is not None:
            indication_issues = await manifest_indication_issues(
                session, bundle=bundle, project_id=project_id, family_id=validation.family_id
            )
            warnings.extend(_as_issue(issue) for issue in indication_issues)
    assessment.issues, assessment.warnings = issues, warnings
    assessment.state = "needs_attention" if issues else "ready"
    return assessment


# Discover's warnings a delivery does not keep: a dataset it did not find (the delivery's own check
# says what the import lacks), and what validation checks again at every check of the delivery,
# against the package as corrected: kept, the warning a correction resolved would stay.
_NOT_KEPT_FROM_DISCOVER = frozenset({"dataset_not_detected", NIPT_VCF_COLUMN_WARNING, "package_folder_link"})


async def _proposal(
    folder: Path, package: CogaPackage
) -> tuple[CogaPackage, list[DeliveryIssue], list[DeliveryIssue]]:
    """The package with what it leaves out proposed from its folder by Discover, for the family it
    names (``proposed_package``), with Discover's notes and a warning per section proposed; or the
    package as it is, with the issues that kept a proposal from being made."""
    proposed = proposed_sections(package)
    if not proposed or package.family is None:
        return package, [], []
    draft = await asyncio.to_thread(
        discover_family_package_manifest,
        # The family is the one the package file names, not the folder's name.
        FamilyPackageManifestBuildRequest(folder_path=str(folder), family_id=package.family.family_id),
    )
    failed = [_issue("discover_failed", "Discover could not propose what the package file leaves out.")]
    if draft.errors or not draft.manifest_yaml:
        return package, [], [*failed, *(_as_issue(issue) for issue in draft.errors)]
    loaded = yaml.safe_load(draft.manifest_yaml)
    draft_manifest = loaded if isinstance(loaded, dict) else {}
    validation, bundle = await validated_package(folder, manifest_text=draft.manifest_yaml, proposal=True)
    if bundle is None and isinstance(draft_manifest.get("datasets"), dict):
        # A dataset the draft's members do not cover (a phased family VCF with a column no member
        # is) keeps the draft from validating. Its members are read without the datasets, so the
        # package still gets its members and datasets: the delivery's check reports the dataset
        # again, and the person corrects it in Deliveries (adds the member).
        members_only = {
            **draft_manifest,
            "datasets": {
                name: {**entry, "enabled": False} if isinstance(entry, dict) else entry
                for name, entry in draft_manifest["datasets"].items()
            },
        }
        _members_validation, bundle = await validated_package(
            folder, manifest_text=json.dumps(members_only, default=str), proposal=True
        )
    if bundle is None:
        return package, [], [*failed, *(_as_issue(issue) for issue in validation.errors)]
    members = _ped_members_for_import(
        bundle.ped,
        member_overrides=_manifest_member_overrides(bundle.manifest),
    )
    try:
        completed = proposed_package(package, draft_manifest, members)
    except ValidationError:
        return package, [], failed
    warnings = [_as_issue(issue) for issue in draft.warnings if issue.code not in _NOT_KEPT_FROM_DISCOVER]
    for section in proposed:
        warnings.append(
            _issue(
                f"package_{section}_proposed",
                f"{PACKAGE_FILE_NAME} names no {section}: CoGA proposed them from the folder"
                + (", from its PED or its per-sample folders" if section == "members" else ", from its layout")
                + ". Check them before approving.",
            )
        )
    return completed, warnings, []


async def assess_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    read: PackageRead | None = None,
    *,
    watched_in: Path | None = None,
) -> DeliveryAssessment:
    """Check the new delivery in the package folder ``folder`` (see the module's docstring),
    with its package file as ``read`` read it (read here when not given): read the folder once
    (sizes, checksums, what the file leaves out proposed), then its content (``assess_content``).
    ``watched_in`` is the watched folder the watcher found it in: the project folder it lies in
    there is kept with the delivery, and compared with its package's project at every check."""
    if read is None:
        read = await asyncio.to_thread(read_package_file, folder)
    assessment = DeliveryAssessment(state="needs_attention", marker_sha256=read.sha256, marker=read.payload)
    payload = read.payload or {}
    assessment.run_id = _text(dict_or_empty(payload.get("pipeline")).get("run_id"))
    family_id = _text(dict_or_empty(payload.get("family")).get("family_id"))
    # A family ID no family can be stored under is not kept with the delivery.
    assessment.family_id = family_id if family_id and identifier_problem(family_id) is None else None
    if read.package is None:
        assessment.issues = [_package_issue(issue) for issue in read.issues]
        return assessment
    files = read.package.files or []
    sizes = await asyncio.to_thread(check_package_files, folder, files, checksums=False)
    if sizes.incomplete:
        assessment.state = "incomplete"
        assessment.issues = [
            _package_issue(issue) for issue in sizes.issues if issue.code in ("file_missing", "file_size_differs")
        ]
        return assessment
    checked = await asyncio.to_thread(check_package_files, folder, files, checksums=True)
    package, proposal_warnings, proposal_issues = await _proposal(folder, read.package)
    assessment.package = package_document(package)
    check: dict[str, Any] = {
        "issues": [_package_issue(issue).model_dump() for issue in checked.issues],
        "warnings": [
            issue.model_dump()
            for issue in [*_folder_warnings(checked.unlisted, checked.without_checksum, []), *proposal_warnings]
        ],
        "sha256": checked.sha256,
        "without_checksum": checked.without_checksum,
        "proposed": proposed_sections(read.package),
        # The files CoGA listed itself: the import reads them, and the package file does not list them.
        "proposed_files": [],
        "proposal_issues": [issue.model_dump() for issue in proposal_issues],
    }
    if watched_in is not None:
        check["project_folder"] = {"name": project_folder_of(watched_in, folder)}
    assessment.package_check = check
    assessment = await assess_content(session_factory, folder, assessment, base=package, effective=package)
    not_listed = [issue.path for issue in assessment.issues if issue.code == FILE_NOT_LISTED and issue.path]
    if not not_listed:
        return assessment
    # The import reads files the package file does not list: files put into the folder after the
    # pipeline wrote it (a CRAM added later, which a dataset Discover proposed reads). CoGA lists
    # each itself, as it proposes what the file leaves out (the owner's decision of 2026-11-23):
    # with its size and the SHA-256 it reads now (which the import records), and no checksum of the
    # pipeline's; the approver acknowledges the warning that says so. A file that is no regular file
    # of the folder, or cannot be read, stays an issue. The check then runs again with the package
    # that lists them; its validation takes the VCFs it read whole from what it remembers.
    unlisted = await asyncio.to_thread(read_unlisted_files, folder, not_listed)
    document = package_document(package)
    document["files"] = [*(document.get("files") or []), *(entry.model_dump(exclude_none=True) for entry in unlisted.listed)]
    package = CogaPackage.model_validate(document)
    proposed_files = [entry.path for entry in unlisted.listed]
    check["sha256"] = {**checked.sha256, **unlisted.sha256}
    check["proposed_files"] = proposed_files
    check["issues"] = [
        *check["issues"],
        *(
            _issue(
                FILE_NOT_LISTED,
                f"The import reads a file {PACKAGE_FILE_NAME} does not list, and CoGA could not read it to "
                "list it: it is no regular file of the folder, or cannot be read.",
                path,
            ).model_dump()
            for path in unlisted.unreadable
        ),
    ]
    check["warnings"] = [
        issue.model_dump()
        for issue in [*_folder_warnings(checked.unlisted, checked.without_checksum, proposed_files), *proposal_warnings]
    ]
    assessment.package = package_document(package)
    return await assess_content(session_factory, folder, assessment, base=package, effective=package)


def _named(paths: list[str]) -> str:
    """Up to ``_UNLISTED_NAMED`` of ``paths``, and how many more."""
    more = len(paths) - _UNLISTED_NAMED
    return ", ".join(paths[:_UNLISTED_NAMED]) + (f", and {more} more" if more > 0 else "")


def _folder_warnings(unlisted: list[str], without_checksum: list[str], proposed: list[str]) -> list[DeliveryIssue]:
    """The warnings of what reading the package folder found: the files it holds that the package
    file does not list (``unlisted``), but those CoGA listed itself because the import reads them
    (``proposed``); the listed files the package file gives no checksum for; and those CoGA
    listed."""
    warnings: list[DeliveryIssue] = []
    others = [path for path in unlisted if path not in set(proposed)]
    if others:
        warnings.append(
            _issue(
                "file_not_in_package",
                f"The folder holds {len(others)} file(s) {PACKAGE_FILE_NAME} does not list: {_named(others)}.",
            )
        )
    if without_checksum:
        # The owner's decision of 2026-11-11: a checksum in the package file is optional. CoGA
        # computed these files' SHA-256 (the import records it), but cannot tell whether the copy
        # is what the pipeline made: the approver acknowledges it.
        warnings.append(
            _issue(
                "package_files_without_checksum",
                f"{PACKAGE_FILE_NAME} gives no checksum for {len(without_checksum)} file(s): {_named(without_checksum)}"
                ". CoGA computed their SHA-256, but cannot check that the copy is what the pipeline made.",
            )
        )
    if proposed:
        warnings.append(
            _issue(
                "package_files_proposed",
                f"{PACKAGE_FILE_NAME} does not list {len(proposed)} file(s) the import reads: {_named(proposed)}. "
                "CoGA added them to the package's files with the size and SHA-256 it read, but cannot check "
                "that they are what the pipeline made. Check them before approving, or leave their dataset "
                "out (Correct…).",
            )
        )
    return warnings


async def family_state(session: AsyncSession, family_id: str | None) -> str | None:
    """A digest of what a delivery's check reads of the family ``family_id`` in CoGA: its members
    (sample, sex, role, clinical and carrier values, whether active), its samples, its links
    between members, its indications (each with its region of interest, inheritance model, donor
    without the disorder, causal variants and members' statuses), its purpose, its pedigree, its package records
    (one per analysis) and what is stated of its pregnancies. The SHA-256 of their JSON, which
    Postgres writes with its keys in one order and each list sorted; None when CoGA holds no such
    family."""
    if not family_id:
        return None
    row = (
        await session.execute(
            text(
                """
                SELECT jsonb_build_object(
                    'family', jsonb_build_array(f.purpose, f.pedigree, f.metadata -> 'package_imports'),
                    'pregnancies', COALESCE((
                        SELECT jsonb_agg(
                            jsonb_build_array(p.analysis, p.gestational_age, p.circumstances, p.set_by_analyst)
                            ORDER BY p.analysis
                        )
                        FROM family_analysis_pregnancies p
                        WHERE p.family_id = f.id
                    ), '[]'::jsonb),
                    'indications', COALESCE((
                        SELECT jsonb_agg(
                            jsonb_build_array(
                                i.position, i.label, i.roi_query, i.roi_label, i.roi_source, i.roi_assembly_id::text,
                                i.roi_chr, i.roi_start, i.roi_end, i.inheritance_model, i.clear_donor,
                                i.causal_variants,
                                COALESCE((
                                    SELECT jsonb_agg(
                                        jsonb_build_array(ms.sample_id, im.clinical_status, im.carrier_status,
                                                          im.carrier_type, im.carrier_evidence, im.pgt_role)
                                        ORDER BY ms.sample_id
                                    )
                                    FROM family_indication_members im JOIN samples ms ON ms.id = im.sample_id
                                    WHERE im.indication_id = i.id
                                ), '[]'::jsonb)
                            )
                            ORDER BY i.position
                        )
                        FROM family_indications i
                        WHERE i.family_id = f.id
                    ), '[]'::jsonb),
                    'members', COALESCE((
                        SELECT jsonb_agg(
                            jsonb_build_array(s.sample_id, fm.role, fm.clinical_status, fm.carrier_status,
                                              fm.carrier_type, fm.carrier_evidence, fm.active)
                            ORDER BY s.sample_id, fm.role
                        )
                        FROM family_members fm JOIN samples s ON s.id = fm.sample_id
                        WHERE fm.family_id = f.id
                    ), '[]'::jsonb),
                    'samples', COALESCE((
                        SELECT jsonb_agg(jsonb_build_array(s.sample_id, s.sex) ORDER BY s.sample_id)
                        FROM samples s WHERE s.family_id = f.id
                    ), '[]'::jsonb),
                    'links', COALESCE((
                        SELECT jsonb_agg(
                            jsonb_build_array(fr.relationship_type, sa.sample_id, sb.sample_id, fr.role_a, fr.role_b,
                                              fr.active)
                            ORDER BY fr.relationship_type, sa.sample_id, sb.sample_id, fr.role_a, fr.role_b, fr.active
                        )
                        FROM family_relationships fr
                        JOIN samples sa ON sa.id = fr.sample_id_a
                        JOIN samples sb ON sb.id = fr.sample_id_b
                        WHERE fr.family_id = f.id
                    ), '[]'::jsonb)
                )::text AS state
                FROM families f
                WHERE f.family_id = :family_id
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    if row is None or not isinstance(row.get("state"), str):
        return None
    return hashlib.sha256(row["state"].encode("utf-8")).hexdigest()


async def _coga_side_changed(session: AsyncSession, delivery: Mapping[Any, Any]) -> bool:
    """Whether what CoGA holds has changed, since the open delivery ``delivery`` was checked, in what
    its check read there: the project its package file names (added, deleted, or of another
    assembly), and the family and samples its package holds (imported, or deleted). It compares
    only what the check read: the project when the package file could be read (the check named it
    unknown, kept its id, or went on to validate the package), the family and samples when it
    validated the package, what it read of the family then (``family_state``: a member's values,
    the region, the links, another analysis's record), and the members its package's
    same-individual links name (a sample the family did not hold, which the import of another
    analysis's package added since; a link an update does not make). So a check that could not run, or a package file that could not be
    read, is never checked again: what it found holds until the folder changes."""
    codes = {str(item.get("code")) for item in list_or_empty(delivery["issues"]) if isinstance(item, dict)}
    # The project of the package as checked, or as corrected since; else the package file's.
    marker = _json_object(delivery.get("effective")) or _json_object(delivery["marker"])
    validation = _json_object(delivery["validation"])
    project_read = "package_project_unknown" in codes or delivery["project_id"] is not None or validation is not None
    if marker is not None and project_read:
        project_id, project_issues = await _project_issues(session, _text(marker.get("project")), _text(marker.get("assembly")))
        if project_id != delivery["project_id"] or {issue.code for issue in project_issues} != codes & _PROJECT_ISSUES:
            return True
    if validation is not None:
        if await family_state(session, _text(validation.get("family_id"))) != validation.get("family_state"):
            return True
        existing = await _existing_package_entity_warnings(
            session,
            family_id=_text(validation.get("family_id")),
            sample_ids=[str(sample) for sample in validation.get("sample_ids") or []],
        )
        if {str(issue.code) for issue in existing} != codes & _EXISTING_ISSUES:
            return True
        links, package_ids = _same_individual_links_of(marker)
        if links:
            issue, warning = _same_individual_issues(
                links,
                package_ids=package_ids,
                held=await family_samples_held(session, family_id=_text(validation.get("family_id"))),
            )
            warning_codes = {
                str(item.get("code")) for item in list_or_empty(delivery.get("warnings")) if isinstance(item, dict)
            }
            if (issue is not None) != (SAME_INDIVIDUAL_OUTSIDE in codes) or (warning is not None) != (
                SAME_INDIVIDUAL_NOT_MADE in warning_codes
            ):
                return True
    return False


def _same_individual_links_of(package: Mapping[str, Any] | None) -> tuple[list[tuple[str, str]], set[str]]:
    """The same-individual links of a package file as kept (``same_individual_as`` of its
    members), and its members' sample IDs."""
    members = [member for member in (package or {}).get("members") or [] if isinstance(member, dict)]
    package_ids = {str(member.get("sample_id") or "").strip() for member in members} - {""}
    links = [
        (str(member.get("sample_id") or "").strip(), str(other).strip())
        for member in members
        for other in member.get("same_individual_as") or []
    ]
    return links, package_ids


def _same_individual_issues(
    links: list[tuple[str, str]], *, package_ids: set[str], held: FamilySamplesHeld
) -> tuple[DeliveryIssue | None, DeliveryIssue | None]:
    """The delivery's issue for the package's same-individual ``links``, a sample the family does
    not hold (``same_individual_outside``), and its warning, a link an update does not make
    (``same_individual_not_made``)."""
    outside = same_individual_outside(links, package_ids=package_ids, held=held)
    not_made = same_individual_not_made(links, held=held)
    return (
        _issue(SAME_INDIVIDUAL_OUTSIDE, outside) if outside is not None else None,
        _issue(SAME_INDIVIDUAL_NOT_MADE, same_individual_not_made_message(not_made, family_id=held.family_id or ""))
        if not_made
        else None,
    )


async def _assess(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    read: PackageRead | None = None,
    *,
    watched_in: Path | None = None,
) -> DeliveryAssessment:
    """``assess_delivery``, or, when the check fails, the delivery as one that needs attention for it."""
    try:
        return await assess_delivery(session_factory, folder, read, watched_in=watched_in)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - one folder's failure never stops the round
        return _failed_check(exc)


async def latest_revision(session: AsyncSession, delivery_id: str) -> tuple[int, dict[str, Any] | None]:
    """The latest correction of the delivery ``delivery_id`` made in CoGA
    (``import_delivery_revisions``): its number and the package it ends with; ``(0, None)`` when
    there is none."""
    row = (
        await session.execute(
            text(
                """
                SELECT revision, package FROM import_delivery_revisions
                WHERE delivery_id = CAST(:id AS uuid)
                ORDER BY revision DESC
                LIMIT 1
                """
            ),
            {"id": delivery_id},
        )
    ).mappings().first()
    return (int(row["revision"]), _json_object(row["package"])) if row is not None else (0, None)


def _failed_check(exc: BaseException) -> DeliveryAssessment:
    logger.warning("Import watcher could not check a delivery: %s", describe_error(exc))
    return DeliveryAssessment(
        state="needs_attention",
        issues=[_issue("watch_check_failed", "CoGA could not check the delivery; it tries again when the folder changes.")],
    )


async def _assess_again(
    session_factory: async_sessionmaker[AsyncSession],
    folder: Path,
    seen: Mapping[str, Any],
    *,
    watched_in: Path | None = None,
) -> DeliveryAssessment:
    """Check the delivery ``seen`` again, as a whole but for its folder's files: the package it
    kept, as corrected since (``seen["effective"]``), with what reading its folder found. A delivery
    stored without them is checked again from its folder (``assess_delivery``, in the watched
    folder ``watched_in`` it lies in)."""
    package = _json_object(seen.get("package"))
    package_check = _json_object(seen.get("package_check"))
    if package is None or package_check is None:
        return await _assess(session_factory, folder, watched_in=watched_in)
    try:
        base = CogaPackage.model_validate(package)
        effective = CogaPackage.model_validate(_json_object(seen.get("effective")) or package)
        assessment = DeliveryAssessment(
            state="needs_attention",
            marker_sha256=seen.get("marker_sha256"),
            marker=_json_object(seen.get("marker")),
            run_id=seen.get("run_id"),
            family_id=seen.get("family_id"),
            package=package,
            package_check=package_check,
        )
        return await assess_content(session_factory, folder, assessment, base=base, effective=effective)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - one folder's failure never stops the round
        return _failed_check(exc)
