"""De novo detection in small-variant segregation (``_record_matches_de_novo`` and its kin).

A child's call is de novo when both parents the pedigree links to the child are confidently
reference (``_call_is_confident_hom_ref``: called, and covered when the caller gives a depth): a
parent carrying the ALT, a parent without a genotype and a parent missing from the trio each rule
it out, and a homozygous child of two reference parents is read as a likely artefact, not de novo.

A son's hemizygous de novo call on chrX or chrY is a de novo candidate. Outside the
pseudo-autosomal regions a male carries one X and one Y, so a de novo variant there is written as a
haploid ``1`` or as ``1/1``, never as ``0/1``: a pattern that required a heterozygous child would
never admit it. A son's X comes from his mother and his Y from his father, so only that
parent has to be confidently reference.
"""


from __future__ import annotations

import types

import pytest

from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE
from backend.app.services.clickhouse_variant_queries import (
    _inheritance_result_items,
    _segregation_modes_by_variant,
)
from backend.app.services.small_variant_gene_keys import _call_is_confident_hom_ref
from backend.app.services.small_variant_inheritance_conditions import _small_native_inheritance_clauses
from backend.app.services.small_variant_inheritance_pairs import _de_novo_parent_links, _record_matches_de_novo
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.variant_prioritization import (
    MODE_DE_NOVO,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
    MODE_X_LINKED,
)
from backend.tests._segregation_flags import flag, members_of, one_sample_people

X_NON_PAR = 31_500_000
X_PAR1 = 1_000_000
Y_NON_PAR = 2_787_000

TRIO = {"SON": {"MOTHER": "mother", "FATHER": "father"}}
SEXES = {"SON": "male", "DAUGHTER": "female", "MOTHER": "female", "FATHER": "male"}


def _call(sample: str, gt: str, dp: int | None = 30) -> SmallVariantCall:
    return SmallVariantCall(sample=sample, gt=gt, gq=99, dp=dp, af=[], ad=[], ps=None)


def _record(chrom: str, pos: int, *calls: SmallVariantCall) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=1,
        variant_id=f"{chrom}-{pos}",
        chr=chrom,
        start=pos,
        end=pos,
        ref="A",
        alt="G",
        source=None,
        rsid=None,
        filters=[],
        gene_symbols=["GENE1"],
        annotations=[],
        calls=list(calls),
    )


# ---- A trio's de novo call ----------------------------------------------------------------------

_TRIO_CONTEXT = types.SimpleNamespace(
    relationship_rows=[
        {"relationship_type": "parent_child", "sample_id_a": "FA", "role_a": "father",
         "sample_id_b": "CH", "role_b": "child"},
        {"relationship_type": "parent_child", "sample_id_a": "MO", "role_a": "mother",
         "sample_id_b": "CH", "role_b": "child"},
        {"relationship_type": "couple", "sample_id_a": "FA", "role_a": "partner",
         "sample_id_b": "MO", "role_b": "partner"},
    ]
)


def _trio_de_novo(record: SmallVariantRecord, parents: dict[str, str] | None = None) -> bool:
    links = {"CH": {"FA": "father", "MO": "mother"} if parents is None else parents}
    return _record_matches_de_novo(
        record,
        people=one_sample_people(["CH"], links["CH"]),
        parent_links=links,
        sample_sex={},
        assembly_name=None,
    )


def test_de_novo_parent_links_extract_both_parents_with_their_roles() -> None:
    assert _de_novo_parent_links(_TRIO_CONTEXT) == {"CH": {"FA": "father", "MO": "mother"}}


def test_de_novo_when_child_het_and_both_parents_hom_ref() -> None:
    record = _record("1", 100, _call("CH", "0/1"), _call("FA", "0/0"), _call("MO", "0/0"))
    assert _trio_de_novo(record)


def test_not_de_novo_when_a_parent_carries_the_alt() -> None:
    record = _record("1", 100, _call("CH", "0/1"), _call("FA", "0/1"), _call("MO", "0/0"))
    assert not _trio_de_novo(record)


def test_not_de_novo_when_a_parent_is_missing_genotype() -> None:
    # Cannot exclude inheritance from an uncalled parent.
    record = _record("1", 100, _call("CH", "0/1"), _call("FA", "./."), _call("MO", "0/0"))
    assert not _trio_de_novo(record)


def test_not_de_novo_without_full_trio() -> None:
    record = _record("1", 100, _call("CH", "0/1"), _call("MO", "0/0"))
    assert not _trio_de_novo(record, {"MO": "mother"})


