"""Monogenic NIPT: the outer bound of the locked diagnostic criteria (``nipt_diagnostic_filters``)
in SQL, the pre-filter of the rows the diagnostic candidates are read from.

The NIPT report's candidates are classified from at most ``NIPT_VARIANT_FETCH_LIMIT`` rows of
its scope, in genomic order. This condition leaves out, before that limit, rows the criteria can
never keep, so a large panel's candidates past the first rows are classified too. It may keep
rows the criteria then leave out (an extra row read is harmless); it never leaves out a row they
keep (a missed candidate is the harm). Each row is classified on its own (its observation reads
the family's every record's counterparts, its recurrence the assay's counts), so a row left out
changes no other row's class, and the recessive pairing reads only the qualifying alleles.

**Why it keeps every row the criteria keep.** Every view keeps an allele only when it has a
protein effect (``has_protein_effect``: E or C) and is rare (de novo, paternal and maternal:
``is_rare_dominant``; the recessive pairing: ``is_rare_recessive``, as the mother's allele and,
more strictly, as the father's, R or C), where

* E: an annotation's impact is one of ``effect_impacts`` or its SpliceAI delta score is at least
  ``min_spliceai``;
* R: the highest population frequency of every annotation is at most
  ``rare_max_af_recessive`` (``rare_max_af_dominant`` is lower), or the allele has none;
* C: the ClinVar override (``clinvar_override``).

A kept row so meets (E and R) or C, and this condition is (E' and R', on one transcript) or C':

| Criterion | SQL (``e``: the entries row; ``a``: one of its transcripts) | Why every kept row meets it |
| --- | --- | --- |
| E, impact | ``a.impact NOT IN ('', <the other impacts>)`` | The criteria read an annotation's ``impact`` upper-cased, the column stores it stripped and case-folded: a value whose upper case is HIGH or MODERATE is never stored as empty, LOW or MODIFIER. |
| E, SpliceAI | ``ifNull(a.spliceai_max, -1) >= toFloat32(min_spliceai)`` | The writer stores each delta score in [0, 1] and ``spliceai_max`` as their highest (``variant_annotation_parser``), the highest the criteria read; Float32 rounds a value at the minimum to at least the minimum's Float32. |
| R | ``ifNull(a.<f>, 0) <= toFloat32(ceiling)`` for ``gnomad_af``, ``gnomad_exomes_af``, ``gnomad_genomes_af``, ``gnomad_popmax_af``, ``topmed_af`` | The writer keeps an annotation's frequencies under ``population_frequencies`` alone, with ``gnomad_af`` beside it the same value, and none in ``extra``: each column then holds the value the criteria read under its key, ``gnomad_popmax_af`` gnomAD's popmax or, without one, VEP's MAX_AF (``clickhouse_variant_rows._popmax_column``), both read by the criteria. A missing value, one that is no finite number, or one past Float32 is NULL and passes. R holds every annotation's every value to the ceiling, so the transcript that has E has R'. The cohort-common rule, which only narrows R, is not read. |
| C | an allele of the row (``e.allele_keys``) whose classification in the analysis's ClinVar release holds ``pathogenic`` in any case | The override needs ClinVar to call the allele pathogenic (``clinvar_strictly_pathogenic``: the token ``pathogenic``, so the text holds it) in that release, under the key ``record_allele_keys`` stores. Its benign and conflict exclusions and its frequency ceiling, which only narrow C, are not read. Without a release no allele is pathogenic and C' is none. |

The cohort recurrence, the fetal window, the technical filter and the father's genotype narrow
the views further and are not read: the bound reads nothing the row's own annotation and ClinVar
do not hold.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .small_variant_annotation_filters import _small_annotation_row_membership_condition
from .clinvar_coga import ClinvarCogaRead
from .clinvar_release_store import clinvar_allele_where_condition
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .nipt_diagnostic_filters import IMPACT_RANK, NiptDiagnosticCriteria

# The frequency columns of a transcript, each holding the value the criteria read under its key.
_FREQUENCY_COLUMNS = ("gnomad_af", "gnomad_exomes_af", "gnomad_genomes_af", "gnomad_popmax_af", "topmed_af")


@dataclass(frozen=True, slots=True)
class DiagnosticBound:
    """The locked criteria a scope's rows are bounded by, and the ClinVar release the analysis
    reads them against (``NiptAnalysisInputs.clinvar_coga``)."""

    criteria: NiptDiagnosticCriteria
    clinvar: ClinvarCogaRead


def impacts_without_effect(criteria: NiptDiagnosticCriteria) -> tuple[str, ...]:
    """The stored impacts (``_annotation_columns``: stripped, case-folded) of a transcript
    without an effect by impact: none, and each ranked impact the criteria do not read as one."""
    return ("", *(impact.casefold() for impact in IMPACT_RANK if impact not in criteria.effect_impacts))


def diagnostic_bound_condition(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    bound: DiagnosticBound,
    params: dict[str, Any],
) -> str:
    """The entries row (alias ``e``) may be a diagnostic candidate: a transcript of its own
    annotation with an impact or SpliceAI score the criteria read as an effect and every
    frequency at most the recessive ceiling, or an allele its ClinVar release classifies with
    the word pathogenic. A superset of the rows the criteria keep (this module's table)."""
    criteria = bound.criteria
    params["dx_bound_impacts_without_effect"] = impacts_without_effect(criteria)
    params["dx_bound_min_spliceai"] = criteria.min_spliceai
    params["dx_bound_max_af"] = max(criteria.rare_max_af_dominant, criteria.rare_max_af_recessive)
    frequencies = " AND ".join(
        f"ifNull(a.{column}, 0) <= toFloat32(%(dx_bound_max_af)s)" for column in _FREQUENCY_COLUMNS
    )
    transcript = (
        "(a.impact NOT IN %(dx_bound_impacts_without_effect)s"
        " OR ifNull(a.spliceai_max, -1) >= toFloat32(%(dx_bound_min_spliceai)s))"
        f" AND {frequencies}"
    )
    effect_and_rare = _small_annotation_row_membership_condition(context, filters, params=params, condition=transcript)
    release = bound.clinvar.release
    if release is None or not context.assembly_name:
        return effect_and_rare
    pathogenic = clinvar_allele_where_condition(
        context.assembly_name,
        release,
        "positionCaseInsensitive(classification, 'pathogenic') > 0",
        params=params,
        prefix="dx_bound_clinvar",
    )
    return f"({effect_and_rare} OR {pathogenic})"
