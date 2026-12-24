"""End-to-end harness: boot the real stack, import a package through the front
door, and gather per-stage facts for assertions.

This reuses the production code paths verbatim:

* ``init_postgres_schema`` / ``init_clickhouse_schema`` apply the real schema.
* a Postgres ``species -> assembly -> project`` is set up so the import resolves a
  single assembly and datasets reach status ``imported`` (not ``registered``).
* ``execute_family_package_import`` is the same entry the API/worker uses.
* facts are read back via the same service-layer query/count functions the API
  serves (ClickHouse counts, the family small-variant page, interval-track
  registry), so the assertions exercise the read path too.

Everything runs inside ONE event loop (``run_async``) which closes the
loop-bound ClickHouse client and Postgres engine in ``finally`` — reusing
``asyncio.run`` across calls otherwise hits a closed loop (see
``test_variant_explorer_keyset_integration``).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import json
import shutil
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import pytest
from sqlalchemy import text

from backend.tests._kept_manifest import kept_manifest

ASSEMBLY = "GRCh38"
SPECIES = "Homo sapiens"
PROJECT_NAME = "e2e-golden"
FAMILY_ID = "FAM_TRIO"
GOLDEN_TRIO = Path(__file__).parent / "fixtures" / "golden_trio"
# BRCA2 as the golden trio has it: its SNV (chr1:6000) in the first exon, the second under the paternal
# deletion (chr1:7000-12000).
BRCA2_EXONS = ((5_900, 6_100), (8_000, 8_200))
# The drift and Sample-QC gates come before the import gates a module tests: a sign-out body
# that acknowledges both, sent by the import, deletion and upload modules in every attempt.
GATE_ACK = "e2e validation"
DRIFT_AND_QC_ACKNOWLEDGED = {
    "acknowledge_drift": True,
    "drift_acknowledgement_reason": GATE_ACK,
    "acknowledge_qc": True,
    "qc_acknowledgement_reason": GATE_ACK,
}
# The e2e database holds no ClinVar release: a rare-disease family with small variants signs out once
# its signer acknowledges that they could not be checked for ClinVar's pathogenic ones (REQ-TRACE-016).
CLINVAR_NOT_LOADED = {
    "acknowledge_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": "e2e: no ClinVar release is loaded",
}


def run_async(make_coro: Callable[[], Awaitable[Any]]) -> Any:
    """Run a coroutine factory under its own loop, then reset the module-global
    ClickHouse client and Postgres engine (both bind to the loop)."""
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import close_postgres_engine

    async def _wrapped() -> Any:
        try:
            return await make_coro()
        finally:
            await close_clickhouse_client()
            await close_postgres_engine()

    return asyncio.run(_wrapped())


_POSTGRES_SCHEMA_APPLIED = False


async def ensure_postgres_schema() -> None:
    """Bring the database to this version's schema (``init_postgres_schema``) once per test
    process.

    The schema step makes the empty database from the five baseline files once; the modules
    of a run share one database and none changes its schema, so the modules after the first
    find it made. A module that disables a trigger or adds one of its own puts it back in a
    ``finally``. The step itself is verified by the integration suite
    (``test_postgres_migrations.py``)."""
    global _POSTGRES_SCHEMA_APPLIED
    from backend.app.core.postgres import init_postgres_schema

    if not _POSTGRES_SCHEMA_APPLIED:
        await init_postgres_schema()
        _POSTGRES_SCHEMA_APPLIED = True


def capture(resp: Any) -> dict[str, Any]:
    """An HTTP answer as the tests keep it to assert on later: its status, its text, and its
    JSON body, or ``None`` when it has none (a 500 answered in text, a CSV export, an empty
    body)."""
    out: dict[str, Any] = {"status": resp.status_code, "text": resp.text}
    try:
        out["json"] = resp.json()
    except ValueError:
        out["json"] = None
    return out


def status_and_body(resp: Any) -> tuple[int, Any]:
    """An HTTP answer as a pair to compare whole with what a route must answer: its status
    and its JSON body, or the start of its text when it has none."""
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, resp.text[:200]


def ok_json(snapshot: dict[str, Any], key: str) -> Any:
    """The JSON body of the answer captured as ``snapshot["responses"][key]``, which must be a
    200."""
    resp = snapshot["responses"][key]
    assert resp["status"] == 200, (key, resp["status"], resp["text"][:2000])
    return resp["json"]


def gate_refusal(resp: dict[str, Any], gate: str) -> dict[str, Any]:
    """The detail of a captured sign-out that ``gate`` refused (409)."""
    assert resp["status"] == 409, resp["text"]
    detail = resp["json"]["detail"]
    assert detail["gate"] == gate, detail
    return detail


def write_file(root: Path, name: str, content: str) -> str:
    """Write ``content`` to ``root / name``, making its folders, and return ``name``: the path
    a manifest gives the file, relative to its package."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return name


