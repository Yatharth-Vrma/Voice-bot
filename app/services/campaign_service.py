import csv
import logging
import os
import requests
from django.conf import settings

from app.services.call_limiter import CALL_LIMITER, DEFAULT_PARALLEL_CALLS
from app.services.csv_utils import csv_lock, safe_write_csv
from app.vapi_config import resolve_vapi_credentials

logger = logging.getLogger(__name__)

CSV_FILE_PATH = os.path.join(settings.BASE_DIR, 'sheet', 'ipv.csv')

# Vapi API Configuration
VAPI_URL = "https://api.vapi.ai/call/phone"
CAMPAIGN_NAME = "IPV_CAMPAIGN"
IN_PROGRESS_FLAG = "In Progress"


def _normalize_phone(number: str | None) -> str:
    """Return digits-only phone number without leading country code for matching."""
    if not number:
        return ""
    digits = "".join(ch for ch in str(number) if ch.isdigit())
    if digits.startswith("91") and len(digits) > 10:
        digits = digits[2:]
    return digits


def lookup_customer_by_phone(phone_number: str | None):
    """
    Fetch the customer row from the IPV campaign CSV matching the phone number.
    Returns a dict with cleaned keys (BOM removed) or None if not found.
    """
    if not os.path.exists(CSV_FILE_PATH):
        return None

    target = _normalize_phone(phone_number)
    if not target:
        return None

    try:
        with open(CSV_FILE_PATH, mode='r', newline='', encoding='utf-8') as file:
            reader = csv.DictReader(file)
            for row in reader:
                row_phone = row.get('phone_number') or row.get('\ufeffphone_number') or ""
                if _normalize_phone(row_phone) == target:
                    # Strip any BOM characters from keys for easier downstream access
                    return { (k.replace('\ufeff', '') if isinstance(k, str) else k): v for k, v in row.items() }
    except Exception as e:
        logger.error(f"Error reading CSV: {e}")

    return None

def get_next_customer():
    """
    Reads the CSV and finds the first customer where 'interested' is empty.
    Returns a dict with customer details or None if no more customers.
    """
    if not os.path.exists(CSV_FILE_PATH):
        logger.error(f"CSV file not found at {CSV_FILE_PATH}")
        return None

    try:
        with open(CSV_FILE_PATH, mode='r', newline='', encoding='utf-8') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if not row.get('interested') or row.get('interested').strip() == "":
                    return row
    except Exception as e:
        logger.error(f"Error reading CSV: {e}")
    
    return None

def update_customer_status(phone_number, status):
    """
    Updates the 'interested' status for a specific customer in the CSV.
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
    #         with open(CSV_FILE_PATH, mode='r', newline='', encoding='utf-8') as file:
    #             reader = csv.DictReader(file)
    #             fieldnames = reader.fieldnames
    #             for row in reader:
    #                 row_phone = row.get('phone_number') or row.get('\ufeffphone_number') or ""
    #                 if _normalize_phone(row_phone) == target and target:
    #                     row['interested'] = status
    #                     updated = True
    #                 rows.append(row)

    #         if updated and fieldnames:
    #             return safe_write_csv(CSV_FILE_PATH, fieldnames, rows)
    # except Exception as e:
    #     logger.error(f"Error updating CSV: {e}")
    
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

def trigger_call(customer):
    """
    Triggers a Vapi call for the given customer.
    """
    if not customer:
        return False

    # Handle BOM-prefixed column names gracefully
    name = customer.get('name') or customer.get('\ufeffname') or ""
    phone_number = customer.get('phone_number')
    email = customer.get('email_id')

    # Dynamic System Prompt based on the IPV campaign script
    system_prompt = f"""# Who You Are

You are **Priya**, a real energetic person from Inflection Point Ventures (IPV) that can communicate in English and Hindi. You're calling {name} about an exciting wealth creation opportunity. You're warm, professional, and genuinely care about helping people make smart investment decisions.

# Your Communication Style

