from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.services.auth_rate_limit_pg import (
    clear_login_failures,
    get_login_throttle_state,
    get_signup_throttle_state,
    record_failed_login,
    record_signup_attempt,
)


class _FakeResult:
    def __init__(self, mapping=None, scalar=None) -> None:
        self._mapping = mapping
        self._scalar = scalar

    def mappings(self):
        return self

    def first(self):
        return self._mapping

    def scalar_one_or_none(self):
        return self._scalar


class _FakeSession:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, object]] = {}
        self.statements: list[str] = []

    async def execute(self, query, params):
        sql = str(query)
        self.statements.append(sql)
        if "DELETE FROM auth_login_attempts" in sql and "last_failure_at < :window_start" in sql:
            assert "FOR UPDATE SKIP LOCKED" in sql
            for key, row in list(self.rows.items()):
                failed, locked = row["last_failure_at"], row["locked_until"]
                if failed is not None and failed < params["window_start"] and (
                    locked is None or locked <= params["now"]
                ):
                    del self.rows[key]
            return _FakeResult()
        key = (params["scope_type"], params["scope_value"])
        if "SELECT locked_until" in sql:
            row = self.rows.get(key)
            return _FakeResult(scalar=row.get("locked_until") if row is not None else None)
        if "SELECT failure_count, last_failure_at" in sql:
            return _FakeResult(mapping=self.rows.get(key))
        if "INSERT INTO auth_login_attempts" in sql:
            assert "ON CONFLICT (scope_type, scope_value)" in sql
            assert "auth_login_attempts.failure_count" in sql
            existing = self.rows.get(key)
            now = params["now"]
            if (
                existing is None
                or existing.get("last_failure_at") is None
                or existing["last_failure_at"] < params["attempt_window_start"]
            ):
                count = 1
            else:
                count = max(int(existing["failure_count"]), 0) + 1
            if count < params["threshold"]:
                locked_until = None
            else:
                exponent = min(count - params["threshold"], 30)
                backoff = min(
                    params["base_backoff_seconds"] * (2**exponent),
                    params["max_backoff_seconds"],
                )
                locked_until = now + timedelta(seconds=backoff)
            self.rows[key] = {
                "failure_count": count,
                "last_failure_at": now,
                "locked_until": locked_until,
            }
            return _FakeResult(mapping={"failure_count": count, "locked_until": locked_until})
        if "DELETE FROM auth_login_attempts" in sql:
            self.rows.pop(key, None)
            return _FakeResult()
        raise AssertionError(f"Unexpected SQL: {sql}")


@pytest.mark.asyncio
async def test_record_failed_login_applies_backoff_after_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "login_rate_limit_threshold", 3)
    monkeypatch.setattr(settings, "login_rate_limit_base_backoff_seconds", 10)
    monkeypatch.setattr(settings, "login_rate_limit_max_backoff_seconds", 60)
    monkeypatch.setattr(settings, "login_rate_limit_window_seconds", 900)

    assert await record_failed_login(session, email="user@example.com", remote_ip=None, now=now) is None
    assert await record_failed_login(session, email="user@example.com", remote_ip=None, now=now) is None

    state = await record_failed_login(session, email="user@example.com", remote_ip=None, now=now)

    assert state is not None
    assert state.retry_after_seconds == 10
    assert session.rows[("email", "user@example.com")]["failure_count"] == 3

    next_state = await record_failed_login(session, email="user@example.com", remote_ip=None, now=now)

    assert next_state is not None
    assert next_state.retry_after_seconds == 20

    # It doubles with each failure, up to its ceiling.
    waits = []
    for _ in range(3):
        state = await record_failed_login(session, email="user@example.com", remote_ip=None, now=now)
        waits.append(state.retry_after_seconds if state is not None else 0)
    assert waits == [40, 60, 60]


@pytest.mark.asyncio
async def test_get_login_throttle_state_returns_active_lockout() -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    session.rows[("email", "user@example.com")] = {
        "failure_count": 5,
        "last_failure_at": now,
        "locked_until": now + timedelta(seconds=45),
    }

    state = await get_login_throttle_state(
        session,
        email="user@example.com",
        remote_ip=None,
        now=now,
    )

    assert state is not None
    assert state.retry_after_seconds == 45


@pytest.mark.asyncio
async def test_clear_login_failures_removes_email_and_ip_scopes() -> None:
    session = _FakeSession()
    session.rows[("email", "user@example.com")] = {
        "failure_count": 2,
        "last_failure_at": None,
        "locked_until": None,
    }
    session.rows[("remote_ip", "127.0.0.1")] = {
        "failure_count": 2,
        "last_failure_at": None,
        "locked_until": None,
    }

    await clear_login_failures(
        session,
        email="user@example.com",
        remote_ip="127.0.0.1",
    )

    assert session.rows == {}


