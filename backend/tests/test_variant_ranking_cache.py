from __future__ import annotations

import asyncio
import json
import types
from datetime import date

from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisScope
from backend.app.services import variant_ranking_cache as vrc
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.sv_second_hit_partners import SecondHitReading, SecondHitSv
from backend.tests._second_hit_fakes import NO_SVS, in_gene, indexed_sv, sv_call


def _context():
    return types.SimpleNamespace(
        assembly_name="GRCh38",
        family_uuid="u1",
        scope=WHOLE_FAMILY_SCOPE,
        affected_sample_names=["S1"],
        sample_rows=[],
        relationship_rows=[],
    )


def _patch_db(monkeypatch):
    async def _ped(session, context):
        return {"structure_hash": "ped-1"}

    async def _panel(session, panel_id):
        return "1:2026-06-08" if panel_id else None

    async def _monarch(session):
        return "2026-06-08"

    async def _refs(session, context):
        return dict(REFERENCE_VERSIONS)

    monkeypatch.setattr(vrc, "_pedigree_signature", _ped)
    monkeypatch.setattr(vrc, "_panel_version", _panel)
    monkeypatch.setattr(vrc, "_monarch_release", _monarch)
    monkeypatch.setattr(vrc, "_reference_versions", _refs)


REFERENCE_VERSIONS = {
    "hpo_release": "2026-04-01",
    "hpo_imported_at": "2026-04-02T08:00:00+00:00",
    "gene_info_updated_at": "2026-06-08T10:00:00",
}


def _default_filters(**overrides):
    base = dict(page=1, page_size=100, panel_id="p1", impact=["HIGH", "MODERATE"])
    base.update(overrides)
    return SmallVariantQueryFilters(**base)


def _hash(monkeypatch, *, filters=None, hpo=(), rev=None, exc=None, active=False, data="1:1", second_hits=NO_SVS):
    """The exact cache key (``inputs_hash``)."""
    _patch_db(monkeypatch)
    inputs_hash, _base_hash = asyncio.run(
        vrc.compute_ranking_hashes(
            None,
            context=_context(),
            filters=filters or _default_filters(),
            patient_terms=list(hpo),
            variant_data_version=data,
            review_variant_ids=rev,
            excluded_review_variant_ids=exc,
            include_review_filter_active=active,
            second_hits=second_hits,
        )
    )
    return inputs_hash


def _counted(*calls, not_counted=None, end=2_000) -> SecondHitSv:
    record = indexed_sv("DEL", 1_000, end, *(calls or (sv_call("PROBAND"),)), variant_key=1).record
    return SecondHitSv(record, in_gene(2), "loss", None, damages_gene=True, not_counted=not_counted)


def test_the_key_covers_the_svs_that_count_as_a_second_hit(monkeypatch) -> None:
    # They decide the pairs with an SV and so the order; an SV that does not count decides nothing.
    def key(*svs, **fields):
        return _hash(monkeypatch, second_hits=SecondHitReading({"GENEA": list(svs)} if svs else {}, **fields))

    counted = key(_counted())
    assert key(_counted()) == counted
    assert key(_counted(not_counted="too common")) == key()
    # Another SV, another call of a member, its place in another gene, or SVs that were not read.
    others = [
        key(),
        key(_counted(end=2_001)),
        key(_counted(sv_call("PROBAND"), sv_call("MOTHER"))),
        _hash(monkeypatch, second_hits=SecondHitReading({"GENEB": [_counted()]})),
        key(unavailable=True),
    ]
    assert len({counted, *others}) == 6
    # The ranking of a broader panel is reused on the same SVs only.
    bases = {
        _hashes(monkeypatch, filters=_default_filters(), second_hits=SecondHitReading(svs))[1]
        for svs in ({}, {"GENEA": [_counted()]})
    }
    assert len(bases) == 2


def test_canonical_filters_drops_pagination() -> None:
    cf = vrc.canonical_filters(SmallVariantQueryFilters(page=3, page_size=50, impact=["HIGH"]))
    assert "page" not in cf and "page_size" not in cf
    assert cf["impact"] == ["HIGH"]


