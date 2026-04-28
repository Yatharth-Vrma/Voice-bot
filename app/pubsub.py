import json
import logging
import os
import threading
import time
from datetime import timedelta
from urllib.parse import quote
from django.db import transaction
import boto3
from django.db.models import Q
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from app.url_shortener import create_short_url
from django.utils import timezone
from django.conf import settings
from app.models import (
    CallResult,
    CallStatus,
    FrontendIngestionRecord,
    IncomingLead,
    PubSubEvent,
    ScheduledTask,
)
from app.utils import is_valid_indian_mobile
from app.services.frontend_ingestion import ingest_post_call_to_frontend
from app.services.voicemail_detection import is_voicemail_transcript
from app.services.call_limiter import CALL_LIMITER
from app.services.ipv import (
    ahmedabad_campaign_service as ipv_ahmedabad_campaign_service,
    consultation_campaign_service as ipv_consultation_campaign_service,
    meta_campaign_service as ipv_meta_campaign_service,
    meta_form_leads_campaign_service as ipv_meta_form_leads_march_campaign_service,
    pan_india_crm_leads_campaign_service as ipv_pan_india_crm_leads_march_campaign_service,
    post_event_followup_campaign_service as ipv_post_event_followup_march_campaign_service,
    re_engagement_call_campaign_service as ipv_re_engagement_call_march_campaign_service,
    reminder_call_campaign_service as ipv_reminder_call_march_campaign_service,
    reminder_campaign_service as ipv_reminder_campaign_service,
)

from iifl.bot_config import trigger_iifl_call
	
logger = logging.getLogger(__name__)
MAX_PARALLEL_PROCESSING = 5
DASHBOARD_ROW_LIMIT = 600
DEFAULT_SERVICE_KEY = "ipv_consultation"
DISPATCHER_REGISTRY = {}
DISPATCHER_LOCK = threading.Lock()
DISPATCHER_STOP_FLAGS = {}
DISPATCHER_CONFIG = {}
DISPATCHER_RUNTIME = {}
DISPATCHER_RUNTIME_LOCK = threading.Lock()
_S3_CLIENT = None


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


DISPATCH_TOKEN_SAFE_BURST = max(1, _env_int("DISPATCH_TOKEN_SAFE_BURST", 4))
DISPATCH_TOKEN_AVG_CALL_SECONDS = max(10, _env_int("DISPATCH_TOKEN_AVG_CALL_SECONDS", 15))
DISPATCH_BREAKER_COOLDOWN_SECONDS = max(10, _env_int("DISPATCH_BREAKER_COOLDOWN_SECONDS", 45))
DISPATCH_REMOTE_FRESH_TTL_SECONDS = max(0, _env_int("DISPATCH_REMOTE_FRESH_TTL_SECONDS", 5))
DISPATCH_DUPLICATE_GUARD_SECONDS = max(30, _env_int("DISPATCH_DUPLICATE_GUARD_SECONDS", 180))
DISPATCH_CONCURRENCY_SAFETY_MARGIN = max(1, _env_int("DISPATCH_CONCURRENCY_SAFETY_MARGIN", 1))

SERVICE_REGISTRY = {
    "ipv_consultation": {
        "label": "IPV Consultation Bot",
        "campaign_name": "IPV_CONSULTATION",
        "trigger": ipv_consultation_campaign_service.trigger_call,
        "verify": ipv_consultation_campaign_service.verify_call_connection,
    },
    "ipv_meta": {
        "label": "IPV Meta Bot",
        "campaign_name": "IPV_META",
        "trigger": ipv_meta_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_reminder": {
        "label": "IPV Reminder Bot",
        "campaign_name": "IPV_REMINDER",
        "trigger": ipv_reminder_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_ahmedabad": {
        "label": "IPV Ahmedabad Bot",
        "campaign_name": "IPV_AHMEDABAD",
        "trigger": ipv_ahmedabad_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_pan_india_crm_leads_march": {
        "label": "PAN INDIA CRM LEADS (March)",
        "campaign_name": "IPV_PAN_INDIA_CRM_LEADS_MARCH",
        "trigger": ipv_pan_india_crm_leads_march_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_meta_form_leads_march": {
        "label": "META / FORM LEADS (March)",
        "campaign_name": "IPV_META_FORM_LEADS_MARCH",
        "trigger": ipv_meta_form_leads_march_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_reminder_call_march": {
        "label": "REMINDER CALL (March)",
        "campaign_name": "IPV_REMINDER_CALL_MARCH",
        "trigger": ipv_reminder_call_march_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_post_event_followup_march": {
        "label": "POST EVENT FOLLOW-UP (March)",
        "campaign_name": "IPV_POST_EVENT_FOLLOWUP_MARCH",
        "trigger": ipv_post_event_followup_march_campaign_service.trigger_call,
        "verify": None,
    },
    "ipv_re_engagement_call_march": {
        "label": "RE-ENGAGEMENT CALL (March)",
        "campaign_name": "IPV_RE_ENGAGEMENT_CALL_MARCH",
        "trigger": ipv_re_engagement_call_march_campaign_service.trigger_call,
        "verify": None,
    },
    "iifl": {
        "label": "IIFL Gold Loan",
        "campaign_name": "IIFL_GOLD_LOAN",
        "trigger": trigger_iifl_call,
        "verify": None,
    },
}


def _error_response(message, status_code):
    return JsonResponse({"status": "error", "message": message}, status=status_code)

def _get_s3_client():
    """
    Lazily create a boto3 S3 client for generating presigned URLs.
    If credentials are missing, returns None.
    """
    global _S3_CLIENT
    if _S3_CLIENT is not None:
        return _S3_CLIENT

    access_key = getattr(settings, "AWS_ACCESS_KEY_ID", None)
    secret_key = getattr(settings, "AWS_SECRET_ACCESS_KEY", None)
    region = getattr(settings, "REGION_NAME", None)
    if not access_key or not secret_key:
        _S3_CLIENT = None
        return None

    try:
        _S3_CLIENT = boto3.client(
            "s3",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
        )
    except Exception:
        _S3_CLIENT = None
    return _S3_CLIENT


def _build_public_recording_url(recording_ref: str | None, conversation_id: str | None = None) -> str | None:
    """
    Convert stored recording refs (S3 keys/relative paths) into short URLs for Salesforce.
    Uses URL shortener service to create compact redirects (<255 chars).
    If already a URL, return as-is.
    """
    if not recording_ref:
        return None
    
    # Try to create short URL first
    if conversation_id:
        try:
            short_url = create_short_url(
                recording_ref=recording_ref,
                conversation_id=conversation_id,
                base_url=None,  # Uses settings.BASE_URL
                expires_hours=720,  # 30 days
            )
            if short_url:
                logger.info(f"[PULL_API] Created short URL for {conversation_id}: {short_url}")
                return short_url
        except Exception as e:
            logger.error(f"[PULL_API] Failed to create short URL for {conversation_id}: {e}")
    
    # Fallback: if already a URL, return as-is
    if isinstance(recording_ref, str) and recording_ref.startswith("http"):
        return recording_ref

    # Fallback: generate presigned URL (long)
    bucket = getattr(settings, "AUDIO_CALL_BUCKET", None) or getattr(settings, "BUCKET", None)
    region = getattr(settings, "REGION_NAME", None)
    if not bucket:
        return str(recording_ref)

    key = str(recording_ref).lstrip("/")

    s3_client = _get_s3_client()
    if s3_client:
        try:
            expires_in = int(getattr(settings, "S3_PRESIGN_EXPIRES", 3600) or 3600)
            if expires_in < 60:
                expires_in = 60
            return s3_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except Exception:
            pass

    safe_key = quote(key, safe="/")
    if region:
        return f"https://{bucket}.s3.{region}.amazonaws.com/{safe_key}"
    return f"https://{bucket}.s3.amazonaws.com/{safe_key}"


def _log_event(event_type, message, lead=None, conversation_id=None, payload=None):
    try:
        PubSubEvent.objects.create(
            lead=lead if isinstance(lead, IncomingLead) else None,
            conversation_id=conversation_id or (getattr(lead, "conversation_id", None) if lead else None),
            event_type=str(event_type or "system")[:32],
            message=str(message or "")[:500],
            payload=payload if isinstance(payload, dict) else None,
        )
    except Exception:
        # Logging must never break call processing.
        return None
    return None


def _resolve_service_key(service_key):
    if service_key in SERVICE_REGISTRY:
        return service_key
    return DEFAULT_SERVICE_KEY


def _infer_service_key_from_campaign(campaign):
    value = str(campaign or "").upper()
    if "IIFL" in value:
        return "iifl"
    if "PAN INDIA" in value and "CRM" in value:
        return "ipv_pan_india_crm_leads_march"
    if "META" in value and "FORM" in value:
        return "ipv_meta_form_leads_march"
    if "POST EVENT" in value and "FOLLOW" in value:
        return "ipv_post_event_followup_march"
    if ("RE-ENGAGEMENT" in value or "RE ENGAGEMENT" in value) and "CALL" in value:
        return "ipv_re_engagement_call_march"
    if "REMINDER CALL" in value:
        return "ipv_reminder_call_march"
    if "META" in value:
        return "ipv_meta"
    if "REMINDER" in value:
        return "ipv_reminder"
    if "AHMEDABAD" in value:
        return "ipv_ahmedabad"
    if "CONSULTATION" in value:
        return "ipv_consultation"
    return DEFAULT_SERVICE_KEY


def _infer_service_key_from_lead(lead):
    if not lead:
        return DEFAULT_SERVICE_KEY

    company_value = str(getattr(lead, "company", "") or "").strip().lower()
    if company_value == "iifl":
        return "iifl"

    # Prefer explicit campaign-based routing when present.
    campaign_key = _infer_service_key_from_campaign(getattr(lead, "campaign", None))
    if campaign_key != DEFAULT_SERVICE_KEY:
        return campaign_key

    source_value = str(getattr(lead, "lead_source", "") or "").upper()
    if "PAN INDIA" in source_value and "CRM" in source_value:
        return "ipv_pan_india_crm_leads_march"
    if "META" in source_value and "FORM" in source_value:
        return "ipv_meta_form_leads_march"
    if "POST EVENT" in source_value and "FOLLOW" in source_value:
        return "ipv_post_event_followup_march"
    if ("RE-ENGAGEMENT" in source_value or "RE ENGAGEMENT" in source_value) and "CALL" in source_value:
        return "ipv_re_engagement_call_march"
    if "REMINDER CALL" in source_value:
        return "ipv_reminder_call_march"
    if "META" in source_value:
        return "ipv_meta"
    if "REMINDER" in source_value:
        return "ipv_reminder"
    if "AHMEDABAD" in source_value:
        return "ipv_ahmedabad"
    if "CONSULTATION" in source_value:
        return "ipv_consultation"

    return DEFAULT_SERVICE_KEY


