"""The phone agent: one live-call session and one websocket handler for every call.

The context (see call_context.py) decides what the agent knows and which control tokens it may
use. The session strips every [[TOKEN]] from the audio and acts on the allowed ones:

  [[SET_LANGUAGE:en|hi|te]]                                    switch speech recognition and voice
  [[APPOINTMENT_REQUEST name=..; relation=..; gender=..; phone=..; doctor_id=..; doctor=..; preferred=..; visit=..; reason=..]]
                                                               record a pending appointment request (the
                                                               patient's gender is worked out from relation,
                                                               gender, name and the caller's voice)
  [[APPOINTMENT_RESCHEDULE id=..; visit=..; preferred=..]]     move an appointment of the caller's number
  [[APPOINTMENT_CANCEL id=..; reason=..]]                      ask staff to cancel an appointment of the
                                                               caller's number
  [[CALLBACK_REQUEST name=..; phone=..; doctor=..; preferred=..; reason=..]]
                                                               add a staff follow-up (callback) task
  [[UNANSWERED_QUESTION question=..; name=..; phone=..]]       follow-up: staff answer the question
  [[HUMAN_ASSISTANCE reason=..]]                               follow-up "wants to talk to staff", and a
                                                               live transfer (hold music) when set up
  [[ESCALATE:emergency|distress]]                              urgent follow-up
  [[END_CALL]]                                                 handled by CallSession
"""
import asyncio
import json
import logging
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.appointment import ACTIVE_STATUSES, Appointment
from app.models.doctor import Doctor
from app.models.call_log import CallLog
from app.models.callback_schedule import (
    KIND_CALLBACK,
    KIND_DISTRESS,
    KIND_EMERGENCY,
    KIND_HUMAN,
    KIND_UNANSWERED,
    TRANSFER_RINGING,
    FollowUp,
)
from app.services.agent.call_cleanup import close_call_now
from app.services.agent.call_context import (
    CAP_APPOINTMENT_CHANGE,
    CAP_APPOINTMENT_REQUEST,
    CAP_CALLBACK,
    CAP_ESCALATE,
    CAP_HUMAN,
    CAP_LANGUAGE,
    CAP_UNANSWERED,
    CallContext,
    build_call_context,
)
from app.services.agent import emergency_settings
from app.services.agent.call_finalizer import finalize_call
from app.services.agent.gender_inference import (
    GENDERS,
    SELF,
    SOURCE_NAME,
    VoiceGenderTracker,
    parse_relation,
    relation_in_speech,
    resolve_patient_gender,
)
from app.services.agent.indian_name_matcher import asked_for_name, family_surname, name_matcher, normalize_name
from app.services.agent.context_shared import (
    LANGUAGE_DIGITS,
    LISTEN_BEFORE_CHOICE_DIGIT,
    is_recorded,
    last_ten_digits,
)
from app.services.scheduling.appointment_service import (
    appointment_when,
    record_appointment_request,
    request_cancellation,
    reschedule_appointment,
    update_appointment_request,
)
from app.services.scheduling.callback_service import create_follow_up
from app.services.voice.audio_utils import decode_twilio_payload
from app.services.voice.stt_service import DeepgramStream
from app.services.voice.call_recorder import CallRecorder
from app.services.voice.telephony import (
    can_transfer,
    hangup_call,
    is_phone_call,
    spaced_digits,
    start_call_recording,
    transfer_call,
)
from app.services.voice.twilio_service import CallSession

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"\[\[\s*([A-Z_]+)(.*?)\]\]", re.DOTALL)
# Every token except END_CALL, which CallSession itself acts on
STRIP_RE = re.compile(r"\[\[(?!END_CALL\]\])[^\]]*\]\]")

# Said by the system if the live transfer to the front desk fails
TRANSFER_FAILED_LINES = {
    "en": "Sorry, I couldn't connect you right now. Our clinic team will call you back soon. Is there anything else I can help you with?",
    "hi": "माफ़ कीजिए, अभी मैं आपको जोड़ नहीं पाई। हमारी क्लिनिक टीम जल्द ही आपको कॉल करेगी। क्या मैं और कुछ मदद कर सकती हूँ?",
    "te": "సారీ, ఇప్పుడు మిమ్మల్ని కనెక్ట్ చేయలేకపోయాను. మా క్లినిక్ టీమ్ త్వరలో మీకు కాల్ చేస్తారు. ఇంకా ఏమైనా హెల్ప్ కావాలా?",
}
# The same for an emergency: the caller must not be left waiting ({number} = the emergency number, spaced out)
EMERGENCY_TRANSFER_FAILED_LINES = {
    "en": "Sorry, I couldn't reach our clinic team right now. Please hang up and call {number} immediately. "
          "Again, the number is {number}. Our clinic team will also call you back as soon as possible.",
    "hi": "माफ़ कीजिए, अभी मैं क्लिनिक टीम से नहीं जोड़ पाई। कृपया फ़ोन रखकर तुरंत {number} पर कॉल करें। "
          "फिर से, नंबर है {number}। हमारी क्लिनिक टीम भी जल्द से जल्द आपको कॉल करेगी।",
    "te": "సారీ, ఇప్పుడు క్లినిక్ టీమ్ కి కనెక్ట్ చేయలేకపోయాను. దయచేసి ఫోన్ పెట్టేసి వెంటనే {number} కి కాల్ చేయండి. "
          "మళ్ళీ చెప్తున్నాను, నంబర్ {number}. మా క్లినిక్ టీమ్ కూడా వీలైనంత త్వరగా మీకు కాల్ చేస్తారు.",
}


