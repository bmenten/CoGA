"""Stand-ins the structural-variant unit tests share: the SV search's stores and the SV upload's.

* **The SV search** (``clickhouse_family_variants``: the SV list, ranked or not, its CSV export,
  the genome track). ``stored_sv_row`` is a record as ClickHouse returns it to the candidate
  read (``_fetch_structural_variant_rows``), ``serve_stored_sv_rows`` a ClickHouse holding some
  records and no other family's, ``stub_sv_postgres_lookups`` a Postgres without reviews, cytobands, phenotypes or coverage tracks, and
  ``forbid_sv_native_page`` keeps the callset's native page from answering a search whose
  filters its SQL does not apply. ``kept_by_record_filter`` runs the record filter
  (``_structural_record_matches``) alone; ``annotation_columns_keep`` is what the SQL of the
  annotation filters keeps, and ``serve_record_annotations`` gives a stood-in read's records
  their annotation on the page and their frequencies to the ranking. ``gene_overlap``, ``gene_reference`` and
  ``place_svs_in_genes`` give the SV ranking the genes it scores on: where each SV lies against
  them and what the gene reference says of them.
* **The per-sample SV upload** (``structural_variant_upload.upload_structural_variant_file``).
  ``SvStore`` is the family's stored SV rows, served by source as the real read serves them,
  and the rewrites made; ``install_sv_upload_fakes`` puts it, the gene table and the manifest's
  provenance write in place; ``UploadSession`` is Postgres as the upload uses it.

Import as ``from backend.tests._sv_fakes import …``. The records and the families are synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any, Literal

import pytest

from backend.app.services import annotation_manifest_service, structural_variant_upload
from backend.app.schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    GeneDosageSensitivityOut,
    GeneSourceReleaseOut,
    SvGeneOverlapBase,
)
from backend.app.services.structural_variant_record_matching import _structural_record_matches
from backend.app.services.variant_query_common import _split_gene_terms
from backend.app.services.clickhouse_variant_records import (
    StoredStructuralVariantRow,
    StructuralVariantRecord,
    _casefold,
)
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.sv_annotation_info import SV_ANNOTATION_FILTER_COLUMNS, sv_annotation_filter_values
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.sv_gene_ranking import GeneReference
from backend.app.services.sv_prioritization import SvGenes
from backend.tests._family_variant_patching import patch_family_variant_name



# --------------------------------------------------------------------------- #
# The SV search
# --------------------------------------------------------------------------- #


def stored_sv_row(record: StructuralVariantRecord, key: int) -> tuple[Any, ...]:
    """``record`` as ClickHouse returns it to the SV candidate read
    (``_fetch_structural_variant_rows``): the entry's position, type and calls, and the SVLEN
    of its details row (``svLen``)."""
    return (
        key,
        record.variant_id,
        record.chr,
        record.start,
        record.end,
        record.sv_type,
        record.source,
        None,
        None,
        record.sv_len,
        list(record.filters),
        "",
        list(record.gene_symbols),
        [call.sample for call in record.calls],
        [call.gt for call in record.calls],
        [call.qual for call in record.calls],
        [call.read_support for call in record.calls],
        [call.filter for call in record.calls],
        [call.copy_number for call in record.calls],
    )


def gene_overlap(
    gene: str, *, exons: Iterable[int] = (2, 3), whole: bool = False, ends_inside: int | None = None
) -> SvGeneOverlapBase:
    """``gene`` as an SV overlaps it on its four-exon transcript: over ``exons``, or, with none, in
    its intron 1. Unless ``ends_inside`` says otherwise, an SV over the first exon or the last has an
    end outside the gene."""
    exon_numbers = list(exons)
    if ends_inside is None:
        ends_inside = 0 if whole else 2 if {1, 4}.isdisjoint(exon_numbers) else 1
    return SvGeneOverlapBase(
        gene=gene,
        transcript_id=f"TX_{gene}",
        mane_select=True,
        exon_count=4,
        exons=exon_numbers,
        introns=[] if exon_numbers else [1],
        whole_transcript=whole,
        ends_inside=ends_inside,
        covers_five_prime_end=ends_inside < 2 and 1 in exon_numbers,
    )


def gene_reference(
    gene: str,
    pli: float | None = None,
    *,
    hi: int | None = None,
    ts: int | None = None,
    dosage_source: Literal["clingen", "dbnsfp"] = "clingen",
    dosage_release: str | None = None,
) -> GeneReference:
    """What the gene reference says of ``gene``: its pLI and, given a score, ClinGen's dosage by
    ``dosage_source``. ClinGen's own file was read for it only where ``dosage_release`` names one."""
    dosage = (
        None
        if hi is None and ts is None
        else GeneDosageSensitivityOut(
            source=dosage_source,
            haploinsufficiency_score=hi,
            haploinsufficiency=None,
            triplosensitivity_score=ts,
            triplosensitivity=None,
            gene_url="https://search.clinicalgenome.org/kb/genes/HGNC:1",
            report_url=None,
        )
    )
    links = GeneDiseaseLinksOut(
        symbol=gene,
        monarch=[],
        omim=[],
        inheritance=[],
        dosage=dosage,
        dosage_release=None if dosage_release is None else GeneSourceReleaseOut(release=dosage_release, checksum="sha"),
        acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_consulted"),
    )
    return GeneReference(links, pli)


