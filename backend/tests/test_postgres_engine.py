from __future__ import annotations

import pytest

from backend.app.core import postgres as pg


@pytest.fixture
def captured_engine(monkeypatch):
    """Capture create_async_engine args and reset module state around the test."""
    captured: dict = {}

    def fake_create_async_engine(url, **kwargs):
        captured["url"] = str(url)
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(pg, "_engine", None)
    monkeypatch.setattr(pg, "_sessionmaker", None)
    monkeypatch.setattr(pg, "create_async_engine", fake_create_async_engine)
    monkeypatch.setattr(pg, "async_sessionmaker", lambda *a, **k: object())
    return captured


def test_engine_uses_cloud_sql_connector_when_enabled(monkeypatch, captured_engine):
    monkeypatch.setattr(pg.settings, "postgres_use_cloud_sql_connector", True)
    monkeypatch.setattr(pg.settings, "postgres_instance_connection_name", "proj:eu-west1:coga")

    pg.get_postgres_engine()

    assert captured_engine["url"].startswith("postgresql+asyncpg")
    assert captured_engine.get("async_creator") is pg._cloud_sql_connect
    # The connector supplies TLS; no direct DSN connect_args (sslmode) in this mode.
    assert "connect_args" not in captured_engine


@pytest.mark.parametrize(("sslmode", "connect_args"), [("verify-full", {"ssl": "verify-full"}), ("disable", {})])
def test_engine_uses_dsn_when_connector_disabled(monkeypatch, captured_engine, sslmode, connect_args):
    monkeypatch.setattr(pg.settings, "postgres_use_cloud_sql_connector", False)
    monkeypatch.setattr(pg.settings, "postgres_sslmode", sslmode)

    pg.get_postgres_engine()

    assert "async_creator" not in captured_engine
    # The DSN's host, and the libpq SSL mode passed to asyncpg as `ssl`, none when disabled.
    assert captured_engine["url"].startswith("postgresql+asyncpg://")
    assert f"@{pg.settings.postgres_host}:{pg.settings.postgres_port}/" in captured_engine["url"]
    assert captured_engine["connect_args"] == connect_args


@pytest.mark.parametrize("connector", [True, False])
def test_engine_receives_the_pool_settings(monkeypatch, captured_engine, connector):
    monkeypatch.setattr(pg.settings, "postgres_use_cloud_sql_connector", connector)
    monkeypatch.setattr(pg.settings, "postgres_instance_connection_name", "proj:eu-west1:coga")
    monkeypatch.setattr(pg.settings, "postgres_pool_size", 7)
    monkeypatch.setattr(pg.settings, "postgres_max_overflow", 3)
    monkeypatch.setattr(pg.settings, "postgres_pool_timeout", 12)
    monkeypatch.setattr(pg.settings, "postgres_pool_recycle", 1800)

    pg.get_postgres_engine()

    assert captured_engine["pool_size"] == 7
    assert captured_engine["max_overflow"] == 3
    assert captured_engine["pool_timeout"] == 12
    assert captured_engine["pool_recycle"] == 1800
    assert captured_engine["pool_pre_ping"] is True


def test_pool_defaults_equal_sqlalchemys():
    fields = type(pg.settings).model_fields
    assert fields["postgres_pool_size"].default == 5
    assert fields["postgres_max_overflow"].default == 10
    assert fields["postgres_pool_timeout"].default == 30
    assert fields["postgres_pool_recycle"].default == -1
