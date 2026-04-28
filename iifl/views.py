from __future__ import annotations

import csv
import io
import json
from typing import Any

from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from app.models import CallResult, CallStatus, IncomingLead
from app.pubsub import _dispatcher_status, _kickoff_auto_processing, _stop_dispatcher, _sync_lead_status_from_callstatus
from .assistant_id import IIFL_ASSISTANT_ID
from .call_analysis import analyze_iifl_call

IIFL_DISPATCHER_KEY = "iifl_dispatcher"
IIFL_CAMPAIGN_STATE_CALL_ID = "iifl_campaign_state"
IIFL_DISPLAY_NAME = "IIFL Gold Loan"
DEFAULT_SEAT_LIMIT = 5


def _excel_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _normalize_phone(number: str | None) -> str:
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def _format_dt(value) -> str:
    if not value:
        return ""
    try:
        return timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            return value.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            return str(value)


def _render_transcript(transcript: Any) -> str:
    if not transcript:
        return ""
    if isinstance(transcript, str):
        return transcript.strip()
    if isinstance(transcript, list):
        normalized = []
        has_customer_turn = False
        for item in transcript:
            if not isinstance(item, dict):
                continue
            speaker = item.get("role") or item.get("speaker") or item.get("speaker_label") or ""
            text = item.get("message") or item.get("text") or item.get("content") or item.get("transcript") or ""
            speaker_key = str(speaker).strip().lower()
            text = str(text).strip()
            if not text or speaker_key == "system":
                continue
            if speaker_key not in {"assistant", "agent", "bot"}:
                has_customer_turn = True
            normalized.append((speaker, speaker_key, text))

        if not normalized:
            return ""

        lines = []
        for index, (speaker, speaker_key, text) in enumerate(normalized):
            if index == 0 and speaker_key in {"assistant", "agent", "bot"} and has_customer_turn:
                continue
            lines.append(f"{speaker}: {text}" if speaker else text)
        return "\n".join(lines).strip()
    if isinstance(transcript, dict):
        try:
            return json.dumps(transcript, ensure_ascii=False)
        except Exception:
            return str(transcript)
    return str(transcript)


def _clean_display_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return ""
    text = str(value).strip()
    if text in {"", "{}", "[]", "null", "None"}:
        return ""
    return text


def _site_visit_label(value: Any) -> str:
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "Unknown"


def _follow_up_label(value: Any) -> str:
    if value is True:
        return "Required"
    if value is False:
        return "Not Required"
    return "Unknown"


def _store_location_label(value: Any) -> str:
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "Unknown"


def _format_duration(seconds: Any) -> str:
    if seconds in (None, ""):
        return ""
    try:
        total_seconds = int(float(seconds))
    except Exception:
        return str(seconds)
    if total_seconds < 0:
        total_seconds = 0
    minutes, rem = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    parts = []
    if hours:
        parts.append(f"{hours}h")
    if minutes or hours:
        parts.append(f"{minutes}m")
    parts.append(f"{rem}s")
    return " ".join(parts)


def _analysis_for_lead(lead: IncomingLead, result: CallResult | None) -> dict:
    if not result:
        return {
            "summary": None,
            "call_status": None,
            "call_status_label": "Unknown",
            "site_visit_agreed": None,
            "key_objections": [],
            "store_location_discussed": None,
            "follow_up_required": None,
            "sentiment": None,
        }

    lead_data = {
        "id": lead.id,
        "unique_id": lead.unique_id,
        "name": lead.full_name,
        "email": lead.email,
        "phone": lead.phone_number,
        "campaign": lead.campaign,
        "company": lead.company,
    }
    try:
        return analyze_iifl_call(
            getattr(result, "transcript", None),
            lead_data=lead_data,
            duration_seconds=getattr(result, "duration_seconds", None),
        )
    except Exception:
        return {
            "summary": getattr(result, "summary", None),
            "call_status": None,
            "call_status_label": "Unknown",
            "site_visit_agreed": getattr(result, "site_visit_agreed", None),
            "key_objections": [],
            "store_location_discussed": None,
            "follow_up_required": None,
            "sentiment": getattr(result, "sentiment", None),
        }


