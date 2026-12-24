"""An indication's causal variants, and the test of one of the family's members for them (REQ-PGT-016).

The package file, the indication editor, the family page and the signed record hold the same two
models. CoGA states no genotype of an embryo at a causal variant: the variant is what the request
names, and an embryo's calls rest on its haplotypes alone.
"""

from __future__ import annotations

from typing import Annotated, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..services.clickhouse_variant_ids import minimal_allele_id

# The causal variants an indication may have (the owner's decision of 2026-12-23): a recessive
# disorder has one of each parent.
MAX_CAUSAL_VARIANTS = 2

Allele = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
VariantName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ReportNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class CausalVariant(BaseModel):
    """One causal variant of an indication: its place and alleles as in a VCF, its name, or both.

    ``chr``, ``pos``, ``ref`` and ``alt`` are given together and held in their minimal form
    (``minimal_allele_id``), so that two spellings of an allele are one variant. ``name`` is its
    HGVS name; a variant without a single position (a large deletion, a repeat expansion) has a
    name in words alone."""

    model_config = ConfigDict(extra="forbid")

    chr: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]] = None
    pos: Optional[int] = Field(default=None, ge=1)
    ref: Optional[Allele] = None
    alt: Optional[Allele] = None
    name: Optional[VariantName] = None
    # The embryos' parent who carries it, when known; both where the two carry the same variant.
    carried_by: Optional[Literal["father", "mother", "both"]] = None

    @model_validator(mode="after")
    def _place_or_name(self) -> CausalVariant:
        if self.chr is None and self.pos is None and self.ref is None and self.alt is None:
            if self.name is None:
                raise ValueError("a causal variant has a position with its alleles, or a name")
            return self
        if self.chr is None or self.pos is None or self.ref is None or self.alt is None:
            raise ValueError("the chromosome, position, reference and alternate allele are given together")
        allele = minimal_allele_id(self.chr, self.pos, self.ref, self.alt)
        if allele is None:
            raise ValueError("the alleles are bases (A, C, G, T, N): name a variant without them in words")
        chrom, pos, self.ref, self.alt = allele.rsplit("-", 3)
        self.chr, self.pos = chrom.upper(), int(pos)
        if self.ref == self.alt:
            raise ValueError("the reference and the alternate allele are the same")
        return self


class CarrierTest(BaseModel):
    """The test a member's carrier status for an indication rests on: which of the indication's causal
    variants it looked for, by their number (1, 2), and its report's number. No variant where the
    indication names none."""

    model_config = ConfigDict(extra="forbid")

    variants: List[Annotated[int, Field(ge=1, le=MAX_CAUSAL_VARIANTS)]] = Field(
        default_factory=list, max_length=MAX_CAUSAL_VARIANTS
    )
    report: ReportNumber

    @field_validator("variants")
    @classmethod
    def _each_once(cls, variants: List[int]) -> List[int]:
        return sorted(set(variants))
