"""A ranked search keeps what the same search keeps unranked.

*Phenotype prioritization* orders a search; it must not change which variants, and which
compound-het pairs, the search keeps. The ranked path (``_prioritized_small_variants_page``)
answers only after the rules the unranked search applies in Python have run: before them, a
compound-het or recessive search would list every variant its SQL prefilter let through
(heterozygous, or carrying the allele, in every affected member), not only the pairs and the
homozygous and X-linked variants; and expanded carrier screening every variant either partner
carries, not only the couple's at-risk genes and each partner's X-linked variants
(REQ-CARR-002).

Each search is opened twice through ``get_family_small_variants_page``, unranked and ranked,
over one trio, and the two are compared on what they keep: the single variants, the pairs
(their variants, phase and phase evidence) and the total. The ranked search must also list
its items in the ranking's order, a pair at its better-ranked variant; keep its cache, exact
and narrowed to a sub-panel, correct; and keep the candidate window's signals honest.

The fakes stand in for ClickHouse and Postgres. The row fetch models the SQL: the
inheritance and carrier prefilters (``_small_native_inheritance_clauses``, here through the
record matchers it mirrors), the panel and record filter, and the window. The ranking-cache
rows live in memory, keyed by the real hashes; the phenotype scores are given per gene. All
samples and values are synthetic.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.services.clickhouse_family_variants import (
    export_family_small_variants,
    get_family_small_variants_page,
)
from backend.app.services.clickhouse_family_phenotype import _PRIORITIZE_CANDIDATE_LIMIT
from backend.app.services.data_scope import is_mitochondrial_chromosome
from backend.app.services.small_variant_gene_keys import _call_has_alt, _small_call_map
from backend.app.services.small_variant_inheritance_pairs import _carrier_partners
from backend.app.services.variant_query_common import _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS
from backend.app.services.clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    SmallVariantCall,
    SmallVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._segregation_flags import flag, members_of, segregation_flags
from backend.app.services.monarch_phenotype_score import GenePhenotypeScore
from backend.app.services.sv_second_hit_partners import SecondHitSv
from backend.app.services.variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_HOM_RECESSIVE,
    MODE_X_LINKED,
)
from backend.tests._ranking_cache_fakes import install_ranking_storage, sql_keeps
from backend.tests._second_hit_fakes import in_gene, indexed_sv, not_found, sv_call
from backend.tests._gene_name_fakes import serve_gene_names
from backend.tests._gene_total_fakes import gene_total_from
from backend.tests._family_variant_patching import patch_family_variant_name

PANEL_BC = "c1a44000-0000-4000-8000-000000000001"
PANEL_B_PART = "c1a44000-0000-4000-8000-000000000002"

# chrX outside the pseudo-autosomal regions of GRCh38.
_X_NON_PAR = 31_000_000


def _variant(
    variant_id: str,
    gene: str,
    *,
    start: int,
    chr: str = "1",
    proband: str,
    mother: str = "0/0",
    father: str = "0/0",
    impact: str = "MODERATE",
    clinvar: str | None = None,
) -> SmallVariantRecord:
    annotation: dict[str, Any] = {"gene": gene, "impact": impact, "effect": "missense_variant"}
    if clinvar:
        annotation["clinvar"] = clinvar
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chr,
        start=start,
        end=start,
        ref="A",
        alt="G",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=[gene],
        annotations=[annotation],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=40.0, dp=30, af=[], ad=[], ps=None)
            for sample, gt in (("PROBAND", proband), ("MOTHER", mother), ("FATHER", father))
        ],
    )


# The trio's variants. Each id sorts after the one before it in its gene, so equal scores
# rank the later one first (the ranking breaks ties on the variant id, descending).
A1 = _variant("v-a1", "GENE_A", start=1_000, proband="0/1", mother="0/1")
A2 = _variant("v-a2", "GENE_A", start=1_100, proband="0/1", father="0/1")
# GENE_B: one maternal variant pairs with each of two paternal ones; the two paternal ones
# trace to one parent, in cis, and form no pair.
B1 = _variant("v-b1", "GENE_B", start=2_000, proband="0/1", mother="0/1")
B2 = _variant("v-b2", "GENE_B", start=2_100, proband="0/1", father="0/1")
B3 = _variant("v-b3", "GENE_B", start=2_200, proband="0/1", father="0/1")
# Homozygous in the proband, both parents carriers: recessive.
C1 = _variant("v-c1", "GENE_C", start=3_000, proband="1/1", mother="0/1", father="0/1")
# De novo, pathogenic, in a gene matching the phenotype: ranked first wherever it is kept.
# No pair, and neither parent carries it.
D1 = _variant("v-d1", "GENE_D", start=4_000, proband="0/1", impact="HIGH", clinvar="Pathogenic")
# The mother's alone, the only variant in its gene: no pair, and no couple finding.
E1 = _variant("v-e1", "GENE_E", start=5_000, proband="0/1", mother="0/1")
# The son's hemizygous call from his mother: X-linked recessive, and a female partner's
# X-linked carrier finding on its own.
X1 = _variant("v-x1", "GENE_X", chr="X", start=_X_NON_PAR, proband="1", mother="0/1")

TRIO = [A1, A2, B1, B2, B3, C1, D1, E1, X1]

# The phenotype score of each gene against the proband's HPO term: GENE_B and GENE_D match
# best, then GENE_C and GENE_X; GENE_A and GENE_E have no phenotype data.
PHENOTYPE = {"GENE_B": 0.9, "GENE_D": 0.9, "GENE_C": 0.6, "GENE_X": 0.3}

GENE_LOCI = {
    "GENE_A": [Region(chr="1", start=900, end=1_200)],
    "GENE_B": [Region(chr="1", start=1_900, end=2_300)],
    "GENE_C": [Region(chr="1", start=2_900, end=3_100)],
    # A gene the gene reference places over B1 and B2, not B3; no variant is annotated with
    # it, so a panel holding it reaches those two by position only.
    "GENE_B_PART": [Region(chr="1", start=1_950, end=2_150)],
}


def _trio() -> FamilyMetadataContext:
    """An affected son and his unaffected parents, linked to him in the pedigree."""
    members = {
        "PROBAND": ("proband", "affected", "male"),
        "MOTHER": ("mother", "unaffected", "female"),
        "FATHER": ("father", "unaffected", "male"),
    }
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM_CLIN44",
        project_ids=["project-uuid"],
        sample_rows=[
            {
                "sample_id": name,
                "role": role,
                "affected": status == "affected",
                "clinical_status": status,
                "sex": sex,
            }
            for name, (role, status, sex) in members.items()
        ],
        sample_uuid_to_name={f"sample-{name.lower()}": name for name in members},
        sample_name_to_uuid={name: f"sample-{name.lower()}" for name in members},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            {
                "relationship_type": "parent_child",
                "sample_id_a": parent,
                "role_a": parent.lower(),
                "sample_id_b": "PROBAND",
                "role_b": "child",
            }
            for parent in ("MOTHER", "FATHER")
        ],
    )


def _sql_prefilter(record: SmallVariantRecord, filters, context: FamilyMetadataContext) -> bool:
    """The inheritance and carrier part of the SQL filter (``_small_native_inheritance_clauses``),
    through the record matchers it mirrors: the per-variant modes in full, the pairing modes
    by what each variant of a pair must show (the allele in a sample of every affected
    person), and carrier screening by a partner carrying the allele in a
    gene, outside chrM."""
    affected = context.people.affected
    calls = _small_call_map(record)
    if filters.expanded_carrier_screening:
        partners = _carrier_partners(
            context.sample_rows, context.relationship_rows, left_out=context.scope.left_out_members
        )
        if partners is None or not any(
            _call_has_alt(calls.get(sample)) for samples in partners for sample in samples
        ):
            return False
        if not record.gene_symbols or is_mitochondrial_chromosome(record.chr):
            return False
    mode = filters.inheritance
    if mode in (None, "all_compound_het_grouped"):
        return True
    if mode in ("compound_het", "recessive"):
        return all(any(_call_has_alt(calls.get(sample)) for sample in person) for person in affected)
    if mode in ("de_novo_dominant", "recessive_homozygous", "x_linked"):
        return getattr(segregation_flags(record, **members_of(context)), mode)
    raise AssertionError(mode)


class _World:
    """The family's variants, its HPO terms, the panels and the ranking-cache rows."""

    def __init__(self) -> None:
        self.records: list[SmallVariantRecord] = list(TRIO)
        self.hpo = ["HP:0001250"]
        self.panels: dict[str, list[str]] = {}
        # inputs_hash -> cache row, as family_variant_ranking_cache holds it
        self.cache: dict[str, dict[str, Any]] = {}
        self.fetch_limits: list[int | None] = []
        self.counts = 0
        # The family's SVs by gene, None when they cannot be read; and the genes each reading asked for.
        self.svs: dict[str, list[SecondHitSv]] | None = {}
        self.sv_reads: list[Any] = []

    def matching(self, context, filters, kwargs) -> list[SmallVariantRecord]:
        wanted = kwargs.get("include_variant_ids")
        wanted = None if wanted is None else {str(v) for v in wanted}
        excluded = {str(v) for v in kwargs.get("exclude_variant_ids") or ()}
        ordered = sorted(
            self.records, key=lambda r: (r.chr != "1", r.chr, r.start, r.variant_id)
        )
        return [
            record
            for record in ordered
            if (wanted is None or record.variant_id in wanted)
            and record.variant_id not in excluded
            and _sql_prefilter(record, filters, context)
            and sql_keeps(
                record,
                filters,
                include_regions=list(kwargs.get("include_regions") or ()),
                exclude_regions=list(kwargs.get("exclude_regions") or ()),
                exclude_gene_regions=list(kwargs.get("exclude_gene_regions") or ()),
                panel_constraints=kwargs.get("panel_constraints"),
            )
        ]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    state = _World()
    serve_gene_names(monkeypatch)

    async def _panel_version(_session, panel_id):
        return "1:" if panel_id in state.panels else None

    async def _none(*_a, **_k):
        return None

    async def _hpo(*_a, **_k):
        return list(state.hpo), {term: "Seizure" for term in state.hpo}

    async def _phenotype(_session, *, gene_symbols, patient_hpo_ids):
        return {
            gene.upper(): GenePhenotypeScore(
                score=PHENOTYPE[gene], matched=[{"hpo_id": hpo_id} for hpo_id in patient_hpo_ids]
            )
            for gene in gene_symbols
            if gene in PHENOTYPE
        }

    async def _fetch_panel_constraints(_session, panel_id, *, assembly_id=None):
        genes = state.panels.get(panel_id)
        if genes is None:
            raise HTTPException(status_code=404, detail="Panel not found")
        regions = [region for gene in genes for region in GENE_LOCI.get(gene, [])]
        return PanelFilterConstraints(genes=tuple(genes), regions=tuple(regions))

    async def _fetch_gene_regions(_session, *, gene_query, assembly_id):
        return list(GENE_LOCI.get(gene_query, []))

    async def _fetch_rows(context, filters, *, limit=None, offset=0, segregation_flags=False, **kwargs):
        state.fetch_limits.append(limit)
        rows = state.matching(context, filters, kwargs)
        rows = rows[offset:] if limit is None else rows[offset : offset + limit]
        # With the modes each fits, as the SQL gives them when asked.
        return flag(rows, **members_of(context)) if segregation_flags else rows

    async def _count(context, filters, *, count_limit=10_001, **kwargs):
        state.counts += 1
        found = len(state.matching(context, filters, kwargs))
        return min(found, count_limit), found >= count_limit

    async def _second_hit_svs(*_a, genes, **_k):
        state.sv_reads.append(genes)
        if state.svs is None:
            raise ConnectionError
        return dict(state.svs)

    install_ranking_storage(monkeypatch, state.cache, panel_version=_panel_version)
    patch_family_variant_name(monkeypatch, "read_second_hit_svs", _second_hit_svs)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", _hpo)
    patch_family_variant_name(monkeypatch, "score_genes_for_hpo", _phenotype)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary", _none)
    patch_family_variant_name(monkeypatch, "_fetch_panel_constraints", _fetch_panel_constraints)
    patch_family_variant_name(monkeypatch, "_fetch_gene_regions", _fetch_gene_regions)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch_rows)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_gene_total", gene_total_from(_fetch_rows))
    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded", _count)
    return state


