"""Cytoband resolution shared by small variants, structural variants and the clinical CNV
catalogue.

The band is not carried in any of their payloads — it is looked up against the assembly's
cytoband track at display time. A clinical CNV keeps the band its file stated.
"""


import pytest

from backend.tests._query_results import MappingRows
from backend.app.services import reference_metadata_service
from backend.app.services.cytoband_labels import (
    CytobandSpan,
    fetch_cytoband_labels as _fetch_cytoband_label_map,
    fetch_cytoband_spans,
    spans_chromosome,
)

# Shaped like the stored track: zero-based half-open bands, `name` without the chromosome.
CHR13_BANDS = [
    {"name": "p11.2", "start": 10100000, "end": 16500000, "stain": "gvar"},
    {"name": "q13.1", "start": 32000000, "end": 33500000, "stain": "gneg"},
    {"name": "q13.2", "start": 33500000, "end": 35100000, "stain": "gpos"},
]


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows
        self.params: dict = {}

    async def execute(self, _query, params):
        self.params = params
        return MappingRows(self._rows)


@pytest.mark.asyncio
async def test_small_variant_position_resolves_to_its_band() -> None:
    session = _FakeSession([{"chr": "13", "bands": CHR13_BANDS}])

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="11111111-1111-1111-1111-111111111111",
        loci=[("brca2-var", "13", 32316461, 32316461)],
    )

    assert labels == {"brca2-var": "13q13.1"}


@pytest.mark.asyncio
async def test_span_across_two_bands_is_written_as_a_range() -> None:
    session = _FakeSession([{"chr": "13", "bands": CHR13_BANDS}])

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="assembly",
        loci=[("sv1", "13", 32316461, 34000000)],
    )

    assert labels == {"sv1": "13q13.1-13q13.2"}


# The ends of GRCh38's chr22, an acrocentric chromosome: its short arm and centromere hold no
# unique sequence (gvar, stalk, acen).
CHR22_BANDS = [
    {"name": "p13", "start": 0, "end": 4300000, "stain": "gvar"},
    {"name": "p12", "start": 4300000, "end": 9400000, "stain": "stalk"},
    {"name": "p11.2", "start": 9400000, "end": 13700000, "stain": "gvar"},
    {"name": "p11.1", "start": 13700000, "end": 15000000, "stain": "acen"},
    {"name": "q11.1", "start": 15000000, "end": 17400000, "stain": "acen"},
    {"name": "q11.21", "start": 17400000, "end": 21700000, "stain": "gneg"},
    {"name": "q13.33", "start": 49100000, "end": 50818468, "stain": "gneg"},
]
# The ends of GRCh38's chr9 and chrY: chrY's first band lies in PAR1, its last is heterochromatin.
CHR9_BANDS = [
    {"name": "p24.3", "start": 0, "end": 2200000, "stain": "gneg"},
    {"name": "p24.2", "start": 2200000, "end": 4600000, "stain": "gpos25"},
    {"name": "q34.3", "start": 134500000, "end": 138394717, "stain": "gneg"},
]
CHRY_BANDS = [
    {"name": "p11.32", "start": 0, "end": 300000, "stain": "gneg"},
    {"name": "p11.2", "start": 600000, "end": 10300000, "stain": "gneg"},
    {"name": "q11.223", "start": 19600000, "end": 26600000, "stain": "gpos50"},
    {"name": "q12", "start": 26600000, "end": 57227415, "stain": "gvar"},
]


@pytest.mark.parametrize(
    ("bands", "start", "end", "spans"),
    [
        # A segment caller's whole chromosome: from its first bin to its last, each within 1 Mb
        # of an end of the chromosome's unique sequence (chr9: 1 to 138,394,717).
        (CHR9_BANDS, 500_001, 137_500_000, True),
        (CHR9_BANDS, 1_000_001, 137_394_717, True),
        # More than 1 Mb short of either end, though in its first or last band.
        (CHR9_BANDS, 1_000_002, 137_500_000, False),
        (CHR9_BANDS, 500_001, 137_394_716, False),
        (CHR9_BANDS, 2_200_000, 134_500_001, False),
        # An acrocentric chromosome read from its centromere or its first q band (unique from
        # 17,400,001).
        (CHR22_BANDS, 16_500_001, 50_500_000, True),
        (CHR22_BANDS, 18_400_001, 50_500_000, True),
        (CHR22_BANDS, 18_400_002, 50_500_000, False),
        (CHR22_BANDS, 21_700_001, 50_500_000, False),
        # chrY without PAR1, and chrY to its last band with unique sequence (q11.223, to 26.6 Mb;
        # q12 is heterochromatin).
        (CHRY_BANDS, 2_500_001, 26_000_000, False),
        (CHRY_BANDS, 1, 26_000_000, True),
        (CHRY_BANDS, 1, 21_500_000, False),
        # No band with unique sequence.
        (CHR13_BANDS[:1], 1, 20_000_000, False),
    ],
)
def test_a_region_spans_its_chromosome_within_a_megabase_of_each_end(bands, start, end, spans) -> None:
    assert spans_chromosome(bands, start, end) is spans