def place_svs_in_genes(
    monkeypatch: pytest.MonkeyPatch,
    locations: Mapping[str, SvGeneLocation],
    references: Iterable[GeneReference] = (),
    flanking: Mapping[str, list[str]] | None = None,
) -> None:
    """The assembly's transcripts place each SV at its ``locations`` (by variant id), the gene
    reference holds ``references`` (every other gene with no facts), and the genes beside an SV
    outside every gene are ``flanking``'s: for the ranking and for the page's rows."""
    by_symbol = {reference.links.symbol.upper(): reference for reference in references}

    def references_of(symbols: Iterable[str]) -> dict[str, GeneReference]:
        return {symbol.upper(): by_symbol.get(symbol.upper(), gene_reference(symbol)) for symbol in symbols}

    async def fetch_locations(_session: Any, *, assembly_id: str | None, records: Any) -> dict[str, SvGeneLocation]:
        return {record.variant_id: locations[record.variant_id] for record in records if record.variant_id in locations}

    async def fetch_references(_session: Any, *, assembly_id: str | None, symbols: Iterable[str]) -> dict[str, GeneReference]:
        return references_of(symbols)

    async def read_genes(_session: Any, *, assembly_id: str | None, records: Any) -> SvGenes:
        return SvGenes(
            locations=locations,
            references=references_of(gene.gene for location in locations.values() for gene in location.genes),
            flanking=flanking or {},
        )

    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations", fetch_locations)
    no_clinical_cnv_knowledgebase(monkeypatch)
    patch_family_variant_name(monkeypatch, "fetch_gene_references", fetch_references)
    patch_family_variant_name(monkeypatch, "read_sv_genes", read_genes)


def no_clinical_cnv_knowledgebase(monkeypatch: pytest.MonkeyPatch) -> None:
    """The assembly holds no clinical CNV knowledgebase: no region to match an SV to."""

    async def none(_session: Any, assembly_id: str | None) -> None:
        return None

    patch_family_variant_name(monkeypatch, "fetch_known_cnv_regions", none)
    patch_family_variant_name(monkeypatch, "clinical_cnv_release", none)


def kept_by_record_filter(records: Iterable[StructuralVariantRecord], **filters: Any) -> list[str]:
    """The ids of ``records`` the SV record filter keeps for ``filters``, in order."""
    query = StructuralVariantQueryFilters(page=1, page_size=100, **filters)
    return [record.variant_id for record in records if _structural_record_matches(record, query, [], pedigree=FamilyPedigree())]


def annotation_columns_keep(record: StructuralVariantRecord, filters: StructuralVariantQueryFilters) -> bool:
    """Whether the SQL of the SV search's annotation filters
    (``_structural_annotation_filter_clauses``) keeps ``record``, on the columns its writer fills
    from its annotation (``sv_annotation_filter_values``): for a stand-in of the candidate read."""
    values = dict(zip(SV_ANNOTATION_FILTER_COLUMNS, sv_annotation_filter_values(record), strict=True))
    for column, query in (("phenotypeText", filters.phenotype), ("hpoText", filters.hpo), ("moiText", filters.moi)):
        if not all(_casefold(term) in values[column] for term in _split_gene_terms(query)):
            return False
    if filters.gencc_support and _casefold(filters.gencc_support) not in values["genccSupportText"]:
        return False
    requested = {_casefold(flag) for flag in filters.region_flags if str(flag).strip()}
    if requested and requested.isdisjoint(values["regionFlags"]):
        return False
    if filters.max_control_af is not None and values["controlAf"] is not None and values["controlAf"] > filters.max_control_af:
        return False
    return filters.min_pli is None or (values["pli"] is not None and not values["pli"] < filters.min_pli)


def above_population_af(record: StructuralVariantRecord, filters: StructuralVariantQueryFilters) -> bool:
    """Whether the search's population-frequency filter finds ``record`` too common
    (``_structural_too_common_clauses``), on the column its writer fills."""
    values = dict(zip(SV_ANNOTATION_FILTER_COLUMNS, sv_annotation_filter_values(record), strict=True))
    frequency = values["maxPopulationAf"]
    return filters.max_population_af is not None and frequency is not None and frequency > filters.max_population_af


