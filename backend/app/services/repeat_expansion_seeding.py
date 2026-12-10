"""STRchive repeat-locus catalog normalization, release pinning, and Postgres seeding."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import scrub_log
from ..core.config import STRCHIVE_PINNED_LOCI_SHA256, settings
from .repeat_expansion_catalog import BUILTIN_REPEAT_LOCI, PREMUTATION_MIN_BY_GENE
from .stored_values import int_or_none as _as_int

logger = logging.getLogger(__name__)

REPO_STRCHIVE_LOCI_PATH = Path(__file__).resolve().parents[3] / "data" / "ref-data" / "STRchive-loci.json"


def _json_payload(value: Any) -> str:
    return json.dumps(value if value is not None else {})


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        return ", ".join(str(item) for item in value if item not in (None, ""))
    text_value = str(value).strip()
    return text_value or None


def _text_list(value: Any) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


def _first_text(value: Any) -> str | None:
    values = _text_list(value)
    return values[0] if values else None


def _unique_texts(values: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        for item in _text_list(value):
            key = item.lower()
            if key not in seen:
                seen.add(key)
                unique.append(item)
    return unique


def _normalize_strchive_repeat_locus(entry: dict[str, Any]) -> dict[str, Any] | None:
    locus_id = _as_text(entry.get("id") or entry.get("locus_id") or entry.get("trid"))
    gene = _as_text(entry.get("gene") or entry.get("gene_symbol"))
    if not locus_id or not gene:
        return None

    pathogenic_motifs = _text_list(
        entry.get("pathogenic_motif_reference_orientation") or entry.get("pathogenic_motifs")
    )
    reference_motifs = _text_list(
        entry.get("reference_motif_reference_orientation") or entry.get("reference_motifs")
    )
    interruption_motifs = _unique_texts(
        [
            entry.get("interruption_reference_orientation"),
            entry.get("interruption_gene_orientation"),
        ]
    )
    motif = _first_text(pathogenic_motifs) or _first_text(reference_motifs) or _as_text(entry.get("motif"))
    inheritance = _as_text(entry.get("inheritance"))
    intermediate_min = _as_int(entry.get("intermediate_min"))
    pathogenic_min = _as_int(entry.get("pathogenic_min"))
    disease_id = _as_text(entry.get("disease_id"))
    aliases = _unique_texts(
        [
            locus_id,
            gene,
            disease_id,
            entry.get("stripy"),
            entry.get("tr_atlas"),
            entry.get("webstr_hg38"),
            entry.get("webstr_hg19"),
            entry.get("locus_tags"),
            entry.get("disease_tags"),
        ]
    )

    return {
        "locus_id": locus_id,
        "gene": gene,
        "display_name": gene,
        "disease": _as_text(entry.get("disease")) or disease_id or locus_id,
        "inheritance": inheritance,
        "motif": motif,
        "motif_index": 0,
        "warning_min": intermediate_min,
        "pathogenic_min": pathogenic_min,
        "x_linked": "X" in (inheritance or "").upper(),
        "aliases": aliases,
        "notes": _as_text(entry.get("details") or entry.get("disease_description")),
        "metadata": {
            "source": "STRchive",
            # The locus whose page on strchive.org the repeat pages link to: this one.
            "strchive_id": locus_id,
            "reference_motifs": reference_motifs,
            "pathogenic_motifs": pathogenic_motifs,
            "interruption_motifs": interruption_motifs,
            "benign_min": _as_int(entry.get("benign_min")),
            "benign_max": _as_int(entry.get("benign_max")),
            "intermediate_max": _as_int(entry.get("intermediate_max")),
            "pathogenic_max": _as_int(entry.get("pathogenic_max")),
            "motif_len": _as_int(entry.get("motif_len")),
            "chrom": _as_text(entry.get("chrom")),
            "start_hg38": _as_int(entry.get("start_hg38")),
            "stop_hg38": _as_int(entry.get("stop_hg38")),
            "hpo_terms": _text_list(entry.get("hpo_terms")),
            "evidence": _text_list(entry.get("evidence")),
            "references": _text_list(entry.get("references")),
            "raw": entry,
        },
    }


def _strchive_repeat_loci_from_payload(payload: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]]
    if isinstance(payload, list):
        entries = [entry for entry in payload if isinstance(entry, dict)]
    elif isinstance(payload, dict):
        entries = [entry for entry in payload.values() if isinstance(entry, dict)]
    else:
        entries = []
    return [
        normalized
        for entry in entries
        if (normalized := _normalize_strchive_repeat_locus(entry)) is not None
    ]


def _configured_strchive_loci_paths() -> list[Path]:
    raw_paths = [settings.trgt_strchive_loci_path, REPO_STRCHIVE_LOCI_PATH]
    paths: list[Path] = []
    seen: set[Path] = set()
    for raw_path in raw_paths:
        if not raw_path:
            continue
        path = Path(raw_path)
        if path not in seen:
            seen.add(path)
            paths.append(path)
    return paths


class StrchiveReleaseRefused(RuntimeError):
    """The STRchive file a start would read is not the shipped release, or there is none.

    The built-in loci carry the shipped release's thresholds, so a call reads the
    same whichever catalogue row its TRID finds only while the STRchive rows are that release
    too. A start that would seed another file is refused before anything is written.
    """


_STRCHIVE_RELEASE_REMEDY = (
    "Copy the repository's data/ref-data/STRchive-loci.json there unchanged (on Cloud Run: "
    "gcloud storage cp data/ref-data/STRchive-loci.json gs://<reference-data bucket>/), or set "
    "TRGT_STRCHIVE_LOCI_PATH to such a copy. Another STRchive release needs a reviewed change "
    "that moves STRCHIVE_PINNED_LOCI_SHA256 with the file (docs/data-import.md, "
    '"The STRchive release").'
)


def _refuse_strchive_release(message: str) -> StrchiveReleaseRefused:
    # Logged as well as raised: the log writes a failed start's traceback without the
    # exception's message (coga_logging), and the operator needs this one.
    logger.error("%s", message)
    return StrchiveReleaseRefused(message)


def read_shipped_strchive_release(path: Path) -> bytes:
    """The STRchive file's bytes, if it is the shipped release byte for byte.

    The file states no release of its own, so its SHA-256 names it: the pin
    ``STRCHIVE_PINNED_LOCI_SHA256``. An identical copy passes wherever it lies; any other
    file, and one that cannot be read, raises ``StrchiveReleaseRefused``. The bytes checked
    are the bytes returned, so the catalogue is built from exactly what was checked."""
    shown = scrub_log(path)
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise _refuse_strchive_release(
            f"The STRchive file {shown} cannot be read ({type(exc).__name__}), so it cannot be "
            f"checked against the shipped release (SHA-256 {STRCHIVE_PINNED_LOCI_SHA256}). The "
            f"backend does not start. {_STRCHIVE_RELEASE_REMEDY}"
        ) from exc
    digest = hashlib.sha256(payload).hexdigest()
    if digest != STRCHIVE_PINNED_LOCI_SHA256:
        raise _refuse_strchive_release(
            f"The STRchive file {shown} is not the shipped STRchive release: its "
            f"SHA-256 is {digest}, the shipped release's is {STRCHIVE_PINNED_LOCI_SHA256}. The "
            "backend does not start, because the built-in repeat loci carry the shipped "
            "release's thresholds and calls would be read against two releases. "
            f"{_STRCHIVE_RELEASE_REMEDY}"
        )
    return payload


def _load_configured_strchive_repeat_loci() -> list[dict[str, Any]]:
    """The shipped STRchive release's loci, from the first configured file that exists:
    ``TRGT_STRCHIVE_LOCI_PATH``, else the repository's copy.

    That file must be the shipped release (``read_shipped_strchive_release``), and one must
    exist: without one, a start would keep whatever STRchive rows an earlier start left, which
    nothing checks, beside built-in rows that carry the shipped release's thresholds. Either
    way the start is refused (``StrchiveReleaseRefused``) before anything is written."""
    paths = _configured_strchive_loci_paths()
    for path in paths:
        if not path.exists():
            continue
        entries = _strchive_repeat_loci_from_payload(json.loads(read_shipped_strchive_release(path)))
        if not entries:  # the shipped release has 82 loci: reading none is a defect here
            raise _refuse_strchive_release(
                f"No locus was read from the STRchive file {scrub_log(path)}, although it is the "
                "shipped release. The backend does not start."
            )
        return entries
    searched = ", ".join(scrub_log(path) for path in paths)
    raise _refuse_strchive_release(
        f"No STRchive file was found (looked for {searched}), so the repeat catalogue cannot be "
        f"built from the shipped release (SHA-256 {STRCHIVE_PINNED_LOCI_SHA256}). The backend "
        f"does not start. {_STRCHIVE_RELEASE_REMEDY}"
    )


async def _seed_repeat_catalog_entries(
    session: AsyncSession,
    entries: Iterable[dict[str, Any]],
) -> None:
    now = datetime.now(timezone.utc)
    for entry in entries:
        entry_metadata = entry.get("metadata", {})
        metadata = {
            "seeded": True,
            "research_use_only": True,
            **(entry_metadata if isinstance(entry_metadata, dict) else {}),
        }
        premutation_min = PREMUTATION_MIN_BY_GENE.get(str(entry.get("gene") or "").upper())
        if premutation_min is not None:
            metadata["premutation_min"] = premutation_min
        await session.execute(
            text(
                """
                INSERT INTO repeat_loci (
                    locus_id,
                    gene,
                    display_name,
                    disease,
                    inheritance,
                    motif,
                    motif_index,
                    warning_min,
                    pathogenic_min,
                    x_linked,
                    aliases,
                    notes,
                    metadata,
                    created_at,
                    updated_at
                )
                VALUES (
                    :locus_id,
                    :gene,
                    :display_name,
                    :disease,
                    :inheritance,
                    :motif,
                    :motif_index,
                    :warning_min,
                    :pathogenic_min,
                    :x_linked,
                    CAST(:aliases_json AS jsonb),
                    :notes,
                    CAST(:metadata_json AS jsonb),
                    :created_at,
                    :updated_at
                )
                ON CONFLICT (locus_id) DO UPDATE
                SET
                    gene = EXCLUDED.gene,
                    display_name = EXCLUDED.display_name,
                    disease = EXCLUDED.disease,
                    inheritance = EXCLUDED.inheritance,
                    motif = EXCLUDED.motif,
                    motif_index = EXCLUDED.motif_index,
                    warning_min = EXCLUDED.warning_min,
                    pathogenic_min = EXCLUDED.pathogenic_min,
                    x_linked = EXCLUDED.x_linked,
                    aliases = EXCLUDED.aliases,
                    notes = EXCLUDED.notes,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at
                """
            ),
            {
                **entry,
                "motif_index": int(entry.get("motif_index", 0)),
                "x_linked": bool(entry.get("x_linked", False)),
                "aliases_json": _json_payload(entry.get("aliases", [])),
                "metadata_json": _json_payload(metadata),
                "notes": entry.get("notes"),
                "created_at": now,
                "updated_at": now,
            },
        )


# STRchive rows a start did not read from the shipped release: loci of another release an
# earlier start seeded, or of the release before a reviewed change moved the pin.
_DELETE_STRCHIVE_LOCI_OUTSIDE_RELEASE_SQL = text(
    """
    DELETE FROM repeat_loci
    WHERE metadata ->> 'source' = 'STRchive'
      AND NOT (locus_id = ANY(CAST(:locus_ids AS text[])))
    """
)


def _with_strchive_pages(
    builtin_loci: Iterable[dict[str, Any]], strchive_loci: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The built-in rows, each naming the STRchive locus of its gene (``strchive_id``), whose
    thresholds it carries: the release's one locus for that gene, or none where the release
    has none or several (ARX, HOXA13), since a gene's name cannot choose a tract."""
    by_gene: dict[str, list[str]] = {}
    for entry in strchive_loci:
        by_gene.setdefault(str(entry.get("gene") or "").upper(), []).append(str(entry["locus_id"]))
    rows = []
    for entry in builtin_loci:
        loci = by_gene.get(str(entry.get("gene") or "").upper(), [])
        metadata = entry.get("metadata")
        rows.append(
            {
                **entry,
                "metadata": {
                    **(metadata if isinstance(metadata, dict) else {}),
                    "strchive_id": loci[0] if len(loci) == 1 else None,
                },
            }
        )
    return rows


async def seed_builtin_repeat_catalog(session: AsyncSession) -> None:
    """Write the repeat catalogue every start: the built-in loci and the shipped STRchive
    release, upserted by ``locus_id``, in one transaction.

    The STRchive file is checked first (``_load_configured_strchive_repeat_loci``): a file
    that is not the shipped release, or none, refuses the start before anything is written.
    The STRchive rows then become exactly that release's: a STRchive row it does not list,
    left by an earlier start, is removed, so no TRID can find another release's thresholds."""
    strchive_loci = _load_configured_strchive_repeat_loci()
    await _seed_repeat_catalog_entries(session, _with_strchive_pages(BUILTIN_REPEAT_LOCI, strchive_loci))
    await _seed_repeat_catalog_entries(session, strchive_loci)
    await session.execute(
        _DELETE_STRCHIVE_LOCI_OUTSIDE_RELEASE_SQL,
        {"locus_ids": [str(entry["locus_id"]) for entry in strchive_loci]},
    )
    await session.commit()