def _open(*, prioritize: bool, page: int = 1, page_size: int = 100, **filters: Any):
    return asyncio.run(
        get_family_small_variants_page(
            None,  # type: ignore[arg-type]
            context=_trio(),
            page=page,
            page_size=page_size,
            prioritize=prioritize,
            **filters,
        )
    )


def _kept(page) -> dict[str, Any]:
    """What a page keeps: its single variants, its pairs, a carrier screen's genes and its
    total."""
    return {
        "variants": sorted(str(variant.id) for variant in page.variants),
        "pairs": sorted(
            (pair.pair_key, tuple(pair.variant_ids), pair.phase, pair.phase_evidence)
            for group in page.variant_groups
            if group.group_type == "compound_het"
            for pair in group.pairs
        ),
        "sv_pairs": sorted(
            (group.gene, sv.sv_type, pair.variant_id, pair.phase, pair.phase_evidence)
            for group in page.variant_groups
            if group.group_type == "compound_het"
            for sv in group.svs
            for pair in sv.pairs
        ),
        # Each compound-het gene: its variants.
        "compound_het_genes": sorted(
            (group.group_key, tuple(str(variant.id) for variant in group.variants))
            for group in page.variant_groups
            if group.group_type == "compound_het"
        ),
        "carrier_genes": sorted(
            (
                group.group_key,
                tuple(str(variant.id) for variant in group.variants),
                tuple(tuple(partner.variant_ids) for partner in group.partners),
                group.both_partners_carry,
                group.x_linked,
            )
            for group in page.variant_groups
            if group.group_type == "carrier_gene"
        ),
        "total": page.total,
        "total_is_estimated": page.total_is_estimated,
    }


