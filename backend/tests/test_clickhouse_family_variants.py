from __future__ import annotations

import dataclasses
import logging
import types
from datetime import date

import pytest
from clickhouse_connect.driver.binding import bind_query
from clickhouse_connect.driver.exceptions import DatabaseError
from fastapi import HTTPException

from backend.app.services.clickhouse_family_variants import (
    export_family_small_variants,
    export_family_structural_variants,
    get_family_small_variants_page,
    get_family_structural_variants_page,
)
from backend.app.services.clickhouse_family_shared import _execute_clickhouse
from backend.app.services.clickhouse_family_small_reads import _fetch_small_variant_rows
from backend.app.services.clickhouse_family_small_prioritized import (
    _prioritized_small_variants_page,
)
from backend.app.services.clickhouse_family_sv_search import _prioritized_structural_variants_page
from backend.app.services.clickhouse_family_genotypes import (
    family_members_without_calls,
    fetch_genotype_site_sample,
)
from backend.app.services.clickhouse_variant_queries import _inheritance_result_items
from backend.app.services.small_variant_annotation_filters import _small_annotation_filter_condition
from backend.app.services.small_variant_inheritance_pairs import (
    _compound_het_pairs,
    _normalize_small_variant_inheritance,
)
from backend.app.services.small_variant_locus_filters import _small_variant_where_clauses
from backend.app.services.variant_query_common import (
    _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS,
    _chromosome_options,
)
from backend.app.services.variant_record_builders import _small_variant_out
from backend.app.services.clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantCall,
    StructuralVariantRecord,
    _status_filter_terms,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import (
    SmallVariantQueryFilters,
    StructuralVariantQueryFilters,
    parse_genotype_filter,
)
from backend.app.schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    GeneDosageSensitivityOut,
    SmallVariantSummaryOut,
    SvGeneOverlapBase,
    VariantPage,
    VariantPriorityOut,
)
from backend.app.services import sv_gene_ranking
from backend.app.services.sv_gene_location import SvGeneLocation
import backend.app.services.clickhouse_family_variants as _cfv
from backend.app.services.genotypes import genotype_vocabulary
from backend.app.services.clickhouse_variant_rows import _annotation_columns
from backend.tests._second_hit_fakes import NO_SVS, no_second_hit_svs
from backend.tests._segregation_flags import flag, members_of, one_sample_people
from backend.tests._gene_penetrance_fakes import no_penetrance_list
from backend.tests._gene_total_fakes import gene_total_from
from backend.tests._sv_fakes import count_embryos_of, no_clinical_cnv_knowledgebase, place_svs_in_genes
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_ranking
from backend.app.services import small_variant_called_samples
from backend.app.services import variant_query_common
from backend.app.services import small_variant_gene_keys


@pytest.fixture(autouse=True)
def _a_steady_small_variant_data_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """The family's small-variant data version, read before and after each search:
    steady, as no write lands during these searches. A test that keys a ranking on it sets
    its own."""

    async def steady(_context: object) -> str:
        return "1:1"

    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", steady)


@pytest.fixture(autouse=True)
def _a_family_without_svs(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_family_variant_name(monkeypatch, "read_second_hit_svs", no_second_hit_svs)


@pytest.fixture(autouse=True)
def _stub_small_variant_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_fetch_small_variant_summary(_context):
        return None

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary",
        fake_fetch_small_variant_summary,
    )


@pytest.fixture(autouse=True)
def _no_other_review_classifies_a_variant(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(_session, *, context, variant_ids):
        return {}

    patch_family_variant_name(monkeypatch, "earlier_small_variant_classifications", none)
    patch_family_variant_name(monkeypatch, "earlier_structural_variant_classifications", none)


def _inheritance_filter_records(
    records,
    *,
    inheritance,
    people,
    sample_rows=None,
):
    """Adapt the production inheritance selector (_inheritance_result_items, which
    returns kind-tagged items / compound-het pairs) to a flat, original-order
    record list, so these tests exercise the live code path. The matched-id union
    is faithful: each compound-het pair contributes its {left, right} ids."""
    if not inheritance:
        return list(records)
    # The records as the search fetches them, with the modes the SQL finds each to fit.
    flagged = flag(
        records,
        affected=people.affected,
        unaffected=people.unaffected,
        sexes={str(row.get("sample_id")): str(row.get("sex") or "") for row in sample_rows or []},
        assembly_name=None,
    )
    matched_ids: set[str] = set()
    for kind, payload in _inheritance_result_items(
        inheritance=inheritance,
        records=flagged,
        people=people,
        sv_pairs=[],
    ):
        if kind == "group":
            matched_ids.update(record.variant_id for record in payload.records)
        else:
            matched_ids.add(payload.variant_id)
    return [record for record in records if record.variant_id in matched_ids]


def _small_call(sample: str, gt: str) -> SmallVariantCall:
    return SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=[], ps=None)


def _small_variant(
    variant_id: str,
    gene: str,
    *,
    calls: list[SmallVariantCall],
    gene_id: str | None = None,
    start: int = 100,
    chr: str = "1",
) -> SmallVariantRecord:
    annotations = [{"gene": gene}]
    if gene_id:
        annotations[0]["gene_id"] = gene_id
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
        annotations=annotations,
        calls=calls,
    )


def test_mitochondrial_chromosome_options_include_common_aliases() -> None:
    assert _chromosome_options("MT") == ("MT", "chrMT", "M", "chrM")
    assert _chromosome_options("chrM") == ("M", "chrM", "MT", "chrMT")


def test_small_variant_out_primary_in_flat_fields_others_in_transcripts() -> None:
    record = SmallVariantRecord(
        variant_key=None,
        variant_id="v-transcripts",
        chr="13",
        start=32316461,
        end=32316461,
        ref="G",
        alt="A",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=["BRCA2"],
        annotations=[
            {
                "gene": "BRCA2",
                "gene_id": "ENSG00000139618",
                "transcript_id": "ENST00000380152.8",
                "transcript_biotype": "protein_coding",
                "impact": "MODERATE",
                "effect": "missense_variant",
                "hgvsc": "ENST00000380152.8:c.7007G>A",
                "hgvsp": "ENSP00000369497.3:p.Arg2336His",
                "exon": "13/27",
                "canonical": True,
            },
            {
                "gene": "BRCA2",
                "gene_id": "ENSG00000139618",
                "transcript_id": "NM_000059.4",
                "transcript_biotype": "protein_coding",
                "impact": "MODERATE",
                "effect": "missense_variant",
                "hgvsc": "NM_000059.4:c.7007G>A",
                "hgvsp": "NP_000050.3:p.Arg2336His",
                "exon": "13/27",
                "mane_select": True,
            },
        ],
        calls=[_small_call("PROBAND", "0/1")],
    )

    variant = _small_variant_out(record, assembly_name="GRCh38", filter_annotation_hashes=None)

    # The primary transcript (MANE select NM_000059.4) is carried by the flat
    # fields and not duplicated in `transcripts`.
    assert variant.transcript_id == "NM_000059.4"
    assert variant.hgvsc == "NM_000059.4:c.7007G>A"
    assert variant.mane_select is True
    # `transcripts` holds only the non-primary transcripts.
    assert [transcript.transcript_id for transcript in variant.transcripts] == [
        "ENST00000380152.8",
    ]
    assert variant.transcripts[0].transcript_source == "Ensembl"
    assert variant.transcripts[0].canonical is True
    assert variant.transcripts[0].hgvsc == "ENST00000380152.8:c.7007G>A"
    assert variant.transcripts[0].primary is False


def test_small_variant_out_serves_each_call_the_qual_of_its_own_record() -> None:
    # A callset merged from per-sample files: each call keeps its own record's FILTER and
    # metrics, QUAL among them, and the site's QUAL is the highest of them, no one call's.
    def per_sample_call(sample: str, metrics: dict[str, float]) -> SmallVariantCall:
        return SmallVariantCall(
            sample=sample, gt="0/1", gq=None, dp=None, af=[], ad=[], ps=None, filters=["PASS"], metrics=metrics
        )

    merged = _small_variant(
        "v-merged",
        "GENE1",
        calls=[
            per_sample_call("PROBAND", {"QUAL": 48.25}),
            per_sample_call("MOTHER", {"QUAL": 523.5}),
            # Mutect2 writes no QUAL: its call has none, not another sample's.
            per_sample_call("FATHER1", {"TLOD": 12.0}),
            # A record with no QUAL, FILTER or metric: its FILTER is kept as ".".
            dataclasses.replace(_small_call("FATHER2", "0/1"), filters=["."]),
        ],
    )
    merged.qual = 523.5
    served = _small_variant_out(merged, assembly_name="GRCh38", filter_annotation_hashes=None)
    assert {genotype.sample: genotype.qual for genotype in served.genotypes} == {
        "PROBAND": 48.25,
        "MOTHER": 523.5,
        "FATHER1": None,
        "FATHER2": None,
    }
    # Nor where it is the one call shown, and the site's QUAL a sample's taken out of the family.
    merged.calls = merged.calls[-1:]
    served = _small_variant_out(merged, assembly_name="GRCh38", filter_annotation_hashes=None)
    assert [(genotype.sample, genotype.qual) for genotype in served.genotypes] == [("FATHER2", None)]

    # A multi-sample VCF's call keeps no FILTER: its record is the site's, with the site's QUAL.
    joint = _small_variant("v-joint", "GENE1", calls=[_small_call("PROBAND", "0/1"), _small_call("MOTHER", "0/0")])
    joint.qual = 77.0
    served = _small_variant_out(joint, assembly_name="GRCh38", filter_annotation_hashes=None)
    assert [genotype.qual for genotype in served.genotypes] == [77.0, 77.0]


def test_small_variant_out_serves_the_mane_refseq_transcript() -> None:
    # The RefSeq transcript VEP's MANE fields pair with a transcript, on the variant for its
    # primary transcript and on each other transcript: the ClinVar link searches by it.
    def _annotation(transcript_id: str, **values: object) -> dict[str, object]:
        return {
            "gene": "GENE1",
            "transcript_id": transcript_id,
            "impact": "MODERATE",
            "effect": "missense_variant",
            "hgvsc": f"{transcript_id}:c.100C>T",
            **values,
        }

    record = SmallVariantRecord(
        variant_key=None,
        variant_id="v-mane-refseq",
        chr="1",
        start=1000,
        end=1000,
        ref="C",
        alt="T",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=["GENE1"],
        annotations=[
            _annotation("ENST00000000001.5", mane_select=True, mane_refseq_id="NM_000001.2"),
            _annotation("ENST00000000002.1", mane_plus_clinical=True, mane_refseq_id="NM_000002.1"),
            _annotation("ENST00000000003.1"),
        ],
        calls=[_small_call("PROBAND", "0/1")],
    )

    variant = _small_variant_out(record, assembly_name="GRCh38", filter_annotation_hashes=None)

    assert (variant.transcript_id, variant.mane_refseq_id) == ("ENST00000000001.5", "NM_000001.2")
    assert {t.transcript_id: t.mane_refseq_id for t in variant.transcripts} == {
        "ENST00000000002.1": "NM_000002.1",
        "ENST00000000003.1": None,
    }
    # Served as a field of its own, not as an unnamed annotation value.
    assert "mane_refseq_id" not in variant.annotation_extra


def test_small_variant_out_says_where_a_male_is_hemizygous() -> None:
    # The ACMG dialog reads it to apply the sex-aware de novo rule: the PAR
    # bounds stay in one place, the backend.
    def flagged(chrom: str, pos: int, assembly: str | None = "GRCh38") -> bool:
        record = SmallVariantRecord(
            variant_key=1, variant_id=f"{chrom}-{pos}", chr=chrom, start=pos, end=pos,
            ref="A", alt="G", source=None, rsid=None, filters=[], gene_symbols=[],
            annotations=[], calls=[_small_call("PROBAND", "1")],
        )
        return _small_variant_out(record, assembly_name=assembly, filter_annotation_hashes=None).hemizygous_in_males

    assert flagged("chrX", 31_500_000)
    assert flagged("chrY", 2_787_000)
    assert not flagged("chrX", 1_000_000)  # PAR1
    assert not flagged("chr1", 31_500_000)
    assert not flagged("chrX", 31_500_000, assembly="T2T-CHM13v1.0")  # PARs not known
    # T2T-CHM13v2.0 by its own PARs: PAR1 ends at 2,394,410.
    assert flagged("chrX", 31_500_000, assembly="T2T-CHM13v2.0")
    assert not flagged("chrX", 2_394_410, assembly="T2T-CHM13v2.0")
    assert flagged("chrX", 2_394_411, assembly="T2T-CHM13v2.0")
    assert flagged("chrY", 2_458_321, assembly="T2T-CHM13v2.0")


def _family_context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="demo_family",
        project_ids=["project-uuid"],
        sample_rows=[
            {
                "sample_id": "PROBAND",
                "role": "proband",
                "clinical_status": "affected",
                "carrier_status": "unknown",
                "sex": "male",
            },
            {
                "sample_id": "MOM",
                "role": "mother",
                "clinical_status": "unaffected",
                "carrier_status": "unknown",
                "sex": "female",
            },
            {
                "sample_id": "DAD",
                "role": "father",
                "clinical_status": "unaffected",
                "carrier_status": "unknown",
                "sex": "male",
            },
            {
                "sample_id": "SIB",
                "role": "sibling",
                "clinical_status": "unaffected",
                "carrier_status": "unknown",
                "sex": "female",
            },
        ],
        sample_uuid_to_name={
            "sample-proband": "PROBAND",
            "sample-mom": "MOM",
            "sample-dad": "DAD",
            "sample-sib": "SIB",
        },
        sample_name_to_uuid={
            "PROBAND": "sample-proband",
            "MOM": "sample-mom",
            "DAD": "sample-dad",
            "SIB": "sample-sib",
        },
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _small_entry_row(
    sample_ids: list[str] | None = None,
    *,
    key: int = 2,
    variant_id: str = "v2",
    start: int = 101,
    gene: str = "GENE2",
) -> tuple[object, ...]:
    return (
        key,
        variant_id,
        "vep_tsv",
        123456,
        "1",
        start,
        "A",
        "G",
        "clair3",
        None,
        [],
        [gene],
        sample_ids or ["PROBAND"],
        ["0/1"],
        [99],
        [30],
        [0.5],
        [[0.5]],
        [[12, 18]],
        [None],
        40.0,
        [[]],
        [{}],
    )


