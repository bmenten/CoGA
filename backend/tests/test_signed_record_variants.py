"""What the signed analysis record freezes of the reported variants (``signed_record_variants``).

Each reported variant as the family's variant lists serve it, one entry per callset or caller:
a small variant's gene, transcript, HGVS g., c. and p., consequence and each sample's genotype;
an SV's type, locus, length, cytoband, the genes its annotation names, the genes it overlaps in
its card's order and each sample's genotype and copy number. And the genes the descriptions
name, whose gene-reference releases the record freezes beside them.
"""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

from backend.app.schemas import GenotypeOut, VariantOut, VariantPage
from backend.app.schemas.signed_record import SnapshotVariantDescriptions, Unavailable
from backend.app.services import signed_record_variants as srv
from backend.tests._signed_record_fixture import built, json_of


def _context() -> types.SimpleNamespace:
    return types.SimpleNamespace(family_id="FAM1")


def _small(variant_id: str, *, source: str = "clair3", **fields: Any) -> VariantOut:
    return VariantOut.model_validate(
        {
            "id": variant_id,
            "chr": "1",
            "start": 2000,
            "end": 2001,
            "length": 1,
            "type": "snv",
            "source": source,
            "ref": "C",
            "alt": "T",
            "gene": "GENE_PATH",
            "gene_id": "ENSG01",
            "transcript_id": "ENST01",
            "hgvsg": "NC_000001.11:g.2000C>T",
            "hgvsc": "c.10C>T",
            "hgvsp": "p.(Arg4Trp)",
            "effect": "missense_variant",
            "impact": "MODERATE",
            "mane_select": True,
            "genotypes": [
                GenotypeOut(sample="PROBAND", gt="0/1", dp=30, ad=[15, 15], af=[0.5]),
                GenotypeOut(sample="MOTHER", gt="0/0", dp=28, gq=60),
            ],
            **fields,
        }
    )


def _overlap(gene: str, *, exons: list[int], introns: list[int], whole: bool) -> dict[str, Any]:
    """One gene an SV overlaps, as the SV list serves it (its gene reference facts left empty)."""
    return {
        "gene": gene,
        "transcript_id": f"ENST_{gene}",
        "mane_select": True,
        "exon_count": 4,
        "exons": exons,
        "introns": introns,
        "whole_transcript": whole,
        "ends_inside": 0 if whole else 2,
        "covers_five_prime_end": whole,
        "dosage": None,
        "ranked_dosage": "haploinsufficiency",
        "ranked_dosage_score": None,
        "inheritance": [],
        "diseases": [],
        "disease": "none",
        "pli": None,
        "acmg_secondary_finding": {"status": "not_listed"},
    }


# The SV spans GENE_SV whole and lies in an intron of BRCA2; its annotation names BRCA2 and the
# gene beside it, N4BP2L1. The list serves GENE_SV first, as it ranks an exonic gene first.
_SV_GENE_LOCATION: dict[str, Any] = {
    "location": "exonic",
    "genes": [
        _overlap("GENE_SV", exons=[1, 2, 3, 4], introns=[], whole=True),
        _overlap("BRCA2", exons=[], introns=[2], whole=False),
    ],
}


_KNOWN_REGION = {
    "id": "ISCA-37404",
    "label": "13q13.1 recurrent region",
    "chr": "1",
    "start": 6000,
    "end": 13000,
    "cytoband": "13q13.1",
    "recurrent": True,
    "hi_score": 3,
    "ts_score": None,
    "covered": 0.71,
}


def _sv(
    variant_id: str, *, source: str = "needlr", gene_location: dict[str, Any] | None = _SV_GENE_LOCATION
) -> VariantOut:
    return VariantOut.model_validate(
        {
            "id": variant_id,
            "chr": "1",
            "start": 7000,
            "end": 12000,
            "length": 5000,
            "type": "DEL",
            "source": source,
            "gene": "BRCA2",
            "gene_symbols": ["BRCA2", "N4BP2L1"],
            "copy_change": "loss",
            "annotation_extra": {"cytoband": "13q13.1"},
            "gene_location": gene_location,
            "iscn": "seq[GRCh38] 13q13.1(7000_12000)x1",
            "known_cnv_regions": [_KNOWN_REGION],
            "genotypes": [
                GenotypeOut(sample="PROBAND", gt="0/1", cn=1, read_support=18, qual=60.0),
                GenotypeOut(sample="FATHER", gt="0/1", cn=1),
            ],
        }
    )


