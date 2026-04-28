"""
IPV Ahmedabad campaign service (wrapper).
"""

from __future__ import annotations

from app.services import ipv_ahmedabad_campaign_service as _impl

AHMEDABAD_CAMPAIGN_NAME = getattr(_impl, "AHMEDABAD_CAMPAIGN_NAME", "IPV_AHMEDABAD")


def trigger_call(customer):
    return _impl.trigger_ahmedabad_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_ahmedabad_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_ahmedabad_call(target)