def serve_record_annotations(monkeypatch: pytest.MonkeyPatch) -> None:
    """ClickHouse gives a page's records their own annotation, and the ranking their
    frequencies as the writer stores them: for a search whose candidate read is stood in for."""

    async def annotated(_context: Any, records: Iterable[StructuralVariantRecord]) -> list[StructuralVariantRecord]:
        return list(records)

    async def frequencies(_context: Any, records: Iterable[StructuralVariantRecord]) -> list[tuple[Any, ...]]:
        return [tuple(sv_annotation_filter_values(record)[5:7]) for record in records]

    patch_family_variant_name(monkeypatch, "_with_structural_annotations", annotated)
    patch_family_variant_name(monkeypatch, "_structural_rank_frequencies", frequencies)


def proband_family() -> FamilyMetadataContext:
    """A family of one affected proband, ``PROBAND``."""
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": "PROBAND", "role": "proband", "clinical_status": "affected", "sex": "female"}],
        sample_uuid_to_name={"sample-proband": "PROBAND"},
        sample_name_to_uuid={"PROBAND": "sample-proband"},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def count_embryos_of(monkeypatch: pytest.MonkeyPatch, embryos: Sequence[str] = ()) -> None:
    """Of every family's samples, ``embryos`` alone (``sv_cohort_recurrence.uncounted_carrier``
    keys) are embryos, whose calls the SV recurrence does not count: none by default."""

    async def uncounted(*_args: Any, **_kwargs: Any) -> list[str]:
        return list(embryos)

    patch_family_variant_name(monkeypatch, "uncounted_carriers", uncounted)


def stub_sv_postgres_lookups(monkeypatch: pytest.MonkeyPatch, *, embryos: Sequence[str] = ()) -> None:
    """Postgres holds no SV reviews, this family's or another's, cytobands, transcripts,
    phenotypes or coverage tracks for the SV search, and of the samples the recurrence leaves
    out, ``embryos`` alone (``count_embryos_of``)."""

    async def no_review_ids(*_args: Any, **_kwargs: Any) -> set[str]:
        return set()

    async def nothing(*_args: Any, **_kwargs: Any) -> dict:
        return {}

    async def no_phenotypes(*_args: Any, **_kwargs: Any) -> tuple[list[str], dict[str, str]]:
        return [], {}

    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", no_review_ids)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", nothing)
    patch_family_variant_name(monkeypatch, "earlier_structural_variant_classifications", nothing)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", nothing)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", no_phenotypes)
    patch_family_variant_name(monkeypatch, "interval_track_normalizations_by_sample", nothing)
    count_embryos_of(monkeypatch, embryos)
    place_svs_in_genes(monkeypatch, {})


def forbid_sv_native_page(monkeypatch: pytest.MonkeyPatch, why: str) -> None:
    """The callset's native page may not answer: its SQL does not apply the search's filters
    (``why``), so a search that reached it would pass them over."""

    async def native_summary(*_args: Any, **_kwargs: Any):
        raise AssertionError(why)

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_summary", native_summary)


