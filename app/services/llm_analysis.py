import logging
import json
import re
from zoneinfo import ZoneInfo

from django.conf import settings
from openai import OpenAI

logger = logging.getLogger(__name__)


IST_ZONE = ZoneInfo("Asia/Kolkata")


def _normalize_date_time(value: str | None, base_time=None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", str(value).strip())


def analyze_call_intent(transcript_text):
    """
    Analyzes the call transcript to determine the user's intent.
    Returns: "Yes", "No", or "Other"
    """
    if not transcript_text:
        return "No"

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        
        prompt = f"""
        Analyze the following call transcript between an AI agent and a customer.
        The agent is inviting the customer to an IPV event on 13 December 2025.

        Determine the customer's final decision:
        - "Yes": Customer agreed to attend this specific event.
        - "Other": Customer is not available for this event but interested in future/other events.
        - "No": Customer is not interested at all or declined everything.

        Transcript:
        {transcript_text}

        Return ONLY one word: Yes, No, or Other.
        """

        response = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": "You are a helpful assistant that classifies call transcripts."},
                {"role": "user", "content": prompt}
            ],
            reasoning_effort="medium"
        )

        intent = response.choices[0].message.content.strip()
        
        # Normalize output
        if "Yes" in intent:
            return "Yes"
        elif "Other" in intent:
            return "Other"
        else:
            return "No"

    except Exception as e:
        logger.error(f"Error in LLM analysis: {e}")
        return "No" # Default to No on error


def analyze_meta_call_intent(transcript_text: str):
    """
    Meta campaign intent classifier.
    Returns: "Interested", "Maybe", or "Not Interested"
    """
    if not transcript_text:
        return "Not Interested"

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)

        prompt = f"""
        You are classifying a call transcript for the IPV Meta Ads masterclass campaign.
        The script structure is:
        - Greet: "Hi {{name}}, how are you?" (already done)
        - Introduce: "This is Priya from Inflection Point Ventures."
        - Time check: "Do you have one quick minute?"
        - Reason: Thank them for showing interest via a social media campaign; confirm participation; tell them they'll get email/WhatsApp/calendar invite.
        - Event details: 13th December, 3:30 PM - 5:00 PM, speaker Sanjeev Bikhchandaani.
        - Confirmation question: "Will you be joining us for the session?"
        - Branching:
            * INTERESTED: They are joining; explicitly say yes/confirmed/will be there.
            * MAYBE: Unsure/busy/depends/call back; keep spot reserved.
            * NOT INTERESTED: Not attending/no interest/decline/wrong person.

        Determine the customer's final decision based ONLY on their responses.
        Return exactly one of: Interested, Maybe, Not Interested.

        Transcript:
        {transcript_text}
        """

        response = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": "You are a precise classifier for call outcomes."},
                {"role": "user", "content": prompt},
            ],
            reasoning_effort="medium",
        )

        intent = (response.choices[0].message.content or "").strip()
        intent_upper = intent.upper()
        if "NOT INTERESTED" in intent_upper:
            return "Not Interested"
        if "INTERESTED" in intent_upper:
            return "Interested"
        if "MAYBE" in intent_upper:
            return "Maybe"
        # Fallbacks for safety if it returns the old labels or common synonyms
        if "YES" in intent_upper or "CONFIRM" in intent_upper:
            return "Interested"
        if "NO" in intent_upper:
            return "Not Interested"
            
        return "Not Interested"
    except Exception as e:
        logger.error(f"Error in Meta LLM analysis: {e}")
        return "Not Interested"