def _effective_service_key(service_key, lead=None, allow_infer=True):
    resolved = _resolve_service_key(service_key)
    if not allow_infer or resolved != DEFAULT_SERVICE_KEY:
        return resolved
    if lead:
        return _infer_service_key_from_lead(lead)
    return resolved


def _normalize_filter_value(value):
    value = str(value or "").strip()
    if not value or value.lower() == "all":
        return ""
    return value


def _normalize_filter_values(request, key):
    """
    Parse multi-select query parameters.
    Accepts repeated keys (?campaign=A&campaign=B) and strips empty/"all" values.
    """
    raw_values = request.GET.getlist(key)
    if not raw_values:
        single = request.GET.get(key)
        raw_values = [single] if single is not None else []

    normalized = []
    seen = set()
    for item in raw_values:
        value = str(item or "").strip()
        if not value or value.lower() == "all":
            continue
        if value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


def _active_call_seats(company_filter: str | None = None):
    # Use live queue status; CallStatus lacks timestamps and can become stale.
    query = IncomingLead.objects.filter(status="processing")
    if company_filter:
        query = query.filter(company=company_filter)
    return query.count()


def _dispatcher_status(dispatcher_key: str = "pending_dispatcher") -> dict:
    with DISPATCHER_LOCK:
        thread = DISPATCHER_REGISTRY.get(dispatcher_key)
        running = bool(thread and thread.is_alive())
        cfg = DISPATCHER_CONFIG.get(dispatcher_key) or {}
    return {"running": running, "config": cfg}


def _stop_dispatcher(dispatcher_key: str = "pending_dispatcher") -> bool:
    with DISPATCHER_LOCK:
        thread = DISPATCHER_REGISTRY.get(dispatcher_key)
        if not (thread and thread.is_alive()):
            DISPATCHER_REGISTRY.pop(dispatcher_key, None)
            DISPATCHER_STOP_FLAGS.pop(dispatcher_key, None)
            DISPATCHER_CONFIG.pop(dispatcher_key, None)
            _clear_dispatcher_runtime(dispatcher_key)
            return False
        stop_event = DISPATCHER_STOP_FLAGS.get(dispatcher_key)
        if stop_event is not None:
            stop_event.set()
        return True


def _now_monotonic() -> float:
    return time.monotonic()


def _build_dispatcher_runtime(dispatcher_key: str, seat_limit: int) -> dict:
    from app.services.call_limiter import CALL_LIMITER

    provider_limit = max(1, int(getattr(CALL_LIMITER, "org_limit", 1) or 1))
    provider_safe_ceiling = max(1, provider_limit - DISPATCH_CONCURRENCY_SAFETY_MARGIN)
    safe_burst_limit = max(1, min(int(seat_limit), provider_safe_ceiling, DISPATCH_TOKEN_SAFE_BURST))
    refill_rate = float(safe_burst_limit) / float(DISPATCH_TOKEN_AVG_CALL_SECONDS)
    now = _now_monotonic()
    return {
        "dispatcher_key": dispatcher_key,
        "bucket": {
            "capacity": float(safe_burst_limit),
            "tokens": float(safe_burst_limit),
            "refill_rate": float(refill_rate),
            "last_refill": now,
            "avg_call_seconds": int(DISPATCH_TOKEN_AVG_CALL_SECONDS),
            "safe_burst_limit": int(safe_burst_limit),
        },
        "breaker": {
            "state": "closed",
            "open_until": 0.0,
            "cooldown_seconds": int(DISPATCH_BREAKER_COOLDOWN_SECONDS),
            "reason": "",
            "payload": None,
            "last_trip_at": 0.0,
        },
        "recent_starts": {},
    }


def _init_dispatcher_runtime(dispatcher_key: str, seat_limit: int) -> None:
    runtime = _build_dispatcher_runtime(dispatcher_key, seat_limit)
    with DISPATCHER_RUNTIME_LOCK:
        DISPATCHER_RUNTIME[dispatcher_key] = runtime


def _clear_dispatcher_runtime(dispatcher_key: str) -> None:
    with DISPATCHER_RUNTIME_LOCK:
        DISPATCHER_RUNTIME.pop(dispatcher_key, None)


def _refill_bucket_locked(runtime: dict) -> None:
    bucket = runtime.get("bucket") or {}
    now = _now_monotonic()
    last_refill = float(bucket.get("last_refill") or now)
    elapsed = max(0.0, now - last_refill)
    refill_rate = float(bucket.get("refill_rate") or 0.0)
    capacity = float(bucket.get("capacity") or 1.0)
    tokens = float(bucket.get("tokens") or 0.0)
    if elapsed > 0 and refill_rate > 0:
        tokens = min(capacity, tokens + (elapsed * refill_rate))
    bucket["tokens"] = tokens
    bucket["last_refill"] = now
    runtime["bucket"] = bucket


def _take_dispatch_tokens(dispatcher_key: str, requested: int) -> int:
    requested = max(0, int(requested or 0))
    if requested <= 0:
        return 0
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return requested
        _refill_bucket_locked(runtime)
        bucket = runtime.get("bucket") or {}
        available = int(float(bucket.get("tokens") or 0.0))
        granted = max(0, min(requested, available))
        if granted > 0:
            bucket["tokens"] = max(0.0, float(bucket.get("tokens") or 0.0) - float(granted))
        runtime["bucket"] = bucket
        DISPATCHER_RUNTIME[dispatcher_key] = runtime
        return granted


def _token_bucket_snapshot(dispatcher_key: str) -> dict:
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return {
                "capacity": 0.0,
                "tokens": 0.0,
                "refill_rate": 0.0,
                "safe_burst_limit": 0,
                "avg_call_seconds": DISPATCH_TOKEN_AVG_CALL_SECONDS,
            }
        _refill_bucket_locked(runtime)
        bucket = runtime.get("bucket") or {}
        DISPATCHER_RUNTIME[dispatcher_key] = runtime
        return {
            "capacity": float(bucket.get("capacity") or 0.0),
            "tokens": float(bucket.get("tokens") or 0.0),
            "refill_rate": float(bucket.get("refill_rate") or 0.0),
            "safe_burst_limit": int(bucket.get("safe_burst_limit") or 0),
            "avg_call_seconds": int(bucket.get("avg_call_seconds") or DISPATCH_TOKEN_AVG_CALL_SECONDS),
        }


def _trip_dispatcher_breaker(dispatcher_key: str, reason: str, payload: dict | None = None) -> None:
    now = _now_monotonic()
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return
        breaker = runtime.get("breaker") or {}
        cooldown = int(breaker.get("cooldown_seconds") or DISPATCH_BREAKER_COOLDOWN_SECONDS)
        cooldown = max(10, cooldown)
        breaker["state"] = "open"
        breaker["open_until"] = now + cooldown
        breaker["reason"] = str(reason or "over_concurrency")
        breaker["payload"] = payload if isinstance(payload, dict) else None
        breaker["last_trip_at"] = now
        runtime["breaker"] = breaker
        DISPATCHER_RUNTIME[dispatcher_key] = runtime
    logger.warning(
        "[dispatcher] breaker tripped (key=%s reason=%s cooldown=%ss payload=%s)",
        dispatcher_key,
        reason,
        cooldown,
        payload if isinstance(payload, dict) else {},
    )


def _breaker_snapshot(dispatcher_key: str) -> dict:
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return {
                "state": "closed",
                "open_until": 0.0,
                "remaining_seconds": 0.0,
                "reason": "",
            }
        breaker = runtime.get("breaker") or {}
        state = str(breaker.get("state") or "closed")
        open_until = float(breaker.get("open_until") or 0.0)
        now = _now_monotonic()
        remaining = max(0.0, open_until - now)
        if state == "open" and remaining <= 0:
            state = "half-open"
            breaker["state"] = state
            runtime["breaker"] = breaker
            DISPATCHER_RUNTIME[dispatcher_key] = runtime
        return {
            "state": state,
            "open_until": open_until,
            "remaining_seconds": remaining,
            "reason": str(breaker.get("reason") or ""),
        }


def _set_breaker_closed(dispatcher_key: str) -> None:
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return
        breaker = runtime.get("breaker") or {}
        breaker["state"] = "closed"
        breaker["open_until"] = 0.0
        breaker["reason"] = ""
        breaker["payload"] = None
        runtime["breaker"] = breaker
        DISPATCHER_RUNTIME[dispatcher_key] = runtime


def _prune_recent_starts_locked(runtime: dict) -> None:
    recent = runtime.get("recent_starts") or {}
    now = _now_monotonic()
    ttl = float(DISPATCH_DUPLICATE_GUARD_SECONDS)
    stale = [k for k, ts in recent.items() if now - float(ts or 0.0) > ttl]
    for key in stale:
        recent.pop(key, None)
    runtime["recent_starts"] = recent


def _recent_start_guard_phone_key(phone_number: str | None) -> str:
    phone_value = str(phone_number or "").strip()
    return phone_value


def _mark_recent_start(dispatcher_key: str, phone_number: str | None) -> None:
    key = _recent_start_guard_phone_key(phone_number)
    if not key:
        return
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return
        _prune_recent_starts_locked(runtime)
        recent = runtime.get("recent_starts") or {}
        recent[key] = _now_monotonic()
        runtime["recent_starts"] = recent
        DISPATCHER_RUNTIME[dispatcher_key] = runtime


def _recent_start_guard_phones(dispatcher_key: str) -> set[str]:
    with DISPATCHER_RUNTIME_LOCK:
        runtime = DISPATCHER_RUNTIME.get(dispatcher_key)
        if not runtime:
            return set()
        _prune_recent_starts_locked(runtime)
        DISPATCHER_RUNTIME[dispatcher_key] = runtime
        return {str(k).strip() for k in (runtime.get("recent_starts") or {}).keys() if str(k).strip()}


def _log_dispatch_decision(
    *,
    dispatcher_key: str,
    decision: str,
    reason: str,
    lead_id: int | None = None,
    phone_number: str | None = None,
    local_processing_count: int | None = None,
    remote_state: dict | None = None,
    token_state: dict | None = None,
    breaker_state: dict | None = None,
    extra: dict | None = None,
    level: str = "info",
) -> None:
    payload = {
        "ts": timezone.now().isoformat(),
        "dispatcher_key": dispatcher_key,
        "decision": str(decision or ""),
        "reason": str(reason or ""),
        "lead_id": lead_id,
        "phone_number": phone_number,
        "local_processing_count": local_processing_count,
        "remote_active_count": (remote_state or {}).get("active_count"),
        "remote_available_slots": (remote_state or {}).get("available_slots"),
        "remote_margin": (remote_state or {}).get("margin"),
        "remote_source": (remote_state or {}).get("source"),
        "token_available": (token_state or {}).get("tokens"),
        "token_capacity": (token_state or {}).get("capacity"),
        "token_refill_rate": (token_state or {}).get("refill_rate"),
        "breaker_state": (breaker_state or {}).get("state"),
        "breaker_reason": (breaker_state or {}).get("reason"),
        "breaker_remaining_seconds": (breaker_state or {}).get("remaining_seconds"),
    }
    if isinstance(extra, dict) and extra:
        payload["extra"] = extra
    log_func = getattr(logger, level, logger.info)
    log_func("[dispatcher] decision=%s", json.dumps(payload, default=str, sort_keys=True))


