"""One rule for whether an SV removes a copy of what it spans, adds one, or neither.

The SV ranking and the SNV + SV second-hit badge both read ``sv_copy_change.copy_change``, so a
``DEL:ME`` or a CNV whose copy number shows a loss scores as a deletion, and takes the
haploinsufficiency floor in a LoF-intolerant gene, as the badge counts it a copy loss, and a
``DUP:TANDEM`` or a CNV gain scores as a duplication: these tests pin the rule, and run the SV
ranking and the badge on the same SVs. The SV list serves each SV's change by
the same rule, which the genome, chromosome and Circos views draw an SV by.
"""

from __future__ import annotations

import asyncio
from typing import Any, Sequence

import pytest

from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page
from backend.app.services.clickhouse_family_sv_search import _prioritized_structural_variants_page
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.variant_record_builders import _structural_variant_out
from backend.app.services.clickhouse_variant_records import (
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.sv_gene_index_service import GeneSv, IndexedSv
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.sv_second_hit_partners import PATIENT, read_second_hit_svs
from backend.tests._sv_fakes import (
    count_embryos_of,
    gene_overlap,
    gene_reference,
    no_clinical_cnv_knowledgebase,
    place_svs_in_genes,
)
from backend.tests._family_variant_patching import patch_family_variant_name

# On GRCh38: chrX outside the PARs, where a male carries one copy; inside PAR1, where he has
# two; chrY outside the PARs; an autosome.
X_OUTSIDE_PARS = ("X", 50_000_000, 50_100_000)
X_IN_PAR1 = ("X", 1_000_000, 1_100_000)
Y_OUTSIDE_PARS = ("Y", 10_000_000, 10_100_000)
AUTOSOME = ("1", 1_000_000, 1_100_000)
A_SON = FamilyPedigree(males=frozenset({"son"}), assembly_name="GRCh38")


@pytest.mark.parametrize(
    ("sv_type", "kind"),
    [("DEL:ME", "DEL"), ("dup:tandem", "DUP"), (" INS:ME:ALU ", "INS"), ("CNV", "CNV"), (None, "")],
)
def test_an_sv_is_read_by_its_type_without_subtypes(sv_type: str | None, kind: str) -> None:
    # Imported here, so an import error fails this test alone, not the ranking test below.
    from backend.app.services.sv_copy_change import sv_kind

    assert sv_kind(sv_type) == kind


@pytest.mark.parametrize(
    ("sv_type", "calls", "change"),
    [
        ("DEL", [], "loss"),
        ("del", [], "loss"),
        ("DEL:ME", [], "loss"),
        ("DEL", [("child", "0/1", 3)], "loss"),  # the type names the direction
        ("LOSS", [], "loss"),
        ("CNV_LOSS", [], "loss"),
        ("DUP", [], "gain"),
        ("DUP:TANDEM", [], "gain"),
        ("DUP", [("child", "0/1", 1)], "gain"),
        ("GAIN", [], "gain"),
        ("CNV_GAIN", [], "gain"),
        ("CNV", [], "loss"),  # no copy number stored: may be a loss, and counts as one
        ("CNV", [("child", "0/1", None)], "loss"),
        ("CNV", [("child", "0/1", 1)], "loss"),
        ("CNV", [("child", "1/1", 0)], "loss"),
        ("CNV", [("child", "0/1", 2)], None),  # two copies kept: neither
        ("CNV", [("child", "0/1", 3)], "gain"),
        ("cnv:tr", [("child", "./1", 4)], "gain"),
        # A loss in any carrier makes it a loss.
        ("CNV", [("child", "0/1", 3), ("mother", "0/1", 1)], "loss"),
        # Only a carrier's copy number says what the CNV did: a reference call's says nothing.
        ("CNV", [("child", "0/1", 3), ("father", "0/0", 1)], "gain"),
        ("CNV", [("child", "0/1", None), ("father", "0/0", 2)], "loss"),
        ("INS", [], None),
        ("INS:ME", [], None),
        ("INV", [], None),
        ("BND", [], None),
        ("TRA", [], None),
        ("SV", [], None),
        (None, [], None),
    ],
)
def test_which_svs_remove_or_add_a_copy(sv_type: str | None, calls: list, change: str | None) -> None:
    from backend.app.services.sv_copy_change import copy_change

    chrom, start, end = AUTOSOME
    assert copy_change(sv_type, calls, chrom=chrom, start=start, end=end) == change


@pytest.mark.parametrize(
    ("locus", "copies", "change"),
    [
        (X_OUTSIDE_PARS, 1, None),  # his one copy kept
        (X_OUTSIDE_PARS, 0, "loss"),
        (X_OUTSIDE_PARS, 2, "gain"),
        (Y_OUTSIDE_PARS, 1, None),
        (X_IN_PAR1, 1, "loss"),  # two copies in a PAR
        (AUTOSOME, 1, "loss"),
    ],
)
def test_a_male_keeps_one_copy_of_chrx_and_chry_outside_the_pars(
    locus: tuple[str, int, int], copies: int, change: str | None
) -> None:
    from backend.app.services.sv_copy_change import copy_change

    chrom, start, end = locus
    calls = [("son", "1", copies)]
    assert copy_change("CNV", calls, chrom=chrom, start=start, end=end, pedigree=A_SON) == change


def test_a_female_and_a_sample_of_unknown_sex_have_two_copies_of_chrx() -> None:
    from backend.app.services.sv_copy_change import copy_change

    chrom, start, end = X_OUTSIDE_PARS
    where: dict[str, Any] = {"chrom": chrom, "start": start, "end": end}
    assert copy_change("CNV", [("daughter", "0/1", 1)], pedigree=A_SON, **where) == "loss"
    # Without a pedigree no one is known to be male.
    assert copy_change("CNV", [("son", "1", 1)], **where) == "loss"


# --- the two callers, on the same SVs ----------------------------------------------------------

# Each SV: its id, type, calls (sample, genotype, copy number) and locus, the change the rule
# gives it, and the pathogenicity the SV ranking gives it over the whole of one gene with a pLI
# of 0.99 (a loss 0.7, at least 0.9 in a gene that LoF-intolerant; a gain 0.5, its
# triplosensitivity read; a CNV whose carriers keep their copies changes the gene not at all, 0.2).
CASES: list[tuple[str, str, list[tuple[str, str, int | None]], tuple[str, int, int], str | None, float]] = [
    ("del", "DEL", [("SON", "0/1", None)], AUTOSOME, "loss", 0.9),
    ("del-me", "DEL:ME", [("SON", "0/1", None)], AUTOSOME, "loss", 0.9),
    ("cnv-one-copy", "CNV", [("SON", "0/1", 1)], AUTOSOME, "loss", 0.9),
    ("cnv-three-copies", "CNV", [("SON", "0/1", 3)], AUTOSOME, "gain", 0.5),
    ("cnv-son-x-one-copy", "CNV", [("SON", "1", 1)], X_OUTSIDE_PARS, None, 0.2),
    ("cnv-mother-x-one-copy", "CNV", [("MOTHER", "0/1", 1)], X_OUTSIDE_PARS, "loss", 0.9),
    ("dup", "DUP", [("SON", "0/1", None)], AUTOSOME, "gain", 0.5),
    ("dup-tandem", "DUP:TANDEM", [("SON", "0/1", None)], AUTOSOME, "gain", 0.5),
]


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM-1",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": "SON", "role": "proband", "clinical_status": "affected", "sex": "male"},
            {"sample_id": "MOTHER", "role": "mother", "clinical_status": "unaffected", "sex": "female"},
        ],
        sample_uuid_to_name={"sample-son": "SON", "sample-mother": "MOTHER"},
        sample_name_to_uuid={"SON": "sample-son", "MOTHER": "sample-mother"},
        affected_sample_names=["SON"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _record(
    variant_id: str,
    sv_type: str,
    calls: list[tuple[str, str, int | None]],
    locus: tuple[str, int, int],
) -> StructuralVariantRecord:
    chrom, start, end = locus
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=start,
        end=end,
        sv_type=sv_type,
        source="test",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=end - start,
        filters=["PASS"],
        gene_symbols=["GENE1"],
        annotations=[{}],
        calls=[
            StructuralVariantCall(
                sample=sample,
                gt=genotype,
                qual=None,
                read_support=None,
                filter="PASS",
                copy_number=copies,
            )
            for sample, genotype, copies in calls
        ],
    )


