from pathlib import Path
import sys


BACKEND_DIR = Path(__file__).resolve().parents[1]

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _managed_files_in_tmp(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit test that stores a managed copy (the manifest an import keeps, an uploaded file)
    writes it under a temporary folder, never into the repository's ``data/``."""
    if {"e2e", "integration"} & set(Path(str(request.node.fspath)).parts):
        return
    from backend.app.services import raw_import_files_pg

    monkeypatch.setattr(raw_import_files_pg, "DATA_DIR", tmp_path_factory.mktemp("managed-data"))


@pytest.fixture(autouse=True)
def _variant_carrier_summary_left_alone(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit test of a writer of a family's variant rows talks to no ClickHouse: the hook
    that first takes the family's contribution out of the Variant Explorer's carrier summary
    does nothing. The summary's own tests (``test_variant_carrier_summary.py``) call it."""
    path = Path(str(request.node.fspath))
    if {"e2e", "integration"} & set(path.parts) or path.name == "test_variant_carrier_summary.py":
        return
    from backend.app.services import clickhouse_variant_ddl

    async def left_alone(*_args: object, **_kwargs: object) -> None:
        return None

    # Some tests import the backend as ``app`` (the backend folder on sys.path): the same
    # module under a second name.
    modules = [clickhouse_variant_ddl] + [
        sys.modules[name]
        for name in ("app.services.clickhouse_variant_ddl",)
        if name in sys.modules
    ]
    for module in modules:
        monkeypatch.setattr(module, "detach_family_variant_carriers", left_alone)


@pytest.fixture(autouse=True)
def _one_of_two_alleles_left_alone(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A unit test that builds a family's small-variant page reads no gene curation from Postgres:
    the step that labels one of two alleles does nothing. The label's own tests
    (``test_one_of_two_alleles.py``) call it."""
    if {"e2e", "integration"} & set(Path(str(request.node.fspath)).parts):
        return
    from backend.app.services import clickhouse_family_variants

    async def left_alone(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(clickhouse_family_variants, "attach_one_of_two_alleles", left_alone)


@pytest.fixture(autouse=True)
def _no_kept_called_samples() -> None:
    """Every test starts with no members-without-calls answer kept from another
    (``small_variant_called_samples``): tests share a family and a data version."""
    from backend.app.services import small_variant_called_samples

    modules = [small_variant_called_samples] + [
        sys.modules[name] for name in ("app.services.small_variant_called_samples",) if name in sys.modules
    ]
    for module in modules:
        module.forget_called_samples()


@pytest.fixture(autouse=True)
def _no_kept_signout_checks() -> None:
    """Every test starts with no sign-out check kept from another (``signout_check._KEPT_CHECKS``):
    tests share a family and input versions."""
    from backend.app.services import signout_check

    modules = [signout_check] + [sys.modules[name] for name in ("app.services.signout_check",) if name in sys.modules]
    for module in modules:
        module.forget_kept_checks()


@pytest.fixture(autouse=True)
def _no_kept_nipt_lists() -> None:
    """Every test starts with no NIPT list kept from another (``nipt_service._KEPT_LISTS``):
    tests share a family, a search and a data version."""
    from backend.app.services import nipt_service

    modules = [nipt_service] + [sys.modules[name] for name in ("app.services.nipt_service",) if name in sys.modules]
    for module in modules:
        module._KEPT_LISTS.clear()
