"""The transcript the annotation filters held on, named beside the primary one.

A small variant's fields describe its primary transcript (MANE Select, else canonical, else
the most severe impact), while the annotation filters must all hold on one transcript of it,
in SQL and in Python alike. So SIFT *deleterious* keeps a variant whose primary transcript
SIFT calls tolerated and a second one deleterious, and its card and its CSV row read
*tolerated*. The variant names the transcript the filters held on (``filter_transcript``)
whenever its primary one does not meet them, with that transcript's values. Its own fields
stay the primary transcript's, so the ranking, the ACMG suggestions, the report and the
signed record read the primary transcript.

Which transcripts the filters hold on the SQL decides, on the stored rows the search reads
(``_filter_transcript_matches``, by each row's ``annotationHash``); the real-ClickHouse filter
spec holds it to the rule for each annotation filter. These tests give its answer
explicitly. Covers the rule (``_small_variant_out``): when a transcript is named, which one,
with what;
that every page of the family search names it, whichever path builds the page (ClickHouse's
own page, the candidate read and an inheritance mode's pairs, the track, the ranked search
computed, served from its cache and served from a broader panel's ranking) and the export;
and that the ranking still reads the primary transcript.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.services.clickhouse_family_variants import (
    export_family_small_variants,
    get_family_small_variants_page,
)
from backend.app.services.clickhouse_family_annotations import _annotation_set_identity
from backend.app.services.clickhouse_family_ranking import _serve_subpanel_from_superset
from backend.app.services.variant_record_builders import _small_variant_out
from backend.app.services.clickhouse_variant_rows import _annotation_payload_hash
from backend.app.services.clickhouse_variant_records import (
    PanelFilterConstraints,
    SmallVariantCall,
    SmallVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.tests._segregation_flags import flag, members_of
from backend.tests._gene_penetrance_fakes import no_penetrance_list
from backend.tests._gene_total_fakes import gene_total_from
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.tests._second_hit_fakes import NO_SVS, no_second_hit_svs



def _filters(**values: Any) -> SmallVariantQueryFilters:
    return SmallVariantQueryFilters(page=1, page_size=50, **values)


def _transcript(transcript_id: str, **values: Any) -> dict[str, Any]:
    """One VEP transcript of gene SYN51 as the import stores it: a missense variant."""
    return {
        "gene": "SYN51",
        "gene_id": "ENSG_SYN51",
        "transcript_id": transcript_id,
        "feature_type": "Transcript",
        "impact": "MODERATE",
        "effect": "missense_variant",
        "hgvsc": f"{transcript_id}:c.100C>T",
        "hgvsp": f"{transcript_id.replace('ENST', 'ENSP')}:p.Arg34Trp",
        **values,
    }


# The ready case of test_e2e_in_silico_prediction_filters.py (variant 20-62900601): SIFT and
# PolyPhen call the canonical transcript tolerated and benign, a second one deleterious and
# probably damaging.
PRIMARY = _transcript("ENST_SYN51_1", canonical=True, sift="tolerated(0.2)", polyphen="benign(0.1)")
SECOND = _transcript("ENST_SYN51_2", sift="deleterious(0.02)", polyphen="probably_damaging(0.95)")


def _call(sample: str, gt: str) -> SmallVariantCall:
    return SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=[], ps=None)


def _record(
    variant_id: str,
    annotations: list[dict[str, Any]],
    *,
    start: int = 100,
    calls: list[SmallVariantCall] | None = None,
) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=start,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=start,
        ref="C",
        alt="T",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=sorted({str(a["gene"]) for a in annotations if a.get("gene")}),
        annotations=annotations,
        calls=calls or [_call("PROBAND", "1/1")],
        annotation_version="current",
        annotation_set_hash=7,
    )


def _hashes(*annotations: dict[str, Any]) -> frozenset[int]:
    """The stored hashes of ``annotations`` (``annotationHash``), as the SQL names them."""
    return frozenset(_annotation_payload_hash(annotation) for annotation in annotations)


def _named(record: SmallVariantRecord, matched: list[dict[str, Any]] | None) -> str | None:
    """The transcript the variant names as the one its filters held on, the SQL having found
    them to hold on the ``matched`` transcripts (None: the search asks nothing of one)."""
    variant = _small_variant_out(
        record, assembly_name="GRCh38", filter_annotation_hashes=None if matched is None else _hashes(*matched)
    )
    return variant.filter_transcript.transcript_id if variant.filter_transcript else None


# --------------------------------------------------------------------------- #
# The rule
# --------------------------------------------------------------------------- #


def test_a_variant_kept_on_its_second_transcript_names_it_beside_the_primary() -> None:
    variant = _small_variant_out(
        _record("v", [PRIMARY, SECOND]), assembly_name="GRCh38", filter_annotation_hashes=_hashes(SECOND)
    )

    # The card's own values stay the primary transcript's...
    assert (variant.transcript_id, variant.sift, variant.polyphen) == (
        "ENST_SYN51_1",
        "tolerated(0.2)",
        "benign(0.1)",
    )
    # ...and the transcript the filter held on is named beside them, with its predictions.
    assert variant.filter_transcript is not None
    assert variant.filter_transcript.model_dump() == {
        "gene": "SYN51",
        "transcript_id": "ENST_SYN51_2",
        "alt_allele": None,
        "impact": "MODERATE",
        "effect": "missense_variant",
        "hgvsc": "ENST_SYN51_2:c.100C>T",
        "hgvsp": "ENSP_SYN51_2:p.Arg34Trp",
        "lof": None,
        "cadd_phred": None,
        "revel": None,
        "spliceai_max": None,
        "sift": "deleterious(0.02)",
        "polyphen": "probably_damaging(0.95)",
    }


def test_no_transcript_is_named_when_the_search_asks_nothing_of_one() -> None:
    assert _named(_record("v", [PRIMARY, SECOND]), None) is None


@pytest.mark.parametrize("matched", [[PRIMARY], [PRIMARY, SECOND]], ids=["the primary", "both"])
def test_no_transcript_is_named_when_the_primary_meets_the_filters(matched: list[dict[str, Any]]) -> None:
    assert _named(_record("v", [PRIMARY, SECOND]), matched) is None


def test_a_variant_without_annotations_names_no_transcript() -> None:
    # Stored with one empty annotation row, which a frequency ceiling keeps.
    assert _named(_record("v", []), [{}]) is None
    assert _named(_record("v", []), []) is None


def test_no_transcript_the_sql_did_not_name_is_named() -> None:
    # None of the variant's transcripts is among those the SQL found the filters to hold on
    # (their stored values read apart from those read back): no transcript, never a wrong one.
    assert _named(_record("v", [PRIMARY, SECOND]), []) is None
    assert _named(_record("v", [PRIMARY, SECOND]), [_transcript("ENST_SYN51_9")]) is None


@pytest.mark.parametrize(
    ("annotations", "matched", "expected"),
    [
        # MANE Select first: the RefSeq MANE transcript of a merged VEP run before a more
        # severe RefSeq one, when only RefSeq transcripts are asked for.
        (
            [
                _transcript("ENST_SYN51_1", mane_select=True, canonical=True),
                _transcript("NM_000002.1", impact="HIGH", effect="stop_gained"),
                _transcript("NM_000001.1", mane_select=True),
            ],
            [1, 2],
            "NM_000001.1",
        ),
        # Then canonical, before a more severe transcript.
        (
            [
                _transcript("ENST_SYN51_1", mane_select=True, impact="LOW", effect="synonymous_variant"),
                _transcript("ENST_SYN51_3", impact="HIGH", effect="stop_gained"),
                _transcript("ENST_SYN51_2", canonical=True),
            ],
            [1, 2],
            "ENST_SYN51_2",
        ),
        # Then the most severe.
        (
            [
                _transcript("ENST_SYN51_1", mane_select=True, impact="LOW", effect="synonymous_variant"),
                _transcript("ENST_SYN51_2"),
                _transcript("ENST_SYN51_3", impact="HIGH", effect="stop_gained"),
            ],
            [1, 2],
            "ENST_SYN51_3",
        ),
        # Of equals, the first stored, as the primary transcript is picked.
        (
            [
                _transcript("ENST_SYN51_1", mane_select=True, impact="LOW", effect="synonymous_variant"),
                _transcript("ENST_SYN51_2"),
                _transcript("ENST_SYN51_3"),
            ],
            [1, 2],
            "ENST_SYN51_2",
        ),
    ],
    ids=["MANE Select first", "then canonical", "then the most severe", "then the first stored"],
)
def test_the_named_transcript_is_picked_as_the_primary_is(
    annotations: list[dict[str, Any]], matched: list[int], expected: str
) -> None:
    assert _named(_record("v", annotations), [annotations[index] for index in matched]) == expected


def test_the_named_transcript_carries_its_values_as_the_variant_reads_its_own() -> None:
    # Every value as _small_variant_out reads the primary transcript's: the SpliceAI maximum
    # of the four delta scores, another gene's symbol.
    other = {
        "gene": "SYN51AS",
        "transcript_id": "ENST_SYN51AS_1",
        "impact": "HIGH",
        "effect": "splice_donor_variant",
        "hgvsc": "ENST_SYN51AS_1:c.50+1G>A",
        "lof": "HC",
        "cadd_phred": "31.5",
        "revel": "0.66",
        "spliceai_ds_dl": 0.91,
        "spliceai_ds_ag": 0.12,
        "sift": "deleterious_low_confidence(0.01)",
        "polyphen": "possibly_damaging(0.7)",
    }
    variant = _small_variant_out(
        _record("v", [PRIMARY, other]), assembly_name="GRCh38", filter_annotation_hashes=_hashes(other)
    )
    alone = _small_variant_out(_record("v", [other]), assembly_name="GRCh38", filter_annotation_hashes=None)

    assert variant.filter_transcript is not None
    named = variant.filter_transcript.model_dump()
    assert named == {field: getattr(alone, field) for field in named}
    assert named["spliceai_max"] == pytest.approx(0.91)
    assert (named["gene"], named["transcript_id"], named["effect"]) == (
        "SYN51AS",
        "ENST_SYN51AS_1",
        "splice_donor_variant",
    )
    # The card's own fields stay the primary transcript's.
    assert (variant.gene, variant.transcript_id, variant.lof) == ("SYN51", "ENST_SYN51_1", None)


# --------------------------------------------------------------------------- #
# Every page of the family search, and the export
# --------------------------------------------------------------------------- #


def _family_context() -> FamilyMetadataContext:
    rows = [
        ("PROBAND", "proband", True, "male"),
        ("MOM", "mother", False, "female"),
        ("DAD", "father", False, "male"),
    ]
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="CL51",
        project_ids=["project-uuid"],
        sample_rows=[
            {
                "sample_id": sample,
                "role": role,
                "affected": affected,
                "clinical_status": "affected" if affected else "unaffected",
                "carrier_status": "unknown",
                "sex": sex,
            }
            for sample, role, affected, sex in rows
        ],
        sample_uuid_to_name={f"uuid-{sample}": sample for sample, *_ in rows},
        sample_name_to_uuid={sample: f"uuid-{sample}" for sample, *_ in rows},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


# Two heterozygous variants of SYN51 the proband inherited one from each parent (a
# compound-het pair in trans), and one he is homozygous for, each the ready case: kept by
# SIFT deleterious on its second transcript alone.
RECORDS = [
    _record(
        "1-100-C-T",
        [PRIMARY, SECOND],
        start=100,
        calls=[_call("PROBAND", "0/1"), _call("MOM", "0/1"), _call("DAD", "0/0")],
    ),
    _record(
        "1-200-C-T",
        [PRIMARY, SECOND],
        start=200,
        calls=[_call("PROBAND", "0/1"), _call("MOM", "0/0"), _call("DAD", "0/1")],
    ),
    _record(
        "1-300-C-T",
        [PRIMARY, SECOND],
        start=300,
        calls=[_call("PROBAND", "1/1"), _call("MOM", "0/1"), _call("DAD", "0/1")],
    ),
]


async def _sift_matches(_context, filters, records):
    """The SQL's answer (``_filter_transcript_matches``) for the one annotation filter these
    tests set: SIFT *deleterious* holds on each variant's second transcript. The SQL itself is
    held to the rule on real ClickHouse (the filter spec)."""
    if filters is None or not filters.sift:
        return None
    return {
        _annotation_set_identity(record): frozenset(
            _annotation_payload_hash(annotation)
            for annotation in record.annotations
            if "deleterious" in str(annotation.get("sift", ""))
        )
        for record in records
    }


@pytest.fixture
def family_search(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The family search over RECORDS, its storage and the ranking cache in memory."""
    cache: dict[str, dict[str, Any]] = {}

    async def fetch(_context, _filters, *, include_variant_ids=None, segregation_flags=False, **_kwargs):
        wanted = None if include_variant_ids is None else {str(variant_id) for variant_id in include_variant_ids}
        rows = [record for record in RECORDS if wanted is None or record.variant_id in wanted]
        # With the modes each fits, as the SQL gives them when asked.
        return flag(rows, **members_of(_context)) if segregation_flags else rows

    async def count(*_args, **_kwargs):
        return len(RECORDS), False

    async def nothing(*_args, **_kwargs):
        return None

    async def no_metrics(*_args, **_kwargs):
        return {}

    async def no_hpo(*_args, **_kwargs):
        return [], {}

    async def version(*_args, **_kwargs):
        return "1:1"

    async def hashes(*_args, filters, **_kwargs):
        # One cache row per search: the filters that differ here are the inheritance mode
        # and SIFT.
        key = f"{filters.inheritance}-{filters.sift}"
        return f"inputs-{key}", f"base-{key}"

    async def get_cached(_session, *, family_uuid, inputs_hash):
        return cache.get(inputs_hash)

    async def store(_session, *, inputs_hash, total, ranking, **_kwargs):
        cache[inputs_hash] = {
            "total": total,
            "total_is_estimated": False,
            "ranking_truncated": False,
            "ranking": ranking,
            "computed_at": None,
        }

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary", nothing)
    patch_family_variant_name(monkeypatch, "_filter_transcript_matches", _sift_matches)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", fetch)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_gene_total", gene_total_from(fetch))
    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded", count)
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", nothing)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", no_metrics)
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", no_hpo)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", version)
    patch_family_variant_name(monkeypatch, "read_second_hit_svs", no_second_hit_svs)
    patch_family_variant_name(monkeypatch, "compute_ranking_hashes", hashes)
    patch_family_variant_name(monkeypatch, "canonical_filters", lambda *_a, **_k: {})
    patch_family_variant_name(monkeypatch, "get_cached_ranking", get_cached)
    patch_family_variant_name(monkeypatch, "store_ranking", store)
    return cache