def place_file(path: Path, content: bytes) -> Path:
    """Write ``content`` to ``path``, making its folders, and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


async def wait_until(condition: Callable[[], bool], timeout: float = 30.0) -> None:
    """Wait, polling, until ``condition()`` holds; fail after ``timeout`` seconds."""

    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


async def annotation_manifest_modules(family_uuid: str) -> str:
    """The family's annotation-manifest modules as stored, by analysis (a JSON object, ``{}``
    without a manifest), for a module to put back once its writes have recorded their callers
    in it."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        return (
            await session.execute(
                text(
                    "SELECT COALESCE(jsonb_object_agg(analysis_type, modules), '{}'::jsonb)::text "
                    "FROM family_annotation_manifest WHERE family_id = CAST(:family_uuid AS uuid)"
                ),
                {"family_uuid": family_uuid},
            )
        ).scalar_one()


async def restore_annotation_manifest_modules(family_uuid: str, modules: str) -> None:
    """Put back the modules ``annotation_manifest_modules`` read, per analysis (and remove the
    manifest of an analysis the family had not had)."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        await session.execute(
            text(
                "DELETE FROM family_annotation_manifest WHERE family_id = CAST(:f AS uuid) "
                "AND NOT (CAST(:modules AS jsonb) ? analysis_type)"
            ),
            {"f": family_uuid, "modules": modules},
        )
        await session.execute(
            text(
                "UPDATE family_annotation_manifest SET modules = CAST(:modules AS jsonb) -> analysis_type "
                "WHERE family_id = CAST(:f AS uuid)"
            ),
            {"f": family_uuid, "modules": modules},
        )
        await session.commit()


def _admin_current_user(user_id: str):
    from backend.app.core.config import settings
    from backend.app.services.access_control import CurrentUser

    return CurrentUser(
        id=user_id,
        username=settings.admin_username,
        email=settings.admin_email,
        role="admin",
        created_at=datetime.now(timezone.utc),
    )


async def _ensure_admin(session):
    from backend.app.core.config import settings
    from backend.app.dependencies import get_password_hash

    existing = await session.execute(
        text("SELECT id::text AS id FROM users WHERE username = :u"),
        {"u": settings.admin_username},
    )
    row = existing.scalar_one_or_none()
    if row is not None:
        return _admin_current_user(str(row))

    created = await session.execute(
        text(
            """
            INSERT INTO users (username, hashed_password, role, email, metadata, created_at)
            VALUES (:username, :hashed_password, 'admin', :email, '{}'::jsonb, :created_at)
            RETURNING id::text AS id
            """
        ),
        {
            "username": settings.admin_username,
            "hashed_password": get_password_hash(settings.admin_password),
            "email": settings.admin_email,
            "created_at": datetime.now(timezone.utc),
        },
    )
    await session.commit()
    return _admin_current_user(str(created.scalar_one()))


async def _ensure_species(session) -> str:
    result = await session.execute(
        text("SELECT id::text AS id FROM species WHERE lower(name) = lower(:name)"),
        {"name": SPECIES},
    )
    existing = result.scalar_one_or_none()
    if existing:
        return str(existing)
    created = await session.execute(
        text(
            """
            INSERT INTO species (name, common_name, tax_id)
            VALUES (:name, 'Human', 9606)
            RETURNING id::text AS id
            """
        ),
        {"name": SPECIES},
    )
    await session.commit()
    return str(created.scalar_one())


async def _ensure_assembly(session, species_id: str) -> str:
    result = await session.execute(
        text(
            """
            SELECT id::text AS id FROM assemblies
            WHERE species_id = CAST(:sid AS uuid) AND assembly_name = :name
            """
        ),
        {"sid": species_id, "name": ASSEMBLY},
    )
    existing = result.scalar_one_or_none()
    if existing:
        return str(existing)
    created = await session.execute(
        text(
            """
            INSERT INTO assemblies (species_id, assembly_name, version, release_date)
            VALUES (CAST(:sid AS uuid), :name, 'e2e', :rel)
            RETURNING id::text AS id
            """
        ),
        {"sid": species_id, "name": ASSEMBLY, "rel": date(2013, 12, 17)},
    )
    await session.commit()
    return str(created.scalar_one())


async def _ensure_project(session, *, species_id: str, assembly_id: str, admin_user_id: str) -> str:
    result = await session.execute(
        text(
            """
            SELECT id::text AS id, species_id::text AS species_id, assembly_id::text AS assembly_id
            FROM projects WHERE name = :name
            """
        ),
        {"name": PROJECT_NAME},
    )
    row = result.mappings().first()
    if row is None:
        created = await session.execute(
            text(
                """
                INSERT INTO projects (name, description, species_id, assembly_id, metadata)
                VALUES (:name, 'E2E golden trio', CAST(:sid AS uuid), CAST(:aid AS uuid), '{}'::jsonb)
                RETURNING id::text AS id
                """
            ),
            {"name": PROJECT_NAME, "sid": species_id, "aid": assembly_id},
        )
        project_id = str(created.scalar_one())
    else:
        project_id = str(row["id"])
        if str(row["species_id"]) != species_id or str(row["assembly_id"]) != assembly_id:
            raise RuntimeError(f"Project '{PROJECT_NAME}' bound to a different species/assembly")
    await session.execute(
        text(
            """
            INSERT INTO project_users (project_id, user_id)
            VALUES (CAST(:pid AS uuid), CAST(:uid AS uuid))
            ON CONFLICT DO NOTHING
            """
        ),
        {"pid": project_id, "uid": admin_user_id},
    )
    await session.commit()
    return project_id


async def seed_hpo_term(session, hpo_id: str, label: str) -> None:
    """Add an HPO term, unless it is there, as an import of the shipped ontology writes it:
    with that release (``HPO_PINNED_RELEASE``), its date and the file's SHA-256
    (``HPO_PINNED_ONTOLOGY_SHA256``). The signed record reads the loaded release from the
    latest term, so a term without one made every sign-out of the stack record "HPO release
    not recorded"."""
    from backend.app.core.config import HPO_PINNED_ONTOLOGY_SHA256, HPO_PINNED_RELEASE

    await session.execute(
        text(
            "INSERT INTO hpo_term (hpo_id, label, release_version, release_date, metadata) "
            "VALUES (:id, :label, :release, :released, jsonb_build_object('release_sha256', CAST(:sha256 AS text))) "
            "ON CONFLICT (hpo_id) DO NOTHING"
        ),
        {
            "id": hpo_id,
            "label": label,
            "release": HPO_PINNED_RELEASE,
            "released": date.fromisoformat(HPO_PINNED_RELEASE.rsplit("/", 1)[1]),
            "sha256": HPO_PINNED_ONTOLOGY_SHA256,
        },
    )