def test_the_filters_a_ranking_stores_are_json_with_cogas_clinvar_release(monkeypatch) -> None:
    # A ranked list with a ClinVar release stores its filters in the ranking's provenance
    # (jsonb): the release's date is written as its ISO text, and the key is the one a date
    # gave (the hash writes a date as that text).
    released = _default_filters(clinvar_coga_release=date(2026, 11, 22))
    stored = json.loads(json.dumps(vrc.canonical_filters(released)))
    assert stored["clinvar_coga_release"] == "2026-11-22"
    executed: list[dict] = []

    class _Session:
        async def execute(self, statement, params=None):
            executed.append(params or {})

        async def commit(self) -> None:
            return None

    asyncio.run(
        vrc.store_ranking(
            _Session(),  # type: ignore[arg-type]
            family_uuid="00000000-0000-4000-8000-0000000000f1",
            inputs_hash="a" * 64,
            variant_data_version="1:111",
            total=0,
            total_is_estimated=False,
            ranking_truncated=False,
            ranking=[],
            provenance={"filters": vrc.canonical_filters(released)},
        )
    )
    assert json.loads(executed[0]["provenance"])["filters"]["clinvar_coga_release"] == "2026-11-22"
    as_text = _default_filters(clinvar_coga_release="2026-11-22")  # type: ignore[arg-type]
    assert _hash(monkeypatch, filters=released) == _hash(monkeypatch, filters=as_text)


def test_a_ranking_computed_while_the_familys_rows_are_written_is_not_stored() -> None:
    # Between the bumps that begin and end a write, each read of the family's data version is
    # a value of its own: no later read gives the ranking's key, and a ranking of rows half
    # written must not be served. A settled version, or the assembly's (no version), stores.
    executed: list[dict] = []

    class _Session:
        async def execute(self, statement, params=None):
            executed.append(params or {})

        async def commit(self) -> None:
            return None

    def store(version: str | None) -> None:
        asyncio.run(
            vrc.store_ranking(
                _Session(),  # type: ignore[arg-type]
                family_uuid="00000000-0000-4000-8000-0000000000f1",
                inputs_hash="a" * 64,
                variant_data_version=version,
                total=0,
                total_is_estimated=False,
                ranking_truncated=False,
                ranking=[],
            )
        )

    store("3:99:being-written:" + "0" * 16)
    assert executed == []
    store("4:120")
    store(None)
    assert [params["inputs_hash"] for params in executed if "inputs_hash" in params] == ["a" * 64] * 2


def test_hash_is_stable_and_hpo_order_independent(monkeypatch) -> None:
    h1 = _hash(monkeypatch, hpo=["HP:0000001", "HP:0000002"])
    h2 = _hash(monkeypatch, hpo=["HP:0000002", "HP:0000001"])
    assert h1 == h2
    assert len(h1) == 64


def test_hash_changes_when_hpo_changes(monkeypatch) -> None:
    assert _hash(monkeypatch, hpo=["HP:0000001"]) != _hash(
        monkeypatch, hpo=["HP:0000001", "HP:0000002"]
    )


def test_hash_changes_when_filters_change(monkeypatch) -> None:
    assert _hash(monkeypatch, filters=_default_filters(impact=["HIGH"])) != _hash(
        monkeypatch, filters=_default_filters(impact=["HIGH", "MODERATE"])
    )


def test_hash_changes_with_review_filter(monkeypatch) -> None:
    # A review-tag-filtered prioritised query must not collide with the unfiltered view.
    assert _hash(monkeypatch, rev=["1-1-A-G"], active=True) != _hash(
        monkeypatch, rev=None, active=False
    )
    # Excluded variants are part of the family state and change the ranking.
    assert _hash(monkeypatch, exc=["2-2-C-T"]) != _hash(monkeypatch, exc=None)


