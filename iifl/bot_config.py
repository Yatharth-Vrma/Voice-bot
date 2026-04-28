from __future__ import annotations

import logging
from pathlib import Path

import requests
from django.conf import settings

from app.vapi_config import resolve_vapi_credentials
from .assistant_id import IIFL_ASSISTANT_ID

logger = logging.getLogger(__name__)

VAPI_URL = "https://api.vapi.ai/call/phone"
CAMPAIGN_NAME = "IIFL_GOLD_LOAN"
FIRST_MESSAGE_TEMPLATE = "Namaste, mai Aisha bol रही hu I-I-F-L Finance se. Kya meri baat {name} se ho rahi hai ?"
PROMPT_FILENAME = "system_prompt.txt"
PROMPTS_DIR = Path(getattr(settings, "BASE_DIR", Path(__file__).resolve().parents[1])) / "iifl"
SYSTEM_PROMPT_PLACEHOLDER = "IIFL Gold Loan site visit campaign system prompt — to be filled in"


# Configuration coming from the campaign JSON provided by the user
VOICE_SETTINGS = {
    "model": "eleven_turbo_v2_5",
    "voiceId": "fQEqJsnpzJUQ4SAIIyWT",
    "provider": "11labs",
    "stability": 0.4,
    "similarityBoost": 0.75,
}

TRANSCRIBER_SETTINGS = {
    "provider": "deepgram",
    "model": "nova-3",
    "language": "multi",
    "numerals": False,
    "confidenceThreshold": 0.4,
}

MODEL_SETTINGS = {
    "provider": "openai",
    "model": "gpt-5.2-chat-latest",
    "maxTokens": 350,
    "temperature": 0.4,
}

ANALYSIS_PLAN = {
    "summaryPlan": {
        "enabled": True,
    },
    "successEvaluationPlan": {
        "enabled": True,
    },
}

VOICEMAIL_DETECTION = {
    "provider": "vapi",
    "backoffPlan": {
        "maxRetries": 6,
        "startAtSeconds": 5,
        "frequencySeconds": 5,
    },
    "beepMaxAwaitSeconds": 0,
}

START_SPEAKING_PLAN = {
    "transcriptionEndpointingPlan": {
        "onPunctuationSeconds": 0.4,
        "onNoPunctuationSeconds": 0.8,
    },
}

KNOWLEDGE_BASE = {
    "provider": "google",
    "fileIds": [
        "011852c7-f0d6-405e-84d1-7ff9b420d902",
    ],
}


def _load_prompt_text(filename: str, fallback: str) -> str:
    prompt_path = PROMPTS_DIR / filename
    try:
        text = prompt_path.read_text(encoding="utf-8").strip()
        if text:
            return text
    except FileNotFoundError:
        logger.warning("[iifl] Prompt file not found: %s", prompt_path)
    except Exception as exc:
        logger.warning("[iifl] Failed reading prompt file %s: %s", prompt_path, exc)
    return fallback


def _build_system_prompt(name: str | None = None) -> str:
    text = _load_prompt_text(PROMPT_FILENAME, SYSTEM_PROMPT_PLACEHOLDER)
    if name:
        text = text.replace("{{name}}", str(name)).replace("{{Name}}", str(name))
    return text


def _extract_call_id(resp_data):
    if isinstance(resp_data, dict):
        if resp_data.get("id"):
            return resp_data["id"]
        results = resp_data.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict):
                return first.get("id")
    return None


def trigger_iifl_call(customer) -> str | None:
    if not customer:
        return None

    if not IIFL_ASSISTANT_ID or IIFL_ASSISTANT_ID == "PLACEHOLDER":
        logger.error("[iifl] Missing IIFL assistant ID configuration.")
        return None

    name = customer.get("name") or customer.get("full_name") or ""
    phone_number = customer.get("phone_number")
    email = customer.get("email_id") or customer.get("email")
    system_prompt = _build_system_prompt(name)

    vapi_credentials = resolve_vapi_credentials(IIFL_ASSISTANT_ID)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[iifl] Missing VAPI credentials for assistant %s", IIFL_ASSISTANT_ID)
        return None

    payload = {
        "phoneNumberId": vapi_credentials.phone_number_id,
        "assistantId": IIFL_ASSISTANT_ID,
        "customer": {
            "number": f"+91{phone_number}" if phone_number and not str(phone_number).startswith("+") else phone_number,
            "name": name,
            "email": email,
        },
        "assistantOverrides": {
            "firstMessage": FIRST_MESSAGE_TEMPLATE.format(name=name),
            "voicemailMessage": "Please call back when you're available.",
            "endCallFunctionEnabled": True,
            "endCallMessage": "Goodbye.",
            "metadata": {
                "campaign": CAMPAIGN_NAME,
                "lead_id": str(customer.get("id") or ""),
            },
            # Voice / TTS overrides
            "voice": VOICE_SETTINGS,
            # Transcriber settings for the call
            "transcriber": TRANSCRIBER_SETTINGS,
            "model": {
                **MODEL_SETTINGS,
                "knowledgeBase": KNOWLEDGE_BASE,
                "messages": [{"role": "system", "content": system_prompt}],
            },
            "analysisPlan": ANALYSIS_PLAN,
            "voicemailDetection": VOICEMAIL_DETECTION,
            "backgroundDenoisingEnabled": True,
            "artifactPlan": {
                "recordingFormat": "mp3",
            },
            "startSpeakingPlan": START_SPEAKING_PLAN,
        },
        "name": CAMPAIGN_NAME,
    }

    headers = {
        "Authorization": f"Bearer {vapi_credentials.api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = requests.post(VAPI_URL, json=payload, headers=headers, timeout=30)
        resp_json = None
        try:
            resp_json = response.json()
        except Exception:
            resp_json = None

        if response.status_code == 201:
            call_id = _extract_call_id(resp_json)
            logger.info("[iifl] Call triggered for %s (%s) id=%s", name, phone_number, call_id)
            return call_id

        error_text = response.text
        logger.error("[iifl] Failed to trigger call: %s", error_text)
        if "Over Concurrency Limit" in error_text:
            return "ERR_OVER_CONCURRENCY"
        return None
    except Exception as exc:
        logger.error("[iifl] Error triggering call: %s", exc)
        return None


def fill_iifl_campaign_slots(target: int | None = None) -> int:
    _ = target
    return 0


def trigger_next_iifl_call(target: int | None = None) -> bool:
    return fill_iifl_campaign_slots(target) > 0