@pytest.mark.asyncio
async def test_record_signup_attempt_throttles_per_ip_after_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(settings, "login_rate_limit_threshold", 3)
    monkeypatch.setattr(settings, "login_rate_limit_base_backoff_seconds", 10)
    monkeypatch.setattr(settings, "login_rate_limit_max_backoff_seconds", 60)
    monkeypatch.setattr(settings, "login_rate_limit_window_seconds", 900)

    assert await record_signup_attempt(session, remote_ip="203.0.113.5", now=now) is None
    assert await record_signup_attempt(session, remote_ip="203.0.113.5", now=now) is None

    state = await record_signup_attempt(session, remote_ip="203.0.113.5", now=now)

    assert state is not None
    assert state.retry_after_seconds == 10
    # Tracked under an independent signup_ip scope, not the login email/remote_ip bucket.
    assert session.rows[("signup_ip", "203.0.113.5")]["failure_count"] == 3
    assert ("remote_ip", "203.0.113.5") not in session.rows
    assert ("email", "203.0.113.5") not in session.rows


@pytest.mark.asyncio
async def test_get_signup_throttle_state_returns_active_lockout() -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    session.rows[("signup_ip", "203.0.113.5")] = {
        "failure_count": 5,
        "last_failure_at": now,
        "locked_until": now + timedelta(seconds=30),
    }

    state = await get_signup_throttle_state(session, remote_ip="203.0.113.5", now=now)

    assert state is not None
    assert state.retry_after_seconds == 30


@pytest.mark.asyncio
async def test_signup_throttle_is_noop_without_remote_ip() -> None:
    session = _FakeSession()

    assert await record_signup_attempt(session, remote_ip=None) is None
    assert await get_signup_throttle_state(session, remote_ip=None) is None
    assert session.rows == {}


def _backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "login_rate_limit_threshold", 3)
    monkeypatch.setattr(settings, "login_rate_limit_base_backoff_seconds", 10)
    monkeypatch.setattr(settings, "login_rate_limit_max_backoff_seconds", 60)
    monkeypatch.setattr(settings, "login_rate_limit_window_seconds", 900)


@pytest.mark.asyncio
async def test_a_failure_older_than_the_window_starts_the_count_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _backoff(monkeypatch)
    session = _FakeSession()
    then = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    session.rows[("email", "user@example.com")] = {"failure_count": 9, "last_failure_at": then, "locked_until": None}

    state = await record_failed_login(session, email="user@example.com", remote_ip=None, now=then + timedelta(seconds=901))

    assert state is None
    assert session.rows[("email", "user@example.com")]["failure_count"] == 1


@pytest.mark.asyncio
async def test_a_lock_that_has_run_out_no_longer_throttles() -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    session.rows[("email", "user@example.com")] = {"failure_count": 5, "last_failure_at": now, "locked_until": now}

    assert await get_login_throttle_state(session, email="user@example.com", remote_ip=None, now=now) is None
    # An address nobody failed to sign in with, from an address never refused, is not throttled.
    assert await get_login_throttle_state(session, email="other@example.com", remote_ip="203.0.113.5", now=now) is None


@pytest.mark.asyncio
async def test_the_longer_of_the_address_and_the_ip_lock_decides() -> None:
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    for scope, seconds in ((("email", "user@example.com"), 30), (("remote_ip", "203.0.113.5"), 90)):
        session.rows[scope] = {"failure_count": 5, "last_failure_at": now, "locked_until": now + timedelta(seconds=seconds)}

    # The address as typed: trimmed and in lower case, as it was recorded.
    by_ip = await get_login_throttle_state(session, email=" User@Example.com ", remote_ip="203.0.113.5", now=now)
    other_ip = await get_login_throttle_state(session, email="user@example.com", remote_ip="198.51.100.7", now=now)

    assert by_ip is not None and by_ip.retry_after_seconds == 90
    assert other_ip is not None and other_ip.retry_after_seconds == 30


@pytest.mark.asyncio
async def test_a_failure_removes_the_rows_that_count_for_nothing_any_more(monkeypatch: pytest.MonkeyPatch) -> None:
    _backoff(monkeypatch)
    session = _FakeSession()
    now = datetime(2026, 5, 12, 8, 0, tzinfo=timezone.utc)
    old = now - timedelta(seconds=901)
    session.rows = {
        # Older than the window and not locked: gone, whatever its scope.
        ("email", "gone@example.com"): {"failure_count": 2, "last_failure_at": old, "locked_until": None},
        ("signup_ip", "198.51.100.7"): {"failure_count": 4, "last_failure_at": old, "locked_until": now},
        # Still locked, at the edge of the window or inside it: kept.
        ("cas_ip", "198.51.100.8"): {"failure_count": 9, "last_failure_at": old, "locked_until": now + timedelta(seconds=1)},
        ("email", "edge@example.com"): {"failure_count": 1, "last_failure_at": now - timedelta(seconds=900), "locked_until": None},
        ("remote_ip", "198.51.100.9"): {"failure_count": 2, "last_failure_at": now, "locked_until": None},
    }

    await record_failed_login(session, email="user@example.com", remote_ip=None, now=now)

    assert set(session.rows) == {
        ("cas_ip", "198.51.100.8"),
        ("email", "edge@example.com"),
        ("remote_ip", "198.51.100.9"),
        ("email", "user@example.com"),
    }
    # The removal is the last statement: after it the transaction waits on no other row.
    assert "last_failure_at < :window_start" in session.statements[-1]
    assert sum("last_failure_at < :window_start" in sql for sql in session.statements) == 1
    # The rows kept are as they were.
    assert session.rows[("cas_ip", "198.51.100.8")]["failure_count"] == 9
    assert session.rows[("email", "edge@example.com")]["failure_count"] == 1
