"""The indication editor saves the list it read, and only that (E2E).

The editor saves the family's whole list of indications as the family page read it, with the
version it read (``FamilyOut.indications_version``):

* A save made from another version is refused (409) and changes nothing: another save or an
  import changed the indications since the list was read, and the save would put back what they
  changed.
* A save that adds an indication to a family with one is refused (400) unless the administrator
  confirms that indication 1's statuses, which a PED upload took from the members' own, are those
  of its disorder (``first_indication_confirmed``); confirmed, indication 1 keeps them.
* A member's removal leaves its row inactive (``family_members.active``), and its statuses for an
  indication (``family_indication_members``) with it. A save names only the family's active
  members, so the family's indications list only those (``family_indications._READ_MEMBERS``):
  the editor never sends the removed member back, and its next save drops the member's row.

Over the real API (an in-process ``httpx.ASGITransport`` client), Postgres and ClickHouse, on a
family of four built with the Family Builder (synthetic IDs):

* an indication lists the father as its affected parent, the proband as its index and the sibling
  as unaffected (``PUT /api/families/{family}/indications``);
* a second save made from the family as it was read before that one is refused (409);
* the sibling is removed (``PUT /api/families/{family}/structure``);
* the family's indication then lists the father and the proband only, and saving the list the
  family page read stores it (200), leaving no row of the sibling's;
* the family's clinical audit trail holds one event for each change of its indications, each
  naming what made it (``family_indication_writer.set_family_indications``): the editor's first
  save, not the one that stores the list as it reads, and for a second family the indication a PED
  upload sets;
* on that second family, a save adding a second indication is refused without the confirmation of
  indication 1's statuses and stored with it.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``e2e`` job sets it.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from backend.tests.e2e._harness import capture, ensure_postgres_schema

pytestmark = pytest.mark.integration

# IDs no other test uses: a sample ID is unique across families.
FAMILY = "FAMINDREM01"
FATHER, MOTHER, PROBAND, SIBLING = "INDREMFATHER01", "INDREMMOTHER01", "INDREMPROBAND01", "INDREMSIB01"
PED_FAMILY = "FAMINDPED01"
PED_TEXT = "FAMINDPED01 INDPEDFATHER01 0 0 1 2\nFAMINDPED01 INDPEDCHILD01 INDPEDFATHER01 0 2 2\n"


async def _indication_events(family_id: str) -> list[tuple[str, str, int, int]]:
    """Each change of the family's indications on its clinical audit trail, in order: what made it,
    its summary, and how many indications it held before and after."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT metadata ->> 'source', summary, jsonb_array_length(before -> 'indications'), "
                    "jsonb_array_length(after -> 'indications') "
                    "FROM clinical_audit_events WHERE family_identifier = :family_id "
                    "AND action = 'family_indications_set' ORDER BY created_at, id"
                ),
                {"family_id": family_id},
            )
        ).all()
    return [(str(source), str(summary), int(before), int(after)) for source, summary, before, after in rows]


async def _rows() -> list[tuple[str, bool]]:
    """Each member a row of the family's indications names, and whether the family holds it."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    async with get_postgres_sessionmaker()() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT s.sample_id, fm.active FROM family_indication_members m "
                    "JOIN samples s ON s.id = m.sample_id "
                    "JOIN family_members fm ON fm.family_id = m.family_id AND fm.sample_id = m.sample_id "
                    "JOIN families f ON f.id = m.family_id WHERE f.family_id = :family_id ORDER BY 1"
                ),
                {"family_id": FAMILY},
            )
        ).all()
    return [(str(sample_id), bool(active)) for sample_id, active in rows]


async def _donor_rows_refused() -> list[str]:
    """The constraint that refuses each row the schema does not take: a donor stated under another
    model than XLR, or without one, and a donor that is neither the egg's nor the sperm's."""
    from sqlalchemy.exc import IntegrityError

    from backend.app.core.postgres import get_postgres_sessionmaker

    refused: list[str] = []
    for model, donor in (("AR", "egg"), (None, "sperm"), ("XLR", "embryo")):
        async with get_postgres_sessionmaker()() as session:
            with pytest.raises(IntegrityError) as error:
                await session.execute(
                    text(
                        "UPDATE family_indications SET inheritance_model = :model, clear_donor = :donor "
                        "WHERE position = 2 AND family_id = (SELECT id FROM families WHERE family_id = :family_id)"
                    ),
                    {"model": model, "donor": donor, "family_id": PED_FAMILY},
                )
            refused.append(
                next(name for name in ("clear_donor_model_check", "clear_donor_check") if name in str(error.value.orig))
            )
    return refused


def _saved(family: dict[str, Any]) -> dict[str, Any]:
    """The family's indications as the editor saves them unchanged (``heldEntry``)."""
    keys = ("sample_id", "clinical_status", "carrier_status", "carrier_type", "carrier_test", "pgt_role")
    return {
        "indications_version": family["indications_version"],
        "indications": [
            {
                "position": indication["position"],
                "label": indication["label"],
                "roi_query": indication["roi_query"],
                "inheritance_model": indication["inheritance_model"],
                "clear_donor": indication["clear_donor"],
                "causal_variants": indication["causal_variants"],
                "members": [{key: member[key] for key in keys} for member in indication["members"]],
            }
            for indication in family["indications"]
        ]
    }


