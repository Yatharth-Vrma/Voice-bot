from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List

STATUS_LABELS = {
    1: "Completed",
    2: "Busy",
    3: "Abandoned",
    4: "No Answer",
    5: "Voicemail",
    6: "Failed",
    7: "Invalid",
}

IIFL_STATUS_LABELS = STATUS_LABELS

POSITIVE_HINTS = (
    "yes",
    "sure",
    "okay",
    "ok",
    "interested",
    "visit",
    "branch",
    "call me",
    "callback",
    "schedule",
    "come",
    "send",
    "share",
)

NEGATIVE_HINTS = (
    "no",
    "not interested",
    "don't want",
    "do not want",
    "busy",
    "later",
    "call later",
    "wrong number",
    "not me",
    "already have",
    "already taken",
)

BRANCH_HINTS = (
    "branch",
    "visit",
    "store",
    "location",
    "nearest",
    "come to",
    "come over",
)

OBJECTION_PATTERNS = {
    "busy": ("busy", "in a meeting", "call later", "later", "not now"),
    "not_interested": ("not interested", "no need", "not needed", "not looking", "no thanks"),
    "rate_concern": ("interest rate", "rate", "high", "expensive", "costly"),
    "already_have_loan": ("already have", "existing loan", "another loan", "taken loan"),
    "documents": ("documents", "paper", "aadhaar", "pan", "kyc"),
    "branch_distance": ("far", "distance", "travel", "nearby", "branch"),
    "callback": ("callback", "call me later", "later", "tomorrow", "next week"),
}


def _turn_items(transcript: Any) -> List[Dict[str, str]]:
    if isinstance(transcript, list):
        items: List[Dict[str, str]] = []
        for entry in transcript:
            if not isinstance(entry, dict):
                continue
            items.append({
                "role": str(entry.get("role") or entry.get("speaker") or entry.get("speaker_label") or "").strip().lower(),
                "text": str(entry.get("message") or entry.get("text") or entry.get("content") or entry.get("transcript") or "").strip(),
            })
        return items

    if isinstance(transcript, dict):
        items: List[Dict[str, str]] = []
        segments = (transcript.get("results") or {}).get("audio_segments") or []
        if isinstance(segments, list):
            for seg in segments:
                if not isinstance(seg, dict):
                    continue
                items.append({
                    "role": str(seg.get("speaker_label") or "").strip().lower(),
                    "text": str(seg.get("transcript") or "").strip(),
                })
        if items:
            return items

        turns = transcript.get("transcript")
        if isinstance(turns, list):
            for entry in turns:
                if not isinstance(entry, dict):
                    continue
                items.append({
                    "role": str(entry.get("role") or entry.get("speaker") or entry.get("speaker_label") or "").strip().lower(),
                    "text": str(entry.get("message") or entry.get("text") or entry.get("content") or entry.get("transcript") or "").strip(),
                })
        return items

    if isinstance(transcript, str) and transcript.strip():
        return [{"role": "", "text": transcript.strip()}]

    return []


def _combined_text(transcript: Any) -> str:
    if isinstance(transcript, str):
        return transcript
    if isinstance(transcript, dict):
        try:
            return json.dumps(transcript, ensure_ascii=False)
        except Exception:
            return str(transcript)
    if isinstance(transcript, list):
        return " \n".join(item.get("text", "") for item in _turn_items(transcript) if item.get("text"))
    return str(transcript or "")


def _customer_text(turns: Iterable[Dict[str, str]]) -> str:
    parts: List[str] = []
    for turn in turns:
        role = turn.get("role", "")
        text = turn.get("text", "")
        if not text:
            continue
        if role in {"assistant", "agent", "bot"}:
            continue
        parts.append(text)
    return " ".join(parts).strip()


def _find_objections(text: str) -> List[str]:
    lowered = text.lower()
    objections: List[str] = []
    for label, patterns in OBJECTION_PATTERNS.items():
        if any(pattern in lowered for pattern in patterns):
            objections.append(label)
    return objections


