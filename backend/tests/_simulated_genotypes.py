"""Simulated genotypes for the Sample QC tests: founders drawn at random, children who inherit
one allele of each parent at every site."""

from __future__ import annotations

import random

from backend.app.services.sample_integrity_qc import Genotype

N_SITES = 4_000


def founder(rng: random.Random, n: int = N_SITES, p: float = 0.5) -> list[Genotype]:
    return [(int(rng.random() < p), int(rng.random() < p)) for _ in range(n)]


def child(rng: random.Random, father: list[Genotype], mother: list[Genotype]) -> list[Genotype]:
    # Inherit one allele from each parent at every site.
    return [(rng.choice(f), rng.choice(m)) for f, m in zip(father, mother)]