def _carrier_gene(
    gene: str,
    *records: SmallVariantRecord,
    mother: tuple[SmallVariantRecord, ...],
    father: tuple[SmallVariantRecord, ...],
    x_linked: bool = False,
) -> tuple[str, tuple[str, ...], tuple[tuple[str, ...], ...], bool, bool]:
    """A carrier screen's gene as _kept lists it: its variants, and those the mother and the
    father, the couple, each carry."""
    return (
        f"carrier-gene:gene:{gene}",
        tuple(record.variant_id for record in records),
        (tuple(r.variant_id for r in mother), tuple(r.variant_id for r in father)),
        bool(mother) and bool(father),
        x_linked,
    )


def _pair(left: SmallVariantRecord, right: SmallVariantRecord) -> tuple[str, tuple[str, str], str, str]:
    """A pair as _kept lists it: traced through the parents, one hit to each, so in trans."""
    return (
        f"{left.variant_id}::{right.variant_id}",
        (left.variant_id, right.variant_id),
        "trans",
        "segregation",
    )


# Each search, and what the unranked search keeps of the trio.
SEARCHES = {
    "compound_het": (
        {"inheritance": "compound_het"},
        {"variants": [], "pairs": [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)]},
    ),
    "recessive": (
        {"inheritance": "recessive"},
        {"variants": [C1.variant_id, X1.variant_id], "pairs": [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)]},
    ),
    # Each gene the couple is at risk in, with every variant either partner carries there:
    # GENE_B's three, and the mother's X-linked variant on its own.
    "expanded_carrier_screening": (
        {"expanded_carrier_screening": True},
        {
            "variants": [],
            "pairs": [],
            "carrier_genes": [
                _carrier_gene("GENE_A", A1, A2, mother=(A1,), father=(A2,)),
                _carrier_gene("GENE_B", B1, B2, B3, mother=(B1,), father=(B2, B3)),
                _carrier_gene("GENE_C", C1, mother=(C1,), father=(C1,)),
                _carrier_gene("GENE_X", X1, mother=(X1,), father=(), x_linked=True),
            ],
        },
    ),
    "carrier_screening_and_compound_het": (
        {"expanded_carrier_screening": True, "inheritance": "compound_het"},
        {"variants": [], "pairs": [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)]},
    ),
    "carrier_screening_and_recessive": (
        {"expanded_carrier_screening": True, "inheritance": "recessive"},
        {"variants": [C1.variant_id, X1.variant_id], "pairs": [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)]},
    ),
    # A mode SQL decides for each variant, applied in Python after the couple's rule (a
    # guard: on this trio the SQL prefilters alone keep the same).
    "carrier_screening_and_x_linked": (
        {"expanded_carrier_screening": True, "inheritance": "x_linked"},
        {"variants": [X1.variant_id], "pairs": []},
    ),
    # The modes the SQL decides for each variant, and no mode: guards.
    "de_novo_dominant": ({"inheritance": "de_novo_dominant"}, {"variants": [D1.variant_id], "pairs": []}),
    "recessive_homozygous": ({"inheritance": "recessive_homozygous"}, {"variants": [C1.variant_id], "pairs": []}),
    "x_linked": ({"inheritance": "x_linked"}, {"variants": [X1.variant_id], "pairs": []}),
    "no_inheritance": ({}, {"variants": sorted(r.variant_id for r in TRIO), "pairs": []}),
    # Every variant, the compound-het pairs among them by gene and the rest on their own.
    "all_compound_het_grouped": (
        {"inheritance": "all_compound_het_grouped"},
        {
            "variants": sorted(r.variant_id for r in TRIO if r not in (A1, A2, B1, B2, B3)),
            "pairs": [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)],
        },
    ),
}


