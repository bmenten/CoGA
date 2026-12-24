"""The searches marked for an analysis (``services/marked_searches``), as the signed record freezes
them, the report and the variant pages list them, and ``marked_searches`` stores them.

A search is the filters and the order the server read, by the names of the list's own query
parameters, with what it read that can change since (the panel's version, the releases, the
phenotype) and what it returned. The words are the frontend's (``markedSearches.ts``), from these
values alone.
"""

from __future__ import annotations

from typing import Annotated, Dict, List, Literal, Optional

from pydantic import BaseModel, StringConstraints

from .signed_record_base import SnapshotClinicalCnvRelease, SnapshotGenePanel, SnapshotModel
from .variants import MemberWithoutCallsOut

MarkedSearchKind = Literal["small_variants", "structural_variants"]

# Each filter of the two variant pages, and the order of their lists, by its query parameter. Two
# parameters of those lists are the genome tracks' own (``salient_only``, ``sample``): no page
# searches by them, so a search with one is not marked.
MarkedSearchParameterName = Literal[
    # Both lists.
    "chr",
    "start",
    "end",
    "gene",
    "inheritance",
    "type",
    "source",
    "sample_filter",
    "panel_id",
    "classification",
    "review_tag",
    "exclude_review_tag",
    "has_notes",
    "prioritize",
    "rank_by",
    "sort",
    "order",
    # The small-variant list.
    "intervals",
    "expanded_carrier_screening",
    "require_sv_second_hit",
    "ps",
    "transcript",
    "impact",
    "effect",
    "clinvar",
    "exclude_clinvar",
    "clinvar_pathogenic_override",
    "exclude_gene",
    "exclude_intervals",
    "rsid",
    "hgvsc",
    "hgvsp",
    "canonical_only",
    "mane_only",
    "lof_only",
    "max_gnomad_af",
    "max_gnomad_exomes_af",
    "max_gnomad_genomes_af",
    "max_gnomad_popmax_af",
    "max_topmed_af",
    "max_gnomad_ac",
    "max_gnomad_hom_count",
    "max_gnomad_hemi_count",
    "max_callset_families",
    "min_cadd",
    "min_revel",
    "min_spliceai",
    "keep_spliceai",
    "sift",
    "polyphen",
    "pass_only",
    # The SV list.
    "length",
    "min_length",
    "remote_chr",
    "remote_start",
    "exonic_only",
    "phenotype",
    "hpo",
    "moi",
    "gencc_support",
    "region_flag",
    "max_control_af",
    "max_population_af",
    "min_pli",
    "max_other_families",
    "keep_known_cnvs",
]


class SnapshotSearchParameter(SnapshotModel):
    """One filter as the search read it. A list of genes or of intervals holds an entry each, so
    ``gene`` is the gene list the search was limited to."""

    name: MarkedSearchParameterName
    values: List[str]


class SnapshotSearchGene(SnapshotModel):
    """A gene as HGNC named it when the search read it."""

    symbol: str
    hgnc_id: str


class SnapshotSearchGeneName(SnapshotModel):
    """A name of the search's ``gene`` or ``exclude_gene`` filter, as typed, and what it was read as
    (``services/gene_names.py``)."""

    filter: Literal["gene", "exclude_gene"]
    name: str
    # ``read``: as ``genes``. ``as_written``: a name of the gene reference that HGNC does not hold.
    # ``unknown``: no gene had the name. ``not_loaded``: the names were not loaded, so nobody checked.
    state: Literal["read", "as_written", "unknown", "not_loaded"]
    # The genes it meant; of several, a search kept them all and left none of them out.
    genes: List[SnapshotSearchGene]


class SnapshotSearchTerm(SnapshotModel):
    hpo_id: str
    label: Optional[str]


class SnapshotSearchPhenotype(SnapshotModel):
    """What a ranking by the phenotype read: the HPO terms present in the affected members (in any
    member where none is affected) and the releases it matched them with."""

    terms: List[SnapshotSearchTerm]
    hpo_release: Optional[str]
    monarch_release: Optional[str]


class SnapshotSearchInputs(SnapshotModel):
    """What the search read beside the family's variants; null or empty for what it did not read."""

    assembly: str
    # The panel it was limited to, at its version then: its genes are that version's.
    panel: Optional[SnapshotGenePanel]
    # Each name of its gene filters, as typed, with the genes it was read as.
    gene_names: List[SnapshotSearchGeneName]
    # The ClinVar release CoGA read a small-variant search with; null when none was loaded.
    clinvar_release: Optional[str]
    # The knowledgebase whose known CNV syndromes the search kept, or counted as a second hit.
    clinical_cnvs: Optional[SnapshotClinicalCnvRelease]
    phenotype: Optional[SnapshotSearchPhenotype]
    # The samples of each person a genotype filter was asked of as a person, not a sample.
    same_person: List[List[str]]
    # The members without a call in the callsets the search read.
    without_calls: List[MemberWithoutCallsOut]
    # The label then of each review tag the search was filtered on, by its key.
    tag_labels: Dict[str, str]


class MarkedSearchContent(SnapshotModel):
    """The search as ``marked_searches.search`` stores it."""

    filters: List[SnapshotSearchParameter]
    inputs: SnapshotSearchInputs
    # The variants it returned, as the server counted them: exactly, more than ``variants``, or at
    # least ``variants`` when it read its first ``candidate_limit`` candidates only.
    variants: int
    count: Literal["exact", "more_than", "at_least"]
    candidate_limit: Optional[int]
    # The genes those variants are in, a lower bound where ``count`` is; null for an SV search, which
    # does not count them.
    genes: Optional[int]
    # The search asked to keep the known CNV syndromes on an assembly without them: none was kept.
    known_cnvs_unavailable: bool


class SnapshotMarkedSearch(MarkedSearchContent):
    """A search marked for the analysis, by whom and when, and whether the family's variants or its
    pedigree changed between then and the reading. The counts stay those of the marking."""

    kind: MarkedSearchKind
    name: str
    marked_by: str
    marked_at: str
    variants_changed: bool
    pedigree_changed: bool


class SnapshotMarkedSearches(SnapshotModel):
    """The searches marked for the analysis, the first marked first; none is its own statement."""

    searches: List[SnapshotMarkedSearch]


class MarkedSearchOut(SnapshotMarkedSearch):
    """A marked search as the report and the variant pages list it."""

    id: str


class MarkedSearchCreate(BaseModel):
    """The name a search is marked by, one line of text. The search itself is the request's query,
    read as the list reads it."""

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")
    ]
