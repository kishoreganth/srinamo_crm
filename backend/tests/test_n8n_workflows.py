"""n8n workflow plan (WF-*): the message contract, the generated workflows, and the outbox.

WF-C1 fails when a template the app sends has no workflow, two workflows share
a path, a workflow lacks the secret check or reads the request from the wrong
place, or a workflow uses parameters the backend does not send.
"""

import json
import re
import uuid
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

BACKEND = Path(__file__).resolve().parents[1]


def _repo() -> Path:
    for folder in [BACKEND, *BACKEND.parents]:
        if (folder / "docker-compose.yml").is_file():
            return folder
    pytest.fail("repo root not found: run the tests from a full checkout (n8n/workflows is checked too)")


def _workflows() -> dict[str, dict]:
    folder = _repo() / "n8n" / "workflows"
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))}


def _node(workflow: dict, name: str) -> dict:
    return next(n for n in workflow["nodes"] if n["name"] == name)


# WF-C1: the files are exactly what the generator makes from the contract
def test_workflow_files_match_the_contract():
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_n8n", BACKEND / "scripts" / "build_n8n_workflows.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    expected = build.expected_files()
    folder = _repo() / "n8n" / "workflows"
    on_disk = {p.name: p.read_text(encoding="utf-8").replace("\r\n", "\n") for p in folder.glob("*.json")}
    assert set(on_disk) == set(expected), f"extra or missing workflow files: {set(on_disk) ^ set(expected)}"
    stale = [name for name in expected if on_disk[name] != expected[name]]
    assert not stale, f"regenerate with backend/scripts/build_n8n_workflows.py: {stale}"
    readme = (_repo() / "n8n" / "README.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert readme == build.render_readme(), "n8n/README.md is stale: regenerate it"


def test_sample_text_uses_every_parameter_once():
    from app.services.templates import TEMPLATES
    for t in TEMPLATES.values():
        used = sorted(int(n) for n in re.findall(r"\{\{(\d+)\}\}", t.sample))
        assert used == list(range(1, len(t.params) + 1)), (t.key, used)


# WF-C1: every template key the code sends has exactly one workflow on that path
def test_every_sent_template_has_one_workflow():
    from app.services.templates import TEMPLATES
    sent = set()
    for path in (BACKEND / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        sent.update(re.findall(r'template_key\s*=\s*"([a-z-]+)"', text))
        # Helpers that take the key positionally.
        sent.update(re.findall(r'_send_booking\(.*?"([a-z-]+)"', text))
        sent.update(re.findall(r'_enqueue_booking_message\(.*?"([a-z-]+)"', text))
    assert {"booking-confirmed", "in-stay-upsell", "payment-reminder", "promo", "birthday"} <= sent, f"scan missed keys: {sent}"
    assert sent <= set(TEMPLATES), f"sent but not in the contract: {sent - set(TEMPLATES)}"
    paths = [_node(w, "Webhook")["parameters"]["path"] for w in _workflows().values()]
    assert len(paths) == len(set(paths)), f"two workflows share a path: {paths}"
    assert set(paths) == set(TEMPLATES)


# WF-C1: each workflow checks the secret, reads json.body/json.headers, and sends the contract's parameters
def test_workflows_verify_and_use_contract_params():
    from app.services.templates import TEMPLATES
    for key, wf in _workflows().items():
        code = _node(wf, "Verify")["parameters"]["jsCode"]
        assert "$env.N8N_WEBHOOK_SECRET" in code and "x-webhook-secret" in code, key
        assert "item.body" in code and "item.headers" in code, key
        params = json.loads(re.search(r"const PARAMS = (\[.*?\]);", code).group(1))
        assert tuple(params) == TEMPLATES[key].params, key
        assert json.loads(re.search(r"const TEMPLATE = (\".*?\");", code).group(1)) == TEMPLATES[key].meta_name
        assert _node(wf, "Webhook")["parameters"]["responseMode"] == "responseNode", key
        send = _node(wf, "Send")
        assert send["credentials"]["httpHeaderAuth"]["name"] == "WhatsApp Cloud API", key
        assert "graph.facebook.com" in send["parameters"]["url"], key


def test_payload_contract_rules():
    from fastapi import HTTPException
    from app.services.templates import lead_params, money_text, payload_for
    with pytest.raises(HTTPException) as err:
        payload_for("booking-confirmed", {"guestName": "Asha"}, "en")
    assert "missing" in err.value.detail and "bookingCode" in err.value.detail
    with pytest.raises(HTTPException):
        payload_for("no-such-template", {}, "en")
    ok = payload_for("win-back", {"guestName": " Asha \n K ", "code": "RETURN10"}, "ta")
    assert ok == {"guestName": "Asha K", "language": "ta"}  # no code, whitespace cleaned
    assert payload_for("win-back", {"guestName": "A"}, "fr")["language"] == "en"
    lead = type("L", (), {"name": "Ravi", "occasion": "WEDDING", "expectedValue": 125000, "notes": "internal"})()
    values = lead_params(lead)
    assert "notes" not in payload_for("lead-quote", values, "en")
    assert values["quoteText"] == "₹1,25,000" and money_text(2200) == "₹2,200"


@pytest.fixture
async def client():
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.fixture(autouse=True)
def _clear_login_limit():
    from app.services.safety import _buckets
    _buckets.clear()
    yield


async def _auth(client, email, password):
    res = await client.post("/api/auth/login", json={"email": email, "password": password})
    if res.status_code != 200:
        pytest.skip(f"seeded login {email} is not available")
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


# WF-B5: SENT only when n8n returns Meta's message id
async def test_outbox_sent_needs_provider_message_id(monkeypatch):
    from app.config import get_settings
    from app.database import async_session
    from app.services import outbox

    answers = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["templateKey"] == "win-back" and body["language"] == "ta" and body["guestName"] == "Asha"
        assert request.headers.get("x-webhook-secret") == "test-secret"
        return answers.pop(0)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(outbox.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    settings = get_settings()
    monkeypatch.setattr(settings, "WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings, "N8N_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setattr(settings, "WHATSAPP_PROVIDER", "n8n")

    async with async_session() as db:
        row = await outbox.enqueue_message(
            db, template_key="win-back", to_phone="9190000" + str(uuid.uuid4().int % 10**5).zfill(5),
            values={"guestName": "Asha"}, language="ta", related_type="TEST", related_id=str(uuid.uuid4()),
        )
        await db.commit()
        answers.append(httpx.Response(200, json={"status": "queued"}))
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "PENDING" and "providerMessageId" in row.error
        answers.append(httpx.Response(502, json={"status": "failed", "error": "bad template"}))
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "PENDING" and "502" in row.error
        answers.append(httpx.Response(200, json={"status": "sent", "providerMessageId": "wamid.TEST"}))
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "SENT" and row.providerMessageId == "wamid.TEST"


# WF-B6: the status callback always needs the secret
async def test_whatsapp_callback_requires_secret(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "N8N_WEBHOOK_SECRET", "")
    body = {"messageId": "x", "status": "SENT"}
    assert (await client.post("/api/webhooks/whatsapp", json=body)).status_code == 401
    monkeypatch.setattr(get_settings(), "N8N_WEBHOOK_SECRET", "s3cret")
    assert (await client.post("/api/webhooks/whatsapp", json=body, headers={"X-Webhook-Secret": "wrong"})).status_code == 401
    assert (await client.post("/api/webhooks/whatsapp", json=body, headers={"X-Webhook-Secret": "s3cret"})).status_code == 404


def test_production_refuses_default_webhook_secret():
    from app.services.safety import assert_production_secrets
    strong = "a-real-jwt-secret-that-is-long-enough-123"
    with pytest.raises(RuntimeError):
        assert_production_secrets("production", strong, "change-me-webhook-secret")
    with pytest.raises(RuntimeError):
        assert_production_secrets("production", strong, "")
    assert_production_secrets("production", strong, "a-real-webhook-secret")
    assert_production_secrets("development", "change-me", "")


# WF-9: promo is admin-only, counts consenting guests, and queues one message each
async def test_promo_campaign(client):
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    reception = await _auth(client, "reception@srinamo.com", "reception123")
    body = {"title": "Monsoon", "offer": "20% off weekdays", "validFrom": "2027-06-01", "validTo": "2027-07-31", "dryRun": True}
    assert (await client.post("/api/campaigns/promo", headers=reception, json=body)).status_code == 403
    bad = await client.post("/api/campaigns/promo", headers=admin, json={**body, "validTo": "2027-05-01"})
    assert bad.status_code == 400
    dry = await client.post("/api/campaigns/promo", headers=admin, json=body)
    assert dry.status_code == 200 and dry.json()["recipients"] >= 1, dry.text
    assert (await client.post("/api/campaigns/promo", headers=admin, json={**body, "title": " "})).status_code == 422


# WF-11: the Settings test goes through the outbox and says what happened
async def test_settings_test_send_uses_outbox(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "WHATSAPP_ENABLED", False)
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    res = await client.post("/api/notifications/test-whatsapp", headers=admin, params={"phone": "919000000001"})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["status"] == "SKIPPED" and data["success"] is False and "WHATSAPP_ENABLED" in data["error"]
    assert data["message"]["templateKey"] == "booking-confirmed"
    assert (await client.post("/api/notifications/test", headers=admin)).status_code in (404, 405)


# Language: guests and leads keep a WhatsApp language; only en and ta are accepted
async def test_preferred_language(client):
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    phone = f"9196{uuid.uuid4().int % 10**8:08d}"
    guest = await client.post("/api/guests", headers=admin, json={"firstName": "Lang", "lastName": "Test", "phone": phone, "preferredLanguage": "ta"})
    assert guest.status_code in (200, 201) and guest.json()["preferredLanguage"] == "ta", guest.text
    bad = await client.post("/api/guests", headers=admin, json={"firstName": "L", "lastName": "T", "phone": f"9195{uuid.uuid4().int % 10**8:08d}", "preferredLanguage": "fr"})
    assert bad.status_code == 422
    plain = await client.post("/api/guests", headers=admin, json={"firstName": "L", "lastName": "T", "phone": f"9194{uuid.uuid4().int % 10**8:08d}"})
    assert plain.json()["preferredLanguage"] == "en"