def _load_campaign_state() -> dict:
    row = CallStatus.objects.filter(conversation_id=IIFL_CAMPAIGN_STATE_CALL_ID).first()
    seat_limit = DEFAULT_SEAT_LIMIT
    if row and row.use_case:
        try:
            seat_limit = max(1, int(str(row.use_case).strip() or DEFAULT_SEAT_LIMIT))
        except (TypeError, ValueError):
            seat_limit = DEFAULT_SEAT_LIMIT
    return {
        "running": bool(row and row.status == "in_progress"),
        "seat_limit": seat_limit,
        "assistant_id": IIFL_ASSISTANT_ID,
        "saved": bool(row),
    }


def _save_campaign_state(*, seat_limit: int, running: bool) -> None:
    CallStatus.objects.update_or_create(
        conversation_id=IIFL_CAMPAIGN_STATE_CALL_ID,
        defaults={
            "status": "in_progress" if running else "completed",
            "email_id": IIFL_ASSISTANT_ID,
            "phone_number": "",
            "company_name": IIFL_DISPLAY_NAME,
            "use_case": str(max(1, int(seat_limit or DEFAULT_SEAT_LIMIT))),
        },
    )


def _iifl_lead_queryset(status: str | None = None):
    queryset = IncomingLead.objects.filter(company="iifl").order_by("-created_at")
    if status and status != "all":
        queryset = queryset.filter(status=status)
    return queryset


def _serialize_lead(
    lead: IncomingLead,
    result_by_conversation: dict[str, CallResult] | None = None,
    result_by_phone: dict[str, CallResult] | None = None,
) -> dict:
    result = (result_by_conversation or {}).get(str(lead.conversation_id or ""))
    if not result:
        result = (result_by_phone or {}).get(_normalize_phone(lead.phone_number))
    status = str(getattr(lead, "status", "pending") or "pending")
    has_call_result = bool(result) and status != "pending"
    analysis = _analysis_for_lead(lead, result if has_call_result else None)
    transcription = _render_transcript(getattr(result, "transcript", None)) if has_call_result else ""
    raw_summary = getattr(result, "summary", None) if has_call_result else None
    ai_summary = _clean_display_text(raw_summary or analysis.get("summary"))
    site_visit_agreed = analysis.get("site_visit_agreed") if has_call_result else None
    call_duration = getattr(result, "duration_seconds", None) if has_call_result else None
    called_at = getattr(result, "call_time", None) if has_call_result else None
    store_location_discussed = analysis.get("store_location_discussed") if has_call_result else None
    key_objections = analysis.get("key_objections") or [] if has_call_result else []
    status_label = {
        "pending": "Pending",
        "processing": "Calling",
        "completed": "Completed",
        "failed": "Failed",
    }.get(status, status.title())
    return {
        "id": lead.id,
        "unique_id": lead.unique_id or "",
        "name": lead.full_name or "",
        "email": lead.email or "",
        "phone": lead.phone_number or "",
        "status": status,
        "status_label": status_label,
        "transcription": transcription,
        "ai_summary": ai_summary,
        "site_visit_agreed": _site_visit_label(site_visit_agreed) if has_call_result else "",
        "site_visit_agreed_value": site_visit_agreed,
        "call_status": analysis.get("call_status") if has_call_result else None,
        "call_status_label": analysis.get("call_status_label") if has_call_result else "",
        "key_objections": key_objections,
        "key_objections_label": ", ".join(key_objections) if key_objections else "",
        "store_location_discussed": _store_location_label(store_location_discussed) if has_call_result else "",
        "store_location_discussed_value": store_location_discussed,
        "follow_up_required": _follow_up_label(analysis.get("follow_up_required")) if has_call_result else "",
        "follow_up_required_value": analysis.get("follow_up_required") if has_call_result else None,
        "sentiment": (analysis.get("sentiment") or (getattr(result, "sentiment", None) if result else None) or "") if has_call_result else "",
        "call_duration": call_duration if call_duration is not None else "",
        "call_duration_label": _format_duration(call_duration) if has_call_result else "",
        "called_at": _format_dt(called_at),
        "conversation_id": lead.conversation_id or "",
        "company": lead.company or "",
        "error_message": lead.error_message or "",
    }


