"""The patient's gender on an appointment, and the caller's voice pitch (used only to rank misheard names).

Clinic rule (resolve_patient_gender): the gender comes from the patient's first name ONLY, using the lists in
indian_name_matcher.py. A name in MALE_NAMES is male, one in FEMALE_NAMES is female. A name in UNISEX_NAMES
(Kiran, Sai, Harpreet ...) or one not in the lists gets no gender at all: it is left blank for staff, never
asked, and never guessed from the relation, from "he"/"she" or from the voice. Surnames never decide.
For a full name, the last first-name word decides: "Sai Lakshmi" -> female, "Lakshmi Narayana" -> male,
"Harpreet Kaur" -> female, "Ravi Kumar Reddy" -> male, except that a father's/husband's name at the end
(FATHER_NAME_WORDS) never decides: "Bhavani Prasad" -> female. To fix a name's gender, add it to the right list.
"""
import re
from dataclasses import dataclass
from statistics import median
from typing import Dict, List, Optional, Tuple

from app.services.agent.indian_name_matcher import name_matcher

MALE = "male"
FEMALE = "female"
UNISEX = "unisex"
GENDERS = (MALE, FEMALE)

SELF = "self"

# Where the saved gender came from (shown to staff)
SOURCE_RELATION = "relation"
SOURCE_CALLER = "caller said"
SOURCE_NAME = "name"
SOURCE_VOICE = "caller's voice"


# ==============================================================================
# 1. NAME
# ==============================================================================

# Male names often written after a woman's first name as a surname (her father's or husband's name, mostly in
# Telugu names): "Bhavani Prasad", "Niharika Raju". As the LAST word after a gendered first name they do not
# decide the gender. "Murali Mohan" and "Naveen Kumar" stay male (the first name is male anyway).
FATHER_NAME_WORDS = {"babu", "kumar", "mohan", "murthy", "prasad", "raju", "ram", "swamy"}


def name_gender(full_name: Optional[str]) -> Optional[str]:
    """male | female | unisex for a patient's name, or None when no word of it is a known first name."""
    if not full_name:
        return None
    found = None
    words = re.findall(r"[a-z]+", full_name.lower())
    for i, word in enumerate(words):
        kind = name_matcher.kind_of(word)
        if i > 0 and i == len(words) - 1 and word in FATHER_NAME_WORDS and found in (MALE, FEMALE):
            break  # "Bhavani Prasad": the last word is the father's/husband's name, not the patient's
        if kind is None and len(word) >= 4:
            # A slightly different spelling ("Lakshmy") counts if it is very close to one known name
            matches = name_matcher.match_name(word, top_k=1)
            if matches and matches[0][1] >= 0.88:
                kind = name_matcher.kind_of(matches[0][0])
        if kind in (MALE, FEMALE):
            found = kind  # the last gendered word wins (Indian compound names end with the deciding part)
        elif kind == UNISEX and found is None:
            found = UNISEX
    return found


# ==============================================================================
# 2. RELATION
# ==============================================================================

# Relation words (English, Hindi, Telugu in English letters) -> (relation saved for staff, gender or None)
_RELATIONS: Dict[str, Tuple[str, Optional[str]]] = {}


def _add(relation: str, gender: Optional[str], *words: str) -> None:
    for word in (relation,) + words:
        _RELATIONS[word] = (relation, gender)


