"""Customer onboarding (KYC) screening: engine, photo intake, image path, API and privacy. Offline."""

import io
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from PIL import Image, PngImagePlugin

from app.agents import InvestigationPipeline
from app.api import create_app, issue_token
from app.audit import configure_tracing, reset_tracing
from app.aml_engine import DATA_DIR
from app.guardrails.middleware import GatewayState
from app.kyc_image import MATCH_CONFIDENCE, build_content, parse_answer, screen_face
from app.kyc_screening import (
    KycInputError,
    load_watchlist,
    mask_mobile,
    sanitize_photo,
    screen_address,
    screen_name,
    screen_profile,
    validate_intake,
)
from app.llm_router import _ollama_message

SECRET = "kyc-test-secret-at-least-32-characters-ok"
ANALYST, OFFICER = "analyst-1", "officer-1"
TODAY = date(2026, 12, 13)
ENTRIES = load_watchlist()


def form(**overrides):
    base = {
        "full_name": "Priya Sample",
        "mobile": "+91 98765 43210",
        "address": "1 Test Street, Nowhere",
        "country": "XX",
        "document_type": "passport",
        "issuing_country": "XX",
        "document_expiry": "2030-01-01",
        "kyc_status": "verified",
    }
    base.update(overrides)
    return base


def png_bytes(size=(64, 64), colour=(200, 40, 40), pnginfo=None) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, format="PNG", pnginfo=pnginfo)
    return out.getvalue()


# ------------------------------------------------------------------ watchlist data
def test_watchlist_has_ten_entities_with_photos_and_aliases():
    assert len(ENTRIES) == 10
    assert all((DATA_DIR / e.photo_file).exists() for e in ENTRIES)
    ilse = next(e for e in ENTRIES if e.primary_name == "Ilse Marrow Kantor")
    assert len(ilse.aliases) == 2 and len(ilse.countries) == 2  # several identities


# ------------------------------------------------------------------ name screening (FR-11)
def test_exact_name_scores_one_on_the_primary_name():
    result = screen_name("Volkov Meridian Holdings", ENTRIES)
    assert result.triggers_alert and result.matches[0]["match_type"] == "exact"
    assert result.matches[0]["score"] == 1.0 and result.matches[0]["matched_on"] == "primary"


def test_case_insensitive_exact_match():
    assert screen_name("volkov   MERIDIAN holdings", ENTRIES).matches[0]["match_type"] == "exact"


def test_alias_is_matched_and_reported_as_alias():
    hit = screen_name("Ilse M. Kantor", ENTRIES).matches[0]
    assert hit["entity_id"] == "WL-006" and hit["matched_on"] == "alias"
    assert hit["match_type"] == "alias"
    assert hit["matched_text"] == "Ilse M. Kantor"  # list text, not customer input


def test_near_alias_is_reported_as_alias_not_near():
    alias_hit = screen_name("S. Quil", ENTRIES).matches[0]
    assert alias_hit["entity_id"] == "WL-008" and alias_hit["matched_on"] == "alias"
    assert alias_hit["match_type"] == "alias"


def test_primary_name_hits_keep_exact_or_near():
    assert screen_name("Tomas Brindle Okafor", ENTRIES).matches[0]["match_type"] == "exact"
    near = screen_name("Tomas Brindle Okafo", ENTRIES).matches[0]
    assert near["matched_on"] == "primary" and near["match_type"] == "near"


def test_near_name_is_a_near_match():
    result = screen_name("Volkov Meridian Holding", ENTRIES)
    assert result.matches and result.matches[0]["match_type"] == "near"
    assert 0.9 <= result.matches[0]["score"] < 1.0


def test_unrelated_name_is_clear():
    result = screen_name("Acme Plumbing Ltd", ENTRIES)
    assert not result.triggers_alert and result.status == "no_match" and result.matches == []


def test_name_threshold_bounds():
    with pytest.raises(ValueError):
        screen_name("Volkov", ENTRIES, threshold=1.5)


# ------------------------------------------------------------------ address screening
def test_address_variant_with_different_punctuation_matches():
    assert screen_address("14 Harbour Quay Testport", ENTRIES).triggers_alert


def test_unknown_address_is_clear():
    assert not screen_address("1 Unknown Road, Elsewhere", ENTRIES).triggers_alert


def test_missing_address_is_not_screened():
    result = screen_address("", ENTRIES)
    assert result.status == "not_screened" and not result.triggers_alert


