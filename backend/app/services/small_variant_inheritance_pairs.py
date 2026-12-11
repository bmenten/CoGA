"""The pedigree of a family and the in-memory inheritance verdicts over small-variant records:
de novo, compound-het pairs and carrier-screening genes."""

from __future__ import annotations

from typing import Any, Callable, Collection, Mapping, NamedTuple, Sequence
from fastapi import HTTPException
from .data_scope import is_mitochondrial_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_people import FamilyPeople
from .compound_het_phase import (
    PHASE_EVIDENCE_READ,
    PHASE_EVIDENCE_SEGREGATION,
    UNKNOWN_CARRIAGE,
    Carriage,
    FamilyPedigree,
    hit_origin,
    phased_alt_haplotype,
    segregation_phase,
    small_variant_carriage,
)
from .genotypes import genotype_has_alt
from .same_individual import person_of, persons, same_individual_pairs
from .sex_chromosomes import SexChromosome, hemizygous_chromosome
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    SmallVariantCarrierGene,
    SmallVariantCompoundHetGene,
    SmallVariantCompoundHetPair,
    _casefold,
)
from .variant_query_common import (
    COMPOUND_HET_PHASE_CIS,
    COMPOUND_HET_PHASE_TRANS,
    COMPOUND_HET_PHASE_UNKNOWN,
    _SMALL_INHERITANCE_ALIASES,
    _SUPPORTED_SMALL_INHERITANCE,
)
from .small_variant_gene_keys import (
    _call_has_alt,
    _call_is_confident_hom_ref,
    _call_is_het,
    _compound_het_gene_keys,
    _gene_match_keys,
    _gene_root,
    _join_gene_keys,
    _joined_genes,
    _primary_gene_keys,
    _resolve_compound_het_pair_gene_labels,
    _small_call_map,
    _small_record_sort_key,
)


_NAMED_PARENT_ROLES = frozenset({"mother", "father"})
# A biological parent the pedigree links without naming them father or mother.
_GENERIC_PARENT_ROLE = "parent"


def _parent_child_links(
    context: FamilyMetadataContext, roles: Collection[str] = _NAMED_PARENT_ROLES
) -> list[tuple[str, str, str]]:
    """The pedigree's (child, parent, role) links whose parent holds one of ``roles``: by
    default the parents named "mother" or "father"."""
    links: list[tuple[str, str, str]] = []
    for relationship in context.relationship_rows or []:
        if str(relationship.get("relationship_type")) != "parent_child":
            continue
        sample_a = relationship.get("sample_id_a")
        sample_b = relationship.get("sample_id_b")
        role_a = str(relationship.get("role_a") or "").lower()
        role_b = str(relationship.get("role_b") or "").lower()
        if role_b == "child" and role_a in roles and sample_a and sample_b:
            links.append((str(sample_b), str(sample_a), role_a))
        elif role_a == "child" and role_b in roles and sample_a and sample_b:
            links.append((str(sample_a), str(sample_b), role_b))
    return links


def _de_novo_parent_links(context: FamilyMetadataContext) -> dict[str, dict[str, str]]:
    """Each child sample's linked biological parents, with the role that link gives each:
    "mother", "father" or the generic "parent". The role is the link's, read per child, never a
    parent sample's role towards another child. A generic parent is kept: they never count as
    the parent who passes a son his X or Y, but an ALT call of theirs rules de novo out."""
    links: dict[str, dict[str, str]] = {}
    for child, parent, role in _parent_child_links(context, _NAMED_PARENT_ROLES | {_GENERIC_PARENT_ROLE}):
        links.setdefault(child, {})[parent] = role
    return links


def _child_parent_map(context: FamilyMetadataContext) -> dict[str, set[str]]:
    """Map each child sample name to its parent sample names from the pedigree."""
    parents: dict[str, set[str]] = {}
    for child, parent, _role in _parent_child_links(context):
        parents.setdefault(child, set()).add(parent)
    return parents


def _parent_roles(context: FamilyMetadataContext) -> dict[str, str]:
    """Map each parent sample name to "mother" or "father" from the pedigree."""
    return {parent: role for _child, parent, role in _parent_child_links(context)}