def _small_detail_row(
    *,
    key: int = 2,
    gene: str = "GENE2",
) -> tuple[object, ...]:
    return (
        key,
        "vep_tsv",
        123456,
        None,
        f'{{"annotations":[{{"gene":"{gene}"}}]}}',
    )


def _entries_read(query: str, entry_rows: list[tuple[object, ...]]) -> list[tuple[object, ...]]:
    """What a read of the entries table answers of entry rows: the gene total's distinct primary
    gene pairs (``gene_key_rows_query``), a page's rows named (``read_small_variant_rows``:
    position, key, callset), or the rows."""
    if "SELECT DISTINCT primary_gene, primary_gene_id" in query:
        return [(row[11][0], "") for row in entry_rows if row[11]]
    if "AS stored_source" in query:
        return [(row[5], row[0], row[8]) for row in entry_rows]
    return entry_rows


@pytest.mark.asyncio
async def test_get_family_small_variants_page_uses_clickhouse_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "SELECT count()" in query:
            return [(3,)]
        if "variants/details" in query:
            return [_small_detail_row(), _small_detail_row(key=3, gene="GENE3")]
        entries = [
            _small_entry_row(),
            _small_entry_row(key=3, variant_id="v3", start=102, gene="GENE3"),
        ]
        return _entries_read(query, entries)

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    async def fake_fetch_summary(*_args, **_kwargs):
        return SmallVariantSummaryOut(total_variants=3, snv_count=2, indel_count=1)

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary",
        fake_fetch_summary,
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=2,
        page_size=1,
        chr="1",
    )

    assert page.total == 3
    assert page.total_is_estimated is False
    assert page.unfiltered_total == 3
    assert [str(variant.id) for variant in page.variants] == ["v2"]
    # The variants the count counts, and the genes of the rows it counts: GENE2 and GENE3.
    assert page.variant_total == 3
    assert page.gene_total == 2
    # The page (two reads) with its details, the count, the counted rows' genes (one query), and internal cohort.
    assert len(queries) == 6
    gene_read = next(params for query, params in queries if params.get("limit") == 10001)
    assert gene_read.get("offset", 0) == 0
    assert "hasAny(e.calls.sampleId, %(visible_sample_ids)s)" in queries[0][0]
    # The list dedups by key so it agrees with the deduped count.
    assert "GROUP BY e.key" in queries[0][0]
    assert queries[0][1]["visible_sample_ids"] == [
        "PROBAND",
        "MOM",
        "DAD",
        "SIB",
    ]
    assert "LIMIT %(limit)s OFFSET %(offset)s" in queries[0][0]
    assert queries[0][1]["limit"] == 2
    assert queries[0][1]["offset"] == 1


def test_parse_genotype_filter_expands_group_aliases() -> None:
    # Filters name genotype classes; the UI's literal groups mean their class.
    assert parse_genotype_filter("het") == (frozenset({"het"}), False)
    assert parse_genotype_filter("hom") == (frozenset({"hom_alt"}), False)
    assert parse_genotype_filter("wt") == (frozenset({"hom_ref"}), True)
    assert parse_genotype_filter("1/1|1|1") == (frozenset({"hom_alt"}), False)
    assert parse_genotype_filter("0/0|0|0|./.|absent") == (frozenset({"hom_ref", "no_call"}), True)


@pytest.mark.asyncio
async def test_get_family_small_variants_page_filters_simple_sample_gt_in_clickhouse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "SELECT count()" in query:
            return [(1,)]
        if "variants/details" in query:
            return [_small_detail_row()]
        return _entries_read(query, [_small_entry_row()])

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=1,
        sample_filters=["PROBAND:het:20:10:0.2:4", "MOM:ref"],
    )

    assert page.total == 1
    assert page.total_is_estimated is False
    assert [str(variant.id) for variant in page.variants] == ["v2"]
    # The page (two reads) with its details, the count, the counted rows' genes (one query), and internal cohort.
    assert len(queries) == 6
    assert "arrayExists((sample_id, gt, gq, dp, ab, af, ad) -> sample_id IN %(sample_filter_0_samples)s" in queries[0][0]
    assert "arrayMax(af) >= toFloat32(%(sample_filter_0_min_af)s)" in queries[0][0]
    assert "ad[2] >= %(sample_filter_0_min_ad_alt)s" in queries[0][0]
    assert "NOT arrayExists(sample_id -> sample_id IN %(sample_filter_1_samples)s" in queries[0][0]
    assert "LIMIT %(limit)s OFFSET %(offset)s" in queries[0][0]
    assert queries[0][1]["sample_filter_0_samples"] == ("PROBAND",)
    # The het group matches the het class: the four orientations and a "1/2".
    assert queries[0][1]["sample_filter_0_gts"] == genotype_vocabulary("het")
    assert {"0/1", "1/0", "0|1", "1|0", "1/2"} <= set(queries[0][1]["sample_filter_0_gts"])
    assert queries[0][1]["sample_filter_0_min_gq"] == 20.0
    assert queries[0][1]["sample_filter_0_min_dp"] == 10
    assert queries[0][1]["sample_filter_0_min_af"] == 0.2
    assert queries[0][1]["sample_filter_0_min_ad_alt"] == 4
    assert queries[0][1]["sample_filter_1_samples"] == ("MOM",)
    assert queries[0][1]["sample_filter_1_gts"] == genotype_vocabulary("hom_ref")
    assert {"0/0", "0|0", "0"} <= set(queries[0][1]["sample_filter_1_gts"])


@pytest.mark.asyncio
async def test_get_family_small_variants_page_uses_bounded_total_without_counting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[str] = []

    async def fake_execute_clickhouse(query: str, _params: dict[str, object]):
        queries.append(query)
        if "SELECT count()" in query:
            return [(10001,)]
        if "variants/details" in query:
            return [_small_detail_row(), _small_detail_row(key=3, gene="GENE3")]
        entries = [
            _small_entry_row(),
            _small_entry_row(key=3, variant_id="v3", start=102, gene="GENE3"),
        ]
        return _entries_read(query, entries)

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    async def fake_fetch_summary(*_args, **_kwargs):
        return SmallVariantSummaryOut(total_variants=1001, snv_count=1001, indel_count=0)

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary",
        fake_fetch_summary,
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=1,
    )

    assert page.total == 10001
    assert page.total_is_estimated is True
    assert page.unfiltered_total == 1001
    assert page.unfiltered_total_is_estimated is False
    assert [str(variant.id) for variant in page.variants] == ["v2"]
    # The page (two reads) with its details, the count, the counted rows' genes (one query), and internal cohort.
    assert len(queries) == 6
    assert "LIMIT %(count_limit)s" in "\n".join(queries)
    assert "LIMIT %(limit)s OFFSET %(offset)s" in queries[0]


@pytest.mark.asyncio
async def test_get_family_small_variants_page_count_only_probes_presence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[str] = []

    async def fake_execute_clickhouse(query: str, _params: dict[str, object]):
        queries.append(query)
        return [(1,)]

    async def fail_count(*_args, **_kwargs):
        raise AssertionError("count_only must not run the bounded count")

    async def fail_summary(_context):
        raise AssertionError("count_only must not fetch the unfiltered summary")

    async def fail_rows(*_args, **_kwargs):
        raise AssertionError("count_only must not fetch full variant rows")

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded",
        fail_count,
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary",
        fail_summary,
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fail_rows,
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=1,
        count_only=True,
    )

    # Presence-bounded total (>0) with no row payload, resolved by a single cheap
    # family_guid existence probe — no bounded count(), summary, or row fetch.
    assert page.total == 1
    assert page.variants == []
    assert len(queries) == 1
    assert "family_guid = %(family_guid)s" in queries[0]
    assert "LIMIT 1" in queries[0]
    assert "count()" not in queries[0]
    assert "hasAny" not in queries[0]


@pytest.mark.asyncio
async def test_get_family_small_variants_track_mode_stops_before_heavy_fetch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    count_limits: list[int] = []

    async def fake_count_small_variant_rows_bounded(*_args, count_limit: int, **_kwargs):
        count_limits.append(count_limit)
        return 1000, True

    async def fake_fetch_small_variant_rows(*_args, **_kwargs):
        raise AssertionError("track mode must not fetch rows when the count is capped")

    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded",
        fake_count_small_variant_rows_bounded,
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=999,
        chr="1",
        start=0,
        end=100,
        track_mode=True,
        track_result_limit=5000,
    )

    assert count_limits == [5000]
    assert page.total == 1000
    assert page.total_is_estimated is True
    assert page.count_limit == 5000
    assert page.variants == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "view",
    [{"page_size": 0}, {"page_size": 1000, "track_mode": True}],
    ids=["one page", "track without a result limit"],
)
async def test_a_small_variant_read_that_asks_for_every_row_is_bounded(
    monkeypatch: pytest.MonkeyPatch, view: dict[str, object]
) -> None:
    # A list on one page and a track without a result limit read the candidates in Python:
    # the read carries the count limit, and one that fills it is reported as an estimate.
    from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT

    limits: list[int | None] = []

    async def fake_fetch_small_variant_rows(_context, _filters, *, limit=None, **_kwargs):
        limits.append(limit)
        return [
            SmallVariantRecord(
                variant_key=index,
                variant_id=f"1-{index}-A-G",
                chr="1",
                start=index,
                end=index,
                ref="A",
                alt="G",
                source=None,
                rsid=None,
                filters=[],
                gene_symbols=[],
                annotations=[],
                calls=[],
            )
            for index in range(1, _SMALL_COUNT_LIMIT + 1)
        ]

    async def no_summary(_context):
        return None

    async def no_version(_context):
        return None

    async def no_outs(_context, _filters, _records):
        return []

    async def no_review_state(*_args, **_kwargs):
        return None

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", fake_fetch_small_variant_rows)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_summary", no_summary)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", no_version)
    patch_family_variant_name(monkeypatch, "_small_variant_outs", no_outs)
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", no_review_state)

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        **view,  # type: ignore[arg-type]
    )

    assert limits == [_SMALL_COUNT_LIMIT]
    assert page.total_is_estimated is True
    assert page.candidates_capped is False


@pytest.mark.asyncio
async def test_get_family_small_variants_page_filters_vep_annotations_in_clickhouse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "SELECT count()" in query:
            return [(1,)]
        if "variants/details" in query:
            return [
                _small_detail_row(
                    key=2,
                    gene="GENE2",
                )
            ]
        if "FROM coga.`GRCh38/SNV_INDEL/entries`" in query:
            return _entries_read(query, [_small_entry_row()])
        return []

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=1,
        inheritance="de_novo_dominant",
        impact=["MODERATE"],
        effect=["missense_variant"],
        clinvar=["pathogenic"],
        clinvar_coga_release=date(2026, 11, 22),
        max_gnomad_af=0.01,
    )

    assert page.total == 1
    assert [str(variant.id) for variant in page.variants] == ["v2"]
    # The page (two reads), its count, its details, which of its transcripts the annotation filters held
    # on (the transcript it names, decided by the same SQL condition), the counted rows' genes (one query),
    # and internal cohort.
    assert len(queries) == 7
    assert [q for q, _p in queries if "groupUniqArray(a.annotationHash)" in q and "variants/annotations" in q]
    query, params = queries[0]
    assert "INNER JOIN" not in query
    # The per-transcript filters are read on the row's own transcripts, not on the cohort's
    # shared annotation table.
    assert "GRCh38/SNV_INDEL/variants/annotations" not in query
    assert "arrayExists(a -> (((a.impact IN %(detail_impact_terms)s" in query
    assert "), e.transcripts)" in query
    assert "GROUP BY e.key" in query  # list dedups by key
    assert "a.impact IN %(detail_impact_terms)s" in query
    assert "hasAny(a.effects, %(detail_effect_terms)s)" in query
    # ClinVar is the alleles' in CoGA's release of the request, never a transcript's.
    assert (
        "arrayExists(k -> k IN (SELECT allele_key FROM coga.`GRCh38/SNV_INDEL/clinvar` WHERE release = "
        "%(clinvar_status_release)s AND hasAny(classification_terms, %(clinvar_status_terms)s)), e.allele_keys)"
    ) in query
    assert "ifNull(a.gnomad_af, 0) <= toFloat32(%(detail_max_gnomad_af)s)" in query
    assert "inheritance_affected_het_0_gts" in params
    assert params["detail_impact_terms"] == ("moderate",)
    assert params["detail_effect_terms"] == ["missense_variant"]
    assert (params["clinvar_status_terms"], params["clinvar_status_release"]) == (["pathogenic"], date(2026, 11, 22))
    assert params["limit"] == 2


@pytest.mark.asyncio
async def test_execute_clickhouse_maps_heavy_query_error_to_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_clickhouse(_query: str, _params: dict[str, object]):
        raise DatabaseError(
            "Code: 241. DB::Exception: Memory limit (total) exceeded: "
            "MEMORY_LIMIT_EXCEEDED"
        )

    patch_family_variant_name(monkeypatch, "execute_clickhouse",
        fake_execute_clickhouse,
    )

    with pytest.raises(HTTPException) as excinfo:
        await _execute_clickhouse("SELECT count()", {"family_guid": "fam-1"})

    assert excinfo.value.status_code == 422
    assert "Narrow the search" in excinfo.value.detail


@pytest.mark.asyncio
async def test_execute_clickhouse_logs_a_failed_query_by_its_code_not_its_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # ClickHouse's text quotes the value it could not convert, a filter value from the request:
    # the line names the error by its code, the parameters by name, the query by placeholder.
    async def fake_execute_clickhouse(_query: str, _params: dict[str, object]):
        raise DatabaseError(
            "Received ClickHouse exception, code: 6, server response: Code: 6. DB::Exception: "
            "Cannot parse string 'Jane Doe' as UInt32. (CANNOT_PARSE_TEXT)",
            code=6,
            name="CANNOT_PARSE_TEXT",
        )

    patch_family_variant_name(monkeypatch, "execute_clickhouse",
        fake_execute_clickhouse,
    )
    logger_name = "backend.app.services.clickhouse_family_shared"
    caplog.set_level(logging.ERROR, logger=logger_name)

    with pytest.raises(DatabaseError):
        await _execute_clickhouse("SELECT count()\n WHERE pos = {pos:UInt32}", {"pos": "Jane Doe"})

    assert [record.getMessage() for record in caplog.records if record.name == logger_name] == [
        "ClickHouse variant query failed: DatabaseError (ClickHouse 6 CANNOT_PARSE_TEXT) "
        "| params=['pos'] | query=SELECT count() WHERE pos = {pos:UInt32}"
    ]


