import logging

from sqlalchemy import String, event, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session

from app.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
logger = logging.getLogger(__name__)


@event.listens_for(Session, "before_flush")
def _fit_text_to_columns(session, flush_context, instances) -> None:
    """Shorten any text longer than its column (e.g. a long AI-written "preferred slot") instead of failing.

    Without this one over-long value made PostgreSQL reject the whole save at the end of a call, and the
    call stayed "live" with no summary or recording link.
    """
    for obj in list(session.new) + list(session.dirty):
        try:
            mapper = inspect(obj).mapper
        except Exception:
            continue
        for attr in mapper.column_attrs:
            column = attr.columns[0]
            length = getattr(column.type, "length", None)
            if not isinstance(column.type, String) or not length:
                continue
            value = getattr(obj, attr.key, None)
            if isinstance(value, str) and len(value) > length:
                setattr(obj, attr.key, value[: length - 1] + "…")
                logger.warning(f"{mapper.class_.__name__}.{attr.key} was {len(value)} characters; shortened to {length}")


def _connect_args() -> dict:
    """PostgreSQL: work only inside DATABASE_SCHEMA (search_path), so all tables live in that schema."""
    schema = settings.database_schema.strip().strip('"')
    if not schema or not settings.database_url.startswith("postgresql"):
        return {}
    # Quoted, so names like "six-sigma" (with a dash) work
    return {"server_settings": {"search_path": f'"{schema}"'}}


engine = create_async_engine(
    settings.database_url,
    echo=False,
    future=True,
    pool_pre_ping=True,
    connect_args=_connect_args(),
)

AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


# Nullable columns added after a table was first created: create_all never alters an existing
# table, so these are added here when missing (keeps an existing test database working).
_NEW_COLUMNS = {
    "call_logs": {
        "recording_sid": "VARCHAR(40)",
        # SS-1123 (1000 + id); filled for old rows and made unique by _call_refs
        "call_ref": "VARCHAR(20)",
    },
    "appointments": {
        "chat_transcript": "TEXT",
        "change_note": "VARCHAR(300)",
        "patient_gender": "VARCHAR(10)",
        "patient_relation": "VARCHAR(30)",
        "gender_source": "VARCHAR(20)",
        "last_action": "VARCHAR(20)",
        "last_action_reason": "VARCHAR(500)",
        # TIMESTAMP works on both PostgreSQL and SQLite (PostgreSQL has no DATETIME type)
        "last_action_at": "TIMESTAMP",
    },
    "patients": {
        "gender": "VARCHAR(10)",
        "age": "INTEGER",
        # MRN-1003; filled for old rows (old PT- codes renamed) and made unique by _patient_codes
        "patient_code": "VARCHAR(20)",
    },
    "follow_ups": {
        "priority": "VARCHAR(10) DEFAULT 'normal'",
        "transfer_status": "VARCHAR(20)",
    },
}


def _add_new_columns(sync_conn) -> None:
    inspector = inspect(sync_conn)
    tables = inspector.get_table_names()
    for table, columns in _NEW_COLUMNS.items():
        if table not in tables:
            continue
        existing = {c["name"] for c in inspector.get_columns(table)}
        for name, ddl in columns.items():
            if name not in existing:
                sync_conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _patient_codes(sync_conn) -> None:
    """Rename old patient IDs (PT-1003 -> MRN-1003), give every patient without one its MRN (MRN-<1000 + id>,
    as models/patient.py makes for new rows), then make the column unique. Safe on every start; on a new
    database create_all already made the same unique index, so that step does nothing."""
    from app.models.patient import OLD_PATIENT_CODE_PREFIX, PATIENT_CODE_OFFSET, PATIENT_CODE_PREFIX

    # Constants inlined (not bound): asyncpg cannot type an untyped parameter in "||".
    # Same number, new prefix, so the renamed codes stay unique.
    old_len = len(OLD_PATIENT_CODE_PREFIX)
    sync_conn.execute(text(
        f"UPDATE patients SET patient_code = '{PATIENT_CODE_PREFIX}' || SUBSTR(patient_code, {old_len + 1}) "
        f"WHERE patient_code LIKE '{OLD_PATIENT_CODE_PREFIX}%'"
    ))
    sync_conn.execute(text(
        f"UPDATE patients SET patient_code = '{PATIENT_CODE_PREFIX}' || CAST(id + {int(PATIENT_CODE_OFFSET)} AS VARCHAR(12)) "
        "WHERE patient_code IS NULL"
    ))
    sync_conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_patients_patient_code ON patients (patient_code)"))


def _call_refs(sync_conn) -> None:
    """Give every call without one its call ID (SS-<1000 + id>, as models/call_log.py makes for new rows),
    then make the column unique. Safe on every start; on a new database create_all already made the same
    unique index, so that step does nothing."""
    from app.models.call_log import CALL_REF_OFFSET, CALL_REF_PREFIX

    # Constants inlined (not bound): asyncpg cannot type an untyped parameter in "||"
    sync_conn.execute(text(
        f"UPDATE call_logs SET call_ref = '{CALL_REF_PREFIX}' || CAST(id + {int(CALL_REF_OFFSET)} AS VARCHAR(12)) "
        "WHERE call_ref IS NULL"
    ))
    sync_conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_call_logs_call_ref ON call_logs (call_ref)"))