async def _collect() -> dict[str, Any]:
    from httpx import ASGITransport, AsyncClient

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.main import app
    from backend.tests.e2e import _harness

    await ensure_postgres_schema()
    async with get_postgres_sessionmaker()() as session:
        _admin, project_id, _assembly_id = await _harness.ensure_e2e_project(session)

    out: dict[str, Any] = {}
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://e2e") as ac:
        token = await _harness.login_admin_token(ac)
        ac.headers["Authorization"] = f"Bearer {token}"
        # overwrite: a second run against the same database starts from the same family.
        out["created"] = capture(
            await ac.post(
                "/api/ped/manual",
                params={"overwrite": "true"},
                json={
                    "family_id": FAMILY,
                    "project_id": project_id,
                    "members": [
                        {"sample_id": FATHER, "sex": "male"},
                        {"sample_id": MOTHER, "sex": "female"},
                        {"sample_id": PROBAND, "sex": "female", "father_id": FATHER, "mother_id": MOTHER, "is_proband": True},
                        {"sample_id": SIBLING, "sex": "male", "father_id": FATHER, "mother_id": MOTHER},
                    ],
                },
            )
        )
        indications = f"/api/families/{FAMILY}/indications"
        read_before = capture(await ac.get(f"/api/families/{FAMILY}"))["json"]
        out["set"] = capture(
            await ac.put(
                indications,
                json={
                    "indications_version": read_before["indications_version"],
                    "indications": [
                        {
                            "label": "Disorder",
                            "inheritance_model": "AD",
                            "members": [
                                {"sample_id": FATHER, "clinical_status": "affected", "pgt_role": "affected_parent"},
                                {"sample_id": PROBAND, "clinical_status": "affected", "pgt_role": "index"},
                                {"sample_id": SIBLING, "clinical_status": "unaffected"},
                            ],
                        }
                    ]
                },
            )
        )
        # Another editor opened before the save above: its list is the one that save replaced.
        out["stale"] = capture(await ac.put(indications, json={**_saved(read_before), "indications": []}))
        out["after_stale"] = capture(await ac.get(f"/api/families/{FAMILY}"))["json"]["indications"]
        out["removed"] = capture(
            await ac.put(f"/api/families/{FAMILY}/structure", json={"remove_members": [SIBLING]})
        )
        out["rows_after_removal"] = await _rows()
        family = capture(await ac.get(f"/api/families/{FAMILY}"))["json"]
        out["read"] = family["indications"]
        out["saved"] = capture(await ac.put(indications, json=_saved(family)))
        out["rows_after_save"] = await _rows()
        out["events"] = await _indication_events(FAMILY)
        out["trail"] = capture(await ac.get(f"/api/families/{FAMILY}/clinical-audit", params={"limit": 50}))

        out["ped"] = capture(
            await ac.post(
                "/api/ped/upload",
                params={"project_id": project_id, "overwrite": "true"},
                files={"file": (f"{PED_FAMILY}.ped", PED_TEXT.encode(), "text/plain")},
                data={"inheritance_model": "AD"},
            )
        )
        out["ped_events"] = await _indication_events(PED_FAMILY)

        ped_family = capture(await ac.get(f"/api/families/{PED_FAMILY}"))["json"]
        out["ped_read"] = ped_family["indications"]
        held = _saved(ped_family)
        added = {**held, "indications": [*held["indications"], {"label": "Disorder B", "members": []}]}
        ped_indications = f"/api/families/{PED_FAMILY}/indications"
        out["unconfirmed"] = capture(await ac.put(ped_indications, json=added))
        out["confirmed"] = capture(await ac.put(ped_indications, json={**added, "first_indication_confirmed": True}))

        # The second disorder tested for with an egg donor: stated under the wrong model, then under XLR.
        now = _saved(out["confirmed"]["json"])
        for name, model in (("donor_refused", "AR"), ("donor", "XLR")):
            second = {**now["indications"][1], "inheritance_model": model, "clear_donor": "egg"}
            out[name] = capture(
                await ac.put(ped_indications, json={**now, "indications": [now["indications"][0], second]})
            )
        out["donor_read"] = capture(await ac.get(f"/api/families/{PED_FAMILY}"))["json"]["indications"]
        out["donor_trail"] = capture(await ac.get(f"/api/families/{PED_FAMILY}/clinical-audit", params={"limit": 50}))
        out["rows_refused"] = await _donor_rows_refused()
    return out