# ------------------------------------------------------------------ each attribute independently
def test_document_never_triggers_an_alert_on_its_own():
    intake = validate_intake(form(issuing_country="ZZ", document_expiry="2020-01-01"), TODAY)
    result = screen_profile(intake, ENTRIES, today=TODAY)
    assert result.alert is False
    doc = next(a for a in result.attributes if a.attribute == "document")
    assert doc.status == "supporting" and "expired" in doc.note


def test_address_alone_raises_an_alert():
    intake = validate_intake(form(full_name="Nobody Clear", address="9 Pine Crescent, Fictionville"), TODAY)
    result = screen_profile(intake, ENTRIES, today=TODAY)
    assert result.alert is True
    assert [a.attribute for a in result.attributes if a.triggers_alert] == ["address"]


def test_same_entity_through_name_and_address_is_noted_as_alternate_identity():
    intake = validate_intake(form(full_name="Ilse M. Kantor", address="9 Pine Crescent, Fictionville"), TODAY)
    result = screen_profile(intake, ENTRIES, today=TODAY)
    assert result.alert is True
    assert any("WL-006 matched through address, name" in n for n in result.notes)


def test_clean_profile_has_no_alert_and_image_is_not_screened_by_default():
    intake = validate_intake(form(), TODAY)
    result = screen_profile(intake, ENTRIES, today=TODAY)
    assert result.alert is False and result.notes == []
    image = next(a for a in result.attributes if a.attribute == "image")
    assert image.status == "not_screened"


def test_image_result_alone_can_raise_an_alert():
    intake = validate_intake(form(), TODAY)
    image = {"status": "match", "triggers_alert": True, "matches": [{"entity_id": "WL-002"}], "note": "x"}
    result = screen_profile(intake, ENTRIES, image=image, today=TODAY)
    assert result.alert is True


# ------------------------------------------------------------------ intake validation and privacy
def test_mobile_is_masked_and_the_raw_digits_are_gone():
    masked = mask_mobile("+91 98765 43210")
    assert masked == "+********3210"
    intake = validate_intake(form(), TODAY)
    assert "98765" not in repr(intake) and intake.mobile_masked == "+********3210"


def test_intake_has_no_field_for_an_id_number():
    names = set(validate_intake(form(), TODAY).__dataclass_fields__)
    assert not {n for n in names if "passport_number" in n or "aadhaar" in n or "pan" in n or "ssn" in n}


@pytest.mark.parametrize(
    "bad,field",
    [
        ({"full_name": "R2D2"}, "full_name"),
        ({"full_name": ""}, "full_name"),
        ({"mobile": "12"}, "mobile"),
        ({"country": "USA"}, "country"),
        ({"document_type": "123412341234"}, "document_type"),
        ({"document_expiry": "2030-13-45"}, "document_expiry"),
        ({"kyc_status": "maybe"}, "kyc_status"),
    ],
)
def test_bad_intake_names_the_field_without_echoing_the_value(bad, field):
    with pytest.raises(KycInputError) as info:
        validate_intake(form(**bad), TODAY)
    assert field in str(info.value)
    for value in bad.values():
        assert value not in str(info.value) or value == ""


# ------------------------------------------------------------------ photo intake
def test_png_is_accepted_and_reencoded_without_metadata():
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "secret location 51.5N")
    clean = sanitize_photo(png_bytes(pnginfo=info))
    assert clean.startswith(b"\x89PNG") and b"secret location" not in clean


def test_jpeg_is_accepted():
    out = io.BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(out, format="JPEG")
    assert sanitize_photo(out.getvalue()).startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "raw,message",
    [
        (b"", "empty"),
        (b"GIF89a" + b"0" * 40, "PNG or JPEG"),
        (b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024), "2 MB"),
        (png_bytes(size=(4500, 10)), "dimensions"),
    ],
)
def test_bad_photos_are_refused(raw, message):
    with pytest.raises(KycInputError, match=message):
        sanitize_photo(raw)


def test_truncated_png_is_refused():
    with pytest.raises(KycInputError):
        sanitize_photo(png_bytes()[:40])


# ------------------------------------------------------------------ image path (phase 2, offline)
class VisionRouter:
    claude_model = "claude-sonnet-5-gama"

    def __init__(self, text=None, provider="claude", error=None):
        self.text, self.provider, self.error = text, provider, error
        self.sent = []

    def chat(self, messages, system=None, max_tokens=1024):
        self.sent.append(messages)
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text, provider=self.provider, fallback_used=False, fallback_reason=None)


def reference_photos():
    return {e.entity_id: (DATA_DIR / e.photo_file).read_bytes() for e in ENTRIES}


