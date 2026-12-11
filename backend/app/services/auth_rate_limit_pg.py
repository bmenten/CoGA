from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings


@dataclass(slots=True)
class LoginThrottleState:
    retry_after_seconds: int
    blocked_until: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _normalize_remote_ip(remote_ip: str | None) -> str | None:
    if remote_ip is None:
        return None
    value = remote_ip.strip()
    return value or None


def _scope_rows(email: str, remote_ip: str | None) -> list[tuple[str, str]]:
    rows = [("email", _normalize_email(email))]
    normalized_ip = _normalize_remote_ip(remote_ip)
    if normalized_ip:
        rows.append(("remote_ip", normalized_ip))
    return rows


def _signup_scope_rows(remote_ip: str | None) -> list[tuple[str, str]]:
    # Signup is throttled per source IP only (an independent bucket from login):
    # email-scoping is useless against enumeration, where each request probes a
    # different address, so the IP rate is the effective control.
    normalized_ip = _normalize_remote_ip(remote_ip)
    return [("signup_ip", normalized_ip)] if normalized_ip else []


def _backoff_seconds(failure_count: int) -> int:
    threshold = settings.login_rate_limit_threshold
    if failure_count < threshold:
        return 0
    exponent = failure_count - threshold
    seconds = settings.login_rate_limit_base_backoff_seconds * (2**exponent)
    return min(seconds, settings.login_rate_limit_max_backoff_seconds)


async def _throttle_state_for_scopes(
    session: AsyncSession,
    *,
    scopes: list[tuple[str, str]],
    now: datetime | None = None,
) -> LoginThrottleState | None:
    current_time = now or _now()
    if not scopes:
        return None

    blocked_until: datetime | None = None
    for scope_type, scope_value in scopes:
        result = await session.execute(
            text(
                """
                SELECT locked_until
                FROM auth_login_attempts
                WHERE scope_type = :scope_type
                  AND scope_value = :scope_value
                """
            ),
            {"scope_type": scope_type, "scope_value": scope_value},
        )
        locked_until = result.scalar_one_or_none()
        if locked_until is None or locked_until <= current_time:
            continue
        if blocked_until is None or locked_until > blocked_until:
            blocked_until = locked_until

    if blocked_until is None:
        return None
    retry_after_seconds = max(int((blocked_until - current_time).total_seconds()), 1)
    return LoginThrottleState(
        retry_after_seconds=retry_after_seconds,
        blocked_until=blocked_until,
    )


# The rows that count for nothing any more: the last failure is older than the window (the
# next one starts the count again, _UPSERT_ATTEMPT_SQL) and no lock is running (it throttles
# nothing, _throttle_state_for_scopes). A row another transaction holds is left for a later
# failure, so this never waits on a sign-in under way. It is the last statement of a recorded
# failure: the rows it removes stay locked until the transaction ends, and a transaction that
# went on to write its own scopes while holding them could wait on one that waits on it.
_DELETE_EXPIRED_SQL = text(
    """
    DELETE FROM auth_login_attempts
    WHERE (scope_type, scope_value) IN (
        SELECT scope_type, scope_value
        FROM auth_login_attempts
        WHERE last_failure_at < :window_start
          AND (locked_until IS NULL OR locked_until <= :now)
        FOR UPDATE SKIP LOCKED
    )
    """
)


def _expired_params(now: datetime) -> dict[str, datetime]:
    return {
        "window_start": now - timedelta(seconds=settings.login_rate_limit_window_seconds),
        "now": now,
    }


_UPSERT_ATTEMPT_SQL = text(
    """
    INSERT INTO auth_login_attempts (
        scope_type,
        scope_value,
        failure_count,
        last_failure_at,
        locked_until,
        updated_at
    )
    VALUES (
        :scope_type,
        :scope_value,
        1,
        :now,
        :initial_locked_until,
        :now
    )
    ON CONFLICT (scope_type, scope_value)
    DO UPDATE SET
        failure_count = CASE
            WHEN auth_login_attempts.last_failure_at IS NULL
                 OR auth_login_attempts.last_failure_at < :attempt_window_start
            THEN 1
            ELSE GREATEST(auth_login_attempts.failure_count, 0) + 1
        END,
        last_failure_at = :now,
        locked_until = CASE
            WHEN (
                CASE
                    WHEN auth_login_attempts.last_failure_at IS NULL
                         OR auth_login_attempts.last_failure_at < :attempt_window_start
                    THEN 1
                    ELSE GREATEST(auth_login_attempts.failure_count, 0) + 1
                END
            ) < :threshold
            THEN NULL
            ELSE :now + make_interval(secs => LEAST(
                :base_backoff_seconds * POWER(2, LEAST(
                    (
                        CASE
                            WHEN auth_login_attempts.last_failure_at IS NULL
                                 OR auth_login_attempts.last_failure_at < :attempt_window_start
                            THEN 1
                            ELSE GREATEST(auth_login_attempts.failure_count, 0) + 1
                        END
                    ) - :threshold,
                    30
                )),
                :max_backoff_seconds
            ))
        END,
        updated_at = :now
    RETURNING failure_count, locked_until
    """
)


