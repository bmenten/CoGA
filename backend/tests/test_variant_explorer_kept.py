"""The gene and transcript views a worker keeps (``variant_explorer_kept``): served only for
the same view, projects and inputs while the cohort's variants are as they were, never kept
when they moved during the sum, and bounded in number, rows and time.
"""

from __future__ import annotations

import asyncio
from typing import Any

from backend.app.services import variant_explorer_kept as kept_module
from backend.app.services.variant_explorer_kept import KeptExplorerViews, KeptViewKey, KeptViewVersion

_VERSION = KeptViewVersion(contributions=(("f1", 7, 1),), settled="3:30")
_MOVED = KeptViewVersion(contributions=(("f1", 8, 1),), settled="3:30")


def _key(projects: tuple[str, ...] = ("p1",), *, view: str = "genes", inputs: str = "i1") -> KeptViewKey:
    return KeptViewKey(view=view, assembly_id="a1", project_ids=projects, inputs=inputs)


class _Cohort:
    """The cohort's version, as each read finds it, and the sums computed."""

    def __init__(self, *versions: KeptViewVersion) -> None:
        self.versions = list(versions)
        self.computed = 0

    async def version(self) -> KeptViewVersion:
        return self.versions.pop(0) if len(self.versions) > 1 else self.versions[0]

    async def compute(self) -> dict[str, Any]:
        self.computed += 1
        return {"SYNGENE1": [self.computed]}


def _read(views: KeptExplorerViews[dict[str, Any]], key: KeptViewKey, cohort: _Cohort) -> dict[str, Any]:
    return asyncio.run(views.view(key, cohort.version, cohort.compute))


def test_a_view_is_summed_once_for_the_same_projects_and_inputs() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews()
    cohort = _Cohort(_VERSION)
    first = _read(views, _key(), cohort)
    assert _read(views, _key(), cohort) is first
    assert cohort.computed == 1


def test_another_project_set_view_or_input_is_summed_apart() -> None:
    # The scope first: a user with other projects (fewer, more, or others) never reads the
    # sums of another's.
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews()
    cohort = _Cohort(_VERSION)
    _read(views, _key(("p1", "p2")), cohort)
    for key in (_key(("p1",)), _key(("p2",)), _key(("p1", "p2", "p3")), _key(view="transcripts:all"), _key(inputs="i2")):
        before = cohort.computed
        _read(views, key, cohort)
        assert cohort.computed == before + 1, key
    assert cohort.computed == 6


def test_a_view_is_summed_again_once_the_cohort_moved() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews()
    cohort = _Cohort(_VERSION, _VERSION, _MOVED)
    _read(views, _key(), cohort)
    assert _read(views, _key(), cohort) == {"SYNGENE1": [2]}
    # Kept at the new version.
    assert _read(views, _key(), cohort) == {"SYNGENE1": [2]}
    assert cohort.computed == 2


def test_a_view_the_cohort_moved_under_is_answered_but_not_kept() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews()
    # Read before the sum, after it (moved), then at each later request.
    cohort = _Cohort(_VERSION, _MOVED, _MOVED, _MOVED, _MOVED)
    assert _read(views, _key(), cohort) == {"SYNGENE1": [1]}
    assert _read(views, _key(), cohort) == {"SYNGENE1": [2]}
    assert _read(views, _key(), cohort) == {"SYNGENE1": [2]}
    assert cohort.computed == 2


def test_a_failed_sum_is_not_kept() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews()
    cohort = _Cohort(_VERSION)

    async def failing() -> dict[str, Any]:
        raise RuntimeError("stopped")

    try:
        asyncio.run(views.view(_key(), cohort.version, failing))
    except RuntimeError:
        pass
    _read(views, _key(), cohort)
    assert cohort.computed == 1


def test_a_view_is_kept_for_its_time_alone() -> None:
    now = [0.0]
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews(seconds=60, clock=lambda: now[0])
    cohort = _Cohort(_VERSION)
    _read(views, _key(), cohort)
    now[0] = 59.0
    _read(views, _key(), cohort)
    now[0] = 60.0
    _read(views, _key(), cohort)
    assert cohort.computed == 2


def test_the_least_recently_read_views_go_first_past_the_bounds() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews(max_views=2)
    cohort = _Cohort(_VERSION)
    for inputs in ("i1", "i2", "i1", "i3"):
        _read(views, _key(inputs=inputs), cohort)
    assert cohort.computed == 3
    # i2 went (read least recently); i1 and i3 are kept.
    _read(views, _key(inputs="i1"), cohort)
    _read(views, _key(inputs="i3"), cohort)
    assert cohort.computed == 3
    _read(views, _key(inputs="i2"), cohort)
    assert cohort.computed == 4


def test_the_views_kept_hold_at_most_their_rows() -> None:
    views: KeptExplorerViews[dict[str, Any]] = KeptExplorerViews(max_rows=3)
    cohort = _Cohort(_VERSION)

    async def rows(count: int) -> dict[str, Any]:
        cohort.computed += 1
        return {f"SYNGENE{index}": [index] for index in range(count)}

    asyncio.run(views.view(_key(inputs="two"), cohort.version, lambda: rows(2)))
    asyncio.run(views.view(_key(inputs="two-more"), cohort.version, lambda: rows(2)))
    # Two and two pass three rows: the first went.
    asyncio.run(views.view(_key(inputs="two"), cohort.version, lambda: rows(2)))
    assert cohort.computed == 3
    # A view larger than every view kept together is not kept.
    asyncio.run(views.view(_key(inputs="four"), cohort.version, lambda: rows(4)))
    asyncio.run(views.view(_key(inputs="four"), cohort.version, lambda: rows(4)))
    assert cohort.computed == 5


def test_the_version_names_each_contribution_and_the_settled_version(monkeypatch: Any) -> None:
    async def applied(_assembly: str) -> dict[str, dict[int, int]]:
        return {"f2": {5: 1}, "f1": {9: 1, 3: -1}}

    async def settled(_assembly: str) -> str:
        return "4:12"

    monkeypatch.setattr(kept_module, "_applied_generations", applied)
    monkeypatch.setattr(kept_module, "get_assembly_small_variant_settled_version", settled)
    version = asyncio.run(kept_module.kept_view_version("GRCh38"))
    assert version == KeptViewVersion(contributions=(("f1", 3, -1), ("f1", 9, 1), ("f2", 5, 1)), settled="4:12")
