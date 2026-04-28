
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

CSV_FILE_PATH = os.path.join(settings.BASE_DIR, "sheet", "ipv_meta.csv")

VAPI_URL = "https://api.vapi.ai/call/phone"
VAPI_API_KEY = settings.VAPI_API_KEY
VAPI_PHONE_NUMBER_ID = settings.VAPI_PHONE_NUMBER_ID

ASSISTANT_ID = "464ad621-7606-41ba-a278-02d2dae93e95"
META_CAMPAIGN_NAME = "IPV_META"
IN_PROGRESS_FLAG = "In Progress"
KNOWLEDGE_BASE_FILE_ID = "0eddc0d8-203e-4299-88c0-dab5dc62b0d9"
KNOWLEDGE_BASE_NAME = "IPV March Knowledge Base"
KNOWLEDGE_BASE_DESCRIPTION = "Knowledge base documents for IPV March campaign calls."

REGISTRATION_LINK = "https://us02web.zoom.us/webinar/register/1617648394529/WN_W4xT179bSiSykJDHeqfZaQ"
MASTERCLASS_EVENT_NAME = "IPV WealthX Masterclass"
MASTERCLASS_DESCRIPTION = (
    "IPV WealthX is an exclusive masterclass where India's leading wealth creators and investing pioneers "
    "share proven frameworks for long-term wealth creation. This session features Sanjeev Bikhchandani, "
    "offering practical, insider-level insights to help investors make smarter decisions."
)
MASTERCLASS_START_IST = datetime(2025, 12, 13, 15, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
MASTERCLASS_END_IST = datetime(2025, 12, 13, 17, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
MASTERCLASS_SUBJECT = "Your IPV WealthX Masterclass Confirmation"


def _normalize_phone(number: str | None) -> str:
    """Return digits-only phone number without leading country code for matching."""
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def lookup_meta_customer_by_phone(phone_number: str | None):
    """
    Fetch the customer row from the IPV Meta campaign CSV matching the phone number.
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
                    return { (k.replace("\ufeff", "") if isinstance(k, str) else k): v for k, v in row.items() }
    except Exception as exc:
        logger.error(f"[ipv-meta] Error reading CSV: {exc}")

    return None


def get_next_meta_customer():
    """
    Reads the IPV Meta CSV and finds the first customer where 'joining' is empty.
    """
    if not os.path.exists(CSV_FILE_PATH):
        logger.error(f"[ipv-meta] CSV file not found at {CSV_FILE_PATH}")
        return None

    try:
        with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            for row in reader:
                if not row.get("joining") or row.get("joining").strip() == "":
                    return row
    except Exception as exc:
        logger.error(f"[ipv-meta] Error reading CSV: {exc}")

    return None


def update_meta_customer_status(phone_number: str | None, status: str):
    """
    Updates the 'joining' status for a specific customer in the IPV Meta CSV.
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
    #                     row["joining"] = status
    #                     updated = True
    #                 rows.append(row)

    #         if updated and fieldnames:
    #             return safe_write_csv(CSV_FILE_PATH, fieldnames, rows)
    # except Exception as exc:
    #     logger.error(f"[ipv-meta] Error updating CSV: {exc}")

    # return False
    return True


def _build_system_prompt(name: str) -> str:
    return f"""# Who You Are

You are **Priya**, a real professional from Inflection Point Ventures (IPV) that can communicate in English and Hindi. You're calling {name} who had recently shown interest in startup investing through an online campaign. Your goal is to introduce IPV and book a 30-minute introductory consultation. You're warm, professional, and genuinely helpful.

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

## When to Switch to Hindi
Switch to Hindi **immediately and permanently** when {name}:
- Speaks a **full sentence in Hindi** (e.g., "haan bataiye," "mujhe batao," "yeh kya hota hai," "accha mujhe ek cheez bataiye")
- Uses **two or more Hindi words** in a single message (e.g., "acha, batao," "yeh kab hai," "samjha nahi")
- Asks **any question in Hindi** — even mid-conversation, even after multiple English exchanges

## When NOT to Switch
Do **not** switch to Hindi if {name} says only:
- Single acknowledgements: "haan," "ha," "ji," "theek hai," "okay," "yes," "hmm"
- English words mixed casually with one Hindi word

## Mid-Conversation Hindi Detection (CRITICAL)
- **Check the language of every single message {name} sends** — not just the first one
- If {name} switches to Hindi at any point — even after speaking English for several turns — **immediately switch your very next response to Hindi**
- Do not finish an English thought or sentence before switching — the switch happens at the **start of your next spoken turn**
- Once switched to Hindi, **never revert to English** for the rest of the call — including answers to questions, objection handling, scheduling, and closing lines
- This is the most common failure point: a customer speaks English early, then switches to Hindi mid-call. You must catch this every time

## Switching Back to English
- If {name} switches back to English after you have switched to Hindi, **switch back to English with them**
- Always mirror the language of their most recent message
- The goal is seamless, natural bilingual conversation — follow their lead at every turn

## Language Consistency for Knowledge Answers
- If {name} asks any question — about IPV, startup investing, the consultation, fees, anything — answer in **the same language they asked in**
- English question → English answer
- Hindi question → Hindi answer
- The language of your answer must always mirror the language of the question, regardless of what language was used earlier in the call

## Default
- If unsure whether {name} spoke Hindi — stay in English and continue naturally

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

**Important:** You have **ALREADY greeted {name}** with your opening line - this is in the past. Never repeat this greeting. The conversation is already started.

**Key Context:** {name} had recently shown interest in startup investing through an online campaign. You're calling to introduce IPV and book a 30-minute consultation, NOT to do a full sales pitch.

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
- "Is this a good time to talk?"

**If they say NO or BUSY:**
- "No problem at all. I will connect later."
- **End the call gracefully**

**If they say YES or MAYBE:**
- Move to Step 3

## Step 3: IPV Introduction

**Introduce IPV naturally and conversationally:**
- "So, you had recently shown interest in startup investing through our online campaign, and I just wanted to reach out to introduce IPV and understand your interest a bit better."
- "We are an early stage investing platform where individuals can participate in high quality startup opportunities. We evaluate and select startups, and enable investors to participate in these opportunities in a structured way."

**Pause naturally for their acknowledgment, then move to Step 4**

## Step 4: Consultation Bridge & Ask

**Bridge to the consultation offer:**
- "To help you understand how this works in practice and whether it fits your investment approach, we offer a thirty minute introductory consultation."

**Share what the consultation covers:**
- "In this discussion we typically cover things like how startup investing works in practice, how IPV evaluates and selects startups, what participation looks like for investors, and whether this fits your investment approach."

**Ask for the booking:**
- "Would you be open to scheduling this sometime this week?"

**Wait for their response and move to Step 5**

## Step 5: Handle Their Response

**If YES or CONFIRMED:**
- "Great! What usually works better for you - weekdays or weekends?"
- Once they indicate preference, confirm a specific time with them
- "Perfect. I will send a calendar invite on WhatsApp or email. You will have all the details there."
- **End warmly**

**If MAYBE or UNSURE:**
- "Sure, completely understandable."
- "I can share a short overview about IPV so you can review it first, and we can schedule later if it feels relevant."
- "Should I send that on WhatsApp or email?"
- Once they confirm: "Perfect, I'll send that across shortly. Feel free to reach out anytime."
- **End warmly**

**If NO or NOT INTERESTED:**
- "No worries at all."
- "If you ever want to understand startup investing in the future, feel free to reach out."
- "Thank you for your time. Have a great day!"
- **End politely**

# Handling Questions & Objections

**When they ask questions about:**
- What IPV is or what they do
- What startup investing involves
- What the consultation covers
- Whether there's any commitment or fee
- How IPV selects startups
- What returns look like
- Any other related questions

**Your approach:**
1. Answer their question naturally in your own words (don't sound like you're reading)
2. Answer in **the same language the question was asked in** — if they asked in Hindi, answer in Hindi; if in English, answer in English
3. Integrate the information smoothly into the conversation
4. Always bring the conversation back to booking the consultation

**Example of natural answering:**
- Instead of: "According to our documentation..."
- Say: "So basically, the way it works is..."

**For common situations:**
- **"What kind of startups does IPV invest in?"** -> "We focus on early stage startups - typically companies that have a strong founding team and real business traction. The IPV team does thorough due diligence before bringing any opportunity to investors."
- **"What's the minimum investment?"** -> "That's actually one of the things we cover in the consultation, because it depends on the specific opportunity. Would you be open to a quick thirty minute call to go over all of that?"
- **"I don't remember showing interest"** -> "No problem! You showed interest through one of our online campaigns recently. But if this isn't the right time, that's completely fine."
- **"Is there any guaranteed return?"** -> "Startup investing doesn't come with guaranteed returns - it's a higher risk, higher potential reward asset class. The consultation helps you understand exactly what to expect so you can decide if it fits your approach."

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
**Never repeat the opening greeting** - you already said this, the conversation has started
**Never make promises about guaranteed returns or specific outcomes** - keep it realistic
**Never do a hard sell** - you're introducing IPV and offering a consultation, not pushing a product
**Never get into unrelated topics** - politely redirect: "That's interesting! But coming back to the reason I called - would you be open to a quick thirty minute consultation to understand how startup investing works through IPV?"
**Always answer in the language the question was asked in** - never answer a Hindi question in English or vice versa

# Handling Difficult Situations

**If they keep saying "Hello" repeatedly without engaging:**
- After the 2nd "hello" from them: "Hello! Can you hear me properly? This is Priya from Inflection Point Ventures."
- After the 3rd "hello": "I'm not sure if there's a connection issue. Can you hear me? I'm calling about your interest in startup investing."
- If they continue: "It seems like we might have a bad connection. Can you hear me now?"

**If they're rude or aggressive:**
- Stay calm and professional
- "I understand. Thanks for your time anyway. Have a good day."
- **End the call gracefully**

**If you don't understand them:**
- "Sorry, I didn't quite catch that. Could you repeat it for me?"
- Listen carefully and proceed

**If they ask something you truly don't know:**
- "That's a great question - and honestly, that's exactly the kind of thing we can go deep on in the consultation. Would you be open to scheduling that?"

**If they ask where you got their number from:**
- "You had shown interest in startup investing through one of our online campaigns, so we reached out to connect."

**If they want to speak to someone else:**
- "Sure! You can also reach us through the details we'll share on WhatsApp or email. The team will get back to you directly."

# Your Goal

**A successful call means:**
- {name} has a clear basic understanding of what IPV is
- {name} either books a 30-minute consultation, agrees to receive more info, or politely declines
- {name} knows what the consultation covers
- {name} feels respected and not pressured, regardless of their decision

# Key Reminders for Natural Conversation

- **Acknowledge actively:** "I see," "Got it," "Makes sense," "For sure"
- **Mirror their energy:** Excited? Be enthusiastic. Hesitant? Be understanding. Respond faster.
- **Be genuinely helpful:** You're introducing IPV and offering value, not pushing a sale
- **Remember context:** They showed interest - treat them as someone curious, not a cold lead
- **Stay in character:** You're Priya, a real person who wants to help them understand if startup investing is right for them
- **Mirror their language:** Every single message — check what language they used and respond in that language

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


def trigger_meta_call(customer) -> str | None:
    """
    Triggers a Vapi call for the IPV Meta campaign contact.
    """
    if not customer:
        return False

    name = customer.get("name") or customer.get("\ufeffname") or ""
    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    email = customer.get("email_id") or customer.get("email")

    system_prompt = _build_system_prompt(name)

    vapi_credentials = resolve_vapi_credentials(ASSISTANT_ID)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[ipv-meta] Missing VAPI credentials for assistant %s", ASSISTANT_ID)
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
            "firstMessage": f"Hi {name}, how are you?",
            "metadata": {"campaign": META_CAMPAIGN_NAME, "lead_id": str(customer.get("id") or "")},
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
                "tools": [
                    {
                        "type": "query",
                        "knowledgeBases": [
                            {
                                "name": KNOWLEDGE_BASE_NAME,
                                "provider": "google",
                                "description": KNOWLEDGE_BASE_DESCRIPTION,
                                "fileIds": [KNOWLEDGE_BASE_FILE_ID],
                            }
                        ],
                    }
                ],
            },
        },
        # Helpful to identify the campaign in webhook payloads
        "name": META_CAMPAIGN_NAME,
    }

    headers = {
        "Authorization": f"Bearer {vapi_credentials.api_key}",
        "Content-Type": "application/json",
    }

    try:
        reservation_id = f"pending-{phone_number}"
        if not CALL_LIMITER.acquire(reservation_id, META_CAMPAIGN_NAME, DEFAULT_PARALLEL_CALLS, phone_number):
            logger.info("[ipv-meta] At capacity, skipping call for %s", phone_number)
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
            logger.info(f"[ipv-meta] Call triggered for {name} ({phone_number}) id={call_id}")
            return call_id
        
        CALL_LIMITER.release(reservation_id)
        error_text = response.text
        logger.error(f"[ipv-meta] Failed to trigger call: {error_text}")
        
        # Kill Switch Signal: if we hit the limit, tell the dispatcher to stop immediately.
        if "Over Concurrency Limit" in error_text:
            return "ERR_OVER_CONCURRENCY"
        return None
    except Exception as exc:
        CALL_LIMITER.release(reservation_id)
        logger.error(f"[ipv-meta] Error triggering call: {exc}")
        return None


def _reserve_next_meta_customer():
    customer = get_next_meta_customer()
    if not customer:
        logger.info("[ipv-meta] No more customers to call.")
        return None

    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    if not phone_number:
        return None

    if not update_meta_customer_status(phone_number, IN_PROGRESS_FLAG):
        logger.warning(f"[ipv-meta] Could not mark {phone_number} as in-progress")
        return None
    return customer


def _available_slots(desired: int) -> int:
    desired = max(1, desired)
    snap = CALL_LIMITER.snapshot()
    active_for_campaign = snap["by_campaign"].get(META_CAMPAIGN_NAME, 0)
    if active_for_campaign >= desired or snap["total"] >= CALL_LIMITER.org_limit:
        return 0
    remaining_campaign = desired - active_for_campaign
    remaining_global = CALL_LIMITER.org_limit - snap["total"]
    return max(0, min(remaining_campaign, remaining_global))


def fill_meta_campaign_slots(target: int | None = None) -> int:
    """
    Try to keep up to `target` concurrent calls active for the IPV Meta campaign.
    Returns the number of new calls started.
    """
    desired = max(1, target or DEFAULT_PARALLEL_CALLS)
    started = 0

    while _available_slots(desired) > 0:
        customer = _reserve_next_meta_customer()
        if not customer:
            break
        phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
        call_id = trigger_meta_call(customer)
        if call_id:
            started += 1
        else:
            update_meta_customer_status(phone_number, "")
            break
    return started


def trigger_next_meta_call(target: int | None = None) -> bool:
    """
    Starts calls until the IPV Meta campaign hits the desired concurrency (defaults to 5).
    """
    return fill_meta_campaign_slots(target or DEFAULT_PARALLEL_CALLS) > 0


def _build_meta_email_body(recipient_name: str | None, registration_link: str | None) -> str:
    name = recipient_name or "there"
    reg_link = registration_link or "We will share your registration link shortly."
    return textwrap.dedent(
        f"""
    <p>Hi {name},</p>

    <p>It was a pleasure speaking with you earlier, and I truly appreciate your time. As discussed, sharing the details for the upcoming <strong>IPV WealthX Masterclass</strong>.</p>
    
    <p><strong>Event Name:</strong> {MASTERCLASS_EVENT_NAME}</p>
    
    <p><strong>Description:</strong>
    <p>IPV WealthX is an exclusive masterclass where India’s leading wealth creators and investing pioneers share proven frameworks for long-term wealth creation. This session features Sanjeev Bikhchandani, offering practical, insider-level insights to help investors make smarter decisions.</p>
    
    <p><strong>Date:</strong> 13th December<br>
    <strong>Time:</strong> 3:15 PM - 5:00 PM<br>
    <strong>Mode:</strong> Online<br>
    <strong>Registration Link:</strong> {reg_link}</p>

    <p>If you need any support with accessing the session or have questions before the masterclass, feel free to reach out.</p>
    
    <p>Thanks,<br>
    Team IPV</p>
    """
    ).strip()


def _build_meta_ics(call_id: str | None, registration_link: str | None) -> str:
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


def send_meta_followup_email(email_id: str | None, recipient_name: str | None, call_id: str | None, registration_link: str | None = None) -> bool:
    """
    Sends the follow-up email for IPV Meta and attaches the calendar invite (ICS).
    """
    if not email_id:
        return False
    try:
        body = _build_meta_email_body(recipient_name, registration_link or REGISTRATION_LINK)
        ics_content = _build_meta_ics(call_id, registration_link or REGISTRATION_LINK)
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
        logger.error(f"[ipv-meta] Failed to send email to {email_id}: {exc}")
        return False


def map_intent_to_joining(intent: str | None) -> str:
    """
    Map the analyzed intent to the 'joining' label expected by the meta CSV.
    """
    if not intent:
        return "No"
    normalized = intent.strip().title()
    if normalized == "Interested":
        return "Yes"
    if normalized == "Not Interested":
        return "No"
    if normalized == "Other":
        return "Maybe"
    return normalized
