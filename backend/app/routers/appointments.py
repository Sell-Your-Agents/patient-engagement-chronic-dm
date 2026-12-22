"""Appointment requests and bookings. Staff confirm, reschedule, cancel or complete them here.

Requests the agent records start "pending" (Pending confirmation). Staff call the patient,
agree the day and rough time (within the doctor's working hours), then confirm. Confirming or
cancelling also closes the appointment's follow-up tasks.

A patient's cancellation request ("cancel_requested") is settled here too: staff either confirm the
cancellation (status cancelled) or keep the appointment (back to pending / confirmed).
"""
import json
from datetime import datetime
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.deps import get_current_user
from app.config import get_settings
from app.database import get_db
from app.models.appointment import (
    ACTOR_PATIENT,
    ACTOR_STAFF,
    EVENT_BOOKED,
    EVENT_CANCEL_REQUESTED,
    EVENT_CANCELLED,
    EVENT_CONFIRMED,
    EVENT_KEPT,
    EVENT_RESCHEDULED,
    SOURCE_STAFF,
    STATUS_CANCEL_REQUESTED,
    STATUS_CANCELLED,
    STATUS_CONFIRMED,
    STATUS_PENDING,
    STATUSES,
    Appointment,
    AppointmentEvent,
    log_event,
)
from app.models.call_log import CallLog, call_ref
from app.models.callback_schedule import FOLLOWUP_PENDING, KIND_CANCEL_REQUEST, KIND_RESCHEDULED, FollowUp
from app.models.doctor import Doctor
from app.models.user import User
from app.routers.clinic import normalize_phone
from app.routers.followups import SavedPatient, saved_patients
from app.services.agent.context_shared import patient_for_appointment
from app.services.scheduling.appointment_service import appointment_when
from app.services.scheduling.callback_service import close_appointment_follow_ups
from app.services.scheduling.clinic_scheduling import BookingError, check_visit, visit_text

settings = get_settings()
router = APIRouter(prefix="/api/appointments", tags=["appointments"])

STATUS_PATTERN = "^(" + "|".join(STATUSES) + ")$"


class ChatTurn(BaseModel):
    role: str  # user | assistant
    text: str


class AppointmentResponse(BaseModel):
    id: int
    doctor_id: Optional[int]
    doctor_name: str
    doctor_specialty: Optional[str]
    doctor_requested: Optional[str]
    patient_id: Optional[int]
    patient_name: str
    # male | female (null when the call could not tell), how the patient is related to the caller
    # (self, daughter, friend ...), and what the gender was taken from (relation | caller said | name | caller's voice)
    patient_gender: Optional[str] = None
    patient_relation: Optional[str] = None
    gender_source: Optional[str] = None
    phone_number: Optional[str]
    call_log_id: Optional[int]
    call_ref: Optional[str]
    reason: Optional[str]
    preferred_time: Optional[str]
    start_at: Optional[datetime]
    end_at: Optional[datetime]
    status: str
    source: str
    staff_notes: Optional[str]
    # Last change the patient made by phone ("Moved by patient: was ...", "Patient asked to cancel")
    change_note: Optional[str]
    # Latest staff/patient decision: "cancelled" | "rescheduled", its reason and time (UTC)
    last_action: Optional[str] = None
    last_action_reason: Optional[str] = None
    last_action_at: Optional[datetime] = None
    confirmed_at: Optional[datetime]
    created_at: datetime
    # The call the agent recorded this request on: its summary (the conversation context), when it
    # happened (UTC) and its language. Empty for staff bookings, or until the call has been summarised.
    call_summary: Optional[str] = None
    call_at: Optional[datetime] = None
    call_language: Optional[str] = None
    # The name saved on the patient record (patient_name is the name as heard on the call)
    patient_saved_name: Optional[str] = None
    # The patient's unique MRN (MRN-1003); null for callers not saved as a patient
    patient_code: Optional[str] = None
    # Later calls that moved or cancelled this appointment (the booking call is call_log_id), oldest first
    related_calls: List["RelatedCall"] = []
    # Everything that happened to it, oldest first: calls (with each call's summary) and staff actions
    timeline: List["TimelineEvent"] = []
    # The online chat the request was made in (source web_chat), oldest message first
    chat_transcript: Optional[List[ChatTurn]] = None


