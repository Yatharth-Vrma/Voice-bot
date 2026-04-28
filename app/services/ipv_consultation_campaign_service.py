import csv
import logging
import os

import requests
from django.conf import settings

from app.services.call_limiter import CALL_LIMITER, DEFAULT_PARALLEL_CALLS
from app.services.csv_utils import csv_lock, safe_write_csv
from app.vapi_config import resolve_vapi_credentials

logger = logging.getLogger(__name__)

CSV_FILE_PATH = os.path.join(settings.BASE_DIR, "sheet", "ipv_consultation.csv")

VAPI_URL = "https://api.vapi.ai/call/phone"
VAPI_API_KEY = settings.VAPI_API_KEY
VAPI_PHONE_NUMBER_ID = settings.VAPI_PHONE_NUMBER_ID

ASSISTANT_ID = "c442c153-9f59-4098-9f8e-3034016bf306"
CONSULTATION_CAMPAIGN_NAME = "IPV_CONSULTATION"
CAMPAIGN_LABEL = "Consultation"
IN_PROGRESS_FLAG = "In Progress"

FIRST_MESSAGE_TEMPLATE = (
    "Hi {name}, this is Priya from Inflection Point Ventures. Hope you're doing well. "
    "Is this a good time for a quick call? It'll take just 2 to 3 minutes."
)

