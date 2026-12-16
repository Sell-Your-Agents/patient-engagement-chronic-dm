"""The agent's context for a call to the clinic: receptionist prompt, opening line, capabilities.

The prompt lists the doctors (with their working days and hours) and the clinic knowledge base
live from the database, so the agent can only state what the clinic has approved. It also lists
the upcoming appointments booked with the number the caller is phoning from: the only ones the
caller may hear about, move or cancel.
"""
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.appointment import ACTIVE_STATUSES, STATUS_CANCEL_REQUESTED, STATUS_CONFIRMED, Appointment
from app.models.call_log import CallLog
from app.models.callback_schedule import (
    FOLLOWUP_PENDING,
    KIND_EMERGENCY,
    TRANSFER_ANSWERED,
    TRANSFER_NOT_ANSWERED,
    FollowUp,
)
from app.models.knowledge import ClinicKnowledge
from app.models.patient import Patient
from app.prompts.inbound_prompts import (
    BOOKING_RULE_PENDING,
    CALLER_HINT_KNOWN,
    CALLER_HINT_UNKNOWN,
    CONTACT_RULE_KNOWN,
    CONTACT_RULE_UNKNOWN,
    EMERGENCY_RULE_NO_TRANSFER,
    EMERGENCY_RULE_OPEN_HOURS,
    EMERGENCY_RULE_TRANSFER,
    EMERGENCY_STEP_ASKED,
    EMERGENCY_STEP_NOT_ASKED,
    GREETING_KNOWN,
    GREETING_KNOWN_NO_EMERGENCY,
    HUMAN_RULE_REQUEST,
    HUMAN_RULE_TRANSFER,
    NO_PREVIOUS_CALLS_BLOCK,
    OPENING_EN,
    PREVIOUS_CALLS_BLOCK,
    RECEPTIONIST_PROMPT,
    RECENT_EMERGENCY_BLOCK,
    SAVED_LANGUAGE_NOTE,
    UPCOMING_APPOINTMENTS_BLOCK,
    UPCOMING_APPOINTMENTS_NO_NUMBER,
    UPCOMING_APPOINTMENTS_NONE,
)
from app.services.agent import emergency_settings
from app.services.agent.context_shared import (
    CAP_APPOINTMENT_CHANGE,
    CAP_APPOINTMENT_REQUEST,
    CAP_CALLBACK,
    CAP_ESCALATE,
    CAP_HUMAN,
    CAP_LANGUAGE,
    CAP_UNANSWERED,
    LANGUAGE_NAMES,
    CallContext,
    last_ten_digits,
    now_text,
    offered_languages,
    one_line,
    recording_line,
    shared_rules,
    spoken_hhmm,
)
from app.services.scheduling.clinic_scheduling import (
    calendar_text,
    clinic_now,
    get_active_doctors,
    schedule_text,
    visit_text,
)
from app.services.voice.telephony import can_transfer

settings = get_settings()

CATEGORY_LABELS = {"service": "Service", "faq": "FAQ", "policy": "Policy"}
# Dates listed for the agent (to turn "next Friday" into a date)
CALENDAR_DAYS = 14
# Upcoming appointments of the caller's number shown to the agent
UPCOMING_LIMIT = 5

INBOUND_CAPABILITIES = frozenset({
    CAP_APPOINTMENT_REQUEST, CAP_APPOINTMENT_CHANGE, CAP_CALLBACK, CAP_HUMAN, CAP_ESCALATE, CAP_LANGUAGE, CAP_UNANSWERED,
})


async def _doctor_blocks(db: AsyncSession) -> str:
    blocks = []
    for doctor in await get_active_doctors(db):
        lines = [
            f"* {doctor.name} (doctor_id={doctor.id}), {doctor.specialty}"
            + (f", {doctor.qualification}" if doctor.qualification else ""),
            f"  Available: {schedule_text(doctor)} (patients come any time within these hours)",
            f"  Sees patients for: {doctor.treats or 'not listed'}",
            f"  Consultation fee: {doctor.consultation_fee or 'not listed'}",
        ]
        if doctor.languages:
            lines.append(f"  Speaks: {doctor.languages}")
        blocks.append("\n".join(lines))
    return "\n".join(blocks) or "* No doctors are set up. Offer a callback from the clinic team."


