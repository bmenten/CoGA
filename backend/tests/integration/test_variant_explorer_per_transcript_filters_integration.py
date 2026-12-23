"""The Variant Explorer keeps and drops what the family search does, on real ClickHouse.

The family search needs one transcript of a variant to meet every annotation filter
together: impact, consequence, frequency, the in-silico scores and *Canonical*, *MANE* and
*LoF only*; ClinVar is the allele's in CoGA's release (a release of the module's own, which
both searches read; the ClinVar of the CSQ is not read), and its P/LP override lifts the
frequency filter for an allele the release holds (likely) pathogenic. The explorer does the same: tested against the annotation index, which
pools a variant's transcripts, *MANE only* and impact HIGH would keep a variant whose HIGH
transcript is not its MANE transcript, which the family page drops; and the explorer takes any
one in-silico minimum, as the family page does.

*MANE only* keeps a variant with a MANE Select or a MANE Plus Clinical transcript, in the
explorer's results and its CSV export too: one variant whose only MANE transcript is MANE Plus
Clinical (its canonical transcript not MANE) is kept by *MANE only*, beside the MANE Select
ones, and a variant with neither is dropped.

Eight variants go in once, through the import's write path (``write_small_variants``),
annotated as the import parses VEP's CSQ, most with transcripts that disagree. For each
filter set the test runs, on the same rows:

* the family search as the family page runs it (``get_family_small_variants_page``, where
  ClickHouse filters and pages), with its count;
* the family search ranked (*Phenotype prioritization*), which reads the same SQL's rows
  (the roadmap's *One filter definition*: no second, Python reading of the filters);
* the explorer's search, with its count, the same search narrowed to the variants' locus,
  and its CSV export;

and asserts that each keeps exactly the expected variants. The family page's hydration
(reviews, cohort counts, constraint, SV badges) is stubbed: it decorates the rows it is
given and keeps or drops none; the ranking cache is neither read nor written.

``resolve_scope`` is monkeypatched to a fresh project, so only these rows are counted, and the
family is a fresh one. The variants sit on chromosome 9, where no other test writes, because
the annotation tables are keyed by variant, not by project or family.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI
``smoke`` job sets it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._clinvar_source import release_rows
from backend.tests.integration._datastores import (
    explorer_shows,
    proband_context,
    run_closing_stores,
    small_variant,
    vep_annotations,
    write_small_variants,
)
from backend.tests._family_variant_patching import patch_family_variant_name

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SAMPLE = "CL29_S1"
_LOCUS = {"chr": "9", "start": 136_700_000, "end": 136_701_000}
# CoGA's ClinVar release of the module's own, a partition it writes and drops.
_RELEASE = date(2026, 11, 8)

_CSQ_FORMAT = (
    "Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|MANE_SELECT"
    "|MANE_PLUS_CLINICAL|LoF|REVEL|CADD_PHRED|gnomADe_AF|ClinVar_CLNSIG"
)


def _csq(
    consequence: str,
    impact: str,
    gene: str,
    transcript: str,
    *,
    mane: str = "",
    mane_plus_clinical: str = "",
    canonical: bool | None = None,
    lof: str = "",
    revel: str = "",
    cadd: str = "",
    af: str = "0.00001",
    clinvar: str = "",
) -> str:
    """One VEP CSQ entry. A MANE Select transcript is also the canonical one, unless said otherwise."""
    canonical_flag = "YES" if (bool(mane) if canonical is None else canonical) else ""
    return "|".join(
        [
            "T", consequence, impact, gene, f"ENSG_{gene}", "Transcript", transcript,
            canonical_flag, mane, mane_plus_clinical, lof, revel, cadd, af, clinvar,
        ]
    )


# HIGH on a transcript that is neither MANE nor canonical; MODIFIER on the MANE one.
_HIGH_OFF_MANE = "9-136700101-C-T"
# One transcript: MANE, HIGH and LoF.
_MANE_HIGH = "9-136700201-C-T"
# Missense on the MANE transcript, a stop gained (LoF) on another.
_LOF_OFF_MANE = "9-136700301-C-T"
# Synonymous on the MANE transcript, a damaging missense (REVEL 0.9) on another.
_REVEL_OFF_MANE = "9-136700401-C-T"
# A missense with CADD 30 and no REVEL score; pathogenic in its CSQ alone, not in the release.
_CADD_ONLY = "9-136700501-C-T"
# A common missense (gnomAD 8%) that CoGA's ClinVar release holds likely pathogenic.
_COMMON_LIKELY_PATHOGENIC = "9-136700601-C-T"
# A missense whose only MANE transcript is MANE Plus Clinical; its canonical transcript is not MANE.
_MANE_PLUS_CLINICAL_ONLY = "9-136700701-C-T"
# A missense on its canonical transcript, which is not MANE: no MANE transcript at all.
_NO_MANE = "9-136700801-C-T"

_VARIANTS: dict[str, list[str]] = {
    _HIGH_OFF_MANE: [
        _csq("stop_gained", "HIGH", "SYN29A", "ENST_SYN29A_1", cadd="35"),
        _csq("intron_variant", "MODIFIER", "SYN29A", "ENST_SYN29A_2", mane="NM_SYN29A.1", cadd="35"),
    ],
    _MANE_HIGH: [
        _csq("stop_gained", "HIGH", "SYN29B", "ENST_SYN29B_1", mane="NM_SYN29B.1", lof="HC", cadd="40"),
    ],
    _LOF_OFF_MANE: [
        _csq("missense_variant", "MODERATE", "SYN29C", "ENST_SYN29C_1", mane="NM_SYN29C.1", revel="0.3", cadd="24"),
        _csq("stop_gained", "HIGH", "SYN29C", "ENST_SYN29C_2", lof="HC", cadd="24"),
    ],
    _REVEL_OFF_MANE: [
        _csq("synonymous_variant", "LOW", "SYN29D", "ENST_SYN29D_1", mane="NM_SYN29D.1", cadd="12"),
        _csq("missense_variant", "MODERATE", "SYN29D", "ENST_SYN29D_2", revel="0.9", cadd="12"),
    ],
    _CADD_ONLY: [
        _csq("missense_variant", "MODERATE", "SYN29E", "ENST_SYN29E_1", mane="NM_SYN29E.1", cadd="30", clinvar="pathogenic"),
    ],
    _COMMON_LIKELY_PATHOGENIC: [
        _csq(
            "missense_variant", "MODERATE", "SYN29F", "ENST_SYN29F_1", mane="NM_SYN29F.1",
            revel="0.7", cadd="28", af="0.08", clinvar="likely_pathogenic",
        ),
        _csq(
            "missense_variant", "MODERATE", "SYN29F", "ENST_SYN29F_2",
            revel="0.6", cadd="28", af="0.08", clinvar="likely_pathogenic",
        ),
    ],
    _MANE_PLUS_CLINICAL_ONLY: [
        _csq("missense_variant", "MODERATE", "SYN29G", "ENST_SYN29G_1", mane_plus_clinical="NM_SYN29G.1", cadd="26"),
        _csq("intron_variant", "MODIFIER", "SYN29G", "ENST_SYN29G_2", canonical=True, cadd="26"),
    ],
    _NO_MANE: [
        _csq("missense_variant", "MODERATE", "SYN29H", "ENST_SYN29H_1", canonical=True, cadd="26"),
    ],
}
_ALL = set(_VARIANTS)
_HELD = {_COMMON_LIKELY_PATHOGENIC: "Likely_pathogenic"}

# The family search's filters (the family endpoint's names) and the variants it keeps.
_CASES = [
    pytest.param({}, _ALL, id="no-filter"),
    pytest.param({"impact": ["HIGH"]}, {_HIGH_OFF_MANE, _MANE_HIGH, _LOF_OFF_MANE}, id="high"),
    # MANE Select or MANE Plus Clinical, on any transcript of the variant.
    pytest.param({"mane_only": True}, _ALL - {_NO_MANE}, id="mane-only"),
    pytest.param({"mane_only": True, "impact": ["HIGH"]}, {_MANE_HIGH}, id="mane-only-and-high"),
    pytest.param({"canonical_only": True, "impact": ["HIGH"]}, {_MANE_HIGH}, id="canonical-only-and-high"),
    pytest.param({"lof_only": True, "impact": ["HIGH"]}, {_MANE_HIGH, _LOF_OFF_MANE}, id="lof-only-and-high"),
    pytest.param({"lof_only": True, "impact": ["MODERATE"]}, set(), id="lof-only-and-moderate"),
    pytest.param({"mane_only": True, "min_revel": 0.5}, {_COMMON_LIKELY_PATHOGENIC}, id="mane-only-and-revel"),
    pytest.param(
        {"min_cadd": 25.0, "min_revel": 0.5},
        _ALL - {_LOF_OFF_MANE},
        id="any-in-silico-predictor",
    ),
    pytest.param({"max_gnomad_af": 0.01}, _ALL - {_COMMON_LIKELY_PATHOGENIC}, id="frequency"),
    pytest.param(
        {"max_gnomad_af": 0.01, "clinvar_pathogenic_override": True}, _ALL, id="frequency-clinvar-rescue"
    ),
    pytest.param(
        {"mane_only": True, "clinvar": ["Likely_pathogenic"]},
        {_COMMON_LIKELY_PATHOGENIC},
        id="mane-only-and-clinvar",
    ),
    # The CSQ's pathogenic call of _CADD_ONLY is not read: no allele the release holds is.
    pytest.param({"clinvar": ["Pathogenic"]}, set(), id="clinvar-the-releases"),
    pytest.param({"exclude_clinvar": ["Likely_pathogenic"]}, _ALL - {_COMMON_LIKELY_PATHOGENIC}, id="excluded-clinvar"),
]


@pytest.fixture(scope="module")
def stored_family() -> Iterator[dict[str, str]]:
    """Write the eight variants once, for a fresh family in a fresh project, and CoGA's release
    of their alleles; the release's partition is dropped after the module."""
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
    )
    from backend.app.services.clinvar_release_store import (
        drop_clinvar_release,
        ensure_clinvar_table,
        insert_clinvar_rows,
    )

    family_uuid, project = str(uuid4()), str(uuid4())
    records = [
        small_variant(variant_id, vep_annotations(_CSQ_FORMAT, entries), sample=_SAMPLE)
        for variant_id, entries in _VARIANTS.items()
    ]

    async def _write() -> None:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        await write_small_variants(_ASSEMBLY, family_uuid, [project], records)
        await ensure_clinvar_table(_ASSEMBLY)
        await insert_clinvar_rows(_ASSEMBLY, _RELEASE, release_rows(_ASSEMBLY, _HELD))

    async def _drop() -> None:
        await drop_clinvar_release(_ASSEMBLY, _RELEASE)

    # The schema and tables are made here, so the test does not depend on an earlier test (or
    # the app's startup) having made them.
    run_closing_stores(_write, init_schema=True)
    yield {"family_uuid": family_uuid, "project": project}
    run_closing_stores(_drop)


