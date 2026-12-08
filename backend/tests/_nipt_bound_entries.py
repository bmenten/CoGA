"""Generated VEP entries for the tests of the SQL outer bound of the locked NIPT diagnostic
criteria (``nipt_diagnostic_bound``): ``test_nipt_diagnostic_bound.py`` and
``integration/test_nipt_diagnostic_bound_clickhouse.py``. Synthetic values only."""

from __future__ import annotations

import random

# The VEP fields of each frequency source, as an annotation names them.
_FREQUENCY_FIELDS = (
    "MAX_AF",
    "gnomAD_AF",
    "gnomADe_AF",
    "gnomADg_AF",
    "gnomAD_AF_grpmax",
    "gnomADe_AF_grpmax",
    "gnomADg_AF_grpmax",
    "TOPMed_AF",
)
_FREQUENCIES = ("", ".", "0", "0.0005", "0.001", "0.0010001", "0.0099999", "0.01", "0.0100001", "0.05", "0.3", "1")
_SPLICEAI = ("", "0", "0.1999", "0.2", "0.2001", "0.9")
_IMPACTS = ("HIGH", "MODERATE", "LOW", "MODIFIER", "", "high", "Moderate")


def generated_entries(seed: int, count: int, *, symbol: str = "SYNG1") -> list[dict[str, str]]:
    """``count`` VEP entries, each frequency source and SpliceAI score present, empty or absent at
    random, with values at and around the ceilings."""
    draw = random.Random(seed)
    entries = []
    for index in range(count):
        entry = {"Feature": f"ENST{index:011d}", "SYMBOL": symbol, "IMPACT": draw.choice(_IMPACTS)}
        for field in _FREQUENCY_FIELDS:
            if draw.random() < 0.5:
                entry[field] = draw.choice(_FREQUENCIES)
        for score in ("SpliceAI_pred_DS_AG", "SpliceAI_pred_DS_AL", "SpliceAI_pred_DS_DG", "SpliceAI_pred_DS_DL"):
            if draw.random() < 0.3:
                entry[score] = draw.choice(_SPLICEAI)
        entries.append(entry)
    return entries
