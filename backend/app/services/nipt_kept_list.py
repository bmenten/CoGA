"""The monogenic NIPT variant list, kept between requests: what names it, what it is computed
from, and where it is never read.

The list (``nipt_service.get_family_nipt_variants``) reads up to 5,001 rows of its search,
classifies them against the family's analysis, keeps the variants of its view and recurrence
filter, and shows one page. Its next page, the CSV export and the report page read that same
classified list, so each worker process keeps the last few it computed (``kept_computations``):
one is served only to a request for the same list (``NiptListKey``) whose inputs
(``NiptListInputs``), read again for each request, equal those it was computed from. The page
itself is made for each request from the kept list: each variant's review, internal cohort and
ClinVar payload, and the recurrence of a variant the recurrence filter did not count, are read
then.

What the list is computed from, and what it is keyed on:

* the family's calls and annotation: the family's small-variant data version, which every write
  of its rows moves, and which reads a value of its own while one runs, so the family's own
  import is never served from a kept list;
* the other families' rows the recurrence counts and the callset recurrence filter read: the
  assembly's settled small-variant version, which another family's write moves when a step of it
  ends, not when it begins. While another family on the assembly imports, a kept list may be
  served, and its recurrence counts lag that import until it ends (the owner's decision of
  2026-12-08); its end moves the version, and the next request computes the list again;
* the family's analysis (its fetal fraction, sex and artifact list, the QC gate's bound, the
  per-target coverage, the samples the analysis reads and CoGA's ClinVar release): its inputs,
  ``NiptAnalysisInputs``, compared whole;
* the search (filters, categories, confidence, view, de novo priority, recurrence filter), the
  analysis (family, assembly, projects, pregnancy, trio, assay) and the thresholds: the key;
* the review selection, the gene panel's genes and regions, the excluded genes' loci, and the
  assay's other cfDNA samples, their fathers and the families that own them: read for each
  request and compared whole.

A sign-out never reads a kept list: the signed record and the sign-out's drift check read the
NIPT analysis's reported variants fresh (``nipt_service.get_family_nipt_record``), and within
``fresh_nipt_reads``, which they run in, a request for a kept list is refused.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .clickhouse_family_small_items import ReviewSelection
from .clickhouse_variant_records import PanelFilterConstraints, Region
from .nipt_analysis_cache import NiptAnalysisInputs, NiptAnalysisKey

# How many lists a worker process keeps, and how many classified variants they hold together:
# two lists of the classification limit each (a variant holds its calls, and its annotation
# once a step has read it).
MAX_KEPT_LISTS = 8
MAX_KEPT_LIST_VARIANTS = 10_000


@dataclass(frozen=True, slots=True)
class NiptListKey:
    """Which list: of which analysis (``NiptAnalysisKey``), and of which search (its canonical
    JSON)."""

    analysis: NiptAnalysisKey
    search: str


@dataclass(slots=True)
class NiptListInputs:
    """What a list is computed from besides its key, read for each request: the family's
    small-variant data version and the assembly's settled one (``data_version``), the analysis's
    inputs, the review selection, the panel's genes and regions, the excluded genes' loci, and
    the assay's other cfDNA samples, their fathers and the families that own them."""

    data_version: str | None
    analysis: NiptAnalysisInputs
    review: ReviewSelection
    panel: PanelFilterConstraints
    excluded_gene_regions: tuple[Region, ...]
    recurrence_samples: tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]


_FRESH_ONLY: ContextVar[bool] = ContextVar("nipt_list_fresh_only", default=False)


@contextmanager
def fresh_nipt_reads() -> Iterator[None]:
    """Within it, no kept NIPT list is read (``refuse_kept_list``): what a sign-out freezes or
    checks is computed from the data as it is."""
    token = _FRESH_ONLY.set(True)
    try:
        yield
    finally:
        _FRESH_ONLY.reset(token)


def refuse_kept_list() -> None:
    """Refuse a kept NIPT list within ``fresh_nipt_reads``."""
    if _FRESH_ONLY.get():
        raise RuntimeError("A sign-out reads the NIPT analysis fresh, never a kept NIPT list.")
