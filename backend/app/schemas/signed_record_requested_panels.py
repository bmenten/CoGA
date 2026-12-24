"""The gene panels an analysis was asked to be read on, and which of its marked searches read them
(``signed_record``: the snapshot it belongs to; ``services/signed_record_requested_panels.py`` makes it).

The live report shows the same part, as it reads now.
"""

from __future__ import annotations

from typing import List

from .signed_record_base import SnapshotGenePanel, SnapshotModel


class SnapshotPanelSearches(SnapshotModel):
    """The marked searches of one kind of variants that read a gene of the panel whole."""

    # Their names, the first marked first.
    searches: List[str]
    # The panel's genes none of them reads; empty where ``searches`` is, which then says it of each.
    genes_not_read: List[str]


class SnapshotPanelMemberCoverage(SnapshotModel):
    """The panel's genes a member was not read deep enough in, by the limits of ``gene_coverage``."""

    sample: str
    partly: List[str]
    not_assessed: List[str]


class SnapshotRequestedPanel(SnapshotGenePanel):
    """A requested panel at the version it had, by whom and when it was requested, and what is not
    read of its genes, each by its symbol."""

    genes_digest: str
    set_by: str
    set_at: str
    # Without a place in the assembly: a search of the panel can miss their variants.
    genes_without_coordinates: List[str]
    small_variants: SnapshotPanelSearches
    structural_variants: SnapshotPanelSearches
    # One per member with a per-gene depth.
    coverage: List[SnapshotPanelMemberCoverage]


class SnapshotRequestedPanels(SnapshotModel):
    """The requested panels, in the order they were set; none is its own statement."""

    panels: List[SnapshotRequestedPanel]
    # The marked searches of which it cannot be told: CoGA no longer holds the genes of their panel's version.
    searches_not_told: List[str]
    # The members without a per-gene depth.
    without_depth: List[str]