def _family_pedigree(context: FamilyMetadataContext) -> FamilyPedigree:
    """The pedigree the compound-het phase (compound_het_phase) and an SV's inheritance
    (structural_variant_inheritance) are traced through.

    The same parent links as the de novo check, so all read one pedigree, with the people the
    search reads (``FamilyMetadataContext.people``), through whom an SV's inheritance is read.
    """
    sample_sex = _sample_sex_map(context.sample_rows)
    return FamilyPedigree(
        parents_of={child: frozenset(parents) for child, parents in _child_parent_map(context).items()},
        parent_roles=_parent_roles(context),
        males=frozenset(sample for sample, value in sample_sex.items() if _is_male_sex(value)),
        assembly_name=context.assembly_name,
        people=context.people,
    )


def _call_carriage(call: SmallVariantCall | None) -> Carriage:
    """A sample's carriage of a small variant, for tracing a pair through the parents."""
    if call is None:
        return UNKNOWN_CARRIAGE
    return small_variant_carriage(call.gt, call.dp)


def _person_is_confident_hom_ref(call_map: dict[str, SmallVariantCall], samples: Sequence[str]) -> bool:
    """A person is confidently reference when none of their samples carries an ALT allele
    and at least one sample has a confident hom-ref call."""
    if any(_call_has_alt(call_map.get(sample)) for sample in samples):
        return False
    return any(_call_is_confident_hom_ref(call_map.get(sample)) for sample in samples)


def _person_has_alt(call_map: dict[str, SmallVariantCall], samples: Sequence[str]) -> bool:
    return any(_call_has_alt(call_map.get(sample)) for sample in samples)


def _parent_roles_by_person(
    child_person: Sequence[str],
    parent_links: Mapping[str, Mapping[str, str]],
    people: FamilyPeople,
) -> dict[tuple[str, ...], frozenset[str]]:
    """The child person's biological parents, each a person (``people.samples_of``), with the
    roles the links to any of the child's samples give them."""
    roles: dict[tuple[str, ...], set[str]] = {}
    for sample in child_person:
        for parent, role in parent_links.get(sample, {}).items():
            roles.setdefault(people.samples_of(parent), set()).add(role)
    return {parent: frozenset(held) for parent, held in roles.items()}


def _hemizygous_inheritance_ruled_out(
    call_map: dict[str, SmallVariantCall],
    *,
    parents: Mapping[tuple[str, ...], frozenset[str]],
    chromosome: SexChromosome,
) -> bool:
    """For a son at a position where he is hemizygous: can no parent have passed it on?

    His X comes from his mother and his Y from his father, so that parent, the one person the
    pedigree links to him in that role, must be confidently reference across their samples.
    Without exactly one such parent the transmitting parent is not known and de novo cannot be
    assessed. Every other biological parent, the one named in the other role or linked as a
    generic parent, does not pass that chromosome to a son and need not be genotyped, but must
    not carry the ALT in any sample: an ALT there points to an artifact shared by the males, or
    a sample problem, not to a de novo event (the laboratory's decision of 2026-09-29).
    """
    wanted = "mother" if chromosome == "X" else "father"
    transmitting = [parent for parent, roles in parents.items() if wanted in roles]
    if len(transmitting) != 1:
        return False
    (transmitter,) = transmitting
    return _person_is_confident_hom_ref(call_map, transmitter) and not any(
        _person_has_alt(call_map, parent) for parent in parents if parent != transmitter
    )


def _record_matches_de_novo(
    record: SmallVariantRecord,
    *,
    people: FamilyPeople,
    parent_links: Mapping[str, Mapping[str, str]],
    sample_sex: Mapping[str, str],
    assembly_name: str | None,
) -> bool:
    """True de novo: carried by an affected person, and by no biological parent who could have
    passed it on. People, not samples, are read: a person carries the variant when one of their
    samples does, and the parents are those linked to any of the child's samples
    (``_de_novo_parent_links``, the role each link gives).

    On an autosome, in a PAR and in a daughter the child's call must be heterozygous in one of
    their samples, and the two parents named father and mother both confidently reference
    (``_person_is_confident_hom_ref``); otherwise inheritance cannot be excluded and this returns
    False (the variant may still match the dominant pattern). A homozygous-alt child with
    reference parents is biologically implausible there (it would take two independent events)
    and almost always a repetitive-region artifact, so it is left to the homozygous-recessive
    pattern. A generic parent's ALT call rules de novo out there too.

    A son is hemizygous on chrX and chrY outside the PARs, so there his call is an ALT call
    of either ploidy: haploid ``1``, ``1/1``, or ``0/1`` (e.g. mosaic). Whether a parent
    could have passed it on is then decided by :func:`_hemizygous_inheritance_ruled_out`.
    """
    call_map = _small_call_map(record)
    hemizygous_on = hemizygous_chromosome(assembly_name, record.chr, record.start)
    for child in people.affected:
        parents = _parent_roles_by_person(child, parent_links, people)
        if hemizygous_on is not None and any(_is_male_sex(sample_sex.get(sample, "")) for sample in child):
            if _person_has_alt(call_map, child) and _hemizygous_inheritance_ruled_out(
                call_map, parents=parents, chromosome=hemizygous_on
            ):
                return True
            continue
        named = [parent for parent, roles in parents.items() if roles & _NAMED_PARENT_ROLES]
        if len(named) < 2 or not any(_call_is_het(call_map.get(sample)) for sample in child):
            continue
        if all(_person_is_confident_hom_ref(call_map, parent) for parent in named) and not any(
            _person_has_alt(call_map, parent) for parent in parents
        ):
            return True
    return False