async def _record_attempt_for_scopes(
    session: AsyncSession,
    *,
    scopes: list[tuple[str, str]],
    now: datetime | None = None,
) -> LoginThrottleState | None:
    current_time = now or _now()
    window_start = current_time - timedelta(seconds=settings.login_rate_limit_window_seconds)
    initial_backoff = _backoff_seconds(1)
    initial_locked_until = (
        current_time + timedelta(seconds=initial_backoff)
        if initial_backoff > 0
        else None
    )
    blocked_until: datetime | None = None

    for scope_type, scope_value in scopes:
        result = await session.execute(
            _UPSERT_ATTEMPT_SQL,
            {
                "scope_type": scope_type,
                "scope_value": scope_value,
                "now": current_time,
                "attempt_window_start": window_start,
                "threshold": settings.login_rate_limit_threshold,
                "base_backoff_seconds": settings.login_rate_limit_base_backoff_seconds,
                "max_backoff_seconds": settings.login_rate_limit_max_backoff_seconds,
                "initial_locked_until": initial_locked_until,
            },
        )
        row = result.mappings().first()
        scope_blocked_until = row.get("locked_until") if row is not None else None
        if scope_blocked_until is not None and (
            blocked_until is None or scope_blocked_until > blocked_until
        ):
            blocked_until = scope_blocked_until

    if scopes:
        await session.execute(_DELETE_EXPIRED_SQL, _expired_params(current_time))
    if blocked_until is None:
        return None
    retry_after_seconds = max(int((blocked_until - current_time).total_seconds()), 1)
    return LoginThrottleState(
        retry_after_seconds=retry_after_seconds,
        blocked_until=blocked_until,
    )


async def _clear_scopes(
    session: AsyncSession,
    *,
    scopes: list[tuple[str, str]],
) -> None:
    for scope_type, scope_value in scopes:
        await session.execute(
            text(
                """
                DELETE FROM auth_login_attempts
                WHERE scope_type = :scope_type
                  AND scope_value = :scope_value
                """
            ),
            {"scope_type": scope_type, "scope_value": scope_value},
        )


async def get_login_throttle_state(
    session: AsyncSession,
    *,
    email: str,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _throttle_state_for_scopes(
        session, scopes=_scope_rows(email, remote_ip), now=now
    )


async def record_failed_login(
    session: AsyncSession,
    *,
    email: str,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _record_attempt_for_scopes(
        session, scopes=_scope_rows(email, remote_ip), now=now
    )


async def clear_login_failures(
    session: AsyncSession,
    *,
    email: str,
    remote_ip: str | None,
) -> None:
    await _clear_scopes(session, scopes=_scope_rows(email, remote_ip))


async def get_signup_throttle_state(
    session: AsyncSession,
    *,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _throttle_state_for_scopes(
        session, scopes=_signup_scope_rows(remote_ip), now=now
    )


async def record_signup_attempt(
    session: AsyncSession,
    *,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _record_attempt_for_scopes(
        session, scopes=_signup_scope_rows(remote_ip), now=now
    )


def _cas_scope_rows(remote_ip: str | None) -> list[tuple[str, str]]:
    # The CAS sign-in counts refused tickets per source IP only, in a bucket of its own: a
    # ticket names no account before the CAS server confirms it, and a successful sign-in
    # costs nothing, so colleagues behind one address are not held up by each other.
    normalized_ip = _normalize_remote_ip(remote_ip)
    return [("cas_ip", normalized_ip)] if normalized_ip else []


async def get_cas_throttle_state(
    session: AsyncSession,
    *,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _throttle_state_for_scopes(session, scopes=_cas_scope_rows(remote_ip), now=now)


async def record_refused_cas_ticket(
    session: AsyncSession,
    *,
    remote_ip: str | None,
    now: datetime | None = None,
) -> LoginThrottleState | None:
    return await _record_attempt_for_scopes(session, scopes=_cas_scope_rows(remote_ip), now=now)
