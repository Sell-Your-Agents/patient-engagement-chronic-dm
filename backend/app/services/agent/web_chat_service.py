"""Public text chat on the login page: a visitor asks the clinic's receptionist (Claude) to request a new appointment (staff confirm it later).

Scope is new appointment requests only. The browser sends the whole message list on every turn
(stateless); only plain user/assistant text is accepted, so tool calls can only ever come from the model here.
The booking is recorded exactly like a phone one (pending + a "confirm appointment" follow-up), with
source=web_chat. No caller history is used: we do not know who is typing.
"""
import json
import logging
import time
from collections import defaultdict, deque
from datetime import datetime
from typing import Deque, Dict, List, Optional

import anthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.appointment import (
    ACTIVE_STATUSES,
    ACTOR_PATIENT,
    EVENT_BOOKED,
    SOURCE_WEB_CHAT,
    Appointment,
    log_event,
)
from app.models.doctor import Doctor
from app.services.agent.claude_service import LIVE_MODEL, client
from app.services.agent.context_shared import last_ten_digits, now_text, patient_for_appointment
from app.services.phone import indian_mobile
from app.services.scheduling.appointment_service import record_appointment_request
from app.services.scheduling.clinic_scheduling import (
    calendar_text,
    get_active_doctors,
    schedule_text,
    visit_problem,
    visit_text,
)

logger = logging.getLogger(__name__)
settings = get_settings()

MAX_MESSAGES = 40
MAX_CHARS = 1000
MAX_TOOL_ROUNDS = 4
MAX_REPLY_TOKENS = 500

# ---------- Rate limits (in memory, per process: enough for a proof of concept) ----------
CHAT_LIMIT = (30, 10 * 60)  # 30 messages per 10 minutes per IP
BOOKING_LIMIT = (3, 24 * 60 * 60)  # 3 bookings per day per IP and per phone number

_hits: Dict[str, Deque[float]] = defaultdict(deque)


def _prune(key: str, window: int, now: float) -> Deque[float]:
    hits = _hits[key]
    while hits and now - hits[0] > window:
        hits.popleft()
    if not hits:
        _hits.pop(key, None)
        return deque()
    return hits


def rate_limited(key: str, limit: tuple) -> bool:
    """True when this key already used its quota in the window (does not count a hit)."""
    count, window = limit
    return len(_prune(key, window, time.monotonic())) >= count


def count_hit(key: str, limit: tuple) -> None:
    _, window = limit
    now = time.monotonic()
    _prune(key, window, now)
    _hits[key].append(now)
    if len(_hits) > 5000:  # bound memory: drop the oldest keys
        for stale in list(_hits)[:1000]:
            _hits.pop(stale, None)


# ---------- Prompt ----------

SYSTEM_PROMPT = """You are {agent_name}, the online receptionist of {org_name}, chatting with a visitor on the clinic's website. You are an AI assistant.

YOUR JOB
- Your ONLY job is to help the visitor send a request for a NEW appointment. You can tell them which doctors there are, which days and hours each one works, what each one sees patients for and the consultation fee, because they need this to choose a visit.
- You do NOT book appointments. You only pass a request to the clinic team, who check it and then call the visitor to confirm the real appointment. Never use the words "book", "booked" or "booking" about what you do: say "request", "send your request", "request received".
- Anything else (rescheduling, cancelling, existing appointments, records, reports, phone numbers, address, other clinic questions, or any other topic): politely say you can only help with new appointment requests here. Do not give any phone number.
- Do not give medical advice or diagnoses. If the visitor describes something urgent or an emergency, tell them not to wait for an appointment and to get emergency medical help or go to the nearest hospital right away.

HOW TO SEND AN APPOINTMENT REQUEST
1. Collect: the patient's full name, a 10-digit mobile number, which doctor (or the problem, so you can suggest one), the day and a rough time, and the reason for the visit. Age or relation to the visitor is optional.
2. Ask one or two things at a time, keep replies short and friendly, plain text only (no markdown tables or headings).
3. Before sending the request, call check_time to confirm the doctor works then. If it fails, explain and suggest another day or time.
4. Read the details back (name, phone, doctor, day and time, reason) and ask "Shall I send this appointment request to the clinic?". Call request_appointment only after the visitor clearly says yes.
5. After request_appointment succeeds, say the request has been sent and the clinic team will check it and call them on that number to confirm the appointment. NEVER say the appointment is booked or confirmed: it is only a request until the clinic team confirms it.
6. If request_appointment reports a problem, tell the visitor honestly and fix it. Only one request can be sent per chat.

Reply in the language the visitor writes in (English, Hindi or Telugu). Convert "tomorrow", "next Friday" etc. into real dates with the calendar below. Never show doctor_id numbers to the visitor.

Current date and time: {now}

DOCTORS
{doctors}

CALENDAR (next 14 days)
{calendar}
"""

