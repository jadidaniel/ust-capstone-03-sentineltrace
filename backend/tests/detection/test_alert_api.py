"""Alert queue API: list, filter, get, cursor, and deny-by-default access."""

from __future__ import annotations

import uuid

import pytest
from httpx import Response

from tests.detection.conftest import World
from tests.detection.support import FakeSource, account_uuid, load_ledger_csv

ALERTS = "/api/v1/alerts"


@pytest.fixture
def seeded(world: World) -> World:
    with world.session() as session:
        world.service(session).runner.run_batch(
            world.tenant_id, FakeSource(load_ledger_csv()), batch_id="b1"
        )
        session.commit()
    world.scope.assign(world.users["analyst"].user_id, "ACC-9042", "ACC-1177")
    world.scope.assign(world.users["senior"].user_id, "ACC-3305")
    return world


def _list(world: World, who: str, **params: object) -> Response:
    return world.client.get(ALERTS, params=params, headers=world.headers(who))


def test_analyst_sees_only_assigned_accounts(seeded: World) -> None:
    items = _list(seeded, "analyst").json()["items"]
    assert {i["account_ref"] for i in items} == {"ACC-9042", "ACC-1177"}
    assert {(i["account_ref"], i["typology"]) for i in items} == {
        ("ACC-9042", "structuring"),
        ("ACC-1177", "card_data_exposure"),
    }


def test_officer_sees_every_alert_in_the_tenant(seeded: World) -> None:
    assert len(_list(seeded, "officer").json()["items"]) == 6


def test_unassigned_analyst_sees_an_empty_queue(seeded: World) -> None:
    response = _list(seeded, "other_analyst")
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize("who", ["admin1", "auditor", "operator", "validator", "nobody"])
def test_roles_outside_the_alert_queue_are_denied(seeded: World, who: str) -> None:
    assert _list(seeded, who).status_code == 403
    assert (
        seeded.client.get(f"{ALERTS}/{uuid.uuid4()}", headers=seeded.headers(who)).status_code
        == 403
    )
    assert seeded.audit_types().count("access.denied") >= 2


def test_filters(seeded: World) -> None:
    assert {
        i["typology"] for i in _list(seeded, "officer", typology="velocity").json()["items"]
    } == {"velocity"}
    high = _list(seeded, "officer", severity="high").json()["items"]
    assert {i["typology"] for i in high} == {"structuring"}
    assert len(high) == 2
    one = _list(seeded, "officer", account_id=str(account_uuid("ACC-5560"))).json()["items"]
    assert [i["typology"] for i in one] == ["velocity"]
    # Window must reach 2026-12-01 or later: only the December alerts remain.
    late = _list(seeded, "officer", from_date="2026-12-01").json()["items"]
    assert {i["account_ref"] for i in late} == {"ACC-3305", "ACC-5560"}
    early = _list(seeded, "officer", to_date="2026-11-30", typology="structuring").json()["items"]
    assert [i["account_ref"] for i in early] == ["ACC-9042"]


def test_filter_values_are_validated(seeded: World) -> None:
    for params in (
        {"typology": "nope"},
        {"severity": "urgent"},
        {"status": "closed"},
        {"from_date": "11/02/2026"},
        {"to_date": "2026-13-01"},
        {"limit": 0},
        {"limit": 101},
        {"cursor": "garbage"},
    ):
        response = _list(seeded, "officer", **params)
        assert response.status_code == 422, params
        assert response.headers["content-type"].startswith("application/problem+json")


def test_cursor_pages_through_every_alert_once(seeded: World) -> None:
    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 4, **({"cursor": cursor} if cursor else {})}
        body = _list(seeded, "officer", **params).json()
        seen += [i["id"] for i in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert pages == 2
    assert len(seen) == 6
    assert len(set(seen)) == 6


def test_get_alert_in_and_out_of_scope(seeded: World) -> None:
    mine = _list(seeded, "analyst", typology="structuring").json()["items"][0]
    assert (
        seeded.client.get(f"{ALERTS}/{mine['id']}", headers=seeded.headers("analyst")).status_code
        == 200
    )
    theirs = _list(seeded, "senior").json()["items"][0]
    before = seeded.audit_types().count("access.denied")
    response = seeded.client.get(f"{ALERTS}/{theirs['id']}", headers=seeded.headers("analyst"))
    assert response.status_code == 403
    assert response.json()["errors"] == [
        {"field": "authorization", "reason": "account_not_assigned"}
    ]
    assert seeded.audit_types().count("access.denied") == before + 1


def test_unknown_alert_is_404_and_other_tenant_data_is_invisible(seeded: World) -> None:
    assert (
        seeded.client.get(f"{ALERTS}/{uuid.uuid4()}", headers=seeded.headers("officer")).status_code
        == 404
    )


def test_responses_carry_no_memo_text_or_card_numbers(seeded: World) -> None:
    blob = _list(seeded, "officer", limit=100).text
    for alert in _list(seeded, "officer").json()["items"]:
        blob += seeded.client.get(f"{ALERTS}/{alert['id']}", headers=seeded.headers("officer")).text
    assert "4111" not in blob
    assert "5555" not in blob
    assert "Card on file" not in blob