_add(SELF, None, "me", "myself", "my self", "khud", "nenu", "naaku", "naku")
_add("mother", FEMALE, "mom", "mummy", "mummi", "mum", "maa", "mata", "mataji", "ammi", "amma", "ammagaru", "avva")
_add("father", MALE, "dad", "daddy", "papa", "pappa", "pita", "pitaji", "abbu", "baba", "nanna", "nannagaru", "appa")
_add("wife", FEMALE, "patni", "biwi", "bibi", "begum", "bharya", "bhaarya", "aavida", "pellam")
_add("husband", MALE, "pati", "shohar", "bhartha", "bharta", "aayana", "mogudu")
_add("daughter", FEMALE, "beti", "bitiya", "betiya", "kuthuru", "koothuru", "kooturu", "ammayi")
_add("son", MALE, "beta", "bachha", "koduku", "abbayi", "kodukku")
_add("sister", FEMALE, "behen", "bahen", "didi", "akka", "chelli", "chellelu", "elder sister", "younger sister")
_add("brother", MALE, "bhai", "bhaiya", "bhaiyya", "anna", "annayya", "tammudu", "elder brother", "younger brother")
_add("grandmother", FEMALE, "grandma", "granny", "dadi", "nani", "ammamma", "nannamma", "avvamma", "bamma")
_add("grandfather", MALE, "grandpa", "dada", "nana", "dadaji", "nanaji", "thatha", "tatha", "taata")
_add("granddaughter", FEMALE, "poti", "navasi", "manavaralu")
_add("grandson", MALE, "pota", "navasa", "manavadu")
_add("aunt", FEMALE, "aunty", "auntie", "chachi", "mami", "bua", "mausi", "pinni", "atta", "attayya", "peddamma")
_add("uncle", MALE, "chacha", "mamu", "mamaji", "tauji", "mausa", "babai", "mamayya", "peddananna")
_add("niece", FEMALE, "bhatiji", "bhanji")
_add("nephew", MALE, "bhatija", "bhanja")
_add("mother-in-law", FEMALE, "mother in law", "saas", "saasu", "atthagaru", "attagaru")
_add("father-in-law", MALE, "father in law", "sasur", "sasurji", "mamagaru")
_add("daughter-in-law", FEMALE, "daughter in law", "bahu", "kodalu")
_add("son-in-law", MALE, "son in law", "damad", "jamai", "alludu")
_add("sister-in-law", FEMALE, "sister in law", "bhabhi", "nanad", "vadina", "maradalu")
_add("brother-in-law", MALE, "brother in law", "jija", "jijaji", "devar", "saala", "bava", "maridi")
_add("girlfriend", FEMALE, "fiancee")
_add("boyfriend", MALE, "fiance")
_add("friend", None, "dost", "snehithudu", "snehithuralu", "mitra", "saheli")
_add("neighbour", None, "neighbor", "padosi", "pakkinti")
_add("relative", None, "rishtedar", "bandhuvu", "family member", "family")
_add("colleague", None, "coworker", "co worker", "office colleague", "boss", "employee", "staff")
_add("child", None, "kid", "baby", "bachcha", "pillalu", "pilla")
_add("cousin", None)
_add("parent", None)
_add("spouse", None)
_add("other", None, "someone else", "somebody else")

# Longest first, so "mother in law" is found before "mother"
_RELATION_PHRASES = sorted(_RELATIONS, key=len, reverse=True)


def _clean(text: str) -> str:
    return " " + re.sub(r"[^a-z]+", " ", text.lower().replace("-", " ")).strip() + " "