def _build_iifl_payload(status: str | None = None) -> dict:
    _sync_lead_status_from_callstatus()
    leads = list(_iifl_lead_queryset(status=status))
    conversations = [lead.conversation_id for lead in leads if lead.conversation_id]
    result_by_conversation: dict[str, CallResult] = {}
    result_by_phone: dict[str, CallResult] = {}
    if conversations:
        for result in CallResult.objects.filter(conversation_id__in=conversations):
            result_by_conversation[result.conversation_id] = result
    phone_numbers = {_normalize_phone(lead.phone_number) for lead in leads if _normalize_phone(lead.phone_number)}
    if phone_numbers:
        for result in CallResult.objects.filter(phone_number__isnull=False):
            normalized_phone = _normalize_phone(getattr(result, "phone_number", None))
            if normalized_phone and normalized_phone in phone_numbers and normalized_phone not in result_by_phone:
                result_by_phone[normalized_phone] = result
    serialized = [_serialize_lead(lead, result_by_conversation, result_by_phone) for lead in leads]
    call_status_counts: dict[str, int] = {}
    for row in serialized:
        label = row.get("call_status_label") or ""
        if not label:
            continue
        call_status_counts[label] = call_status_counts.get(label, 0) + 1
    return {
        "leads": serialized,
        "total": len(serialized),
        "pending": sum(1 for row in serialized if row["status"] == "pending"),
        "processing": sum(1 for row in serialized if row["status"] == "processing"),
        "completed": sum(1 for row in serialized if row["status"] == "completed"),
        "failed": sum(1 for row in serialized if row["status"] == "failed"),
        "site_visit_agreed": sum(1 for row in serialized if row.get("site_visit_agreed_value") is True),
        "follow_up_required": sum(1 for row in serialized if row.get("follow_up_required_value") is True),
        "call_status_counts": call_status_counts,
    }


def _ensure_dispatcher_running(seat_limit: int) -> dict:
    state = _load_campaign_state()
    dispatcher = _dispatcher_status(IIFL_DISPATCHER_KEY)
    pending_exists = IncomingLead.objects.filter(company="iifl", status="pending").exists()
    processing_exists = IncomingLead.objects.filter(company="iifl", status="processing").exists()
    if state["running"] and not dispatcher["running"] and (pending_exists or processing_exists):
        _kickoff_auto_processing(
            service_key="iifl",
            seat_limit=seat_limit,
            company_filter="iifl",
            dispatcher_key=IIFL_DISPATCHER_KEY,
        )
        dispatcher = _dispatcher_status(IIFL_DISPATCHER_KEY)
    return dispatcher


@csrf_exempt
def iifl_campaign_page(request):
    if request.method != "GET":
        return HttpResponse(status=405)

    state = _load_campaign_state()
    dispatcher = _ensure_dispatcher_running(state["seat_limit"])
    payload = _build_iifl_payload()
    campaign_leads = IncomingLead.objects.filter(company="iifl")
    campaign_choices = list(
        campaign_leads.exclude(campaign__isnull=True).exclude(campaign="").values_list("campaign", flat=True).distinct().order_by("campaign")
    )
    source_choices = list(
        campaign_leads.exclude(lead_source__isnull=True).exclude(lead_source="").values_list("lead_source", flat=True).distinct().order_by("lead_source")
    )
    return render(
        request,
        "iifl_campaign.html",
        {
            "iifl_state": state,
            "dispatcher": dispatcher,
            "service_options": [{"key": "iifl", "label": IIFL_DISPLAY_NAME}],
            "selected_service": "iifl",
            "leads": payload["leads"],
            "stats": {
                "total": payload["total"],
                "pending": payload["pending"],
                "processing": payload["processing"],
                "completed": payload["completed"],
                "failed": payload["failed"],
                "site_visit_agreed": payload["site_visit_agreed"],
                "follow_up_required": payload["follow_up_required"],
                "call_status_counts": payload["call_status_counts"],
            },
            "campaign_choices": campaign_choices,
            "source_choices": source_choices,
        },
    )


