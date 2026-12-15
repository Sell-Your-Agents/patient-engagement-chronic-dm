"""People who have called the clinic (or been added by staff).

A row is created or updated after a call once the caller has given their name, so staff can see
every call, appointment request and follow-up for one person in one place.

Family members often share a phone, so one number can have several patients: a patient is one name on
one number (unique together), each with their own patient ID. An appointment booked for someone else on
the caller's phone gets that person's own patient record (services/agent/context_shared.py
patient_for_appointment); callbacks and other follow-ups stay with the caller's record.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Index, Integer, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.orm.attributes import set_committed_value

from app.database import Base

LANGUAGES = ("en", "hi", "te")

# Every patient gets a unique patient ID, PT-<1000 + id> (PT-1001, PT-1002 ...), so staff can tell apart
# patients with the same name. It is stored in patients.patient_code, set automatically when the row is
# inserted (by staff or after a call) and never changed. Rows from before the column are filled in by init_db.
PATIENT_CODE_PREFIX = "PT-"
PATIENT_CODE_OFFSET = 1000


def make_patient_code(patient_id: int) -> str:
    return f"{PATIENT_CODE_PREFIX}{PATIENT_CODE_OFFSET + patient_id}"


def normalize_patient_code(term: Optional[str]) -> Optional[str]:
    """A search term like "PT-1003", "pt1003" or "PT 1003" as the stored code "PT-1003"; None if it is not one."""
    t = (term or "").strip().upper().replace(" ", "")
    if not t.startswith("PT"):
        return None
    digits = t[2:].lstrip("-")
    if not digits.isdigit():
        return None
    return f"{PATIENT_CODE_PREFIX}{int(digits)}"


class Patient(Base):
    __tablename__ = "patients"
    # One name per number; the same number may have several patients (family members sharing a phone).
    # Old databases get this index, and lose the old unique index on phone_number, in init_db.
    __table_args__ = (Index("uq_patients_phone_name", "phone_number", "name", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    # Unique patient ID shown to staff (PT-1003). Nullable only so the column can be added to old tables.
    patient_code: Mapped[Optional[str]] = mapped_column(String(20), unique=True, index=True, nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    # Not unique: family members can share a number (see the module docstring)
    phone_number: Mapped[str] = mapped_column(String(20), index=True)
    # en | hi | te (the language of their latest call)
    preferred_language: Mapped[str] = mapped_column(String(5), default="en")
    # male | female, from an appointment booked on a call for this person (null when not known)
    gender: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # Age in years, entered by staff (null when not known)
    age: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


@event.listens_for(Patient, "after_insert")
def _assign_patient_code(mapper, connection, target: Patient) -> None:
    """Give every new patient its patient ID in the same transaction as the insert, whichever code path
    created it (staff "Add patient", or the call finalizer after an agent call). It is built from the
    primary key, so two patients can never get the same one."""
    if target.patient_code:
        return
    code = make_patient_code(target.id)
    table = Patient.__table__
    connection.execute(table.update().where(table.c.id == target.id).values(patient_code=code))
    set_committed_value(target, "patient_code", code)