TOOLS = [
    {
        "name": "check_time",
        "description": "Check whether the doctor works at the visit day and time. Call before offering a time or sending a request.",
        "input_schema": {
            "type": "object",
            "properties": {
                "doctor_id": {"type": "integer", "description": "The doctor's doctor_id from the list"},
                "visit": {"type": "string", "description": "Visit day and rough arrival time, clinic local time, YYYY-MM-DDTHH:MM"},
            },
            "required": ["doctor_id", "visit"],
        },
    },
    {
        "name": "request_appointment",
        "description": (
            "Send the appointment request to the clinic team (it stays pending until they confirm it). Only after "
            "check_time passed AND the visitor clearly said yes to your read-back. Only one request per chat."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Patient's full name"},
                "phone": {"type": "string", "description": "10-digit mobile number"},
                "doctor_id": {"type": "integer"},
                "visit": {"type": "string", "description": "YYYY-MM-DDTHH:MM, clinic local time"},
                "reason": {"type": "string", "description": "Reason for the visit"},
            },
            "required": ["name", "phone", "doctor_id", "visit", "reason"],
        },
    },
]


async def _doctor_lines(db: AsyncSession) -> str:
    lines = []
    for d in await get_active_doctors(db):
        line = f"* {d.name} (doctor_id={d.id}), {d.specialty}"
        if d.qualification:
            line += f", {d.qualification}"
        line += f"\n  Available: {schedule_text(d)}\n  Sees patients for: {d.treats or 'not listed'}"
        if d.consultation_fee:
            line += f"\n  Consultation fee: {d.consultation_fee}"
        lines.append(line)
    return "\n".join(lines) or "* No doctors are set up yet. Say requests cannot be taken online right now."


async def build_system_prompt(db: AsyncSession) -> str:
    return SYSTEM_PROMPT.format(
        agent_name=settings.clinic_agent_name,
        org_name=settings.clinic_name,
        now=now_text(),
        doctors=await _doctor_lines(db),
        calendar=calendar_text(),
    )


# ---------- Input checks ----------

def clean_messages(messages: List[dict]) -> List[dict]:
    """Keep the last MAX_MESSAGES plain-text user/assistant turns, in the shape Claude needs (starts with the user,
    roles alternate). Anything else is dropped, so the browser cannot inject tool calls or a system prompt."""
    turns: List[dict] = []
    for m in messages[-MAX_MESSAGES:]:
        role, text = m.get("role"), (m.get("text") or "").strip()[:MAX_CHARS]
        if role not in ("user", "assistant") or not text:
            continue
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n" + text
        else:
            turns.append({"role": role, "content": text})
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


