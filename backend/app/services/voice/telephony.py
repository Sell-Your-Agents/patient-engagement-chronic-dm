"""Actions on a live phone call: start recording, transfer to the clinic front desk, hang up.

The public functions here work for both phone providers; each call is routed by its id:
  - Plivo CallUUID (a UUID, e.g. 4f2c...-...)  -> services/voice/plivo_telephony.py
  - Twilio CallSid (CA + 32 hex characters)    -> the Twilio code in this file
  - SIM...                                      -> browser test call: no provider, nothing to do
The twilio package is imported only when a Twilio call needs it, so a Plivo-only setup runs without it.

Twilio flow below (Plivo's is the same, see plivo_telephony.py):

Transfer, step by step (a caller asked to talk to a person):
  1. Maya says "Please hold, I'm connecting you to our clinic team."
  2. The caller is moved into a small Twilio conference room where they hear soft hold music
     (HOLD_MUSIC_URL), and Twilio rings the front desk (HUMAN_TRANSFER_NUMBER) for
     HUMAN_TRANSFER_RING_SECONDS.
  3a. Staff pick up: they hear who is calling, then join the room and talk to the caller.
      The follow-up is marked done ("talked to staff").
  3b. Nobody picks up (or busy / failed): the caller hears "Sorry, all our staff are busy..." in
      their language, in Maya's voice, and the call ends. The follow-up stays open for a callback.
Steps 3a/3b are driven by Twilio's status callback: routers/clinic_twilio.py::transfer_status.
"""
import asyncio
import audioop
import io
import logging
import re
import wave
from typing import Dict, Optional
from urllib.parse import urlencode

from app.config import get_settings
from app.services.agent import emergency_settings
from app.services.voice import plivo_telephony

logger = logging.getLogger(__name__)
settings = get_settings()

# Browser test calls (routers/sim_call.py) have no Twilio call behind them
SIM_SID_PREFIX = "SIM"

# Said to the caller when nobody at the front desk picks up (in Maya's voice, the caller's language)
BUSY_MESSAGES = {
    "en": "Sorry, all our staff are busy right now. We have passed on your details, and our clinic team will contact you soon. Thank you for calling.",
    "hi": "माफ़ कीजिए, अभी हमारे सभी स्टाफ़ व्यस्त हैं। हमने आपकी जानकारी आगे भेज दी है, हमारी क्लिनिक टीम जल्द ही आपको कॉल करेगी। कॉल करने के लिए धन्यवाद।",
    "te": "సారీ, ఇప్పుడు మా స్టాఫ్ అందరూ బిజీగా ఉన్నారు. మీ వివరాలు పంపించాము, మా క్లినిక్ టీమ్ త్వరలో మీకు కాల్ చేస్తారు. కాల్ చేసినందుకు థాంక్యూ.",
}
# Emergency transfer that nobody picked up: send the caller to the emergency number ({number}, spaced out)
EMERGENCY_BUSY_MESSAGES = {
    "en": "Sorry, our clinic team could not pick up right now. If this is a medical emergency, please hang up and "
          "call {number} immediately. Again, {number}. Our clinic team has your details and will call you back as soon as possible.",
    "hi": "माफ़ कीजिए, अभी हमारी क्लिनिक टीम फ़ोन नहीं उठा पाई। अगर यह मेडिकल इमरजेंसी है, तो कृपया फ़ोन रखकर तुरंत "
          "{number} पर कॉल करें। फिर से, {number}। हमारी क्लिनिक टीम के पास आपकी जानकारी है, वे जल्द से जल्द आपको कॉल करेंगे।",
    "te": "సారీ, ఇప్పుడు మా క్లినిక్ టీమ్ ఫోన్ ఎత్తలేకపోయారు. ఇది మెడికల్ ఎమర్జెన్సీ అయితే, దయచేసి ఫోన్ పెట్టేసి వెంటనే "
          "{number} కి కాల్ చేయండి. మళ్ళీ, {number}. మా క్లినిక్ టీమ్ దగ్గర మీ వివరాలు ఉన్నాయి, వీలైనంత త్వరగా మీకు కాల్ చేస్తారు.",
}
LANGUAGE_DIGITS = {"te": "1", "hi": "2", "en": "3"}
_busy_audio_cache: Dict[str, bytes] = {}


def spaced_digits(number: str) -> str:
    """'9674675335' -> '9 6 7 4 6 7 5 3 3 5', so the voice reads a phone number digit by digit."""
    return " ".join(re.sub(r"\D", "", number or ""))


def busy_message(language: str, emergency: bool = False) -> str:
    language = language if language in BUSY_MESSAGES else "en"
    if emergency:
        return EMERGENCY_BUSY_MESSAGES[language].format(number=spaced_digits(emergency_settings.spoken_number()))
    return BUSY_MESSAGES[language]


_TWILIO_SID = re.compile(r"CA[0-9a-fA-F]{32}")


def provider_of(call_sid: Optional[str]) -> Optional[str]:
    """'twilio', 'plivo', or None for a browser test call."""
    if not call_sid or call_sid.startswith(SIM_SID_PREFIX):
        return None
    return "twilio" if _TWILIO_SID.fullmatch(call_sid) else "plivo"


