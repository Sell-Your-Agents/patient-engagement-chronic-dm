"""Check a list of names against the agent's name handling (indian_name_matcher.py), offline.

For each name it shows what happens when a caller says "my name is <name>":
  - LISTED   the name is in MALE/FEMALE/UNISEX/SURNAMES (else the matcher cannot help with it)
  - HINT     the private "may be ..." note the agent would get. For a correctly heard name this
             should be empty; anything here means the agent is told the name may be something else.
  - SAVED    what normalize_name saves for the appointment (should equal the name)
  - GENDER   what gender_inference.name_gender gives
  - MISHEARD a few typical phone mishearings of the name, and whether the matcher turns each
             back into the name (in its top 3 guesses)

Usage (from backend/):
    .\\venv\\Scripts\\python.exe -m scripts.test_names names.txt
    .\\venv\\Scripts\\python.exe -m scripts.test_names --names "Mallesh, Yadagiri, Sreeja Kodali"
    .\\venv\\Scripts\\python.exe -m scripts.test_names names.txt --csv results.csv

names.txt: one name per line (a full name is fine); empty lines and lines starting with # are skipped.
No API is called and nothing is saved.
"""
import argparse
import csv
import re
import sys
from typing import List, Tuple

from app.services.agent.gender_inference import name_gender
from app.services.agent.indian_name_matcher import name_matcher, normalize_name

# Spelling swaps that mimic how 8 kHz phone audio blurs Indian names
_SWAPS = [
    ("ee", "i"), ("i", "ee"), ("aa", "a"), ("th", "t"), ("t", "th"), ("v", "w"), ("w", "v"),
    ("sh", "s"), ("s", "sh"), ("ksh", "x"), ("dh", "d"), ("bh", "b"), ("ou", "o"), ("y", "i"),
]


def misheard_variants(word: str, limit: int = 4) -> List[str]:
    """A few plausible mishearings of one word: spelling swaps and a split into two "English" words."""
    w = word.lower()
    out: List[str] = []
    for old, new in _SWAPS:
        if old in w:
            v = w.replace(old, new, 1)
            if v != w and v not in out and not name_matcher.is_known(v):
                out.append(v)
    if len(w) >= 6:
        mid = len(w) // 2
        out.append(f"{w[:mid]} {w[mid:]}")  # "suresh" -> "sur esh"
    return out[:limit]


def check(name: str) -> dict:
    words = re.findall(r"[A-Za-z]+", name)
    listed = [(w, name_matcher.kind_of(w) or "-") for w in words]
    hints = name_matcher.find_misheard_names(f"my name is {name}")
    saved = normalize_name(name)
    recovered: List[Tuple[str, bool, List[str]]] = []
    for w in words:
        if len(w) < 3 or not name_matcher.is_known(w):
            continue  # the matcher can only recover names that are in the lists
        for variant in misheard_variants(w):
            guesses = [n for n, _ in name_matcher.match_name(variant, top_k=3)]
            recovered.append((variant, w.lower() in (g.lower() for g in guesses), guesses))
    problems = []
    if any(kind == "-" for _, kind in listed):
        problems.append("not in lists")
    if hints:
        problems.append("wrong hint")
    if saved.lower() != " ".join(words).lower():
        problems.append("saved differently")
    if any(not ok for _, ok, _ in recovered):
        problems.append("some mishearings not recovered")
    return {
        "name": name,
        "listed": ", ".join(f"{w}={k}" for w, k in listed),
        "hint": "; ".join(f"'{h}' -> {'/'.join(n)}" for h, n in hints),
        "saved": saved,
        "gender": name_gender(name) or "unknown",
        "misheard": "; ".join(f"{v} -> {'OK' if ok else 'MISS ' + ('/'.join(g) or 'none')}" for v, ok, g in recovered),
        "status": "OK" if not problems else "CHECK: " + ", ".join(problems),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", nargs="?", help="text file, one name per line")
    parser.add_argument("--names", help="comma-separated names instead of a file")
    parser.add_argument("--csv", help="also write the results to this CSV file")
    parser.add_argument("--problems", action="store_true", help="print only names that need a look")
    args = parser.parse_args()

    if args.names:
        names = [n.strip() for n in args.names.split(",")]
    elif args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            names = [line.strip() for line in f]
    else:
        parser.error("give a file or --names")
    names = [n for n in names if n and not n.startswith("#")]

    rows = [check(n) for n in names]
    for r in rows:
        if args.problems and r["status"] == "OK":
            continue
        print(f"\n{r['name']}  [{r['status']}]")
        print(f"  listed:   {r['listed']}")
        print(f"  hint:     {r['hint'] or '(none - good)'}")
        print(f"  saved as: {r['saved']}    gender: {r['gender']}")
        if r["misheard"]:
            print(f"  misheard: {r['misheard']}")

    bad = sum(r["status"] != "OK" for r in rows)
    print(f"\n{len(rows)} names, {len(rows) - bad} OK, {bad} to check")
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        print(f"Written to {args.csv}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
