"""Unified PED file parser shared by direct PED uploads and family package imports."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import HTTPException

from ..schemas import FamilyImportValidationIssue
from .family_identifiers import IDENTIFIER_RULE, identifier_problem, visible
from .family_package_common import ParsedPed, PedMember, _issue, _normalize_header_key

PED_SEX_CODES: dict[str, str] = {
    "0": "0",
    "unknown": "0",
    "und": "0",
    "u": "0",
    "1": "1",
    "male": "1",
    "m": "1",
    "2": "2",
    "female": "2",
    "f": "2",
}

PED_STATUS_VALUES: dict[str, str] = {
    "unknown": "unknown",
    "unk": "unknown",
    "normal": "unaffected",
    "unaffected": "unaffected",
    "healthy": "unaffected",
    "control": "unaffected",
    "affected": "affected",
    "case": "affected",
}

PED_NUMERIC_STATUS_VALUES: dict[str, str] = {
    "-9": "unknown",
    "0": "unknown",
    "1": "unaffected",
    "2": "affected",
}

PED_ROLE_VALUES: set[str] = {
    "proband",
    "father",
    "mother",
    "sibling",
    "embryo",
    "fetus",
    "relative",
}


@dataclass(frozen=True)
class RawPedRow:
    line_no: int
    family_id: str
    individual_id: str
    father_id: str
    mother_id: str
    sex: str
    phenotype: str
    extra_columns: list[str]


def normalize_ped_sex(value: str) -> str | None:
    return PED_SEX_CODES.get(value.strip().lower())


def normalize_ped_status(value: str, *, allow_labels: bool = True) -> str | None:
    token = value.strip().lower()
    numeric = PED_NUMERIC_STATUS_VALUES.get(token)
    if numeric is not None or not allow_labels:
        return numeric
    return PED_STATUS_VALUES.get(token)


def parse_ped_annotations(extra_columns: list[str]) -> tuple[dict[str, str], set[str]]:
    annotations: dict[str, str] = {}
    flags: set[str] = set()
    for raw_token in extra_columns:
        token = raw_token.strip()
        if not token:
            continue
        if "=" in token:
            key, value = token.split("=", 1)
            annotations[_normalize_header_key(key)] = value.strip()
        else:
            flags.add(token.lower())
    return annotations, flags


def ped_clinical_status(
    phenotype: str,
    *,
    annotations: dict[str, str],
    flags: set[str],
) -> str | None:
    for key in ("clinicalstatus", "status", "phenotype"):
        value = annotations.get(key)
        if value is None:
            continue
        normalized = normalize_ped_status(value)
        if normalized is not None:
            return normalized
    for flag in flags:
        normalized = normalize_ped_status(flag)
        if normalized is not None:
            return normalized
    return normalize_ped_status(phenotype)


def ped_role_hint(
    *,
    annotations: dict[str, str],
    flags: set[str],
) -> str | None:
    for key in ("role", "sampletype", "type"):
        value = annotations.get(key)
        if value is None:
            continue
        normalized = value.strip().lower()
        if normalized in PED_ROLE_VALUES:
            return normalized
    for flag in flags:
        if flag in PED_ROLE_VALUES:
            return flag
    return None


def iter_raw_ped_rows(
    text_value: str,
    *,
    skip_comments: bool,
    malformed_rows: list[tuple[int, int]] | None = None,
) -> Iterator[RawPedRow]:
    """Yield tokenized 6+-column PED rows; optionally record ``(line_no, column_count)`` for short lines."""
    for line_no, line in enumerate(text_value.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or (skip_comments and stripped.startswith("#")):
            continue
        parts = stripped.split()
        if len(parts) < 6:
            if malformed_rows is not None:
                malformed_rows.append((line_no, len(parts)))
            continue
        family_id, individual_id, father_id, mother_id, sex, phenotype = parts[:6]
        yield RawPedRow(
            line_no=line_no,
            family_id=family_id,
            individual_id=individual_id,
            father_id=father_id,
            mother_id=mother_id,
            sex=sex,
            phenotype=phenotype,
            extra_columns=parts[6:],
        )


def _require_storable_id(value: str, *, kind: str) -> None:
    problem = identifier_problem(value)
    if problem is not None:
        raise HTTPException(
            status_code=400,
            detail=f"{kind} '{visible(value)}' {problem}. {IDENTIFIER_RULE}",
        )


def parse_ped_families(text_value: str) -> dict[str, list[dict[str, str]]]:
    """Parse a direct PED upload into ``{family_id: [member_dict, ...]}`` and validate IDs."""
    if not any(line.strip() for line in text_value.splitlines()):
        raise HTTPException(status_code=400, detail="PED file is empty")
    families: dict[str, list[dict[str, str]]] = {}
    for row in iter_raw_ped_rows(text_value, skip_comments=False):
        families.setdefault(row.family_id, []).append(
            {
                "iid": row.individual_id,
                "pid": row.father_id,
                "mid": row.mother_id,
                "sex": row.sex,
                "phen": row.phenotype,
            }
        )
    for family_id, members in families.items():
        _require_storable_id(family_id, kind="Family ID")
        for member in members:
            _require_storable_id(member["iid"], kind="Sample ID")
            for parent_id in (member["pid"], member["mid"]):
                if parent_id not in {"", "0"}:
                    _require_storable_id(parent_id, kind="Parent ID")
    return families


def parse_ped_text_strict(text_value: str) -> tuple[ParsedPed | None, list[FamilyImportValidationIssue]]:
    """Parse a package PED file with strict validation of sex, status, duplicates, and parent links."""
    errors: list[FamilyImportValidationIssue] = []
    members: list[PedMember] = []
    seen_samples: set[str] = set()
    duplicate_samples: set[str] = set()
    malformed_rows: list[tuple[int, int]] = []
    raw_rows = list(iter_raw_ped_rows(text_value, skip_comments=True, malformed_rows=malformed_rows))

    for line_no, col_count in malformed_rows:
        errors.append(
            _issue(
                "ped_malformed_row",
                f"PED row {line_no} has {col_count} columns; expected at least 6",
            )
        )

    for row in raw_rows:
        annotations, flags = parse_ped_annotations(row.extra_columns)
        normalized_sex = normalize_ped_sex(row.sex)
        clinical_status = ped_clinical_status(row.phenotype, annotations=annotations, flags=flags)
        role_hint = ped_role_hint(annotations=annotations, flags=flags)
        if row.individual_id in seen_samples:
            duplicate_samples.add(row.individual_id)
        seen_samples.add(row.individual_id)
        if normalized_sex is None:
            errors.append(
                _issue(
                    "ped_invalid_sex",
                    f"PED row {row.line_no} has unsupported sex code '{row.sex}'",
                    sample_id=row.individual_id,
                )
            )
            normalized_sex = row.sex
        if clinical_status is None:
            errors.append(
                _issue(
                    "ped_invalid_phenotype",
                    f"PED row {row.line_no} has unsupported phenotype/status '{row.phenotype}'",
                    sample_id=row.individual_id,
                )
            )
            clinical_status = "unknown"
        members.append(
            PedMember(
                family_id=row.family_id,
                iid=row.individual_id,
                pid=row.father_id,
                mid=row.mother_id,
                sex=normalized_sex,
                phen=row.phenotype,
                line_no=row.line_no,
                clinical_status=clinical_status,
                role_hint=role_hint,
                extra=dict(annotations),
                extra_columns=row.extra_columns,
            )
        )

    if not members:
        errors.append(_issue("ped_empty", "PED file does not contain any sample rows"))
        return None, errors
    for sample_id in sorted(duplicate_samples):
        errors.append(_issue("ped_duplicate_sample", f"PED sample ID is duplicated: {sample_id}", sample_id=sample_id))

    sample_ids = [member.iid for member in members]
    sample_id_set = set(sample_ids)
    member_by_id = {member.iid: member for member in members}
    for member in members:
        if member.pid not in {"", "0"} and member.pid not in sample_id_set:
            errors.append(
                _issue(
                    "ped_missing_father",
                    f"Father ID '{member.pid}' for sample '{member.iid}' is not present in the PED",
                    sample_id=member.iid,
                )
            )
        if member.mid not in {"", "0"} and member.mid not in sample_id_set:
            errors.append(
                _issue(
                    "ped_missing_mother",
                    f"Mother ID '{member.mid}' for sample '{member.iid}' is not present in the PED",
                    sample_id=member.iid,
                )
            )
        father = member_by_id.get(member.pid)
        mother = member_by_id.get(member.mid)
        if father is not None and father.sex == "2":
            errors.append(
                _issue(
                    "ped_father_sex_mismatch",
                    f"Father ID '{member.pid}' for sample '{member.iid}' has female sex in the PED",
                    sample_id=member.iid,
                )
            )
        if mother is not None and mother.sex == "1":
            errors.append(
                _issue(
                    "ped_mother_sex_mismatch",
                    f"Mother ID '{member.mid}' for sample '{member.iid}' has male sex in the PED",
                    sample_id=member.iid,
                )
            )

    family_ids = list(dict.fromkeys(member.family_id for member in members))
    return ParsedPed(
        family_ids=family_ids,
        members=members,
        sample_ids=sample_ids,
        text="\n".join(
            " ".join(
                [
                    member.family_id,
                    member.iid,
                    member.pid,
                    member.mid,
                    member.sex,
                    member.phen,
                    *member.extra_columns,
                ]
            )
            for member in members
        ),
    ), errors