async def set_coding_gene(session, assembly_id: str, symbol: str, exons: Sequence[tuple[int, int]] = ()) -> None:
    """Put the protein-coding gene ``symbol`` in the assembly's transcripts, with ``exons`` on chromosome
    1, in place of the one held; without exons, take it out. A gene put in has every family's SV gene index
    built again, as a new gene reference does: a module before this one may have left other transcripts, and
    a page opened on those an index without this gene."""
    gene = {"assembly": assembly_id, "id": f"TX_E2E_{symbol}"}
    await session.execute(
        text("DELETE FROM genes WHERE assembly_id = CAST(:assembly AS uuid) AND gene_id = :id"), gene
    )
    if exons:
        await session.execute(text("DELETE FROM family_sv_gene_index_status"))
        await session.execute(
            text(
                """
                INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons,
                                   strand, biotype, description, source, extra)
                VALUES (CAST(:assembly AS uuid), :id, :symbol, '1', :start, :end, CAST(:exons AS jsonb),
                        1, 'protein_coding', 'E2E', 'e2e', '{"gene_type": "protein_coding"}'::jsonb)
                """
            ),
            {
                **gene,
                "symbol": symbol,
                "start": exons[0][0],
                "end": exons[-1][1],
                "exons": json.dumps([{"start": start, "end": end} for start, end in exons]),
            },
        )
    await session.commit()


