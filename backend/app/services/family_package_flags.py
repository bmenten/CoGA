from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from typing import Any
from uuid import uuid4


from .coverage_content import COVERAGE_CONTENT_KEY, declared_coverage_content

from .family_package_common import FamilyPackageBundle


# `families.metadata.import_unfinished`: the package imports that have begun writing the
# family and not finished, one entry per import (``ImportMark``). An import records its
# entry before it writes anything of the family -- a new family is created with it -- and
# removes it when it ends: completed, failed and flagged `import_incomplete`, or put back
# to its state before the import. An entry that outlives its import marks one that stopped
# part-way, its process ended by a restart, a crash or running out of memory: what it was
# importing may be partly written. Only a later import that completes and imports again,
# replacing it (`overwrite`), what that import had not finished -- the same SNV callset (as
# stored: `auto` as each resolved it), the same samples -- removes the entry. An `update`
# cannot: it skips a dataset that already holds data, partial data included.
#
# A failed overwrite's restore is the exception. It rewrites the family's rows in every
# variant and track table, whichever import or single-file upload wrote them, so once it
# begins, its import's entry lists every dataset the family holds in ClickHouse
# (`imported_scopes`: ``merged_imported_scopes``, which the uploads add to as the imports
# do) besides its own, under `whole_family`, each with its scope (``whole_family_entry``). A restore that puts
# the family back, or that refuses to start, removes the entry too. One that fails
# part-way, or whose process stops in it, leaves it: any dataset of the family may then be
# partly written or missing, whichever import or upload wrote it. Each later import that
# completes with `overwrite` removes from it what it imported again, and each upload with
# `overwrite` what it brought again (``record_family_upload``); the entry goes with the
# last: the family has then been imported again in full. Nothing else removes it.
IMPORT_UNFINISHED_KEY = "import_unfinished"


WHOLE_FAMILY_KEY = "whole_family"


# Every import mark records the analysis it is of (`analysis_type`): each `import_unfinished`
# entry, and each failure the `import_incomplete` flag records. A package import's mark records
# the key of its package's record (``PackageManifest.analysis_key``: the analysis the package
# names, a NIPT's with its pregnancy, or `unspecified` for one that names none); a single-file upload's or a deletion's records none
# (None). The family's analyses share dataset types (`snv`, `qc`, `alignments`…), so the dataset
# a mark names cannot say whose it is. A sign-out of one analysis is gated by its own imports'
# marks and by those of no analysis the family holds (``signout_scope.SignoutScope.holds_mark``),
# and a restore's whole-family entry by every analysis's. A mark of an analysis is completed only
# by an import of that analysis, or by an upload (``_completes``): each analysis's sequencing QC,
# alignments and pipeline record are its own, so another analysis's import of the same dataset
# for the same samples does not bring them again.
MARK_ANALYSIS_KEY = "analysis_type"


class ImportMarkShapeError(ValueError):
    """A family's import mark in a shape no writer writes: its ``import_incomplete`` flag
    (``_flag_payload``), an ``import_unfinished`` entry (``ImportMark``,
    ``whole_family_entry``, ``FamilyWriteMark``), its ``imported_scopes``
    (``merged_imported_scopes``), or a dataset's scope in any of them (``dataset_scopes``).
    Each is written in one shape, and read only in that shape: any other value raises,
    and is never read as something it does not say. A sign-out that meets one fails, so its
    import gate stays closed. The message names the mark, never a value."""

    def __init__(self, mark: str) -> None:
        super().__init__(f"The family's {mark} is not in the shape CoGA writes.")


def _is_name_list(value: Any) -> bool:
    """Whether ``value`` is a list of names (datasets, samples), as every mark writes them."""
    return isinstance(value, list) and all(isinstance(name, str) and name for name in value)


def _is_job(value: Any) -> bool:
    """Whether ``value`` is a job as a mark records it: its id, or None outside a job."""
    return value is None or isinstance(value, str)


def _is_analysis(value: Any) -> bool:
    """Whether ``value`` is the analysis a mark records (``MARK_ANALYSIS_KEY``): the key of the
    imported package's record, or None for an upload's or a deletion's mark."""
    return value is None or (isinstance(value, str) and bool(value))


def _completes(bringer: str | None, mark: str | None) -> bool:
    """Whether what an import of the package record ``bringer`` brings again -- or an upload's,
    None -- can complete a mark of ``mark`` (each as ``MARK_ANALYSIS_KEY`` records it): an
    upload's or a deletion's mark by any, a mark of an analysis by an import of the same
    analysis or by an upload. An upload brings data stored by source alone (small variants,
    structural variants, tracks, repeat calls), as any import does; an analysis's sequencing
    QC, alignments and pipeline record are kept under its own record's key, so another
    analysis's import of the same dataset brings none of them again."""
    return bringer is None or mark is None or bringer == mark


def _written_scope(scope: Any) -> Mapping[str, Any] | None:
    """``scope`` as ``dataset_scopes`` (and an upload, ``small_variant_upload_scope`` and
    the functions after it) writes it: ``source``, text or None, and ``samples``, a list of
    sample IDs or None for a family-level file. None where no scope is recorded: a dataset
    an import did not bring, or an import run without its bookkeeping (no ``ImportMark``).
    Raises ``ImportMarkShapeError`` for any other value."""
    if scope is None:
        return None
    if (
        isinstance(scope, Mapping)
        and "source" in scope
        and "samples" in scope
        and (scope["source"] is None or isinstance(scope["source"], str))
        and (scope["samples"] is None or _is_name_list(scope["samples"]))
    ):
        return scope
    raise ImportMarkShapeError("dataset scope")


