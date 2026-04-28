"""
IPV POST EVENT FOLLOW-UP (March) campaign service wrapper.
"""

from __future__ import annotations

from app.services import ipv_post_event_followup_campaign_service as _impl

POST_EVENT_FOLLOWUP_MARCH_CAMPAIGN_NAME = _impl.POST_EVENT_FOLLOWUP_MARCH_CAMPAIGN_NAME


def trigger_call(customer):
    return _impl.trigger_post_event_followup_march_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_post_event_followup_march_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_post_event_followup_march_call(target)

