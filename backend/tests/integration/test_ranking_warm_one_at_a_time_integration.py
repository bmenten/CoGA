"""One background ranking warm per family at a time, one more waiting — real Postgres.

Each HPO term, member or pedigree edit asks for a warm of the family's prioritised ranking
(``precompute_family_ranking_safe``). ``one_ranking_warm_at_a_time`` lets one run and one wait,
across API processes, through two advisory locks; a request that finds a warm waiting leaves.
Against the real database this checks that

* ten requests asked at once compute at most two rankings;
* a request asked while a warm runs, with none waiting, runs after it, never beside it;
* another family's warm runs beside them;
* a warm that fails frees its turn: the next request runs.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration


class _Warms:
    """Warms that take ``seconds`` each and record how many ran and how many ran at once."""

    def __init__(self, seconds: float = 0.3) -> None:
        self.seconds = seconds
        self.ran = 0
        self.running = 0
        self.most_at_once = 0

    async def warm(self) -> None:
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        try:
            await asyncio.sleep(self.seconds)
            self.ran += 1
        finally:
            self.running -= 1


def test_ten_quick_edits_compute_at_most_two_rankings() -> None:
    from backend.app.services.variant_ranking_cache import one_ranking_warm_at_a_time

    async def _run() -> tuple[list[bool], _Warms, _Warms]:
        family, other_family = str(uuid4()), str(uuid4())
        warms, others = _Warms(), _Warms()
        asked = [one_ranking_warm_at_a_time(family, warms.warm) for _ in range(10)]
        asked.append(one_ranking_warm_at_a_time(other_family, others.warm))
        answers = await asyncio.gather(*asked)
        return list(answers), warms, others

    answers, warms, others = run_closing_stores(_run)
    assert 1 <= warms.ran <= 2
    assert answers[:10].count(True) == warms.ran
    assert warms.most_at_once == 1
    # Another family takes its own turn.
    assert answers[10] is True and others.ran == 1


def test_a_request_during_a_warm_runs_after_it() -> None:
    from backend.app.services.variant_ranking_cache import one_ranking_warm_at_a_time

    async def _run() -> tuple[list[bool], _Warms]:
        family = str(uuid4())
        warms = _Warms()
        first = asyncio.create_task(one_ranking_warm_at_a_time(family, warms.warm))
        # The first warm is running and none waits: this one waits for its turn.
        while warms.running == 0:
            await asyncio.sleep(0.01)
        second = await one_ranking_warm_at_a_time(family, warms.warm)
        return [await first, second], warms

    answers, warms = run_closing_stores(_run)
    assert answers == [True, True]
    assert warms.ran == 2 and warms.most_at_once == 1


def test_a_failed_warm_frees_its_turn() -> None:
    from backend.app.services.variant_ranking_cache import one_ranking_warm_at_a_time

    async def _run() -> tuple[bool, _Warms]:
        family = str(uuid4())

        async def fails() -> None:
            raise RuntimeError("warm failed")

        with pytest.raises(RuntimeError):
            await one_ranking_warm_at_a_time(family, fails)
        warms = _Warms(seconds=0)
        return await one_ranking_warm_at_a_time(family, warms.warm), warms

    ran, warms = run_closing_stores(_run)
    assert ran is True and warms.ran == 1