def twilio_configured() -> bool:
    return bool(settings.twilio_account_sid and settings.twilio_auth_token)


def is_twilio_call(call_sid: Optional[str]) -> bool:
    return provider_of(call_sid) == "twilio" and twilio_configured()


def is_plivo_call(call_sid: Optional[str]) -> bool:
    return provider_of(call_sid) == "plivo" and plivo_telephony.configured()


def is_phone_call(call_sid: Optional[str]) -> bool:
    """A real phone call the provider can record / transfer (not a browser test call)."""
    return is_twilio_call(call_sid) or is_plivo_call(call_sid)


def can_transfer(call_sid: Optional[str], to: Optional[str] = None) -> bool:
    """A live transfer needs a number to ring (default: the front desk), a clinic number to call from,
    and a real phone call."""
    if is_plivo_call(call_sid):
        return plivo_telephony.can_transfer(to)
    return bool((to or settings.human_transfer_number) and settings.twilio_phone_number) and is_twilio_call(call_sid)


def _client():
    from twilio.rest import Client

    return Client(settings.twilio_account_sid, settings.twilio_auth_token)


def _url(path: str, **params) -> str:
    url = f"{settings.api_base_url.rstrip('/')}{path}"
    return f"{url}?{urlencode(params)}" if params else url


async def start_call_recording(call_sid: Optional[str], call_id: int) -> bool:
    """Ask Twilio to record a call that is already connected. False if it could not start.

    Twilio records the whole phone call, so a transfer is recorded too (caller and staff talking).
    When the recording is ready, Twilio posts its link to /twilio/clinic/recording, which saves it
    on the call record. Plivo calls: see plivo_telephony.start_call_recording.
    """
    if is_plivo_call(call_sid):
        return await plivo_telephony.start_call_recording(call_sid, call_id)
    if not is_twilio_call(call_sid):
        return False
    try:
        await asyncio.to_thread(
            _client().calls(call_sid).recordings.create,
            recording_status_callback=_url("/twilio/clinic/recording", call_id=call_id),
            recording_status_callback_method="POST",
            recording_status_callback_event=["completed"],
        )
        logger.info(f"[{call_sid}] Twilio recording started")
        return True
    except Exception as exc:
        logger.warning(f"[{call_sid}] Could not start the Twilio recording: {exc}")
        return False


def is_twilio_recording_url(url: Optional[str]) -> bool:
    return bool(url) and url.startswith("https://api.twilio.com/")


def is_provider_recording_url(url: Optional[str]) -> bool:
    """A recording kept by Twilio or Plivo (fetched with the account login), not a file on our server."""
    return is_twilio_recording_url(url) or plivo_telephony.is_recording_url(url)


async def fetch_provider_recording(url: str) -> bytes:
    if plivo_telephony.is_recording_url(url):
        return await plivo_telephony.fetch_recording(url)
    return await fetch_twilio_recording(url)


async def hangup_call(call_sid: Optional[str]) -> None:
    """Make sure a Plivo call ends when the agent's stream ends (Twilio ends it by itself)."""
    if is_plivo_call(call_sid):
        await plivo_telephony.hangup_call(call_sid)


async def fetch_twilio_recording(url: str) -> bytes:
    """Download a recording from Twilio as MP3 (Twilio recording links need the account login)."""
    import httpx

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http:
        response = await http.get(f"{url}.mp3", auth=(settings.twilio_account_sid, settings.twilio_auth_token))
        response.raise_for_status()
        return response.content


def _room(call_sid: str) -> str:
    return f"clinic-transfer-{call_sid}"


STAFF_LANGUAGE_NAMES = {"en": "English", "hi": "Hindi", "te": "Telugu"}
# The reason saved when the caller gave none: nothing worth reading out to staff
DEFAULT_HUMAN_REASON = "wants to talk to clinic staff"
DEFAULT_EMERGENCY_REASON = "caller described a possible emergency"


def staff_whisper(
    caller_name: Optional[str], reason: Optional[str], emergency: bool = False, language: Optional[str] = None
) -> str:
    """What the front desk hears when they pick up, before they join the caller. Short, in English, and it says the
    caller's language at the start and again at the end, so staff answer in the language the caller used with the agent.
    The front desk is the clinic, so it names the agent (CLINIC_AGENT_NAME) that forwarded the patient, not the clinic:
      "Emergency patient call, forwarded by Maya. The caller speaks Telugu. Ravi reports chest pain since morning.
       Please help them right away, in Telugu. Connecting you now."
    """
    agent = (settings.clinic_agent_name or "the AI assistant").strip()
    who = caller_name or "They"
    lang = STAFF_LANGUAGE_NAMES.get((language or "").lower())
    speaks = f" The caller speaks {lang}." if lang else ""
    reason = (reason or "").strip().rstrip(".") or None
    if emergency:
        reason = re.sub(r"^emergency:\s*", "", reason or "", flags=re.I) or None
        if reason and reason.lower() == DEFAULT_EMERGENCY_REASON:
            reason = None
        has = "have" if who == "They" else "has"
        what = f" {who} reports {reason}." if reason else f" {who} {has} an emergency."
        help_line = f" Please help them right away, in {lang}." if lang else " Please help them right away."
        return f"Emergency patient call, forwarded by {agent}.{speaks}{what}{help_line} Connecting you now."
    if reason and reason.lower() == DEFAULT_HUMAN_REASON:
        reason = None
    wants = "want" if who == "They" else "wants"
    what = f" {who} {wants} to talk to someone." + (f" Reason: {reason}." if reason else "")
    talk_line = f" Please speak to them in {lang}." if lang else ""
    return f"Patient call, forwarded by {agent}.{speaks}{what}{talk_line} Connecting you now."