class TimelineEvent(BaseModel):
    # booked | rescheduled | cancel_requested | confirmed | cancelled | kept
    kind: str
    # patient (on a call) | staff
    actor: str
    at: datetime
    staff_name: Optional[str] = None
    call_log_id: Optional[int] = None
    call_ref: Optional[str] = None
    # That call's summary (null until it has been summarised, and for staff actions)
    call_summary: Optional[str] = None
    detail: Optional[str] = None
    reason: Optional[str] = None


class RelatedCall(BaseModel):
    call_log_id: int
    call_ref: str
    # rescheduled | cancel_request
    kind: str
    at: datetime


AppointmentResponse.model_rebuild()
TimelineEvent.model_rebuild()


def _chat_turns(a: Appointment) -> Optional[List[ChatTurn]]:
    if not a.chat_transcript:
        return None
    try:
        return [ChatTurn(role=t["role"], text=t["text"]) for t in json.loads(a.chat_transcript)]
    except (ValueError, KeyError, TypeError):
        return None


def _out(
    a: Appointment,
    call: Optional[CallLog] = None,
    saved: Optional[SavedPatient] = None,
    related: Optional[List[RelatedCall]] = None,
    timeline: Optional[List[TimelineEvent]] = None,
) -> AppointmentResponse:
    return AppointmentResponse(
        id=a.id,
        doctor_id=a.doctor_id,
        doctor_name=a.doctor_display_name,
        doctor_specialty=a.doctor.specialty if a.doctor else None,
        doctor_requested=a.doctor_requested,
        patient_id=a.patient_id,
        patient_name=a.patient_name,
        patient_gender=a.patient_gender,
        patient_relation=a.patient_relation,
        gender_source=a.gender_source,
        phone_number=a.phone_number,
        call_log_id=a.call_log_id,
        call_ref=call_ref(a.call_log_id) if a.call_log_id else None,
        reason=a.reason,
        preferred_time=a.preferred_time,
        start_at=a.start_at,
        end_at=a.end_at,
        status=a.status,
        source=a.source,
        staff_notes=a.staff_notes,
        chat_transcript=_chat_turns(a),
        change_note=a.change_note,
        last_action=a.last_action,
        last_action_reason=a.last_action_reason,
        last_action_at=a.last_action_at,
        confirmed_at=a.confirmed_at,
        created_at=a.created_at,
        call_summary=call.summary if call else None,
        call_at=(call.started_at or call.created_at) if call else None,
        call_language=call.language if call else None,
        patient_saved_name=saved.name if saved else None,
        patient_code=saved.code if saved else None,
        related_calls=related or [],
        timeline=timeline or [],
    )


async def _related_calls(db: AsyncSession, appointments: List[Appointment]) -> Dict[int, List[RelatedCall]]:
    """Calls after the booking call that moved or cancelled each appointment, from its follow-ups (one query)."""
    ids = [a.id for a in appointments]
    if not ids:
        return {}
    rows = (await db.execute(
        select(FollowUp)
        .where(
            FollowUp.appointment_id.in_(ids),
            FollowUp.call_log_id.is_not(None),
            FollowUp.kind.in_((KIND_RESCHEDULED, KIND_CANCEL_REQUEST)),
        )
        .order_by(FollowUp.created_at, FollowUp.id)
    )).scalars().all()
    booked_on = {a.id: a.call_log_id for a in appointments}
    out: Dict[int, List[RelatedCall]] = {}
    for t in rows:
        if t.call_log_id == booked_on.get(t.appointment_id):
            continue
        out.setdefault(t.appointment_id, []).append(
            RelatedCall(call_log_id=t.call_log_id, call_ref=call_ref(t.call_log_id), kind=t.kind, at=t.created_at)
        )
    return out


_LEGACY_KIND = {KIND_RESCHEDULED: EVENT_RESCHEDULED, KIND_CANCEL_REQUEST: EVENT_CANCEL_REQUESTED}


