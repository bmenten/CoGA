"""What is wrong with a package file that the schema of its format cannot say (``coga_package``):
the fields a complete file needs, and that every member, file and dataset named is the one meant.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from .coga_package import COMPLETE_REQUIRED_FIELDS, PACKAGE_FILE_NAME, CogaPackage, PackageMember
from .family_analysis_types import is_pregnancy_analysis_type


@dataclass(frozen=True, slots=True)
class PackageIssue:
    """What is wrong with a package file: a code, a sentence, and where (``members[2].sex``)."""

    code: str
    message: str
    location: str | None = None


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def package_issues(package: CogaPackage) -> list[PackageIssue]:
    """What the schema cannot say: the fields a complete file needs, and that every member,
    file and dataset the file names is one it describes."""
    issues: list[PackageIssue] = []
    if package.status == "complete":
        for name in COMPLETE_REQUIRED_FIELDS:
            if getattr(package, name) in (None, []):
                issues.append(PackageIssue("package_field_missing", f"{name}: a complete package needs it", name))

    issues.extend(_pregnancy_issues(package))
    issues.extend(_pgt_model_issues(package))

    if package.files is not None:
        paths = [entry.path for entry in package.files]
        for path in _duplicates(paths):
            issues.append(PackageIssue("package_file_listed_twice", f"files: {path} is listed twice", "files"))
        if PACKAGE_FILE_NAME in paths:
            issues.append(
                PackageIssue("package_lists_itself", f"files: {PACKAGE_FILE_NAME} cannot list itself", "files")
            )

    members = package.members
    if members is None:
        if package.couples:
            issues.append(PackageIssue("package_members_missing", "couples: name the members to link them", "couples"))
    else:
        issues.extend(_member_issues(package, members))

    if package.datasets is not None:
        for name in package.pipeline_used_pedigree:
            if name not in package.datasets:
                issues.append(
                    PackageIssue(
                        "package_dataset_unknown",
                        f"pipeline_used_pedigree: {name} is no dataset of the package",
                        "pipeline_used_pedigree",
                    )
                )
    return issues


def _pregnancy_issues(package: CogaPackage) -> list[PackageIssue]:
    """A complete monogenic or conventional NIPT package names its pregnancy (``pregnancy_id``),
    and a package of any other analysis names none and states nothing of one
    (``pregnancy_facts``)."""
    if package.analysis_type is None:
        return []
    if is_pregnancy_analysis_type(package.analysis_type):
        if package.pregnancy_id is None and package.status == "complete":
            return [
                PackageIssue(
                    "package_pregnancy_missing",
                    f"pregnancy_id: a {package.analysis_type} package names the pregnancy it is of",
                    "pregnancy_id",
                )
            ]
        return []
    return [
        PackageIssue(
            "package_pregnancy_not_nipt",
            f"{name}: only a monogenic_nipt or conventional_nipt package names a pregnancy",
            name,
        )
        for name in ("pregnancy_id", "pregnancy_facts")
        if getattr(package, name) is not None
    ]


def _pgt_model_issues(package: CogaPackage) -> list[PackageIssue]:
    """A complete PGT package names each indication's inheritance model: its embryo calls read
    it, and none is assumed."""
    if package.status != "complete" or package.analysis_type != "pgt" or package.family is None:
        return []
    return [
        PackageIssue(
            "package_indication_model_missing",
            f"family.indications[{position}].inheritance_model: a pgt package names each indication's "
            "inheritance model, which its embryo calls read",
            f"family.indications[{position}].inheritance_model",
        )
        for position, indication in enumerate(package.family.indications)
        if indication.inheritance_model is None
    ]


def _same_individual_issues(member: PackageMember, here: str, known: dict[str, PackageMember]) -> list[PackageIssue]:
    """A member's ``same_individual_as``: not itself, each once, and, for one this package lists,
    not its parent or relative and of no other known sex. A sample is named as its ID is written:
    one that differs from a member's ID only in case is refused. One the package does not list is
    checked against the family when the package is imported."""
    location = f"{here}.same_individual_as"
    issues = [
        PackageIssue("package_same_individual_twice", f"{location}: {sample_id} is named twice", location)
        for sample_id in _duplicates(member.same_individual_as)
    ]
    by_case = {sample_id.lower(): sample_id for sample_id in known}
    for other_id in dict.fromkeys(member.same_individual_as):
        other = known.get(other_id)
        if other_id == member.sample_id:
            message = "a sample is not linked to itself"
        elif other is None and other_id.lower() in by_case:
            message = f"{other_id} differs from member {by_case[other_id.lower()]} only in case"
        elif other is None:
            continue
        elif other_id in (member.father, member.mother) or member.sample_id in (other.father, other.mother):
            message = f"{other_id} is also recorded as a parent or child of {member.sample_id}"
        elif other_id in member.related_to or member.sample_id in other.related_to:
            message = f"{other_id} is also recorded as a relative of {member.sample_id}"
        elif "unknown" not in (member.sex, other.sex) and member.sex != other.sex:
            message = f"{other_id} is {other.sex}, {member.sample_id} {member.sex}"
        else:
            continue
        issues.append(PackageIssue("package_same_individual_invalid", f"{location}: {message}", location))
    return issues


def _member_issues(package: CogaPackage, members: list[PackageMember]) -> list[PackageIssue]:
    issues: list[PackageIssue] = []
    sample_ids = [member.sample_id for member in members]
    for sample_id in _duplicates(sample_ids):
        issues.append(PackageIssue("package_member_twice", f"members: {sample_id} is listed twice", "members"))
    known = {member.sample_id: member for member in members}

    def unknown(location: str, sample_id: str) -> None:
        issues.append(PackageIssue("package_member_unknown", f"{location}: {sample_id} is no member", location))

    for position, member in enumerate(members):
        here = f"members[{position}]"
        for parent, sex in (("father", "female"), ("mother", "male")):
            parent_id = getattr(member, parent)
            if parent_id is None:
                continue
            if parent_id == member.sample_id:
                issues.append(
                    PackageIssue("package_member_own_parent", f"{here}.{parent}: a member is not its own parent", f"{here}.{parent}")
                )
            elif parent_id not in known:
                unknown(f"{here}.{parent}", parent_id)
            elif known[parent_id].sex == sex:
                issues.append(
                    PackageIssue(
                        "package_parent_sex",
                        f"{here}.{parent}: {parent_id} is {sex}",
                        f"{here}.{parent}",
                    )
                )
        for related in member.related_to:
            if related == member.sample_id:
                issues.append(
                    PackageIssue(
                        "package_member_own_relative", f"{here}.related_to: a member is not its own relative", f"{here}.related_to"
                    )
                )
            elif related not in known:
                unknown(f"{here}.related_to", related)
        issues.extend(_same_individual_issues(member, here, known))

    for position, couple in enumerate(package.couples):
        here = f"couples[{position}]"
        if couple.partners[0] == couple.partners[1]:
            issues.append(PackageIssue("package_couple_invalid", f"{here}: a couple is two members", here))
        for partner in couple.partners:
            if partner not in known:
                unknown(f"{here}.partners", partner)

    for position, indication in enumerate(package.family.indications if package.family is not None else []):
        here = f"family.indications[{position}]"
        for name, sample_ids in (
            ("affected_parents", indication.affected_parents),
            ("indexes", indication.indexes),
            ("members", list(indication.members)),
        ):
            for sample_id in sample_ids:
                if sample_id not in known:
                    unknown(f"{here}.{name}", sample_id)

    for name, entry in (package.datasets or {}).items():
        per_sample = entry.get("per_sample")
        if isinstance(per_sample, dict):
            for sample_id in per_sample:
                if sample_id not in known:
                    unknown(f"datasets.{name}.per_sample", str(sample_id))
    return issues