@pytest.mark.asyncio
async def test_execute_clickhouse_returns_empty_for_missing_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_clickhouse(_query: str, _params: dict[str, object]):
        raise DatabaseError("Code: 60. DB::Exception: UNKNOWN_TABLE")

    patch_family_variant_name(monkeypatch, "execute_clickhouse",
        fake_execute_clickhouse,
    )

    assert await _execute_clickhouse("SELECT 1", {}) == []


def test_clinvar_status_filter_is_exact_not_substring() -> None:
    # The SQL keeps a row when one of its alleles' terms in CoGA's release is one the filter
    # names (hasAny(classification_terms, …)): the terms as the release stores them and as the
    # filter's values are read.
    from backend.tests._clinvar_release_fakes import stored_allele

    def matches(stored: str, wanted: list[str]) -> bool:
        terms = set(stored_allele("1_100_G_A", stored).classification_terms)
        return not terms.isdisjoint(_status_filter_terms(wanted))

    assert matches("Pathogenic", ["pathogenic"])
    assert not matches("Likely pathogenic", ["pathogenic"])
    assert matches("Pathogenic&risk_factor", ["pathogenic"])
    assert not matches("Conflicting interpretations of pathogenicity", ["pathogenic"])


def test_clickhouse_annotation_filters_are_scoped_to_one_annotation() -> None:
    params: dict[str, object] = {}
    query = _small_annotation_filter_condition(
        SmallVariantQueryFilters(
            page=1,
            page_size=100,
            impact=["HIGH"],
            clinvar=["Pathogenic"],
            max_gnomad_af=0.01,
        ),
        params=params,
    )
    assert query is not None

    assert "JSONExtract" not in query
    assert "a.impact IN %(detail_impact_terms)s" in query
    assert "detail_max_gnomad_af" in query
    assert " AND " in query
    # ClinVar is no transcript's: the alleles' in CoGA's release, a clause of its own.
    assert "clinvar" not in query and not any("clinvar" in name for name in params)


def test_small_annotation_effect_filter_splits_vep_compound_terms() -> None:
    # The stored consequence terms the SQL reads (hasAny(a.effects, …)): each of the terms VEP
    # joins with "&".
    columns = _annotation_columns({"gene": "GENE1", "impact": "MODERATE", "effect": "missense_variant&splice_region_variant"})
    assert {"missense_variant", "splice_region_variant"} <= set(columns.effect_terms)


@pytest.mark.parametrize(
    ("transcript", "kept"),
    [
        ({"mane_plus_clinical": True}, True),
        ({"mane_select": True}, True),
        ({"canonical": True}, False),
        ({}, False),
    ],
)
def test_mane_only_keeps_a_mane_select_or_a_mane_plus_clinical_transcript(
    transcript: dict[str, bool], kept: bool
) -> None:
    # The family search's *MANE only*, which the Variant Explorer follows: the two
    # flags the import stores, which the SQL reads (below).
    columns = _annotation_columns({"gene": "GENE1", **transcript})
    assert (columns.mane_select or columns.mane_plus_clinical) is kept


def test_mane_only_sql_reads_both_mane_flags_of_one_transcript() -> None:
    params: dict[str, object] = {}
    condition = _small_annotation_filter_condition(
        SmallVariantQueryFilters(page=1, page_size=100, mane_only=True), params=params
    )

    assert condition == "((a.mane_select OR a.mane_plus_clinical))"
    assert params == {}


@pytest.mark.asyncio
async def test_get_family_structural_variants_page_uses_clickhouse_pagination(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "GROUP BY sv_type, source_value" in query:
            return [("DEL", "sniffles", 2), ("DUP", "spectre", 1)]
        if "sv_annotation_keys" in params:
            return [(2, '{"annotations":[]}')]
        return [
            (
                2,
                "sv2",
                "1",
                100,
                250,
                "DEL",
                "sniffles",
                None,
                None,
                -150,
                ["PASS"],
                '{"annotations":[]}',
                ["GENE2"],
                ["PROBAND"],
                ["0/1"],
                [42.0],
                [8],
                ["PASS"],
                [None],
            )
        ]

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_fetch_cytoband_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map",
        fake_get_review_map,
    )
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map",
        fake_fetch_cytoband_map,
    )
    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations",
        fake_fetch_cytoband_map,
    )
    no_clinical_cnv_knowledgebase(monkeypatch)
    # The page's in-house recurrence is its own query, which the integration test runs.
    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map",
        fake_fetch_cytoband_map,
    )

    page = await get_family_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=2,
        page_size=1,
        filters=StructuralVariantQueryFilters(page=2, page_size=1, chromosome="1"),
    )

    assert page.total == 3
    assert page.summary == {"DEL": {"sniffles": 2}, "DUP": {"spectre": 1}}
    assert [str(variant.id) for variant in page.variants] == ["sv2"]
    # The summary, the page without its annotations, and the page's annotations alone.
    assert len(queries) == 3
    assert "hasAny(e.calls.sampleId, %(visible_sample_ids)s)" in queries[0][0]
    assert queries[0][1]["visible_sample_ids"] == [
        "PROBAND",
        "MOM",
        "DAD",
        "SIB",
    ]
    assert "LIMIT %(limit)s OFFSET %(offset)s" in queries[1][0]
    assert queries[1][1]["limit"] == 1
    assert queries[1][1]["offset"] == 1
    assert "annotationsJson" not in queries[1][0]
    assert queries[2][1]["sv_annotation_keys"] == [2]


