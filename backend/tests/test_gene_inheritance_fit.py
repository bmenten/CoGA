"""What a gene's curated modes of inheritance ask of a variant (``gene_inheritance_fit``)."""

from __future__ import annotations

from typing import get_args

import pytest

from backend.app.schemas.genes import InheritanceMode
from backend.app.services.gene_inheritance_fit import recessive_only, variant_modes_that_fit
from backend.app.services.variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_HOM_RECESSIVE,
    MODE_X_LINKED,
)

_ONE_COPY = {MODE_DE_NOVO, MODE_DOMINANT}
_BOTH_COPIES = {MODE_HOM_RECESSIVE, MODE_COMPOUND_HET}


@pytest.mark.parametrize(
    ("curated", "fits"),
    [
        (["AD"], _ONE_COPY),
        (["AR"], _BOTH_COPIES),
        (["AD", "AR"], _ONE_COPY | _BOTH_COPIES),
        (["SD"], _ONE_COPY | _BOTH_COPIES),
        (["XLR"], _ONE_COPY | _BOTH_COPIES | {MODE_X_LINKED}),
        # A gene without a curated mode is met by any.
        ([], _ONE_COPY | _BOTH_COPIES | {MODE_X_LINKED}),
    ],
)
def test_the_modes_that_fit_a_genes_curated_modes(curated: list[InheritanceMode], fits: set[str]) -> None:
    assert variant_modes_that_fit(curated) == fits


@pytest.mark.parametrize("mode", get_args(InheritanceMode))
def test_only_autosomal_recessive_alone_is_recessive_only(mode: InheritanceMode) -> None:
    assert recessive_only([mode]) is (mode == "AR")
    assert recessive_only(["AR", mode]) is (mode == "AR")
    # Every curated mode asks something of a variant.
    assert variant_modes_that_fit([mode])


def test_a_gene_without_a_curated_mode_is_not_recessive_only() -> None:
    assert recessive_only([]) is False