def _sample_sex_map(sample_rows: Sequence[dict[str, Any]]) -> dict[str, str]:
    return {
        str(row.get("sample_id") or "").strip(): str(row.get("sex") or "").strip().lower()
        for row in sample_rows
        if str(row.get("sample_id") or "").strip()
    }


def _is_male_sex(value: str) -> bool:
    return value in {"m", "male", "1"}


def _pair_phase_for_sample(
    left_call: SmallVariantCall | None,
    right_call: SmallVariantCall | None,
) -> str | None:
    """``cis``/``trans`` when read-backed phasing resolves the pair, else None.

    Both calls must sit in the same phase set (the caller's PS tag) for their haplotype
    indices to be comparable at all — indices from different phase blocks say nothing
    about each other. Each call is read by ``compound_het_phase.phased_alt_haplotype``,
    as the SNV + SV second hit reads its calls.
    """
    if left_call is None or right_call is None:
        return None
    if left_call.ps is None or right_call.ps is None or left_call.ps != right_call.ps:
        return None
    left_haplotype = phased_alt_haplotype(left_call.gt)
    right_haplotype = phased_alt_haplotype(right_call.gt)
    if left_haplotype is None or right_haplotype is None:
        return None
    return COMPOUND_HET_PHASE_CIS if left_haplotype == right_haplotype else COMPOUND_HET_PHASE_TRANS


def _compound_het_pair_verdict(
    left: SmallVariantRecord,
    right: SmallVariantRecord,
    *,
    people: FamilyPeople,
    pedigree: FamilyPedigree | None = None,
) -> tuple[str, str | None] | None:
    """The pair's ``(phase, evidence)``, or None when it is not a compound-het candidate.

    Genotype rules first, read per person (``FamilyPeople``): every affected person het for
    both in one of their samples, and no unaffected sample carrying both. Then read-backed
    phasing, in the affected samples het for both: a pair the reads place on the same
    haplotype in any of them is in cis, so that person carries one intact copy of the gene
    and the pair cannot be the recessive explanation; opposite haplotypes are trans. Where
    the reads say nothing, the parents (``pedigree``) of the affected people's samples are
    traced by the rule the SNV + SV second hit also uses (compound_het_phase): both hits
    traced to one parent is cis and drops the pair, one hit to each parent is trans.
    """
    if left.variant_id == right.variant_id or not people.affected:
        return None

    left_calls = _small_call_map(left)
    right_calls = _small_call_map(right)

    het_for_both = {
        sample
        for sample in people.affected_samples
        if _call_is_het(left_calls.get(sample)) and _call_is_het(right_calls.get(sample))
    }
    if not all(het_for_both.intersection(person) for person in people.affected):
        return None

    if any(
        any(_call_has_alt(left_calls.get(sample)) for sample in person)
        and any(_call_has_alt(right_calls.get(sample)) for sample in person)
        for person in people.unaffected
    ):
        return None

    resolved = {
        phase
        for sample in het_for_both
        if (phase := _pair_phase_for_sample(left_calls.get(sample), right_calls.get(sample)))
    }
    if COMPOUND_HET_PHASE_CIS in resolved:
        return None
    if COMPOUND_HET_PHASE_TRANS in resolved:
        return COMPOUND_HET_PHASE_TRANS, PHASE_EVIDENCE_READ

    by_family = segregation_phase(
        affected=people.affected_samples,
        unaffected=people.unaffected_samples,
        first=lambda sample: _call_carriage(left_calls.get(sample)),
        second=lambda sample: _call_carriage(right_calls.get(sample)),
        pedigree=pedigree,
        loci=[(left.chr, left.start), (right.chr, right.start)],
    )
    if by_family == COMPOUND_HET_PHASE_CIS:
        return None
    if by_family == COMPOUND_HET_PHASE_TRANS:
        return COMPOUND_HET_PHASE_TRANS, PHASE_EVIDENCE_SEGREGATION
    # Neither the reads nor the parents place the two alts: the genotypes are consistent
    # with compound het, but nothing shows they sit on different haplotypes.
    return COMPOUND_HET_PHASE_UNKNOWN, None