def _sync_lead_status_from_callstatus():
    # IMPORTANT:
    # A Vapi call can be "completed" before our post-call pipeline finishes
    # (analysis, recording normalization/upload, frontend ingestion).
    # We keep the lead in `processing` until we have evidence that the post-call
    # pipeline ran (CallResult and/or FrontendIngestionRecord attempt).
    tracked = list(
        IncomingLead.objects.filter(status="processing")
        .exclude(conversation_id__isnull=True)
        .exclude(conversation_id="")
        .order_by("-created_at")[:1000]
    )
    if not tracked:
        return

    conversation_ids = [row.conversation_id for row in tracked if row.conversation_id]
    status_map = {
        obj.conversation_id: obj.status
        for obj in CallStatus.objects.filter(conversation_id__in=conversation_ids).order_by("-id")
    }
    # Only successful frontend ingestion should advance the lead to completed.
    ingested_ids = set(
        FrontendIngestionRecord.objects.filter(
            conversation_id__in=conversation_ids,
            success=True,
        ).values_list("conversation_id", flat=True)
    )
    now = timezone.now()
    to_update = []

    for lead in tracked:
        call_status = status_map.get(lead.conversation_id)
        cid = lead.conversation_id
        # If post-call pipeline completed successfully for this call, mark completed.
        if lead.status != "completed" and cid in ingested_ids:
            lead.status = "completed"
            lead.processed_at = now
            lead.error_message = None
            to_update.append(lead)
            continue

        if call_status == "in_progress" and lead.status != "processing":
            lead.status = "processing"
            to_update.append(lead)

    if to_update:
        IncomingLead.objects.bulk_update(to_update, ["status", "processed_at", "error_message"])


def _schedule_finalize_for_stuck_processing_leads():
    """
    Best-effort reliability shim:
    If a lead stays in `processing` but we never got a final webhook, schedule a background
    finalize task which re-triggers our post-call pipeline to fetch artifacts from Vapi.

    This is intentionally lightweight and bounded; it runs during dashboard live polling.
    """
    stuck_after = int(getattr(settings, "VAPI_FINALIZE_STUCK_SECONDS", 300) or 300)
    delay_seconds = int(getattr(settings, "VAPI_FINALIZE_DELAY_SECONDS", 60) or 60)
    now = timezone.now()
    cutoff = now - timedelta(seconds=max(30, stuck_after))

    # 1. Self-Healing for "Ghost" Leads:
    # Leads that are `processing` but still have a `pending-` placeholder ID.
    # This means they never successfully reached Vapi (trigger failed or crash).
    ghost_cutoff = now - timedelta(seconds=max(600, stuck_after * 2))
    ghosts = list(
        IncomingLead.objects.filter(status="processing", processed_at__lte=ghost_cutoff)
        .filter(conversation_id__startswith="pending-")[:25]
    )
    for ghost in ghosts:
        logger.warning("[pubsub] Self-healing: Lead %s was stuck in processing with placeholder ID. Marking failed.", ghost.id)
        ghost.status = "failed"
        ghost.error_message = "Call trigger never completed (stuck in processing)."
        ghost.save(update_fields=["status", "error_message"])
        # Ensure seat is released if it was partially tracked
        CALL_LIMITER.release(ghost.conversation_id)

    # 2. Schedule Finalization for Leads with Real IDs:
    # Only consider recent leads with real IDs that still lack CallResult.
    candidates = list(
        IncomingLead.objects.filter(status="processing", processed_at__lte=cutoff)
        .exclude(conversation_id__isnull=True)
        .exclude(conversation_id="")
        .exclude(conversation_id__startswith="pending-")
        .order_by("-processed_at")[:25]
    )
    if not candidates:
        return

    # Optimized deduplication using the indexed call_id field.
    # If a finalize task has ever been created for a call_id, don't keep recreating it
    # on every dashboard poll. This prevents noisy duplicate post-call webhook hits.
    existing_finalize_call_ids = set(
        ScheduledTask.objects.filter(
            action="finalize_vapi_call",
            call_id__isnull=False,
            created_at__gte=cutoff,
        )
        .exclude(call_id="")
        .values_list("call_id", flat=True)
    )

    for lead in candidates:
        call_id = lead.conversation_id
        if not call_id:
            continue
        # If we already have a CallResult, don't schedule.
        if CallResult.objects.filter(conversation_id=call_id).exists():
            continue

        # Avoid spamming duplicates.
        if call_id in existing_finalize_call_ids:
            continue

        try:
            ScheduledTask.objects.create(
                action="finalize_vapi_call",
                call_id=call_id,
                payload={"call_id": call_id},
                run_at=now + timedelta(seconds=max(15, delay_seconds)),
                status="scheduled",
            )
            existing_finalize_call_ids.add(call_id)
            _log_event(
                "system",
                "Scheduled finalize_vapi_call due to missing CallResult.",
                lead=lead,
                conversation_id=call_id,
                payload={"cutoff_seconds": stuck_after},
            )
        except Exception:
            continue

# ==============================================================================
# 1. INTERNAL DASHBOARD VIEWS (For You)
# ==============================================================================


def _result_field(call_result, key, default=None):
    if isinstance(call_result, dict):
        return call_result.get(key, default)
    return getattr(call_result, key, default)


def _extract_ingestion_call_status(payload) -> str | None:
    if not isinstance(payload, dict):
        return None
    value = payload.get("callDataArr[0][call_status]")
    if value is None:
        value = payload.get("call_status")
    value = str(value or "").strip()
    return value or None


def _derive_completed_outcome_label(
    *,
    call_status_code: str | None = None,
    call_result=None,
    last_event_message: str | None = None,
) -> str | None:
    status_code = str(call_status_code or "").strip()
    
    mapping = {
        "1": "Completed",
        "2": "Busy",
        "3": "Abandoned",
        "4": "No Answer",
        "5": "Voicemail",
        "6": "Failed",
        "7": "Invalid",
    }
    
    if status_code in mapping:
        return mapping[status_code]

    # Optional Fallbacks if no status_code is mapped but there's a clear event message
    event_text = str(last_event_message or "").strip().lower()
    if "voicemail" in event_text:
        return "Voicemail"
    if "invalid_indian_mobile" in event_text:
        return "Invalid"
    if "failed" in event_text or "error" in event_text:
        return "Failed"
        
    return None


def _build_lead_status_display(
    *,
    status: str | None,
    call_status_code: str | None = None,
    call_result=None,
    last_event_message: str | None = None,
) -> str:
    normalized = str(status or "").strip().lower()
    status_code = str(call_status_code or "").strip()

    # If the system marked the event as 'completed', but the business outcome was failed/invalid,
    # force the parent row state to 'Failed'
    if normalized == "completed":
        if status_code in ("6", "7"):
            normalized = "failed"
            
    base_label = {
        "pending": "Pending",
        "processing": "Processing",
        "completed": "Completed",
        "failed": "Failed",
    }.get(normalized, str(status or "-").strip() or "-")

    if normalized not in ("completed", "failed"):
        return base_label

    outcome = _derive_completed_outcome_label(
        call_status_code=call_status_code,
        call_result=call_result,
        last_event_message=last_event_message,
    )
    if not outcome:
        return base_label
    return f"{base_label} ({outcome})"