def test_hom_alt_child_with_ref_parents_is_not_de_novo() -> None:
    # Biologically implausible -> treated as a (likely-artifact) recessive call, not de novo.
    record = _record("1", 100, _call("CH", "1/1"), _call("FA", "0/0"), _call("MO", "0/0"))
    assert not _trio_de_novo(record)


def test_low_coverage_reference_parent_is_not_confident() -> None:
    assert _call_is_confident_hom_ref(_call("FA", "0/0", dp=30))
    assert not _call_is_confident_hom_ref(_call("FA", "0/0", dp=3))
    assert not _call_is_confident_hom_ref(_call("FA", "./.", dp=30))
    # Depth unknown is accepted (some callers omit DP).
    assert _call_is_confident_hom_ref(_call("FA", "0/0", dp=None))


# ---- A son's hemizygous call on chrX or chrY ----------------------------------------------------


def _is_de_novo(
    record: SmallVariantRecord,
    *,
    child: str = "SON",
    parents: dict[str, dict[str, str]] = TRIO,
    assembly: str = "GRCh38",
) -> bool:
    return _record_matches_de_novo(
        record,
        people=one_sample_people([child], [parent for links in parents.values() for parent in links]),
        parent_links=parents,
        sample_sex=SEXES,
        assembly_name=assembly,
    )


@pytest.mark.parametrize("son_gt", ["1", "1/1", "0/1"])
def test_a_sons_call_on_x_with_a_reference_mother_is_de_novo(son_gt: str) -> None:
    record = _record("chrX", X_NON_PAR, _call("SON", son_gt), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    assert _is_de_novo(record)


def test_the_father_need_not_be_genotyped_for_a_sons_x() -> None:
    # He does not pass an X to a son: a no-call or a low-coverage call is not needed.
    no_call = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "."))
    low_depth = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0", dp=3))
    absent = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"))
    assert _is_de_novo(no_call)
    assert _is_de_novo(low_depth)
    assert _is_de_novo(absent)
    # A mother-son duo is enough for the X.
    assert _is_de_novo(absent, parents={"SON": {"MOTHER": "mother"}})


def test_a_father_carrying_the_alt_rules_out_a_sons_x_de_novo() -> None:
    # He cannot have passed it on, but an ALT in both males points to an artifact.
    record = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "1"))
    assert not _is_de_novo(record)


@pytest.mark.parametrize(
    "mother",
    [_call("MOTHER", "0/1"), _call("MOTHER", "0/0", dp=3), _call("MOTHER", "./.")],
    ids=["carrier", "low-depth", "no-call"],
)
def test_the_mother_must_be_confidently_reference_for_a_sons_x(mother: SmallVariantCall) -> None:
    record = _record("chrX", X_NON_PAR, _call("SON", "1"), mother, _call("FATHER", "0"))
    assert not _is_de_novo(record)


def test_a_sons_y_needs_a_reference_father_and_not_the_mother() -> None:
    record = _record("chrY", Y_NON_PAR, _call("SON", "1"), _call("FATHER", "0"), _call("MOTHER", "."))
    assert _is_de_novo(record)
    father_missing = _record("chrY", Y_NON_PAR, _call("SON", "1"), _call("FATHER", "."))
    assert not _is_de_novo(father_missing)
    father_carrier = _record("chrY", Y_NON_PAR, _call("SON", "1"), _call("FATHER", "1"))
    assert not _is_de_novo(father_carrier)