@csrf_exempt
def iifl_upload_csv(request):
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "Method Not Allowed. Use POST."}, status=405)

    uploaded = request.FILES.get("csv_file") or request.FILES.get("file")
    if not uploaded:
        return JsonResponse({"status": "error", "message": "csv_file is required"}, status=400)

    try:
        decoded = uploaded.read().decode("utf-8-sig")
    except Exception:
        decoded = uploaded.read().decode("latin-1")

    reader = csv.DictReader(io.StringIO(decoded))
    inserted = []
    skipped = []

    for index, row in enumerate(reader, start=1):
        unique_id = (row.get("unique_id") or row.get("Unique ID") or row.get("id") or row.get("uniqueId") or "").strip()
        name = (row.get("name") or row.get("full_name") or row.get("Full Name") or row.get("member_name") or "").strip()
        email = (row.get("email") or row.get("Email") or row.get("actual_email") or "").strip() or None
        phone = (row.get("phone") or row.get("phone_number") or row.get("Phone") or row.get("mobile") or "").strip()
        campaign = (row.get("campaign") or row.get("Campaign") or IIFL_DISPLAY_NAME).strip() or IIFL_DISPLAY_NAME
        source = (row.get("lead_source") or row.get("Lead Source") or row.get("source") or "IIFL CSV").strip() or "IIFL CSV"

        if not phone:
            skipped.append({"row": index, "reason": "missing_phone"})
            continue

        defaults = {
            "phone_number": phone,
            "full_name": name or None,
            "email": email,
            "campaign": campaign,
            "lead_source": source,
            "company": "iifl",
            "status": "pending",
            "processed_at": None,
            "conversation_id": None,
            "error_message": None,
        }

        if unique_id:
            lead, _created = IncomingLead.objects.update_or_create(
                company="iifl",
                unique_id=unique_id,
                defaults={**defaults, "unique_id": unique_id},
            )
        else:
            lead = IncomingLead.objects.create(
                unique_id=None,
                **defaults,
            )

        inserted.append({
            "id": lead.id,
            "unique_id": lead.unique_id or "",
            "name": lead.full_name or "",
            "email": lead.email or "",
            "phone": lead.phone_number or "",
            "status": lead.status,
        })

    _save_campaign_state(seat_limit=_load_campaign_state()["seat_limit"], running=_load_campaign_state()["running"])
    return JsonResponse({
        "status": "ok",
        "inserted_leads": inserted,
        "skipped": skipped,
        "total_inserted": len(inserted),
    })


@csrf_exempt
def iifl_leads_api(request):
    if request.method != "GET":
        return JsonResponse({"status": "error", "message": "Method Not Allowed. Use GET."}, status=405)

    status_filter = (request.GET.get("status") or "all").strip()
    state = _load_campaign_state()
    dispatcher = _dispatcher_status(IIFL_DISPATCHER_KEY)
    payload = _build_iifl_payload(status=status_filter)
    return JsonResponse({
        "status": "ok",
        "campaign_state": state,
        "dispatcher": dispatcher,
        "stats": payload,
        "leads": payload["leads"],
    })


