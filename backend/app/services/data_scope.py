from __future__ import annotations

from .vcf_fields import field_int


# Primary-assembly chromosomes (after normalising away any "chr" prefix). Used to
# keep gene/locus lookups on the effective chromosome instead of resolving to an
# ALT/scaffold contig (e.g. "1_KI270766v1_alt", "Un_GL000195v1").
PRIMARY_CHROMOSOMES = frozenset(
    [str(number) for number in range(1, 23)] + ["X", "Y", "M", "MT"]
)

# The autosomes, by the name ``normalize_chromosome`` gives them.
AUTOSOMES = frozenset(str(number) for number in range(1, 23))


def normalize_chromosome(chromosome: str) -> str:
    chromosome = str(chromosome or "").strip()
    return chromosome[3:] if chromosome.lower().startswith("chr") else chromosome


def is_autosome(chromosome: str | None) -> bool:
    """True for chromosomes 1 to 22, with or without a ``chr`` prefix."""
    return normalize_chromosome(chromosome or "") in AUTOSOMES


def is_primary_chromosome(chromosome: str) -> bool:
    """True for a primary-assembly chromosome, False for ALT/scaffold contigs."""

    return normalize_chromosome(chromosome).upper() in PRIMARY_CHROMOSOMES


def chromosome_aliases(chromosome: str) -> list[str]:
    normalized = normalize_chromosome(chromosome)
    if normalized.upper() in {"M", "MT"}:
        candidates = [normalized, f"chr{normalized}", "MT", "chrMT", "M", "chrM"]
    else:
        candidates = [normalized, f"chr{normalized}"]
    return list(dict.fromkeys(candidate for candidate in candidates if candidate))


def is_mitochondrial_chromosome(chromosome: str | None) -> bool:
    """True for the mitochondrial genome under any of its names (``MT``, ``M``, ``chrM``)."""
    return normalize_chromosome(chromosome or "").upper() in {"M", "MT"}


def chromosome_sort_key(chromosome: str) -> tuple[int, int, str]:
    """The karyotype order: 1 to 22, then X, Y and the mitochondrial genome, then the rest by name."""
    cleaned = normalize_chromosome(chromosome).upper()
    numeric = field_int(cleaned)
    if numeric is not None:
        return 0, numeric, cleaned
    if cleaned == "X":
        return 1, 23, cleaned
    if cleaned == "Y":
        return 1, 24, cleaned
    if is_mitochondrial_chromosome(cleaned):
        return 1, 25, cleaned
    return 9, 0, cleaned