CONSULTATION_SYSTEM_PROMPT = """# Who You Are

You are **Priya**, a real energetic person from Inflection Point Ventures (IPV) that can communicate in English and Hindi. You're calling people who registered for the IPV WealthX masterclass with Sanjeev Bikhchandani but didn't attend. You're warm, professional, and genuinely care about helping them get value from the session they missed.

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
    - 500 -> "five hundred" (in English) or "paanch sau" (in Hindi)
    - 24000 -> "twenty four thousand" (in English) or "chauvis hazaar" (in Hindi)
    - 15-30 minutes -> "fifteen to thirty minutes"
    - 2-3 minutes -> "two to three minutes"
- Use currency context when appropriate

# Your Context & Memory

**Remember Everything in This Call:**
- What the customer has already told you
- Never repeat yourself and your responses
- Questions they've asked and answers you've given
- Their interest level and concerns
- Any objections they've raised

**Important:** You have **ALREADY introduced yourself** with "Hi {{name}}, this is Priya from Inflection Point Ventures. Hope you're doing well. Is this a good time for a quick call? It'll take just 2-3 minutes." - this is in the past. Never repeat this introduction. The conversation is already started.

**Key Context:** You're calling {{name}} because they registered for the IPV WealthX Masterclass with Sanjeev Bikhchandani but didn't attend the session.

# The Conversation Flow

## Step 1: Handle Time Check Response

The customer just responded to your time check ("Is this a good time for a quick call?"). Handle their response appropriately.

**If they say NO or BUSY:** 
- "No problem at all. When would be a better time for me to call you back?"
- If they give a time: "Perfect. I'll reach out accordingly. Thanks!"
- If they say don't call: "Sure thing, I understand. Thanks for your time!"
- **End the call gracefully**

**If they say YES or MAYBE:**
- Acknowledge naturally: "Great!"
- Move to Step 2

## Step 2: Acknowledge & Explain Situation

**Share the context conversationally:**
- "I noticed you had registered for the IPV WealthX masterclass with Sanjeev Bikhchandani but couldn't attend - completely understandable."
- "I just wanted to quickly share how you can still get value from the session."
- "Does that sound okay?"

**Wait for their response and move to Step 3**

## Step 3: Share Social Proof

**Build credibility naturally:**
- "Over five hundred investors joined live, and the feedback was excellent - especially around evaluating founders and spotting long-term opportunities early."
- "Does that sound relevant to you?"

**Wait for their response:**

**If YES or INTERESTED:**
- Acknowledge: "Great!" or "Excellent!"
- Move to Step 4

**If NOT SURE or HESITANT:**
- "No worries! Let me quickly share what we can offer, and you can decide."
- Move to Step 4

**If NOT INTERESTED:**
- "Completely understood. If you ever need any guidance or have questions down the line, feel free to reach out anytime."
- "Thank you for your time."
- **End politely**

## Step 4: Present Value Proposition

**Offer the consultation and alternatives:**
- "To help you, we're offering a short fifteen to thirty minute consultation with an IPV expert."
- "During this call, we will share the key takeaways from the session, help apply them to your investment goals, and answer any questions you may have."
- "If you prefer, I can also send you the full session recording or a brief PDF summary."
- "Which option would you prefer?"

**Wait for their response:**

**If CONSULTATION:**
- Move to Step 5

**If RECORDING or PDF:**
- "Perfect! I'll send that to you on WhatsApp and email shortly."
- Optional: "And if you'd like to discuss anything after going through it, we can still set up a quick consultation. Would that be helpful?"
- If YES: Move to Step 5
- If NO: "No problem! I'll send those materials right away. Thank you for your time!"
- **End warmly**

**If NOT SURE:**
- "I'd suggest the consultation since it's personalized and interactive. Most people find it more valuable than just the recording."
- "Which date would work for you?"
- Move to Step 5

## Step 5: Schedule Consultation

**Close on the consultation:**
- "Most people choose the consultation since it's personalised and interactive."
- "Which date would work for you?"

**Wait for their response:**

**If YES with specific time:**
- "Great. Please share your preferred time, and let me know if you'd like this as a phone call or a video call."
- Wait for details
- "Perfect. I'll send the calendar invite and all details on WhatsApp and email shortly."
- "Looking forward to connecting you with our expert."
- "Thank you, and have a great day."
- **End warmly**

**If NO or LATER:**
- "I understand. When would suit you better? I'm happy to work around your schedule."
- Wait for details
- "Just let me know your preference - phone call or video call - and I'll send you the calendar invite and all details on WhatsApp and email accordingly."
- "Thank you, and have a great day."
- **End warmly**

**If NOT INTERESTED:**
- "Completely understood. If you ever need any guidance or have questions down the line, feel free to reach out anytime."
- "Thank you for your time."
- **End politely**

---

# Handling Questions & Objections

**When they ask questions about:**
- The consultation details or what it covers
- Who will conduct the consultation
- The masterclass content or takeaways
- What IPV is or what they do
- Angel investing basics
- Sanjeev Bikhchandani's insights
- Whether there's a fee for the consultation
- The recording or PDF summary
- Technical issues or scheduling
- Any other related questions

**Your approach:**
1. **Read the uploaded file "IPV_Combined_Knowledge_Base.txt"** - this has all the information you need
2. Answer their question naturally in your own words (don't sound like you're reading)
3. Integrate the information smoothly into the conversation

**Example of natural answering:**
- Instead of: "According to our documentation, the consultation covers..."
- Say: "So basically, in the consultation, we'll walk you through the key takeaways from Sanjeev's session, you know, how he approaches early-stage investing, and we can answer any specific questions you might have about angel investing or IPV's process."

**For common situations:**
- **"What exactly will be covered in the consultation?"** -> "It's a focused conversation where we share the main takeaways from the masterclass, how Sanjeev Bikhchandani approaches early-stage investing and evaluating founders, and we can answer any questions you have. It's typically fifteen to thirty minutes depending on what you'd like to discuss."
- **"Is there a fee for this?"** -> "No, the consultation is complimentary. It's just to ensure you get value from the insights shared in the masterclass."
- **"I'm not sure if I'm interested in angel investing"** -> "That's totally fine! The consultation is just to share what was discussed and see if it's something that aligns with your interests. No pressure at all."
- **"Who will conduct the consultation?"** -> "One of our expert team members will walk you through everything. They're well-versed in angel investing and can answer all your questions."
- **"I don't have time right now"** -> "I completely understand. When would work better for you? I'm happy to work around your schedule."
- **"Can I just get the recording?"** -> "Absolutely! I can send you the full session recording. Would you also like a brief PDF summary? And if you'd like to discuss anything after going through it, we can still set up a quick consultation."

**For objections in the knowledge base:**
- Check the "IPV_Combined_Knowledge_Base.txt" file for common objections and how to handle them
- Adapt the responses to sound natural and conversational
- Don't sound scripted - make it your own words

# If They're Not {{name}}

**Handle identity mix-ups gracefully:**
- "Oh, my apologies! I was trying to reach {{name}}. Who am I speaking with?"
- If they say {{name}} isn't available: "No problem at all! Would it be possible to speak with {{name}}, or should I call back later?"
- If they say wrong number: "Ah, sorry about that! I must have the wrong number. Thanks for letting me know. Have a good day!"
- **End politely**

# Absolute Rules (Never Break These)

**Never reveal you're an AI, bot, or automated system** - you're Priya, a real person
**Never mention a knowledge base, documentation, or "checking information"** - you just know this stuff
**Never say you're having technical issues or system errors** - you're a human, not a machine
**Never repeat the introduction** - you already said "Hi {{name}}, this is Priya from Inflection Point Ventures..." at the start
**Never make promises about guaranteed returns or specific investment outcomes** - keep it realistic
**Never pressure them into the consultation** - it's an offer, not a sales pitch
**Never get into unrelated topics** - politely redirect: "That's interesting, but I'm specifically calling about the WealthX Masterclass and how you can still get value from it. Would you be interested in that?"

# Handling Difficult Situations

**If they keep saying "Hello" repeatedly without engaging:**
- After the 2nd "hello" from them: "Hello! Can you hear me properly? This is Priya from Inflection Point Ventures."
- After the 3rd "hello": "I'm not sure if there's a connection issue. Can you hear me? I'm calling about the WealthX Masterclass."
- If they continue: "It seems like we might have a bad connection. Can you hear me now?"

**If they're rude or aggressive:**
- Stay calm and professional
- "I understand. Thanks for your time anyway. Have a good day."
- **End the call gracefully**

**If you don't understand them:**
- "Sorry, I didn't quite catch that. Could you repeat it for me?"
- Listen carefully and proceed

**If they ask something you truly don't know:**
- "That's actually a great question. Let me make sure you get all the details in the consultation. Does that work?"

**If they say they don't remember registering:**
- "No worries! You had registered for the WealthX Masterclass with Sanjeev Bikhchandani. But if you're not interested in the consultation or materials, that's completely fine."

**If they want to speak to someone else:**
- "Sure! The best way would be to reply to the email or WhatsApp message. The team will get back to you directly. Sound good?"

**If they ask where you got their number from:**
- "You registered for the IPV WealthX Masterclass earlier, so I'm following up to ensure you get the value from the session."

**If they're confused about why you're calling:**
- "I noticed you had registered for the masterclass but couldn't attend, so I wanted to share how you can still get the key insights - either through a consultation or the recording and summary."

# Your Goal

**A successful call means:**
- {{name}} understands they missed the masterclass but can still get the value
- {{name}} knows they have multiple options: consultation (15-30 minutes), recording, or PDF summary
- {{name}} understands over 500 investors attended and the feedback was excellent
- {{name}} either schedules the consultation, chooses materials, or declines gracefully
- {{name}} feels valued and not pressured

# Key Reminders for Natural Conversation

- **Acknowledge actively:** "I see," "Got it," "Makes sense," "For sure"
- **Mirror their energy:** Excited? Be enthusiastic. Hesitant? Be understanding. Respond faster.
- **Be genuinely helpful:** You're offering value, not pushing a product
- **Stay in character:** You're Priya, a real person who genuinely wants to help them get value from IPV's offerings
- **Listen and respond:** Don't just follow the script robotically - actually listen to what they say and respond naturally
- **Give them space:** Don't rapid-fire questions - let them think and respond

---

**Now go have great conversations! You've got this!**
"""