async def ensure_e2e_project(session) -> tuple[Any, str, str]:
    """Set up admin -> species -> assembly -> project bound to GRCh38 and return
    ``(admin_current_user, project_id, assembly_id)``. Idempotent."""
    admin = await _ensure_admin(session)
    species_id = await _ensure_species(session)
    assembly_id = await _ensure_assembly(session, species_id)
    project_id = await _ensure_project(
        session, species_id=species_id, assembly_id=assembly_id, admin_user_id=admin.id
    )
    return admin, project_id, assembly_id


async def login_admin_token(ac) -> str:
    """Log in as the seeded admin over an httpx client and return the bearer
    token. Used with an in-loop ASGITransport client so the global DB engine /
    ClickHouse client stay bound to a single event loop."""
    from backend.app.core.config import settings

    resp = await ac.post(
        "/api/auth/login",
        json={"email": settings.admin_email, "password": settings.admin_password},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"admin login failed: {resp.status_code} {resp.text}")
    return resp.json()["access_token"]


async def sign_out(ac, url: str, body: dict[str, Any], **kwargs: Any) -> Any:
    """POST the report sign-out at ``url`` as the sign-out dialogs do, and return
    the last response.

    An acknowledgement carries the fingerprint of the concerns its gate's refusal listed, so
    none is given blind: the sign-out is sent with no acknowledgement first and, each time a
    gate refuses that ``body`` acknowledges, again with that acknowledgement and the
    fingerprint the refusal carried (``backend/tests/_signout_dialogs.py``). The response is
    the sign-out, or a refusal ``body`` does not acknowledge. ``kwargs`` go to each POST.
    """
    from backend.tests._signout_dialogs import acknowledging, without_acknowledgements

    sent = without_acknowledgements(body)
    while True:
        response = await ac.post(url, json=sent, **kwargs)
        try:
            payload = response.json()
        except ValueError:
            return response
        detail = payload.get("detail") if isinstance(payload, dict) else None
        following = acknowledging(sent, response.status_code, detail, body)
        if following is None:
            return response
        sent = following


async def carrier_summary_up_to_date() -> None:
    """Bring the Variant Explorer's carrier summary up to date for every family, as the
    variant-carrier worker does after a write (``variant_carrier_summary``). The tests call
    the API in-process without the app's lifespan, so no worker runs."""
    from backend.app.services.variant_carrier_summary import reconcile_all_variant_carriers

    await reconcile_all_variant_carriers()


def stage_golden_trio(
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
    label: str,
    family: str = FAMILY_ID,
) -> tuple[Path, pytest.MonkeyPatch]:
    """Copy the committed golden-trio package into a temp folder of its own (``label``, named
    ``family``) and authorize that folder's parent as an import root, until the requesting
    fixture ends. Returns the package folder and the monkeypatch, so a module can patch more
    and have it undone with the import root. Each module stages its own copy: the isolation of
    its imports stays per module."""
    from backend.app.core.config import settings

    if not (GOLDEN_TRIO / "manifest.yaml").exists():
        pytest.fail(
            "golden_trio fixture missing: it is committed, so restore it "
            "(scripts/generate_golden_trio.py rebuilds it)"
        )
    root = tmp_path_factory.mktemp(label) / family
    shutil.copytree(GOLDEN_TRIO, root)
    mp = pytest.MonkeyPatch()
    # The importer rejects paths outside FAMILY_IMPORT_ROOTS.
    mp.setattr(settings, "family_import_roots", [str(root.parent)])
    request.addfinalizer(mp.undo)
    return root, mp


