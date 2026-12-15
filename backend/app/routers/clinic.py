"""Clinic-specific configuration: clinic details, doctor profiles and working hours, and the knowledge base."""
import logging
import re
from datetime import datetime
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.config import get_settings
from app.database import get_db
from app.models.clinic_settings import CONTACT_CHOICES, CONTACT_DOCTOR, EMERGENCY_MODES, ClinicSettings
from app.models.doctor import Doctor
from app.models.knowledge import KNOWLEDGE_CATEGORIES, ClinicKnowledge
from app.models.user import User
from app.services.agent import emergency_settings
from app.services.agent.context_shared import LANGUAGE_NAMES, offered_languages
from app.services.phone import INVALID_MOBILE, indian_mobile
from app.services.scheduling.clinic_scheduling import clinic_now
from app.services.voice.telephony import twilio_configured

logger = logging.getLogger(__name__)
settings = get_settings()
router = APIRouter(prefix="/api/clinic", tags=["clinic"])

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def normalize_phone(raw: str, mobile_only: bool = True) -> str:
    """A number staff typed, as it is saved.

    mobile_only (patients, appointments, follow-ups): an Indian mobile number, written any common way
    (9876543210, +91 98765 43210, 09876543210), saved as +919876543210; anything else is refused.
    mobile_only=False (clinic settings, where a landline or a short number may be right): an Indian mobile
    number is still saved as +91XXXXXXXXXX; another number is kept as + and 8 to 15 digits.
    """
    mobile = indian_mobile(raw)
    if mobile:
        return mobile
    if mobile_only:
        raise HTTPException(status_code=400, detail=INVALID_MOBILE)
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0") and not (raw or "").strip().startswith("+"):
        digits = "91" + digits.lstrip("0")  # an Indian landline with its 0 (040 2345 6789 -> +914023456789)
    number = "+" + digits
    if not re.fullmatch(r"\+\d{8,15}", number):
        raise HTTPException(status_code=400, detail="Enter a valid phone number, e.g. +919876543210")
    return number


# ---------- Clinic info ----------