@pytest.mark.parametrize("name", list(SEARCHES))
def test_a_ranked_search_keeps_what_the_unranked_search_keeps(world, name: str) -> None:
    filters, listed = SEARCHES[name]
    expected = {"variants": [], "pairs": [], "carrier_genes": [], **listed}
    unranked = _kept(_open(prioritize=False, **filters))
    assert {key: unranked[key] for key in ("variants", "pairs", "carrier_genes")} == expected

    ranked = _open(prioritize=True, **filters)
    assert ranked.ranking_cached is False
    assert _kept(ranked) == unranked
    # And again, served from the cache.
    again = _open(prioritize=True, **filters)
    assert again.ranking_cached is True
    assert _kept(again) == unranked


def test_a_gene_filter_keeps_a_variant_of_the_gene_outside_its_loci_in_every_view(world) -> None:
    # VEP assigns a variant just past GENE_A's loci (an upstream one) to GENE_A. The search
    # without a mode keeps it for its gene, as the SQL reads the gene's name; the ranked
    # search and the compound-het search, ranked or not, kept only the variants inside the
    # loci the gene reference gives. From the mother, it pairs with A2, the father's.
    upstream = _variant("v-a3", "GENE_A", start=1_300, proband="0/1", mother="0/1")
    world.records.append(upstream)
    for prioritize in (False, True):
        assert _kept(_open(prioritize=prioritize, gene="GENE_A"))["variants"] == sorted(
            [A1.variant_id, A2.variant_id, upstream.variant_id]
        ), prioritize
        assert _kept(_open(prioritize=prioritize, gene="GENE_A", inheritance="compound_het"))["pairs"] == sorted(
            [_pair(A1, A2), _pair(A2, upstream)]
        ), prioritize


