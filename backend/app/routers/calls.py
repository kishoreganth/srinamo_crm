"""Calls the Zoft AI assistant answered or made: list, detail, recordings, call log, exports, sync.

Admin and reception both see calls and play recordings (reception calls these guests back).
Every transcript view, recording play and export is written to the audit log; admins read the
log, export it, see Zoft's own record of each call and the history of sync runs.
"""
import csv
import io
import json
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import get_db
from app.dependencies import get_current_user, require_admin
from app.models import AuditEvent, Enquiry, SyncRun, SyncState, User, VoiceCall, VoiceCallLeg
from app.services.audit import record_audit
from app.services.recordings import recording_path
from app.services.zoft_sync import transcript_actions, transcript_turns

router = APIRouter(prefix="/api/calls", tags=["Calls"])

JOBS = ("zoft_enquiries", "zoft_calls")
EXPORT_LIMIT = 20000


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _is_admin(user) -> bool:
    role = getattr(user, "role", "")
    return (role.value if hasattr(role, "value") else str(role)) == "ADMIN"


def _numbers(call: VoiceCall) -> tuple[str | None, str | None]:
    """(customer, business) number: the caller on incoming calls, the person called on outgoing ones."""
    if (call.direction or "").lower() == "outbound":
        return call.toNumber, call.fromNumber
    return call.fromNumber, call.toNumber


def _item(call: VoiceCall) -> dict:
    enquiry = call.enquiry
    guest = call.guest
    status = enquiry.status.value if enquiry and hasattr(enquiry.status, "value") else (enquiry.status if enquiry else None)
    customer, business = _numbers(call)
    return {
        "id": call.id,
        "zoftCallId": call.zoftCallId,
        "agentId": call.agentId,
        "direction": call.direction,
        "fromNumber": call.fromNumber,
        "toNumber": call.toNumber,
        "customerNumber": customer,
        "businessNumber": business,
        "customerName": call.customerName,
        "startedAt": _iso(call.startedAt),
        "durationSec": call.durationSec,
        "status": call.status,
        "handledBy": call.handledBy,
        "callbackCount": call.callbackCount or 0,
        "shortSummary": call.shortSummary,
        "recordingState": call.recordingState,
        "enquiry": {
            "id": enquiry.id, "callerName": enquiry.callerName, "phone": enquiry.phone, "status": status,
            "enquiryType": enquiry.enquiryType.value if hasattr(enquiry.enquiryType, "value") else enquiry.enquiryType,
            "preferredCheckIn": _iso(enquiry.preferredCheckIn), "preferredCheckOut": _iso(enquiry.preferredCheckOut),
            "adults": enquiry.adults, "children": enquiry.children, "foodPreference": enquiry.foodPreference,
        } if enquiry else None,
        "guest": {"id": guest.id, "name": f"{guest.firstName} {guest.lastName}".strip()} if guest else None,
    }


def _leg(leg: VoiceCallLeg) -> dict:
    turns = []
    for line in leg.transcript or []:
        if isinstance(line, dict) and str(line.get("text") or "").strip():
            turns.append({"who": "staff" if line.get("role") == "agent" else "guest", "text": str(line["text"]).strip()})
    return {
        "id": leg.id,
        "kind": leg.kind,
        "staffName": leg.staffName,
        "fromNumber": leg.fromNumber,
        "toNumber": leg.toNumber,
        "status": leg.status,
        "startedAt": _iso(leg.startedAt),
        "answeredAt": _iso(leg.answeredAt),
        "endedAt": _iso(leg.endedAt),
        "durationSec": leg.durationSec,
        "summary": leg.summary,
        "shortSummary": leg.shortSummary,
        "turns": turns,
        "recordingState": leg.recordingState,
    }


def _when(value: str, end: bool = False) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(400, "Enter a valid date")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if end and len(value) == 10:
        parsed = parsed.replace(hour=23, minute=59, second=59)
    return parsed