@pytest.mark.asyncio
async def test_the_sv_ranking_scores_a_copy_loss_as_a_deletion_and_a_gain_as_a_duplication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [_record(variant_id, sv_type, calls, locus) for variant_id, sv_type, calls, locus, _c, _p in CASES]

    async def _fetch(*_args: Any, **_kwargs: Any) -> list[StructuralVariantRecord]:
        return list(records)

    async def _nothing(*_args: Any, **_kwargs: Any) -> dict:
        return {}

    async def _no_ids(*_args: Any, **_kwargs: Any) -> set:
        return set()

    async def _no_hpo(*_args: Any, **_kwargs: Any) -> tuple[set, dict]:
        return set(), {}

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_structural_record_matches", lambda *a, **k: True)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", _no_hpo)
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _no_ids)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", _nothing)
    patch_family_variant_name(monkeypatch, "earlier_structural_variant_classifications", _nothing)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", _nothing)
    place_svs_in_genes(
        monkeypatch,
        {record.variant_id: SvGeneLocation("exonic", [gene_overlap("GENE1", exons=(1, 2, 3, 4), whole=True)]) for record in records},
        [gene_reference("GENE1", 0.99)],
    )

    page = await _prioritized_structural_variants_page(
        None,  # type: ignore[arg-type]
        context=_context(),
        filters=StructuralVariantQueryFilters(page=1, page_size=50),
        page=1,
        page_size=50,
        selected_samples=["SON", "MOTHER"],
        gene=None,
    )

    scores = {str(variant.id): variant.priority.pathogenicity_score for variant in page.variants if variant.priority}
    assert scores == {variant_id: pathogenicity for variant_id, *_rest, pathogenicity in CASES}


