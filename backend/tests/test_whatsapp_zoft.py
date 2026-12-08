"""WhatsApp through the Zoft flow (WHATSAPP_PROVIDER=zoft): what the CRM sends, the test redirect,
and that a row is SENT only when Zoft returns Twilio's message id."""

import json
import uuid

import httpx

URL = "https://zoft.test/api/webhooks/flow/sync"


def _phone() -> str:
    return "9190000" + str(uuid.uuid4().int % 10**5).zfill(5)


def _settings(monkeypatch, **extra):
    from app.config import get_settings

    settings = get_settings()
    values = {
        "WHATSAPP_ENABLED": True,
        "WHATSAPP_PROVIDER": "zoft",
        "ZOFT_WHATSAPP_WEBHOOK_URL": URL,
        "ZOFT_WHATSAPP_SECRET": "wa-secret",
        "WHATSAPP_TEST_RECIPIENT": "",
        **extra,
    }
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)


def _transport(monkeypatch, handler):
    from app.services import outbox

    real_client = httpx.AsyncClient
    monkeypatch.setattr(outbox.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))


async def _queue(db, phone: str, language: str = "en"):
    from app.services import outbox

    row = await outbox.enqueue_message(
        db, template_key="checkin-reminder", to_phone=phone,
        values={"guestName": "Asha", "checkInText": "Sat, 12 Dec 2026", "roomNumber": "101", "mapUrl": "https://maps.example/x"},
        language=language, related_type="TEST", related_id=str(uuid.uuid4()),
    )
    await db.commit()
    return row


async def test_zoft_route_sends_template_values_and_text(monkeypatch):
    from app.database import async_session
    from app.services import outbox

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("x-srinamo-secret"), json.loads(request.content)))
        return answers.pop(0)

    answers = [
        httpx.Response(200, json={"ok": True}),
        httpx.Response(500, json={"success": False}),
        httpx.Response(200, json={"ok": True, "providerMessageId": "SM123", "mode": "text"}),
    ]
    _settings(monkeypatch)
    _transport(monkeypatch, handler)
    phone = _phone()
    async with async_session() as db:
        row = await _queue(db, phone, "ta")
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "PENDING" and "Zoft answered 200 without a providerMessageId" in row.error
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "PENDING" and "Zoft: HTTP 500" in row.error
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "SENT" and row.providerMessageId == "SM123" and row.error is None
        assert "sentTo" not in row.payload

    url, secret, body = seen[-1]
    assert url == URL and secret == "wa-secret"
    assert body["templateKey"] == "checkin-reminder" and body["language"] == "ta"
    assert body["to"] == f"+{phone}" and body["intendedTo"] == f"+{phone}"
    assert body["values"] == {"1": "Asha", "2": "Sat, 12 Dec 2026", "3": "101", "4": "https://maps.example/x"}
    assert body["text"] == "Hi Asha, see you tomorrow! Check-in is Sat, 12 Dec 2026, room 101. Directions: https://maps.example/x"
    assert "phone" not in body and "guestName" not in body  # the n8n shape is not sent to Zoft


async def test_test_recipient_gets_every_message(monkeypatch):
    from app.database import async_session
    from app.services import outbox

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "providerMessageId": "SM999"})

    _settings(monkeypatch, WHATSAPP_TEST_RECIPIENT="+91 90000 11111")
    _transport(monkeypatch, handler)
    phone = _phone()
    async with async_session() as db:
        row = await _queue(db, phone)
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "SENT" and row.toPhone == f"+{phone}"
        assert row.payload["sentTo"] == "+919000011111"

    assert seen[0]["to"] == "+919000011111" and seen[0]["intendedTo"] == f"+{phone}"
    assert seen[0]["text"].startswith(f"[TEST for +{phone}] Hi Asha, see you tomorrow!")


async def test_zoft_route_without_setup_does_not_call(monkeypatch):
    from app.database import async_session
    from app.services import outbox

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    _settings(monkeypatch, ZOFT_WHATSAPP_WEBHOOK_URL="")
    _transport(monkeypatch, handler)
    async with async_session() as db:
        row = await _queue(db, _phone())
        row = await outbox.process_outbox_item(db, row.id)
        assert row.status.value == "PENDING" and "not set up" in row.error
        # Leave nothing queued: a running worker would otherwise send it for real.
        row.status = outbox.OutboxStatus.SKIPPED
        await db.commit()


def test_message_text_fills_every_placeholder():
    from app.services.templates import TEMPLATES, message_text

    for key, template in TEMPLATES.items():
        payload = {name: f"<{name}>" for name in template.params}
        text = message_text(key, payload)
        assert "{{" not in text, key
        for name in template.params:
            assert f"<{name}>" in text, (key, name)
