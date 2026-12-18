"""Rule versions and four-eyes activation (FR-DET-03), through the HTTP API."""

from __future__ import annotations

import uuid

import pytest
from httpx import Response
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.modules.detection.models import RuleVersion
from tests.detection.conftest import World

RULES = "/api/v1/admin/rules"


def _create(
    world: World, who: str, rule_key: str = "structuring", params: dict | None = None
) -> Response:
    return world.client.post(
        RULES,
        json={"rule_key": rule_key, "params": params or {"min_run": 4}},
        headers=world.headers(who),
    )


def test_list_starts_with_the_baseline_active_versions(world: World) -> None:
    response = world.client.get(RULES, headers=world.headers("admin1"))
    assert response.status_code == 200
    rows = response.json()
    assert {(r["rule_key"], r["version"], r["status"], r["is_baseline"]) for r in rows} == {
        ("structuring", "structuring@v1", "active", True),
        ("velocity", "velocity@v1", "active", True),
        ("card_data_exposure", "card_data_exposure@v1", "active", True),
    }
    structuring = next(r for r in rows if r["rule_key"] == "structuring")
    assert structuring["params"] == {"low": "9000", "high": "9999.99", "min_run": 3}


def test_create_makes_a_draft_with_the_next_version_number(world: World) -> None:
    response = _create(world, "admin1")
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["version"], body["status"], body["approved_by"]) == (
        "structuring@v2",
        "draft",
        None,
    )
    assert body["author_id"] == str(world.users["admin1"].user_id)
    assert body["params"]["min_run"] == 4
    assert body["params"]["low"] == "9000"
    assert "detection.rule_version_created" in world.audit_types()


def test_author_cannot_activate_their_own_version(world: World) -> None:
    rule_id = _create(world, "admin1").json()["id"]
    response = world.client.post(f"{RULES}/{rule_id}/activate", headers=world.headers("admin1"))
    assert response.status_code == 403
    assert response.json()["errors"] == [{"field": "authorization", "reason": "four_eyes_required"}]
    listing = world.client.get(RULES, headers=world.headers("admin1")).json()
    assert next(r for r in listing if r["id"] == rule_id)["status"] == "draft"
    assert "access.denied" in world.audit_types()


def test_a_second_person_activates_and_the_old_version_is_superseded(world: World) -> None:
    rule_id = _create(world, "admin1").json()["id"]
    # A Compliance Officer is a valid second approver.
    response = world.client.post(f"{RULES}/{rule_id}/activate", headers=world.headers("officer"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "active"
    assert body["approved_by"] == str(world.users["officer"].user_id)
    assert body["activated_at"] is not None
    rows = {
        r["version"]: r["status"]
        for r in world.client.get(RULES, headers=world.headers("admin1")).json()
    }
    assert rows["structuring@v1"] == "superseded"
    assert rows["structuring@v2"] == "active"
    assert "detection.rule_version_activated" in world.audit_types()


def test_activating_twice_is_a_conflict(world: World) -> None:
    rule_id = _create(world, "admin1").json()["id"]
    assert (
        world.client.post(
            f"{RULES}/{rule_id}/activate", headers=world.headers("admin2")
        ).status_code
        == 200
    )
    again = world.client.post(f"{RULES}/{rule_id}/activate", headers=world.headers("admin2"))
    assert again.status_code == 409
    assert again.json()["errors"][0]["reason"] == "already_active"


def test_unknown_rule_is_404(world: World) -> None:
    response = world.client.post(
        f"{RULES}/{uuid.uuid4()}/activate", headers=world.headers("admin2")
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("rule_key", "params", "field"),
    [
        ("mule_ring", {}, "rule_key"),
        ("structuring", {"min_run": 1}, "params"),
        ("structuring", {"low": "9999", "high": "9000"}, "params"),
        ("structuring", {"surprise": 1}, "params"),
        ("velocity", {"window_days": -1}, "params"),
        ("card_data_exposure", {"anything": True}, "params"),
    ],
)
def test_invalid_rule_parameters_are_refused_without_echoing_values(
    world: World, rule_key: str, params: dict, field: str
) -> None:
    response = _create(world, "admin1", rule_key, params)
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == field
    assert "surprise" not in response.text


@pytest.mark.parametrize("who", ["analyst", "senior", "auditor", "operator", "validator", "nobody"])
def test_other_roles_cannot_manage_rules(world: World, who: str) -> None:
    assert world.client.get(RULES, headers=world.headers(who)).status_code == 403
    assert _create(world, who).status_code == 403
    assert (
        world.client.post(
            f"{RULES}/{uuid.uuid4()}/activate", headers=world.headers(who)
        ).status_code
        == 403
    )


def test_unauthenticated_requests_get_401(world: World) -> None:
    assert world.client.get(RULES).status_code == 401
    assert world.client.get("/api/v1/alerts").status_code == 401


def test_database_refuses_self_approval_even_if_the_service_did_not(world: World) -> None:
    user = world.users["admin1"].user_id
    with world.session() as session:
        row = RuleVersion(
            id=uuid.uuid4(),
            tenant_id=world.tenant_id,
            rule_key="velocity",
            version_no=7,
            params={},
            status="active",
            is_baseline=False,
            author_id=user,
            approved_by=user,
        )
        session.add(row)
        with pytest.raises(IntegrityError):
            session.flush()


def test_database_allows_one_active_version_per_rule(world: World) -> None:
    with world.session() as session:
        world.service(session).rules.ensure_baseline(world.tenant_id)
        session.commit()
        admin, approver = world.users["admin1"].user_id, world.users["admin2"].user_id
        session.add(
            RuleVersion(
                id=uuid.uuid4(),
                tenant_id=world.tenant_id,
                rule_key="velocity",
                version_no=2,
                params={},
                status="active",
                is_baseline=False,
                author_id=admin,
                approved_by=approver,
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()
        count = session.scalar(text("select count(*) from rule_version where status = 'active'"))
        assert count == 3
        assert session.scalars(select(RuleVersion)).first() is not None