def _item(page) -> tuple[str, tuple[str, ...], tuple[int, ...]]:
    """The one item of a page of one item: its kind, its variants and their ranks."""
    entries = [
        (
            "gene",
            tuple(str(v.id) for v in group.variants),
            tuple(v.priority.rank for v in group.variants),
        )
        for group in page.variant_groups
    ] + [("variant", (str(v.id),), (v.priority.rank,)) for v in page.variants]
    assert len(entries) == 1, entries
    return entries[0]


def _items_in_order(**filters: Any) -> list[tuple[str, tuple[str, ...], tuple[int, ...]]]:
    """The ranked search's items in the order it lists them, read one page at a time."""
    first = _open(prioritize=True, page_size=1, **filters)
    return [_item(first)] + [
        _item(_open(prioritize=True, page=page, page_size=1, **filters))
        for page in range(2, first.total + 1)
    ]


def test_a_ranked_recessive_search_lists_its_pairs_and_variants_in_the_ranking_s_order(world) -> None:
    # Every kept variant is a moderate missense of the same rarity and fits a strong mode
    # (compound het, homozygous or X-linked), so the phenotype orders them: GENE_B, then
    # GENE_C, GENE_X and GENE_A. Equal scores rank by variant id, descending. The ranks
    # count the kept variants only: the de novo variant D1, which ranks first in a search
    # that keeps it, is not one of them.
    items = _items_in_order(inheritance="recessive")
    assert items == [
        # A gene's pairs are one result, placed at its best-ranked variant: B3 is first.
        ("gene", (B1.variant_id, B2.variant_id, B3.variant_id), (3, 2, 1)),
        ("variant", (C1.variant_id,), (4,)),
        ("variant", (X1.variant_id,), (5,)),
        ("gene", (A1.variant_id, A2.variant_id), (7, 6)),
    ]
    whole = _open(prioritize=True, inheritance="recessive")
    modes = {
        str(v.id): v.priority.segregation_modes
        for v in [*whole.variants, *(v for group in whole.variant_groups for v in group.variants)]
    }
    assert modes == {
        A1.variant_id: [MODE_COMPOUND_HET],
        A2.variant_id: [MODE_COMPOUND_HET],
        B1.variant_id: [MODE_COMPOUND_HET],
        B2.variant_id: [MODE_COMPOUND_HET],
        B3.variant_id: [MODE_COMPOUND_HET],
        C1.variant_id: [MODE_HOM_RECESSIVE],
        X1.variant_id: [MODE_X_LINKED],
    }


def test_a_ranked_compound_het_search_ranks_its_pairs_variants_only(world) -> None:
    items = _items_in_order(inheritance="compound_het")
    assert items == [
        ("gene", (B1.variant_id, B2.variant_id, B3.variant_id), (3, 2, 1)),
        ("gene", (A1.variant_id, A2.variant_id), (5, 4)),
    ]


def test_a_ranked_carrier_screen_ranks_the_couple_s_findings_only(world) -> None:
    # A gene is placed at its best-ranked variant, its variants listed in the order read.
    items = _items_in_order(expanded_carrier_screening=True)
    assert items == [
        ("gene", (B1.variant_id, B2.variant_id, B3.variant_id), (3, 2, 1)),
        ("gene", (C1.variant_id,), (4,)),
        ("gene", (X1.variant_id,), (5,)),
        ("gene", (A1.variant_id, A2.variant_id), (7, 6)),
    ]
    # E1, the mother's alone in its gene, is no finding, and is not ranked.
    assert E1.variant_id not in {variant_id for _kind, variant_ids, _ranks in items for variant_id in variant_ids}


def _without_a1(ranking: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for entry in ranking if entry["variant_id"] != A1.variant_id]


def _a1_listed_alone(ranking: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {**entry, "items": [f"variant:{A1.variant_id}"]} if entry["variant_id"] == A1.variant_id else entry
        for entry in ranking
    ]


@pytest.mark.parametrize("tamper", [_without_a1, _a1_listed_alone])
def test_a_cached_pairing_ranking_is_served_only_while_its_page_pairs_as_it_recorded(world, tamper) -> None:
    # The cache records the results each variant is listed in, not the pairs: a page served
    # from it works its pairs out again from the page's variants, and is served only when
    # each result comes out with the variants recorded. Otherwise the search is ranked again.
    first = _open(prioritize=True, inheritance="compound_het")
    [row] = world.cache.values()
    row["ranking"] = tamper(row["ranking"])
    again = _open(prioritize=True, inheritance="compound_het")
    assert again.ranking_cached is False
    assert _kept(again) == _kept(first)


def _page_counts(page) -> tuple[Any, ...]:
    return (
        page.total,
        page.total_is_estimated,
        page.variant_total,
        page.gene_total,
        page.ranking_truncated,
        page.candidates_capped,
    )


