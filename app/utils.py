from openai import OpenAI
from langchain_openai import ChatOpenAI
import re
from pathlib import Path
import os
import environ
import json
import logging
import requests
import tempfile
from typing import Optional

def is_valid_indian_mobile(phone_str: str) -> bool:
    """
    Validates if a phone number is a valid Indian mobile number.
    It must be 10 digits long (after removing country code 91 if present)
    and start with 6, 7, 8, or 9.
    """
    if not phone_str:
        return False
    digits = re.sub(r'\D', '', str(phone_str))
    if len(digits) > 10 and digits.startswith('91'):
        digits = digits[2:]
    
    if len(digits) >= 10:
        last_10 = digits[-10:]
        if last_10[0] in '6789':
            return True
    return False

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
)
    
environ.Env.read_env(os.path.join(BASE_DIR, ".env"))
api_key = env("OPENAI_API_KEY")
client = OpenAI(api_key=api_key)
llm = ChatOpenAI(model="gpt-4o-mini", openai_api_key=api_key)

json_summary = {
    "title": "SalesPitchAnalysis",
    "description": (
        "You are given a sales conversation transcript between an AI-based outbound sales agent and a customer. "
        "Your response must strictly follow the JSON schema below. "
        "1) Generate all properties. "
        "2) For any property whose value is not up to the mark, provide specific suggestions on what the AI agent could have improved."
    ),
    "type": "object",
    "properties": {
        "summary": {
            "title": "summary",
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "the fixed value for this is 'summary', this is required."
                },
                "value": {
                    "type": "string",
                    "description": (
                        "Summarize the conversation between the AI-based sales agent and the customer. "
                        "Summary: Provide a detailed paragraph capturing key points:\n"
                        "Maintain a professional tone and ensure the AI agent is explicitly referred to."
                    )
                }
            },
            "required": ["title", "value"],
            "additionalProperties": False
        },

        "interruption_handling": {
            "title": "interruption_handling",
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "the fixed value for this is 'Interruption Handling', this is required."
                },
                "value": {
                    "type": "string",
                    "description": (
                        "Analyze how the AI agent handled interruptions—whether from the customer or external factors. "
                        "Did it maintain coherence, professionalism, and re-align the conversation smoothly? "
                        "If interruptions were mishandled or ignored, specify where and suggest how AI behavior could be improved."
                    )
                },
                "phrases": {
                    "type": "string",
                    "description": (
                        "Extract phrases that demonstrate how the AI agent responded to interruptions. "
                        "If no relevant phrases are found, respond with 'No phrases found to support this.'"
                    )
                }
            },
            "required": ["title", "value", "phrases"],
            "additionalProperties": False
        },

        "script_compliance": {
            "title": "script_compliance",
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "the fixed value for this is 'Script Compliance', this is required."
                },
                "value": {
                    "type": "string",
                    "description": (
                        "Assess whether the AI agent followed the intended conversation flow and scripting logic. "
                        "Look for proper greetings, pitch structure, offer disclosures, and a closing call-to-action. "
                        "Note any missing script components or awkward transitions, and suggest improvements."
                    )
                },
                "phrases": {
                    "type": "string",
                    "description": (
                        "Identify script-compliant lines (greetings, disclosures, closings, etc.). "
                        "If none are evident, respond with 'No phrases found to support this.'"
                    )
                }
            },
            "required": ["title", "value", "phrases"],
            "additionalProperties": False
        },

        "conversational_control_and_recovery": {
            "title": "conversational_control_and_recovery",
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "the fixed value for this is 'Conversational Control & Recovery', this is required."
                },
                "value": {
                    "type": "string",
                    "description": (
                        "Evaluate how the AI agent managed the direction of the conversation, especially during distractions or misalignment. "
                        "Did it regain focus, manage talk time, and guide the interaction effectively? "
                        "Provide suggestions if recovery was slow or ineffective."
                    )
                },
                "phrases": {
                    "type": "string",
                    "description": (
                        "Provide examples where the AI agent demonstrated control or recovered smoothly. "
                        "If none are found, respond with 'No phrases found to support this.'"
                    )
                }
            },
            "required": ["title", "value", "phrases"],
            "additionalProperties": False
        },
    }
}



