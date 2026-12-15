"""How emergency calls are handled, from the settings staff save in the console (models/clinic_settings.py).

A snapshot of the settings row is kept in memory: it is refreshed at the start of every call and
whenever staff save, so the code that has no database session (spoken messages, transfers) reads it
with current(). The backend runs as one process, so one snapshot is enough.

  - mode "always":       the emergency question is asked on every call; an emergency is forwarded.
  - mode "after_hours":  the same, but only while the clinic is closed. While it is open the question is
                         not asked, and a caller who describes an emergency is given the emergency and
                         ambulance numbers (no forwarding) plus an urgent follow-up for staff.
The number an emergency is forwarded to is the one staff selected (doctor or emergency). The doctor's
number is never spoken to callers; only the emergency number is.
"""
import logging
from dataclasses import dataclass
from typing import List, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.clinic_settings import (
    CONTACT_CHOICES,
    CONTACT_DOCTOR,
    CONTACT_EMERGENCY,
    EMERGENCY_MODES,
    MODE_ALWAYS,
    ClinicSettings,
)
from app.services.scheduling.clinic_scheduling import clinic_now

logger = logging.getLogger(__name__)
settings = get_settings()

SETTINGS_ROW_ID = 1


def default_hours() -> List[dict]:
    """Monday to Saturday, open during the staff callback hours; Sunday closed."""
    return [
        {"day": day, "open": day != 6, "start": settings.staff_callback_start, "end": settings.staff_callback_end}
        for day in range(7)
    ]


@dataclass(frozen=True)
class EmergencySettings:
    mode: str = MODE_ALWAYS
    contact_choice: str = CONTACT_EMERGENCY
    doctor_number: str = ""
    # As saved; empty = use EMERGENCY_NUMBER from .env (see spoken_number())
    emergency_number: str = ""
    hours: tuple = ()
    # False until staff save the settings once; until then emergencies keep going to HUMAN_TRANSFER_NUMBER
    saved: bool = False


_current = EmergencySettings()


def from_row(row: Optional[ClinicSettings]) -> EmergencySettings:
    if row is None:
        return EmergencySettings()
    return EmergencySettings(
        mode=row.emergency_mode if row.emergency_mode in EMERGENCY_MODES else MODE_ALWAYS,
        contact_choice=row.contact_choice if row.contact_choice in CONTACT_CHOICES else CONTACT_EMERGENCY,
        doctor_number=row.doctor_number or "",
        emergency_number=row.emergency_number or "",
        hours=tuple(row.hours or ()),
        saved=True,
    )


def set_current(value: EmergencySettings) -> None:
    global _current
    _current = value


def current() -> EmergencySettings:
    return _current


async def load(db: AsyncSession) -> EmergencySettings:
    """Refresh the snapshot from the database (a failure keeps the last snapshot)."""
    try:
        set_current(from_row(await db.get(ClinicSettings, SETTINGS_ROW_ID)))
    except Exception as exc:
        logger.warning(f"Could not load the emergency settings, using the last known ones: {exc}")
    return _current


# ---------- What the rest of the code asks ----------

def spoken_number() -> str:
    """The emergency number callers are told to dial (never the doctor's number)."""
    return current().emergency_number or settings.emergency_number


def forward_number() -> str:
    """The number emergency calls are forwarded to: the one staff selected. Empty = none set."""
    s = current()
    if not s.saved:
        return settings.human_transfer_number
    return s.doctor_number if s.contact_choice == CONTACT_DOCTOR else spoken_number()


def is_open(now=None) -> bool:
    """Is the clinic open now (clinic time)? With no hours saved yet, the default hours apply."""
    hours = current().hours or tuple(default_hours())
    now = now or clinic_now()
    today = next((h for h in hours if h.get("day") == now.weekday()), None)
    if today is None or not today.get("open"):
        return False
    return str(today.get("start", "00:00")) <= now.strftime("%H:%M") < str(today.get("end", "23:59"))


def asks_emergency_question() -> bool:
    """Whether this call starts with "Are you experiencing a medical emergency?" and an emergency is forwarded."""
    return current().mode == MODE_ALWAYS or not is_open()