# Words the model may write instead of a real value; treated as "not given"
PLACEHOLDER_VALUES = {"none", "null", "unknown", "unclear", "unconfirmed", "not given", "not provided", "n/a", "na"}


def parse_fields(raw: str) -> Dict[str, str]:
    """'name=Ravi; phone=caller' -> {'name': 'Ravi', 'phone': 'caller'} (empty values dropped)."""
    fields = {}
    for part in raw.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            value = value.strip().rstrip(".")
            if value and value.lower() not in PLACEHOLDER_VALUES:
                fields[key.strip().lower()] = value
    return fields


class CallAgentSession(CallSession):
    """CallSession that acts on the agent's control tokens, within the call's capabilities."""

    def __init__(self, websocket, call_sid: str, call: CallLog, context: CallContext):
        super().__init__(websocket, call_sid)
        self.call = call
        self.call_id = call.id
        self.context = context
        self.patient = context.patient
        self.language: Optional[str] = context.language
        self.selected_digit = LANGUAGE_DIGITS.get(self.language or "en", "3")
        self._token_buffer = ""
        self._pending_notes: List[str] = []
        self._recorded_lines: List[str] = []
        self._escalated: set = set()
        self.appointment: Optional[Appointment] = None
        self.callback: Optional[FollowUp] = None
        self.human_task: Optional[FollowUp] = None
        self._questions: set = set()
        # All unanswered questions of one call go on one follow-up (a prank caller can't create dozens)
        self._question_task: Optional[FollowUp] = None
        self._transfer_pending = False
        self._stt_switch: Optional[asyncio.Task] = None
        # Likely Indian names for a misheard name in the caller's last reply (only for the next reply)
        self._name_hint: Optional[str] = None
        # The caller's voice pitch (tells the patient's gender only when the patient is the caller)
        self.voice = VoiceGenderTracker()
        self._voice_failed = False
        # The latest relation the caller mentioned ("for my daughter" -> ("daughter", "female")), a hint only
        self._relation_hint: Optional[Tuple[str, Optional[str]]] = None
        self._asked_gender = False
        # The caller's own name (caller= in the token), to give a family member booked by first name a surname
        self._caller_name: Optional[str] = None
        self.base_prompt = context.system_prompt
        self.set_prompt(context.system_prompt)

    # ---------- Prompt ----------

    def set_prompt(self, prompt: str) -> None:
        """Set the system prompt, keeping a record of what was already recorded in this call.

        A barge-in can cancel the agent's reply before it is saved to the history, so this must
        also live in the system prompt or the agent may record the same thing twice.
        """
        self.base_prompt = prompt
        if self._recorded_lines:
            prompt += (
                "\nALREADY RECORDED DURING THIS CALL (do not write these tokens again unless the caller changes "
                "something; then write the token again with the new details and it will be updated):\n"
                + "\n".join(self._recorded_lines)
                + "\n"
            )
        if self.language:
            prompt += f"\nCALL LANGUAGE: the caller chose {self.language}. Speak only in that language.\n"
        if self._name_hint:
            prompt += f"\n{self._name_hint}\n"
        self.system_prompt = prompt

    def _remember(self, key: str, line: str) -> None:
        self._recorded_lines = [entry for entry in self._recorded_lines if not entry.startswith(key)] + [f"{key} {line}"]
        self.set_prompt(self.base_prompt)

    # ---------- Session hooks ----------

    async def add_turn(self, role: str, content: str, persist: bool = True, at: Optional[datetime] = None) -> None:
        if role == "assistant" and self._pending_notes:
            content = f"{content} {' '.join(self._pending_notes)}".strip()
            self._pending_notes = []
        await super().add_turn(role, content, persist=persist, at=at)

    def on_new_turn(self) -> None:
        # A token left unfinished by an interrupted reply must not swallow the next reply's speech
        self._token_buffer = ""

    async def handle_transcript(self, text: str, is_final: bool) -> None:
        if is_final and text:
            self._relation_hint = relation_in_speech(text) or self._relation_hint
            self._update_name_hint(text)
        await super().handle_transcript(text, is_final)

    def _update_name_hint(self, text: str) -> None:
        """If the agent just asked for a name, look for a misheard Indian name in the caller's reply."""
        last_agent = next((t["content"] for t in reversed(self.conversation_history) if t["role"] == "assistant"), "")
        hint = None
        if asked_for_name(last_agent):
            try:
                hint = name_matcher.build_llm_name_hint(text, self._expected_gender())
            except Exception as exc:
                logger.warning(f"[{self.call_sid}] Name check failed: {exc}")
        if hint:
            logger.info(f"[{self.call_sid}] {hint[:160]}")
        if hint != self._name_hint:
            self._name_hint = hint
            self.set_prompt(self.base_prompt)

    def _expected_gender(self) -> Optional[str]:
        """The patient's gender as far as the call shows so far (to rank misheard-name guesses), else None."""
        if not self._relation_hint:
            return None
        relation, gender = self._relation_hint
        if gender:
            return gender
        return self.voice.gender() if relation == SELF else None

    def feed_caller_audio(self, audio: bytes) -> None:
        """Caller audio for the voice pitch; skipped while the agent is heard, so its own voice never counts."""
        if self._voice_failed or self.voice.done or self.agent_audible:
            return
        try:
            self.voice.feed(audio)
        except Exception as exc:
            logger.warning(f"[{self.call_sid}] Voice pitch check failed, stopped for this call: {exc}")
            self._voice_failed = True

    async def flush_agent_text(self) -> str:
        """End of a reply: speak any text held back waiting for a token that never closed."""
        text, self._token_buffer = self._token_buffer, ""
        if not text:
            return ""
        if "[[" in text and "]]" not in text[text.rfind("[["):]:
            logger.warning(f"[{self.call_sid}] Dropping unfinished token: {text[text.rfind('[['):][:80]}")
            text = text[: text.rfind("[[")]
        return STRIP_RE.sub("", text).replace("[[END_CALL]]", "").strip()

    async def process_agent_sentence(self, sentence: str) -> str:
        # A token can be split across sentences (e.g. if a value contains "."), so buffer it.
        text = self._token_buffer + (" " if self._token_buffer else "") + sentence
        if "[[" in text and "]]" not in text[text.rfind("[["):]:
            self._token_buffer = text
            return ""
        self._token_buffer = ""

        spoken_extra = ""
        for match in TOKEN_RE.finditer(text):
            extra = await self._handle_token(match.group(1), match.group(2))
            if extra:
                spoken_extra = extra

        spoken = STRIP_RE.sub("", text).strip()
        if spoken_extra:
            spoken = f"{spoken} {spoken_extra}".strip()
        return spoken

    async def on_reply_done(self, completed: bool) -> None:
        """After a reply: put the caller on hold and ring the front desk if the agent just said it would.

        What happens next (staff pick up, or the busy message) is handled by Twilio callbacks in
        routers/clinic_twilio.py; the agent's part of the call ends here.
        """
        if not (self._transfer_pending and completed and self.is_call_active):
            return
        self._transfer_pending = False
        await asyncio.sleep(max(0.0, self._play_until - self._now()) + 0.3)
        task = self.human_task
        emergency = task is not None and task.kind == KIND_EMERGENCY
        started = task is not None and await transfer_call(
            self.call_sid, task.id, self.language or "en", task.patient_name, task.reason, emergency=emergency
        )
        if started:
            self.call.status = "transferred"
            self._pending_notes.append("[[TRANSFERRING: caller on hold while the front desk rings]]")
            await self.add_turn("assistant", "")
            await self.db.commit()
            self.is_call_active = False
        else:
            if task:
                task.transfer_status = None
                await self.db.commit()
            lines = EMERGENCY_TRANSFER_FAILED_LINES if emergency else TRANSFER_FAILED_LINES
            line = lines.get(self.language or "en", lines["en"])
            if emergency:
                line = line.format(number=spaced_digits(emergency_settings.spoken_number()))
            self._pending_notes.append("[[TRANSFER_FAILED: the request is on the clinic team's follow-up list]]")
            await self.add_turn("assistant", line)
            await self.speak(line)

    async def start_provider_recording(self) -> None:
        """Ask the phone provider (Twilio / Plivo) to record this call; if it refuses, record on our own server instead."""
        if await start_call_recording(self.call_sid, self.call.id):
            return
        if self.is_call_active and self.recorder is None:
            self.recorder = CallRecorder(self._now())
            logger.info(f"[{self.call_sid}] Recording this call on our server instead")

    async def on_auto_end(self, reason: str) -> None:
        """The call was ended because it ran too long: leave a callback for staff (silence needs none)."""
        if reason != "max_duration":
            return
        await self._new_follow_up(
            KIND_CALLBACK, {}, f"Call ended automatically after {get_settings().max_call_minutes} minutes; check if the caller still needs help"
        )

    async def _handle_token(self, name: str, arg: str) -> str:
        """Act on one token if this call's context allows it. Returns extra text to speak, if any."""
        caps = self.context.capabilities
        if name == "END_CALL":
            return ""
        try:
            if name == "SET_LANGUAGE" and CAP_LANGUAGE in caps:
                await self._set_language(arg.lstrip(":").strip().lower())
                return ""
            if name == "APPOINTMENT_REQUEST" and CAP_APPOINTMENT_REQUEST in caps:
                await self._handle_appointment(parse_fields(arg))
                return ""
            if name == "APPOINTMENT_RESCHEDULE" and CAP_APPOINTMENT_CHANGE in caps:
                await self._handle_reschedule(parse_fields(arg))
                return ""
            if name == "APPOINTMENT_CANCEL" and CAP_APPOINTMENT_CHANGE in caps:
                await self._handle_cancel(parse_fields(arg))
                return ""
            if name == "CALLBACK_REQUEST" and CAP_CALLBACK in caps:
                await self._handle_callback(parse_fields(arg))
                return ""
            if name == "UNANSWERED_QUESTION" and CAP_UNANSWERED in caps:
                await self._handle_unanswered(parse_fields(arg))
                return ""
            if name == "HUMAN_ASSISTANCE" and CAP_HUMAN in caps:
                await self._handle_human(parse_fields(arg))
                return ""
            if name == "ESCALATE" and CAP_ESCALATE in caps:
                # "[[ESCALATE:emergency reason=...; name=...]]" (fields optional)
                kind, _, rest = arg.lstrip(":").strip().partition(" ")
                await self._handle_escalation(kind.strip(";").lower(), parse_fields(rest))
                return ""
        except Exception as exc:
            logger.error(f"[{self.call_sid}] Token {name} failed: {exc}", exc_info=True)
            await self._recover()
            self._pending_notes.append(f"[[SYSTEM_ERROR: {name} could not be saved; the clinic team will call the caller back]]")
            return ""
        logger.warning(f"[{self.call_sid}] Ignoring token not allowed in this call: {name}{arg}")
        return ""

    async def _recover(self) -> None:
        """Undo a failed step and reload the call, so the rest of the call keeps working and saving."""
        try:
            await self.db.rollback()
            await self.db.refresh(self.call)
            if self.patient is not None:
                await self.db.refresh(self.patient)
        except Exception as exc:
            logger.error(f"[{self.call_sid}] Could not recover after a failed step: {exc}", exc_info=True)

    # ---------- Language ----------

    async def _set_language(self, language: str) -> None:
        if language not in LANGUAGE_DIGITS or language == self.language:
            return
        logger.info(f"[{self.call_sid}] Language set to {language}")
        self.language = language
        self.selected_digit = LANGUAGE_DIGITS[language]
        self.call.language = language
        await self.db.commit()
        self.set_prompt(self.base_prompt)
        self.sarvam_tts.prewarm(self.selected_digit)
        # Reconnect speech recognition for the new language without blocking the reply
        if self._stt_switch and not self._stt_switch.done():
            self._stt_switch.cancel()
        self._stt_switch = asyncio.create_task(self._switch_stt(self.selected_digit))

    async def _switch_stt(self, digit: str) -> None:
        old = self.deepgram_stt
        if old and old.selected_digit == digit:
            return
        new = DeepgramStream(on_transcript=old.on_transcript if old else None, selected_digit=digit)
        try:
            await new.start()
        except Exception as exc:
            logger.error(f"[{self.call_sid}] Could not switch speech recognition: {exc}")
            return
        if not self.is_call_active:
            await new.stop()
            return
        self.deepgram_stt = new
        if old:
            await old.stop()
        logger.info(f"[{self.call_sid}] Speech recognition switched (digit {digit})")

    # ---------- Records ----------

    def _phone(self, fields: Dict[str, str]) -> Optional[str]:
        value = fields.get("phone", "")
        digits = re.sub(r"\D", "", value)
        if value.lower() == "caller" or len(digits) < 10:
            return self.call.phone_number or (digits or None)
        if len(digits) == 10:
            return f"+91{digits}"
        return f"+{digits}"

    def _known_name(self, fields: Dict[str, str]) -> Optional[str]:
        """The name the agent wrote in the token (confirmed with the caller), else one already recorded in this call.

        Never the name saved for this phone number: family members share phones, so it may be someone else.
        """
        candidates = (
            normalize_name(fields["name"]) if fields.get("name") else None,
            self.appointment.patient_name if self.appointment else None,
            self.callback.patient_name if self.callback else None,
            self.call.patient_name,
        )
        for name in candidates:
            if name and name.strip().lower() not in PLACEHOLDER_VALUES:
                return name.strip()
        return None

    def _name(self, fields: Dict[str, str]) -> str:
        return self._known_name(fields) or "Unknown"

    def _visit(self, fields: Dict[str, str]) -> Optional[datetime]:
        """The visit day and rough time (visit=YYYY-MM-DDTHH:MM; "slot" accepted from older prompts)."""
        value = fields.get("visit") or fields.get("slot")
        if not value:
            return None
        try:
            return datetime.fromisoformat(value.strip())
        except ValueError:
            logger.warning(f"[{self.call_sid}] Unreadable visit time: {value}")
            return None

    async def _handle_appointment(self, fields: Dict[str, str]) -> None:
        slot = self._visit(fields)
        doctor_id = int(fields["doctor_id"]) if fields.get("doctor_id", "").isdigit() else None
        patient_name, name_note = self._patient_full_name(fields)
        details = dict(
            patient_name=patient_name,
            phone_number=self._phone(fields),
            doctor_requested=fields.get("doctor"),
            doctor_id=doctor_id,
            preferred_time=fields.get("preferred"),
            slot=slot,
            reason=fields.get("reason"),
        )
        if self.appointment is None:
            outcome = await record_appointment_request(
                self.db, call_log_id=self.call_id, patient_id=self.patient.id if self.patient else None, **details
            )
        else:
            outcome = await update_appointment_request(self.db, self.appointment, **details)
        appointment = outcome.appointment
        gender_note = self._set_patient_gender(appointment, fields)
        await self.db.commit()
        self.appointment = appointment
        status = "confirmed by the clinic system" if outcome.confirmed else "pending clinic confirmation"
        logger.info(f"[{self.call_sid}] Appointment request #{appointment.id} recorded ({appointment.status})")
        note = f"[[APPOINTMENT_RECORDED #{appointment.id}: {status}]]"
        if outcome.slot_problem:
            note = (
                f"[[APPOINTMENT_RECORDED #{appointment.id}: {status}; the day and time were not saved because "
                f"{outcome.slot_problem}. Tell the caller and agree a day and time within the doctor's hours]]"
            )
        self._pending_notes.append(note)
        if appointment.patient_name == "Unknown":
            self._pending_notes.append(
                "[[NAME_MISSING: the request was saved without the patient's name. Ask for the patient's full name, "
                "read it back to confirm, then write the APPOINTMENT_REQUEST token again with name=]]"
            )
        else:
            self._pending_notes.extend(note for note in (name_note, gender_note) if note)
        self._remember(
            "APPOINTMENT_REQUEST:",
            f"#{appointment.id} for {appointment.patient_name}{self._who(appointment)} with {await self._doctor_name(appointment)}, "
            f"{appointment_when(appointment)} ({status})",
        )

    def _patient_full_name(self, fields: Dict[str, str]) -> Tuple[str, Optional[str]]:
        """The patient's name to save, and a note for the agent when a surname was added from the caller's name."""
        if fields.get("caller"):
            self._caller_name = normalize_name(fields["caller"])
        name = self._name(fields)
        if name == "Unknown" or not fields.get("name"):
            return name, None
        relation = fields.get("relation") or (self._relation_hint[0] if self._relation_hint else None)
        surname = family_surname(name, self._caller_name, parse_relation(relation)[0])
        if not surname:
            return name, None
        full = f"{name} {surname}"
        if self.appointment and self.appointment.patient_name == full:
            return full, None  # already saved and told to the caller earlier in this call
        logger.info(f"[{self.call_sid}] Patient name {name} saved as {full} (from the caller's name {self._caller_name})")
        return full, (
            f"[[NAME_COMPLETED: the patient's name was saved as {full}, with the family name taken from the caller's "
            f"name. Say it once: \"I've noted the patient's name as {full}.\" If the caller corrects it, write the "
            f"APPOINTMENT_REQUEST token again with the full name they say]]"
        )

    @staticmethod
    def _who(appointment: Appointment) -> str:
        """" (daughter, female)" for the already-recorded line, or ""."""
        parts = [p for p in (appointment.patient_relation, appointment.patient_gender) if p]
        return f" ({', '.join(parts)})" if parts else ""

    def _set_patient_gender(self, appointment: Appointment, fields: Dict[str, str]) -> Optional[str]:
        """Save the patient's gender and relation on the appointment. Returns a note asking the caller
        (once per call) when nothing on the call tells the gender, else None."""
        relation = fields.get("relation") or (self._relation_hint[0] if self._relation_hint else None)
        name = appointment.patient_name if appointment.patient_name != "Unknown" else None
        voice = None if self._voice_failed else self.voice.gender()
        decision = resolve_patient_gender(name, relation=relation, stated=fields.get("gender"), voice=voice)
        appointment.patient_relation = decision.relation or appointment.patient_relation
        if decision.gender:
            appointment.patient_gender = decision.gender
            appointment.gender_source = decision.source
        elif appointment.gender_source == SOURCE_NAME:
            # The name was corrected to one that does not tell the gender: the old guess no longer holds
            appointment.patient_gender = appointment.gender_source = None
        logger.info(
            f"[{self.call_sid}] Patient gender: {decision.gender or 'unknown'} (from {decision.source or '-'}; "
            f"relation {decision.relation or '-'}, name {decision.name_kind or 'not in the name files'}, "
            f"voice {self.voice.median_hz() or '-'} Hz)"
        )
        if decision.name_kind in GENDERS and decision.gender and decision.gender != decision.name_kind:
            logger.info(f"[{self.call_sid}] The name {name} is usually {decision.name_kind}, "
                        f"but the call says {decision.gender} ({decision.source})")
        if appointment.patient_gender or self._asked_gender or name is None:
            return None
        self._asked_gender = True
        if decision.relation == SELF:
            question = '"For the clinic record, may I note you as male or female?"'
        else:
            question = '"Is the patient male or female?"'
        return (
            f"[[GENDER_UNKNOWN: the name {name} is used for both men and women (or is not a common name), so the "
            f"patient's gender is not known. Ask once, politely: {question} Then write the APPOINTMENT_REQUEST "
            f"token again with gender=male or gender=female. If they would rather not say, leave it]]"
        )

    async def _doctor_name(self, appointment: Appointment) -> str:
        if appointment.doctor_id:
            doctor = await self.db.get(Doctor, appointment.doctor_id)
            if doctor:
                return doctor.name
        return appointment.doctor_requested or "a doctor to be chosen"

    async def _callers_appointment(self, fields: Dict[str, str]) -> Optional[Appointment]:
        """The appointment named by id=, only if it is upcoming and booked with the number the caller is phoning from.

        Privacy: an appointment booked with any other number is never found, moved or cancelled.
        """
        raw = re.sub(r"\D", "", fields.get("id", ""))
        caller = last_ten_digits(self.call.phone_number)
        if not raw or len(caller) < 10:
            return None
        appointment = (await self.db.execute(
            select(Appointment).where(Appointment.id == int(raw), Appointment.status.in_(ACTIVE_STATUSES))
        )).scalar_one_or_none()
        if appointment is None or last_ten_digits(appointment.phone_number) != caller:
            logger.warning(f"[{self.call_sid}] Appointment #{raw} is not an upcoming appointment of the caller's number")
            return None
        return appointment

    async def _handle_reschedule(self, fields: Dict[str, str]) -> None:
        appointment = await self._callers_appointment(fields)
        if appointment is None:
            self._pending_notes.append(
                "[[APPOINTMENT_NOT_FOUND: no such upcoming appointment for this number; nothing was changed. "
                "Tell the caller you could not change it]]"
            )
            return
        problem = await reschedule_appointment(
            self.db, appointment, when=self._visit(fields), preferred_time=fields.get("preferred"), call_log_id=self.call_id
        )
        if problem:
            # Nothing was changed (the new time is checked before anything is saved)
            self._pending_notes.append(
                f"[[RESCHEDULE_NOT_SAVED #{appointment.id}: {problem}. The appointment was not moved; "
                f"tell the caller and agree a day and time within the doctor's hours]]"
            )
            logger.info(f"[{self.call_sid}] Appointment #{appointment.id} not moved: {problem}")
            return
        await self.db.commit()
        logger.info(f"[{self.call_sid}] Appointment #{appointment.id} moved to {appointment_when(appointment)}")
        self._pending_notes.append(f"[[APPOINTMENT_MOVED #{appointment.id}: now {appointment_when(appointment)}]]")
        self._remember(f"APPOINTMENT_RESCHEDULE #{appointment.id}:", f"moved to {appointment_when(appointment)}")

    async def _handle_cancel(self, fields: Dict[str, str]) -> None:
        appointment = await self._callers_appointment(fields)
        if appointment is None:
            self._pending_notes.append(
                "[[APPOINTMENT_NOT_FOUND: no such upcoming appointment for this number; nothing was changed. "
                "Tell the caller you could not find it]]"
            )
            return
        await request_cancellation(self.db, appointment, reason=fields.get("reason"), call_log_id=self.call_id)
        await self.db.commit()
        logger.info(f"[{self.call_sid}] Cancellation requested for appointment #{appointment.id}")
        self._pending_notes.append(f"[[CANCEL_REQUESTED #{appointment.id}: the clinic team will confirm the cancellation]]")
        self._remember(f"APPOINTMENT_CANCEL #{appointment.id}:", "cancellation request sent to the clinic team")

    async def _handle_callback(self, fields: Dict[str, str]) -> None:
        if self.callback is None:
            self.callback = await create_follow_up(
                self.db,
                kind=KIND_CALLBACK,
                call_log_id=self.call_id,
                patient_id=self.patient.id if self.patient else None,
                patient_name=self._name(fields),
                phone_number=self._phone(fields),
                doctor_requested=fields.get("doctor"),
                preferred_time=fields.get("preferred"),
                reason=fields.get("reason"),
            )
        else:
            task = self.callback
            task.patient_name = self._name(fields)
            task.phone_number = self._phone(fields)
            task.doctor_requested = fields.get("doctor") or task.doctor_requested
            task.preferred_time = fields.get("preferred") or task.preferred_time
            task.reason = fields.get("reason") or task.reason
        await self.db.commit()
        logger.info(f"[{self.call_sid}] Callback task #{self.callback.id} recorded")
        self._pending_notes.append(f"[[CALLBACK_RECORDED #{self.callback.id}]]")
        self._remember("CALLBACK_REQUEST:", f"#{self.callback.id} for {self.callback.patient_name}")

    async def _new_follow_up(self, kind: str, fields: Dict[str, str], reason: str, priority: Optional[str] = None) -> FollowUp:
        task = await create_follow_up(
            self.db,
            kind=kind,
            priority=priority,
            call_log_id=self.call_id,
            patient_id=self.patient.id if self.patient else None,
            patient_name=self._known_name(fields),
            phone_number=self._phone(fields),
            reason=reason,
        )
        await self.db.commit()
        logger.info(f"[{self.call_sid}] Follow-up #{task.id} ({kind}) recorded")
        return task

    async def _handle_human(self, fields: Dict[str, str]) -> None:
        if self.human_task is not None:
            return
        reason = fields.get("reason") or "Wants to talk to clinic staff"
        self.human_task = await self._new_follow_up(KIND_HUMAN, fields, reason)
        if can_transfer(self.call_sid):
            self.human_task.transfer_status = TRANSFER_RINGING
            await self.db.commit()
            self._transfer_pending = True
        self._remember("HUMAN_ASSISTANCE:", f"follow-up #{self.human_task.id} recorded")

    async def _handle_unanswered(self, fields: Dict[str, str]) -> None:
        question = fields.get("question") or fields.get("reason") or "A question the agent could not answer"
        if question.lower() in self._questions:
            return
        self._questions.add(question.lower())
        if self._question_task is not None:
            # Another question in the same call: add it to the same follow-up
            task = self._question_task
            task.reason = f"{task.reason} | {question}"
            await self.db.commit()
        else:
            task = await self._new_follow_up(KIND_UNANSWERED, fields, question)
            self._question_task = task
        self._pending_notes.append(f"[[QUESTION_RECORDED #{task.id}]]")
        self._remember(f"UNANSWERED_QUESTION {len(self._questions)}:", f"follow-up #{task.id}: {question}")

    async def _handle_escalation(self, kind: str, fields: Dict[str, str]) -> None:
        """Urgent follow-up for staff; an emergency is also put straight through to the reception team."""
        kind = KIND_DISTRESS if kind == "distress" else KIND_EMERGENCY
        if kind in self._escalated:
            return
        self._escalated.add(kind)
        what = fields.get("reason")
        if kind == KIND_EMERGENCY:
            reason = f"Emergency: {what}" if what else "Caller described a possible emergency"
        else:
            reason = "Caller sounded in emotional distress"
        task = await self._new_follow_up(kind, fields, reason)
        if kind != KIND_EMERGENCY:
            return
        if self.human_task is None and self.context.emergency_forward:
            # Same live transfer as HUMAN_ASSISTANCE, but to the number selected in Settings, rung as soon as this reply has been spoken
            self.human_task = task
            task.transfer_status = TRANSFER_RINGING
            await self.db.commit()
            self._transfer_pending = True
            self._remember("ESCALATE:emergency", f"follow-up #{task.id}; connecting the caller to the reception team")
        else:
            self._remember("ESCALATE:emergency", f"follow-up #{task.id}; the clinic team will call back urgently")


