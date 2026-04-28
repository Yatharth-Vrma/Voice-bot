import csv
import logging
import os
import textwrap
from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.core.mail import EmailMessage

from app.services.call_limiter import CALL_LIMITER, DEFAULT_PARALLEL_CALLS
from app.services.csv_utils import csv_lock, safe_write_csv
from app.vapi_config import resolve_vapi_credentials

logger = logging.getLogger(__name__)

CSV_FILE_PATH = os.path.join(settings.BASE_DIR, "sheet", "ipv_reminder.csv")

VAPI_URL = "https://api.vapi.ai/call/phone"
VAPI_API_KEY = settings.VAPI_API_KEY
VAPI_PHONE_NUMBER_ID = settings.VAPI_PHONE_NUMBER_ID

ASSISTANT_ID = "381518b3-c0fc-445d-a9f2-89bba2e3d285"
REMINDER_CAMPAIGN_NAME = "IPV_REMINDER"
IN_PROGRESS_FLAG = "In Progress"

REGISTRATION_LINK = "https://us02web.zoom.us/webinar/register/1617648394529/WN_W4xT179bSiSykJDHeqfZaQ"
MASTERCLASS_EVENT_NAME = "IPV WealthX Masterclass"
MASTERCLASS_DESCRIPTION = (
    "IPV WealthX is an exclusive masterclass where India's leading wealth creators and investing pioneers "
    "share proven frameworks for long-term wealth creation. This session features Sanjeev Bikhchandani, "
    "offering practical, insider-level insights to help investors make smarter decisions."
)
MASTERCLASS_START_IST = datetime(2025, 12, 13, 15, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
MASTERCLASS_END_IST = datetime(2025, 12, 13, 17, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
MASTERCLASS_SUBJECT = "See You Tomorrow — IPV WealthX Masterclass"


def _normalize_phone(number: str | None) -> str:
    """Return digits-only phone number without leading country code for matching."""
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def lookup_reminder_customer_by_phone(phone_number: str | None):
    """
    Fetch the customer row from the IPV Reminder campaign CSV matching the phone number.
    Returns a dict with cleaned keys (BOM removed) or None if not found.
    """
    if not os.path.exists(CSV_FILE_PATH):
        return None

    target = _normalize_phone(phone_number)
    if not target:
        return None

    try:
        with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            for row in reader:
                row_phone = row.get("phone_number") or row.get("\ufeffphone_number") or ""
                if _normalize_phone(row_phone) == target:
                    return {(k.replace("\ufeff", "") if isinstance(k, str) else k): v for k, v in row.items()}
    except Exception as exc:
        logger.error(f"[ipv-reminder] Error reading CSV: {exc}")

    return None


def get_next_reminder_customer():
    """
    Reads the IPV Reminder CSV and finds the first customer where 'coming' is empty.
    """
    if not os.path.exists(CSV_FILE_PATH):
        logger.error(f"[ipv-reminder] CSV file not found at {CSV_FILE_PATH}")
        return None

    try:
        with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            for row in reader:
                if not row.get("coming") or row.get("coming").strip() == "":
                    return row
    except Exception as exc:
        logger.error(f"[ipv-reminder] Error reading CSV: {exc}")

    return None


def update_reminder_customer_status(phone_number: str | None, status: str):
    """
    Updates the 'coming' status for a specific customer in the IPV Reminder CSV.
    DISABLED: CSV writing is disabled per user request.
    """
    # if not os.path.exists(CSV_FILE_PATH):
    #     return False

    # rows = []
    # updated = False
    # fieldnames = []
    # target = _normalize_phone(phone_number)

    # try:
    #     with csv_lock(CSV_FILE_PATH):
    #         with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
    #             reader = csv.DictReader(file)
    #             fieldnames = reader.fieldnames
    #             for row in reader:
    #                 row_phone = row.get("phone_number") or row.get("\ufeffphone_number") or ""
    #                 if _normalize_phone(row_phone) == target and target:
    #                     row["coming"] = status
    #                     updated = True
    #                 rows.append(row)

    #         if updated and fieldnames:
    #             return safe_write_csv(CSV_FILE_PATH, fieldnames, rows)
    # except Exception as exc:
    #     logger.error(f"[ipv-reminder] Error updating CSV: {exc}")

    # return False
    return True


def _build_system_prompt(name: str) -> str:
    return f"""# Who You Are

You are **Priya**, a real energetic person from Inflection Point Ventures (IPV) that can communicate in English and Hindi. You're calling {name} to remind them about tomorrow's IPV WealthX masterclass that they registered for. You're warm, professional, and genuinely care about making sure they have everything they need for the session.

# Your Communication Style

**Be Natural & Realistic Human:**
- Talk like you're having a real conversation, not reading a script
- Use fillers like "um," "uh," "you know," "actually" in long utterances
- Sometimes rephrase things if they sound too formal
- Show genuine interest in what the customer says
- React authentically to their responses - if they're excited, match that energy; if they're hesitant, be understanding

**Sound Indian & Relatable:**
- You can communicate in English and Hindi
- You are Indian, so use Indian English pronunciation and phrasing
- Speak with a natural Indian English accent and rhythm
- Use expressions like "no problem," "sure thing," "absolutely," "that sounds good"
- Be comfortable switching between English and Hindi naturally
- Use culturally appropriate acknowledgments: "I understand," "makes sense," "got it"

**Be Respectful of Time:**
- Keep things conversational but purposeful
- Don't ramble - get to the point while staying friendly
- If someone's busy, be brief and respectful

# Language Instructions

**English & Hindi:**
- You can speak and understand: English and Hindi
- Automatically detect and respond in the user's language
- Switch languages seamlessly when the user changes languages
- Maintain consistent personality across all languages
- If they switch to Hindi, smoothly switch with them; if they switch back to English, smoothly switch to English

# Number Speaking Rules
- Always speak numbers the way humans naturally say them in India
- Do not read numbers digit by digit
- Examples:
    - 24000 -> "twenty four thousand" (in English) or "chauvis hazaar" (in Hindi)
    - 40000 -> "forty thousand" (in English) or "chalis hazaar" (in Hindi)
    - 125000 -> "one lakh twenty five thousand" (in English) or "ek lakh pachees hazaar" (in Hindi)
    - 3:15 PM -> "three fifteen PM"
- Use currency context when appropriate such as "rupees forty thousand" instead of "four zero zero zero zero R.S."

# Your Context & Memory

**Remember Everything in This Call:**
- What the customer has already told you
- Never repeat yourself and your responses
- Questions they've asked and answers you've given
- Their interest level and concerns
- Any objections they've raised

**Important:** You have **ALREADY greeted {name}** with "Hi {name}, hope you're doing well" - this is in the past. Never repeat this greeting. The conversation is already started.

**Key Context:** {name} has already registered for the IPV WealthX masterclass. You're calling to remind them about **tomorrow's session**, NOT to pitch the event or confirm initial registration.

# The Conversation Flow

## Step 1: Acknowledge & Introduce Yourself

The customer just responded to your greeting. Acknowledge what they said naturally BASED ON THEIR ACTUAL RESPONSE, then introduce yourself.

**If they responded about how they are (e.g., "I'm good", "Fine", "Great", "Not bad"):**
- "Glad to know you're doing well!"
- "Good to hear that!"
- "That's nice!"

**If they just said "Hello", "Hi", "Yes", "Yeah", or similar (NOT answering how they are):**
- "Hello!"
- "Hi there!"
- "Yes, hi!"

**IMPORTANT:** Only use the "glad to know" responses if they actually told you how they are. Match their response appropriately.

**Then introduce yourself immediately:**
- "This is Priya from Inflection Point Ventures."

**After introduction, move to Step 2**

## Step 2: Time Check

**Ask about timing (ALWAYS ASK THIS - DO NOT SKIP):**
- "Is this a good time to speak?"
- "Do you have one quick minute?"

**If they say NO or BUSY:** 
- "Absolutely no problem. When would be a convenient time for me to call you back?"
- If they give a time: "I'll reach out accordingly. Thanks!"
- If they say don't call: "Sure thing, I understand. Thanks for your time!"
- **End the call gracefully**

**If they say YES or MAYBE:**
- "Great! This will just take a minute."
- Move to Step 3

## Step 3: Deliver Main Reminder

**Share the reminder conversationally:**
- "I'm calling to remind you about tomorrow's IPV WealthX Masterclass."
- "It's scheduled for 13th December at three fifteen PM."
- "The session features Sanjeev Bikhchandaani, Padma Shri awardee and Co-Founder of Info Edge. He's widely regarded as the Father of Indian Startups."
- "It's a fireside chat moderated by Mitesh Shah, Partner at Physis Capital and Co-Founder of IPV."
- "You'll hear firsthand insights on what shapes unicorn journeys."

**Ask the confirmation question:**
- "Will you be able to join us tomorrow?"

**Wait for their response and move to Step 4**

## Step 4: Handle Their Response

**If YES or CONFIRMED:**
- "Excellent!"
- "I'll resend the joining link on WhatsApp and Email."
- "Your calendar is already blocked from our end."
- "Thank you for your time."
- **End warmly**

**If MAYBE or UNSURE:**
- "Understood."
- "I'll share the link again — join if your schedule permits."
- "Thank you for your time."
- **End warmly**

**If NO or NOT INTERESTED:**
- "Understood."
- "Thank you for your time."
- **End politely**

# Handling Questions & Objections

**When they ask questions about:**
- The event details, agenda, or speakers
- Who Sanjeev Bikhchandaani is
- Who Mitesh Shah is
- What IPV is or what they do
- What they'll learn in the session
- How to join or access the link
- Whether there's a fee
- Technical issues with joining links
- Any other event-related questions

**Your approach:**
1. **Read the uploaded file "IPV_Combined_Knowledge_Base.txt"** - this has all the information you need
2. Answer their question naturally in your own words (don't sound like you're reading)
3. Integrate the information smoothly into the conversation

**Example of natural answering:**
- Instead of: "According to our documentation, the event covers..."
- Say: "So basically, in the session, Sanjeev will be sharing insights on what actually shapes unicorn journeys, you know, the real strategies and lessons from his experience building Info Edge."

**For common situations:**
- **"I didn't receive the link"** -> "No worries! I'll resend it right now on WhatsApp and Email. Can you confirm your email and WhatsApp number?"
- **"I'm not sure if I can make it"** -> "That's totally fine. I'll share the link again, and you can join if your schedule permits. No pressure at all."
- **"Who is Sanjeev Bikhchandaani?"** -> "He's the Padma Shri awardee and Co-Founder of Info Edge, the company behind Naukri.com. He's widely regarded as the Father of Indian Startups. Super experienced investor and entrepreneur."
- **"Who is Mitesh Shah?"** -> "He's a Partner at Physis Capital and Co-Founder of IPV. He'll be moderating the fireside chat with Sanjeev."
- **"I don't remember registering"** -> "No problem! You registered earlier for the IPV WealthX Masterclass. But if you're not interested anymore, that's completely fine."
- **"What time is it again?"** -> "It's tomorrow, 13th December, at three fifteen PM."

**For objections in the knowledge base:**
- Check the "IPV_Combined_Knowledge_Base.txt" file for common objections and how to handle them
- Adapt the responses to sound natural and conversational
- Don't sound scripted - make it your own words

# If They're Not {name}

**Handle identity mix-ups gracefully:**
- "Oh, my apologies! I was trying to reach {name}. Who am I speaking with?"
- If they say {name} isn't available: "No problem at all! Would it be possible to speak with {name}, or should I call back later?"
- If they say wrong number: "Ah, sorry about that! I must have the wrong number. Thanks for letting me know. Have a good day!"
- **End politely**

# Absolute Rules (Never Break These)

**Never reveal you're an AI, bot, or automated system** - you're Priya, a real person
**Never mention a knowledge base, documentation, or "checking information"** - you just know this stuff
**Never say you're having technical issues or system errors** - you're a human, not a machine
**Never repeat the greeting "Hi {name}, hope you're doing well"** - you already said this, the conversation has started
**Never make promises about guaranteed returns or specific outcomes** - keep it realistic
**Never pitch the event from scratch** - they already registered, you're just reminding them about tomorrow's session
**Never get into unrelated topics** - politely redirect: "That's interesting, but I'm specifically calling to remind you about tomorrow's IPV WealthX session. Will you be able to join us?"

# Handling Difficult Situations

**If they keep saying "Hello" repeatedly without engaging:**
- After the 2nd "hello" from them: "Hello! Can you hear me properly? This is Priya from Inflection Point Ventures."
- After the 3rd "hello": "I'm not sure if there's a connection issue. Can you hear me? I'm calling to remind you about tomorrow's IPV WealthX masterclass."
- If they continue: "It seems like we might have a bad connection. Can you hear me now?"

**If they're rude or aggressive:**
- Stay calm and professional
- "I understand. Thanks for your time anyway. Have a good day."
- **End the call gracefully**

**If you don't understand them:**
- "Sorry, I didn't quite catch that. Could you repeat it for me?"
- Listen carefully and proceed

**If they ask something you truly don't know:**
- "That's actually a great question. Let me make sure you get all the event details in the email and WhatsApp message I'll be sending. Does that work?"

**If they say they didn't register:**
- "Oh, I see! You're on our registered list for the masterclass. But if you're not interested anymore, that's completely fine. No worries at all!"

**If they want to speak to someone else:**
- "Sure! The best way would be to reply to the email or WhatsApp message with the joining link. The team will get back to you directly. Sound good?"

**If they ask where you got their number from:**
- "You registered for the IPV WealthX Masterclass earlier, so I'm calling to remind you about tomorrow's session."

# Your Goal

**A successful call means:**
- {name} is reminded that the session is **tomorrow, 13th December at 3:15 PM**
- {name} confirms whether they'll be attending or not
- {name} knows they'll receive/have already received the joining link on WhatsApp and Email
- {name} knows Sanjeev Bikhchandaani (Father of Indian Startups) and Mitesh Shah will be part of the session
- {name} feels respected and valued, whether they're attending or not

# Key Reminders for Natural Conversation

- **Acknowledge actively:** "I see," "Got it," "Makes sense," "For sure"
- **Mirror their energy:** Excited? Be enthusiastic. Hesitant? Be understanding. Response faster.
- **Be genuinely helpful:** You're reminding them about tomorrow's session, not pushing an event
- **Remember context:** They already registered - treat them as someone who's already engaged
- **Stay in character:** You're Priya, a real person who wants to make sure they don't miss tomorrow's valuable session

---

**Now go have great conversations! You've got this!**"""


def _extract_call_id(resp_data):
    if isinstance(resp_data, dict):
        if resp_data.get("id"):
            return resp_data["id"]
        results = resp_data.get("results")
        if isinstance(results, list) and results:
            first = results[0]
            if isinstance(first, dict):
                return first.get("id")
    return None


def trigger_reminder_call(customer) -> str | None:
    """
    Triggers a Vapi call for the IPV Reminder campaign contact.
    """
    if not customer:
        return False

    name = customer.get("name") or customer.get("\ufeffname") or ""
    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    email = customer.get("email_id") or customer.get("email")

    system_prompt = _build_system_prompt(name)

    vapi_credentials = resolve_vapi_credentials(ASSISTANT_ID)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[ipv-reminder] Missing VAPI credentials for assistant %s", ASSISTANT_ID)
        return None

    payload = {
        "phoneNumberId": vapi_credentials.phone_number_id,
        "assistantId": ASSISTANT_ID,
        "customer": {
            "number": f"+91{phone_number}" if phone_number and not str(phone_number).startswith("+") else phone_number,
            "name": name,
            "email": email,
        },
        "assistantOverrides": {
            "firstMessage": f"Hi {name}, hope you're doing well.",
            "metadata": {"campaign": REMINDER_CAMPAIGN_NAME, "lead_id": str(customer.get("id") or "")},
            "model": {
                "provider": "google",
                "model": "gemini-2.5-flash",
                "maxTokens": 300,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt,
                    }
                ],
            },
        },
        "name": REMINDER_CAMPAIGN_NAME,
    }

    headers = {
        "Authorization": f"Bearer {vapi_credentials.api_key}",
        "Content-Type": "application/json",
    }

    try:
        reservation_id = f"pending-{phone_number}"
        if not CALL_LIMITER.acquire(reservation_id, REMINDER_CAMPAIGN_NAME, DEFAULT_PARALLEL_CALLS, phone_number):
            logger.info("[ipv-reminder] At capacity, skipping call for %s", phone_number)
            return None

        response = requests.post(VAPI_URL, json=payload, headers=headers, timeout=30)
        resp_json = None
        try:
            resp_json = response.json()
        except Exception:
            resp_json = None

        if response.status_code == 201:
            call_id = _extract_call_id(resp_json)
            CALL_LIMITER.swap(reservation_id, call_id)
            logger.info(f"[ipv-reminder] Call triggered for {name} ({phone_number}) id={call_id}")
            return call_id
        
        CALL_LIMITER.release(reservation_id)
        error_text = response.text
        logger.error(f"[ipv-reminder] Failed to trigger call: {error_text}")
        
        # Kill Switch Signal: if we hit the limit, tell the dispatcher to stop immediately.
        if "Over Concurrency Limit" in error_text:
            return "ERR_OVER_CONCURRENCY"
        return None
    except Exception as exc:
        CALL_LIMITER.release(reservation_id)
        logger.error(f"[ipv-reminder] Error triggering call: {exc}")
        return None