async def _upcoming_block(db: AsyncSession, call: CallLog) -> str:
    """Upcoming appointments booked with the caller's number: the only ones they may hear about or change."""
    digits = last_ten_digits(call.phone_number)
    if len(digits) < 10:
        return UPCOMING_APPOINTMENTS_BLOCK.format(appointments=UPCOMING_APPOINTMENTS_NO_NUMBER)
    today = datetime.combine(clinic_now().date(), datetime.min.time())
    appointments = (await db.execute(
        select(Appointment)
        .where(
            Appointment.phone_number.like(f"%{digits}"),
            Appointment.status.in_(ACTIVE_STATUSES),
            (Appointment.start_at >= today) | Appointment.start_at.is_(None),
        )
        .order_by(Appointment.start_at.is_(None), Appointment.start_at, Appointment.id)
        .limit(UPCOMING_LIMIT)
    )).scalars().all()
    if not appointments:
        return UPCOMING_APPOINTMENTS_BLOCK.format(appointments=UPCOMING_APPOINTMENTS_NONE)
    lines = []
    for a in appointments:
        when = visit_text(a.start_at) if a.start_at else f"day not fixed yet (asked for: {a.preferred_time or 'not given'})"
        status = {
            STATUS_CONFIRMED: "confirmed by the clinic",
            STATUS_CANCEL_REQUESTED: "cancellation requested, waiting for the clinic team",
        }.get(a.status, "pending clinic confirmation")
        lines.append(f"- Appointment #{a.id}: {a.patient_name} with {a.doctor_display_name}, {when} ({status})")
    return UPCOMING_APPOINTMENTS_BLOCK.format(appointments="\n".join(lines))


async def _knowledge_blocks(db: AsyncSession) -> str:
    result = await db.execute(
        select(ClinicKnowledge)
        .where(ClinicKnowledge.is_active == True)  # noqa: E712
        .order_by(ClinicKnowledge.category, ClinicKnowledge.sort_order, ClinicKnowledge.id)
    )
    lines = [
        f"- [{CATEGORY_LABELS.get(item.category, item.category)}] {item.title}: {item.content}"
        for item in result.scalars().all()
    ]
    return "\n".join(lines) or "- Nothing is listed yet."


def _spoken_number(phone_number: str) -> str:
    digits = last_ten_digits(phone_number)
    return f"a number ending in {' '.join(digits[-4:])}" if len(digits) >= 4 else "their phone"


def _greeting_parts(
    call: CallLog, patient: Optional[Patient] = None, ask_emergency: bool = True
) -> Tuple[List[Tuple[str, str]], Optional[str]]:
    """Opening line parts, and the language to start in (None = ask the caller).

    A saved patient is greeted straight away in their saved language; anyone else is asked.
    ask_emergency: end a saved patient's / one-language greeting with the emergency question (else "How may I help you today?").
    """
    langs = offered_languages()
    saved = patient.preferred_language if patient else None
    if saved in langs and len(langs) > 1:
        line = (GREETING_KNOWN if ask_emergency else GREETING_KNOWN_NO_EMERGENCY)[saved].format(
            org_name=settings.clinic_name, agent_name=settings.clinic_agent_name, recording_line=recording_line(call, saved)
        )
        return [(one_line(line), saved)], saved
    english = OPENING_EN.format(
        org_name=settings.clinic_name,
        agent_name=settings.clinic_agent_name,
        recording_line=recording_line(call),
    )
    if len(langs) == 1:
        # One language only: no need to ask
        english = english.rsplit(" Would you like", 1)[0] + (
            " Are you experiencing a medical emergency?" if ask_emergency else " How may I help you today?"
        )
        return [(one_line(english), langs[0])], langs[0]
    names = {"en": "English", "hi": "Hindi", "te": "Telugu"}
    offered = [names[code] for code in langs]
    question = " or ".join([", ".join(offered[:-1]), offered[-1]]) if len(offered) > 1 else offered[0]
    english = english.replace("English, Hindi or Telugu", question)
    # One question, in English only (the caller answers with the language name)
    parts = [(one_line(english), "en")]
    return parts, None