@pytest.mark.asyncio
async def test_the_spans_name_the_bands_and_whether_the_region_is_the_whole_chromosome() -> None:
    session = _FakeSession([{"chr": "22", "bands": CHR22_BANDS}])

    spans = await fetch_cytoband_spans(
        session,
        assembly_id="assembly",
        loci=[("trisomy", "22", 16_500_001, 50_500_000), ("distal", "22", 49_500_001, 50_500_000)],
    )

    assert spans == {
        "trisomy": CytobandSpan("22q11.1-22q13.33", whole_chromosome=True),
        "distal": CytobandSpan("22q13.33", whole_chromosome=False),
    }


@pytest.mark.asyncio
async def test_position_outside_every_band_yields_no_label() -> None:
    session = _FakeSession([{"chr": "13", "bands": CHR13_BANDS}])

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="assembly",
        loci=[("intergenic", "13", 999, 999)],
    )

    assert labels == {}


@pytest.mark.asyncio
async def test_chromosome_is_queried_under_both_aliases() -> None:
    session = _FakeSession([{"chr": "chr13", "bands": CHR13_BANDS}])

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="assembly",
        loci=[("brca2-var", "chr13", 32316461, 32316461)],
    )

    # The track may store either spelling, so both are asked for and matched normalized.
    assert session.params["chromosomes"] == ["13", "chr13"]
    assert labels == {"brca2-var": "13q13.1"}


@pytest.mark.asyncio
async def test_no_assembly_or_no_loci_skips_the_query() -> None:
    session = _FakeSession([{"chr": "13", "bands": CHR13_BANDS}])

    assert await _fetch_cytoband_label_map(session, assembly_id=None, loci=[("v", "13", 1, 1)]) == {}
    assert await _fetch_cytoband_label_map(session, assembly_id="assembly", loci=[]) == {}
    assert session.params == {}


@pytest.mark.asyncio
async def test_a_position_on_a_band_edge_is_in_the_band_that_starts_there() -> None:
    # Bands are zero-based and half-open: q13.1 ends where q13.2 starts, at zero-based
    # 33,500,000, the 1-based position 33,500,001.
    session = _FakeSession([{"chr": "13", "bands": CHR13_BANDS}])

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="assembly",
        loci=[("last", "13", 33500000, 33500000), ("first", "13", 33500001, 33500001)],
    )

    assert labels == {"last": "13q13.1", "first": "13q13.2"}


@pytest.mark.asyncio
async def test_a_chromosome_without_cytobands_gives_no_label() -> None:
    # T2T has no cytoband table: each chromosome is one band named after it, which names no
    # band. The mitochondrion has none either.
    session = _FakeSession(
        [
            {"chr": "chr21", "bands": [{"name": "chr21", "start": 0, "end": 45090682, "stain": "gneg"}]},
            {"chr": "chrM", "bands": [{"name": "", "start": 0, "end": 16569, "stain": "gneg"}]},
        ]
    )

    labels = await _fetch_cytoband_label_map(
        session,
        assembly_id="assembly",
        loci=[("t2t", "chr21", 1000, 2000), ("mito", "chrM", 3243, 3243)],
    )

    assert labels == {}


class _CatalogSession:
    """The assembly, the catalogue's rows and the cytoband track, answered by what each
    statement reads."""

    def __init__(self, cnv_rows: list[dict], band_rows: list[dict]) -> None:
        self._cnv_rows = cnv_rows
        self._band_rows = band_rows
        self.track_reads = 0

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM assemblies" in sql:
            return MappingRows([{"id": "11111111-1111-1111-1111-111111111111", "assembly_name": "GRCh38", "version": "p14"}])
        if "FROM clinical_cnvs" in sql:
            return MappingRows(self._cnv_rows)
        if "FROM chromosomes" in sql:
            self.track_reads += 1
            return MappingRows(self._band_rows)
        raise AssertionError(f"unexpected statement: {sql}")


def _cnv_row(cnv_id: str, start: int, end: int, cytoband: str | None) -> dict:
    return {
        "id": cnv_id,
        "chr": "13",
        "start": start,
        "end": end,
        "type": "Loss",
        "label": f"SYNTHETIC {cnv_id}",
        "details_html": None,
        "omim_id": None,
        "omim_title": None,
        "decipher_id": None,
        "description": None,
        "cytoband": cytoband,
        "source_id": None,
        "orpha_id": None,
        "orpha_name": None,
        "clinvar_pathogenic_loss_count": None,
        "clinvar_pathogenic_gain_count": None,
        "clinvar_pathogenic_accessions": None,
    }


