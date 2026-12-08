"""The people a family's variant search reads: its samples, joined by their same-individual links.

One person may be sampled more than once: the blood, liver and muscle of a patient with a
mitochondrial disorder, say, each a member of the family linked to the others as the same
individual (``same_individual``). The inheritance modes, the segregation flags, compound het and
the second hit read people, not samples (the owner's decision of 2026-12-02): an affected person
carries a variant when one of their samples does, so a variant in one tissue alone, or one a
sample's call missed, is kept; an unaffected person carries it in none of their samples.

A person is affected when one of their samples is, and unaffected when one is and none is
affected: a sample of unknown status takes its person's (the statuses of one person's samples
agree, ``same_individual.person_value_conflict``). A person of unknown status is neither. The
samples only another analysis's package lists (``AnalysisScope.left_out_members``) are not read,
as the analysis's callset holds no call of them; a person none of whose samples is left is not
read either.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import chain
from typing import Any, Collection, Mapping, Sequence

from .clinical_status import is_unaffected
from .same_individual import persons, same_individual_pairs

# A person, as the samples the search reads of them, in the family's order of samples.
Person = tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FamilyPeople:
    """The people of a family an analysis reads, each in the order of their first sample."""

    people: tuple[Person, ...] = ()
    affected: tuple[Person, ...] = ()
    unaffected: tuple[Person, ...] = ()

    @property
    def affected_samples(self) -> tuple[str, ...]:
        """Every sample of the affected people."""
        return tuple(chain.from_iterable(self.affected))

    @property
    def unaffected_samples(self) -> tuple[str, ...]:
        """Every sample of the unaffected people."""
        return tuple(chain.from_iterable(self.unaffected))

    def samples_of(self, sample: str) -> Person:
        """The samples of ``sample``'s person: ``sample`` alone when the analysis reads no
        person of it."""
        return next((person for person in self.people if sample in person), (sample,))


def family_people(
    sample_rows: Sequence[Mapping[str, Any]],
    relationship_rows: Sequence[Mapping[str, Any]],
    *,
    affected: Collection[str],
    left_out: Collection[str] = frozenset(),
) -> FamilyPeople:
    """The people of the family's members (``sample_rows``: ``sample_id``, ``clinical_status``)
    that its same-individual links (``relationship_rows``) make, the samples ``left_out`` left
    out. ``affected`` are the affected members' samples (``FamilyMetadataContext.affected_sample_names``);
    an unaffected member has the clinical status ``unaffected``."""
    samples = [
        sample_id
        for row in sample_rows
        if (sample_id := str(row.get("sample_id") or "").strip()) and sample_id not in left_out
    ]
    affected_samples = set(affected)
    unaffected = {
        str(row.get("sample_id") or "").strip()
        for row in sample_rows
        if is_unaffected(row.get("clinical_status"))
    }
    people = tuple(tuple(person) for person in persons(samples, same_individual_pairs(relationship_rows)))
    affected_people = tuple(person for person in people if not affected_samples.isdisjoint(person))
    return FamilyPeople(
        people=people,
        affected=affected_people,
        unaffected=tuple(
            person for person in people if person not in affected_people and not unaffected.isdisjoint(person)
        ),
    )
