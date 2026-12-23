"""An SV's inheritance is read from the calls the SV list shows, never from NeedlR's label.

NeedlR's ``Inheritance`` label often contradicts its own parental calls: an SV labelled de
novo that the father carries homozygously. CoGA reads each child's inheritance from its
mother's and father's calls (``structural_variant_inheritance``), and the list's value, its
inheritance filter and the ranking's segregation all follow it. It reads people, not samples:
a person sampled in several tissues carries an SV one of their samples carries, and lacks it
only when their samples' calls all do. A caller of one sample at a time (WisecondorX, Sniffles, a
manual file) shows only which parent carries the SV: a parent without a call shows nothing, so its
SVs are never de novo. All samples are synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from backend.app.services import family_package_common, family_package_manifest, family_package_variants
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.structural_variant_record_matching import _structural_record_matches
from backend.app.services.variant_record_builders import _structural_variant_out
from backend.app.services.clickhouse_variant_records import (
    RelativeSvCall,
    ParentSvDepth,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_people import family_people
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.segment_calls import SEGMENT_CALLERS
from backend.app.services.structural_variant_inheritance import (
    PARENT_CALL_SOURCES,
    parents_text,
    structural_inheritance_by_child,
    structural_inheritance_text,
    structural_parents,
    structural_segregation_modes,
)
from backend.app.services.structural_variant_upload import STRUCTURAL_VARIANT_SOURCE_LABELS
from backend.app.services.variant_prioritization import (
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
)

# PROBAND, a daughter, and SON, the children of MOTHER and FATHER.
_TRIO = FamilyPedigree(
    parents_of={"PROBAND": frozenset({"MOTHER", "FATHER"}), "SON": frozenset({"MOTHER", "FATHER"})},
    parent_roles={"MOTHER": "mother", "FATHER": "father"},
    males=frozenset({"FATHER", "SON"}),
    assembly_name="GRCh38",
)
# NeedlR's "not found" in a parent: no genotype, no read supporting the SV.
_NOT_FOUND = ("./.", 0)


def _call(sample: str, gt: str, reads: int | None) -> StructuralVariantCall:
    return StructuralVariantCall(sample=sample, gt=gt, qual=60.0, read_support=reads, filter="PASS")


def _sv(
    *calls: StructuralVariantCall,
    label: str = "de_novo",
    source: str = "needlr",
    chrom: str = "7",
    start: int = 1_000_000,
) -> StructuralVariantRecord:
    """A NeedlR SV whose own ``Inheritance`` label is ``label``, whatever its calls say."""
    return StructuralVariantRecord(
        variant_key=1,
        variant_id=f"{chrom}-{start}-{start + 5_000}-DEL",
        chr=chrom,
        start=start,
        end=start + 5_000,
        sv_type="DEL",
        source=source,
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-5_000,
        filters=["PASS"],
        gene_symbols=["GENEA"],
        annotations=[{"source": source, "info": {"Inheritance": label, "Query_ID": "PROBAND"}}],
        calls=list(calls),
    )


def _trio_sv(proband: tuple[str, int | None], mother: tuple[str, int | None], father: tuple[str, int | None]):
    return _sv(_call("PROBAND", *proband), _call("MOTHER", *mother), _call("FATHER", *father))


@pytest.mark.parametrize(
    ("proband", "mother", "father", "expected"),
    [
        # Labelled de novo by NeedlR, carried by both parents (the reported case: the father
        # homozygous, the mother heterozygous).
        (("1/1", 21), ("0/1", 4), ("1/1", 20), "inherited"),
        (("0/1", 9), _NOT_FOUND, ("1/1", 12), "paternal"),
        (("0/1", 9), ("0/1", 7), _NOT_FOUND, "maternal"),
        # Neither parent has it: de novo.
        (("0/1", 9), _NOT_FOUND, _NOT_FOUND, "de_novo"),
        # A homozygous call both parents lack would take two events: not de novo.
        (("1/1", 9), _NOT_FOUND, _NOT_FOUND, None),
        # The proband has no call of it: no inheritance, whatever the label says.
        (_NOT_FOUND, _NOT_FOUND, _NOT_FOUND, None),
        # A parent's no-call with reads supporting the SV, or without a read count (a line
        # without that parent's fields), does not show the parent lacks it.
        (("0/1", 9), ("./.", 3), _NOT_FOUND, None),
        (("0/1", 9), ("./.", None), _NOT_FOUND, None),
        # The mother carries it; the father cannot be read.
        (("0/1", 9), ("0/1", 5), ("./.", None), "maternal"),
    ],
)
def test_the_inheritance_is_read_from_the_parents_calls_not_the_label(
    proband: tuple[str, int | None],
    mother: tuple[str, int | None],
    father: tuple[str, int | None],
    expected: str | None,
) -> None:
    record = _trio_sv(proband, mother, father)

    assert structural_inheritance_by_child(record, _TRIO) == ({("PROBAND",): expected} if expected else {})
    assert structural_inheritance_text(record, _TRIO) == expected


def test_a_son_hemizygous_on_chrx_with_neither_parent_carrying_it_is_de_novo() -> None:
    calls = (_call("SON", "1/1", 9), _call("MOTHER", *_NOT_FOUND), _call("FATHER", *_NOT_FOUND))

    # Outside the PARs he carries a single copy; in PAR1, two, and the homozygous call is none.
    assert structural_inheritance_by_child(_sv(*calls, chrom="X", start=50_000_000), _TRIO) == {("SON",): "de_novo"}
    assert structural_inheritance_by_child(_sv(*calls, chrom="X", start=1_000_000), _TRIO) == {}


def test_a_parent_the_pedigree_does_not_name_is_never_read_as_lacking_it() -> None:
    record = _trio_sv(("0/1", 9), _NOT_FOUND, _NOT_FOUND)
    mother_only = replace(_TRIO, parents_of={"PROBAND": frozenset({"MOTHER"})})

    assert structural_inheritance_by_child(record, mother_only) == {}


def test_a_parent_without_a_call_is_never_read_as_lacking_it() -> None:
    # The father is in the pedigree, but the SV holds no call of his.
    record = _sv(_call("PROBAND", "0/1", 9), _call("MOTHER", *_NOT_FOUND))

    assert structural_inheritance_by_child(record, _TRIO) == {}


# --- a son's X and Y ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["needlr", "wisecondorx"])
@pytest.mark.parametrize(
    ("chrom", "carriers", "expected"),
    [
        # His X comes from his mother, his Y from his father, whatever the other parent carries.
        ("X", ("MOTHER",), "maternal"),
        ("X", ("MOTHER", "FATHER"), "maternal"),
        ("Y", ("FATHER",), "paternal"),
        ("Y", ("MOTHER", "FATHER"), "paternal"),
        # The other parent's SV is not the one he inherited, and rules de novo out.
        ("X", ("FATHER",), None),
        ("Y", ("MOTHER",), None),
    ],
)
def test_a_sons_single_copy_comes_from_one_parent(
    source: str, chrom: str, carriers: tuple[str, ...], expected: str | None
) -> None:
    calls = [_call("SON", "0/1", 9)]
    calls += [_call(parent, *(("0/1", 6) if parent in carriers else _NOT_FOUND)) for parent in ("MOTHER", "FATHER")]

    assert structural_inheritance_text(_sv(*calls, chrom=chrom, start=20_000_000, source=source), _TRIO) == expected


def test_a_daughters_x_and_a_sons_par_come_from_either_parent() -> None:
    parents = (_call("MOTHER", *_NOT_FOUND), _call("FATHER", "0/1", 6))
    daughter = _sv(_call("PROBAND", "0/1", 9), *parents, chrom="X", start=20_000_000)
    par = _sv(_call("SON", "0/1", 9), *parents, chrom="X", start=1_000_000)

    assert [structural_inheritance_text(record, _TRIO) for record in (daughter, par)] == ["paternal", "paternal"]
    # An SV that starts in PAR1 and ends beyond it reaches the part of X he has from his mother alone.
    across = _sv(_call("SON", "0/1", 9), *parents, chrom="X", start=2_778_000)
    assert structural_inheritance_text(across, _TRIO) is None


# --- callers of one sample at a time -----------------------------------------------------------


def _depth_cnv(*parent_calls: RelativeSvCall, calls: tuple[str, ...] = ("PROBAND",), **fields) -> StructuralVariantRecord:
    """A WisecondorX CNV that ``calls`` carry in its own row, 7:1,000,000-1,005,000, with the
    parents' own calls of it under another ID."""
    record = _sv(*(_call(sample, "./1", None) for sample in calls), source="wisecondorx")
    return replace(record, relative_calls=parent_calls, **fields)


