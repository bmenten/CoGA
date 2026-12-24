"""Stand-ins for the repeat catalogue and the repeat tables, shared by the repeat-expansion tests.

``catalogue_after_a_start`` runs the start's seed (``seed_builtin_repeat_catalog``, over the
built-in loci and the shipped STRchive file) into a recording session and reads back the
``repeat_loci`` rows a start leaves, as the import's catalogue query returns them (by
``locus_id``); ``import_lookup`` builds the import's TRID lookup from them. ``RowsSession``
answers every query, the family table's and the genome track's among them, with the rows given.
``trgt_insert_params`` builds the row the import stores for one TRGT record of one sample.
``shipped_strchive_loci`` reads the shipped STRchive release's loci as a start does, and
``stored_repeat_call`` builds a member's stored call at one of them, or at a built-in locus.
``SIGNED_CATALOGUE_ROWS`` and ``htt_family_table`` are the catalogue rows and the family table
the signed record's repeat section reads. All samples and values are synthetic.

Import as ``from backend.tests._repeat_fakes import ...``.
"""

from __future__ import annotations

import json
from functools import cache
from typing import Any

import pytest

from backend.app.schemas import FamilyRepeatExpansionTableOut, RepeatExpansionRowOut, RepeatExpansionSampleCallOut
from backend.app.services import repeat_expansion_pg
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.repeat_expansion_catalog import BUILTIN_REPEAT_LOCI, PREMUTATION_MIN_BY_GENE


class Result:
    """A query's rows, read as the repeat services read them."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> Result:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        return self._rows[0]


class RecordingSession:
    """Keeps each statement (its SQL on one line) with its parameters, and whether it committed."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []
        self.committed = False

    @property
    def params(self) -> list[dict[str, Any]]:
        return [params for _sql, params in self.statements]

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.statements.append((" ".join(str(statement).split()), params or {}))

    async def commit(self) -> None:
        self.committed = True


class RowsSession:
    """Answers every query with ``rows``; keeps each statement's SQL on one line."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> Result:
        self.statements.append(" ".join(str(statement).split()))
        return Result(self.rows)


_CATALOGUE_COLUMNS = (
    "locus_id",
    "gene",
    "display_name",
    "disease",
    "inheritance",
    "motif",
    "motif_index",
    "warning_min",
    "pathogenic_min",
    "notes",
)


def shipped_strchive_loci() -> list[dict[str, Any]]:
    """The loci of the shipped STRchive release (``data/ref-data/STRchive-loci.json``), read as
    a start reads them: the file checked against the pinned release, then each entry
    normalized."""
    payload = repeat_expansion_pg.read_shipped_strchive_release(repeat_expansion_pg.REPO_STRCHIVE_LOCI_PATH)
    return repeat_expansion_pg._strchive_repeat_loci_from_payload(json.loads(payload))


# An allele of a call: its count, and its length in bases, the count of the locus's motif unless given.
Allele = int | None | tuple[int | None, int | None]


@cache
def _catalogue_loci() -> dict[str, dict[str, Any]]:
    """The shipped STRchive loci and the built-in ones, by locus ID."""
    builtin = {locus["locus_id"]: {**locus, "metadata": {}} for locus in BUILTIN_REPEAT_LOCI}
    return {locus["locus_id"]: locus for locus in shipped_strchive_loci()} | builtin


def stored_repeat_call(
    locus_id: str, alleles: list[Allele], *, sample_uuid: str, count_offset: int = 0
) -> dict[str, Any]:
    """A member's stored call at a catalogue locus, as the family table's query returns it. An
    X-linked locus is on chrX, outside the pseudo-autosomal regions, any other on chr9, over a region
    as long as STRchive's (60 bases at a built-in locus)."""
    locus = _catalogue_loci()[locus_id]
    ranges = locus["metadata"]
    motif = locus["motif"]
    start = 60_000_000

    def allele(value: Allele) -> dict[str, Any]:
        count, bases = value if isinstance(value, tuple) else (value, None if value is None else value * len(motif))
        return {"repeat_count": count, "bp_length": bases, "status": "unknown"}

    return {
        "sample_uuid": sample_uuid,
        "locus_id": locus_id,
        "gene": locus["gene"],
        "display_name": locus["display_name"],
        "disease": locus["disease"],
        "inheritance": locus["inheritance"],
        "chr": "chrX" if "X" in (locus["inheritance"] or "") else "chr9",
        "start": start,
        "end": start + (ranges["stop_hg38"] - ranges["start_hg38"] if ranges else 60),
        "motif": motif,
        "warning_min": locus["warning_min"],
        "pathogenic_min": locus["pathogenic_min"],
        "benign_min": ranges.get("benign_min"),
        "benign_max": ranges.get("benign_max"),
        "pathogenic_max": ranges.get("pathogenic_max"),
        "premutation_min": PREMUTATION_MIN_BY_GENE.get(locus["gene"]),
        "strchive_id": ranges.get("strchive_id"),
        "count_offset": count_offset,
        "status": "unknown",
        "genotype": "1/2",
        "allele_count": len(alleles),
        "alleles": [allele(value) for value in alleles],
        "locus_not_resolved": None,
    }