@csrf_exempt
def iifl_start_calling(request):
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "Method Not Allowed. Use POST."}, status=405)

    payload = {}
    try:
        if request.content_type and "application/json" in request.content_type.lower():
            payload = json.loads(request.body or "{}")
    except Exception:
        payload = {}

    try:
        seat_limit_value = (
            payload.get("max_concurrent_seats")
            or payload.get("seat_limit")
            or payload.get("batch_size")
            or request.POST.get("seat_limit")
            or request.POST.get("batch_size")
            or DEFAULT_SEAT_LIMIT
        )
        seat_limit = int(seat_limit_value)
    except (TypeError, ValueError):
        seat_limit = DEFAULT_SEAT_LIMIT
    seat_limit = max(1, min(seat_limit, 100))

    _save_campaign_state(seat_limit=seat_limit, running=True)
    started = _kickoff_auto_processing(
        service_key="iifl",
        seat_limit=seat_limit,
        company_filter="iifl",
        dispatcher_key=IIFL_DISPATCHER_KEY,
    )
    dispatcher = _dispatcher_status(IIFL_DISPATCHER_KEY)
    return JsonResponse({
        "status": "ok",
        "started": bool(started),
        "campaign_state": _load_campaign_state(),
        "dispatcher": dispatcher,
    })


@csrf_exempt
def iifl_stop_calling(request):
    if request.method != "POST":
        return JsonResponse({"status": "error", "message": "Method Not Allowed. Use POST."}, status=405)

    stopped = _stop_dispatcher(IIFL_DISPATCHER_KEY)
    _save_campaign_state(seat_limit=_load_campaign_state()["seat_limit"], running=False)
    return JsonResponse({
        "status": "ok",
        "stopped": stopped,
        "campaign_state": _load_campaign_state(),
        "dispatcher": _dispatcher_status(IIFL_DISPATCHER_KEY),
    })


@csrf_exempt
def iifl_download_results(request):
    if request.method != "GET":
        return JsonResponse({"status": "error", "message": "Method Not Allowed. Use GET."}, status=405)

    leads = list(IncomingLead.objects.filter(company="iifl").order_by("-created_at"))
    result_map: dict[str, CallResult] = {}
    conversations = [lead.conversation_id for lead in leads if lead.conversation_id]
    if conversations:
        for result in CallResult.objects.filter(conversation_id__in=conversations):
            result_map[result.conversation_id] = result

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="iifl_results.csv"'
    writer = csv.writer(response)
    writer.writerow([
        "unique_id",
        "name",
        "email",
        "phone",
        "status",
        "call_status",
        "call_status_label",
        "transcription",
        "ai_summary",
        "site_visit_agreed",
        "follow_up_required",
        "store_location_discussed",
        "key_objections",
        "call_duration",
        "called_at",
    ])

    for lead in leads:
        result = result_map.get(lead.conversation_id or "")
        analysis = _analysis_for_lead(lead, result)
        writer.writerow([
            _excel_safe(lead.unique_id),
            _excel_safe(lead.full_name),
            _excel_safe(lead.email),
            _excel_safe(lead.phone_number),
            _excel_safe(lead.status),
            _excel_safe(analysis.get("call_status") or ""),
            _excel_safe(analysis.get("call_status_label") or ""),
            _excel_safe(_render_transcript(getattr(result, "transcript", None)) if result else ""),
            _excel_safe(getattr(result, "summary", None) if result else analysis.get("summary") or ""),
            _excel_safe(_site_visit_label(analysis.get("site_visit_agreed") if result else None)),
            _excel_safe(_follow_up_label(analysis.get("follow_up_required") if result else None)),
            _excel_safe(_store_location_label(analysis.get("store_location_discussed")) if result else ""),
            _excel_safe(", ".join(analysis.get("key_objections") or [])),
            _excel_safe(getattr(result, "duration_seconds", None) if result else ""),
            _excel_safe(_format_dt(getattr(result, "call_time", None) if result else lead.processed_at)),
        ])

    return response