def _own_call(sample: str, start: int = 1_000_200, end: int = 1_005_000) -> RelativeSvCall:
    return RelativeSvCall(sample=sample, variant_id=f"7-{start}-{end}-DEL", start=start, end=end)


def test_the_callers_read_this_way_are_those_that_call_each_sample_apart() -> None:
    # The sources the importers store: the package's copy-number callers and an SV upload's formats.
    assert PARENT_CALL_SOURCES == {
        family_package_common.CNV_SOURCE,
        *SEGMENT_CALLERS,
        *STRUCTURAL_VARIANT_SOURCE_LABELS.values(),
    }


@pytest.mark.parametrize("source", sorted(PARENT_CALL_SOURCES))
@pytest.mark.parametrize(
    ("carriers", "expected"),
    [(("MOTHER",), "maternal"), (("FATHER",), "paternal"), (("MOTHER", "FATHER"), "inherited"), ((), None)],
)
def test_a_parents_own_call_gives_the_inheritance_and_a_missing_one_never_de_novo(
    source: str, carriers: tuple[str, ...], expected: str | None
) -> None:
    # A parent the caller placed apart, and one it placed alike: in the child's own row.
    apart = _depth_cnv(*map(_own_call, carriers), source=source)
    alike = _depth_cnv(calls=("PROBAND", *carriers), source=source)

    assert structural_inheritance_text(apart, _TRIO) == structural_inheritance_text(alike, _TRIO) == expected