async def transfer_call(
    call_sid: str, follow_up_id: int, language: str, caller_name: Optional[str], reason: Optional[str],
    emergency: bool = False,
) -> bool:
    """Put the caller on hold music and ring the front desk. False if the transfer could not start.

    emergency: the caller reported an emergency; it rings the number selected in Settings (a little
    longer than the front desk), staff hear that first, and if nobody picks up the caller is told to
    call the emergency number (the routes read it from the follow-up's kind).
    """
    to = emergency_settings.forward_number() if emergency else settings.human_transfer_number
    ring_seconds = settings.emergency_transfer_ring_seconds if emergency else settings.human_transfer_ring_seconds
    if not can_transfer(call_sid, to):
        return False
    language = language if language in BUSY_MESSAGES else "en"
    if is_plivo_call(call_sid):
        return await plivo_telephony.transfer_call(call_sid, follow_up_id, language, to, ring_seconds)
    from twilio.twiml.voice_response import Dial, VoiceResponse

    client = _client()

    # What staff hear when they pick up, before joining the caller
    staff = VoiceResponse()
    staff.say(staff_whisper(caller_name, reason, emergency), voice="Polly.Aditi", language="en-IN")
    staff_dial = Dial()
    staff_dial.conference(_room(call_sid), start_conference_on_enter=True, end_conference_on_exit=True, beep=False)
    staff.append(staff_dial)

    try:
        await asyncio.to_thread(
            client.calls.create,
            to=to,
            from_=settings.twilio_phone_number,
            twiml=str(staff),
            timeout=ring_seconds,
            status_callback=_url("/twilio/clinic/transfer-status", caller=call_sid, fu=follow_up_id, lang=language),
            status_callback_event=["answered", "completed"],
            status_callback_method="POST",
        )
    except Exception as exc:
        logger.error(f"[{call_sid}] Could not ring the front desk: {exc}")
        return False

    # The caller waits in the room with hold music until staff join (or the busy message replaces it)
    caller = VoiceResponse()
    caller_dial = Dial()
    caller_dial.conference(
        _room(call_sid),
        start_conference_on_enter=False,
        end_conference_on_exit=True,
        beep=False,
        wait_url=_url("/twilio/clinic/hold"),
        wait_method="POST",
    )
    caller.append(caller_dial)
    try:
        await asyncio.to_thread(client.calls(call_sid).update, twiml=str(caller))
    except Exception as exc:
        logger.error(f"[{call_sid}] Could not put the caller on hold: {exc}")
        return False
    logger.info(f"[{call_sid}] On hold; ringing {to} for {ring_seconds}s")
    return True


def hold_twiml() -> str:
    from twilio.twiml.voice_response import VoiceResponse

    response = VoiceResponse()
    response.play(settings.hold_music_url, loop=0)
    return str(response)


async def play_busy_message(call_sid: str, language: str, emergency: bool = False) -> None:
    """Nobody picked up: replace the hold music with the busy message, then hang up."""
    language = language if language in BUSY_MESSAGES else "en"
    from twilio.twiml.voice_response import VoiceResponse

    response = VoiceResponse()
    params = {"lang": language, **({"em": 1} if emergency else {})}
    response.play(_url("/twilio/clinic/busy-audio", **params))
    response.hangup()
    try:
        await asyncio.to_thread(_client().calls(call_sid).update, twiml=str(response))
        logger.info(f"[{call_sid}] Front desk did not answer; busy message played")
    except Exception as exc:
        # Usually the caller already hung up while waiting
        logger.info(f"[{call_sid}] Could not play the busy message (caller may have hung up): {exc}")


async def busy_message_wav(language: str, emergency: bool = False) -> bytes:
    """The busy message as a WAV file in Maya's voice (Sarvam), cached per language (and emergency or not)."""
    language = language if language in BUSY_MESSAGES else "en"
    key = f"{language}:{'em' + emergency_settings.spoken_number() if emergency else 'busy'}"
    if key not in _busy_audio_cache:
        from app.services.voice.sarvam_tts_service import text_to_mulaw

        mulaw = await text_to_mulaw(busy_message(language, emergency), LANGUAGE_DIGITS[language])
        pcm = audioop.ulaw2lin(mulaw, 2)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(pcm)
        _busy_audio_cache[key] = buffer.getvalue()
    return _busy_audio_cache[key]