@pytest.mark.parametrize(
    "name", ["compound_het", "recessive", "expanded_carrier_screening", "all_compound_het_grouped"]
)
def test_a_cached_pairing_ranking_serves_each_page_as_computed_without_reading_the_candidates(
    world, name: str
) -> None:
    # Each page computed afresh, one result a page.
    filters, _listed = SEARCHES[name]
    first = _open(prioritize=True, page_size=1, **filters)
    computed = [first]
    for page in range(2, first.total + 1):
        world.cache.clear()
        computed.append(_open(prioritize=True, page=page, page_size=1, **filters))

    # The same pages served from the ranking the first page cached.
    world.cache.clear()
    _open(prioritize=True, page_size=1, **filters)
    world.fetch_limits.clear()
    served = [_open(prioritize=True, page=page, page_size=1, **filters) for page in range(1, first.total + 1)]

    assert all(page.ranking_cached for page in served)
    assert [_item(page) for page in served] == [_item(page) for page in computed]
    assert [_kept(page) for page in served] == [_kept(page) for page in computed]
    assert [_page_counts(page) for page in served] == [_page_counts(page) for page in computed]
    # Each page read its own variants, by id, never the window of candidates.
    assert world.fetch_limits and _PRIORITIZE_CANDIDATE_LIMIT + 1 not in world.fetch_limits


def test_the_ranked_csv_export_holds_what_the_unranked_export_holds(world) -> None:
    async def export(prioritize: bool):
        return await export_family_small_variants(
            None,  # type: ignore[arg-type]
            context=_trio(),
            prioritize=prioritize,
            inheritance="recessive",
        )

    unranked = asyncio.run(export(False))
    ranked = asyncio.run(export(True))
    assert sorted(str(v.id) for v in ranked.rows) == sorted(str(v.id) for v in unranked.rows)
    assert ranked.truncated is unranked.truncated is False
    assert all(v.priority is not None for v in ranked.rows)


def test_a_sub_panel_of_a_ranked_pairing_search_is_served_as_its_own_computation_ranks_it(world) -> None:
    # The ranking without a panel holds every variant the panel keeps, with the same pairs,
    # so it serves the panel, numbered within the panel.
    world.panels[PANEL_BC] = ["GENE_B", "GENE_C"]
    _open(prioritize=True, inheritance="recessive")
    served = _open(prioritize=True, inheritance="recessive", panel_id=PANEL_BC)
    assert served.ranking_cached is True

    kept_cache = dict(world.cache)
    world.cache.clear()
    fresh = _open(prioritize=True, inheritance="recessive", panel_id=PANEL_BC)
    world.cache.update(kept_cache)
    assert fresh.ranking_cached is False

    assert _kept(served) == _kept(fresh)
    assert _kept(served)["pairs"] == [_pair(B1, B2), _pair(B1, B3)]
    assert _kept(served)["variants"] == [C1.variant_id]

    def ranked(page):
        return [
            (str(v.id), v.priority.model_dump())
            for v in [*(v for group in page.variant_groups for v in group.variants), *page.variants]
        ]

    assert ranked(served) == ranked(fresh)
    # Numbered within the panel: B3, B2, B1 and C1; B1, in both pairs, is listed once in its gene.
    assert sorted(priority["rank"] for _id, priority in ranked(served)) == [1, 2, 3, 4]


def test_a_sub_panel_pairs_within_its_own_reach(world) -> None:
    # A panel reaching B1 and B2, not B3, keeps the pair B1 + B2 only, served from the
    # ranking without a panel or computed for itself, as the unranked search keeps it.
    world.panels[PANEL_B_PART] = ["GENE_B_PART"]
    _open(prioritize=True, inheritance="compound_het")
    served = _open(prioritize=True, inheritance="compound_het", panel_id=PANEL_B_PART)
    assert served.ranking_cached is True
    unranked = _open(prioritize=False, inheritance="compound_het", panel_id=PANEL_B_PART)
    assert _kept(served) == _kept(unranked)
    assert _kept(served)["pairs"] == [_pair(B1, B2)]
    [group] = served.variant_groups
    assert [(str(v.id), v.priority.rank) for v in group.variants] == [
        (B1.variant_id, 2),
        (B2.variant_id, 1),
    ]


# The candidate window: a search that pairs reads at most _PRIORITIZE_CANDIDATE_LIMIT
# candidates, the most the unranked search reads too.


def _fill_window(world: _World, *, beyond: int) -> None:
    """More candidates than the window holds: the trio's variants first, then fillers that
    pass every prefilter (the proband and the mother heterozygous), one gene each."""
    fillers = [
        _variant(f"v-fill{index:05d}", f"FILL{index:05d}", start=10_000 + index, proband="0/1", mother="0/1")
        for index in range(_PRIORITIZE_CANDIDATE_LIMIT + beyond)
    ]
    world.records = [*TRIO, *fillers]


def test_the_ranked_search_reads_the_largest_window_the_unranked_one_reads() -> None:
    assert _PRIORITIZE_CANDIDATE_LIMIT == _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS


