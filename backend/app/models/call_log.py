"""One call record for every call to the clinic (a real phone call or a browser test call).

The columns under "Call record" are the structured record the clinic reviews after each call
(caller, contact, language, intent, doctor, preferred slot, outcome, booking status, next action).
They are filled from the transcript when the call ends (services/agent/call_finalizer.py).
"""
import re
from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm.attributes import set_committed_value

from app.database import Base

# Every call gets a call ID, SS-<1000 + id> (SS-1001, SS-1002, ...), shown to staff and stored in
# call_logs.call_ref so it can be looked up in the database too. Set automatically when the row is inserted
# and never changed. Rows from before the column are filled in by init_db.
CALL_REF_PREFIX = "SS-"
CALL_REF_OFFSET = 1000

CHANNEL_PHONE = "phone"
CHANNEL_BROWSER = "browser"

INTENTS = (
    "appointment_booking",
    "doctor_enquiry",
    "clinic_info",
    "missed_call_callback",
    "human_assistance",
    "emergency",
    "other",
)
# confirmed: a connected clinic system confirmed it; pending: staff must confirm
BOOKING_STATUSES = ("confirmed", "pending", "not_applicable")


def call_ref(call_id: int) -> str:
    return f"{CALL_REF_PREFIX}{CALL_REF_OFFSET + call_id}"


# "SS-1125", "ss1125", "Ss 1125" (any case, dash or space optional)
_CALL_REF_RE = re.compile(r"^SS[-\s]*(\d+)$", re.IGNORECASE)


def call_id_from_ref(term: Optional[str]) -> Optional[int]:
    """The call id a search term like "SS-1125" or "ss1125" names; None if it is not a call ID."""
    match = _CALL_REF_RE.match((term or "").strip())
    return int(match.group(1)) - CALL_REF_OFFSET if match else None


class CallLog(Base):
    __tablename__ = "call_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Call ID shown to staff (SS-1123 for id 123). Nullable only so the column can be added to old tables.
    call_ref: Mapped[Optional[str]] = mapped_column(String(20), unique=True, index=True, nullable=True)
    # The caller's number (Twilio From), or the number typed in on the browser test page
    phone_number: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    patient_id: Mapped[Optional[int]] = mapped_column(ForeignKey("patients.id"), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(20), default=CHANNEL_PHONE)
    call_sid: Mapped[Optional[str]] = mapped_column(String(50), unique=True, nullable=True)
    stream_sid: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    # in-progress | completed | transferred | failed
    status: Mapped[str] = mapped_column(String(20), default="in-progress", index=True)
    transcript: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    structured_summary: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    # Twilio-recorded calls: Twilio's link to the recording (played to staff through GET /api/calls/{id}/recording).
    # Browser practice calls recorded on our own server: "/api/calls/{id}/recording" (a file in RECORDINGS_DIR).
    recording_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    recording_sid: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

    # ---- Call record ----
    patient_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # en | hi | te: chosen during the call
    language: Mapped[Optional[str]] = mapped_column(String(5), nullable=True, index=True)
    intent: Mapped[Optional[str]] = mapped_column(String(30), nullable=True, index=True)
    doctor_requested: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    preferred_slot: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Short phrase, e.g. "Appointment request captured"
    outcome: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    booking_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    # e.g. "Clinic staff callback"
    next_action: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    # routine | soon | urgent | emergency
    urgency: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    patient: Mapped[Optional["Patient"]] = relationship("Patient")


@event.listens_for(CallLog, "after_insert")
def _assign_call_ref(mapper, connection, target: CallLog) -> None:
    """Give every new call its call ID in the same transaction as the insert, whichever code path created
    it (phone webhook, browser test call). Built from the primary key, so two calls never get the same one."""
    if target.call_ref:
        return
    ref = call_ref(target.id)
    table = CallLog.__table__
    connection.execute(table.update().where(table.c.id == target.id).values(call_ref=ref))
    set_committed_value(target, "call_ref", ref)


class CallTurn(Base):
    __tablename__ = "call_turns"

    id: Mapped[int] = mapped_column(primary_key=True)
    call_log_id: Mapped[int] = mapped_column(ForeignKey("call_logs.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