def test_hash_changes_when_the_family_variant_data_changes(monkeypatch) -> None:
    # An insert/delete/re-import moves the storage-level data version, whichever
    # code path made it — the ranking over the old variants must not be served.
    assert _hash(monkeypatch, data="1:111") != _hash(monkeypatch, data="2:222")
    assert _hash(monkeypatch, data="0:0") != _hash(monkeypatch, data="1:111")


def test_hash_changes_when_scoring_reference_data_changes(monkeypatch) -> None:
    before = _hash(monkeypatch)
    monkeypatch.setitem(REFERENCE_VERSIONS, "hpo_release", "2026-09-01")
    after_hpo = _hash(monkeypatch)
    monkeypatch.setitem(REFERENCE_VERSIONS, "gene_info_updated_at", "2026-09-28T09:00:00")
    after_gene_info = _hash(monkeypatch)
    assert len({before, after_hpo, after_gene_info}) == 3


def test_hash_changes_when_the_ontology_is_imported_again(monkeypatch) -> None:
    # The same release imported again is another import of the ontology: the rankings
    # computed on the earlier import are not served on it.
    first = _hash(monkeypatch)
    monkeypatch.setitem(REFERENCE_VERSIONS, "hpo_imported_at", "2026-10-01T08:00:00+00:00")
    assert _hash(monkeypatch) != first


def test_both_keys_cover_the_scoring_algorithm_version(monkeypatch) -> None:
    # A change of the scoring or ranking logic, or of which variants a filter keeps, comes with
    # another _ALGORITHM_VERSION: a ranking cached under one version is no hit under another,
    # exact or superset, over the same filters and data.
    current = _hashes(monkeypatch, filters=_default_filters())
    monkeypatch.setattr(vrc, "_ALGORITHM_VERSION", f"{vrc._ALGORITHM_VERSION}-next")
    moved = _hashes(monkeypatch, filters=_default_filters())
    assert current[0] != moved[0] and current[1] != moved[1]


class _GeneInfoSession:
    """Answers the gene-constraint freshness lookup."""

    def __init__(self) -> None:
        self.params: list = []

    async def execute(self, statement, params=None):
        assert "FROM gene_info" in str(statement), str(statement)
        self.params.append(params)
        return types.SimpleNamespace(scalar=lambda: "2026-06-08T10:00:00")


def test_the_reference_versions_name_the_loaded_hpo_ontology(monkeypatch) -> None:
    # The same reader as the signed record and the admin summary: the release of the
    # latest import, and when it was imported. `max(release_version)` named a release no
    # longer loaded after a downgrade, and could not tell apart two imports without one.
    imported_at = "2026-09-01T08:00:00+00:00"

    async def _loaded(session):
        return {"release_version": "hp/releases/2026-06-06", "release_date": None, "imported_at": imported_at}

    async def _penetrance_list(session):
        return {"id": "list-1"}

    monkeypatch.setattr(vrc, "get_loaded_hpo_release", _loaded)
    monkeypatch.setattr(vrc, "current_gene_penetrance_list", _penetrance_list)
    session = _GeneInfoSession()
    context = types.SimpleNamespace(assembly_id="a1")
    assert asyncio.run(vrc._reference_versions(session, context)) == {
        "hpo_release": "hp/releases/2026-06-06",
        "hpo_imported_at": imported_at,
        "gene_info_updated_at": "2026-06-08T10:00:00",
        # The segregation weight reads the current list of genes known for incomplete
        # penetrance: a new list reorders the ranking.
        "gene_penetrance_list": "list-1",
    }
    assert session.params == [{"assembly_id": "a1"}]

    async def _none_loaded(session):
        return None

    monkeypatch.setattr(vrc, "get_loaded_hpo_release", _none_loaded)
    monkeypatch.setattr(vrc, "current_gene_penetrance_list", _none_loaded)
    assert asyncio.run(vrc._reference_versions(_GeneInfoSession(), context)) == {
        "hpo_release": None,
        "hpo_imported_at": None,
        "gene_info_updated_at": "2026-06-08T10:00:00",
        "gene_penetrance_list": None,
    }


