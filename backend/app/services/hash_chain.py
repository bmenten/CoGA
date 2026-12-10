"""Tamper-evidence hash chaining for the append-only clinical tables.

Each row's ``row_hash`` binds its immutable content to the previous row's hash, so
deleting, reordering or editing any row in a chain becomes *detectable* — the
recomputed chain diverges at the first bad row. This complements the append-only
DB triggers (which *prevent* the application's INSERT-only path from mutating) by
making tampering by a privileged credential (which can disable a trigger) *evident*.

Design notes:
- Chains are scoped **per family** so concurrent families never contend; within a
  family the writer holds a transaction-scoped advisory lock while it reads the head
  and inserts, keeping the chain serial and consistent.
- The hashed payload EXCLUDES the FK columns the append-only triggers allow to be
  nulled by the ``ON DELETE SET NULL`` cascade (``actor_id`` / ``family_id`` /
  ``signed_out_by_id``) and binds the **denormalised** identity instead (``actor`` /
  ``family_identifier`` / ``signed_out_by``). The chain is also PARTITIONED on the
  immutable ``family_identifier`` (not the mutable ``family_id``, which the cascade
  nulls), so a legitimate account/family deletion neither breaks an existing chain nor
  makes it unverifiable.
- SCOPE: the chain makes tampering evident only against a principal who *cannot
  recompute it*. Every non-owner DB role is blocked from writing ``row_hash``/``prev_hash``
  by the append-only trigger, so their edits/deletes are detected; careless owner
  tampering (mutating a column without recomputing the hashes) is detected too. But a
  principal who can DISABLE the trigger — the table OWNER, which is the application's own
  DB role until the API runs as ``coga_app`` (docs/db-runtime-role-runbook.md) — can edit or delete an INTERIOR
  row and then recompute ``row_hash``/``prev_hash`` for it and every successor, yielding a
  self-consistent chain that verifies. Detecting a determined owner who re-chains (and
  whole-chain truncation) needs an EXTERNAL signed anchor of each chain head that the DB
  role cannot forge: the signed anchor (``integrity_anchor_service``), together with the
  restricted runtime role.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

GENESIS = "GENESIS"

# Above 2**53 every finite float is an exact integer, and Python renders some of them
# in exponential form ('1e+16') while Postgres JSONB stores + returns them as a plain
# integer numeric (decoded back as a Python int). That makes the SAME value hash
# differently pre-store (float) vs post-read (int). Coercing such floats to int on BOTH
# sides collapses the two encodings. Values below 2**53 already round-trip identically,
# so they are left untouched.
_INT_FLOAT_THRESHOLD = 2 ** 53


def _normalize_numbers(value: Any) -> Any:
    """Mirror Postgres JSONB's numeric normalization (-0.0 -> 0.0, large floats -> int)."""
    if isinstance(value, dict):
        return {k: _normalize_numbers(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_numbers(v) for v in value]
    if isinstance(value, float) and math.isfinite(value):
        if value == 0.0:
            return 0.0
        if abs(value) >= _INT_FLOAT_THRESHOLD:
            return int(value)
    return value


def canonical_timestamp(value: Any) -> str:
    """Deterministic UTC ISO-8601 timestamp string for hash-chain payloads."""
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc).isoformat()
            if value.tzinfo is not None
            else value.isoformat()
        )
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def jsonb_float(value: float | None) -> float | None:
    """A float as a frozen, hashed snapshot (an evidence snapshot) can hold it: None for NaN
    and infinity, which JSONB has not, and 0.0 for -0.0, which JSONB stores as 0, so the value
    hashes the same before it is stored and after it is read back."""
    if value is None or not math.isfinite(value):
        return None
    return value + 0.0