def test_the_diploid_rules_hold_in_a_par_in_a_daughter_and_off_scope() -> None:
    # In PAR1 a son is diploid: a 1/1 call is not a single de novo event.
    par = _record("chrX", X_PAR1, _call("SON", "1/1"), _call("MOTHER", "0/0"), _call("FATHER", "0/0"))
    assert not _is_de_novo(par)
    # A daughter has two X chromosomes: heterozygous, both parents reference.
    daughter_trio = {"DAUGHTER": {"MOTHER": "mother", "FATHER": "father"}}
    daughter_hom = _record("chrX", X_NON_PAR, _call("DAUGHTER", "1/1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    daughter_het = _record("chrX", X_NON_PAR, _call("DAUGHTER", "0/1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    assert not _is_de_novo(daughter_hom, child="DAUGHTER", parents=daughter_trio)
    assert _is_de_novo(daughter_het, child="DAUGHTER", parents=daughter_trio)
    # No listed PARs (another CHM13 release): read as diploid.
    off_scope = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    assert not _is_de_novo(off_scope, assembly="T2T-CHM13v1.0")


def test_t2t_reads_a_son_s_x_by_its_own_pars() -> None:
    # on T2T-CHM13v2.0 a son's one-allele call between the PARs is de novo where his
    # mother is reference; in its PAR1 (to 2,394,410) the diploid rules hold.
    hemizygous = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    assert _is_de_novo(hemizygous, assembly="T2T-CHM13v2.0")
    just_past_par1 = _record("chrX", 2_394_411, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    assert _is_de_novo(just_past_par1, assembly="T2T-CHM13v2.0")
    in_par1 = _record("chrX", 2_394_410, _call("SON", "1/1"), _call("MOTHER", "0/0"), _call("FATHER", "0/0"))
    assert not _is_de_novo(in_par1, assembly="T2T-CHM13v2.0")


def test_without_the_transmitting_parent_named_a_sons_x_is_not_assessed() -> None:
    # Two parents linked without a father or mother role: who passes him his X is not known,
    # so de novo is not assessed, even with both parents reference.
    both_ref = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    generic = {"SON": {"MOTHER": "parent", "FATHER": "parent"}}
    assert not _is_de_novo(both_ref, parents=generic)


def test_the_single_modes_keep_what_the_sqls_flags_say() -> None:
    # The modes a variant fits come from the SQL the inheritance filter applies (its
    # segregation flags): the hemizygous son's call reads as one copy there, on chrX outside
    # the PARs.
    record = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "0"))
    (flagged,) = flag([record], affected=[("SON",)], unaffected=[("MOTHER",), ("FATHER",)], sexes=SEXES)
    assert flagged.segregation is not None and flagged.segregation.de_novo_dominant
    items = _inheritance_result_items(
        inheritance="de_novo_dominant",
        records=[flagged],
        people=one_sample_people(["SON"], ["MOTHER", "FATHER"]),
    )
    assert [(kind, payload.variant_id) for kind, payload in items] == [("variant", record.variant_id)]
    # A record read without its flags is refused, never taken for one that fits no mode.
    with pytest.raises(RuntimeError, match="segregation flags"):
        _inheritance_result_items(
            inheritance="de_novo_dominant",
            records=[record],
            people=one_sample_people(["SON"], ["MOTHER", "FATHER"]),
        )


def test_incomplete_penetrance_keeps_a_variant_an_unaffected_parent_passed_on() -> None:
    # The son's variant from his unaffected mother: de novo / dominant leaves it out, dominant
    # with incomplete penetrance keeps it. A variant the son lacks fits neither.
    from_mother = _record("chr2", 2_000, _call("SON", "0/1"), _call("MOTHER", "0/1"), _call("FATHER", "0/0"))
    de_novo = _record("chr2", 3_000, _call("SON", "0/1"), _call("MOTHER", "0/0"), _call("FATHER", "0/0"))
    mother_only = _record("chr2", 4_000, _call("SON", "0/0"), _call("MOTHER", "0/1"), _call("FATHER", "0/0"))
    records = flag(
        [from_mother, de_novo, mother_only], affected=[("SON",)], unaffected=[("MOTHER",), ("FATHER",)], sexes=SEXES
    )

    def kept(inheritance: str) -> list[str]:
        items = _inheritance_result_items(
            inheritance=inheritance,
            records=records,
            people=one_sample_people(["SON"], ["MOTHER", "FATHER"]),
        )
        return [payload.variant_id for _kind, payload in items]

    assert kept("de_novo_dominant") == [de_novo.variant_id]
    assert kept("dominant_incomplete_penetrance") == [from_mother.variant_id, de_novo.variant_id]


def _sql_context(sex: str, assembly: str | None = "GRCh38") -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=[],
        affected_sample_names=["PROBAND"],
        sample_rows=[
            {"sample_id": "PROBAND", "clinical_status": "affected", "sex": sex},
            {"sample_id": "MOTHER", "clinical_status": "unaffected", "sex": "female"},
        ],
        relationship_rows=[],
        sample_name_to_uuid={"PROBAND": "u-proband", "MOTHER": "u-mother"},
        sample_uuid_to_name={"u-proband": "PROBAND", "u-mother": "MOTHER"},
        scope=WHOLE_FAMILY_SCOPE,
        assembly_id=None,
        assembly_name=assembly,
    )


