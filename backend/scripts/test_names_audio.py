"""Audio test of patient names: does speech-to-text hear each name, and does the name matcher fix it if not?

For every name (and language) it runs the same path as a live phone call, without placing a call:
  1. "My name is <name>." is spoken by the agent's own text-to-speech (Plivo), as 8 kHz mu-law phone audio
  2. the audio is streamed in real time to Deepgram with the live call's settings (stt_service.DeepgramStream,
     including the STT_KEYTERMS name boost)
  3. the transcript goes through the misheard-name matcher (indian_name_matcher.py), as after "what is the
     patient's name?" in a call

Result per name:
  HEARD RIGHT   every word of the name is in the transcript
  FIXED BY HINT a word was misheard, and the agent's private NAME CHECK hint suggests the right name
  SPELLING      every word sounds right but one is spelled differently ("Sindhura" for Sindhoora): the agent
                says it right, staff would see the other spelling unless the agent picks the listed one
  WRONG         a word was misheard and no hint gives the right name (the caller has to correct the agent)
  NO TEXT       Deepgram returned nothing

Hindi and Telugu calls are transcribed in Devanagari / Telugu script, where the matcher does not apply. On a
live call the agent model writes the confirmed name in English letters for the booking; this test does the
same with the live model (LIVE_MODEL, ANTHROPIC_API_KEY) and judges that English spelling. --no-llm skips it.

Usage (from backend/; uses DEEPGRAM_API_KEY and the Plivo keys in .env, a few seconds of audio per name):
    .\\venv\\Scripts\\python.exe -m scripts.test_names_audio names.txt
    .\\venv\\Scripts\\python.exe -m scripts.test_names_audio names.txt --langs en,hi,te --csv audio_results.csv
    .\\venv\\Scripts\\python.exe -m scripts.test_names_audio --names "Karthik Reddy, Jignesh Mehta"

The voice is synthetic, so this is a screen, not proof: confirm the hard names with real callers.
"""
import argparse
import asyncio
import csv
import logging
import re
import sys
import time
from typing import List, Optional

from anthropic import AsyncAnthropic

from app.config import get_settings
from app.services.agent.claude_service import LIVE_MODEL
from app.services.agent.indian_name_matcher import _spelling_key, name_matcher, normalize_name
from app.services.voice.plivo_tts_service import PlivoTTSService
from app.services.voice.stt_service import DeepgramStream

# Language -> (IVR digit used by TTS and STT, sentence the "caller" says)
LANGUAGES = {
    "en": ("3", "My name is {name}."),
    "hi": ("2", "मेरा नाम {name} है।"),
    "te": ("1", "నా పేరు {name}."),
}
FRAME = 160            # 20 ms of 8 kHz mu-law, as a phone line sends it
SILENCE = b"\xff" * FRAME
TAIL_SILENCE_S = 2.5   # silence after the sentence, so Deepgram ends the turn
WAIT_FINAL_S = 4.0     # extra time to wait for the final transcript


async def transcribe(audio: bytes, digit: str) -> str:
    """Stream the audio to Deepgram in real time like a live call; return the caller's final turn text."""
    finals: List[str] = []

    async def on_transcript(text: str, is_final: bool = False) -> None:
        if is_final and text:
            finals.append(text)

    stt = DeepgramStream(on_transcript=on_transcript, selected_digit=digit)
    await stt.start()
    try:
        start = time.monotonic()
        frames = [audio[i:i + FRAME] for i in range(0, len(audio), FRAME)]
        frames += [SILENCE] * int(TAIL_SILENCE_S / 0.02)
        for n, frame in enumerate(frames):
            await stt.send_audio(frame)
            delay = start + (n + 1) * 0.02 - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
        deadline = time.monotonic() + WAIT_FINAL_S
        while not finals and time.monotonic() < deadline:
            await stt.send_audio(SILENCE)
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.3)  # a Flux EndOfTurn may follow an EagerEndOfTurn with corrected text
    finally:
        await stt.stop()
    return finals[-1] if finals else ""


TO_ENGLISH_PROMPT = (
    "On a phone call to an Indian clinic the caller said (speech-to-text): \"{heard}\"\n"
    "Write the patient's name exactly as said, in English letters, spelled the usual Indian way. "
    "Reply with the name only."
)


async def to_english(client: AsyncAnthropic, heard: str) -> str:
    """The name in English letters, as the agent model would write it in the booking token."""
    reply = await client.messages.create(
        model=LIVE_MODEL, max_tokens=40,
        messages=[{"role": "user", "content": TO_ENGLISH_PROMPT.format(heard=heard)}],
    )
    return "".join(b.text for b in reply.content if b.type == "text").strip()


