"""Point the clinic's Plivo number at this backend (run again whenever API_BASE_URL changes).

    .\\venv\\Scripts\\python.exe -m scripts.plivo_setup           # create/update the app and link the number
    .\\venv\\Scripts\\python.exe -m scripts.plivo_setup --check   # only show what Plivo has now

It creates (or updates) a Plivo XML Application named PLIVO_APP_NAME with
    Answer URL  POST {API_BASE_URL}/plivo/clinic/inbound
    Hangup URL  POST {API_BASE_URL}/plivo/clinic/hangup
and assigns PLIVO_PHONE_NUMBER to it. It also creates (once) the Plivo endpoint the "Call the Agent"
page logs in as, attaches it to the same application, and writes PLIVO_BROWSER_ENDPOINT to backend/.env.
Uses PLIVO_AUTH_ID / PLIVO_AUTH_TOKEN from backend/.env.
"""
import argparse
import re
import secrets
import sys
from pathlib import Path

import plivo

from app.config import get_settings

APP_NAME = "six-sigma-clinic-agent"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only print the current Plivo setup")
    args = parser.parse_args()

    s = get_settings()
    missing = [n for n, v in (("PLIVO_AUTH_ID", s.plivo_auth_id), ("PLIVO_AUTH_TOKEN", s.plivo_auth_token),
                              ("PLIVO_PHONE_NUMBER", s.plivo_phone_number)) if not v]
    if missing:
        print(f"Missing in backend/.env: {', '.join(missing)}")
        return 1
    base = s.api_base_url.rstrip("/")
    if not base.startswith("https://"):
        print(f"API_BASE_URL must be a public https URL Plivo can reach (now: {base})")
        return 1

    answer_url = f"{base}/plivo/clinic/inbound"
    hangup_url = f"{base}/plivo/clinic/hangup"
    number = re.sub(r"\D", "", s.plivo_phone_number)
    client = plivo.RestClient(s.plivo_auth_id, s.plivo_auth_token)

    apps = [a for a in client.applications.list(app_name=APP_NAME, limit=20) if a.app_name == APP_NAME]
    app = apps[0] if apps else None
    current = client.numbers.get(number)
    print(f"Number  {number}: application = {getattr(current, 'application', None) or '(none)'}")
    print(f"App     {APP_NAME}: " + (f"{app.app_id}\n          answer = {app.answer_url}\n          hangup = {app.hangup_url}" if app else "(not created yet)"))
    if args.check:
        return 0

    if app:
        client.applications.update(app.app_id, answer_url=answer_url, answer_method="POST",
                                   hangup_url=hangup_url, hangup_method="POST")
        app_id = app.app_id
        print(f"Updated application {app_id}")
    else:
        created = client.applications.create(APP_NAME, answer_url=answer_url, answer_method="POST",
                                             hangup_url=hangup_url, hangup_method="POST")
        app_id = created.app_id
        print(f"Created application {app_id}")
    client.numbers.update(number, app_id=app_id)
    print(f"Linked {number} -> {APP_NAME}\n  Answer URL: {answer_url}\n  Hangup URL: {hangup_url}")
    _browser_endpoint(client, s.plivo_browser_endpoint, app_id)
    return 0


ENDPOINT_ALIAS = "six-sigma-clinic-browser"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


# Plivo appends 18 digits to the username we ask for, and a username used in a browser login token must be
# at most 25 characters (letters/digits, starting with a letter): so ask for a short one
ENDPOINT_BASE_NAME = "ssweb"
MAX_TOKEN_USERNAME = 25


def _usable(username: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,24}", username or ""))


def _browser_endpoint(client, configured: str, app_id: str) -> None:
    """The endpoint the "Call the Agent" page logs in as; created once, always attached to the clinic app."""
    endpoints = list(client.endpoints.list(limit=20))
    found = next((e for e in endpoints if configured and e.username == configured), None)
    found = found or next((e for e in endpoints if getattr(e, "alias", "") == ENDPOINT_ALIAS), None)
    if found and not _usable(found.username):
        # Made by an earlier version of this script: its name is too long for token login, replace it
        print(f"Browser endpoint {found.username} has a name longer than {MAX_TOKEN_USERNAME} characters; replacing it")
        client.endpoints.delete(found.endpoint_id)
        found = None
    if found:
        client.endpoints.update(found.endpoint_id, app_id=app_id)
        username = found.username
        print(f"Browser endpoint {username} attached to {APP_NAME}")
    else:
        # The password is never used (the browser logs in with a short-lived token), so make it random
        created = client.endpoints.create(ENDPOINT_BASE_NAME, secrets.token_urlsafe(18), ENDPOINT_ALIAS, app_id=app_id)
        username = created.username
        print(f"Created browser endpoint {username}")
        if not _usable(username):
            print(f"WARNING: Plivo named it {username} ({len(username)} characters); browser login needs <= {MAX_TOKEN_USERNAME}.")
    for key, value in (("PLIVO_BROWSER_ENDPOINT", username), ("PLIVO_APP_ID", app_id)):
        if _write_env(key, value):
            print(f"Saved {key}={value} in backend/.env (restart the backend to use it)")


def _write_env(key: str, value: str) -> bool:
    """Set KEY=value in backend/.env (one line; duplicates removed). True if the file changed."""
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    line = f"{key}={value}"
    pattern = re.compile(rf"^[ \t]*{key}[ \t]*=.*$", re.IGNORECASE | re.MULTILINE)
    matches = list(pattern.finditer(text))
    if len(matches) == 1 and matches[0].group(0).strip() == line:
        return False
    if matches:
        first = matches[0]
        # Later copies of the key are removed together with their line break
        duplicate = re.compile(rf"^[ \t]*{key}[ \t]*=.*\n?", re.IGNORECASE | re.MULTILINE)
        new = text[:first.start()] + line + duplicate.sub("", text[first.end():])
    else:
        new = text.rstrip("\r\n") + f"\n{line}\n"
    ENV_FILE.write_text(new, encoding="utf-8")
    return True


if __name__ == "__main__":
    sys.exit(main())
