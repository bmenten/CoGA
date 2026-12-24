"""The alleles ClinVar has classified (likely) pathogenic since an analysis was signed, carried and
not reviewed (the owner's decision of 2026-12-22): which ones a project's list names, which it only
counts, and which it leaves out.

An allele is listed from two stars on, since a release newer than the one the version was signed
with, in the analysis's own callsets, for a carrier among its affected members (any member where
none is affected), and only while neither the record reports it nor the review classifies it.
Outside the signed panels it is only counted. One heterozygous copy in a gene of recessive
disease only is marked, unless the analysis holds another variant of the gene or a couple shares it.

The signed records, the stored calls and the release are stood in for;
``integration/test_clinvar_new_pathogenic_integration.py`` reads them on real Postgres and
ClickHouse. Synthetic values only.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import ClinvarNewPathogenicOut
from backend.app.schemas.signed_record import SnapshotGenePanels, SnapshotMembers, SnapshotReportedVariant, Unavailable
from backend.app.services import clinvar_new_pathogenic as listing
from backend.app.services.clinvar_coga import ClinvarCogaRead
from backend.app.services.clinvar_release_store import ClinvarStoredAllele
from backend.app.services.family_package_records import SOURCE_KINDS
from backend.app.services.signed_analyses import SignedAnalysis
from backend.tests._clinvar_release_fakes import allele_key, stored_allele
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._signed_record_fixture import complete_snapshot, reported_variant

PROJECT = "00000000-0000-4000-8000-00000000000a"
OLD, SIGNED_WITH, SINCE, NOW = date(2026, 11, 1), date(2026, 11, 15), date(2026, 11, 22), date(2026, 11, 29)
TWO_STARS = "criteria provided, multiple submitters, no conflicts"
VARIANT = "1-100-G-A"


@pytest.fixture(autouse=True)
def _no_gene_is_renamed(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)


def _members(*members: tuple[str, str]) -> SnapshotMembers:
    return SnapshotMembers.model_validate(
        {
            "members": [
                {"sample_id": sample, "role": "relative", "sex": "female", "clinical_status": status, "tissue": None,
                 "same_individual_as": []}
                for sample, status in members
            ]
        }
    )


def _panels(*panels: tuple[str, int]) -> SnapshotGenePanels:
    [template] = complete_snapshot()["gene_panels"]["applied"]
    return SnapshotGenePanels.model_validate(
        {"applied": [{**template, "panel_id": panel, "version": version} for panel, version in panels]}
    )


TRIO = _members(("PROBAND", "affected"), ("MOTHER", "unaffected"))


def _signed(**overrides: Any) -> SignedAnalysis:
    return SignedAnalysis(
        **{
            "family_uuid": "family-1",
            "family_identifier": "FAM1",
            "family_metadata": {},
            "analysis": None,
            "version": 2,
            "signed_out_at": datetime(2026, 11, 16, tzinfo=timezone.utc),
            "report_code": "7KQM2X-2-4PHT",
            "assembly": "GRCh38",
            "reported_variants": [],
            "at_signout": {},
            "clinvar_release": SIGNED_WITH,
            "members": TRIO,
            "gene_panels": _panels(),
            **overrides,
        }
    )


def _allele(
    variant_id: str = VARIANT, *, genes: tuple[str, ...] = ("SYNG1",), since: date | None = SINCE, review: str = TWO_STARS
) -> ClinvarStoredAllele:
    return stored_allele(variant_id, "Pathogenic", review_status=review, genes=genes, pathogenic_since=since)


def _row(
    variant_id: str = VARIANT,
    *,
    source: str = "clair3",
    filters: tuple[str, ...] = ("PASS",),
    call_filters: dict[str, list[str]] | None = None,
    **genotypes: str,
) -> listing._Row:
    calls = genotypes or {"PROBAND": "0/1", "MOTHER": "0/0"}
    # A multi-sample VCF's calls keep no FILTER of their own.
    return listing._Row(
        variant_id, source, ("SYNG1", "SYNG9"), filters, calls, call_filters or {sample: [] for sample in calls}
    )


class _World:
    """What the list reads: the signed analyses, their families' rows, the release's alleles, the
    analyses' classified variants, the archived panel versions, the genes curated for recessive
    disease only and the genes of the reviewed variants."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *signed: SignedAnalysis, release: date | None = NOW) -> None:
        self.signed = list(signed or [_signed()])
        self.rows: dict[str, list[listing._Row]] = {"family-1": [_row()]}
        self.alleles = [_allele()]
        self.classified: set[str] = set()
        self.archived: dict[tuple[str, int], tuple[list[str], dict[str, str]]] = {}
        self.recessive: set[str] = set()
        self.reviewed_genes: dict[str, set[str]] = {}
        self.asked: list[Any] = []

        async def visible(_session: Any, project_id: str, _user: Any) -> str:
            return project_id

        async def analyses(_session: Any, _project: str) -> list[SignedAnalysis]:
            return self.signed

        async def read(_session: Any, assembly: str) -> ClinvarCogaRead:
            return ClinvarCogaRead(assembly, release, True)

        async def rows(_assembly: str, _release: date, _project: str, signed: Any) -> dict[str, list[listing._Row]]:
            self.asked = [item.key for item in signed]
            return self.rows

        async def alleles(_assembly: str, _release: date, keys: Any) -> dict[int, ClinvarStoredAllele]:
            held = {allele_key(allele.variant_id): allele for allele in self.alleles}
            return {key: held[key] for key in keys if key in held}

        async def classified(_session: Any, signed: Any) -> dict[Any, dict[str, Any]]:
            return {item.key: dict.fromkeys(self.classified, {}) for item in signed}

        async def recessive(_session: Any, genes: Any) -> frozenset[str]:
            return frozenset(self.recessive & set(genes))

        async def reviewed_genes(_assembly: str, _project: str, _reviewed: Any) -> dict[str, set[str]]:
            return self.reviewed_genes

        for name, stand_in in {
            "require_visible_project": visible,
            "latest_signed_analyses": analyses,
            "clinvar_coga_read": read,
            "_rows": rows,
            "clinvar_alleles": alleles,
            "classified_variant_reviews": classified,
            "_recessive_genes": recessive,
            "_reviewed_genes": reviewed_genes,
        }.items():
            monkeypatch.setattr(listing, name, stand_in)

    async def execute(self, _statement: Any, params: Any) -> Any:
        wanted = zip(params["panels"], params["versions"])
        rows = [
            {"panel_id": panel, "version": version, "genes": self.archived[panel, version][0],
             "gene_symbols": self.archived[panel, version][1]}
            for panel, version in wanted
            if (panel, version) in self.archived
        ]
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))

    def list(self) -> ClinvarNewPathogenicOut:
        return asyncio.run(listing.clinvar_new_pathogenic_list(self, project_id=PROJECT, user=None))  # type: ignore[arg-type]

    @property
    def variants(self) -> list[str]:
        return [item.variant_id for item in self.list().items]