async def _timelines(
    db: AsyncSession,
    appointments: List[Appointment],
    calls: Dict[int, CallLog],
    related: Dict[int, List[RelatedCall]],
) -> Dict[int, List[TimelineEvent]]:
    """Each appointment's history, oldest first: stored events, plus the booking call and any later calls
    of appointments that predate the event log (so older ones still show their calls)."""
    ids = [a.id for a in appointments]
    if not ids:
        return {}
    rows = (await db.execute(
        select(AppointmentEvent).where(AppointmentEvent.appointment_id.in_(ids)).order_by(AppointmentEvent.created_at, AppointmentEvent.id)
    )).scalars().all()
    stored: Dict[int, List[AppointmentEvent]] = {}
    for e in rows:
        stored.setdefault(e.appointment_id, []).append(e)

    # Calls we need summaries for (the booking calls are already loaded) and staff names
    need = {e.call_log_id for e in rows if e.call_log_id and e.call_log_id not in calls}
    need |= {r.call_log_id for rel in related.values() for r in rel if r.call_log_id not in calls}
    summaries = {c.id: c for c in calls.values()}
    if need:
        for c in (await db.execute(select(CallLog).where(CallLog.id.in_(need)))).scalars().all():
            summaries[c.id] = c
    user_ids = {e.user_id for e in rows if e.user_id}
    staff = {}
    if user_ids:
        staff = {u.id: u.name for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}

    def call_bits(call_id: Optional[int]) -> dict:
        if not call_id:
            return {}
        c = summaries.get(call_id)
        return {"call_log_id": call_id, "call_ref": call_ref(call_id), "call_summary": c.summary if c else None}

    out: Dict[int, List[TimelineEvent]] = {}
    for a in appointments:
        events = [
            TimelineEvent(
                kind=e.kind, actor=e.actor, at=e.created_at, staff_name=staff.get(e.user_id),
                detail=e.detail, reason=e.reason, **call_bits(e.call_log_id),
            )
            for e in stored.get(a.id, [])
        ]
        have_calls = {e.call_log_id for e in events if e.call_log_id}
        legacy: List[TimelineEvent] = []
        if a.call_log_id and a.call_log_id not in have_calls and a.source != SOURCE_STAFF:
            call = summaries.get(a.call_log_id)
            legacy.append(TimelineEvent(
                kind=EVENT_BOOKED, actor=ACTOR_PATIENT, at=(call.started_at or call.created_at) if call else a.created_at,
                **call_bits(a.call_log_id),
            ))
        for r in related.get(a.id, []):
            if r.call_log_id not in have_calls:
                legacy.append(TimelineEvent(kind=_LEGACY_KIND.get(r.kind, r.kind), actor=ACTOR_PATIENT, at=r.at, **call_bits(r.call_log_id)))
        out[a.id] = sorted(legacy + events, key=lambda e: e.at)
    return out


async def _calls_by_id(db: AsyncSession, appointments: List[Appointment]) -> Dict[int, CallLog]:
    """The calls these appointments were recorded on, in one query."""
    ids = {a.call_log_id for a in appointments if a.call_log_id}
    if not ids:
        return {}
    rows = (await db.execute(select(CallLog).where(CallLog.id.in_(ids)))).scalars().all()
    return {c.id: c for c in rows}


async def _full(db: AsyncSession, appointment_id: int) -> AppointmentResponse:
    """One appointment with its call details."""
    appointment = await _load(db, appointment_id)
    call = await db.get(CallLog, appointment.call_log_id) if appointment.call_log_id else None
    saved = await saved_patients(db, [appointment.patient_id])
    related = await _related_calls(db, [appointment])
    calls = {call.id: call} if call else {}
    timelines = await _timelines(db, [appointment], calls, related)
    return _out(appointment, call, saved.get(appointment.patient_id), related.get(appointment.id), timelines.get(appointment.id))


async def sync_call_booking_status(db: AsyncSession, call_log_id: Optional[int]) -> None:
    """Keep the call record's booking status in step with what staff did to its appointments."""
    if not call_log_id:
        return
    call = await db.get(CallLog, call_log_id)
    if not call or call.booking_status == "not_applicable":
        return
    await db.flush()
    statuses = (await db.execute(select(Appointment.status).where(Appointment.call_log_id == call_log_id))).scalars().all()
    live = [x for x in statuses if x != STATUS_CANCELLED]
    if not live:
        return
    confirmed = all(x == STATUS_CONFIRMED for x in live)
    call.booking_status = "confirmed" if confirmed else "pending"
    call.next_action = "None" if confirmed else "Clinic staff callback to confirm appointment"


