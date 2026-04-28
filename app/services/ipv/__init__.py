"""
IPV-specific services/helpers.

This package keeps IPV CRM/ingestion logic decoupled from the giant views module
and provides IPV campaign service modules for the dashboard.
"""

from .ingestion_fields import build_ipv_ingestion_fields  # noqa: F401
from .meta_campaign_service import trigger_call as trigger_meta_call  # noqa: F401
from .reminder_campaign_service import trigger_call as trigger_reminder_call  # noqa: F401
from .consultation_campaign_service import trigger_call as trigger_consultation_call  # noqa: F401
from .ahmedabad_campaign_service import trigger_call as trigger_ahmedabad_call  # noqa: F401
from .pan_india_crm_leads_campaign_service import trigger_call as trigger_pan_india_crm_leads_march_call  # noqa: F401
from .meta_form_leads_campaign_service import trigger_call as trigger_meta_form_leads_march_call  # noqa: F401
from .reminder_call_campaign_service import trigger_call as trigger_reminder_call_march_call  # noqa: F401
from .post_event_followup_campaign_service import trigger_call as trigger_post_event_followup_march_call  # noqa: F401
from .re_engagement_call_campaign_service import trigger_call as trigger_re_engagement_call_march_call  # noqa: F401