def _hashes(monkeypatch, *, filters, data="1:1", **scope):
    _patch_db(monkeypatch)
    return asyncio.run(
        vrc.compute_ranking_hashes(
            None,
            context=_context(),
            filters=filters,
            patient_terms=[],
            variant_data_version=data,
            **{"second_hits": NO_SVS, **scope},
        )
    )


def test_base_hash_covers_the_variant_data_version(monkeypatch) -> None:
    # The superset (base_hash) path must not serve a sub-panel from a ranking computed
    # over different variant data either.
    _, base_old = _hashes(monkeypatch, filters=_default_filters(), data="1:111")
    _, base_new = _hashes(monkeypatch, filters=_default_filters(), data="2:222")
    assert base_old != base_new


def test_base_hash_is_panel_independent(monkeypatch) -> None:
    # Two different panels over the same other inputs share a base_hash (so one can serve
    # the other from a superset) but get distinct exact hashes.
    inputs_a, base_a = _hashes(monkeypatch, filters=_default_filters(panel_id="panel-a"))
    inputs_b, base_b = _hashes(monkeypatch, filters=_default_filters(panel_id="panel-b"))
    assert base_a == base_b
    assert inputs_a != inputs_b


def test_base_hash_changes_with_a_non_panel_filter(monkeypatch) -> None:
    _, base_a = _hashes(monkeypatch, filters=_default_filters(panel_id="p", impact=["HIGH"]))
    _, base_b = _hashes(
        monkeypatch, filters=_default_filters(panel_id="p", impact=["HIGH", "MODERATE"])
    )
    assert base_a != base_b


def _members(genes=(), regions=()):
    return PanelFilterConstraints(
        genes=tuple(genes),
        regions=tuple(Region(chr=chrom, start=start, end=end) for chrom, start, end in regions),
    )


def test_the_panel_members_digest_ignores_order_and_is_none_without_a_panel() -> None:
    # The gene loci come from the gene reference in no fixed order; the same members read
    # in another order, or twice, are the same panel.
    digest = vrc.panel_members_digest(_members(["GENE1", "GENE2"], [("1", 10, 20), ("2", 5, 9)]))
    assert digest == vrc.panel_members_digest(
        _members(["GENE2", "GENE1", "GENE1"], [("2", 5, 9), ("1", 10, 20), ("1", 10, 20)])
    )
    assert digest is not None and len(digest) == 64
    assert vrc.panel_members_digest(PanelFilterConstraints()) is None
    assert vrc.panel_members_digest(None) is None


def test_the_panel_members_digest_moves_with_a_gene_or_a_region() -> None:
    digest = vrc.panel_members_digest(_members(["GENE1"], [("1", 10, 20)]))
    assert vrc.panel_members_digest(_members(["GENE1", "GENE2"], [("1", 10, 20)])) != digest
    assert vrc.panel_members_digest(_members(["GENE1"], [("1", 10, 30)])) != digest
    assert vrc.panel_members_digest(_members(["GENE1"], [("1", 10, 20), ("1", 50, 60)])) != digest


def test_the_exact_key_covers_the_panel_members_and_the_base_key_leaves_them_out(monkeypatch) -> None:
    # One panel version, other members: a gene-reference reload moved one of its genes, or
    # an edit landed between the read of its genes and the read of its version.
    inputs_a, base_a = _hashes(monkeypatch, filters=_default_filters(), panel_members="members-a")
    inputs_b, base_b = _hashes(monkeypatch, filters=_default_filters(), panel_members="members-b")
    assert inputs_a != inputs_b
    # The base key leaves the panel out, so a broader ranking can serve a narrower panel.
    assert base_a == base_b