@pytest.mark.parametrize(("family_filters", "expected"), _CASES)
def test_explorer_keeps_what_the_family_search_keeps(
    monkeypatch: pytest.MonkeyPatch,
    stored_family: dict[str, str],
    family_filters: dict[str, Any],
    expected: set[str],
) -> None:
    import backend.app.services.clickhouse_family_variants as family_variants
    import backend.app.services.variant_explorer_service as explorer
    from backend.app.core.postgres import get_postgres_sessionmaker

    family_uuid = stored_family["family_uuid"]
    context = proband_context(
        family_uuid, f"CL29-{family_uuid[:8]}", stored_family["project"], sample=_SAMPLE,
        assembly_id=str(uuid4()), assembly_name=_ASSEMBLY,
    )
    from backend.app.services.clinvar_coga import ClinvarCogaRead

    scope = explorer.ExplorerScope(
        assembly_id=str(uuid4()),
        assembly_name=_ASSEMBLY,
        project_ids=[stored_family["project"]],
        clinvar_coga=ClinvarCogaRead(_ASSEMBLY, _RELEASE, True),
    )

    async def _fake_scope(session, user, assembly_id):
        return scope

    async def _no_hydration(session, *, context, variants, second_hits=None):
        return None

    async def _not_cached(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(explorer, "resolve_scope", _fake_scope)
    explorer_shows(monkeypatch, {family_uuid: [_SAMPLE]})
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", _no_hydration)
    # The family has no Postgres record, so its ranking is computed every time, never cached, and
    # its SVs, of which it has none, get no gene index.
    patch_family_variant_name(monkeypatch, "get_cached_ranking", _not_cached)
    patch_family_variant_name(monkeypatch, "store_ranking", _not_cached)
    patch_family_variant_name(monkeypatch, "ensure_family_sv_gene_index", _not_cached)

    # The explorer names the impact and consequence lists in the plural.
    explorer_filters = {
        {"impact": "impacts", "effect": "effects"}.get(name, name): value
        for name, value in family_filters.items()
    }
    locus = {"chromosome": _LOCUS["chr"], "start": _LOCUS["start"], "end": _LOCUS["end"]}

    async def _run() -> dict[str, Any]:
        async with get_postgres_sessionmaker()() as session:
            # Both read CoGA's release: the family page as its route passes it, the explorer
            # as its scope holds it.
            family_page = await family_variants.get_family_small_variants_page(
                session, context=context, page=1, page_size=100, clinvar_coga_release=_RELEASE, **family_filters
            )
            ranked_page = await family_variants.get_family_small_variants_page(
                session,
                context=context,
                page=1,
                page_size=100,
                prioritize=True,
                clinvar_coga_release=_RELEASE,
                **family_filters,
            )
            explorer_page = await explorer.search_global_small_variants(
                session,
                user=None,
                filters=explorer.GlobalVariantFilters(**explorer_filters),
                assembly_id=scope.assembly_id,
            )
            explorer_locus_page = await explorer.search_global_small_variants(
                session,
                user=None,
                filters=explorer.GlobalVariantFilters(**explorer_filters, **locus),
                assembly_id=scope.assembly_id,
            )
            explorer_export = await explorer.export_global_small_variants(
                session,
                user=None,
                filters=explorer.GlobalVariantFilters(**explorer_filters),
                assembly_id=scope.assembly_id,
            )
        return {
            "family page": (family_page.total, {variant.id for variant in family_page.variants}),
            "family page ranked": {variant.id for variant in ranked_page.variants},
            "explorer": (explorer_page.total, {row.variant_id for row in explorer_page.variants}),
            "explorer at the locus": (
                explorer_locus_page.total,
                {row.variant_id for row in explorer_locus_page.variants},
            ),
            "explorer export": {row.variant_id for row in explorer_export.rows},
        }

    results = run_closing_stores(_run)
    assert results == {
        "family page": (len(expected), expected),
        "family page ranked": expected,
        "explorer": (len(expected), expected),
        "explorer at the locus": (len(expected), expected),
        "explorer export": expected,
    }