def test_a_parents_reference_call_of_these_callers_shows_nothing() -> None:
    # A joint Sniffles file states 0/0 with no read for each parent, and may have missed the SV.
    record = _trio_sv(("0/1", 9), ("0/0", 0), ("0/0", 0))

    assert structural_inheritance_text(replace(record, source="sniffles"), _TRIO) is None


@pytest.mark.parametrize(
    "fields",
    [
        # ccnv reads the maternal plasma, and a chrM SV has no parental copy to trace.
        {"source": "ccnv"},
        {"source": "mito_sv"},
        # A type that does not say whether the call is a loss or a gain.
        {"sv_type": "CNV"},
    ],
)
def test_no_inheritance_is_read_where_a_parents_call_does_not_show_it(fields: dict[str, str]) -> None:
    record = _depth_cnv(_own_call("MOTHER"), calls=("PROBAND", "FATHER"), **fields)

    assert structural_inheritance_by_child(record, _TRIO) == {}
    assert structural_parents(record, _TRIO) == []


def test_the_child_whose_own_call_it_is_not_has_no_inheritance() -> None:
    # The mother's row: she carries it, and PROBAND's call lies in another row.
    assert structural_inheritance_by_child(_depth_cnv(calls=("MOTHER",)), _TRIO) == {}


def test_each_parent_shows_their_closest_call_or_that_they_have_none() -> None:
    record = _depth_cnv(
        _own_call("MOTHER", 1_000_900, 1_005_000), _own_call("MOTHER", 1_000_000, 1_005_100)
    )
    mother, father = structural_parents(record, _TRIO)

    assert (mother.role, mother.sample, father.role, father.sample) == ("mother", "MOTHER", "father", "FATHER")
    # 5,001 of 5,101 bases, rounded down.
    assert mother.call is not None
    assert (mother.call.variant_id, mother.call.start, mother.call.end, mother.call.overlap_percent) == (
        "7-1000000-1005100-DEL",
        1_000_000,
        1_005_100,
        98,
    )
    assert father.call is None
    # In the child's own row: the same call.
    [own, _father] = structural_parents(_depth_cnv(calls=("PROBAND", "MOTHER")), _TRIO)
    assert own.call is not None and own.call.variant_id == record.variant_id and own.call.overlap_percent == 100


def test_an_insertion_or_a_breakend_has_no_overlap() -> None:
    for sv_type in ("INS", "BND"):
        [mother, _father] = structural_parents(_depth_cnv(_own_call("MOTHER"), sv_type=sv_type), _TRIO)
        assert mother.call is not None and mother.call.overlap_percent is None


