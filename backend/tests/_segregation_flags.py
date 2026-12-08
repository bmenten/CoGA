"""The segregation flags of a small-variant record a unit test builds by hand.

The family search reads the single-variant inheritance modes a variant fits from the SQL its
inheritance filter applies (``_small_segregation_flag_columns``, built from
``_small_inheritance_mode_clauses``): each record it fetches for the ranking or a paired
search carries them (``SmallVariantRecord.segregation``), and a record without them is
refused where they are read. A record a unit test builds, or a fake fetch returns, has none;
these helpers give it the flags the SQL computes for it, by the same rules, which the
real-ClickHouse filter spec holds the SQL to
(``integration/test_small_variant_filter_parity_clickhouse.py``). Each reads people
(``FamilyPeople``), a person carrying a call when one of their samples does:

* de novo / dominant: one copy in every affected person (a heterozygous call or, for a male
  where he is hemizygous, an ALT-only call), no ALT call in any unaffected person;
* dominant with incomplete penetrance: one copy in every affected person, whatever an
  unaffected person carries;
* homozygous recessive: off chromosome X, homozygous ALT in every affected person and in no
  unaffected one;
* X-linked: on chromosome X, an ALT call in every affected person, none in an unaffected
  male, and no unaffected female homozygous.

Without an affected person a variant fits no mode.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from backend.app.services.clickhouse_variant_records import SmallSegregationFlags, SmallVariantRecord
from backend.app.services.data_scope import normalize_chromosome
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_people import FamilyPeople, Person
from backend.app.services.genotypes import ALT_CLASSES, HET, HOM_ALT, classify_genotype
from backend.app.services.sex_chromosomes import hemizygous_chromosome

_MALE = frozenset({"m", "male", "1"})


def segregation_flags(
    record: SmallVariantRecord,
    *,
    affected: Sequence[Person],
    unaffected: Sequence[Person],
    sexes: Mapping[str, str] | None = None,
    assembly_name: str | None = "GRCh38",
) -> SmallSegregationFlags:
    """The modes ``record`` fits, its family's people being ``affected`` and ``unaffected``,
    each as their samples."""
    if not affected:
        return SmallSegregationFlags(
            de_novo_dominant=False,
            dominant_incomplete_penetrance=False,
            recessive_homozygous=False,
            x_linked=False,
        )
    classes = {call.sample: classify_genotype(call.gt) for call in record.calls}
    sex = {sample: str(value).strip().lower() for sample, value in (sexes or {}).items()}
    on_x = normalize_chromosome(record.chr).upper().removeprefix("CHR") in {"X", "23"}
    hemizygous = hemizygous_chromosome(assembly_name, record.chr, record.start) is not None

    def male(person: Person) -> bool:
        return any(sex.get(sample, "") in _MALE for sample in person)

    def has_alt(person: Person) -> bool:
        return any(classes.get(sample) in ALT_CLASSES for sample in person)

    def homozygous(person: Person) -> bool:
        return any(classes.get(sample) == HOM_ALT for sample in person)

    def one_copy(person: Person) -> bool:
        return any(classes.get(sample) == HET for sample in person) or (
            hemizygous and male(person) and homozygous(person)
        )

    return SmallSegregationFlags(
        de_novo_dominant=all(one_copy(person) for person in affected)
        and not any(has_alt(person) for person in unaffected),
        dominant_incomplete_penetrance=all(one_copy(person) for person in affected),
        recessive_homozygous=not on_x
        and all(homozygous(person) for person in affected)
        and not any(homozygous(person) for person in unaffected),
        x_linked=on_x
        and all(has_alt(person) for person in affected)
        and not any(has_alt(person) if male(person) else homozygous(person) for person in unaffected),
    )


def flag(records: Iterable[SmallVariantRecord], **members: Any) -> list[SmallVariantRecord]:
    """Copies of ``records``, each with its flags (``segregation_flags``'s keywords), as a fetch
    with ``segregation_flags`` returns them."""
    return [replace(record, segregation=segregation_flags(record, **members)) for record in records]


def members_of(context: FamilyMetadataContext) -> dict[str, Any]:
    """``segregation_flags``'s keywords for a family's context, as the SQL reads it: its
    affected and unaffected people, their sexes and its assembly."""
    from backend.app.services.small_variant_inheritance_pairs import _sample_sex_map

    people = context.people
    return {
        "affected": people.affected,
        "unaffected": people.unaffected,
        "sexes": _sample_sex_map(context.sample_rows),
        "assembly_name": context.assembly_name,
    }


def one_sample_people(affected: Iterable[str], unaffected: Iterable[str] = ()) -> FamilyPeople:
    """The people of a family each of whose members is a person of their own, sampled once:
    ``affected`` and ``unaffected``."""
    affected_people = tuple((sample,) for sample in affected)
    unaffected_people = tuple((sample,) for sample in unaffected)
    return FamilyPeople(
        people=(*affected_people, *unaffected_people), affected=affected_people, unaffected=unaffected_people
    )
