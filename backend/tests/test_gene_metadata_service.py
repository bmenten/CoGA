"""The gene page's profile (``gene_metadata_service``): its locus, its transcripts and its links.

A gene placed on a primary chromosome and on an ALT or scaffold contig resolves to the primary
chromosome, the larger contig copy notwithstanding. Each transcript carries the MANE and
Ensembl-canonical badges its annotation's own tags state, its CCDS id and its RefSeq transcript
accessions (protein accessions left out). The external links use the identifiers the gene
reference holds (UniProt, CCDS, UCSC's gene id) and fall back to a search or the locus without
them. The assembly-name rules of the UCSC and gnomAD links are in ``test_assembly_names.py``.
All values are synthetic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import HTTPException

from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._query_results import MappingRows
from backend.app.services import gene_metadata_service
from backend.app.services.access_control import CurrentUser
from backend.app.services.data_scope import is_primary_chromosome
from backend.app.services.gene_info_jobs_pg import HumanGeneContext
from backend.app.services.gene_names import NamedGene
from backend.app.services.gene_external_links import (
    _build_external_links,
    _first_identifier,
    _pick_primary_gene_doc,
    _transcript_relevance_flags,
)


# ---- The gene's locus: the primary chromosome first --------------------------------------------


def test_is_primary_chromosome_accepts_main_assembly_only() -> None:
    for value in ("1", "22", "X", "Y", "MT", "M", "chr1", "chrX"):
        assert is_primary_chromosome(value), value
    for value in ("1_KI270766v1_alt", "Un_GL000195v1", "17_GL000205v2_random", "GL000009.2", "23", ""):
        assert not is_primary_chromosome(value), value


def test_pick_primary_gene_doc_prefers_effective_chromosome_over_larger_alt_contig() -> None:
    # The ALT-contig copy is intentionally "larger"/exon-richer so a size-only
    # heuristic would choose it.
    alt_contig = {"chr": "1_KI270766v1_alt", "start": 0, "end": 100_000, "exons": [1, 2, 3, 4], "gene_id": "ALT"}
    primary = {"chr": "1", "start": 1_000, "end": 50_000, "exons": [1, 2], "gene_id": "PRIMARY"}

    chosen = _pick_primary_gene_doc([alt_contig, primary])

    assert chosen["chr"] == "1"
    assert chosen["gene_id"] == "PRIMARY"


def test_pick_primary_gene_doc_falls_back_to_alt_contig_when_no_primary_exists() -> None:
    alt_only = {"chr": "Un_GL000195v1", "start": 0, "end": 10_000, "exons": [], "gene_id": "ALT"}

    chosen = _pick_primary_gene_doc([alt_only])

    assert chosen["gene_id"] == "ALT"


# ---- The transcripts' badges, CCDS and RefSeq accessions ----------------------------------------


def test_transcript_flags_come_from_the_annotation_tags() -> None:
    doc = {
        "extra": {
            "transcript_id": "ENST00000357654.9",
            "mane_select": True,
            "tags": ["basic", "Ensembl_canonical", "MANE_Select", "CCDS"],
        }
    }

    assert _transcript_relevance_flags(doc) == {
        "mane_select": True,
        "mane_plus_clinical": False,
        "ensembl_canonical": True,
    }


def test_transcript_flags_read_mane_from_the_tag_list_alone() -> None:
    # The importer writes a mane_select boolean, but an annotation that only carries the
    # tag must still badge — the tags are the authority.
    doc = {"extra": {"tags": ["basic", "MANE_Plus_Clinical"]}}

    flags = _transcript_relevance_flags(doc)

    assert flags["mane_plus_clinical"] is True
    assert flags["mane_select"] is False


def test_transcript_flags_default_to_false_without_tags() -> None:
    # refGene-sourced rows carry none of this; they must not be badged by accident.
    assert _transcript_relevance_flags({"extra": {"transcript_id": "NM_007294.4"}}) == {
        "mane_select": False,
        "mane_plus_clinical": False,
        "ensembl_canonical": False,
    }
    assert _transcript_relevance_flags({}) == {
        "mane_select": False,
        "mane_plus_clinical": False,
        "ensembl_canonical": False,
    }


def test_transcript_flags_do_not_confuse_the_extended_canonical_tag() -> None:
    # GENCODE also ships "Ensembl_canonical_extended", which is a different claim.
    doc = {"extra": {"tags": ["basic", "Ensembl_canonical_extended"]}}

    assert _transcript_relevance_flags(doc)["ensembl_canonical"] is False


# ---- The external links ----------------------------------------------------------------------

BRCA1_EXTRA = {
    "dbnsfp_identifiers": {
        "uniprot_accessions": ["P38398"],
        "ccds_ids": ["CCDS11453", "CCDS11454"],
        "ucsc_ids": ["uc002ict.4"],
    }
}


def _links(extra):
    return {
        link.label: link.href
        for link in _build_external_links(
            symbol="BRCA1",
            gene_doc={"chr": "17", "start": 43044295, "end": 43125364},
            assembly_name="GRCh38",
            ensembl_gene_id="ENSG00000012048",
            ncbi_gene_id="672",
            hgnc_id="HGNC:1100",
            omim_gene_id="113705",
            extra=extra,
        )
    }


def test_external_links_use_the_uniprot_accession_we_hold() -> None:
    links = _links(BRCA1_EXTRA)

    # Not a symbol search that hopes the first hit is the right gene.
    assert links["UniProt"] == "https://www.uniprot.org/uniprotkb/P38398/entry"


def test_external_links_open_decipher_on_its_protein_browser() -> None:
    links = _links({})

    assert links["DECIPHER"] == "https://www.deciphergenomics.org/gene/BRCA1/overview/protein-genomic-info"


def test_external_links_add_ccds_and_a_ucsc_gene_page() -> None:
    links = _links(BRCA1_EXTRA)

    assert "CCDS" in links
    assert "DATA=CCDS11453" in links["CCDS"]
    assert "hgg_gene=uc002ict.4" in links["UCSC"]


def test_external_links_fall_back_to_searches_without_identifiers() -> None:
    links = _links({})

    assert links["UniProt"] == "https://www.uniprot.org/uniprotkb?query=gene:BRCA1"
    assert "CCDS" not in links
    # No UCSC id, so the browser opens at the locus instead of the gene model.
    assert "position=chr17" in links["UCSC"]


def test_external_links_fall_back_from_dbnsfp_to_hgnc_identifiers() -> None:
    links = _links({"hgnc_identifiers": {"uniprot_ids": ["Q6ZMQ8"], "ccds_id": ["CCDS999"]}})

    assert links["UniProt"] == "https://www.uniprot.org/uniprotkb/Q6ZMQ8/entry"
    assert "DATA=CCDS999" in links["CCDS"]


def test_first_identifier_skips_empty_entries_and_blocks() -> None:
    extra = {"dbnsfp_identifiers": {"uniprot_accessions": ["", "  ", "P38398"]}}

    assert _first_identifier(extra, ("dbnsfp_identifiers", "uniprot_accessions")) == "P38398"
    assert _first_identifier(extra, ("missing_block", "whatever")) is None
    assert _first_identifier({"dbnsfp_identifiers": "not-a-dict"}, ("dbnsfp_identifiers", "x")) is None


# ---- A transcript's RefSeq accessions ----------------------------------------------------------


def test_transcript_refseq_accessions_exclude_protein_ids() -> None:
    from backend.app.services.gene_metadata_service import _transcript_refseq_accessions

    # GENCODE's RefSeq mapping lists both sides of the pair; a transcript table should
    # offer the transcript, not the protein it encodes.
    doc = {
        "extra": {
            "refseq_accessions": [
                "NM_007294.4",
                "NP_009225.1",
                "NM_001407598.1",
                "NP_001394527.1",
            ]
        }
    }

    assert _transcript_refseq_accessions(doc) == ["NM_007294.4", "NM_001407598.1"]


def test_transcript_refseq_accessions_keep_non_coding_and_predicted_transcripts() -> None:
    from backend.app.services.gene_metadata_service import _transcript_refseq_accessions

    doc = {"extra": {"refseq_accessions": ["NR_110561.1", "XM_011516.2", "XR_001.1"]}}

    assert _transcript_refseq_accessions(doc) == ["NR_110561.1", "XM_011516.2", "XR_001.1"]


def test_transcript_refseq_accessions_dedupe_and_tolerate_absence() -> None:
    from backend.app.services.gene_metadata_service import _transcript_refseq_accessions

    assert _transcript_refseq_accessions(
        {"extra": {"refseq_accessions": ["NM_007294.4", "NM_007294.4", " "]}}
    ) == ["NM_007294.4"]
    # Most transcripts have no RefSeq equivalent at all.
    assert _transcript_refseq_accessions({"extra": {}}) == []
    assert _transcript_refseq_accessions({}) == []


# ---- The profile the gene page serves ----------------------------------------------------------
#
# ``build_gene_profile`` through a session that answers each of its reads: BRCA1 placed on
# GRCh38 (two transcripts) and on GRCh37 (one), the gene reference recorded under GRCh37 only,
# one panel naming the gene, and the GENCODE import of GRCh38.

GRCH38 = "00000000-0000-4000-8000-0000000000a8"
GRCH37 = "00000000-0000-4000-8000-0000000000a7"
HUMAN = HumanGeneContext(
    species={"id": "species-1", "name": "Homo sapiens"},
    assemblies=[
        {"id": GRCH38, "assembly_name": "GRCh38", "version": "p14"},
        {"id": GRCH37, "assembly_name": "GRCh37", "version": "p13"},
    ],
)
IMPORTED_AT = datetime(2026, 4, 8, tzinfo=timezone.utc)


def _gene_row(assembly_id: str, transcript_id: str, start: int, end: int, exons: int, **extra: Any) -> dict:
    return {
        "id": f"row-{transcript_id}",
        "assembly_id": assembly_id,
        "gene_id": transcript_id,
        "hgnc_symbol": "BRCA1",
        "chr": "17",
        "start": start,
        "end": end,
        "exons": [{"name": f"exon{n}"} for n in range(exons)],
        "strand": -1,
        "biotype": "protein_coding",
        "description": "BRCA1 (from the annotation)",
        "source": "gencode",
        "extra": {"transcript_id": transcript_id, **extra},
    }


GENE_ROWS = [
    # GENCODE states CCDS membership two ways on a transcript: the ccdsid attribute and a CCDS
    # tag. The id is the useful one, since it names the consensus record; a tag alone gives none.
    _gene_row(
        GRCH38,
        "ENST00000471181.7",
        43_045_629,
        43_125_300,
        1,
        tags=["basic", "CCDS", "MANE_Plus_Clinical"],
        ccds_id="",
    ),
    _gene_row(
        GRCH38,
        "ENST00000357654.9",
        43_044_295,
        43_125_364,
        2,
        tags=["basic", "Ensembl_canonical", "MANE_Select", "CCDS"],
        mane_select=True,
        ccds_id=" CCDS11453.1 ",
        refseq_accessions=["NM_007294.4", "NP_009225.1"],
    ),
    _gene_row(GRCH37, "ENST00000357654", 41_196_312, 41_277_381, 2, tags=["basic"]),
]
# The gene reference of BRCA1, recorded under GRCh37 alone.
GENE_INFO = {
    "assembly_id": GRCH37,
    "hgnc_symbol": "BRCA1",
    "gene_id": "ENSG00000012048",
    "display_name": "BRCA1 DNA repair associated",
    "summary": "Tumor suppressor involved in DNA repair.",
    "aliases": ["RNF53"],
    "previous_symbols": [],
    "ensembl_gene_id": "ENSG00000012048",
    "ncbi_gene_id": "672",
    "hgnc_id": "HGNC:1100",
    "omim_gene_id": "113705",
    "gene_type": "protein-coding gene",
    "location": "17q21.31",
    "homologs": [],
    "source_status": {},
    "extra": {"dbnsfp_identifiers": {"uniprot_accessions": ["P38398"]}},
    "updated_at": IMPORTED_AT,
}


class _GeneProfileSession:
    """Answers each read of ``build_gene_profile``; ``reads`` names them in order."""

    def __init__(self, gene_rows: list[dict]) -> None:
        self.gene_rows = gene_rows
        self.reads: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        sql = " ".join(str(statement).split())
        if "FROM genes g" in sql:
            self.reads.append("genes")
            return MappingRows(self.gene_rows)
        if "FROM gene_info WHERE assembly_id = CAST(:assembly_id AS uuid)" in sql:
            self.reads.append(f"gene_info of {params['assembly_id']}")
            return MappingRows([GENE_INFO] if params["assembly_id"] == GENE_INFO["assembly_id"] else [])
        if "FROM gene_info WHERE assembly_id IN" in sql:
            self.reads.append("gene_info of any human assembly")
            return MappingRows([GENE_INFO])
        if "FROM gene_panels" in sql:
            self.reads.append("panels")
            return MappingRows([{"panel_id": "panel-1", "name": "Hereditary cancer", "gene_count": 30}])
        if "FROM reference_dataset_imports" in sql:
            self.reads.append(f"gene import of {params['assembly_id']}")
            return MappingRows([{"source": "gencode v50 (Ensembl 116)", "performed_at": IMPORTED_AT}])
        raise AssertionError(f"unexpected SQL: {sql}")


def _profile(
    monkeypatch: pytest.MonkeyPatch,
    *,
    symbol: str = "brca1",
    assembly_id: str | None = None,
    gene_rows=GENE_ROWS,
    names: dict[str, list[NamedGene]] | None = None,
    loaded: bool = True,
):
    serve_gene_names(monkeypatch, names, gene_metadata_service, unknown=["FOO1"], loaded=loaded)

    async def human(_session: Any) -> HumanGeneContext:
        return HUMAN

    async def no_diseases(_session: Any, **_kwargs: Any) -> list:
        return []

    async def no_phenotypes(_session: Any, **_kwargs: Any) -> dict:
        return {}

    monkeypatch.setattr(gene_metadata_service, "_get_human_context", human)
    monkeypatch.setattr(gene_metadata_service, "list_monarch_gene_disease", no_diseases)
    monkeypatch.setattr(gene_metadata_service, "summarize_disease_phenotypes", no_phenotypes)
    session = _GeneProfileSession(list(gene_rows))
    viewer = CurrentUser(
        id="00000000-0000-4000-8000-0000000000b1",
        username="viewer@example.org",
        email="viewer@example.org",
        role="viewer",
        created_at=IMPORTED_AT,
    )
    profile = asyncio.run(
        gene_metadata_service.build_gene_profile(
            session,  # type: ignore[arg-type]
            symbol=symbol,
            assembly_id=assembly_id,
            family_id=None,
            project_id=None,
            user=viewer,
        )
    )
    return profile, session


def test_transcript_flags_and_ccds_travel_together_from_the_annotation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Each transcript row the gene page serves carries its own badges, its CCDS id as the
    # annotation states it (trimmed; none for a CCDS tag without an id) and its RefSeq
    # transcript accessions, the longest transcript first.
    profile, _session = _profile(monkeypatch)

    assert profile.transcript_count == 2
    assert [
        (
            transcript.transcript_id,
            transcript.ccds_id,
            transcript.mane_select,
            transcript.mane_plus_clinical,
            transcript.ensembl_canonical,
            transcript.refseq_accessions,
            transcript.exon_count,
        )
        for transcript in profile.transcripts
    ] == [
        ("ENST00000357654.9", "CCDS11453.1", True, False, True, ["NM_007294.4"], 2),
        ("ENST00000471181.7", None, False, True, False, [], 1),
    ]


def test_the_gene_profile_states_clingens_dosage_score_from_either_source(monkeypatch: pytest.MonkeyPatch) -> None:
    # The ACMG dialog applies PVS1 by this score. dbNSFP's copy writes it as a number, with its
    # words beside it, and comes first in the gene reference; ClinGen's own file, where the
    # reference holds it, writes the words and goes before the copy.
    dbnsfp = {"haploinsufficiency": "3", "description": "Sufficient evidence for dosage pathogenicity"}
    clingen = {
        "hgnc_id": "HGNC:1100",
        "haploinsufficiency": "Sufficient Evidence for Haploinsufficiency",
        "triplosensitivity": "No Evidence for Triplosensitivity",
    }
    changed = {**clingen, "haploinsufficiency": "Little Evidence for Haploinsufficiency"}

    def dosage(assertions: list[dict] | None) -> tuple | None:
        monkeypatch.setitem(GENE_INFO, "extra", {"clingen_dosage_assertions": assertions} if assertions else {})
        profile, _session = _profile(monkeypatch)
        found = profile.dosage
        return found and (found.source, found.haploinsufficiency_score, found.haploinsufficiency)

    assert dosage([dbnsfp]) == ("dbnsfp", 3, "Sufficient evidence for dosage pathogenicity")
    assert dosage([dbnsfp, clingen]) == ("clingen", 3, "Sufficient Evidence for Haploinsufficiency")
    assert dosage([dbnsfp, changed]) == ("clingen", 1, "Little Evidence for Haploinsufficiency")
    insufficient = {**clingen, "haploinsufficiency": "Insufficient Evidence for Haploinsufficiency"}
    assert dosage([insufficient]) == ("clingen", None, "Insufficient Evidence for Haploinsufficiency")
    assert dosage(None) is None


def test_the_gene_profile_opens_on_the_assembly_asked_for_and_lists_every_locus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without an assembly asked for, the first in the human order that places the gene.
    first, _session = _profile(monkeypatch)
    asked, _session = _profile(monkeypatch, assembly_id=GRCH37)
    # An assembly that is no human assembly is not asked for at all.
    elsewhere, _session = _profile(monkeypatch, assembly_id="00000000-0000-4000-8000-0000000000ff")

    assert (first.assembly_name, first.assembly_version, first.start, first.end) == (
        "GRCh38",
        "p14",
        43_044_295,
        43_125_364,
    )
    assert (asked.assembly_name, asked.start, [t.transcript_id for t in asked.transcripts]) == (
        "GRCh37",
        41_196_312,
        ["ENST00000357654"],
    )
    assert elsewhere.assembly_name == "GRCh38"
    for profile, primary in ((first, "GRCh38"), (asked, "GRCh37")):
        assert [
            (location.assembly_name, location.transcript_count, location.is_primary)
            for location in profile.assembly_locations
        ] == [("GRCh38", 2, primary == "GRCh38"), ("GRCh37", 1, primary == "GRCh37")]


def test_the_gene_profile_reads_the_gene_reference_of_another_assembly_when_its_own_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile, session = _profile(monkeypatch)

    # GRCh38's own record first, then any human assembly's; the annotation is GRCh38's import.
    assert session.reads == [
        "genes",
        f"gene_info of {GRCH38}",
        "gene_info of any human assembly",
        "panels",
        f"gene import of {GRCH38}",
    ]
    assert (profile.display_name, profile.summary, profile.ensembl_gene_id, profile.location) == (
        "BRCA1 DNA repair associated",
        "Tumor suppressor involved in DNA repair.",
        "ENSG00000012048",
        "17q21.31",
    )
    assert (profile.gene_annotation_source, profile.gene_annotation_imported_at) == (
        "gencode v50 (Ensembl 116)",
        IMPORTED_AT,
    )
    assert [(panel.name, panel.gene_count) for panel in profile.panels] == [("Hereditary cancer", 30)]
    links = {link.label: link.href for link in profile.external_links}
    # The links take the record's identifiers, on the assembly the page opened on.
    assert links["UniProt"] == "https://www.uniprot.org/uniprotkb/P38398/entry"
    assert links["gnomAD"] == "https://gnomad.broadinstitute.org/gene/ENSG00000012048?dataset=gnomad_r4"

    # A record of its own is read alone.
    _profile_37, session_37 = _profile(monkeypatch, assembly_id=GRCH37)
    assert f"gene_info of {GRCH37}" in session_37.reads
    assert "gene_info of any human assembly" not in session_37.reads


def test_a_former_name_opens_the_page_of_its_gene_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    # The gene reference still writes BRCA1; the page is that of the present symbol.
    opened, _session = _profile(monkeypatch, symbol="OLDB", names={"OLDB": [named("BRCAX", "former", former=["BRCA1"])]})
    assert (opened.symbol, opened.gene_id) == ("BRCAX", "ENST00000357654.9")
    assert opened.name_note is not None and opened.name_note.text == "OLDB is a former name of BRCAX."

    own, _session = _profile(monkeypatch, names={"BRCA1": [named("BRCA1"), named("GENEB", "alias")]})
    assert own.name_note is not None and own.name_note.text == "brca1 is also another name of GENEB."
    plain, _session = _profile(monkeypatch)
    assert (plain.symbol, plain.name_note) == ("BRCA1", None)


@pytest.mark.parametrize(
    ("symbol", "names", "loaded", "sentence"),
    [
        (
            "TWO",
            {"TWO": [named("GENEA", "former"), named("GENEB", "alias")]},
            True,
            "TWO is a former name of GENEA and another name of GENEB. Open the one meant.",
        ),
        ("FOO1", None, True, "FOO1: no gene of a loaded assembly has this name."),
        (
            "OLDX",
            {"OLDX": [named("GENEX", "former")]},
            True,
            "OLDX is a former name of GENEX, which has no position in a loaded assembly.",
        ),
        (
            "FOO1",
            None,
            False,
            "Gene not found. The gene names are not loaded, so a former name could not be checked.",
        ),
        (" ", None, True, "Gene not found"),
    ],
)
def test_a_name_that_opens_no_gene_says_why(
    monkeypatch: pytest.MonkeyPatch, symbol: str, names: Any, loaded: bool, sentence: str
) -> None:
    with pytest.raises(HTTPException) as refused:
        _profile(monkeypatch, symbol=symbol, gene_rows=[], names=names, loaded=loaded)

    assert (refused.value.status_code, refused.value.detail) == (404, sentence)


# ---- The gene–disease links of a page of variant cards ------------------------------------------
#
# ``list_gene_disease_links`` through a session that answers its two reads: Monarch's links and
# the gene reference's OMIM diseases, each filtered on the upper-cased symbols asked. The SQL
# itself (case, empty labels, order) runs on real Postgres in
# integration/test_gene_disease_links_integration.py.


def _monarch_row(symbol: str, mondo: str, label: str, causal: bool, sources: list[str]) -> dict:
    return {"symbol_key": symbol, "mondo_id": mondo, "disease_label": label, "causal": causal, "sources": sources}


class _DiseaseLinkSession:
    """Answers the two reads of ``list_gene_disease_links``; ``reads`` names them in order."""

    def __init__(self, monarch_rows: list[dict], reference_rows: list[dict]) -> None:
        self.monarch_rows = monarch_rows
        self.reference_rows = reference_rows
        self.reads: list[tuple[str, list[str]]] = []

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        sql = " ".join(str(statement).split())
        symbols = list(params["symbols"])
        if "FROM monarch_gene_disease" in sql:
            self.reads.append(("monarch", symbols))
            return MappingRows([row for row in self.monarch_rows if row["symbol_key"] in symbols])
        if "FROM gene_info g JOIN assemblies a" in sql:
            self.reads.append(("gene_info", symbols))
            return MappingRows([row for row in self.reference_rows if row["symbol_key"] in symbols])
        raise AssertionError(f"unexpected SQL: {sql}")


def _disease_links(session: _DiseaseLinkSession, symbols: list[str]):
    return asyncio.run(
        gene_metadata_service.list_gene_disease_links(session, symbols=symbols)  # type: ignore[arg-type]
    )


def test_disease_links_answer_each_gene_asked_once_in_the_order_asked() -> None:
    session = _DiseaseLinkSession(
        monarch_rows=[
            _monarch_row("FBN1", "MONDO:0007947", "Marfan syndrome", True, ["clingen", "omim"]),
            _monarch_row("FBN1", "MONDO:0011000", "isolated ectopia lentis", False, ["orphanet"]),
        ],
        reference_rows=[
            {
                "symbol_key": "FBN1",
                "assembly_name": "GRCh38",
                "omim_diseases": [{"label": "Marfan syndrome", "omim_id": "154700"}],
            }
        ],
    )

    links = _disease_links(session, ["fbn1", " BRCA2 ", "FBN1", "", "  "])

    # A symbol asked twice, in another case, is answered once under the spelling asked first;
    # a gene without any link still has its entry, with empty lists.
    assert [(entry.symbol, len(entry.monarch), len(entry.omim)) for entry in links] == [
        ("fbn1", 2, 1),
        ("BRCA2", 0, 0),
    ]
    assert session.reads == [("monarch", ["FBN1", "BRCA2"]), ("gene_info", ["FBN1", "BRCA2"])]
    assert [
        (link.disease_label, link.causal, link.sources, link.monarch_url) for link in links[0].monarch
    ] == [
        ("Marfan syndrome", True, ["clingen", "omim"], "https://monarchinitiative.org/MONDO:0007947"),
        ("isolated ectopia lentis", False, ["orphanet"], "https://monarchinitiative.org/MONDO:0011000"),
    ]


def test_disease_links_read_omim_from_the_first_human_assembly_that_holds_the_gene() -> None:
    def reference(symbol: str, assembly: str, label: str) -> dict:
        return {"symbol_key": symbol, "assembly_name": assembly, "omim_diseases": [{"label": label}]}

    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            reference("GENE1", "GRCh37", "from GRCh37"),
            reference("GENE1", "GRCh38", "from GRCh38"),
            reference("GENE1", "T2T-CHM13v2.0", "from T2T"),
            reference("GENE2", "GRCh37", "from GRCh37"),
            reference("GENE2", "T2T-CHM13v2.0", "from T2T"),
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2"])

    # GRCh38 first, then T2T-CHM13, then GRCh37, as the gene profile opens on.
    assert [[disease.label for disease in entry.omim] for entry in links] == [["from GRCh38"], ["from T2T"]]


def test_disease_links_serve_omim_diseases_with_a_label_and_link_an_omim_number_only() -> None:
    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            {
                "symbol_key": "GENE1",
                "assembly_name": "GRCh38",
                "omim_diseases": [
                    # The link is built from the number, never taken as stored.
                    {"label": " Marfan syndrome ", "omim_id": "154700", "href": "https://example.org/elsewhere"},
                    {"label": "No number"},
                    {"label": "Not a number", "omim_id": "MIM:12"},
                    {"label": "  ", "omim_id": "100100"},
                    "a bare string",
                ],
            },
            {"symbol_key": "GENE2", "assembly_name": "GRCh38", "omim_diseases": None},
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2"])

    assert [(disease.label, disease.omim_id, disease.href) for disease in links[0].omim] == [
        ("Marfan syndrome", "154700", "https://www.omim.org/entry/154700"),
        ("No number", None, None),
        ("Not a number", "MIM:12", None),
    ]
    assert links[1].omim == []


def test_disease_links_without_a_symbol_read_nothing() -> None:
    session = _DiseaseLinkSession(monarch_rows=[], reference_rows=[])

    assert _disease_links(session, []) == []
    assert _disease_links(session, ["", "  "]) == []
    assert session.reads == []


def test_the_disease_link_lookup_refuses_more_genes_than_a_page_shows() -> None:
    from backend.app.routers.genes import get_gene_disease_links

    session = _DiseaseLinkSession(monarch_rows=[], reference_rows=[])
    viewer = CurrentUser(
        id="00000000-0000-4000-8000-0000000000b1",
        username="viewer@example.org",
        email="viewer@example.org",
        role="viewer",
        created_at=IMPORTED_AT,
    )
    asked = [f"GENE{n}" for n in range(gene_metadata_service.MAX_DISEASE_LINK_SYMBOLS + 1)]

    with pytest.raises(HTTPException) as refused:
        asyncio.run(get_gene_disease_links(symbol=asked, session=session, user=viewer))  # type: ignore[arg-type]

    assert refused.value.status_code == 422
    assert session.reads == []
    # A page's worth is answered.
    answered = asyncio.run(
        get_gene_disease_links(symbol=asked[:-1], session=session, user=viewer)  # type: ignore[arg-type]
    )
    assert len(answered) == gene_metadata_service.MAX_DISEASE_LINK_SYMBOLS


def test_disease_links_name_the_modes_of_inheritance_of_the_genes_counted_curations() -> None:
    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            {
                "symbol_key": "GENE1",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "gencc_assertions": [
                    {"moi_title": "Autosomal recessive", "classification_title": "Strong"},
                    {"moi_title": "Autosomal recessive", "classification_title": "Definitive"},
                    {"moi_title": "Autosomal dominant", "classification_title": "Supportive"},
                    # Too weak, or no mode, or no classification: none of these counts.
                    {"moi_title": "X-linked", "classification_title": "Limited"},
                    {"moi_title": "Mitochondrial", "classification_title": "Disputed Evidence"},
                    {"moi_title": "Y-linked inheritance", "classification_title": "Refuted Evidence"},
                    {"moi_title": "Unknown", "classification_title": "Definitive"},
                    {"moi_title": "Semidominant"},
                    "a bare string",
                ],
                "clingen_validity_assertions": [
                    {"moi": "AR", "classification": "Definitive"},
                    {"moi": "XL", "classification": "Moderate"},
                    {"moi": "UD", "classification": "Definitive"},
                    {"moi": "SD", "classification": "No Known Disease Relationship"},
                ],
            },
            {"symbol_key": "GENE2", "assembly_name": "GRCh38", "omim_diseases": [], "gencc_assertions": None},
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2"])

    # In the card's order (AD, AR, ..., XL), each with what states it, strongest first.
    assert [(entry.mode, entry.label, entry.evidence) for entry in links[0].inheritance] == [
        ("AD", "Autosomal dominant", ["GenCC Supportive"]),
        ("AR", "Autosomal recessive", ["ClinGen Definitive", "GenCC Definitive", "GenCC Strong"]),
        ("XL", "X-linked", ["ClinGen Moderate"]),
    ]
    assert links[1].inheritance == []


def test_disease_links_name_the_curations_of_a_dominant_disease_with_limited_evidence() -> None:
    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            {
                "symbol_key": "GENE1",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "gencc_assertions": [
                    {"moi_title": "Autosomal recessive", "classification_title": "Definitive"},
                    {"moi_title": "Autosomal dominant", "classification_title": "Limited"},
                    {"moi_title": "Semidominant", "classification_title": "Limited"},
                ],
                "clingen_validity_assertions": [{"moi": "AD", "classification": "Limited"}],
            },
            {
                "symbol_key": "GENE2",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "gencc_assertions": [
                    {"moi_title": "Autosomal recessive", "classification_title": "Limited"},
                    {"moi_title": "Autosomal dominant", "classification_title": "Refuted Evidence"},
                    {"moi_title": "Autosomal dominant", "classification_title": "Strong"},
                ],
            },
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2"])

    # Limited evidence gives no mode, and is named apart, each source once.
    assert [entry.mode for entry in links[0].inheritance] == ["AR"]
    assert links[0].limited_dominant == ["ClinGen Limited", "GenCC Limited"]
    # A recessive disease with limited evidence, a refuted dominant one and a well-founded one are not it.
    assert links[1].limited_dominant == []


def test_inheritance_modes_read_clingen_codes_and_gencc_words() -> None:
    mode = gene_metadata_service._inheritance_mode
    assert [mode(value) for value in ("AD", "ar", "XLD", "XLR", "MT", "UD", "Other", None, "")] == [
        "AD",
        "AR",
        "XLD",
        "XLR",
        "MT",
        None,
        None,
        None,
        None,
    ]
    assert [
        mode(value)
        for value in (
            "Autosomal dominant inheritance",
            "Semidominant",
            "X-linked recessive",
            "X-linked dominant inheritance",
            "X-linked",
            "Mitochondrial",
            "Y-linked inheritance",
            "Somatic mosaicism",
        )
    ] == ["AD", "SD", "XLR", "XLD", "XL", "MT", "YL", None]


def test_disease_links_serve_clingens_own_dosage_curation_before_dbnsfps_copy() -> None:
    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            {
                "symbol_key": "GENE1",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "clingen_dosage_assertions": [
                    {"haploinsufficiency": "3", "description": "Sufficient evidence", "pmids": ["1"]},
                    {
                        "hgnc_id": "HGNC:1",
                        "haploinsufficiency": "Sufficient Evidence for Haploinsufficiency",
                        "triplosensitivity": "No Evidence for Triplosensitivity",
                        "online_report": "https://search.clinicalgenome.org/kb/gene-dosage/HGNC:1",
                        "date": "2021-09-23T08:27:44-04:00",
                    },
                ],
            },
            {
                "symbol_key": "GENE2",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "clingen_dosage_assertions": [
                    {"haploinsufficiency": "30", "description": "Gene associated with autosomal recessive phenotype"}
                ],
            },
            {
                "symbol_key": "GENE3",
                "assembly_name": "GRCh38",
                "omim_diseases": [],
                "clingen_dosage_assertions": [
                    {
                        "hgnc_id": "HGNC:3",
                        "haploinsufficiency": "Dosage Sensitivity Unlikely",
                        "triplosensitivity": "Little Evidence for Triplosensitivity",
                        # Only a web page is linked.
                        "online_report": "javascript:alert(1)",
                    }
                ],
            },
            {"symbol_key": "GENE4", "assembly_name": "GRCh38", "omim_diseases": [], "clingen_dosage_assertions": [{}]},
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2", "GENE3", "GENE4", "GENE5"])

    def dosage(entry):
        if entry.dosage is None:
            return None
        return (
            entry.dosage.source,
            entry.dosage.haploinsufficiency_score,
            entry.dosage.haploinsufficiency,
            entry.dosage.triplosensitivity_score,
            entry.dosage.triplosensitivity,
            entry.dosage.gene_url,
            entry.dosage.report_url,
        )

    # ClinGen's gene page by the curation's HGNC ID (by the symbol without one), as the gene
    # page's external link writes it; its dosage page where the curation names one.
    assert [dosage(entry) for entry in links] == [
        (
            "clingen",
            3,
            "Sufficient Evidence for Haploinsufficiency",
            0,
            "No Evidence for Triplosensitivity",
            "https://search.clinicalgenome.org/kb/genes/HGNC%3A1",
            "https://search.clinicalgenome.org/kb/gene-dosage/HGNC:1",
        ),
        # dbNSFP's copy writes the score; its words come from the description.
        (
            "dbnsfp",
            30,
            "Gene associated with autosomal recessive phenotype",
            None,
            None,
            "https://search.clinicalgenome.org/kb/genes/GENE2",
            None,
        ),
        (
            "clingen",
            40,
            "Dosage Sensitivity Unlikely",
            1,
            "Little Evidence for Triplosensitivity",
            "https://search.clinicalgenome.org/kb/genes/HGNC%3A3",
            None,
        ),
        None,
        None,
    ]


def test_disease_links_name_the_release_of_clingens_dosage_file_only_where_it_was_read() -> None:
    def reference(symbol: str, status: Any) -> dict:
        return {"symbol_key": symbol, "assembly_name": "GRCh38", "omim_diseases": [], "clingen_dosage_status": status}

    release = {"release": "2026-12-01", "release_detail": {"checksum": "sha-1"}}
    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            reference("GENE1", {"status": "success", **release}),
            # Read, and it leaves the gene out.
            reference("GENE2", {"status": "missing", **release}),
            reference("GENE3", {"status": "error", "release_detail": {}}),
            reference("GENE4", None),
            reference("GENE5", {"status": "success", "release_detail": {}}),
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2", "GENE3", "GENE4", "GENE5", "GENE6"])

    assert [entry.dosage_release and entry.dosage_release.model_dump() for entry in links] == [
        {"release": "2026-12-01", "checksum": "sha-1"},
        {"release": "2026-12-01", "checksum": "sha-1"},
        None,
        None,
        {"release": None, "checksum": None},
        None,
    ]


def test_disease_links_place_the_gene_on_the_acmg_sf_list_only_as_the_list_was_read() -> None:
    listed = {
        "list": "ACMG SF",
        "version": "3.3",
        "gene": "GENE1",
        "hgnc_id": "HGNC:1",
        "phenotype": "Some cardiomyopathy",
        "category": "Cardiovascular",
        "inheritance": "AD",
        "variants_to_report": "All P and LP",
        "source_url": "https://example.test/acmg-sf",
    }

    def reference(symbol: str, entry: Any, status: Any) -> dict:
        return {
            "symbol_key": symbol,
            "assembly_name": "GRCh38",
            "omim_diseases": [],
            "acmg_secondary_finding": entry,
            "acmg_sf_status": status,
        }

    session = _DiseaseLinkSession(
        monarch_rows=[],
        reference_rows=[
            reference("GENE1", listed, {"status": "success"}),
            reference("GENE2", None, {"status": "missing"}),
            reference("GENE3", None, {"status": "error"}),
            reference("GENE4", None, {"status": "not_consulted"}),
            reference("GENE5", {**listed, "source_url": "javascript:alert(1)"}, {"status": "success"}),
        ],
    )

    links = _disease_links(session, ["GENE1", "GENE2", "GENE3", "GENE4", "GENE5", "GENE6"])

    sf = [entry.acmg_secondary_finding for entry in links]
    assert (sf[0].status, sf[0].version, sf[0].phenotype, sf[0].category, sf[0].inheritance) == (
        "listed",
        "3.3",
        "Some cardiomyopathy",
        "Cardiovascular",
        "AD",
    )
    assert (sf[0].variants_to_report, sf[0].source_url) == ("All P and LP", "https://example.test/acmg-sf")
    # "Not on the list" only where the list was read for the gene; a list that could not be
    # read, or a gene no sync read it for (GENE6 has no gene reference at all), says so.
    assert [entry.status for entry in sf[1:]] == ["not_listed", "unread", "not_consulted", "listed", "not_consulted"]
    assert sf[1].version is None
    # Only a web page is linked.
    assert sf[4].source_url is None