def test_the_export_names_the_parents_calls_or_that_their_absence_shows_nothing() -> None:
    # The mother's call does not show that the father lacks the SV: his missing call is said too.
    assert parents_text("7", structural_parents(_depth_cnv(_own_call("MOTHER")), _TRIO)) == (
        "mother MOTHER: 7:1000200-1005000 (96% overlap); father FATHER: no matching call"
    )
    missing = "No matching call in the parents. This does not show it is de novo."
    assert parents_text("7", structural_parents(_depth_cnv(), _TRIO)) == missing
    measured = {"MOTHER": ParentSvDepth(log2=0.02, bins=58), "FATHER": ParentSvDepth()}
    assert parents_text("7", structural_parents(_depth_cnv(parent_depths=measured), _TRIO)) == (
        f"{missing} Depth (log2): mother MOTHER +0.02 (58 bins), father FATHER not measured"
    )
    mother_only = replace(_TRIO, parents_of={"PROBAND": frozenset({"MOTHER"})})
    assert parents_text("7", structural_parents(_depth_cnv(), mother_only)) == (
        "No matching call in the mother. This does not show it is de novo."
    )
    # An insertion's breakpoint has no overlap to state, and an SV whose parents are not read, no text.
    insertion = structural_parents(_depth_cnv(_own_call("FATHER"), sv_type="INS"), _TRIO)
    assert parents_text("7", insertion) == "mother MOTHER: no matching call; father FATHER: 7:1000200-1005000"
    assert parents_text("7", []) == ""


@pytest.mark.parametrize(
    ("carriers", "affected", "expected"),
    [
        (("MOTHER",), {"PROBAND", "MOTHER"}, [MODE_DOMINANT]),
        # From an unaffected parent, or with no call in a parent: no mode, so the first never ranks
        # above the second, which may be de novo.
        (("MOTHER",), {"PROBAND"}, []),
        ((), {"PROBAND"}, []),
    ],
)
def test_the_ranking_of_these_callers_counts_an_affected_parent_alone(
    carriers: tuple[str, ...], affected: set[str], expected: list[str]
) -> None:
    record = _depth_cnv(*map(_own_call, carriers))

    assert structural_segregation_modes(record, _affected(_TRIO, *affected)) == expected


def test_the_filter_finds_the_svs_no_parent_is_shown_to_have_passed_on() -> None:
    records = {
        "de novo": _trio_sv(("0/1", 9), _NOT_FOUND, _NOT_FOUND),
        "maternal": _trio_sv(("0/1", 9), ("0/1", 7), _NOT_FOUND),
        "not known": _trio_sv(("0/1", 9), ("./.", 3), _NOT_FOUND),
        "no call in a parent": _depth_cnv(),
        "a parent's own call": _depth_cnv(_own_call("MOTHER")),
        "another caller": _sv(_call("PROBAND", "0/1", 9), source="mito_sv"),
        "the mother's alone": _depth_cnv(calls=("MOTHER",)),
    }

    def kept(inheritance: str) -> list[str]:
        filters = StructuralVariantQueryFilters(page=1, page_size=100, inheritance=inheritance)
        return [name for name, record in records.items() if _structural_record_matches(record, filters, [], pedigree=_TRIO)]

    assert kept("no_parent_call") == ["de novo", "not known", "no call in a parent", "another caller"]
    assert kept("de_novo") == ["de novo"]
    assert kept("maternal") == ["maternal", "a parent's own call"]


# PROBAND of MOTHER and FATHER, and HALF, her half-brother, of MOTHER2 and FATHER.
_HALF_SIBS = FamilyPedigree(
    parents_of={"PROBAND": frozenset({"MOTHER", "FATHER"}), "HALF": frozenset({"MOTHER2", "FATHER"})},
    parent_roles={"MOTHER": "mother", "MOTHER2": "mother", "FATHER": "father"},
    assembly_name="GRCh38",
)


def _half_sibs_sv() -> StructuralVariantRecord:
    """Maternal in PROBAND, whose mother carries it; de novo in HALF."""
    return _sv(
        _call("PROBAND", "0/1", 9),
        _call("HALF", "0/1", 8),
        _call("MOTHER", "0/1", 6),
        _call("MOTHER2", *_NOT_FOUND),
        _call("FATHER", *_NOT_FOUND),
    )