def _last_meaningful_turn(turns: Iterable[Dict[str, str]], roles: set[str]) -> Dict[str, str] | None:
    for turn in reversed(list(turns)):
        role = (turn.get("role") or "").strip().lower()
        text = (turn.get("text") or "").strip()
        if role in roles and text:
            return turn
    return None


def _text_looks_truncated(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False

    lowered = text.lower()
    closing_markers = (
        "thank you",
        "thanks",
        "goodbye",
        "bye",
        "धन्यवाद",
        "शुभ हो",
        "call back",
        "callback",
        "please call back",
    )
    if any(marker in lowered for marker in closing_markers):
        return False

    if text.endswith((".", "!", "?", "…")):
        return False

    if text.endswith((",", ":", ";", "-", "—", "/")):
        return True

    if len(text) < 35:
        return True

    tail = lowered[-40:]
    truncated_endings = (
        " and",
        " or",
        " but",
        " because",
        " so",
        " then",
        " if",
        " to",
        " with",
        " for",
        " on",
        " at",
        " from",
        " your",
        " our",
        " their",
        " his",
        " her",
        " can",
        " could",
        " will",
        " would",
        " may",
        " might",
        " need",
        " require",
        " please",
    )
    return any(tail.endswith(token) for token in truncated_endings)


def _reason_has_any(ended_reason: str | None, patterns: Iterable[str]) -> bool:
    ended_lower = str(ended_reason or "").strip().lower()
    return any(token in ended_lower for token in patterns)


def _looks_abrupt_end(turns: Iterable[Dict[str, str]], ended_reason: str | None) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "customer-ended-call",
            "customer-ended-call-before-warm-transfer",
            "customer-ended-call-after-warm-transfer-attempt",
            "customer-ended-call-before-call-connect",
            "manually-canceled",
            "call-deleted",
            "assistant-ended-call",
        ),
    ):
        return True

    last_customer_turn = _last_meaningful_turn(turns, {"user", "customer", "human"})
    last_agent_turn = _last_meaningful_turn(turns, {"assistant", "agent", "bot"})
    if not last_customer_turn and last_agent_turn:
        return _text_looks_truncated(last_agent_turn.get("text", ""))
    if not last_agent_turn:
        return False

    customer_text = last_customer_turn.get("text", "").strip()
    if not customer_text:
        return False

    if customer_text.endswith("?"):
        return True

    lowered = customer_text.lower()
    if any(
        lowered.startswith(prefix)
        for prefix in (
            "what ",
            "why ",
            "how ",
            "can ",
            "could ",
            "will ",
            "would ",
            "is ",
            "are ",
            "do ",
            "does ",
            "kya ",
            "kaise ",
            "kab ",
            "kyun ",
            "kyu ",
            "to kya ",
        )
    ):
        return True

    if len(customer_text) < 20 and not customer_text.endswith((".", "!", "?", "जी", "ji", "thanks", "thank you")):
        return True

    if last_agent_turn and _text_looks_truncated(last_agent_turn.get("text", "")):
        return True

    return False


def _looks_failed(ended_reason: str | None, transcript_text: str) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "error",
            "network",
            "sip",
            "disconnected",
            "timeout",
            "credits-exhausted",
            "rate-limit",
            "api-error",
            "provider-error",
            "invalid-credentials",
        ),
    ):
        return True

    lowered = transcript_text.lower()
    return any(
        phrase in lowered
        for phrase in (
            "network error",
            "server error",
            "call failed",
            "could not connect",
            "connection lost",
        )
    )


def _looks_invalid(ended_reason: str | None, transcript_text: str) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "invalid-number",
            "invalid number",
            "mismatched-number",
            "wrong-number",
            "misdial",
            "wrong-person",
        ),
    ):
        return True

    lowered = transcript_text.lower()
    return any(
        phrase in lowered
        for phrase in (
            "wrong number",
            "not this number",
            "not me",
            "wrong person",
            "i am not",
        )
    )


def _looks_voicemail(ended_reason: str | None, transcript_text: str) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "voicemail",
            "answering-machine",
            "answering machine",
            "machine",
        ),
    ):
        return True

    lowered = transcript_text.lower()
    return any(
        phrase in lowered
        for phrase in (
            "leave a message",
            "voicemail",
            "answering machine",
            "this call may be recorded",
        )
    )


