"""Public (no login) endpoints for the "Book an appointment" chat on the login page.

Deliberately separate from /api/appointments (staff only). Nothing private is returned: only the doctors'
public schedule, and the chat reply. Auth is per-route in this app, so leaving get_current_user off makes
these routes public; the rate limits in web_chat_service stand in for it.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.agent import web_chat_service as chat
from app.services.scheduling.clinic_scheduling import get_active_doctors

router = APIRouter(prefix="/api/public", tags=["public"])


class PublicDoctor(BaseModel):
    id: int
    name: str
    specialty: str
    working_days: List[int]  # 0 = Monday
    start_time: str
    end_time: str


class ChatMessage(BaseModel):
    role: str
    text: str = Field(max_length=5000)  # trimmed to 1000 characters server-side


class ChatIn(BaseModel):
    messages: List[ChatMessage] = Field(max_length=200)


class BookingInfo(BaseModel):
    name: str
    doctor: str
    when: str


class ChatOut(BaseModel):
    reply: str
    booking: Optional[BookingInfo] = None


def client_ip(request: Request) -> str:
    """The visitor's address. Behind nginx the last X-Forwarded-For entry is the one nginx appended."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[-1].strip() or "unknown"
    return request.client.host if request.client else "unknown"


@router.get("/doctors", response_model=List[PublicDoctor])
async def public_doctors(db: AsyncSession = Depends(get_db)):
    """Active doctors' name, specialty and working days/hours: enough to grey out days in the date picker."""
    return [
        PublicDoctor(
            id=d.id, name=d.name, specialty=d.specialty, working_days=sorted(d.working_days or []),
            start_time=d.start_time, end_time=d.end_time,
        )
        for d in await get_active_doctors(db)
    ]


@router.post("/chat", response_model=ChatOut)
async def public_chat(data: ChatIn, request: Request, db: AsyncSession = Depends(get_db)):
    ip = client_ip(request)
    key = f"chat:{ip}"
    if chat.rate_limited(key, chat.CHAT_LIMIT):
        raise HTTPException(status_code=429, detail="Too many messages. Please wait a few minutes, or call the clinic.")
    chat.count_hit(key, chat.CHAT_LIMIT)
    result = await chat.chat_turn(db, [m.model_dump() for m in data.messages], ip)
    return ChatOut(**result)
