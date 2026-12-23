from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .family_identifiers import identifier_problem, visible
from .family_package_records import (
    PACKAGE_IMPORTS_KEY,
    family_package_records,
    record_members,
)
from . import ped_service
from .same_individual import PERSON_STATUS_FIELDS, person_of, person_value_conflict, same_individual_groups, same_individual_pairs

from .family_package_common import FamilyPackageBundle, ParsedPed
from .family_package_manifest import _manifest_relationships, _parse_ped_text_strict, _ped_members_for_import


async def _fetch_existing_family(
    session: AsyncSession,
    *,
    family_id: str,
) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            """
            SELECT
                f.id::text AS family_uuid,
                f.metadata,
                f.purpose,
                COALESCE(
                    ARRAY_AGG(DISTINCT s.sample_id) FILTER (WHERE s.sample_id IS NOT NULL),
                    '{}'::text[]
                ) AS sample_ids
            FROM families f
            LEFT JOIN samples s ON s.family_id = f.id
            WHERE f.family_id = :family_id
            GROUP BY f.id
            """
        ),
        {"family_id": family_id},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


def _json_object(value: Any) -> dict[str, Any]:
    """A jsonb object as a dict of its own (a deep copy); {} for anything else."""
    return json.loads(json.dumps(value, default=str)) if isinstance(value, dict) else {}


def _held_member_statuses(row: Mapping[str, Any]) -> dict[str, Any]:
    """A member's statuses as the family holds them, named as ``_package_members`` names a
    package's."""
    return {
        "clinical_status": row.get("clinical_status") or "unknown",
        "carrier_status": row.get("carrier_status") or "unknown",
        "carrier_type": row.get("carrier_type") or None,
        "carrier_evidence": _json_object(row.get("carrier_evidence")),
    }


_SEX_NAMES = {"1": "male", "2": "female"}


def _member_described(member: Any) -> tuple[str, str | None, str | None]:
    """A member's sex and parents, as two pedigrees are compared."""
    return (
        _SEX_NAMES.get(member.sex, "unknown"),
        member.pid if member.pid not in {"", "0"} else None,
        member.mid if member.mid not in {"", "0"} else None,
    )


def _shown(described: tuple[str, str | None, str | None]) -> str:
    sex, father, mother = described
    return f"{sex}, father {father or 'none'}, mother {mother or 'none'}"


# A member's values an import of one of several analyses compares with the family's, named as a
# message names them: its sex and parents (the pedigree), and its statuses.
MEMBER_PEDIGREE_FIELDS: tuple[str, ...] = ("sex", "father_id", "mother_id")


MEMBER_STATUS_FIELDS: tuple[str, ...] = ("clinical_status", "carrier_status", "carrier_type", "carrier_evidence")


_MEMBER_VALUE_NAMES: dict[str, str] = {
    "sex": "sex",
    "father_id": "father",
    "mother_id": "mother",
    "clinical_status": "clinical status",
    "carrier_status": "carrier status",
    "carrier_type": "carrier type",
    "carrier_evidence": "carrier evidence",
}


def _known_member_value(value: Any) -> bool:
    """Whether a member's value is known: not unknown, none, or empty."""
    if isinstance(value, Mapping):
        return bool(value)
    return value is not None and str(value).strip() not in {"", "0", "unknown", "und"}


def _member_value_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value) if _known_member_value(value) else "unknown"


@dataclass(frozen=True)
class MemberValues:
    """A member's values after an import of one of several analyses (``merge_member_values``):
    the family's known ones kept, its unknown ones filled from the package (``merged``), with a
    sentence for each known value the package states otherwise (``conflicts``) and for each it
    fills (``filled``), each as ``(sample ID, sentence)``."""

    merged: dict[str, Any]
    conflicts: tuple[tuple[str, str], ...] = ()
    filled: tuple[tuple[str, str], ...] = ()