def test_parse_answer_accepts_a_confident_known_match():
    answer = parse_answer(json.dumps({"entity_id": "WL-002", "confidence": 0.95, "reason": "same face"}), {"WL-002"})
    assert answer["status"] == "match" and answer["entity_id"] == "WL-002"


@pytest.mark.parametrize(
    "text,status",
    [
        (json.dumps({"entity_id": "WL-002", "confidence": MATCH_CONFIDENCE - 0.1}), "inconclusive"),
        (json.dumps({"entity_id": "WL-999", "confidence": 0.99}), "inconclusive"),
        ("I think it is the same person.", "inconclusive"),
        (json.dumps(["WL-002"]), "inconclusive"),
        (json.dumps({"entity_id": "WL-002", "confidence": "high"}), "inconclusive"),
        (json.dumps({"entity_id": None, "confidence": 0.1}), "no_match"),
    ],
)
def test_parse_answer_is_strict(text, status):
    assert parse_answer(text, {"WL-002"})["status"] == status


def test_screen_face_match_raises_alert_and_sends_no_personal_data():
    photo = png_bytes(colour=(10, 200, 10))
    router = VisionRouter(json.dumps({"entity_id": "WL-002", "confidence": 0.93, "reason": "similar"}))
    result = screen_face(photo, ENTRIES, reference_photos(), router, actor=ANALYST, case_id="kyc-t")
    assert result["triggers_alert"] is True and result["matches"][0]["entity_id"] == "WL-002"
    sent = router.sent[0]
    blocks = sent[0]["content"]
    assert sum(b["type"] == "image" for b in blocks) == 1 + len(ENTRIES)  # customer + each reference
    text = " ".join(b.get("text", "") for b in blocks)
    assert "Priya" not in text and "Test Street" not in text and "WL-002" in text


def test_screen_face_unreadable_answer_is_inconclusive_not_a_clear():
    router = VisionRouter("not json")
    result = screen_face(png_bytes(), ENTRIES, reference_photos(), router, actor=ANALYST, case_id="kyc-t")
    assert result["triggers_alert"] is False and result["status"] == "inconclusive"


def test_screen_face_provider_failure_is_unavailable_not_a_silent_clear():
    router = VisionRouter(error=RuntimeError("proxy down"))
    result = screen_face(png_bytes(), ENTRIES, reference_photos(), router, actor=ANALYST, case_id="kyc-t")
    assert result["status"] == "unavailable" and result["triggers_alert"] is False
    assert "RuntimeError" in result["note"]


def test_screen_face_refuses_an_invalid_customer_photo():
    with pytest.raises(KycInputError):
        screen_face(b"not an image", ENTRIES, reference_photos(), VisionRouter("{}"), actor=ANALYST, case_id="kyc-t")


def test_image_blocks_are_translated_for_ollama():
    content = build_content(png_bytes(), [("WL-001", png_bytes())])
    translated = _ollama_message({"role": "user", "content": content})
    assert translated["role"] == "user" and len(translated["images"]) == 2
    assert "WL-001" in translated["content"] and "base64" not in translated["content"] and "source" not in translated["content"]
    assert _ollama_message({"role": "user", "content": "plain"}) == {"role": "user", "content": "plain"}


# ------------------------------------------------------------------ API
class FakeRouter:
    claude_model = "claude-sonnet-5-gama"

    def __init__(self, image_text=None):
        self.image_text = image_text

    def chat(self, messages, system=None, max_tokens=1024):
        return SimpleNamespace(text=self.image_text or "{}", provider="claude", fallback_used=False, fallback_reason=None)


def auth(user, role):
    return {"Authorization": f"Bearer {issue_token(SECRET, user, role)}"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("IMAGE_SCREENING_ENABLED", raising=False)
    pipeline = InvestigationPipeline(
        router=FakeRouter(), officers=frozenset({OFFICER}), guard_state=GatewayState(audit_path=tmp_path / "a.jsonl")
    )
    return TestClient(create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline, mock_issuer=True))


def screen(client, user=ANALYST, role="analyst", photo=None, **overrides):
    data = {k: v for k, v in form(**overrides).items()}
    files = {"photo": ("face.png", photo, "image/png")} if photo else None
    return client.post("/onboarding/screen", data=data, files=files, headers=auth(user, role))


def test_onboarding_requires_a_token(api):
    assert api.post("/onboarding/screen", data=form()).status_code == 401


def test_clean_customer_is_screened_with_masked_mobile_and_no_alert(api):
    response = screen(api)
    assert response.status_code == 201
    body = response.json()
    assert body["result"]["alert"] is False and body["result"]["reviewed_by_human_required"] is True
    assert body["customer"]["mobile"] == "+********3210"
    assert "98765" not in response.text  # raw mobile never returned
    assert body["photo_stored"] is False


