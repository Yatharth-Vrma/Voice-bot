from __future__ import annotations

from typing import Any, Dict, Optional

from app.services.voicemail_detection import is_voicemail_transcript


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _looks_answered(transcript: Any, duration_seconds: Any) -> bool:
    """
    Heuristic: if we have transcript turns/segments or non-trivial duration, treat as answered.
    This is a fallback when endedReason isn't available.
    """
    duration = 0.0
    try:
        duration = float(duration_seconds or 0)
    except (TypeError, ValueError):
        duration = 0.0

    if duration >= 5:
        # Long duration alone is not enough; voicemail recordings often exceed 5s.
        if is_voicemail_transcript(transcript):
            return False
        return True

    if isinstance(transcript, list) and len(transcript) > 0:
        if is_voicemail_transcript(transcript):
            return False
        return True

    if isinstance(transcript, dict):
        if is_voicemail_transcript(transcript):
            return False
        segments = transcript.get("results", {}).get("audio_segments") if isinstance(transcript.get("results"), dict) else None
        if isinstance(segments, list) and segments:
            return True

    return False


def _has_customer_turns(transcript: Any) -> bool:
    """
    Returns True if the transcript contains at least one non-agent speaker turn with actual text.
    Handles all three formats: list[dict] (Vapi raw), dict (transformed), plain str.
    """
    if isinstance(transcript, list):
        for item in transcript:
            if not isinstance(item, dict):
                continue
            role = (item.get("role") or item.get("speaker") or "").strip().lower()
            if role in ("user", "customer", "human"):
                text = (item.get("message") or item.get("text") or item.get("content") or "").strip()
                if text:
                    return True
        return False

    if isinstance(transcript, dict):
        segments = (transcript.get("results") or {}).get("audio_segments") or []
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            speaker = (seg.get("speaker_label") or "").strip().lower()
            if speaker not in ("agent", "assistant", "bot"):
                text = (seg.get("transcript") or "").strip()
                if text:
                    return True
        return False

    # plain string — can't determine speaker, treat as having content
    if isinstance(transcript, str) and transcript.strip():
        return True

    return False


_WRONG_NUMBER_PHRASES = (
    # English
    "wrong number",
    "you have the wrong number",
    "this is the wrong number",
    "i am not",
    "i'm not",
    "this is not",
    "you have wrong person",
    "not the person",
    "no such person",
    "nobody by that name",
    "you are looking for someone else",
    "different person",
    "not me",
    # Hindi / Hinglish
    "galat number",
    "galat number hai",
    "yeh galat number hai",
    "mera naam nahi hai",
    "main woh nahi hoon",
    "aap galat bol rahe hain",
    "aap galat number pe hain",
)


def _is_wrong_number_transcript(transcript: Any) -> bool:
    """
    Detect wrong-number / wrong-person scenarios directly from the transcript text.
    Works on list[dict], plain string, or the nested transformed transcript dict.
    """
    if not transcript:
        return False

    text = ""
    if isinstance(transcript, str):
        text = transcript
    elif isinstance(transcript, list):
        text = " ".join(
            str(item.get("text") or item.get("message") or item.get("content") or "")
            for item in transcript if isinstance(item, dict)
        )
    elif isinstance(transcript, dict):
        results = transcript.get("results") if isinstance(transcript.get("results"), dict) else {}
        transcripts = results.get("transcripts") if isinstance(results.get("transcripts"), dict) else {}
        text = transcripts.get("transcript") or ""
        segments = results.get("audio_segments") or []
        if isinstance(segments, list):
            text += " " + " ".join(
                str(seg.get("transcript") or "") for seg in segments if isinstance(seg, dict)
            )

    lowered = text.strip().lower()
    return any(phrase in lowered for phrase in _WRONG_NUMBER_PHRASES)