def merge_member_values(
    sample_id: str, *, given: Mapping[str, Any], held: Mapping[str, Any], fields: Iterable[str]
) -> MemberValues:
    """A member's ``fields`` as an import of one of a family's several analyses leaves them (the
    owner's decision of 2026-11-20): each value the family holds known (``held``) is kept, one it
    holds unknown takes the package's (``given``), and a known value of the package that differs
    from a known one of the family is a conflict, which refuses the import."""
    merged: dict[str, Any] = {}
    conflicts: list[tuple[str, str]] = []
    filled: list[tuple[str, str]] = []
    for field_name in fields:
        wanted, kept = given.get(field_name), held.get(field_name)
        merged[field_name] = kept
        if not _known_member_value(wanted) or wanted == kept:
            continue
        name = _MEMBER_VALUE_NAMES.get(field_name, field_name)
        if _known_member_value(kept):
            conflicts.append(
                (
                    sample_id,
                    f"{sample_id}'s {name} is {_member_value_text(wanted)} in the package, "
                    f"{_member_value_text(kept)} in CoGA",
                )
            )
        else:
            merged[field_name] = wanted
            filled.append((sample_id, f"{sample_id}'s {name}, unknown in CoGA, is {_member_value_text(wanted)} in the package"))
    return MemberValues(merged=merged, conflicts=tuple(conflicts), filled=tuple(filled))


@dataclass(frozen=True)
class OtherAnalyses:
    """What a family holds of analyses other than the one a package import is for
    (``other_analyses_of``): the keys of their package records (``analyses``), and the members an
    import of this analysis keeps though its package does not list them (``kept``). False when the
    family holds no other analysis: the package is then the source of its pedigree."""

    analyses: tuple[str, ...] = ()
    kept: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.analyses)


