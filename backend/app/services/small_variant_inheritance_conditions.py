"""The SQL conditions of the small-variant inheritance modes, over the family's people and genotypes."""

from __future__ import annotations

from typing import Any, Final, Iterable, Mapping, Sequence
from .clickhouse_variant_ids import _xpos
from .family_metadata_context import FamilyMetadataContext
from .family_people import FamilyPeople, Person
from .genotypes import ALT_CLASSES, HET, HOM_ALT, GenotypeClass, clickhouse_genotype_condition
from .sex_chromosomes import XY_CHROMOSOME_NAMES, pseudoautosomal_regions
from .family_variant_filters import SmallVariantQueryFilters
from .variant_query_common import (
    _ALL_COMPOUND_HET_GROUPED_INHERITANCE,
    _COMPOUND_HET_INHERITANCE,
    _DE_NOVO_DOMINANT_INHERITANCE,
    _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE,
    _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    _RECESSIVE_INHERITANCE,
    _XPOS_LAST_POSITION,
    _X_CHROMOSOME_NAMES,
    _X_LINKED_INHERITANCE,
    _clickhouse_chromosome_match_expr,
)
from .small_variant_inheritance_pairs import (
    _MITOCHONDRIAL_CHROMOSOMES,
    _carrier_partners,
    _is_male_sex,
    _sample_sex_map,
)


def _small_native_inheritance_supported(inheritance: str | None) -> bool:
    """Whether the SQL alone applies ``inheritance``: no mode, or a single-variant one."""
    return inheritance is None or inheritance in _SEGREGATION_FLAG_MODES


def _small_sample_gt_exists_condition(
    *,
    samples: Sequence[str],
    classes: Iterable[GenotypeClass],
    prefix: str,
    params: dict[str, Any],
) -> str:
    """SQL: one of ``samples`` (a person's, ``FamilyPeople``) has a call of one of ``classes`` on
    the entries row ``e``."""
    sample_param = f"{prefix}_samples"
    params[sample_param] = tuple(samples)
    gt_condition = clickhouse_genotype_condition(
        "gt", classes, param=f"{prefix}_gts", params=params
    )
    return (
        "arrayExists((sample_id, gt) -> "
        f"sample_id IN %({sample_param})s AND {gt_condition}, "
        "e.calls.sampleId, e.calls.gt)"
    )


def _small_people_gt_conditions(
    people: Sequence[Person],
    *,
    classes: Iterable[GenotypeClass],
    prefix: str,
    params: dict[str, Any],
) -> list[str]:
    """SQL, one condition per person of ``people``: one of the person's samples has a call of
    one of ``classes``."""
    return [
        _small_sample_gt_exists_condition(
            samples=person, classes=classes, prefix=f"{prefix}_{index}", params=params
        )
        for index, person in enumerate(people)
    ]


def _small_people_without_gts_conditions(
    people: Sequence[Person],
    *,
    classes: Iterable[GenotypeClass],
    prefix: str,
    params: dict[str, Any],
) -> list[str]:
    """SQL, one condition per person of ``people``: none of the person's samples has a call of
    one of ``classes``."""
    return [
        f"NOT {condition}"
        for condition in _small_people_gt_conditions(people, classes=classes, prefix=prefix, params=params)
    ]


def _is_male_person(person: Person, sample_sex: Mapping[str, str]) -> bool:
    """Whether one of ``person``'s samples is male: the samples of one person agree on their sex,
    a sample of unknown sex taking its person's."""
    return any(_is_male_sex(sample_sex.get(sample, "")) for sample in person)


def _small_hemizygous_position_condition(
    assembly_name: str | None,
    *,
    prefix: str,
    params: dict[str, Any],
) -> str | None:
    """SQL: the entry lies where a male is hemizygous (chrX or chrY outside the PARs).

    None when the assembly's PARs are not known: there a male is read as diploid. The PAR
    bounds are bound as parameters.
    """
    regions = pseudoautosomal_regions(assembly_name)
    if regions is None:
        return None
    chrom_expr = _clickhouse_chromosome_match_expr("e.chrom")
    branches: list[str] = []
    for chrom, names in XY_CHROMOSOME_NAMES.items():
        key = f"{prefix}_{chrom.lower()}"
        params[f"{key}_chromosomes"] = names
        outside: list[str] = []
        for index, (start, end) in enumerate(regions[chrom], start=1):
            params[f"{key}_par{index}_start"] = start
            params[f"{key}_par{index}_end"] = end
            outside.append(
                f"NOT (e.pos BETWEEN %({key}_par{index}_start)s AND %({key}_par{index}_end)s)"
            )
        branches.append(f"({chrom_expr} IN %({key}_chromosomes)s AND {' AND '.join(outside)})")
    return "(" + " OR ".join(branches) + ")"