async def _load(db: AsyncSession, call_id: str) -> VoiceCall:
    call = (await db.execute(
        select(VoiceCall).options(selectinload(VoiceCall.enquiry), selectinload(VoiceCall.guest)).where(VoiceCall.id == call_id)
    )).scalar_one_or_none()
    if not call:
        raise HTTPException(404, "Call not found")
    return call


def _csv(rows: list[list], header: list[str], name: str) -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(rows)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    # BOM so Excel opens Tamil/Hindi text correctly.
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}-{stamp}.csv"'})


def _call_query(q, direction, linked, enquiryId, guestId, from_date, to_date):
    stmt = (
        select(VoiceCall)
        .options(selectinload(VoiceCall.enquiry), selectinload(VoiceCall.guest))
        .outerjoin(Enquiry, Enquiry.id == VoiceCall.enquiryId)
        .order_by(VoiceCall.startedAt.desc().nullslast(), VoiceCall.createdAt.desc())
    )
    if q and q.strip():
        needle = q.strip()
        digits = "".join(ch for ch in needle if ch.isdigit())
        conds = [VoiceCall.customerName.ilike(f"%{needle}%"), Enquiry.callerName.ilike(f"%{needle}%"),
                 VoiceCall.shortSummary.ilike(f"%{needle}%")]
        if digits:
            conds += [VoiceCall.fromNumber.contains(digits), VoiceCall.toNumber.contains(digits), Enquiry.phone.contains(digits)]
        stmt = stmt.where(or_(*conds))
    if direction and direction != "ALL":
        stmt = stmt.where(VoiceCall.direction == direction.lower())
    if linked == "yes":
        stmt = stmt.where(VoiceCall.enquiryId.is_not(None))
    elif linked == "no":
        stmt = stmt.where(VoiceCall.enquiryId.is_(None))
    if enquiryId:
        stmt = stmt.where(VoiceCall.enquiryId == enquiryId)
    if guestId:
        stmt = stmt.where(VoiceCall.guestId == guestId)
    if from_date:
        stmt = stmt.where(VoiceCall.startedAt >= _when(from_date))
    if to_date:
        stmt = stmt.where(VoiceCall.startedAt <= _when(to_date, end=True))
    return stmt