def test_an_allele_pathogenic_since_the_sign_out_is_listed_with_its_carriers(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _World(monkeypatch).list()

    assert (out.project_id, out.releases, out.off_panel) == (PROJECT, {"GRCh38": NOW}, [])
    [item] = out.items
    assert (item.family_id, item.version, item.report_code, item.variant_id) == ("FAM1", 2, "7KQM2X-2-4PHT", VARIANT)
    assert item.genes == ["SYNG1"]
    assert [(carrier.sample_id, carrier.genotype) for carrier in item.carriers] == [("PROBAND", "0/1")]
    assert (item.clinvar_release_signed, item.pathogenic_since) == (SIGNED_WITH, SINCE)
    assert (item.clinvar_coga.classification, item.clinvar_coga.stars, item.clinvar_coga.release) == ("Pathogenic", 2, NOW)
    assert (item.failed_filters, item.recessive_carrier) == ([], False)


@pytest.mark.parametrize(
    "allele",
    [
        _allele(review="criteria provided, single submitter"),
        _allele(since=None),
        _allele(since=SIGNED_WITH),
        _allele(since=OLD),
    ],
    ids=["one star", "not pathogenic", "pathogenic in the release signed with", "pathogenic before it"],
)
def test_an_allele_the_signed_version_saw_or_with_one_star_is_not_listed(
    monkeypatch: pytest.MonkeyPatch, allele: ClinvarStoredAllele
) -> None:
    world = _World(monkeypatch)
    world.alleles = [allele]
    assert world.variants == []


def test_a_version_signed_with_the_current_release_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _signed(clinvar_release=NOW))
    assert (world.variants, world.asked) == ([], [])


def test_a_version_signed_without_a_release_saw_no_allele(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _signed(clinvar_release=None))
    world.alleles = [_allele(since=OLD)]
    assert world.variants == [VARIANT]


def test_an_assembly_without_a_release_lists_nothing_and_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _World(monkeypatch, release=None).list()
    assert (out.items, out.releases) == ([], {"GRCh38": None})