@router.get("/info")
async def clinic_info(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> Dict:
    await emergency_settings.load(db)
    return {
        "clinic_name": settings.clinic_name,
        "agent_name": settings.clinic_agent_name,
        "now": clinic_now().isoformat(),
        "phone": settings.clinic_phone,
        "address": settings.clinic_address,
        "hours": settings.clinic_hours,
        "fees": settings.clinic_fees,
        "emergency_number": emergency_settings.spoken_number(),
        "languages": [{"code": code, "name": LANGUAGE_NAMES[code]} for code in offered_languages()],
        "appointment_integration": settings.appointment_integration,
        # Callers asking for a person are transferred live (phone calls only)
        "human_transfer": bool(settings.human_transfer_number) and twilio_configured(),
    }


# ---------- Emergency handling ----------

class HoursDay(BaseModel):
    day: int = Field(ge=0, le=6)
    open: bool
    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _time(cls, value: str) -> str:
        if not HHMM.match(value):
            raise ValueError("Use HH:MM (24-hour)")
        return value


class EmergencySettingsIn(BaseModel):
    emergency_mode: str
    contact_choice: str
    doctor_number: str = Field("", max_length=30)
    emergency_number: str = Field("", max_length=30)
    hours: List[HoursDay]


def _emergency_settings_out(value: "emergency_settings.EmergencySettings") -> Dict:
    hours = {h["day"]: h for h in (value.hours or emergency_settings.default_hours())}
    return {
        "emergency_mode": value.mode,
        "contact_choice": value.contact_choice,
        "doctor_number": value.doctor_number,
        "emergency_number": value.emergency_number,
        # What the agent tells callers when no emergency number is saved above (EMERGENCY_NUMBER in .env)
        "default_emergency_number": settings.emergency_number,
        "hours": [hours.get(day) or emergency_settings.default_hours()[day] for day in range(7)],
        "is_open_now": emergency_settings.is_open(),
        "saved": value.saved,
    }


@router.get("/emergency-settings")
async def get_emergency_settings(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> Dict:
    return _emergency_settings_out(await emergency_settings.load(db))


@router.put("/emergency-settings")
async def save_emergency_settings(
    data: EmergencySettingsIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)
) -> Dict:
    if data.emergency_mode not in EMERGENCY_MODES:
        raise HTTPException(status_code=400, detail="Choose how emergencies are handled")
    if data.contact_choice not in CONTACT_CHOICES:
        raise HTTPException(status_code=400, detail="Choose the doctor number or the emergency number")
    if sorted(h.day for h in data.hours) != list(range(7)):
        raise HTTPException(status_code=400, detail="Give the opening hours for each day of the week")
    for h in data.hours:
        if h.open and h.start >= h.end:
            raise HTTPException(status_code=400, detail="Closing time must be after opening time")
    doctor_number = normalize_phone(data.doctor_number, mobile_only=False) if data.doctor_number.strip() else ""
    emergency_number = normalize_phone(data.emergency_number, mobile_only=False) if data.emergency_number.strip() else ""
    if data.contact_choice == CONTACT_DOCTOR and not doctor_number:
        raise HTTPException(status_code=400, detail="Enter the doctor's number, or choose the emergency number")

    row = await db.get(ClinicSettings, emergency_settings.SETTINGS_ROW_ID)
    if row is None:
        row = ClinicSettings(id=emergency_settings.SETTINGS_ROW_ID)
        db.add(row)
    row.emergency_mode = data.emergency_mode
    row.contact_choice = data.contact_choice
    row.doctor_number = doctor_number
    row.emergency_number = emergency_number
    row.hours = [h.model_dump() for h in sorted(data.hours, key=lambda h: h.day)]
    await db.commit()
    return _emergency_settings_out(await emergency_settings.load(db))


# ---------- Doctors ----------

class DoctorResponse(BaseModel):
    id: int
    name: str
    specialty: str
    qualification: Optional[str]
    treats: str
    working_days: List[int]
    start_time: str
    end_time: str
    consultation_fee: Optional[str]
    languages: Optional[str]
    is_active: bool

    class Config:
        from_attributes = True


class DoctorIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    specialty: str = Field(min_length=2, max_length=80)
    qualification: Optional[str] = Field(None, max_length=120)
    treats: str = Field("", max_length=1000)
    working_days: List[int] = Field(default_factory=list)
    start_time: str
    end_time: str
    consultation_fee: Optional[str] = Field(None, max_length=60)
    languages: Optional[str] = Field(None, max_length=120)
    is_active: bool = True

    @field_validator("working_days")
    @classmethod
    def _days(cls, value: List[int]) -> List[int]:
        if any(day < 0 or day > 6 for day in value):
            raise ValueError("Days are 0 (Monday) to 6 (Sunday)")
        return sorted(set(value))

    @field_validator("start_time", "end_time")
    @classmethod
    def _time(cls, value: str) -> str:
        if not HHMM.match(value):
            raise ValueError("Use HH:MM (24-hour)")
        return value


def _check_hours(data: DoctorIn) -> None:
    if data.start_time >= data.end_time:
        raise HTTPException(status_code=400, detail="End time must be after start time")


@router.get("/doctors", response_model=List[DoctorResponse])
async def list_doctors(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(select(Doctor).order_by(Doctor.is_active.desc(), Doctor.id))
    return result.scalars().all()


@router.post("/doctors", response_model=DoctorResponse, status_code=201)
async def create_doctor(data: DoctorIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    _check_hours(data)
    doctor = Doctor(**data.model_dump())
    db.add(doctor)
    await db.commit()
    await db.refresh(doctor)
    return doctor


@router.put("/doctors/{doctor_id}", response_model=DoctorResponse)
async def update_doctor(
    doctor_id: int, data: DoctorIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)
):
    _check_hours(data)
    doctor = await db.get(Doctor, doctor_id)
    if not doctor:
        raise HTTPException(status_code=404, detail="Doctor not found")
    for key, value in data.model_dump().items():
        setattr(doctor, key, value)
    await db.commit()
    await db.refresh(doctor)
    return doctor


# ---------- Knowledge base ----------

class KnowledgeResponse(BaseModel):
    id: int
    category: str
    title: str
    content: str
    sort_order: int
    is_active: bool
    updated_at: datetime

    class Config:
        from_attributes = True


class KnowledgeIn(BaseModel):
    category: str = Field("faq", pattern="^(" + "|".join(KNOWLEDGE_CATEGORIES) + ")$")
    title: str = Field(min_length=2, max_length=200)
    content: str = Field(min_length=2, max_length=2000)
    sort_order: int = 0
    is_active: bool = True


@router.get("/knowledge", response_model=List[KnowledgeResponse])
async def list_knowledge(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    result = await db.execute(
        select(ClinicKnowledge).order_by(ClinicKnowledge.category, ClinicKnowledge.sort_order, ClinicKnowledge.id)
    )
    return result.scalars().all()


@router.post("/knowledge", response_model=KnowledgeResponse, status_code=201)
async def create_knowledge(data: KnowledgeIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    item = ClinicKnowledge(**data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/knowledge/{item_id}", response_model=KnowledgeResponse)
async def update_knowledge(
    item_id: int, data: KnowledgeIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)
):
    item = await db.get(ClinicKnowledge, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Entry not found")
    for key, value in data.model_dump().items():
        setattr(item, key, value)
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/knowledge/{item_id}", status_code=204)
async def delete_knowledge(item_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    item = await db.get(ClinicKnowledge, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Entry not found")
    await db.delete(item)
    await db.commit()