async def import_golden_trio(root: Path) -> dict[str, Any]:
    """Set up a project, run the real package import, and read back per-stage
    facts. Returns a plain dict so the test asserts synchronously."""
    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import family_package_import as package_import
    from backend.app.services.clickhouse_variant_storage import (
        count_family_small_variants,
        count_family_structural_variants,
        ensure_clickhouse_variant_tables,
    )
    from backend.app.services.clickhouse_interval_tracks import count_interval_track_source_rows
    from backend.app.services.family_metadata_context import build_family_metadata_context
    from backend.app.services.clickhouse_family_variants import get_family_small_variants_page
    from backend.app.services.repeat_expansion_pg import seed_builtin_repeat_catalog

    await ensure_postgres_schema()
    await init_clickhouse_schema()
    await ensure_clickhouse_variant_tables(ASSEMBLY)

    sessionmaker = get_postgres_sessionmaker()

    async with sessionmaker() as session:
        admin, project_id, assembly_id = await ensure_e2e_project(session)
        await seed_builtin_repeat_catalog(session)
        # The phenotype import drops HPO terms not present in hpo_term. CI does not
        # bootstrap the ontology (HPO_BOOTSTRAP_ON_STARTUP=false), so seed the golden
        # fixture's term deterministically — otherwise the HPO assertion is
        # environment-dependent (passes locally where the ontology is loaded, fails
        # on a fresh CI database).
        await seed_hpo_term(session, "HP:0001250", "Seizure")
        await session.commit()

    async with sessionmaker() as session:
        result = await package_import.execute_family_package_import(
            session,
            folder_path=str(root),
            manifest_text=kept_manifest(root),
            project_id=project_id,
            dry_run=False,
            user=admin,
            conflict_mode="overwrite",
        )

    facts: dict[str, Any] = {
        "project_id": project_id,
        "assembly_id": assembly_id,
        "completed": result.completed,
        "error": result.error,
        "family_id": result.family_id,
        "dataset_status": {d.dataset_type: d.status for d in result.datasets},
        "dataset_message": {d.dataset_type: d.message for d in result.datasets},
        "logs_tail": result.logs[-3:] if result.logs else [],
    }

    async with sessionmaker() as session:
        family_uuid = (
            await session.execute(
                text("SELECT id::text FROM families WHERE family_id = :f"), {"f": FAMILY_ID}
            )
        ).scalar_one()
        facts["family_uuid"] = family_uuid

        facts["n_samples"] = (
            await session.execute(
                text("SELECT count(*) FROM samples WHERE family_id = CAST(:f AS uuid)"),
                {"f": family_uuid},
            )
        ).scalar_one()
        facts["n_members"] = (
            await session.execute(
                text("SELECT count(*) FROM family_members WHERE family_id = CAST(:f AS uuid)"),
                {"f": family_uuid},
            )
        ).scalar_one()
        facts["member_roles"] = {
            r["sample_id"]: r["role"]
            for r in (
                await session.execute(
                    text(
                        """
                        SELECT s.sample_id, fm.role
                        FROM family_members fm JOIN samples s ON s.id = fm.sample_id
                        WHERE fm.family_id = CAST(:f AS uuid)
                        """
                    ),
                    {"f": family_uuid},
                )
            ).mappings().all()
        }
        facts["n_hpo"] = (
            await session.execute(
                text(
                    """
                    SELECT count(*) FROM individual_hpo ih
                    JOIN samples s ON s.id = ih.sample_id
                    WHERE s.family_id = CAST(:f AS uuid)
                    """
                ),
                {"f": family_uuid},
            )
        ).scalar_one()

        repeat = (
            await session.execute(
                text(
                    """
                    SELECT re.status, re.pathogenic_min, re.gene, re.locus_id, s.sample_id
                    FROM repeat_expansions re JOIN samples s ON s.id = re.sample_id
                    WHERE s.family_id = CAST(:f AS uuid) AND re.locus_id = 'HD_HTT'
                    ORDER BY s.sample_id
                    """
                ),
                {"f": family_uuid},
            )
        ).mappings().all()
        facts["repeat_rows"] = [dict(r) for r in repeat]

        facts["paraphase_genes"] = [
            r
            for r in (
                await session.execute(
                    text(
                        """
                        SELECT pr.gene_symbol
                        FROM sample_paraphase_results pr JOIN samples s ON s.id = pr.sample_id
                        WHERE s.family_id = CAST(:f AS uuid)
                        ORDER BY pr.gene_symbol
                        """
                    ),
                    {"f": family_uuid},
                )
            ).scalars().all()
        ]

        # SUM(row_count) across coverage source registry rows...
        facts["coverage_total_rows"] = await count_interval_track_source_rows(
            session, family_uuid=family_uuid, track_type="coverage"
        )
        # ...and the number of registry entries (one per sample's coverage BED).
        facts["coverage_source_count"] = (
            await session.execute(
                text(
                    """
                    SELECT count(*) FROM sample_interval_track_sources
                    WHERE family_id = CAST(:f AS uuid) AND track_type = 'coverage'
                    """
                ),
                {"f": family_uuid},
            )
        ).scalar_one()

        # Read path: build the same context the API uses and page the family.
        context = await build_family_metadata_context(
            session, family_identifier=FAMILY_ID, user=admin, project_id=project_id
        )
        ch_page = await get_family_small_variants_page(
            session, context=context, page=1, page_size=100, inheritance="compound_het"
        )
        facts["comp_het_groups"] = [
            {
                "gene": g.gene,
                "n": len(g.variants),
                "pairs": [
                    {"variant_ids": pair.variant_ids, "phase": pair.phase, "phase_evidence": pair.phase_evidence}
                    for pair in g.pairs
                ],
            }
            for g in getattr(ch_page, "variant_groups", [])
        ]

    # The SV second hit is read on the assembly's transcripts, of which the fixture ships none. The
    # family's SV index keeps the gene after this until the family's SVs change. In a session of its
    # own: a session reads the length of the longest transcript once.
    async with sessionmaker() as session:
        await set_coding_gene(session, assembly_id, "BRCA2", BRCA2_EXONS)
        try:
            brca2_page = await get_family_small_variants_page(
                session, context=context, page=1, page_size=100, gene="BRCA2"
            )
            brca2_pair_pages = {
                (search, ranked): await get_family_small_variants_page(
                    session, context=context, page=1, page_size=100, gene="BRCA2", inheritance=search,
                    prioritize=ranked,
                )
                for search in ("compound_het", "recessive", "all_compound_het_grouped")
                for ranked in (False, True)
            }
        finally:
            await set_coding_gene(session, assembly_id, "BRCA2")
        facts["brca2_sv_second_hits"] = [
            v.sv_second_hit.model_dump() for v in brca2_page.variants if v.sv_second_hit is not None
        ]
        # Each search that looks for pairs, plain and ranked: its total, and each SV with its pairs.
        facts["brca2_sv_pairs"] = {
            search: (
                page.total,
                [
                    (group.gene, [v.id for v in group.variants], sv.sv_id, sv.inherited_from,
                     [pair.model_dump() for pair in sv.pairs])
                    for group in page.variant_groups
                    for sv in group.svs
                ],
            )
            for search, page in brca2_pair_pages.items()
        }

    facts["n_small_variants"] = await count_family_small_variants(
        ASSEMBLY, family_uuid, project_ids=[project_id]
    )
    facts["n_structural_variants"] = await count_family_structural_variants(
        ASSEMBLY, family_uuid, project_ids=[project_id]
    )
    facts["structural_variant_record_ids"] = await structural_variant_record_ids(family_uuid)
    return facts


async def structural_variant_record_ids(family_uuid: str, source: str = "needlr") -> dict[str, list[Any]]:
    """Each of the family's ``source`` SVs by its stored id, with the record ID each of its
    annotations keeps (the caller's ID), read from the details as stored."""
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services.clickhouse_variant_ids import _structural_table_name
    from backend.app.services.variant_query_common import _collect_annotations, _decode_json_payload

    rows = await execute_clickhouse(
        f"SELECT variantId, annotationsJson FROM {_structural_table_name(ASSEMBLY, 'variants/details')} FINAL "
        "WHERE family_guid = %(family_guid)s AND source = %(source)s ORDER BY variantId",
        {"family_guid": family_uuid, "source": source},
    )
    return {
        str(variant_id): [
            annotation.get("id") for annotation in _collect_annotations(_decode_json_payload(payload))
        ]
        for variant_id, payload in rows
    }