@pytest.mark.asyncio
async def test_a_page_of_svs_serves_the_genes_each_overlaps_ranked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The page serves each SV's overlapped genes ranked (sv_gene_ranking), and leaves the SV's
    own gene as its annotation names it: the CNV classification and the signed record read it."""

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        if "GROUP BY sv_type, source_value" in query:
            return [("DEL", "sniffles", 1)]
        if "sv_annotation_keys" in params:
            return [(1, '{"annotations":[]}')]
        return [
            (1, "sv1", "1", 100, 250, "DEL", "sniffles", None, None, -150, ["PASS"], '{"annotations":[]}',
             ["NEIGHBOUR"], ["PROBAND"], ["0/1"], [42.0], [8], ["PASS"], [None])
        ]

    async def nothing(*_args, **_kwargs):
        return {}

    async def locations(*_args, **_kwargs):
        return {
            "sv1": SvGeneLocation(
                location="exonic",
                genes=[
                    SvGeneOverlapBase(
                        gene=gene, transcript_id=f"T{gene}", mane_select=True, exon_count=3, exons=[1], whole_transcript=False,
                        ends_inside=1, covers_five_prime_end=True,
                    )
                    for gene in ("GENEA", "GENEB")
                ],
            )
        }

    async def disease_links(_session, *, symbols):
        hi3 = GeneDosageSensitivityOut(
            source="clingen",
            haploinsufficiency_score=3,
            haploinsufficiency=None,
            triplosensitivity_score=None,
            triplosensitivity=None,
            gene_url="https://search.clinicalgenome.org/kb/genes/HGNC:2",
            report_url=None,
        )
        return [
            GeneDiseaseLinksOut(
                symbol=symbol,
                monarch=[],
                omim=[],
                inheritance=[],
                dosage=hi3 if symbol == "GENEB" else None,
                dosage_release=None,
                acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_listed"),
            )
            for symbol in symbols
        ]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", nothing)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", nothing)
    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations", locations)
    no_clinical_cnv_knowledgebase(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map", nothing)
    monkeypatch.setattr(sv_gene_ranking, "list_gene_disease_links", disease_links)
    monkeypatch.setattr(sv_gene_ranking, "fetch_gene_constraint_metrics", nothing)

    page = await get_family_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=10,
        filters=StructuralVariantQueryFilters(page=1, page_size=10, chromosome="1"),
    )

    [variant] = page.variants
    assert (variant.gene, variant.gene_symbols) == ("NEIGHBOUR", ["NEIGHBOUR"])
    assert variant.gene_location is not None
    assert [gene.gene for gene in variant.gene_location.genes] == ["GENEB", "GENEA"]
    assert {gene.ranked_dosage for gene in variant.gene_location.genes} == {"haploinsufficiency"}
    # The gene count the CNV classification reads: the genes the SV hits an exon of, by those
    # transcripts, never the one gene its caller lists.
    assert variant.gene_count == 2


@pytest.mark.asyncio
async def test_get_family_structural_variants_page_count_only_probes_presence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[str] = []

    async def fake_execute_clickhouse(query: str, _params: dict[str, object]):
        queries.append(query)
        return [(1,)]

    async def fail_summary(*_args, **_kwargs):
        raise AssertionError("count_only must not run the structural summary")

    async def fail_rows(*_args, **_kwargs):
        raise AssertionError("count_only must not fetch full variant rows")

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_summary",
        fail_summary,
    )
    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows",
        fail_rows,
    )

    page = await get_family_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=1,
        count_only=True,
    )

    assert page.total == 1
    assert page.variants == []
    assert page.summary == {}
    # Presence probe only — resolved by a single cheap family_guid existence query.
    assert len(queries) == 1
    assert "family_guid = %(family_guid)s" in queries[0]
    assert "LIMIT 1" in queries[0]
    assert "GROUP BY" not in queries[0]


def _structural_del_row(idx: int) -> tuple:
    return (
        idx,
        f"sv{idx}",
        "1",
        100 + idx,
        250 + idx,
        "DEL",
        "sniffles",
        None,
        None,
        -150,
        ["PASS"],
        '{"annotations":[]}',
        ["GENE2"],
        ["PROBAND"],
        ["0/1"],
        [42.0],
        [8],
        ["PASS"],
        # calls.cn — null for an alignment-based caller that reports no copy number.
        [None],
    )


async def _run_non_native_structural_page(
    monkeypatch,
    *,
    returned_rows: int,
    queries: list[tuple[str, dict[str, object]]] | None = None,
    runner=get_family_structural_variants_page,
    variant_type: str | None = "DEL",  # any of these filters forces the non-native fetch-all path
    selected_samples: list[str] | None = None,
    **page_kwargs,
):
    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        if queries is not None:
            queries.append((query, dict(params)))
        # The page's annotations and the ranking's frequencies: none stored.
        if "sv_annotation_keys" in params or "sv_rank_keys" in params:
            return []
        # The non-native path issues a single SV rows fetch (limit = cap + 1).
        return [_structural_del_row(i) for i in range(1, returned_rows + 1)]

    async def fake_review_ids(*_args, **_kwargs):
        return set()

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_fetch_cytoband_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids",
        fake_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map",
        fake_get_review_map,
    )
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map",
        fake_fetch_cytoband_map,
    )
    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations",
        fake_fetch_cytoband_map,
    )
    no_clinical_cnv_knowledgebase(monkeypatch)
    # The page's in-house recurrence is its own query, which the integration test runs.
    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map",
        fake_fetch_cytoband_map,
    )
    kwargs: dict[str, object] = {
        "page": 1,
        "page_size": 10,
        "filters": StructuralVariantQueryFilters(
            page=1,
            page_size=10,
            variant_type=variant_type,
            selected_samples=selected_samples or [],
        ),
    }
    kwargs.update(page_kwargs)
    if runner is not get_family_structural_variants_page:
        # An export asks for its own single large page.
        kwargs.pop("page")
        kwargs.pop("page_size")
    return await runner(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        **kwargs,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("returned_rows", "capped"),
    [
        # 3 rows returned for a cap of 2 -> fetch was truncated, total is estimated.
        (3, True),
        # 2 rows for a cap of 2 -> nothing beyond the cap, exact total.
        (2, False),
    ],
    ids=["beyond-the-cap", "within-the-cap"],
)
async def test_a_non_native_structural_page_says_whether_the_candidate_cap_cut_it(
    monkeypatch: pytest.MonkeyPatch, returned_rows: int, capped: bool
) -> None:
    patch_family_variant_name(monkeypatch, "_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP",
        2,
    )
    page = await _run_non_native_structural_page(monkeypatch, returned_rows=returned_rows)
    assert page.total_is_estimated is capped
    assert page.count_limit == (2 if capped else None)
    assert page.total == 2
    assert len(page.variants) == 2
    # The table says where the search stopped.
    assert page.candidates_capped is capped
    assert page.candidate_limit == (2 if capped else None)


@pytest.mark.asyncio
async def test_structural_track_reports_the_total_beyond_its_page(monkeypatch: pytest.MonkeyPatch) -> None:
    # 5 SVs in view for a track page of 2: the track must be able to tell it is
    # drawing part of the view.
    page = await _run_non_native_structural_page(
        monkeypatch, returned_rows=5, variant_type=None, page_size=2, track_mode=True
    )
    assert len(page.variants) == 2
    assert page.total == 5
    assert page.total_is_estimated is False
    assert page.count_limit is None
    assert page.summary is None


@pytest.mark.asyncio
async def test_structural_track_flags_the_candidate_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_family_variant_name(monkeypatch, "_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP",
        2,
    )
    # The genome track asks for every SV (page_size=0); past the cap it must be told.
    page = await _run_non_native_structural_page(
        monkeypatch, returned_rows=3, variant_type=None, page_size=0, track_mode=True
    )
    assert len(page.variants) == 2
    assert page.total_is_estimated is True
    assert page.count_limit == 2


@pytest.mark.asyncio
async def test_structural_track_fetches_only_its_samples_svs(monkeypatch: pytest.MonkeyPatch) -> None:
    clause = "hasAny(e.calls.sampleId, %(call_sample_ids)s)"

    queries: list[tuple[str, dict[str, object]]] = []
    await _run_non_native_structural_page(
        monkeypatch,
        returned_rows=1,
        queries=queries,
        variant_type=None,
        track_mode=True,
        selected_samples=["PROBAND"],
    )
    (query, params), = queries
    # In SQL, so the candidate cap counts the sample's SVs, not the family's.
    assert clause in query
    assert params["call_sample_ids"] == ["PROBAND"]
    assert params["limit"] == 50_001

    # No sample named: the whole family, as before.
    queries.clear()
    await _run_non_native_structural_page(
        monkeypatch, returned_rows=1, queries=queries, variant_type=None, track_mode=True
    )
    assert clause not in queries[0][0]

    # The SV table's query is unchanged.
    queries.clear()
    await _run_non_native_structural_page(monkeypatch, returned_rows=1, queries=queries, selected_samples=["PROBAND"])
    assert clause not in queries[0][0]


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_uses_entry_source_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_queries: list[str] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        _ = params
        captured_queries.append(query)
        if "variants/details" in query:
            return [_small_detail_row()]
        return [_small_entry_row()]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await _fetch_small_variant_rows(
        _family_context(),
        SmallVariantQueryFilters(
            page=1,
            page_size=1,
            chromosome="1",
            start=0,
            end=100,
            overlap=True,
        ),
    )

    assert len(rows) == 1
    assert rows[0].source == "clair3"
    assert "annotation_version" in captured_queries[1]
    # Every column of a key from one stored row: the callset whose name sorts first.
    assert "argMin(tuple(e.key, e.variantId," in captured_queries[0]
    assert "e.source, e.rsid" in captured_queries[0] and "), e.source) AS picked" in captured_queries[0]


def test_small_variant_where_clauses_excludes_imputed_when_requested() -> None:
    clauses, params = _small_variant_where_clauses(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1),
        exclude_imputed=True,
    )
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in clauses
    assert params["imputed_sources"] == ("glimpse2", "shapeit")


def test_small_variant_where_clauses_keeps_all_sources_by_default() -> None:
    # Internal readers (phased markers, sample-QC) must still see every callset, so
    # the exclusion only applies when explicitly requested.
    clauses, params = _small_variant_where_clauses(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1),
    )
    assert not any("imputed_sources" in clause for clause in clauses)
    assert "imputed_sources" not in params


def test_small_variant_where_clauses_explicit_source_overrides_exclusion() -> None:
    # An explicit source request surfaces that callset even when exclude_imputed is set.
    clauses, params = _small_variant_where_clauses(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1, source="glimpse2"),
        exclude_imputed=True,
    )
    assert "lowerUTF8(e.source) = %(source)s" in clauses
    assert not any("imputed_sources" in clause for clause in clauses)
    assert params["source"] == "glimpse2"
    assert "imputed_sources" not in params


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_excludes_imputed_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_queries: list[str] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        _ = params
        captured_queries.append(query)
        if "variants/details" in query:
            return [_small_detail_row()]
        return [_small_entry_row()]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    await _fetch_small_variant_rows(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1),
    )

    # The clinician-facing family list hides imputed callsets by default.
    assert any(
        "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in query
        for query in captured_queries
    )


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_pushes_panel_and_review_filters_to_clickhouse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "variants/details" in query:
            return [_small_detail_row()]
        return _entries_read(query, [_small_entry_row()])

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await _fetch_small_variant_rows(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1),
        panel_constraints=PanelFilterConstraints(
            genes=("GENE2",),
            regions=(Region(chr="1", start=50, end=150),),
        ),
        include_variant_ids={"v2"},
        exclude_variant_ids={"v9"},
        limit=2,
    )

    assert len(rows) == 1
    query, params = queries[0]
    assert "ANY INNER JOIN" not in query
    assert "e.variantId IN %(include_variant_ids)s" in query
    assert "e.variantId NOT IN %(exclude_variant_ids)s" in query
    assert "GRCh38/SNV_INDEL/variants/gene_index" in query
    assert "gi.gene_term IN %(panel_annotation_gene_terms)s" in query
    assert "panel_gene_terms" in params
    assert params["panel_annotation_gene_terms"] == ("gene2",)
    # The panel's regions are joined to the family's own rows on 64-kb windows,
    # not tested against each row.
    assert "(e.chrom, e.pos, length(e.ref)) IN (SELECT v.chrom, v.pos, v.ref_length" in query
    assert "arrayExists((region_chrom, region_start, region_end) ->" not in query
    assert "panel_region_chromosomes" in params
    assert "panel_region_chromosomes_0" not in params
    assert params["include_variant_ids"] == ("v2",)
    assert params["exclude_variant_ids"] == ("v9",)


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_keeps_large_panel_region_query_compact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        return []

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    regions = tuple(
        Region(chr=str((index % 22) + 1), start=index * 1000, end=index * 1000 + 100)
        for index in range(3000)
    )

    for panel in (PanelFilterConstraints(regions=regions), None):
        await _fetch_small_variant_rows(
            _family_context(),
            SmallVariantQueryFilters(page=1, page_size=1),
            panel_constraints=panel,
            limit=2,
        )

    query, params = queries[0]
    rendered_query, _ = bind_query(query, params)
    assert "panel_region_chromosomes_0" not in params
    assert len(params["panel_region_chromosomes"]) == 3000
    assert "AS v INNER JOIN (SELECT region.1 AS region_chrom" in query
    # The regions are joined, never written as conditions: no more of those than without a panel.
    assert rendered_query.count(" OR ") == bind_query(*queries[1])[0].count(" OR ")
    assert len(rendered_query) < 262_144


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_pushes_simple_inheritance_to_clickhouse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "variants/details" in query:
            return [_small_detail_row()]
        return _entries_read(query, [_small_entry_row()])

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await _fetch_small_variant_rows(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1, inheritance="de_novo_dominant"),
        limit=2,
    )

    assert len(rows) == 1
    query, params = queries[0]
    assert "inheritance_affected_het_0_gts" in params
    assert "inheritance_unaffected_alt_0_gts" in params
    assert "arrayExists((sample_id, gt) ->" in query
    assert "GROUP BY e.key" in query  # list dedups by key


@pytest.mark.asyncio
async def test_fetch_small_variant_rows_prefilters_expanded_carrier_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        if "variants/details" in query:
            return [_small_detail_row()]
        return _entries_read(query, [_small_entry_row(["MOM"])])

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await _fetch_small_variant_rows(
        _family_context(),
        SmallVariantQueryFilters(page=1, page_size=1, expanded_carrier_screening=True),
        limit=2,
    )

    assert len(rows) == 1
    query, params = queries[0]
    assert params["carrier_screen_partner_alt_samples"] == ("MOM", "DAD")
    assert "length(e.gene_symbols) > 0" in query
    assert " OR " in query
    # Mitochondrial variants are not part of the couple rule: they never take a place in
    # the candidate window.
    assert "e.chrom NOT IN %(carrier_screen_mito_chromosomes)s" in query
    assert set(params["carrier_screen_mito_chromosomes"]) >= {"M", "MT", "chrM"}


def test_compound_het_pairs_require_family_consistent_pairs() -> None:
    # The pairing the search's compound-het results come from. v1 (from the mother) and v2
    # (from the father) pair up; v3 is paternal too, but the unaffected sibling carries it
    # together with v1, so v1 + v3 cannot explain the phenotype.
    records = [
        _small_variant(
            "v1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
                _small_call("SIB", "0/1"),
            ],
            gene_id="GENE1_ID",
        ),
        _small_variant(
            "v2",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/0"),
            ],
            gene_id="GENE1_ID",
        ),
        _small_variant(
            "v3",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/1"),
            ],
            gene_id="GENE1_ID",
        ),
    ]

    pairs = _compound_het_pairs(
        records,
        people=one_sample_people(["PROBAND"], ["MOM", "DAD", "SIB"]),
    )

    assert {frozenset((pair.left.variant_id, pair.right.variant_id)) for pair in pairs} == {
        frozenset({"v1", "v2"})
    }


def test_recessive_inheritance_keeps_homozygous_and_compound_het_variants() -> None:
    records = [
        _small_variant(
            "v1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
            ],
        ),
        _small_variant(
            "v2",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
            ],
        ),
        _small_variant(
            "v4",
            "GENE2",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/1"),
            ],
        ),
    ]

    filtered = _inheritance_filter_records(
        records,
        inheritance="recessive",
        people=one_sample_people(["PROBAND"], ["MOM", "DAD"]),
    )

    assert [record.variant_id for record in filtered] == ["v1", "v2", "v4"]


def test_normalize_small_variant_inheritance_supports_coga_like_aliases() -> None:
    assert _normalize_small_variant_inheritance("de novo dominant") == "de_novo_dominant"
    assert _normalize_small_variant_inheritance("dominant") == "de_novo_dominant"
    assert _normalize_small_variant_inheritance("recessive_hom") == "recessive_homozygous"
    assert _normalize_small_variant_inheritance("compound heterozygous") == "compound_het"
    assert _normalize_small_variant_inheritance("xlinked") == "x_linked"


def test_de_novo_dominant_and_x_linked_inheritance_filters() -> None:
    records = [
        _small_variant(
            "dom-1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/0"),
            ],
        ),
        _small_variant(
            "dom-2",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
            ],
        ),
        _small_variant(
            "x-1",
            "GENE2",
            chr="X",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
                _small_call("SIB", "0/1"),
            ],
        ),
        _small_variant(
            "x-2",
            "GENE2",
            chr="X",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/1"),
            ],
        ),
    ]
    sample_rows = [
        {"sample_id": "PROBAND", "role": "proband", "clinical_status": "affected", "sex": "male"},
        {"sample_id": "MOM", "role": "mother", "clinical_status": "unknown", "sex": "female"},
        {"sample_id": "DAD", "role": "father", "clinical_status": "unknown", "sex": "male"},
        {"sample_id": "SIB", "role": "sibling", "clinical_status": "unknown", "sex": "female"},
    ]

    dominant_filtered = _inheritance_filter_records(
        records,
        inheritance="de_novo_dominant",
        people=one_sample_people(["PROBAND"], ["MOM", "DAD", "SIB"]),
        sample_rows=sample_rows,
    )
    assert [record.variant_id for record in dominant_filtered] == ["dom-1"]

    x_linked_filtered = _inheritance_filter_records(
        records,
        inheritance="x_linked",
        people=one_sample_people(["PROBAND"], ["MOM", "DAD", "SIB"]),
        sample_rows=sample_rows,
    )
    assert [record.variant_id for record in x_linked_filtered] == ["x-1"]


@pytest.mark.asyncio
async def test_get_family_small_variants_page_applies_compound_het_inheritance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetch_kwargs: list[dict[str, object]] = []
    records = [
        _small_variant(
            "v1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
                _small_call("SIB", "0/1"),
            ],
        ),
        _small_variant(
            "v2",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/0"),
            ],
        ),
        _small_variant(
            "v3",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/1"),
            ],
        ),
    ]

    async def fake_fetch_small_variant_rows(_context, filters, **_kwargs):
        fetch_kwargs.append(dict(_kwargs))
        return _inheritance_filter_records(
            records,
            inheritance=filters.inheritance,
            people=one_sample_people(["PROBAND"], ["MOM", "DAD", "SIB"]),
            sample_rows=_family_context().sample_rows,
        )

    async def fake_list_matching_review_ids(*_args, **_kwargs):
        return []

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_list_matching_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="compound_het",
    )

    assert page.total == 1
    assert page.variants == []
    assert len(page.variant_groups) == 1
    assert page.variant_groups[0].gene == "GENE1"
    assert [str(variant.id) for variant in page.variant_groups[0].variants] == ["v1", "v2"]
    assert fetch_kwargs[0]["limit"] == 1251


@pytest.mark.asyncio
async def test_get_family_small_variants_page_returns_pair_groups_and_singletons_for_recessive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _small_variant(
            "v1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
            ],
        ),
        _small_variant(
            "v2",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/1"),
            ],
        ),
        _small_variant(
            "v3",
            "GENE2",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/1"),
            ],
        ),
    ]

    async def fake_fetch_small_variant_rows(*_args, **kwargs):
        excluded_ids = set(kwargs.get("exclude_variant_ids") or [])
        rows = [record for record in records if record.variant_id not in excluded_ids]
        # With the modes each fits, as the SQL gives them when asked.
        return flag(rows, **members_of(_args[0])) if kwargs.get("segregation_flags") else rows

    async def fake_list_matching_review_ids(*_args, **_kwargs):
        return []

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_list_matching_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="recessive",
    )

    assert page.total == 2
    assert len(page.variant_groups) == 1
    assert [str(variant.id) for variant in page.variant_groups[0].variants] == ["v1", "v2"]
    assert [str(variant.id) for variant in page.variants] == ["v3"]


@pytest.mark.asyncio
async def test_the_grouped_view_lists_every_variant_with_the_compound_het_pairs_by_gene(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "All, compound het grouped": v1 (maternal) and v2 (paternal) pair in GENE1 and are one
    # result. Every other variant the filters keep is listed on its own: v3, homozygous; v4,
    # the only variant of GENE3; v5, in GENE1 but carried by the father as well, so it pairs
    # with neither; v6, which the proband does not carry.
    records = [
        _small_variant(
            "v1", "GENE1", start=100,
            calls=[_small_call("PROBAND", "0/1"), _small_call("MOM", "0/1"), _small_call("DAD", "0/0")],
        ),
        _small_variant(
            "v2", "GENE1", start=200,
            calls=[_small_call("PROBAND", "0/1"), _small_call("MOM", "0/0"), _small_call("DAD", "0/1")],
        ),
        _small_variant(
            "v3", "GENE2", start=300,
            calls=[_small_call("PROBAND", "1/1"), _small_call("MOM", "0/1"), _small_call("DAD", "0/1")],
        ),
        _small_variant(
            "v4", "GENE3", start=400,
            calls=[_small_call("PROBAND", "0/1"), _small_call("MOM", "0/1"), _small_call("DAD", "0/0")],
        ),
        _small_variant(
            "v5", "GENE1", start=150,
            calls=[_small_call("PROBAND", "0/1"), _small_call("MOM", "0/1"), _small_call("DAD", "0/1")],
        ),
        _small_variant(
            "v6", "GENE4", start=500,
            calls=[_small_call("PROBAND", "0/0"), _small_call("MOM", "0/1"), _small_call("DAD", "0/0")],
        ),
    ]
    fetch_kwargs: list[dict[str, object]] = []

    async def fake_fetch_small_variant_rows(*_args, **kwargs):
        fetch_kwargs.append(kwargs)
        return list(records)

    async def fake_empty(*_args, **_kwargs):
        return {}

    async def fake_no_ids(*_args, **_kwargs):
        return []

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_no_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map", fake_empty
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", fake_empty
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="all_compound_het_grouped",
    )

    assert page.total == 5
    assert [group.group_type for group in page.variant_groups] == ["compound_het"]
    assert [str(variant.id) for variant in page.variant_groups[0].variants] == ["v1", "v2"]
    assert [str(variant.id) for variant in page.variants] == ["v5", "v3", "v4", "v6"]
    # Read as the compound-het search reads: a capped candidate window, no segregation flags.
    assert fetch_kwargs[0]["limit"] == 1251
    assert not fetch_kwargs[0].get("segregation_flags")


@pytest.mark.asyncio
async def test_get_family_small_variants_page_supports_coga_like_inheritance_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _small_variant(
            "dom-1",
            "GENE1",
            calls=[
                _small_call("PROBAND", "0/1"),
                _small_call("MOM", "0/0"),
                _small_call("DAD", "0/0"),
                _small_call("SIB", "0/0"),
            ],
        ),
        _small_variant(
            "x-1",
            "GENE2",
            chr="X",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/0"),
                _small_call("SIB", "0/1"),
            ],
        ),
        _small_variant(
            "hom-1",
            "GENE3",
            calls=[
                _small_call("PROBAND", "1/1"),
                _small_call("MOM", "0/1"),
                _small_call("DAD", "0/1"),
                _small_call("SIB", "0/1"),
            ],
        ),
    ]

    async def fake_fetch_small_variant_rows(_context, filters, **_kwargs):
        return _inheritance_filter_records(
            records,
            inheritance=filters.inheritance,
            people=one_sample_people(["PROBAND"], ["MOM", "DAD", "SIB"]),
            sample_rows=_family_context().sample_rows,
        )

    async def fake_list_matching_review_ids(*_args, **_kwargs):
        return []

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    async def fake_count_small_variant_rows_bounded(_context, filters, **_kwargs):
        rows = await fake_fetch_small_variant_rows(_context, filters)
        return len(rows), False

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_gene_total",
        gene_total_from(fake_fetch_small_variant_rows),
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_list_matching_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded",
        fake_count_small_variant_rows_bounded,
    )

    page_dominant = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="de_novo_dominant",
    )
    assert [str(variant.id) for variant in page_dominant.variants] == ["dom-1"]
    assert page_dominant.variant_groups == []

    page_x_linked = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="x_linked",
    )
    assert [str(variant.id) for variant in page_x_linked.variants] == ["x-1"]
    assert page_x_linked.variant_groups == []

    page_recessive_hom = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="recessive_homozygous",
    )
    assert [str(variant.id) for variant in page_recessive_hom.variants] == ["hom-1"]
    assert page_recessive_hom.variant_groups == []


_COMPOUND_HET_PAIR_CALLS_A = [
    _small_call("PROBAND", "0/1"),
    _small_call("MOM", "0/1"),
    _small_call("DAD", "0/0"),
    _small_call("SIB", "0/1"),
]
_COMPOUND_HET_PAIR_CALLS_B = [
    _small_call("PROBAND", "0/1"),
    _small_call("MOM", "0/0"),
    _small_call("DAD", "0/1"),
    _small_call("SIB", "0/0"),
]


@pytest.mark.asyncio
async def test_get_family_small_variants_page_excludes_review_tags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _small_variant("v1", "GENE1", calls=[_small_call("PROBAND", "0/1")]),
        _small_variant("v2", "GENE2", calls=[_small_call("PROBAND", "0/1")]),
        _small_variant("v3", "GENE3", calls=[_small_call("PROBAND", "0/1")]),
    ]

    async def fake_fetch_small_variant_rows(*_args, **kwargs):
        excluded_ids = set(kwargs.get("exclude_variant_ids") or [])
        return [record for record in records if record.variant_id not in excluded_ids]

    async def fake_list_matching_review_ids(*_args, **kwargs):
        if kwargs.get("tags") == ["excluded"]:
            return {"v2"}
        return set()

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    async def fake_count_small_variant_rows_bounded(*_args, **_kwargs):
        return 2, False

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_gene_total",
        gene_total_from(fake_fetch_small_variant_rows),
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_list_matching_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )
    patch_family_variant_name(monkeypatch, "_count_small_variant_rows_bounded",
        fake_count_small_variant_rows_bounded,
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        exclude_review_tags=["excluded"],
    )

    assert page.total == 2
    assert [str(variant.id) for variant in page.variants] == ["v1", "v3"]


@pytest.mark.asyncio
async def test_small_variant_track_mode_samples_across_filtered_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _small_variant(
            f"v{index}",
            "GENE1",
            calls=[_small_call("PROBAND", "0/1")],
            start=index,
        )
        for index in range(10)
    ]

    async def fake_fetch_small_variant_rows(*_args, **_kwargs):
        return records

    async def fake_list_matching_review_ids(*_args, **_kwargs):
        return []

    async def fake_get_review_map(*_args, **_kwargs):
        return {}

    async def fake_get_metric_map(*_args, **_kwargs):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows",
        fake_fetch_small_variant_rows,
    )
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids",
        fake_list_matching_review_ids,
    )
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map",
        fake_get_review_map,
    )
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map",
        fake_get_metric_map,
    )
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list
    )

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=5,
        track_mode=True,
    )

    assert page.total == 0
    assert [str(variant.id) for variant in page.variants] == ["v0", "v2", "v4", "v6", "v9"]


def test_small_panel_filter_keeps_the_regions_of_large_gene_panels():
    """A large gene panel (e.g. the Mendeliome) keeps a variant in one of its regions as
    well as one annotated with one of its genes (owner decision 2026-10-14): it was matched
    on gene symbols alone above 1,000 regions. Its regions go in as one array per bound,
    bound once, not one parameter or condition per region."""
    from backend.app.services.small_variant_locus_filters import _small_panel_filter_condition
    from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region

    context = _family_context()
    filters = SmallVariantQueryFilters(page=1, page_size=100)
    regions = tuple(Region(chr="chr1", start=i * 100, end=i * 100 + 50) for i in range(1_005))
    params: dict = {}
    condition = _small_panel_filter_condition(
        context,
        filters,
        PanelFilterConstraints(genes=("BRCA1", "TP53"), regions=regions),
        params=params,
    )
    assert condition is not None
    assert condition.count("%(panel_region_chromosomes)s") == 1
    assert len(params["panel_region_chromosomes"]) == 1_005
    assert not any(key.startswith("panel_region_chromosomes_") for key in params)
    # Gene matching is still present.
    assert any(key.startswith("panel_gene") for key in params)


def test_small_panel_filter_keeps_regions_for_normal_panels():
    from backend.app.services.small_variant_locus_filters import _small_panel_filter_condition
    from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region

    context = _family_context()
    filters = SmallVariantQueryFilters(page=1, page_size=100)
    params: dict = {}
    condition = _small_panel_filter_condition(
        context,
        filters,
        PanelFilterConstraints(
            genes=("BRCA1",),
            regions=(Region(chr="chr17", start=43044295, end=43125483),),
        ),
        params=params,
    )
    assert condition is not None
    # A normal-sized panel still inlines its regions.
    assert any(key.startswith("panel_region") for key in params)


@pytest.mark.asyncio
async def test_prioritized_small_variants_tie_order_is_deterministic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two variants that score identically must rank in a fully-determined,
    # fetch-order-independent order (the rank is frozen into the cache/report). The
    # str(v.id) tiebreaker makes the order total regardless of the fetch order.
    calls = [_small_call("PROBAND", "0/1")]
    rec_a = _small_variant("1-100-A-G", "GENE1", calls=calls, start=100)
    rec_b = _small_variant("1-200-A-G", "GENE1", calls=calls, start=200)


    async def _no_hpo(*_a, **_k):
        return (set(), {})

    async def _hashes(*_a, **_k):
        return ("inputs-hash", "base-hash")

    async def _none(*_a, **_k):
        return None

    async def _empty(*_a, **_k):
        return {}

    async def _version(*_a, **_k):
        return "1:1"

    async def _run(order):
        async def _fetch(*_a, **_k):
            return list(order)

        patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
        patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", _version)
        patch_family_variant_name(monkeypatch, "compute_ranking_hashes", _hashes)
        patch_family_variant_name(monkeypatch, "get_cached_ranking", _none)
        patch_family_variant_name(monkeypatch, "_serve_subpanel_from_superset", _none)
        patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch)
        patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", _empty)
        patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)
        patch_family_variant_name(monkeypatch, "_segregation_modes_by_variant", lambda *a, **k: {})
        patch_family_variant_name(monkeypatch, "canonical_filters", lambda *a, **k: {})
        patch_family_variant_name(monkeypatch, "store_ranking", _none)
        patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", _none)
        page = await _prioritized_small_variants_page(
            None,  # type: ignore[arg-type]
            context=_family_context(),
            filters=SmallVariantQueryFilters(page=1, page_size=50),
            page=1,
            page_size=50,
            panel_constraints=PanelFilterConstraints(),
            review_variant_ids=None,
            excluded_review_variant_ids=set(),
            include_review_filter_active=False,
            include_regions=[],
            exclude_regions=[],
            exclude_gene_regions=[],
            exclude_gene_terms=[],
            small_variant_summary=None,
            second_hits=NO_SVS,
        )
        return [str(variant.id) for variant in page.variants]

    forward = await _run([rec_a, rec_b])
    reverse_ = await _run([rec_b, rec_a])
    # Determinism: identical scores resolve to the same order regardless of fetch order.
    assert forward == reverse_
    # reverse=True applies to the whole key tuple, so equal-score ties order by
    # DESCENDING variant id.
    assert forward == ["1-200-A-G", "1-100-A-G"]


@pytest.mark.asyncio
async def test_prioritized_ranking_cache_misses_after_the_family_variant_data_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The ranking cache is keyed on the family's storage-level data version, so a
    # write that no import path invalidates (a direct upload, an admin delete) cannot
    # leave the prioritised view serving a ranking over the old variants. Drives
    # the real hash computation against an in-memory cache.
    from backend.app.services import variant_ranking_cache as vrc

    calls = [_small_call("PROBAND", "0/1")]
    rec_a = _small_variant("1-100-A-G", "GENE1", calls=calls, start=100)
    rec_b = _small_variant("1-200-A-G", "GENE2", calls=calls, start=200)
    data = {"version": "1:111", "records": [rec_a]}
    cache: dict[str, dict] = {}


    async def _no_hpo(*_a, **_k):
        return (set(), {})

    async def _version(*_a, **_k):
        return data["version"]

    async def _fetch(*_a, include_variant_ids=None, **_k):
        records = list(data["records"])
        if include_variant_ids is not None:
            wanted = {str(variant_id) for variant_id in include_variant_ids}
            records = [record for record in records if record.variant_id in wanted]
        return records

    async def _get_cached(_session, *, family_uuid, inputs_hash):
        return cache.get(inputs_hash)

    async def _store(_session, *, inputs_hash, total, ranking, **_k):
        cache[inputs_hash] = {
            "total": total,
            "total_is_estimated": False,
            "ranking_truncated": False,
            "ranking": ranking,
            "computed_at": None,
        }

    async def _none(*_a, **_k):
        return None

    async def _empty(*_a, **_k):
        return {}

    async def _ped(*_a, **_k):
        return {"structure_hash": "ped-1"}

    async def _refs(*_a, **_k):
        return {"hpo_release": "2026-04-01", "gene_info_updated_at": "2026-06-08"}

    monkeypatch.setattr(vrc, "_pedigree_signature", _ped)
    monkeypatch.setattr(vrc, "_panel_version", _none)
    monkeypatch.setattr(vrc, "_monarch_release", _none)
    monkeypatch.setattr(vrc, "_reference_versions", _refs)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", _version)
    patch_family_variant_name(monkeypatch, "get_cached_ranking", _get_cached)
    patch_family_variant_name(monkeypatch, "store_ranking", _store)
    patch_family_variant_name(monkeypatch, "_serve_subpanel_from_superset", _none)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", _empty)
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)
    patch_family_variant_name(monkeypatch, "_segregation_modes_by_variant", lambda *a, **k: {})
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", _none)

    async def _open():
        return await _prioritized_small_variants_page(
            None,  # type: ignore[arg-type]
            context=_family_context(),
            filters=SmallVariantQueryFilters(page=1, page_size=50),
            page=1,
            page_size=50,
            panel_constraints=PanelFilterConstraints(),
            review_variant_ids=None,
            excluded_review_variant_ids=set(),
            include_review_filter_active=False,
            include_regions=[],
            exclude_regions=[],
            exclude_gene_regions=[],
            exclude_gene_terms=[],
            small_variant_summary=None,
            second_hits=NO_SVS,
        )

    first = await _open()
    assert first.ranking_cached is False
    assert [str(variant.id) for variant in first.variants] == ["1-100-A-G"]
    assert (first.variant_total, first.gene_total) == (1, 1)

    again = await _open()
    assert again.ranking_cached is True
    # Served from the cache, its genes counted from what the ranking recorded.
    assert (again.variant_total, again.gene_total) == (1, 1)

    # New variant data under the SAME data version: the cached order still wins, which shows
    # the version is what invalidates.
    data["records"] = [rec_a, rec_b]
    stale = await _open()
    assert stale.ranking_cached is True
    assert [str(variant.id) for variant in stale.variants] == ["1-100-A-G"]

    # The storage write moves the version: the next open recomputes and ranks both.
    data["version"] = "2:222"
    fresh = await _open()
    assert fresh.ranking_cached is False
    assert sorted(str(variant.id) for variant in fresh.variants) == ["1-100-A-G", "1-200-A-G"]


def _cached_priority(score: float, **fields) -> dict:
    return {
        "combined_score": score,
        "variant_score": score,
        "pathogenicity_score": score,
        "frequency_score": 1.0,
        "segregation_weight": 1.0,
        "segregation_modes": [],
        **fields,
    }


def _ranked_entry(variant_id: str, score: float, rank: int, gene_keys: list[list[str]]) -> dict:
    """A cached ranking's entry of a search that keeps each variant for its own record."""
    return {
        "variant_id": variant_id,
        "priority": _cached_priority(score, rank=rank),
        "gene_keys": gene_keys,
        "items": [f"variant:{variant_id}"],
    }