def pubsub_dashboard(request):
    """
    Renders the HTML dashboard.
    """
    _sync_lead_status_from_callstatus()
    selected_service = _resolve_service_key(request.GET.get("service_key"))

    lead_q = (request.GET.get("lead_q") or "").strip()
    lead_status = (request.GET.get("lead_status") or "all").strip()
    lead_campaign_values = _normalize_filter_values(request, "lead_campaign")
    lead_source_values = _normalize_filter_values(request, "lead_source")

    result_q = (request.GET.get("result_q") or "").strip()
    result_fetch = (request.GET.get("result_fetch") or "all").strip()
    result_campaign_values = _normalize_filter_values(request, "result_campaign")
    result_source_values = _normalize_filter_values(request, "result_source")
    result_sentiment = (request.GET.get("result_sentiment") or "all").strip()

    leads_query = IncomingLead.objects.all().order_by("-created_at")
    if lead_status != "all":
        leads_query = leads_query.filter(status=lead_status)
    if lead_campaign_values:
        leads_query = leads_query.filter(campaign__in=lead_campaign_values)
    if lead_source_values:
        leads_query = leads_query.filter(lead_source__in=lead_source_values)
    if lead_q:
        leads_query = leads_query.filter(
            Q(phone_number__icontains=lead_q)
            | Q(full_name__icontains=lead_q)
            | Q(email__icontains=lead_q)
            | Q(campaign__icontains=lead_q)
            | Q(lead_source__icontains=lead_q)
            | Q(conversation_id__icontains=lead_q)
            | Q(error_message__icontains=lead_q)
        )
    incoming_leads = list(leads_query[:DASHBOARD_ROW_LIMIT])

    lead_ids = [lead.id for lead in incoming_leads if getattr(lead, "id", None)]
    conversation_ids = [lead.conversation_id for lead in incoming_leads if getattr(lead, "conversation_id", None)]

    latest_event_by_lead = {}
    if lead_ids:
        event_rows = PubSubEvent.objects.filter(lead_id__in=lead_ids).order_by("-created_at")[: (len(lead_ids) * 3)]
        for event in event_rows:
            if event.lead_id not in latest_event_by_lead:
                latest_event_by_lead[event.lead_id] = event

    ingestion_status_by_conversation = {}
    if conversation_ids:
        ingestion_rows = FrontendIngestionRecord.objects.filter(conversation_id__in=conversation_ids).only(
            "conversation_id",
            "payload",
        )
        for record in ingestion_rows:
            ingestion_status_by_conversation[record.conversation_id] = _extract_ingestion_call_status(record.payload)

    call_result_by_conversation = {}
    if conversation_ids:
        for row in CallResult.objects.filter(conversation_id__in=conversation_ids).values(
            "conversation_id",
            "sentiment",
            "duration_seconds",
        ):
            call_result_by_conversation[row["conversation_id"]] = row

    for lead in incoming_leads:
        conversation_id = getattr(lead, "conversation_id", None)
        event = latest_event_by_lead.get(getattr(lead, "id", None))
        lead.status_display = _build_lead_status_display(
            status=getattr(lead, "status", None),
            call_status_code=ingestion_status_by_conversation.get(conversation_id),
            call_result=call_result_by_conversation.get(conversation_id),
            last_event_message=(event.message if event else None),
        )

    # OPTION 1: STRICT FILTER - Only show CallResults with matching IncomingLead
    # This filters out Web Session calls (direct Vapi calls without lead queue)
    incoming_lead_conversations = set(
        IncomingLead.objects.filter(conversation_id__isnull=False).values_list("conversation_id", flat=True)
    )
    
    results_query = CallResult.objects.filter(
        conversation_id__in=incoming_lead_conversations
    ).order_by("-created_at")
    
    # IMPORTANT: Calculate counts BEFORE applying result_fetch filter
    # so the dashboard header shows total/fetched for FILTERED results only
    total_results_for_header = results_query.count()
    fetched_count_for_header = results_query.filter(pulled_at__isnull=False).count()
    unfetched_count_for_header = total_results_for_header - fetched_count_for_header
    
    if result_fetch == "fetched":
        results_query = results_query.filter(pulled_at__isnull=False)
    elif result_fetch == "not-fetched":
        results_query = results_query.filter(pulled_at__isnull=True)
    if result_sentiment != "all":
        results_query = results_query.filter(sentiment=result_sentiment)

    lead_link_rows = IncomingLead.objects.all().order_by("-created_at")
    lead_by_conversation = {}
    lead_by_phone = {}
    for lead in lead_link_rows:
        if lead.conversation_id and lead.conversation_id not in lead_by_conversation:
            lead_by_conversation[lead.conversation_id] = lead
        if lead.phone_number and lead.phone_number not in lead_by_phone:
            lead_by_phone[lead.phone_number] = lead

    results = []
    result_campaign_set = set(result_campaign_values)
    result_source_set = set(result_source_values)

    for row in results_query:
        # Hide voicemail-only calls from the dashboard "Call Results" table.
        if is_voicemail_transcript(getattr(row, "transcript", None)):
            pass
        # Only link by conversation_id (strict matching) to avoid false positives from phone number reuse
        linked_lead = lead_by_conversation.get(row.conversation_id)
        row.linked_full_name = (linked_lead.full_name if linked_lead else "") or ""
        row.linked_email = (linked_lead.email if linked_lead else "") or ""
        row.linked_campaign = (linked_lead.campaign if linked_lead else "") or ""
        row.linked_source = (linked_lead.lead_source if linked_lead else "") or ""
        
        # Lead must exist (already guaranteed by the filter above)
        # But keep the check for safety
        if not linked_lead:
            continue
        
        # Render "Listen" as a public URL if we stored an S3 key.
        row.recording_url = _build_public_recording_url(getattr(row, "recording_url", None))

        if result_campaign_set and row.linked_campaign not in result_campaign_set:
            continue
        if result_source_set and row.linked_source not in result_source_set:
            continue
        if result_q:
            haystack = " ".join(
                [
                    str(row.conversation_id or ""),
                    str(row.phone_number or ""),
                    str(row.summary or ""),
                    str(row.sentiment or ""),
                    str(row.linked_full_name or ""),
                    str(row.linked_email or ""),
                    str(row.linked_campaign or ""),
                    str(row.linked_source or ""),
                ]
            ).lower()
            if result_q.lower() not in haystack:
                continue

        results.append(row)

    campaign_choices = list(
        IncomingLead.objects.exclude(campaign__isnull=True)
        .exclude(campaign="")
        .values_list("campaign", flat=True)
        .distinct()
        .order_by("campaign")
    )
    source_choices = list(
        IncomingLead.objects.exclude(lead_source__isnull=True)
        .exclude(lead_source="")
        .values_list("lead_source", flat=True)
        .distinct()
        .order_by("lead_source")
    )
    sentiment_choices = list(
        CallResult.objects.exclude(sentiment__isnull=True)
        .exclude(sentiment="")
        .values_list("sentiment", flat=True)
        .distinct()
        .order_by("sentiment")
    )

    # Summary metrics for the dashboard header cards.
    total_leads = IncomingLead.objects.count()
    pending_count = IncomingLead.objects.filter(status="pending").count()
    processing_count = IncomingLead.objects.filter(status="processing").count()
    completed_count = IncomingLead.objects.filter(status="completed").count()
    failed_count = IncomingLead.objects.filter(status="failed").count()

    # Use the counts calculated BEFORE applying result_fetch filter
    # This shows the total filtered results, not just the currently displayed subset
    total_results = total_results_for_header
    fetched_count = fetched_count_for_header
    unfetched_count = unfetched_count_for_header
    active_seats = _active_call_seats()

    return render(request, 'pubsub_dashboard.html', {
        'incoming_leads': incoming_leads,
        'results': results,
        'campaign_choices': campaign_choices,
        'source_choices': source_choices,
        'sentiment_choices': sentiment_choices,
        'service_options': [
            {"key": key, "label": value["label"]} for key, value in SERVICE_REGISTRY.items()
        ],
        'selected_service': selected_service,
        'filters': {
            'lead_q': lead_q,
            'lead_status': lead_status,
            'lead_campaign': lead_campaign_values[0] if len(lead_campaign_values) == 1 else "all",
            'lead_source': lead_source_values[0] if len(lead_source_values) == 1 else "all",
            'lead_campaigns': lead_campaign_values,
            'lead_sources': lead_source_values,
            'result_q': result_q,
            'result_fetch': result_fetch,
            'result_campaign': result_campaign_values[0] if len(result_campaign_values) == 1 else "all",
            'result_source': result_source_values[0] if len(result_source_values) == 1 else "all",
            'result_campaigns': result_campaign_values,
            'result_sources': result_source_values,
            'result_sentiment': result_sentiment,
        },
        'stats': {
            'total_leads': total_leads,
            'pending_count': pending_count,
            'processing_count': processing_count,
            'completed_count': completed_count,
            'failed_count': failed_count,
            'total_results': total_results,
            'fetched_count': fetched_count,
            'unfetched_count': unfetched_count,
            'active_seats': active_seats,
        },
        'dispatcher': _dispatcher_status(),
    })

@csrf_exempt
def pubsub_add_lead_form(request):
    """
    Internal View: Handles the HTML Form submission from the Dashboard.
    """
    if request.method == "POST":
        phone = request.POST.get("phone_number")
        # Accept both legacy form field name and the model field.
        full_name = request.POST.get("full_name") or request.POST.get("first_name")
        email = request.POST.get("email")

        if phone:
            lead = IncomingLead.objects.create(
                phone_number=phone,
                full_name=full_name,
                email=email,
                campaign=request.POST.get("campaign") or "DASHBOARD_MANUAL",
                lead_source=request.POST.get("lead_source") or "Dashboard",
                status='pending'
            )
            _log_event(
                "ingested",
                f"Lead {lead.phone_number} added from dashboard form.",
                lead=lead,
                payload={"campaign": lead.campaign, "lead_source": lead.lead_source},
            )
    return redirect('/api/pubsub/dashboard/')