def test_a_reported_or_classified_variant_is_not_listed_however_it_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _World(monkeypatch, _signed(
        reported_variants=[SnapshotReportedVariant.model_validate(reported_variant("1-100-GC-AC"))]
    )).variants == []
    world = _World(monkeypatch)
    world.classified = {VARIANT}
    assert world.variants == []


def test_only_an_affected_member_counts_unless_none_is_affected(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {"family-1": [_row(PROBAND="0/0", MOTHER="0/1")]}
    world = _World(monkeypatch)
    world.rows = rows
    assert world.variants == []

    couple = _World(monkeypatch, _signed(members=_members(("FATHER1", "unaffected"), ("MOTHER", "unknown"))))
    couple.rows = rows
    assert [carrier.sample_id for carrier in couple.list().items[0].carriers] == ["MOTHER"]

    unread = _World(monkeypatch, _signed(members=Unavailable(unavailable="The members could not be read.")))
    unread.rows = rows
    assert [carrier.sample_id for carrier in unread.list().items[0].carriers] == ["MOTHER"]


def test_the_carrier_holds_the_pathogenic_alt_of_a_record_of_several(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch)
    world.rows = {"family-1": [_row("1-100-G-T,A", PROBAND="0/1")]}
    assert world.variants == []
    world.rows = {"family-1": [_row("1-100-G-T,A", PROBAND="1|2")]}
    [item] = world.list().items
    assert (item.variant_id, item.clinvar_coga.alt) == ("1-100-G-T,A", "A")


def test_another_analysis_s_callset_is_left_out_and_two_callsets_of_one_give_one_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metadata = {
        "analyses": ["long_read_wgs", "short_read_wgs"],
        "package_imports": {
            analysis: {"sources": {**dict.fromkeys(SOURCE_KINDS, []), "small_variants": [source]}, "members": ["PROBAND"]}
            for analysis, source in (("long_read_wgs", "clair3"), ("short_read_wgs", "deepvariant"))
        },
    }
    world = _World(monkeypatch, _signed(analysis="long_read_wgs", family_metadata=metadata))
    assert world.variants == [VARIANT]
    world.rows = {"family-1": [_row(source="deepvariant")]}
    assert world.variants == []

    world = _World(monkeypatch)
    world.rows = {"family-1": [_row(filters=("LowQual",)), _row(source="deepvariant")]}
    [item] = world.list().items
    assert item.failed_filters == ["LowQual"]


def test_only_the_filters_a_carrier_failed_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """In a callset of one file per sample the site's FILTER is every sample's: the mother's
    reference call and a sample taken out of the family say nothing of the patient's."""
    world = _World(monkeypatch)
    site = ("PASS", "RefCall", "LowQual")
    for own, failed in ((["PASS"], []), (["."], []), (["LowGQ"], ["LowGQ"])):
        calls = {"PROBAND": own, "MOTHER": ["RefCall"], "TAKEN_OUT": ["LowQual"]}
        world.rows = {"family-1": [_row(filters=site, call_filters=calls, PROBAND="0/1", MOTHER="0/0", TAKEN_OUT="0/1")]}
        [item] = world.list().items
        assert ([carrier.sample_id for carrier in item.carriers], item.failed_filters) == (["PROBAND"], failed)


def test_outside_the_signed_panels_an_allele_is_only_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _World(monkeypatch, _signed(gene_panels=_panels(("panel-1", 2), ("panel-2", 1))))
    world.archived = {("panel-1", 2): (["SYNG7"], {}), ("panel-2", 1): (["ENSG00000000901"], {"ENSG00000000901": "SYNG3"})}
    out = world.list()
    assert (out.items, [(row.family_id, row.version, row.alleles) for row in out.off_panel]) == ([], [("FAM1", 2, 1)])

    world.archived["panel-2", 1] = (["ENSG00000000901"], {"ENSG00000000901": "SYNG1"})
    out = world.list()
    assert ([item.variant_id for item in out.items], out.off_panel) == ([VARIANT], [])


@pytest.mark.parametrize(("panel_holds", "clinvar_writes"), [("OLDSYNG1", "SYNG1"), ("SYNG1", "OLDSYNG1")])
def test_an_allele_in_a_renamed_gene_of_a_signed_panel_is_listed(
    monkeypatch: pytest.MonkeyPatch, panel_holds: str, clinvar_writes: str
) -> None:
    serve_gene_names(
        monkeypatch,
        {
            "SYNG1": [named("SYNG1", former=["OLDSYNG1"])],
            "OLDSYNG1": [named("SYNG1", "former", former=["OLDSYNG1"])],
        },
    )
    world = _World(monkeypatch, _signed(gene_panels=_panels(("panel-1", 2))))
    world.archived = {("panel-1", 2): ([panel_holds], {})}
    world.alleles = [_allele(genes=(clinvar_writes,))]
    out = world.list()
    assert ([item.variant_id for item in out.items], out.off_panel) == ([VARIANT], [])

    # A variant reviewed in the gene, annotated by its other name, could be the second allele.
    world.recessive = {clinvar_writes}
    assert world.list().items[0].recessive_carrier
    world.reviewed_genes = {"family-1": {panel_holds}}
    assert not world.list().items[0].recessive_carrier


def test_every_gene_counts_where_the_signed_panels_are_not_known(monkeypatch: pytest.MonkeyPatch) -> None:
    deleted = _World(monkeypatch, _signed(gene_panels=_panels(("panel-1", 2), ("panel-2", 1))))
    deleted.archived = {("panel-1", 2): (["SYNG7"], {})}
    assert deleted.variants == [VARIANT]
    unread = _World(monkeypatch, _signed(gene_panels=Unavailable(unavailable="The panels could not be read.")))
    assert unread.variants == [VARIANT]


def test_one_copy_in_a_recessive_gene_is_marked_unless_another_variant_could_be_the_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _World(monkeypatch)
    assert not world.list().items[0].recessive_carrier  # a gene without a recessive disease alone
    world.recessive = {"SYNG1"}
    assert world.list().items[0].recessive_carrier

    world.reviewed_genes = {"family-1": {"SYNG1"}}  # a variant reviewed in the gene
    assert not world.list().items[0].recessive_carrier
    world.reviewed_genes = {}

    world.rows = {"family-1": [_row(PROBAND="1/1")]}
    assert not world.list().items[0].recessive_carrier

    world.rows = {"family-1": [_row(), _row("1-200-C-T")]}  # two alleles of the list in the gene
    world.alleles.append(_allele("1-200-C-T"))
    assert [item.recessive_carrier for item in world.list().items] == [False, False]


def test_a_recessive_variant_both_partners_carry_is_not_one_carrier(monkeypatch: pytest.MonkeyPatch) -> None:
    def marked(members: SnapshotMembers | Unavailable, **genotypes: str) -> bool:
        world = _World(monkeypatch, _signed(members=members))
        world.recessive = {"SYNG1"}
        world.rows = {"family-1": [_row(**genotypes)]}
        [item] = world.list().items
        return item.recessive_carrier

    couple = _members(("FATHER1", "unaffected"), ("MOTHER", "unknown"))
    assert not marked(couple, FATHER1="0/1", MOTHER="0/1")  # each child has a one in four risk
    assert marked(couple, FATHER1="0/0", MOTHER="0/1")

    # A second sample of the mother is no second carrier.
    twice = _members(("MOTHER", "unaffected"), ("MOTHER2", "unaffected"))
    twice.members[0].same_individual_as, twice.members[1].same_individual_as = ["MOTHER2"], ["MOTHER"]
    assert marked(twice, MOTHER="0/1", MOTHER2="0/1")

    # Affected siblings, who each have the disease from what they carry themselves, hold one copy.
    siblings = _members(("PROBAND", "affected"), ("SIBLING", "affected"), ("MOTHER", "unaffected"))
    assert marked(siblings, PROBAND="0/1", SIBLING="0/1", MOTHER="0/1")

    unread = Unavailable(unavailable="The members could not be read.")
    assert not marked(unread, FATHER1="0/1", MOTHER="0/1")


def test_a_gene_is_recessive_when_all_its_curated_diseases_are(monkeypatch: pytest.MonkeyPatch) -> None:
    async def links(_session: Any, *, symbols: list[str]) -> list[Any]:
        modes = {"SYNG1": ["AR"], "SYNG2": ["AD", "AR"], "SYNG3": []}
        return [
            SimpleNamespace(symbol=symbol, inheritance=[SimpleNamespace(mode=mode) for mode in modes[symbol]])
            for symbol in symbols
        ]

    monkeypatch.setattr(listing, "list_gene_disease_links", links)
    genes = asyncio.run(listing._recessive_genes(None, {"SYNG1", "SYNG2", "SYNG3"}))  # type: ignore[arg-type]
    assert genes == {"SYNG1"}