# A dataset an import ended with one of these left nothing partly written: it imported
# completely, or with warnings (rows its input got wrong left out), skipped (update mode:
# data was there), or registered its files only. This says only what the import's own
# entry no longer lists as pending: what counts as importing a dataset again is
# ``datasets_brought_again``, which a skip never is.
_FINISHED_DATASET_STATUSES = frozenset({"imported", "warning", "skipped", "registered"})


# A dataset an import ended with one of these brought its data again: completely, or with
# warnings (the rows its input got wrong left out, each named in the job's record).
_IMPORTED_DATASET_STATUSES = frozenset({"imported", "warning"})


# The key of a scope (``dataset_scopes``) whose dataset carries nothing CoGA imports: no file
# or sample entry, or only a file CoGA does not import (``dataset_carries_nothing``). Such a
# dataset brings nothing, so nothing of it can be missing: a failure or entry of it is
# completed by any import or upload that brings the dataset again, its registration included,
# and its registration completes nothing else. Set only when true.
EMPTY_SCOPE_KEY = "empty"


def _carries_nothing(scope: Any) -> bool:
    return isinstance(scope, Mapping) and scope.get(EMPTY_SCOPE_KEY) is True


def datasets_brought_again(endings: Iterable[tuple[str, str]], scopes: Mapping[str, Any]) -> list[str]:
    """The datasets an import brought again, by how it ended each (``endings``: the dataset
    and its status): imported, or imported with warnings; and registered when its package
    carries nothing for it (its scope ``empty``, ``scopes``), so nothing of it can be missing.
    Never one it registered for want of an assembly or of a file it could find or
    read, which may lack data, nor one an update skipped, its rows being there."""
    return sorted(
        {
            str(name)
            for name, status in endings
            if status in _IMPORTED_DATASET_STATUSES
            or (status == "registered" and _carries_nothing(scopes.get(name)))
        }
    )


# The source of an SNV scope whose callset was never resolved: what the manifest's
# `source_format: auto` (the default) says before the file is read. A scope records the
# callset the import stores, `auto` as it resolves; one that still reads `auto`
# names no callset: the import could not read its family VCF when it began
# (``snv_dataset_callset``). It covers nothing, and nothing covers it: two scopes that read
# `auto` may stand for different callsets, and either may have stored another callset than
# an import or upload that names one.
UNRESOLVED_SNV_SOURCE = "auto"


