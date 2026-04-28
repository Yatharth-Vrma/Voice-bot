import json

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.http import HttpResponse

from .agent_registry import resolve_agent_id
from .prompt_selector import build_gemini_model_override
from .views import (
    DARWIX_SAFETY_AGENT_ASSISTANT_ID,
    DARWIX_WELFARE_SURVEY_ASSISTANT_ID,
    _apply_template_to_model_override,
    _build_vapi_assistant_overrides,
    _normalize_company_name,
    _normalize_field,
    _render_template,
    _resolve_first_message,
)


def _coerce_payload(request):
    """
    Accept both form-encoded (like the existing /call endpoint) and JSON payloads.
    Mirrors the same key names used by trigger_call so the frontend can send an
    identical payload.
    """
    if request.POST:
        return request.POST
    try:
        body = request.body.decode() if request.body else ""
        return json.loads(body) if body else {}
    except json.JSONDecodeError:
        return {}


def _get_field(data, key, default=None):
    # Match trigger_call: also look for "amp;"-prefixed keys that can appear in encoded forms
    return data.get(key) or data.get(f"amp;{key}") or default


@csrf_exempt
def web_vapi_session(request):
    """
    Build a Vapi Web SDK start payload using the exact same inputs as the phone
    call trigger (/call). Returns config for the frontend to call vapi.start(...)
    with assistantOverrides aligned to the phone flow.
    """
    if request.method != "POST":
        return JsonResponse({"message": "Send a POST request with the same parameters you use for /call."}, status=400)

    data = _coerce_payload(request)

    voice_id = _get_field(data, "voice_id")
    phone_number = _get_field(data, "to")
    agent_name = _get_field(data, "agent_name")
    email = _get_field(data, "email")
    company_name = _get_field(data, "company")
    language = _get_field(data, "language")
    personality = _get_field(data, "agent_personality")
    agent_gender = _get_field(data, "gender")
    industry = _get_field(data, "industry")
    use_case = _get_field(data, "useCase")

    if not settings.VAPI_PUBLIC_API_KEY:
        return JsonResponse({"error": "VAPI_PUBLIC_API_KEY is not configured"}, status=500)

    agent_id = resolve_agent_id(company_name)
    company_label = company_name or "default"

    is_darwix = _normalize_company_name(company_name) == _normalize_company_name("Darwix.AI")
    is_welfare_survey = (
        is_darwix
        and _normalize_field(industry) == "welfare"
        and _normalize_field(use_case) == "survey agent"
    )
    is_safety_agent = (
        is_darwix
        and _normalize_field(industry) == "manufacturing"
        and _normalize_field(use_case) == "safety agent"
    )
    if is_welfare_survey:
        agent_id = DARWIX_WELFARE_SURVEY_ASSISTANT_ID
    elif is_safety_agent:
        agent_id = DARWIX_SAFETY_AGENT_ASSISTANT_ID

    model_override = None
    if not (is_welfare_survey or is_safety_agent):
        model_override = build_gemini_model_override(
            company_name=company_name,
            industry=industry,
            use_case=use_case,
        )

    dynamic_variables = {
        "agent_name": agent_name,
        "customer_phone": phone_number,
        "agent_id": agent_id,
        "company_name": company_name,
        "email": email,
        "voice_id": voice_id,
        "language": language,
    }
    if personality:
        dynamic_variables["personality"] = personality
    if agent_gender:
        dynamic_variables["agent_gender"] = agent_gender

    first_message = _render_template(_resolve_first_message(company_name, language, industry=industry, use_case=use_case), dynamic_variables)
    if model_override:
        model_override = _apply_template_to_model_override(model_override, dynamic_variables)

    assistant_overrides = _build_vapi_assistant_overrides(
        dynamic_variables=dynamic_variables,
        first_message=first_message,
        language=language,
        voice_id=voice_id,
        model_override=model_override,
    )
    if "artifactPlan" not in assistant_overrides:
        assistant_overrides["artifactPlan"] = {
            "recordingEnabled": True,
            "loggingEnabled": True,
            "pcapEnabled": False,
            "transcriptPlan": {
                "enabled": True,
                "assistantName": agent_name or "Assistant",
                "userName": "Customer",
            },
        }

    customer = {}
    if phone_number:
        customer["number"] = phone_number
    if agent_name:
        customer["name"] = agent_name
    if email:
        customer["email"] = email

    # This payload can be passed directly to vapi.start(...) on the frontend.
    response_payload = {
        "publicApiKey": settings.VAPI_PUBLIC_API_KEY,
        "assistantId": agent_id,
        "assistantOverrides": assistant_overrides,
        "customer": customer,
        "metadata": {"name": company_label},
    }

    return JsonResponse(response_payload, status=200)


def web_vapi_tester(request):
    """
    Simple test page to exercise the Web SDK with the exact same parameters
    used by the phone-call flow.
    """
    return render(request, "vapi_web_test.html")


_SDK_CACHE = {"body": None, "etag": None}


def _fetch_vapi_sdk():
    """
    Fetch the UMD bundle server-side so the browser can load it locally.
    """
    if _SDK_CACHE["body"]:
        return _SDK_CACHE["body"]

    # 1) Prefer local vendored copies (widget or sdk) to avoid network dependency.
    for fname in ("vapi_widget.js", "vapi_sdk.js"):
        local_path = Path(settings.BASE_DIR) / "app" / "static" / fname
        if local_path.exists():
            try:
                body = local_path.read_text(encoding="utf-8")
                _SDK_CACHE["body"] = body
                return body
            except Exception:
                continue

    # 2) Otherwise, attempt network fetch from several CDNs.
    urls = [
        "https://unpkg.com/@vapi-ai/web@0.1.10/dist/index.umd.js",
        "https://unpkg.com/@vapi-ai/web/dist/index.umd.js",
        "https://cdn.jsdelivr.net/npm/@vapi-ai/web@0.1.10/dist/index.umd.js",
        "https://cdn.jsdelivr.net/npm/@vapi-ai/web/dist/index.umd.js",
        "https://cdn.jsdelivr.net/gh/VapiAI/web/dist/index.umd.js",
    ]
    for u in urls:
        try:
            import requests

            resp = requests.get(u, timeout=10)
            if resp.status_code == 200:
                _SDK_CACHE["body"] = resp.text
                return resp.text
        except Exception:
            continue
    return None


@csrf_exempt
def vapi_sdk_proxy(request):
    """
    Serve the Vapi Web SDK UMD bundle locally to avoid client-side CDN issues.
    """
    body = _fetch_vapi_sdk()
    if not body:
        return HttpResponse("/* Failed to load Vapi SDK */", content_type="application/javascript", status=500)
    return HttpResponse(body, content_type="application/javascript")

