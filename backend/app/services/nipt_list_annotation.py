"""The monogenic NIPT variant list's records, annotated where a step reads their annotation.

The list (``nipt_service.get_family_nipt_variants``) reads up to ``NIPT_VARIANT_FETCH_LIMIT``
records of its search, classifies them and keeps those of its view, then shows one page. The
search's annotation filters run in its SQL, and the classification reads the records' calls
alone (``build_nipt_observations``, ``classify_site``). So the list reads its records without
their annotation and annotates the records whose annotation one of its steps reads, before that
step runs:

* the protection of an allele on the assay's artifact list (its population frequency);
* the recessive pairing (each carrier variant's gene and whether it has a population frequency);
* the de novo triage (impact, SpliceAI, population frequency, rsID);
* the recurrence's protection (its population frequency), which the recurrence filter and every
  listed variant read;
* the page's payload.

Each record is annotated once, by the read an annotated fetch ends with
(``annotate_small_variant_records``), so each step reads it as it would read it from that fetch.
"""

from __future__ import annotations

from collections.abc import Container, Sequence
from typing import Protocol

from .clickhouse_family_annotations import annotate_small_variant_records
from .clickhouse_variant_records import SmallVariantRecord
from .family_metadata_context import FamilyMetadataContext


class _HoldsRecord(Protocol):
    record: SmallVariantRecord


class ListAnnotation:
    """The list's records annotated so far, by variant id: with ``annotated``, a kept list's
    page, whose records of those ids hold their annotation already."""

    def __init__(self, context: FamilyMetadataContext, *, annotated: frozenset[str] = frozenset()) -> None:
        self._context = context
        self._annotated: set[str] = set(annotated)

    @property
    def annotated(self) -> frozenset[str]:
        """The variant ids annotated so far."""
        return frozenset(self._annotated)

    async def records(
        self, records: Sequence[SmallVariantRecord], wanted: Container[str]
    ) -> list[SmallVariantRecord]:
        """``records``, those whose variant id is in ``wanted`` annotated."""
        annotated = {
            record.variant_id: record
            for record in await self._annotate([record for record in records if record.variant_id in wanted])
        }
        return [annotated.get(record.variant_id, record) for record in records]

    async def items(self, items: Sequence[_HoldsRecord]) -> None:
        """Annotate the record of each of ``items`` not annotated yet."""
        pending = [item for item in items if item.record.variant_id not in self._annotated]
        for item, record in zip(pending, await self._annotate([item.record for item in pending]), strict=True):
            item.record = record

    async def _annotate(self, records: list[SmallVariantRecord]) -> list[SmallVariantRecord]:
        if not records:
            return []
        self._annotated.update(record.variant_id for record in records)
        return await annotate_small_variant_records(self._context, records)
