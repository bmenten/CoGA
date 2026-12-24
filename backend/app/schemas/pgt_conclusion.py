"""What a client sends to save an analyst's conclusion of a PGT embryo
(``PUT /families/{family_id}/pgt-analysis/conclusion``, ``services/pgt_conclusion_pg.py``). The answer is
the analysis with it (``pgt.ServedPgtAnalysisOut``)."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, field_validator

from .pgt import PgtConcludedChromosomes, PgtConcludedResult


class PgtIndicationConclusionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: int
    result: PgtConcludedResult


class PgtEmbryoConclusionIn(BaseModel):
    """What the analyst concludes of one embryo: a result at each indication, and the chromosomes."""

    model_config = ConfigDict(extra="forbid")

    results: List[PgtIndicationConclusionIn]
    chromosomes: PgtConcludedChromosomes
    note: Optional[str]

    @field_validator("note")
    @classmethod
    def _blank_note_is_none(cls, note: Optional[str]) -> Optional[str]:
        return (note or "").strip() or None


class PgtEmbryoConclusionUpdate(BaseModel):
    """The conclusion of the embryo ``sample``; null removes the one it has."""

    model_config = ConfigDict(extra="forbid")

    sample: str
    conclusion: Optional[PgtEmbryoConclusionIn]
    # What the analyst was shown of the embryo (``PgtConclusionChoicesOut.reading``).
    reading: str
    # The ``updated_at`` of the conclusion the client loaded, null when it loaded none (REQ-TRACE-010).
    expected_updated_at: Optional[datetime]
