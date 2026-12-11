"""Pure gene symbol/transcript helpers and external browser/database URL builders."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlencode

from fastapi import HTTPException

from ..schemas import GeneExternalLinkOut
from .data_scope import is_primary_chromosome
from .sex_chromosomes import grc_build, is_t2t_chm13


def clingen_gene_url(symbol: str, hgnc_id: str | None) -> str:
    """ClinGen's page of the gene: by its HGNC ID, else by its symbol."""
    return f"https://search.clinicalgenome.org/kb/genes/{quote(hgnc_id or symbol)}"

def _gene_symbol_candidates(symbol: str) -> list[str]:
    cleaned = symbol.strip()
    if not cleaned:
        return []
    candidates = [cleaned, cleaned.upper(), cleaned.capitalize()]
    unique: list[str] = []
    seen = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        unique.append(candidate)
    return unique


def _transcript_id_from_doc(doc: dict[str, Any]) -> str:
    extra = doc.get("extra") or {}
    return str(extra.get("transcript_id") or doc.get("gene_id") or doc.get("hgnc_symbol"))


_REFSEQ_TRANSCRIPT_PREFIXES = ("NM_", "NR_", "XM_", "XR_")


def _transcript_refseq_accessions(doc: dict[str, Any]) -> list[str]:
    """RefSeq transcript accessions for this transcript, protein accessions excluded.

    GENCODE's RefSeq mapping lists both sides of the pair — ``NM_007294.4`` alongside
    ``NP_009225.1`` — and a transcript table should offer only the transcript.
    """
    extra = doc.get("extra") or {}
    seen: list[str] = []
    for accession in extra.get("refseq_accessions") or []:
        value = str(accession or "").strip()
        if value.upper().startswith(_REFSEQ_TRANSCRIPT_PREFIXES) and value not in seen:
            seen.append(value)
    return seen


def _transcript_relevance_flags(doc: dict[str, Any]) -> dict[str, bool]:
    """Read MANE / Ensembl-canonical status off the annotation's own tags.

    GENCODE states this per transcript in its tag list (``MANE_Select``,
    ``MANE_Plus_Clinical``, ``Ensembl_canonical``), which the importer keeps on the row
    (``extra.tags``), so it is known for every gene without a network call.
    """
    extra = doc.get("extra") or {}
    tags = {str(tag) for tag in (extra.get("tags") or [])}
    return {
        "mane_select": "MANE_Select" in tags,
        "mane_plus_clinical": "MANE_Plus_Clinical" in tags,
        "ensembl_canonical": "Ensembl_canonical" in tags,
    }


def _transcript_count_from_docs(docs: list[dict[str, Any]]) -> int:
    return len({_transcript_id_from_doc(doc) for doc in docs})


def _pick_primary_gene_doc(docs: list[dict[str, Any]]) -> dict[str, Any]:
    if not docs:
        raise HTTPException(status_code=404, detail="Gene not found")
    # A gene present on both the primary chromosome and an ALT/scaffold contig has
    # one row per locus; always resolve to the effective chromosome first so the
    # chromosome view / search never jumps to an alt contig.
    return max(
        docs,
        key=lambda doc: (
            is_primary_chromosome(str(doc.get("chr", ""))),
            int(doc.get("end", 0)) - int(doc.get("start", 0)),
            len(doc.get("exons", [])),
            _transcript_id_from_doc(doc),
        ),
    )


def _gene_locus(doc: dict[str, Any]) -> str:
    chrom = str(doc.get("chr", ""))
    display = chrom if chrom.startswith("chr") else f"chr{chrom}"
    return f"{display}:{int(doc.get('start', 0)):,}-{int(doc.get('end', 0)):,}"


def _ucsc_db_name(assembly_name: str) -> str | None:
    # GRCh38 and GRCh37 under any name grc_build reads (hg38, GRCh38.p14, hg19, ...), the rule
    # the PARs are looked up by; T2T-CHM13 under any of its names.
    build = grc_build(assembly_name)
    if build == "GRCh38":
        return "hg38"
    if build == "GRCh37":
        return "hg19"
    if assembly_name == "GRCm39":
        return "mm39"
    if assembly_name == "GRCm38":
        return "mm10"
    if is_t2t_chm13(assembly_name):
        return "hs1"
    if assembly_name == "EquCab3.0":
        return "equCab3"
    return None


def _gnomad_dataset_name(assembly_name: str) -> str | None:
    build = grc_build(assembly_name)
    if build == "GRCh38":
        return "gnomad_r4"
    if build == "GRCh37":
        return "gnomad_r2_1"
    return None


def _first_identifier(extra: dict[str, Any], *paths: tuple[str, str]) -> str | None:
    """First non-empty identifier from ``extra[block][key]``, scalar or list.

    dbNSFP and HGNC both carry the same identifiers under their own block, and either
    may be absent for a given gene, so the caller lists the places to look in order of
    preference and takes whatever is actually there.
    """
    for block, key in paths:
        value = ((extra.get(block) or {}) if isinstance(extra.get(block), dict) else {}).get(key)
        if isinstance(value, list):
            value = next((entry for entry in value if str(entry or "").strip()), None)
        text_value = str(value or "").strip()
        if text_value:
            return text_value
    return None