@pytest.mark.parametrize(
    ("variant_id", "sv_type", "calls", "locus", "change"),
    [case[:5] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_a_second_hit_is_read_by_the_same_copy_change(
    monkeypatch: pytest.MonkeyPatch,
    variant_id: str,
    sv_type: str,
    calls: list[tuple[str, str, int | None]],
    locus: tuple[str, int, int],
    change: str | None,
) -> None:
    context = _context()
    sv = IndexedSv(record=_record(variant_id, sv_type, calls, locus), population_af=None)

    async def current(_session: Any, _context: Any) -> None:
        return None

    async def of_the_gene(_session: Any, **_reading: Any) -> dict[str, list[GeneSv]]:
        return {"GENEA": [GeneSv(sv=sv, overlap=gene_overlap("GENEA", exons=[2]))]}

    async def no_other_family(*_args: Any) -> dict[str, Any]:
        return {}

    for name, stand_in in (
        ("ensure_family_sv_gene_index", current),
        ("read_gene_svs", of_the_gene),
        ("uncounted_carriers", no_other_family),
        ("_fetch_structural_recurrence_map", no_other_family),
    ):
        monkeypatch.setattr(f"backend.app.services.sv_second_hit_partners.{name}", stand_in)
    found = asyncio.run(
        read_second_hit_svs(
            None,  # type: ignore[arg-type]
            context, use=PATIENT, carriers=context.people.affected, genes={"GENEA"},
        )
    )
    assert [hit.copy_change for hit in found["GENEA"]] == [change]


# --- what the SV views draw by -------------------------------------------------------


@pytest.mark.parametrize(
    ("variant_id", "sv_type", "calls", "locus", "change"),
    [case[:5] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_the_sv_list_serves_each_svs_copy_change_by_the_same_rule(
    variant_id: str,
    sv_type: str,
    calls: list[tuple[str, str, int | None]],
    locus: tuple[str, int, int],
    change: str | None,
) -> None:
    # The genome, chromosome and Circos views draw a DEL:ME as a deletion and a CNV by this
    # change, which the list serves with each SV.
    served = _structural_variant_out(
        _record(variant_id, sv_type, calls, locus), [], pedigree=_family_pedigree(_context())
    )
    assert served.copy_change == change


@pytest.mark.parametrize("sv_type", ["INS", "INS:ME", "INV", "BND", "TRA", "CPX"])
def test_an_sv_that_changes_no_copy_number_is_served_with_none(sv_type: str) -> None:
    served = _structural_variant_out(
        _record("sv", sv_type, [("SON", "0/1", None)], AUTOSOME), [], pedigree=_family_pedigree(_context())
    )
    assert served.copy_change is None


@pytest.mark.asyncio
async def test_a_track_reads_the_copy_change_of_its_own_samples_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # One CNV with one copy in the mother and three in her son, and the son's CNV keeping his
    # one copy of chrX: the family's list reads the first as a loss, as the ranking does, and
    # each member's track reads the member's own call.
    records = [
        _record("cnv-mixed", "CNV", [("SON", "0/1", 3), ("MOTHER", "0/1", 1)], AUTOSOME),
        _record("cnv-son-x", "CNV", [("SON", "1", 1)], X_OUTSIDE_PARS),
    ]

    async def _fetch(
        *_args: Any, call_sample_names: Sequence[str] = (), **_kwargs: Any
    ) -> list[StructuralVariantRecord]:
        # A track's read keeps the SVs its sample has a call of, as the SQL does.
        return [
            record
            for record in records
            if not call_sample_names or any(call.sample in call_sample_names for call in record.calls)
        ]

    async def _nothing(*_args: Any, **_kwargs: Any) -> dict:
        return {}

    async def _no_ids(*_args: Any, **_kwargs: Any) -> set:
        return set()

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", _fetch)
    patch_family_variant_name(monkeypatch, "_structural_record_matches", lambda *a, **k: True)
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", _no_ids)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", _nothing)
    patch_family_variant_name(monkeypatch, "earlier_structural_variant_classifications", _nothing)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", _nothing)
    patch_family_variant_name(monkeypatch, "fetch_sv_gene_locations", _nothing)
    no_clinical_cnv_knowledgebase(monkeypatch)

    async def served(samples: list[str], *, track_mode: bool) -> dict[str, str | None]:
        page = await get_family_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=_context(),
            page=1,
            page_size=0,
            filters=StructuralVariantQueryFilters(page=1, page_size=0, selected_samples=samples),
            track_mode=track_mode,
        )
        return {str(variant.id): variant.copy_change for variant in page.variants}

    assert await served([], track_mode=False) == {"cnv-mixed": "loss", "cnv-son-x": None}
    assert await served(["SON"], track_mode=True) == {"cnv-mixed": "gain", "cnv-son-x": None}
    assert await served(["MOTHER"], track_mode=True) == {"cnv-mixed": "loss"}
