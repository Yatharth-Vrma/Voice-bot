"""
IPV RE-ENGAGEMENT CALL (March) campaign service wrapper.
"""

from __future__ import annotations

from app.services import ipv_re_engagement_call_campaign_service as _impl

RE_ENGAGEMENT_CALL_MARCH_CAMPAIGN_NAME = _impl.RE_ENGAGEMENT_CALL_MARCH_CAMPAIGN_NAME


def trigger_call(customer):
    return _impl.trigger_re_engagement_call_march_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_re_engagement_call_march_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_re_engagement_call_march_call(target)