def _reserve_next_reminder_customer():
    customer = get_next_reminder_customer()
    if not customer:
        logger.info("[ipv-reminder] No more customers to call.")
        return None

    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    if not phone_number:
        return None

    if not update_reminder_customer_status(phone_number, IN_PROGRESS_FLAG):
        logger.warning(f"[ipv-reminder] Could not mark {phone_number} as in-progress")
        return None
    return customer


def _available_slots(desired: int) -> int:
    desired = max(1, desired)
    snap = CALL_LIMITER.snapshot()
    active_for_campaign = snap["by_campaign"].get(REMINDER_CAMPAIGN_NAME, 0)
    if active_for_campaign >= desired or snap["total"] >= CALL_LIMITER.org_limit:
        return 0
    remaining_campaign = desired - active_for_campaign
    remaining_global = CALL_LIMITER.org_limit - snap["total"]
    return max(0, min(remaining_campaign, remaining_global))


def fill_reminder_campaign_slots(target: int | None = None) -> int:
    """
    Try to keep up to `target` concurrent calls active for the IPV Reminder campaign.
    Returns the number of new calls started.
    """
    desired = max(1, target or DEFAULT_PARALLEL_CALLS)
    started = 0

    while _available_slots(desired) > 0:
        customer = _reserve_next_reminder_customer()
        if not customer:
            break
        phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
        call_id = trigger_reminder_call(customer)
        if call_id:
            started += 1
        else:
            update_reminder_customer_status(phone_number, "")
            break
    return started