# How much of a number's history the agent is shown (keeps the prompt small)
HISTORY_CALLS = 3
HISTORY_DAYS = 60
# An emergency from this number this recent is brought up first on the next call ("How is your father now?")
EMERGENCY_RECALL_DAYS = 7


def _emergency_outcome(task: FollowUp) -> str:
    if task.transfer_status == TRANSFER_ANSWERED:
        return "the caller was put through to the clinic team on that call"
    if task.transfer_status == TRANSFER_NOT_ANSWERED:
        return "nobody picked up when the call was forwarded; the caller was told to call the emergency number"
    if task.status == FOLLOWUP_PENDING:
        return "the clinic team has not called back yet"
    return "the clinic team has followed it up"


async def _recent_emergencies(db: AsyncSession, call: CallLog, digits: str) -> List[str]:
    """Emergencies reported from this number in the last EMERGENCY_RECALL_DAYS, open or closed, newest first. Shown
    even when that call also booked an appointment (whose summary is hidden below), so the next call never misses it."""
    since = (call.created_at or datetime.utcnow()) - timedelta(days=EMERGENCY_RECALL_DAYS)
    tasks = (await db.execute(
        select(FollowUp)
        .where(
            FollowUp.phone_number.like(f"%{digits}"),
            FollowUp.kind == KIND_EMERGENCY,
            FollowUp.created_at >= since,
            FollowUp.call_log_id != call.id,
        )
        .order_by(FollowUp.id.desc())
        .limit(2)
    )).scalars().all()
    offset = timedelta(minutes=settings.clinic_utc_offset_minutes)
    lines = []
    for t in tasks:
        when = (t.created_at + offset).strftime("%a %d %b, %I:%M %p")
        what = (t.reason or "an emergency").removeprefix("Emergency: ")
        lines.append(f"- {when} ({t.patient_name or 'name not given'}): {what}. Outcome: {_emergency_outcome(t)}.")
    return lines


async def _history_block(db: AsyncSession, call: CallLog) -> str:
    """Summaries of earlier calls from the same number, and its open follow-ups (appointments: _upcoming_block)."""
    digits = last_ten_digits(call.phone_number)
    if len(digits) < 10:
        return ""
    same_number = CallLog.phone_number.like(f"%{digits}")
    since = call.created_at - timedelta(days=HISTORY_DAYS) if call.created_at else None
    query = (
        select(CallLog)
        .where(same_number, CallLog.id != call.id, CallLog.summary.is_not(None), CallLog.status != "in-progress")
        .order_by(CallLog.id.desc())
        .limit(HISTORY_CALLS)
    )
    if since:
        query = query.where(CallLog.created_at >= since)
    earlier = list((await db.execute(query)).scalars().all())

    offset = timedelta(minutes=settings.clinic_utc_offset_minutes)
    # Calls that booked, moved or cancelled an appointment: their summaries quote times that may have changed
    # since, so they are shown without the summary text (current details are in UPCOMING APPOINTMENTS)
    ids = [c.id for c in earlier]
    appointment_calls: set = set()
    if ids:
        appointment_calls |= set((await db.execute(
            select(Appointment.call_log_id).where(Appointment.call_log_id.in_(ids))
        )).scalars().all())
        appointment_calls |= set((await db.execute(
            select(FollowUp.call_log_id).where(FollowUp.call_log_id.in_(ids), FollowUp.appointment_id.is_not(None))
        )).scalars().all())

    lines = []
    for c in earlier:
        when = ((c.started_at or c.created_at) + offset).strftime("%a %d %b, %I:%M %p")
        who = c.patient_name or "name not given"
        if c.id in appointment_calls:
            lines.append(
                f"- {when} ({who}): about an appointment (booked, moved or cancelled). "
                "Its day and time are not repeated here; use UPCOMING APPOINTMENTS."
            )
            continue
        extras = [x for x in (
            f"doctor: {c.doctor_requested}" if c.doctor_requested else "",
            f"outcome: {c.outcome}" if c.outcome else "",
        ) if x]
        lines.append(f"- {when} ({who}): {c.summary}" + (f" [{'; '.join(extras)}]" if extras else ""))

    emergencies = await _recent_emergencies(db, call, digits)
    tasks = (await db.execute(
        select(FollowUp)
        .where(
            FollowUp.phone_number.like(f"%{digits}"),
            FollowUp.status == FOLLOWUP_PENDING,
            FollowUp.appointment_id.is_(None),
            FollowUp.kind != KIND_EMERGENCY,  # listed under RECENT EMERGENCY instead
        )
        .order_by(FollowUp.id.desc())
        .limit(3)
    )).scalars().all()
    open_items = []
    for t in tasks:
        open_items.append(f"- Waiting for a clinic callback: {t.reason or t.kind.replace('_', ' ')}")

    if not lines and not open_items and not emergencies:
        return NO_PREVIOUS_CALLS_BLOCK
    return PREVIOUS_CALLS_BLOCK.format(
        emergencies=RECENT_EMERGENCY_BLOCK.format(emergencies="\n".join(emergencies)) if emergencies else "",
        calls="\n".join(lines) or "- (no summaries)",
        open_items="\n".join(open_items) or "- Nothing open",
    )