def _patients_share_phones(sync_conn) -> None:
    """Let one phone number have several patients (family members), unique by number and name together.
    Older databases had phone_number unique: drop that and keep a plain index. Safe on every start."""
    inspector = inspect(sync_conn)
    quote = sync_conn.dialect.identifier_preparer.quote
    for index in inspector.get_indexes("patients"):
        # An index behind a unique constraint (PostgreSQL) goes with the constraint, below
        if index.get("unique") and index["column_names"] == ["phone_number"] and not index.get("duplicates_constraint"):
            sync_conn.execute(text(f"DROP INDEX {quote(index['name'])}"))
            logger.info(f"patients: dropped unique index {index['name']} (one number can now have several patients)")
    for constraint in inspector.get_unique_constraints("patients"):
        if constraint["column_names"] == ["phone_number"]:
            if sync_conn.dialect.name == "sqlite":
                # Part of the table definition; SQLite cannot drop it without rebuilding the table
                logger.warning("patients.phone_number is still UNIQUE (SQLite table constraint): family members "
                               "on one number need a fresh database")
                continue
            sync_conn.execute(text(f"ALTER TABLE patients DROP CONSTRAINT {quote(constraint['name'])}"))
            logger.info(f"patients: dropped unique constraint {constraint['name']}")
    sync_conn.execute(text("CREATE INDEX IF NOT EXISTS ix_patients_phone_number ON patients (phone_number)"))
    sync_conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_patients_phone_name ON patients (phone_number, name)"))


async def init_db():
    """Create any missing tables (and the few columns in _NEW_COLUMNS). There are no migrations
    beyond that: a different schema needs a new, empty database."""
    import app.models  # noqa: F401  (registers every model on Base.metadata)

    async with engine.begin() as conn:
        schema = settings.database_schema.strip().strip('"')
        if schema and settings.database_url.startswith("postgresql"):
            found = (await conn.execute(
                text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :s"), {"s": schema}
            )).scalar()
            if not found:
                raise RuntimeError(f'Database schema "{schema}" does not exist. Create it first, or fix DATABASE_SCHEMA in .env.')
        await conn.run_sync(_add_new_columns)
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_patient_codes)
        await conn.run_sync(_call_refs)
        await conn.run_sync(_patients_share_phones)
    await _backfill_appointment_events()


async def _backfill_appointment_events() -> None:
    """Make appointment_events complete for appointments that predate it. Safe to run on every start:
    each step is added only when that step is not already in the table.

    From what the old rows still record: the booking call, later calls that moved or asked to cancel it
    (from its follow-ups), and the latest staff steps (confirmed / cancelled / rescheduled).
    Only the latest staff action was ever stored, so earlier ones cannot be recovered."""
    import re

    from sqlalchemy import select

    from app.models.appointment import (
        ACTOR_PATIENT, ACTOR_STAFF, EVENT_BOOKED, EVENT_CANCEL_REQUESTED, EVENT_CANCELLED, EVENT_CONFIRMED,
        EVENT_RESCHEDULED, SOURCE_AGENT, Appointment, AppointmentEvent,
    )
    from app.models.call_log import CallLog
    from app.models.callback_schedule import KIND_CANCEL_REQUEST, KIND_RESCHEDULED, FollowUp

    async with AsyncSessionLocal() as db:
        have = set()
        for e in (await db.execute(select(AppointmentEvent))).scalars().all():
            have.add((e.appointment_id, e.kind, e.actor, e.call_log_id))
        calls = {c.id: c for c in (await db.execute(select(CallLog))).scalars().all()}
        followups: dict = {}
        for f in (await db.execute(
            select(FollowUp).where(
                FollowUp.appointment_id.is_not(None), FollowUp.call_log_id.is_not(None),
                FollowUp.kind.in_((KIND_RESCHEDULED, KIND_CANCEL_REQUEST)),
            ).order_by(FollowUp.created_at, FollowUp.id)
        )).scalars().all():
            followups.setdefault(f.appointment_id, []).append(f)

        def add(a_id, kind, actor, when, **kw):
            key = (a_id, kind, actor, kw.get("call_log_id"))
            if key in have:
                return
            have.add(key)
            db.add(AppointmentEvent(appointment_id=a_id, kind=kind, actor=actor, created_at=when, **kw))

        for a in (await db.execute(select(Appointment))).scalars().all():
            # The booking call
            if a.call_log_id and a.source == SOURCE_AGENT:
                call = calls.get(a.call_log_id)
                moved = a.last_action == "rescheduled"
                add(a.id, EVENT_BOOKED, ACTOR_PATIENT, (call.started_at or call.created_at) if call else a.created_at,
                    call_log_id=a.call_log_id, reason=a.reason,
                    detail=None if moved or not a.preferred_time else a.preferred_time)
            # Later calls: the patient moved it or asked to cancel
            for f in followups.get(a.id, []):
                if f.call_log_id == a.call_log_id:
                    continue
                if f.kind == KIND_RESCHEDULED:
                    m = re.search(r"from (.+) to (.+)$", f.reason or "")
                    add(a.id, EVENT_RESCHEDULED, ACTOR_PATIENT, f.created_at, call_log_id=f.call_log_id,
                        detail=f"{m.group(1)} → {m.group(2)}" if m else f.preferred_time)
                else:
                    add(a.id, EVENT_CANCEL_REQUESTED, ACTOR_PATIENT, f.created_at, call_log_id=f.call_log_id,
                        detail=f.preferred_time)
            # The latest staff steps
            if a.confirmed_at:
                add(a.id, EVENT_CONFIRMED, ACTOR_STAFF, a.confirmed_at, user_id=a.confirmed_by_user_id)
            if a.last_action_at and a.last_action == "cancelled":
                add(a.id, EVENT_CANCELLED, ACTOR_STAFF, a.last_action_at, reason=a.last_action_reason)
            elif a.last_action_at and a.last_action == "rescheduled" and (a.change_note or "").startswith("Rescheduled by staff"):
                add(a.id, EVENT_RESCHEDULED, ACTOR_STAFF, a.last_action_at, reason=a.last_action_reason,
                    detail=a.change_note.replace("Rescheduled by staff: ", "", 1))
        await db.commit()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
