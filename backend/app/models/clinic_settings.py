"""Clinic settings staff can change in the console (one row, id = 1): how emergency calls are handled.

  emergency_mode   "always"       the agent asks the emergency question on every call, at any hour
                   "after_hours"  it asks (and forwards emergencies) only while the clinic is closed
  contact_choice   which of the two numbers below emergency calls are forwarded to ("doctor" | "emergency")
  doctor_number / emergency_number   E.164 numbers; an empty emergency number falls back to EMERGENCY_NUMBER in .env
  hours            clinic opening hours, one entry per weekday 0 (Mon) .. 6 (Sun): {"day", "open", "start", "end"}
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

MODE_ALWAYS = "always"
MODE_AFTER_HOURS = "after_hours"
EMERGENCY_MODES = (MODE_ALWAYS, MODE_AFTER_HOURS)

CONTACT_DOCTOR = "doctor"
CONTACT_EMERGENCY = "emergency"
CONTACT_CHOICES = (CONTACT_DOCTOR, CONTACT_EMERGENCY)


class ClinicSettings(Base):
    __tablename__ = "clinic_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    emergency_mode: Mapped[str] = mapped_column(String(20), default=MODE_ALWAYS)
    contact_choice: Mapped[str] = mapped_column(String(20), default=CONTACT_EMERGENCY)
    doctor_number: Mapped[str] = mapped_column(String(20), default="")
    emergency_number: Mapped[str] = mapped_column(String(20), default="")
    hours: Mapped[list] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