def analyze_reminder_call_intent(transcript_text: str):
    """
    Reminder campaign intent classifier.
    Returns: "Interested", "Maybe", or "Not Interested"
    """
    if not transcript_text:
        return "Not Interested"

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)

        prompt = f"""
        You are classifying a call transcript for the IPV Reminder campaign.
        The script is:
        - Greeting already happened: "Hi {{name}}, hope you're doing well."
        - Acknowledge and introduce: "This is Priya from Inflection Point Ventures."
        - Time check: "Is this a good time to speak?" / "Do you have one quick minute?"
        - Reminder: Tomorrow's IPV WealthX Masterclass, 13th December at 3:15 PM IST with Sanjeev Bikhchandani (Padma Shri, Co-Founder Info Edge) and moderated by Mitesh Shah (Partner Physis Capital, Co-Founder IPV).
        - Ask: "Will you be able to join us tomorrow?"
        - Outcomes:
            * INTERESTED: They say they will attend/confirmed.
            * MAYBE: Hesitant, might join, busy, asks to resend link, wants flexibility.
            * NOT INTERESTED: Says cannot attend, not interested, requests no follow-up.

        Determine the customer's final decision based ONLY on their responses.
        Return exactly one of: Interested, Maybe, Not Interested.

        Transcript:
        {transcript_text}
        """

        response = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": "You are a precise classifier for reminder call outcomes."},
                {"role": "user", "content": prompt},
            ],
            reasoning_effort="medium",
        )

        intent = (response.choices[0].message.content or "").strip()
        intent_upper = intent.upper()
        if "NOT INTERESTED" in intent_upper:
            return "Not Interested"
        if "INTERESTED" in intent_upper:
            return "Interested"
        if "MAYBE" in intent_upper:
            return "Maybe"
        if "YES" in intent_upper or "CONFIRM" in intent_upper:
            return "Interested"
        if "NO" in intent_upper:
            return "Not Interested"

        return "Not Interested"
    except Exception as e:
        logger.error(f"Error in Reminder LLM analysis: {e}")
        return "Not Interested"


def analyze_consultation_call(transcript_text: str):
    """
    Extract structured outcome fields for the IPV Consultation campaign.
    Returns a dict with interested/date_and_time/medium/option.
    """
    default = {"interested": "No", "date_and_time": "", "medium": "", "option": ""}
    if not transcript_text:
        return default

    def _normalize_interest(value: str | None) -> str:
        if not value:
            return ""
        text = str(value).strip().lower()
        if "progress" in text:
            return "No"
        if text.startswith("y"):
            return "Yes"
        if text.startswith("m"):
            return "No"
        if text.startswith("n"):
            return "No"
        if "consult" in text:
            return "Yes"
        if "record" in text or "pdf" in text:
            return "Yes"
        return ""

    def _normalize_medium(value: str | None) -> str:
        if not value:
            return ""
        text = str(value).strip().lower()
        if "video" in text or "zoom" in text or "meet" in text:
            return "video_call"
        if "phone" in text or "call" in text or "mobile" in text:
            return "phone_call"
        return ""

    def _normalize_option(value: str | None) -> str:
        if not value:
            return ""
        text = str(value).strip().lower()
        if "record" in text:
            return "full session recording"
        if "pdf" in text:
            return "PDF"
        if "consult" in text:
            return "consultation"
        return ""

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        prompt = f"""
        Extract the outcome of this IPV consultation follow-up call.
        Provide a JSON object with the keys:
        - "interested": "Yes" if they agree to any option (consultation, recording, or PDF). Otherwise return "No". Do not use "Maybe" or "In Progress".
        - "date_and_time": the meeting time they asked for using the format "D Month YYYY h:mm AM/PM" (example: "19 December 2025 5:00 PM"). If the year is missing, assume 2025. If minutes are missing, use ":00". Convert ordinal words (like "nineteenth") to numeric days. If nothing is provided, return "".
        - "medium": "video_call" or "phone_call" if specified, else "".
        - "option": "consultation", "full session recording", or "PDF" depending on what they preferred; default to "consultation" when they agree to a consult without another choice.
        Do not include any extra keys or text.

        Transcript:
        {transcript_text}
        """

        response = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": "You extract clean JSON from call transcripts."},
                {"role": "user", "content": prompt},
            ],
            reasoning_effort="medium",
        )
        raw = (response.choices[0].message.content or "").strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    parsed = json.loads(raw[start : end + 1])
                except Exception:
                    parsed = {}
    except Exception as e:
        logger.error(f"Error in Consultation LLM analysis: {e}")
        return default

    result = dict(default)
    interest_value = _normalize_interest(parsed.get("interested") or parsed.get("interest"))
    medium_value = _normalize_medium(parsed.get("medium"))
    option_value = _normalize_option(parsed.get("option"))
    date_value = parsed.get("date_and_time") or parsed.get("date") or ""

    if not interest_value:
        lowered = transcript_text.lower()
        if "recording" in lowered or "pdf" in lowered:
            interest_value = "Yes"
        elif "call back" in lowered or "later" in lowered:
            interest_value = "No"
        elif "yes" in lowered or "sure" in lowered or "okay" in lowered:
            interest_value = "Yes"

    result["interested"] = interest_value or default["interested"]
    normalized_date = _normalize_date_time(date_value)
    result["date_and_time"] = normalized_date or str(date_value).strip()
    result["medium"] = medium_value
    if result["interested"] != "Yes" and (result["date_and_time"] or result["medium"] or option_value):
        result["interested"] = "Yes"
    if not option_value and result["interested"] == "Yes":
        option_value = "consultation"
    if result["interested"] != "Yes":
        result["date_and_time"] = ""
        result["medium"] = ""
        option_value = ""
    result["option"] = option_value or ""
    return result