def _compound_het_pairs(
    records: Sequence[SmallVariantRecord],
    *,
    people: FamilyPeople,
    pedigree: FamilyPedigree | None = None,
) -> list[SmallVariantCompoundHetPair]:
    if not people.affected:
        return []

    grouped: dict[tuple[str, str], list[SmallVariantRecord]] = {}
    for record in records:
        gene_keys = _compound_het_gene_keys(record)
        if not gene_keys:
            continue
        for gene_key in gene_keys:
            grouped.setdefault(gene_key, []).append(record)

    pair_map: dict[tuple[str, str], SmallVariantCompoundHetPair] = {}
    for group_records in grouped.values():
        if len(group_records) < 2:
            continue
        for index, left in enumerate(group_records[:-1]):
            for right in group_records[index + 1 :]:
                first_id, second_id = sorted((left.variant_id, right.variant_id))
                pair_ids = (first_id, second_id)
                if pair_ids in pair_map:
                    continue
                verdict = _compound_het_pair_verdict(left, right, people=people, pedigree=pedigree)
                if verdict is None:
                    continue
                phase, phase_evidence = verdict
                ordered_left, ordered_right = sorted((left, right), key=_small_record_sort_key)
                gene, gene_id = _resolve_compound_het_pair_gene_labels(ordered_left, ordered_right)
                pair_map[pair_ids] = SmallVariantCompoundHetPair(
                    pair_key="::".join(pair_ids),
                    gene=gene,
                    gene_id=gene_id,
                    left=ordered_left,
                    right=ordered_right,
                    phase=phase,
                    phase_evidence=phase_evidence,
                )

    return sorted(
        pair_map.values(),
        key=lambda pair: (
            *_small_record_sort_key(pair.left),
            *_small_record_sort_key(pair.right),
        ),
    )


def _record_carriage(record: SmallVariantRecord) -> Callable[[str], Carriage]:
    """Each sample's carriage of ``record``, for tracing it through the parents."""
    calls = _small_call_map(record)
    return lambda sample: _call_carriage(calls.get(sample))


def _compound_het_genes(
    pairs: Sequence[SmallVariantCompoundHetPair],
    *,
    affected_samples: Sequence[str],
    pedigree: FamilyPedigree | None = None,
) -> list[SmallVariantCompoundHetGene]:
    """The compound-het pairs by gene, in the order of their first pair: each gene with every
    variant of its pairs and the parent each traces to (``hit_origin``). A gene of two
    variants from the father and three from the mother is one result with its five variants
    and its six pairs, not six results. A pair is formed under a gene id or a symbol its two
    variants share (``_compound_het_gene_keys``), so pairs that share either are one gene."""
    joined: dict[tuple[str, str], tuple[str, str]] = {}
    pair_keys: list[list[tuple[str, str]]] = []
    for pair in pairs:
        keys = [*_compound_het_gene_keys(pair.left), *_compound_het_gene_keys(pair.right)]
        _join_gene_keys(joined, keys)
        pair_keys.append(keys)
    by_gene: dict[tuple[str, str], list[SmallVariantCompoundHetPair]] = {}
    first_key: dict[tuple[str, str], tuple[str, str]] = {}
    for pair, keys in zip(pairs, pair_keys, strict=True):
        root = _gene_root(joined, keys[0])
        by_gene.setdefault(root, []).append(pair)
        first_key.setdefault(root, keys[0])

    genes: list[SmallVariantCompoundHetGene] = []
    for root, gene_pairs in by_gene.items():
        records = sorted(
            {record.variant_id: record for pair in gene_pairs for record in (pair.left, pair.right)}.values(),
            key=_small_record_sort_key,
        )
        inherited_from: dict[str, str] = {}
        for record in records:
            origin = hit_origin(
                affected=affected_samples,
                carriage=_record_carriage(record),
                pedigree=pedigree,
                locus=(record.chr, record.start),
            )
            if origin is not None:
                inherited_from[record.variant_id] = origin
        kind, value = first_key[root]
        genes.append(
            SmallVariantCompoundHetGene(
                group_key=f"compound-het-gene:{kind}:{value}",
                gene=next((pair.gene for pair in gene_pairs if pair.gene), None),
                gene_id=next((pair.gene_id for pair in gene_pairs if pair.gene_id), None),
                records=tuple(records),
                pairs=tuple(gene_pairs),
                inherited_from=inherited_from,
            )
        )
    return genes