@pytest.mark.asyncio
async def test_the_transcript_rows_are_read_at_the_variants_positions(monkeypatch: pytest.MonkeyPatch) -> None:
    # The transcript rows are sorted by position before the key: the query names the positions
    # of the page's variants, each once, beside their keys, so the sort key narrows the read.
    from backend.app.services.clickhouse_family_annotations import _filter_transcript_matches

    queries: list[tuple[str, dict[str, Any]]] = []

    async def execute(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        queries.append((query, params))
        return [(100, "current", 7, [1, 2]), (300, "current", 7, [3])]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", execute)
    records = [
        _record("1-100-C-T", [PRIMARY, SECOND], start=100),
        _record("1-200-C-T", [PRIMARY], start=200),
        _record("1-100-C-T", [PRIMARY, SECOND], start=100),
    ]

    matches = await _filter_transcript_matches(_family_context(), _filters(sift="deleterious"), records)

    [(query, params)] = queries
    assert "a.key IN %(set_keys)s" in query and "a.pos IN %(set_positions)s" in query
    assert params["set_positions"] == (100, 200)
    assert params["set_keys"] == (100, 200)
    # A row of a set the page does not hold is looked past.
    assert matches == {(100, "current", 7): frozenset({1, 2})}


def _page_variants(page) -> list:
    variants = list(page.variants)
    for group in page.variant_groups:
        variants.extend(group.variants)
    return variants


# Each view of the family page, as its query string asks for it, and the path that builds it.
VIEWS: dict[str, dict[str, Any]] = {
    "unranked (ClickHouse's page)": {},
    "compound het (the candidate read, pairs)": {"inheritance": "compound_het"},
    "recessive (pairs and homozygotes)": {"inheritance": "recessive"},
    "homozygous recessive": {"inheritance": "recessive_homozygous"},
    "track": {"track_mode": True, "track_result_limit": 1000},
    "track, sampled from the candidates": {"track_mode": True},
    "ranked": {"prioritize": True},
    "ranked compound het": {"prioritize": True, "inheritance": "compound_het"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("view", list(VIEWS))
async def test_every_view_of_the_family_page_names_the_transcript(family_search, view: str) -> None:
    async def open_page(**filters: Any):
        return await get_family_small_variants_page(
            None,  # type: ignore[arg-type]
            context=_family_context(),
            page=1,
            page_size=50,
            **VIEWS[view],
            **filters,
        )

    page = await open_page(sift="deleterious")
    variants = _page_variants(page)
    assert variants, "the view lists the variants"
    assert {variant.filter_transcript.transcript_id for variant in variants if variant.filter_transcript} == {
        "ENST_SYN51_2"
    }
    assert all(variant.filter_transcript is not None for variant in variants)
    assert {variant.sift for variant in variants} == {"tolerated(0.2)"}

    if VIEWS[view].get("prioritize"):
        # Opened again, the ranked page is served from the ranking cache: the variants are
        # fetched by id and still name the transcript.
        again = await open_page(sift="deleterious")
        assert again.ranking_cached
        assert [v.filter_transcript for v in _page_variants(again)] == [
            v.filter_transcript for v in variants
        ]

    # Without the filter no transcript is named.
    assert all(variant.filter_transcript is None for variant in _page_variants(await open_page()))


@pytest.mark.asyncio
async def test_the_ranking_reads_the_primary_transcript_whatever_the_filters(family_search) -> None:
    # The score of a variant comes from its primary transcript: the SIFT filter that keeps
    # it on its second transcript changes neither its score nor its rank.
    async def ranked(**filters: Any) -> dict[str, Any]:
        page = await get_family_small_variants_page(
            None,  # type: ignore[arg-type]
            context=_family_context(),
            page=1,
            page_size=50,
            prioritize=True,
            **filters,
        )
        return {str(v.id): v.priority.model_dump() for v in _page_variants(page)}

    unfiltered = await ranked()
    family_search.clear()
    assert await ranked(sift="deleterious") == unfiltered


@pytest.mark.asyncio
async def test_a_panel_served_from_a_broader_ranking_names_the_transcript(monkeypatch) -> None:
    record = RECORDS[2]
    priority = {
        "combined_score": 0.5,
        "variant_score": 0.5,
        "pathogenicity_score": 0.5,
        "frequency_score": 1.0,
        "segregation_weight": 1.0,
        "segregation_modes": ["homozygous_recessive"],
    }

    async def supersets(_session, *, family_uuid, base_hash):
        # A ranking cached without a panel serves any panel it holds every variant of. The
        # candidates come without their rankings: the one that passes is read.
        return [{"inputs_hash": "superset", "panel_id": None, "computed_at": None}]

    async def cached(_session, *, family_uuid, inputs_hash):
        assert inputs_hash == "superset"
        return {"ranking": [{"variant_id": record.variant_id, "priority": priority}], "computed_at": None}

    async def nothing(*_args, **_kwargs):
        return None

    patch_family_variant_name(monkeypatch, "find_superset_candidates", supersets)
    patch_family_variant_name(monkeypatch, "get_cached_ranking", cached)
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", nothing)
    patch_family_variant_name(monkeypatch, "_filter_transcript_matches", _sift_matches)

    page = await _serve_subpanel_from_superset(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=_filters(sift="deleterious"),
        base_hash="base",
        panel_constraints=PanelFilterConstraints(genes=("SYN51",)),
        records=[record],
        segregation_modes={record.variant_id: ["homozygous_recessive"]},
        items=[("variant", record)],
        pairing=False,
        page=1,
        page_size=50,
        rank_by="combined_score",
        small_variant_summary=None,
        second_hits=NO_SVS,
    )

    assert page is not None and page.ranking_cached
    [variant] = page.variants
    assert variant.filter_transcript is not None
    assert (variant.sift, variant.filter_transcript.sift) == ("tolerated(0.2)", "deleterious(0.02)")


@pytest.mark.asyncio
@pytest.mark.parametrize("prioritize", [False, True], ids=["unranked", "ranked"])
async def test_the_export_names_the_transcript(family_search, prioritize: bool) -> None:
    export = await export_family_small_variants(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        prioritize=prioritize,
        sift="deleterious",
    )
    assert len(export.rows) == len(RECORDS)
    assert {
        (row.sift, row.filter_transcript.transcript_id, row.filter_transcript.sift)
        for row in export.rows
        if row.filter_transcript
    } == {("tolerated(0.2)", "ENST_SYN51_2", "deleterious(0.02)")}
    assert all(row.filter_transcript is not None for row in export.rows)



# --------------------------------------------------------------------------- #
# A multi-allelic record: each transcript names the ALT its annotation is of
# --------------------------------------------------------------------------- #


def test_a_multi_allelic_record_serves_the_alt_each_transcript_is_of() -> None:
    # One transcript annotated once per ALT: the primary is one allele's, and the other
    # allele's entry of the same transcript is listed, not folded into it.
    stop = _transcript("ENST_SYN51_1", canonical=True, alt_allele="G", effect="stop_gained", impact="HIGH")
    missense = _transcript("ENST_SYN51_1", canonical=True, alt_allele="T", hgvsc="ENST_SYN51_1:c.100C>G")
    record = _record("1-100-C-G,T", [missense, stop])
    record.alt = "G,T"
    variant = _small_variant_out(record, assembly_name="GRCh38", filter_annotation_hashes=None)
    assert (variant.alt_allele, variant.effect) == ("G", "stop_gained")
    assert [(t.transcript_id, t.alt_allele, t.effect) for t in variant.transcripts] == [
        ("ENST_SYN51_1", "T", "missense_variant")
    ]
    # Not an extra annotation: a field of its own.
    assert "alt_allele" not in variant.annotation_extra
    # A record with one ALT names none.
    assert _small_variant_out(_record("1-100-C-T", [PRIMARY]), assembly_name="GRCh38", filter_annotation_hashes=None).alt_allele is None


def test_the_new_annotation_fields_are_served_as_fields_of_their_own() -> None:
    # VEP's NMD prediction and SpliceAI's positions: served, and not repeated in
    # annotation_extra.
    annotated = _transcript("ENST_SYN51_1", canonical=True, nmd="NMD_escaping_variant", spliceai_ds_dg=0.82, spliceai_dp_dg=-14)
    variant = _small_variant_out(_record("1-100-C-T", [annotated]), assembly_name="GRCh38", filter_annotation_hashes=None)
    assert (variant.nmd, variant.spliceai_dp_dg) == ("NMD_escaping_variant", -14)
    for key in ("nmd", "spliceai_dp_dg"):
        assert key not in variant.annotation_extra


def test_the_annotations_clinvar_is_neither_served_nor_kept_as_an_extra_annotation() -> None:
    # A small variant's ClinVar is CoGA's release's, served with the page
    # (clinvar_coga.attach_clinvar_coga): the annotation's (a ClinVar file's, or VEP's cache's)
    # is not read into the variant's ClinVar fields, nor shown among its extra annotations.
    clinvar = {
        "clinvar": "Pathogenic",
        "clinvar_review_status": "criteria provided, multiple submitters, no conflicts",
        "clinvar_conditions": "Condition_A&not_provided",
        "clinvar_variation_id": "12345",
        "clinvar_allele_id": "67890",
        "clinvar_vep_cache": "pathogenic",
        "clinvar_from_vep_cache": True,
    }
    annotated = _transcript("ENST_SYN51_1", canonical=True, **clinvar)
    variant = _small_variant_out(_record("1-100-C-T", [annotated]), assembly_name="GRCh38", filter_annotation_hashes=None)
    assert (
        variant.clinvar,
        variant.clinvar_review_status,
        variant.clinvar_stars,
        variant.clinvar_conditions,
        variant.clinvar_variation_id,
        variant.clinvar_coga,
    ) == (None, None, None, [], None, [])
    assert not set(clinvar) & set(variant.annotation_extra)
    assert not hasattr(variant, "clinvar_from_vep_cache")


def test_vep_hgvsg_is_served_from_the_primary_transcripts_annotation() -> None:
    # The genomic HGVS VEP wrote for the primary transcript's allele: a field of its own, not an
    # extra annotation; None where the annotation has none.
    annotated = _transcript("ENST_SYN51_1", canonical=True, hgvsg="NC_000001.11:g.100C>T")
    variant = _small_variant_out(_record("1-100-C-T", [annotated]), assembly_name="GRCh38", filter_annotation_hashes=None)
    assert variant.hgvsg == "NC_000001.11:g.100C>T"
    assert "hgvsg" not in variant.annotation_extra
    assert _small_variant_out(_record("1-100-C-T", [PRIMARY]), assembly_name="GRCh38", filter_annotation_hashes=None).hgvsg is None
