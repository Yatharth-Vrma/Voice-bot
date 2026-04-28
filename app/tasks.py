import json

import requests
from django.conf import settings

from .vapi_config import resolve_vapi_credentials

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.models import CallStatus

def _ses_client():
    region = getattr(settings, "SES_REGION", None) or getattr(settings, "REGION_NAME", None) or "ap-south-1"
    return boto3.client(
        "ses",
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name=region
    )

def send_email_via_ses(to_email: str, subject: str, message: str):
    """
    Sends a simple email via AWS SES.
    """
    ses_from = getattr(settings, "SES_FROM", None)
    if not ses_from:
        # Fall back to a generic; set SES_FROM in your .env for production
        ses_from = "noreply@example.com"

    client = _ses_client()
    try:
        client.send_email(
            Source=ses_from,
            Destination={"ToAddresses": [to_email]},
            Message={
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": message, "Charset": "UTF-8"}
                },
            },
        )
        return True, "sent"
    except (BotoCoreError, ClientError) as e:
        return False, f"SES error: {e}"

def _build_callback_overrides(dynamic_variables, language, voice_id):
    overrides = {
        "variableValues": dynamic_variables,
        "metadata": {
            "language": language
        }
    }
    if voice_id:
        overrides["voice"] = {
            "provider": "11labs",
            "voiceId": voice_id
        }
    return overrides


def place_callback_via_vapi(
    to_number: str,
    note: str | None = None,
    agent_id: str | None = None,
    voice_id: str | None = None,
    agent_name: str | None = None,
    language: str | None = None,
    email: str | None = None,
    company_name: str | None = None,   
):
    """
    Triggers an outbound call via Vapi using the configured assistant + Twilio transport.
    """
    vapi_credentials = resolve_vapi_credentials(agent_id)
    api_key = vapi_credentials.api_key
    phone_number_id = vapi_credentials.phone_number_id

    agent_id   = agent_id   or getattr(settings, "DEFAULT_AGENT_ID", None) or "agent_01jxcffpngfsnag8g10636snz3"
    voice_id   = voice_id   or getattr(settings, "DEFAULT_CALLBACK_VOICE_ID", None) or "EIsgvJT3rwoPvRFG6c4n"
    agent_name = agent_name or getattr(settings, "DEFAULT_AGENT_NAME", None) or "Clara"
    language   = language   or getattr(settings, "DEFAULT_AGENT_LANGUAGE", None) or "en"

    if not api_key or not phone_number_id:
        return False, "VAPI_API_KEY or VAPI_PHONE_NUMBER_ID missing in settings"

    dynamic_variables = {
        "customer_phone": to_number,
        "agent_id": agent_id,
        "agent_name": agent_name,
        "company_name": company_name or "",
        "email": email or "",
        "voice_id": voice_id,
        "language": language,
        "note": note or "",
    }

    assistant_overrides = _build_callback_overrides(dynamic_variables, language, voice_id)

    payload = {
        "assistantId": agent_id,
        "phoneNumberId": phone_number_id,
        "assistantOverrides": assistant_overrides,
        "customer": {
            "number": to_number,
            "name": agent_name,
        }
    }
    if email:
        payload["customer"]["email"] = email

    try:
        resp = requests.post(
            "https://api.vapi.ai/call",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            data=json.dumps(payload),
            timeout=30
        )
        if resp.status_code >= 200 and resp.status_code < 300:
            try:
                rj = resp.json()
                conv_id = (
                    rj.get("id")
                    if isinstance(rj, dict)
                    else None
                )
                if not conv_id and isinstance(rj, dict):
                    results = rj.get("results")
                    if isinstance(results, list) and results:
                        first = results[0]
                        if isinstance(first, dict):
                            conv_id = first.get("id")
                if conv_id:
                    CallStatus.objects.create(
                        conversation_id=conv_id,
                        email_id=email or None,
                        company_name=company_name or None,
                        status="in_progress"
                    )
            except Exception:
                pass
            return True, resp.text
        return False, f"Vapi call error {resp.status_code}: {resp.text}"
    except requests.RequestException as e:
        return False, f"HTTP error: {e}"


def execute_task_instance(task):
    """
    Executes a ScheduledTask instance. Returns (success: bool, detail: str).
    Only supports 'schedule_callback' and 'send_email'.
    """
    action = task.action
    data = task.payload or {}

    if action == "schedule_callback":
        to_number = data.get("to_number")
        note = data.get("note")
        if not to_number:
            return False, "to_number missing"
        return place_callback_via_vapi(
            to_number=to_number,
            note=note,
            agent_id=data.get("agent_id"),
            voice_id=data.get("voice_id"),
            agent_name=data.get("agent_name"),
            language=data.get("language"),
            email=data.get("email"),
            company_name=data.get("company_name"),
        )

    if action == "send_email":
        to_email = data.get("to_email")
        subject = data.get("subject")
        message = data.get("message")
        if not to_email or not subject or not message:
            return False, "to_email/subject/message missing"
        return send_email_via_ses(to_email, subject, message)

    if action == "finalize_vapi_call":
        """
        Reliability fallback:
        Some Vapi server webhooks arrive as status-update ended without recordingUrl.
        This task re-triggers our post-call pipeline which fetches artifacts from Vapi.
        """
        call_id = (data.get("call_id") or data.get("callId") or data.get("conversation_id") or "").strip()
        if not call_id:
            return False, "call_id missing"

        # Trigger internal post-call endpoint (csrf_exempt) to fetch artifacts + persist results.
        # This avoids importing heavy webhook code into the scheduler process.
        port = getattr(settings, "PORT", None) or "8000"
        try:
            resp = requests.post(
                f"http://127.0.0.1:{port}/webhook/vapi/post-call/",
                headers={"Content-Type": "application/json"},
                data=json.dumps({"call_id": call_id}),
                timeout=30,
            )
        except Exception as exc:
            # Retry: scheduler will backoff (1,2,4m) by default.
            return False, f"finalize_http_error:{exc}"

        # If the web app says it can't fetch details yet, ask for a short retry.
        if resp.status_code in (502, 504):
            body_lower = (resp.text or "").lower()
            if "retention-window" in body_lower or "retention window" in body_lower or "14 days" in body_lower:
                return True, f"finalize_skipped_retention:{call_id}"
            retry_delay = int(getattr(settings, "VAPI_FINALIZE_RETRY_MINUTES", 1))
            return False, f"retry_in:{retry_delay}"

        if resp.status_code >= 400:
            # Permanent-ish failure, but let scheduler retry a couple times.
            return False, f"finalize_failed:{resp.status_code}:{resp.text[:200]}"

        return True, f"finalized:{call_id}"

    return False, f"Unsupported action: {action}"