def test_the_sql_admits_a_hemizygous_alt_call_for_an_affected_male_outside_the_pars() -> None:
    filters = SmallVariantQueryFilters(page=1, page_size=50, inheritance="de_novo_dominant")
    clauses, params = _small_native_inheritance_clauses(_sql_context("male"), filters)

    proband_clause = clauses[0]
    assert "inheritance_affected_het_0_gts" in proband_clause
    assert "inheritance_affected_hemizygous_0_gts" in proband_clause
    assert "e.pos BETWEEN %(inheritance_hemizygous_x_par1_start)s" in proband_clause
    # The haploid "1" and the diploid "1/1" are both in the hemizygous vocabulary.
    assert {"1", "1/1"} <= set(params["inheritance_affected_hemizygous_0_gts"])
    assert params["inheritance_hemizygous_x_chromosomes"] == ("X", "23")
    assert params["inheritance_hemizygous_y_chromosomes"] == ("Y", "24")
    assert (params["inheritance_hemizygous_x_par1_start"], params["inheritance_hemizygous_x_par1_end"]) == (10_001, 2_781_479)
    assert (params["inheritance_hemizygous_y_par2_start"], params["inheritance_hemizygous_y_par2_end"]) == (56_887_903, 57_217_415)
    # The unaffected mother must still carry no ALT at all.
    assert clauses[1].startswith("NOT ")


def test_the_sql_binds_t2t_s_own_par_bounds() -> None:
    # an affected male on T2T-CHM13v2.0 is read by its PARs, bound as parameters.
    filters = SmallVariantQueryFilters(page=1, page_size=50, inheritance="de_novo_dominant")
    clauses, params = _small_native_inheritance_clauses(_sql_context("male", "T2T-CHM13v2.0"), filters)

    assert "inheritance_affected_hemizygous_0_gts" in clauses[0]
    assert (params["inheritance_hemizygous_x_par1_start"], params["inheritance_hemizygous_x_par1_end"]) == (1, 2_394_410)
    assert (params["inheritance_hemizygous_x_par2_start"], params["inheritance_hemizygous_x_par2_end"]) == (
        153_925_835,
        154_259_566,
    )
    assert (params["inheritance_hemizygous_y_par1_start"], params["inheritance_hemizygous_y_par1_end"]) == (1, 2_458_320)
    assert (params["inheritance_hemizygous_y_par2_start"], params["inheritance_hemizygous_y_par2_end"]) == (
        62_122_810,
        62_460_029,
    )


@pytest.mark.parametrize(("sex", "assembly"), [("female", "GRCh38"), ("male", "T2T-CHM13v1.0"), ("", "GRCh38")])
def test_the_sql_keeps_the_heterozygous_rule_otherwise(sex: str, assembly: str) -> None:
    filters = SmallVariantQueryFilters(page=1, page_size=50, inheritance="de_novo_dominant")
    clauses, params = _small_native_inheritance_clauses(_sql_context(sex, assembly), filters)

    assert "hemizygous" not in clauses[0]
    assert not any(key.startswith("inheritance_hemizygous") for key in params)
    assert not any(key.startswith("inheritance_affected_hemizygous") for key in params)


def test_the_segregation_modes_call_a_sons_hemizygous_x_variant_de_novo() -> None:
    context = FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": "SON", "role": "proband", "clinical_status": "affected", "sex": "male"},
            {"sample_id": "MOTHER", "role": "mother", "clinical_status": "unaffected", "sex": "female"},
            {"sample_id": "FATHER", "role": "father", "clinical_status": "unaffected", "sex": "male"},
        ],
        sample_uuid_to_name={},
        sample_name_to_uuid={"SON": "u-son", "MOTHER": "u-mother", "FATHER": "u-father"},
        affected_sample_names=["SON"],
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": "MOTHER", "role_a": "mother",
             "sample_id_b": "SON", "role_b": "child"},
            {"relationship_type": "parent_child", "sample_id_a": "FATHER", "role_a": "father",
             "sample_id_b": "SON", "role_b": "child"},
        ],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )
    de_novo = _record("chrX", X_NON_PAR, _call("SON", "1"), _call("MOTHER", "0/0"), _call("FATHER", "."))
    inherited = _record("chrX", X_NON_PAR + 1, _call("SON", "1"), _call("MOTHER", "0/1"), _call("FATHER", "0"))
    from_mother = _record("chr2", 2_000, _call("SON", "0/1"), _call("MOTHER", "0/1"), _call("FATHER", "0/0"))
    # As the ranking fetches them: with the modes the SQL finds each to fit.
    modes = _segregation_modes_by_variant(
        flag([de_novo, inherited, from_mother], **members_of(context)), context=context
    )

    assert MODE_DE_NOVO in modes[de_novo.variant_id]
    # His unaffected mother carries it: X-linked recessive, its own mode, and no other.
    assert modes[inherited.variant_id] == [MODE_X_LINKED]
    # An autosomal variant from her fits no mode but dominant with incomplete penetrance.
    assert modes[from_mother.variant_id] == [MODE_DOMINANT_INCOMPLETE_PENETRANCE]