def test_both_keys_cover_the_regions_and_genes_the_query_applied(monkeypatch) -> None:
    # The regions the query keeps to are in both keys as the query applied them: the same
    # filters over other regions are another key. (A gene filter adds no regions: it keeps
    # the variants annotated with the gene.)
    kept_to = _default_filters(intervals="1:1000-2000")
    before = _hashes(monkeypatch, filters=kept_to, include_regions=[Region(chr="1", start=1000, end=2000)])
    moved = _hashes(monkeypatch, filters=kept_to, include_regions=[Region(chr="1", start=1000, end=3000)])
    assert before[0] != moved[0] and before[1] != moved[1]
    # The same regions read in another order are the same keys.
    two = [Region(chr="1", start=1000, end=2000), Region(chr="1", start=5000, end=6000)]
    assert _hashes(monkeypatch, filters=kept_to, include_regions=two) == _hashes(
        monkeypatch, filters=kept_to, include_regions=list(reversed(two))
    )

    # What the query left out counts too: a ranking computed without the excluded gene's
    # loci or name applied is not one with them.
    excluded = _default_filters(exclude_gene="GENE2")
    applied = _hashes(
        monkeypatch,
        filters=excluded,
        exclude_gene_regions=[Region(chr="1", start=3000, end=4000)],
        exclude_gene_terms=["GENE2"],
    )
    for other in (
        _hashes(monkeypatch, filters=excluded, exclude_gene_terms=["GENE2"]),
        _hashes(monkeypatch, filters=excluded, exclude_gene_regions=[Region(chr="1", start=3000, end=4000)]),
        _hashes(
            monkeypatch,
            filters=excluded,
            exclude_regions=[Region(chr="1", start=3000, end=4000)],
            exclude_gene_terms=["GENE2"],
        ),
    ):
        assert other[0] != applied[0] and other[1] != applied[1]


def test_both_keys_cover_the_inheritance_mode_and_carrier_screening(monkeypatch) -> None:
    # What a ranked search keeps depends on its inheritance mode (pairing) and on
    # expanded carrier screening (the couple's genes), so no ranking of one search serves
    # another, exactly or narrowed to a sub-panel.
    searches = [
        {},
        {"inheritance": "compound_het"},
        {"inheritance": "recessive"},
        {"inheritance": "recessive_homozygous"},
        {"inheritance": "de_novo_dominant"},
        {"inheritance": "x_linked"},
        {"expanded_carrier_screening": True},
        {"expanded_carrier_screening": True, "inheritance": "compound_het"},
    ]
    keys = [_hashes(monkeypatch, filters=_default_filters(**search)) for search in searches]
    assert len({inputs_hash for inputs_hash, _base in keys}) == len(searches)
    assert len({base_hash for _inputs, base_hash in keys}) == len(searches)


class _NoStructureVersionSession:
    """A session the pedigree signature must not ask: it reads the loaded context alone."""

    async def execute(self, statement, params=None):
        raise AssertionError(f"the pedigree signature read the database: {statement}")


def test_the_pedigree_read_from_the_context_covers_each_members_sex() -> None:
    # The structure hash covers each member's sex; the fallback did not. The X-linked rules
    # read it: the segregation of a son's hemizygous call.
    def context(sex: str):
        return types.SimpleNamespace(
            family_uuid="u1",
            scope=WHOLE_FAMILY_SCOPE,
            affected_sample_names=[],
            sample_rows=[
                {"sample_id": "PARTNER1", "role": "mother", "sex": sex},
                {"sample_id": "PARTNER2", "role": "father", "sex": "male"},
            ],
            relationship_rows=[],
        )

    session = _NoStructureVersionSession()
    female = asyncio.run(vrc._pedigree_signature(session, context("female")))
    unknown = asyncio.run(vrc._pedigree_signature(session, context("")))
    assert female != unknown
    assert asyncio.run(vrc._pedigree_signature(session, context("female"))) == female


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(all=lambda: []))