def test_alias_customer_raises_an_alert_for_a_human(api):
    body = screen(api, full_name="Ilse M. Kantor").json()
    assert body["result"]["alert"] is True
    name = next(a for a in body["result"]["attributes"] if a["attribute"] == "name")
    assert name["triggers_alert"] and name["matches"][0]["list_name"] == "Ilse Marrow Kantor"


def test_bad_input_is_422_and_does_not_echo_the_value(api):
    response = screen(api, full_name="R2D2 Bad")
    assert response.status_code == 422 and "R2D2" not in response.text


def test_bad_photo_is_422(api):
    response = screen(api, photo=b"GIF89a-not-allowed")
    assert response.status_code == 422


def test_valid_photo_is_stored_in_memory_and_image_stays_off_by_default(api):
    body = screen(api, photo=png_bytes()).json()
    assert body["photo_stored"] is True
    image = next(a for a in body["result"]["attributes"] if a["attribute"] == "image")
    assert image["status"] == "not_screened"


def test_image_screening_runs_only_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAGE_SCREENING_ENABLED", "true")
    router = FakeRouter(image_text=json.dumps({"entity_id": "WL-004", "confidence": 0.97, "reason": "match"}))
    pipeline = InvestigationPipeline(
        router=router, officers=frozenset({OFFICER}), guard_state=GatewayState(audit_path=tmp_path / "a.jsonl")
    )
    client = TestClient(create_app(secret=SECRET, officers=frozenset({OFFICER}), pipeline=pipeline))
    body = screen(client, photo=png_bytes()).json()
    image = next(a for a in body["result"]["attributes"] if a["attribute"] == "image")
    assert body["result"]["alert"] is True and image["triggers_alert"] is True


def test_only_officers_decide_and_a_decision_is_recorded_once(api):
    kyc_id = screen(api, full_name="Ilse M. Kantor").json()["id"]
    assert api.post(f"/onboarding/{kyc_id}/decision", json={"decision": "clear"}, headers=auth(ANALYST, "analyst")).status_code == 403
    first = api.post(f"/onboarding/{kyc_id}/decision", json={"decision": "escalate"}, headers=auth(OFFICER, "officer"))
    assert first.status_code == 200 and first.json()["decision"] == {"decision": "escalate", "by": OFFICER}
    assert api.post(f"/onboarding/{kyc_id}/decision", json={"decision": "clear"}, headers=auth(OFFICER, "officer")).status_code == 409


def test_analysts_see_only_their_own_screenings(api):
    kyc_id = screen(api, user="analyst-1").json()["id"]
    assert api.get(f"/onboarding/{kyc_id}", headers=auth("analyst-2", "analyst")).status_code == 404
    assert api.get(f"/onboarding/{kyc_id}", headers=auth("analyst-1", "analyst")).status_code == 200
    assert api.get(f"/onboarding/{kyc_id}", headers=auth(OFFICER, "officer")).status_code == 200


def test_erase_removes_the_record_and_is_officer_only(api):
    kyc_id = screen(api, photo=png_bytes()).json()["id"]
    assert api.delete(f"/onboarding/{kyc_id}", headers=auth(ANALYST, "analyst")).status_code == 403
    assert api.delete(f"/onboarding/{kyc_id}", headers=auth(OFFICER, "officer")).json()["status"] == "erased"
    assert api.get(f"/onboarding/{kyc_id}", headers=auth(OFFICER, "officer")).status_code == 404


def test_audit_spans_carry_ids_and_counts_but_no_personal_data(api):
    exporter = InMemorySpanExporter()
    configure_tracing(exporter, simple=True)
    try:
        kyc_id = screen(api, full_name="Ilse M. Kantor", address="9 Pine Crescent, Fictionville").json()["id"]
        api.post(f"/onboarding/{kyc_id}/decision", json={"decision": "escalate"}, headers=auth(OFFICER, "officer"))
        api.delete(f"/onboarding/{kyc_id}", headers=auth(OFFICER, "officer"))
        spans = [s for s in exporter.get_finished_spans() if s.name.startswith("kyc.")]
    finally:
        reset_tracing()
    assert {s.name for s in spans} == {"kyc.screen", "kyc.decision", "kyc.erase"}
    blob = " ".join(str(v) for s in spans for v in s.attributes.values())
    assert "Ilse" not in blob and "Pine Crescent" not in blob and "98765" not in blob
    screen_span = next(s for s in spans if s.name == "kyc.screen")
    assert screen_span.attributes["case.id"] == kyc_id and screen_span.attributes["alert"] is True
