"""CNN face screening: engine behaviour with a fake embedder (no torch, no weights, no network)."""

import pytest
from fastapi.testclient import TestClient

from app.agents import InvestigationPipeline
from app.api import create_app
from app.guardrails.middleware import GatewayState
from app.kyc_cnn import (
    CnnFaceScreener,
    EngineUnavailable,
    TorchFaceEmbedder,
    combine_image_results,
    cosine,
)
from app.kyc_screening import load_watchlist
from tests.test_kyc import ANALYST, OFFICER, SECRET, FakeRouter, auth, photo_bytes, screen

ENTRIES = load_watchlist()[:3]
PHOTOS = {e.entity_id: e.entity_id.encode() for e in ENTRIES}  # fake "photos": the id bytes


class FakeEmbedder:
    """Maps fake photo bytes to fixed vectors; ``None`` means no face."""

    def __init__(self, table, fail=False):
        self.table, self.fail, self.calls = table, fail, 0

    def embed(self, png):
        self.calls += 1
        if self.fail:
            raise EngineUnavailable("boom")
        return self.table.get(png)


TABLE = {b"WL-001": [1, 0, 0], b"WL-002": [0, 1, 0], b"WL-003": [0, 0, 1]}


def screener(table=None, **kw):
    return CnnFaceScreener(FakeEmbedder({**TABLE, **(table or {})}), ENTRIES, PHOTOS, **kw)


def test_cosine():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0) and cosine([1, 0], [0, 1]) == 0.0 and cosine([0, 0], [1, 0]) == 0.0


def test_same_face_above_threshold_raises_an_alert_for_that_entity():
    result = screener({b"cust": [0.98, 0.1, 0]}).screen(b"cust")
    assert result["status"] == "match" and result["triggers_alert"] and result["provider"] == "cnn"
    assert result["matches"][0]["entity_id"] == "WL-001" and result["matches"][0]["match_type"] == "image"


def test_different_face_below_threshold_is_no_match():
    result = screener({b"cust": [0.5, 0.5, 0.5]}).screen(b"cust")
    assert result["status"] == "no_match" and not result["triggers_alert"]


def test_no_face_in_customer_photo_is_inconclusive_never_a_clear():
    result = screener().screen(b"no-face")
    assert result["status"] == "inconclusive" and not result["triggers_alert"]


def test_engine_failure_is_unavailable_not_a_clear():
    s = CnnFaceScreener(FakeEmbedder(TABLE, fail=True), ENTRIES, PHOTOS)
    assert s.screen(b"x")["status"] == "unavailable"


def test_reference_embeddings_are_built_once():
    s = screener({b"cust": [1, 0, 0]})
    s.screen(b"cust")
    s.screen(b"cust")
    assert s.embedder.calls == len(ENTRIES) + 2


def test_no_face_in_any_reference_is_not_screened():
    s = CnnFaceScreener(FakeEmbedder({}), ENTRIES, PHOTOS)
    assert s.screen(b"x")["status"] == "not_screened"


def test_threshold_is_configurable_and_validated(monkeypatch):
    assert screener({b"cust": [0.8, 0.6, 0]}, threshold=0.9).screen(b"cust")["status"] == "no_match"
    with pytest.raises(ValueError):
        screener(threshold=1.5)
    monkeypatch.setenv("FACE_MATCH_THRESHOLD", "0.999")
    assert screener({b"cust": [0.98, 0.1, 0]}).screen(b"cust")["status"] == "no_match"


def test_torch_embedder_reports_unavailable_when_weights_are_missing(tmp_path):
    with pytest.raises(EngineUnavailable):
        TorchFaceEmbedder(tmp_path).embed(b"png")


def test_combine_flags_disagreement_and_either_alert_wins():
    cnn = {"status": "no_match", "triggers_alert": False, "matches": [], "note": "low"}
    llm = {"status": "match", "triggers_alert": True, "matches": [{"entity_id": "WL-004"}], "note": "same"}
    both = combine_image_results(cnn, llm)
    assert both["triggers_alert"] and "disagree" in both["note"]
    agree = combine_image_results(cnn, {**llm, "triggers_alert": False, "status": "no_match", "matches": []})
    assert not agree["triggers_alert"] and "disagree" not in agree["note"]


