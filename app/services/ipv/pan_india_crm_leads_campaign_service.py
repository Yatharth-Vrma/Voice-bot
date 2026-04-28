"""
IPV PAN INDIA CRM LEADS (March) campaign service wrapper.
"""

from __future__ import annotations

from app.services import ipv_pan_india_crm_leads_campaign_service as _impl

PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME = _impl.PAN_INDIA_CRM_LEADS_MARCH_CAMPAIGN_NAME


def trigger_call(customer):
    return _impl.trigger_pan_india_crm_leads_march_call(customer)


def fill_campaign_slots(target: int | None = None) -> int:
    return _impl.fill_pan_india_crm_leads_march_campaign_slots(target)


def trigger_next_call(target: int | None = None) -> bool:
    return _impl.trigger_next_pan_india_crm_leads_march_call(target)