def _build_external_links(
    *,
    symbol: str,
    gene_doc: dict[str, Any],
    assembly_name: str,
    ensembl_gene_id: str | None,
    ncbi_gene_id: str | None,
    hgnc_id: str | None,
    omim_gene_id: str | None,
    extra: dict[str, Any] | None = None,
) -> list[GeneExternalLinkOut]:
    chrom = str(gene_doc.get("chr", ""))
    chrom_label = chrom if chrom.startswith("chr") else f"chr{chrom}"
    locus = f"{chrom_label}:{int(gene_doc.get('start', 0))}-{int(gene_doc.get('end', 0))}"
    ucsc_db = _ucsc_db_name(assembly_name)
    gnomad_dataset = _gnomad_dataset_name(assembly_name)
    pubmed_query = quote(f"{symbol}[Title/Abstract] OR {symbol}[MeSH Terms]")

    # dbNSFP and HGNC both hand us exact accessions for this gene. Where one exists the
    # link resolves to the record itself rather than running a symbol search and hoping
    # the first hit is the right gene.
    extra = extra or {}
    uniprot_accession = _first_identifier(
        extra,
        ("dbnsfp_identifiers", "uniprot_accessions"),
        ("hgnc_identifiers", "uniprot_ids"),
    )
    ccds_id = _first_identifier(
        extra, ("dbnsfp_identifiers", "ccds_ids"), ("hgnc_identifiers", "ccds_id")
    )
    ucsc_id = _first_identifier(
        extra, ("dbnsfp_identifiers", "ucsc_ids"), ("hgnc_identifiers", "ucsc_id")
    )

    links = [
        GeneExternalLinkOut(
            label="Ensembl",
            href=(
                f"https://www.ensembl.org/id/{ensembl_gene_id}"
                if ensembl_gene_id
                else f"https://www.ensembl.org/Multi/Search/Results?q={quote(symbol)}"
            ),
        ),
        GeneExternalLinkOut(
            label="NCBI Gene",
            href=(
                f"https://www.ncbi.nlm.nih.gov/gene/{ncbi_gene_id}"
                if ncbi_gene_id
                else f"https://www.ncbi.nlm.nih.gov/gene/?term={quote(symbol)}%5Bsym%5D"
            ),
        ),
        GeneExternalLinkOut(
            label="OMIM",
            href=(
                f"https://www.omim.org/entry/{omim_gene_id}"
                if omim_gene_id
                else f"https://www.omim.org/search?search={quote(symbol)}"
            ),
        ),
        GeneExternalLinkOut(label="PubMed", href=f"https://pubmed.ncbi.nlm.nih.gov/?term={pubmed_query}"),
        GeneExternalLinkOut(label="ClinGen", href=clingen_gene_url(symbol, hgnc_id)),
        GeneExternalLinkOut(
            label="GenCC",
            href=(
                f"https://search.thegencc.org/genes/{quote(hgnc_id)}"
                if hgnc_id
                else f"https://search.thegencc.org/search?search={quote(symbol)}"
            ),
        ),
        GeneExternalLinkOut(
            label="DECIPHER",
            href=f"https://www.deciphergenomics.org/gene/{quote(symbol)}/overview/protein-genomic-info",
        ),
        GeneExternalLinkOut(label="GeneCards", href=f"https://www.genecards.org/cgi-bin/carddisp.pl?gene={quote(symbol)}"),
        GeneExternalLinkOut(
            label="Open Targets",
            href=(
                f"https://platform.opentargets.org/target/{quote(ensembl_gene_id)}"
                if ensembl_gene_id
                else f"https://platform.opentargets.org/search?query={quote(symbol)}"
            ),
        ),
        GeneExternalLinkOut(label="GTEx", href=f"https://gtexportal.org/home/gene/{quote(symbol)}"),
        GeneExternalLinkOut(label="ClinVar", href=f"https://www.ncbi.nlm.nih.gov/clinvar/?term={quote(symbol)}%5Bgene%5D"),
        GeneExternalLinkOut(
            label="UniProt",
            href=(
                f"https://www.uniprot.org/uniprotkb/{quote(uniprot_accession)}/entry"
                if uniprot_accession
                else f"https://www.uniprot.org/uniprotkb?query=gene:{quote(symbol)}"
            ),
        ),
        GeneExternalLinkOut(
            label="GeneReviews",
            href=f"https://www.ncbi.nlm.nih.gov/books/?term={quote(symbol)}%5Bbook%5D%20AND%20GeneReviews%5Bbook%5D",
        ),
        GeneExternalLinkOut(label="PanelApp", href=f"https://panelapp.genomicsengland.co.uk/entities/{quote(symbol)}"),
    ]
    if ccds_id:
        links.append(
            GeneExternalLinkOut(
                label="CCDS",
                href=(
                    "https://www.ncbi.nlm.nih.gov/CCDS/CcdsBrowse.cgi?"
                    f"{urlencode({'REQUEST': 'CCDS', 'DATA': ccds_id})}"
                ),
            )
        )
    if ucsc_db:
        # The gene-model page when the UCSC id is known, otherwise the locus in the browser.
        links.append(
            GeneExternalLinkOut(
                label="UCSC",
                href=(
                    "https://genome.ucsc.edu/cgi-bin/hgGene?"
                    f"{urlencode({'db': ucsc_db, 'hgg_gene': ucsc_id})}"
                    if ucsc_id
                    else "https://genome.ucsc.edu/cgi-bin/hgTracks?"
                    f"{urlencode({'db': ucsc_db, 'position': locus})}"
                ),
            )
        )
    if ensembl_gene_id and gnomad_dataset:
        links.append(
            GeneExternalLinkOut(
                label="gnomAD",
                href=f"https://gnomad.broadinstitute.org/gene/{quote(ensembl_gene_id)}?dataset={gnomad_dataset}",
            )
        )
    return links
