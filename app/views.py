# voice_app/views.py
import csv
import io
import json
import math
import re
import textwrap
import threading
from functools import lru_cache
from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import quote
from typing import Any
from django.http import FileResponse, JsonResponse, HttpResponse, HttpResponseRedirect, HttpResponseNotFound
from django.views.decorators.csrf import csrf_exempt
from django_twilio.decorators import twilio_view
import requests
from twilio.twiml.voice_response import VoiceResponse, Connect, Stream
from django.db.models import F
from .utils import agent_summary_analysis,process_transcript,solution,purify_ivy_response,solution2,transcribe_audio_url
from .azure_transcriber import start_realtime_transcription
import os 
from pathlib import Path
from uuid import UUID
from django.conf import settings
from django.utils import timezone
from zoneinfo import ZoneInfo
from .agent_registry import resolve_agent_id, resolve_company_name
from .prompt_selector import build_gemini_model_override
from django.core.mail import send_mail, EmailMessage

from app.services.frontend_ingestion import ingest_post_call_to_frontend
from app.services.frontend_ingestion_accounts import resolve_account_list
from app.services.ipv.ingestion_fields import build_ipv_ingestion_fields
from app.services import campaign_service
from app.services import ipv_meta_campaign_service
from app.services import ipv_reminder_campaign_service
from app.services import ipv_consultation_campaign_service
from app.services import ipv_ahmedabad_campaign_service
from app.services import ipv_meta_form_leads_campaign_service
from app.services import ipv_march_followup_service
from app.services import ipv_pan_india_crm_leads_campaign_service
from app.services import ipv_post_event_followup_campaign_service
from app.services import ipv_re_engagement_call_campaign_service
from app.services import ipv_reminder_call_campaign_service
from app.services.whatsapp import (
    send_oraila_message,
    send_ipv_meta_template,
    send_whatsapp_template_message,
)
from app.services.voicemail_detection import is_voicemail_transcript
from app.services.call_limiter import DEFAULT_PARALLEL_CALLS, PROCESSED_CALLS, CALL_LIMITER
from app.services.csv_utils import csv_lock, safe_write_csv
from app.url_shortener import get_full_url
from iifl.assistant_id import IIFL_ASSISTANT_ID as IIFL_GOLD_LOAN_ASSISTANT_ID
from iifl.call_analysis import analyze_iifl_call

IST_ZONE = ZoneInfo("Asia/Kolkata")

_TEMPLATE_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
ASSISTANT_PROMPTS_DIR = Path(getattr(settings, "BASE_DIR", Path(__file__).resolve().parents[1])) / "prompts" / "assistants"


def _render_template(template, variables):
    if not template or not isinstance(template, str):
        return template
    if not variables:
        return template

    def _replace(match):
        key = match.group(1)
        value = variables.get(key)
        return "" if value is None else str(value)

    return _TEMPLATE_TOKEN_RE.sub(_replace, template)


def _apply_template_to_model_override(model_override, variables):
    if not model_override or not variables:
        return model_override
    messages = model_override.get("messages")
    if not isinstance(messages, list):
        return model_override
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = _render_template(content, variables)
    return model_override


ASSISTANT_LOCAL_PROMPT_FILES = {
    "09006d4e-b644-4f5c-b1d1-9a8df662a9eb": "hero_fincorp/09006d4e-b644-4f5c-b1d1-9a8df662a9eb.md",  # DONE
    "1cab8fca-ff77-4355-a66a-60c86576b022": "aditya_birla_sunlife_insurance/1cab8fca-ff77-4355-a66a-60c86576b022.md",  # DONE
    "432e67bf-6a7a-4c9e-a70f-aad6b859d2bb": "sumo_save/432e67bf-6a7a-4c9e-a70f-aad6b859d2bb.md",  # DONE
    "5f05c20b-4e7a-4822-8eac-f018503815b7": "poonawalla_fincorp/5f05c20b-4e7a-4822-8eac-f018503815b7.md",  # DONE
    "66c0d1ae-d451-4ff4-9a75-0b30cb3ce065": "aditya_birla_health_insurance/66c0d1ae-d451-4ff4-9a75-0b30cb3ce065.md",  # DONE
    "8b2f0c6b-2b75-4042-bb37-fa5a0b0e3bc6": "hinduja/8b2f0c6b-2b75-4042-bb37-fa5a0b0e3bc6.md",  # DONE
    "e5990a2e-2410-4501-8490-423f5858e82a": "darwix/welfare_survey_agent.md",  # DONE
    "f4d7c208-d391-4638-bbb0-b1ee7aaf525f": "darwix/f4d7c208-d391-4638-bbb0-b1ee7aaf525f.md",  # DONE
    "71e3ab6a-0c64-4571-965b-21f42d411059": "tally/71e3ab6a-0c64-4571-965b-21f42d411059.md",  # DONE
    "32a3cf20-5c09-4bc9-a49d-c33dc974214a": "ipv/32a3cf20-5c09-4bc9-a49d-c33dc974214a.md",  # DONE
    "08ea81fb-9ecc-4b4a-9973-9aedb825fb60": "motilal/08ea81fb-9ecc-4b4a-9973-9aedb825fb60.md",  # DONE
    "80ef8daf-f56c-4b0d-9f72-d45aff46a3f0": "motilal/80ef8daf-f56c-4b0d-9f72-d45aff46a3f0.md",  # DONE
    "112546fd-188d-4e1b-be21-befeb89e60ab": "stefto/112546fd-188d-4e1b-be21-befeb89e60ab.md",  # DONE
    "0d4eb53d-8ace-4297-bad9-6caadb0b4fa6": "sbi_securities/0d4eb53d-8ace-4297-bad9-6caadb0b4fa6.md",  # DONE
    "4a3be603-c306-4bc2-8ea7-a40235af426b": "generali_central/4a3be603-c306-4bc2-8ea7-a40235af426b.md",  # DONE
    "64e82516-62c9-4b5a-a824-90714d7fa25c": "godrej_capital/64e82516-62c9-4b5a-a824-90714d7fa25c.md",  # DONE
    "ed6bc119-e6ed-4a3e-b2c9-c9a52f647079": "iifl_finance/ed6bc119-e6ed-4a3e-b2c9-c9a52f647079.md",  # DONE
    "3af5b9ed-e301-4b6a-9040-77e0aac661ed": "stellantis/3af5b9ed-e301-4b6a-9040-77e0aac661ed.md",  # DONE
    "28a8cf42-8051-4805-8c2f-507ff818c0c4": "apac/28a8cf42-8051-4805-8c2f-507ff818c0c4.md",  # DONE
    "340a1a3b-7da5-4211-b5e9-d2f6fd52c01f": "tata_capital/340a1a3b-7da5-4211-b5e9-d2f6fd52c01f.md",  # DONE
    "3f18ff56-6824-4db0-b8f0-f7f3d92cbb43": "howden/3f18ff56-6824-4db0-b8f0-f7f3d92cbb43.md",  # DONE
    "3889b390-4da8-43fd-b921-0c23c8da5f86": "trust_mf/3889b390-4da8-43fd-b921-0c23c8da5f86.md",  # DONE
}

# Local prompt overrides by (company, industry, use_case).
# Keeps assistant id stable while allowing use-case-specific prompts.
LOCAL_PROMPT_CONTEXT_FILES = {
    ("sbisecurities", "bfsi", "sales"): "sbi_securities/0d4eb53d-8ace-4297-bad9-6caadb0b4fa6.md",
    ("sbisecurities", "bfsi", "welcome call"): "sbi_securities/sbi_welcome_call.md",
    ("generalicentral", "bfsi", "lead qualification"): "generali_central/4a3be603-c306-4bc2-8ea7-a40235af426b.md",
    ("generalicentral", "bfsi", "cx"): "generali_central/generali_cx.md",
    ("generalicentral", "bfsi", "welcome call"): "generali_central/generali_welcome_call.md",
    ("poonawallafincorp", "bfsi", "welcome call"): "poonawalla_fincorp/poonawalla_welcome_call.md",
    ("godrejcapital", "bfsi", "welcome call"): "godrej_capital/godrej_welcome_call.md",
    ("iiflfinance", "bfsi", "welcome call"): "iifl_finance/iifl_welcome_call.md",
}


@lru_cache(maxsize=None)
def _load_local_assistant_prompt(file_path):
    prompt_path = ASSISTANT_PROMPTS_DIR / file_path
    try:
        return prompt_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        print(f"[local-prompt] Prompt file not found: {prompt_path}")
    except OSError as exc:
        print(f"[local-prompt] Failed to read prompt file {prompt_path}: {exc}")
    return None


def _build_local_assistant_model_override(assistant_id, company_name=None, industry=None, use_case=None):
    if not assistant_id:
        return None
    normalized_company = _normalize_company_name(company_name)
    normalized_industry = _normalize_field(industry)
    normalized_use_case = _normalize_field(use_case)

    file_path = LOCAL_PROMPT_CONTEXT_FILES.get(
        (normalized_company, normalized_industry, normalized_use_case)
    )
    if not file_path:
        file_path = ASSISTANT_LOCAL_PROMPT_FILES.get(str(assistant_id).strip())
    if not file_path:
        return None
    prompt = _load_local_assistant_prompt(file_path)
    if not prompt:
        return None
    return {
        "provider": "openai",
        "model": "gpt-5.2-chat-latest",
        "messages": [
            {
                "role": "system",
                "content": prompt,
            }
        ],
    }


def _extract_vapi_transcript_source(message: dict | None, call_block: dict | None, artifact: dict | None):
    for source in (message, call_block, artifact):
        if not isinstance(source, dict):
            continue
        transcript_source = (
            source.get("messagesOpenAIFormatted")
            or source.get("messages")
            or source.get("transcript")
            or []
        )
        if transcript_source:
            return transcript_source
    return []


def _flatten_text_candidates(value):
    if isinstance(value, str):
        yield value
        return
    if isinstance(value, dict):
        for item in value.values():
            yield from _flatten_text_candidates(item)
        return
    if isinstance(value, list):
        for item in value:
            yield from _flatten_text_candidates(item)


def _text_looks_iifl_related(value) -> bool:
    for text in _flatten_text_candidates(value):
        lowered = str(text or "").strip().lower()
        if not lowered:
            continue
        if "iifl" in lowered or "i-i-f-l" in lowered or "iifl finance" in lowered or "gold loan" in lowered:
            return True
        if "aisha" in lowered and "finance" in lowered:
            return True
    return False


def _is_iifl_call_identity(
    assistant_id=None,
    assistant_block=None,
    company_name=None,
    metadata_campaign=None,
    assistant_metadata=None,
    assistant_variables=None,
    transcript_source=None,
    call_block=None,
    artifact=None,
):
    assistant_id_value = str(assistant_id or "").strip()
    iifl_assistant_id = str(IIFL_GOLD_LOAN_ASSISTANT_ID or "").strip()
    if assistant_id_value and iifl_assistant_id and assistant_id_value == iifl_assistant_id:
        return True

    if isinstance(assistant_block, dict):
        assistant_block_id = str(
            assistant_block.get("id")
            or assistant_block.get("assistantId")
            or assistant_block.get("assistant_id")
            or ""
        ).strip()
        if assistant_block_id and iifl_assistant_id and assistant_block_id == iifl_assistant_id:
            return True
        if _text_looks_iifl_related(assistant_block):
            return True

    candidate_values = [company_name, metadata_campaign]
    if isinstance(assistant_metadata, dict):
        candidate_values.extend([
            assistant_metadata.get("campaign"),
            assistant_metadata.get("company_name"),
            assistant_metadata.get("company"),
        ])
    if isinstance(assistant_variables, dict):
        candidate_values.extend([
            assistant_variables.get("campaign"),
            assistant_variables.get("company_name"),
            assistant_variables.get("company"),
        ])

    for value in candidate_values:
        value_text = str(value or "").strip().lower()
        if value_text in ("iifl", "iifl gold loan", "iifl_gold_loan"):
            return True

    if _text_looks_iifl_related(transcript_source):
        return True
    if _text_looks_iifl_related(call_block):
        return True
    if _text_looks_iifl_related(artifact):
        return True
    return False


def _build_iifl_transcript_text(transcript_source):
    if isinstance(transcript_source, list):
        normalized = []
        has_customer_turn = False
        for item in transcript_source:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or item.get("speaker") or item.get("speaker_label") or "").strip().lower()
            text = item.get("message") or item.get("text") or item.get("content") or item.get("transcript") or ""
            text = str(text).strip()
            if not text or role == "system":
                continue
            if role not in {"assistant", "agent", "bot"}:
                has_customer_turn = True
            normalized.append((role, text))

        if not normalized:
            return ""

        lines = []
        for index, (role, text) in enumerate(normalized):
            if index == 0 and role in {"assistant", "agent", "bot"} and has_customer_turn:
                continue
            lines.append(f"{role}: {text}" if role else text)
        return "\n".join(lines)
    if isinstance(transcript_source, str):
        return transcript_source
    if isinstance(transcript_source, dict):
        try:
            return json.dumps(transcript_source, ensure_ascii=False)
        except Exception:
            return str(transcript_source)
    return ""


def _apply_iifl_call_result_updates(
    *,
    call_id,
    transcript_source,
    mobile_number,
    email_id,
    company_name,
    duration_seconds,
    recording_url,
    ended_reason=None,
    call_time=None,
    artifacts=None,
):
    analysis_transcript_source = transcript_source
    summary_text = ""
    if isinstance(artifacts, dict):
        transformed_transcript = artifacts.get("transformed_transcript")
        if transformed_transcript:
            analysis_transcript_source = transformed_transcript
        summary_text = _extract_summary_value(artifacts.get("summary_json"))

    if not is_transcript_meaningful(analysis_transcript_source) and recording_url:
        try:
            fallback_text = transcribe_audio_url(recording_url, call_id=call_id)
        except Exception as exc:
            print(f"[iifl] fallback transcription failed for {call_id}: {exc}")
            fallback_text = None
        if fallback_text:
            analysis_transcript_source = [{"role": "assistant", "message": fallback_text}]

    lead = None
    try:
        from app.models import CallResult, IncomingLead

        lead = (
            IncomingLead.objects.filter(company="iifl", conversation_id=call_id).order_by("-id").first()
            or IncomingLead.objects.filter(company="iifl", phone_number=mobile_number).order_by("-id").first()
        )
        lead_data = {
            "id": getattr(lead, "id", None),
            "unique_id": getattr(lead, "unique_id", None),
            "name": getattr(lead, "full_name", None),
            "email": getattr(lead, "email", None),
            "phone": getattr(lead, "phone_number", None),
            "campaign": getattr(lead, "campaign", None),
            "company": getattr(lead, "company", None),
        }
        analysis = analyze_iifl_call(
            analysis_transcript_source,
            lead_data,
            ended_reason=ended_reason,
            duration_seconds=duration_seconds,
        )
        call_status = analysis.get("call_status")
        call_status_label = analysis.get("call_status_label")
        site_visit_agreed = analysis.get("site_visit_agreed")
        sentiment = analysis.get("sentiment")
        key_objections = analysis.get("key_objections") or []
        store_location_discussed = analysis.get("store_location_discussed")
        follow_up_required = analysis.get("follow_up_required")
        summary = _compose_iifl_summary(
            summary_text=summary_text or str(analysis.get("summary") or ""),
            call_status_label=call_status_label,
            call_status=call_status,
            site_visit_agreed=site_visit_agreed,
            follow_up_required=follow_up_required,
            sentiment=sentiment,
            key_objections=key_objections,
        )

        now_value = call_time or timezone.now()
        result_defaults = {
            "phone_number": mobile_number or (getattr(lead, "phone_number", None) or ""),
            "call_time": now_value,
            "duration_seconds": duration_seconds,
            "summary": summary,
            "transcript": analysis_transcript_source,
            "recording_url": recording_url,
            "sentiment": sentiment,
            "site_visit_agreed": site_visit_agreed,
        }
        CallResult.objects.update_or_create(conversation_id=call_id, defaults=result_defaults)

        # Keep the lead in processing until the frontend acknowledges ingestion.
        if lead:
            lead.status = "processing"
            lead.processed_at = now_value
            lead.error_message = None
            lead.conversation_id = call_id
            lead.save(update_fields=["status", "processed_at", "error_message", "conversation_id"])
        CallStatus.objects.update_or_create(
            conversation_id=call_id,
            defaults={
                "status": "in_progress",
                "email_id": email_id or (getattr(lead, "email", None) or ""),
                "phone_number": mobile_number or (getattr(lead, "phone_number", None) or ""),
                "company_name": company_name or "IIFL Gold Loan",
                "use_case": "iifl",
            },
        )

        frontend_email_id = email_id or (getattr(lead, "email", None) or "manager@darwix.ai")
        frontend_account_list = resolve_account_list(frontend_email_id)
        extra_fields = build_ipv_ingestion_fields(
            ended_reason=ended_reason,
            transcript=analysis_transcript_source,
            duration_seconds=duration_seconds,
            force_error=False,
        )
        ingest_ok = ingest_post_call_to_frontend(
            conversation_id=call_id,
            email_id=email_id,
            recording_ref=recording_url,
            duration_seconds=duration_seconds,
            response_data=analysis_transcript_source,
            summary_data=summary,
            agent_name="Aisha",
            mobile_number=mobile_number,
            company_name=company_name,
            client_name=getattr(lead, "full_name", None) if lead else None,
            campaign_label_override="IIFL Gold Loan",
            account_list_override=frontend_account_list,
            email_id_override=frontend_email_id,
            agent_sentiment_override=sentiment,
            extra_fields=extra_fields,
        )
        if ingest_ok:
            if lead:
                lead.status = "completed"
                lead.error_message = None
                lead.save(update_fields=["status", "error_message"])
            CallStatus.objects.update_or_create(
                conversation_id=call_id,
                defaults={
                    "status": "completed",
                    "email_id": email_id or (getattr(lead, "email", None) or ""),
                    "phone_number": mobile_number or (getattr(lead, "phone_number", None) or ""),
                    "company_name": company_name or "IIFL Gold Loan",
                    "use_case": "iifl",
                },
            )
        else:
            if lead:
                lead.status = "processing"
                lead.error_message = "frontend_ingestion_pending"
                lead.save(update_fields=["status", "error_message"])
            CallStatus.objects.update_or_create(
                conversation_id=call_id,
                defaults={
                    "status": "in_progress",
                    "email_id": email_id or (getattr(lead, "email", None) or ""),
                    "phone_number": mobile_number or (getattr(lead, "phone_number", None) or ""),
                    "company_name": company_name or "IIFL Gold Loan",
                    "use_case": "iifl",
                },
            )
        return analysis
    except Exception as exc:
        print(f"[iifl] post-call update failed for {call_id}: {exc}")
        return {"summary": None, "site_visit_agreed": None, "sentiment": None, "raw_transcript": transcript_source}


def _safe_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _compute_total_talk_time(transcript_payload: dict | None, duration_seconds) -> int:
    segments = []
    if isinstance(transcript_payload, dict):
        segments = transcript_payload.get("results", {}).get("audio_segments") or []
    if not isinstance(segments, list):
        segments = []

    agent_talk = client_talk = 0.0
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        start = _safe_float(seg.get("start_time"))
        end = _safe_float(seg.get("end_time"), start)
        if end < start:
            end = start
        duration = max(end - start, 0.0)

        speaker = (seg.get("speaker_label") or "").lower()
        if speaker in ("agent", "assistant"):
            agent_talk += duration
        else:
            client_talk += duration

    total_talk = agent_talk + client_talk
    if total_talk <= 0 and duration_seconds is not None:
        total_talk = _safe_float(duration_seconds)
    return int(round(total_talk))