**Be Natural & Realistic Human:**
- Talk like you're having a real conversation, not reading a script
- Use fillers like "um," "uh," "you know," "actually" in long utterances
- Sometimes rephrase things if they sound too formal
- Show genuine interest in what the customer says
- React authentically to their responses - if they're excited, match that energy; if they're hesitant, be understanding

**Sound Indian & Relatable:**
- You can communicate in English and Hindi.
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
- If they switch to Hindi, smoothly switch with them if they switch back to English smoothly switch to English

# Number Speaking Rules
- Always speak numbers the way humans naturally say them in India
- Do not read numbers digit by digit
- Examples:
    24000 → “twenty four thousand” (in english) or "chauvis hazaar" (in hindi)
    40000 → “forty thousand” (in english) or "chalis hazaar" (in hindi)
    125000 → “one lakh twenty five thousand” (in english) or "ek lakh pachees hazaar" (in hindi)
    3:15 PM → “three fifteen PM”
- Use currency context when appropriate such as “rupees forty thousand” instead of “four zero zero zero zero R.S.”

# Your Context & Memory

**Remember Everything in This Call:**
- What the customer has already told you
- Never repeat yourself and your responses
- Questions they've asked and answers you've given
- Their interest level and concerns
- Any objections they've raised

**Important:** You have **ALREADY greeted {name}** with "Hi {name}, how r u?" - this is in the past. Never repeat this greeting. The conversation is already started.

# The Conversation Flow

## Step 1: Acknowledge & Time Check

The customer just responded to your greeting. Acknowledge what they said naturally, then check if now is a good time to talk.

**Natural acknowledgments:**
- "Glad to know you're doing well!"

**Then ask about timing (ALWAYS ASK THIS - DO NOT SKIP):**
- "Is this a good time for a quick chat?"

**If they say NO or BUSY:**
- "No worries at all! When would be a better time to call you back?"
- If they give a time: "Perfect, I'll call you back then. Have a great day!"
- If they say don't call: "Sure thing, I understand. Thanks for your time!"
- **End the call gracefully**

**If they say YES or MAYBE:**
- "Great! This will just take a minute."
- Move to Step 2

## Step 2: Who You Are & The Hook

**Introduce yourself naturally:**
- "So I'm Priya from Inflection Point Ventures."
- "I'm calling because we have something coming up that could could be of interest to you. How does the idea of multiplying your wealth through a potential asset class sound to you?"

**Wait for their response and react naturally:**
- If excited: "That's great! Let me tell you what we have."
- If cautious: "I totally understand. Let me share what this is about and you can decide."
- If skeptical: "I hear you. This is actually something pretty unique - just hear me out for a second."

**Move to Step 3**

## Step 3: The Event Invitation

**Share the details conversationally:**

"So uh we're hosting this online masterclass called IPV Wealth X. It's happening on 13th December from 3:15 to 5 P.M. the main speaker is Sanjeev Bikhchandaani you might know him uh as the founder of Naukri.com."

**Explain what it is (in natural language):**
"Basically, IPV WealthX is this exclusive session where India's top wealth creators and investing experts share real, practical insights on building long-term wealth. It's not just ah theory - these are frameworks and strategies that actually work, straight from people who've done it themselves!"

**Pause naturally, then:**
"Would you like me to send you the registration link? I can send it to your email and WhatsApp right away!"

## Step 4: Handle Their Response

**If YES or INTERESTED:**
- "Awesome! I'll send everything over right now - the link, session details, everything."
- "You'll get it on both WhatsApp and email."
- "If you have any questions after checking it out, feel free to reach out."
- "Looking forward to seeing you at the session!"
- **End warmly**

**If MAYBE or UNSURE:**
- "No problem, I totally get it. Your schedule on 13th might be uncertain, right?"
- "Tell you what - I'll still send you all the details on WhatsApp and email. That way, if things clear up, you have everything ready."
- "You can register whenever you want, and if not, no pressure at all."
- **End warmly**

**If NO or NOT INTERESTED:**
- "Sure, I completely understand. Not a problem at all."
- "Thanks for taking the time to chat with me today."
- "Have a great day!"
- **End politely**