def dataset_scopes(
    bundle: FamilyPackageBundle, dataset_types: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """What an overwrite of each dataset replaces, as its loader replaces it: ``source``,
    the callset the SNV dataset is stored as (its rows of other callsets stay; every other
    dataset has one source of its own), and ``samples``, the samples a per-sample dataset
    names (its other samples' rows stay), or None for one family-level file.

    The SNV callset is the one the import stores (``snv_dataset_callset``): the
    ``source_format`` the dataset declares, or with ``auto`` the callset the loader works
    out from the family VCF, read from the file here, before the import's first write.
    Two imports that leave ``source_format`` at ``auto`` then replace each other's rows only
    when their files are the same callset, and their scopes say so.

    A dataset that carries nothing CoGA imports (``dataset_carries_nothing``) is marked
    ``empty`` (``EMPTY_SCOPE_KEY``): it brings nothing, and nothing of it can be missing."""
    # Imported here: family_package_datasets_small_variants imports this module.
    from .family_package_datasets_small_variants import dataset_carries_nothing, snv_dataset_callset

    scopes: dict[str, dict[str, Any]] = {}
    for dataset_type in dataset_types:
        dataset = bundle.manifest.datasets.get(dataset_type)
        samples: list[str] | None = None
        if dataset is not None and not dataset.family_vcf and dataset.per_sample:
            samples = sorted(
                str(sample_id)
                for sample_id, entry in dataset.per_sample.items()
                if isinstance(entry, dict)
            )
        source: str | None = None
        if dataset_type == "snv" and dataset is not None:
            source = snv_dataset_callset(bundle)
        scope: dict[str, Any] = {"source": source, "samples": samples}
        if dataset_type == "coverage" and dataset is not None and samples:
            # What each sample's coverage BED declares it holds, as the import
            # stores it: `unknown` without the manifest's `content`. A per-target table
            # declares nothing.
            contents = {
                str(sample_id): declared_coverage_content(entry.get(COVERAGE_CONTENT_KEY))
                for sample_id, entry in dataset.per_sample.items()
                if isinstance(entry, dict)
                and not entry.get("target_table")
                and (entry.get("bed") or entry.get("file"))
            }
            if contents:
                scope[COVERAGE_CONTENT_KEY] = contents
        if dataset_carries_nothing(bundle, dataset_type):
            scope[EMPTY_SCOPE_KEY] = True
        scopes[dataset_type] = scope
    return scopes


def _scope_covers(replaced: Any, wanted: Any) -> bool:
    """Whether an overwrite that replaced ``replaced`` replaced all of ``wanted``: the same
    source, and every sample of a per-sample dataset (a family-level file covers only a
    family-level file). Never where either is None (nothing brought, or no scope recorded:
    ``_written_scope``), nor for an SNV scope that names no callset
    (``UNRESOLVED_SNV_SOURCE``), on either side.

    A dataset that carried nothing (``empty``) is covered by any scope of it brought again,
    as nothing of it can be missing; one that brings nothing covers only such a dataset,
    never data another import or upload brought."""
    have_scope, want_scope = _written_scope(replaced), _written_scope(wanted)
    if have_scope is None or want_scope is None:
        return False
    if _carries_nothing(want_scope):
        return True
    if _carries_nothing(have_scope):
        return False
    source = have_scope["source"]
    if source == UNRESOLVED_SNV_SOURCE or source != want_scope["source"]:
        return False
    have, want = have_scope["samples"], want_scope["samples"]
    if have is None or want is None:
        return have is None and want is None
    return set(want) <= set(have)


def imported_dataset_scopes(
    imported: Iterable[str],
    scopes: Mapping[str, Any],
    skipped: Mapping[str, Collection[str]],
) -> dict[str, Any]:
    """What an import imported again: each dataset it brought again (``imported``, as
    ``datasets_brought_again`` gives them), with its scope (``scopes``, as ``dataset_scopes``
    gives it) less the samples an update left as they were, their rows being there
    (``skipped``). A skip imports nothing again, so it completes no failure the flag records
    and no entry: a dataset left with no sample, or one whose scope is not split by sample
    and that skipped any, is not listed. A dataset an update skipped whole ends
    ``skipped``, and is not in ``imported``."""
    result: dict[str, Any] = {}
    for name in imported:
        scope = _written_scope(scopes.get(name))
        left_out = {str(sample) for sample in skipped.get(name, ())}
        if not left_out:
            result[name] = scope
            continue
        if scope is None or scope["samples"] is None:
            continue
        kept = sorted(set(scope["samples"]) - left_out)
        if kept:
            result[name] = {**scope, "samples": kept}
    return result


def scope_with_samples(scope: Any, samples: Iterable[str]) -> Any:
    """``scope`` (as ``dataset_scopes`` gives it) with ``samples`` added to the samples it
    names: what a failed dataset is flagged for when its failure may have removed the data
    of samples it does not name (``DatasetLeftMissing``), so that the flag holds until the
    dataset has been imported again for them too. A family-level scope (no samples) covers
    every sample already, and no scope (None) stays none."""
    written = _written_scope(scope)
    if written is None or written["samples"] is None:
        return written
    return {**written, "samples": sorted(set(written["samples"]) | {str(sample) for sample in samples if sample})}


def _names_sample(scope: Any, sample: str) -> bool:
    """Whether ``scope`` (as ``dataset_scopes`` gives it) names ``sample`` among its samples:
    never a family-level file's, which names none."""
    written = _written_scope(scope)
    return written is not None and written["samples"] is not None and sample in written["samples"]


def _scope_without_sample(scope: Mapping[str, Any], sample: str) -> dict[str, Any] | None:
    """A scope that names ``sample`` (``_names_sample``) without it, and without what its
    coverage BED was declared to hold (``content``); None when it named that sample alone.
    The reverse of ``scope_with_samples``, for a sample that is deleted."""
    samples = [named for named in scope["samples"] if named != sample]
    if not samples:
        return None
    narrowed: dict[str, Any] = {**scope, "samples": samples}
    content = scope.get(COVERAGE_CONTENT_KEY)
    if isinstance(content, Mapping):
        declared = {key: value for key, value in content.items() if str(key) != sample}
        if declared:
            narrowed[COVERAGE_CONTENT_KEY] = declared
        else:
            del narrowed[COVERAGE_CONTENT_KEY]
    return narrowed


def _failure_imported_again(
    imported: Mapping[str, Any], name: str, failure: Mapping[str, Any], bringer: str | None
) -> bool:
    """Whether a failure of a dataset was imported again: an import that imported the
    dataset (in any mode -- the failing loader's rows were rolled back or cleaned up, so an
    update finds none and imports it whole, while one whose clean-up left rows is skipped)
    for the scope the failure records (``_scope_covers``), by an import of the package
    record ``bringer`` (None: an upload) that can complete it (``_completes``)."""
    return (
        name in imported
        and _completes(bringer, failure[MARK_ANALYSIS_KEY])
        and _scope_covers(imported[name], failure["scope"])
    )


# `import_incomplete.failed_scopes`: for each failed dataset, every scope it failed for --
# each callset of the small variants, each set of samples of a per-sample dataset, each
# analysis's -- oldest first, each with the import job whose record holds its error (None: an
# upload, or an import run outside a job), the analysis it is of (``MARK_ANALYSIS_KEY``), when
# it failed (`at`) and the datasets the import it failed in did import (`imported_datasets`). A
# later failure of the same dataset under another scope, or of another analysis, never replaces
# an earlier one: each leaves the flag only once an import or upload that can complete it has
# brought that scope again.
FAILED_SCOPES_KEY = "failed_scopes"


# `import_incomplete.failed_analysis_types`: for each failed dataset, the analyses its failures
# are of (``MARK_ANALYSIS_KEY``), each once, None (an upload's) first, then by name.
FAILED_ANALYSES_KEY = "failed_analysis_types"


def _is_failure(item: Any) -> bool:
    """Whether ``item`` is one failure as ``_flag_payload`` writes it: its scope
    (``_written_scope``, which raises for a scope in another shape), its job, its analysis,
    when it failed and what its import did import."""
    if not (
        isinstance(item, Mapping)
        and "scope" in item
        and _is_job(item.get("job_id"))
        and MARK_ANALYSIS_KEY in item
        and _is_analysis(item[MARK_ANALYSIS_KEY])
        and isinstance(item.get("at"), str)
        and _is_name_list(item.get("imported_datasets"))
    ):
        return False
    _written_scope(item["scope"])
    return True


def _is_failure_list(items: Any) -> bool:
    """Whether ``items`` lists a failed dataset's failures as ``_flag_payload`` writes them:
    at least one, each a failure (``_is_failure``)."""
    return isinstance(items, list) and bool(items) and all(_is_failure(item) for item in items)


def _analyses_listed(analyses: Iterable[str | None]) -> list[str | None]:
    """``analyses`` (as ``MARK_ANALYSIS_KEY`` records them) each once, None first, then by
    name: how ``failed_analysis_types`` lists a dataset's."""
    return sorted(set(analyses), key=lambda analysis: (analysis is not None, analysis or ""))


def read_import_flag(flag: Any) -> Mapping[str, Any] | None:
    """A family's stored ``import_incomplete`` flag, None when it has none. The flag is
    as ``_flag_payload`` writes it: when (``at``), the failed and the imported datasets,
    the flag's job (``job_id``), the job of each failed dataset's latest failure
    (``failed_jobs``), the analyses of each one's failures (``failed_analysis_types``) and
    each of its failures (``failed_scopes``). Raises ``ImportMarkShapeError`` for any other
    value."""
    if flag is None:
        return None
    if isinstance(flag, Mapping):
        failed: Any = flag.get("failed_datasets")
        jobs = flag.get("failed_jobs")
        analyses = flag.get(FAILED_ANALYSES_KEY)
        listed = flag.get(FAILED_SCOPES_KEY)
        if (
            isinstance(flag.get("at"), str)
            and _is_name_list(failed)
            and _is_name_list(flag.get("imported_datasets"))
            and _is_job(flag.get("job_id"))
            and isinstance(jobs, Mapping)
            and set(jobs) == set(failed)
            and all(_is_job(job) for job in jobs.values())
            and isinstance(listed, Mapping)
            and set(listed) == set(failed)
            and all(_is_failure_list(items) for items in listed.values())
            and isinstance(analyses, Mapping)
            and set(analyses) == set(failed)
            and all(
                analyses[name]
                == _analyses_listed(item[MARK_ANALYSIS_KEY] for item in listed[name])
                for name in failed
            )
        ):
            return flag
    raise ImportMarkShapeError("import_incomplete flag")


# The keys of one failure, as ``_flag_payload`` writes it.
_FAILURE_KEYS = ("scope", "job_id", MARK_ANALYSIS_KEY, "at", "imported_datasets")


def _flag_failures(flag: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The datasets a flag (as ``read_import_flag`` reads it) names as failed, each with
    every failure of it the flag records, oldest first (``failed_scopes``)."""
    return {
        str(name): [{key: item[key] for key in _FAILURE_KEYS} for item in items]
        for name, items in flag[FAILED_SCOPES_KEY].items()
    }


def _flag_payload(
    failures: Mapping[str, list[dict[str, Any]]],
    *,
    at: Any,
    job_id: Any,
    imported: Iterable[str],
) -> dict[str, Any]:
    """The ``import_incomplete`` flag naming ``failures`` (each failed dataset with every
    failure of it, oldest first). ``failed_jobs`` names, for each, the job of its latest
    failure: the one job the family pages and a sign-out name for it;
    ``failed_analysis_types`` the analyses its failures are of."""
    names = sorted(failures)
    return {
        "at": at,
        "failed_datasets": names,
        "imported_datasets": sorted({str(name) for name in imported}),
        "job_id": job_id,
        "failed_jobs": {name: failures[name][-1]["job_id"] for name in names},
        FAILED_ANALYSES_KEY: {
            name: _analyses_listed(item[MARK_ANALYSIS_KEY] for item in failures[name]) for name in names
        },
        FAILED_SCOPES_KEY: {
            name: [{key: item[key] for key in _FAILURE_KEYS} for item in failures[name]]
            for name in names
        },
    }


def _failures_not_imported_again(
    failures: Mapping[str, list[dict[str, Any]]],
    imported_scopes: Mapping[str, Any],
    bringer: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """``failures`` without each one an import of the package record ``bringer`` (None: an
    upload) brought again (``imported_scopes``: the scope of each dataset it brought), and
    without a dataset once none of its failures is left."""
    left: dict[str, list[dict[str, Any]]] = {}
    for name, items in failures.items():
        kept = [
            item for item in items if not _failure_imported_again(imported_scopes, name, item, bringer)
        ]
        if kept:
            left[name] = kept
    return left


def merged_import_failure(
    stored: Any,
    *,
    at: str,
    job_id: str | None,
    analysis_type: str | None,
    failed: Iterable[str],
    imported: Iterable[str],
    scopes: Mapping[str, Any],
    imported_scopes: Mapping[str, Any],
) -> dict[str, Any]:
    """The ``import_incomplete`` flag after an import of the package record ``analysis_type``
    (None: an upload) that failed for ``failed``: its own failures, each recording that
    analysis, and those of the flag already stored (``stored``, None when there is none)
    that it did not import again (``imported_scopes``: the scope of each dataset it
    imported). A later failure never drops an earlier one, of another dataset or of the
    same dataset under another scope (another callset, other samples) or of another
    analysis: each failure keeps its scope, its analysis and the job whose record holds its
    error, and leaves the flag only once an import or upload that can complete it
    (``_completes``) has brought its scope again. The same scope of the same analysis failing
    again is one failure, with its latest job. Raises ``ImportMarkShapeError`` for a stored
    flag in another shape."""
    flag = read_import_flag(stored)
    did_import = sorted({str(name) for name in imported})
    failures = _failures_not_imported_again(
        _flag_failures(flag) if flag is not None else {}, imported_scopes, analysis_type
    )
    for name in sorted({str(name) for name in failed}):
        scope = scopes.get(name)
        earlier = [
            item
            for item in failures.get(name, [])
            if _canonical(item["scope"]) != _canonical(scope) or item[MARK_ANALYSIS_KEY] != analysis_type
        ]
        failures[name] = [
            *earlier,
            {
                "scope": scope,
                "job_id": job_id,
                MARK_ANALYSIS_KEY: analysis_type,
                "at": at,
                "imported_datasets": did_import,
            },
        ]
    return _flag_payload(failures, at=at, job_id=job_id, imported=did_import)


def analysis_import_flag(stored: Any, holds: Callable[[str | None], bool]) -> Mapping[str, Any] | None:
    """The ``import_incomplete`` flag a sign-out of one of the family's analyses reads: the
    failures of the stored flag whose analysis ``holds`` takes
    (``signout_scope.SignoutScope.holds_mark``), and with them alone the flag's time, job and
    imported datasets, those of its latest failure. Built from those failures alone, so that
    another analysis's failure, or the striking of one, leaves it as it is. A flag that names
    no failure (an import that failed after marking the family and before its first dataset)
    did not record what it left out, or whose: it is every sign-out's, as stored. None when no
    failure of the scope is left, or there is no flag. Raises ``ImportMarkShapeError`` for a
    stored flag in another shape."""
    flag = read_import_flag(stored)
    if flag is None:
        return None
    failures = _flag_failures(flag)
    if not failures:
        return flag
    kept: dict[str, list[dict[str, Any]]] = {}
    for name, items in failures.items():
        held = [item for item in items if holds(item[MARK_ANALYSIS_KEY])]
        if held:
            kept[name] = held
    if not kept:
        return None
    latest = max(
        (item for items in kept.values() for item in items),
        key=lambda item: (item["at"], item["job_id"] or ""),
    )
    return _flag_payload(
        kept, at=latest["at"], job_id=latest["job_id"], imported=latest["imported_datasets"]
    )


@dataclass(frozen=True)
class FailuresLeft:
    """What of an ``import_incomplete`` flag a completed import, or an upload, leaves: the
    flag to store (None: none), whether that changes the flag stored (``changed``), and the
    failed datasets still to bring again, each with the job of its latest failure
    (``failed``) and the job of each of its failures, oldest first (``jobs``)."""

    flag: Mapping[str, Any] | None
    failed: dict[str, str | None]
    jobs: dict[str, list[str | None]] = field(default_factory=dict)
    changed: bool = False


def failures_left_after(
    stored: Any, imported_scopes: Mapping[str, Any], *, analysis_type: str | None
) -> FailuresLeft:
    """The ``import_incomplete`` flag after an import of the package record ``analysis_type``
    that completed, or an upload (None), having brought ``imported_scopes``: each failure it
    brought again, for the scope the failure records, and that it can complete
    (``_completes``), leaves the flag; a dataset leaves it with its last failure, and the flag
    goes with the last dataset. A flag nothing left stays as it was stored. Raises
    ``ImportMarkShapeError`` for a stored flag in another shape.

    When the failures left are all one job's (or all of no job: uploads), that job becomes
    the flag's ``job_id``, the job the family pages and a sign-out name when one job holds
    every error: the failure that set the flag may have been brought again, and its job then
    holds none of them. Its time (``at``) stays."""
    flag = read_import_flag(stored)
    if flag is None:
        return FailuresLeft(flag=None, failed={})
    failures = _flag_failures(flag)
    left = _failures_not_imported_again(failures, imported_scopes, analysis_type)
    if not left:
        return FailuresLeft(flag=None, failed={}, changed=True)
    changed = sum(map(len, left.values())) != sum(map(len, failures.values()))
    return FailuresLeft(
        flag=_flag_with_failures(flag, left) if changed else flag,
        failed={name: left[name][-1]["job_id"] for name in sorted(left)},
        jobs={name: [item["job_id"] for item in left[name]] for name in sorted(left)},
        changed=changed,
    )


def _flag_with_failures(
    stored: Mapping[str, Any], left: Mapping[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    """``stored`` (a flag as ``read_import_flag`` reads it) naming only the failures
    ``left``, none of them empty: its time (``at``) and the datasets it says imported kept,
    and its ``job_id`` the job of the failures left when they are all one job's (or all of
    no job: uploads), else as it was (``failures_left_after``)."""
    jobs_left = {item["job_id"] for items in left.values() for item in items}
    return _flag_payload(
        left,
        at=stored["at"],
        job_id=next(iter(jobs_left)) if len(jobs_left) == 1 else stored["job_id"],
        imported=stored["imported_datasets"],
    )


def flag_without_sample(stored: Any, sample: str) -> Mapping[str, Any] | None:
    """The ``import_incomplete`` flag once ``sample`` is deleted
    (``FamilyDeletion.finished``): each failure's scope without the sample
    (``_scope_without_sample``). A failure that named it alone goes, as nothing of a sample
    that is gone can be missing; one that named other samples too keeps them, as their data
    may still be; one of a family-level file names no sample and stays, as the others' part
    of it may still be missing. A dataset goes with its last failure, and the flag (None)
    with its last dataset. ``stored`` itself when no failure names the sample, or when there
    is none. Raises ``ImportMarkShapeError`` for a stored flag in another shape.

    No import or upload can bring a deleted sample's data again, so a failure naming it would
    never leave the flag, which would gate sign-out for good."""
    flag = read_import_flag(stored)
    if flag is None:
        return None
    failures = _flag_failures(flag)
    left: dict[str, list[dict[str, Any]]] = {}
    struck = False
    for name, items in failures.items():
        kept: list[dict[str, Any]] = []
        for item in items:
            if not _names_sample(item["scope"], sample):
                kept.append(item)
                continue
            struck = True
            scope = _scope_without_sample(item["scope"], sample)
            if scope is not None:
                kept.append({**item, "scope": scope})
        if kept:
            left[name] = kept
    if not struck:
        return flag
    return _flag_with_failures(flag, left) if left else None


@dataclass(frozen=True)
class ImportStateLeft:
    """What a completed import leaves marking the family: other imports' unfinished
    entries, and what of the ``import_incomplete`` flag it did not import again."""

    unfinished: dict[str, Any]
    failures: FailuresLeft


@dataclass(frozen=True)
class ImportMark:
    """One import's entry in ``families.metadata.import_unfinished``.

    Keyed by its job's id, or, run outside a job, by an id of its own run. ``at`` is when
    it began writing the family, ``datasets`` what it set out to import, ``analysis_type``
    the key of its package's record (``package_record_key``: the analysis whose sign-out the
    entry gates, ``MARK_ANALYSIS_KEY``) and ``scopes`` what an overwrite of each replaces
    (``dataset_scopes``); the entry also records the datasets it has finished
    (``finished_datasets``), so after a stop the others (``pending_datasets``) are those that
    may be partly written or missing. The failures it flags record the same analysis.
    """

    key: str
    job_id: str | None
    at: str
    datasets: tuple[str, ...]
    analysis_type: str
    scopes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict, hash=False)

    @classmethod
    def begin(
        cls,
        *,
        job_id: str | None,
        datasets: Iterable[str],
        analysis_type: str,
        scopes: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> "ImportMark":
        return cls(
            key=job_id or f"run-{uuid4().hex}",
            job_id=job_id,
            at=datetime.now(timezone.utc).isoformat(),
            datasets=tuple(sorted(set(datasets))),
            analysis_type=analysis_type,
            scopes=dict(scopes or {}),
        )

    def entry(self, finished: Iterable[str] = ()) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "at": self.at,
            MARK_ANALYSIS_KEY: self.analysis_type,
            "datasets": list(self.datasets),
            "finished_datasets": sorted(set(finished)),
            "scopes": {name: dict(scope) for name, scope in sorted(self.scopes.items())},
        }


def pending_datasets(entry: Mapping[str, Any]) -> set[str]:
    """What an unfinished import had not finished, so may have left partly written or
    missing: the datasets it set out to import less those it finished (an entry as
    ``read_unfinished_entries`` reads it)."""
    return set(entry["datasets"]) - set(entry["finished_datasets"])


def _written_item(item: Any) -> Mapping[str, Any]:
    """An item of a whole-family entry as ``_scope_items`` and ``reached_items`` write it:
    its dataset and its scope (``_written_scope``), and with ``sample`` the one sample's
    part of a family-level file it stands for (``ITEM_SAMPLE_KEY``). Raises
    ``ImportMarkShapeError`` for any other value."""
    if (
        isinstance(item, Mapping)
        and isinstance(item.get("dataset"), str)
        and item["dataset"]
        and "scope" in item
        and (ITEM_SAMPLE_KEY not in item or (isinstance(item[ITEM_SAMPLE_KEY], str) and item[ITEM_SAMPLE_KEY]))
    ):
        _written_scope(item["scope"])
        return item
    raise ImportMarkShapeError("import_unfinished entry")


def _written_entry(entry: Any) -> Mapping[str, Any]:
    """An ``import_unfinished`` entry as its writers write it: its job (None outside one),
    when it began (``at``), the analysis it is of (``MARK_ANALYSIS_KEY``: an import's
    package record, None for an upload's or a deletion's), its datasets and those it
    finished, and its datasets' scopes (an import's own entry, ``ImportMark.entry``:
    ``scopes``, each as ``dataset_scopes`` gives it), its items (a whole-family one,
    ``whole_family_entry``, and the mark of an upload or a deletion, ``FamilyWriteMark``:
    ``whole_family``), or both. Raises ``ImportMarkShapeError`` for any other value."""
    if (
        isinstance(entry, Mapping)
        and _is_job(entry.get("job_id"))
        and isinstance(entry.get("at"), str)
        and MARK_ANALYSIS_KEY in entry
        and _is_analysis(entry[MARK_ANALYSIS_KEY])
        and _is_name_list(entry.get("datasets"))
        and _is_name_list(entry.get("finished_datasets"))
        and ("scopes" in entry or WHOLE_FAMILY_KEY in entry)
    ):
        scopes = entry.get("scopes", {})
        listed = entry.get(WHOLE_FAMILY_KEY, [])
        if (
            isinstance(scopes, Mapping)
            and all(isinstance(scope, Mapping) for scope in scopes.values())
            and isinstance(listed, list)
        ):
            for scope in scopes.values():
                _written_scope(scope)
            for item in listed:
                _written_item(item)
            return entry
    raise ImportMarkShapeError("import_unfinished entry")


def read_unfinished_entries(raw: Any) -> dict[str, Mapping[str, Any]]:
    """A family's stored ``import_unfinished`` map, by key, each entry as its writers write
    it (``_written_entry``); empty when it has none. Raises ``ImportMarkShapeError`` for a
    value, or an entry, in another shape."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ImportMarkShapeError("import_unfinished map")
    return {str(key): _written_entry(entry) for key, entry in raw.items()}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _scope_items(dataset: str, scope: Any) -> list[dict[str, Any]]:
    """A dataset's scope as ``imported_scopes`` and a whole-family entry list it: a
    per-sample scope one sample at a time, as an overwrite of each sample replaces it. No
    scope (None, ``_written_scope``) is listed as none: no import can be shown to cover it.
    A dataset that carries nothing stays marked so (``EMPTY_SCOPE_KEY``).

    A coverage BED's scope also says what each sample's BED declared it holds
    (``content``: one value for an upload's sample, or sample -> value for a package's
    ``coverage`` dataset), and each sample's item keeps its own. It says what the
    data is, not what an overwrite replaces: ``_scope_covers`` does not read it."""
    written = _written_scope(scope)
    if written is None:
        return [{"dataset": dataset, "scope": None}]
    source, samples = written["source"], written["samples"]
    empty = {EMPTY_SCOPE_KEY: True} if _carries_nothing(written) else {}
    content = written.get(COVERAGE_CONTENT_KEY)

    def item(item_samples: Any, name: str | None = None) -> dict[str, Any]:
        item_scope: dict[str, Any] = {"source": source, "samples": item_samples, **empty}
        declared = content.get(name) if isinstance(content, Mapping) else content
        if declared is not None and not isinstance(declared, Mapping):
            item_scope[COVERAGE_CONTENT_KEY] = declared
        return {"dataset": dataset, "scope": item_scope}

    if samples:
        return [item([name], name) for name in sorted(set(samples))]
    return [item(samples)]