def pubsub_download_leads(request):
    """
    Download incoming leads as an Excel-compatible .xls file with optional filters.
    Supported filters: campaign (multi), source (multi), status
    """
    if request.method != "GET":
        return _error_response("Method Not Allowed. Use GET.", 405)

    campaign_filters = _normalize_filter_values(request, "campaign")
    source_filters = _normalize_filter_values(request, "source")
    status_filter = _normalize_filter_value(request.GET.get("status"))

    leads_query = IncomingLead.objects.all().order_by("-created_at")
    if campaign_filters:
        leads_query = leads_query.filter(campaign__in=campaign_filters)
    if source_filters:
        leads_query = leads_query.filter(lead_source__in=source_filters)
    if status_filter:
        leads_query = leads_query.filter(status=status_filter)

    def _excel_safe(value):
        text = "" if value is None else str(value)
        if text.startswith(("=", "+", "-", "@")):
            return "'" + text
        return text

    ts = timezone.now().strftime("%Y%m%d_%H%M%S")
    response = HttpResponse(content_type="application/vnd.ms-excel; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="incoming_leads_{ts}.xls"'

    writer = csv.writer(response, delimiter="\t")
    writer.writerow(
        [
            "ID",
            "Phone Number",
            "Full Name",
            "Email",
            "Campaign",
            "Lead Source",
            "Status",
        ]
    )
    for lead in leads_query.iterator():
        writer.writerow(
            [
                lead.id,
                _excel_safe(lead.phone_number),
                _excel_safe(lead.full_name),
                _excel_safe(lead.email),
                _excel_safe(lead.campaign),
                _excel_safe(lead.lead_source),
                _excel_safe(lead.status),
            ]
        )

    return response


def pubsub_download_results(request):
    """
    Download call results as CSV with optional filters.
    Supported filters: campaign (multi), source (multi), fetch, sentiment
    """
    if request.method != "GET":
        return _error_response("Method Not Allowed. Use GET.", 405)

    campaign_filters = _normalize_filter_values(request, "campaign")
    source_filters = _normalize_filter_values(request, "source")
    fetch_filter = _normalize_filter_value(request.GET.get("fetch"))
    sentiment_filter = _normalize_filter_value(request.GET.get("sentiment"))
    q_filter = (request.GET.get("q") or "").strip().lower()

    incoming_lead_conversations = set(
        IncomingLead.objects.filter(conversation_id__isnull=False).values_list("conversation_id", flat=True)
    )
    results_query = CallResult.objects.filter(
        conversation_id__in=incoming_lead_conversations
    ).order_by("-created_at")

    if fetch_filter == "fetched":
        results_query = results_query.filter(pulled_at__isnull=False)
    elif fetch_filter == "not-fetched":
        results_query = results_query.filter(pulled_at__isnull=True)
    if sentiment_filter:
        results_query = results_query.filter(sentiment=sentiment_filter)

    lead_link_rows = IncomingLead.objects.all().order_by("-created_at")
    lead_by_conversation = {}
    for lead in lead_link_rows:
        if lead.conversation_id and lead.conversation_id not in lead_by_conversation:
            lead_by_conversation[lead.conversation_id] = lead

    campaign_set = set(campaign_filters)
    source_set = set(source_filters)

    def _excel_safe(value):
        text = "" if value is None else str(value)
        if text.startswith(("=", "+", "-", "@")):
            return "'" + text
        return text

    ts = timezone.now().strftime("%Y%m%d_%H%M%S")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="call_results_{ts}.csv"'

    writer = csv.writer(response)
    writer.writerow(
        [
            "ID",
            "Conversation ID",
            "Phone Number",
            "Full Name",
            "Email",
            "Campaign",
            "Lead Source",
            "Call Time",
            "Duration Seconds",
            "Sentiment",
            "Summary",
            "Recording URL",
            "Pull Status",
            "Pulled At",
            "Transcript",
        ]
    )

    for row in results_query.iterator():
        if is_voicemail_transcript(getattr(row, "transcript", None)):
            pass

        linked_lead = lead_by_conversation.get(row.conversation_id)
        if not linked_lead:
            continue

        linked_campaign = (linked_lead.campaign or "").strip()
        linked_source = (linked_lead.lead_source or "").strip()

        if campaign_set and linked_campaign not in campaign_set:
            continue
        if source_set and linked_source not in source_set:
            continue

        if q_filter:
            haystack = " ".join(
                [
                    str(row.conversation_id or ""),
                    str(row.phone_number or ""),
                    str(row.summary or ""),
                    str(row.sentiment or ""),
                    str(linked_lead.full_name or ""),
                    str(linked_lead.email or ""),
                    linked_campaign,
                    linked_source,
                ]
            ).lower()
            if q_filter not in haystack:
                continue

        recording_url = _build_public_recording_url(getattr(row, "recording_url", None), conversation_id=row.conversation_id)
        pull_status = "Fetched" if row.pulled_at else "Not fetched"
        transcript_text = ""
        if row.transcript is not None:
            transcript_text = json.dumps(row.transcript, ensure_ascii=False)

        writer.writerow(
            [
                row.id,
                _excel_safe(row.conversation_id),
                _excel_safe(row.phone_number),
                _excel_safe(linked_lead.full_name),
                _excel_safe(linked_lead.email),
                _excel_safe(linked_campaign),
                _excel_safe(linked_source),
                _excel_safe(row.call_time),
                _excel_safe(row.duration_seconds),
                _excel_safe(row.sentiment),
                _excel_safe(row.summary),
                _excel_safe(recording_url),
                pull_status,
                _excel_safe(row.pulled_at),
                _excel_safe(transcript_text),
            ]
        )

    return response


def pubsub_api_console(request):
    return render(
        request,
        "pubsub_api_console.html",
        {"default_api_key": settings.API_KEY},
    )


def pubsub_dashboard_live(request):
    """
    Lightweight JSON endpoint for live dashboard refresh.
    """
    _sync_lead_status_from_callstatus()
    _schedule_finalize_for_stuck_processing_leads()

    total_leads = IncomingLead.objects.count()
    pending_count = IncomingLead.objects.filter(status="pending").count()
    processing_count = IncomingLead.objects.filter(status="processing").count()
    completed_count = IncomingLead.objects.filter(status="completed").count()
    failed_count = IncomingLead.objects.filter(status="failed").count()

    # OPTION 1: STRICT FILTER - Only show CallResults with matching IncomingLead
    incoming_lead_conversations = set(
        IncomingLead.objects.filter(conversation_id__isnull=False).values_list("conversation_id", flat=True)
    )
    
    results_query = CallResult.objects.filter(
        conversation_id__in=incoming_lead_conversations
    ).order_by("-created_at")
    
    total_results = results_query.count()
    fetched_count = results_query.filter(pulled_at__isnull=False).count()
    unfetched_count = total_results - fetched_count

    # NOTE: Return a superset of fields so the dashboard can render newly-ingested
    # rows without a full page reload. Additive fields are backward compatible.
    leads = list(
        IncomingLead.objects.order_by("-created_at")[:DASHBOARD_ROW_LIMIT].values(
            "id",
            "phone_number",
            "full_name",
            "email",
            "campaign",
            "lead_source",
            "status",
            "conversation_id",
            "processed_at",
            "error_message",
            "created_at",
        )
    )
    lead_ids = [row["id"] for row in leads if row.get("id")]
    conversation_ids = [row["conversation_id"] for row in leads if row.get("conversation_id")]
    last_event_by_lead = {}
    if lead_ids:
        # Fetch latest event per lead (best-effort, bounded).
        qs = PubSubEvent.objects.filter(lead_id__in=lead_ids).order_by("-created_at")[: (len(lead_ids) * 3)]
        for ev in qs:
            if ev.lead_id not in last_event_by_lead:
                last_event_by_lead[ev.lead_id] = ev

    ingestion_status_by_conversation = {}
    if conversation_ids:
        ingestion_rows = FrontendIngestionRecord.objects.filter(conversation_id__in=conversation_ids).only(
            "conversation_id",
            "payload",
        )
        for record in ingestion_rows:
            ingestion_status_by_conversation[record.conversation_id] = _extract_ingestion_call_status(record.payload)

    call_result_by_conversation = {}
    if conversation_ids:
        for row in CallResult.objects.filter(conversation_id__in=conversation_ids).values(
            "conversation_id",
            "sentiment",
            "duration_seconds",
        ):
            call_result_by_conversation[row["conversation_id"]] = row
    # Build a lightweight map to attach campaign/source/name/email to call results.
    # (CallResult only stores conversation + phone + analysis; the "lead" is in IncomingLead.)
    lead_by_conversation = {}
    lead_by_phone = {}
    for lead in IncomingLead.objects.order_by("-created_at")[: (DASHBOARD_ROW_LIMIT * 10)]:
        if lead.conversation_id and lead.conversation_id not in lead_by_conversation:
            lead_by_conversation[lead.conversation_id] = lead
        if lead.phone_number and lead.phone_number not in lead_by_phone:
            lead_by_phone[lead.phone_number] = lead

    results = []
    for row in results_query[:DASHBOARD_ROW_LIMIT * 4]:
        if is_voicemail_transcript(getattr(row, "transcript", None)):
            pass
        linked = lead_by_conversation.get(row.conversation_id) or lead_by_phone.get(row.phone_number)
        results.append(
            {
                "id": row.id,
                "conversation_id": row.conversation_id,
                "phone_number": row.phone_number,
                "call_time": row.call_time,
                "duration_seconds": row.duration_seconds,
                "sentiment": row.sentiment,
                "summary": row.summary,
                "recording_url": _build_public_recording_url(row.recording_url),
                "pulled_at": row.pulled_at,
                "linked_full_name": (linked.full_name if linked else "") or "",
                "linked_email": (linked.email if linked else "") or "",
                "linked_campaign": (linked.campaign if linked else "") or "",
                "linked_source": (linked.lead_source if linked else "") or "",
            }
        )
        if len(results) >= DASHBOARD_ROW_LIMIT:
            break

    def _dt(value):
        if not value:
            return None
        try:
            return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return None

    for row in leads:
        row["created_at"] = _dt(row.get("created_at"))
        row["processed_at"] = _dt(row.get("processed_at"))
        ev = last_event_by_lead.get(row.get("id"))
        if ev:
            row["last_event_type"] = ev.event_type
            row["last_event_message"] = ev.message
            row["last_event_at"] = _dt(ev.created_at)
        row["status_display"] = _build_lead_status_display(
            status=row.get("status"),
            call_status_code=ingestion_status_by_conversation.get(row.get("conversation_id")),
            call_result=call_result_by_conversation.get(row.get("conversation_id")),
            last_event_message=(ev.message if ev else None),
        )
    for row in results:
        row["call_time"] = _dt(row.get("call_time"))
        row["pulled_at"] = _dt(row.get("pulled_at"))

    payload = {
        "stats": {
            "total_leads": total_leads,
            "pending_count": pending_count,
            "processing_count": processing_count,
            "completed_count": completed_count,
            "failed_count": failed_count,
            "total_results": total_results,
            "fetched_count": fetched_count,
            "unfetched_count": unfetched_count,
            "active_seats": _active_call_seats(),
        },
        "dispatcher": _dispatcher_status(),
        "leads": leads,
        "results": results,
    }
    return JsonResponse(payload, status=200)

def _process_single_lead(lead, service_key=None, allow_infer=True, dispatcher_key=None):
    """
    Helper: Triggers the call for a single lead object.
    """
    try:
        resolved_service_key = _effective_service_key(service_key, lead=lead, allow_infer=allow_infer)
        service = SERVICE_REGISTRY.get(resolved_service_key, SERVICE_REGISTRY[DEFAULT_SERVICE_KEY])
        trigger_func = service["trigger"]
        verify_func = service.get("verify")
        service_campaign_name = service.get("campaign_name")

        customer = {
            "id": str(lead.id),
            "name": lead.full_name or "",
            "phone_number": lead.phone_number,
            "email": lead.email or "",
        }
        final_call_id = None
        last_error = "call_failed"
        max_attempts = 2

        if not is_valid_indian_mobile(lead.phone_number):
            _log_event(
                "call_failed",
                "Invalid Indian mobile number detected. Call blocked.",
                lead=lead,
                payload={"reason": "invalid_indian_mobile"}
            )
            lead.status = 'failed'
            lead.error_message = 'invalid_indian_mobile'
            lead.processed_at = timezone.now()
            lead.save()
            
            # Publish failed preflight to ingestion endpoint
            ingest_post_call_to_frontend(
                conversation_id=str(lead.conversation_id or lead.id),
                email_id=lead.email,
                mobile_number=lead.phone_number,
                duration_seconds=0.0,
                response_data="",
                recording_ref=None,
                summary_data="Call blocked by preflight validation (invalid format)",
                agent_sentiment_override="Invalid Number",
                company_name=lead.campaign,
                extra_fields={"call_status": "7"}
            )
            return

        for attempt in range(1, max_attempts + 1):
            _log_event(
                "call_triggered",
                f"Call trigger attempt {attempt}/{max_attempts}.",
                lead=lead,
                payload={"attempt": attempt, "max_attempts": max_attempts},
            )
            call_id = trigger_func(customer)
            
            # Kill Switch Trigger: if we hit Vapi's hard limit, stop the dispatcher.
            if call_id == "ERR_OVER_CONCURRENCY":
                _log_event(
                    "system",
                    "Vapi Concurrency Limit Hit. Opening dispatcher cooldown breaker.",
                    lead=lead,
                    payload={"service_key": resolved_service_key},
                )
                # Reset lead to pending so it can be retried later
                lead.status = "pending"
                lead.processed_at = None
                lead.conversation_id = None
                lead.error_message = "Over Concurrency Limit"
                lead.save(update_fields=["status", "processed_at", "conversation_id", "error_message"])

                if dispatcher_key:
                    _trip_dispatcher_breaker(
                        dispatcher_key,
                        reason="provider_over_concurrency",
                        payload={
                            "service_key": resolved_service_key,
                            "lead_id": lead.id,
                            "phone_number": lead.phone_number,
                            "provider_signal": "ERR_OVER_CONCURRENCY",
                        },
                    )
                return
            
            # Local/provider seat backpressure: do not mark failed or retry immediately.
            if call_id == "ERR_AT_CAPACITY":
                _log_event(
                    "system",
                    "Call deferred: dispatcher is currently at capacity.",
                    lead=lead,
                    payload={"service_key": resolved_service_key, "reason": "at_capacity"},
                )
                lead.status = "pending"
                lead.processed_at = None
                lead.error_message = "at_capacity"
                lead.save(update_fields=["status", "processed_at", "error_message"])
                return

            if not call_id:
                last_error = "call_create_failed"
                _log_event(
                    "call_failed",
                    "VAPI call creation failed.",
                    lead=lead,
                    payload={"attempt": attempt, "reason": last_error},
                )
                continue

            final_call_id = call_id
            _log_event(
                "call_triggered",
                "Call created on provider.",
                lead=lead,
                conversation_id=call_id,
                payload={"attempt": attempt, "conversation_id": call_id},
            )
            if verify_func:
                connected, detail = verify_func(call_id)
            else:
                connected, detail = True, "queued"
            if connected:
                lead.status = 'processing'
                lead.conversation_id = call_id
                lead.processed_at = timezone.now()
                lead.error_message = None
                if not lead.campaign and service_campaign_name:
                    lead.campaign = service_campaign_name
                lead.save()
                CallStatus.objects.update_or_create(
                    conversation_id=call_id,
                    defaults={
                        "status": "in_progress",
                        "email_id": lead.email or "",
                        "phone_number": lead.phone_number or "",
                        "company_name": lead.company or service_campaign_name or "IPV",
                    },
                )
                _log_event(
                    "call_connected",
                    "Call connected and lead marked processing (awaiting completion webhook).",
                    lead=lead,
                    conversation_id=call_id,
                )
                return

            last_error = detail or "call_connection_failed"
            _log_event(
                "call_failed",
                "Call created but connection verification failed.",
                lead=lead,
                conversation_id=call_id,
                payload={"reason": last_error, "attempt": attempt},
            )
            if attempt < max_attempts:
                logger.warning(
                    "[pubsub] Call connection failed for lead %s via %s (call_id=%s reason=%s). Retrying (%s/%s).",
                    lead.id,
                    resolved_service_key,
                    call_id,
                    last_error,
                    attempt + 1,
                    max_attempts,
                )

        lead.status = 'failed'
        lead.conversation_id = final_call_id
        lead.error_message = last_error
        lead.processed_at = timezone.now()
        lead.save()
        if final_call_id:
            CallStatus.objects.update_or_create(
                conversation_id=final_call_id,
                defaults={
                    "status": "completed",
                    "email_id": lead.email or "",
                    "phone_number": lead.phone_number or "",
                    "company_name": lead.company or service_campaign_name or "IPV",
                },
            )
        _log_event(
            "call_failed",
            "Lead marked failed after retries.",
            lead=lead,
            conversation_id=final_call_id,
            payload={"reason": last_error},
        )

        failed_conversation_id = final_call_id or f"failed-lead-{lead.id}-{int(timezone.now().timestamp())}"
        CallResult.objects.update_or_create(
            conversation_id=failed_conversation_id,
            defaults={
                "phone_number": lead.phone_number,
                "call_time": timezone.now(),
                "duration_seconds": 0,
                "summary": f"Call not answered or failed ({resolved_service_key}). Reason: {last_error}.",
                "transcript": None,
                "recording_url": None,
                "sentiment": "Not Picked",
            },
        )

        # Ingest failed call to frontend so dashboard reflects status 6 (failed)
        try:
            from app.services.ipv.ingestion_fields import build_ipv_ingestion_fields
            failed_extra_fields = build_ipv_ingestion_fields(
                ended_reason="failed",
                transcript=None,
                duration_seconds=0,
                force_error=True,
                intent_data=None,
            )
            ingest_post_call_to_frontend(
                conversation_id=failed_conversation_id,
                email_id=lead.email,
                mobile_number=lead.phone_number,
                duration_seconds=0.0,
                response_data="",
                recording_ref=None,
                summary_data=f"Call failed after retries. Reason: {last_error}.",
                agent_sentiment_override="Not Picked",
                company_name=lead.campaign,
                extra_fields=failed_extra_fields,
            )
        except Exception as ingest_exc:
            logger.warning("[pubsub] Failed to ingest trigger-failure for lead %s: %s", lead.id, ingest_exc)
            
    except Exception as e:
        lead.status = 'failed'
        lead.error_message = str(e)
        lead.processed_at = timezone.now()
        lead.save()
        if lead.conversation_id:
            CallStatus.objects.update_or_create(
                conversation_id=lead.conversation_id,
                defaults={
                    "status": "completed",
                    "email_id": lead.email or "",
                    "phone_number": lead.phone_number or "",
                    "company_name": lead.company or service_campaign_name or "IPV",
                },
            )
        _log_event(
            "call_failed",
            "Unhandled exception while processing lead.",
            lead=lead,
            payload={"reason": str(e)},
        )
        failed_conversation_id = f"failed-lead-{lead.id}-{int(timezone.now().timestamp())}"
        CallResult.objects.update_or_create(
            conversation_id=failed_conversation_id,
            defaults={
                "phone_number": lead.phone_number,
                "call_time": timezone.now(),
                "duration_seconds": 0,
                "summary": f"Call failed before completion ({resolved_service_key}). Reason: {str(e)}",
                "transcript": None,
                "recording_url": None,
                "sentiment": "Not Picked",
            },
        )


def _dispatch_into_free_seats(
    seat_limit,
    service_key=None,
    campaign_filter=None,
    source_filter=None,
    company_filter=None,
    allow_infer=True,
    dispatcher_key="pending_dispatcher",
):
    """
    Atomically reserve free seats and trigger calls one-by-one with pacing.
    Uses select_for_update to prevent multiple workers from over-filling seats.
    """
    seat_limit = max(1, int(seat_limit or MAX_PARALLEL_PROCESSING))
    _sync_lead_status_from_callstatus()
    from app.services.call_limiter import CALL_LIMITER

    breaker_state = _breaker_snapshot(dispatcher_key)
    if breaker_state.get("state") == "open":
        _log_dispatch_decision(
            dispatcher_key=dispatcher_key,
            decision="deny",
            reason="breaker_open",
            token_state=_token_bucket_snapshot(dispatcher_key),
            breaker_state=breaker_state,
            level="warning",
        )
        return 0

    remote_state = CALL_LIMITER.remote_concurrency_state(
        force_refresh=True,
        ttl_override=DISPATCH_REMOTE_FRESH_TTL_SECONDS,
    )
    if remote_state.get("available_slots") is None:
        _log_dispatch_decision(
            dispatcher_key=dispatcher_key,
            decision="deny",
            reason="remote_check_unavailable",
            remote_state=remote_state,
            token_state=_token_bucket_snapshot(dispatcher_key),
            breaker_state=breaker_state,
            level="warning",
        )
        return 0
    if int(remote_state.get("available_slots") or 0) <= 0:
        _log_dispatch_decision(
            dispatcher_key=dispatcher_key,
            decision="deny",
            reason="no_remote_slots",
            remote_state=remote_state,
            token_state=_token_bucket_snapshot(dispatcher_key),
            breaker_state=breaker_state,
            level="info",
        )
        return 0

    with transaction.atomic():
        # Atomically check currently processing seats to avoid over-filling.
        active_query = IncomingLead.objects.select_for_update().filter(status="processing")
        if company_filter:
            active_query = active_query.filter(company=company_filter)
        active_count = active_query.count()
        local_free_slots = max(0, seat_limit - active_count)
        remote_slots = int(remote_state.get("available_slots") or 0)
        free_slots = min(local_free_slots, remote_slots)
        if free_slots <= 0:
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="no_local_or_remote_capacity",
                local_processing_count=active_count,
                remote_state=remote_state,
                token_state=_token_bucket_snapshot(dispatcher_key),
                breaker_state=breaker_state,
                level="info",
            )
            return 0

        token_granted = _take_dispatch_tokens(dispatcher_key, free_slots)
        token_state = _token_bucket_snapshot(dispatcher_key)
        if token_granted <= 0:
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="token_bucket_empty",
                local_processing_count=active_count,
                remote_state=remote_state,
                token_state=token_state,
                breaker_state=breaker_state,
                level="info",
            )
            return 0
        free_slots = min(free_slots, token_granted)

        blocked_query = IncomingLead.objects.select_for_update().filter(status="processing")
        if company_filter:
            blocked_query = blocked_query.filter(company=company_filter)
        blocked_phones = set(
            blocked_query
            .exclude(phone_number__isnull=True)
            .exclude(phone_number="")
            .values_list("phone_number", flat=True)
        )
        blocked_phones.update(_recent_start_guard_phones(dispatcher_key))

        # Grab pending leads atomically and mark them processing immediately.
        pending_query = IncomingLead.objects.select_for_update(skip_locked=True).filter(status="pending")
        if company_filter:
            pending_query = pending_query.filter(company=company_filter)
        if campaign_filter:
            pending_query = pending_query.filter(campaign=campaign_filter)
        if source_filter:
            pending_query = pending_query.filter(lead_source=source_filter)
        if blocked_phones:
            pending_query = pending_query.exclude(phone_number__in=list(blocked_phones))

        candidates = list(pending_query.order_by("created_at")[: max(free_slots * 4, free_slots)])
        leads_to_process = []
        seen_phones = {str(p).strip() for p in blocked_phones if str(p).strip()}
        for lead in candidates:
            phone_value = str(lead.phone_number or "").strip()
            if phone_value and phone_value in seen_phones:
                continue
            leads_to_process.append(lead)
            if phone_value:
                seen_phones.add(phone_value)
            if len(leads_to_process) >= free_slots:
                break

        if not leads_to_process:
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="no_eligible_pending_after_duplicate_guard",
                local_processing_count=active_count,
                remote_state=remote_state,
                token_state=token_state,
                breaker_state=breaker_state,
                level="info",
            )
            return 0

        now = timezone.now()
        now_ts = int(now.timestamp())
        for lead in leads_to_process:
            phone_value = str(lead.phone_number or "").strip()
            reservation_id = f"pending-{phone_value}" if phone_value else f"pending-lead-{lead.id}-{now_ts}"
            lead.status = "processing"
            lead.processed_at = now
            lead.conversation_id = reservation_id
            lead.error_message = None
        IncomingLead.objects.bulk_update(leads_to_process, ["status", "processed_at", "conversation_id", "error_message"])

        lead_ids = [lead.id for lead in leads_to_process]
        lead_phone_by_id = {lead.id: str(lead.phone_number or "").strip() for lead in leads_to_process}
        for phone_value in lead_phone_by_id.values():
            if phone_value:
                _mark_recent_start(dispatcher_key, phone_value)

    # Release DB locks before starting time-consuming thread triggers.
    started = 0
    unstarted_ids = list(lead_ids)
    for lead_id in lead_ids:
        if started > 0:
            time.sleep(2)  # Preserve one-by-one trigger pacing.

        lead = IncomingLead.objects.get(id=lead_id)
        lead_remote_state = CALL_LIMITER.remote_concurrency_state(
            force_refresh=True,
            ttl_override=DISPATCH_REMOTE_FRESH_TTL_SECONDS,
        )
        lead_breaker_state = _breaker_snapshot(dispatcher_key)
        lead_token_state = _token_bucket_snapshot(dispatcher_key)
        if lead_breaker_state.get("state") == "open":
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="breaker_open_mid_batch",
                lead_id=lead.id,
                phone_number=lead_phone_by_id.get(lead_id) or lead.phone_number,
                remote_state=lead_remote_state,
                token_state=lead_token_state,
                breaker_state=lead_breaker_state,
                level="warning",
            )
            break
        if lead_remote_state.get("available_slots") is None:
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="remote_check_unavailable_mid_batch",
                lead_id=lead.id,
                phone_number=lead_phone_by_id.get(lead_id) or lead.phone_number,
                remote_state=lead_remote_state,
                token_state=lead_token_state,
                breaker_state=lead_breaker_state,
                level="warning",
            )
            break
        if int(lead_remote_state.get("available_slots") or 0) <= 0:
            _trip_dispatcher_breaker(
                dispatcher_key,
                reason="remote_slots_exhausted_mid_batch",
                payload={
                    "lead_id": lead.id,
                    "phone_number": lead_phone_by_id.get(lead_id) or lead.phone_number,
                    "remote_active_count": lead_remote_state.get("active_count"),
                },
            )
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="no_remote_slots_mid_batch",
                lead_id=lead.id,
                phone_number=lead_phone_by_id.get(lead_id) or lead.phone_number,
                remote_state=lead_remote_state,
                token_state=lead_token_state,
                breaker_state=_breaker_snapshot(dispatcher_key),
                level="warning",
            )
            break

        _log_dispatch_decision(
            dispatcher_key=dispatcher_key,
            decision="allow",
            reason="dispatch_start",
            lead_id=lead.id,
            phone_number=lead_phone_by_id.get(lead_id) or lead.phone_number,
            local_processing_count=_active_call_seats(),
            remote_state=lead_remote_state,
            token_state=lead_token_state,
            breaker_state=lead_breaker_state,
            level="info",
        )
        _log_event("processing", "Lead moved to processing by atomic seat dispatcher.", lead=lead)
        t = threading.Thread(
            target=_process_single_lead,
            args=(lead, service_key, allow_infer, dispatcher_key),
            daemon=True,
        )
        t.start()
        started += 1
        if lead_id in unstarted_ids:
            unstarted_ids.remove(lead_id)

    if unstarted_ids:
        IncomingLead.objects.filter(id__in=unstarted_ids, status="processing").update(
            status="pending",
            processed_at=None,
            conversation_id="",
            error_message=None,
        )
        for lead_id in unstarted_ids:
            _log_dispatch_decision(
                dispatcher_key=dispatcher_key,
                decision="deny",
                reason="dispatch_cancelled_before_trigger",
                lead_id=lead_id,
                phone_number=lead_phone_by_id.get(lead_id),
                remote_state=remote_state,
                token_state=_token_bucket_snapshot(dispatcher_key),
                breaker_state=_breaker_snapshot(dispatcher_key),
                level="warning",
            )

    return started