def judge(name: str, heard: str, hints_apply: bool = True) -> dict:
    """hints_apply=False for Hindi/Telugu: on a live call the matcher never sees their English spelling."""
    expected = [w.lower() for w in re.findall(r"[A-Za-z]+", name)]
    if not heard:
        return {"result": "NO TEXT", "missed": "", "hint": ""}
    words = re.findall(r"[a-z]+", heard.lower())
    tokens, joined = set(words), "".join(words)
    missed = [w for w in expected if w not in tokens and not (len(w) > 3 and w in joined)]
    hints = name_matcher.find_misheard_names(heard) if hints_apply else []
    hint_text = "; ".join(f"'{h}' -> {'/'.join(n)}" for h, n in hints)
    if not missed:
        return {"result": "HEARD RIGHT", "missed": "", "hint": hint_text}
    suggested = {n.lower() for _, names in hints for n in names}
    if all(w in suggested for w in missed):
        return {"result": "FIXED BY HINT", "missed": " ".join(missed), "hint": hint_text}
    keys = {_spelling_key(w) for w in words}
    if all(_spelling_key(w) in keys for w in missed):
        return {"result": "SPELLING", "missed": " ".join(missed), "hint": hint_text}
    return {"result": "WRONG", "missed": " ".join(missed), "hint": hint_text}


async def run_one(name: str, lang: str, sem: asyncio.Semaphore, client: Optional[AsyncAnthropic]) -> dict:
    digit, sentence = LANGUAGES[lang]
    row = {"name": name, "lang": lang, "heard": "", "english": "", "result": "", "missed": "", "hint": "",
           "saved_if_heard": "", "error": ""}
    async with sem:
        tts = PlivoTTSService()
        try:
            audio = await tts.text_to_speech(sentence.format(name=name), digit)
            row["heard"] = await transcribe(audio, digit)
            if row["heard"] and not re.search(r"[A-Za-z]", row["heard"]):
                if client is None:
                    row["result"] = "NATIVE SCRIPT"
                else:
                    row["english"] = await to_english(client, row["heard"])
                    row.update(judge(name, row["english"], hints_apply=False))
                    row["saved_if_heard"] = normalize_name(row["english"])
            else:
                row.update(judge(name, row["heard"]))
                heard_name = re.sub(r"(?i)^.*?\bname is\b", "", row["heard"])
                row["saved_if_heard"] = normalize_name(heard_name)
        except Exception as exc:
            row["result"], row["error"] = "ERROR", str(exc)[:200]
        finally:
            await tts.close()
    mark = {"HEARD RIGHT": "ok ", "FIXED BY HINT": "fix", "SPELLING": "spl", "WRONG": "BAD"}.get(row["result"], "?? ")
    print(f"  [{mark}] {lang} {name:28} heard: {row['heard'] or row['error']}"
          + (f"  -> {row['english']}" if row["english"] else "")
          + (f"   hint: {row['hint']}" if row["hint"] else ""), flush=True)
    return row


async def main_async(names: List[str], langs: List[str], concurrency: int, csv_path: Optional[str],
                     use_llm: bool) -> None:
    sem = asyncio.Semaphore(concurrency)
    client = AsyncAnthropic(api_key=get_settings().anthropic_api_key) if use_llm else None
    print(f"Testing {len(names)} names x {len(langs)} language(s), {concurrency} at a time ...")
    rows = await asyncio.gather(*(run_one(n, lang, sem, client) for lang in langs for n in names))

    print("\nSUMMARY")
    for lang in langs:
        part = [r for r in rows if r["lang"] == lang]
        counts = {k: sum(r["result"] == k for r in part)
                  for k in ("HEARD RIGHT", "FIXED BY HINT", "SPELLING", "WRONG", "NO TEXT", "NATIVE SCRIPT", "ERROR")}
        print(f"  {lang}: " + ", ".join(f"{k.lower()} {v}" for k, v in counts.items() if v))
        for r in part:
            if r["result"] in ("WRONG", "SPELLING", "NO TEXT", "ERROR"):
                shown = r["heard"] + (f" -> {r['english']}" if r["english"] else "") or r["error"]
                print(f"      {r['result']:8} {r['name']:28} heard '{shown}'  (missed: {r['missed']})")
    if csv_path:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nWritten to {csv_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", help="text file, one name per line (# lines skipped)")
    parser.add_argument("--names", help="comma-separated names instead of a file")
    parser.add_argument("--langs", default="en", help="comma-separated: en, hi, te (default en)")
    parser.add_argument("--concurrency", type=int, default=4, help="names tested at the same time (default 4)")
    parser.add_argument("--csv", help="write all results to this CSV file")
    parser.add_argument("--no-llm", action="store_true", help="do not convert Hindi/Telugu transcripts to English")
    args = parser.parse_args()

    if args.names:
        names = [n.strip() for n in args.names.split(",")]
    elif args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            names = [line.strip() for line in f]
    else:
        parser.error("give a file or --names")
    names = [n for n in names if n and not n.startswith("#")]
    langs = [lang.strip() for lang in args.langs.split(",") if lang.strip()]
    unknown = [lang for lang in langs if lang not in LANGUAGES]
    if unknown:
        parser.error(f"unknown language(s): {', '.join(unknown)}")

    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main_async(names, langs, max(1, args.concurrency), args.csv, not args.no_llm))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