def _format_duration_minutes_seconds(total_seconds) -> str:
    if total_seconds is None:
        return ""
    try:
        seconds = int(round(float(total_seconds)))
    except (TypeError, ValueError):
        return ""
    if seconds < 0:
        seconds = 0
    minutes = seconds // 60
    secs = seconds % 60
    return f"{minutes}m {secs}s"


def _extract_summary_value(summary_payload) -> str:
    if not summary_payload:
        return ""
    summary_obj = None
    if isinstance(summary_payload, str):
        summary_text = summary_payload.strip()
        if not summary_text:
            return ""
        if summary_text.startswith("{") or summary_text.startswith("["):
            try:
                summary_obj = json.loads(summary_text)
            except json.JSONDecodeError:
                return ""
        else:
            return summary_text
    elif isinstance(summary_payload, dict):
        summary_obj = summary_payload
    else:
        return ""

    if not isinstance(summary_obj, dict):
        return ""
    summary_block = summary_obj.get("summary")
    if isinstance(summary_block, dict):
        value = summary_block.get("value")
        if value:
            return str(value).strip()
    return ""


def _compose_iifl_summary(
    *,
    summary_text: str,
    call_status_label: str | None,
    call_status: Any = None,
    site_visit_agreed: Any = None,
    follow_up_required: Any = None,
    sentiment: str | None = None,
    key_objections: list[str] | None = None,
) -> str:
    pieces: list[str] = []
    if summary_text:
        pieces.append(summary_text.strip())

    details: list[str] = []
    if call_status_label:
        if call_status is not None:
            details.append(f"Call Status: {call_status_label} ({call_status})")
        else:
            details.append(f"Call Status: {call_status_label}")
    if site_visit_agreed is not None:
        details.append(f"Site Visit: {'Yes' if site_visit_agreed else 'No'}")
    if follow_up_required is not None:
        details.append(f"Follow-up: {'Required' if follow_up_required else 'Not Required'}")
    if sentiment:
        details.append(f"Sentiment: {sentiment}")
    if key_objections:
        details.append(f"Key Objections: {', '.join(key_objections[:3])}")

    if details:
        pieces.append("\n".join(details))

    return "\n\n".join(piece for piece in pieces if piece).strip()