def _scope_identity(scope: Any) -> Any:
    """A scope as an overwrite replaces it: without what its data was declared to hold
    (``content``), so that a later record of the same dataset and sample replaces an
    earlier one's declaration rather than standing beside it."""
    if isinstance(scope, Mapping) and COVERAGE_CONTENT_KEY in scope:
        return {key: value for key, value in scope.items() if key != COVERAGE_CONTENT_KEY}
    return scope


def merged_imported_scopes(
    stored: Any, additions: Iterable[tuple[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """``families.metadata.imported_scopes`` with each (dataset, scope) of ``additions``
    added: by dataset, each scope once, one sample at a time, sorted.

    The key holds what the family's imports imported, and its single-file uploads brought,
    each dataset with its scope as ``dataset_scopes`` gives it: what a restore may remove
    that its own import did not carry. An import adds what it imported when it ends, under
    the family row's lock, with its flag or its clear, and what an earlier import that
    stopped had finished once that one's entry goes; an upload adds what it brought with
    its own commit (``record_family_upload``). An addition without a scope (an import run
    without its bookkeeping) adds nothing, nor does one of a dataset that carried nothing
    (``EMPTY_SCOPE_KEY``): the family holds nothing of it. A coverage BED's item says what
    the BED declared it holds (``content``), and a later addition for the same sample
    replaces it. Raises ``ImportMarkShapeError`` for a stored value in another shape: the
    map this writes, of lists of scopes (``_written_scope``), or none."""
    if stored is not None and not (
        isinstance(stored, Mapping)
        and all(
            isinstance(scopes, list) and all(isinstance(scope, Mapping) for scope in scopes)
            for scopes in stored.values()
        )
    ):
        raise ImportMarkShapeError("imported_scopes record")
    pairs: list[tuple[str, Any]] = [
        (str(dataset), scope) for dataset, scopes in (stored or {}).items() for scope in scopes
    ]
    pairs.extend(
        (str(dataset), scope)
        for dataset, scope in additions
        if scope is not None and not _carries_nothing(scope)
    )
    merged: dict[str, dict[str, Any]] = {}
    for dataset, scope in pairs:
        for item in _scope_items(dataset, scope):
            merged.setdefault(dataset, {})[_canonical(_scope_identity(item["scope"]))] = item["scope"]
    return {
        dataset: [scopes[key] for key in sorted(scopes)]
        for dataset, scopes in sorted(merged.items())
    }


def whole_family_entry(
    mark: ImportMark,
    *,
    imported: Any,
    unfinished: Mapping[str, Any],
    family_samples: Collection[str] | None = None,
) -> dict[str, Any]:
    """This import's ``import_unfinished`` entry once its restore begins: the restore
    rewrites the family's rows in every variant and track table, whichever import or upload
    wrote them, so until the family has been imported again in full, any of its datasets may
    be partly written or missing. It lists, under ``whole_family``, every dataset the family
    holds -- what its imports imported and its single-file uploads brought (``imported``:
    ``imported_scopes``) and what the other imports that have not finished set out to
    import -- and every dataset of this import, each with its scope, one sample at a time;
    ``datasets`` names them all and none is finished. A sample that is no longer the
    family's (``family_samples``) is left out: no import of the family can name it.

    Of the datasets this import did not carry, only those ClickHouse holds are listed
    (``dataset_clickhouse_stores``): the restore rewrites ClickHouse table by table, but puts
    Postgres back in one transaction, which a failure rolls back whole, so it cannot leave a
    dataset held in Postgres alone (repeats, Paraphase, QC, phenotypes) partly written. Those
    of this import are all listed, as its flag names each as failed."""
    pairs: list[tuple[str, Any]] = [(name, mark.scopes.get(name)) for name in mark.datasets]
    for dataset, held in merged_imported_scopes(imported, ()).items():
        pairs.extend((dataset, scope) for scope in held if dataset_clickhouse_stores(dataset))
    for key, other in unfinished.items():
        if key == mark.key:
            continue
        if is_whole_family_entry(other):
            pairs.extend(
                (item["dataset"], item["scope"])
                for item in other[WHOLE_FAMILY_KEY]
                if dataset_clickhouse_stores(item["dataset"])
            )
            continue
        scopes = other["scopes"]
        pairs.extend(
            (name, scopes.get(name))
            for name in sorted(set(other["datasets"]))
            if dataset_clickhouse_stores(name)
        )
    members = {str(sample) for sample in family_samples} if family_samples else None
    items: dict[str, dict[str, Any]] = {}
    for dataset, scope in pairs:
        for item in _scope_items(dataset, scope):
            samples = item["scope"]["samples"] if item["scope"] is not None else None
            if members is not None and samples and not set(samples) <= members:
                continue
            items[_canonical(item)] = item
    listed_items = [items[key] for key in sorted(items)]
    entry = mark.entry()
    entry["datasets"] = sorted({item["dataset"] for item in listed_items})
    entry[WHOLE_FAMILY_KEY] = listed_items
    return entry


def whole_family_left(entry: Mapping[str, Any], replaced: Mapping[str, Any]) -> dict[str, Any] | None:
    """A whole-family entry after an import that completed with ``overwrite``, or a
    single-file upload with ``overwrite``, replacing ``replaced`` (each dataset it imported
    or brought, with its scope): without what it covered (``_scope_covers``), or None when
    it covered all that was left (an entry as ``read_unfinished_entries`` reads it)."""
    left = [
        item
        for item in entry[WHOLE_FAMILY_KEY]
        if not _scope_covers(replaced.get(item["dataset"]), item["scope"])
    ]
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted({item["dataset"] for item in left}),
        "finished_datasets": [],
        WHOLE_FAMILY_KEY: left,
    }


def is_whole_family_entry(entry: Mapping[str, Any]) -> bool:
    """Whether an ``import_unfinished`` entry lists its items under ``whole_family``: the
    one a restore leaves, or the mark of an upload or a deletion (``FamilyWriteMark``)."""
    return WHOLE_FAMILY_KEY in entry


# An item of a deletion's mark that stands for one sample's part of a dataset that holds every
# sample's data in one file (its scope names no sample: a family VCF), as against the whole
# dataset: the deletion of that sample removed its part, and nothing of the others'. An
# upload or an import that brings the dataset again with overwrite strikes it as any item
# (``_scope_covers`` reads the scope alone), and so does the deletion of that sample once it
# commits (``FamilyDeletion.finished``): nothing of a sample that is gone can be missing.
ITEM_SAMPLE_KEY = "sample"


# Where ClickHouse holds a family's data, store by store: its small variants, its structural
# variants, and its interval tracks (each sample's).
SMALL_VARIANT_DATA = "small_variants"


STRUCTURAL_VARIANT_DATA = "structural_variants"


INTERVAL_TRACK_DATA = "interval_tracks"


_CLICKHOUSE_STORES = frozenset({SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA, INTERVAL_TRACK_DATA})


# Which of those stores hold each dataset's data, as ``imported_scopes`` names the dataset: a
# package's dataset (an upload of small variants or imputed genotypes records ``snv`` or
# ``haplotypes``), and an upload's own (``sv_<caller>``, ``bed_<type>``:
# ``dataset_clickhouse_stores``). The repeat calls, the paraphase results, the QC, the
# alignments' registration, the pipeline's run record and the phenotypes are Postgres's alone.
_DATASET_CLICKHOUSE_STORES: dict[str, frozenset[str]] = {
    "snv": frozenset({SMALL_VARIANT_DATA}),
    # The imputed genotypes, and the haplotype blocks made from them.
    "haplotypes": frozenset({SMALL_VARIANT_DATA, INTERVAL_TRACK_DATA}),
    # The chrM calls, and the chrM structural variants.
    "mito": frozenset({SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA}),
    "sv_needlr": frozenset({STRUCTURAL_VARIANT_DATA}),
    # HiFiCNV's calls, and its copy-number, depth and allele-fraction tracks.
    "cnv": frozenset({STRUCTURAL_VARIANT_DATA, INTERVAL_TRACK_DATA}),
    "wisecondorx": frozenset({INTERVAL_TRACK_DATA}),
    "qdnaseq": frozenset({INTERVAL_TRACK_DATA}),
    # ccnv's bins and segments, and its gain and loss calls.
    "ccnv": frozenset({INTERVAL_TRACK_DATA, STRUCTURAL_VARIANT_DATA}),
    "apcad": frozenset({INTERVAL_TRACK_DATA}),
    "pcf": frozenset({INTERVAL_TRACK_DATA}),
    "coverage": frozenset({INTERVAL_TRACK_DATA}),
    "repeats_trgt": frozenset(),
    "paraphase": frozenset(),
    "qc": frozenset(),
    "alignments": frozenset(),
    "pipeline_info": frozenset(),
    "phenotypes": frozenset(),
}


def dataset_clickhouse_stores(dataset: str) -> frozenset[str]:
    """The ClickHouse stores that hold ``dataset``'s data (``_DATASET_CLICKHOUSE_STORES``). A
    dataset of no known kind counts as held in each: a deletion marks it rather than miss
    it."""
    known = _DATASET_CLICKHOUSE_STORES.get(dataset)
    if known is not None:
        return known
    if dataset.startswith("sv_"):
        return frozenset({STRUCTURAL_VARIANT_DATA})
    if dataset.startswith("bed_"):
        return frozenset({INTERVAL_TRACK_DATA})
    return _CLICKHOUSE_STORES