def canonical_json(payload: Any) -> str:
    """Deterministic JSON encoding — the single source of truth for all hashing."""
    return json.dumps(
        _normalize_numbers(payload),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


def same_canonical_json(left: Any, right: Any) -> bool:
    """Compare a frozen JSONB value against a live value (numeric equality for ints/floats)."""
    if (
        isinstance(left, (int, float))
        and isinstance(right, (int, float))
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        return float(left) == float(right)
    return canonical_json(json.loads(json.dumps(left, default=str))) == canonical_json(
        json.loads(json.dumps(right, default=str))
    )


def canonical_hash(payload: Any) -> str:
    """SHA-256 over the canonical encoding of a payload."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def chain_row_hash(prev_hash: str | None, payload: Any) -> str:
    """row_hash = SHA-256( (prev_hash or GENESIS) ‖ '\\n' ‖ canonical(payload) )."""
    base = f"{prev_hash or GENESIS}\n{canonical_json(payload)}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class ChainVerification:
    verified: bool
    rows_checked: int
    first_bad_row: str | None = None
    reason: str | None = None


class ChainVerifier:
    """Incremental hash-chain verifier that processes rows in bounded batches."""

    __slots__ = ("_payload_of", "_prev_row_hash", "_rows_checked")

    def __init__(self, payload_of: Callable[[dict[str, Any]], Any]) -> None:
        self._payload_of = payload_of
        self._prev_row_hash: str | None = None
        self._rows_checked = 0

    def verify_batch(self, rows: Sequence[dict[str, Any]]) -> ChainVerification | None:
        """Verify one batch in chain order. Returns a failing ``ChainVerification`` on the
        first broken link or tampered row, or ``None`` if the batch is intact."""
        for row in rows:
            index = self._rows_checked
            stored_prev = row.get("prev_hash")
            if index == 0:
                # Chain origin: every writer stores the first row's prev_hash as NULL.
                if stored_prev is not None:
                    return ChainVerification(
                        False, index, str(row.get("id")), "first chained row is not a genesis link"
                    )
            elif stored_prev != self._prev_row_hash:
                return ChainVerification(
                    False,
                    index,
                    str(row.get("id")),
                    "prev_hash does not match the predecessor row_hash (row deleted or reordered)",
                )
            recomputed = chain_row_hash(stored_prev, self._payload_of(row))
            if row.get("row_hash") != recomputed:
                return ChainVerification(
                    False, index, str(row.get("id")), "row_hash mismatch (row content tampered)"
                )
            self._prev_row_hash = row.get("row_hash")
            self._rows_checked += 1
        return None

    def finish(self) -> ChainVerification:
        return ChainVerification(True, self._rows_checked, None, None)


async def verify_chain_in_batches(
    fetch_batch: Callable[[Any, str | None, int], Awaitable[Sequence[dict[str, Any]]]],
    payload_of: Callable[[dict[str, Any]], Any],
    *,
    batch_size: int = 1_000,
) -> ChainVerification:
    """Walk a hash chain in keyset batches, hashing each batch off the event loop."""
    verifier = ChainVerifier(payload_of)
    cursor_created_at: Any = None
    cursor_id: str | None = None
    while True:
        batch = list(await fetch_batch(cursor_created_at, cursor_id, batch_size))
        if not batch:
            break
        failed = await asyncio.to_thread(verifier.verify_batch, batch)
        if failed is not None:
            return failed
        if len(batch) < batch_size:
            break
        last = batch[-1]
        cursor_created_at = last.get("created_at")
        cursor_id = str(last.get("id")) if last.get("id") is not None else None
    return verifier.finish()


async def verify_table_chain_in_batches(
    session: AsyncSession,
    *,
    table: str,
    columns: str,
    chain_filter: str,
    chain_params: dict[str, Any],
    payload_of: Callable[[dict[str, Any]], Any],
    batch_size: int = 1_000,
) -> ChainVerification:
    """Stream keyset batches from an append-only hash-chained table and verify off-loop."""

    async def fetch_batch(
        cursor_created_at: Any, cursor_id: str | None, limit: int
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {**chain_params, "batch_limit": limit}
        cursor_clause = ""
        if cursor_created_at is not None and cursor_id is not None:
            cursor_clause = " AND (created_at, id) > (:cursor_created_at, CAST(:cursor_id AS uuid))"
            params["cursor_created_at"] = cursor_created_at
            params["cursor_id"] = cursor_id
        rows = (
            await session.execute(
                text(
                    f"SELECT {columns} FROM {table} WHERE {chain_filter}{cursor_clause} "
                    "ORDER BY created_at ASC, id ASC LIMIT :batch_limit"
                ),
                params,
            )
        ).mappings().all()
        return [dict(row) for row in rows]

    return await verify_chain_in_batches(fetch_batch, payload_of, batch_size=batch_size)


def verify_chain(
    rows: Sequence[dict[str, Any]],
    payload_of: Callable[[dict[str, Any]], Any],
) -> ChainVerification:
    """Walk a chain's rows in order, recompute each ``row_hash`` and check links.

    ``rows`` are a chain's rows in chain order; each row dict carries ``id``, ``row_hash``
    and ``prev_hash``. ``payload_of(row)`` returns the immutable payload that was hashed at
    insert time (must match the writer exactly).

    Detects content tampering (recomputed ``row_hash`` mismatch) and deletion/reordering
    (a row's ``prev_hash`` no longer points at its predecessor's ``row_hash``).
    """
    verifier = ChainVerifier(payload_of)
    failed = verifier.verify_batch(rows)
    return failed if failed is not None else verifier.finish()
