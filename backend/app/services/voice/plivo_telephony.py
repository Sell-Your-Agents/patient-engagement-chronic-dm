"""Plivo actions on a live call: record it, transfer it to the front desk, play the busy message, hang up.

The same behaviour as the Twilio version (services/voice/telephony.py), using Plivo's REST API and XML:

Recording: Plivo "Record a call" API on the caller's CallUUID. When the file is ready Plivo posts its
link to /plivo/clinic/recording, which saves it on the call record.

Transfer (a caller asked to talk to a person):
  1. Maya says "Please hold, I'm connecting you to our clinic team."
  2. Plivo rings the front desk (HUMAN_TRANSFER_NUMBER) from the clinic's Plivo number, and the caller
     is moved (Transfer API) into a conference room where they hear hold music (HOLD_MUSIC_URL).
  3a. Staff pick up: /plivo/clinic/staff-answer marks the follow-up done, staff hear who is calling,
      then join the room and talk to the caller.
  3b. Nobody picks up: /plivo/clinic/transfer-status (the front-desk leg's hangup URL) moves the
      caller to /plivo/clinic/busy: "Sorry, all our staff are busy..." in Maya's voice, then hang-up.
      The follow-up stays open for a callback.
"""
import asyncio
import logging
import re
from typing import Mapping, Optional, Set
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

# Plivo CallUUIDs being transferred right now: the agent's websocket closes during a transfer, and the
# safety-net hang-up must never cut off a caller who is being put on hold
_transferring: Set[str] = set()


def configured() -> bool:
    return bool(settings.plivo_auth_id and settings.plivo_auth_token)


def can_transfer(to: Optional[str] = None) -> bool:
    """to: the number to ring (default: the front desk, HUMAN_TRANSFER_NUMBER)."""
    return configured() and bool((to or settings.human_transfer_number) and settings.plivo_phone_number)


def _client():
    import plivo

    return plivo.RestClient(settings.plivo_auth_id, settings.plivo_auth_token)


def _number(value: str) -> str:
    """Plivo wants numbers as digits with the country code and no '+', e.g. 918065955655."""
    return re.sub(r"\D", "", value or "")


def url(path: str, **params) -> str:
    """Public URL of one of our /plivo/clinic endpoints (Plivo must be able to reach it)."""
    full = f"{settings.api_base_url.rstrip('/')}/plivo/clinic{path}"
    return f"{full}?{urlencode(params)}" if params else full


def xml(*elements: str) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?><Response>' + "".join(elements) + "</Response>"


def room(call_uuid: str) -> str:
    return f"clinic-transfer-{call_uuid}"


# ---------- Webhook signature ----------

def valid_signature(public_url: str, params: Mapping[str, str], headers: Mapping[str, str], method: str = "POST") -> bool:
    """True if Plivo signed this request (X-Plivo-Signature-V3) for the URL it called."""
    if not settings.plivo_validate_signature:
        return True
    signature = headers.get("X-Plivo-Signature-V3", "")
    nonce = headers.get("X-Plivo-Signature-V3-Nonce", "")
    if not (signature and nonce and settings.plivo_auth_token):
        return False
    from plivo.utils.signature_v3 import validate_v3_signature

    try:
        return validate_v3_signature(
            method.upper(), public_url, nonce, settings.plivo_auth_token, signature,
            {k: str(v) for k, v in params.items()},
        )
    except Exception as exc:
        logger.warning(f"Plivo signature check failed: {exc}")
        return False


# ---------- Recording ----------

async def start_call_recording(call_uuid: str, call_id: int) -> bool:
    """Ask Plivo to record the whole call (caller and agent, and staff after a transfer). False if it could not start."""
    if not configured():
        return False
    try:
        await asyncio.to_thread(
            _client().calls.record,
            call_uuid,
            # Plivo's default limit is 60 s; allow the longest call plus time with the front desk
            time_limit=max(1, settings.max_call_minutes) * 60 + 1800,
            file_format="mp3",
            callback_url=url("/recording", call_id=call_id),
            callback_method="POST",
        )
        logger.info(f"[{call_uuid}] Plivo recording started")
        return True
    except Exception as exc:
        logger.warning(f"[{call_uuid}] Could not start the Plivo recording: {exc}")
        return False


def is_recording_url(value: Optional[str]) -> bool:
    return bool(value) and ".plivo.com/" in value


