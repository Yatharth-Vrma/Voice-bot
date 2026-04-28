"""
IPV META / FORM LEADS (March) campaign service wrapper.
"""

from __future__ import annotations

from app.services import ipv_meta_form_leads_campaign_service as _impl

META_FORM_LEADS_MARCH_CAMPAIGN_NAME = _impl.META_FORM_LEADS_MARCH_CAMPAIGN_NAME


def trigger_call(customer):
    return _impl.trigger_meta_form_leads_march_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_meta_form_leads_march_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_meta_form_leads_march_call(target)