def test_a_cached_ranking_narrowed_to_some_variants_numbers_them_from_one() -> None:
    ranking = [
        {"variant_id": "1-100-A-G", "priority": _cached_priority(0.9, rank=1)},
        {"variant_id": "1-150-C-T", "priority": _cached_priority(0.8, rank=2)},
        {"variant_id": "1-200-A-G", "priority": _cached_priority(0.7, rank=3)},
    ]
    records = [types.SimpleNamespace(variant_id="1-200-A-G"), types.SimpleNamespace(variant_id="1-100-A-G")]

    priorities = clickhouse_family_ranking._priorities_from_ranking(ranking, records, {})
    assert priorities is not None
    assert {variant_id: (p.rank, p.combined_score) for variant_id, p in priorities.items()} == {
        "1-100-A-G": (1, 0.9),
        "1-200-A-G": (2, 0.7),
    }


@pytest.mark.parametrize(
    "ranking",
    [
        "not a ranking",
        {"variant_id": "1-100-A-G", "priority": _cached_priority(0.9)},
        # The variant listed twice, its first entry's priority no record of one.
        [
            {"variant_id": "1-100-A-G", "priority": "high"},
            {"variant_id": "1-100-A-G", "priority": _cached_priority(0.9)},
        ],
        # A priority the response model refuses.
        [{"variant_id": "1-100-A-G", "priority": _cached_priority("high")}],
    ],
    ids=["text-that-is-no-json", "no-list", "priority-no-record", "priority-refused"],
)
def test_a_cached_ranking_that_cannot_be_read_is_never_served(ranking) -> None:
    # A bad cached blob falls back to a live computation: the caller computes the ranking
    # again rather than show priorities nobody computed for these variants.
    records = [types.SimpleNamespace(variant_id="1-100-A-G")]
    assert clickhouse_family_ranking._priorities_from_ranking(ranking, records, {}) is None