@pytest.fixture(scope="module")
def snap() -> dict[str, Any]:
    from backend.tests.e2e import _harness

    return _harness.run_async(_collect)


def test_a_save_made_from_indications_another_save_changed_since_is_refused(snap: dict[str, Any]) -> None:
    assert snap["set"]["status"] == 200, snap["set"]["text"]
    assert snap["stale"]["status"] == 409, snap["stale"]["text"]
    assert "changed since they were read" in snap["stale"]["json"]["detail"]
    # The refused save cleared nothing.
    assert snap["after_stale"] == snap["set"]["json"]["indications"]


def test_the_family_s_indication_lists_only_the_members_it_holds(snap: dict[str, Any]) -> None:
    for name in ("created", "set", "removed"):
        assert snap[name]["status"] == 200, (name, snap[name]["text"])
    # The removed member's row is still there, its member inactive: the reader leaves it out.
    assert (SIBLING, False) in snap["rows_after_removal"]
    (indication,) = snap["read"]
    assert [member["sample_id"] for member in indication["members"]] == [FATHER, PROBAND]


def test_the_editor_saves_the_list_it_read_after_a_member_s_removal(snap: dict[str, Any]) -> None:
    assert snap["saved"]["status"] == 200, snap["saved"]["text"]
    assert snap["rows_after_save"] == [(FATHER, True), (PROBAND, True)]
    (indication,) = snap["saved"]["json"]["indications"]
    statuses = {member["sample_id"]: (member["clinical_status"], member["pgt_role"]) for member in indication["members"]}
    assert statuses == {FATHER: ("affected", "affected_parent"), PROBAND: ("affected", "index")}


def test_each_change_of_the_indications_is_on_the_clinical_audit_trail(snap: dict[str, Any]) -> None:
    # The first save. The refused one changes nothing, and the save after the sibling's removal
    # stores the list as it reads: neither is a change.
    assert snap["events"] == [("editor", "Indications set by the indication editor: Disorder", 0, 1)]
    # The family's trail serves the event, with the indications before and after.
    assert snap["trail"]["status"] == 200, snap["trail"]["text"]
    [served] = [event for event in snap["trail"]["json"]["events"] if event["action"] == "family_indications_set"]
    assert served["before"] == {"indications": []}
    assert [item["label"] for item in served["after"]["indications"]] == ["Disorder"]
    assert snap["ped"]["status"] == 200, snap["ped"]["text"]
    assert snap["ped_events"] == [("ped_upload", "Indications set by a PED upload: Indication", 0, 1)]


def test_a_second_indication_needs_the_confirmation_of_indication_1_s_statuses(snap: dict[str, Any]) -> None:
    from backend.app.services.family_indication_editor import FIRST_INDICATION_UNCONFIRMED

    assert snap["unconfirmed"]["status"] == 400, snap["unconfirmed"]["text"]
    assert snap["unconfirmed"]["json"]["detail"] == FIRST_INDICATION_UNCONFIRMED
    assert snap["confirmed"]["status"] == 200, snap["confirmed"]["text"]
    (read,) = snap["ped_read"]
    first, second = snap["confirmed"]["json"]["indications"]
    # Indication 1 keeps the statuses the PED gave it; the new one lists no member.
    assert first["members"] == read["members"]
    assert any(member["clinical_status"] == "affected" for member in first["members"])
    assert (second["label"], second["members"]) == ("Disorder B", [])


def test_the_donor_an_indication_states_is_saved_read_back_and_on_the_audit_trail(snap: dict[str, Any]) -> None:
    assert snap["donor_refused"]["status"] == 400, snap["donor_refused"]["text"]
    assert snap["donor_refused"]["json"]["detail"] == "Only an XLR indication states a donor's status"
    assert snap["donor"]["status"] == 200, snap["donor"]["text"]
    assert [item["clear_donor"] for item in snap["donor_read"]] == [None, "egg"]
    assert snap["donor_read"] == snap["donor"]["json"]["indications"]
    # The trail holds the statement as it was and as it is.
    (stated,) = [
        event for event in snap["donor_trail"]["json"]["events"]
        if event["action"] == "family_indications_set"
        and event["after"]["indications"][-1].get("clear_donor") == "egg"
    ]
    assert stated["before"]["indications"][-1]["clear_donor"] is None


def test_the_database_takes_a_donor_only_where_a_call_reads_it(snap: dict[str, Any]) -> None:
    assert snap["rows_refused"] == ["clear_donor_model_check", "clear_donor_model_check", "clear_donor_check"]
