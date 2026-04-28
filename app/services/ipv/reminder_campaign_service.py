"""
IPV Reminder campaign service (wrapper).
"""

from __future__ import annotations

from app.services import ipv_reminder_campaign_service as _impl

REMINDER_CAMPAIGN_NAME = getattr(_impl, "REMINDER_CAMPAIGN_NAME", "IPV_REMINDER")
REGISTRATION_LINK = getattr(_impl, "REGISTRATION_LINK", None)


def trigger_call(customer):
    return _impl.trigger_reminder_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_reminder_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_reminder_call(target)