def _looks_busy(ended_reason: str | None, transcript_text: str) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "busy",
            "declined",
            "rejected",
            "user-busy",
            "customer-busy",
            "line-busy",
        ),
    ):
        return True

    lowered = transcript_text.lower()
    return any(phrase in lowered for phrase in ("busy tone", "line is busy", "rejected the call"))


def _has_meaningful_exchange(turns: Iterable[Dict[str, str]]) -> bool:
    has_agent = False
    has_customer = False
    for turn in turns:
        role = (turn.get("role") or "").strip().lower()
        text = (turn.get("text") or "").strip()
        if not text:
            continue
        if role in {"assistant", "agent", "bot"}:
            has_agent = True
        else:
            has_customer = True
    return has_agent and has_customer


def _looks_no_answer(ended_reason: str | None, transcript_text: str, duration_seconds: Any = None) -> bool:
    if _reason_has_any(
        ended_reason,
        (
            "no-answer",
            "no answer",
            "ring-timeout",
            "ring timeout",
            "silence-timed-out",
            "silence timed out",
            "unanswered",
            "no-response",
            "no response",
        ),
    ):
        return True

    lowered = transcript_text.lower()
    if any(phrase in lowered for phrase in ("no answer", "call not picked", "did not answer")):
        return True

    try:
        if duration_seconds is not None and float(duration_seconds) <= 10 and not transcript_text.strip():
            return True
    except Exception:
        pass

    return False


def _looks_completed(turns: Iterable[Dict[str, str]], transcript_text: str) -> bool:
    last_agent_turn = _last_meaningful_turn(turns, {"assistant", "agent", "bot"})
    last_customer_turn = _last_meaningful_turn(turns, {"user", "customer", "human"})

    if last_agent_turn:
        agent_text = last_agent_turn.get("text", "").strip()
        if agent_text and not _text_looks_truncated(agent_text):
            closing_markers = (
                "thank you",
                "thanks",
                "goodbye",
                "bye",
                "please visit",
                "branch visit",
                "call back",
                "callback",
                "we have noted",
                "i've noted",
                "i have noted",
                "let me know",
                "take care",
                "धन्यवाद",
                "आप शाखा",
                "शुक्रिया",
            )
            if any(marker in agent_text.lower() for marker in closing_markers):
                return True
            if _has_meaningful_exchange(turns) and not _text_looks_truncated(agent_text):
                return True

    if last_customer_turn:
        customer_text = last_customer_turn.get("text", "").strip()
        if customer_text and not _text_looks_truncated(customer_text):
            closing_markers = (
                "thank you",
                "thanks",
                "okay",
                "ok",
                "haan",
                "जी",
                "ji",
                "call me later",
                "callback",
                "branch visit",
                "visit branch",
            )
            if any(marker in customer_text.lower() for marker in closing_markers):
                return True
            if _has_meaningful_exchange(turns):
                return True

    lowered = transcript_text.lower()
    return any(
        marker in lowered
        for marker in (
            "thank you for your time",
            "we have noted your requirement",
            "please visit the branch",
            "please call us back",
            "we will arrange a callback",
        )
    )


def _classify_iifl_call_status(
    turns: Iterable[Dict[str, str]],
    transcript_text: str,
    ended_reason: str | None = None,
    duration_seconds: Any = None,
) -> int:
    if _looks_invalid(ended_reason, transcript_text):
        return 7
    if _looks_failed(ended_reason, transcript_text):
        return 6
    if _looks_voicemail(ended_reason, transcript_text):
        return 5
    if _looks_no_answer(ended_reason, transcript_text, duration_seconds=duration_seconds):
        return 4
    if _looks_busy(ended_reason, transcript_text):
        return 2
    if _looks_abrupt_end(turns, ended_reason):
        return 3
    if _looks_completed(turns, transcript_text):
        return 1
    return 3


def _has_branch_discussion(text: str) -> bool:
    lowered = text.lower()
    return any(hint in lowered for hint in BRANCH_HINTS)