async def _load(db: AsyncSession, appointment_id: int) -> Appointment:
    result = await db.execute(
        select(Appointment).options(selectinload(Appointment.doctor)).where(Appointment.id == appointment_id)
    )
    appointment = result.scalar_one_or_none()
    if not appointment:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return appointment


@router.get("/", response_model=List[AppointmentResponse])
async def list_appointments(
    patient_id: Optional[int] = Query(None),
    doctor_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None, pattern=STATUS_PATTERN),
    source: Optional[str] = Query(None, pattern="^(agent|staff|web_chat)$"),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Appointments; pending requests first, then by time."""
    query = select(Appointment).options(selectinload(Appointment.doctor))
    if patient_id:
        query = query.where(Appointment.patient_id == patient_id)
    if doctor_id:
        query = query.where(Appointment.doctor_id == doctor_id)
    if status:
        query = query.where(Appointment.status == status)
    if source:
        query = query.where(Appointment.source == source)
    if date_from:
        query = query.where(Appointment.start_at >= date_from.replace(tzinfo=None))
    if date_to:
        query = query.where(Appointment.start_at < date_to.replace(tzinfo=None))
    query = query.order_by(Appointment.created_at.desc(), Appointment.id.desc())
    result = await db.execute(query.offset(skip).limit(limit))
    appointments = list(result.scalars().all())
    calls = await _calls_by_id(db, appointments)
    saved = await saved_patients(db, [a.patient_id for a in appointments])
    related = await _related_calls(db, appointments)
    timelines = await _timelines(db, appointments, calls, related)
    return [_out(a, calls.get(a.call_log_id), saved.get(a.patient_id), related.get(a.id), timelines.get(a.id)) for a in appointments]


class StaffAppointmentCreate(BaseModel):
    patient_name: str = Field(min_length=1, max_length=120)
    phone_number: str = Field(min_length=6, max_length=20)
    doctor_id: int
    start_at: datetime
    reason: Optional[str] = Field(None, max_length=500)
    confirmed: bool = True


@router.post("/", response_model=AppointmentResponse, status_code=201)
async def create_appointment(
    data: StaffAppointmentCreate, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    """Staff book a visit within a doctor's working hours (e.g. for a walk-in or a phone call they took)."""
    doctor = await db.get(Doctor, data.doctor_id)
    if not doctor or not doctor.is_active:
        raise HTTPException(status_code=400, detail="Doctor not found")
    try:
        start_at = check_visit(doctor, data.start_at.replace(tzinfo=None))
    except BookingError as err:
        raise HTTPException(status_code=400, detail=str(err))
    phone = normalize_phone(data.phone_number)
    # The person the visit is for: their own patient record (and patient ID), even on a shared family number
    patient = await patient_for_appointment(db, phone, data.patient_name)
    appointment = Appointment(
        doctor_id=doctor.id,
        doctor_requested=doctor.specialty,
        patient_id=patient.id if patient else None,
        patient_name=data.patient_name.strip(),
        phone_number=phone,
        reason=data.reason,
        start_at=start_at,
        preferred_time=visit_text(start_at),
        status=STATUS_CONFIRMED if data.confirmed else STATUS_PENDING,
        source=SOURCE_STAFF,
        confirmed_by_user_id=user.id if data.confirmed else None,
        confirmed_at=datetime.utcnow() if data.confirmed else None,
    )
    db.add(appointment)
    await db.flush()
    log_event(db, appointment.id, EVENT_BOOKED, ACTOR_STAFF, user_id=user.id, detail=visit_text(start_at), reason=data.reason)
    if data.confirmed:
        log_event(db, appointment.id, EVENT_CONFIRMED, ACTOR_STAFF, user_id=user.id)
    await db.commit()
    return await _full(db, appointment.id)


@router.get("/{appointment_id}", response_model=AppointmentResponse)
async def get_appointment(appointment_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    return await _full(db, appointment_id)


class AppointmentUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern=STATUS_PATTERN)
    doctor_id: Optional[int] = None
    # Clinic time; set together with doctor_id (or the current doctor)
    start_at: Optional[datetime] = None
    staff_notes: Optional[str] = Field(None, max_length=2000)
    # Why it was rescheduled or cancelled (saved as the latest decision with the time)
    reason: Optional[str] = Field(None, max_length=500)


