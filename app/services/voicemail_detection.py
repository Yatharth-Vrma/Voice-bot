from __future__ import annotations

from typing import Any


_VOICEMAIL_PHRASES = (
    "at the tone",
    "after the tone",
    "please record your message",
    "please leave a message",
    "leave your message",
    "record your message",
    "mailbox is full",
    "voicemail",
    "has not been set up",
    "the person you're trying to reach is not available",
    "the person you are trying to reach is not available",
    "your call has been forwarded",
    "not available",
    "when you have finished recording",
)


def is_voicemail_text(text: str | None) -> bool:
    if not text:
        return False
    lowered = str(text).strip().lower()
    if not lowered:
        return False
    return any(phrase in lowered for phrase in _VOICEMAIL_PHRASES)


def is_voicemail_transcript(transcript: Any) -> bool:
    """
    Best-effort voicemail detector for various transcript shapes we store:
    - list[{"speaker": "...", "text": "..."}] (CallResult.transcript)
    - dict with results.transcripts.transcript (our transformed transcript)
    - plain string
    """
    if not transcript:
        return False

    if isinstance(transcript, str):
        return is_voicemail_text(transcript)

    if isinstance(transcript, dict):
        results = transcript.get("results") if isinstance(transcript.get("results"), dict) else {}
        transcripts = results.get("transcripts") if isinstance(results.get("transcripts"), dict) else {}
        text = transcripts.get("transcript")
        if isinstance(text, str) and is_voicemail_text(text):
            return True
        # Fallback: scan audio segments too.
        segments = results.get("audio_segments")
        if isinstance(segments, list):
            joined = " ".join(str(seg.get("transcript") or "") for seg in segments if isinstance(seg, dict))
            return is_voicemail_text(joined)
        return False

    if isinstance(transcript, list):
        joined = " ".join(
            str(item.get("text") or item.get("message") or "")
            for item in transcript
            if isinstance(item, dict)
        )
        return is_voicemail_text(joined)

    return False

