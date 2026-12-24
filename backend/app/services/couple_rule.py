"""Which genes put a couple's children at risk, from the findings of every data type together
(REQ-CARR-005): the couple rule of the small-variant screen (``at_risk_for_the_couple``, REQ-CARR-002),
applied to findings that are known to cause disease and to findings that may.

* **At risk**: the rule holds on the known findings alone. Both partners carry one in the gene, or
  either carries one on the X chromosome outside the regions X and Y share.
* **Uncertain**: the rule holds once the uncertain findings count too.
* **One partner**: one partner carries a known finding and the rule holds for nobody. That is no finding
  for the couple, unless the other partner was not fully read in the gene, or has an SV there that does
  not count (``couple_screen``).
* **Set aside**: the rule holds only when the findings a review classes (likely) benign, or excludes,
  count as well.

A gene in several copies (*HBA1* and *HBA2*, four together) can lose one without risk to a child: such a
finding (``minor``) counts only beside another finding of either partner that is not minor.

Pure: no I/O. The caller has matched each finding to its gene.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from ..schemas.couple_screen import CoupleFindingKind, CoupleFindingOut, CoupleFindingWeight
from .small_variant_gene_keys import GeneMatchKeys
from .small_variant_inheritance_pairs import CarriedVariant, at_risk_for_the_couple

# A gene, by one of the names it is matched by (``small_variant_gene_keys._joined_genes``).
GeneKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class CoupleFinding:
    """A finding of a gene in one partner or both, from any data type."""

    kind: CoupleFindingKind
    key: str
    name: str
    weight: CoupleFindingWeight
    basis: str
    # The gene names it is matched by, in capitals.
    gene_names: GeneMatchKeys
    # The partners (0, 1) who carry it, each with the genotype to show.
    carriers: Mapping[int, str | None]
    # On chrX outside the pseudo-autosomal regions.
    x_linked: bool
    minor: bool = False
    # Not counted because a review classes it (likely) benign or excludes it.
    set_aside: bool = False
    locus: str | None = None
    other_families: int | None = None

    def shown(self, partner: int) -> CoupleFindingOut:
        return CoupleFindingOut(
            kind=self.kind,
            key=self.key,
            name=self.name,
            genotype=self.carriers[partner],
            weight=self.weight,
            basis=self.basis,
            locus=self.locus,
            other_families=self.other_families,
        )


@dataclass(frozen=True, slots=True)
class CoupleVerdict:
    """The genes of each group of the module's docstring. A gene at risk or uncertain is in no other."""

    at_risk: frozenset[GeneKey]
    uncertain: frozenset[GeneKey]
    # The one partner who carries a known finding.
    one_partner: Mapping[GeneKey, int]
    set_aside: frozenset[GeneKey]


def _kept(findings: Collection[tuple[GeneKey, CoupleFinding]]) -> frozenset[GeneKey]:
    """The genes the couple rule keeps, read on ``findings`` alone."""
    more_than_minor = {gene for gene, finding in findings if not finding.minor}
    counted = [(gene, finding) for gene, finding in findings if gene in more_than_minor]
    at_risk = at_risk_for_the_couple(
        [CarriedVariant((gene,), frozenset(finding.carriers), finding.x_linked) for gene, finding in counted]
    )
    return frozenset(gene for (gene, _), risk in zip(counted, at_risk, strict=True) if risk)


def judge_couple(findings: Sequence[tuple[GeneKey, CoupleFinding]]) -> CoupleVerdict:
    """Read ``findings``, each with its gene, as one couple's."""
    known = [entry for entry in findings if entry[1].weight == "known"]
    counted = [entry for entry in findings if entry[1].weight != "not_counted"]
    at_risk = _kept(known)
    uncertain = _kept(counted) - at_risk
    unless_reviewed = [entry for entry in findings if entry[1].weight != "not_counted" or entry[1].set_aside]
    carriers: dict[GeneKey, set[int]] = defaultdict(set)
    for gene, finding in known:
        carriers[gene].update(finding.carriers)
    return CoupleVerdict(
        at_risk=at_risk,
        uncertain=uncertain,
        one_partner={
            gene: next(iter(partners))
            for gene, partners in carriers.items()
            if len(partners) == 1 and gene not in at_risk | uncertain
        },
        set_aside=_kept(unless_reviewed) - at_risk - uncertain,
    )
