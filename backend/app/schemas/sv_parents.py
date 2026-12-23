"""What the parents of a child who carries a structural variant show of it: served with the SV, and
frozen with its CNV classification."""

from typing import Literal, Optional

from .signed_record_base import Number, SnapshotModel

ParentRole = Literal["father", "mother"]


class SvParentCallOut(SnapshotModel):
    """A parent's own call of the same SV by the same caller."""

    variant_id: str
    start: int
    end: int
    # The overlap of the two spans as a whole percentage, rounded down, of the longer one; None for
    # an insertion or a breakend, which a breakpoint places.
    overlap_percent: Optional[int]


class SvParentDepthOut(SnapshotModel):
    """How deep the parent was read over a CNV (``sv_parent_evidence``): the median of their
    caller's bins there, without a verdict."""

    # None: not measured.
    log2: Optional[Number]
    bins: int


class SvParentOut(SnapshotModel):
    """What one parent's sample shows of an SV a child of theirs carries."""

    role: ParentRole
    sample: str
    # None: no matching call, which does not show that the parent lacks the SV.
    call: Optional[SvParentCallOut]
    # Read only where no parent has a matching call; None where it was not read.
    depth: Optional[SvParentDepthOut]