def parse_relation(value: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """The agent's relation= value -> (relation for staff, gender it implies). ("my daughter" -> daughter, female)."""
    if not value:
        return None, None
    text = _clean(value)
    for phrase in _RELATION_PHRASES:
        if f" {phrase} " in text:
            return _RELATIONS[phrase]
    # Something we have no word for ("my driver"): keep it for staff, it decides no gender
    return value.strip().lower()[:30], None


# Caller words that point to the patient: "for my daughter", "my wife is ...", "it's for me"
_RELATION_IN_SPEECH = re.compile(
    r"\b(?:my|meri|mera|mere|for|naa|maa)\s+(" + "|".join(
        re.escape(p) for p in _RELATION_PHRASES if p != "other"
    ) + r")\b"
)


def relation_in_speech(text: str) -> Optional[Tuple[str, Optional[str]]]:
    """A relation the caller just mentioned ("it's for my daughter"), else None. Only a hint while the call runs."""
    match = _RELATION_IN_SPEECH.search(_clean(text))
    return _RELATIONS[match.group(1)] if match else None


def parse_gender(value: Optional[str]) -> Optional[str]:
    """The agent's gender= value -> male | female | None."""
    word = (value or "").strip().lower()
    if word in ("male", "m", "man", "boy", "he", "him"):
        return MALE
    if word in ("female", "f", "woman", "girl", "lady", "she", "her"):
        return FEMALE
    return None


# ==============================================================================
# 3. CALLER'S VOICE
# ==============================================================================

def _mulaw_table() -> List[int]:
    table = []
    for byte in range(256):
        u = ~byte & 0xFF
        sign, exponent, mantissa = u & 0x80, (u >> 4) & 0x07, u & 0x0F
        sample = (((mantissa << 3) + 0x84) << exponent) - 0x84
        table.append(-sample if sign else sample)
    return table


_MULAW = _mulaw_table()


class VoiceGenderTracker:
    """Estimates the caller's voice pitch from the 8 kHz mu-law audio they send, while the call runs.

    Typical speaking pitch: men about 85-155 Hz, women about 165-255 Hz. Only a clear result counts:
    a median below MALE_MAX_HZ is male, above FEMALE_MIN_HZ is female, anything between is unknown.
    Cheap enough for a live call: one 48 ms frame in two is checked, and it stops after MAX_FRAMES voiced frames.
    """

    SAMPLE_RATE = 8000
    FRAME = 384                 # 48 ms
    MIN_LAG, MAX_LAG = 20, 107  # 400 Hz .. 75 Hz
    MIN_LEVEL = 300             # quieter frames are silence or line noise
    MIN_PERIODICITY = 0.35      # how clearly a frame repeats; lower = noise or an unvoiced sound
    MIN_FRAMES = 25             # about 1.2 seconds of voiced speech before deciding
    MAX_FRAMES = 300
    MALE_MAX_HZ = 150.0
    FEMALE_MIN_HZ = 175.0

    def __init__(self) -> None:
        self._buffer: List[int] = []
        self._skip = False
        self.pitches: List[float] = []

    @property
    def done(self) -> bool:
        return len(self.pitches) >= self.MAX_FRAMES

    def feed(self, mulaw: bytes) -> None:
        if self.done or not mulaw:
            return
        self._buffer.extend(_MULAW[b] for b in mulaw)
        while len(self._buffer) >= self.FRAME:
            frame, self._buffer = self._buffer[:self.FRAME], self._buffer[self.FRAME:]
            self._skip = not self._skip
            if self._skip:
                continue
            pitch = self.frame_pitch(frame)
            if pitch:
                self.pitches.append(pitch)

    def frame_pitch(self, frame: List[int]) -> Optional[float]:
        """Pitch of one frame in Hz (autocorrelation), or None if it is silence or not voiced."""
        n = len(frame)
        mean = sum(frame) / n
        x = [s - mean for s in frame]
        energy = sum(s * s for s in x)
        if energy <= 0 or (energy / n) ** 0.5 < self.MIN_LEVEL:
            return None
        best_lag, best = 0, 0.0
        for lag in range(self.MIN_LAG, self.MAX_LAG + 1):
            value = sum(map(float.__mul__, x[:n - lag], x[lag:]))
            if value > best:
                best_lag, best = lag, value
        if not best_lag or best / energy < self.MIN_PERIODICITY:
            return None
        return self.SAMPLE_RATE / best_lag

    def median_hz(self) -> Optional[float]:
        return round(median(self.pitches), 1) if len(self.pitches) >= self.MIN_FRAMES else None

    def gender(self) -> Optional[str]:
        hz = self.median_hz()
        if hz is None:
            return None
        if hz <= self.MALE_MAX_HZ:
            return MALE
        if hz >= self.FEMALE_MIN_HZ:
            return FEMALE
        return None


# ==============================================================================
# 4. DECISION
# ==============================================================================

@dataclass
class GenderDecision:
    gender: Optional[str]           # male | female | None
    source: Optional[str]           # SOURCE_* (how it was decided), None when unknown
    relation: Optional[str]         # self, daughter, friend ... as saved for staff
    name_kind: Optional[str]        # male | female | unisex | None, from the name files


def resolve_patient_gender(name: Optional[str], relation: Optional[str] = None) -> GenderDecision:
    """The patient's gender, from the name lists only (clinic rule): a name in MALE_NAMES is male, one in
    FEMALE_NAMES is female, and anything else (unisex or not in the lists) gets NO gender. It is never asked,
    never guessed from the relation, from "he"/"she" or from the voice.

    relation: the agent's relation= value, only parsed so it can be saved for staff (self, daughter, friend ...).
    """
    relation_name, _ = parse_relation(relation)
    name_kind = name_gender(name)
    if name_kind in GENDERS:
        return GenderDecision(name_kind, SOURCE_NAME, relation_name, name_kind)
    return GenderDecision(None, None, relation_name, name_kind)