async def other_analyses_of(session: AsyncSession, *, family_id: str, analysis: str) -> OtherAnalyses:
    """The family's analyses other than ``analysis`` (an analysis's key; its package records of
    other keys, ``family_package_records``): a monogenic NIPT, for an import of the conventional
    NIPT of the same pregnancy, or of an earlier one. With one, an import of ``analysis`` keeps every active member of the family
    but those only its own analysis's record lists: the other packages' members, and those added
    or renamed in the members editor, whom no record lists. Empty for a family that does not exist,
    or holds no other analysis."""
    row = (
        await session.execute(
            text(
                """
                SELECT f.metadata -> 'package_imports' AS package_imports,
                       ARRAY(
                           SELECT s.sample_id
                           FROM family_members fm
                           JOIN samples s ON s.id = fm.sample_id
                           WHERE fm.family_id = f.id AND fm.active
                           ORDER BY s.sample_id
                       ) AS active_members
                FROM families f
                WHERE f.family_id = :family_id
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    if row is None:
        return OtherAnalyses()
    records = family_package_records({PACKAGE_IMPORTS_KEY: _json_object(row.get("package_imports"))})
    key = analysis
    analyses = tuple(sorted(other for other in records if other != key))
    if not analyses:
        return OtherAnalyses()
    listed_by_others = set().union(*(record_members(records[analysis]) for analysis in analyses))
    own_only = set(record_members(records.get(key))) - listed_by_others
    active = {str(sample_id) for sample_id in row.get("active_members") or ()}
    return OtherAnalyses(analyses=analyses, kept=frozenset(active - own_only))


@dataclass(frozen=True)
class MemberDifferences:
    """How the members of a package differ from its family in CoGA (``family_member_differences``):
    the sample IDs of the package's members the family lacks (``added``) and of the family's
    members the package lacks (``missing``), and a sentence for each member whose sex or parents
    differ (``changed``). For a family that holds another analysis, a member it holds is compared
    value by value instead (``merge_member_values``): a sentence for each known value of the
    package that differs from a known one of the family (``conflicting``, which refuses the import
    whatever its mode) and for each unknown one it fills (``filled``); ``others`` names those
    analyses. False when they agree, or the family does not exist."""

    added: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    changed: tuple[tuple[str, str], ...] = ()
    conflicting: tuple[tuple[str, str], ...] = ()
    filled: tuple[tuple[str, str], ...] = ()
    others: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.added or self.missing or self.changed or self.conflicting or self.filled)

    @property
    def kept_by_an_update(self) -> bool:
        """An update takes the package: it adds members, and changes none the family holds."""
        return not self.missing and not self.changed

    def sentences(self) -> list[str]:
        """One sentence per member that differs, in sample-ID order."""
        described = [
            *((sample_id, f"{sample_id} is a member of the package, not of the family") for sample_id in self.added),
            *((sample_id, f"{sample_id} is a member of the family, not of the package") for sample_id in self.missing),
            *self.changed,
        ]
        return [sentence for _sample_id, sentence in sorted(described)]


# The issue of a package whose same-individual link names a sample the import cannot link, and
# the warning of one whose link an update does not make.
SAME_INDIVIDUAL_OUTSIDE = "package_same_individual_outside"


SAME_INDIVIDUAL_NOT_MADE = "package_same_individual_not_made"


def package_same_individual_links(bundle: FamilyPackageBundle) -> list[tuple[str, str]]:
    """The package's same-individual links (``family.relationships.same_individual``), as pairs of
    sample IDs as the package writes them."""
    return same_individual_pairs(_manifest_relationships(bundle.manifest))


@dataclass(frozen=True)
class FamilySamplesHeld:
    """What the family ``family_id`` holds of the samples a package's same-individual links name:
    its active members' sample IDs (``members``) and its same-individual links between them
    (``links``). Empty for a family that does not exist."""

    family_id: str | None
    members: frozenset[str] = frozenset()
    links: tuple[tuple[str, str], ...] = ()


async def family_samples_held(session: AsyncSession, *, family_id: str | None) -> FamilySamplesHeld:
    """The family's active members and its same-individual links (``FamilySamplesHeld``)."""
    if not family_id or identifier_problem(family_id) is not None:
        return FamilySamplesHeld(family_id)
    members = await session.execute(
        text(
            """
            SELECT s.sample_id
            FROM family_members fm
            JOIN families f ON f.id = fm.family_id
            JOIN samples s ON s.id = fm.sample_id
            WHERE f.family_id = :family_id AND fm.active
            """
        ),
        {"family_id": family_id},
    )
    links = await session.execute(
        text(
            """
            SELECT sa.sample_id, sb.sample_id
            FROM family_relationships fr
            JOIN families f ON f.id = fr.family_id
            JOIN samples sa ON sa.id = fr.sample_id_a
            JOIN samples sb ON sb.id = fr.sample_id_b
            WHERE f.family_id = :family_id AND fr.active AND fr.relationship_type = 'same_individual'
            """
        ),
        {"family_id": family_id},
    )
    return FamilySamplesHeld(
        family_id,
        frozenset(str(row[0]) for row in members),
        tuple((str(row[0]), str(row[1])) for row in links),
    )


def same_individual_outside(
    links: Iterable[tuple[str, str]],
    *,
    package_ids: Collection[str],
    held: FamilySamplesHeld,
    kept: Collection[str] | None = None,
) -> str | None:
    """Why a package's same-individual ``links`` cannot be made: a sample one names is neither a
    member of the package (``package_ids``) nor an active member of the family (the plasma of the
    monogenic NIPT, whose package was not imported yet). ``kept``, for an overwrite: the members
    the packages of the family's other analyses listed, the only members of the family it keeps
    beside its own; a member neither lists is made inactive, and a link to it cannot be made
    either. A sample is named as its ID is written, case included. None when every sample is
    held."""
    named = sorted({sample_id for link in links for sample_id in link if sample_id not in package_ids})
    staying = held.members if kept is None else held.members & set(kept)
    missing = [sample_id for sample_id in named if sample_id not in staying]
    if not missing:
        return None
    family = f"family '{visible(held.family_id or '')}'"
    shown = ", ".join(map(visible, missing))
    one = len(missing) == 1
    left_out = [sample_id for sample_id in missing if sample_id in held.members]
    if left_out:
        return (
            f"The package links {shown} to one of its members as the same individual, but the overwrite makes "
            f"{'that member' if one else 'those members'} of {family} inactive: neither this package nor "
            "another analysis's lists "
            f"{'it' if one else 'them'}. Add {'it' if one else 'them'} to the package, or take the link out."
        )
    other_case = sorted(
        {
            visible(held_id)
            for held_id in [*held.members, *package_ids]
            for sample_id in missing
            if held_id.lower() == sample_id.lower()
        }
    )
    return (
        f"The package links {shown} to one of its members as the same individual, but {family} does not hold "
        f"{'that sample' if one else 'those samples'}: import the package that lists "
        f"{'it' if one else 'them'} first, or link the samples in the family's members editor "
        "once both are in the family."
        + (
            f" A sample is named as its ID is written: the package or the family holds {', '.join(other_case)}."
            if other_case
            else ""
        )
    )


def same_individual_not_made(
    links: Iterable[tuple[str, str]], *, held: FamilySamplesHeld
) -> list[tuple[str, str]]:
    """The package's same-individual ``links`` between two samples the family holds already that
    the family does not link (directly or through another sample): an update, which adds only the
    links of the members it adds, does not make them; an overwrite does."""
    person = person_of(held.links)
    return [
        (first, second)
        for first, second in dict.fromkeys((min(link), max(link)) for link in links)
        if first in held.members
        and second in held.members
        and person.get(first, first) != person.get(second, second)
    ]


def same_individual_not_made_message(links: list[tuple[str, str]], *, family_id: str) -> str:
    """The warning that an update does not make the package's same-individual ``links``
    (``same_individual_not_made``)."""
    shown = "; ".join(f"{visible(first)} and {visible(second)}" for first, second in links)
    return (
        f"The package links {shown} as the same individual, and family '{visible(family_id)}' holds "
        f"{'both samples' if len(links) == 1 else 'those samples'} without that link: an update adds only the "
        "links of the members it adds. Link them in the family's members editor, or overwrite, which makes the "
        "package's links the family's."
    )


async def same_individual_outside_message(
    session: AsyncSession, *, family_id: str | None, bundle: FamilyPackageBundle, overwrite: bool = False
) -> str | None:
    """Why a package's same-individual links cannot be made (``same_individual_outside``), for an
    import into the family ``family_id``, an ``overwrite`` or not. None when they can."""
    links = package_same_individual_links(bundle)
    if not links:
        return None
    kept = (
        (await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key)).kept
        if overwrite and family_id
        else None
    )
    return same_individual_outside(
        links,
        package_ids={sample_id.strip() for sample_id in bundle.ped.sample_ids},
        held=await family_samples_held(session, family_id=family_id),
        kept=kept,
    )


async def _held_member_values(session: AsyncSession, *, family_id: str) -> dict[str, dict[str, Any]]:
    """The statuses of the family's active members, by sample ID."""
    rows = await session.execute(
        text(
            """
            SELECT s.sample_id, fm.clinical_status, fm.carrier_status, fm.carrier_type, fm.carrier_evidence
            FROM families f
            JOIN family_members fm ON fm.family_id = f.id
            JOIN samples s ON s.id = fm.sample_id
            WHERE f.family_id = :family_id AND fm.active
            """
        ),
        {"family_id": family_id},
    )
    return {str(row["sample_id"]): _held_member_statuses(dict(row)) for row in rows.mappings().all()}


async def family_member_differences(
    session: AsyncSession,
    *,
    family_id: str,
    ped: ParsedPed,
    analysis: str,
    members: Iterable[Mapping[str, Any]] | None = None,
) -> MemberDifferences:
    """How the members of a package (``ped``, made of its ``family.add_members``; ``members``, the
    package's members with the statuses its manifest gives them, ``_package_members``, else read
    from ``ped`` alone) of the analysis ``analysis`` (its key) differ from the family ``family_id`` as CoGA holds it
    (``ped_service.build_pedigree_text``): a member of the one the other lacks, or one whose sex or
    parents differ. Empty when the family does not exist, or agrees. The package's members are the
    pedigree an import reads (the owner's decision of 2026-11-10): an update adds the members the
    family lacks and changes none it holds; an overwrite makes the package's members the pedigree
    of its analysis (``take_package_pedigree``).

    A family that holds another analysis (``other_analyses_of``) is more than this package's
    pedigree: a member the package lacks that the import keeps is not missing (the monogenic NIPT's
    trio, for a conventional NIPT package that lists the plasma alone), and a member the family
    holds keeps every value it knows (the owner's decision of 2026-11-20): its sex, parents and
    statuses are compared value by value (``merge_member_values``), the package filling an unknown
    one, and a known one it states otherwise refusing the import, whatever its mode."""
    if identifier_problem(family_id) is not None:
        return MemberDifferences()
    if await _fetch_existing_family(session, family_id=family_id) is None:
        return MemberDifferences()
    others = await other_analyses_of(session, family_id=family_id, analysis=analysis)
    try:
        stored_text = await ped_service.build_pedigree_text(session, family_id=family_id)
    except HTTPException:
        return MemberDifferences()
    stored, _errors = _parse_ped_text_strict(stored_text) if stored_text.strip() else (None, [])
    held = {member.iid: _member_described(member) for member in (stored.members if stored is not None else [])}
    given = {member.iid: _member_described(member) for member in ped.members}
    added = tuple(sorted(given.keys() - held.keys()))
    missing = tuple(sorted(held.keys() - given.keys() - others.kept))
    shared = sorted(held.keys() & given.keys())
    if not others:
        return MemberDifferences(
            added=added,
            missing=missing,
            changed=tuple(
                (sample_id, f"{sample_id} is {_shown(given[sample_id])} in the package, {_shown(held[sample_id])} in CoGA")
                for sample_id in shared
                if held[sample_id] != given[sample_id]
            ),
        )
    package_members = {
        str(member["sample_id"]): member for member in (members if members is not None else _ped_members_for_import(ped))
    }
    held_statuses = await _held_member_values(session, family_id=family_id)
    conflicting: list[tuple[str, str]] = []
    filled: list[tuple[str, str]] = []
    for sample_id in shared:
        values = merge_member_values(
            sample_id,
            given={
                **dict(zip(MEMBER_PEDIGREE_FIELDS, given[sample_id])),
                **{
                    field_name: (package_members.get(sample_id) or {}).get(field_name)
                    for field_name in MEMBER_STATUS_FIELDS
                },
            },
            held={**dict(zip(MEMBER_PEDIGREE_FIELDS, held[sample_id])), **held_statuses.get(sample_id, {})},
            fields=(*MEMBER_PEDIGREE_FIELDS, *MEMBER_STATUS_FIELDS),
        )
        conflicting.extend(values.conflicts)
        filled.extend(values.filled)
    return MemberDifferences(
        added=added,
        missing=missing,
        conflicting=tuple(conflicting),
        filled=tuple(filled),
        others=others.analyses,
    )


def _listed(sentences: list[str]) -> str:
    return "; ".join(sentences[:5]) + (f"; and {len(sentences) - 5} more" if len(sentences) > 5 else "")


def members_differ_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says how a package's members differ from its family in CoGA, beyond the
    members it adds, and what the import can do with it."""
    return (
        f"The package's members differ from family '{family_id}' in CoGA: {_listed(differences.sentences())}. "
        "An update adds members and changes none the family holds: correct the package to the family's "
        "members, or overwrite, which makes the package's members the family's pedigree."
    )


def members_added_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says which members a package adds to its family in CoGA."""
    return (
        f"The package adds members to family '{family_id}': {_listed(list(differences.added))}. "
        "The import adds them to the family's pedigree."
    )


def _analyses_named(analyses: Iterable[str]) -> str:
    return ", ".join(analyses) or "another analysis"


def same_individual_statuses_message(
    family_id: str, statuses: Mapping[str, Mapping[str, Any]], links: Iterable[tuple[str, str]]
) -> str | None:
    """The sentence that refuses an import after which two samples of one person (the family's
    same-individual ``links``, joined directly or through another sample) would differ on a known
    clinical or carrier status (``same_individual.PERSON_STATUS_FIELDS``; a status not known agrees
    with any), each member's ``statuses`` as the import leaves them. None when they agree."""
    for group in same_individual_groups(links):
        conflict = person_value_conflict((statuses.get(sample_id, {}) for sample_id in group), PERSON_STATUS_FIELDS)
        if conflict is not None:
            label, known = conflict
            named = ", ".join(map(visible, group[:-1])) + f" and {visible(group[-1])}"
            return (
                f"The package's statuses cannot be those of family '{visible(family_id)}': {named} are linked as "
                f"the same individual but their {label} differs ({', '.join(known)}). The samples of one person "
                "agree on their statuses: correct the package, or the members in the family's members editor first."
            )
    return None


def member_values_conflict_message(
    family_id: str, others: OtherAnalyses | Iterable[str], conflicts: Iterable[tuple[str, str]]
) -> str:
    """The sentence that refuses an import of one of a family's several analyses whose package
    states a known value of a member otherwise than the family: the member and both values."""
    analyses = others.analyses if isinstance(others, OtherAnalyses) else tuple(others)
    sentences = [sentence for _sample_id, sentence in sorted(conflicts)]
    return (
        f"The package gives members of family '{family_id}' values other than those CoGA holds: "
        f"{_listed(sentences)}. The family holds another analysis ({_analyses_named(analyses)}), whose "
        "members keep every value the family knows: an import, with update or overwrite, only fills "
        "a value the family does not know. Correct the package, or change the member in the family's "
        "members editor first."
    )


def members_filled_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says which values a package fills of the members its family holds."""
    sentences = [sentence for _sample_id, sentence in sorted(differences.filled)]
    return (
        f"The package gives members of family '{family_id}' values CoGA does not know yet: "
        f"{_listed(sentences)}. The import fills them in, and keeps every value the family knows."
    )
