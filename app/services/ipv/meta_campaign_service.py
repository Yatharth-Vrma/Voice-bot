"""
IPV Meta campaign service (wrapper).

We keep the original implementation in `app/services/ipv_meta_campaign_service.py`,
but expose a stable IPV namespace under `app/services/ipv/` for dashboard/service-driven calling.
"""

from __future__ import annotations

from app.services import ipv_meta_campaign_service as _impl

META_CAMPAIGN_NAME = _impl.META_CAMPAIGN_NAME
REGISTRATION_LINK = _impl.REGISTRATION_LINK


def trigger_call(customer):
    return _impl.trigger_meta_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_meta_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_meta_call(target)

