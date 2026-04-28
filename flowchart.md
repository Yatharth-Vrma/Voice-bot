# Voice Bot Call Flow

## 1. Integrated Lifecycle Overview
- A single orchestration service accepts call requests from dashboards, scripts, or partner apps. Each request carries caller information, preferred voice style, language, persona tags, and campaign context.
- Before dialing, the service enriches the request with an internal agent identity, curated prompts, and knowledge-base handles so every downstream system works with the same context.
- The voice bot experience then unfolds as a closed loop: call placement, live conversation with retrieval-augmented answers, real-time monitoring, analytics, storage, and automated follow-ups.

## 2. Call Preparation & Persona Grounding
- Incoming metadata is normalized so accents, languages, and personas map to canonical options supported by the telephony and TTS stack.
- A registry links each company or campaign to a specific assistant identity. This decides which predefined voice brain, fallback behaviors, and compliance rules will be activated.
- Prompt packs are chosen based on industry and use case. When a Darwix-branded flow is detected, a Gemini override is injected to steer the LLM toward the desired tone, intent capture, and regulation boundaries.
- The opening message is templated with caller-specific details (agent name, organization reference, purpose) to keep the first impression on brand without exposing raw variables.

## 3. Voice Session Orchestration
- The orchestrator crafts a payload for the outbound voice platform that includes the agent identity, telephony handle, customer number, greeting, and all persona metadata.
- Once the provider accepts the payload, the platform dials the target number, streams synthesized speech using the chosen voice, and begins listening for user responses.
- The bot follows a turn-based policy: greet, probe needs, handle objections, confirm outcomes, and wrap with polite closures. Interrupt handling thresholds and sentiment cues get tuned per persona.

## 4. Retrieval-Augmented Answering During the Call
- Whenever the caller asks factual or policy-heavy questions, the voice platform attaches a retrieval request to the assistant identity. This fetches the freshest content that operations teams uploaded through the knowledge-base UI (text snippets, URLs, files).
- Retrieved passages are blended into the LLM prompt alongside the active conversation state, ensuring the spoken reply references real data rather than hallucinations.
- Because the call metadata (language, persona, campaign) travels with each retrieval, the system can pick the correct subset of documents—retail feedback scripts, BFSI compliance rules, or real-estate pre-sales FAQs—without manual toggles.
- The bot confirms critical answers (prices, eligibility, appointment slots) by restating the retrieved facts before moving to the next step, keeping conversations transparent.

## 5. Real-Time Monitoring and Azure Transcription
- When the call spins up, the monitoring link from the telephony provider is forwarded to Azure Cognitive Services. Azure listens to the same audio stream to produce live transcripts with speaker labels.
- Transcripts are relayed through a websocket layer so supervisors can watch the conversation in real time, pause/resume bots if needed, and annotate tricky segments.
- Azure locale selection is automatic: language codes coming from the request dictate which speech model (for example, en-IN or hi-IN) is loaded, improving transcription accuracy for regional voices.

## 6. Post-Call Analytics & Storage
- After hang-up, the telephony platform sends a webhook containing transcripts, analysis scores (interruption handling, talk ratio, issue resolution), and metadata like external numbers.
- The backend validates the signature, extracts the transcript, and converts it into structured `{speaker, text, timestamp}` rows plus conversation-level JSON for dashboards.
- Multiple LLM passes then build a rich summary: overall storyline, category-wise strengths/weaknesses, missed scripts, and suggestions for improvement. Missing sections trigger secondary prompts to fill the gaps.
- Final artifacts include transformed transcripts, summary JSON, call duration, and S3 audio keys. Everything is stored in relational tables so BI tools, internal portals, or partner APIs can fetch the latest insights on demand.

## 7. Knowledge Management & Continuous RAG Supply
- Operations teams enrich the assistant by uploading content through text, URL, or file workflows. Each upload is tied to an agent identity, given a unique label, and synchronized with the conversational AI provider.
- The updated knowledge list is immediately available for the next call’s retrieval requests, meaning frontline staff can push new offers or policy changes without redeploying backend code.
- Because the retrieval layer respects usage modes (reference vs. grounding), the bot can cite documents verbatim when required or simply use them as hidden guidance for tone and intent handling.

## 8. Automated Follow-Ups After Each Call
- When analytics complete, the actions service evaluates whether a callback or email follow-up is needed (e.g., schedule a store visit, share brochures, escalate to human reps).
- Approved actions are saved as scheduled jobs with run times and retry logic. Callbacks reuse the same assistant identity so the customer hears a consistent persona even during follow-ups.
- A lightweight scheduler polls these jobs, executes callbacks via the voice platform, and sends transactional emails through AWS SES. Outcomes are logged back into the call status table so dashboards show a unified history.

## 9. Reporting & External Consumption
- Web dashboards read directly from the stored summaries to show chronologically ordered calls, transcript viewers, sentiment charts, and follow-up states.
- Secure API consumers poll for the next available record, receive both summary and transcript payloads, and acknowledge once their systems ingest the data, preventing duplicates.
- Because audio, transcripts, analytics, RAG sources, and follow-up events all share the same conversation identifier, downstream teams can trace every customer interaction from the initial ring to the last callback.
