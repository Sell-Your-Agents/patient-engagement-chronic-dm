"""Plivo webhooks for calls INTO the clinic's Plivo number, and the Plivo media-stream websocket.

The same agent, prompts and context as Twilio calls: the call is logged, then its audio is streamed
(bidirectional Plivo <Stream>) to /plivo/clinic/stream/{CallUUID}, which runs call_agent.run_call_stream.

Plivo console setup (or run `python -m scripts.plivo_setup`, which does all of this):
- Voice > Applications > the clinic app:
    Answer URL : POST {API_BASE_URL}/plivo/clinic/inbound
    Hangup URL : POST {API_BASE_URL}/plivo/clinic/hangup
- Phone Numbers > your number > Application Type "XML Application", Plivo Application = the clinic app
"""
import json
import logging
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, Depends, Request, WebSocket
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.call_log import CHANNEL_BROWSER, CHANNEL_PHONE, CallLog
from app.models.callback_schedule import (
    FOLLOWUP_DONE,
    FOLLOWUP_PENDING,
    KIND_EMERGENCY,
    TRANSFER_ANSWERED,
    TRANSFER_NOT_ANSWERED,
    FollowUp,
)
from app.routers.twilio_webhook import apply_call_status
from app.services.agent.call_agent import run_call_stream
from app.services.agent.context_shared import lookup_caller, set_inbound_recording
from app.services.phone import clean_caller_number
from app.services.public_url import public_request_url, public_ws_url
from app.services.voice import plivo_telephony as plivo
from app.services.voice.telephony import busy_message_wav, staff_whisper

logger = logging.getLogger(__name__)
settings = get_settings()
router = APIRouter(prefix="/plivo/clinic", tags=["clinic-plivo"])

# Plivo hang-up statuses -> the statuses apply_call_status understands
_STATUS = {"cancel": "canceled", "timeout": "no-answer"}


def _xml(body: str) -> Response:
    return Response(content=body, media_type="application/xml")


async def _signed_form(request: Request):
    """The webhook's parameters, or None if Plivo did not sign it (query params are part of the signed URL)."""
    form = dict(await request.form()) if request.method == "POST" else {}
    if not plivo.valid_signature(public_request_url(request), form, request.headers, request.method):
        logger.warning(f"Invalid Plivo signature on {request.url.path} (check API_BASE_URL matches the public URL)")
        return None
    return form


def _is_browser(form) -> bool:
    """Calls from the "Call the Agent" page come from a Plivo endpoint (From = sip:user@phone.plivo.com)."""
    return str(form.get("From", "")).lower().startswith("sip:")


def _header(form, name: str) -> str:
    """A custom header the browser sent (X-PH-<name>), whatever case Plivo passes it in."""
    wanted = f"x-ph-{name}".lower()
    for key, value in form.items():
        if key.lower() == wanted:
            return str(value).strip()
    return ""


def _caller_number(raw: str) -> str:
    """Plivo sends 919876543210 and the browser test page what was typed (9876543210); both are saved as
    +919876543210 like the rest of the app (services/phone.py)."""
    return clean_caller_number(raw)