def test_a_panel_that_is_gone_or_no_panel_id_has_no_version() -> None:
    # A cached ranking keyed on a deleted panel's version must not match a panel of none.
    class _PanelRows:
        def __init__(self, row) -> None:
            self.row = row
            self.params: list = []

        async def execute(self, statement, params=None):
            self.params.append(params)
            return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(first=lambda: self.row))

    panel_id = "0b5e1c1e-0000-4000-8000-000000000001"
    gone = _PanelRows(None)
    assert asyncio.run(vrc._panel_version(gone, panel_id)) is None
    assert gone.params == [{"id": panel_id}]
    imported = _PanelRows({"version": 3, "external_version": "2.1"})
    assert asyncio.run(vrc._panel_version(imported, panel_id.upper())) == "3:2.1"
    assert asyncio.run(vrc._panel_version(_PanelRows({"version": 2, "external_version": None}), panel_id)) == "2:"
    # An id that is no UUID is no panel: the database is not asked.
    unasked = _PanelRows({"version": 1, "external_version": None})
    assert asyncio.run(vrc._panel_version(unasked, "panel-1")) is None
    assert unasked.params == []


def test_superset_candidates_carry_what_their_panel_held() -> None:
    # The superset path compares a row's record of its panel with the panel as it is now.
    session = _RecordingSession()
    assert asyncio.run(vrc.find_superset_candidates(session, family_uuid="f", base_hash="b")) == []
    assert "provenance" in session.statements[0]


def test_the_pedigree_signed_is_the_contexts_never_the_latest_structure_hash() -> None:
    # The ranking is computed on the pedigree the context loaded, and the key signs that
    # pedigree: the family's latest structure hash, read after it, could store a ranking
    # computed on the old pedigree under the new pedigree's key when an edit committed in
    # between. Two contexts that differ in an affected status sign differently whatever the
    # database's latest version says, and the database is not asked.
    def context(affected: list[str]):
        return types.SimpleNamespace(
            family_uuid="u1",
            scope=WHOLE_FAMILY_SCOPE,
            affected_sample_names=affected,
            sample_rows=[
                {"sample_id": "S1", "role": "proband", "sex": "male", "affected": "S1" in affected},
                {"sample_id": "S2", "role": "mother", "sex": "female", "affected": "S2" in affected},
            ],
            relationship_rows=[{"parent": "S2", "child": "S1", "relationship": "mother"}],
        )

    session = _NoStructureVersionSession()
    before = asyncio.run(vrc._pedigree_signature(session, context(["S1"])))
    after = asyncio.run(vrc._pedigree_signature(session, context(["S1", "S2"])))
    assert before != after
    assert "structure_hash" not in before


def test_superset_candidates_are_read_without_their_rankings() -> None:
    # The candidates are read without their rankings; the caller reads the ranking of the
    # one whose panel passes.
    session = _RecordingSession()
    asyncio.run(vrc.find_superset_candidates(session, family_uuid="f", base_hash="b"))
    columns = session.statements[0].split("SELECT", 1)[1].split("FROM", 1)[0]
    assert "ranking" not in {column.strip() for column in columns.split(",")}
    assert "inputs_hash" in columns and "provenance" in columns


def test_a_ranking_of_one_analysis_is_never_served_for_another(monkeypatch) -> None:
    # Short-read and then long-read WGS of the same DNA, each with a callset of its own: the
    # same filters rank each analysis's own callset, under keys of their own, exact and superset.
    _patch_db(monkeypatch)

    def hashes(scope):
        context = _context()
        context.scope = scope
        return asyncio.run(
            vrc.compute_ranking_hashes(
                None,
                context=context,
                filters=_default_filters(),
                patient_terms=[],
                variant_data_version="1:1",
                second_hits=NO_SVS,
            )
        )

    short_read = AnalysisScope(analysis="short_read_wgs", left_out={"small_variants": frozenset({"deepvariant"})})
    long_read = AnalysisScope(analysis="long_read_wgs", left_out={"small_variants": frozenset({"haplotypecaller"})})
    (exact_sr, base_sr), (exact_lr, base_lr) = hashes(short_read), hashes(long_read)
    assert exact_sr != exact_lr and base_sr != base_lr
    assert hashes(short_read) == (exact_sr, base_sr)