def analyze_ahmedabad_call(transcript_text: str):
    """
    Extract outcome fields for the IPV Ahmedabad campaign.
    Returns a dict with interested/schedule_callback.
    """
    default = {"interested": "No", "schedule_callback": ""}
    if not transcript_text:
        return default

    def _normalize_interest(value: str | None) -> str:
        if not value:
            return ""
        text = str(value).strip().lower()
        if text.startswith("y"):
            return "Yes"
        if text.startswith("m") or "maybe" in text or "unsure" in text or "later" in text:
            return "Maybe"
        if "progress" in text:
            return "Maybe"
        if text.startswith("n"):
            return "No"
        return ""

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        prompt = f"""
        You are extracting the call outcome for the IPV Investor Connect - Ahmedabad campaign.
        Provide a JSON object with:
        - "interested": one of "Yes", "No", or "Maybe". Use "In Progress" only if the call clearly ended mid-way before any decision. Infer "Maybe" when they ask to be called later or want more details before deciding.
        - "schedule_callback": the time the person asked you to call back (for reschedule/follow-up). Use the format "D Month YYYY h:mm AM/PM" when possible; if they only give a rough time like "evening" or "tomorrow afternoon", capture that concise phrase. Return "" if no callback was requested.

        Base your answer ONLY on the transcript below. Do not add extra keys or commentary.

        Transcript:
        {transcript_text}
        """

        response = client.chat.completions.create(
            model="gpt-5-mini",
            messages=[
                {"role": "system", "content": "You extract structured JSON from call transcripts."},
                {"role": "user", "content": prompt},
            ],
            reasoning_effort="medium",
        )
        raw = (response.choices[0].message.content or "").strip()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    parsed = json.loads(raw[start : end + 1])
                except Exception:
                    parsed = {}
    except Exception as e:
        logger.error(f"Error in Ahmedabad LLM analysis: {e}")
        return default

    result = dict(default)
    interest_value = _normalize_interest(parsed.get("interested") or parsed.get("decision"))
    callback_raw = (
        parsed.get("schedule_callback")
        or parsed.get("callback_time")
        or parsed.get("callback")
        or ""
    )
    callback_value = _normalize_date_time(callback_raw) or (str(callback_raw).strip() if callback_raw else "")

    if callback_value and not interest_value:
        interest_value = "Maybe"

    result["interested"] = interest_value or default["interested"]
    result["schedule_callback"] = callback_value
    if result["interested"] != "Yes" and callback_value:
        result["interested"] = "Maybe"
    if result["interested"] == "In Progress":
        result["schedule_callback"] = callback_value
    return result