@router.post("/inbound")
async def plivo_inbound(request: Request, db: AsyncSession = Depends(get_db)):
    """Answer URL of the clinic number: log the call and stream its audio to the agent."""
    form = await _signed_form(request)
    if form is None:
        return PlainTextResponse("Unauthorized", status_code=403)

    call_uuid = str(form.get("CallUUID", ""))
    if not call_uuid:
        return _xml(plivo.xml('<Speak>Sorry, something went wrong. Goodbye.</Speak>', "<Hangup/>"))

    # Plivo can retry the webhook; keep one row per CallUUID
    existing = await db.execute(select(CallLog.id).where(CallLog.call_sid == call_uuid))
    if existing.scalar_one_or_none() is None:
        browser = _is_browser(form)
        if browser:
            # "Call the Agent" page: it says which number to pretend to call from and whether to record
            caller = _caller_number(_header(form, "CallerNumber"))
            recorded = _header(form, "Record").lower() == "true"
        else:
            caller = _caller_number(str(form.get("From", "")))
            recorded = settings.call_recording_enabled
        patient = await lookup_caller(db, caller) if caller else None
        db.add(
            CallLog(
                channel=CHANNEL_BROWSER if browser else CHANNEL_PHONE,
                phone_number=caller[:20] or None,
                patient_id=patient.id if patient else None,
                patient_name=patient.name if patient else None,
                call_sid=call_uuid,
                status="in-progress",
                started_at=datetime.utcnow(),
            )
        )
        await db.commit()
        set_inbound_recording(call_uuid, recorded)
        logger.info(
            f"[{call_uuid}] Incoming Plivo call from {caller or 'unknown number'}{' (browser)' if browser else ''}"
            f"{', patient #' + str(patient.id) if patient else ''}, recorded={recorded}"
        )

    # Bidirectional stream: we hear the caller (8 kHz mu-law) and send the agent's voice back.
    # keepCallAlive holds the call open while the websocket is connected; when it closes the call ends.
    stream = (
        '<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000" '
        f'statusCallbackUrl={quoteattr(plivo.url("/stream-status"))} statusCallbackMethod="POST">'
        f'{escape(public_ws_url(f"/plivo/clinic/stream/{call_uuid}"))}</Stream>'
    )
    return _xml(plivo.xml(stream))


@router.websocket("/stream/{call_uuid}")
async def plivo_stream(websocket: WebSocket, call_uuid: str, db: AsyncSession = Depends(get_db)):
    """Plivo's audio stream for one call. Only calls logged by /inbound (signed) are accepted."""
    logger.info(f"[{call_uuid}] Plivo WebSocket connection attempt")
    await run_call_stream(websocket, call_uuid, db, protocol="plivo")


@router.post("/stream-status")
async def plivo_stream_status(request: Request):
    """Plivo reports stream events (connected, stopped, failed): logged to help debugging."""
    form = await _signed_form(request)
    if form is not None:
        logger.info(f"[{form.get('CallUUID', '?')}] Plivo stream status: {form.get('Event', '')} {form.get('Error', '')}".strip())
    return PlainTextResponse("OK")


@router.post("/hangup")
async def plivo_hangup(request: Request, db: AsyncSession = Depends(get_db)):
    """Hangup URL of the clinic number: final status and duration of the call."""
    form = await _signed_form(request)
    if form is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    status = str(form.get("CallStatus", "")).lower()
    found = await apply_call_status(
        db, str(form.get("CallUUID", "")), _STATUS.get(status, status), str(form.get("Duration", ""))
    )
    logger.info(f"[{form.get('CallUUID', '')}] Plivo call ended: {status} ({form.get('HangupCause', '')})")
    return PlainTextResponse("OK" if found else "Call not found", status_code=200 if found else 404)


@router.post("/recording")
async def plivo_recording_ready(request: Request, call_id: int, db: AsyncSession = Depends(get_db)):
    """Plivo says the call recording is ready: save its link (staff play it via GET /api/calls/{id}/recording)."""
    form = await _signed_form(request)
    if form is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    # The Record API callback packs its fields as JSON in one "response" field; <Record> XML sends
    # CamelCase form fields. Accept both.
    form = dict(form)
    packed = form.get("response")
    if packed:
        try:
            data = json.loads(str(packed))
            if isinstance(data, dict):
                form = {**form, **data}
        except ValueError:
            logger.warning(f"Plivo recording callback: unreadable response field: {str(packed)[:200]}")
    record_url = str(form.get("record_url") or form.get("RecordUrl") or "")
    recording_id = str(form.get("recording_id") or form.get("RecordingID") or "")
    duration = form.get("recording_duration") or form.get("RecordingDuration") or "?"
    call = await db.get(CallLog, call_id)
    if not call:
        return PlainTextResponse("Call not found", status_code=404)
    if not record_url:
        logger.warning(f"[{call.call_sid}] Plivo recording callback without a link: {sorted(form)}")
        return PlainTextResponse("OK")
    call.recording_url = record_url[:500]
    call.recording_sid = recording_id[:40] or None
    await db.commit()
    logger.info(f"[{call.call_sid}] Plivo recording saved ({duration}s)")
    return PlainTextResponse("OK")


