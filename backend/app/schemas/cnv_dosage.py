"""What ClinGen's dosage curation says of an SV's own loss or gain (``services/cnv_dosage``): the
facts its CNV (ClinGen) classification suggests section 2 from, served with the SV and frozen with
its classification."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict

from .common import CopyChange
from .genes import GeneSourceReleaseOut
from .signed_record_base import SnapshotClinicalCnvRelease

# What an SV takes of a gene, on the transcript the gene is read on: all of it, one side of it (of
# the 3' side the last exon alone, told apart), or a part inside it, over an exon or in an intron.
CnvGenePart = Literal["whole", "five_prime", "three_prime", "last_exon", "inside", "intron"]
# Why CoGA suggests no benign criterion for a CNV that lies wholly inside a region ClinGen scores 40: it
# lies on chrX or chrY, a carrier has no copy left of what it removes, a carrier's call does not say
# whether one is left, it hits a gene or a region ClinGen scores 3 for its change, or CoGA could not
# read whether it does.
CnvBenignWithheld = Literal["sex_chromosome", "no_copy_left", "copies_not_known", "established", "not_read"]


class _StrictCnvModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CnvDosageRegionOut(_StrictCnvModel):
    """A region of the clinical CNV knowledgebase the CNV overlaps, with ClinGen's score for its
    change (haploinsufficiency for a loss, triplosensitivity for a gain): None where ClinGen gives
    none, and where the knowledgebase merged records that disagree (``disputed``)."""

    label: str
    chr: str
    start: int
    end: int
    score: Optional[int]
    disputed: bool
    # The fraction of the region the CNV covers, and whether that counts as the whole region
    # (``sv_known_cnv_regions.COMPLETE_REGION_SHARE``).
    covered: float
    complete: bool


class CnvDosageGeneOut(_StrictCnvModel):
    """A gene the CNV overlaps that ClinGen's own dosage file scores 3 for ``established``: for the
    loss of a copy (haploinsufficiency) and, read for a gain alone, for one more (triplosensitivity)."""

    gene: str
    established: List[CopyChange]
    part: CnvGenePart
    exons: List[int]
    exon_count: int


class CnvConstrainedGeneOut(_StrictCnvModel):
    gene: str
    pli: float


class CnvBenignRegionsOut(_StrictCnvModel):
    """The regions ClinGen scores 40 for the change (dosage sensitivity unlikely) that hold the whole
    CNV, whether an end of the CNV lies in a protein-coding gene, and why a benign criterion is not
    suggested all the same: empty where it is."""

    regions: List[CnvDosageRegionOut]
    cuts_gene: bool
    withheld: List[CnvBenignWithheld]


class CnvDosageOut(_StrictCnvModel):
    # The CNV's own copy change, the one its row serves (``VariantOut.copy_change``): the only one
    # read here.
    change: CopyChange
    # The regions it overlaps that ClinGen scores 3 for the change, its recurrent CNV regions without
    # that score, and those whose merged records disagree, the most covered first; a region stated under
    # ``benign`` is not among them. None on an assembly without a clinical CNV knowledgebase, where no
    # region can be matched.
    regions: Optional[List[CnvDosageRegionOut]]
    # The genes it overlaps that ClinGen scores 3, in genomic order. None where its genes could not be
    # read (``VariantOut.gene_count``).
    genes: Optional[List[CnvDosageGeneOut]]
    # How many of the genes it overlaps no sync looked up in ClinGen's dosage file: none of them reads
    # as not sensitive.
    genes_not_read: int
    # For a loss that hits no gene or region ClinGen scores 3: the genes it hits an exon of with a
    # gnomAD pLI of 0.9 or more, by the gene reference.
    constrained_genes: List[CnvConstrainedGeneOut]
    # None where no region ClinGen scores 40 holds the whole CNV.
    benign: Optional[CnvBenignRegionsOut]
    # What the regions and the genes were read from: the knowledgebase loaded for the assembly, and each
    # release of ClinGen's dosage file its genes were looked up in.
    knowledgebase: Optional[SnapshotClinicalCnvRelease]
    dosage_releases: List[GeneSourceReleaseOut]