def _infer_sentiment(text: str, objections: List[str], site_visit_agreed: bool | None) -> str:
    lowered = text.lower()
    if any(phrase in lowered for phrase in ("wrong number", "not interested", "don't call", "do not call", "stop calling")):
        return "Negative"
    if site_visit_agreed is True or "callback" in objections:
        return "Positive"
    if objections:
        return "Neutral"
    if any(phrase in lowered for phrase in POSITIVE_HINTS):
        return "Positive"
    if any(phrase in lowered for phrase in NEGATIVE_HINTS):
        return "Negative"
    return "Neutral"


def _infer_site_visit_agreed(text: str) -> bool | None:
    lowered = text.lower()
    if any(phrase in lowered for phrase in ("not interested", "don't want", "do not want", "no need", "not now", "busy")):
        return False
    if any(phrase in lowered for phrase in ("visit branch", "branch visit", "come to branch", "i will visit", "i'll visit", "will visit", "come tomorrow", "come later", "send location")):
        return True
    if any(phrase in lowered for phrase in ("yes", "sure", "okay", "ok", "fine", "haan", "ji", "yes please")) and _has_branch_discussion(lowered):
        return True
    return None


def _build_summary(status_label: str, site_visit_agreed: bool | None, objections: List[str], follow_up_required: bool, lead_data: Dict[str, Any] | None) -> str:
    name = (lead_data or {}).get("name") or (lead_data or {}).get("full_name") or "customer"
    pieces: List[str] = [f"IIFL call for {name} was {status_label.lower()}."]
    if site_visit_agreed is True:
        pieces.append("Branch visit was agreed.")
    elif site_visit_agreed is False:
        pieces.append("Customer did not agree to a branch visit.")
    if objections:
        pieces.append(f"Key objections: {', '.join(objections[:3])}.")
    if follow_up_required:
        pieces.append("Follow-up is required.")
    return " ".join(pieces).strip()


def analyze_iifl_call(
    transcript: Any,
    lead_data: Dict[str, Any] | None = None,
    ended_reason: str | None = None,
    duration_seconds: Any = None,
) -> Dict[str, Any]:
    turns = _turn_items(transcript)
    transcript_text = _combined_text(transcript)
    customer_text = _customer_text(turns)
    analysis_text = f"{transcript_text} {customer_text}".strip()
    abrupt_end = _looks_abrupt_end(turns, ended_reason)

    call_status = _classify_iifl_call_status(
        turns,
        analysis_text,
        ended_reason=ended_reason,
        duration_seconds=duration_seconds,
    )
    call_status_label = IIFL_STATUS_LABELS.get(call_status, "Unknown")

    site_visit_agreed = _infer_site_visit_agreed(analysis_text)
    store_location_discussed = _has_branch_discussion(analysis_text)
    key_objections = _find_objections(analysis_text)
    follow_up_required = bool(
        abrupt_end
        or
        site_visit_agreed is True
        or "callback" in key_objections
        or any(phrase in analysis_text.lower() for phrase in ("call me later", "follow up", "follow-up", "schedule", "callback"))
    )
    sentiment = _infer_sentiment(analysis_text, key_objections, site_visit_agreed)
    summary = _build_summary(call_status_label, site_visit_agreed, key_objections, follow_up_required, lead_data)
    if abrupt_end:
        last_customer_turn = _last_meaningful_turn(turns, {"user", "customer", "human"})
        if last_customer_turn:
            excerpt = last_customer_turn.get("text", "").strip()
            if excerpt:
                excerpt = excerpt[:180]
                summary = (
                    summary
                    + f" The call appears to have ended abruptly while the customer said: \"{excerpt}\"."
                )

    return {
        "summary": summary,
        "call_status": call_status,
        "call_status_label": call_status_label,
        "site_visit_agreed": site_visit_agreed,
        "key_objections": key_objections,
        "store_location_discussed": store_location_discussed,
        "follow_up_required": follow_up_required,
        "sentiment": sentiment,
        "raw_transcript": transcript,
    }