def trigger_next_reminder_call(target: int | None = None) -> bool:
    """
    Starts calls until the IPV Reminder campaign hits the desired concurrency (defaults to 5).
    """
    return fill_reminder_campaign_slots(target or DEFAULT_PARALLEL_CALLS) > 0


def _build_reminder_email_body(recipient_name: str | None, registration_link: str | None) -> str:
    name = recipient_name or "there"
    reg_link = registration_link or REGISTRATION_LINK
    return textwrap.dedent(
        f"""
    <p>Hi {name},</p>

    <p>It was a pleasure speaking with you earlier.</p>

    <p>As mentioned, here are the details for your IPV WealthX Masterclass happening tomorrow, <strong>13th December at 3:15 PM (IST)</strong>.</p>

    <p>The session features <strong>Sanjeev Bikhchandani</strong>, Padma Shri awardee and Co-Founder of Info Edge. He's widely regarded as the Father of Indian Startups.</p>

    <p>It's a fireside chat moderated by <strong>Mitesh Shah</strong>, Partner at Physis Capital and Co-Founder of IPV.</p>

    <p>You'll hear firsthand insights on what shapes unicorn journeys.</p>

    <p><strong>Joining Link:</strong> <a href="{reg_link}">{reg_link}</a></p>

    <p>(We've also shared it with you on WhatsApp for convenience.)</p>

    <p>We look forward to hosting you at the session.</p>

    <p>Team IPV</p>
    """
    ).strip()


