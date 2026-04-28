import threading
import logging
import os
import time
import requests
from datetime import datetime, timezone as dt_timezone
from typing import Dict, Optional

from django.conf import settings

# Default limits (override via settings if needed)
ORG_CONCURRENCY_LIMIT = getattr(settings, "VAPI_CONCURRENCY_LIMIT", 10)
DEFAULT_PARALLEL_CALLS = getattr(settings, "CAMPAIGN_PARALLEL_CALLS", 5)

logger = logging.getLogger(__name__)

def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "y", "on")

def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    if value is None:
        return default
    return str(value)

VAPI_CONCURRENCY_GUARD_ENABLED = _env_bool("VAPI_CONCURRENCY_GUARD_ENABLED", True)
VAPI_CONCURRENCY_GUARD_TTL_SECONDS = _env_int("VAPI_CONCURRENCY_GUARD_TTL_SECONDS", 10)
VAPI_CONCURRENCY_GUARD_MARGIN = _env_int("VAPI_CONCURRENCY_GUARD_MARGIN", 1)
VAPI_CONCURRENCY_GUARD_PAGE_LIMIT = _env_int("VAPI_CONCURRENCY_GUARD_PAGE_LIMIT", 100)
VAPI_CONCURRENCY_GUARD_MAX_PAGES = _env_int("VAPI_CONCURRENCY_GUARD_MAX_PAGES", 10)
VAPI_CONCURRENCY_GUARD_STATUSES = _env_str(
    "VAPI_CONCURRENCY_GUARD_STATUSES",
    "scheduled,queued,ringing,in-progress,forwarding",
)

