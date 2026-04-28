import json
import logging

import requests

logger = logging.getLogger(__name__)

API_URL = "https://orailap.azurewebsites.net/api/cloud/Dialog"
AUTH_KEY = "xMZD4n7XRxFosg2zVulVMIQiAK"
DEFAULT_NAMESPACE = "41a34ec2_cbd1_4c64_8398_1a502dd3959b"
DEFAULT_LANGUAGE = {"code": "en_US", "policy": "deterministic"}
DEFAULT_IMAGE_LINK = "https://sherpa-service.s3.ap-south-1.amazonaws.com/video/my-company/ipv_script-1.jpeg"
DEFAULT_REGISTRATION_LINK = "https://us02web.zoom.us/webinar/register/1617648394529/WN_W4xT179bSiSykJDHeqfZaQ"
META_IMAGE_LINK = "https://sherpa-service.s3.ap-south-1.amazonaws.com/video/my-company/ipv_image.jpeg"

# Template API config kept in-code (not env/settings).
WHATSAPP_TEMPLATE_API_URL = ""
WHATSAPP_TEMPLATE_API_DOMAIN = ""
WHATSAPP_TEMPLATE_CUSTOMER_ID = "52836"
WHATSAPP_TEMPLATE_BOT_ID = "9dcd4c6dbe8a49f2"
WHATSAPP_TEMPLATE_AUTH_BASIC = ""
WHATSAPP_TEMPLATE_NAMESPACE = "41a34ec2_cbd1_4c64_8398_1a502dd3959b"
WHATSAPP_TEMPLATE_LANGUAGE = "en_US"


def _build_template_api_url() -> str:
    explicit_url = (WHATSAPP_TEMPLATE_API_URL or "").strip()
    if explicit_url:
        return explicit_url.rstrip("/")
    domain = (WHATSAPP_TEMPLATE_API_DOMAIN or "").strip().rstrip("/")
    customer_id = (WHATSAPP_TEMPLATE_CUSTOMER_ID or "").strip()
    bot_id = (WHATSAPP_TEMPLATE_BOT_ID or "").strip()
    if not domain or not customer_id or not bot_id:
        return ""
    return f"{domain}/whatsapp-api/v1.0/customer/{customer_id}/bot/{bot_id}/template"


def send_oraila_message(to_number, recipient_name):
    """
    Sends the original IPV WhatsApp template message using the Oraila API.
    """
    headers = {
        "API-KEY": AUTH_KEY,
        "Content-Type": "application/json",
    }

    payload = {
        "template": {
            "name": "wealthx_register",
            "components": [
                {
                    "type": "header",
                    "parameters": [
                        {
                            "type": "image",
                            "image": {
                                "link": DEFAULT_IMAGE_LINK
                            }
                        }
                    ]
                },
                {
                    "type": "body",
                    "parameters": [
                        {
                            "type": "text",
                            "text": recipient_name or "Friend"
                        },
                        {
                            "type": "text",
                            "text": DEFAULT_REGISTRATION_LINK
                        }
                    ]
                }
            ],
            "language": DEFAULT_LANGUAGE,
            "namespace": DEFAULT_NAMESPACE
        },
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "template"
    }

    try:
        print(f"DEBUG: Sending Oraila message to {to_number} with name: {recipient_name}")
        response = requests.post(API_URL, headers=headers, json=payload)
        print(f"DEBUG: Oraila Response Status: {response.status_code}")
        print(f"DEBUG: Oraila Response Text: {response.text}")
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        logger.error(f"Error sending Oraila message: {e}")
        print(f"DEBUG: Error sending Oraila message: {e}")
        try:
            if "response" in locals() and response is not None:
                print(f"DEBUG: Response content: {response.text}")
        except Exception:
            pass
        return None