@pytest.mark.parametrize(
    "filters",
    [
        {"inheritance": "compound_het"},
        {"inheritance": "recessive"},
        {"expanded_carrier_screening": True},
    ],
)
def test_a_ranked_pairing_search_past_its_window_says_so_and_counts_what_it_found(
    world, filters: dict[str, Any]
) -> None:
    _fill_window(world, beyond=50)
    ranked = _open(prioritize=True, **filters)
    assert world.fetch_limits[-1] == _PRIORITIZE_CANDIDATE_LIMIT + 1
    # A pair or a couple's gene beyond the window is missing: the candidates were capped,
    # as the unranked search says, and the ranking covers the window only.
    assert ranked.candidates_capped is True
    assert ranked.ranking_truncated is True
    assert ranked.candidate_limit == _PRIORITIZE_CANDIDATE_LIMIT
    assert ranked.total_is_estimated is True
    # The count is what the search found within the window, a lower bound, never the SQL
    # count of the candidates before pairing.
    assert world.counts == 0
    assert ranked.total == len(ranked.variants) + len(ranked.variant_groups)
    unranked = _open(prioritize=False, page_size=200, **filters)
    assert unranked.candidates_capped is True
    assert _kept(ranked) == _kept(unranked)


def test_a_ranked_pairing_search_past_its_window_is_exported_as_truncated(world) -> None:
    _fill_window(world, beyond=50)
    export = asyncio.run(
        export_family_small_variants(
            None,  # type: ignore[arg-type]
            context=_trio(),
            prioritize=True,
            inheritance="compound_het",
        )
    )
    assert export.truncated is True
    assert export.truncated_reason == "candidate-limit"


def test_a_ranked_search_without_pairing_past_its_window_still_counts_every_match(world) -> None:
    # A guard: a search that keeps each variant for its own record still reports the SQL
    # count of its matches, and only its ranking as truncated.
    _fill_window(world, beyond=50)
    ranked = _open(prioritize=True)
    assert ranked.ranking_truncated is True
    assert ranked.candidates_capped is False
    assert world.counts == 1
    assert ranked.total == len(world.records)


# The pairs of a small variant and an SV of the family (``small_variant_sv_pairs``).


def _paternal(sv_type: str, start: int, end: int, *, not_counted: str | None = None) -> SecondHitSv:
    calls = (sv_call("PROBAND"), not_found("MOTHER"), sv_call("FATHER"))
    return SecondHitSv(
        record=indexed_sv(sv_type, start, end, *calls).record,
        overlap=in_gene(2),
        copy_change="loss" if sv_type == "DEL" else None,
        population_af=None,
        damages_gene=True,
        not_counted=not_counted,
    )


# Called homozygous inside a deletion of the father's: on the only copy left.
F1 = _variant("v-f1", "GENE_F", start=6_000, proband="1/1", mother="0/1")
# Heterozygous inside another: the two calls contradict each other.
G1 = _variant("v-g1", "GENE_G", start=7_000, proband="0/1", mother="0/1")


@pytest.fixture
def with_svs(world) -> _World:
    """The trio with SVs of the father's: one that pairs with a small variant of the mother's in a gene
    without any other pair (GENE_E), one in a gene with a pair of small variants (GENE_A), one over F1 and
    one over G1; and in D1's gene one that does not count."""
    world.records = [*TRIO, F1, G1]
    world.svs = {
        "GENE_A": [_paternal("INS", 1_050, 1_050)],
        "GENE_D": [_paternal("DEL", 4_500, 4_900, not_counted="too common")],
        "GENE_E": [_paternal("DEL", 5_500, 5_900)],
        "GENE_F": [_paternal("DEL", 5_950, 6_500)],
        "GENE_G": [_paternal("DEL", 6_900, 7_500)],
    }
    return world


SV_PAIRS = [
    ("GENE_A", "INS", A1.variant_id, "trans", "segregation"),
    ("GENE_E", "DEL", E1.variant_id, "trans", "segregation"),
    ("GENE_F", "DEL", F1.variant_id, "trans", "only_copy"),
]
_SMALL_PAIRS = [_pair(A1, A2), _pair(B1, B2), _pair(B1, B3)]


