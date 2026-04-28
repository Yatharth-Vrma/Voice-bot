"""
IPV Consultation campaign service (wrapper).
"""

from __future__ import annotations

from app.services import ipv_consultation_campaign_service as _impl

CONSULTATION_CAMPAIGN_NAME = getattr(_impl, "CONSULTATION_CAMPAIGN_NAME", "IPV_CONSULTATION")


def trigger_call(customer):
    return _impl.trigger_consultation_call(customer)


def verify_call_connection(call_id: str | None):
    # Implemented in the original module as a safe stub.
    return _impl.verify_consultation_call_connection(call_id)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_consultation_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_consultation_call(target)