# ---------- Live transfer to the front desk (see services/voice/plivo_telephony.py) ----------

@router.api_route("/hold", methods=["GET", "POST"])
async def plivo_hold():
    """Conference waitSound: soft music while the front desk rings."""
    return _xml(plivo.hold_xml())


@router.api_route("/caller-hold", methods=["GET", "POST"])
async def plivo_caller_hold(request: Request, caller: str):
    """The caller (moved here by the Transfer API) waits in the conference room."""
    if await _signed_form(request) is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    return _xml(plivo.caller_hold_xml(caller))


@router.api_route("/staff-answer", methods=["GET", "POST"])
async def plivo_staff_answer(request: Request, caller: str, fu: int, db: AsyncSession = Depends(get_db)):
    """The front desk picked up: mark the follow-up done, tell staff who is calling, join the caller."""
    if await _signed_form(request) is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    task = await db.get(FollowUp, fu)
    call = (await db.execute(select(CallLog).where(CallLog.call_sid == caller))).scalar_one_or_none()
    logger.info(f"[{caller}] Front desk answered")
    if task:
        task.transfer_status = TRANSFER_ANSWERED
        task.status = FOLLOWUP_DONE
        task.completed_at = datetime.utcnow()
        task.staff_notes = ((task.staff_notes + " ") if task.staff_notes else "") + "Connected live to the front desk."
    if call:
        call.status = "transferred"
        call.outcome = "Transferred to clinic staff"
        call.next_action = "Handled by clinic staff (transferred)"
    await db.commit()
    plivo.transfer_finished(caller)

    whisper = staff_whisper(
        task.patient_name if task else None,
        task.reason if task else None,
        emergency=bool(task and task.kind == KIND_EMERGENCY),
        language=call.language if call else None,
    )
    return _xml(plivo.staff_xml(whisper, caller))


NOT_ANSWERED_STATUSES = ("no-answer", "busy", "failed", "cancel", "canceled", "timeout", "rejected")


@router.post("/transfer-status")
async def plivo_transfer_status(request: Request, caller: str, fu: int, lang: str = "en", db: AsyncSession = Depends(get_db)):
    """Hangup URL of the call to the front desk. Never answered -> busy message, follow-up stays open."""
    form = await _signed_form(request)
    if form is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    status = str(form.get("CallStatus", "")).lower()
    logger.info(f"[{caller}] Front desk call ended: {status} ({form.get('HangupCause', '')})")
    task = await db.get(FollowUp, fu)
    if task and task.transfer_status == TRANSFER_ANSWERED:
        plivo.transfer_finished(caller)  # staff talked to the caller; nothing more to do
        return PlainTextResponse("OK")
    if status in NOT_ANSWERED_STATUSES or status == "completed":
        if task:
            task.transfer_status = TRANSFER_NOT_ANSWERED
            task.status = FOLLOWUP_PENDING
            task.reason = (task.reason or "Wants to talk to staff") + " (front desk did not answer)"
        call = (await db.execute(select(CallLog).where(CallLog.call_sid == caller))).scalar_one_or_none()
        if call:
            call.status = "completed"
            call.outcome = "Transfer not answered"
            call.next_action = "Clinic staff to call back"
        await db.commit()
        await plivo.play_busy_message(caller, lang, emergency=bool(task and task.kind == KIND_EMERGENCY))
    return PlainTextResponse("OK")


@router.api_route("/busy", methods=["GET", "POST"])
async def plivo_busy(request: Request, lang: str = "en", em: int = 0):
    """'All our staff are busy' in Maya's voice (for an emergency: call the emergency number), then hang up."""
    if await _signed_form(request) is None:
        return PlainTextResponse("Unauthorized", status_code=403)
    return _xml(plivo.busy_xml(lang, emergency=bool(em)))


@router.get("/busy-audio")
async def plivo_busy_audio(lang: str = "en", em: int = 0):
    """The busy message as WAV (8 kHz, 16-bit mono), for Plivo <Play>."""
    try:
        return Response(content=await busy_message_wav(lang, emergency=bool(em)), media_type="audio/wav")
    except Exception as exc:
        logger.error(f"Busy message audio failed ({lang}): {exc}")
        return Response(status_code=503)