async def _serve_from_cache(
    monkeypatch: pytest.MonkeyPatch, cached: dict, records: list, rank_by: str = "combined_score"
) -> tuple:
    """The page ``_serve_ranking_from_cache`` builds from ``cached`` in the order ``rank_by``,
    the family's stored records being ``records``; and the variant ids it fetched, per fetch."""
    fetched: list[list[str]] = []

    async def _fetch(_context, _filters, *, include_variant_ids=None, **_k):
        fetched.append(list(include_variant_ids))
        return [record for record in records if record.variant_id in set(include_variant_ids)]

    async def _no_review_state(*_a, **_k):
        return None

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", _no_review_state)
    page = await clickhouse_family_ranking._serve_ranking_from_cache(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=SmallVariantQueryFilters(page=1, page_size=50),
        cached=cached,
        page=1,
        page_size=50,
        rank_by=rank_by,  # type: ignore[arg-type]
        pairing=False,
        small_variant_summary=None,
        second_hits=NO_SVS,
    )
    return page, fetched


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["glimpse2", None])
async def test_a_cached_ranking_fetches_its_variants_in_the_searchs_own_callset(
    monkeypatch: pytest.MonkeyPatch, source: str | None
) -> None:
    # An imputed callset's call of a variant shares its key with another callset's: fetched
    # with no callset, the page of an imputed search lost its variants and showed another
    # callset's genotypes. A search of no callset fetches as the plain page does.
    fetched_sources: list[str | None] = []

    async def _fetch(_context, filters, *, include_variant_ids=None, **_k):
        fetched_sources.append(filters.source)
        return []

    async def _no_review_state(*_a, **_k):
        return None

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_hydrate_small_variant_outs", _no_review_state)
    ranking = [_ranked_entry("1-100-A-G", 0.9, 1, [["gene", "GENE1"]])]
    await clickhouse_family_ranking._serve_ranking_from_cache(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=SmallVariantQueryFilters(page=1, page_size=50, source=source),
        cached={"ranking": ranking, "total": 1},
        page=1,
        page_size=50,
        rank_by="combined_score",
        pairing=False,
        small_variant_summary=None,
        second_hits=NO_SVS,
    )

    assert fetched_sources == [source]


_RANKING_OF_THREE = [
    _ranked_entry("1-100-A-G", 0.9, 1, [["gene", "GENE1"]]),
    _ranked_entry("1-150-C-T", 0.8, 2, [["gene", "GENE1"]]),
    _ranked_entry("1-200-A-G", 0.7, 3, [["gene_id", "ENSG00000000002"], ["gene", "GENE2"]]),
]


@pytest.mark.asyncio
async def test_a_cached_ranking_serves_its_order_over_records_fetched_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = [_small_call("PROBAND", "0/1")]
    stored = [
        _small_variant("1-200-A-G", "GENE2", calls=calls, start=200),
        _small_variant("1-150-C-T", "GENE1", calls=calls, start=150),
        _small_variant("1-100-A-G", "GENE1", calls=calls, start=100),
    ]

    page, fetched = await _serve_from_cache(
        monkeypatch, {"ranking": _RANKING_OF_THREE, "total": 3}, stored
    )

    # The page's records are fetched fresh, by id, in the cached order.
    assert fetched == [["1-100-A-G", "1-150-C-T", "1-200-A-G"]]
    assert [(str(variant.id), variant.priority.combined_score) for variant in page.variants] == [
        ("1-100-A-G", 0.9),
        ("1-150-C-T", 0.8),
        ("1-200-A-G", 0.7),
    ]
    assert (page.total, page.ranking_cached, page.ranking_truncated) == (3, True, False)
    # The variants the ranking holds and their genes, as it recorded what each is matched by.
    assert (page.variant_total, page.gene_total) == (3, 2)


@pytest.mark.asyncio
async def test_a_cached_ranking_whose_page_lost_a_variant_is_computed_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # A ranked variant no longer stored is not shown from the cache, and its page is not
    # served without it: the caller computes the ranking live.
    calls = [_small_call("PROBAND", "0/1")]
    stored = [
        _small_variant("1-200-A-G", "GENE2", calls=calls, start=200),
        _small_variant("1-100-A-G", "GENE1", calls=calls, start=100),
    ]

    page, _fetched = await _serve_from_cache(monkeypatch, {"ranking": _RANKING_OF_THREE, "total": 3}, stored)

    assert page is None


@pytest.mark.asyncio
@pytest.mark.parametrize("rank_by", ["combined_score", "variant_score"])
@pytest.mark.parametrize(
    "cached",
    [
        {"ranking": "not a ranking", "total": 1},
        {"ranking": [{"variant_id": "1-100-A-G", "priority": _cached_priority("high")}], "total": 1},
        {"ranking": {"variant_id": "1-100-A-G", "priority": _cached_priority(0.9)}, "total": 1},
    ],
    ids=["text-that-is-no-json", "priority-refused", "no-list"],
)
async def test_a_cached_ranking_the_page_cannot_be_built_from_is_computed_again(
    monkeypatch: pytest.MonkeyPatch, cached: dict, rank_by: str
) -> None:
    # None: the caller computes the ranking live rather than serve a page nobody ranked,
    # in either order.
    stored = [_small_variant("1-100-A-G", "GENE1", calls=[_small_call("PROBAND", "0/1")])]

    page, _fetched = await _serve_from_cache(monkeypatch, cached, stored, rank_by)

    assert page is None


@pytest.mark.asyncio
async def test_a_cached_ranking_is_served_in_the_variant_score_order(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = [_small_call("PROBAND", "0/1")]
    stored = [
        _small_variant(variant_id, "GENE1", calls=calls, start=int(variant_id.split("-")[1]))
        for variant_id in ("1-100-A-G", "1-200-A-G", "1-300-A-G", "1-400-A-G")
    ]
    # Cached in the combined order. By the variant score 1-300 leads; 1-100 and 1-400 tie on
    # it, and the better combined score goes first.
    ranking = [
        {
            "variant_id": variant_id,
            "priority": _cached_priority(combined, variant_score=variant, rank=rank),
            "gene_keys": [["gene", "GENE1"]],
            "items": [f"variant:{variant_id}"],
        }
        for variant_id, combined, variant, rank in [
            ("1-100-A-G", 0.9, 0.4, 1),
            ("1-200-A-G", 0.8, 0.2, 2),
            ("1-300-A-G", 0.5, 0.9, 3),
            ("1-400-A-G", 0.3, 0.4, 4),
        ]
    ]

    page, fetched = await _serve_from_cache(
        monkeypatch, {"ranking": ranking, "total": 4}, stored, "variant_score"
    )

    assert fetched == [["1-300-A-G", "1-100-A-G", "1-400-A-G", "1-200-A-G"]]
    assert [(str(v.id), v.priority.rank, v.priority.variant_score, v.priority.combined_score) for v in page.variants] == [
        ("1-300-A-G", 1, 0.9, 0.5),
        ("1-100-A-G", 2, 0.4, 0.9),
        ("1-400-A-G", 3, 0.4, 0.3),
        ("1-200-A-G", 4, 0.2, 0.8),
    ]
    assert (page.total, page.ranking_cached) == (4, True)


def test_priorities_in_the_variant_score_order_leave_the_cached_ones_as_they_were() -> None:
    priorities = {
        variant_id: VariantPriorityOut.model_validate(_cached_priority(combined, variant_score=variant, rank=rank))
        for variant_id, combined, variant, rank in [
            ("1-100-A-G", 0.9, 0.4, 1),
            ("1-200-A-G", 0.5, 0.9, 2),
            ("1-300-A-G", 0.4, 0.4, 3),
            ("1-150-A-G", 0.4, 0.4, 4),
        ]
    }

    ordered = clickhouse_family_ranking._priorities_in_order(priorities, "variant_score")

    # The variant score, then the combined score, then the variant id, highest first, as the
    # combined order breaks its ties.
    assert [(variant_id, p.rank) for variant_id, p in ordered.items()] == [
        ("1-200-A-G", 1),
        ("1-100-A-G", 2),
        ("1-300-A-G", 3),
        ("1-150-A-G", 4),
    ]
    # The ranking computed (and cached) in the combined order keeps its order and ranks.
    assert [(variant_id, p.rank) for variant_id, p in priorities.items()] == [
        ("1-100-A-G", 1),
        ("1-200-A-G", 2),
        ("1-300-A-G", 3),
        ("1-150-A-G", 4),
    ]
    assert clickhouse_family_ranking._priorities_in_order(priorities, "combined_score") is priorities


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    ["a panel with neither genes nor regions", "a gene filter that names nothing", "a review selection matching nothing"],
)
async def test_a_prioritised_sv_search_that_can_keep_nothing_reads_no_svs(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    async def _panel(_session, filters, _context):
        # The panel the search names holds neither genes nor regions; no panel without one.
        return PanelFilterConstraints() if filters.panel_id else None

    async def _no_reviews(*_a, **_k):
        return set()

    async def _unread(*_a, **_k):
        raise AssertionError("an SV search that can keep nothing reads no SVs")

    patch_family_variant_name(monkeypatch, "_structural_search_panel", _panel)
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _no_reviews)
    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _unread)
    filters = {
        "a panel with neither genes nor regions": {"panel_id": "panel-1"},
        "a gene filter that names nothing": {"gene": ","},
        "a review selection matching nothing": {"review_tags": ["report"]},
    }[case]

    page = await _prioritized_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=StructuralVariantQueryFilters(page=1, page_size=50, **filters),
        page=1,
        page_size=50,
        selected_samples=["PROBAND"],
        gene=PanelFilterConstraints() if case == "a gene filter that names nothing" else None,
    )

    assert (page.total, page.variants) == (0, [])


@pytest.mark.asyncio
async def test_prioritized_structural_variants_tie_order_is_deterministic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # SV path: two SVs that score identically must rank in a fully-determined,
    # fetch-order-independent order via the item[0].variant_id tiebreaker.
    def _sv(variant_id: str, *, start: int) -> StructuralVariantRecord:
        return StructuralVariantRecord(
            variant_key=None,
            variant_id=variant_id,
            chr="1",
            start=start,
            end=start + 100,
            sv_type="DEL",
            source="sniffles",
            remote_chr=None,
            remote_start=None,
            remote_end=None,
            sv_len=-100,
            filters=["PASS"],
            gene_symbols=["GENE1"],
            annotations=[{}],
            calls=[
                StructuralVariantCall(
                    sample="PROBAND",
                    gt="0/1",
                    qual=None,
                    read_support=None,
                    filter="PASS",
                )
            ],
        )

    rec_a = _sv("sv-100", start=100)
    rec_b = _sv("sv-200", start=200)


    async def _no_hpo(*_a, **_k):
        return (set(), {})

    async def _empty_set(*_a, **_k):
        return set()

    async def _empty(*_a, **_k):
        return {}

    async def _run(order):
        async def _fetch(*_a, **_k):
            return list(order)

        patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _fetch)
        patch_family_variant_name(monkeypatch, "_structural_record_matches", lambda *a, **k: True)
        patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
        patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _empty_set)
        patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", _empty)
        count_embryos_of(monkeypatch)
        patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", _empty)
        place_svs_in_genes(monkeypatch, {})
        page = await _prioritized_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=_family_context(),
            filters=StructuralVariantQueryFilters(page=1, page_size=50),
            page=1,
            page_size=50,
            selected_samples=["PROBAND"],
            gene=None,
        )
        return [str(variant.id) for variant in page.variants]

    forward = await _run([rec_a, rec_b])
    reverse_ = await _run([rec_b, rec_a])
    assert forward == reverse_
    # reverse=True -> equal-score ties order by DESCENDING variant id.
    assert forward == ["sv-200", "sv-100"]


def _reported_sv(variant_id: str, *, start: int) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=start + 100,
        sv_type="DEL",
        source="sniffles",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-100,
        filters=["PASS"],
        gene_symbols=["GENE1"],
        annotations=[{}],
        calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=None, read_support=None, filter="PASS")],
    )


def _callset_fetch(records: list[StructuralVariantRecord], seen: list[dict]):
    """A fake of ``_fetch_structural_variant_rows`` that answers as its SQL does: the review
    selection and exclusion narrow the rows, and only then does ``limit`` cut them, in
    callset order."""

    async def _fetch(_context, _filters, *, limit=None, offset=0, **kwargs):
        seen.append(kwargs)
        include = kwargs.get("include_variant_ids")
        excluded = set(kwargs.get("exclude_variant_ids") or ())
        rows = [
            record
            for record in records
            if (include is None or record.variant_id in include) and record.variant_id not in excluded
        ][offset:]
        return rows if limit is None else rows[:limit]

    return _fetch


@pytest.mark.asyncio
@pytest.mark.parametrize("prioritize", [False, True])
async def test_a_reported_sv_beyond_the_candidate_cap_is_still_found(
    monkeypatch: pytest.MonkeyPatch, prioritize: bool
) -> None:
    # The report lists its SVs with a review-tag search. The selection narrows that search's
    # read, so the cap bounds the reported SVs, not the callset: a read of the callset's first
    # rows up to the candidate cap, the reviewed ones kept only then, would miss a reported SV
    # past the cap.
    patch_family_variant_name(monkeypatch, "_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP", 2)
    callset = [_reported_sv(f"sv-{index}", start=index * 1000) for index in range(1, 6)]
    seen: list[dict] = []

    async def _reported(_session, *, family_uuid, scope, classifications=None, tags=None, has_notes=False):
        return {"sv-5"} if tags == ["report"] else set()

    async def _empty(*_a, **_k):
        return {}

    async def _no_hpo(*_a, **_k):
        return (set(), {})

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _callset_fetch(callset, seen))
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _reported)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", _empty)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", _empty)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
    # The assembly holds no transcripts, for the page and for the ranking.
    place_svs_in_genes(monkeypatch, {})

    page = await get_family_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=500,
        filters=StructuralVariantQueryFilters(page=1, page_size=500, review_tags=["report"]),
        prioritize=prioritize,
    )

    assert [str(variant.id) for variant in page.variants] == ["sv-5"]
    assert page.total == 1
    assert page.candidates_capped is False
    assert page.ranking_truncated is False
    assert seen and seen[0]["include_variant_ids"] == {"sv-5"}