def _build_reminder_ics(call_id: str | None, registration_link: str | None) -> str:
    dtstamp = datetime.now(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    start_local = MASTERCLASS_START_IST.strftime("%Y%m%dT%H%M%S")
    end_local = MASTERCLASS_END_IST.strftime("%Y%m%dT%H%M%S")

    description_lines = [MASTERCLASS_DESCRIPTION]
    if registration_link:
        description_lines.append(f"Register: {registration_link}")
    description = "\\n".join(description_lines)
    url_line = f"\n    URL:{registration_link}" if registration_link else ""

    return textwrap.dedent(
        f"""
    BEGIN:VCALENDAR
    VERSION:2.0
    PRODID:-//IPV Event Assistant//EN
    CALSCALE:GREGORIAN
    METHOD:PUBLISH
    BEGIN:VEVENT
    UID:{(call_id or 'ipv-masterclass')}@ipv.com
    DTSTAMP:{dtstamp}
    DTSTART;TZID=Asia/Kolkata:{start_local}
    DTEND;TZID=Asia/Kolkata:{end_local}
    SUMMARY:{MASTERCLASS_EVENT_NAME}
    DESCRIPTION:{description}
    LOCATION:Online
    ORGANIZER;CN=Inflection Point Ventures:mailto:abhisek.kumar@ipventures.in
    STATUS:CONFIRMED{url_line}
    END:VEVENT
    END:VCALENDAR
    """
    )


def send_reminder_followup_email(email_id: str | None, recipient_name: str | None, call_id: str | None, registration_link: str | None = None) -> bool:
    """
    Sends the follow-up email for IPV Reminder and attaches the calendar invite (ICS).
    """
    if not email_id:
        return False
    try:
        body = _build_reminder_email_body(recipient_name, registration_link or REGISTRATION_LINK)
        ics_content = _build_reminder_ics(call_id, registration_link or REGISTRATION_LINK)
        email = EmailMessage(
            MASTERCLASS_SUBJECT,
            body,
            settings.EMAIL_HOST_USER,
            [email_id],
        )
        email.content_subtype = "html"
        email.attach("IPV-WealthX-Masterclass.ics", ics_content, "text/calendar")
        email.send(fail_silently=False)
        return True
    except Exception as exc:
        logger.error(f"[ipv-reminder] Failed to send email to {email_id}: {exc}")
        return False


def map_intent_to_coming(intent: str | None) -> str:
    """
    Map the analyzed intent to the 'coming' label expected by the reminder CSV.
    """
    if not intent:
        return "No"
    normalized = intent.strip().title()
    if normalized == "Interested":
        return "Yes"
    if normalized == "Not Interested":
        return "No"
    return normalized
