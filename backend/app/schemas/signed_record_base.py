"""What every part of the signed record is built on (``signed_record``: the snapshot)."""

from __future__ import annotations

from typing import Literal, Union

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