@pytest.mark.asyncio
async def test_an_sv_search_without_a_review_selection_reads_the_whole_callset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict] = []

    async def _none(*_a, **_k):
        return set()

    async def _empty(*_a, **_k):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows",
        _callset_fetch([_reported_sv("sv-1", start=1000)], seen),
    )
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _none)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", _empty)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", _empty)
    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations", _empty)
    no_clinical_cnv_knowledgebase(monkeypatch)

    # A Python-side filter (the type) keeps the search off the native page; no review
    # selection means no id restriction in SQL.
    page = await get_family_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        filters=StructuralVariantQueryFilters(page=1, page_size=50, variant_type="DEL"),
    )

    assert [str(variant.id) for variant in page.variants] == ["sv-1"]
    # No transcripts place this SV: its gene count is not known, and the CNV classification
    # suggests neither gene content nor gene count.
    assert page.variants[0].gene_count is None
    assert seen[0]["include_variant_ids"] is None
    assert not seen[0]["exclude_variant_ids"]


def test_clamp_small_variant_page_bounds_deep_offset() -> None:
    from backend.app.services.clickhouse_variant_queries import _clamp_small_variant_page, _page_offset
    from backend.app.services.variant_query_common import _SMALL_COUNT_LIMIT

    # A huge page is clamped so the resulting OFFSET stays bounded (no deep scan+skip);
    # the total is capped at _SMALL_COUNT_LIMIT, so nothing real is lost.
    clamped = _clamp_small_variant_page(10_000_000, 100)
    assert clamped < 10_000_000
    assert _page_offset(clamped, 100) <= _SMALL_COUNT_LIMIT + 100

    # Real pages within the bounded total are preserved unchanged.
    assert _clamp_small_variant_page(1, 100) == 1
    assert _clamp_small_variant_page(5, 100) == 5

    # Degenerate inputs are handled: page < 1 floors to 1; page_size 0 yields no offset
    # anyway (so the page is left as-is).
    assert _clamp_small_variant_page(0, 100) == 1
    assert _clamp_small_variant_page(10_000_000, 0) == 10_000_000
    assert _page_offset(_clamp_small_variant_page(10_000_000, 0), 0) == 0


# --- A capped candidate read must mark the export truncated -------------------------
#
# Compound-het / recessive pairing and expanded carrier screening run in Python over a
# candidate window of at most _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS rows, however large the
# export cap. A match beyond the window is absent from the CSV, so the export reports itself
# truncated when the window is capped, not only at its own row cap.


def _patch_small_candidate_path(monkeypatch: pytest.MonkeyPatch, *, candidates: int) -> list[int | None]:
    pair = [
        _small_variant("v1", "GENE1", calls=_COMPOUND_HET_PAIR_CALLS_A, start=100),
        _small_variant("v2", "GENE1", calls=_COMPOUND_HET_PAIR_CALLS_B, start=200),
    ]
    filler_calls = [
        _small_call("PROBAND", "0/0"),
        _small_call("MOM", "0/1"),
        _small_call("DAD", "0/0"),
        _small_call("SIB", "0/0"),
    ]
    limits: list[int | None] = []

    async def fake_fetch(_context, _filters, **kwargs):
        limit = kwargs.get("limit")
        limits.append(limit)
        wanted = candidates if limit is None else min(candidates, limit)
        fillers = [
            _small_variant(f"f{i}", f"FILL{i}", calls=filler_calls, start=1_000 + i)
            for i in range(max(wanted - len(pair), 0))
        ]
        rows = [*pair, *fillers][:wanted]
        # With the modes each fits, as the SQL gives them when asked.
        return flag(rows, **members_of(_context)) if kwargs.get("segregation_flags") else rows

    async def _empty_list(*_a, **_k):
        return []

    async def _empty(*_a, **_k):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", fake_fetch)
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids", _empty_list)
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map", _empty)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", _empty)
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)
    return limits


@pytest.mark.asyncio
async def test_expanded_carrier_screening_keeps_each_partners_x_linked_variant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The search hands the family's assembly to the couple rule, so it can tell chrX
    # outside the pseudo-autosomal regions: MOM's DMD variant and DAD's OTC variant are
    # each a finding on their own (REQ-CARR-002), MOM's autosomal one is not.
    def _calls(**gts: str) -> list[SmallVariantCall]:
        return [_small_call(sample, gts.get(sample, "0/0")) for sample in ("PROBAND", "MOM", "DAD", "SIB")]

    records = [
        _small_variant("x-mom", "DMD", calls=_calls(MOM="0/1"), chr="X", start=31_000_000),
        _small_variant("x-dad", "OTC", calls=_calls(DAD="1"), chr="X", start=38_400_000),
        _small_variant("auto-mom", "CFTR", calls=_calls(MOM="0/1"), chr="7", start=117_500_000),
    ]

    async def fake_fetch(_context, _filters, **_kwargs):
        return list(records)

    async def _empty_list(*_a, **_k):
        return []

    async def _empty(*_a, **_k):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", fake_fetch)
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids", _empty_list)
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map", _empty)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", _empty)
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        expanded_carrier_screening=True,
    )

    # Each X-linked finding is its gene, carried by one partner alone.
    assert page.variants == []
    assert [
        (
            group.gene,
            [str(variant.id) for variant in group.variants],
            [partner.variant_ids for partner in group.partners],
            group.both_partners_carry,
            group.x_linked,
        )
        for group in page.variant_groups
        if group.group_type == "carrier_gene"
    ] == [
        ("DMD", ["x-mom"], [["x-mom"], []], False, True),
        ("OTC", ["x-dad"], [[], ["x-dad"]], False, True),
    ]
    assert page.total == 2


def test_the_gene_count_counts_each_variant_toward_its_cards_gene() -> None:
    # A variant counts toward the gene its card is headed by; variants matched to one gene by
    # its id or its symbol are one gene, a renamed gene among them, as the carrier screen
    # joins them; a variant without a gene counts toward none.
    calls = [_small_call("PROBAND", "0/1")]
    records = [
        _small_variant("a", "GENE1", calls=calls, gene_id="ENSG00000000001"),
        _small_variant("b", "GENE1", calls=calls),
        _small_variant("c", "OLDNAME1", calls=calls, gene_id="ENSG00000000001"),
        _small_variant("d", "GENE2", calls=calls),
        _small_variant("e", "", calls=calls),
    ]
    assert small_variant_gene_keys._gene_count(map(small_variant_gene_keys._gene_match_keys, records)) == 2
    assert small_variant_gene_keys._gene_count([]) == 0


@pytest.mark.asyncio
async def test_a_carrier_screen_counts_its_variants_and_genes_apart_from_its_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A carrier gene is one result however many variants it holds: the page counts the
    # variants and the genes besides.
    def _calls(**gts: str) -> list[SmallVariantCall]:
        return [_small_call(sample, gts.get(sample, "0/0")) for sample in ("PROBAND", "MOM", "DAD", "SIB")]

    records = [
        _small_variant("auto-mom", "CFTR", calls=_calls(MOM="0/1"), chr="7", start=117_500_000),
        _small_variant("auto-dad", "CFTR", calls=_calls(DAD="0/1"), chr="7", start=117_600_000),
        _small_variant("x-mom", "DMD", calls=_calls(MOM="0/1"), chr="X", start=31_000_000),
    ]

    async def fake_fetch(_context, _filters, **_kwargs):
        return list(records)

    async def _empty_list(*_a, **_k):
        return []

    async def _empty(*_a, **_k):
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", fake_fetch)
    patch_family_variant_name(monkeypatch, "list_matching_small_variant_review_ids", _empty_list)
    patch_family_variant_name(monkeypatch, "get_small_variant_review_map", _empty)
    patch_family_variant_name(monkeypatch, "_fetch_gene_constraint_metric_map", _empty)
    patch_family_variant_name(monkeypatch, "gene_penetrance_of", no_penetrance_list)

    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        expanded_carrier_screening=True,
    )

    assert (page.total, page.variant_total, page.gene_total) == (2, 3, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filters",
    [
        {"inheritance": "compound_het"},
        {"inheritance": "recessive"},
        {"expanded_carrier_screening": True},
    ],
)
async def test_small_export_over_a_capped_candidate_read_is_truncated(
    monkeypatch: pytest.MonkeyPatch, filters: dict[str, object]
) -> None:
    # The window is full: more candidates exist than were read.
    limits = _patch_small_candidate_path(monkeypatch, candidates=_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS + 50)
    export = await export_family_small_variants(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        **filters,
    )
    assert limits == [_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS + 1]
    # Far fewer rows than the 50,000-row export cap, yet the file is incomplete.
    assert len(export.rows) < export.limit
    assert export.truncated is True
    assert export.truncated_reason == "candidate-limit"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filters",
    [
        {"inheritance": "compound_het"},
        {"expanded_carrier_screening": True},
    ],
)
async def test_small_export_within_the_candidate_window_is_complete(
    monkeypatch: pytest.MonkeyPatch, filters: dict[str, object]
) -> None:
    _patch_small_candidate_path(monkeypatch, candidates=40)
    export = await export_family_small_variants(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        **filters,
    )
    assert export.truncated is False
    assert export.truncated_reason is None


@pytest.mark.asyncio
async def test_small_candidate_page_flags_the_capped_read(monkeypatch: pytest.MonkeyPatch) -> None:
    # The table view carries the same signal, so a consumer of the page can tell too.
    _patch_small_candidate_path(monkeypatch, candidates=_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS + 50)
    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=500,
        inheritance="compound_het",
    )
    assert page.candidates_capped is True
    # page_size 500 asks for 12,500 candidates; the window stops at the maximum.
    assert page.candidate_limit == _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS
    assert [str(v.id) for v in page.variant_groups[0].variants] == ["v1", "v2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("filters", "expected_limit"),
    [
        # page 1 x 50 rows x 25 = 1,250 candidates read.
        ({"inheritance": "compound_het"}, 1_250),
        ({"inheritance": "recessive"}, 1_250),
        ({"expanded_carrier_screening": True}, 1_250),
    ],
)
async def test_small_candidate_page_reports_the_window_it_read(
    monkeypatch: pytest.MonkeyPatch, filters: dict[str, object], expected_limit: int
) -> None:
    # The window grows with the page asked for, so the UI cannot know it: the page says.
    _patch_small_candidate_path(monkeypatch, candidates=_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS + 50)
    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        **filters,  # type: ignore[arg-type]
    )
    assert page.candidates_capped is True
    assert page.candidate_limit == expected_limit


@pytest.mark.asyncio
async def test_small_candidate_page_within_the_window_reports_no_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_small_candidate_path(monkeypatch, candidates=40)
    page = await get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        inheritance="compound_het",
    )
    assert page.candidates_capped is False
    assert page.candidate_limit is None


@pytest.mark.asyncio
async def test_structural_export_over_the_candidate_cap_is_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    patch_family_variant_name(monkeypatch, "_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP",
        2,
    )
    # 3 rows for a cap of 2: the Python-filtered read missed at least one SV, while the
    # export (2 rows) is nowhere near its own row cap.
    export = await _run_non_native_structural_page(
        monkeypatch, returned_rows=3, runner=export_family_structural_variants
    )
    assert len(export.rows) == 2
    assert export.truncated is True
    assert export.truncated_reason == "candidate-limit"

    complete = await _run_non_native_structural_page(
        monkeypatch, returned_rows=2, runner=export_family_structural_variants
    )
    assert complete.truncated is False


@pytest.mark.asyncio
async def test_prioritized_small_ranking_that_filters_to_nothing_still_flags_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The candidate window overflowed and none of it survived the rules applied after the
    # SQL (here: a compound-het search whose candidates pair nothing, each in a gene of its
    # own): the empty ranking covers only the window, so a matching variant may lie beyond
    # it. The early return keeps ranking_truncated, so the prioritised export does not say
    # "complete".
    from backend.app.services.clickhouse_family_phenotype import _PRIORITIZE_CANDIDATE_LIMIT

    calls = [_small_call("PROBAND", "0/1")]
    records = [
        _small_variant(f"1-{i}-A-G", f"GENE{i}", calls=calls, start=i)
        for i in range(1, _PRIORITIZE_CANDIDATE_LIMIT + 2)
    ]

    async def _no_hpo(*_a, **_k):
        return (set(), {})

    async def _hashes(*_a, **_k):
        return ("inputs-hash", "base-hash")

    async def _none(*_a, **_k):
        return None

    async def _version(*_a, **_k):
        return "1:1"

    async def _fetch(*_a, **_k):
        return list(records)

    patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", _version)
    patch_family_variant_name(monkeypatch, "compute_ranking_hashes", _hashes)
    patch_family_variant_name(monkeypatch, "get_cached_ranking", _none)
    patch_family_variant_name(monkeypatch, "_serve_subpanel_from_superset", _none)
    patch_family_variant_name(monkeypatch, "_fetch_small_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "canonical_filters", lambda *a, **k: {})
    patch_family_variant_name(monkeypatch, "store_ranking", _none)
    page = await _prioritized_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=SmallVariantQueryFilters(page=1, page_size=50, inheritance="compound_het"),
        page=1,
        page_size=50,
        panel_constraints=PanelFilterConstraints(),
        review_variant_ids=None,
        excluded_review_variant_ids=set(),
        include_review_filter_active=False,
        include_regions=[],
        exclude_regions=[],
        exclude_gene_regions=[],
        exclude_gene_terms=[],
        small_variant_summary=None,
        second_hits=NO_SVS,
    )
    assert page.variants == []
    assert page.ranking_truncated is True
    assert page.total_is_estimated is True
    assert page.candidate_limit == _PRIORITIZE_CANDIDATE_LIMIT


@pytest.mark.asyncio
async def test_prioritized_structural_ranking_that_filters_to_nothing_still_flags_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    patch_family_variant_name(monkeypatch, "_SV_NON_NATIVE_STRUCTURAL_CANDIDATE_CAP",
        2,
    )

    async def _empty_set(*_a, **_k):
        return set()

    async def _fetch(*_a, **_k):
        # cap + 1: the read overflowed
        return [types.SimpleNamespace(variant_key=None, variant_id=f"sv{i}") for i in range(3)]

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_structural_record_matches", lambda *a, **k: False)
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _empty_set)
    page = await _prioritized_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        filters=StructuralVariantQueryFilters(page=1, page_size=50),
        page=1,
        page_size=50,
        selected_samples=["PROBAND"],
        gene=None,
    )
    assert page.variants == []
    assert page.ranking_truncated is True
    assert page.total_is_estimated is True
    # The candidate read (cap 2 here) is what overflowed.
    assert page.candidate_limit == 2