def _run_pending_dispatcher(
    dispatcher_key,
    seat_limit,
    service_key,
    campaign_filter=None,
    source_filter=None,
    company_filter=None,
    *,
    allow_infer=True,
    stop_event=None,
):
    try:
        idle_cycles = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            breaker_state = _breaker_snapshot(dispatcher_key)
            if breaker_state.get("state") == "open":
                _log_dispatch_decision(
                    dispatcher_key=dispatcher_key,
                    decision="deny",
                    reason="breaker_open_wait",
                    token_state=_token_bucket_snapshot(dispatcher_key),
                    breaker_state=breaker_state,
                    level="warning",
                )
                wait_seconds = min(5.0, max(1.0, float(breaker_state.get("remaining_seconds") or 1.0)))
                threading.Event().wait(wait_seconds)
                continue
            if breaker_state.get("state") == "half-open":
                half_open_remote = CALL_LIMITER.remote_concurrency_state(
                    force_refresh=True,
                    ttl_override=DISPATCH_REMOTE_FRESH_TTL_SECONDS,
                )
                if (
                    half_open_remote.get("available_slots") is not None
                    and int(half_open_remote.get("available_slots") or 0) > 0
                ):
                    _set_breaker_closed(dispatcher_key)
                    _log_dispatch_decision(
                        dispatcher_key=dispatcher_key,
                        decision="allow",
                        reason="breaker_half_open_recovered",
                        remote_state=half_open_remote,
                        token_state=_token_bucket_snapshot(dispatcher_key),
                        breaker_state=_breaker_snapshot(dispatcher_key),
                        level="info",
                    )
                else:
                    _trip_dispatcher_breaker(
                        dispatcher_key,
                        reason="breaker_half_open_failed",
                        payload={
                            "remote_active_count": half_open_remote.get("active_count"),
                            "remote_error": half_open_remote.get("error"),
                        },
                    )
                    _log_dispatch_decision(
                        dispatcher_key=dispatcher_key,
                        decision="deny",
                        reason="breaker_half_open_failed",
                        remote_state=half_open_remote,
                        token_state=_token_bucket_snapshot(dispatcher_key),
                        breaker_state=_breaker_snapshot(dispatcher_key),
                        level="warning",
                    )
                    threading.Event().wait(5)
                    continue
            # Keep seat utilization accurate even if the dashboard isn't open.
            # This sync is gated so "completed" only happens after post-call processing/ingestion.
            _sync_lead_status_from_callstatus()
            # Opportunistically schedule finalize tasks for any stuck in-flight calls.
            # This keeps seat-based calling healthy even if provider webhooks are delayed/missed.
            _schedule_finalize_for_stuck_processing_leads()
            started = _dispatch_into_free_seats(
                seat_limit,
                service_key=service_key,
                campaign_filter=campaign_filter,
                source_filter=source_filter,
                company_filter=company_filter,
                allow_infer=allow_infer,
                dispatcher_key=dispatcher_key,
            )
            pending_query = IncomingLead.objects.filter(status="pending")
            if company_filter:
                pending_query = pending_query.filter(company=company_filter)
            if campaign_filter:
                pending_query = pending_query.filter(campaign=campaign_filter)
            if source_filter:
                pending_query = pending_query.filter(lead_source=source_filter)
            pending_count = pending_query.count()
            active_seats = _active_call_seats()

            # Do not exit immediately when the queue is empty.
            # Operator controls (Start/Stop) should decide lifecycle; we only time out after prolonged idling.

            if started == 0:
                idle_cycles += 1
                if idle_cycles > 240:  # 20 minutes without progress.
                    break
            else:
                idle_cycles = 0

            # Seat-free polling: when a call completes, next pending lead gets dispatched.
            threading.Event().wait(5)
    finally:
        with DISPATCHER_LOCK:
            DISPATCHER_REGISTRY.pop(dispatcher_key, None)
            DISPATCHER_STOP_FLAGS.pop(dispatcher_key, None)
            DISPATCHER_CONFIG.pop(dispatcher_key, None)
        _clear_dispatcher_runtime(dispatcher_key)


