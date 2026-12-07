"""Zoft AI assistant sync: mapping, linking, idempotency, recordings, API roles and audit rows.

The Zoft API is faked with httpx.MockTransport. The DB tests write Enquiry and VoiceCall rows
into the database they run against: run them only on a throw-away database (see README).
"""
import io
import shutil
import uuid
import wave
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.models import EnquirySource, EnquiryType


# ---- pure mapping -------------------------------------------------------------------------------

def _row(cells: dict, row_id: str | None = None, created: str = "2026-12-07T07:17:09.647Z") -> dict:
    return {
        "id": row_id or uuid.uuid4().hex,
        "created": created,
        "cells": {f"f{i}": {"fieldName": k, "value": v} for i, (k, v) in enumerate(cells.items())},
    }


def test_enquiry_fields_farm_stay_from_a_call():
    from app.services.zoft_sync import enquiry_fields

    f = enquiry_fields(_row({
        "Name": "Ravi Kumar", "Phone": "+919000000001", "What for": "Farm stay", "Date wanted": "2026-12-20",
        "Number of days": 2, "Adults": 4, "Children": 2, "Food preference": "All vegetarian, one nut allergy",
        "Language": "Tamil", "Came from": "Phone call", "Details": "Kids are 6 and 9.", "Call ID": "uv-1",
        "Email": "not-an-email",
    }))
    assert f["callerName"] == "Ravi Kumar"
    assert f["phone"] == "919000000001"
    assert f["enquiryType"] == EnquiryType.ROOM_STAY
    assert f["source"] == EnquirySource.AI_CALL
    assert f["preferredCheckIn"] == datetime(2026, 12, 20, tzinfo=timezone.utc)
    assert f["preferredCheckOut"] == datetime(2026, 12, 22, tzinfo=timezone.utc)
    assert (f["adults"], f["children"]) == (4, 2)
    assert f["foodPreference"] == "All vegetarian, one nut allergy"
    assert f["zoftCallId"] == "uv-1"
    assert f["email"] is None
    assert f["notes"].startswith("Kids are 6 and 9.")
    assert "Language: Tamil" in f["notes"] and "Days asked: 2" in f["notes"]


def test_enquiry_fields_day_outing_chat_and_total_only():
    from app.services.zoft_sync import enquiry_fields

    f = enquiry_fields(_row({
        "Name": "", "Phone": "9876543210", "What for": "Day outing", "Date wanted": "2026-12-14",
        "Number of days": 1, "Number of guests": 15, "Came from": "Web chat", "Email": "a@b.co",
    }))
    assert f["callerName"] == "Caller"
    assert f["phone"] == "919876543210"
    assert f["enquiryType"] == EnquiryType.DAY_OUTING
    assert f["source"] == EnquirySource.AI_CHAT
    assert f["preferredCheckOut"] == f["preferredCheckIn"]  # a one-day outing ends the same day
    assert (f["adults"], f["children"]) == (15, 0)
    assert f["email"] == "a@b.co"
    assert f["zoftCallId"] is None


def test_enquiry_fields_wedding_is_an_event_and_bad_date_is_dropped():
    from app.services.zoft_sync import enquiry_fields

    f = enquiry_fields(_row({"Name": "Asha", "What for": "Wedding", "Date wanted": "next sunday", "Came from": "Phone call"}))
    assert f["enquiryType"] == EnquiryType.EVENT
    assert f["preferredCheckIn"] is None and f["preferredCheckOut"] is None
    assert "What for: Wedding" in f["notes"]


def test_call_fields_and_end_detection():
    from app.models import VoiceCall
    from app.services.zoft_sync import call_ended, call_fields

    raw = {
        "id": "h1", "direction": "inbound", "fromNumber": "", "ultravoxCallId": "uv-1", "twilioCallSid": "",
        "createdAt": "2026-12-05T11:59:00.000Z", "updatedAt": "2026-12-05T12:04:00.000Z", "durationInSec": 252,
        "uvCallStatus": "hangup", "conversation": "Agent: Hello\nUser: Hi", "collectedData": '{"uvCostUsd": 0.2}',
    }
    f = call_fields(raw)
    assert f["fromNumber"] is None and f["twilioCallSid"] is None
    assert f["transcript"] == "Agent: Hello\nUser: Hi"
    assert "collectedData" not in f and "uvCostUsd" not in str(f)
    now = datetime(2026, 12, 5, 12, 5, tzinfo=timezone.utc)
    assert call_ended(VoiceCall(**f), now)
    live = VoiceCall(**{**f, "status": "in-progress", "zoftUpdatedAt": now - timedelta(minutes=1)})
    assert not call_ended(live, now)
    stale = VoiceCall(**{**f, "status": None, "zoftUpdatedAt": now - timedelta(minutes=30)})
    assert call_ended(stale, now)


