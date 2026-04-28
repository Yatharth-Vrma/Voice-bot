import csv
import json
import logging
import os
from typing import Any, Dict
from urllib.parse import quote

import boto3
import requests
from django.conf import settings
from django.utils import timezone

from app.models import CallStatus, FrontendIngestionRecord
from app.services.frontend_ingestion_accounts import resolve_account_list
from app.services.product_sentiment_scoring import build_product_sentiment

logger = logging.getLogger(__name__)
_S3_CLIENT = None


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _word_count(text: Any) -> int:
    if not text:
        return 0
    return len([w for w in str(text).split() if w.strip()])


def _get_s3_client():
    """
    Lazily create a boto3 S3 client for generating presigned URLs.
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


def _build_recording_url(recording_ref: str | None, conversation_id: str | None = None) -> str | None:
    """
    Build recording URL for frontend ingestion.
    Returns existing URLs as-is, or constructs an S3 URL for object keys.
    By default this returns a stable public URL; presigned URLs are opt-in.
    
    Args:
        recording_ref: S3 key or existing URL
        conversation_id: Call ID for tracking (optional)
        
    Returns:
        Recording URL, or fallback value when bucket configuration is missing
    """
    if not recording_ref:
        return None

    # If already a direct URL from provider/storage, keep it.
    if isinstance(recording_ref, str) and recording_ref.startswith("http"):
        return recording_ref

    bucket = getattr(settings, "AUDIO_CALL_BUCKET", None) or getattr(settings, "BUCKET", None)
    region = getattr(settings, "REGION_NAME", None)
    if not bucket:
        return str(recording_ref)

    key = str(recording_ref).lstrip("/")
    safe_key = quote(key, safe="/")
    if region:
        public_url = f"https://{bucket}.s3.{region}.amazonaws.com/{safe_key}"
    else:
        public_url = f"https://{bucket}.s3.amazonaws.com/{safe_key}"

    use_presigned = bool(getattr(settings, "FRONTEND_USE_PRESIGNED_RECORDING_URL", False))
    if not use_presigned:
        logger.info(f"[frontend_ingest] using public recording URL for {conversation_id}")
        return public_url

    s3_client = _get_s3_client()
    if s3_client:
        try:
            expires_in = int(getattr(settings, "S3_PRESIGN_EXPIRES", 3600) or 3600)
            if expires_in < 60:
                expires_in = 60
            if expires_in > 604800:
                expires_in = 604800
            presigned_url = s3_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key},
                ExpiresIn=expires_in,
            )
            logger.info(f"[frontend_ingest] using presigned recording URL for {conversation_id}")
            return presigned_url
        except Exception as exc:
            logger.warning(
                f"[frontend_ingest] failed to generate presigned URL for {conversation_id}: {exc}"
            )
    logger.info(f"[frontend_ingest] falling back to public recording URL for {conversation_id}")
    return public_url


def _coerce_transcript(payload: Any, conversation_id: str = None) -> Dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list):
        # Some code paths pass the simplified CallResult.transcript format.
        return {"transcript": payload}
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            # If it's a raw string from fallback transcription, wrap it
            return {"transcript": [{"role": "assistant", "content": str(payload)}]}
    return {}


def _compute_call_metrics(transcript_payload: Dict[str, Any], duration_seconds: Any) -> Dict[str, Any]:
    """
    Derive talk-time and word-count metrics from the transformed transcript.
    """
    segments = []
    if isinstance(transcript_payload, dict):
        segments = transcript_payload.get("results", {}).get("audio_segments") or []
    if not isinstance(segments, list):
        segments = []

    agent_wc = client_wc = 0
    agent_talk = client_talk = 0.0
    max_end_time = 0.0

    for seg in segments:
        if not isinstance(seg, dict):
            continue
        start = _safe_float(seg.get("start_time"))
        end = _safe_float(seg.get("end_time"), start)
        if end < start:
            end = start
        duration = max(end - start, 0.0)

        speaker = (seg.get("speaker_label") or "").lower()
        text = seg.get("transcript") or ""
        words = _word_count(text)

        if speaker in ("agent", "assistant"):
            agent_talk += duration
            agent_wc += words
        else:
            client_talk += duration
            client_wc += words

        max_end_time = max(max_end_time, end)

    total_duration = _safe_float(duration_seconds) or max_end_time
    total_talk = agent_talk + client_talk

    # Fallback: if we don't have audio segments but we do have a simplified transcript list,
    # still populate duration + word counts so the frontend ingestion isn't all zeros.
    if total_talk <= 0 and isinstance(transcript_payload, dict):
        simple_turns = transcript_payload.get("transcript")
        if isinstance(simple_turns, list) and simple_turns:
            for turn in simple_turns:
                if not isinstance(turn, dict):
                    continue
                speaker = (turn.get("speaker") or turn.get("role") or "").lower()
                text = turn.get("text") or turn.get("message") or ""
                words = _word_count(text)
                if speaker in ("bot", "agent", "assistant"):
                    agent_wc += words
                else:
                    client_wc += words
            # We don't know per-speaker talk time without timestamps, but total talk time should
            # be the call duration for reporting purposes.
            if total_duration > 0:
                total_talk = float(total_duration)

    non_talk = total_duration - total_talk
    if non_talk < 0:
        non_talk = 0

    def _calc_wpm(words: int, talk_time: float) -> int:
        if talk_time <= 0:
            return 0
        return int(round(words / (talk_time / 60.0)))

    metrics = {
        "agent_word_count": int(round(agent_wc)),
        "client_word_count": int(round(client_wc)),
        "agent_talk_time": int(round(agent_talk)),
        "client_talk_time": int(round(client_talk)),
        "agent_wpm": _calc_wpm(agent_wc, agent_talk),
        "client_wpm": _calc_wpm(client_wc, client_talk),
        "total_talk_time": int(round(total_talk)),
        "total_duration": int(round(total_duration)),
        "non_talk_time": int(round(non_talk)),
        "agent_sentiment": "Neutral",
        "score": 0,
        "product_sentiment": "",
        "product_sentiment_edited": "",
    }
    try:
        product_sentiment, total_score = build_product_sentiment(transcript_payload, duration_seconds)
        metrics["score"] = total_score
        metrics["product_sentiment"] = product_sentiment
        metrics["product_sentiment_edited"] = product_sentiment
    except Exception as exc:
        logger.exception("[frontend_ingest] product sentiment scoring failed: %s", exc)
    return metrics


def _normalize_phone(number: str | None) -> str:
    """Return digits-only phone number without country code for comparisons."""
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def _fetch_campaign_contact(phone_number: str | None) -> Dict[str, Any] | None:
    """
    Return the cleaned CSV row for the IPV campaign contact matching the phone number.
    Keys are BOM-stripped for easier downstream access.
    """
    csv_paths = [
        os.path.join(settings.BASE_DIR, "sheet", "ipv.csv"),
        os.path.join(settings.BASE_DIR, "sheet", "ipv_meta.csv"),
        os.path.join(settings.BASE_DIR, "sheet", "ipv_reminder.csv"),
        os.path.join(settings.BASE_DIR, "sheet", "ipv_consultation.csv"),
        os.path.join(settings.BASE_DIR, "sheet", "ipv_ahmedabad.csv"),
    ]

    target = _normalize_phone(phone_number)
    if not target:
        return None

    for csv_path in csv_paths:
        if not os.path.exists(csv_path):
            continue
        try:
            with open(csv_path, newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    row_phone = row.get("phone_number") or row.get("\ufeffphone_number") or ""
                    if _normalize_phone(row_phone) == target:
                        cleaned = {
                            (k.replace("\ufeff", "") if isinstance(k, str) else k): v for k, v in row.items()
                        }
                        cleaned["__source_csv__"] = os.path.basename(csv_path)
                        return cleaned
        except Exception as exc:
            logger.warning(f"Failed to read campaign CSV for contact from {csv_path}: {exc}")

    return None


def _fetch_campaign_interest(phone_number: str | None, contact_row: Dict[str, Any] | None = None) -> str | None:
    """
    Look up the 'interested'/'joining' value in the IPV campaign CSVs for a given phone number.
    """
    contact_row = contact_row or _fetch_campaign_contact(phone_number)
    if not contact_row:
        return None

    interest_value = (
        contact_row.get("interested")
        or contact_row.get("\ufeffinterested")
        or contact_row.get("joining")
        or contact_row.get("\ufeffjoining")
        or contact_row.get("coming")
        or contact_row.get("\ufeffcoming")
        or ""
    )
    if isinstance(interest_value, str):
        interest_value = interest_value.strip()
    return interest_value or None


def _map_interest_to_sentiment(interest: str | None) -> str | None:
    """
    Map CSV interest labels to frontend sentiment labels.
    """
    if not interest:
        return None
    interest_lower = interest.strip().lower()
    if interest_lower == "yes":
        return "Interested"
    if interest_lower in ("maybe", "in progress"):
        return "Interested"
    if interest_lower in ("no", "other"):
        return "Not Interested"
    return None


def _resolve_use_case_for_call(conversation_id: str | None, fallback: str = "general") -> str:
    """
    Resolve use_case persisted at trigger time for this call_id.
    """
    if not conversation_id:
        return fallback
    try:
        call_status = (
            CallStatus.objects.filter(conversation_id=conversation_id)
            .order_by("-id")
            .only("use_case")
            .first()
        )
    except Exception as exc:
        logger.warning("[frontend_ingest] failed to lookup use_case for %s: %s", conversation_id, exc)
        return fallback

    use_case_value = (getattr(call_status, "use_case", "") or "").strip() if call_status else ""
    return use_case_value or fallback


def ingest_post_call_to_frontend(
    *,
    conversation_id: str,
    email_id: str | None,
    recording_ref: str | None,
    duration_seconds: Any,
    response_data: Any,
    summary_data: Any,
    agent_name: str | None = None,
    agent_language: str | None = None,
    mobile_number: str | None = None,
    company_name: str | None = None,
    client_name: str | None = None,
    campaign_label_override: str | None = None,
    account_list_override: str | int | None = None,
    email_id_override: str | None = None,
    agent_sentiment_override: str | None = None,
    extra_fields: Dict[str, Any] | None = None,
) -> bool:
    """
    Pushes post-call data directly to the frontend ingestion API and records the attempt.
    """
    ingestion_url = getattr(settings, "FRONTEND_INGESTION_URL", None)
    payload_email_id = email_id_override if email_id_override is not None else "manager@darwix.ai"
    source_id = str(getattr(settings, "FRONTEND_SOURCE_ID", "1"))

    transcript_payload = _coerce_transcript(response_data, conversation_id=conversation_id)
    summary_text = summary_data if isinstance(summary_data, str) else json.dumps(summary_data or {})
    recording_url = _build_recording_url(recording_ref, conversation_id=conversation_id)

    metrics = _compute_call_metrics(transcript_payload, duration_seconds)
    campaign_contact = _fetch_campaign_contact(mobile_number)
    source_csv = campaign_contact.get("__source_csv__") if isinstance(campaign_contact, dict) else ""
    if source_csv == "ipv_meta.csv":
        campaign_label = "Meta"
    elif source_csv == "ipv_reminder.csv":
        campaign_label = "Reminder"
    elif source_csv == "ipv_consultation.csv":
        campaign_label = "Consultation"
    elif source_csv == "ipv_ahmedabad.csv":
        campaign_label = "Ahemdabad Campaign"
    else:
        campaign_label = "CRM"
    if campaign_label_override is not None:
        campaign_label = campaign_label_override
    interest_value = _fetch_campaign_interest(mobile_number, campaign_contact) if campaign_contact else None
    
    # Fallback to IncomingLead database if CSV lookup failed for name/campaign
    if (not client_name or not campaign_contact) and conversation_id:
        try:
            from app.models import IncomingLead
            # Normalize phone for robust lookup
            search_phone = "".join(ch for ch in str(mobile_number or "") if ch.isdigit())
            if search_phone.startswith("91") and len(search_phone) > 10:
                search_phone = search_phone[2:]
                
            lead_record = IncomingLead.objects.filter(conversation_id=conversation_id).order_by("-id").first()
            if not lead_record and search_phone:
                from django.db.models import Q
                lead_record = IncomingLead.objects.filter(
                    Q(phone_number__icontains=search_phone) | Q(phone_number=mobile_number)
                ).order_by("-id").first()
            
            if lead_record:
                if not client_name:
                    client_name = lead_record.full_name
                if campaign_label == "CRM" or not campaign_label:
                    campaign_label = lead_record.campaign or campaign_label
        except Exception as exc:
            logger.warning(f"[frontend_ingest] failed database lead lookup for {conversation_id}: {exc}")

    if not client_name and campaign_contact:
        name_value = (
            campaign_contact.get("name")
            or campaign_contact.get("customer_name")
            or campaign_contact.get("\ufeffname")
        )
        if isinstance(name_value, str):
            client_name = name_value.strip() or None
    sentiment_override = _map_interest_to_sentiment(interest_value)
    if sentiment_override:
        metrics["agent_sentiment"] = sentiment_override
    if agent_sentiment_override is not None:
        metrics["agent_sentiment"] = agent_sentiment_override
    logger.info(
        "[frontend_ingest] sentiment payload",
        extra={
            "conversation_id": conversation_id,
            "phone_number": mobile_number,
            "csv_interest": interest_value,
            "agent_sentiment": metrics["agent_sentiment"],
        },
    )
    print(
        f"[frontend_ingest] sentiment for {conversation_id} -> "
        f"csv_interest='{interest_value}' | agent_sentiment='{metrics['agent_sentiment']}'"
    )

    if account_list_override is None:
        account_list = resolve_account_list(payload_email_id)
    else:
        account_list = str(account_list_override)

    default_language = (
        agent_language
        or getattr(settings, "AZURE_SPEECH_LOCALE", None)
        or "en"
    )

    base_payload = {
        "account_list": account_list,
        "recording": recording_url or recording_ref or "",
        "email_id": payload_email_id,
        "source_id": source_id,
        "call_duration": metrics["total_duration"],
        "responsedata": json.dumps(transcript_payload or {}),
        "agentwordcount": metrics["agent_word_count"],
        "clientwordcount": metrics["client_word_count"],
        "agentwpm": metrics["agent_wpm"],
        "clientwpm": metrics["client_wpm"],
        "agenttalktime": metrics["agent_talk_time"],
        "clienttalktime": metrics["client_talk_time"],
        "agentsentiment": metrics["agent_sentiment"],
        "totaltalktime": metrics["total_talk_time"],
        "totalcallduration": metrics["total_duration"],
        "totalnontalktime": metrics["non_talk_time"],
        "score": metrics["score"],
        "product_sentiment": metrics["product_sentiment"],
        "product_sentiment_edited": metrics["product_sentiment_edited"],
        "call_summary": summary_text,
        "is_billed": "0",
        "billed_value": "xrs",
        "purchase_product": "no",
        "is_completed_realtime": "1",
        # "phone_number": mobile_number or "",
        # "company_name": company_name or "",
        "client_name": client_name or "",
        "campaign": campaign_label,
        "agent_name": agent_name or "Agent",
        "agent_language": default_language,
        "use_cases": _resolve_use_case_for_call(conversation_id),
        "types_of_call": "2",
        "call_status": "1",
        "call_attempt_type": "1",
        "customer_stage": "0",
    }
    if extra_fields:
        for key, value in extra_fields.items():
            if value is None:
                continue
            base_payload[key] = value

    request_keys = [
        "account_list",
        "recording",
        "email_id",
        "source_id",
        "call_duration",
        "responsedata",
        "agentwordcount",
        "clientwordcount",
        "agentwpm",
        "clientwpm",
        "agenttalktime",
        "clienttalktime",
        "agentsentiment",
        "totaltalktime",
        "totalcallduration",
        "totalnontalktime",
        "score",
        "product_sentiment",
        "product_sentiment_edited",
        "call_summary",
        "is_billed",
        "billed_value",
        "purchase_product",
        "is_completed_realtime",
        # "phone_number",
        # "company_name",
        "client_name",
        "campaign",
        "agent_name",
        "agent_language",
        "use_cases",
        "types_of_call",
        "call_status",
        "call_attempt_type",
        "customer_stage",
    ]
    if extra_fields:
        for key in extra_fields.keys():
            if key not in request_keys:
                request_keys.append(key)

    form_payload = {}
    for key in request_keys:
        value = base_payload.get(key)
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        form_payload[f"callDataArr[0][{key}]"] = str(value)

    record, _ = FrontendIngestionRecord.objects.get_or_create(
        conversation_id=conversation_id,
        defaults={"payload": form_payload},
    )
    # If we've already succeeded for this conversation, avoid duplicate inserts.
    if record.success:
        logger.info("[frontend_ingest] skipping duplicate success for %s", conversation_id)
        return True

    record.payload = form_payload  # store exactly what we send to the frontend
    record.last_attempt_at = timezone.now()
    record.attempts = (record.attempts or 0) + 1

    if not ingestion_url:
        record.error_message = "FRONTEND_INGESTION_URL not configured"
        record.success = False
        record.save()
        logger.error("Skipping ingestion: FRONTEND_INGESTION_URL not configured")
        print("[frontend_ingest] skipped: FRONTEND_INGESTION_URL not configured")
        return False

    try:
        safe_log_payload = {
            key: form_payload.get(key)
            for key in (
                "callDataArr[0][client_name]",
                "callDataArr[0][campaign]",
                "callDataArr[0][call_summary]",
                "callDataArr[0][agentsentiment]",
                "callDataArr[0][call_status]",
                "callDataArr[0][call_status_label]",
                "callDataArr[0][recording]",
            )
            if form_payload.get(key) is not None
        }
        logger.info(f"[frontend_ingest] sending payload for {conversation_id}: {safe_log_payload}")
        logger.info(f"[frontend_ingest] posting call {conversation_id} to frontend at {ingestion_url}")
        response = requests.post(ingestion_url, data=form_payload, timeout=30)
        record.response_status = response.status_code
        record.response_body = response.text
        record.success = response.ok
        record.error_message = None if response.ok else f"HTTP {response.status_code}"
        record.save()
        log_body = (response.text or "")[:500]
        if response.ok:
            msg = f"[frontend_ingest] success for {conversation_id} (status {response.status_code}) body: {log_body}"
            logger.info(msg)
            return True
        else:
            msg = f"[frontend_ingest] failure for {conversation_id} (status {response.status_code}) body: {log_body}"
            logger.error(msg)
            return False
    except Exception as exc:
        record.response_status = None
        record.response_body = None
        record.error_message = str(exc)
        record.success = False
        record.save()
        logger.error(f"Frontend ingestion error for {conversation_id}: {exc}")
        print(f"[frontend_ingest] error for {conversation_id}: {exc}")
        return False
