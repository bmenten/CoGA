"""What the two partners of a carrier screen carry together, by gene (``services/couple_screen``): the
*Carrier couple* page shows it, and the signed record's section ``carrier_couple`` freezes it."""

from __future__ import annotations

from typing import List, Literal, Optional

from .signed_record_base import SnapshotModel

CoupleFindingKind = Literal["small_variant", "structural_variant", "paraphase", "repeat"]
# ``known``: disease-causing by the analysis's class, by ClinVar where it has none, or by the
# caller's rule for the locus; ``uncertain``: it may be; ``not_counted``: shown, but it makes no gene a
# finding.
CoupleFindingWeight = Literal["known", "uncertain", "not_counted"]


class CoupleFindingOut(SnapshotModel):
    """A finding of one partner, and why it has its weight."""

    kind: CoupleFindingKind
    # What its review is kept by: the variant's ID, the repeat locus, Paraphase's name of the region.
    key: str
    name: str
    genotype: Optional[str]
    weight: CoupleFindingWeight
    basis: str
    # A small variant's or an SV's place, and how many other families in CoGA have the same SV (null: not read).
    locus: Optional[str]
    other_families: Optional[int]


class CouplePartnerReadingOut(SnapshotModel):
    """What one partner carries in a gene, and what could not be read of it in them."""

    findings: List[CoupleFindingOut]
    not_read: List[str]


class CoupleGeneOut(SnapshotModel):
    gene: str
    on_panel: bool
    reason: str
    # One per partner, in the order of ``CoupleScreenOut.partners``.
    partners: List[CouplePartnerReadingOut]


class CouplePanelOut(SnapshotModel):
    panel_id: str
    name: str
    version: int
    gene_count: int


class CouplePartnerOut(SnapshotModel):
    """A partner, by the samples the analysis read of them."""

    samples: List[str]
    sex: Optional[str]


class CoupleScreenOut(SnapshotModel):
    """The genes that put the couple's children at risk, and those still to assess."""

    panel: CouplePanelOut
    partners: List[CouplePartnerOut]
    # How the couple was read, and what was not read at all: whole sentences.
    criteria: List[str]
    not_read: List[str]
    at_risk: List[CoupleGeneOut]
    to_assess: List[CoupleGeneOut]
    # The genes with a finding that match no gene of the panel, so that it was compared with none.
    unmatched: List[CoupleGeneOut]
    # The genes that would be listed but for a review that classes a finding (likely) benign or excludes it.
    set_aside: List[str]
