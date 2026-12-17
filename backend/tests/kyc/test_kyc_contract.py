"""ADR-006 contract: no ID-number field in the KYC API, schemas or tables. Migration 0002."""

import logging
import re
from typing import Any

import pytest
from alembic import command
from sqlalchemy import Engine, inspect

import app.modules.kyc.models  # noqa: F401
from app.core.database import Base
from tests.kyc.conftest import API, Rig
from tests.kyc.kyc_support import ID_SHAPES, form
from tests.persistence.conftest import alembic_config, make_sqlite_memory_engine

_ID_TOKENS = {"aadhaar", "aadhar", "pan", "ssn", "passport", "licence", "license", "iban"}
_ID_NUMBER_RE = re.compile(
    r"(^|_)(id|identity|document|doc|national|tax|card|passport|licence|license|govt|government)"
    r"_?(number|no|num)($|_)"
)
KYC_TABLES = {"kyc_application", "kyc_attestation", "kyc_risk_rating", "kyc_decision"}


def _is_id_number_name(name: str) -> bool:
    lowered = name.lower()
    return bool(set(lowered.split("_")) & _ID_TOKENS) or _ID_NUMBER_RE.search(lowered) is not None


def _property_names(node: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                names.update(value)
            names |= _property_names(value)
    elif isinstance(node, list):
        for item in node:
            names |= _property_names(item)
    return names


def test_detector_catches_id_names_and_allows_ordinary_ones() -> None:
    for name in ["aadhaar_number", "pan_card", "passport_no", "ssn", "document_number"]:
        assert _is_id_number_name(name), name
    for name in ["vendor_ref", "document_type", "document_expiry", "mobile_masked", "kyc_status"]:
        assert not _is_id_number_name(name), name


def test_no_openapi_property_of_the_kyc_api_is_an_id_number(rig: Rig) -> None:
    schema = rig.app.openapi()
    kyc_paths = {path: spec for path, spec in schema["paths"].items() if path.startswith(API)}
    assert kyc_paths
    names = _property_names(kyc_paths) | _property_names(schema["components"]["schemas"])

    assert [n for n in sorted(names) if _is_id_number_name(n)] == []


def test_no_kyc_column_is_an_id_number() -> None:
    columns = [
        (table.name, column.name)
        for table in Base.metadata.sorted_tables
        if table.name in KYC_TABLES
        for column in table.columns
    ]

    assert {t for t, _ in columns} == KYC_TABLES
    assert [c for c in columns if _is_id_number_name(c[1])] == []


def test_no_migrated_kyc_column_is_an_id_number(sqlite_engine: Engine) -> None:
    inspector = inspect(sqlite_engine)

    offenders = [
        (table, column["name"])
        for table in KYC_TABLES
        for column in inspector.get_columns(table)
        if _is_id_number_name(column["name"])
    ]

    assert offenders == []


@pytest.mark.parametrize(
    "field",
    ["aadhaar_number", "pan_number", "passport_number", "ssn", "licence_number", "id_number"],
)
def test_an_id_number_field_is_refused_and_the_value_is_not_echoed(rig: Rig, field: str) -> None:
    value = ID_SHAPES["aadhaar"]()
    body = {**form(), field: value}

    response = rig.client.post(f"{API}/applications", json=body, headers=rig.headers("analyst"))

    assert response.status_code == 422
    assert field in {e["field"] for e in response.json()["errors"]}
    assert value not in response.text
    assert value.replace(" ", "") not in response.text


@pytest.mark.parametrize("kind", sorted(ID_SHAPES))
def test_id_shaped_name_or_address_is_refused_stored_nowhere_and_never_logged(
    rig: Rig, caplog: pytest.LogCaptureFixture, kind: str
) -> None:
    value = ID_SHAPES[kind]()
    caplog.set_level(logging.DEBUG)

    name_resp = rig.client.post(
        f"{API}/applications", json=form(full_name=f"Priya {value}"), headers=rig.headers("analyst")
    )
    addr_resp = rig.client.post(
        f"{API}/applications", json=form(address=f"Flat 2, {value}"), headers=rig.headers("analyst")
    )

    assert name_resp.status_code == addr_resp.status_code == 422
    assert name_resp.json()["errors"][0]["field"] == "full_name"
    assert addr_resp.json()["errors"][0]["field"] == "address"
    haystack = name_resp.text + addr_resp.text + caplog.text
    assert value not in haystack
    assert value.replace(" ", "") not in haystack
    listing = rig.client.get(f"{API}/applications", headers=rig.headers("analyst")).json()
    assert listing["total"] == 0


def test_migration_0002_adds_and_removes_only_the_kyc_tables() -> None:
    engine = make_sqlite_memory_engine()
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "0001")
    before = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "0002_kyc")
    after = set(inspect(engine).get_table_names())
    with engine.begin() as connection:
        command.downgrade(alembic_config(connection), "0001")
    reverted = set(inspect(engine).get_table_names())
    engine.dispose()

    assert after - before == KYC_TABLES
    assert reverted == before
