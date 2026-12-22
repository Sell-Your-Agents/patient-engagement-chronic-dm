"""Dashboard numbers: calls, intents, languages, appointment requests and follow-ups."""
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import get_current_user
from app.config import get_settings
from app.database import get_db
from app.models.appointment import SOURCE_WEB_CHAT, STATUS_CONFIRMED, STATUS_PENDING, Appointment
from app.models.call_log import CallLog
from app.models.callback_schedule import FOLLOWUP_PENDING, KIND_CONFIRM_APPOINTMENT, PRIORITY_URGENT, FollowUp
from app.models.patient import Patient
from app.models.user import User

settings = get_settings()
router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _local(utc: datetime) -> datetime:
    return utc + timedelta(minutes=settings.clinic_utc_offset_minutes)


@router.get("/dashboard")
async def dashboard(
    days: int = Query(14, ge=1, le=90),
    date_from: Optional[date] = Query(None, description="First day of a custom range (clinic-local, inclusive)"),
    date_to: Optional[date] = Query(None, description="Last day of a custom range (clinic-local, inclusive)"),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
) -> Dict:
    """Everything the dashboard shows, in one request. "Today" and the trend use clinic-local dates.

    The period is either the last `days` days up to today, or `date_from`..`date_to` (both inclusive)."""
    now_utc = datetime.utcnow()
    today = _local(now_utc).date()
    if date_from or date_to:
        first = date_from or date_to
        last = date_to or date_from
        if last < first:
            raise HTTPException(status_code=400, detail="date_to must be on or after date_from")
        if (last - first).days >= 366:
            raise HTTPException(status_code=400, detail="The range can be at most 366 days")
    else:
        first, last = today - timedelta(days=days - 1), today
    days = (last - first).days + 1
    offset = timedelta(minutes=settings.clinic_utc_offset_minutes)
    since_utc = datetime.combine(first, datetime.min.time()) - offset
    until_utc = datetime.combine(last + timedelta(days=1), datetime.min.time()) - offset

    async def count(stmt) -> int:
        return (await db.execute(stmt)).scalar() or 0

    rows = (
        await db.execute(
            select(
                CallLog.created_at, CallLog.intent, CallLog.language, CallLog.booking_status, CallLog.status,
                CallLog.duration_seconds, CallLog.next_action,
            )
            .where(CallLog.created_at >= since_utc, CallLog.created_at < until_utc)
        )
    ).all()

    trend = {last - timedelta(days=offset): {"calls": 0, "requests": 0} for offset in range(days)}
    hourly = {h: {"calls": 0, "requests": 0} for h in range(24)}  # the last day only, used when days == 1
    intents: Counter = Counter()
    languages: Counter = Counter()
    durations = []
    hours: Counter = Counter()
    conversations = 0  # calls where the caller actually talked to Maya
    handled_alone = 0  # ...and nothing was left for staff to do
    transferred = 0
    for created_at, intent, language, booking_status, status, duration, next_action in rows:
        hours[_local(created_at).hour] += 1
        if status == "transferred":
            transferred += 1
        if intent and intent != "other" or status == "transferred":
            conversations += 1
            if status == "completed" and (next_action in (None, "", "None")) and booking_status in (None, "not_applicable", "confirmed"):
                handled_alone += 1
        day = _local(created_at).date()
        if day in trend:
            trend[day]["calls"] += 1
            if booking_status in ("pending", "confirmed"):
                trend[day]["requests"] += 1
        if day == last:
            hour = _local(created_at).hour
            hourly[hour]["calls"] += 1
            if booking_status in ("pending", "confirmed"):
                hourly[hour]["requests"] += 1
        if intent:
            intents[intent] += 1
        if language:
            languages[language] += 1
        if duration and status in ("completed", "transferred"):
            durations.append(duration)

    follow_ups_period = await count(select(func.count(FollowUp.id)).where(FollowUp.created_at >= since_utc, FollowUp.created_at < until_utc))
    busiest = hours.most_common(1)[0][0] if hours else None

    today_utc = datetime.combine(today, datetime.min.time()) - offset
    calls_today = await count(select(func.count(CallLog.id)).where(CallLog.created_at >= today_utc))
    total_calls = await count(select(func.count(CallLog.id)))
    live_calls = await count(select(func.count(CallLog.id)).where(CallLog.status == "in-progress"))
    # Appointment requests that came in during the period, by their current status
    pending_appointments = await count(
        select(func.count(Appointment.id)).where(Appointment.status == STATUS_PENDING, Appointment.created_at >= since_utc, Appointment.created_at < until_utc)
    )
    confirmed_upcoming = await count(
        select(func.count(Appointment.id)).where(Appointment.status == STATUS_CONFIRMED, Appointment.created_at >= since_utc, Appointment.created_at < until_utc)
    )
    # Online bookings (login-page chat) are counted apart: the request rate is per call, and these have no call
    online_bookings = await count(
        select(func.count(Appointment.id)).where(Appointment.source == SOURCE_WEB_CHAT, Appointment.created_at >= since_utc, Appointment.created_at < until_utc)
    )
    requests_period = (
        await count(select(func.count(Appointment.id)).where(Appointment.created_at >= since_utc, Appointment.created_at < until_utc))
        - online_bookings
    )
    # Open follow-ups raised during the period, counted like the Follow-ups page:
    # one row per call (all tasks from the same call count once)
    open_rows = (
        await db.execute(
            select(FollowUp.id, FollowUp.call_log_id, FollowUp.priority).where(
                FollowUp.status == FOLLOWUP_PENDING, FollowUp.created_at >= since_utc, FollowUp.created_at < until_utc
            )
        )
    ).all()
    row_key = lambda fid, call_id: f"call-{call_id}" if call_id is not None else f"fu-{fid}"  # noqa: E731
    pending_follow_ups = len({row_key(f, c) for f, c, _ in open_rows})
    urgent_follow_ups = len({row_key(f, c) for f, c, p in open_rows if p == PRIORITY_URGENT})
    by_kind_rows = (
        await db.execute(
            select(FollowUp.kind, func.count(FollowUp.id))
            .where(FollowUp.status == FOLLOWUP_PENDING, FollowUp.kind != KIND_CONFIRM_APPOINTMENT)
            .group_by(FollowUp.kind)
        )
    ).all()
    patients = await count(select(func.count(Patient.id)))
    calls_period = len(rows)

    return {
        "days": days,
        "date_from": first.isoformat(),
        "date_to": last.isoformat(),
        "calls_today": calls_today,
        "calls_period": calls_period,
        "total_calls": total_calls,
        "live_calls": live_calls,
        "avg_call_seconds": round(sum(durations) / len(durations)) if durations else None,
        "appointment_requests_period": requests_period,
        "online_bookings_period": online_bookings,
        "request_rate": round(requests_period / calls_period * 100, 1) if calls_period else 0,
        "pending_appointments": pending_appointments,
        "confirmed_upcoming": confirmed_upcoming,
        "pending_follow_ups": pending_follow_ups,
        "urgent_follow_ups": urgent_follow_ups,
        # Waiting follow-ups by kind (appointment confirmations are counted in pending_appointments)
        "follow_ups_by_kind": {kind: n for kind, n in by_kind_rows},
        "patients": patients,
        # About the AI agent, last `days` days
        "agent": {
            "conversations": conversations,
            "handled_alone": handled_alone,
            "handled_alone_rate": round(handled_alone / conversations * 100) if conversations else 0,
            "transferred": transferred,
            "follow_ups_created": follow_ups_period,
            "busiest_hour": busiest,
        },
        "intents": dict(intents),
        "languages": dict(languages),
        "trend": [
            {"date": day.isoformat(), "calls": trend[day]["calls"], "requests": trend[day]["requests"]}
            for day in sorted(trend)
        ],
        # Calls on the last day of the period by clinic-local hour (0-23)
        "hourly": [{"hour": h, "calls": v["calls"], "requests": v["requests"]} for h, v in hourly.items()],
    }