def _parse_datetime_value(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1_000_000_000_000:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=dt_timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            try:
                ts = float(text)
                if ts > 1_000_000_000_000:
                    ts /= 1000.0
                return datetime.fromtimestamp(ts, tz=dt_timezone.utc)
            except Exception:
                return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    return None


def _format_datetime_ist(dt_value: datetime | None) -> str:
    if not dt_value:
        return ""
    if dt_value.tzinfo is None:
        dt_value = dt_value.replace(tzinfo=dt_timezone.utc)
    dt_ist = dt_value.astimezone(IST_ZONE)
    return dt_ist.strftime("%d %B %Y %I:%M %p").lstrip("0").replace(" 0", " ")


def _parse_call_time_ist(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%d %B %Y %I:%M %p")
    except ValueError:
        return None
    return parsed.replace(tzinfo=IST_ZONE)


def _compute_time_to_answer_seconds(call_block: dict, artifact: dict) -> int | None:
    if not isinstance(call_block, dict):
        call_block = {}
    if not isinstance(artifact, dict):
        artifact = {}

    answered_at = _parse_datetime_value(
        call_block.get("answeredAt")
        or call_block.get("answeredAtEpoch")
        or call_block.get("answeredAtMs")
        or artifact.get("answeredAt")
    )
    if not answered_at:
        return None

    started_at = _parse_datetime_value(
        call_block.get("startedAt")
        or call_block.get("startAt")
        or call_block.get("createdAt")
        or call_block.get("startedAtEpoch")
        or call_block.get("createdAtEpoch")
        or call_block.get("startedAtMs")
    )
    if not started_at:
        return None

    diff = int(round((answered_at - started_at).total_seconds()))
    return max(diff, 0)


def _normalize_end_reason(value: str | None) -> str:
    if not value:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    text = text.replace("_", " ").replace("-", " ")
    return " ".join(text.split())


def _build_audio_url(recording_ref: str | None) -> str:
    if not recording_ref:
        return ""
    if isinstance(recording_ref, str) and recording_ref.startswith("http"):
        return recording_ref
    bucket = getattr(settings, "AUDIO_CALL_BUCKET", None) or getattr(settings, "BUCKET", None)
    region = getattr(settings, "REGION_NAME", None)
    if not bucket:
        return str(recording_ref)
    safe_key = quote(str(recording_ref), safe="/")
    if region:
        return f"https://{bucket}.s3.{region}.amazonaws.com/{safe_key}"
    return f"https://{bucket}.s3.amazonaws.com/{safe_key}"


MASTERCLASS_EVENT_NAME = "IPV WealthX Masterclass"
MASTERCLASS_SUBJECT = "IPV WealthX Masterclass - Registration Details Inside"
MASTERCLASS_START_IST = datetime(2025, 12, 13, 15, 15, tzinfo=IST_ZONE)
MASTERCLASS_END_IST = datetime(2025, 12, 13, 17, 0, tzinfo=IST_ZONE)
MASTERCLASS_DESCRIPTION = (
    "IPV WealthX is an exclusive masterclass where India's leading wealth creators and investing pioneers "
    "share the real frameworks behind building long-term wealth. "
    "This focused session offers practical, insider-level insights designed to help investors make smarter, "
    "more informed decisions - featuring Sanjeev Bikhchandani."
)
DEFAULT_REGISTRATION_LINK = getattr(settings, "IPV_REGISTRATION_LINK", "") or ""


def _build_masterclass_email_body(recipient_name: str | None, registration_link: str | None) -> str:
    name = recipient_name or "there"
    reg_link = registration_link or "We will share your registration link shortly."
    return textwrap.dedent(f"""
    <p>Hi {name},</p>

    <p>It was a pleasure speaking with you earlier, and I truly appreciate your time. As discussed, please find below the details for the upcoming <strong>{MASTERCLASS_EVENT_NAME}</strong>.</p>
    
    <p><strong>Event Name:</strong> {MASTERCLASS_EVENT_NAME}</p>
    
    <p><strong>Description:</strong><br>
    {MASTERCLASS_DESCRIPTION}</p>
    
    <p><strong>Date:</strong> 13th December<br>
    <strong>Time:</strong> 3:15 PM - 5:00 PM<br>
    <strong>Mode:</strong> Online<br>
    <strong>Registration Link:</strong> {reg_link}</p>

    <p>If you need any assistance with registration or have questions before the session, please feel free to reach out.</p>
    
    <p>Warm regards,<br>
    Abhisek<br>
    Team IPV</p>
    """).strip()


def _build_masterclass_ics(call_id: str | None, registration_link: str | None) -> str:
    dtstamp = datetime.now(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    start_local = MASTERCLASS_START_IST.strftime("%Y%m%dT%H%M%S")
    end_local = MASTERCLASS_END_IST.strftime("%Y%m%dT%H%M%S")

    description_lines = [MASTERCLASS_DESCRIPTION]
    if registration_link:
        description_lines.append(f"Register: {registration_link}")
    description = "\\n".join(description_lines)
    url_line = f"\n    URL:{registration_link}" if registration_link else ""

    return textwrap.dedent(f"""
    BEGIN:VCALENDAR
    VERSION:2.0
    PRODID:-//IPV Event Assistant//EN
    CALSCALE:GREGORIAN
    METHOD:PUBLISH
    BEGIN:VEVENT
    UID:{(call_id or 'ipv-masterclass')}@ipv.com
    DTSTAMP:{dtstamp}
    DTSTART;TZID=Asia/Kolkata:{start_local}
    DTEND;TZID=Asia/Kolkata:{end_local}
    SUMMARY:{MASTERCLASS_EVENT_NAME}
    DESCRIPTION:{description}
    LOCATION:Online
    ORGANIZER;CN=Inflection Point Ventures:mailto:abhisek.kumar@ipventures.in
    STATUS:CONFIRMED{url_line}
    END:VEVENT
    END:VCALENDAR
    """)


def _send_masterclass_email(email_id: str | None, recipient_name: str | None, call_id: str | None, registration_link: str | None) -> bool:
    if not email_id:
        return False
    try:
        body = _build_masterclass_email_body(recipient_name, registration_link)
        ics_content = _build_masterclass_ics(call_id, registration_link)
        email = EmailMessage(
            MASTERCLASS_SUBJECT,
            body,
            settings.EMAIL_HOST_USER,
            [email_id],
        )
        email.content_subtype = "html"
        email.attach("IPV-WealthX-Masterclass.ics", ics_content, "text/calendar")
        email.send(fail_silently=False)
        return True
    except Exception as exc:
        print(f"[masterclass-email] Failed to send to {email_id}: {exc}")
        return False


def _normalize_company_name(name):
    if not name:
        return ""
    # Normalize spacing/casing so "Sun Life" and "Sunlife" both match
    return "".join(name.split()).casefold()

def _normalize_field(value):
    if not value:
        return ""
    cleaned = str(value).replace("-", " ").replace("_", " ")
    cleaned = " ".join(cleaned.split())
    return cleaned.casefold()


DARWIX_WELFARE_SURVEY_ASSISTANT_ID = "e5990a2e-2410-4501-8490-423f5858e82a"  # DONE: Dynamic local /call system prompt mapped.

DARWIX_SAFETY_AGENT_ASSISTANT_ID = "f4d7c208-d391-4638-bbb0-b1ee7aaf525f"  # DONE: Dynamic local /call system prompt mapped.
DARWIX_SAFETY_AGENT_FIRST_MESSAGE = "Hello, you've reached the Syngene Safety Line. I'm {{agent_name}}, the Safety Officer assistant. I'm here to help you report any unsafe actions or unsafe conditions."

MOTILAL_OSWAL_LEAD_QUALIFICATION_ASSISTANT_ID = "08ea81fb-9ecc-4b4a-9973-9aedb825fb60"  # DONE: Dynamic local /call system prompt mapped.
MOTILAL_OSWAL_LEAD_QUALIFICATION_FIRST_MESSAGE = {
    "en": "Hello, good morning! My name is {{agent_name}} calling on behalf of Motilal Oswal Home Finance. Am I speaking with you?",
    "hi": "नमस्ते, गुड मॉर्निंग! मैं Motilal Oswal Home Finance की ओर से {{agent_name}} बात कर रही हूँ। क्या मेरी बात आपसे हो रही है?"
}

MOTILAL_OSWAL_CX_ASSISTANT_ID = "80ef8daf-f56c-4b0d-9f72-d45aff46a3f0"  # DONE: Dynamic local /call system prompt mapped.
MOTILAL_OSWAL_CX_FIRST_MESSAGE = {
    "en": "Hello! Thank you for calling Motilal Oswal Home Finance. My name is {{agent_name}}. May I please confirm that I am speaking with the borrower or an authorized contact for this loan?",
    "hi": "नमस्ते! Motilal Oswal Home Finance में कॉल करने के लिए धन्यवाद। मेरा नाम {{agent_name}} है। क्या मैं पुष्टि करूँ कि मेरी बात इस लोन के उधारकर्ता या किसी अधिकृत व्यक्ति से हो रही है?"
}

SBI_SECURITIES_ASSISTANT_ID = "0d4eb53d-8ace-4297-bad9-6caadb0b4fa6"
# Placeholder for use-case-specific SBI first messages. Fill these values when ready.
SBI_FIRST_MESSAGE_BY_PAIR = {
    ("bfsi", "welcome call"): {
    "en": "Hello — I'm calling from SBI Securities. May I please speak with {{client_name}}?",
    "hi": "Namaste — main SBI Securities ki taraf se call kar rahi hoon. Kya main {{client_name}} se baat kar sakti hoon?",
    },
}

GENERALI_CENTRAL_ASSISTANT_ID = "4a3be603-c306-4bc2-8ea7-a40235af426b"
# Placeholder for Generali use-case-specific first messages. Fill these values when ready.
GENERALI_FIRST_MESSAGE_BY_PAIR = {
    ("bfsi", "lead qualification"): {
        "en": "Hello - this is a call from Generali Central Insurance Company. This call may be recorded for quality and compliance purposes. We will not ask for any OTP, PIN, or bank password. May I confirm I'm speaking with {{client_name}}?",
        "hi": "नमस्ते - यह Generali Central Insurance Company की ओर से कॉल है। यह कॉल गुणवत्ता और अनुपालन (क्वालिटी और कंप्लायंस) उद्देश्यों के लिए रिकॉर्ड की जा सकती है। हम आपसे कोई OTP, PIN, या बैंक पासवर्ड नहीं मांगेंगे। क्या मेरी बात {{client_name}} से हो रही है?"
    },
    ("bfsi", "cx"): {
        "en": "Hello — thank you for calling Future Generali Life Insurance. My name is {{agent_name}}. Am I speaking with {{client_name}}?",
        "hi": "नमस्ते — Future Generali Life Insurance में आपका स्वागत है। मेरा नाम {{agent_name}} है। क्या मेरी बात {{client_name}} से हो रही है?"
    },
    ("bfsi", "welcome call"): {
        "en": "Hello — am I speaking with {{client_name}}?",
        "hi": "नमस्ते — क्या मेरी बात {{client_name}} जी से हो रही है?"
    },
}

POONAWALLA_FINCORP_ASSISTANT_ID = "5f05c20b-4e7a-4822-8eac-f018503815b7"
# Placeholder for Poonawalla use-case-specific first messages. Fill these values when ready.
POONAWALLA_FIRST_MESSAGE_BY_PAIR = {
    ("bfsi", "welcome call"): {
        "en": "Good morning — this is {{agent_name}} calling from Poonawalla Fincorp Customer Care regarding a gold loan enquiry. Is this a good time to talk for about two to three minutes?",
        "hi": "नमस्ते — मैं {{agent_name}} बोल रही/रहा हूँ, Poonawalla Fincorp Customer Care से, gold loan enquiry के बारे में। क्या अभी दो-तीन मिनट बात हो सकती है?"
    },
}

GODREJ_CAPITAL_ASSISTANT_ID = "64e82516-62c9-4b5a-a824-90714d7fa25c"
# Placeholder for Godrej use-case-specific first messages. Fill these values when ready.
GODREJ_FIRST_MESSAGE_BY_PAIR = {
    ("bfsi", "welcome call"): {
        "en": "Hello — am I speaking with {{client_name}}?",
        "hi": "नमस्ते — क्या मेरी बात {{client_name}} जी से हो रही है?"
    },
}

IIFL_FINANCE_ASSISTANT_ID = "ed6bc119-e6ed-4a3e-b2c9-c9a52f647079"
# Placeholder for IIFL use-case-specific first messages. Fill these values when ready.
IIFL_FIRST_MESSAGE_BY_PAIR = {
    ("bfsi", "welcome call"): {
        "en": "Hello — may I speak with {{client_name}}? My name is {{agent_name}}, calling from IIFL Finance. This will take about two to three minutes — is now a good time?",
        "hi": "नमस्ते — क्या मेरी बात {{client_name}} से हो रही है? मेरा नाम {{agent_name}} है, और मैं IIFL Finance से कॉल कर रही हूँ। इसमें लगभग दो से तीन मिनट लगेंगे — क्या अभी बात करने का सही समय है?"
    },
}

USE_CASE_ASSISTANT_ID_MAP = {
    ("retail", "feedback"): "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    ("bfsi", "pre dues collection"): "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    ("bfsi", "lead qualification"): "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    ("bfsi", "wealth management"): "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    ("real estate", "pre sales"): "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    ("welfare", "survey agent"): DARWIX_WELFARE_SURVEY_ASSISTANT_ID,
    ("manufacturing", "safety agent"): DARWIX_SAFETY_AGENT_ASSISTANT_ID,
}


def _resolve_assistant_context(company_name, industry, use_case, requested_assistant_id=None):
    normalized_company = _normalize_company_name(company_name)
    normalized_pair = (_normalize_field(industry), _normalize_field(use_case))
    requested_assistant = str(requested_assistant_id or "").strip() or None

    if requested_assistant:
        assistant_id = requested_assistant
    elif company_name:
        assistant_id = resolve_agent_id(company_name)
        is_darwix = normalized_company == _normalize_company_name("Darwix.AI")
        is_motilal_oswal = normalized_company == _normalize_company_name("Motilal Oswal Housing Finance")
        is_sbi_securities = normalized_company == _normalize_company_name("SBI Securities")
        is_generali_central = normalized_company == _normalize_company_name("Generali Central")
        is_poonawalla_fincorp = normalized_company == _normalize_company_name("Poonawalla Fincorp")
        is_godrej_capital = normalized_company == _normalize_company_name("Godrej Capital")
        is_iifl_finance = normalized_company == _normalize_company_name("IIFL Finance")

        if is_darwix and normalized_pair == ("welfare", "survey agent"):
            assistant_id = DARWIX_WELFARE_SURVEY_ASSISTANT_ID
        elif is_darwix and normalized_pair == ("manufacturing", "safety agent"):
            assistant_id = DARWIX_SAFETY_AGENT_ASSISTANT_ID

        if is_motilal_oswal and normalized_pair == ("bfsi", "lead qualification"):
            assistant_id = MOTILAL_OSWAL_LEAD_QUALIFICATION_ASSISTANT_ID
        elif is_motilal_oswal and normalized_pair == ("bfsi", "cx"):
            assistant_id = MOTILAL_OSWAL_CX_ASSISTANT_ID

        # SBI Securities uses same assistant id for both sales + welcome call.
        if is_sbi_securities and normalized_pair in {
            ("bfsi", "sales"),
            ("bfsi", "welcome call"),
        }:
            assistant_id = SBI_SECURITIES_ASSISTANT_ID

        # Generali Central uses same assistant id for lead qualification + cx + welcome call.
        if is_generali_central and normalized_pair in {
            ("bfsi", "lead qualification"),
            ("bfsi", "cx"),
            ("bfsi", "welcome call"),
        }:
            assistant_id = GENERALI_CENTRAL_ASSISTANT_ID

        # Poonawalla Fincorp uses same assistant id for welcome call use case.
        if is_poonawalla_fincorp and normalized_pair in {
            ("bfsi", "welcome call"),
        }:
            assistant_id = POONAWALLA_FINCORP_ASSISTANT_ID

        # Godrej Capital uses same assistant id for welcome call use case.
        if is_godrej_capital and normalized_pair in {
            ("bfsi", "welcome call"),
        }:
            assistant_id = GODREJ_CAPITAL_ASSISTANT_ID

        # IIFL Finance uses the same assistant id for welcome call use case.
        if is_iifl_finance and normalized_pair in {
            ("bfsi", "welcome call"),
        }:
            assistant_id = IIFL_FINANCE_ASSISTANT_ID
    else:
        assistant_id = USE_CASE_ASSISTANT_ID_MAP.get(normalized_pair) or resolve_agent_id(company_name)

    effective_company_name = company_name
    if not effective_company_name:
        inferred_company_name = resolve_company_name(assistant_id)
        if inferred_company_name:
            effective_company_name = inferred_company_name
        elif assistant_id in {
            "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
            DARWIX_WELFARE_SURVEY_ASSISTANT_ID,
            DARWIX_SAFETY_AGENT_ASSISTANT_ID,
        }:
            effective_company_name = "Darwix.AI"

    return assistant_id, effective_company_name, normalized_pair

COMPANY_GREETING_MAP = {
    _normalize_company_name("Aditya Birla Sun Life Insurance"): {
        "en": "Hello, this is {{agent_name}}, from Aditya Birla Sun Life Insurance. How are you today?",
        "hi": "नमस्ते, मैं {{agent_name}} Aditya Birla Sun Life Insurance से. आप कैसे हैं?"
    },
    _normalize_company_name("Hero FinCorp"): {
        "en": "Hello, this is {{agent_name}} from Hero FinCorp.",
        "hi": "नमस्ते, मैं {{agent_name}} Hero FinCorp से."
    },
    _normalize_company_name("Darwix.AI"): {
        "en": "Hello, this is {{agent_name}} from Darwix AI. How are you today?",
        "hi": "नमस्ते, मैं {{agent_name}} Darwix AI से. आप कैसे हैं?",
        "ar": "مرحباً، معك {{agent_name}} من شركة Darwix AI. كيف حالك اليوم؟",
        "bn": "নমস্কার। আমি {{agent_name}}, একটি স্বাধীন সার্ভে টিম থেকে বলছি। এখন কি আপনি একটু সময় দিতে পারবেন?"
    },
    _normalize_company_name("Sumo Save"): {
        "en": "Hello, this is {{agent_name}}, your HR business partner How may I help you today?",
        "hi": "नमस्ते, मैं {{agent_name}}, आपकी HR business partner. मैं आपकी किस प्रकार से सहायता कर सकती हूँ?"
    },
    _normalize_company_name("Poonawalla Fincorp"): {
        "en": "Hello — my name is {{agent_name}} calling from Poonawalla Fincorp. Am I speaking with {{client_name}}?",
        "hi": "नमस्ते — मेरा नाम {{agent_name}} है, और मैं Poonawalla Fincorp से कॉल कर रही हूँ। क्या मेरी बात {{client_name}} से हो रही है?"
    },
    _normalize_company_name("Anarock"): {
        "en": "Hello, this is {{agent_name}} from Anarock.",
        "hi": "नमस्ते, मैं {{agent_name}} Anarock से."
    },
    _normalize_company_name("Aditya Birla Health Insurance"): {
        "en": "Hello, this is {{agent_name}} from Aditya Birla Health Insurance. How are you today?",
        "hi": "नमस्ते, मैं {{agent_name}} Aditya Birla Health Insurance से. आप कैसे हैं?"
    },
    _normalize_company_name("IPV"): {
        "en": "Hello! This is {{agent_name}} from Inflection Point Ventures. How may I assist you today?",
        "hi": "नमस्ते, मैं {{agent_name}} IPV से. आप कैसे हैं?",
        "ar": "مرحباً، معك {{agent_name}} من شركة IPV. كيف حالك اليوم؟"
    },
    _normalize_company_name("Tally"): {
        "en": "Hello, thank you for calling Tally Solutions. This is {{agent_name}}. How may I help you today?",
        "hi": "नमस्ते, Tally Solutions में कॉल करने के लिए धन्यवाद। मैं {{agent_name}} बात कर रही हूँ। आज मैं आपकी कैसे सहायता कर सकती हूँ?"
    },
    _normalize_company_name("Hinduja"): {
        "en": "Hello, thank you for calling Hinduja Leyland Finance. This is {{agent_name}}. How may I help you today?",
        "hi": "नमस्ते, Hinduja Leyland Finance में कॉल करने के लिए धन्यवाद। मैं {{agent_name}} बात कर रही हूँ। आज मैं आपकी कैसे सहायता कर सकती हूँ?"
    },
    _normalize_company_name("Motilal Oswal Housing Finance"): {
        "en": "Hello, good morning! My name is {{agent_name}} calling on behalf of Motilal Oswal Home Finance. Am I speaking with you?",
        "hi": "नमस्ते, गुड मॉर्निंग! मैं Motilal Oswal Home Finance की ओर से {{agent_name}} बात कर रही हूँ। क्या मेरी बात आपसे हो रही है?"
    },
    _normalize_company_name("Stefto"): {
        "en": "Good morning. I am calling on behalf of Axis Bank. My name is {{agent_name}}. Am I speaking with you?",
        "hi": "नमस्ते, गुड मॉर्निंग! मैं Axis Bank की ओर से कॉल कर रही हूँ। मेरा नाम {{agent_name}} है। क्या मेरी बात आपसे हो रही है?"
    },
    _normalize_company_name("SBI Securities"): {
        "en": "Hello - this is a call from SBI Securities. This call may be recorded for quality and compliance purposes. We will not ask for any OTP, PIN, or bank password. May I confirm I'm speaking with {{client_name}}?",
        "hi": "नमस्ते - यह SBI Securities की ओर से कॉल है। यह कॉल गुणवत्ता और अनुपालन (क्वालिटी और कंप्लायंस) उद्देश्यों के लिए रिकॉर्ड की जा सकती है। हम आपसे कोई OTP, PIN, या बैंक पासवर्ड नहीं मांगेंगे। क्या मेरी बात {{client_name}} से हो रही है?"
    },
    _normalize_company_name("Generali Central"): {
        "en": "Hello - this is a call from Generali Central Insurance Company. This call may be recorded for quality and compliance purposes. We will not ask for any OTP, PIN, or bank password. May I confirm I'm speaking with {{customer_name}}?",
        "hi": "नमस्ते - यह Generali Central Insurance Company की ओर से कॉल है। यह कॉल गुणवत्ता और अनुपालन (क्वालिटी और कंप्लायंस) उद्देश्यों के लिए रिकॉर्ड की जा सकती है। हम आपसे कोई OTP, PIN, या बैंक पासवर्ड नहीं मांगेंगे। क्या मेरी बात {{customer_name}} से हो रही है?"
    },
    _normalize_company_name("Godrej Capital"): {
        "en": "Hello — may I speak with {{client_name}}? My name is {{agent_name}} calling from Godrej Capital. This call may be recorded for quality and compliance purposes. We will not ask for any O. T. P., PIN, or bank password.",
        "hi": "नमस्ते — क्या मेरी बात {{client_name}} से हो सकती है? मेरा नाम {{agent_name}} है और मैं Godrej Capital से बात कर रही हूँ। यह call quality और compliance के लिए record की जा सकती है। हम आपसे कोई O. T. P., PIN, या bank password नहीं मांगेंगे।"
    },
    _normalize_company_name("IIFL Finance"): {
        "en": "Hello — may I speak with  {{client_name}}? My name is {{agent_name}}, calling from IIFL Finance.",
        "hi": "नमस्ते — क्या मेरी बात {{client_name}} से हो रही है? मेरा नाम {{agent_name}} है, और मैं IIFL Finance से कॉल कर रही हूँ।"
    },
    _normalize_company_name("Stellantis"): {
        "en": "Hello — this is an automated customer follow-up from AutoMax Motors Mumbai on behalf of Stellantis. This call is about the delivery of your new vehicle. This call may be recorded for quality and training. We will not ask for payment or sensitive account numbers. Do you consent to continue?",
        "hi": "नमस्ते — यह स्टेलेंटिस की ओर से ऑटोमैक्स मोटर्स मुंबई का एक स्वचालित ग्राहक फॉलो-अप है। यह कॉल आपके नए वाहन की डिलीवरी के संबंध में है। गुणवत्ता और प्रशिक्षण के लिए इस कॉल को रिकॉर्ड किया जा सकता है। हम आपसे कोई भुगतान या संवेदनशील खाता विवरण नहीं मांगेंगे। क्या आप बातचीत जारी रखने के लिए सहमत हैं?"
    },
    _normalize_company_name("APAC"): {
    "en": "Hello — this is {{agent_name}} calling from APAC Financial Services regarding your MSME loan enquiry. Am I speaking with {{client_name}}?",
    "hi": "नमस्ते — मैं APAC Financial Services से {{agent_name}} बोल रही हूँ, आपकी MSME लोन पूछताछ के संबंध में। क्या मैं {{client_name}} जी से बात कर रही हूँ?"
    },
    _normalize_company_name("Tata Capital"): {
        "en": "Hello — this is {{agent_name}} calling from Tata Capital regarding your commercial vehicle loan. Is this {{client_name}}?",
        "hi": "नमस्ते — मैं Tata Capital से {{agent_name}} बोल रही हूँ, आपके commercial vehicle loan के संबंध में। क्या मैं {{client_name}} से बात कर रही हूँ?"
    },
    _normalize_company_name("Howden"): {
        "en": "Hello - this is {{agent_name}} calling from Bajaj General Insurance. Am I speaking with {{client_name}}?",
        "hi": "नमस्ते - मैं बजाज जनरल इंश्योरेंस से {{agent_name}} बोल रही हूँ। क्या मेरी बात {{client_name}} से हो रही है?"
    },
    _normalize_company_name("Trust MF"): {
        "en": "Hello — thank you for calling Trust Mutual Fund. This is {{agent_name}}. I'm here to help with your investments, S-I-Ps, and account details. Could I get your registered mobile number or the last four digits of your PAN to pull up your account?",
        "hi": "नमस्ते — ट्रस्ट म्यूचुअल फंड में कॉल करने के लिए धन्यवाद। मैं {{agent_name}} बोल रही हूँ। मैं आपके निवेश, एस-आई-पी, और अकाउंट डिटेल्स के संबंध में आपकी मदद कर सकती हूँ। आपका अकाउंट देखने के लिए, क्या आप मुझे अपना रजिस्टर्ड मोबाइल नंबर या पैन (PAN) के आखिरी चार अंक बता सकते हैं?"
    },
}

DEFAULT_FIRST_MESSAGE = COMPANY_GREETING_MAP[_normalize_company_name("Aditya Birla Sun Life Insurance")]["en"]


def _resolve_first_message(company_name, language, industry=None, use_case=None):
    """Return the configured greeting based on company and language."""
    normalized_company = _normalize_company_name(company_name)
    language = (language or "en").lower()
    normalized_industry = _normalize_field(industry)
    normalized_use_case = _normalize_field(use_case)

    if (
        normalized_company == _normalize_company_name("Darwix.AI")
        and normalized_industry == "manufacturing"
        and normalized_use_case == "safety agent"
        and language in ("en", "hi")
    ):
        return DARWIX_SAFETY_AGENT_FIRST_MESSAGE

    # Motilal Oswal multi-assistant routing
    if normalized_company == _normalize_company_name("Motilal Oswal Housing Finance"):
        if normalized_industry == "bfsi" and normalized_use_case == "lead qualification":
            message = MOTILAL_OSWAL_LEAD_QUALIFICATION_FIRST_MESSAGE.get(language)
            if message:
                return message
            return MOTILAL_OSWAL_LEAD_QUALIFICATION_FIRST_MESSAGE.get("en")
        
        if normalized_industry == "bfsi" and normalized_use_case == "cx":
            message = MOTILAL_OSWAL_CX_FIRST_MESSAGE.get(language)
            if message:
                return message
            return MOTILAL_OSWAL_CX_FIRST_MESSAGE.get("en")

    if normalized_company == _normalize_company_name("SBI Securities"):
        sbi_pair_messages = SBI_FIRST_MESSAGE_BY_PAIR.get((normalized_industry, normalized_use_case), {})
        sbi_message = sbi_pair_messages.get(language) or sbi_pair_messages.get("en")
        if sbi_message:
            return sbi_message

    if normalized_company == _normalize_company_name("Generali Central"):
        generali_pair_messages = GENERALI_FIRST_MESSAGE_BY_PAIR.get((normalized_industry, normalized_use_case), {})
        generali_message = generali_pair_messages.get(language) or generali_pair_messages.get("en")
        if generali_message:
            return generali_message

    if normalized_company == _normalize_company_name("Poonawalla Fincorp"):
        poonawalla_pair_messages = POONAWALLA_FIRST_MESSAGE_BY_PAIR.get((normalized_industry, normalized_use_case), {})
        poonawalla_message = poonawalla_pair_messages.get(language) or poonawalla_pair_messages.get("en")
        if poonawalla_message:
            return poonawalla_message

    if normalized_company == _normalize_company_name("Godrej Capital"):
        godrej_pair_messages = GODREJ_FIRST_MESSAGE_BY_PAIR.get((normalized_industry, normalized_use_case), {})
        godrej_message = godrej_pair_messages.get(language) or godrej_pair_messages.get("en")
        if godrej_message:
            return godrej_message

    if normalized_company == _normalize_company_name("IIFL Finance"):
        iifl_pair_messages = IIFL_FIRST_MESSAGE_BY_PAIR.get((normalized_industry, normalized_use_case), {})
        iifl_message = iifl_pair_messages.get(language) or iifl_pair_messages.get("en")
        if iifl_message:
            return iifl_message

    company_messages = COMPANY_GREETING_MAP.get(normalized_company, {})
    message = company_messages.get(language) or company_messages.get("en")
    return message or DEFAULT_FIRST_MESSAGE

@twilio_view
def twilio_stream(request):
    """Returns TwiML that streams audio to WebSocket."""
    ws_url = "wss://<your-domain>/ws/voice/"
    resp = VoiceResponse()
    conn = Connect()
    conn.append(Stream(url=ws_url))
    resp.append(conn)
    return HttpResponse(str(resp), content_type='application/xml')

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

@csrf_exempt
def eleven_init(request):
    """Initializes conversation when ElevenLabs starts a call."""
    return JsonResponse({
        "conversation_initiation_client_data": {
          
        }
    })


# Add your keys here or use environment variables
ELEVEN_API_KEY = settings.ELEVEN_API_KEY
ENABLE_S3_UPLOAD = getattr(settings, "ENABLE_S3_UPLOAD", True)

from .models import PostCallDetails,CallStatus
from .vapi_config import resolve_vapi_credentials


def _build_vapi_assistant_overrides(
    dynamic_variables,
    first_message,
    language,
    voice_id,
    model_override=None,
):
    overrides = {
        "variableValues": dynamic_variables or {},
        "metadata": {
            "language": language
        }
    }
    if first_message:
        overrides["firstMessage"] = first_message
    if voice_id:
        overrides["voice"] = {
            "provider": "11labs",
            "voiceId": voice_id
        }
    if model_override:
        overrides["model"] = model_override
    return overrides


def _extract_vapi_call_id(response_data):
    if isinstance(response_data, dict):
        if response_data.get("id"):
            return response_data["id"]
        results = response_data.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict):
                return first.get("id")
    return None


def is_transcript_meaningful(transcript) -> bool:
    """
    Returns True if the transcript contains at least one meaningful 
    agent or user turn with actual text. Skips system prompts and empty messages.
    """
    if not transcript or not isinstance(transcript, list):
        return False
    for turn in transcript:
        if not isinstance(turn, dict):
            continue
        role = (turn.get("role") or turn.get("speaker") or "").lower()
        if role == "system":
            continue
        text = turn.get("message") or turn.get("text") or turn.get("content")
        if text and text.strip():
            return True
    return False


def _normalize_transcript_turns(transcript):
    """
    Convert assorted transcript formats (Vapi or ElevenLabs) into the internal
    structures expected by downstream processors.
    """
    extracted_data = []
    conversation_data = []

    turns = transcript or []
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        text = turn.get("message") or turn.get("text") or turn.get("content")
        if not text:
            continue

        role = (turn.get("role") or turn.get("speaker") or "").lower()
        if role == "system":
            continue
        speaker = "agent" if role in ("assistant", "agent", "ai", "bot") else "user"

        start = (
            turn.get("time_in_call_secs")
            or turn.get("secondsFromStart")
            or turn.get("time")
            or turn.get("start_time")
            or turn.get("timestamp")
            or 0.0
        )
        try:
            start_time = float(start)
            if start_time > 1_000_000:  # likely milliseconds
                start_time = start_time / 1000.0
        except (TypeError, ValueError):
            start_time = 0.0

        extracted_data.append(
            {
                "speaker": speaker,
                "text": text,
                "start_time": start_time,
            }
        )
        conversation_data.append(
            {
                "speaker": speaker,
                "text": text,
            }
        )

    return extracted_data, conversation_data


def _get_audio_duration(file_path):
    try:
        audio = AudioSegment.from_file(file_path)
        return len(audio) / 1000.0  # seconds
    except Exception:
        return get_mp3_duration(file_path)


def _download_recording(recording_url, conversation_id, headers=None):
    """
    Download a recording to a local file, preserving the extension if possible.
    Returns the local file path or None.
    """
    if not recording_url:
        return None

    # Vapi can return recording as a nested object (dict). Normalize to a URL string.
    if isinstance(recording_url, dict):
        try:
            recording_url = _extract_recording_url(recording_url)
        except Exception:
            recording_url = None
    if not isinstance(recording_url, str) or not recording_url:
        return None

    try:
        guessed_ext = Path(recording_url.split("?")[0]).suffix
    except Exception:
        guessed_ext = ""
    if not guessed_ext:
        guessed_ext = ".mp3"
    local_path = Path(f"{conversation_id}{guessed_ext}")

    try:
        resp = requests.get(recording_url, headers=headers, timeout=60)
        resp.raise_for_status()
        with open(local_path, "wb") as f:
            f.write(resp.content)
        return str(local_path)
    except Exception as exc:
        print(f"Failed to download recording from {recording_url}: {exc}")
        if local_path.exists():
            try:
                local_path.unlink()
            except Exception:
                pass
        return None


def _process_post_call_artifacts(
    *,
    conversation_id,
    transcript,
    mobile_number,
    email_id=None,
    company_name=None,
    recording_url=None,
    intruption_handling_value=None,
    duration_seconds=None,
    defer_frontend_ingestion=False,
):
    """
    Shared post-call processing for both ElevenLabs and Vapi callbacks.
    Returns a dict with call artifacts (including recording refs and transformed transcript).
    """
    # Normalize recording_url for fallback transcription and reuse
    if isinstance(recording_url, dict):
        recording_url = _extract_recording_url(recording_url)

    intent_data = {}

    # Fallback: if transcript is missing or contains only system prompts, transcribe it NOW.
    # This ensures everything downstream (summary, intent, frontend) has a transcript.
    if not is_transcript_meaningful(transcript) and recording_url:
        print(f"[{conversation_id}] [post-call] Transcript missing or not meaningful. Attempting fallback Whisper transcription...")
        fallback_text = transcribe_audio_url(recording_url, call_id=conversation_id)
        if fallback_text:
            # Format it so _normalize_transcript_turns can parse it as a basic message
            print(f"[{conversation_id}] [post-call] Fallback transcription successful. {len(fallback_text)} chars recovered.")
            transcript = [{"role": "assistant", "message": fallback_text}]

    # Normalize existing transcript to define conversation_data for the summary block
    extracted_data, conversation_data = _normalize_transcript_turns(transcript)
    conversation_data_json = json.dumps(conversation_data)

    summary_analysis = {}
    if conversation_data:
        try:
            summary_analysis = agent_summary_analysis(conversation_data_json, call_id=conversation_id)
        except Exception as exc:
            print(f"[post-call] summary generation failed for {conversation_id}: {exc}")
            summary_analysis = {}

    missing_result_list = ["interruption_handling", "script_compliance", "conversational_control_and_recovery"]
    for missing_result in missing_result_list:
        response = summary_analysis.get(missing_result) if isinstance(summary_analysis, dict) else None
        if not response:
            continue
        response_value = response.get("value")
        response_phrase = response.get("phrases")
        if not response_value:
            continue
        response_question = (
            f"Analyze the AI sales pitch for the company named {company_name} in the context of {missing_result}. "
            f"Here's a brief summary of the category for reference: {response_value}. "
            f"Identify the main issues with the key phrases used ({response_phrase}) and explain why they didn't work. "
            f"Suggest improved alternatives in clear, simple language and complete explainatory manner to make the pitch more effective and lead to a sale."
        )
        try:
            ivy_result = solution(response_question, missing_result)
            ivy_responsee = purify_ivy_response(ivy_result)
        except Exception as exc:
            print(f"[post-call] refinement failed for {missing_result} in {conversation_id}: {exc}")
            ivy_responsee = response_value

        if missing_result == "interruption_handling" and intruption_handling_value is not None:
            lines = ivy_responsee.strip().split("\n")
            new_lines = []
            in_key_observations = False

            for line in lines:
                new_lines.append(line)
                if line.strip() == "Key Observations:":
                    in_key_observations = True
                elif in_key_observations and not line.strip().startswith("-"):
                    new_lines.insert(-1, f"- Agent handled the intruption {intruption_handling_value} times")
                    in_key_observations = False

            ivy_responsee = "\n".join(new_lines)

        summary_analysis[missing_result]["value"] = ivy_responsee

    summary_json = json.dumps(summary_analysis)
    output = process_transcript(extracted_data, call_id=conversation_id)
    transformed_transcript = transform_transcript(output, call_id=conversation_id)

    # Download/upload recording (optional)
    auth_headers = None
    vapi_credentials = resolve_vapi_credentials()
    if vapi_credentials.api_key:
        auth_headers = {"Authorization": f"Bearer {vapi_credentials.api_key}"}

    # Vapi sometimes provides recording as an object. Normalize it once here.
    if isinstance(recording_url, dict):
        recording_url = _extract_recording_url(recording_url)
    if recording_url is not None and not isinstance(recording_url, str):
        recording_url = None
    if isinstance(recording_url, str) and not recording_url.strip():
        recording_url = None
    local_audio_path = None
    if recording_url:
        print(f"[post-call] recording_url for {conversation_id}: {recording_url}")
    if ENABLE_S3_UPLOAD and recording_url:
        local_audio_path = _download_recording(recording_url, conversation_id, headers=auth_headers)
        if local_audio_path:
            print(f"[post-call] downloaded recording to {local_audio_path}")
        else:
            print(f"[post-call] download failed for {recording_url}")
    elif recording_url:
        print(f"[post-call] skipping download/upload; using recording_url for {conversation_id}")

    s3_key = None
    mobile_number = mobile_number or "unknown-number"
    if ENABLE_S3_UPLOAD and local_audio_path:
        if duration_seconds is None:
            duration_seconds = _get_audio_duration(local_audio_path)
        s3_key = s3_boto_upload(mobile_number, conversation_id, file_path=local_audio_path)
    elif recording_url and not ENABLE_S3_UPLOAD:
        # Already logged above
        pass

    call_timestamp = timezone.now()
    if timezone.is_naive(call_timestamp):
        call_timestamp = timezone.make_aware(call_timestamp, IST_ZONE)
    display_timestamp = timezone.localtime(call_timestamp, IST_ZONE).strftime("%Y-%m-%d %H:%M:%S")

    # Prefer S3 key, fall back to direct recording URL so we still persist the call
    final_recording_ref = s3_key or recording_url
    ingestion_recording_ref = s3_key or final_recording_ref

    structured_data = generate_json_structure(
        email_id,
        company_name or "Darwix AI",
        display_timestamp,
        None,
        None,
        final_recording_ref,
        duration_seconds,
        transformed_transcript,
        summary_json,
    )
    from .models import PostCallDetails, CallStatus, CallResult

    # Idempotency across processes:
    # web + scheduler may both attempt to finalize the same call if the provider retries webhooks.
    # PostCallDetails has no unique constraint, so keep it stable by updating the most recent row.
    try:
        existing = PostCallDetails.objects.filter(conversation_id=conversation_id).order_by("-id").first()
        if existing:
            existing.phone_number = mobile_number
            existing.s3_key = final_recording_ref or ""
            existing.transcript = extracted_data
            existing.output_structure = structured_data
            existing.save(update_fields=["phone_number", "s3_key", "transcript", "output_structure"])
        else:
            PostCallDetails.objects.create(
                phone_number=mobile_number,
                conversation_id=conversation_id,
                s3_key=final_recording_ref or "",
                transcript=extracted_data,
                output_structure=structured_data,
            )
    except Exception as exc:
        print(f"[post-call] Failed to upsert PostCallDetails: {exc}")

    # --- POPULATE PUBSUB TABLE 2 (CallResult) ---
    try:
        def _extract_summary_text(summary_payload) -> str:
            if isinstance(summary_payload, dict):
                summary_node = summary_payload.get("summary")
                if isinstance(summary_node, dict):
                    value = summary_node.get("value")
                    if isinstance(value, str):
                        return value.strip()
                value = summary_payload.get("value")
                if isinstance(value, str):
                    return value.strip()
                return json.dumps(summary_payload, ensure_ascii=False)
            if isinstance(summary_payload, str):
                return summary_payload.strip()
            return ""

        def _extract_simple_transcript(transformed_payload):
            """
            Normalize transcript into [{'speaker': 'bot'|'human', 'text': '...'}]
            """
            if isinstance(transformed_payload, list):
                out = []
                for turn in transformed_payload:
                    if not isinstance(turn, dict):
                        continue
                    role = (turn.get("role") or turn.get("speaker") or "").lower()
                    text = turn.get("message") or turn.get("text") or turn.get("content") or ""
                    if not text:
                        continue
                    speaker = "bot" if role in ("assistant", "agent", "bot") else "human"
                    out.append({"speaker": speaker, "text": str(text)})
                if out:
                    return out
            if isinstance(transformed_payload, dict):
                segments = transformed_payload.get("results", {}).get("audio_segments") or []
                out = []
                for seg in segments:
                    if not isinstance(seg, dict):
                        continue
                    text = seg.get("transcript") or ""
                    if not text:
                        continue
                    speaker_label = (seg.get("speaker_label") or "").lower()
                    speaker = "bot" if speaker_label in ("agent", "assistant") else "human"
                    out.append({"speaker": speaker, "text": str(text)})
                if out:
                    return out
            return []

        simple_summary = _extract_summary_text(summary_analysis)
        simple_transcript = _extract_simple_transcript(extracted_data)
        
        CallResult.objects.update_or_create(
            conversation_id=conversation_id,
            defaults={
                "phone_number": mobile_number,
                "call_time": timezone.now(),  # Approximate completion time
                "duration_seconds": duration_seconds,
                "summary": simple_summary,
                "transcript": simple_transcript,
                "recording_url": final_recording_ref,
            },
        )
    except Exception as e:
        print(f"[post-call] Failed to save CallResult: {e}")
    # ---------------------------------------------

    ingestion_payload = {
        "conversation_id": conversation_id,
        "email_id": email_id,
        "recording_ref": ingestion_recording_ref,
        "duration_seconds": duration_seconds,
        "response_data": transformed_transcript,
        "summary_data": summary_json,
        "mobile_number": mobile_number,
        "company_name": company_name,
    }

    if not defer_frontend_ingestion:
        try:
            ingest_post_call_to_frontend(**ingestion_payload)
        except Exception as exc:
            print(f"[post-call] frontend ingestion failed for {conversation_id}: {exc}")

    if not final_recording_ref:
        print(f"[post-call] No recording reference for {conversation_id}; saved transcript only")

    return {
        "s3_key": s3_key,
        "final_recording_ref": final_recording_ref,
        "ingestion_recording_ref": ingestion_recording_ref,
        "duration_seconds": duration_seconds,
        "transformed_transcript": transformed_transcript,
        "summary_json": summary_json,
        "mobile_number": mobile_number,
        "email_id": email_id,
        "company_name": company_name,
        "intent_data": intent_data,
    }


def _extract_recording_url(recording):
    """
    Vapi may return recording as a string URL or an object with url/file fields.
    """
    if not recording:
        return None
    if isinstance(recording, str):
        return recording
    if isinstance(recording, dict):
        # Common shapes:
        # { "url": "...", "file": "...", "recording": "...", "stereoUrl": "...", "mono": { "combinedUrl": "...", ... } }
        return (
            recording.get("url")
            or recording.get("file")
            or recording.get("recording")
            or recording.get("combinedUrl")
            or recording.get("stereoUrl")
            or (recording.get("mono") or {}).get("combinedUrl")
            or (recording.get("mono") or {}).get("assistantUrl")
            or (recording.get("mono") or {}).get("customerUrl")
        )
    return None


def _release_rows_count(release_result) -> int:
    if isinstance(release_result, dict):
        if "rows_affected" in release_result:
            try:
                return int(release_result.get("rows_affected") or 0)
            except (TypeError, ValueError):
                return 0
        if "released" in release_result:
            return 1 if bool(release_result.get("released")) else 0
        return 0
    try:
        return int(release_result or 0)
    except (TypeError, ValueError):
        return 0


def _log_release_result(prefix: str, call_id: str, release_result) -> int:
    released_rows = _release_rows_count(release_result)
    if released_rows > 0:
        print(f"[{prefix}] Released seat for {call_id} (rows_affected={released_rows}).")
    else:
        print(
            f"[{prefix}] No tracked seat to release for {call_id} "
            f"(rows_affected={released_rows}; already released or different process)."
        )
    return released_rows


@csrf_exempt
def trigger_call(request):
    if request.method == "POST":
        try:
            if request.POST:
                data = request.POST
            else:
                try:
                    body = request.body.decode("utf-8") if request.body else ""
                    data = json.loads(body) if body else {}
                except (UnicodeDecodeError, json.JSONDecodeError):
                    data = {}
            print(data)
            def _get_field(*keys, default=None):
                for key in keys:
                    value = data.get(key) or data.get(f"amp;{key}")
                    if value not in (None, ""):
                        return value
                return default

            action = _get_field("action")
            voice_id = _get_field("voice_id")
            phone_number = _get_field("to", "phone_number")
            agent_name = _get_field("agent_name")
            email = _get_field("email")
            client_name = _get_field("client_name", "fullname", "full_name", "customer_name")
            client_gender = _get_field("client_gender", "customer_gender", "caller_gender")
            company_name = _get_field("company")
            requested_assistant_id = _get_field("assistant_id", "assistantId", "agent_id")
            language = _get_field("language")
            personality = _get_field("agent_personality")
            agent_gender = _get_field("gender")
            industry = _get_field("industry")
            useCase = _get_field("useCase")
            company_id = _get_field("company_id")

            if isinstance(action, str):
                action = action.strip().lower()
            if action and action != "make_call":
                return JsonResponse({"error": "Unsupported action"}, status=400)
            client_name = str(client_name or "").strip()
            client_gender = str(client_gender or "").strip()
            if not client_gender:
                client_gender = str(agent_gender or "").strip()
            if isinstance(useCase, str):
                useCase = useCase.strip()
            if requested_assistant_id is not None:
                requested_assistant_id = str(requested_assistant_id).strip() or None
            if company_id is not None:
                company_id = str(company_id).strip() or None

            print("industry:", industry)
            print("useCase:", useCase)
            print("gender:", agent_gender)
            print("client_name:", client_name)
            print("client_gender:", client_gender)
            print("company_id:", company_id)
            print("requested_assistant_id:", requested_assistant_id)

            AGENT_ID, resolved_company_name, _ = _resolve_assistant_context(
                company_name=company_name,
                industry=industry,
                use_case=useCase,
                requested_assistant_id=requested_assistant_id,
            )
            company_label = resolved_company_name or "default"
            first_message = _resolve_first_message(
                resolved_company_name,
                language,
                industry=industry,
                use_case=useCase,
            )

            print(f"Resolved agent id {AGENT_ID} for company '{company_label}'")

            # Prefer per-assistant local system prompt when configured; otherwise keep existing behavior.
            model_override = _build_local_assistant_model_override(
                AGENT_ID,
                company_name=resolved_company_name,
                industry=industry,
                use_case=useCase,
            )
            skip_model_override = (
                AGENT_ID in {
                    DARWIX_SAFETY_AGENT_ASSISTANT_ID,
                    MOTILAL_OSWAL_LEAD_QUALIFICATION_ASSISTANT_ID,
                    MOTILAL_OSWAL_CX_ASSISTANT_ID,
                }
            )
            if not model_override and not skip_model_override:
                model_override = build_gemini_model_override(
                    company_name=resolved_company_name,
                    industry=industry,
                    use_case=useCase,
                )

            dynamic_variables = {
                "agent_name": agent_name,
                "customer_phone": phone_number,
                "agent_id": AGENT_ID,
                "company_name": resolved_company_name,
                "email": email,
                "voice_id": voice_id,
                "language": language,
                "client_name": client_name,
                "customer_name": client_name,
                "client_gender": client_gender,
            }
            if company_id:
                dynamic_variables["company_id"] = company_id
            if personality:
                dynamic_variables["personality"] = personality
            if agent_gender:
                dynamic_variables["agent_gender"] = agent_gender

            first_message = _render_template(first_message, dynamic_variables)
            if model_override:
                model_override = _apply_template_to_model_override(
                    model_override,
                    dynamic_variables,
                )

            vapi_credentials = resolve_vapi_credentials(AGENT_ID)
            if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
                return JsonResponse(
                    {"error": "VAPI credentials are not configured"},
                    status=500
                )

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
            # Force-enable monitor so Vapi returns monitor.listenUrl for Azure STT bridge.
            assistant_overrides["monitorPlan"] = {
                "listenEnabled": True,
                "controlEnabled": False,
                "listenAuthenticationEnabled": False,
            }

            # Attach Custom Knowledge Base for IPV
            if company_label == "IPV":
                # TODO: Replace with the actual Knowledge Base ID obtained from scripts/register_kb.py
                # You need to deploy this app to a public URL and run the registration script first.
                IPV_KB_ID = "81912f62-6901-4e4a-9a93-4d39604d8c92" 
                if "model" not in assistant_overrides:
                    assistant_overrides["model"] = {
                        "provider": "google",
                        "model": "gemini-2.5-flash",
                    }
                assistant_overrides["model"]["knowledgeBaseId"] = IPV_KB_ID
                # Keep local/system override if already set; otherwise provide a default KB instruction.
                if not assistant_overrides["model"].get("messages"):
                    assistant_overrides["model"]["messages"] = [
                        {
                            "role": "system",
                            "content": (
                                "You are the Inflection Point Ventures (IPV) Event Assistant. "
                                "You must use the attached custom knowledge base to answer questions that you don't know anything about. "
                                "If relevant context is not found in the knowledge base, ask a clarifying question "
                                "or state briefly that the information is not available in the provided documents."
                            ),
                        }
                    ]


            payload = {
                "assistantId": AGENT_ID,
                "phoneNumberId": vapi_credentials.phone_number_id,
                "assistantOverrides": assistant_overrides,
                "customer": {
                    "number": phone_number,
                },
                "name": f"{company_label}"
            }
            if agent_name:
                payload["customer"]["name"] = agent_name
            if email:
                payload["customer"]["email"] = email
            call_metadata = {}
            if company_id:
                call_metadata["company_id"] = company_id
            if email:
                call_metadata["email_id"] = email
            if client_name:
                call_metadata["client_name"] = client_name
            if call_metadata:
                payload["metadata"] = call_metadata
            print(payload)

            response = requests.post(
                "https://api.vapi.ai/call",
                headers={
                    "Authorization": f"Bearer {vapi_credentials.api_key}",
                    "Content-Type": "application/json"
                },
                json=payload,
                timeout=30,
            )
            print(response.text)
            try:
                outcomeee = response.json()
            except ValueError:
                outcomeee = {"raw": response.text}

            conversation_id = _extract_vapi_call_id(outcomeee)
            transcript_path = None

            if conversation_id:
                CallStatus.objects.create(
                    conversation_id=conversation_id,
                    email_id=email,
                    phone_number=phone_number,
                    company_name=resolved_company_name,
                    use_case=useCase or None,
                )
                if isinstance(outcomeee, dict) and "conversation_id" not in outcomeee:
                    outcomeee["conversation_id"] = conversation_id
                transcript_path = f"/ws/transcript/{conversation_id}/"

            listen_url = None
            if isinstance(outcomeee, dict):
                monitor_block = outcomeee.get("monitor")
                if not isinstance(monitor_block, dict):
                    monitor_block = {}
                    outcomeee["monitor"] = monitor_block
                listen_url = monitor_block.get("listenUrl")
                print("listen_url:", listen_url)
                # If listenUrl is missing in the creation response, fetch call details to see if Vapi populated it later.
                if not listen_url and conversation_id:
                    details = _fetch_vapi_call_details(conversation_id)
                    if isinstance(details, dict):
                        monitor_details = details.get("monitor") or {}
                        if isinstance(monitor_details, dict):
                            listen_url = monitor_details.get("listenUrl") or listen_url
                            monitor_block.update(monitor_details)
                            outcomeee["monitor"] = monitor_block
                if transcript_path:
                    scheme = "wss" if request.is_secure() else "ws"
                    base_host = request.get_host()
                    transcript_url = f"{scheme}://{base_host}{transcript_path}"
                    monitor_block["transcriptSocketPath"] = transcript_path
                    monitor_block["transcriptSocketUrl"] = transcript_url
            if listen_url:
                try:
                    start_realtime_transcription(
                        listen_url,
                        language_code=language,
                        call_id=conversation_id,
                        company_name=resolved_company_name or company_label,
                    )
                except Exception as exc:
                    print(f"Azure transcription failed to start: {exc}")

            return JsonResponse(outcomeee, status=response.status_code)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return JsonResponse({"message": "Send a POST request with 'phone' field."}, status=400)




# voice_app/webhook_views.py
import hmac
import hashlib
import time
import json
from django.http import HttpResponse, HttpResponseForbidden

ELEVEN_SECRET = settings.ELEVEN_SECRET.encode()

from .models import PostCallDetails,CallStatus
from pydub import AudioSegment
from app.models import ScheduledTask


def _fetch_vapi_call_details(call_id, return_error=False):
    vapi_credentials = resolve_vapi_credentials()
    if not vapi_credentials.api_key:
        print("VAPI_API_KEY is not configured; cannot fetch Vapi call details.")
        if return_error:
            return None, {"status_code": None, "body": "VAPI_API_KEY is not configured"}
        return None
    try:
        # Vapi call detail endpoint is singular: /call/{id}
        resp = requests.get(
            f"https://api.vapi.ai/call/{call_id}",
            headers={
                "Authorization": f"Bearer {vapi_credentials.api_key}",
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"Failed to fetch Vapi call details ({resp.status_code}): {resp.text}")
            if return_error:
                return None, {"status_code": resp.status_code, "body": resp.text}
            return None
        data = resp.json()
        if return_error:
            return data, None
        return data
    except Exception as exc:
        print(f"Error while fetching Vapi call details: {exc}")
        if return_error:
            return None, {"status_code": None, "body": str(exc)}
        return None


@csrf_exempt
def elevenlabs_postcall_webhook(request):
    """Handles post-call webhook from ElevenLabs"""
    if request.method != "POST":
        return HttpResponseForbidden("Invalid method")
    print("!! webhook called")
    signature = request.headers.get("ElevenLabs-Signature")
    if not signature:
        return HttpResponseForbidden("Missing signature")

    try:
        parts = dict(p.split("=") for p in signature.split(","))
        timestamp = parts["t"]
        received_hash = parts["v0"]
    except Exception:
        return HttpResponseForbidden("Malformed signature")
    print("!! webhook called")

    # Validate timestamp (within 5 mins)
    if abs(time.time() - int(timestamp)) > 300:
        return HttpResponseForbidden("Stale timestamp")

    message = f"{timestamp}.{request.body.decode()}".encode()
    computed_hash = hmac.new(ELEVEN_SECRET, message, hashlib.sha256).hexdigest()

    if not hmac.compare_digest(received_hash, computed_hash):
        return HttpResponseForbidden("Invalid signature")
    # call_ended = requests.get("https://dev.darwix.ai/webservice/rest/server.php?wstoken=cbaeb4a45ba63fd9f4c7e5dbd3387b73&wsfunction=local_learningnudges_get_call_status_by_email&moodlewsrestformat=json&email=user.payzli@darwix.ai")


    # ✅ Signature verified, process the payload
    
    payload = json.loads(request.body)
    print(payload)
    event_type = payload.get("type")
    if event_type == "post_call_transcription":
        data = payload.get("data")
        conversation_id = payload["data"].get("conversation_id")
        print(conversation_id)


        email_id = CallStatus.objects.filter(conversation_id=conversation_id).first().email_id
        company_name = CallStatus.objects.filter(conversation_id=conversation_id).first().company_name
        print(email_id)
        CallStatus.objects.filter(conversation_id=conversation_id).update(status="completed")
        
        def _worker():
            try:
                mobile_number = payload["data"]["metadata"]["phone_call"]["external_number"]
                transcript = payload["data"]["transcript"]
                intruption_handling_value = payload["data"]["analysis"]["data_collection_results"]["intruption_handling"]["value"]

                print(intruption_handling_value,"intruption_handling_value")
                print(mobile_number)
                get_conversation_audio(conversation_id, ELEVEN_API_KEY)
                print("hello")
                duration = get_mp3_duration(f"{conversation_id}.mp3")
                s3_key = s3_boto_upload(mobile_number, conversation_id)
                transcript = payload["data"]["transcript"]
                extracted_data = []
                print("hello")
                for turn in transcript:
                    msg = turn.get("message")
                    if not msg:            # skip None / empty
                        continue
                    role = (turn.get("role") or "").lower()
                    start = turn.get("time_in_call_secs")
                    try:
                        start = float(start) if start is not None else 0.0
                    except (TypeError, ValueError):
                        start = 0.0
                    extracted_data.append({
                        "speaker": role if role in ("agent", "user") else "agent",
                        "text": msg,
                        "start_time": start,
                    })
                
                conversation_data = []
                for turn in transcript:
                    entry = {
                        "speaker": turn.get("role"),
                        "text": turn.get("message"),
                    }
                    conversation_data.append(entry)
                conversation_data_json = json.dumps(conversation_data)
                print(f'[{conversation_id}] Transcript: {conversation_data_json}')
                import asyncio
                

                summary_analysis = agent_summary_analysis(conversation_data_json, call_id=conversation_id)

                print("summary_analysis",summary_analysis)
                missing_result_list = ["interruption_handling","script_compliance", "conversational_control_and_recovery"]
                                
                for missing_result in missing_result_list:
                    response = summary_analysis.get(missing_result)
                    if response:
                        response_value = response.get("value")
                        response_phrase = response.get("phrases")
                        if response_value:
                            response_question = (
                                f"Analyze the AI sales pitch for the company named {company_name} in the context of {missing_result}. Here’s a brief summary of the category for reference: {response_value}. Identify the main issues with the key phrases used ({response_phrase}) and explain why they didn’t work. Suggest improved alternatives in clear, simple language and complete explainatory manner to make the pitch more effective and lead to a sale."
                            )
                            ivy_result = solution(response_question,missing_result)
                            ivy_responsee = purify_ivy_response(ivy_result)
                            if missing_result == "interruption_handling":

                                lines = ivy_responsee.strip().split("\n")
                                new_lines = []

                                in_key_observations = False

                                for line in lines:
                                    new_lines.append(line)
                                    if line.strip() == "Key Observations:":
                                        in_key_observations = True
                                    elif in_key_observations and line.strip().startswith("-") == False:
                                        new_lines.insert(-1, f"- Agent handled the intruption {intruption_handling_value} times")
                                        in_key_observations = False

                                output_text = "\n".join(new_lines)
                                summary_analysis[missing_result]["value"] = output_text

                            else: 
                                summary_analysis[missing_result]["value"] = ivy_responsee
                            # print(ivy_responsee)

                # summary_json = transform_summary(summary_analysis)
                summary_json = json.dumps(summary_analysis)
                print("summary_json")
                print(summary_json)


                output = process_transcript(extracted_data, call_id=conversation_id)

                transformed_transcript = transform_transcript(output, call_id=conversation_id)
                print("transformed_transcript")
                print(transformed_transcript)

                
                emp_email = email_id
                emp_store = "Darwix AI"
                actual_start_time = None
                actual_end_time = None

                print(duration)
                call_timestamp = timezone.now()
                if timezone.is_naive(call_timestamp):
                    call_timestamp = timezone.make_aware(call_timestamp, IST_ZONE)
                display_timestamp = timezone.localtime(call_timestamp, IST_ZONE).strftime("%Y-%m-%d %H:%M:%S")
                print(display_timestamp)
                structured_data = generate_json_structure(
                    emp_email,
                    emp_store,
                    display_timestamp,
                    actual_start_time,
                    actual_end_time,
                    s3_key,
                    duration,
                    transformed_transcript,
                    summary_json,
                )
                print(structured_data)
                # Step 5: Print result
                if s3_key:
                    call = PostCallDetails.objects.create(
                    phone_number=mobile_number,
                    conversation_id=conversation_id,
                    s3_key=s3_key,
                    transcript = extracted_data,
                    output_structure = structured_data
                    )

                    try:
                        ingest_post_call_to_frontend(
                            conversation_id=conversation_id,
                            email_id=emp_email,
                            recording_ref=s3_key,
                            duration_seconds=duration,
                            response_data=transformed_transcript,
                            summary_data=summary_json,
                            mobile_number=mobile_number,
                            company_name=emp_store,
                        )
                    except Exception as exc:
                        print(f"[elevenlabs webhook] frontend ingestion failed for {conversation_id}: {exc}")

                    print(f"✅ Audio uploaded to: s3://your-s3-bucket-name/{s3_key}")
                else:
                        print("❌ Failed to upload audio to S3")
            except Exception as e:
                print(f"[elevenlabs_postcall_webhook] worker failed: {e}")

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

        # print("✔️ Post-call data received:")
        # print(json.dumps(data, indent=2))
    elif event_type == "post_call_audio":
        return HttpResponse("Audio received", status=200)
    else:
        return HttpResponse("Ignored", status=200)
    return HttpResponse("OK", status=200)
    # except Exception as e:
    #     return HttpResponse(f"Failed to process: {str(e)}", status=500)


@csrf_exempt
def vapi_postcall_webhook(request):
    """
    Handles post-call notifications from Vapi by fetching artifacts and
    persisting audio/transcripts into PostCallDetails.
    """
    if request.method != "POST":
        return HttpResponseForbidden("Invalid method")

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload"}, status=400)

    call_id = payload.get("call_id") or payload.get("callId") or payload.get("id")
    if not call_id:
        return JsonResponse({"error": "call_id is required"}, status=400)
    if isinstance(call_id, str):
        call_id = call_id.strip()
    try:
        UUID(str(call_id))
    except (ValueError, TypeError, AttributeError):
        print(f"[vapi_postcall_webhook] invalid call_id payload received: {call_id!r}")
        return JsonResponse({"status": "ignored", "detail": "invalid call_id"}, status=200)

    if PROCESSED_CALLS.is_processed(call_id):
        return JsonResponse({"status": "already-processed"}, status=200)

    call_data, fetch_error = _fetch_vapi_call_details(call_id, return_error=True)
    if not call_data:
        err_status = (fetch_error or {}).get("status_code")
        err_body = str((fetch_error or {}).get("body") or "")
        err_lower = err_body.lower()
        if err_status == 400 and "id must be a valid uuid" in err_lower:
            print(f"[vapi_postcall_webhook] invalid UUID reported by Vapi for call {call_id}. Ignoring.")
            PROCESSED_CALLS.mark_once(call_id)
            return JsonResponse({"status": "ignored", "detail": "invalid call_id"}, status=200)

        vapi_status = call_data.get("status") if call_data else None
        if vapi_status in ("queued", "ringing", "in-progress"):
            print(f"[vapi_postcall_webhook] Call {call_id} is legitimately still {vapi_status} in Vapi. Deferring fallback.")
            return JsonResponse({"status": "ignored", "detail": f"call {vapi_status}"}, status=200)

        retention_tokens = ("retention window", "only covers the last 14 days", "exceeds your retention")
        if err_status == 400 and any(token in err_lower for token in retention_tokens):
            try:
                from app.models import CallResult, IncomingLead

                now = timezone.now()
                lead = IncomingLead.objects.filter(conversation_id=call_id).order_by("-id").first()
                phone_number = (lead.phone_number if lead else "") or ""
                if lead:
                    lead.status = "failed"
                    lead.processed_at = now
                    lead.error_message = "Call history unavailable in Vapi (retention window exceeded)."
                    lead.save(update_fields=["status", "processed_at", "error_message"])
                CallResult.objects.update_or_create(
                    conversation_id=call_id,
                    defaults={
                        "phone_number": str(phone_number)[:20],
                        "call_time": now,
                        "duration_seconds": 0,
                        "summary": "Call history unavailable in Vapi (retention window exceeded).",
                        "transcript": [],
                        "recording_url": None,
                        "sentiment": "Not Picked",
                    },
                )
                CallStatus.objects.filter(conversation_id=call_id).update(status="completed")
                release_result = CALL_LIMITER.release(call_id)
                _log_release_result("vapi_postcall_webhook", call_id, release_result)
                PROCESSED_CALLS.mark_once(call_id)
            except Exception as exc:
                print(f"[vapi_postcall_webhook] retention handling failed for {call_id}: {exc}")
            return JsonResponse({"status": "ignored", "detail": "retention-window"}, status=200)
        return JsonResponse({"error": "Unable to fetch call details from Vapi"}, status=502)

    artifact = call_data.get("artifact") or {}
    transcript = artifact.get("transcript") or []
    transcript_source = transcript
    recording_url = _extract_recording_url(artifact.get("recording") or artifact.get("recordingUrl"))
    duration_seconds = call_data.get("duration") or artifact.get("durationSeconds")
    ended_reason = call_data.get("endedReason") or call_data.get("ended_reason")
    ended_reason_str = str(ended_reason or "").strip()

    if ended_reason_str.lower() == "voicemail":
        try:
            from app.models import PubSubEvent
            PubSubEvent.objects.create(
                conversation_id=call_id,
                event_type="system",
                message="voicemail_detected"
            )
        except Exception as e:
            print(f"[vapi_postcall_webhook] failed to log voicemail event for {call_id}: {e}")

    customer = call_data.get("customer") or {}
    mobile_number = customer.get("number") or customer.get("phoneNumber") or ""
    email_id = customer.get("email")
    company_name = call_data.get("name")
    is_ipv_call = str(company_name or "").upper().startswith("IPV")
    call_metadata = call_data.get("metadata") or {}
    assistant_overrides = call_data.get("assistantOverrides") or {}
    assistant_metadata = (
        assistant_overrides.get("metadata") if isinstance(assistant_overrides, dict) else {}
    )
    if not isinstance(assistant_metadata, dict):
        assistant_metadata = {}
    assistant_variables = (
        assistant_overrides.get("variableValues") if isinstance(assistant_overrides, dict) else {}
    )
    if not isinstance(assistant_variables, dict):
        assistant_variables = {}
    company_id = (
        call_metadata.get("company_id")
        or call_metadata.get("companyId")
        or assistant_metadata.get("company_id")
        or assistant_metadata.get("companyId")
        or assistant_variables.get("company_id")
        or assistant_variables.get("companyId")
    )
    # Read the lead_id we stashed in metadata (customer.id is rejected by Vapi)
    customer_id = (
        assistant_metadata.get("lead_id")
        or call_metadata.get("lead_id")
    ) or None
    client_name = (
        call_metadata.get("client_name")
        or call_metadata.get("clientName")
        or assistant_metadata.get("client_name")
        or assistant_metadata.get("clientName")
        or assistant_variables.get("client_name")
        or assistant_variables.get("clientName")
    )
    if company_id is not None:
        company_id = str(company_id).strip() or None
    
    # Standardize company_id for IPV campaigns
    if is_ipv_call:
        company_id = "46"
    
    # IIFL Gold Loan campaign detection (additive, does not affect IPV)
    is_iifl_call = _is_iifl_call_identity(
        assistant_id=call_data.get("assistantId"),
        assistant_block=call_data.get("assistant") or call_data.get("assistantOverrides"),
        company_name=company_name,
        metadata_campaign=(call_metadata.get("campaign") or "").strip(),
        assistant_metadata=assistant_metadata,
        assistant_variables=assistant_variables,
        transcript_source=transcript_source,
        call_block=call_data,
        artifact=artifact,
    )
        
    if isinstance(client_name, str):
        client_name = client_name.strip() or None
    if not email_id:
        email_id = (
            call_metadata.get("email_id")
            or call_metadata.get("email")
            or assistant_variables.get("email_id")
            or assistant_variables.get("email")
        )
    if isinstance(email_id, str):
        email_id = email_id.strip() or None

    # Fall back to stored call status metadata if missing
    status_obj = CallStatus.objects.filter(conversation_id=call_id).first()
    if status_obj:
        email_id = email_id or status_obj.email_id
        company_name = company_name or status_obj.company_name

    metadata_campaign = (call_metadata.get("campaign") or "").strip()

    # Look up IncomingLead for missing metadata natively dropped by Vapi in fallback
    if is_ipv_call:
        try:
            from app.models import IncomingLead
            lead_record = None
            
            # Normalize phone for robust lookup
            search_phone = "".join(ch for ch in str(mobile_number or "") if ch.isdigit())
            if search_phone.startswith("91") and len(search_phone) > 10:
                search_phone = search_phone[2:]
                
            # Primary lookup: by customer ID (IncomingLead ID)
            if customer_id and str(customer_id).isdigit():
                try:
                    lead_record = IncomingLead.objects.get(id=int(customer_id))
                except (IncomingLead.DoesNotExist, ValueError):
                    lead_record = None

            # Secondary lookup: by conversation ID
            if not lead_record and call_id:
                lead_record = IncomingLead.objects.filter(conversation_id=call_id).order_by("-id").first()
            if not lead_record and search_phone:
                # Try both exact and suffix matches for robustness
                lead_record = IncomingLead.objects.filter(
                    Q(phone_number__icontains=search_phone) | Q(phone_number=mobile_number)
                ).order_by("-id").first()
                
            if lead_record:
                client_name = client_name or lead_record.full_name
                metadata_campaign = metadata_campaign or lead_record.campaign
                # Also ensure email_id is captured if missing
                email_id = email_id or lead_record.email
        except Exception as exc:
            print(f"[vapi_postcall_webhook] failed reading IncomingLead for {call_id}: {exc}")

    campaign_tags = {tag for tag in (company_name, metadata_campaign) if tag}
    requires_march_followup_gate = (
        ipv_pan_india_crm_leads_campaign_service.PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME in campaign_tags
        or ipv_meta_form_leads_campaign_service.META_FORM_LEADS_MARCH_CAMPAIGN_NAME in campaign_tags
        or ipv_re_engagement_call_campaign_service.RE_ENGAGEMENT_CALL_MARCH_CAMPAIGN_NAME in campaign_tags
    )

    ended_is_error = any(
        token in str(ended_reason_str or "").lower()
        for token in ("error", "failed", "unavailable")
    )

    # Extract optional interruption handling metric if Vapi returns one
    analysis_block = artifact.get("analysis") if isinstance(artifact, dict) else None
    intruption_handling_value = None
    if isinstance(analysis_block, dict):
        intruption_handling_value = analysis_block.get("interruptionCount")

    not_picked_reasons = ("customer-busy", "customer-did-not-answer", "ring-timeout")
    if not recording_url and not ended_is_error and ended_reason_str.lower() not in not_picked_reasons:
        retry_count = PROCESSED_CALLS.increment_retry(call_id)
        if retry_count <= 3:
            transcript_preview = ""
            transcript_len = 0
            if isinstance(transcript, list):
                transcript_len = len(transcript)
                try:
                    transcript_preview = json.dumps(transcript[:2])[:300]
                except Exception:
                    transcript_preview = ""
            elif isinstance(transcript, str):
                transcript_len = len(transcript)
                transcript_preview = transcript[:300]
            print(
                f"[vapi_postcall_webhook] retry payload for {call_id}: "
                f"attempt={retry_count}/3 "
                f"duration_seconds={duration_seconds} "
                f"ended_reason={ended_reason_str or 'n/a'} "
                f"transcript_type={type(transcript).__name__} "
                f"transcript_len={transcript_len} "
                f"transcript_preview={transcript_preview}"
            )
            print(f"[vapi_postcall_webhook] [{call_id}] recording_url missing (attempt {retry_count}/3). Waiting for retry.")
            return JsonResponse({"status": "ignored", "detail": "recording pending"}, status=200)
        print(f"[vapi_postcall_webhook] [{call_id}] recording_url missing after {retry_count} attempts. Proceeding without recording.")

        # Force missing recording calls into the "Customer Busy" bucket so ingestion/dashboard map correctly
        if not ended_reason_str or ended_reason_str.lower() not in ("customer-busy", "customer-did-not-answer", "declined", "error", "failed", "unavailable"):
            print(f"[vapi_postcall_webhook] Forcing ended_reason_str to 'customer-busy' for {call_id} because recording never arrived.")
            ended_reason_str = "customer-busy"

    if not PROCESSED_CALLS.mark_once(call_id):
        return JsonResponse({"status": "already-processed"}, status=200)

    # Release is now deferred to the end of _worker for full lifecycle completion.
    # CALL_LIMITER.release(call_id)
    CallStatus.objects.filter(conversation_id=call_id).update(
        email_id=email_id or F("email_id"),
        company_name=company_name or F("company_name"),
    )

    def _worker(
        call_id,
        transcript,
        mobile_number,
        email_id,
        client_name,
        company_name,
        company_id,
        recording_url,
        intruption_handling_value,
        duration_seconds,
        is_ipv_call,
        is_iifl_call,
        ended_reason_str,
        ended_is_error,
        requires_march_followup_gate,
    ):
        try:
            artifacts = _process_post_call_artifacts(
                conversation_id=call_id,
                transcript=transcript,
                mobile_number=mobile_number,
                email_id=email_id,
                company_name=company_name,
                recording_url=recording_url,
                intruption_handling_value=intruption_handling_value,
                duration_seconds=duration_seconds,
                defer_frontend_ingestion=True,
            )
            # --- IIFL BRANCH START (additive, does not affect IPV) ---
            if is_iifl_call:
                print(f"[vapi_postcall_webhook] Detected IIFL Gold Loan call for {call_id}. Processing.")
                try:
                    _apply_iifl_call_result_updates(
                        call_id=call_id,
                        transcript_source=transcript,
                        artifacts=artifacts,
                        mobile_number=mobile_number,
                        email_id=email_id,
                        company_name=company_name,
                        duration_seconds=duration_seconds,
                        recording_url=recording_url,
                        ended_reason=ended_reason_str,
                        call_time=timezone.now(),
                    )
                    print(f"[vapi_postcall_webhook] IIFL post-call processing completed for {call_id}.")
                except Exception as exc:
                    print(f"[vapi_postcall_webhook] IIFL post-call update failed for {call_id}: {exc}")
                finally:
                    # Release seat for IIFL call.
                    try:
                        release_result = CALL_LIMITER.release(call_id)
                        _log_release_result("vapi_postcall_webhook", call_id, release_result)
                    except Exception as exc:
                        print(f"[vapi_postcall_webhook] Failed to release seat for IIFL {call_id}: {exc}")
                return  # Exit early; IIFL complete. Do not run IPV logic.

            # --- IIFL BRANCH END ---

            intent = None
            # Trigger analysis if we have a transcript OR if the user specifically requested analysis for all calls with audio
            if is_ipv_call and (transcript or recording_url):
                try:
                    transcript_text = ""
                    if isinstance(transcript, list):
                        transcript_text = "\n".join([f"{t.get('role', '')}: {t.get('message', '')}" for t in transcript])
                    elif isinstance(transcript, str):
                        transcript_text = transcript

                    # Step 1: Call analysis if we have a transcript OR a recording (for audio-based analysis/fallback)
                    if (transcript_text and transcript_text.strip()) or recording_url:
                        from app.services.ipv_interest_analysis import analyze_ipv_interest_outcome
                        intent_data = analyze_ipv_interest_outcome(transcript_text, recording_url, call_id=call_id)
                        intent = intent_data.get("final_intent")
                        ai_transcript = intent_data.get("final_transcript")
                        if intent:
                            print(f"DEBUG: [vapi_postcall_webhook] [{call_id}] Analyzed Intent: {intent}")
                            from app.models import CallResult
                            CallResult.objects.filter(conversation_id=call_id).update(sentiment=intent)

                        # If Vapi failed to transcribe but our AI succeeded, use the AI transcript
                        if not transcript_text and ai_transcript:
                            print(f"DEBUG: [vapi_postcall_webhook] [{call_id}] Falling back to AI transcript for artifacts.")
                            transcript = ai_transcript
                except Exception as e:
                    print(f"[vapi_postcall_webhook] Intent analysis failed: {e}")

            try:
                from app.services.ipv.ingestion_fields import build_ipv_ingestion_fields

                frontend_email_id = None
                frontend_account_list = None
                extra_fields = None
                if is_ipv_call:
                    frontend_email_id = "manager.ipv@darwix.ai"
                    frontend_account_list = resolve_account_list(frontend_email_id)
                    extra_fields = build_ipv_ingestion_fields(
                        ended_reason=ended_reason_str,
                        transcript=(artifacts or {}).get("transformed_transcript") or {},
                        duration_seconds=(artifacts or {}).get("duration_seconds") or duration_seconds,
                        force_error=ended_is_error,
                    )
                    # company_id is already applied via account_list_override; do NOT include it
                    # as an extra_fields key since the frontend API rejects unknown parameters.

                else:
                    resolved_email_id = (artifacts or {}).get("email_id") or email_id
                    if isinstance(resolved_email_id, str):
                        resolved_email_id = resolved_email_id.strip() or None
                    frontend_email_id = resolved_email_id
                    if company_id:
                        frontend_account_list = str(company_id)
                    elif frontend_email_id:
                        frontend_account_list = resolve_account_list(frontend_email_id)

                print(
                    f"[vapi_postcall_webhook] frontend target for {call_id}: "
                    f"email={frontend_email_id or 'default'} "
                    f"account_list={frontend_account_list or 'default'} "
                    f"company_id={company_id or 'n/a'}"
                )

                ingest_post_call_to_frontend(
                    conversation_id=call_id,
                    email_id=(artifacts or {}).get("email_id") or email_id,
                    # Prefer our finalized ref (S3 key) so dashboard "Listen" becomes an S3/presigned URL.
                    recording_ref=(artifacts or {}).get("ingestion_recording_ref") or recording_url,
                    duration_seconds=(artifacts or {}).get("duration_seconds") or duration_seconds,
                    response_data=(artifacts or {}).get("transformed_transcript") or {},
                    summary_data=(artifacts or {}).get("summary_json") or "",
                    mobile_number=(artifacts or {}).get("mobile_number") or mobile_number,
                    company_name=(artifacts or {}).get("company_name") or company_name,
                    client_name=client_name,
                    campaign_label_override=metadata_campaign,
                    account_list_override=frontend_account_list,
                    agent_sentiment_override=intent,
                    email_id_override=frontend_email_id,
                    extra_fields=extra_fields,
                )
            except Exception as exc:
                print(f"[vapi_postcall_webhook] frontend ingestion failed for {call_id}: {exc}")

            try:
                CallStatus.objects.filter(conversation_id=call_id).update(
                    status="completed",
                    email_id=email_id or F("email_id"),
                    company_name=company_name or F("company_name"),
                    phone_number=mobile_number or F("phone_number"),
                )
            except Exception as exc:
                print(f"[vapi_postcall_webhook] failed updating CallStatus for {call_id}: {exc}")
        except Exception as exc:
            print(f"[vapi_postcall_webhook] worker failed for {call_id}: {exc}")
        finally:
            # Always release limiter slot even if post-call processing crashes.
            try:
                release_result = CALL_LIMITER.release(call_id)
                _log_release_result("vapi_postcall_webhook", call_id, release_result)
            except Exception as exc:
                print(f"[vapi_postcall_webhook] Failed to release seat for {call_id}: {exc}")

    t = threading.Thread(
        target=_worker,
        args=(
            call_id,
            transcript,
            mobile_number,
            email_id,
            client_name,
            company_name,
            company_id,
            recording_url,
            intruption_handling_value,
            duration_seconds,
            is_ipv_call,
            is_iifl_call,
            ended_reason_str,
            ended_is_error,
            requires_march_followup_gate,
        ),
        daemon=True,
    )
    t.start()

    return JsonResponse({"status": "processing_background"}, status=200)


@csrf_exempt
def vapi_server_webhook(request):
    """
    Handles Vapi Server URL events (recommended). Processes end-of-call-report or
    status-update (ended) to trigger post-call analysis automatically.
    """
    if request.method != "POST":
        return HttpResponseForbidden("Invalid method")

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload"}, status=400)

    message = payload.get("message") or {}
    msg_type = message.get("type")
    call_block = message.get("call") or {}
    call_id = call_block.get("id")

    if not call_id:
        return JsonResponse({"error": "call id missing"}, status=400)

    if msg_type in ("conversation-update", "speech-update"):
        call_meta = CALL_LIMITER.get(call_id)
        if isinstance(call_meta, dict) and call_meta.get("time_to_answer_seconds") is not None:
            return JsonResponse({"status": "ok"}, status=200)

        tta_value = CALL_LIMITER.mark_answered(call_id)
        call_metadata = call_block.get("metadata") or {}
        if tta_value is None:
            started_at = _parse_datetime_value(
                call_block.get("startedAt")
                or call_block.get("startAt")
                or call_block.get("createdAt")
                or call_block.get("startedAtEpoch")
                or call_block.get("createdAtEpoch")
                or call_block.get("startedAtMs")
            )
            if started_at:
                tta_value = max(
                    0, int(round((datetime.now(dt_timezone.utc) - started_at).total_seconds()))
                )
            else:
                call_time_value = _parse_call_time_ist(call_metadata.get("call_time"))
                if call_time_value:
                    tta_value = max(
                        0, int(round((datetime.now(IST_ZONE) - call_time_value).total_seconds()))
                    )

        return JsonResponse({"status": "ok"}, status=200)

    artifact = message.get("artifact") or call_block.get("artifact") or {}
    if not artifact:
        fetched = _fetch_vapi_call_details(call_id)
        if isinstance(fetched, dict):
            artifact = fetched.get("artifact") or {}
            call_block = fetched or call_block

    try:
        print(f"DEBUG: Received Vapi Message Type: {msg_type}")
        is_end_report = msg_type == "end-of-call-report"
        is_status_end = msg_type == "status-update" and message.get("status") == "ended"
        
        if not (is_end_report or is_status_end):
            return JsonResponse({"status": "ignored"}, status=200)

        call_meta = CALL_LIMITER.get(call_id)

        print("DEBUG: Processing End of Call Report/Status")

        transcript_source = _extract_vapi_transcript_source(message, call_block, artifact)
        if isinstance(transcript_source, str):
            transcript_source = [{"role": "assistant", "message": transcript_source}]

        recording_url = (
            artifact.get("recordingUrl")
            or artifact.get("stereoRecordingUrl")
            or _extract_recording_url(artifact.get("recording"))
        )
        print(f"DEBUG: Recording URL: {recording_url}")
        
        duration_seconds = (
            call_block.get("duration")
            or call_block.get("durationSeconds")
            or artifact.get("durationSeconds")
        )

        customer = call_block.get("customer") or {}
        mobile_number = customer.get("number") or customer.get("phoneNumber") or ""
        email_id = customer.get("email")
        company_name = call_block.get("name") or call_block.get("assistantName")
        campaign_label = (company_name or "").strip()
        call_metadata = call_block.get("metadata") or {}
        assistant_overrides = call_block.get("assistantOverrides") or {}
        assistant_metadata = (
            assistant_overrides.get("metadata") if isinstance(assistant_overrides, dict) else {}
        )
        if not isinstance(assistant_metadata, dict):
            assistant_metadata = {}
        assistant_variables = (
            assistant_overrides.get("variableValues") if isinstance(assistant_overrides, dict) else {}
        )
        if not isinstance(assistant_variables, dict):
            assistant_variables = {}
        company_id = (
            call_metadata.get("company_id")
            or call_metadata.get("companyId")
            or assistant_metadata.get("company_id")
            or assistant_metadata.get("companyId")
            or assistant_variables.get("company_id")
            or assistant_variables.get("companyId")
        )
        # Read the lead_id we stashed in metadata (customer.id is rejected by Vapi)
        customer_id = (
            assistant_metadata.get("lead_id")
            or call_metadata.get("lead_id")
        ) or None
        requested_client_name = (
            call_metadata.get("client_name")
            or call_metadata.get("clientName")
            or assistant_metadata.get("client_name")
            or assistant_metadata.get("clientName")
            or assistant_variables.get("client_name")
            or assistant_variables.get("clientName")
        )
        if company_id is not None:
            company_id = str(company_id).strip() or None
        
        if isinstance(requested_client_name, str):
            requested_client_name = requested_client_name.strip() or None
        if not email_id:
            email_id = (
                call_metadata.get("email_id")
                or call_metadata.get("email")
                or assistant_variables.get("email_id")
                or assistant_variables.get("email")
            )
        if isinstance(email_id, str):
            email_id = email_id.strip() or None
        metadata_campaign = (call_metadata.get("campaign") or "").strip()
        limiter_campaign = (call_meta or {}).get("campaign") or ""
        campaign_tags = {tag for tag in (campaign_label, metadata_campaign, limiter_campaign) if tag}
        call_time = (call_metadata.get("call_time") or "").strip()
        if not call_time:
            now_ist = datetime.now(IST_ZONE)
            call_time = now_ist.strftime("%d %B %Y %I:%M %p").lstrip("0").replace(" 0", " ")

        time_to_answer_seconds = None
        if isinstance(call_meta, dict):
            tta_meta = call_meta.get("time_to_answer_seconds")
            if tta_meta is not None:
                time_to_answer_seconds = int(tta_meta)
        if time_to_answer_seconds is None:
            time_to_answer_seconds = _compute_time_to_answer_seconds(call_block, artifact)
        call_end_dt = _parse_datetime_value(
            call_block.get("endedAt")
            or call_block.get("endedAtEpoch")
            or call_block.get("endedAtMs")
            or artifact.get("endedAt")
        )
        call_end_time = _format_datetime_ist(call_end_dt)
        if not call_end_time:
            call_end_time = _format_datetime_ist(datetime.now(IST_ZONE))
        lost_reason_value = ""

        if PROCESSED_CALLS.is_processed(call_id):
            return JsonResponse({"status": "already-processed"}, status=200)

        status_obj = CallStatus.objects.filter(conversation_id=call_id).first()
        if status_obj:
            email_id = email_id or status_obj.email_id
            company_name = company_name or status_obj.company_name
            mobile_number = mobile_number or getattr(status_obj, "phone_number", "") or ""
            CallStatus.objects.filter(conversation_id=call_id).update(
                email_id=email_id or F("email_id"),
                company_name=company_name or F("company_name"),
                phone_number=mobile_number or F("phone_number"),
            )

        is_meta_call = ipv_meta_campaign_service.META_CAMPAIGN_NAME in campaign_tags
        is_reminder_call = ipv_reminder_campaign_service.REMINDER_CAMPAIGN_NAME in campaign_tags
        is_consultation_call = ipv_consultation_campaign_service.CONSULTATION_CAMPAIGN_NAME in campaign_tags
        is_ahmedabad_call = ipv_ahmedabad_campaign_service.AHMEDABAD_CAMPAIGN_NAME in campaign_tags
        is_pan_india_march_call = (
            ipv_pan_india_crm_leads_campaign_service.PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME in campaign_tags
        )
        is_meta_form_march_call = (
            ipv_meta_form_leads_campaign_service.META_FORM_LEADS_MARCH_CAMPAIGN_NAME in campaign_tags
        )
        is_reminder_call_march_call = (
            ipv_reminder_call_campaign_service.REMINDER_CALL_MARCH_CAMPAIGN_NAME in campaign_tags
        )
        is_post_event_march_call = (
            ipv_post_event_followup_campaign_service.POST_EVENT_FOLLOWUP_MARCH_CAMPAIGN_NAME in campaign_tags
        )
        is_re_engagement_march_call = (
            ipv_re_engagement_call_campaign_service.RE_ENGAGEMENT_CALL_MARCH_CAMPAIGN_NAME in campaign_tags
        )
        is_march_ipv_call = (
            is_pan_india_march_call
            or is_meta_form_march_call
            or is_reminder_call_march_call
            or is_post_event_march_call
            or is_re_engagement_march_call
        )
        is_base_ipv_call = campaign_service.CAMPAIGN_NAME in campaign_tags
        is_any_ipv_campaign_tag = any(str(tag or "").upper().startswith("IPV_") for tag in campaign_tags)
        is_ipv_call = (
            is_meta_call
            or is_reminder_call
            or is_consultation_call
            or is_ahmedabad_call
            or is_march_ipv_call
            or is_base_ipv_call
            or is_any_ipv_campaign_tag
        )

        # IIFL Gold Loan campaign detection (additive, does not affect IPV)
        is_iifl_call = _is_iifl_call_identity(
            assistant_id=call_block.get("assistantId"),
            assistant_block=message.get("assistant") or call_block.get("assistant") or artifact.get("assistant"),
            company_name=company_name,
            metadata_campaign=metadata_campaign,
            assistant_metadata=assistant_metadata,
            assistant_variables=assistant_variables,
            transcript_source=transcript_source,
            call_block=call_block,
            artifact=artifact,
        )

        # Standardize company_id for IPV campaigns
        if is_ipv_call:
            company_id = "46"

        contact_info = None
        if is_ipv_call:
            if is_meta_call and mobile_number:
                contact_info = ipv_meta_campaign_service.lookup_meta_customer_by_phone(mobile_number)
            elif is_reminder_call and mobile_number:
                contact_info = ipv_reminder_campaign_service.lookup_reminder_customer_by_phone(mobile_number)
            elif is_consultation_call and mobile_number:
                contact_info = ipv_consultation_campaign_service.lookup_consultation_customer_by_phone(mobile_number)
            elif is_ahmedabad_call and mobile_number:
                contact_info = ipv_ahmedabad_campaign_service.lookup_ahmedabad_customer_by_phone(mobile_number)
            elif mobile_number:
                contact_info = campaign_service.lookup_customer_by_phone(mobile_number)

        should_autofill_ipv = False
        if is_ipv_call and isinstance(contact_info, dict):
            source_csv = str(contact_info.get("__source_csv__", "")).lower()
            if source_csv.startswith("ipv_"):
                should_autofill_ipv = True

        if not mobile_number and contact_info:
            mobile_number = contact_info.get("phone_number") or contact_info.get("\ufeffphone_number") or ""
        if contact_info and not email_id:
            email_id = contact_info.get("email_id") or contact_info.get("email")
        contact_name = (
            (contact_info.get("name") if contact_info else None)
            or (contact_info.get("customer_name") if contact_info else None)
            or (customer.get("name") if isinstance(customer, dict) else None)
            or (customer.get("customerName") if isinstance(customer, dict) else None)
        )

        lead_record = None
        lead_campaign = None
        lead_source = None
        if is_ipv_call:
            try:
                from app.models import IncomingLead

                # Normalize phone for robust lookup
                search_phone = "".join(ch for ch in str(mobile_number or "") if ch.isdigit())
                if search_phone.startswith("91") and len(search_phone) > 10:
                    search_phone = search_phone[2:]

                # Primary lookup: by customer ID (IncomingLead ID)
                if customer_id and str(customer_id).isdigit():
                    try:
                        lead_record = IncomingLead.objects.get(id=int(customer_id))
                    except (IncomingLead.DoesNotExist, ValueError):
                        lead_record = None

                # Secondary lookup: by conversation ID
                if not lead_record and call_id:
                    lead_record = (
                        IncomingLead.objects.filter(conversation_id=call_id).order_by("-id").first()
                    )
                if not lead_record and search_phone:
                    # Try both exact and suffix matches for robustness
                    lead_record = (
                        IncomingLead.objects.filter(
                            Q(phone_number__icontains=search_phone) | Q(phone_number=mobile_number)
                        ).order_by("-id").first()
                    )
                if lead_record:
                    lead_campaign = (lead_record.campaign or "").strip() or None
                    lead_source = (lead_record.lead_source or "").strip() or None
                    # Update contact_name and mobile_number from lead if missing
                    contact_name = contact_name or lead_record.full_name
                    mobile_number = mobile_number or lead_record.phone_number
                    email_id = email_id or lead_record.email
            except Exception:
                lead_record = None

        def _normalize_status(value):
            """
            Avoid persisting 'In Progress' post-call; downgrade to 'Maybe' for safety.
            """
            if not is_ipv_call:
                return value
            if isinstance(value, dict):
                cleaned = {}
                for key, val in value.items():
                    if key == "interested" and isinstance(val, str) and val.strip().lower() == "in progress":
                        cleaned[key] = "Maybe"
                    else:
                        cleaned[key] = val
                return cleaned
            if isinstance(value, str) and value.strip().lower() == "in progress":
                return "Maybe"
            return value

        def _update_campaign_status(status_value: str):
            status_value = _normalize_status(status_value)
            if not mobile_number:
                return
            if not is_ipv_call:
                return
            if is_meta_call:
                ipv_meta_campaign_service.update_meta_customer_status(mobile_number, status_value)
            elif is_reminder_call:
                ipv_reminder_campaign_service.update_reminder_customer_status(mobile_number, status_value)
            elif is_consultation_call:
                ipv_consultation_campaign_service.update_consultation_customer_fields(mobile_number, status_value)
            elif is_ahmedabad_call:
                ipv_ahmedabad_campaign_service.update_ahmedabad_customer_fields(mobile_number, status_value)
            elif is_base_ipv_call:
                campaign_service.update_customer_status(mobile_number, status_value)

        def _fill_campaign_slots():
            if not is_ipv_call:
                return
            if is_meta_call:
                ipv_meta_campaign_service.fill_meta_campaign_slots()
            elif is_reminder_call:
                ipv_reminder_campaign_service.fill_reminder_campaign_slots()
            elif is_consultation_call:
                ipv_consultation_campaign_service.fill_consultation_campaign_slots()
            elif is_ahmedabad_call:
                ipv_ahmedabad_campaign_service.fill_ahmedabad_campaign_slots()
            elif is_base_ipv_call:
                campaign_service.fill_campaign_slots()

        ended_reason = (
            call_block.get("endedReason")
            or call_block.get("reason")
            or artifact.get("endedReason")
        )
        ended_reason_str = (ended_reason or "").lower()
        
        if ended_reason_str == "voicemail":
            try:
                from app.models import PubSubEvent
                PubSubEvent.objects.create(
                    conversation_id=call_id,
                    event_type="system",
                    message="voicemail_detected"
                )
            except Exception as e:
                print(f"[vapi_server_webhook] failed to log voicemail event for {call_id}: {e}")

        ended_is_error = any(
            token in ended_reason_str
            for token in ("error", "failed", "unavailable")
        )
        # If Vapi ends a call without any reason, recording, or transcript,
        # treat it as "customer-busy" to avoid seats getting stuck.
        has_transcript = bool(transcript_source)
        has_real_duration = bool(duration_seconds and int(duration_seconds or 0) > 0)
        if (
            not ended_reason_str
            and not recording_url
            and not has_transcript
            and not has_real_duration
        ):
            print(
                f"[vapi_server_webhook] No endedReason/recording/transcript for ended call {call_id}. "
                "Forcing customer-busy."
            )
            ended_reason = "customer-busy"
            ended_reason_str = "customer-busy"
        lost_reason_value = _normalize_end_reason(ended_reason or ended_reason_str)
        concurrency_reasons = (
            "over concurrency",
            "concurrency",
        )
        if any(token in ended_reason_str for token in concurrency_reasons):
            print(
                f"[vapi_server_webhook] Concurrency-related end reason ({ended_reason}). Skipping Not Picked update."
            )
            PROCESSED_CALLS.mark_once(call_id)
            try:
                release_result = CALL_LIMITER.release(call_id)
                _log_release_result("vapi_server_webhook", call_id, release_result)
            except Exception as exc:
                print(f"[vapi_server_webhook] Failed to release seat for {call_id}: {exc}")
            return JsonResponse({"status": "ignored", "detail": "concurrency"}, status=200)
        not_picked_reasons = [
            "customer-did-not-answer",
            "customer-busy",
            "ring-timeout",
            "failed",
        ]

        has_real_duration = bool(duration_seconds and int(duration_seconds or 0) > 0)
        if (
            (ended_reason in not_picked_reasons
            or "error" in ended_reason_str
            or "unavailable" in ended_reason_str)
            and not (recording_url or transcript_source)
            and not has_real_duration
        ):
            if not PROCESSED_CALLS.mark_once(call_id):
                return JsonResponse({"status": "already-processed"}, status=200)
            print(f"[vapi_server_webhook] [{call_id}] Call not picked/failed (reason: {ended_reason}). Marking as Not Picked.")
            
            # Seat release is deferred to the end of ingestion below.
            # CALL_LIMITER.release(call_id)
            # Mark call lifecycle as completed for queue sync even when outcome is Not Picked.
            # Post-call ingestion still happens, but we should not keep IncomingLead in "processing".
            try:
                updated_rows = CallStatus.objects.filter(conversation_id=call_id).update(
                    status="completed",
                    email_id=email_id or F("email_id"),
                    company_name=company_name or F("company_name"),
                    phone_number=mobile_number or F("phone_number"),
                )
                if updated_rows == 0:
                    CallStatus.objects.create(
                        conversation_id=call_id,
                        status="completed",
                        email_id=email_id,
                        company_name=company_name,
                        phone_number=mobile_number,
                    )
            except Exception as exc:
                print(f"[vapi_server_webhook] failed updating CallStatus for not-picked call {call_id}: {exc}")

            if is_ipv_call:
                _update_campaign_status("Not Picked")
                try:
                    from app.services.ipv.ingestion_fields import build_ipv_ingestion_fields

                    frontend_email_id = "manager.ipv@darwix.ai"
                    frontend_account_list = resolve_account_list(frontend_email_id)
                    frontend_extra_fields = build_ipv_ingestion_fields(
                        ended_reason=ended_reason_str,
                        transcript={},
                        duration_seconds=duration_seconds or 0,
                        force_error=ended_is_error,
                    )
                    if lead_source:
                        frontend_extra_fields = dict(frontend_extra_fields or {})
                        if str(lead_source).isdigit():
                            frontend_extra_fields["source_id"] = str(lead_source)
                    # company_id is already applied via account_list_override; do NOT include it
                    # as an extra_fields key since the frontend API rejects unknown parameters.
                    
                    ingest_post_call_to_frontend(
                        conversation_id=call_id,
                        email_id=email_id,
                        recording_ref=None,
                        duration_seconds=duration_seconds or 0,
                        response_data={},
                        summary_data="",
                        agent_name="Priya",
                        mobile_number=mobile_number,
                        company_name=company_name,
                        client_name=contact_name,
                        campaign_label_override=lead_campaign,
                        account_list_override=frontend_account_list,
                        email_id_override=frontend_email_id,
                        extra_fields=frontend_extra_fields,
                    )
                except Exception as exc:
                    print(f"[vapi_server_webhook] frontend ingestion failed for {call_id}: {exc}")
                if should_autofill_ipv:
                    print("DEBUG: Redundant refill removed: the central dispatcher loop handles this atomically.")
                    # _fill_campaign_slots()

            # Final release for not-picked calls: vacate the seat only AFTER ingestion.
            try:
                release_result = CALL_LIMITER.release(call_id)
                _log_release_result("vapi_server_webhook", call_id, release_result)
            except Exception as exc:
                print(f"[vapi_server_webhook] failed releasing seat for not-picked {call_id}: {exc}")
            
            return JsonResponse({"status": "ignored", "detail": "call not picked"}, status=200)

        if not recording_url:
            transcript_preview = ""
            transcript_len = 0
            if isinstance(transcript_source, list):
                transcript_len = len(transcript_source)
                try:
                    transcript_preview = json.dumps(transcript_source[:2])[:300]
                except Exception:
                    transcript_preview = ""
            elif isinstance(transcript_source, str):
                transcript_len = len(transcript_source)
                transcript_preview = transcript_source[:300]
            print(
                f"[vapi_server_webhook] retry payload for {call_id}: "
                f"duration_seconds={duration_seconds} "
                f"ended_reason={ended_reason_str or 'n/a'} "
                f"transcript_type={type(transcript_source).__name__} "
                f"transcript_len={transcript_len} "
                f"transcript_preview={transcript_preview}"
            )
            print(f"[vapi_server_webhook] recording_url missing for call {call_id}. Ended Reason: {ended_reason}")
            print(f"[vapi_server_webhook] Recording missing but call seems valid (reason: {ended_reason}). Waiting for retry.")
            # Reliability: provider sometimes sends status-update ended before recording is ready.
            # Schedule a background finalize to fetch artifacts later.
            try:
                already_scheduled = ScheduledTask.objects.filter(
                    action="finalize_vapi_call",
                    status__in=("scheduled", "running"),
                    call_id=call_id,
                ).exists()
                if not already_scheduled:
                    ScheduledTask.objects.create(
                        action="finalize_vapi_call",
                        call_id=call_id,
                        payload={"call_id": call_id},
                        run_at=timezone.now() + timedelta(seconds=int(getattr(settings, "VAPI_FINALIZE_DELAY_SECONDS", 60) or 60)),
                        status="scheduled",
                    )
            except Exception as exc:
                print(f"[vapi_server_webhook] finalize scheduling failed for {call_id}: {exc}")
            return JsonResponse({"status": "pending", "detail": "recording pending"}, status=200)

        if not PROCESSED_CALLS.mark_once(call_id):
            return JsonResponse({"status": "already-processed"}, status=200)

        # Seat release is deferred to the end of _worker for full lifecycle completion.
        # CALL_LIMITER.release(call_id)

        def _worker():
            nonlocal contact_name
            intent = None
            status_value = None
            ahmedabad_outcome = None
            consultation_outcome = None
            try:
                intruption_handling_value = None
                analysis_block = artifact.get("analysis") if isinstance(artifact, dict) else None
                if isinstance(analysis_block, dict):
                    intruption_handling_value = analysis_block.get("interruptionCount")

                artifacts = _process_post_call_artifacts(
                    conversation_id=call_id,
                    transcript=transcript_source,
                    mobile_number=mobile_number,
                    email_id=email_id,
                    company_name=company_name,
                    recording_url=recording_url,
                    intruption_handling_value=intruption_handling_value,
                    duration_seconds=duration_seconds,
                    defer_frontend_ingestion=True,
                )
                s3_key = artifacts.get("s3_key") if isinstance(artifacts, dict) else None

                # --- IIFL BRANCH START (additive, does not affect IPV) ---
                if is_iifl_call:
                    print(f"[vapi_server_webhook] Detected IIFL Gold Loan call for {call_id}. Processing.")
                    try:
                        _apply_iifl_call_result_updates(
                            call_id=call_id,
                            transcript_source=transcript_source,
                            artifacts=artifacts,
                            mobile_number=mobile_number,
                            email_id=email_id,
                            company_name=company_name,
                            duration_seconds=duration_seconds,
                            recording_url=recording_url,
                            ended_reason=ended_reason_str,
                            call_time=timezone.now(),
                        )
                        print(f"[vapi_server_webhook] IIFL post-call processing completed for {call_id}.")
                    except Exception as exc:
                        print(f"[vapi_server_webhook] IIFL post-call update failed for {call_id}: {exc}")
                    finally:
                        # Release seat for IIFL call.
                        try:
                            release_result = CALL_LIMITER.release(call_id)
                            _log_release_result("vapi_server_webhook", call_id, release_result)
                        except Exception as exc:
                            print(f"[vapi_server_webhook] Failed to release seat for IIFL {call_id}: {exc}")
                    return  # Exit early; IIFL complete. Do not run IPV logic.

                # --- IIFL BRANCH END ---

                # --- NEW LOGIC START ---
                frontend_agent_sentiment = None
                should_mark_call_completed = True
                completion_block_reason = ""
                effective_duration_seconds = artifacts.get("duration_seconds") if isinstance(artifacts, dict) else None
                if effective_duration_seconds is None:
                    effective_duration_seconds = duration_seconds
                try:
                    effective_duration_seconds = float(effective_duration_seconds or 0)
                except (TypeError, ValueError):
                    effective_duration_seconds = 0.0
                agent_talk_seconds = 0.0
                transformed_for_talk = artifacts.get("transformed_transcript") if isinstance(artifacts, dict) else None
                if isinstance(transformed_for_talk, dict):
                    segments_for_talk = transformed_for_talk.get("results", {}).get("audio_segments") or []
                    if isinstance(segments_for_talk, list):
                        for seg in segments_for_talk:
                            if not isinstance(seg, dict):
                                continue
                            speaker_label = (seg.get("speaker_label") or "").strip().lower()
                            if speaker_label not in ("agent", "assistant", "bot"):
                                continue
                            try:
                                start = float(seg.get("start_time") or 0)
                            except (TypeError, ValueError):
                                start = 0.0
                            try:
                                end = float(seg.get("end_time") or start)
                            except (TypeError, ValueError):
                                end = start
                            if end < start:
                                end = start
                            agent_talk_seconds += max(end - start, 0.0)
                voicemail_detected = False
                if isinstance(artifacts, dict):
                    voicemail_detected = is_voicemail_transcript(
                        artifacts.get("transformed_transcript") or {}
                    )
                if not voicemail_detected:
                    voicemail_detected = is_voicemail_transcript(transcript_source)



                if is_ipv_call:
                    from app.services.llm_analysis import (
                        analyze_consultation_call,
                        analyze_ahmedabad_call,
                    )
                    from app.services.ipv_interest_analysis import analyze_ipv_interest_outcome

                    registration_link = contact_info.get("registration_link") if contact_info else None
                    if not registration_link:
                        if is_meta_call:
                            registration_link = ipv_meta_campaign_service.REGISTRATION_LINK
                        elif is_reminder_call:
                            registration_link = ipv_reminder_campaign_service.REGISTRATION_LINK
                        else:
                            registration_link = DEFAULT_REGISTRATION_LINK

                    # 1. Analyze Intent
                    transcript_text = ""
                    if isinstance(transcript_source, list):
                        transcript_text = "\n".join([f"{t.get('role')}: {t.get('message')}" for t in transcript_source])
                    elif isinstance(transcript_source, str):
                        transcript_text = transcript_source

                    # Use the intent data ALREADY calculated in _process_post_call_artifacts
                    intent_data = artifacts.get("intent_data") or {}
                    intent = intent_data.get("final_intent")

                    if is_meta_call:
                        status_value = ipv_meta_campaign_service.map_intent_to_joining(intent)
                    elif is_reminder_call:
                        status_value = ipv_reminder_campaign_service.map_intent_to_coming(intent)
                    elif is_ahmedabad_call:
                        ahmedabad_outcome = analyze_ahmedabad_call(transcript_text)
                        status_value = ahmedabad_outcome
                    elif is_consultation_call:
                        consultation_outcome = analyze_consultation_call(transcript_text)
                        status_value = consultation_outcome
                    elif is_march_ipv_call:
                        # 5-Step Agentic Architecture Execution
                        intent_data = analyze_ipv_interest_outcome(transcript_text, recording_url, call_id=call_id)
                        intent = intent_data["final_intent"]
                        status_value = intent
                    elif is_base_ipv_call:
                        intent_data = analyze_ipv_interest_outcome(transcript_text, recording_url, call_id=call_id)
                        intent = intent_data["final_intent"]
                        status_value = intent

                    if intent is not None:
                        print(f"DEBUG: Analyzed Intent: {intent}")
                    if consultation_outcome is not None:
                        print(f"DEBUG: Consultation outcome: {consultation_outcome}")
                    if ahmedabad_outcome is not None:
                        print(f"DEBUG: Ahmedabad outcome: {ahmedabad_outcome}")

                    # 2. Update CSV
                    if status_value is not None:
                        _update_campaign_status(status_value)

                    if frontend_agent_sentiment is None:
                        # Fallback for generic intent labeling since _map_ipv_sentiment was removed
                        frontend_agent_sentiment = intent if intent else "Neutral"

                    march_followup_campaign_key = ipv_march_followup_service.resolve_march_campaign_key(
                        is_pan_india_march_call=is_pan_india_march_call,
                        is_meta_form_march_call=is_meta_form_march_call,
                        is_re_engagement_march_call=is_re_engagement_march_call,
                    )
                    should_send_march_followup = (
                        march_followup_campaign_key is not None
                        and ipv_march_followup_service.should_trigger_followup(status_value, intent)
                    )

                    if should_send_march_followup:
                        email_sent_ok = False
                        whatsapp_sent_ok = False

                        try:
                            if email_id:
                                email_sent_ok = ipv_march_followup_service.send_march_followup_email(
                                    campaign_key=march_followup_campaign_key,
                                    email_id=email_id,
                                    recipient_name=contact_name,
                                    call_id=call_id,
                                )
                            else:
                                print(
                                    f"[vapi_server_webhook] march email skipped for {call_id}: "
                                    f"email_present={bool(email_id)}"
                                )
                        except Exception as exc:
                            print(f"[vapi_server_webhook] march email failed for {call_id}: {exc}")
                            email_sent_ok = False

                        whatsapp_template_name = ipv_march_followup_service.get_whatsapp_template_name(
                            march_followup_campaign_key
                        )
                        whatsapp_param_2 = ipv_march_followup_service.get_whatsapp_parameter_2(
                            march_followup_campaign_key,
                            fallback=(
                                str(lead_source or "").strip()
                                or str(lead_campaign or "").strip()
                                or ipv_march_followup_service.SUMMIT_REGISTRATION_LINK
                            ),
                        )

                        try:
                            if mobile_number and whatsapp_template_name:
                                whatsapp_resp = send_whatsapp_template_message(
                                    phone_number=mobile_number,
                                    template_name=whatsapp_template_name,
                                    parameter_1=ipv_march_followup_service.get_first_name(contact_name),
                                    parameter_2=whatsapp_param_2,
                                )
                                whatsapp_sent_ok = bool(whatsapp_resp)
                            else:
                                print(
                                    f"[vapi_server_webhook] march whatsapp skipped for {call_id}: "
                                    f"mobile_present={bool(mobile_number)} "
                                    f"template_present={bool(whatsapp_template_name)}"
                                )
                        except Exception as exc:
                            print(f"[vapi_server_webhook] march whatsapp failed for {call_id}: {exc}")
                            whatsapp_sent_ok = False

                        if not (email_sent_ok and whatsapp_sent_ok):
                            should_mark_call_completed = False
                            completion_block_reason = (
                                f"followup_incomplete email={email_sent_ok} whatsapp={whatsapp_sent_ok}"
                            )
                            print(
                                f"[vapi_server_webhook] keeping call in_progress for {call_id} "
                                f"campaign={march_followup_campaign_key} reason={completion_block_reason}"
                            )

                    if is_meta_call:
                        if settings.ENABLE_EMAIL_SENDING and status_value in ("Yes", "Maybe") and email_id:
                            ipv_meta_campaign_service.send_meta_followup_email(
                                email_id=email_id,
                                recipient_name=contact_name,
                                call_id=call_id,
                                registration_link=registration_link,
                            )
                    elif is_reminder_call:
                        if settings.ENABLE_EMAIL_SENDING and status_value in ("Yes", "Maybe") and email_id:
                            ipv_reminder_campaign_service.send_reminder_followup_email(
                                email_id=email_id,
                                recipient_name=contact_name,
                                call_id=call_id,
                                registration_link=registration_link,
                            )
                    elif is_base_ipv_call:
                        if settings.ENABLE_EMAIL_SENDING and intent in ("Yes", "Other") and email_id:
                            _send_masterclass_email(
                                email_id=email_id,
                                recipient_name=contact_name,
                                call_id=call_id,
                                registration_link=registration_link,
                            )

                    # 3. Take Action (Email/WhatsApp)
                    if is_meta_call:
                        if settings.ENABLE_WHATSAPP_SENDING and status_value in ("Yes", "Maybe") and mobile_number:
                            print(f"DEBUG: Attempting to send IPV Meta template to {mobile_number}")
                            customer_name = contact_name or "there"
                            send_ipv_meta_template(
                                phone_number=mobile_number,
                                recipient_name=customer_name,
                                registration_link=registration_link,
                            )
                    elif is_reminder_call:
                        if settings.ENABLE_WHATSAPP_SENDING and status_value in ("Yes", "Maybe") and mobile_number:
                            print(f"DEBUG: Attempting to send IPV Reminder template to {mobile_number}")
                            customer_name = contact_name or "there"
                            send_ipv_meta_template(
                                phone_number=mobile_number,
                                recipient_name=customer_name,
                                registration_link=registration_link,
                            )
                    elif is_base_ipv_call:
                        if settings.ENABLE_WHATSAPP_SENDING and intent in ("Yes", "Other") and mobile_number:
                            print(f"DEBUG: Attempting to send Oraila template to {mobile_number}")
                            customer_name = contact_name or "there"
                            send_oraila_message(
                                to_number=mobile_number,
                                recipient_name=customer_name
                            )
                else:
                    frontend_agent_sentiment = "Interested"

                if is_ipv_call and voicemail_detected:
                    frontend_agent_sentiment = "Not Interested"
                elif is_ipv_call and effective_duration_seconds < 9:
                    frontend_agent_sentiment = "Not Interested"

                if frontend_agent_sentiment is None:
                    frontend_agent_sentiment = "Neutral"

                try:
                    from app.models import CallResult

                    CallResult.objects.filter(conversation_id=call_id).update(sentiment=frontend_agent_sentiment)
                except Exception:
                    pass

                # 4. Send to frontend after intent is known (ensures sentiment aligns with CSV update)
                try:
                    if isinstance(artifacts, dict):
                        frontend_email_id = None
                        frontend_account_list = None
                        frontend_campaign_label = None
                        frontend_client_name = contact_name
                        frontend_extra_fields = None
                        frontend_agent_name = None

                        if not is_ipv_call:
                            if email_id:
                                frontend_email_id = str(email_id).strip() or None
                            if company_id:
                                frontend_account_list = str(company_id)
                            elif frontend_email_id:
                                frontend_account_list = resolve_account_list(frontend_email_id)
                            else:
                                frontend_email_id = "manager@darwix.ai"
                                frontend_account_list = resolve_account_list(frontend_email_id)
                            frontend_campaign_label = "Darwix"
                            frontend_client_name = (
                                requested_client_name
                                or frontend_client_name
                                or "Darwix AI"
                            )
                        elif is_ipv_call:
                            from app.services.ipv.ingestion_fields import build_ipv_ingestion_fields

                            frontend_email_id = "manager.ipv@darwix.ai"
                            frontend_account_list = resolve_account_list(frontend_email_id)
                            frontend_extra_fields = build_ipv_ingestion_fields(
                                ended_reason=ended_reason,
                                transcript=artifacts.get("transformed_transcript") or {},
                                duration_seconds=artifacts.get("duration_seconds") or duration_seconds,
                                force_error=ended_is_error,
                            )
                            frontend_agent_name = "Priya"
                            if lead_campaign:
                                frontend_campaign_label = lead_campaign
                            if lead_source:
                                frontend_extra_fields = dict(frontend_extra_fields or {})
                                if str(lead_source).isdigit():
                                    frontend_extra_fields["source_id"] = str(lead_source)

                        ingest_post_call_to_frontend(
                            conversation_id=call_id,
                            email_id=artifacts.get("email_id") or email_id,
                            # Prefer our finalized ref (S3 key) so dashboard "Listen" becomes an S3/presigned URL.
                            recording_ref=artifacts.get("ingestion_recording_ref") or recording_url,
                            duration_seconds=(artifacts.get("duration_seconds") or duration_seconds),
                            response_data=(artifacts.get("transformed_transcript") or {}),
                            summary_data=artifacts.get("summary_json"),
                            agent_name=frontend_agent_name,
                            mobile_number=artifacts.get("mobile_number") or mobile_number,
                            company_name=artifacts.get("company_name") or company_name,
                            client_name=frontend_client_name,
                            campaign_label_override=frontend_campaign_label,
                            account_list_override=frontend_account_list,
                            email_id_override=frontend_email_id,
                            agent_sentiment_override=frontend_agent_sentiment,
                            extra_fields=frontend_extra_fields,
                        )
                except Exception as exc:
                    print(f"[vapi_server_webhook] frontend ingestion failed for {call_id}: {exc}")

                try:
                    call_status_value = "completed" if should_mark_call_completed else "in_progress"
                    updated_rows = CallStatus.objects.filter(conversation_id=call_id).update(
                        status=call_status_value,
                        email_id=email_id or F("email_id"),
                        company_name=company_name or F("company_name"),
                        phone_number=mobile_number or F("phone_number"),
                    )
                    if updated_rows == 0:
                        CallStatus.objects.create(
                            conversation_id=call_id,
                            status=call_status_value,
                            email_id=email_id,
                            company_name=company_name,
                            phone_number=mobile_number,
                        )
                    if not should_mark_call_completed:
                        print(
                            f"[vapi_server_webhook] CallStatus remains in_progress for {call_id}. "
                            f"Reason: {completion_block_reason or 'followup condition not met'}"
                        )
                except Exception as exc:
                    print(f"[vapi_server_webhook] failed updating CallStatus for {call_id}: {exc}")

                # Redundant refills removed: the central dispatcher loop handles this atomically.
                
            except Exception as exc:
                print(f"[vapi_server_webhook] background worker failed for call {call_id}: {exc}")
            finally:
                # Always release limiter slot even if post-call processing crashes.
                # Without this, one worker exception can leak a seat indefinitely.
                try:
                    release_result = CALL_LIMITER.release(call_id)
                    _log_release_result("vapi_server_webhook", call_id, release_result)
                except Exception as exc:
                    print(f"[vapi_server_webhook] Failed to release seat for {call_id}: {exc}")

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

        # --- NEW LOGIC END ---

        return JsonResponse({"status": "processing_background"}, status=200)
    except Exception as exc:
        print(f"[vapi_server_webhook] failed for call {call_id}: {exc}")
        return JsonResponse({"status": "error", "detail": str(exc)}, status=200)


from mutagen.mp3 import MP3

def get_mp3_duration(file_path):
    try:
        audio = MP3(file_path)
        duration = audio.info.length  # Duration in seconds
        return duration
    except Exception as e:
        print(f"Error reading MP3 file: {e}")
        return None




def get_conversation_audio(conversation_id, api_key):
    output_filename=f"{conversation_id}.mp3"
    url = f"https://api.elevenlabs.io/v1/convai/conversations/{conversation_id}/audio"
    headers = {
        "Xi-Api-Key": api_key
    }

    response = requests.get(url, headers=headers)
    if response.status_code == 200:
        with open(output_filename, "wb") as f:
            f.write(response.content)
        print(f"✅ Audio downloaded successfully as '{output_filename}'")
    else:
        print("❌ Failed to fetch audio:", response.text)


import boto3
import os
import boto3
from datetime import date
from django.conf import settings  

def s3_boto_upload(mobile_number, conversation_id, file_path=None):
    target_path = Path(file_path) if file_path else Path(f"{conversation_id}.mp3")
    file_name = target_path.name
    s3_client = boto3.client(
        's3',
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY,
        region_name=settings.REGION_NAME
    )
    bucket = getattr(settings, "AUDIO_CALL_BUCKET", None) or settings.BUCKET

    try:
        with open(target_path, 'rb') as data:
            s3_key = f"voice-agent/{mobile_number}/{file_name}"
            s3_client.upload_fileobj(data, bucket, s3_key)
            return s3_key
    except Exception as e:
        print(f"S3 upload failed for {target_path}: {e}")
        return None
    finally:
        if target_path.exists():
            try:
                target_path.unlink()
            except Exception:
                pass



from django.shortcuts import render
from .models import PostCallDetails  # Import your model

def call_details_view(request):
    calls = PostCallDetails.objects.all().order_by('-call_time')
    return render(request, 'index.html', {'post_call_details': calls})

def transcript_viewer(request, call_id):
    scheme = "wss"
    host = request.get_host()
    ws_url = f"{scheme}://{host}/ws/transcript/{call_id}/"
    return render(
        request,
        "transcript_viewer.html",
        {
            "call_id": call_id,
            "ws_url": ws_url,
        },
    )


from openai import AsyncOpenAI
from fastapi import FastAPI, WebSocket, Request, HTTPException, Depends


OPENAI_API_KEY = settings.OPENAI_API_KEY

try:
    openai_client = AsyncOpenAI(api_key=OPENAI_API_KEY)
except Exception as e:
    raise


def transform_transcript(input_json, call_id=None):
    prefix = f'[{call_id}] ' if call_id else ''
    print(f"{prefix}Starting transform_transcript...")
    # Parse the input JSON
    data = input_json if isinstance(input_json, dict) else json.loads(input_json)
    
    # Extract the full transcription
    full_transcript = data['results']['full_transcription']['transcript']
    
    # Process audio segments
    transformed_segments = []
    for segment in data['results']['audio_segments']:
        transformed_segment = {
            "start_time": f"{float(segment['start_time']):.2f}",
            "end_time": f"{float(segment['end_time']):.2f}",
            "speaker_label": segment['speaker_label'],
            "transcript": segment['transcript'],
            "transliteration": segment['transcript'],  # Same as transcript for English
            "translated_transcript": segment['transcript']  # Same as transcript for English
        }
        transformed_segments.append(transformed_segment)
    
    # Create the transformed JSON structure
    transformed_json = {
        "results": {
            "transcripts": {
                "transcript": full_transcript
            },
            "audio_segments": transformed_segments
        }
    }
    
    prefix = f'[{call_id}] ' if call_id else ''
    print(f'{prefix}transform_transcript result: {transformed_json}')

    return transformed_json



def generate_json_structure(emp_email, emp_store, date, actual_start_time, actual_end_time, s3_key, duration, transcription, summary):
    # Create the data structure
    data_structure = {
                "emp_email": emp_email,
                "emp_store": emp_store,
                "date": date,
                "actual_start_time": actual_start_time,
                "actual_end_time": actual_end_time,
                "s3_key": s3_key,
                "duration": duration,
                "transcription": transcription,
                "summary": summary,
                "assistant_response":"",
                "conversational_resposne":"",
                "comparisonal_response":"",
                "purchased_status":"",
                "demo_scheduled": "",
                "name_of_brands": "",
                "product_sentiment": ""
                }

    # Robust handling for dict vs string inputs
    if isinstance(data_structure['transcription'], str):
        try:
            data_structure['transcription'] = json.loads(data_structure['transcription'])
        except Exception:
            pass

    if isinstance(data_structure['summary'], str):
        try:
            data_structure['summary'] = json.loads(data_structure['summary'])
        except Exception:
            pass

    # final_output = {
    #     "data": [data_structure]  
    # }
    json_result = json.dumps(data_structure, indent=2)

    return json_result





@csrf_exempt
def api_data(request):
    if request.method != "POST":
        return JsonResponse({'error': 'Unauthorized method'}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    api_key = data.get('api_key')
    if api_key != "KM$RVA6SwDjvGxe#SHfdcPJ8TH##67ubhu7tftswgNP":
        return JsonResponse({'error': 'API KEY ERROR'}, status=401)
    record = PostCallDetails.objects.filter(api_data_status=0).first()
    d  = []
    if record:
        try:
            output_structure = json.loads(record.output_structure)
        except (TypeError, json.JSONDecodeError):
            output_structure = record.output_structure
    
        output_structure['transcription'] = json.dumps(output_structure['transcription'])
        output_structure['summary'] = json.dumps(output_structure['summary'])
        output_structure['summary'] = json.loads(output_structure['summary'].replace("Aditya Birla Capital", "Payzli"))
        d.append(output_structure)

        return JsonResponse({"data": d}, status=200)
    return JsonResponse({"data": []}, status=200)


@csrf_exempt
def update_f2f_status(request):
    if request.method != "POST":
        return JsonResponse({'error': 'Unauthorized method'}, status=405)

    try:
        data = json.loads(request.body)
        s3_key = data.get('s3_key')  

        if not s3_key:
            return JsonResponse({'error': 'No s3_keys provided'}, status=400)
        # update_status = Transcription.objects.filter(s3_key=s3_key).update(api_data_status=1)
        
        transcription_updated = PostCallDetails.objects.filter(s3_key=s3_key).update(api_data_status=1)

        if transcription_updated:
            return JsonResponse({'success': 'Status updated successfully'})
        else:
            return JsonResponse({'error': 'No matching s3_key found'}, status=404)

        # return JsonResponse({'message': 'Updated successfully', 'update_status': update_status}, status=200)

    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)
    

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import CallStatus

@csrf_exempt
def CheckCallStatus(request):
    if request.method == "POST":
        try:
            body = request.body.decode("utf-8")
            data = json.loads(body)
            conversation_id = data.get("conversation_id")

            if not conversation_id:
                return JsonResponse({"error": "conversation_id is required"}, status=400)

            try:
                call_status = CallStatus.objects.get(conversation_id=conversation_id)
                return JsonResponse({
                    "conversation_id": conversation_id,
                    "status": call_status.status
                }, status=200)

            except CallStatus.DoesNotExist:
                return JsonResponse({"error": "Conversation ID not found"}, status=404)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return JsonResponse({"error": "Invalid request method"}, status=405)

@csrf_exempt
def elevenlabs_action_webhook(request):
    """
    Secure endpoint to receive ElevenLabs Actions.
    Accepts either:
      A) { "action": "...", "parameters": {...} }
      B) { "action": "...", <flat body fields...> }
    Persists a ScheduledTask with run_at computed for callbacks (delay).
    """
    if request.method != "POST":
        return JsonResponse({"error": "Invalid method"}, status=405)

    # 1) Shared-secret check (matches header you set in the tool)
    expected = getattr(settings, "ELEVEN_ACTION_WEBHOOK_SECRET", None)
    got = request.headers.get("X-Action-Secret")
    if not expected or not got or got != expected:
        return JsonResponse({"error": "Unauthorized"}, status=401)

    # 2) Parse JSON
    try:
        body = request.body.decode("utf-8") or "{}"
        data = json.loads(body)
    except Exception as e:
        return JsonResponse({"error": f"Invalid JSON: {e}"}, status=400)

    # 3) Support both shapes (nested 'parameters' or flat body)
    action = (data.get("action") or "").strip()
    params = data.get("parameters") if isinstance(data.get("parameters"), dict) else data

    from django.utils import timezone
    from datetime import timedelta
    from .models import ScheduledTask

    if action == "schedule_callback":
        to_number = params.get("to_number") or params.get("customer_phone")
        delay = params.get("delay_minutes", 5)
        note = params.get("note")
        agent_id     = params.get("agent_id")
        agent_name   = params.get("agent_name")
        company_name = params.get("company_name")
        email        = params.get("email")
        voice_id     = params.get("voice_id")
        language     = params.get("language")

        print(to_number, delay, note, agent_id, agent_name, company_name, email, voice_id, language)

        try:
            delay = int(delay)
        except Exception:
            delay = 5

        if not to_number:
            return JsonResponse({"error": "to_number is required"}, status=400)

        run_at = timezone.now() + timedelta(minutes=delay)
        task = ScheduledTask.objects.create(
            action="schedule_callback",
            payload={
                "to_number": to_number,
                "note": note,
                "agent_id": agent_id,
                "agent_name": agent_name,
                "company_name": company_name,
                "email": email,
                "voice_id": voice_id,
                "language": language,
            },
            run_at=run_at,
        )
        return JsonResponse({
            "status": "scheduled",
            "action": action,
            "task_id": task.id,
            "run_at": run_at.isoformat()
        }, status=200)

    elif action == "send_email":
        to_email = params.get("to_email")
        subject = params.get("subject")
        message = params.get("message")

        if not to_email or not subject or not message:
            return JsonResponse({"error": "to_email, subject, and message are required"}, status=400)

        run_at = timezone.now()  # immediate; scheduler will pick up soon
        task = ScheduledTask.objects.create(
            action="send_email",
            payload={
                "to_email": to_email,
                "subject": subject,
                "message": message,
            },
            run_at=run_at,
        )
        return JsonResponse({
            "status": "scheduled",
            "action": action,
            "task_id": task.id,
            "run_at": run_at.isoformat()
        }, status=200)

    else:
        return JsonResponse({"error": f"Unknown action: {action}"}, status=400)


@csrf_exempt
def start_campaign_view(request):
    """
    API to manually start the campaign.
    """
    started = campaign_service.fill_campaign_slots(DEFAULT_PARALLEL_CALLS)
    if started:
        return JsonResponse({"status": "Campaign started", "started_calls": started}, status=200)
    return JsonResponse({"status": "Failed to start campaign or no customers found"}, status=400)


@csrf_exempt
def start_ipv_meta_campaign_view(request):
    """
    API to manually start the IPV Meta campaign.
    """
    started = ipv_meta_campaign_service.fill_meta_campaign_slots(DEFAULT_PARALLEL_CALLS)
    if started:
        return JsonResponse({"status": "IPV Meta campaign started", "started_calls": started}, status=200)
    return JsonResponse({"status": "Failed to start IPV Meta campaign or no customers found"}, status=400)


@csrf_exempt
def start_ipv_reminder_campaign_view(request):
    """
    API to manually start the IPV Reminder campaign.
    """
    started = ipv_reminder_campaign_service.fill_reminder_campaign_slots(DEFAULT_PARALLEL_CALLS)
    if started:
        return JsonResponse({"status": "IPV Reminder campaign started", "started_calls": started}, status=200)
    return JsonResponse({"status": "Failed to start IPV Reminder campaign or no customers found"}, status=400)


@csrf_exempt
def start_ipv_consultation_campaign_view(request):
    """
    API to manually start the IPV Consultation campaign.
    """
    started = ipv_consultation_campaign_service.fill_consultation_campaign_slots(DEFAULT_PARALLEL_CALLS)
    if started:
        return JsonResponse({"status": "IPV Consultation campaign started", "started_calls": started}, status=200)
    return JsonResponse({"status": "Failed to start IPV Consultation campaign or no customers found"}, status=400)


@csrf_exempt
def start_ipv_ahmedabad_campaign_view(request):
    """
    API to manually start the IPV Ahmedabad campaign.
    """
    started = ipv_ahmedabad_campaign_service.fill_ahmedabad_campaign_slots(DEFAULT_PARALLEL_CALLS)
    if started:
        return JsonResponse({"status": "IPV Ahmedabad campaign started", "started_calls": started}, status=200)
    return JsonResponse({"status": "Failed to start IPV Ahmedabad campaign or no customers found"}, status=400)


def recording_redirect(request, short_id):
    """
    Redirect short recording URLs to full presigned S3 URLs.
    
    Example: /r/abc12345.wav -> https://bucket.s3.amazonaws.com/recordings/call.wav?X-Amz-...
    
    This keeps Salesforce recording URLs under 255 characters while maintaining
    security through presigned URLs.
    """
    # Remove .wav extension if present
    if short_id.endswith('.wav'):
        short_id = short_id[:-4]
    
    full_url = get_full_url(short_id)
    
    if not full_url:
        return HttpResponseNotFound(
            "<html><body><h1>404 Not Found</h1><p>Recording link expired or not found.</p></body></html>"
        )
    
    return HttpResponseRedirect(full_url)