def test_transcript_turns_json_and_lines():
    import json

    from app.services.zoft_sync import transcript_turns

    phone = json.dumps([
        {"role": "user", "content": "(New Call) Respond as if you are answering the phone."},
        {"role": "agent", "content": "Hello, this is the Srinamo Farms AI assistant."},
        {"role": "user", "content": "I want a farm stay"},
        {"role": "tool_call", "content": '{"phone_number": "9677"}'},
        {"role": "tool_result", "content": "GUIDANCE\ntopic: field_rejected"},
        {"role": "tool_call", "content": '{"name": "Ravi", "what_for": "Farm stay", "date_wanted": "2026-12-12"}'},
        {"role": "agent", "content": "Saved. The team will call you back shortly."},
    ])
    assert transcript_turns(phone) == [
        {"who": "agent", "text": "Hello, this is the Srinamo Farms AI assistant."},
        {"who": "guest", "text": "I want a farm stay"},
        {"who": "note", "text": "The assistant tried to save the enquiry."},
        {"who": "agent", "text": "Saved. The team will call you back shortly."},
    ]
    assert transcript_turns("Agent: Hi\nUser: Hello\nthere") == [
        {"who": "agent", "text": "Hi"}, {"who": "guest", "text": "Hello there"},
    ]
    assert transcript_turns("") == [] and transcript_turns(None) == []


def test_zoft_record_and_actions():
    from app.services.zoft_sync import transcript_actions, zoft_record

    rec = zoft_record({"id": "h", "conversation": "x", "ownerUserId": "u", "recordedAudioUrl": "https://a",
                       "collectedData": '{"uvCostUsd": 1, "twilioRecordingUrl": "https://b", "x": 2}', "summary": "s"})
    assert rec == {"id": "h", "summary": "s", "collectedData": {"x": 2}}
    actions = transcript_actions(
        '[{"role": "tool_call", "content": "{\\"phone_number\\": \\"9677\\"}"},'
        ' {"role": "tool_result", "content": "GUIDANCE"},'
        ' {"role": "tool_call", "content": "{\\"name\\": \\"A\\", \\"what_for\\": \\"Party\\", \\"date_wanted\\": \\"2027-01-01\\"}"}]'
    )
    assert [a["what"] for a in actions] == ["Checked the phone number", "Saved the enquiry"]
    assert actions[1]["details"]["what_for"] == "Party"
    assert actions[0]["outcome"]["status"] == "held"          # followed by GUIDANCE
    assert actions[1]["outcome"]["status"] == "unknown"       # no reply before the end
    assert transcript_actions("Agent: hi") == []


async def test_full_window_warns(zoft, monkeypatch):
    from app.database import async_session
    from app.services import zoft_sync

    monkeypatch.setattr(zoft_sync, "ZOFT_HISTORY_WINDOW", 1)
    now = datetime.now(timezone.utc).isoformat()
    zoft.calls = [{"id": f"w-{uuid.uuid4().hex[:8]}", "direction": "inbound", "createdAt": now, "updatedAt": now,
                   "uvCallStatus": "failed", "durationInSec": 0}]
    async with async_session() as db:
        res = await _run(db, zoft, "zoft_calls")
    assert "full window" in res["warning"]


# ---- sync against a fake Zoft -------------------------------------------------------------------