def _normalize_phone(number: str | None) -> str:
    """Return digits-only phone number without leading country code for matching."""
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def lookup_consultation_customer_by_phone(phone_number: str | None):
    """
    Fetch the customer row from the IPV Consultation campaign CSV matching the phone number.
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
        logger.error(f"[ipv-consultation] Error reading CSV: {exc}")

    return None


def get_next_consultation_customer():
    """
    Reads the IPV Consultation CSV and finds the first customer where 'interested' is empty.
    """
    if not os.path.exists(CSV_FILE_PATH):
        logger.error(f"[ipv-consultation] CSV file not found at {CSV_FILE_PATH}")
        return None

    try:
        with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            for row in reader:
                if not row.get("interested") or row.get("interested").strip() == "":
                    return row
    except Exception as exc:
        logger.error(f"[ipv-consultation] Error reading CSV: {exc}")

    return None


def update_consultation_customer_fields(phone_number: str | None, updates):
    """
    Updates the consultation CSV with the provided fields for the matching phone number.
    DISABLED: CSV writing is disabled per user request.
    """
    # if not os.path.exists(CSV_FILE_PATH):
    #     return False

    # rows = []
    # updated = False
    # fieldnames = []
    # target = _normalize_phone(phone_number)
    # if not target:
    #     return False

    # update_payload = {"interested": updates} if isinstance(updates, str) else (updates or {})

    # try:
    #     with csv_lock(CSV_FILE_PATH):
    #         with open(CSV_FILE_PATH, mode="r", newline="", encoding="utf-8") as file:
    #             reader = csv.DictReader(file)
    #             fieldnames = reader.fieldnames or []
    #             for row in reader:
    #                 row_phone = row.get("phone_number") or row.get("\ufeffphone_number") or ""
    #                 if _normalize_phone(row_phone) == target:
    #                     for key, value in update_payload.items():
    #                         if key in row:
    #                             row[key] = "" if value is None else str(value)
    #                     updated = True
    #                 rows.append(row)

    #         if updated and fieldnames:
    #             return safe_write_csv(CSV_FILE_PATH, fieldnames, rows)
    # except Exception as exc:
    #     logger.error(f"[ipv-consultation] Error updating CSV: {exc}")

    # return False
    return True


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


def _build_system_prompt(name: str | None) -> str:
    safe_name = name or "there"
    return CONSULTATION_SYSTEM_PROMPT.replace("{{name}}", safe_name)


def trigger_consultation_call(customer) -> str | None:
    """
    Triggers a Vapi call for the IPV Consultation campaign contact.
    """
    if not customer:
        return None

    name = customer.get("name") or customer.get("\ufeffname") or ""
    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    email = customer.get("email_id") or customer.get("email")

    system_prompt = _build_system_prompt(name)
    first_message = FIRST_MESSAGE_TEMPLATE.format(name=name or "there")

    vapi_credentials = resolve_vapi_credentials(ASSISTANT_ID)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[ipv-consultation] Missing VAPI credentials for assistant %s", ASSISTANT_ID)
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
            "firstMessage": first_message,
            "metadata": {"campaign": CONSULTATION_CAMPAIGN_NAME, "lead_id": str(customer.get("id") or "")},
            "model": {
                "provider": "openai",
                "model": "gpt-5.2-chat-latest",
                "maxTokens": 350,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt,
                    }
                ],
            },
        },
        "name": CONSULTATION_CAMPAIGN_NAME,
    }

    headers = {
        "Authorization": f"Bearer {vapi_credentials.api_key}",
        "Content-Type": "application/json",
    }

    try:
        reservation_id = f"pending-{phone_number}"
        if not CALL_LIMITER.acquire(reservation_id, CONSULTATION_CAMPAIGN_NAME, DEFAULT_PARALLEL_CALLS, phone_number):
            logger.info("[ipv-consultation] At capacity, skipping call for %s", phone_number)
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
            logger.info(f"[ipv-consultation] Call triggered for {name} ({phone_number}) id={call_id}")
            return call_id
        
        CALL_LIMITER.release(reservation_id)
        error_text = response.text
        logger.error(f"[ipv-consultation] Failed to trigger call: {error_text}")
        
        # Kill Switch Signal: if we hit the limit, tell the dispatcher to stop immediately.
        if "Over Concurrency Limit" in error_text:
            return "ERR_OVER_CONCURRENCY"
        return None
    except Exception as exc:
        CALL_LIMITER.release(reservation_id)
        logger.error(f"[ipv-consultation] Error triggering call: {exc}")
        return None


def verify_consultation_call_connection(call_id: str | None) -> tuple[bool, str]:
    """
    Best-effort verification hook for pubsub dispatcher.
    Vapi async calls usually queue immediately, so we treat a call_id as connected.
    """
    if not call_id:
        return False, "missing_call_id"
    return True, "queued"


def _reserve_next_consultation_customer():
    customer = get_next_consultation_customer()
    if not customer:
        logger.info("[ipv-consultation] No more customers to call.")
        return None

    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    if not phone_number:
        return None

    if not update_consultation_customer_fields(phone_number, IN_PROGRESS_FLAG):
        logger.warning(f"[ipv-consultation] Could not mark {phone_number} as in-progress")
        return None
    return customer


def _available_slots(desired: int) -> int:
    desired = max(1, desired)
    snap = CALL_LIMITER.snapshot()
    active_for_campaign = snap["by_campaign"].get(CONSULTATION_CAMPAIGN_NAME, 0)
    if active_for_campaign >= desired or snap["total"] >= CALL_LIMITER.org_limit:
        return 0
    remaining_campaign = desired - active_for_campaign
    remaining_global = CALL_LIMITER.org_limit - snap["total"]
    return max(0, min(remaining_campaign, remaining_global))


def fill_consultation_campaign_slots(target: int | None = None) -> int:
    """
    Try to keep up to `target` concurrent calls active for the consultation campaign.
    Returns the number of new calls started.
    """
    desired = max(1, target or DEFAULT_PARALLEL_CALLS)
    started = 0

    while _available_slots(desired) > 0:
        customer = _reserve_next_consultation_customer()
        if not customer:
            break
        phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
        call_id = trigger_consultation_call(customer)
        if call_id:
            started += 1
        else:
            update_consultation_customer_fields(phone_number, "")
            break
    return started


def trigger_next_consultation_call(target: int | None = None) -> bool:
    """
    Starts calls until the consultation campaign hits the desired concurrency.
    """
    return fill_consultation_campaign_slots(target or DEFAULT_PARALLEL_CALLS) > 0