@pytest.mark.parametrize(
    ("mode", "singles", "total"),
    [
        ("compound_het", [], 4),
        # F1 is in its gene, and not a second time as a homozygous variant.
        ("recessive", [C1, X1], 6),
        ("all_compound_het_grouped", [C1, D1, G1, X1], 8),
    ],
)
def test_the_pairs_with_an_sv_are_listed_ranked_paged_and_exported_alike(
    with_svs, mode: str, singles: list[SmallVariantRecord], total: int
) -> None:
    listed = _open(prioritize=False, inheritance=mode)
    kept = _kept(listed)
    assert kept["sv_pairs"] == SV_PAIRS
    assert kept["pairs"] == _SMALL_PAIRS
    assert kept["variants"] == [record.variant_id for record in singles]
    assert (listed.total, listed.gene_total) == (total, total)
    variants = [A1, A2, B1, B2, B3, E1, F1, *singles]
    assert listed.variant_total == len(variants)

    assert _kept(_open(prioritize=True, inheritance=mode)) == kept
    again = _open(prioritize=True, inheritance=mode)
    assert again.ranking_cached is True and _kept(again) == kept

    # One result a page: each result once, over as many pages as the total says.
    for prioritize in (False, True):
        pages = [
            _open(prioritize=prioritize, inheritance=mode, page=page, page_size=1) for page in range(1, total + 2)
        ]
        assert [len(page.variants) + len(page.variant_groups) for page in pages] == [1] * total + [0]
        assert sorted(pair for page in pages for pair in _kept(page)["sv_pairs"]) == SV_PAIRS
        assert sorted(pair for page in pages for pair in _kept(page)["pairs"]) == _SMALL_PAIRS

        export = asyncio.run(
            export_family_small_variants(None, context=_trio(), prioritize=prioritize, inheritance=mode)  # type: ignore[arg-type]
        )
        assert sorted(str(row.id) for row in export.rows) == sorted(record.variant_id for record in variants)
        assert (export.truncated, export.svs_not_read) == (False, False)


def test_a_search_reads_the_familys_svs_once(with_svs) -> None:
    for search in (
        {"prioritize": False, "inheritance": "recessive"},
        {"prioritize": True},
        {"prioritize": True, "inheritance": "compound_het"},  # computed
        {"prioritize": True, "inheritance": "compound_het"},  # from the cache
    ):
        with_svs.sv_reads.clear()
        _open(**search)
        assert with_svs.sv_reads == [None], search


def test_a_variant_paired_with_an_sv_ranks_as_a_compound_het_one(with_svs) -> None:
    ranked = _open(prioritize=True)
    priority = {str(v.id): v.priority for v in ranked.variants}
    assert priority[E1.variant_id].segregation_modes == [MODE_COMPOUND_HET]
    assert priority[E1.variant_id].segregation_weight == priority[A1.variant_id].segregation_weight
    # An SV that does not count, or that the small variant's own call contradicts, changes nothing.
    with_svs.svs = {}
    unpaired = {str(v.id): v.priority for v in _open(prioritize=True).variants}
    assert unpaired[E1.variant_id].segregation_weight < priority[E1.variant_id].segregation_weight
    for record in (D1, G1):
        assert unpaired[record.variant_id].segregation_weight == priority[record.variant_id].segregation_weight


def test_a_ranking_is_made_again_when_another_sv_counts(with_svs) -> None:
    # A review of an SV, another family with it or a new callset moves no version of the small variants.
    _open(prioritize=True)
    assert _open(prioritize=True).ranking_cached is True
    with_svs.svs["GENE_E"] = [_paternal("DEL", 5_500, 5_900, not_counted="too common")]
    changed = _open(prioritize=True)
    assert changed.ranking_cached is False
    [e1] = [v for v in changed.variants if str(v.id) == E1.variant_id]
    assert MODE_COMPOUND_HET not in e1.priority.segregation_modes
    # An SV that counts nowhere leaves the ranking in use.
    with_svs.svs["GENE_X"] = [_paternal("DEL", 8_000, 9_000, not_counted="too common")]
    assert _open(prioritize=True).ranking_cached is True


@pytest.mark.parametrize("prioritize", [False, True])
def test_svs_that_cannot_be_read_leave_a_page_that_says_so(with_svs, prioritize: bool) -> None:
    found, with_svs.svs = with_svs.svs, None
    page = _open(prioritize=prioritize, inheritance="compound_het")
    assert page.sv_second_hit_unavailable is True
    assert (_kept(page)["pairs"], _kept(page)["sv_pairs"]) == (_SMALL_PAIRS, [])
    # So does one without a result.
    with_svs.records = [E1]
    assert _open(prioritize=prioritize, inheritance="compound_het").sv_second_hit_unavailable is True
    with_svs.records = [*TRIO, F1, G1]
    with_svs.svs = found
    # What was ranked without them is never served once they are read.
    read = _open(prioritize=prioritize, inheritance="compound_het")
    assert (read.sv_second_hit_unavailable, _kept(read)["sv_pairs"]) == (False, SV_PAIRS)


@pytest.mark.parametrize(
    ("mode", "reason"),
    [
        ("compound_heterozygous", "svs-not-read"),
        ("recessive", "svs-not-read"),
        # The grouped view and the search without a mode keep each variant, paired or not.
        ("all_compound_het_grouped", None),
        (None, None),
    ],
)
def test_an_export_that_lacks_the_pairs_with_an_sv_is_named_incomplete(with_svs, mode, reason) -> None:
    with_svs.svs = None
    export = asyncio.run(
        export_family_small_variants(None, context=_trio(), prioritize=True, inheritance=mode)  # type: ignore[arg-type]
    )
    assert (export.truncated_reason, export.svs_not_read) == (reason, True)