def _wav(seconds: float = 1.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x01" * int(8000 * seconds))
    return buf.getvalue()


class FakeZoft:
    def __init__(self):
        self.rows: list[dict] = []
        self.calls: list[dict] = []          # assistant "agent"
        self.calls2: list[dict] = []         # assistant "agent2" (ZOFT_AGENT_IDS)
        self.legs: dict[str, list[dict]] = {}
        self.recording_ready: set[str] = set()
        self.history_hits = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.url.host in ("files.test", "media.test"):
            assert "authorization" not in request.headers  # the Zoft key never goes to file hosts
            return httpx.Response(200, content=_wav(), headers={"content-type": "audio/wav"})
        assert request.headers["authorization"] == "Bearer zk_test"
        if path == "/api/v1/records":
            return httpx.Response(200, json={"data": self.rows, "next": None, "previous": None})
        if path.endswith("/public-url"):
            call_id = path.split("/history/")[1].split("/")[0]
            if call_id not in self.recording_ready:
                return httpx.Response(404, json={"success": False, "code": "RECORDING_NOT_READY"})
            return httpx.Response(200, json={"success": True, "data": {"publicUrl": f"https://files.test/{call_id}.wav", "source": "ultravox"}})
        if path.endswith("/legs"):
            call_id = path.split("/history/")[1].split("/")[0]
            return httpx.Response(200, json={"success": True, "data": self.legs.get(call_id, [])})
        if path.endswith("/history"):
            self.history_hits += 1
            agent = path.split("/phone-agents/")[1].split("/")[0]
            return httpx.Response(200, json={"success": True, "data": self.calls if agent == "agent" else self.calls2})
        return httpx.Response(404, json={"message": f"unexpected {path}"})


@pytest.fixture
def zoft(monkeypatch):
    from app.config import get_settings

    s = get_settings()
    for key, value in {
        "ZOFT_API_BASE": "https://zoft.test/api", "ZOFT_API_KEY": "zk_test", "ZOFT_PROJECT_ID": "proj",
        "ZOFT_AGENT_ID": "agent", "ZOFT_AGENT_IDS": "agent2, agent", "ZOFT_ENQUIRY_TABLE_ID": "table", "ZOFT_SYNC_ENABLED": True, "ZOFT_SYNC_TEST_CALLS": False,
    }.items():
        monkeypatch.setattr(s, key, value)
    return FakeZoft()


async def _run(db, fake: FakeZoft, job: str) -> dict:
    from app.services.zoft import ZoftClient
    from app.services.zoft_sync import run_job

    async with ZoftClient(transport=httpx.MockTransport(fake.handler)) as client:
        return await run_job(db, job, client=client)


async def _sync_scenario(zoft) -> str:
    """Calls then enquiries then the recording; returns the synced call id."""
    from sqlalchemy import select

    from app.database import async_session
    from app.models import AuditEvent, Enquiry, SyncState, VoiceCall
    from app.services.recordings import recording_path

    tag = uuid.uuid4().hex[:10]
    uv = f"uv-{tag}"
    phone = f"+9190{int(tag[:8], 16) % 10**8:08d}"
    zoft.rows = [_row({
        "Name": f"Sync {tag}", "Phone": phone, "What for": "Farm stay", "Date wanted": "2027-01-10",
        "Number of days": 2, "Adults": 2, "Children": 1, "Food preference": "Jain", "Came from": "Phone call", "Call ID": uv,
    }, row_id=f"row-{tag}")]
    now = datetime.now(timezone.utc)
    zoft.calls = [
        {"id": f"h-{tag}", "direction": "inbound", "ultravoxCallId": uv, "createdAt": (now - timedelta(minutes=10)).isoformat(),
         "updatedAt": (now - timedelta(minutes=5)).isoformat(), "durationInSec": 95, "uvCallStatus": "hangup",
         "conversation": "Agent: Hello\nUser: I want a stay", "summary": "Guest wants a stay", "shortSummary": "Stay request"},
        {"id": f"test-{tag}", "direction": "playground", "ultravoxCallId": f"pg-{tag}", "createdAt": now.isoformat(),
         "updatedAt": now.isoformat(), "durationInSec": 10, "uvCallStatus": "hangup"},
    ]
    zoft.calls2 = [
        {"id": f"o-{tag}", "agentId": "agent2", "agentVersionId": "v7", "direction": "outbound", "fromNumber": "+12272648157",
         "toNumber": phone, "createdAt": (now - timedelta(minutes=30)).isoformat(), "updatedAt": (now - timedelta(minutes=20)).isoformat(),
         "durationInSec": 40, "billedSec": 60, "twilioCallStatus": "completed", "uvCallStatus": "hangup", "telephonyProvider": "TWILIO",
         "handledBy": "ai", "callbackCount": 1, "ownerUserId": "u-internal",
         "collectedData": '{"uvCostUsd": 0.2, "twilioPrice": 0.04, "uvRecordingUrl": "https://x", "workflowOutcomes": [{"ok": true}]}',
         "conversation": '[{"role": "user", "content": "(New Call) Respond as if you are answering the phone."},'
                         ' {"role": "agent", "content": "Hi, reminder for tomorrow."},'
                         ' {"role": "tool_call", "content": "{\\"name\\": \\"Ravi\\", \\"what_for\\": \\"Farm stay\\", \\"date_wanted\\": \\"2027-01-10\\"}"},'
                         ' {"role": "tool_result", "content": "GUIDANCE internal"}]'},
    ]
    zoft.legs = {f"o-{tag}": [{
        "id": f"leg-{tag}", "kind": "HUMAN_CALLBACK", "provider": "TWILIO", "userName": "Reception Desk",
        "fromNumber": "+12272648157", "toNumber": phone, "status": "completed", "startedAt": now.isoformat(),
        "answeredAt": now.isoformat(), "endedAt": now.isoformat(), "durationSec": 33, "hasRecording": True,
        "recordingUrl": f"https://media.test/call-legs/leg-{tag}/recording",
        "transcript": [{"role": "agent", "text": "Hi, this is reception."}, {"role": "user", "text": "Yes, confirmed."}],
        "summary": "Guest confirmed", "shortSummary": "Confirmed", "analysisStatus": "DONE",
    }]}

    async with async_session() as db:
        # Calls first: the enquiry links itself to the already-copied call.
        first = await _run(db, zoft, "zoft_calls")
        assert first["callsCreated"] == 2, first  # both assistants; the playground test call is skipped
        assert first["callsSeen"] == 2 and first["callsMissing"] == 0 and "warning" not in first
        assert first["legsChanged"] == 1
        assert first["recordingsStored"] == 1  # the call-back recording; the AI call's isn't ready yet
        res = await _run(db, zoft, "zoft_enquiries")
        assert res["enquiriesCreated"] == 1, res
        again = await _run(db, zoft, "zoft_enquiries")
        assert again["enquiriesCreated"] == 0

        enquiry = (await db.execute(select(Enquiry).where(Enquiry.zoftRecordId == f"row-{tag}"))).scalar_one()
        call = (await db.execute(select(VoiceCall).where(VoiceCall.zoftCallId == f"h-{tag}"))).scalar_one()
        await db.refresh(call)
        assert enquiry.source == EnquirySource.AI_CALL and enquiry.foodPreference == "Jain"
        assert enquiry.takenByUserId is None and enquiry.nextFollowUpAt is not None
        assert call.enquiryId == enquiry.id and enquiry.durationSeconds == 95
        assert call.recordingState == "PENDING" and call.recordingAttempts == 1
        assert (await db.execute(select(VoiceCall).where(VoiceCall.zoftCallId == f"test-{tag}"))).scalar_one_or_none() is None

        zoft.recording_ready.add(f"h-{tag}")
        second = await _run(db, zoft, "zoft_calls")
        assert second["callsCreated"] == 0 and second["callsUpdated"] == 0  # Zoft's updatedAt didn't move
        assert second["recordingsStored"] == 1, second
        await db.refresh(call)
        assert call.recordingState == "STORED"
        path = recording_path(call.recordingFilename)
        if shutil.which("ffmpeg"):
            assert call.recordingMime == "audio/mpeg" and path.endswith(".mp3")
        third = await _run(db, zoft, "zoft_calls")
        assert third["recordingsStored"] == 0  # copied once only

        state = await db.get(SyncState, "zoft_calls")
        assert state.lastError is None and state.lastSuccessAt is not None

        from app.models import SyncRun, VoiceCallLeg
        out = (await db.execute(select(VoiceCall).where(VoiceCall.zoftCallId == f"o-{tag}"))).scalar_one()
        assert (out.agentId, out.agentVersionId, out.billedSec, out.carrierStatus, out.aiStatus) == ("agent2", "v7", 60, "completed", "hangup")
        assert out.zoftRecord["collectedData"] == {"workflowOutcomes": [{"ok": True}]}  # costs and links dropped
        assert "conversation" not in out.zoftRecord and "ownerUserId" not in out.zoftRecord
        leg = (await db.execute(select(VoiceCallLeg).where(VoiceCallLeg.zoftLegId == f"leg-{tag}"))).scalar_one()
        assert leg.callId == out.id and leg.staffName == "Reception Desk" and leg.recordingState == "STORED"
        runs = (await db.execute(select(SyncRun).where(SyncRun.job == "zoft_calls").order_by(SyncRun.startedAt.desc()).limit(5))).scalars().all()
        assert any((r.result or {}).get("legsChanged") == 1 for r in runs)

        # A row copied before the full Zoft record was kept is filled in on the next run, even unchanged in Zoft.
        call.zoftRecord = None
        call.agentVersionId = None
        await db.commit()
        refill = await _run(db, zoft, "zoft_calls")
        assert refill["callsUpdated"] == 1, refill
        await db.refresh(call)
        assert call.zoftRecord is not None
        audit = (await db.execute(select(AuditEvent.action).where(AuditEvent.entityId == call.id))).scalars().all()
        assert "CREATE" in audit and "UPLOAD" in audit
    return call.id


async def test_sync_creates_links_and_copies_recordings_once(zoft):
    assert await _sync_scenario(zoft)


async def test_sync_reports_a_refused_key(zoft):
    from app.database import async_session
    from app.models import SyncState

    def refuse(request):
        return httpx.Response(401, json={"message": "Invalid, expired or revoked API key"})

    zoft.handler = refuse
    async with async_session() as db:
        res = await _run(db, zoft, "zoft_enquiries")
        assert "refused the API key" in res["error"]
        state = await db.get(SyncState, "zoft_enquiries")
        await db.refresh(state)
        assert "refused the API key" in (state.lastError or "")


async def test_sync_off_does_nothing(zoft, monkeypatch):
    from app.config import get_settings
    from app.database import async_session
    from app.services.zoft_sync import run_job

    monkeypatch.setattr(get_settings(), "ZOFT_SYNC_ENABLED", False)
    async with async_session() as db:
        assert (await run_job(db, "zoft_enquiries"))["skipped"].startswith("ZOFT_SYNC_ENABLED")


# ---- API ----------------------------------------------------------------------------------------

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


async def _auth(client, email, password) -> dict:
    res = await client.post("/api/auth/login", json={"email": email, "password": password})
    if res.status_code != 200:
        pytest.skip(f"seeded login {email} is not available ({res.status_code})")
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


async def test_calls_api_roles_and_audit(client, zoft):
    from sqlalchemy import select

    from app.database import async_session
    from app.models import AuditEvent

    call_id = await _sync_scenario(zoft)
    admin = await _auth(client, "admin@srinamo.com", "admin123")
    reception = await _auth(client, "reception@srinamo.com", "reception123")

    listed = await client.get("/api/calls", headers=reception, params={"linked": "yes"})
    assert listed.status_code == 200
    item = next(r for r in listed.json()["data"] if r["id"] == call_id)
    assert item["enquiry"] and item["recordingState"] == "STORED" and "transcript" not in item

    detail = await client.get(f"/api/calls/{call_id}", headers=reception)
    assert detail.status_code == 200
    assert detail.json()["turns"][:2] == [{"who": "agent", "text": "Hello"}, {"who": "guest", "text": "I want a stay"}]
    audio = await client.get(f"/api/calls/{call_id}/recording", headers=reception)
    assert audio.status_code == 200 and audio.headers["content-type"].startswith("audio/")

    enquiry_id = item["enquiry"]["id"]
    enquiry = await client.get(f"/api/enquiries/{enquiry_id}", headers=reception)
    assert enquiry.json()["foodPreference"] == "Jain"
    assert [c["id"] for c in enquiry.json()["calls"]] == [call_id]

    assert (await client.get("/api/calls/activity", headers=reception)).status_code == 403
    assert (await client.get("/api/calls/sync-status", headers=reception)).status_code == 403
    assert (await client.post("/api/calls/sync", headers=reception, json={})).status_code == 403
    trail = await client.get(f"/api/calls/{call_id}/audit", headers=admin)
    assert {"VIEW", "PLAY"} <= {row["action"] for row in trail.json()}

    # The second assistant's outbound call: AI actions, call-back leg and its audited recording.
    outbound = next(r for r in (await client.get("/api/calls", headers=admin, params={"direction": "outbound"})).json()["data"]
                    if r["enquiry"] is None and r["callbackCount"] == 1)
    full = (await client.get(f"/api/calls/{outbound['id']}", headers=admin)).json()
    assert full["agentVersionId"] == "v7" and full["billedSec"] == 60 and full["carrierStatus"] == "completed"
    assert [a["what"] for a in full["actions"]] == ["Saved the enquiry"]
    assert full["turns"] == [{"who": "agent", "text": "Hi, reminder for tomorrow."},
                             {"who": "note", "text": "The assistant tried to save the enquiry. Not done: waiting for the caller to confirm."}]
    assert full["actions"][0]["outcome"]["status"] == "held"
    assert full["legs"][0]["staffName"] == "Reception Desk" and full["legs"][0]["turns"][0]["who"] == "staff"
    assert "zoftRecord" in full
    as_reception = (await client.get(f"/api/calls/{outbound['id']}", headers=reception)).json()
    assert "zoftRecord" not in as_reception
    leg_audio = await client.get(f"/api/calls/{outbound['id']}/legs/{full['legs'][0]['id']}/recording", headers=reception)
    assert leg_audio.status_code == 200 and leg_audio.headers["content-type"].startswith("audio/")

    # Exports are admin-only, and each export is itself logged.
    assert (await client.get("/api/calls/export.csv", headers=reception)).status_code == 403
    assert (await client.get("/api/calls/activity.csv", headers=reception)).status_code == 403
    assert (await client.get("/api/calls/sync-runs", headers=reception)).status_code == 403
    csv_calls = await client.get("/api/calls/export.csv", headers=admin)
    assert csv_calls.status_code == 200 and csv_calls.text.lstrip("\ufeff").startswith("Started (UTC),Direction")
    plays = (await client.get("/api/calls/activity", headers=admin, params={"action": "PLAY"})).json()
    assert plays["data"] and {r["action"] for r in plays["data"]} == {"PLAY"}
    log_csv = await client.get("/api/calls/activity.csv", headers=admin, params={"action": "EXPORT"})
    assert log_csv.status_code == 200 and "Call history CSV" in log_csv.text
    runs = await client.get("/api/calls/sync-runs", headers=admin)
    assert runs.status_code == 200 and runs.json()["total"] >= 1
    status = await client.get("/api/calls/sync-status", headers=admin)
    assert status.status_code == 200 and {j["name"] for j in status.json()["jobs"]} == {"zoft_enquiries", "zoft_calls"}

    async with async_session() as db:
        actions = (await db.execute(select(AuditEvent.action).where(AuditEvent.entityId == call_id))).scalars().all()
        assert actions.count("PLAY") >= 1 and actions.count("VIEW") >= 1


def test_enquiry_fields_from_call_prefers_caller_id():
    import json as _json

    from app.models import VoiceCall
    from app.services.zoft_sync import enquiry_fields_from_call, last_save_attempt

    transcript = _json.dumps([
        {"role": "agent", "content": "Hello"},
        {"role": "tool_call", "content": _json.dumps({"name": "Mr. Agarwal", "phone": "+918248648464", "what_for": "Farm stay",
                                                     "date_wanted": "2026-12-10", "number_of_days": "3", "adults": "2",
                                                     "children": "1", "food_preference": "All vegetarian", "language": "Hindi",
                                                     "details": "Child is 3 years old"})},
        {"role": "tool_result", "content": "GUIDANCE\ntopic: phone_digits"},
    ])
    call = VoiceCall(zoftCallId="x", direction="inbound", ultravoxCallId="uv-x", durationSec=138, summary="Wants a farm stay")
    attempt = last_save_attempt(transcript)
    f = enquiry_fields_from_call(call, attempt, "919811112222")
    assert f["callerName"] == "Mr. Agarwal" and f["phone"] == "919811112222"  # caller ID beats the typed number
    assert f["enquiryType"] == EnquiryType.ROOM_STAY and (f["adults"], f["children"]) == (2, 1)
    assert f["preferredCheckIn"] == datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert f["preferredCheckOut"] == datetime(2026, 12, 13, tzinfo=timezone.utc)
    assert f["foodPreference"] == "All vegetarian" and f["zoftCallId"] == "uv-x" and f["durationSeconds"] == 138
    assert "Child is 3 years old" in f["notes"] and "did not save it" in f["notes"] and "Call summary: Wants a farm stay" in f["notes"]
    bare = enquiry_fields_from_call(call, None, None)
    assert bare["callerName"] == "Caller" and bare["phone"] == "" and "collected no details" in bare["notes"]


async def test_create_enquiry_from_call(client):
    import json as _json

    from sqlalchemy import select

    from app.database import async_session
    from app.models import AuditEvent, Enquiry, VoiceCall

    reception = await _auth(client, "reception@srinamo.com", "reception123")
    tag = uuid.uuid4().hex[:8]
    async with async_session() as db:
        call = VoiceCall(zoftCallId=f"nosave-{tag}", direction="inbound", fromNumber="919822223333", recordingState="NONE",
                         startedAt=datetime.now(timezone.utc), status="completed",
                         transcript=_json.dumps([{"role": "tool_call", "content": _json.dumps({"name": "Meera", "what_for": "Day outing",
                                                                                              "date_wanted": "2027-02-01", "number_of_days": "1", "adults": "5"})}]))
        db.add(call)
        await db.commit()
        call_id = call.id

    res = await client.post(f"/api/calls/{call_id}/enquiry", headers=reception)
    assert res.status_code == 200, res.text
    assert res.json()["prefilled"] is True
    again = await client.post(f"/api/calls/{call_id}/enquiry", headers=reception)
    assert again.status_code == 409
    enquiry = (await client.get(f"/api/enquiries/{res.json()['enquiryId']}", headers=reception)).json()
    assert enquiry["callerName"] == "Meera" and enquiry["phone"] == "919822223333" and enquiry["enquiryType"] == "DAY_OUTING"
    assert enquiry["source"] == "AI_CALL" and enquiry["preferredCheckOut"] == enquiry["preferredCheckIn"]
    assert [c["id"] for c in enquiry["calls"]] == [call_id]
    async with async_session() as db:
        actions = (await db.execute(select(AuditEvent.action).where(AuditEvent.entityId.in_([call_id, res.json()["enquiryId"]])))).scalars().all()
        assert "CREATE" in actions and "LINK" in actions



def test_action_outcomes():
    import json as _json

    from app.services.zoft_sync import transcript_actions, transcript_turns

    save = _json.dumps({"name": "A", "what_for": "Farm stay", "date_wanted": "2027-01-01"})
    t = _json.dumps([
        {"role": "tool_call", "content": save},
        {"role": "tool_result", "content": "GUIDANCE\ntopic: phone_digits\ndigits: 9, 1"},
        {"role": "tool_call", "content": save},
        {"role": "tool_result", "content": "GUIDANCE\ntopic: field_rejected\nfield: phone"},
        {"role": "tool_call", "content": save},
        {"role": "tool_result", "content": "Tool execution failed. Do not read this message to the caller."},
        {"role": "tool_call", "content": save},
        {"role": "tool_result", "content": "The enquiry was saved."},
    ])
    outcomes = [a["outcome"] for a in transcript_actions(t)]
    assert [o["status"] for o in outcomes] == ["held", "held", "failed", "done"]
    assert outcomes[0]["note"] == "Not done: waiting for the caller to confirm the phone number"
    assert outcomes[1]["note"] == "Not done: the caller said the phone was wrong"
    notes = [x["text"] for x in transcript_turns(t)]
    assert notes[-1] == "The assistant saved the enquiry." and "but it failed" in notes[-2]