async def save_recording_url(db: AsyncSession, call_id: int) -> None:
    """Point the call record at its own-server recording (played to signed-in staff via GET /api/calls/{id}/recording).
    Never replaces a Twilio recording link that is already saved."""
    try:
        await db.execute(
            update(CallLog)
            .where(CallLog.id == call_id, CallLog.recording_url.is_(None))
            .values(recording_url=f"/api/calls/{call_id}/recording")
        )
        await db.commit()
    except Exception as exc:
        logger.error(f"Could not save the recording link of call #{call_id}: {exc}")
        await db.rollback()


async def run_call_stream(
    websocket: WebSocket, call_sid: str, db: AsyncSession, accept: bool = True, protocol: str = "twilio"
) -> None:
    """Handle the media-stream websocket for a call.

    Twilio sends its Media Streams protocol (connected / start / media / stop). The direct browser
    test (routers/sim_call.py) speaks the same protocol, already accepted, so it passes accept=False.
    Plivo (protocol="plivo", routers/clinic_plivo.py) sends start / media / stop too, with "streamId"
    instead of "streamSid"; the agent's audio goes back as "playAudio" (see CallSession).
    """
    if accept:
        await websocket.accept()
    session: Optional[CallAgentSession] = None
    stt_task: Optional[asyncio.Task] = None
    try:
        result = await db.execute(select(CallLog).where(CallLog.call_sid == call_sid))
        call = result.scalar_one_or_none()
        if not call:
            logger.error(f"[{call_sid}] Call not found")
            await websocket.close(code=1008)
            return

        context = await build_call_context(db, call)
        logger.info(f"[{call_sid}] Call started, capabilities={sorted(context.capabilities)}")
        session = CallAgentSession(websocket, call_sid, call, context)
        session.media_protocol = protocol
        session.db = db
        if context.language:
            call.language = context.language
        first_part_digit = LANGUAGE_DIGITS.get(context.greeting_parts[0][1], "3")
        session.sarvam_tts.prewarm(first_part_digit)  # voice connection ready for the greeting

        async def on_transcript(transcript: str, is_final: bool):
            asyncio.create_task(session.handle_transcript(transcript, is_final))

        # Until the caller picks a language, listen with the multilingual model
        listen_digit = LANGUAGE_DIGITS[context.language] if context.language else LISTEN_BEFORE_CHOICE_DIGIT
        session.deepgram_stt = DeepgramStream(on_transcript=on_transcript, selected_digit=listen_digit)

        async def start_stt():
            try:
                await session.deepgram_stt.start()
                logger.info(f"[{call_sid}] STT client started")
            except Exception as exc:
                logger.error(f"[{call_sid}] Failed to start STT: {exc}")

        # Connect STT in the background so the greeting isn't held up by it
        stt_task = asyncio.create_task(start_stt())

        while session.is_call_active:
            try:
                # Wake up at least once a second so a call the agent has ended (goodbye) stops promptly
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            data = json.loads(raw)
            event = data.get("event")
            if event == "connected":
                logger.info(f"[{call_sid}] Received connected event")
            elif event == "start":
                start = data.get("start") or {}
                session.stream_sid = start.get("streamSid") or start.get("streamId") or data.get("streamId")
                call.stream_sid = session.stream_sid
                logger.info(f"[{call_sid}] Stream started: {session.stream_sid}")
                if is_recorded(call):
                    if is_phone_call(call_sid):
                        # Real phone call (Twilio or Plivo): the provider records the whole call,
                        # including a transfer to staff. Our own recorder is only a fallback.
                        asyncio.create_task(session.start_provider_recording())
                    else:
                        # Browser practice call (no Twilio): recorded on our own server
                        session.recorder = CallRecorder(session._now())
                        logger.info(f"[{call_sid}] Recording this call on our server")
                await session.add_turn("assistant", context.greeting)
                asyncio.create_task(session.speak_parts(
                    [(text, LANGUAGE_DIGITS.get(lang, "3")) for text, lang in context.greeting_parts]
                ))
                # From now on: "Are you still there?" after silence, and a maximum call length
                session.start_watchdog()
            elif event == "media":
                audio = decode_twilio_payload(data["media"]["payload"])
                if session.recorder:
                    session.recorder.add_caller(audio, session._now())
                if session.deepgram_stt:
                    await session.deepgram_stt.send_audio(audio)
                session.feed_caller_audio(audio)
            elif event == "stop":
                logger.info(f"[{call_sid}] Stream stopped")
                break

    except WebSocketDisconnect as exc:
        # The connection closed without a "stop" event: a phone hang-up, a closed tab or a dropped network
        logger.info(f"[{call_sid}] Media stream disconnected (code {exc.code})")
    except Exception as exc:
        logger.error(f"[{call_sid}] Call stream error: {exc}", exc_info=True)
    finally:
        if session:
            session.is_call_active = False
            if stt_task and not stt_task.done():
                stt_task.cancel()
            if session._stt_switch and not session._stt_switch.done():
                session._stt_switch.cancel()
            if protocol == "plivo" and session.call.status != "transferred":
                # The agent finished (goodbye / silence / max length): make sure the phone call ends
                await hangup_call(call_sid)
            transcript = session.transcript_text
            duration_seconds = int((datetime.utcnow() - session.started_at).total_seconds())
            await session.close()
            recording = await session.recorder.save(session.call.id) if session.recorder else None
            finalized = False
            try:
                await finalize_call(session.call.id, db, transcript, duration_seconds)
                finalized = True
            except Exception as exc:
                logger.error(f"[{call_sid}] Finalize error: {exc}", exc_info=True)
            if finalized:
                logger.info(f"[{call_sid}] Call ended after {duration_seconds}s")
                if recording:
                    await save_recording_url(db, session.call.id)
            else:
                # Never leave the call looking live (and the recording unlinked) because the summary step failed
                await close_call_now(db, call_id=session.call.id, duration_seconds=duration_seconds, recording=bool(recording))
                logger.info(f"[{call_sid}] Call ended after {duration_seconds}s (closed without a full summary)")
        else:
            # Setup failed before the session existed: close the call record anyway
            await close_call_now(db, call_sid=call_sid)
        try:
            await websocket.close()
        except Exception:
            pass