def test_a_reported_variant_is_described_as_the_variant_list_serves_it(monkeypatch) -> None:
    asked: list[dict[str, Any]] = []

    async def _small_page(session, *, context, page, page_size, review_tags):
        asked.append({"kind": "small", "page_size": page_size, "review_tags": review_tags})
        # A reported variant called in two callsets, and one the review list does not report.
        return VariantPage(
            total=3,
            variants=[_small("1-2000-C-T", source="glimpse2"), _small("1-2000-C-T"), _small("9-9-A-G")],
        )

    async def _sv_page(session, *, context, page, page_size, filters):
        asked.append({"kind": "sv", "page_size": page_size, "review_tags": filters.review_tags})
        return VariantPage(total=1, variants=[_sv("1-7000-12000-DEL---")])

    monkeypatch.setattr(srv, "get_family_small_variants_page", _small_page)
    monkeypatch.setattr(srv, "get_family_structural_variants_page", _sv_page)
    out = json_of(asyncio.run(
        srv.variant_descriptions(
            object(),
            _context(),
            small_ids=["1-2000-C-T"],
            structural_ids=["1-7000-12000-DEL---"],
        )
    ))

    # The report's own list: every reported variant, up to the page maximum.
    assert asked == [
        {"kind": "small", "page_size": srv.MAX_VARIANT_PAGE_SIZE, "review_tags": ["report"]},
        {"kind": "sv", "page_size": srv.MAX_VARIANT_PAGE_SIZE, "review_tags": ["report"]},
    ]
    # One entry per callset, in a fixed order; nothing the record does not report.
    assert [(entry["variant_id"], entry["source"]) for entry in out["small"]] == [
        ("1-2000-C-T", "clair3"),
        ("1-2000-C-T", "glimpse2"),
    ]
    first = out["small"][0]
    assert {
        key: first[key]
        for key in ("gene", "transcript", "hgvsg", "hgvsc", "hgvsp", "consequence", "impact", "mane_select")
    } == {
        "gene": "GENE_PATH",
        "transcript": "ENST01",
        "hgvsg": "NC_000001.11:g.2000C>T",
        "hgvsc": "c.10C>T",
        "hgvsp": "p.(Arg4Trp)",
        "consequence": "missense_variant",
        "impact": "MODERATE",
        "mane_select": True,
    }
    assert (first["chrom"], first["start"], first["ref"], first["alt"]) == ("1", 2000, "C", "T")
    # Each sample's genotype as reviewed, samples in order.
    assert first["genotypes"] == [
        {"sample": "MOTHER", "gt": "0/0", "dp": 28, "gq": 60, "ad": None, "af": None},
        {"sample": "PROBAND", "gt": "0/1", "dp": 30, "gq": None, "ad": [15, 15], "af": [0.5]},
    ]
    [sv] = out["structural"]
    assert (sv["sv_type"], sv["chrom"], sv["start"], sv["end"], sv["length"]) == ("DEL", "1", 7000, 12000, 5000)
    assert sv["copy_change"] == "loss"
    # The genes its annotation names, and the genes it overlaps in the order its card ranked them.
    assert sv["annotated_genes"] == ["BRCA2", "N4BP2L1"]
    assert sv["gene_location"] == {
        "location": "exonic",
        "genes": [
            {
                "gene": "GENE_SV",
                "transcript_id": "ENST_GENE_SV",
                "mane_select": True,
                "exon_count": 4,
                "exons": [1, 2, 3, 4],
                "introns": [],
                "whole_transcript": True,
                "ends_inside": 0,
            },
            {
                "gene": "BRCA2",
                "transcript_id": "ENST_BRCA2",
                "mane_select": True,
                "exon_count": 4,
                "exons": [],
                "introns": [2],
                "whole_transcript": False,
                "ends_inside": 2,
            },
        ],
    }
    assert sv["cytoband"] == "13q13.1"
    # Its ISCN code and the known CNV region its loss matches, as its card named them; no
    # segment's support for another caller's SV.
    assert sv["iscn"] == "seq[GRCh38] 13q13.1(7000_12000)x1"
    assert (sv["segment_calls"], sv["segment_call_bounds"]) == ([], None)
    assert sv["known_cnv_regions"] == [_KNOWN_REGION]
    assert sv["genotypes"] == [
        {"sample": "FATHER", "gt": "0/1", "cn": 1, "read_support": None, "qual": None, "filter": None, "log2_ratio": None},
        {"sample": "PROBAND", "gt": "0/1", "cn": 1, "read_support": 18, "qual": 60.0, "filter": None, "log2_ratio": None},
    ]
    # The gene reference's releases are frozen for every gene the card read, named or overlapped.
    assert srv.described_genes(built(SnapshotVariantDescriptions, out)) == [
        "BRCA2",
        "GENE_PATH",
        "GENE_SV",
        "N4BP2L1",
    ]