# --- The sample-integrity genotype sample --------------------------------------


@pytest.mark.asyncio
async def test_genotype_site_sample_takes_the_smallest_keys_over_every_autosome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        # A family linked to two projects stores each variant once per project.
        return [
            (5, "1", 100, "A", "G", ["PROBAND"], ["0|1"], [99]),
            (5, "1", 100, "A", "G", ["PROBAND"], ["0|1"], [99]),
            (9, "17", 200, "C", "T", ["PROBAND", "MOM"], ["1|1", "0|1"], [40, None]),
        ]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await fetch_genotype_site_sample(
        _family_context(), scope="autosomes", limit=90_000, source="glimpse2"
    )

    assert rows == [
        ("1", 100, "A", "G", ["PROBAND"], ["0|1"]),
        ("17", 200, "C", "T", ["PROBAND", "MOM"], ["1|1", "0|1"]),
    ]
    query, params = queries[0]
    # A fixed pseudo-random sample over chromosomes 1-22, not the first sites by position.
    assert "ORDER BY e.key, e.source, e.project_guid" in query
    assert "e.calls.gq AS sample_gqs" in query
    assert "ORDER BY e.pos" not in query
    assert "e.xpos BETWEEN %(sample_xpos_start)s AND %(sample_xpos_end)s" in query
    assert (params["sample_xpos_start"], params["sample_xpos_end"]) == (1_000_000_000, 22_999_999_999)
    # The sample's largest key is found from the keys first, so only the sample is sorted.
    assert "AND e.key <= (" in query and "SELECT max(sample_key)" in query
    assert query.count("LIMIT %(sample_limit)s") == 2 and params["sample_limit"] == 90_000
    assert not any(name.startswith("sample_hemizygous") for name in params)
    # Family-scoped and parameterised like every small-variant read.
    assert "e.family_guid = %(family_guid)s" in query and params["family_guid"] == "family-uuid"
    assert "e.sign = 1" in query
    assert "lowerUTF8(e.source) = %(source)s" in query
    assert params["source"] == "glimpse2"
    rendered_query, _ = bind_query(query, params)
    assert "%(" not in rendered_query


@pytest.mark.asyncio
async def test_genotype_site_sample_reads_a_call_below_gq_20_as_a_no_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A raw joint callset calls low-depth sites homozygous with a low GQ; read as genotypes,
    # they can make a parent and child opposite homozygotes at close to 1% of the sites.
    # Below MIN_GENOTYPE_QUALITY a call is a no-call; at it, and without a GQ, it is read.
    from backend.app.services.sample_integrity_qc import MIN_GENOTYPE_QUALITY

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        return [
            (
                1, "2", 100, "A", "G", ["FATHER", "MOTHER", "CHILD"], ["1/1", "0/0", "0/0"],
                [99, MIN_GENOTYPE_QUALITY, MIN_GENOTYPE_QUALITY - 1],
            ),
            (2, "3", 200, "C", "T", ["FATHER", "CHILD"], ["0/1", "1/1"], [None, 0]),
            (3, "4", 300, "C", "T", ["FATHER"], ["0/1"], None),
        ]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    rows = await fetch_genotype_site_sample(
        _family_context(), scope="autosomes", limit=90_000, source="clair3"
    )

    assert [row[5] for row in rows] == [["1/1", "0/0", "./."], ["0/1", "./."], ["0/1"]]
    # The sample keeps the site and the sample: a no-call is missing, never reference.
    assert [row[4] for row in rows] == [["FATHER", "MOTHER", "CHILD"], ["FATHER", "CHILD"], ["FATHER"]]


@pytest.mark.asyncio
async def test_genotype_site_sample_reads_chrx_outside_the_pseudoautosomal_regions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        return []

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )

    await fetch_genotype_site_sample(_family_context(), scope="chrX", limit=20_000, source="clair3")
    # A male is diploid in the PARs: his heterozygous calls there would read as female.
    query, params = queries[0]
    assert (params["sample_xpos_start"], params["sample_xpos_end"]) == (23_000_000_000, 23_999_999_999)
    assert "NOT (e.pos BETWEEN %(sample_hemizygous_x_par1_start)s AND %(sample_hemizygous_x_par1_end)s)" in query
    assert "NOT (e.pos BETWEEN %(sample_hemizygous_x_par2_start)s AND %(sample_hemizygous_x_par2_end)s)" in query
    assert (params["sample_hemizygous_x_par1_start"], params["sample_hemizygous_x_par1_end"]) == (10_001, 2_781_479)
    assert (params["sample_hemizygous_x_par2_start"], params["sample_hemizygous_x_par2_end"]) == (
        155_701_383,
        156_030_895,
    )
    assert params["sample_limit"] == 20_000

    # On an assembly whose PARs CoGA does not know, all of chrX is read, as before.
    other = dataclasses.replace(_family_context(), assembly_name="T2T-CHM13v1.0")
    await fetch_genotype_site_sample(other, scope="chrX", limit=20_000, source="clair3")
    query, params = queries[1]
    assert not any(name.startswith("sample_hemizygous") for name in params)
    assert (params["sample_xpos_start"], params["sample_xpos_end"]) == (23_000_000_000, 23_999_999_999)

    # T2T-CHM13v2.0 by its own PARs.
    t2t = dataclasses.replace(_family_context(), assembly_name="T2T-CHM13v2.0")
    await fetch_genotype_site_sample(t2t, scope="chrX", limit=20_000, source="clair3")
    query, params = queries[2]
    assert (params["sample_hemizygous_x_par1_start"], params["sample_hemizygous_x_par1_end"]) == (1, 2_394_410)
    assert (params["sample_hemizygous_x_par2_start"], params["sample_hemizygous_x_par2_end"]) == (
        153_925_835,
        154_259_566,
    )


# --- The members without calls in the callsets the list reads ----------------------


@pytest.mark.asyncio
async def test_members_without_calls_are_those_no_sampled_site_holds_a_called_genotype_of(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A proband-only long-read callset whose package lists the parents: the parents hold no
    # call, and each says how an inheritance filter reads it. The sibling of unknown status is
    # not read by one; a member only another analysis's package lists is not this analysis's.
    from backend.app.services.analysis_scope import AnalysisScope

    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        return [(2_000, ["PROBAND"])]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    base = _family_context()
    rows = [dict(row) for row in base.sample_rows]
    rows[3]["clinical_status"] = "unknown"
    rows.append({"sample_id": "PROBAND_SR", "role": "proband", "clinical_status": "affected", "sex": "male"})
    context = dataclasses.replace(
        base,
        sample_rows=rows,
        sample_name_to_uuid={**base.sample_name_to_uuid, "PROBAND_SR": "sample-proband-sr"},
        scope=AnalysisScope(
            analysis="long_read_wgs",
            left_out={"small_variants": frozenset({"deepvariant_sr"})},
            left_out_members=frozenset({"PROBAND_SR"}),
            asked=True,
            held=frozenset({"long_read_wgs", "short_read_wgs"}),
        ),
    )

    members = await family_members_without_calls(context, source=None)

    assert [(m.sample_id, m.role, m.inheritance_reading) for m in members] == [
        ("MOM", "mother", "unaffected"),
        ("DAD", "father", "unaffected"),
        ("SIB", "sibling", None),
    ]
    query, params = queries[0]
    # The analysis's own callsets, the imputed ones left out as the list leaves them out.
    assert "e.source NOT IN %(scope_left_out_sources)s" in query
    assert params["scope_left_out_sources"] == ("deepvariant_sr",)
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in query
    # A fixed sample: the smallest keys, found from the keys first.
    assert "ORDER BY e.key, e.source, e.project_guid" in query
    assert "AND e.key <= (" in query and "SELECT max(sample_key)" in query
    assert query.count("LIMIT %(members_sample_limit)s") == 2
    assert params["members_sample_limit"] == small_variant_called_samples.MEMBERS_WITHOUT_CALLS_SITES
    # A called genotype is a call; a no-call is none.
    assert "arrayFilter((sample_id, gt) ->" in query and "members_called_gts" in params
    assert "e.family_guid = %(family_guid)s" in query and "e.sign = 1" in query
    rendered_query, _ = bind_query(query, params)
    assert "%(" not in rendered_query


@pytest.mark.asyncio
async def test_members_without_calls_read_the_callset_the_list_names(monkeypatch: pytest.MonkeyPatch) -> None:
    # An affected member without calls: the filter needs its ALT call, and says so.
    queries: list[tuple[str, dict[str, object]]] = []

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        queries.append((query, dict(params)))
        return [(12, ["MOM", "DAD", "SIB", "UNKNOWN_COLUMN"])]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)

    members = await family_members_without_calls(_family_context(), source="glimpse2")

    assert [(m.sample_id, m.inheritance_reading) for m in members] == [("PROBAND", "affected")]
    query, params = queries[0]
    assert "lowerUTF8(e.source) = %(source)s" in query and params["source"] == "glimpse2"
    assert "imputed_sources" not in params


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [[(0, [])], []])
async def test_members_without_calls_say_nothing_of_callsets_that_hold_no_row(
    monkeypatch: pytest.MonkeyPatch, result: list[tuple[int, list[str]]]
) -> None:
    # No row of the family in the callsets read: the list holds no variant, and no member is
    # named as without calls.
    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        return result

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    assert await family_members_without_calls(_family_context(), source=None) == []


@pytest.mark.asyncio
async def test_members_without_calls_without_an_assembly_or_a_member_read_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        raise AssertionError("no query without an assembly or a member")

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    assert await family_members_without_calls(dataclasses.replace(_family_context(), assembly_name=None), source=None) == []
    assert await family_members_without_calls(dataclasses.replace(_family_context(), sample_rows=[]), source=None) == []


@pytest.mark.asyncio
async def test_genotype_site_sample_without_an_assembly_reads_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        raise AssertionError("no query without an assembly")

    patch_family_variant_name(monkeypatch, "_execute_clickhouse",
        fake_execute_clickhouse,
    )
    context = dataclasses.replace(_family_context(), assembly_name=None)
    assert await fetch_genotype_site_sample(context, scope="autosomes", limit=10, source=None) == []


@pytest.mark.asyncio
async def test_genotype_site_sample_reads_its_rows_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Up to 90,000 rows, each with every sample's genotype, are read in a worker thread
    # (OPS-9); a per-sample callset's genotypes from their allele depths. The first genotype
    # read waits for another coroutine to run on the loop meanwhile: it can only off the loop.
    from backend.tests._event_loop_probe import LoopProbe

    async def fake_execute_clickhouse(query: str, params: dict[str, object]):
        return [
            (1, "X", 3_000_100, "A", "G", ["PROBAND", "MOM"], ["0/1", "0/1"], [None, None], [[1, 299], [150, 150]]),
            (2, "X", 3_000_200, "C", "T", ["MOM"], ["0/1"], [None], [[280, 20]]),
        ]

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", fake_execute_clickhouse)
    probe = LoopProbe()
    patch_family_variant_name(monkeypatch, "vaf_genotype", probe.wrap(variant_query_common.vaf_genotype)
    )

    rows = await probe.run(
        fetch_genotype_site_sample(_family_context(), scope="chrX", limit=20_000, source="nipt")
    )

    assert not probe.held, "the genotypes were read on the event loop"
    assert rows == [
        ("X", 3_000_100, "A", "G", ["PROBAND", "MOM"], ["1/1", "0/1"]),
        ("X", 3_000_200, "C", "T", ["MOM"], ["0/0"]),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("versions", "runs"),
    [
        # A write of the family's small variants landed during the search: run once more.
        (["1:1", "2:2"], 2),
        # None did: once.
        (["1:1", "1:1"], 1),
    ],
)
async def test_a_search_a_write_lands_during_is_run_once_more(
    monkeypatch: pytest.MonkeyPatch, versions: list[str], runs: int
) -> None:
    # A search's subqueries (a panel's window join, the annotation and sample subqueries)
    # read the family's rows apart from its main read, so a write landing between two of
    # them could make the answer miss a row. Every write moves the family's data version
    # once done: a search during which it moved is run once more.
    read = iter(versions)
    searched: list[object] = []

    async def version(_context: object) -> str:
        return next(read)

    async def search(_session: object, **kwargs: object) -> VariantPage:
        searched.append(kwargs["filters"])
        return VariantPage(total=len(searched), variants=[])

    patch_family_variant_name(monkeypatch, "_family_small_variant_data_version", version)
    patch_family_variant_name(monkeypatch, "_search_family_small_variants", search)

    page = await _cfv.get_family_small_variants_page(
        None,  # type: ignore[arg-type]
        context=_family_context(),
        page=1,
        page_size=50,
        panel_id=None,
    )

    assert len(searched) == runs
    assert page.total == runs  # the answer of the last run
    assert next(read, None) is None  # read before and after the first run, not after the second


@pytest.mark.asyncio
async def test_internal_cohort_map_reads_carriers_summary_in_2000_key_xpos_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.services import clickhouse_family_annotations as cfa

    calls: list[tuple[str, dict[str, object]]] = []

    async def fake_execute(query: str, params: dict[str, object]):
        calls.append((query, dict(params)))
        first_id = params["variant_ids"][0]  # type: ignore[index]
        return [(first_id, 1, 2, 3, 2)]

    monkeypatch.setattr(cfa, "_execute_clickhouse", fake_execute)
    variant_ids = [f"1-{100 + idx}-A-G" for idx in range(2_005)]

    result = await cfa._fetch_internal_cohort_map(_family_context(), variant_ids)

    assert len(calls) == 2
    assert len(calls[0][1]["variant_ids"]) == 2_000  # type: ignore[arg-type]
    assert len(calls[1][1]["variant_ids"]) == 5  # type: ignore[arg-type]
    for query, params in calls:
        assert "SNV_INDEL/carriers" in query
        assert "SNV_INDEL/entries" not in query
        assert "(e.xpos, e.key) IN %(xpos_keys)s" in query
        assert "hasAny(e.projects, %(project_ids)s)" in query
        assert "optimize_aggregation_in_order = 1" in query
        assert len(params["xpos_keys"]) >= len(params["variant_ids"])  # type: ignore[arg-type]
    assert result["1-100-A-G"].samples == 3
    assert result["1-100-A-G"].hom == 1
    assert result["1-100-A-G"].het == 2
    assert result["1-100-A-G"].families == 2
    assert result["1-2100-A-G"].samples == 3