def _normalize_small_variant_inheritance(value: str | None) -> str | None:
    normalized = _casefold(value).replace("-", "_").replace(" ", "_").replace("/", "_")
    if not normalized:
        return None
    normalized = _SMALL_INHERITANCE_ALIASES.get(normalized, normalized)
    if normalized not in _SUPPORTED_SMALL_INHERITANCE:
        raise HTTPException(status_code=400, detail="Unsupported small-variant inheritance filter")
    return normalized


def _carrier_partners(
    sample_rows: Sequence[dict[str, Any]],
    relationship_rows: Sequence[dict[str, Any]] | None = None,
    *,
    left_out: Collection[str] = frozenset(),
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """The couple of a carrier screen, each partner as the samples of that person the reading
    reads. The couple is the two people a couple relationship names; else the mother and the
    father; else the family's two people. Read per person (the family's same-individual links,
    ``same_individual.persons``): two samples of one person are never a couple, a family of one
    person sampled twice has none, and a partner sampled twice is read on each of their samples
    the reading reads, a call of either counting. A sample only another analysis's package lists
    (``AnalysisScope.left_out_members``, ``left_out``) is not read: the analysis's callset holds
    no call of it. None without a couple, or when a partner has no sample the reading reads."""
    sample_names = [
        str(row.get("sample_id") or "").strip()
        for row in sample_rows
        if str(row.get("sample_id") or "").strip()
    ]
    pairs = same_individual_pairs(relationship_rows or [])
    person = person_of(pairs)

    def two_people(left: str, right: str) -> bool:
        return bool(left and right) and person.get(left, left) != person.get(right, right)

    def couple() -> tuple[str, str] | None:
        for relationship in relationship_rows or []:
            if relationship.get("relationship_type") != "couple":
                continue
            left = str(relationship.get("sample_id_a") or "").strip()
            right = str(relationship.get("sample_id_b") or "").strip()
            if two_people(left, right) and left in sample_names and right in sample_names:
                return left, right
        mother, father = (
            next((str(row.get("sample_id") or "").strip() for row in sample_rows if row.get("role") == role), "")
            for role in ("mother", "father")
        )
        if two_people(mother, father):
            return mother, father
        people = persons(sample_names, pairs)
        if len(people) == 2:
            return people[0][0], people[1][0]
        return None

    found = couple()
    if found is None:
        return None
    partners = tuple(
        tuple(
            sample
            for sample in sample_names
            if person.get(sample, sample) == person.get(partner, partner) and sample not in left_out
        )
        for partner in found
    )
    if not all(partners):
        return None
    return partners[0], partners[1]


# chrM under the names a stored row may carry, for the carrier screen's SQL prefilter.
_MITOCHONDRIAL_CHROMOSOMES = ("M", "MT", "chrM", "chrMT")


class _CarrierCandidate(NamedTuple):
    """A variant at least one partner carries, as the couple rule reads it."""

    record: SmallVariantRecord
    gene: str | None
    gene_id: str | None
    # The gene id and the symbol the rule matches the variant's gene by.
    keys: tuple[tuple[str, str], ...]
    # The partners (0, 1) with a call with the allele.
    carriers: frozenset[int]
    # On chrX outside the pseudo-autosomal regions.
    x_linked: bool


def _carrier_screening_genes(
    records: Sequence[SmallVariantRecord],
    sample_rows: Sequence[dict[str, Any]],
    relationship_rows: Sequence[dict[str, Any]] | None = None,
    *,
    assembly_name: str | None = None,
    left_out: Collection[str] = frozenset(),
) -> list[SmallVariantCarrierGene]:
    """The couple's at-risk findings (REQ-CARR-002), by gene: each gene with the variants the
    rule keeps in it, in the order given, and the genes in the order of their first variant.
    A partner is read on each of their samples the reading reads (``_carrier_partners``,
    ``left_out`` the samples it does not): a partner sampled twice carries what either
    sample carries.

    A gene in which both partners carry a variant: every variant either of them carries
    in it (a recessive condition needs a variant from each). On chrX outside the
    pseudo-autosomal regions, also every variant either partner carries on their own,
    whatever the other partner carries: a woman's carrier status alone puts a son at risk
    of an X-linked condition, and a man passes his one X to every daughter. Neither rule
    reads a partner's recorded sex. On an assembly whose pseudo-autosomal regions are not
    known (``hemizygous_chromosome``) only the both-partners rule applies; a chrY variant
    follows it too, so it is never a finding on its own. A variant without a gene is
    never a finding, and neither is a mitochondrial one: mtDNA passes from the mother
    alone, so two partners carrying a variant in one chrM gene says nothing of a child's
    risk (the mtDNA analysis reads the female partner's chrM calls).

    A gene is matched by its gene id and by its symbol, each on its own: a renamed gene
    whose annotations carry the old and the new symbol under one id is one gene. The
    variants kept that share either are listed as one gene.
    """
    partners = _carrier_partners(sample_rows, relationship_rows, left_out=left_out)
    if partners is None:
        return []
    candidates: list[_CarrierCandidate] = []
    carrier_sets: dict[tuple[str, str], set[int]] = {}
    for record in records:
        if is_mitochondrial_chromosome(record.chr):
            continue
        keys = _gene_match_keys(record)
        if not keys:
            continue
        gene, gene_id = _primary_gene_keys(record)
        call_map = {call.sample: call.gt for call in record.calls}
        carriers = frozenset(
            index
            for index, samples in enumerate(partners)
            if any(genotype_has_alt(call_map.get(sample, "./.")) for sample in samples)
        )
        if not carriers:
            continue
        candidates.append(
            _CarrierCandidate(
                record=record,
                gene=gene,
                gene_id=gene_id,
                keys=keys,
                carriers=carriers,
                x_linked=hemizygous_chromosome(assembly_name, record.chr, record.start) == "X",
            )
        )
        for key in keys:
            carrier_sets.setdefault(key, set()).update(carriers)
    both_partners_keys = {key for key, carriers in carrier_sets.items() if len(carriers) == len(partners)}
    kept = [
        candidate
        for candidate in candidates
        if candidate.x_linked or any(key in both_partners_keys for key in candidate.keys)
    ]

    # The kept variants that share a gene id or a symbol, joined into one gene.
    genes: dict[tuple[str, str], list[_CarrierCandidate]] = {}
    for candidate, joined_gene in zip(kept, _joined_genes([candidate.keys for candidate in kept]), strict=True):
        genes.setdefault(joined_gene, []).append(candidate)
    return [_carrier_gene(members, partners) for members in genes.values()]


def _carrier_gene(
    members: Sequence[_CarrierCandidate],
    partners: tuple[tuple[str, ...], tuple[str, ...]],
) -> SmallVariantCarrierGene:
    """One gene of a carrier screen, named by its first variant's gene id or symbol: no
    other gene of the screen shares either (``_carrier_screening_genes``)."""
    kind, value = members[0].keys[0]
    carried = tuple(
        frozenset(member.record.variant_id for member in members if index in member.carriers)
        for index in range(len(partners))
    )
    return SmallVariantCarrierGene(
        group_key=f"carrier-gene:{kind}:{value}",
        gene=next((member.gene for member in members if member.gene), None),
        gene_id=next((member.gene_id for member in members if member.gene_id), None),
        records=tuple(member.record for member in members),
        partners=partners,
        carried=(carried[0], carried[1]),
        both_partners=all(carried),
        x_linked=any(member.x_linked for member in members),
    )


def _filter_expanded_carrier_screening(
    records: Sequence[SmallVariantRecord],
    sample_rows: Sequence[dict[str, Any]],
    relationship_rows: Sequence[dict[str, Any]] | None = None,
    *,
    assembly_name: str | None = None,
    left_out: Collection[str] = frozenset(),
) -> list[SmallVariantRecord]:
    """The couple's at-risk findings (REQ-CARR-002), in the order given: the variants of
    the genes ``_carrier_screening_genes`` finds."""
    kept = {
        record.variant_id
        for gene in _carrier_screening_genes(
            records, sample_rows, relationship_rows, assembly_name=assembly_name, left_out=left_out
        )
        for record in gene.records
    }
    return [record for record in records if record.variant_id in kept]