@pytest.mark.parametrize(
    "gene_location",
    [
        # An SV between genes overlaps none, whatever genes its annotation names beside it.
        {"location": "intergenic", "genes": []},
        # On an assembly without transcripts no location is read, which says nothing of the genes.
        None,
    ],
)
def test_an_sv_overlapping_no_gene_freezes_the_genes_its_annotation_names(monkeypatch, gene_location) -> None:
    async def _sv_page(session, *, context, page, page_size, filters):
        return VariantPage(total=1, variants=[_sv("1-7000-12000-DEL---", gene_location=gene_location)])

    monkeypatch.setattr(srv, "get_family_structural_variants_page", _sv_page)
    out = json_of(asyncio.run(
        srv.variant_descriptions(object(), _context(), small_ids=[], structural_ids=["1-7000-12000-DEL---"])
    ))

    [sv] = out["structural"]
    assert (sv["gene_location"], sv["annotated_genes"]) == (gene_location, ["BRCA2", "N4BP2L1"])
    assert srv.described_genes(built(SnapshotVariantDescriptions, out)) == ["BRCA2", "N4BP2L1"]


def test_a_segment_call_freezes_what_supports_it_as_its_card_showed_it(monkeypatch) -> None:
    # A QDNAseq call: each embryo's segment against the level it was read at, the bounds with the
    # profile each came from, the log2 ratio per sample; on an assembly without a clinical CNV
    # knowledgebase no known region is read, which says nothing of the regions.
    lines = ["EMB1: log2 ratio -0.98 against 0", "EMB2: log2 ratio -1.02 against 0"]
    bounds = "DUP above +0.35 (provisional); DEL below -0.35 (provisional); at least 10 kb (provisional)"
    call = _sv("1-7000-12000-DEL---", source="qdnaseq").model_copy(
        update={
            "annotation_extra": {"cytoband": "13q13.1", "segment_calls": lines, "segment_call_bounds": bounds},
            "known_cnv_regions": None,
            "genotypes": [
                GenotypeOut(sample="EMB2", gt="./1", log2_ratio=-1.02),
                GenotypeOut(sample="EMB1", gt="./1", log2_ratio=-0.98),
            ],
        }
    )

    async def _sv_page(session, *, context, page, page_size, filters):
        return VariantPage(total=1, variants=[call])

    monkeypatch.setattr(srv, "get_family_structural_variants_page", _sv_page)
    out = json_of(asyncio.run(
        srv.variant_descriptions(object(), _context(), small_ids=[], structural_ids=["1-7000-12000-DEL---"])
    ))

    [sv] = out["structural"]
    assert (sv["segment_calls"], sv["segment_call_bounds"], sv["known_cnv_regions"]) == (lines, bounds, None)
    assert [(genotype["sample"], genotype["log2_ratio"]) for genotype in sv["genotypes"]] == [
        ("EMB1", -0.98),
        ("EMB2", -1.02),
    ]


def test_a_family_without_reported_variants_reads_no_variant_list(monkeypatch) -> None:
    async def _must_not_read(*args, **kwargs):
        raise AssertionError("no reported variant, no list to read")

    monkeypatch.setattr(srv, "get_family_small_variants_page", _must_not_read)
    monkeypatch.setattr(srv, "get_family_structural_variants_page", _must_not_read)
    out = json_of(asyncio.run(srv.variant_descriptions(object(), _context(), small_ids=[], structural_ids=[])))
    assert out == {"small": [], "structural": []}


def test_descriptions_that_could_not_be_read_name_no_gene() -> None:
    assert srv.described_genes(Unavailable(unavailable="The reported variants' descriptions could not be read.")) == []