@pytest.mark.asyncio
async def test_the_cnv_catalogue_reads_a_missing_cytoband_from_the_track() -> None:
    session = _CatalogSession(
        [
            _cnv_row("cnv-span", 32316461, 34000000, None),
            _cnv_row("cnv-empty", 32316461, 32400000, ""),
            _cnv_row("cnv-stated", 32316461, 34000000, "13q13"),
            _cnv_row("cnv-off-track", 999, 1999, None),
        ],
        [{"chr": "13", "bands": CHR13_BANDS}],
    )

    cnvs = await reference_metadata_service.list_clinical_cnvs_catalog_data(session, assembly="GRCh38")

    # A band the file stated stays as stated; a region outside every band has none.
    assert {cnv.id: cnv.cytoband for cnv in cnvs} == {
        "cnv-span": "13q13.1-13q13.2",
        "cnv-empty": "13q13.1",
        "cnv-stated": "13q13",
        "cnv-off-track": None,
    }
    assert session.track_reads == 1


@pytest.mark.asyncio
async def test_a_clinical_cnv_read_by_id_or_region_gets_its_cytoband_too() -> None:
    row = {**_cnv_row("22222222-2222-2222-2222-222222222222", 32316461, 32400000, None), "assembly_id": "11111111-1111-1111-1111-111111111111"}
    session = _CatalogSession([row], [{"chr": "chr13", "bands": CHR13_BANDS}])

    by_id = await reference_metadata_service.get_clinical_cnv_by_id_data(
        session, cnv_id="22222222-2222-2222-2222-222222222222"
    )
    by_region = await reference_metadata_service.get_clinical_cnvs_data(
        session, assembly="GRCh38", chrom="13", start=0, end=0
    )

    assert by_id.cytoband == "13q13.1"
    assert [cnv.cytoband for cnv in by_region] == ["13q13.1"]


@pytest.mark.asyncio
async def test_a_catalogue_without_unlabelled_cnvs_does_not_read_the_track() -> None:
    session = _CatalogSession([_cnv_row("cnv-stated", 1, 2, "13p11.2")], [])

    cnvs = await reference_metadata_service.list_clinical_cnvs_catalog_data(session, assembly="GRCh38")

    assert [cnv.cytoband for cnv in cnvs] == ["13p11.2"]
    assert session.track_reads == 0


@pytest.mark.asyncio
async def test_hydrate_small_variants_uses_savepoint_and_logs_on_optional_failures(monkeypatch, caplog) -> None:
    import logging
    from types import SimpleNamespace
    from backend.app.schemas import VariantOut
    from backend.app.services import clickhouse_family_annotations as cfa

    savepoints = 0

    class _SessionWithSavepoint:
        def begin_nested(self):
            nonlocal savepoints
            savepoints += 1

            class _Savepoint:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_exc):
                    return False

            return _Savepoint()

    async def noop(*_args, **_kwargs):
        return {}

    async def fail_cohort(*_args, **_kwargs):
        raise RuntimeError("cohort-secret-sql")

    async def fail_cytoband(*_args, **_kwargs):
        raise ValueError("cytoband-secret-sql")

    monkeypatch.setattr(cfa, "_attach_sv_second_hits", noop)
    monkeypatch.setattr(cfa, "get_small_variant_review_map", noop)
    monkeypatch.setattr(cfa, "earlier_small_variant_classifications", noop)
    monkeypatch.setattr(cfa, "_fetch_internal_cohort_map", fail_cohort)
    monkeypatch.setattr(cfa, "gene_penetrance_of", noop)
    monkeypatch.setattr(cfa, "_fetch_gene_constraint_metric_map", noop)
    monkeypatch.setattr(cfa, "fetch_cytoband_labels", fail_cytoband)

    variant = VariantOut(id="v1", chr="chr13", start=32316461, end=32316461, type="SNV")
    context = SimpleNamespace(family_uuid="f1", scope="short_read_wgs", assembly_id="a1")
    caplog.set_level(logging.WARNING, logger=cfa.logger.name)

    await cfa._hydrate_small_variant_outs(
        _SessionWithSavepoint(),  # type: ignore[arg-type]
        context=context,  # type: ignore[arg-type]
        variants=[variant],
    )

    assert savepoints == 1
    assert variant.internal_cohort is None
    assert variant.cytoband is None
    assert "RuntimeError" in caplog.text and "ValueError" in caplog.text
    assert "cohort-secret-sql" not in caplog.text and "cytoband-secret-sql" not in caplog.text


@pytest.mark.asyncio
async def test_attach_sv_second_hits_reports_unavailable_on_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging
    from types import SimpleNamespace

    from backend.app.schemas import VariantOut
    from backend.app.services import clickhouse_family_sv_annotations as sv_ann

    async def boom(*_args, **_kwargs):
        raise RuntimeError("sv-index-secret-detail")

    monkeypatch.setattr(sv_ann, "_ensure_family_sv_gene_index", boom)
    caplog.set_level(logging.WARNING, logger=sv_ann.logger.name)
    unavailable = await sv_ann._attach_sv_second_hits(
        None,  # type: ignore[arg-type]
        context=SimpleNamespace(family_uuid="f1"),  # type: ignore[arg-type]
        variants=[VariantOut(id="v1", chr="chr1", start=10, end=10, type="SNV")],
    )
    assert unavailable is True
    assert "RuntimeError" in caplog.text
    assert "sv-index-secret-detail" not in caplog.text
