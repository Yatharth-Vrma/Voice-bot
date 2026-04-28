import logging
from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import EmailMessage

logger = logging.getLogger(__name__)

PAN_INDIA_CRM_LEADS = "pan_india_crm_leads"
META_FORM_LEADS = "meta_form_leads"
RE_ENGAGEMENT_CALL = "re_engagement_call"

SUMMIT_REGISTRATION_LINK = "https://tinyurl.com/9hrktkaa"
SUMMIT_EVENT_NAME = "IPV Wealth Wise Investor Summit - Delhi 2026"
SUMMIT_EVENT_NAME_CAL = "IPV Wealth Wise Investor Summit - Delhi 2026 (In-Person)"
SUMMIT_DATE_LABEL = "Saturday, 18th April 2026"
SUMMIT_TIME_LABEL = "02:30 PM - 06:30 PM (IST)"
SUMMIT_VENUE_DEFAULT = "The Leela Ambience, Gurugram"
SUMMIT_START_IST = datetime(2026, 4, 18, 14, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
SUMMIT_END_IST = datetime(2026, 4, 18, 18, 30, tzinfo=ZoneInfo("Asia/Kolkata"))

INTERESTED_TOKENS = {"interested", "yes", "maybe", "other"}

CAMPAIGN_EMAIL_CONFIG = {
    PAN_INDIA_CRM_LEADS: {
        "subject": "Invitation: IPV Wealth Wise Investor Summit 2026 | Delhi",
        "headline": "Your IPV Wealth Wise Investor Summit - Delhi 2026 Invitation",
        "opening": (
            "As discussed, we're delighted to share the details of the upcoming IPV Wealth Wise Investor Summit."
        ),
        "context": (
            "This exclusive gathering brings together a curated community of investors and industry leaders to "
            "exchange perspectives on wealth creation, startup investing frameworks, and private market opportunities."
        ),
        "event_name": SUMMIT_EVENT_NAME,
        "venue": SUMMIT_VENUE_DEFAULT,
        "signoff_event": "IPV Wealth Wise Investor Summit - Delhi 2026",
        "whatsapp_template": "ipvwealthwise_investorsummit",
        "whatsapp_parameter_2": SUMMIT_REGISTRATION_LINK,
    },
    META_FORM_LEADS: {
        "subject": "Confirm Your Participation | IPV Wealth Wise Investor Summit - Delhi 2026",
        "headline": "Your IPV Wealth Wise Investor Summit - Delhi 2026 Confirmation",
        "opening": (
            "Thank you for showing interest in IPV Wealth Wise Investor Summit - Delhi 2026."
        ),
        "context": (
            "We are reaching out to confirm your participation in this in-person investor summit, where industry "
            "leaders and investors will discuss wealth creation strategies, startup investing frameworks, and "
            "opportunities in private markets."
        ),
        "event_name": SUMMIT_EVENT_NAME,
        "venue": SUMMIT_VENUE_DEFAULT,
        "signoff_event": "IPV Wealth Wise Investor Summit - Delhi 2026",
        "whatsapp_template": "wealthwise_summit",
        "whatsapp_parameter_2": SUMMIT_REGISTRATION_LINK,
    },
    RE_ENGAGEMENT_CALL: {
        "subject": "An Invitation to Rejoin Us at Wealth Wise Delhi 2026",
        "headline": "An Invitation to Rejoin Us at Wealth Wise Delhi 2026",
        "opening": (
            "Last year, you had expressed interest in attending Wealth Wise Delhi 2025. "
            "Although you couldn't join us, we wanted to reconnect as we prepare for the upcoming 2026 edition."
        ),
        "context": (
            "The previous summit brought together a strong community of curated investors for insightful discussions "
            "and meaningful networking. We're pleased to share that Wealth Wise Delhi returns in 2026, and we would "
            "be delighted to have you with us this time."
        ),
        "event_name": "IPV Wealth Wise Investor Summit - Delhi 2026 (In-Person)",
        "venue": "Delhi (Venue TBA)",
        "signoff_event": "Wealth Wise Delhi 2026",
        "whatsapp_template": "wealthwisedelhi25",
        "whatsapp_parameter_2": SUMMIT_REGISTRATION_LINK,
    },
}


def resolve_march_campaign_key(
    *,
    is_pan_india_march_call: bool,
    is_meta_form_march_call: bool,
    is_re_engagement_march_call: bool,
) -> str | None:
    if is_pan_india_march_call:
        return PAN_INDIA_CRM_LEADS
    if is_meta_form_march_call:
        return META_FORM_LEADS
    if is_re_engagement_march_call:
        return RE_ENGAGEMENT_CALL
    return None


def should_trigger_followup(disposition: str | None, fallback: str | None = None) -> bool:
    raw = disposition or fallback or ""
    normalized = str(raw).strip().lower()
    return normalized in INTERESTED_TOKENS


def get_whatsapp_template_name(campaign_key: str | None) -> str | None:
    if not campaign_key:
        return None
    return (CAMPAIGN_EMAIL_CONFIG.get(campaign_key) or {}).get("whatsapp_template")


def get_whatsapp_parameter_2(campaign_key: str | None, fallback: str | None = None) -> str:
    if campaign_key:
        cfg = CAMPAIGN_EMAIL_CONFIG.get(campaign_key) or {}
        value = str(cfg.get("whatsapp_parameter_2") or "").strip()
        if value:
            return value
    return str(fallback or SUMMIT_REGISTRATION_LINK).strip() or SUMMIT_REGISTRATION_LINK


def get_first_name(name: str | None) -> str:
    raw = str(name or "").strip()
    if not raw:
        return "there"
    return raw.split()[0]


def _build_march_email_body(campaign_key: str, recipient_name: str | None) -> str:
    cfg = CAMPAIGN_EMAIL_CONFIG.get(campaign_key) or {}
    first_name = get_first_name(recipient_name)
    event_name = cfg.get("event_name") or SUMMIT_EVENT_NAME
    venue = cfg.get("venue") or SUMMIT_VENUE_DEFAULT
    opening = cfg.get("opening") or ""
    context = cfg.get("context") or ""
    signoff_event = cfg.get("signoff_event") or SUMMIT_EVENT_NAME

    return (
        f"Hi {first_name},\n\n"
        "It was a pleasure speaking with you earlier and thank you for taking the time to connect.\n\n"
        f"{opening}\n\n"
        f"{context}\n\n"
        "Event Details\n"
        f"Event Name: {event_name}\n\n"
        f"Date: {SUMMIT_DATE_LABEL}\n\n"
        f"Time: {SUMMIT_TIME_LABEL}\n\n"
        f"Venue: {venue}\n\n"
        f"Registration Link: {SUMMIT_REGISTRATION_LINK}\n\n"
        "Should you require any assistance with the registration process or have questions regarding the event, "
        "please feel free to reach out. We'll be happy to help.\n\n"
        f"We look forward to welcoming you at {signoff_event}.\n\n"
        "Warm regards,\n"
        "Team IPV\n\n"
        "Inflection Point Ventures | Connecting India's Investor Community"
    )


def _build_march_email_html(campaign_key: str, recipient_name: str | None) -> str:
    cfg = CAMPAIGN_EMAIL_CONFIG.get(campaign_key) or {}
    first_name = get_first_name(recipient_name)
    event_name = cfg.get("event_name") or SUMMIT_EVENT_NAME
    venue = cfg.get("venue") or SUMMIT_VENUE_DEFAULT
    opening = cfg.get("opening") or ""
    context = cfg.get("context") or ""
    signoff_event = cfg.get("signoff_event") or SUMMIT_EVENT_NAME

    return (
        "<html>"
        "<body style=\"margin: 0; padding: 0; background-color: #ffffff;\">"
        "<table width=\"100%\" border=\"0\" cellspacing=\"0\" cellpadding=\"0\" style=\"background-color: #ffffff;\">"
        "<tr>"
        "<td align=\"center\" style=\"padding: 20px 0;\">"
        "<div style=\"max-width: 650px; margin: 0 auto; text-align: left; font-family: Arial, Helvetica, sans-serif; "
        "color: #202124; line-height: 1.6; font-size: 13px;\">"
        f"<p style=\"margin: 0 0 16px 0;\">Hi {first_name},</p>"
        "<p style=\"margin: 0 0 16px 0;\">It was a pleasure speaking with you earlier and thank you for taking the time to connect.</p>"
        f"<p style=\"margin: 0 0 24px 0;\">{opening} {context}</p>"
        "<h2 style=\"color: #2b3a55; font-size: 18px; margin: 0 0 16px 0;\">Event Details</h2>"
        "<div style=\"background-color: #f4f4f4; border-left: 3px solid #1a2b4c; padding: 20px; margin: 0 0 24px 0;\">"
        f"<div style=\"margin: 0 0 12px 0;\"><strong>Event Name:</strong> {event_name}</div>"
        f"<div style=\"margin: 0 0 12px 0;\"><strong>Date:</strong> {SUMMIT_DATE_LABEL}</div>"
        f"<div style=\"margin: 0 0 12px 0;\"><strong>Time:</strong> {SUMMIT_TIME_LABEL}</div>"
        f"<div style=\"margin: 0;\"><strong>Venue:</strong> {venue}</div>"
        "</div>"
        "<p style=\"margin: 0 0 24px 0; font-weight: bold; color: #0056b3;\">"
        f"Registration Link: <a href=\"{SUMMIT_REGISTRATION_LINK}\" style=\"color: #0056b3; text-decoration: none;\">"
        f"{SUMMIT_REGISTRATION_LINK}</a>"
        "</p>"
        "<p style=\"margin: 0 0 16px 0;\">Should you require any assistance with the registration process or have questions regarding the event, "
        "please feel free to reach out. We'll be happy to help.</p>"
        f"<p style=\"margin: 0 0 32px 0;\">We look forward to welcoming you at {signoff_event}.</p>"
        "<div style=\"margin: 0 0 32px 0;\">"
        "<div style=\"margin: 0 0 4px 0;\">Warm regards,</div>"
        "<div style=\"font-weight: bold;\">Team IPV</div>"
        "</div>"
        "<hr style=\"border: none; border-top: 1px solid #e0e0e0; margin: 0 0 16px 0;\" />"
        "<div style=\"font-size: 10px; color: #70757a;\">Inflection Point Ventures | Connecting India's Investor Community</div>"
        "</div>"
        "</td>"
        "</tr>"
        "</table>"
        "</body>"
        "</html>"
    )


def _build_march_ics(campaign_key: str | None, call_id: str | None) -> str:
    cfg = CAMPAIGN_EMAIL_CONFIG.get(campaign_key or "") or {}
    event_name = cfg.get("event_name") or SUMMIT_EVENT_NAME_CAL
    venue = cfg.get("venue") or SUMMIT_VENUE_DEFAULT
    dtstamp = datetime.now(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    start_local = SUMMIT_START_IST.strftime("%Y%m%dT%H%M%S")
    end_local = SUMMIT_END_IST.strftime("%Y%m%dT%H%M%S")

    description_lines = [
        f"Event: {event_name}",
        f"Date: {SUMMIT_DATE_LABEL}",
        f"Time: {SUMMIT_TIME_LABEL}",
        f"Venue: {venue}",
        f"Registration: {SUMMIT_REGISTRATION_LINK}",
    ]
    description = "\\n".join(description_lines)

    return (
        "BEGIN:VCALENDAR\n"
        "VERSION:2.0\n"
        "PRODID:-//IPV March Followup//EN\n"
        "CALSCALE:GREGORIAN\n"
        "METHOD:PUBLISH\n"
        "BEGIN:VEVENT\n"
        f"UID:{(call_id or 'ipv-wealth-wise-2026')}@ipv.com\n"
        f"DTSTAMP:{dtstamp}\n"
        f"DTSTART;TZID=Asia/Kolkata:{start_local}\n"
        f"DTEND;TZID=Asia/Kolkata:{end_local}\n"
        f"SUMMARY:{event_name}\n"
        f"DESCRIPTION:{description}\n"
        f"LOCATION:{venue}\n"
        f"URL:{SUMMIT_REGISTRATION_LINK}\n"
        "STATUS:CONFIRMED\n"
        "END:VEVENT\n"
        "END:VCALENDAR\n"
    )


def send_march_followup_email(
    *,
    campaign_key: str | None,
    email_id: str | None,
    recipient_name: str | None,
    call_id: str | None,
) -> bool:
    if not campaign_key:
        return False
    if not email_id:
        logger.error("[ipv-march-followup] missing email for call %s campaign=%s", call_id, campaign_key)
        return False

    campaign = CAMPAIGN_EMAIL_CONFIG.get(campaign_key)
    if not campaign:
        logger.error("[ipv-march-followup] unknown campaign key: %s (call %s)", campaign_key, call_id)
        return False

    body_html = _build_march_email_html(campaign_key, recipient_name)
    ics_content = _build_march_ics(campaign_key, call_id)

    try:
        email = EmailMessage(
            campaign["subject"],
            body_html,
            settings.EMAIL_HOST_USER,
            [email_id],
        )
        email.content_subtype = "html"
        email.attach("IPV-Wealth-Wise-Delhi-2026.ics", ics_content, "text/calendar")
        email.send(fail_silently=False)
        logger.info("[ipv-march-followup] email sent for call %s campaign=%s to=%s", call_id, campaign_key, email_id)
        return True
    except Exception as exc:
        logger.error(
            "[ipv-march-followup] email failed for call %s campaign=%s to=%s error=%s",
            call_id,
            campaign_key,
            email_id,
            exc,
        )
        return False
