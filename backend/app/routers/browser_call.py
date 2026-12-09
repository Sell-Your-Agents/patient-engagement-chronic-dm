"""Browser calling: logged-in staff phone the agent from the "Call the Agent" page.

"Real call" goes through the phone provider (BROWSER_CALL_PROVIDER, default plivo), so the call takes
exactly the same path as a patient dialling the clinic number: transfers and provider recordings work.

Plivo (Plivo Browser SDK): the browser logs in as the Plivo endpoint PLIVO_BROWSER_ENDPOINT with a
short-lived access token from POST /api/browser-call/token, and dials the clinic number. The endpoint
belongs to the clinic's Plivo application, so the call hits {API_BASE_URL}/plivo/clinic/inbound.
`python -m scripts.plivo_setup` creates the application, the endpoint and writes PLIVO_BROWSER_ENDPOINT.

Twilio (Twilio Voice SDK, kept for switching back; needs the twilio package):
1. Account > API keys & tokens > Create API key (Standard)  -> TWILIO_API_KEY_SID, TWILIO_API_KEY_SECRET
2. Voice > TwiML Apps > Voice Request URL POST {API_BASE_URL}/twilio/clinic/inbound,
   Status Callback URL POST {API_BASE_URL}/twilio/clinic/status   -> TWILIO_TWIML_APP_SID
"""
import logging
import re
import time

from fastapi import APIRouter, Depends, HTTPException

from app.auth.deps import get_current_user
from app.config import get_settings
from app.models.user import User

logger = logging.getLogger(__name__)
settings = get_settings()
router = APIRouter(prefix="/api/browser-call", tags=["browser-call"])

TOKEN_TTL_SECONDS = 3600


def provider() -> str:
    return "twilio" if settings.browser_call_provider.strip().lower() == "twilio" else "plivo"


def _missing_settings() -> list:
    if provider() == "plivo":
        names = {
            "PLIVO_AUTH_ID": settings.plivo_auth_id,
            "PLIVO_AUTH_TOKEN": settings.plivo_auth_token,
            "PLIVO_PHONE_NUMBER": settings.plivo_phone_number,
            "PLIVO_BROWSER_ENDPOINT": settings.plivo_browser_endpoint,
        }
    else:
        names = {
            "TWILIO_ACCOUNT_SID": settings.twilio_account_sid,
            "TWILIO_AUTH_TOKEN": settings.twilio_auth_token,
            "TWILIO_API_KEY_SID": settings.twilio_api_key_sid,
            "TWILIO_API_KEY_SECRET": settings.twilio_api_key_secret,
            "TWILIO_TWIML_APP_SID": settings.twilio_twiml_app_sid,
        }
    missing = [name for name, value in names.items() if not value]
    endpoint = settings.plivo_browser_endpoint.strip()
    if provider() == "plivo" and endpoint and not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,24}", endpoint):
        # Plivo refuses browser login (INVALID_ACCESS_TOKEN) for longer names; plivo_setup replaces the endpoint
        missing.append("PLIVO_BROWSER_ENDPOINT (must be at most 25 letters/digits: run python -m scripts.plivo_setup)")
    return missing


def browser_calling_configured() -> bool:
    return not _missing_settings()


def _direct_missing() -> list:
    """Keys the direct (practice) browser test needs: the AI, speech-to-text and voice services."""
    names = {
        "ANTHROPIC_API_KEY": settings.anthropic_api_key,
        "DEEPGRAM_API_KEY": settings.deepgram_api_key,
        "SARVAM_API_KEY": settings.sarvam_api_key,
    }
    return [name for name, value in names.items() if not value]


@router.get("/status")
async def status(_: User = Depends(get_current_user)):
    """What each way of calling the agent needs, and the URLs to put in the provider's console."""
    base = settings.api_base_url.rstrip("/")
    plivo = provider() == "plivo"
    return {
        "direct_ready": not _direct_missing(),
        "direct_missing": _direct_missing(),
        "inbound_number": settings.clinic_inbound_number or (settings.plivo_phone_number if plivo else ""),
        "provider": provider(),
        "configured": browser_calling_configured(),
        "missing": _missing_settings(),
        "voice_url": f"{base}/plivo/clinic/inbound" if plivo else f"{base}/twilio/clinic/inbound",
        "status_url": f"{base}/plivo/clinic/hangup" if plivo else f"{base}/twilio/clinic/status",
        "recording_default": settings.call_recording_enabled,
        "agent_name": settings.clinic_agent_name,
        "clinic_name": settings.clinic_name,
    }


async def _plivo_access_token() -> str:
    """A Plivo Browser SDK access token for the clinic endpoint, issued by Plivo's JWT API.

    Plivo issues it (rather than us signing one) so its format is always what the SDK and Plivo's servers
    expect: permissions go in a "per" claim. (plivo.utils.jwt.AccessToken in the Python SDK still writes
    the old "grants" claim, which Plivo rejects at login.) Outgoing only: nothing can ring the browser.
    """
    import httpx

    auth_id, auth_token = settings.plivo_auth_id.strip(), settings.plivo_auth_token.strip()
    body = {
        "iss": auth_id,
        "sub": settings.plivo_browser_endpoint,
        "per": {"voice": {"incoming_allow": False, "outgoing_allow": True}},
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    if settings.plivo_app_id:
        # The application that answers the browser's calls (the same one as the clinic number)
        body["app"] = settings.plivo_app_id.strip()
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            response = await http.post(
                f"https://api.plivo.com/v1/Account/{auth_id}/JWT/Token/", json=body, auth=(auth_id, auth_token)
            )
        data = response.json()
    except Exception as exc:
        logger.error(f"Plivo token request failed: {exc}")
        raise HTTPException(status_code=502, detail="Could not reach Plivo to start the call. Try again.")
    if response.status_code >= 300 or not data.get("token"):
        logger.error(f"Plivo refused the browser token ({response.status_code}): {data}")
        raise HTTPException(status_code=502, detail=f"Plivo refused the call login: {data.get('error') or data}")
    return data["token"]


@router.post("/token")
async def token(user: User = Depends(get_current_user)):
    """Short-lived token that lets this browser place one kind of call: to the clinic agent."""
    if not browser_calling_configured():
        raise HTTPException(
            status_code=503,
            detail="Browser calling is not set up yet. Missing in backend/.env: " + ", ".join(_missing_settings()),
        )
    if provider() == "plivo":
        return {
            "provider": "plivo",
            "token": await _plivo_access_token(),
            "identity": settings.plivo_browser_endpoint,
            # What the browser dials; any destination reaches the agent (the endpoint's application answers)
            "dial": re.sub(r"\D", "", settings.plivo_phone_number),
        }

    from twilio.jwt.access_token import AccessToken
    from twilio.jwt.access_token.grants import VoiceGrant

    identity = f"staff-{user.id}"
    access = AccessToken(
        settings.twilio_account_sid,
        settings.twilio_api_key_sid,
        settings.twilio_api_key_secret,
        identity=identity,
        ttl=TOKEN_TTL_SECONDS,
    )
    access.add_grant(VoiceGrant(outgoing_application_sid=settings.twilio_twiml_app_sid, incoming_allow=False))
    jwt = access.to_jwt()
    return {"provider": "twilio", "token": jwt.decode() if isinstance(jwt, bytes) else jwt, "identity": identity}