def test_each_child_has_its_own_and_the_list_names_them_in_order() -> None:
    record = _half_sibs_sv()

    assert structural_inheritance_by_child(record, _HALF_SIBS) == {("PROBAND",): "maternal", ("HALF",): "de_novo"}
    assert structural_inheritance_text(record, _HALF_SIBS) == "de_novo, maternal"


# --- the ranking ------------------------------------------------------------------------------


def _affected(pedigree: FamilyPedigree, *affected: str) -> FamilyPedigree:
    """``pedigree`` with each of its samples a person, ``affected`` the affected ones."""
    samples = sorted({*pedigree.parents_of, *pedigree.parent_roles})
    return replace(
        pedigree, people=family_people([{"sample_id": sample} for sample in samples], [], affected=affected)
    )


@pytest.mark.parametrize(
    ("mother", "father", "affected", "expected"),
    [
        (_NOT_FOUND, _NOT_FOUND, {"PROBAND"}, [MODE_DE_NOVO]),
        # Inherited from an affected parent: dominant; from an unaffected one: dominant with
        # incomplete penetrance, the weaker mode.
        (("0/1", 6), _NOT_FOUND, {"PROBAND", "MOTHER"}, [MODE_DOMINANT]),
        (_NOT_FOUND, ("0/1", 6), {"PROBAND", "FATHER"}, [MODE_DOMINANT]),
        (("0/1", 6), ("0/1", 6), {"PROBAND", "FATHER"}, [MODE_DOMINANT]),
        (("0/1", 6), _NOT_FOUND, {"PROBAND"}, [MODE_DOMINANT_INCOMPLETE_PENETRANCE]),
        # The affected parent is not the one it came from.
        (("0/1", 6), _NOT_FOUND, {"PROBAND", "FATHER"}, [MODE_DOMINANT_INCOMPLETE_PENETRANCE]),
        # Its inheritance in an unaffected child does not count.
        (_NOT_FOUND, _NOT_FOUND, {"MOTHER"}, []),
    ],
)
def test_the_ranking_reads_the_inheritance_in_the_affected_children(
    mother: tuple[str, int | None],
    father: tuple[str, int | None],
    affected: set[str],
    expected: list[str],
) -> None:
    record = _trio_sv(("0/1", 9), mother, father)

    assert structural_segregation_modes(record, _affected(_TRIO, *affected)) == expected


def test_the_reported_case_is_not_ranked_de_novo() -> None:
    record = _trio_sv(("1/1", 21), ("0/1", 4), ("1/1", 20))

    assert structural_segregation_modes(record, _affected(_TRIO, "PROBAND")) == [MODE_DOMINANT_INCOMPLETE_PENETRANCE]


def test_the_strongest_mode_of_the_affected_children_is_kept() -> None:
    record = _half_sibs_sv()

    # Maternal from an unaffected mother in PROBAND, de novo in HALF.
    assert structural_segregation_modes(record, _affected(_HALF_SIBS, "PROBAND", "HALF")) == [MODE_DE_NOVO]
    assert structural_segregation_modes(record, _affected(_HALF_SIBS, "PROBAND")) == [
        MODE_DOMINANT_INCOMPLETE_PENETRANCE
    ]


def test_a_pedigree_without_affected_people_gives_no_mode() -> None:
    assert structural_segregation_modes(_trio_sv(("0/1", 9), _NOT_FOUND, _NOT_FOUND), _TRIO) == []


# --- the list ---------------------------------------------------------------------------------


def _trio_context() -> FamilyMetadataContext:
    samples = ("PROBAND", "MOTHER", "FATHER")
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": "PROBAND", "sex": "female"},
            {"sample_id": "MOTHER", "sex": "female"},
            {"sample_id": "FATHER", "sex": "male"},
        ],
        sample_uuid_to_name={f"uuid-{sample}": sample for sample in samples},
        sample_name_to_uuid={sample: f"uuid-{sample}" for sample in samples},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            {
                "relationship_type": "parent_child",
                "sample_id_a": parent,
                "sample_id_b": "PROBAND",
                "role_a": role,
                "role_b": "child",
            }
            for parent, role in (("MOTHER", "mother"), ("FATHER", "father"))
        ],
    )


