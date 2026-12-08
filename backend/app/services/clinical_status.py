"""A family member's affected status, read from its clinical status alone.

``family_members.clinical_status`` is the one stored field (``03_assay.sql`` checks it holds
``affected``, ``unaffected`` or ``unknown``). Every reader derives the member's status from it
here:

* ``affected``: affected. The inheritance modes require the variant in this member, the
  compound-het pair reads them, the PED's phenotype column is 2.
* ``unaffected``: known not to be affected. The modes require the variant's absence (or a
  carrier's genotype), the PED column is 1.
* ``unknown``: neither. No mode constrains the member, the PED column is 0.
"""

from __future__ import annotations


def is_affected(clinical_status: str | None) -> bool:
    """Whether a member of this clinical status is affected: ``affected`` only."""
    return clinical_status == "affected"


def is_unaffected(clinical_status: str | None) -> bool:
    """Whether a member of this clinical status is known not to be affected: ``unaffected``
    only, never ``unknown``."""
    return clinical_status == "unaffected"