@router.get("")
async def list_calls(
    q: Optional[str] = None,
    direction: Optional[str] = None,
    linked: Optional[str] = Query(None, description="yes: has an enquiry, no: none"),
    enquiryId: Optional[str] = None,
    guestId: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = _call_query(q, direction, linked, enquiryId, guestId, from_date, to_date)
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar() or 0
    rows = (await db.execute(stmt.offset((page - 1) * limit).limit(limit))).scalars().all()
    return {"data": [_item(row) for row in rows], "total": total, "page": page, "limit": limit}


@router.get("/export.csv")
async def export_calls(
    q: Optional[str] = None,
    direction: Optional[str] = None,
    linked: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """The call history as a spreadsheet (no transcripts or audio). The export itself is logged."""
    stmt = _call_query(q, direction, linked, None, None, from_date, to_date).limit(EXPORT_LIMIT)
    rows = (await db.execute(stmt)).scalars().all()
    body = []
    for call in rows:
        item = _item(call)
        body.append([
            item["startedAt"] or "", call.direction, item["customerNumber"] or "", item["businessNumber"] or "",
            (call.enquiry.callerName if call.enquiry else "") or call.customerName or "", call.durationSec or "",
            call.billedSec or "", call.carrierStatus or "", call.aiStatus or "", call.handledBy or "",
            call.callbackCount or 0, call.recordingState, call.shortSummary or "", call.agentId or "",
            call.agentVersionId or "", call.zoftCallId, call.enquiryId or "",
        ])
    await record_audit(db, user_id=user.id, action="EXPORT", entity="VoiceCall", entity_id=None,
                       detail=f"Call history CSV, {len(body)} calls, filters {json.dumps({'q': q, 'direction': direction, 'linked': linked, 'from': from_date, 'to': to_date})}")
    await db.commit()
    return _csv(body, ["Started (UTC)", "Direction", "Customer number", "Business number", "Name", "Seconds",
                       "Billed seconds", "Carrier status", "AI status", "Handled by", "Call-backs", "Recording",
                       "Summary", "Zoft assistant", "Assistant version", "Zoft call id", "Enquiry id"], "ai-calls")


@router.get("/sync-status")
async def sync_status(user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    from app.services.zoft import agent_ids, configured

    settings = get_settings()
    states = {row.name: row for row in (await db.execute(select(SyncState).where(SyncState.name.in_(JOBS)))).scalars()}
    waiting = (await db.execute(select(func.count()).select_from(VoiceCall).where(VoiceCall.recordingState == "PENDING"))).scalar() or 0
    failed = (await db.execute(select(func.count()).select_from(VoiceCall).where(VoiceCall.recordingState == "FAILED"))).scalar() or 0
    total = (await db.execute(select(func.count()).select_from(VoiceCall))).scalar() or 0
    return {
        "enabled": bool(settings.ZOFT_SYNC_ENABLED),
        "configured": configured(),
        "assistants": len(agent_ids()),
        "includesTestCalls": bool(settings.ZOFT_SYNC_TEST_CALLS),
        "callsInCrm": total,
        "recordingsWaiting": waiting,
        "recordingsFailed": failed,
        "jobs": [
            {
                "name": job,
                "lastRunAt": _iso(states[job].lastRunAt) if job in states else None,
                "lastSuccessAt": _iso(states[job].lastSuccessAt) if job in states else None,
                "lastError": states[job].lastError if job in states else None,
                "lastResult": states[job].lastResult if job in states else None,
            }
            for job in JOBS
        ],
    }


class SyncBody(BaseModel):
    job: str = "all"


@router.post("/sync")
async def sync_now(body: SyncBody, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    from app.services.zoft_sync import run_job

    jobs = JOBS if body.job == "all" else (body.job,)
    if any(job not in JOBS for job in jobs):
        raise HTTPException(400, f"job must be all, {', '.join(JOBS)}")
    return {job: await run_job(db, job, user_id=user.id) for job in jobs}


@router.get("/sync-runs")
async def sync_runs(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Every sync run that copied something, failed, warned or was started by hand (kept 180 days)."""
    stmt = select(SyncRun, User.name).outerjoin(User, User.id == SyncRun.triggeredByUserId).order_by(SyncRun.startedAt.desc())
    total = (await db.execute(select(func.count()).select_from(SyncRun))).scalar() or 0
    rows = (await db.execute(stmt.offset((page - 1) * limit).limit(limit))).all()
    return {
        "data": [
            {"id": run.id, "job": run.job, "startedAt": _iso(run.startedAt), "finishedAt": _iso(run.finishedAt),
             "by": name or ("Schedule" if not run.triggeredByUserId else "Unknown"), "result": run.result, "error": run.error}
            for run, name in rows
        ],
        "total": total, "page": page, "limit": limit,
    }


def _activity_query(action: str | None, user_id: str | None, from_date: str | None, to_date: str | None):
    stmt = (
        select(AuditEvent, User.name, VoiceCall)
        .outerjoin(User, User.id == AuditEvent.userId)
        .outerjoin(VoiceCall, VoiceCall.id == AuditEvent.entityId)
        .where(AuditEvent.entity.in_(["VoiceCall", "SyncState"]))
        .order_by(AuditEvent.createdAt.desc())
    )
    if action and action != "ALL":
        stmt = stmt.where(AuditEvent.action == action)
    if user_id == "SYNC":
        stmt = stmt.where(AuditEvent.userId.is_(None))
    elif user_id and user_id != "ALL":
        stmt = stmt.where(AuditEvent.userId == user_id)
    if from_date:
        stmt = stmt.where(AuditEvent.createdAt >= _when(from_date))
    if to_date:
        stmt = stmt.where(AuditEvent.createdAt <= _when(to_date, end=True))
    return stmt


def _activity_row(event: AuditEvent, name: str | None, call: VoiceCall | None) -> dict:
    return {
        "id": event.id,
        "at": _iso(event.createdAt),
        "action": event.action,
        "entity": event.entity,
        "userId": event.userId,
        "callId": call.id if call else None,
        "callStartedAt": _iso(call.startedAt) if call else None,
        "callFrom": (_numbers(call)[0] if call else None),
        "user": name or ("Zoft sync" if not event.userId else "Unknown"),
        "detail": event.detail,
    }


@router.get("/activity")
async def call_activity(
    action: Optional[str] = None,
    userId: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Who viewed transcripts, played recordings and exported, and what the Zoft sync copied, newest first."""
    stmt = _activity_query(action, userId, from_date, to_date)
    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar() or 0
    rows = (await db.execute(stmt.offset((page - 1) * limit).limit(limit))).all()
    staff = (await db.execute(select(User.id, User.name).order_by(User.name))).all()
    return {
        "data": [_activity_row(*row) for row in rows],
        "total": total, "page": page, "limit": limit,
        "staff": [{"id": sid, "name": name} for sid, name in staff],
    }


@router.get("/activity.csv")
async def export_activity(
    action: Optional[str] = None,
    userId: Optional[str] = None,
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    user=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    rows = (await db.execute(_activity_query(action, userId, from_date, to_date).limit(EXPORT_LIMIT))).all()
    body = [[r["at"] or "", r["user"], r["action"], r["entity"], r["callId"] or "", r["callStartedAt"] or "",
             r["callFrom"] or "", r["detail"] or ""] for r in (_activity_row(*row) for row in rows)]
    await record_audit(db, user_id=user.id, action="EXPORT", entity="SyncState", entity_id=None,
                       detail=f"Call log CSV, {len(body)} rows, filters {json.dumps({'action': action, 'userId': userId, 'from': from_date, 'to': to_date})}")
    await db.commit()
    return _csv(body, ["When (UTC)", "Who", "Action", "Entity", "CRM call id", "Call started (UTC)", "Customer number", "Detail"], "ai-call-log")


@router.get("/{id}")
async def get_call(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    call = await _load(db, id)
    legs = (await db.execute(select(VoiceCallLeg).where(VoiceCallLeg.callId == call.id).order_by(VoiceCallLeg.createdAt))).scalars().all()
    await record_audit(db, user_id=user.id, action="VIEW", entity="VoiceCall", entity_id=call.id, detail="Transcript opened")
    await db.commit()
    data = {
        **_item(call),
        "agentVersionId": call.agentVersionId,
        "ultravoxCallId": call.ultravoxCallId,
        "twilioCallSid": call.twilioCallSid,
        "billedSec": call.billedSec,
        "carrierStatus": call.carrierStatus,
        "aiStatus": call.aiStatus,
        "telephonyProvider": call.telephonyProvider,
        "summary": call.summary,
        "turns": transcript_turns(call.transcript),
        "actions": transcript_actions(call.transcript),
        "sentiment": call.sentiment,
        "legs": [_leg(leg) for leg in legs],
        "recordingMime": call.recordingMime,
        "recordingBytes": call.recordingBytes,
        "recordingError": call.recordingError if call.recordingState != "STORED" else None,
        "syncedAt": _iso(call.createdAt),
        "zoftUpdatedAt": _iso(call.zoftUpdatedAt),
    }
    if _is_admin(user):
        data["zoftRecord"] = call.zoftRecord
    return data


def _file(path_name: str | None, mime: str | None, stem: str):
    from app.services.recordings import recording_path as _path
    path = _path(path_name or "")
    ext = ".mp3" if mime == "audio/mpeg" else ("." + (path_name or "x.bin").rsplit(".", 1)[-1])
    return FileResponse(path, media_type=mime or "application/octet-stream", filename=f"{stem}{ext}", content_disposition_type="inline")


@router.post("/{id}/enquiry")
async def create_enquiry_from_call(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """For a call the assistant could not save: an enquiry pre-filled from what it heard, linked to the call."""
    from app.models import CallDirection, EnquiryStatus
    from app.services.zoft_sync import _guest_for, enquiry_fields_from_call, last_save_attempt

    call = await _load(db, id)
    if call.enquiryId:
        raise HTTPException(409, "This call already has an enquiry")
    customer, _business = _numbers(call)
    fields = enquiry_fields_from_call(call, last_save_attempt(call.transcript), customer)
    enquiry = Enquiry(
        **fields,
        callDirection=CallDirection.INCOMING if (call.direction or "").lower() != "outbound" else CallDirection.OUTGOING,
        status=EnquiryStatus.NEW,
        nextFollowUpAt=datetime.now(timezone.utc),
        takenByUserId=user.id,
    )
    enquiry.guestId = await _guest_for(db, fields["phone"] or None)
    db.add(enquiry)
    await db.flush()
    call.enquiryId = enquiry.id
    call.guestId = call.guestId or enquiry.guestId
    await record_audit(db, user_id=user.id, action="CREATE", entity="Enquiry", entity_id=enquiry.id,
                       detail=f"From AI call {call.id} (not saved by the assistant)")
    await record_audit(db, user_id=user.id, action="LINK", entity="VoiceCall", entity_id=call.id, detail=f"Enquiry {enquiry.id} created from this call")
    await db.commit()
    return {"enquiryId": enquiry.id, "prefilled": bool(last_save_attempt(call.transcript))}


@router.get("/{id}/recording")
async def play_call_recording(id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    call = await _load(db, id)
    if call.recordingState != "STORED" or not call.recordingFilename:
        raise HTTPException(404, "The recording has not been copied from Zoft yet")
    recording_path(call.recordingFilename)  # 404 before logging a play of a missing file
    await record_audit(db, user_id=user.id, action="PLAY", entity="VoiceCall", entity_id=call.id, detail=call.enquiryId)
    await db.commit()
    stamp = call.startedAt.strftime("%Y-%m-%d-%H%M") if call.startedAt else call.id
    return _file(call.recordingFilename, call.recordingMime, f"call-{stamp}")


@router.get("/{id}/legs/{leg_id}/recording")
async def play_leg_recording(id: str, leg_id: str, user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    call = await _load(db, id)
    leg = await db.get(VoiceCallLeg, leg_id)
    if not leg or leg.callId != call.id:
        raise HTTPException(404, "Call-back not found")
    if leg.recordingState != "STORED" or not leg.recordingFilename:
        raise HTTPException(404, "The call-back recording has not been copied from Zoft yet")
    recording_path(leg.recordingFilename)
    await record_audit(db, user_id=user.id, action="PLAY", entity="VoiceCall", entity_id=call.id,
                       detail=f"Call-back recording ({leg.staffName or 'staff'})")
    await db.commit()
    stamp = leg.startedAt.strftime("%Y-%m-%d-%H%M") if leg.startedAt else leg.id
    return _file(leg.recordingFilename, leg.recordingMime, f"callback-{stamp}")


@router.get("/{id}/audit")
async def call_audit(id: str, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    await _load(db, id)
    rows = (await db.execute(
        select(AuditEvent, User.name).outerjoin(User, User.id == AuditEvent.userId)
        .where(AuditEvent.entity == "VoiceCall", AuditEvent.entityId == id)
        .order_by(AuditEvent.createdAt.desc()).limit(500)
    )).all()
    return [
        {"at": _iso(event.createdAt), "action": event.action, "user": name or ("Zoft sync" if not event.userId else "Unknown"), "detail": event.detail}
        for event, name in rows
    ]
