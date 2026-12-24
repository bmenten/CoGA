"""Patch a name of the family variant reads where the code reads it.

The reads sit in the ``clickhouse_family_*`` modules, and each module binds the names it
imports itself, so a name such as ``_execute_clickhouse`` is read from several of them. A test
that replaces one sets it on every module that holds that name.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

import pytest

FAMILY_VARIANT_MODULES = (
    "clickhouse_family_variants",
    "clickhouse_family_shared",
    "clickhouse_family_panels",
    "clickhouse_family_sv_annotations",
    "clickhouse_family_sv_rarity",
    "clickhouse_family_annotations",
    "clickhouse_family_cfdna",
    "clickhouse_family_small_reads",
    "clickhouse_family_genotypes",
    "clickhouse_family_phenotype",
    "clickhouse_family_small_items",
    "clickhouse_family_ranking",
    "clickhouse_family_small_prioritized",
    "clickhouse_family_small_pages",
    "clickhouse_family_sv_search",
    "sv_parent_evidence",
    "sv_gene_index_service",
    "sv_second_hit_partners",
    "sv_second_hit_phase",
)


def _holders(name: str) -> list[Any]:
    return [
        module
        for module in (import_module(f"backend.app.services.{short}") for short in FAMILY_VARIANT_MODULES)
        if hasattr(module, name)
    ]


def family_variant_original(name: str) -> Any:
    """The value of ``name`` as the family variant modules hold it now."""
    holders = _holders(name)
    if not holders:
        raise AttributeError(f"no family variant module holds {name}")
    return getattr(holders[0], name)


def patch_family_variant_name(
    monkeypatch: pytest.MonkeyPatch, name: str, value: Any, *, raising: bool = True
) -> None:
    """Set ``name`` to ``value`` on every family variant module that holds it."""
    holders = _holders(name)
    if not holders and raising:
        raise AttributeError(f"no family variant module holds {name}")
    for module in holders:
        monkeypatch.setattr(module, name, value)