def map_ipv_call_status_int(
    *,
    ended_reason: Optional[str],
    transcript: Any = None,
    duration_seconds: Any = None,
    force_error: bool = False,
    intent_data: dict = None,
) -> int:
    """
    Map to CRM numeric codes strictly to 1 through 7:
    1: completed   — real conversation happened (agent + customer turns)
    2: busy        — customer-busy / rejected by network
    3: abandoned   — call connected but customer dropped / silent end (no customer turns)
    4: no_answer   — ring timeout, customer did not answer
    5: voicemail   — voicemail box
    6: failed      — system / SIP / API error
    7: invalid     — invalid number or wrong person
    """
    if force_error:
        return 6

    ended_lower = str(ended_reason or "").strip().lower()

    # --- STEP 1: Non-connected outcomes via endedReason (no transcript analysis needed) ---
    invalid_tokens = ("invalid", "misdialed")
    failed_tokens = (
        "error", "failed", "network", "unavailable", "anonymous",
        "sip", "dropped", "disconnected", "call-drop", "call dropped",
        "credits exhausted", "credit exhausted", "insufficient credit"
    )
    busy_tokens = (
        "customer-busy", "customer busy", "customer_busy", "line-busy", "line busy",
        "rejected", "declined", "customer-rejected", "call-rejected"
    )
    no_answer_tokens = (
        "customer-did-not-answer", "did-not-answer", "no answer", "no-answer",
        "ring-timeout", "silence-timed-out", "exceeded-max-duration"
    )

    if any(token in ended_lower for token in invalid_tokens):
        return 7
    if any(token in ended_lower for token in failed_tokens):
        return 6
    if is_voicemail_transcript(transcript):
        return 5
    if any(token in ended_lower for token in no_answer_tokens):
        return 4
    if any(token in ended_lower for token in busy_tokens):
        return 2

    # --- STEP 2: Connected call — determine 7 (invalid), 2 (abandoned), or 1 (completed) from transcript ---

    # Check transcript text directly for wrong number / wrong person phrases (English + Hindi/Hinglish)
    if _is_wrong_number_transcript(transcript):
        return 7

    # Use LLM's explicit abrupt-drop signal if available
    if intent_data:
        call_ended_abruptly = bool(intent_data.get("llm_call_ended_abruptly", False))
        reasoning = (str(intent_data.get("llm_reasoning", "")) + " " + str(intent_data.get("rule_override_reason", ""))).lower()
        extracted_signals = str(intent_data.get("llm_extracted_signals", [])).lower()
        final_intent = str(intent_data.get("final_intent", "")).strip()

        if call_ended_abruptly:
            return 3
        if "hung up during" in reasoning or "mid-pitch" in reasoning or "abrupt drop" in reasoning or "hung up before" in reasoning:
            return 3
        if "hung up" in extracted_signals:
            return 3

        # If Not Interested and no customer ever spoke → silent end → Abandoned (3).
        # Use transcript structure directly — independent of how LLM phrases its signals.
        if final_intent == "Not Interested":
            if not _has_customer_turns(transcript):
                return 3

        # Customer engaged in a real conversation → Completed (1)
        return 1


    # Fallback: no intent data, use heuristic
    if _looks_answered(transcript, duration_seconds):
        return 1

    return 4


def build_ipv_ingestion_fields(
    *,
    ended_reason: Optional[str],
    transcript: Any = None,
    duration_seconds: Any = None,
    use_cases: str = "Sales",
    types_of_call: int = 2,
    call_attempt_type: Any = 1,
    customer_stage: Any = 0,
    force_error: bool = False,
    intent_data: dict = None,
) -> Dict[str, Any]:
    """
    Build extra_fields for `ingest_post_call_to_frontend` matching the client's schema.
    """
    return {
        "use_cases": use_cases,
        "types_of_call": str(_safe_int(types_of_call, 2)),
        "call_status": str(
            map_ipv_call_status_int(
                ended_reason=ended_reason,
                transcript=transcript,
                duration_seconds=duration_seconds,
                force_error=force_error,
                intent_data=intent_data,
            )
        ),
        "call_attempt_type": str(_safe_int(call_attempt_type, 1)),
        "customer_stage": str(_safe_int(customer_stage, 0)),
    }