def enforce_arrow_format(response):
    categories = ["interruption_handling", "script_compliance", "conversational_control_recovery"]
    for category in categories:
        if category in response and "value" in response[category]:
            value = response[category]["value"]
            if isinstance(value, str):
                value = re.sub(r'->|⇒|=>', '→', value)
                response[category]["value"] = value
            else:
                print(f"Warning: {category}.value is not a string, skipping arrow replacement.")
        else:
            print(f"Warning: {category} or its value key is missing.")
    return response



def agent_summary_analysis(transcript, call_id=None):
    structured_llm = llm.with_structured_output(json_summary)
    response = structured_llm.invoke(transcript)
    # response = enforce_arrow_format(response)
    prefix = f'[{call_id}] ' if call_id else ''
    print(f'{prefix}agent_summary_analysis result: {response}')
    return response



import json
import uuid

def process_transcript(original_transcript, call_id=None):
    prefix = f"[{call_id}] " if call_id else ""
    print(f"{prefix}Starting process_transcript...")
    """
    Robustly process a transcript to generate structured output with audio segments
    and a full transcription. Safely handles None/empty messages, non-numeric or
    missing start times, and non-monotonic timestamps.

    Args:
        original_transcript (list[dict]): Each item may include:
            - "speaker": "agent" | "user" | other
            - "text": str | None
            - "start_time": float | int | str | None

    Returns:
        dict: {
            "status": "completed",
            "id": <uuid>,
            "results": {
                "audio_segments": [ {start_time, end_time, speaker_label, transcript}, ... ],
                "full_transcription": {"transcript": "<joined text>"}
            }
        }
    """
    import re

    def map_speaker(speaker):
        s = (speaker or "").strip().lower()
        return "Agent" if s == "agent" else "Customer"

    # Initialize output structure
    output = {
        "status": "completed",
        "id": str(uuid.uuid4()),
        "results": {
            "audio_segments": [],
            "full_transcription": {
                "transcript": ""
            }
        }
    }

    if not original_transcript:
        return output

    # Build a safe list of (start_time, speaker_label, cleaned_text)
    safe = []
    last_start = 0.0

    for item in original_transcript:
        text = item.get("text")
        if not text or not str(text).strip():
            continue  # skip None/empty messages

        # Clean text: remove any "<CHARACTER: ...>" tags and trim whitespace
        cleaned = re.sub(r"<CHARACTER:.*?>", "", str(text)).strip()
        if not cleaned:
            continue

        # Speaker normalization
        speaker_label = map_speaker(item.get("speaker"))

        # Start time normalization
        raw_start = item.get("start_time")
        if raw_start is None:
            start = last_start
        else:
            try:
                start = float(raw_start)
            except (TypeError, ValueError):
                start = last_start

        # Ensure non-decreasing timestamps
        if safe and start < last_start:
            start = last_start

        last_start = start
        safe.append((start, speaker_label, cleaned))

    # If nothing valid, return empty structure
    if not safe:
        return output

    # Sort by start time just in case
    safe.sort(key=lambda t: t[0])

    # Build segments and full transcript
    segments = []
    full_text_parts = []

    for i, (start, speaker_label, text) in enumerate(safe):
        if i + 1 < len(safe):
            next_start = safe[i + 1][0]
            end = next_start if next_start > start else start + 5.0
        else:
            end = start + 5.0

        segments.append({
            "start_time": round(float(start), 2),
            "end_time": round(float(end), 2),
            "speaker_label": speaker_label,
            "transcript": text
        })
        full_text_parts.append(text)

    output["results"]["audio_segments"] = segments
    output["results"]["full_transcription"]["transcript"] = " ".join(full_text_parts)

    return output



def solution(response_question,missing_result):
    messages = [
    {
        "role": "system",
        "content": f"""
     You are given a sales conversation transcript between an AI-based outbound sales agent and a customer. Analyze this content.
        """
    },
    {"role": "user", "content": response_question }
    ]


    chat = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages
    )
    final_response = chat.choices[0].message.content
    # print(final_response)
    final_response = final_response.replace("*","").replace("#","")
    text_answer = f"Category: {missing_result}\n{final_response}"
    return text_answer