class CallLimiter:
    """
    Tracks active calls across campaigns to avoid blasting Vapi past org limits.
    """

    def __init__(self, org_limit: int):
        self.org_limit = max(1, org_limit)
        self._lock = threading.Lock()
        self._vapi_cache_lock = threading.Lock()
        self._vapi_cache_ts = 0.0
        self._vapi_cache_count: int | None = None

    def _vapi_active_statuses(self) -> set[str]:
        raw = VAPI_CONCURRENCY_GUARD_STATUSES
        if isinstance(raw, str) and raw.strip():
            return {item.strip() for item in raw.split(",") if item.strip()}
        return {"scheduled", "queued", "ringing", "in-progress", "forwarding"}

    def _fetch_vapi_active_count(self) -> tuple[int | None, str | None]:
        if not VAPI_CONCURRENCY_GUARD_ENABLED:
            return None, "disabled"

        try:
            from app.vapi_config import resolve_vapi_credentials
            creds = resolve_vapi_credentials()
            api_key = creds.api_key if creds else None
        except Exception as exc:
            return None, f"credentials_error:{exc}"

        if not api_key:
            return None, "missing_api_key"

        url = "https://api.vapi.ai/v2/call"
        headers = {"Authorization": f"Bearer {api_key}"}
        statuses = self._vapi_active_statuses()
        page = 1
        limit = int(VAPI_CONCURRENCY_GUARD_PAGE_LIMIT or 100)
        max_pages = int(VAPI_CONCURRENCY_GUARD_MAX_PAGES or 10)
        active_count = 0

        try:
            while page <= max_pages:
                resp = requests.get(
                    url,
                    headers=headers,
                    params={"page": page, "limit": limit},
                    timeout=10,
                )
                if resp.status_code != 200:
                    return None, f"status:{resp.status_code}:{resp.text[:200]}"
                data = resp.json() or {}
                calls = data.get("results", []) or []
                active_count += sum(1 for c in calls if c.get("status") in statuses)
                meta = data.get("metadata", {}) or {}
                total_pages = meta.get("totalPages") or 1
                if page >= total_pages:
                    break
                page += 1
            return active_count, None
        except Exception as exc:
            return None, f"request_error:{exc}"

    def _get_vapi_active_count_cached(
        self,
        *,
        force_refresh: bool = False,
        ttl_override: int | None = None,
    ) -> tuple[int | None, str | None, bool]:
        ttl = int(ttl_override if ttl_override is not None else (VAPI_CONCURRENCY_GUARD_TTL_SECONDS or 10))
        ttl = max(0, ttl)
        now = time.time()
        
        # 1. Quick cache check if refresh not forced
        if not force_refresh:
            with self._vapi_cache_lock:
                if (
                    self._vapi_cache_count is not None
                    and now - self._vapi_cache_ts <= ttl
                ):
                    logger.debug(
                        "[call_limiter] vapi concurrency cache hit (count=%s, age=%.2fs)",
                        self._vapi_cache_count,
                        now - self._vapi_cache_ts,
                    )
                    return int(self._vapi_cache_count), None, True

        # 2. Try to fetch fresh data
        count, err = self._fetch_vapi_active_count()
        
        if count is not None:
            # Success: update cache
            with self._vapi_cache_lock:
                self._vapi_cache_count = int(count)
                self._vapi_cache_ts = now
            logger.debug("[call_limiter] vapi concurrency fetched (count=%s)", count)
            return count, None, False
        
        # 3. Handle failure cases
        if err:
            is_rate_limited = "429" in str(err) or "Rate limit" in str(err)
            
            with self._vapi_cache_lock:
                if self._vapi_cache_count is not None:
                    # FALLBACK: We have an error (likely 429), but we have old data.
                    # We use it to keep the system moving instead of blocking.
                    fallback_count = int(self._vapi_cache_count)
                    reason = "rate_limit_fallback" if is_rate_limited else "error_fallback"
                    
                    if is_rate_limited:
                        logger.warning("[call_limiter] vapi rate limit hit (429). using stale cache: %s", fallback_count)
                    else:
                        logger.warning("[call_limiter] vapi fetch failed (%s). using stale cache: %s", err, fallback_count)
                        
                    return fallback_count, f"{reason}:{err}", True
            
            # Absolute failure: No cache and no fresh data
            logger.error("[call_limiter] vapi concurrency check failed and no cache available: %s", err)
            
        return count, err, False

    def remote_concurrency_state(
        self,
        org_limit: int | None = None,
        *,
        force_refresh: bool = False,
        ttl_override: int | None = None,
    ) -> dict:
        """
        Returns a structured view of provider-side concurrency.
        """
        limit = max(1, int(org_limit or self.org_limit))
        margin = int(VAPI_CONCURRENCY_GUARD_MARGIN or 1)
        state = {
            "enabled": bool(VAPI_CONCURRENCY_GUARD_ENABLED),
            "limit": limit,
            "margin": margin,
            "active_count": None,
            "available_slots": None,
            "error": None,
            "source": "disabled",
        }
        if not VAPI_CONCURRENCY_GUARD_ENABLED:
            return state

        count, err, from_cache = self._get_vapi_active_count_cached(
            force_refresh=force_refresh,
            ttl_override=ttl_override,
        )
        if count is None:
            state["error"] = err or "unknown"
            state["source"] = "error"
            return state

        available = max(0, limit - margin - int(count))
        state["active_count"] = int(count)
        state["available_slots"] = int(available)
        state["source"] = "cache" if from_cache else "fresh"
        return state

    def remote_available_slots(
        self,
        org_limit: int | None = None,
        *,
        force_refresh: bool = False,
        ttl_override: int | None = None,
    ) -> int | None:
        state = self.remote_concurrency_state(
            org_limit=org_limit,
            force_refresh=force_refresh,
            ttl_override=ttl_override,
        )
        if not state["enabled"]:
            return None
        if state["available_slots"] is None:
            logger.warning("[call_limiter] remote concurrency check failed: %s", state["error"] or "unknown")
            return None
        return int(state["available_slots"])

    def register(self, call_id, campaign, phone=None, started_at=None):
        """Link a call_id to a processing lead if not already linked."""
        if not call_id or not phone: return
        from app.models import IncomingLead
        IncomingLead.objects.filter(
            phone_number=phone, 
            status='processing', 
            conversation_id__in=['', None]
        ).update(conversation_id=call_id)

    def get(self, call_id):
        if not call_id: return None
        from app.models import IncomingLead
        lead = IncomingLead.objects.filter(conversation_id=call_id).first()
        if not lead: return None
        return {
            "campaign": lead.campaign,
            "phone": lead.phone_number,
            "started_at": lead.processed_at or datetime.now(dt_timezone.utc),
        }

    def mark_answered(self, call_id, answered_at=None):
        return None

    def release(self, call_id):
        """
        Vacate a seat by marking the lead as completed.
        Note: This is now the official 'Release' point for seat-based calling.
        """
        if not call_id:
            return 0
        from app.models import IncomingLead
        updated = IncomingLead.objects.filter(
            conversation_id=call_id, 
            status='processing'
        ).update(status='completed')
        return int(updated or 0)

    def snapshot(self) -> Dict[str, Dict[str, int] | int]:
        from app.models import IncomingLead
        active = IncomingLead.objects.filter(status='processing')
        by_campaign = {}
        for c in active.values_list('campaign', flat=True).distinct():
            by_campaign[c or 'default'] = active.filter(campaign=c).count()
        return {"total": active.count(), "by_campaign": by_campaign}

    def acquire(self, call_id, campaign, campaign_limit, phone=None, started_at=None) -> bool:
        """
        Strictly check capacity. If phone matches an existing processing lead,
        only allow if the call_id is the same (re-validation).
        """
        if not call_id: return False
        from app.models import IncomingLead
        
        # Check if this phone is already occupied in a seat
        existing = IncomingLead.objects.filter(phone_number=phone, status='processing').first()
        if existing:
            # Allow only same reservation/call ID; block ambiguous empty conversation_id rows.
            existing_conversation_id = str(existing.conversation_id or "").strip()
            return bool(existing_conversation_id and existing_conversation_id == str(call_id))
            
        snap = self.snapshot()
        if snap["total"] >= self.org_limit:
            return False
        if snap["by_campaign"].get(campaign, 0) >= campaign_limit:
            return False
        remote_slots = self.remote_available_slots()
        if remote_slots is not None and remote_slots <= 0:
            return False
        return True

    def swap(self, old_call_id, new_call_id):
        """Atomically update a reservation ID with a real Provider Call ID."""
        if not old_call_id or not new_call_id: return
        from app.models import IncomingLead
        IncomingLead.objects.filter(conversation_id=old_call_id).update(conversation_id=new_call_id)

    def can_start(self, campaign: str, campaign_limit: int) -> bool:
        snap = self.snapshot()
        if snap["total"] >= self.org_limit:
            return False
        return snap["by_campaign"].get(campaign, 0) < campaign_limit




class ProcessedCallCache:
    """
    Simple in-memory idempotency guard for webhook processing.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._processed: set[str] = set()
        self._retries: Dict[str, int] = {}

    def mark_once(self, call_id: Optional[str]) -> bool:
        """
        Returns True the first time a call_id is seen, False afterwards.
        """
        if not call_id:
            return False
        with self._lock:
            if call_id in self._processed:
                return False
            self._processed.add(call_id)
            return True

    def is_processed(self, call_id: Optional[str]) -> bool:
        if not call_id:
            return False
        with self._lock:
            return call_id in self._processed

    def increment_retry(self, call_id: Optional[str]) -> int:
        """
        Increments retry counter for a call_id and returns the new count.
        """
        if not call_id:
            return 0
        with self._lock:
            count = self._retries.get(call_id, 0) + 1
            self._retries[call_id] = count
            return count

    def should_retry(self, call_id: Optional[str], limit: int = 5) -> bool:
        """
        Returns True if retry count is within limit.
        """
        if not call_id:
            return False
        with self._lock:
            return self._retries.get(call_id, 0) < limit


CALL_LIMITER = CallLimiter(ORG_CONCURRENCY_LIMIT)
PROCESSED_CALLS = ProcessedCallCache()
