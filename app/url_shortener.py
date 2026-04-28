"""
URL Shortener Service for Recording URLs

This module provides URL shortening functionality to ensure recording URLs
fit within Salesforce's 255-character field limit while preserving stable
recording links.
"""

import logging
import secrets
import string
from datetime import timedelta
from typing import Optional
from urllib.parse import quote, urlparse

from django.conf import settings
from django.utils import timezone

from app.models import URLShortener

logger = logging.getLogger(__name__)


def _generate_short_id(length: int = 8) -> str:
    """
    Generate a random short ID using URL-safe characters.
    
    Args:
        length: Length of the short ID (default: 8)
        
    Returns:
        Random string of specified length
    """
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def _build_stable_recording_url(recording_ref: str) -> Optional[str]:
    """
    Build a stable (non-expiring) URL from an S3 key or existing URL.
    
    Args:
        recording_ref: S3 key or existing URL
        
    Returns:
        Stable URL or None if generation fails
    """
    if not recording_ref:
        return None
    
    # If already a URL, prefer query-less S3 URL to avoid expiry behavior.
    if isinstance(recording_ref, str) and recording_ref.startswith("http"):
        parsed = urlparse(recording_ref)
        if ".amazonaws.com" in (parsed.netloc or ""):
            return parsed._replace(query="", fragment="", params="").geturl()
        return recording_ref
    
    bucket = getattr(settings, "AUDIO_CALL_BUCKET", None) or getattr(settings, "BUCKET", None)
    region = getattr(settings, "REGION_NAME", None)
    
    if not bucket:
        return recording_ref
    
    key = str(recording_ref).lstrip("/")

    safe_key = quote(key, safe="/")
    if region:
        return f"https://{bucket}.s3.{region}.amazonaws.com/{safe_key}"
    return f"https://{bucket}.s3.amazonaws.com/{safe_key}"


def create_short_url(
    recording_ref: str,
    conversation_id: Optional[str] = None,
    base_url: Optional[str] = None,
    expires_hours: int = 0,  # No expiry by default
) -> Optional[str]:
    """
    Create a short URL for a recording reference.
    
    Args:
        recording_ref: S3 key or full URL to shorten
        conversation_id: Optional call ID for tracking
        base_url: Base URL for short links (e.g., 'https://yourdomain.com')
        expires_hours: Hours until the short URL expires (default: 0 = never expires)
        
    Returns:
        Short URL (e.g., 'https://yourdomain.com/r/abc12345') or None
    """
    logger.info(f"[URL_SHORTENER] create_short_url called: recording_ref={recording_ref[:50] if recording_ref else None}..., conversation_id={conversation_id}")
    
    if not recording_ref:
        logger.warning("[URL_SHORTENER] No recording_ref provided")
        return None
    
    # Extract S3 key if it's a URL
    s3_key = recording_ref
    if isinstance(recording_ref, str) and not recording_ref.startswith("http"):
        s3_key = str(recording_ref).lstrip("/")
    elif isinstance(recording_ref, str) and recording_ref.startswith("http"):
        # Try to extract key from URL
        if ".amazonaws.com/" in recording_ref:
            s3_key = recording_ref.split(".amazonaws.com/", 1)[1].split("?")[0]
        else:
            s3_key = recording_ref  # Can't extract, store full URL
    
    # Check if we already have a short URL for this conversation
    if conversation_id:
        existing = URLShortener.objects.filter(
            conversation_id=conversation_id
        ).order_by('-created_at').first()
        
        if existing:
            # Reuse existing short URL
            if not base_url:
                base_url = getattr(settings, "BASE_URL", "").rstrip("/")
            short_url = f"{base_url}/r/{existing.short_id}.wav"
            logger.info(f"[URL_SHORTENER] Reusing existing short URL: {short_url}")
            return short_url
    
    # Generate full stable URL
    full_url = _build_stable_recording_url(recording_ref)
    if not full_url:
        logger.error(f"[URL_SHORTENER] Failed to build stable URL for recording_ref={recording_ref}")
        return None
    
    logger.info(f"[URL_SHORTENER] Generated stable URL length: {len(full_url)}")
    
    # Generate unique short ID
    max_attempts = 10
    short_id = None
    
    for _ in range(max_attempts):
        candidate = _generate_short_id(8)
        if not URLShortener.objects.filter(short_id=candidate).exists():
            short_id = candidate
            break
    
    if not short_id:
        logger.error("[URL_SHORTENER] Failed to generate unique short ID after max attempts")
        return None
    
    # Calculate expiry
    expires_at = None
    if expires_hours > 0:
        expires_at = timezone.now() + timedelta(hours=expires_hours)
    
    # Save to database
    try:
        URLShortener.objects.create(
            short_id=short_id,
            full_url=full_url,
            s3_key=s3_key,
            conversation_id=conversation_id,
            expires_at=expires_at,
        )
    except Exception as e:
        logger.error(f"[URL_SHORTENER] Failed to save short URL: {e}", exc_info=True)
        return None
    
    # Build short URL
    if not base_url:
        base_url = getattr(settings, "BASE_URL", "").rstrip("/")
    
    short_url = f"{base_url}/r/{short_id}.wav"
    logger.info(f"[URL_SHORTENER] Created new short URL: {short_url} for conversation_id={conversation_id}")
    return short_url


def get_full_url(short_id: str) -> Optional[str]:
    """
    Retrieve the full URL for a short ID.
    Rebuilds a stable URL if S3 key is available.
    
    Args:
        short_id: The short ID to look up
        
    Returns:
        Full URL or None if not found or expired
    """
    try:
        url_obj = URLShortener.objects.get(short_id=short_id)
        
        # Check expiry
        if url_obj.expires_at and url_obj.expires_at < timezone.now():
            return None
        
        # Increment access count
        url_obj.access_count += 1
        url_obj.save(update_fields=['access_count'])
        
        # If we have the S3 key, rebuild stable URL from key.
        if url_obj.s3_key and not url_obj.s3_key.startswith("http"):
            logger.info(f"[URL_SHORTENER] Rebuilding stable URL for short_id={short_id}")
            fresh_url = _build_stable_recording_url(url_obj.s3_key)
            if fresh_url:
                return fresh_url
            else:
                logger.warning(f"[URL_SHORTENER] Failed to rebuild stable URL, falling back to stored URL")
        
        return url_obj.full_url
    except URLShortener.DoesNotExist:
        return None


def cleanup_expired_urls():
    """
    Delete expired short URLs from the database.
    Should be run periodically (e.g., daily cron job).
    
    Returns:
        Number of deleted records
    """
    now = timezone.now()
    deleted_count, _ = URLShortener.objects.filter(
        expires_at__lt=now
    ).delete()
    
    return deleted_count