def _parse_visit(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat((value or "").strip()).replace(second=0, microsecond=0, tzinfo=None)
    except ValueError:
        return None


# ---------- Tools ----------

async def _check_time(db: AsyncSession, args: dict) -> str:
    doctor = await db.get(Doctor, args.get("doctor_id")) if isinstance(args.get("doctor_id"), int) else None
    if doctor is None or not doctor.is_active:
        return "Unknown doctor_id. Use one from the doctor list."
    when = _parse_visit(args.get("visit", ""))
    if when is None:
        return "visit must look like 2026-01-31T10:30."
    problem = visit_problem(doctor, when)
    return f"Problem: {problem}." if problem else f"OK: {doctor.name} is available around {visit_text(when)}."


def _transcript(turns: List[dict], reply: str) -> str:
    """The conversation as JSON [{role, text}], ending with the reply that confirmed the booking."""
    return json.dumps([{"role": t["role"], "text": t["content"]} for t in turns] + [{"role": "assistant", "text": reply}])


async def _book(db: AsyncSession, args: dict, ip: str, state: dict) -> str:
    if state.get("booking"):
        return "A request was already sent in this chat. Do not send another."
    name = " ".join(str(args.get("name") or "").split())[:120]
    if len(name) < 2:
        return "Problem: need the patient's full name."
    phone = indian_mobile(str(args.get("phone") or ""))
    if not phone:
        return "Problem: the phone number must be a valid 10-digit Indian mobile number. Ask the visitor to recheck it."
    doctor = await db.get(Doctor, args.get("doctor_id")) if isinstance(args.get("doctor_id"), int) else None
    if doctor is None or not doctor.is_active:
        return "Problem: unknown doctor_id."
    when = _parse_visit(args.get("visit", ""))
    if when is None:
        return "Problem: visit must look like 2026-01-31T10:30."
    problem = visit_problem(doctor, when)
    if problem:
        return f"Problem: {problem}. Suggest another day or time."

    phone_key, ip_key = f"book-phone:{last_ten_digits(phone)}", f"book-ip:{ip}"
    if rate_limited(phone_key, BOOKING_LIMIT) or rate_limited(ip_key, BOOKING_LIMIT):
        return "Problem: too many appointment requests today. Ask the visitor to try again tomorrow."

    duplicate = (await db.execute(
        select(Appointment.id).where(
            Appointment.phone_number == phone, Appointment.doctor_id == doctor.id,
            Appointment.start_at == when, Appointment.status.in_(ACTIVE_STATUSES),
        ).limit(1)
    )).first()
    if duplicate:
        state["booking"] = {"doctor": doctor.name, "when": visit_text(when), "name": name}
        return "Already received: this exact request was sent before. Tell the visitor the clinic will call to confirm."

    reason = " ".join(str(args.get("reason") or "").split())[:300] or None
    patient = await patient_for_appointment(db, phone, name)
    outcome = await record_appointment_request(
        db, patient_name=name, phone_number=phone, doctor_requested=doctor.name, doctor_id=doctor.id,
        slot=when, reason=reason, call_log_id=None, patient_id=patient.id if patient else None,
        source=SOURCE_WEB_CHAT,
    )
    appointment = outcome.appointment
    log_event(db, appointment.id, EVENT_BOOKED, ACTOR_PATIENT, detail=visit_text(when), reason=reason)
    state["appointment"] = appointment
    state["booking"] = {"doctor": doctor.name, "when": visit_text(when), "name": name}
    count_hit(phone_key, BOOKING_LIMIT)
    count_hit(ip_key, BOOKING_LIMIT)
    return (
        f"Recorded as PENDING for {name} with {doctor.name}, {visit_text(when)}. "
        "Tell the visitor the request has been sent and the clinic team will call to confirm. Do not say it is booked or confirmed."
    )


# ---------- Chat turn ----------

FALLBACK_REPLY = "Sorry, I'm having trouble right now. Please try again in a moment."


async def chat_turn(db: AsyncSession, messages: List[dict], ip: str) -> dict:
    """One reply. Returns {"reply": str, "booking": {...} | None}. Commits when it books."""
    turns = clean_messages(messages)
    if not turns:
        return {"reply": "Hi! I can help you request an appointment. How can I help?", "booking": None}

    system = await build_system_prompt(db)
    convo = [dict(t) for t in turns]
    state: dict = {}
    reply = ""
    try:
        for _ in range(MAX_TOOL_ROUNDS):
            response = await client.messages.create(
                model=LIVE_MODEL, max_tokens=MAX_REPLY_TOKENS, system=system, messages=convo, tools=TOOLS,
            )
            reply = "".join(b.text for b in response.content if b.type == "text").strip()
            if response.stop_reason != "tool_use":
                break
            convo.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in response.content]})
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                args = block.input if isinstance(block.input, dict) else {}
                if block.name == "check_time":
                    out = await _check_time(db, args)
                elif block.name == "request_appointment":
                    out = await _book(db, args, ip, state)
                else:
                    out = "Unknown tool."
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
            convo.append({"role": "user", "content": results})
        else:
            reply = reply or FALLBACK_REPLY
    except anthropic.APIError as err:
        logger.error(f"Web chat: Claude error: {err}")
        await db.rollback()
        return {"reply": FALLBACK_REPLY, "booking": None}
    except Exception:
        logger.exception("Web chat failed")
        await db.rollback()
        return {"reply": FALLBACK_REPLY, "booking": None}

    reply = reply or FALLBACK_REPLY
    appointment = state.get("appointment")
    if appointment is not None:
        appointment.chat_transcript = _transcript(turns, reply)
        await db.commit()
        logger.info(f"Web chat booked appointment #{appointment.id} from {ip}")
    else:
        await db.rollback()  # nothing was written; release the session cleanly
    return {"reply": reply, "booking": state.get("booking")}
