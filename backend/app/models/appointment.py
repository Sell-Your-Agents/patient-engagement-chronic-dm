"""Appointment requests and bookings.

The agent never confirms an appointment by itself. A request it records starts "pending"
(Pending confirmation); clinic staff confirm or cancel it from the dashboard. When a clinic
appointment system is connected (services/scheduling/appointment_service.py) and it reports a
successful booking, the request is stored "confirmed" straight away.

There are no fixed slots: doctors have working days and hours, and patients come any time within
them. start_at is the visit day and the patient's rough arrival time (clinic time); end_at is unused.

A patient who calls again from the number they booked with can:
  - move the visit to another day/time (done straight away, noted in change_note, staff told), or
  - ask to cancel it: the status becomes "cancel_requested" until staff confirm the cancellation.

Clinic datetimes (start_at / end_at) are naive and in local clinic time; created_at is UTC.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

SOURCE_AGENT = "agent"
SOURCE_STAFF = "staff"
SOURCE_WEB_CHAT = "web_chat"  # requested through the public chat widget on the login page

STATUS_PENDING = "pending"  # Pending confirmation
STATUS_CONFIRMED = "confirmed"
STATUS_CANCEL_REQUESTED = "cancel_requested"  # the patient asked to cancel; staff confirm
STATUS_CANCELLED = "cancelled"
STATUS_COMPLETED = "completed"
STATUSES = (STATUS_PENDING, STATUS_CONFIRMED, STATUS_CANCEL_REQUESTED, STATUS_CANCELLED, STATUS_COMPLETED)
# Still upcoming (the patient may call to move or cancel these)
ACTIVE_STATUSES = (STATUS_PENDING, STATUS_CONFIRMED, STATUS_CANCEL_REQUESTED)


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(primary_key=True)
    call_log_id: Mapped[Optional[int]] = mapped_column(ForeignKey("call_logs.id"), nullable=True, index=True)
    patient_id: Mapped[Optional[int]] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    # Null when the caller only named a specialty, or a doctor we have no profile for
    doctor_id: Mapped[Optional[int]] = mapped_column(ForeignKey("doctors.id"), nullable=True, index=True)
    # The doctor or specialty as the caller asked for it ("General Physician", "Dr. Agarwal")
    doctor_requested: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    patient_name: Mapped[str] = mapped_column(String(120))
    # male | female, worked out on the call (see gender_inference.py); null when it could not be told
    patient_gender: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # How the patient is related to the caller: self, daughter, son, mother, friend ...
    patient_relation: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    # What the gender was taken from: relation | caller said | name | caller's voice
    gender_source: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    phone_number: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # The caller's preferred time in words ("Tomorrow around 5 PM", "Tomorrow evening")
    preferred_time: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # Visit day and rough arrival time (within the doctor's working hours), when known
    start_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, index=True)
    end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default=STATUS_PENDING, index=True)
    source: Mapped[str] = mapped_column(String(20), default=SOURCE_AGENT, index=True)
    # Reference returned by a connected clinic appointment system, if any
    external_ref: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    staff_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # The online chat this request was made in (source web_chat): JSON list of {role, text}; kept apart from
    # staff_notes, which staff edit
    chat_transcript: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Last change to the visit, for staff, e.g. ": was Fri 21 Nov, around 2 PM",
    # "Patient asked to cancel", "Rescheduled by staff: was ..."
    change_note: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    # The latest decision on the visit: "cancelled" or "rescheduled", why, and when (UTC).
    # Only the newest one is kept: a reschedule followed by a cancel shows the cancel.
    last_action: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    last_action_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    last_action_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Loaded together with the appointment ("selectin"): async code must never lazy-load it
    doctor: Mapped[Optional["Doctor"]] = relationship("Doctor", lazy="selectin")

    @property
    def doctor_display_name(self) -> str:
        return self.doctor.name if self.doctor else (self.doctor_requested or "Not chosen")


# What happened to an appointment, in order: one row per step, from a call or from staff
EVENT_BOOKED = "booked"
EVENT_RESCHEDULED = "rescheduled"
EVENT_CANCEL_REQUESTED = "cancel_requested"
EVENT_CANCELLED = "cancelled"
EVENT_CONFIRMED = "confirmed"
EVENT_KEPT = "kept"  # staff declined a patient's cancellation request

ACTOR_PATIENT = "patient"  # on a call
ACTOR_STAFF = "staff"


class AppointmentEvent(Base):
    """History of an appointment (booked, moved, cancel asked, confirmed, cancelled ...).

    Call events carry call_log_id (and so that call's summary); staff events carry user_id.
    """

    __tablename__ = "appointment_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    actor: Mapped[str] = mapped_column(String(10))
    call_log_id: Mapped[Optional[int]] = mapped_column(ForeignKey("call_logs.id"), nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    # e.g. "Fri 12 Dec, around 12 PM -> Fri 11 Dec, around 11:30 AM"
    detail: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


def log_event(
    db,
    appointment_id: int,
    kind: str,
    actor: str,
    *,
    call_log_id: Optional[int] = None,
    user_id: Optional[int] = None,
    detail: Optional[str] = None,
    reason: Optional[str] = None,
) -> None:
    """Add a history row (committed with the caller's transaction)."""
    db.add(AppointmentEvent(
        appointment_id=appointment_id, kind=kind, actor=actor, call_log_id=call_log_id, user_id=user_id,
        detail=(detail or None) and detail[:400], reason=(reason or None) and reason[:500],
    ))