def _kickoff_auto_processing(service_key=None, seat_limit=None, campaign_filter=None, source_filter=None, company_filter=None, dispatcher_key="pending_dispatcher"):
    allow_infer = service_key is None or str(service_key).strip() == ""
    resolved_service = _resolve_service_key(service_key)
    effective_limit = max(1, int(seat_limit or MAX_PARALLEL_PROCESSING))
    normalized_campaign = _normalize_filter_value(campaign_filter)
    normalized_source = _normalize_filter_value(source_filter)
    with DISPATCHER_LOCK:
        existing = DISPATCHER_REGISTRY.get(dispatcher_key)
        if existing and existing.is_alive():
            return False

        stop_event = threading.Event()
        DISPATCHER_STOP_FLAGS[dispatcher_key] = stop_event
        DISPATCHER_CONFIG[dispatcher_key] = {
            "service_key": resolved_service,
            "seat_limit": effective_limit,
            "campaign_filter": normalized_campaign or None,
            "source_filter": normalized_source or None,
            "company_filter": str(company_filter or "").strip() or None,
            "allow_infer": allow_infer,
            "started_at": timezone.now().isoformat(),
            "token_bucket": {
                "safe_burst_limit": min(effective_limit, DISPATCH_TOKEN_SAFE_BURST),
                "avg_call_seconds": DISPATCH_TOKEN_AVG_CALL_SECONDS,
                "duplicate_guard_seconds": DISPATCH_DUPLICATE_GUARD_SECONDS,
            },
            "breaker": {
                "cooldown_seconds": DISPATCH_BREAKER_COOLDOWN_SECONDS,
            },
        }
        _init_dispatcher_runtime(dispatcher_key, effective_limit)
        t = threading.Thread(
            target=_run_pending_dispatcher,
            args=(dispatcher_key, effective_limit, resolved_service, normalized_campaign, normalized_source, company_filter),
            kwargs={"allow_infer": allow_infer, "stop_event": stop_event},
            daemon=True,
        )
        DISPATCHER_REGISTRY[dispatcher_key] = t
        t.start()
    return True


def _extract_ids_from_post(request, list_key):
    raw_values = list(request.POST.getlist(list_key))
    csv_value = request.POST.get(f"{list_key}_csv")
    if csv_value:
        raw_values.extend(csv_value.split(","))

    cleaned = []
    for raw in raw_values:
        raw = str(raw).strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            cleaned.append(value)
    return list(dict.fromkeys(cleaned))


def _dashboard_redirect(service_key=None):
    resolved = _resolve_service_key(service_key)
    if resolved:
        return redirect(f"/api/pubsub/dashboard/?service_key={resolved}")
    return redirect("/api/pubsub/dashboard/")

@csrf_exempt
def pubsub_process_lead(request, lead_id):
    """
    Internal View: Process a single lead from the dashboard.
    """
    lead = get_object_or_404(IncomingLead, id=lead_id)
    if lead.status not in ['pending', 'failed']:
        return _dashboard_redirect()

    service_key = request.POST.get("service_key") or request.GET.get("service_key")
    service_key = _effective_service_key(service_key, lead=lead, allow_infer=False)
	
    # Manual triggers should always attempt a call directly from the dashboard.
    # Keep a temporary reservation id only for traceability until provider call id arrives.
    reservation_id = f"manual-{lead.phone_number}"

    lead.status = 'processing'
    lead.processed_at = timezone.now()
    lead.conversation_id = reservation_id
    lead.save(update_fields=['status', 'processed_at', 'conversation_id'])
    
    _log_event("processing", "Manual process triggered from dashboard.", lead=lead)
    _process_single_lead(lead, service_key=service_key, allow_infer=False)
    return _dashboard_redirect(service_key)

