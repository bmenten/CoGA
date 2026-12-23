"""The Wilson score interval of a proportion counted in reads: the monogenic NIPT's per-site
ratios and an mtDNA call's heteroplasmy read it."""

from __future__ import annotations

import math


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> tuple[float, float]:
    """The interval of ``successes`` in ``trials``, 95 % at the default ``z``; (0, 0) without a
    trial. It covers the sampling of the reads alone, not the assay's bias."""
    if trials <= 0:
        return (0.0, 0.0)
    p = successes / trials
    denom = 1.0 + z * z / trials
    center = (p + z * z / (2.0 * trials)) / denom
    half = (z / denom) * math.sqrt(p * (1.0 - p) / trials + z * z / (4.0 * trials * trials))
    return (max(0.0, center - half), min(1.0, center + half))