async def build_inbound_context(db: AsyncSession, call: CallLog, patient: Optional[Patient]) -> CallContext:
    """Someone phoned the clinic number (a real phone, or a test call from the browser)."""
    phone = call.phone_number or ""
    await emergency_settings.load(db)
    # Is the emergency question asked on this call (always mode, or the clinic is closed)? If so an emergency
    # is put through to the number selected in Settings, when this call can be transferred
    ask_emergency = emergency_settings.asks_emergency_question()
    forward_emergency = ask_emergency and can_transfer(call.call_sid, emergency_settings.forward_number())
    emergency_number = emergency_settings.spoken_number()
    if forward_emergency:
        emergency_rule = EMERGENCY_RULE_TRANSFER
    elif ask_emergency:
        emergency_rule = EMERGENCY_RULE_NO_TRANSFER.format(emergency_number=emergency_number)
    else:
        emergency_rule = EMERGENCY_RULE_OPEN_HOURS.format(emergency_number=emergency_number)
    callback_hours = (
        f" between {spoken_hhmm(settings.staff_callback_start)} and {spoken_hhmm(settings.staff_callback_end)}"
    )
    prompt = RECEPTIONIST_PROMPT.format(
        agent_name=settings.clinic_agent_name,
        org_name=settings.clinic_name,
        emergency_number=emergency_number,
        ambulance_number=settings.ambulance_number,
        emergency_step=EMERGENCY_STEP_ASKED if ask_emergency else EMERGENCY_STEP_NOT_ASKED,
        now=now_text(),
        phone_text=phone or "not available",
        caller_hint=CALLER_HINT_KNOWN.format(name=patient.name) if patient else CALLER_HINT_UNKNOWN,
        history_block=await _history_block(db, call),
        upcoming_block=await _upcoming_block(db, call),
        calendar=calendar_text(CALENDAR_DAYS),
        language_note=SAVED_LANGUAGE_NOTE.format(language_name=LANGUAGE_NAMES[patient.preferred_language])
        if patient and patient.preferred_language in LANGUAGE_NAMES and len(offered_languages()) > 1 else "",
        contact_rule=CONTACT_RULE_KNOWN.format(spoken_number=_spoken_number(phone)) if len(last_ten_digits(phone)) >= 10 else CONTACT_RULE_UNKNOWN,
        booking_rule=BOOKING_RULE_PENDING,
        callback_hours=callback_hours,
        human_rule=HUMAN_RULE_TRANSFER if can_transfer(call.call_sid) else HUMAN_RULE_REQUEST.format(callback_hours=callback_hours),
        emergency_rule=emergency_rule,
        doctor_blocks=await _doctor_blocks(db),
        knowledge_blocks=await _knowledge_blocks(db),
    )
    parts, language = _greeting_parts(call, patient, ask_emergency)
    return CallContext(
        system_prompt=prompt + shared_rules(),
        greeting_parts=parts,
        capabilities=INBOUND_CAPABILITIES,
        patient=patient,
        language=language,
        emergency_forward=forward_emergency,
    )