def _sample_context(sample_id: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=f"uuid-{sample_id}",
        sample_id=sample_id,
        family_uuid="family-uuid",
        family_id="FAM001",
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _needlr_trio_record(info: str) -> StructuralVariantRecord:
    """One NeedlR line of PROBAND, read as the package import reads it."""
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 PROBAND FATHER MOTHER 2 2\nFAM001 MOTHER 0 0 2 1\nFAM001 FATHER 0 0 1 1\n"
    )
    assert errors == []
    text_value = (
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
        f"chr1\t100\t.\tN\t<DEL>\t60\tPASS\tSVTYPE=DEL;SVLEN=-25;End_Pos=125;Query_ID=PROBAND;{info}\n"
    )
    [record] = family_package_variants._iter_needlr_structural_records(
        text_value,
        ped=ped,
        sample_contexts={sample: _sample_context(sample) for sample in ("PROBAND", "MOTHER", "FATHER")},
    )
    return record


def test_the_list_shows_and_filters_the_inheritance_of_the_calls_it_lists() -> None:
    # NeedlR labels it de novo; its own parental calls say both parents carry it.
    record = _needlr_trio_record(
        "Inheritance=de_novo;Genotype=1/1;Alt_Reads=21;"
        "Maternal_GT=0/1;Maternal_Alt_Reads=4;Paternal_GT=1/1;Paternal_Alt_Reads=20"
    )
    pedigree = _family_pedigree(_trio_context())

    served = _structural_variant_out(record, [], pedigree=pedigree)

    assert [(genotype.sample, genotype.gt) for genotype in served.genotypes] == [
        ("FATHER", "1/1"),
        ("MOTHER", "0/1"),
        ("PROBAND", "1/1"),
    ]
    assert served.annotation_extra["inheritance"] == "inherited"

    def kept(inheritance: str) -> bool:
        filters = StructuralVariantQueryFilters(page=1, page_size=100, inheritance=inheritance)
        return _structural_record_matches(record, filters, [], pedigree=pedigree)

    assert [value for value in ("de_novo", "maternal", "paternal", "inherited") if kept(value)] == ["inherited"]


def test_the_list_shows_a_de_novo_sv_neither_parent_carries() -> None:
    record = _needlr_trio_record(
        "Inheritance=de_novo;Genotype=0/1;Alt_Reads=9;"
        "Maternal_GT=./.;Maternal_Alt_Reads=0;Paternal_GT=./.;Paternal_Alt_Reads=0"
    )
    pedigree = _family_pedigree(_trio_context())

    assert _structural_variant_out(record, [], pedigree=pedigree).annotation_extra["inheritance"] == "de_novo"
    filters = StructuralVariantQueryFilters(page=1, page_size=100, inheritance="de_novo")
    assert _structural_record_matches(record, filters, [], pedigree=pedigree) is True


def test_the_list_never_shows_needlrs_own_label() -> None:
    # The proband has no call of it, the line names no parents' calls: no inheritance.
    record = _needlr_trio_record("Inheritance=de_novo;Genotype=./.;Alt_Reads=0")
    pedigree = _family_pedigree(_trio_context())

    assert "inheritance" not in _structural_variant_out(record, [], pedigree=pedigree).annotation_extra
    filters = StructuralVariantQueryFilters(page=1, page_size=100, inheritance="de_novo")
    assert _structural_record_matches(record, filters, [], pedigree=pedigree) is False


# --- people, not samples ----------------------------------------------------------------------
# PROBAND (blood, affected) and PROBAND_M (muscle, no status of its own) are one person, as are
# MOTHER (blood, unaffected) and MOTHER_S (saliva, no status); FATHER is unaffected. The
# pedigree links the parents to the blood alone, as a second tissue added as a relative is.


def _tissues_context(*, affected_mother: bool = False) -> FamilyMetadataContext:
    members = {
        "PROBAND": ("proband", "affected", "female"),
        "PROBAND_M": ("relative", "unknown", "female"),
        "MOTHER": ("mother", "affected" if affected_mother else "unaffected", "female"),
        "MOTHER_S": ("relative", "unknown", "female"),
        "FATHER": ("father", "unaffected", "male"),
    }

    def link(first: str, second: str, kind: str, role_a: str | None = None) -> dict[str, str | None]:
        return {
            "relationship_type": kind,
            "sample_id_a": first,
            "sample_id_b": second,
            "role_a": role_a,
            "role_b": "child" if role_a else None,
        }

    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM_TISSUES",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": sample, "role": role, "clinical_status": status, "sex": sex}
            for sample, (role, status, sex) in members.items()
        ],
        sample_uuid_to_name={f"uuid-{sample}": sample for sample in members},
        sample_name_to_uuid={sample: f"uuid-{sample}" for sample in members},
        affected_sample_names=["PROBAND", *(["MOTHER"] if affected_mother else [])],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            link("PROBAND", "PROBAND_M", "same_individual"),
            link("MOTHER", "MOTHER_S", "same_individual"),
            link("MOTHER", "PROBAND", "parent_child", "mother"),
            link("FATHER", "PROBAND", "parent_child", "father"),
        ],
    )


