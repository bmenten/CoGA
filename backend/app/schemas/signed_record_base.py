"""What every part of the signed record is built on (``signed_record``: the snapshot)."""

from __future__ import annotations

from typing import List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict

# A number as the record froze it: an integer or a float, each kept as it is.
Number = Union[int, float]
QcStatus = Literal["pass", "warn", "fail", "skip"]
QcVerdict = Literal["pass", "warn", "fail"]


class SnapshotModel(BaseModel):
    """A part of the snapshot: a key the model does not name is refused."""

    model_config = ConfigDict(extra="forbid")


class Unavailable(SnapshotModel):
    """A section, or a part of one, that could not be read when the record was made: the
    fixed sentence frozen in its place (``signed_record_sections._guarded``)."""

    unavailable: str


class PanelVersionOut(SnapshotModel):
    """A gene panel as a page names it: the version it has now and how many genes that holds."""

    panel_id: str
    name: str
    version: int
    gene_count: int


class SnapshotGenePanel(SnapshotModel):
    """What identifies a panel version and the release it was read from
    (``panel_use_audit.panel_identity``)."""

    panel_id: str
    name: Optional[str]
    version: int
    source: Optional[str]
    gene_count: int
    external_id: Optional[str]
    external_version: Optional[str]
    external_version_created: Optional[str]
    confidence_levels: Optional[List[str]]
    source_updated_at: Optional[str]


class SnapshotClinicalCnvRelease(SnapshotModel):
    source: Optional[str]
    release: Optional[str]
    release_date: Optional[str]
    source_url: Optional[str]
    loaded_at: Optional[str]
    records: Optional[int]