@router.patch("/{appointment_id}", response_model=AppointmentResponse)
async def update_appointment(
    appointment_id: int,
    data: AppointmentUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Confirm (optionally setting doctor and visit time), reschedule, cancel or complete an appointment.

    For a patient's cancellation request: status "cancelled" confirms it; "pending"/"confirmed"
    keeps the appointment.
    """
    appointment = await _load(db, appointment_id)

    if data.doctor_id is not None or data.start_at is not None:
        doctor_id = data.doctor_id if data.doctor_id is not None else appointment.doctor_id
        doctor = await db.get(Doctor, doctor_id) if doctor_id else None
        if not doctor:
            raise HTTPException(status_code=400, detail="Choose a doctor")
        moved = data.doctor_id not in (None, appointment.doctor_id) or (
            data.start_at is not None and data.start_at.replace(tzinfo=None) != appointment.start_at
        )
        start = data.start_at or appointment.start_at
        before = f"{appointment.doctor_display_name}, {appointment_when(appointment)}"
        had_visit = appointment.start_at is not None
        if start and moved:
            try:
                start = check_visit(doctor, start.replace(tzinfo=None))
            except BookingError as err:
                raise HTTPException(status_code=400, detail=str(err))
            appointment.start_at = start
            appointment.end_at = None
            appointment.preferred_time = visit_text(start)
        appointment.doctor_id = doctor.id
        appointment.doctor = doctor
        if moved and appointment.start_at:
            if had_visit:
                appointment.change_note = f"Rescheduled by staff: was {before}"[:300]
                appointment.last_action = "rescheduled"
                appointment.last_action_reason = (data.reason or "").strip() or None
                appointment.last_action_at = datetime.utcnow()
                log_event(db, appointment.id, EVENT_RESCHEDULED, ACTOR_STAFF, user_id=user.id,
                          detail=f"{before} → {appointment_when(appointment)}", reason=data.reason)
            # Open tasks for this appointment show the new doctor and time
            tasks = await db.execute(
                select(FollowUp).where(FollowUp.appointment_id == appointment.id, FollowUp.status == FOLLOWUP_PENDING)
            )
            for task in tasks.scalars().all():
                task.doctor_requested = doctor.name
                task.preferred_time = visit_text(appointment.start_at)

    if data.staff_notes is not None:
        appointment.staff_notes = data.staff_notes

    if data.status and data.status != appointment.status:
        previous = appointment.status
        if data.status == STATUS_CONFIRMED:
            if not appointment.start_at or not appointment.doctor_id:
                raise HTTPException(status_code=400, detail="Set the doctor and the visit day and time before confirming")
            appointment.confirmed_by_user_id = user.id
            appointment.confirmed_at = datetime.utcnow()
        appointment.status = data.status
        if data.status == STATUS_CANCELLED:
            appointment.last_action = "cancelled"
            appointment.last_action_reason = (data.reason or "").strip() or None
            appointment.last_action_at = datetime.utcnow()
        if previous == STATUS_CANCEL_REQUESTED and data.status != STATUS_CANCELLED:
            log_event(db, appointment.id, EVENT_KEPT, ACTOR_STAFF, user_id=user.id, reason=data.reason)
        elif data.status in (STATUS_CONFIRMED, STATUS_CANCELLED):
            log_event(db, appointment.id, EVENT_CONFIRMED if data.status == STATUS_CONFIRMED else EVENT_CANCELLED,
                      ACTOR_STAFF, user_id=user.id, reason=data.reason if data.status == STATUS_CANCELLED else None)
        if data.status in (STATUS_CONFIRMED, STATUS_CANCELLED):
            await close_appointment_follow_ups(db, appointment.id, user.id)
        elif previous == STATUS_CANCEL_REQUESTED:
            # Staff kept the appointment: the cancellation request is settled
            await close_appointment_follow_ups(db, appointment.id, user.id, kinds=(KIND_CANCEL_REQUEST,))
        if previous == STATUS_CANCEL_REQUESTED and data.status != STATUS_CANCELLED:
            # The cancel request is settled; a "Rescheduled by staff" note set above stays
            if (appointment.change_note or "").startswith("Patient asked to cancel"):
                appointment.change_note = None

    await sync_call_booking_status(db, appointment.call_log_id)
    await db.commit()
    db.expire(appointment)
    return await _full(db, appointment_id)