_SEGREGATION_FLAG_MODES: Final[tuple[str, ...]] = (
    _DE_NOVO_DOMINANT_INHERITANCE,
    _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE,
    _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    _X_LINKED_INHERITANCE,
)


def _small_one_copy_in_every_affected_clauses(
    context: FamilyMetadataContext,
    *,
    affected: Sequence[Person],
    prefix: str,
    params: dict[str, Any],
) -> list[str]:
    """SQL: one copy in every affected person, as the dominant modes ask it: a heterozygous call
    in one of the person's samples or, for a male where he is hemizygous, a haploid ``1`` or
    ``1/1`` call."""
    clauses: list[str] = []
    sample_sex = _sample_sex_map(context.sample_rows)
    males = [_is_male_person(person, sample_sex) for person in affected]
    hemizygous_position: str | None = None
    if any(males):
        hemizygous_position = _small_hemizygous_position_condition(
            context.assembly_name, prefix=f"{prefix}_hemizygous", params=params
        )
    for index, (person, male) in enumerate(zip(affected, males, strict=True)):
        het_condition = _small_sample_gt_exists_condition(
            samples=person,
            classes=frozenset({HET}),
            prefix=f"{prefix}_affected_het_{index}",
            params=params,
        )
        if hemizygous_position is None or not male:
            clauses.append(het_condition)
            continue
        hemizygous_condition = _small_sample_gt_exists_condition(
            samples=person,
            classes=frozenset({HOM_ALT}),
            prefix=f"{prefix}_affected_hemizygous_{index}",
            params=params,
        )
        clauses.append(f"({het_condition} OR ({hemizygous_condition} AND {hemizygous_position}))")
    return clauses


def _small_inheritance_mode_clauses(
    context: FamilyMetadataContext,
    mode: str,
    *,
    people: FamilyPeople,
    prefix: str,
    params: dict[str, Any],
) -> list[str]:
    """The SQL of a single-variant inheritance mode on the entries row ``e``: the one
    definition of de novo / dominant, dominant with incomplete penetrance, homozygous recessive
    and X-linked, which the search's inheritance filter (``_small_native_inheritance_clauses``)
    and the segregation flags the ranking and the paired searches read
    (``_small_segregation_flag_columns``) both apply. ``people.affected`` is not empty. Every
    parameter is named from ``prefix``, so two modes can share one query.

    Each mode reads people (``FamilyPeople``): a person carries a call when one of their
    samples does.

    - de novo / dominant: one copy in every affected person (a heterozygous call or, for a
      male where he is hemizygous, a haploid ``1`` or ``1/1`` call), no ALT call in
      any unaffected person;
    - dominant with incomplete penetrance: one copy in every affected person, whatever an
      unaffected person carries;
    - homozygous recessive: off chromosome X, homozygous ALT in every affected person and in
      no unaffected one;
    - X-linked: on chromosome X, an ALT call in every affected person, none in an unaffected
      male, and no unaffected female homozygous.
    """
    clauses: list[str] = []
    x_chromosomes = f"{prefix}_x_chromosomes"
    if mode == _DE_NOVO_DOMINANT_INHERITANCE:
        clauses.extend(
            _small_one_copy_in_every_affected_clauses(
                context, affected=people.affected, prefix=prefix, params=params
            )
        )
        clauses.extend(
            _small_people_without_gts_conditions(
                people.unaffected, classes=ALT_CLASSES, prefix=f"{prefix}_unaffected_alt", params=params
            )
        )
    elif mode == _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE:
        clauses.extend(
            _small_one_copy_in_every_affected_clauses(
                context, affected=people.affected, prefix=prefix, params=params
            )
        )
    elif mode == _RECESSIVE_HOMOZYGOUS_INHERITANCE:
        params[x_chromosomes] = _X_CHROMOSOME_NAMES
        clauses.append(f"e.chrom NOT IN %({x_chromosomes})s")
        clauses.extend(
            _small_people_gt_conditions(
                people.affected, classes=frozenset({HOM_ALT}), prefix=f"{prefix}_affected_hom_alt", params=params
            )
        )
        clauses.extend(
            _small_people_without_gts_conditions(
                people.unaffected,
                classes=frozenset({HOM_ALT}),
                prefix=f"{prefix}_unaffected_hom_alt",
                params=params,
            )
        )
    elif mode == _X_LINKED_INHERITANCE:
        params[x_chromosomes] = _X_CHROMOSOME_NAMES
        clauses.append(f"e.chrom IN %({x_chromosomes})s")
        # The same rows by the sort key: every name of chromosome X ranks alike in xpos.
        params[f"{prefix}_x_xpos_start"] = _xpos("X", 0)
        params[f"{prefix}_x_xpos_end"] = _xpos("X", _XPOS_LAST_POSITION)
        clauses.append(f"e.xpos BETWEEN %({prefix}_x_xpos_start)s AND %({prefix}_x_xpos_end)s")
        clauses.extend(
            _small_people_gt_conditions(
                people.affected, classes=ALT_CLASSES, prefix=f"{prefix}_affected_alt", params=params
            )
        )
        sample_sex = _sample_sex_map(context.sample_rows)
        clauses.extend(
            _small_people_without_gts_conditions(
                [person for person in people.unaffected if _is_male_person(person, sample_sex)],
                classes=ALT_CLASSES,
                prefix=f"{prefix}_unaffected_male_alt",
                params=params,
            )
        )
        clauses.extend(
            _small_people_without_gts_conditions(
                [person for person in people.unaffected if not _is_male_person(person, sample_sex)],
                classes=frozenset({HOM_ALT}),
                prefix=f"{prefix}_unaffected_hom_alt",
                params=params,
            )
        )
    return clauses


