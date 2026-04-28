import logging
import json
import re
import os
from typing import Dict, Any, Tuple
from openai import OpenAI
from django.conf import settings
from app.utils import transcribe_audio_url

logger = logging.getLogger(__name__)

class IPVIntentAnalyzer:
    """
    Implements the 5-step intent analysis architecture for IPV Campaigns.
    """
    def __init__(self):
        self.client = OpenAI(api_key=settings.OPENAI_API_KEY)
        self.model = "gpt-5-mini"

    def analyze(self, transcript_text: str, recording_url: str = None, call_id: str = None, company_name: str = "IPV (Inflection Point Ventures)", campaign_context: str = "inviting leads to the IPV Wealth Wise Investor Summit") -> Dict[str, Any]:
        """
        Executes the full pipeline and returns a structured intent decision payload.
        """
        # STEP 1: Transcription Layer
        # In a full-audio scenario, we would download `recording_url` and use `whisper-1` to transcribe.
        # For performance, we assume `transcript_text` incorporates the base transcription.
        final_transcript = self._transcription_layer(transcript_text, recording_url, call_id=call_id)

        # STEP 2: LLM Analysis Layer
        llm_payload = self._llm_analysis_layer(final_transcript, company_name, campaign_context)
        
        # Log the JSON structured output (User Requested)
        logger.info(f"[IPV Intent Analysis] [{call_id}] STEP 2 - JSON Structured Output: {json.dumps(llm_payload, indent=2)}")

        # STEP 3: Rule Engine (Safety Layer & Pattern Scoring)
        rule_score, overridden_intent, override_reason = self._rule_engine_layer(final_transcript, llm_payload)

        # STEP 4: Decision Engine (Threshold-based Actions)
        final_decision = self._decision_engine_layer(llm_payload, rule_score, overridden_intent, override_reason)

        # Log the Action Matrix (User Requested)
        logger.info(f"[IPV Intent Analysis] [{call_id}] STEP 4 - Action Matrix Result: {json.dumps(final_decision, indent=2)}")

        # Include the transcript in the result for artifact processing fallback
        final_decision["final_transcript"] = final_transcript
        
        return final_decision

    def _transcription_layer(self, text: str, url: str, call_id: str = None) -> str:
        """
        Step 1: Audio -> Transcription.
        Uses the shared transcribe_audio_url utility. 
        Falls back to incoming `text` if URL is missing or transcription fails.
        """
        if text and text.strip():
            return text.strip()
            
        if not url:
            return ""

        # Use the shared utility to avoid redundant logic
        result = transcribe_audio_url(url, call_id=call_id)
        if result:
            logger.info(f"[IPV Intent Analysis] [{call_id}] STEP 1 - Transcribed audio via shared utility")
            return result
            
        return text.strip() if text else ""

    def _llm_analysis_layer(self, transcript: str, company_name: str, campaign_context: str) -> Dict[str, Any]:
        """
        Step 2: LLM Analysis (gpt-4o-mini) -> intent, confidence, reasoning, signals
        Returns lead-scoring sentiment only: Interested / Maybe / Not Interested.
        Call outcome (completed/abandoned/invalid) is determined separately via transcript patterns.
        """
        if not transcript:
            return {
                "intent": "Not Interested",
                "confidence": 1.0,
                "reasoning": "Empty transcript provided.",
                "extracted_signals": []
            }

        prompt = f"""
        Analyze the following call transcript for an outbound campaign for {company_name}.
        The AI agent is {campaign_context}.
        Classify the customer's FINAL intent regarding the call's objective.

        GUARDRAIL 1 — INCOMPLETE CALLS & POLITE ENDINGS:
        Calls end in one of three ways. Match the correct one:

          A) WARM CLOSE → classify as "Maybe"
             The agent finishes the pitch AND offers to send details
             (WhatsApp, SMS, email), AND the customer responds with
             any acknowledgment: "Thank you", "Okay", "Sure", "Fine",
             "Theek hai", "Haan", "Have a great day", or similar.
             These customers heard the offer and did not decline it.

          B) ABRUPT DROP → classify as "Not Interested"
             The call disconnects or customer hangs up WHILE the agent
             is still mid-pitch, BEFORE the send-details offer is made.
             Customer never had a chance to respond to the invitation.

          C) SILENT END → classify as "Not Interested"
             Call ends with zero audible customer response to the
             invitation, regardless of call length.

        GUARDRAIL 2 — STT NOISE:
        Speech-to-Text models hallucinate words from background noise
        or the sound of hanging up. IGNORE any isolated word or phrase
        ("yes", "going there", "good", "bye") that appears in the
        final 1–2 lines of an otherwise abrupt, incomplete call.
        Only count it as intent if it fits naturally in the conversation.

        GUARDRAIL 3 — VOICEMAIL / IVR:
        If the AI is clearly speaking to a voicemail, answering machine,
        or IVR menu → "Not Interested".

        INTENT DEFINITIONS:
        - "Interested" : Customer explicitly agreed to the objective, confirmed
          they will join, or gave a clear coherent positive response.
        - "Maybe"      : Customer asked for details via WhatsApp/callback,
          OR gave a polite acknowledgment after the agent offered to
          send details (Guardrail 1-A), OR asked a question showing active consideration.
        - "Not Interested": Customer explicitly declined, call dropped
          mid-pitch, voicemail, or customer gave zero response to the invitation.

        NOTE: Do NOT classify wrong-number calls here. Those are handled separately.

        You MUST output strict JSON with these exact keys:
        - "intent": strictly one of "Interested", "Maybe", or "Not Interested".
        - "confidence": a float between 0.0 and 1.0 indicating your certainty.
        - "reasoning": a concise 1-sentence explanation (e.g. "Customer hung up during the pitch without confirming").
        - "extracted_signals": a list of actual string cues (e.g. ["hung up", "asked to send whatsapp", "agreed to attend"]).
        - "call_ended_abruptly": a boolean — true if the customer hung up mid-pitch before the agent could complete the offer, false otherwise.

        Transcript:
        {transcript}
        """

        try:
            response = self.client.chat.completions.create(
                model=self.model,
                response_format={ "type": "json_object" },
                messages=[
                    {"role": "system", "content": "You are a highly precise intent classification AI."},
                    {"role": "user", "content": prompt}
                ]
            )
            raw = response.choices[0].message.content.strip()
            parsed = json.loads(raw)

            intent = str(parsed.get("intent", "Not Interested")).strip()
            if intent not in ("Interested", "Maybe", "Not Interested"):
                intent = "Not Interested"

            return {
                "intent": intent,
                "confidence": float(parsed.get("confidence", 0.0)),
                "reasoning": str(parsed.get("reasoning", "")),
                "extracted_signals": parsed.get("extracted_signals", []),
                "call_ended_abruptly": bool(parsed.get("call_ended_abruptly", False)),
            }
        except Exception as e:
            logger.error(f"LLM Analysis failed: {e}")
            return {
                "intent": "Not Interested",
                "confidence": 0.0,
                "reasoning": f"LLM Error: {e}",
                "extracted_signals": [],
                "call_ended_abruptly": False,
            }

    def _rule_engine_layer(self, transcript: str, llm_payload: Dict[str, Any]) -> Tuple[float, str, str]:
        """
        Step 3: Rule Engine -> pattern scoring & override logic
        """
        t_lower = transcript.lower()
        current_intent = llm_payload["intent"]
        extracted_signals = [str(s).lower() for s in llm_payload.get("extracted_signals", [])]

        score = 1.0
        override_intent = None
        override_reason = ""

        hard_unavailable_tokens = [
            "not available", "call back", "call later", "not right now", 
            "currently busy", "can't talk", "in a meeting", "stop calling", "wrong number", "not interested"
        ]

        positive_interest_tokens = [
            "interested", "will join", "register", "attend", "coming", "sure i can", "yes"
        ]

        # Check for hard overrides
        has_negative = any(tok in t_lower for tok in hard_unavailable_tokens)
        has_positive = any(tok in t_lower for tok in positive_interest_tokens)

        if current_intent == "Maybe":
            if has_negative and not has_positive:
                override_intent = "Not Interested"
                override_reason = "Rule Engine Override: Detected hard unavailable tokens without positive buffers."
                score = 0.2

        if current_intent == "Interested":
            if has_negative and not has_positive:
                override_intent = "Maybe"
                override_reason = "Rule Engine Override: Downgraded Interested to Maybe due to unavailable tokens."
                score = 0.5

        # Pattern scoring based on signals
        if any("busy" in s for s in extracted_signals):
            score -= 0.3
        if any("callback" in s for s in extracted_signals) or any("call back" in s for s in extracted_signals):
            score -= 0.2

        score = max(0.0, min(1.0, score))
        return score, override_intent, override_reason

    def _decision_engine_layer(self, llm_payload: Dict[str, Any], rule_score: float, overridden_intent: str, override_reason: str) -> Dict[str, Any]:
        """
        Step 4: Decision Engine -> threshold-based actions
        """
        confidence = llm_payload["confidence"]
        base_intent = llm_payload["intent"]
        
        final_intent = overridden_intent if overridden_intent else base_intent
        action = "proceed"
        action_reason = "All thresholds met."

        # Thresholds
        if final_intent == "Interested":
            if confidence < 0.6 or rule_score < 0.5:
                # Too uncertain, downgrade to Maybe for manual safety
                final_intent = "Maybe"
                action = "downgraded_for_safety"
                action_reason = f"Confidence ({confidence}) or Rule Score ({rule_score}) below safe limit for Interested."

        elif final_intent == "Maybe":
            if confidence < 0.4:
                final_intent = "Not Interested"
                action = "downgraded_due_to_low_confidence"
                action_reason = f"Confidence ({confidence}) too low to salvage as lead."

        return {
            "final_intent": final_intent,
            "decision_action": action,
            "decision_reason": action_reason,
            "llm_intent": base_intent,
            "llm_confidence": confidence,
            "llm_reasoning": llm_payload["reasoning"],
            "llm_extracted_signals": llm_payload["extracted_signals"],
            "llm_call_ended_abruptly": llm_payload["call_ended_abruptly"],
            "rule_score": rule_score,
            "rule_override": overridden_intent is not None,
            "rule_override_reason": override_reason
        }

def analyze_ipv_interest_outcome(transcript_text: str, recording_url: str = None, call_id: str = None, company_name: str = "IPV (Inflection Point Ventures)", campaign_context: str = "inviting leads to the IPV Wealth Wise Investor Summit") -> Dict[str, Any]:
    """
    Main entrypoint for backwards compatibility/ease of use.
    """
    prefix = f'[{call_id}] ' if call_id else ''
    print(f"{prefix}Starting analyze_ipv_interest_outcome...")
    analyzer = IPVIntentAnalyzer()
    return analyzer.analyze(transcript_text, recording_url, call_id=call_id, company_name=company_name, campaign_context=campaign_context)