def send_ipv_meta_template(phone_number: str, recipient_name: str, registration_link: str | None = None):
    """
    Sends the IPV Meta WhatsApp template (events_9dec) with the provided name.
    """
    headers = {
        "API-KEY": AUTH_KEY,
        "Content-Type": "application/json",
    }
    reg_link = registration_link or DEFAULT_REGISTRATION_LINK

    payload = {
        "template": {
            "namespace": DEFAULT_NAMESPACE,
            "name": "wealthx_chat",
            "components": [
                {
                    "type": "header",
                    "parameters": [
                        {
                            "type": "image",
                            "image": {
                                "link": META_IMAGE_LINK
                            }
                        }
                    ]
                },
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": recipient_name or "Friend"},
                        {"type": "text", "text": reg_link},
                    ]
                }
            ],
            "language": DEFAULT_LANGUAGE,
        },
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "template",
    }

    try:
        print(f"DEBUG: Sending IPV Meta template to {phone_number} with name: {recipient_name}")
        response = requests.post(API_URL, headers=headers, json=payload)
        print(f"DEBUG: IPV Meta Response Status: {response.status_code}")
        print(f"DEBUG: IPV Meta Response Text: {response.text}")
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as exc:
        logger.error(f"Error sending IPV Meta message: {exc}")
        try:
            if "response" in locals() and response is not None:
                print(f"DEBUG: Response content: {response.text}")
        except Exception:
            pass
        return None


def send_whatsapp_template_message(
    *,
    phone_number: str,
    template_name: str,
    parameter_1: str,
    parameter_2: str,
    namespace: str | None = None,
    language_code: str | None = None,
):
    """
    Sends WhatsApp template via configured template API endpoint.
    """
    url = _build_template_api_url()
    auth_basic = (WHATSAPP_TEMPLATE_AUTH_BASIC or "").strip()
    resolved_namespace = namespace or WHATSAPP_TEMPLATE_NAMESPACE or DEFAULT_NAMESPACE
    resolved_language = language_code or WHATSAPP_TEMPLATE_LANGUAGE or "en_US"

    # Preferred route: Basic-auth template endpoint.
    if url and auth_basic:
        if auth_basic.lower().startswith("basic "):
            auth_basic = auth_basic[6:].strip()

        headers = {
            "Authorization": f"Basic {auth_basic}",
            "Content-Type": "application/json",
        }
        payload = {
            "payload": {
                "name": template_name,
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": parameter_1 or ""},
                            {"type": "text", "text": parameter_2 or ""},
                        ],
                    }
                ],
                "language": {"code": resolved_language, "policy": "deterministic"},
                "namespace": resolved_namespace,
            },
            "phoneNumber": phone_number,
        }

        try:
            response = requests.post(url, headers=headers, json=payload, timeout=30)
            response.raise_for_status()
            logger.info("[whatsapp-template] sent via template-api template=%s to=%s", template_name, phone_number)
            return response.json()
        except requests.exceptions.RequestException as exc:
            logger.error("[whatsapp-template] template-api failed template=%s to=%s error=%s", template_name, phone_number, exc)
            try:
                if "response" in locals() and response is not None:
                    logger.error("[whatsapp-template] template-api response body: %s", response.text)
            except Exception:
                pass
            return None

    # Fallback route: existing Oraila integration already present in this repo.
    logger.info(
        "[whatsapp-template] template-api config missing; using Oraila fallback "
        "for template=%s to=%s",
        template_name,
        phone_number,
    )
    headers = {
        "API-KEY": AUTH_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "template": {
            "namespace": resolved_namespace,
            "name": template_name,
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": parameter_1 or ""},
                        {"type": "text", "text": parameter_2 or ""},
                    ],
                }
            ],
            "language": {"code": resolved_language, "policy": "deterministic"},
        },
        "messaging_product": "whatsapp",
        "to": phone_number,
        "type": "template",
    }
    try:
        response = requests.post(API_URL, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        logger.info("[whatsapp-template] sent via Oraila fallback template=%s to=%s", template_name, phone_number)
        return response.json()
    except requests.exceptions.RequestException as exc:
        logger.error("[whatsapp-template] Oraila fallback failed template=%s to=%s error=%s", template_name, phone_number, exc)
        try:
            if "response" in locals() and response is not None:
                logger.error("[whatsapp-template] Oraila response body: %s", response.text)
        except Exception:
            pass
        return None