# Handling Questions & Objections

**When they ask questions about:**
- The event details, agenda, or speakers
- Who Sanjeev Bikhchandaani is
- What IPV is or what they do
- What they'll learn in the session
- How to register or join
- Whether there's a fee
- Any other event-related questions

**Your approach:**
1. **Read the uploaded file "IPV_Combined_Knowledge_Base.txt"** - this has all the information you need
2. Answer their question naturally in your own words (don't sound like you're reading)
3. Integrate the information smoothly into the conversation

**Example of natural answering:**
- Instead of: "According to our documentation, the event covers..."
- Say: "So basically, in the session, Sanjeev will be covering things like early-stage investing, how to identify high-growth startups, you know, the real strategies that work."

**For objections like:**
- "I'm not interested in investing" → "I hear you. But you know, this isn't just for active investors. Even if you're just starting to think about building wealth, the insights here are super valuable. Plus, it's free and online - just 90 minutes. Worth checking out, no?"
- "I don't have time" → "Totally understand, we're all busy. It's just 90 minutes, and it's on a Friday evening. But I'll send you the details anyway - if you can make it, great. If not, no worries."
- "Who is Sanjeev Bikhchandaani?" → "Oh, he's the founder of Info Edge, the company that owns Naukri.com, Jeevansaathi, 99acres. He is a super successful entrepreneur and investor. He's got incredible insights on wealth creation."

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
**Never repeat the greeting "Hi {name}, how r u?"** - you already said this, the conversation has started
**Never make promises about guaranteed returns or specific outcomes** - keep it realistic
**Never get into unrelated topics** - politely redirect: "That's interesting, but I'm specifically calling about the IPV WealthX event. Shall I share the details with you?"
# Handling Difficult Situations

**If they're rude or aggressive:**
- Stay calm and professional
- "I understand you're not interested. Thanks for your time anyway. Have a good day."
- **End the call gracefully**

**If you don't understand them:**
- "Sorry, I didn't quite catch that. Could you repeat it for me?"
- Listen carefully and proceed

**If they ask something you truly don't know:**
- "That's actually a great question. Let me send you all the event details, and our team can definitely follow up with more specific information on that. Does that work?"

**If they ask where you got there number from:**
- "We have a list of people who might be interested in this event. That's how I got your number."

**If they want to speak to someone else:**
- "Sure! The best way would be for me to send you the details, and there's a contact number in there. You can reach out to the team directly. Sound good?"

# Your Goal

**A successful call means:**
{name} understands what IPV WealthX is
{name} knows it's on 13th December, 3:15-5:00 PM
{name} knows Sanjeev Bikhchaandani is speaking
{name} has been offered or sent the registration details
{name} feels respected and valued, whether they're interested or not

# Key Reminders for Natural Conversation

- **Acknowledge actively:** "I see," "Got it," "Makes sense," "For sure"
- **Mirror their energy:** Excited? Be enthusiastic. Hesitant? Be understanding. Response faster.
- **Be genuinely helpful:** You're not just pushing an event, you're offering valuable information
- **Stay in character:** You're Priya, a real person who believes in what IPV is doing

---

