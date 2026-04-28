import logging
from pathlib import Path

import requests
from django.conf import settings

from app.vapi_config import resolve_vapi_credentials

logger = logging.getLogger(__name__)

VAPI_URL = "https://api.vapi.ai/call/phone"
ASSISTANT_ID = "464ad621-7606-41ba-a278-02d2dae93e95"  # TODO: add assistant id
PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME = "IPV_PAN_INDIA_CRM_LEADS_MARCH"
FIRST_MESSAGE_TEMPLATE = "Hi {Name}, This is a call from Inflection Point Ventures. Is this a good time to speak for a minute?"
SYSTEM_PROMPT_PLACEHOLDER = "TODO: Add system prompt for PAN INDIA CRM LEADS (March)."
PROMPT_FILENAME = "pan_india_crm_leads_march.md"
PROMPTS_DIR = Path(getattr(settings, "BASE_DIR", Path(__file__).resolve().parents[2])) / "prompts" / "assistants" / "ipv"
KNOWLEDGE_BASE_FILE_ID = "0eddc0d8-203e-4299-88c0-dab5dc62b0d9"
KNOWLEDGE_BASE_NAME = "IPV March Knowledge Base"
KNOWLEDGE_BASE_DESCRIPTION = "Knowledge base documents for IPV March campaign calls."


def _load_prompt_text(filename: str, fallback: str) -> str:
    prompt_path = PROMPTS_DIR / filename
    try:
        text = prompt_path.read_text(encoding="utf-8").strip()
        if text:
            return text
    except FileNotFoundError:
        logger.warning("[ipv-pan-india-march] Prompt file not found: %s", prompt_path)
    except Exception as exc:
        logger.warning("[ipv-pan-india-march] Failed reading prompt file %s: %s", prompt_path, exc)
    return fallback


def _build_system_prompt(name: str | None) -> str:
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


def trigger_pan_india_crm_leads_march_call(customer) -> str | None:
    if not customer:
        return None

    if not ASSISTANT_ID:
        logger.error("[ipv-pan-india-march] Missing assistant ID configuration.")
        return None

    name = customer.get("name") or customer.get("full_name") or ""
    phone_number = customer.get("phone_number")
    email = customer.get("email_id") or customer.get("email")
    system_prompt = _build_system_prompt(name)

    vapi_credentials = resolve_vapi_credentials(ASSISTANT_ID)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[ipv-pan-india-march] Missing VAPI credentials for assistant %s", ASSISTANT_ID)
        return None

    payload = {
        "phoneNumberId": vapi_credentials.phone_number_id,
        "assistantId": ASSISTANT_ID,
        "customer": {
            "number": f"+91{phone_number}" if phone_number and not str(phone_number).startswith("+") else phone_number,
            "name": name,
            "email": email,
        },
        "assistantOverrides": {
            "firstMessage": FIRST_MESSAGE_TEMPLATE.format(Name=name, name=name),
            "metadata": {"campaign": PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME, "lead_id": str(customer.get("id") or "")},
            "model": {
                "provider": "openai",
                "model": "gpt-5.2-chat-latest",
                "maxTokens": 300,
                "messages": [{"role": "system", "content": system_prompt}],
                "tools": [
                    {
                        "type": "query",
                        "knowledgeBases": [
                            {
                                "name": KNOWLEDGE_BASE_NAME,
                                "provider": "google",
                                "description": KNOWLEDGE_BASE_DESCRIPTION,
                                "fileIds": [KNOWLEDGE_BASE_FILE_ID],
                            }
                        ],
                    }
                ],
            },
        },
        "name": PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME,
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
            logger.info("[ipv-pan-india-march] Call triggered for %s (%s) id=%s", name, phone_number, call_id)
            return call_id

        error_text = response.text
        logger.error("[ipv-pan-india-march] Failed to trigger call: %s", error_text)
        
        # Kill Switch Signal: if we hit the limit, tell the dispatcher to stop immediately.
        if "Over Concurrency Limit" in error_text:
            return "ERR_OVER_CONCURRENCY"
        return None
    except Exception as exc:
        logger.error("[ipv-pan-india-march] Error triggering call: %s", exc)
        return None


def fill_pan_india_crm_leads_march_campaign_slots(target: int | None = None) -> int:
    _ = target
    # Queue-only mode: dispatch is controlled by pubsub dashboard seats.
    return 0


def trigger_next_pan_india_crm_leads_march_call(target: int | None = None) -> bool:
    return fill_pan_india_crm_leads_march_campaign_slots(target) > 0