# ------------------------------------------------------------------ through the API
def api_with(monkeypatch, tmp_path, engine, embedder, router=None):
    monkeypatch.setenv("IMAGE_SCREENING_ENABLED", "true")
    monkeypatch.setenv("IMAGE_ENGINE", engine)
    pipeline = InvestigationPipeline(
        router=router or FakeRouter(), officers=frozenset({OFFICER}),
        guard_state=GatewayState(audit_path=tmp_path / "a.jsonl"),
    )
    return TestClient(create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline,
                                 mock_issuer=True, face_embedder=embedder))


class AnyFace:
    """Every reference and the customer share one vector: always a CNN match for the first entity."""

    def embed(self, png):
        return [1.0, 0.0]


def image_attr(body):
    return next(a for a in body["result"]["attributes"] if a["attribute"] == "image")


def test_default_engine_is_cnn_and_a_match_raises_the_alert(monkeypatch, tmp_path):
    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace())
    body = screen(client, photo=photo_bytes()).json()
    img = image_attr(body)
    assert body["result"]["alert"] and img["triggers_alert"] and img["matches"][0]["match_type"] == "image"


def test_cnn_engine_never_calls_the_llm_router(monkeypatch, tmp_path):
    class Boom(FakeRouter):
        def chat(self, *a, **k):
            raise AssertionError("LLM must not be called for IMAGE_ENGINE=cnn")

    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace(), router=Boom())
    assert screen(client, photo=photo_bytes()).status_code == 201


def test_both_engines_run_and_a_disagreement_is_noted(monkeypatch, tmp_path):
    import json

    class NoFace:
        def embed(self, png):
            return None

    router = FakeRouter(image_text=json.dumps({"entity_id": "WL-004", "confidence": 0.97, "reason": "same"}))
    client = api_with(monkeypatch, tmp_path, "both", NoFace(), router=router)
    img = image_attr(screen(client, photo=photo_bytes()).json())
    assert img["triggers_alert"] and "disagree" in img["note"]


def test_bad_engine_name_is_refused_at_start(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError):
        api_with(monkeypatch, tmp_path, "gpu-magic", AnyFace())


def test_image_matches_carry_list_name_status_and_score_for_the_ui():
    from app.kyc_screening import CustomerIntake, screen_profile

    intake = CustomerIntake("Priya Sample", "", "1 Test Street, Nowhere", "IN", "passport", "IN", "2030-01-01", "verified")
    image = {"status": "match", "triggers_alert": True, "note": "",
             "matches": [{"entity_id": "WL-001", "confidence": 0.91, "match_type": "image"}]}
    m = next(a for a in screen_profile(intake, load_watchlist(), image=image).attributes if a.attribute == "image").matches[0]
    assert m["list_name"] == "Volkov Meridian Holdings" and m["score"] == 0.91 and m["list_status"]


# ------------------------------------------------------------------ watchlist reference photo route
def test_match_carries_the_threshold():
    result = screener({b"cust": [0.98, 0.1, 0]}).screen(b"cust")
    assert result["threshold"] == 0.70 and result["matches"][0]["threshold"] == 0.70


def test_api_match_exposes_threshold_to_the_ui(monkeypatch, tmp_path):
    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace())
    m = image_attr(screen(client, photo=photo_bytes()).json())["matches"][0]
    assert m["threshold"] == 0.70 and m["score"] == m["confidence"]


def test_watchlist_photo_route_serves_known_entity_png(monkeypatch, tmp_path):
    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace())
    r = client.get("/onboarding/watchlist-photo/WL-004", headers=auth(ANALYST, "analyst"))
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n" and "no-store" in r.headers["cache-control"]
    assert r.headers.get("x-content-type-options") == "nosniff"  # same security headers as other routes


@pytest.mark.parametrize("bad", ["WL-999", "..%2F..%2F.env", "..%5Cdata", "%2e%2e/%2e%2e/app/api.py", "wl-004", "WL-004.png", "WL-004%00"])
def test_watchlist_photo_route_rejects_unknown_ids_and_traversal(monkeypatch, tmp_path, bad):
    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace())
    r = client.get(f"/onboarding/watchlist-photo/{bad}", headers=auth(ANALYST, "analyst"))
    assert r.status_code == 404 and not r.content.startswith(b"\x89PNG")


def test_watchlist_photo_route_needs_auth(monkeypatch, tmp_path):
    client = api_with(monkeypatch, tmp_path, "cnn", AnyFace())
    assert client.get("/onboarding/watchlist-photo/WL-004").status_code == 401
    assert client.get("/onboarding/watchlist-photo/WL-004", headers={"Authorization": "Bearer nope"}).status_code == 401