_PROBAND_PERSON = ("PROBAND", "PROBAND_M")


def test_an_sv_in_the_probands_second_tissue_alone_is_the_probands() -> None:
    # Called in the muscle alone; the blood has no call of it and neither parent's calls show it.
    record = _sv(_call("PROBAND_M", "0/1", 9), _call("MOTHER", *_NOT_FOUND), _call("FATHER", *_NOT_FOUND))
    pedigree = _family_pedigree(_tissues_context())

    assert structural_inheritance_by_child(record, pedigree) == {_PROBAND_PERSON: "de_novo"}
    assert structural_segregation_modes(record, pedigree) == [MODE_DE_NOVO]
    # The list shows it, and its filter keeps it.
    assert _structural_variant_out(record, [], pedigree=pedigree).annotation_extra["inheritance"] == "de_novo"
    filters = StructuralVariantQueryFilters(page=1, page_size=100, inheritance="de_novo")
    assert _structural_record_matches(record, filters, [], pedigree=pedigree) is True


@pytest.mark.parametrize(
    ("mother_saliva", "expected"),
    [
        # The saliva carries it: the mother does, though her blood's call does not.
        (("0/1", 5), "maternal"),
        # The saliva's call cannot say: the mother is not read as lacking it, so it is no de novo.
        (("./.", 3), None),
        # A sample's call that lacks it too: both her samples lack it.
        (_NOT_FOUND, "de_novo"),
        # No call of the saliva: the blood's call is the mother's.
        (None, "de_novo"),
    ],
)
def test_a_parent_carries_an_sv_one_of_her_samples_carries_and_lacks_it_when_all_do(
    mother_saliva: tuple[str, int | None] | None, expected: str | None
) -> None:
    calls = [_call("PROBAND", "0/1", 9), _call("MOTHER", *_NOT_FOUND), _call("FATHER", *_NOT_FOUND)]
    if mother_saliva is not None:
        calls.append(_call("MOTHER_S", *mother_saliva))

    assert structural_inheritance_by_child(_sv(*calls), _family_pedigree(_tissues_context())) == (
        {_PROBAND_PERSON: expected} if expected else {}
    )


def test_a_child_heterozygous_in_one_tissue_is_heterozygous() -> None:
    pedigree = _family_pedigree(_tissues_context())
    parents = (_call("MOTHER", *_NOT_FOUND), _call("FATHER", *_NOT_FOUND))

    # Homozygous in the blood, heterozygous in the muscle: one copy, a de novo SV.
    mixed = _sv(_call("PROBAND", "1/1", 9), _call("PROBAND_M", "0/1", 7), *parents)
    assert structural_inheritance_by_child(mixed, pedigree) == {_PROBAND_PERSON: "de_novo"}
    # Homozygous in each: none.
    homozygous = _sv(_call("PROBAND", "1/1", 9), _call("PROBAND_M", "1/1", 7), *parents)
    assert structural_inheritance_by_child(homozygous, pedigree) == {}


def test_the_ranking_reads_the_mothers_person_as_the_parent_it_came_from() -> None:
    # The mother's saliva carries the proband's muscle SV; her blood's call lacks it.
    record = _sv(
        _call("PROBAND_M", "0/1", 9),
        _call("MOTHER", *_NOT_FOUND),
        _call("MOTHER_S", "0/1", 4),
        _call("FATHER", *_NOT_FOUND),
    )

    assert structural_segregation_modes(record, _family_pedigree(_tissues_context())) == [
        MODE_DOMINANT_INCOMPLETE_PENETRANCE
    ]
    # An affected mother: the mode is dominant, whichever of her samples carries it.
    assert structural_segregation_modes(record, _family_pedigree(_tissues_context(affected_mother=True))) == [
        MODE_DOMINANT
    ]