async def fetch_recording(recording_url: str) -> bytes:
    """Download a Plivo recording (MP3). The account login works whether or not media links are secured."""
    import httpx

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http:
        response = await http.get(recording_url, auth=(settings.plivo_auth_id, settings.plivo_auth_token))
        response.raise_for_status()
        return response.content


# ---------- Transfer to the front desk ----------

async def transfer_call(
    call_uuid: str, follow_up_id: int, language: str, to: Optional[str] = None, ring_seconds: Optional[int] = None
) -> bool:
    """Ring the front desk (or `to`) and put the caller on hold music. False if the transfer could not start."""
    to = to or settings.human_transfer_number
    ring_seconds = ring_seconds or settings.human_transfer_ring_seconds
    if not can_transfer(to):
        return False
    client = _client()
    try:
        await asyncio.to_thread(
            client.calls.create,
            _number(settings.plivo_phone_number),
            _number(to),
            url("/staff-answer", caller=call_uuid, fu=follow_up_id),
            answer_method="POST",
            hangup_url=url("/transfer-status", caller=call_uuid, fu=follow_up_id, lang=language),
            hangup_method="POST",
            ring_timeout=ring_seconds,
        )
    except Exception as exc:
        logger.error(f"[{call_uuid}] Could not ring the front desk: {exc}")
        return False

    _transferring.add(call_uuid)
    try:
        await asyncio.to_thread(
            client.calls.update, call_uuid, legs="aleg", aleg_url=url("/caller-hold", caller=call_uuid), aleg_method="POST"
        )
    except Exception as exc:
        _transferring.discard(call_uuid)
        logger.error(f"[{call_uuid}] Could not put the caller on hold: {exc}")
        return False
    logger.info(f"[{call_uuid}] On hold; ringing {to} for {ring_seconds}s")
    return True


def staff_xml(whisper: str, call_uuid: str) -> str:
    """What the front desk hears when they pick up, then they join the caller's room."""
    return xml(
        f'<Speak voice="Polly.Aditi" language="en-IN">{escape(whisper)}</Speak>',
        '<Conference startConferenceOnEnter="true" endConferenceOnExit="true">' + escape(room(call_uuid)) + "</Conference>",
    )


def caller_hold_xml(call_uuid: str) -> str:
    """The caller waits in the room with hold music until staff join (or the busy message replaces it)."""
    return xml(
        '<Conference startConferenceOnEnter="false" endConferenceOnExit="true" '
        f'waitSound={quoteattr(url("/hold"))}>' + escape(room(call_uuid)) + "</Conference>"
    )


def hold_xml() -> str:
    return xml(f'<Play loop="3">{escape(settings.hold_music_url)}</Play>')


def _busy_params(language: str, emergency: bool) -> dict:
    return {"lang": language, **({"em": 1} if emergency else {})}


def busy_xml(language: str, emergency: bool = False) -> str:
    return xml(f'<Play>{escape(url("/busy-audio", **_busy_params(language, emergency)))}</Play>', "<Hangup/>")


async def play_busy_message(call_uuid: str, language: str, emergency: bool = False) -> None:
    """Nobody picked up: move the caller from the hold room to the busy message (which then hangs up).
    For an emergency the message tells the caller to call the emergency number."""
    try:
        await asyncio.to_thread(
            _client().calls.update, call_uuid, legs="aleg",
            aleg_url=url("/busy", **_busy_params(language, emergency)), aleg_method="POST",
        )
        logger.info(f"[{call_uuid}] Front desk did not answer; busy message played")
    except Exception as exc:
        # Usually the caller already hung up while waiting
        logger.info(f"[{call_uuid}] Could not play the busy message (caller may have hung up): {exc}")
    finally:
        _transferring.discard(call_uuid)


def transfer_finished(call_uuid: str) -> None:
    _transferring.discard(call_uuid)


# ---------- Hang-up ----------

async def hangup_call(call_uuid: str) -> None:
    """End the phone call after the agent's goodbye (never while the caller is being transferred)."""
    if not configured() or call_uuid in _transferring:
        return
    try:
        await asyncio.to_thread(_client().calls.delete, call_uuid)
        logger.info(f"[{call_uuid}] Plivo call hung up")
    except Exception as exc:
        # Normal when the caller hung up first
        logger.debug(f"[{call_uuid}] Plivo hang-up skipped: {exc}")