async def seed_a_start(monkeypatch: pytest.MonkeyPatch) -> RecordingSession:
    """A start's seed of the catalogue, recorded: the upserts, then the removal of STRchive rows
    of another release."""
    # The shipped STRchive file, not one an environment variable may point at.
    monkeypatch.setattr(repeat_expansion_pg.settings, "trgt_strchive_loci_path", None)
    session = RecordingSession()
    await repeat_expansion_pg.seed_builtin_repeat_catalog(session)  # type: ignore[arg-type]
    return session


def upserts(session: RecordingSession) -> list[tuple[str, dict[str, Any]]]:
    """The seed's upserts, without its last statement (the removal, which binds no locus_id)."""
    return [(sql, params) for sql, params in session.statements if "locus_id" in params]


async def catalogue_after_a_start(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The ``repeat_loci`` rows a start leaves, by locus_id in the catalogue query's order, as
    that query returns them. The seed upserts by ``locus_id``, so the last write of a locus is
    its row."""
    rows: dict[str, dict[str, Any]] = {}
    for _sql, params in upserts(await seed_a_start(monkeypatch)):
        rows[params["locus_id"]] = {
            **{column: params[column] for column in _CATALOGUE_COLUMNS},
            "aliases": json.loads(params["aliases_json"]),
            "metadata": json.loads(params["metadata_json"]),
        }
    return {locus_id: rows[locus_id] for locus_id in sorted(rows)}


async def import_lookup(monkeypatch: pytest.MonkeyPatch) -> repeat_expansion_pg.RepeatLocusLookup:
    """The import's TRID lookup over the catalogue a start leaves."""
    rows = await catalogue_after_a_start(monkeypatch)
    return await repeat_expansion_pg._build_repeat_locus_lookup(RowsSession(list(rows.values())))  # type: ignore[arg-type]


def sample_context(
    *, sex: str = "female", assembly_name: str | None = "GRCh38", family_id: str = "FAM1"
) -> SampleMetadataContext:
    """The sample a per-sample TRGT import reads, named ``sample`` in its VCF."""
    return SampleMetadataContext(
        sample_uuid="sample-uuid",
        sample_id="sample",
        family_uuid="family-uuid",
        family_id=family_id,
        sex=sex,
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name=assembly_name,
    )


def family_context(*members: tuple[str, str, str, bool, str], family_id: str = "FAM1") -> FamilyMetadataContext:
    """A family of ``members``, each (sample uuid, sample ID, role, affected, sex), on GRCh38."""
    return FamilyMetadataContext(
        family_uuid="00000000-0000-4000-8000-0000000000f1",
        family_id=family_id,
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_uuid": uuid, "sample_id": name, "role": role, "affected": affected, "sex": sex}
            for uuid, name, role, affected, sex in members
        ],
        sample_uuid_to_name={uuid: name for uuid, name, *_rest in members},
        sample_name_to_uuid={name: uuid for uuid, name, *_rest in members},
        affected_sample_names=[name for _uuid, name, _role, affected, _sex in members if affected],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def named_loci(**rows: dict[str, Any]) -> repeat_expansion_pg.RepeatLocusLookup:
    """A catalogue of the rows given, each under the name it is looked up by."""
    lookup = repeat_expansion_pg.RepeatLocusLookup()
    lookup.update(rows)
    return lookup


def trgt_insert_params(
    lookup: repeat_expansion_pg.RepeatLocusLookup,
    *,
    info_field: str,
    sample_field: str,
    chrom: str,
    pos: int | str,
    ref: str,
    format_field: str = "GT:AL:MC",
    sex: str = "female",
    assembly_name: str | None = "GRCh38",
    family_id: str = "FAM1",
) -> dict[str, Any]:
    """The row the import stores for one TRGT record of the sample ``sample``."""
    return repeat_expansion_pg._build_trgt_insert_params(
        sample_context=sample_context(sex=sex, assembly_name=assembly_name, family_id=family_id),
        locus_lookup=lookup,
        chrom=chrom,
        pos=str(pos),
        ref=ref,
        info_field=info_field,
        format_field=format_field,
        sample_field=sample_field,
        header_sample="sample",
        metadata={},
    )


def allele_statuses(params: dict[str, Any]) -> list[str]:
    """The status of each allele of a stored call."""
    return [allele["status"] for allele in json.loads(params["alleles_json"])]


# Two catalogue rows for HTT as the signed record's catalogue query returns them
# (``signed_record_findings.repeat_catalogue_identity``): STRchive's and a built-in one.
SIGNED_CATALOGUE_ROWS: list[dict[str, Any]] = [
    {
        "locus_id": "HD_HTT",
        "gene": "HTT",
        "warning_min": 27,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
        "premutation_min": None,
        "source": "STRchive",
    },
    {
        "locus_id": "HTT",
        "gene": "HTT",
        "warning_min": 27,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
        "premutation_min": None,
        "source": None,
    },
]


def htt_family_table() -> FamilyRepeatExpansionTableOut:
    """A family's repeat table with one locus, HTT: the proband's pathogenic allele beside a
    normal one, and the father's normal call."""
    return FamilyRepeatExpansionTableOut(
        loci=[
            RepeatExpansionRowOut(
                locus_id="HD_HTT",
                gene="HTT",
                display_name="HTT",
                disease="Huntington disease",
                inheritance="AD",
                chr="chr4",
                start=3074876,
                end=3074933,
                motif="CAG",
                warning_min=27,
                pathogenic_min=36,
                status="pathogenic",
                calls={
                    "PROBAND": RepeatExpansionSampleCallOut(
                        sample="PROBAND",
                        genotype="0/1",
                        alleles=[
                            {"repeat_count": 18, "trgt_repeat_count": 18, "bp_length": 54, "status": "normal"},
                            {
                                "repeat_count": 40,
                                "trgt_repeat_count": 40,
                                "bp_length": 120,
                                "length_range": "117-126",
                                "support_reads": 12,
                                "purity": 0.98,
                                "methylation": 0.42,
                                "status": "pathogenic",
                            },
                        ],
                        status="pathogenic",
                    ),
                    "FATHER": RepeatExpansionSampleCallOut(
                        sample="FATHER",
                        genotype="0/0",
                        alleles=[{"repeat_count": 18, "trgt_repeat_count": 18, "bp_length": 54, "status": "normal"}],
                        status="normal",
                    ),
                },
            )
        ]
    )