def serve_stored_sv_rows(
    monkeypatch: pytest.MonkeyPatch, records: Iterable[StructuralVariantRecord]
) -> list[tuple[str, dict[str, Any]]]:
    """ClickHouse holding ``records``: every query gets all their rows, so the record filter
    decides (the SQL applies neither a length nor a type, and every row meets the conditions
    it does send: the family, its samples), but the page's annotation read and the ranking's
    frequency read, which get those of the SVs they ask for. Returns the queries sent, with
    their parameters."""
    sent: list[tuple[str, dict[str, Any]]] = []
    rows = [stored_sv_row(record, key) for key, record in enumerate(records, start=1)]

    by_key = dict(enumerate(records, start=1))

    async def execute(query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        sent.append((query, dict(params)))
        # It holds this family's SVs alone: no other family carries one
        # (``sv_cohort_recurrence``).
        if "other_families" in query:
            return []
        # The page's annotations and the ranking's frequencies, of the SVs asked for.
        if "sv_annotation_keys" in params:
            return [(key, json.dumps(by_key[key].annotations)) for key in params["sv_annotation_keys"]]
        if "sv_rank_keys" in params:
            return [(key, *sv_annotation_filter_values(by_key[key])[5:7]) for key in params["sv_rank_keys"]]
        return rows

    patch_family_variant_name(monkeypatch, "_execute_clickhouse", execute)
    return sent


# --------------------------------------------------------------------------- #
# The per-sample SV upload
# --------------------------------------------------------------------------- #


def upload_family_context(
    samples: Mapping[str, str], *, project_ids: list[str] | None = None
) -> FamilyMetadataContext:
    """The uploading family ``FAM``: ``samples`` maps each sample the family view shows to its
    uuid (a member left out is one the view hides, such as an inactive member)."""
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM",
        project_ids=project_ids if project_ids is not None else ["project-uuid"],
        sample_rows=[],
        sample_uuid_to_name={uuid: name for name, uuid in samples.items()},
        sample_name_to_uuid=dict(samples),
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def upload_sample_context(samples: Mapping[str, str], sample: str) -> SampleMetadataContext:
    """The uploaded sample of ``upload_family_context(samples)``."""
    return SampleMetadataContext(
        sample_uuid=samples[sample],
        sample_id=sample,
        family_uuid="family-uuid",
        family_id="FAM",
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


class _UploadResult:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = rows or []

    def mappings(self) -> "_UploadResult":
        return self

    def scalars(self) -> "_UploadResult":
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalar_one_or_none(self) -> None:
        return None


class UploadSession:
    """Postgres as the upload uses it: the stored-sample lookup of its column check (the
    family's samples are ``samples``, PROBAND alone by default), the sample's metadata read
    and update, and the commit."""

    def __init__(self, samples: Iterable[str] = ("PROBAND",)) -> None:
        self.samples = list(samples)

    async def execute(self, statement: Any, params: Any = None) -> _UploadResult:
        sql = " ".join(str(statement).split())
        if "FROM families f LEFT JOIN samples s" in sql:
            sample_uuids = list((params or {}).get("sample_uuids") or [])
            return _UploadResult(sample_uuids or [None])
        if "FROM samples WHERE family_id" in sql:
            return _UploadResult([{"sample_id": sample} for sample in self.samples])
        return _UploadResult()

    async def commit(self) -> None:
        return None


class SvStore:
    """The family's stored SV rows, served with the real read's scope: exactly the requested
    source's rows, every source's without one. ``reads`` is the source each read asked for,
    ``rewrites`` each rewrite's source and rows."""

    def __init__(self, rows: Iterable[StoredStructuralVariantRow] = ()) -> None:
        self.rows = list(rows)
        self.reads: list[str | None] = []
        self.rewrites: list[dict[str, Any]] = []

    @classmethod
    def of_records(cls, records: Iterable[StructuralVariantRecord], project: str = "project-uuid") -> "SvStore":
        """A store of ``records``, each a row of ``project``."""
        return cls(StoredStructuralVariantRow(project_id=project, record=record) for record in records)

    async def fetch(self, _assembly: Any, _family: Any, *, source: str | None = None) -> list[StoredStructuralVariantRow]:
        self.reads.append(source)
        return [row for row in self.rows if source is None or row.record.source == source]

    async def rewrite(
        self, _assembly: Any, _family: Any, rows: Iterable[StoredStructuralVariantRow], *, source=None, stored=()
    ) -> None:
        self.rewrites.append({"source": source, "rows": list(rows)})

    def written(self) -> list[StoredStructuralVariantRow]:
        """The rows of the one rewrite made."""
        assert len(self.rewrites) == 1, self.rewrites
        return self.rewrites[0]["rows"]


def install_sv_upload_fakes(
    monkeypatch: pytest.MonkeyPatch,
    store: SvStore,
    *,
    genes: Mapping[str, list[tuple[int, int, str]]] | None = None,
    known_samples: Iterable[str] | None = None,
    provenance: Callable[..., Awaitable[None]] | None = None,
) -> SvStore:
    """The upload's stores: the SV rows in ``store``, the gene table holding ``genes`` (none
    by default), and the manifest's provenance write (``provenance``, or nothing). With
    ``known_samples`` the stored-sample lookup of the column check answers them, without
    reaching the session. The family's write lock is Postgres's
    (test_family_variant_writes_serialized has it)."""

    async def gene_table(*_args: Any, **_kwargs: Any) -> Mapping[str, list[tuple[int, int, str]]]:
        return dict(genes or {})

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(structural_variant_upload, "fetch_family_structural_variant_rows", store.fetch)
    monkeypatch.setattr(structural_variant_upload, "rewrite_family_structural_variants", store.rewrite)
    monkeypatch.setattr(structural_variant_upload, "_fetch_genes_for_chroms", gene_table)
    monkeypatch.setattr(structural_variant_upload, "lock_family_variant_writes", nothing)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", provenance or nothing)
    if known_samples is not None:
        known = set(known_samples)

        async def known_vcf_sample_ids(*_args: Any, **_kwargs: Any) -> set[str]:
            return set(known)

        monkeypatch.setattr(structural_variant_upload, "known_vcf_sample_ids", known_vcf_sample_ids)
    return store