def _small_segregation_flag_columns(context: FamilyMetadataContext) -> tuple[list[str], dict[str, Any]]:
    """The SELECT columns that say, per key, which single-variant inheritance modes the
    variant fits in this family (``segregation_<mode>``), and their parameters: the clauses
    of ``_small_inheritance_mode_clauses``, each mode with parameters of its own. A key is
    read as the WHERE admits it, by any of its rows (``max``). Without an affected member
    no variant fits a mode, as the inheritance filter keeps none."""
    params: dict[str, Any] = {}
    people = context.people
    columns: list[str] = []
    for mode in _SEGREGATION_FLAG_MODES:
        condition = "0"
        if people.affected:
            clauses = _small_inheritance_mode_clauses(
                context,
                mode,
                people=people,
                prefix=f"segregation_{mode}",
                params=params,
            )
            condition = " AND ".join(f"({clause})" for clause in clauses)
        columns.append(f"max({condition}) AS segregation_{mode}")
    return columns, params


def _small_native_inheritance_clauses(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
) -> tuple[list[str], dict[str, Any]]:
    inheritance = filters.inheritance
    if not inheritance and not filters.expanded_carrier_screening:
        return [], {}

    params: dict[str, Any] = {}
    clauses: list[str] = []

    if filters.expanded_carrier_screening:
        partners = _carrier_partners(
            context.sample_rows, context.relationship_rows, left_out=context.scope.left_out_members
        )
        if partners is None:
            return ["0"], params
        clauses.append(
            _small_sample_gt_exists_condition(
                samples=(*partners[0], *partners[1]),
                classes=ALT_CLASSES,
                prefix="carrier_screen_partner_alt",
                params=params,
            )
        )
        clauses.append("length(e.gene_symbols) > 0")
        # Mitochondrial variants are not part of the couple rule
        # (_filter_expanded_carrier_screening): they must not fill its candidate window.
        params["carrier_screen_mito_chromosomes"] = _MITOCHONDRIAL_CHROMOSOMES
        clauses.append("e.chrom NOT IN %(carrier_screen_mito_chromosomes)s")

    # The grouped view keeps what the search without a mode keeps, an affected member or not:
    # it only lists the compound-het pairs among those variants together.
    if not inheritance or inheritance == _ALL_COMPOUND_HET_GROUPED_INHERITANCE:
        return clauses, params

    people = context.people
    if not people.affected:
        return ["0"], params

    if inheritance in _SEGREGATION_FLAG_MODES:
        clauses.extend(
            _small_inheritance_mode_clauses(
                context, inheritance, people=people, prefix="inheritance", params=params
            )
        )
    elif inheritance in (_COMPOUND_HET_INHERITANCE, _RECESSIVE_INHERITANCE):
        # A pair of two small variants is heterozygous in every affected person
        # (``_compound_het_pairs``); a variant on the only copy a deletion leaves is called
        # homozygous (``small_variant_sv_pairs``).
        clauses.extend(
            _small_people_gt_conditions(
                people.affected, classes=ALT_CLASSES, prefix="inheritance_affected_alt", params=params
            )
        )

    return clauses, params