def solution2(response_question,missing_result,intruption_handling_value):
    messages = [
    {
        "role": "system",
        "content": f"""
     You are given a sales conversation transcript between an AI-based outbound sales agent and a customer. Analyze this content.
        """
    },
    {"role": "user", "content": response_question }
    ]


    chat = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages
    )
    final_response = chat.choices[0].message.content
    # print(final_response)
    final_response = final_response+"."+f"Agent Acknowledge customer  {intruption_handling_value} times and successfully regained control after interruptions"
    final_response = final_response.replace("*","").replace("#","")
    text_answer = f"Category: {missing_result}\n{final_response}"
    return text_answer



def purify_ivy_response(ivy_response):
    messages = [
    {
        "role": "system",
        "content": f"""
        Instructions:

        You will be provided with an analysis of a salesperson’s performance in a specific category, formatted with HTML tags. Your task is to process this analysis and structure it into a clear, well-formatted report.

        Steps to Follow:

        1. Clean & Format the Text
            - Remove unnecessary whitespace or formatting issues.
            - Ensure readability by structuring the content properly.
        
        2. Organize the Content into a Structured Format
            - Within the category, include:
                - Key Observations: A summary of the salesperson’s strengths and weaknesses in that area.
                - Suggested Improvements: Recommendations must be directly tied to the Key Observations phrases and suggest how they can be improved.
                - Example Phrases: Must be aligned with Key Observations phrases, providing more effective alternatives while keeping the original intent.
        
        3. Use the Exact Phrases Mentioned in the Context
            - Do not modify, paraphrase, or alter the phrases from the given input.
            - The original wording of the salesperson’s phrases must be used as-is in the Key Observations section.
            - Suggested Improvements and Example Phrases must use and refine the phrases from the Key Observations section.

        4. Include the Salesperson’s Name (if available)
            - If the name of the salesperson (e.g., Ajay) is provided in the input, ensure it is naturally integrated into the relevant sections.

        Output Constraints:
        - The response **must not exceed 100 words**.
        - Do not provide additional explanations or extra text.
        - Strictly follow the structured format below.

        Strict Output Format:

        Key Observations:  
        - [List strengths and weaknesses based on original phrases] 
        - it should not exceed more than 10 words. this is very very strict instruction abd must be followed.

        Suggested Improvements:  
        - [Specific improvements based on Key Observations]
        - it should not exceed more than 10 words. this is very very strict instruction abd must be followed.
  

        Example Phrases:  
        - "Original phrase" → "Improved version" 
        - it should not exceed more than 10 words. this is very very strict instruction abd must be followed.


        The response must strictly follow this format without additional explanations or deviations and Ensure the entire response remains within the 30-word limit. This word limit is strict instruction and must be followed.
        """
    },
    {"role": "user", "content": ivy_response }
    ]


    chat = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages
    )
    final_response = chat.choices[0].message.content
    # print(final_response)
    final_response = final_response.replace("*","").replace("#","")
    return final_response

def transcribe_audio_url(url: str, call_id: Optional[str] = None) -> str:
    """
    Downloads audio from url and transcribes it using OpenAI gpt-4o-mini-transcribe.
    Returns the transcript string or empty string on failure.
    """
    prefix = f"[{call_id}] " if call_id else ""
    if not url:
        return ""

    try:
        # Download audio file
        response = requests.get(url, timeout=60)
        response.raise_for_status()

        # Extract actual extension from URL
        parsed_url = url.split('?')[0]
        ext = os.path.splitext(parsed_url)[1]
        if not ext:
            ext = ".wav"

        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp_audio:
            tmp_audio.write(response.content)
            tmp_filepath = tmp_audio.name

        try:
            with open(tmp_filepath, "rb") as audio_file:
                # Use the global client defined at the top of utils.py
                transcription = client.audio.transcriptions.create(
                    model="gpt-4o-mini-transcribe",
                    file=audio_file,
                    response_format="text"
                )
            result_text = str(transcription).strip() if transcription else ""
            if result_text:
                print(f"{prefix}[transcription] Fallback Whisper transcription successful.")
                return result_text
        finally:
            if os.path.exists(tmp_filepath):
                os.remove(tmp_filepath)
    except Exception as exc:
        print(f"{prefix}[transcription] Fallback transcription failed for {url}: {exc}")

    return ""
