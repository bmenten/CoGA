"""The small variants that can be a second hit (``second_hit_small_variants``) are read by the cut-offs of
the small-variant page's *Compound het* preset, read here from its source. Synthetic values only."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from backend.app.services.family_people import FamilyPeople
from backend.app.services.family_variant_filters import parse_small_variant_sample_filter
from backend.app.services.second_hit_small_variants import second_hit_small_variant_filters

_FRONTEND = Path(__file__).parents[2] / "frontend/src"
_GENOTYPES = {"REF": "ref", "HET": "het", "HOM": "hom"}


def _preset() -> str:
    source = (_FRONTEND / "pages/families/smallVariantPresets.ts").read_text(encoding="utf-8")
    preset = source.split("preset === 'compound_het'")[1].split("} else if")[0]
    for helper in ("leaveOutCallsetRecurrent", "keepSpliceVariants"):
        assert f"{helper}();" in preset
        preset += source.split(f"const {helper} = () => {{")[1].split("};")[0]
    assert "const SPLICE_RESCUE_SCORE = String(SPLICEAI_PP3_SUPPORTING);" in source
    return preset


def test_the_cut_offs_are_those_of_the_compound_het_preset() -> None:
    preset = _preset()
    [ceiling] = re.findall(r"setFrequencyCeiling\('([\d.]+)'\)", preset)
    [splice] = re.findall(
        r"SPLICEAI_PP3_SUPPORTING = ([\d.]+);", (_FRONTEND / "lib/acmg/inSilico.ts").read_text(encoding="utf-8")
    )
    expected = dict(re.findall(r"filters\.(\w+) = '([^']*)'", preset))
    assert expected.pop("inheritance") == "compound_het"
    expected |= {"max_gnomad_af": ceiling, "max_gnomad_popmax_af": ceiling, "keep_spliceai": splice}

    context: Any = SimpleNamespace(people=FamilyPeople())
    filters = second_hit_small_variant_filters(context, {"SYNB", "SYNA"})
    assert (filters.gene, filters.inheritance) == ("SYNA, SYNB", None)
    assert {
        "impact": ", ".join(filters.impact),
        "canonical_only": str(filters.canonical_only).lower(),
        "clinvar_pathogenic_override": str(filters.clinvar_pathogenic_override).lower(),
        **{name: str(getattr(filters, name)) for name in expected if name.startswith(("max_", "keep_"))},
    } == expected


def _genotypes(setter: str, preset: str) -> str:
    """The genotypes ``setter`` gives in the preset, as a filter names them."""
    [groups] = re.findall(rf"{setter}\(\[(.*?)\]", preset)
    return "|".join(_GENOTYPES[group] for group in re.findall(r"(\w+)_GT_GROUP", groups))


def test_every_affected_person_carries_it_and_nobody_else_has_two_copies() -> None:
    preset = _preset()
    affected = _genotypes("setAffectedGenotypes", preset)
    minima = ":".join(dict(re.findall(r"(qual|dp|af|ad_alt): '([\d.]+)'", preset))[name] for name in ("qual", "dp", "af", "ad_alt"))
    other_genotypes = _genotypes("setUnaffectedGenotypes", preset)

    people = FamilyPeople(
        people=(("PROBAND", "PROBAND-BLOOD"), ("SIBLING",), ("MOTHER", "MOTHER-LR")),
        affected=(("PROBAND", "PROBAND-BLOOD"), ("SIBLING",)),
    )
    context: Any = SimpleNamespace(people=people)
    filters = second_hit_small_variant_filters(context, {"SYNA"})
    assert filters.sample_filters == [
        f"PROBAND:{affected}:{minima}:person",
        f"SIBLING:{affected}:{minima}:person",
        f"MOTHER:{other_genotypes}",
        f"MOTHER-LR:{other_genotypes}",
    ]
    assert all(parse_small_variant_sample_filter(entry) is not None for entry in filters.sample_filters)
