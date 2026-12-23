"""What a gene's curated modes of inheritance (GenCC, ClinGen: ``GeneInheritanceOut.mode``) ask of a
variant: one reading for the label of one of two alleles (``one_of_two_alleles``), the new genes of
the signed analyses (``new_gene_candidates``) and the alleles ClinVar newly holds pathogenic
(``clinvar_new_pathogenic``)."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from ..schemas.genes import InheritanceMode
from .variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_HOM_RECESSIVE,
    MODE_X_LINKED,
)

_ONE_COPY = frozenset({MODE_DE_NOVO, MODE_DOMINANT})
_BOTH_COPIES = frozenset({MODE_HOM_RECESSIVE, MODE_COMPOUND_HET})
_ANY_MODE = _ONE_COPY | _BOTH_COPIES | {MODE_X_LINKED}
# The modes a variant fits in its family that a gene's curated mode of inheritance is met by.
_VARIANT_MODES: Final[Mapping[InheritanceMode, frozenset[str]]] = {
    "AD": _ONE_COPY,
    "AR": _BOTH_COPIES,
    "SD": _ONE_COPY | _BOTH_COPIES,
    "XLD": _ANY_MODE,
    "XLR": _ANY_MODE,
    "XL": _ANY_MODE,
    "MT": _ONE_COPY,
    "YL": _ONE_COPY,
}


def variant_modes_that_fit(curated: Collection[InheritanceMode]) -> frozenset[str]:
    """The modes a variant fits in its family (``variant_prioritization``) that meet one of a gene's
    ``curated`` modes; every mode for a gene without one."""
    return frozenset().union(*(_VARIANT_MODES[mode] for mode in curated)) if curated else _ANY_MODE


def recessive_only(curated: Collection[InheritanceMode]) -> bool:
    """Whether a gene is known for autosomal recessive disease alone, by its ``curated`` modes. One
    without a curated mode is not."""
    return set(curated) == {"AR"}