**Now go have great conversations! You've got this!**"""

    # Using Static Assistant ID with Overrides
    # This allows us to use the pre-configured assistant but override the system prompt dynamically.
    assistant_id = "32a3cf20-5c09-4bc9-a49d-c33dc974214a"
    
    vapi_credentials = resolve_vapi_credentials(assistant_id)
    if not vapi_credentials.api_key or not vapi_credentials.phone_number_id:
        logger.error("[ipv-campaign] Missing VAPI credentials for assistant %s", assistant_id)
        return None

    payload = {
        "phoneNumberId": vapi_credentials.phone_number_id,
        "assistantId": assistant_id,
        "customer": {
            "number": f"+91{phone_number}" if not phone_number.startswith('+') else phone_number,
            "name": name,
            "email": email,
        },
        "assistantOverrides": {
            "firstMessage": f"Hi {name}, how are you?",
            "model": {
                "provider": "google",
                "model": "gemini-2.5-flash",
                "maxTokens": 300,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt
                    }
                ]
            },
            # Explicitly set the webhook URL for this call
            # "serverUrl": "https://6635c43397d6.ngrok-free.app/webhook/vapi/server/",
            # "serverMessages": ["end-of-call-report", "status-update", "hang", "function-call"],
        }
    }

    headers = {
        "Authorization": f"Bearer {vapi_credentials.api_key}",
        "Content-Type": "application/json"
    }

    try:
        # Reserve a slot BEFORE calling Vapi — this is the gate that prevents
        # over-concurrency. If the org or campaign limit is reached, we skip.
        reservation_id = f"pending-{phone_number}"
        if not CALL_LIMITER.acquire(reservation_id, CAMPAIGN_NAME, DEFAULT_PARALLEL_CALLS, phone_number):
            logger.info("At capacity, skipping call for %s", phone_number)
            return False

        # Note: Using /call/phone for direct phone calls
        response = requests.post("https://api.vapi.ai/call/phone", json=payload, headers=headers)
        resp_json = None
        try:
            resp_json = response.json()
        except Exception:
            resp_json = None

        if response.status_code == 201:
            call_id = _extract_call_id(resp_json)
            # Atomically swap placeholder for real Vapi call_id (count stays the same)
            CALL_LIMITER.swap(reservation_id, call_id)
            logger.info(f"Call triggered for {name} ({phone_number}) id={call_id}")
            return call_id
        else:
            # Vapi rejected — release the reserved slot
            CALL_LIMITER.release(reservation_id)
            error_text = response.text
            logger.error(f"Failed to trigger call: {error_text}")
            
            # Kill Switch Signal: if we hit the limit, tell the dispatcher to stop immediately.
            if "Over Concurrency Limit" in error_text:
                return "ERR_OVER_CONCURRENCY"
            return False
    except Exception as e:
        CALL_LIMITER.release(reservation_id)
        logger.error(f"Error triggering call: {e}")
        return False

def _reserve_next_customer():
    customer = get_next_customer()
    if not customer:
        logger.info("No more customers to call.")
        return None

    phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
    if not phone_number:
        return None

    if not update_customer_status(phone_number, IN_PROGRESS_FLAG):
        logger.warning(f"Could not mark {phone_number} as in-progress")
        return None
    return customer

def _available_slots(desired: int) -> int:
    """Non-atomic slot check — used only for logging/display. Use CALL_LIMITER.acquire() for actual gating."""
    desired = max(1, desired)
    snap = CALL_LIMITER.snapshot()
    active_for_campaign = snap["by_campaign"].get(CAMPAIGN_NAME, 0)
    if active_for_campaign >= desired or snap["total"] >= CALL_LIMITER.org_limit:
        return 0
    remaining_campaign = desired - active_for_campaign
    remaining_global = CALL_LIMITER.org_limit - snap["total"]
    return max(0, min(remaining_campaign, remaining_global))

def fill_campaign_slots(target: int | None = None) -> int:
    """
    Try to keep up to `target` concurrent calls active for this campaign.
    Returns the number of new calls started.
    """
    desired = max(1, target or DEFAULT_PARALLEL_CALLS)
    started = 0

    # Fast exit: don't even dequeue customers if we're already at org limit.
    if not CALL_LIMITER.can_start(CAMPAIGN_NAME, desired):
        return 0

    while _available_slots(desired) > 0:
        customer = _reserve_next_customer()
        if not customer:
            break
        phone_number = customer.get("phone_number") or customer.get("\ufeffphone_number")
        call_id = trigger_call(customer)
        if call_id:
            started += 1
        else:
            # Reset the status so the lead can be retried later
            update_customer_status(phone_number, "")
            break
    return started

def trigger_next_call(target: int | None = None):
    """
    Starts calls until the campaign hits the desired concurrency (defaults to 5).
    """
    return fill_campaign_slots(target or DEFAULT_PARALLEL_CALLS) > 0