@csrf_exempt
def pubsub_process_batch(request):
    """
    Internal View: Processes top 5 pending leads concurrently.
    """
    if request.method == "POST":
        service_key = _resolve_service_key(request.POST.get("service_key"))
        try:
            batch_size = int(request.POST.get("batch_size") or 5)
        except (TypeError, ValueError):
            batch_size = 5
        batch_size = max(1, min(batch_size, 100))
        campaign_filter = _normalize_filter_value(request.POST.get("campaign_filter"))
        source_filter = _normalize_filter_value(request.POST.get("source_filter"))

        leads_to_process = IncomingLead.objects.filter(status='pending')
        if campaign_filter:
            leads_to_process = leads_to_process.filter(campaign=campaign_filter)
        if source_filter:
            leads_to_process = leads_to_process.filter(lead_source=source_filter)
        leads_to_process = leads_to_process.order_by('created_at')[:batch_size]
        if not leads_to_process:
            return _dashboard_redirect(service_key)
        _kickoff_auto_processing(
            service_key=service_key,
            seat_limit=batch_size,
            campaign_filter=campaign_filter,
            source_filter=source_filter,
        )
        
    return _dashboard_redirect(service_key if request.method == "POST" else None)


@csrf_exempt
def pubsub_stop_auto_caller(request):
    """
    Internal View: Stops the pending-lead dispatcher (no new calls will be started).
    In-flight calls continue until completion.
    """
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)

    stopped = _stop_dispatcher("pending_dispatcher")
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"status": "ok", "stopped": stopped}, status=200)

    service_key = request.POST.get("service_key") or request.GET.get("service_key")
    return _dashboard_redirect(service_key)


# ==============================================================================
# 2. EXTERNAL API ENDPOINTS (For "Them")
# ==============================================================================

from django.conf import settings

@csrf_exempt
def api_push_lead(request):
    """
    [PUSH API]
    External systems send JSON here to add leads to the queue.
    Supports both Single Object and List (Bulk).
    URL: POST /api/v1/lead/push
    """
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)

    # Simple API Key Auth
    if request.headers.get("X-API-KEY") != settings.API_KEY:
        return _error_response("Unauthorized", 401)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return _error_response("Invalid JSON body", 400)

    # Normalize to list
    if isinstance(data, dict):
        items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return _error_response("Payload must be a JSON object or list", 400)

    created_ids = []
    
    for item in items:
        # Support both new specific keys and original keys
        raw_phone = item.get("Primary Contact") or item.get("phone_number")
        country_code = str(
            item.get("Primary Country Code") or item.get("phone_country_code") or ""
        ).strip()
        
        if not raw_phone:
            continue
            
        # Prepend country code if provided and not already in the phone number
        phone_number = str(raw_phone).strip()
        if country_code and not phone_number.startswith("+") and not phone_number.startswith(country_code):
            # Ensure country code starts with + if it's purely digits
            if country_code.isdigit():
                country_code = "+" + country_code
            phone_number = f"{country_code}{phone_number}"

        lead = IncomingLead.objects.create(
            phone_number=phone_number,
            full_name=item.get("Member Name") or item.get("full_name"),
            email=item.get("Actual Email") or item.get("email"),
            campaign=item.get("Campaign") or item.get("campaign"),
            lead_source=item.get("Lead Source") or item.get("lead_source"),
            status='pending'
        )
        created_ids.append(lead.id)
        _log_event(
            "ingested",
            "Lead pushed through external API.",
            lead=lead,
            payload={
                "campaign": lead.campaign,
                "lead_source": lead.lead_source,
                "phone_number": lead.phone_number,
            },
        )

    if not created_ids:
        return _error_response("No valid leads found in payload", 400)

    return JsonResponse({
        "status": "success",
        "message": f"{len(created_ids)} leads added to queue",
        "lead_ids": created_ids,
    }, status=201)


@csrf_exempt
def api_pull_results(request):
    """
    [PULL API]
    External systems fetch completed call results here.
    ONLY returns results that have NOT been pulled yet (pulled_at IS NULL).
    Marks them as pulled immediately after fetching.
    
    URL: GET /api/v1/lead/pull
    """
    if request.method != "GET":
        return _error_response("Method Not Allowed. Use GET.", 405)

    # Simple API Key Auth
    if request.headers.get("X-API-KEY") != settings.API_KEY:
        return _error_response("Unauthorized", 401)

    try:
        limit = int(request.GET.get("limit", 50))
    except (TypeError, ValueError):
        return _error_response("limit must be a positive integer", 400)
    limit = max(1, min(limit, 1000))
    
    # 1. Fetch only un-pulled results
    query = CallResult.objects.filter(pulled_at__isnull=True).order_by("created_at")
    
    # Slice the query to respect limit
    records_to_return = query[:limit]
    
    # 2. Serialize Data
    results = []
    ids_to_mark = []
    ids_to_mark_voicemail = []
    
    for row in records_to_return:
        # Do not expose voicemail-only calls via pull API; still mark them pulled so they don't repeat forever.
        if is_voicemail_transcript(getattr(row, "transcript", None)):
            ids_to_mark_voicemail.append(row.id)
            continue
        linked_lead = IncomingLead.objects.filter(
            conversation_id=row.conversation_id
        ).order_by("-created_at").first()
        if not linked_lead:
            linked_lead = IncomingLead.objects.filter(
                phone_number=row.phone_number
            ).order_by("-created_at").first()

        # Only return results that have both campaign AND lead_source (IPV campaign data only)
        campaign_val = (linked_lead.campaign if linked_lead else None) or ""
        source_val = (linked_lead.lead_source if linked_lead else None) or ""
        if not campaign_val or not source_val:
            # Mark as pulled but don't return (prevents non-IPV data from being exposed)
            ids_to_mark_voicemail.append(row.id)
            continue

        summary_value = row.summary or ""
        if summary_value == "{}":
            summary_value = ""

        # Exclude failed/error calls from Pull API
        sentiment_val = (row.sentiment or "").strip().lower()
        summary_val_lower = summary_value.strip().lower()
        if (
            sentiment_val == "not picked"
            or "failed" in summary_val_lower
            or "not answered" in summary_val_lower
            or row.duration_seconds == 0
        ):
            ids_to_mark_voicemail.append(row.id)
            continue

        results.append({
            "full_name": (linked_lead.full_name if linked_lead else None) or "",
            "email": (linked_lead.email if linked_lead else None) or "",
            "phone_number": row.phone_number,
            "campaign": campaign_val,
            "lead_source": source_val,
            "call_time": row.call_time.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_seconds": row.duration_seconds,
            "summary": summary_value,
            "sentiment": row.sentiment,
            "recording_url": _build_public_recording_url(row.recording_url, conversation_id=row.conversation_id),
            "transcript": row.transcript
        })
        ids_to_mark.append(row.id)
    
    # 3. Mark as pulled (Idempotency)
    ids_to_update = ids_to_mark + ids_to_mark_voicemail
    if ids_to_update:
        CallResult.objects.filter(id__in=ids_to_update).update(pulled_at=timezone.now())
        for row in records_to_return:
            linked_lead = IncomingLead.objects.filter(
                conversation_id=row.conversation_id
            ).order_by("-created_at").first()
            _log_event(
                "result_pulled",
                "Result consumed from pull API.",
                lead=linked_lead,
                conversation_id=row.conversation_id,
                payload={"phone_number": row.phone_number},
            )

    return JsonResponse({
        "count": len(results),
        "timestamp": timezone.now().isoformat(),
        "results": results
    })


@csrf_exempt
def pubsub_delete_lead(request, lead_id):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)
    lead = get_object_or_404(IncomingLead, id=lead_id)
    _log_event(
        "deleted",
        "Lead deleted from dashboard.",
        lead=lead,
        payload={"phone_number": lead.phone_number, "status": lead.status},
    )
    lead.delete()
    return redirect('/api/pubsub/dashboard/')


@csrf_exempt
def pubsub_process_selected_leads(request):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)

    service_key = _resolve_service_key(request.POST.get("service_key"))
    lead_ids = _extract_ids_from_post(request, "lead_ids")
    if not lead_ids:
        return _dashboard_redirect(service_key)

    leads_to_process = list(
        IncomingLead.objects.filter(id__in=lead_ids, status__in=["pending", "failed"]).order_by("created_at")
    )
    for lead in leads_to_process:
        reservation_id = f"pending-{str(lead.phone_number or '').strip()}" if str(lead.phone_number or "").strip() else f"pending-lead-{lead.id}-{int(timezone.now().timestamp())}"
        lead.status = "processing"
        lead.processed_at = timezone.now()
        lead.conversation_id = reservation_id
        lead.save(update_fields=["status", "processed_at", "conversation_id"])
        t = threading.Thread(target=_process_single_lead, args=(lead, service_key, False), daemon=True)
        t.start()
    return _dashboard_redirect(service_key)


@csrf_exempt
def pubsub_delete_selected_leads(request):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)

    lead_ids = _extract_ids_from_post(request, "lead_ids")
    if lead_ids:
        IncomingLead.objects.filter(id__in=lead_ids).delete()
    return redirect('/api/pubsub/dashboard/')


@csrf_exempt
def pubsub_delete_result(request, result_id):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)
    result = get_object_or_404(CallResult, id=result_id)
    linked_lead = IncomingLead.objects.filter(
        conversation_id=result.conversation_id
    ).order_by("-created_at").first()
    _log_event(
        "deleted",
        "Call result deleted from dashboard.",
        lead=linked_lead,
        conversation_id=result.conversation_id,
        payload={"phone_number": result.phone_number},
    )
    result.delete()
    return redirect('/api/pubsub/dashboard/')


@csrf_exempt
def pubsub_delete_selected_results(request):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)

    result_ids = _extract_ids_from_post(request, "result_ids")
    if result_ids:
        CallResult.objects.filter(id__in=result_ids).delete()
    return redirect('/api/pubsub/dashboard/')


@csrf_exempt
def pubsub_delete_failed_leads(request):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)
    failed_leads = list(IncomingLead.objects.filter(status="failed"))
    count = len(failed_leads)
    for lead in failed_leads:
        _log_event(
            "deleted",
            "Failed lead deleted by bulk action.",
            lead=lead,
            payload={"phone_number": lead.phone_number},
        )
    IncomingLead.objects.filter(status="failed").delete()
    _log_event("system", f"Bulk delete executed for failed leads. deleted={count}")
    return redirect('/api/pubsub/dashboard/')


@csrf_exempt
def pubsub_delete_fetched_results(request):
    if request.method != "POST":
        return _error_response("Method Not Allowed. Use POST.", 405)
    fetched_results = list(CallResult.objects.filter(pulled_at__isnull=False))
    count = len(fetched_results)
    for row in fetched_results:
        linked_lead = IncomingLead.objects.filter(
            conversation_id=row.conversation_id
        ).order_by("-created_at").first()
        _log_event(
            "deleted",
            "Fetched result deleted by bulk action.",
            lead=linked_lead,
            conversation_id=row.conversation_id,
            payload={"phone_number": row.phone_number},
        )
    CallResult.objects.filter(pulled_at__isnull=False).delete()
    _log_event("system", f"Bulk delete executed for fetched results. deleted={count}")
    return redirect('/api/pubsub/dashboard/')
