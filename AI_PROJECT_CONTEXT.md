# 1. Project Manifesto
* **Core Purpose:** This project implements a Django-based voice agent platform that orchestrates outbound/inbound programmatic phone calls using ElevenLabs and Vapi voice platforms, performs realtime transcription and LLM analysis, persists call artifacts, and pushes structured call analytics to a frontend ingestion endpoint.
* **Tech Stack:**
  - Languages: Python (3.x)
  - Frameworks: Django (5.x), Django Channels
  - ASGI servers: Daphne (used with Channels)
  - Async/HTTP: aiohttp, httpx, requests
  - LLMs & tooling: OpenAI SDK, langchain, langchain-openai, langchain_community, elevenlabs SDK
  - Audio/transcription: azure-cognitiveservices-speech, pydub
  - Storage & infra: boto3 (S3), Redis channel layer (optional), MySQL (mysqlclient)
  - Other: Twilio (django-twilio & twilio), chromadb (via langchain_community)
  - Container & orchestration: Dockerfile, docker-compose.yml

* **Architecture Pattern:** Monolithic Django application with a modular service layer (services/). The app exposes HTTP webhooks and trigger endpoints, uses Channels for realtime websockets, and isolates domain logic into `app/services` modules.

# 2. File System Topology
Key files and responsibilities:

- `Dockerfile`, `docker-compose.yml`, `entrypoint.sh` - containerization and runtime orchestration.
- `requirements.txt` - pinned dependencies (source for package versions).
- `main.py` - small script that demonstrates calling the `trigger_call` endpoint for testing.
- `manage.py` - Django management script.

- `project/`
  - `settings.py` - environment-driven configuration: DB (MySQL), S3, ELEVEN_API_KEY, OPENAI_API_KEY, VAPI_API_KEY, channel layers toggles and paths.
  - `asgi.py`, `wsgi.py`, `routing.py`, `urls.py` - application entrypoints and Channels routing.

- `app/` (core application):
  - `models.py` - `PostCallDetails`, `CallStatus`, `ScheduledTask`, `FrontendIngestionRecord`.
  - `views.py` - main HTTP and webhook handlers; includes `trigger_call`, `elevenlabs_postcall_webhook`, `_process_post_call_artifacts` and transcription & ingestion flows.
  - `vapi_views.py` - Vapi tools and server webhook handler.
  - `vapi_kb_views.py` - custom knowledge base search endpoint for Vapi; integrates `rag_service`.
  - `knowledge_base_views.py` - upload and attach KB documents to ElevenLabs agents.
  - `utils.py` - transcript normalization and LLM helper wrappers (e.g., `process_transcript`, `agent_summary_analysis`).
  - `azure_transcriber.py` - start realtime transcription bridge (Azure STT) using monitor.listenUrl.
  - `services/` - domain helpers:
    - `frontend_ingestion.py` - constructs & sends ingestion form to external URL and logs attempts.
    - `rag_service.py` - singleton wrapper over a persisted Chroma vector DB using Azure embeddings.
    - `llm_analysis.py` - OpenAI-based classifiers and JSON extractor utilities used by campaigns.
    - other campaign & helper modules: `campaign_service.py`, `call_limiter.py`, `csv_utils.py`, `whatsapp.py`.

- `scripts/` - ingestion & registration utilities: `ingest_kb.py`, `register_kb.py` (populate vectorstore / ElevenLabs KBs).
- `sheet/` - campaign CSVs consumed to enrich frontend ingestion payloads.

# 3. Data Flow & State Management

* **Entry Points:**
  - `POST /call/` -> `app.views.trigger_call` (creates outbound Vapi call)
  - `POST /webhook/post-call/` -> `app.views.elevenlabs_postcall_webhook` (ElevenLabs post-call)
  - `POST /webhook/vapi/post-call/` -> Vapi server webhook
  - `POST /vapi/custom-kb/ipv/` -> `app.vapi_kb_views.custom_knowledge_base_search` (runtime KB retrieval)

* **Data lifecycle (summary):**
  - Trigger -> call created at Vapi (payload built in `trigger_call`) -> call executed -> provider webhook -> webhook handler normalizes transcript -> run LLM analysis (`agent_summary_analysis`, `llm_analysis`), process transcript into audio segments (`process_transcript`), optionally download audio and upload to S3, persist `PostCallDetails`, update `CallStatus`, call `ingest_post_call_to_frontend`.

* **State management:**
  - Persistent: Django models in MySQL.
  - Transient: in-memory call limiter, Channels connection state (optionally backed by Redis if configured), singleton RAGService with Chroma connection.

# 4. Critical Logic & Business Rules

Selected complex components and the logic behind them (pseudocode-style):

1) `_process_post_call_artifacts` (app/views.py)
   - Input: conversation_id, transcript (various shapes), mobile_number, email_id, company_name, recording_url, duration_seconds, defer_frontend_ingestion
   - Steps:
     - extracted_data, conversation_data = _normalize_transcript_turns(transcript)
     - summary_analysis = agent_summary_analysis(json.dumps(conversation_data))
     - For each category in ["interruption_handling","script_compliance","conversational_control_and_recovery"]:
         - If missing/insufficient: run `solution()` to produce suggestions; pass through `purify_ivy_response()` for formatting and insert into summary.
     - output = process_transcript(extracted_data)
     - transformed_transcript = transform_transcript(output)
     - If ENABLE_S3_UPLOAD and recording_url: download recording, upload to S3, compute s3_key
     - structured_data = generate_json_structure(...)  # builds frontend-ready payload
     - Persist PostCallDetails with transcript and output
     - Trigger `ingest_post_call_to_frontend` unless deferred

   - Notes: LLM augmentation is used aggressively; failures fall back to heuristics. Uploads and ingestion are best-effort but persisted in DB.

2) `process_transcript` (app/utils.py)
   - Normalizes list of turns into deterministic audio segments and full transcription.
   - Ensures monotonic timestamps, fills missing times, and uses a 5-second fallback for final segment durations.

3) `llm_analysis` functions (app/services/llm_analysis.py)
   - Each function composes a strict prompt asking the LLM to return JSON with predefined keys.
   - The code tries `json.loads` on model output and has heuristics to extract braces if the model emits extraneous commentary.
   - Date/time normalization uses `_normalize_date_time` which maps ordinal words and partial dates into a canonical "D Month YYYY h:mm AM/PM" format, defaulting missing year to 2025.

4) `RAGService` and `custom_knowledge_base_search` (app/services/rag_service.py, app/vapi_kb_views.py)
   - `RAGService` is a lazy singleton that initializes a Chroma vector DB (persisted under `kb_data/ipv_vector_store`) using AzureOpenAIEmbeddings.
   - `custom_knowledge_base_search` first classifies whether a KB search is needed using an LLM; if so, it calls `rag_service.search_documents(query)` and returns doc extracts to Vapi.

# 5. External Interface Specification

* **API Endpoints (selected):**
  - `POST /call/` (`trigger_call`)
    - Payload fields (form or JSON): `to`, `voice_id`, `agent_name`, `email`, `company`, `language`, `gender`, `agent_personality`, `industry`, `useCase`.
    - Behavior: resolves agent ID, sets model overrides, calls Vapi `POST https://api.vapi.ai/call` with `VAPI_API_KEY` and returns response (extracting conversation id when present).

  - `POST /webhook/post-call/` (`elevenlabs_postcall_webhook`)
    - Expects `ElevenLabs-Signature` header: format includes `t=<timestamp>,v0=<hex>`; server validates with HMAC-SHA256 using `ELEVEN_SECRET` and enforces a 5-minute window.

  - `POST /vapi/custom-kb/ipv/` (`custom_knowledge_base_search`)
    - Input: Vapi formatted `message` that includes `messagesOpenAIFormatted` or `messages`.
    - Output: `{ "documents": [ {"content": ..., "similarity": float }, ... ] }` — small list of retrieved docs.

* **Database Schema (implied from `app/models.py`):**
  - `PostCallDetails`:
    - `id` (autogen), `phone_number` (varchar), `conversation_id` (varchar), `call_time` (datetime auto_now_add), `s3_key` (varchar), `transcript` (JSONField), `output_structure` (Text), `api_data_status` (int)
  - `CallStatus`:
    - `id`, `conversation_id`, `status` (choices: in_progress|completed), `email_id`, `phone_number`, `company_name`
  - `ScheduledTask`:
    - `action` (choices schedule_callback|send_email), `payload` (JSONField), `run_at` (DateTime), `status`, `attempts`, `last_error`, `created_at`, `updated_at`
  - `FrontendIngestionRecord`:
    - `conversation_id` unique, `payload` (JSON), `response_status` (int), `response_body` (Text), `error_message`, `success` (bool), `attempts`, `last_attempt_at`.

* **Env Variables (collected from `project/settings.py` and `.env`):**
  - `DEBUG` - toggles debug.
  - `SECRET_KEY` - Django secret.
  - `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` - Twilio credentials.
  - `ELEVEN_API_KEY` - ElevenLabs API key.
  - `OPENAI_API_KEY` - OpenAI API key used by `llm_analysis` and many utilities.
  - `ELEVEN_PHONE_NUMBER_ID`, `ELEVEN_ACTION_WEBHOOK_SECRET`, `ELEVEN_SECRET` - ElevenLabs phone and webhook secrets.
  - `VAPI_API_KEY`, `VAPI_PHONE_NUMBER_ID`, `VAPI_PUBLIC_API_KEY` - Vapi credentials.
  - `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `REGION_NAME`, `BUCKET` - S3 upload credentials and bucket.
  - `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION`, `AZURE_SPEECH_LOCALE` - Azure Speech config for realtime transcription.
  - `FRONTEND_INGESTION_URL`, `FRONTEND_ACCOUNT_LIST`, `FRONTEND_SOURCE_ID` - frontend ingestion endpoint + defaults.
  - Email SMTP: `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`.
  - Optional toggles: `USE_REDIS_CHANNEL_LAYER`, `REDIS_HOST`, `REDIS_PORT`, `ENABLE_S3_UPLOAD`.

# 6. "Gotchas" & Technical Debt
Explicit issues, assumptions, and traps that an AI consumer must be aware of:

- Secrets and Credentials in Repo: The `.env` file and `project/settings.py` contain example secrets and API keys. Treat them as placeholders / risk of leakage. Real deployments should use secrets manager and avoid committing `.env` to VCS.

- Mixed LLM Clients and Models:
  - The code uses multiple LLM integration patterns: plain `openai` SDK (`OpenAI(api_key=...)`) and `langchain_openai.ChatOpenAI`/langchain structured outputs. There are explicit references to `gpt-4o-mini`, `gpt-5-mini` in code and langchain structured outputs in `utils.py`. This multiplicity means model behavior and output schema expectations vary across calls. Expect non-deterministic outputs and varied parsing strategies across functions.

- Heuristic Parsing & LLM Output Fragility:
  - Several functions assume the model returns strict JSON and attempt `json.loads`; they also implement fragile heuristics (extract braces) if model emits commentary. This is a frequent source of errors.

- Hardcoded Defaults and Magic Values:
  - Default year `2025` is used when normalizing partial dates in `_normalize_date_time`.
  - Several fixed agent IDs and KB IDs are present (e.g., `DARWIX_WELFARE_SURVEY_ASSISTANT_ID`, an IPV_KB_ID in `trigger_call`) that may differ from production values.
  - `RAGService` uses hardcoded Azure endpoint/keys inside `rag_service.py` rather than `settings.py`.

- RAG vector store lifecycle:
  - `RAGService` expects a persisted Chroma DB under `kb_data/ipv_vector_store`. If absent it prints a warning and returns empty search results. The ingestion scripts under `scripts/` populate this; forgetting to run them will cause the KB endpoint to return no docs.

- Signature Verification Assumptions:
  - ElevenLabs webhook verification expects header `ElevenLabs-Signature` with a precise `t,v0` format; variations in provider header formats will result in 403 responses. Timestamp tolerance is 5 minutes.

- S3 Upload Robustness:
  - `s3_boto_upload` is referenced in views but not defined in the same file; search for its definition. The code attempts presigned URL fallback, and the frontend ingestion builds an accessible recording URL via presigning. Failing S3 uploads means ingestion relies on the provider recording URL.

- Concurrency & Rate Limiting:
  - Call concurrency control is in-process (`call_limiter`) and may not be safe across multiple workers unless Redis-backed counters are used. This can lead to accidental over-provisioning of concurrent calls in multi-process deployments.

- Tests and CI:
  - There are test scripts (`test_kb_relevancy.py`, `test_rag.py`) but no structured pytest suite in the repo root; run these scripts manually to validate ingestion behavior.

---
This file is intended for machine consumption: it maps structural relationships, critical code paths, environment variables, and the major pitfalls an automated agent must consider when interacting with or modifying the codebase.

If you want, I can now:
- run a quick grep to locate `s3_boto_upload` and `transform_transcript` definitions and patch missing references; or
- run the repository tests / validation scripts listed under `scripts/` and report results.

File generated: [AI_PROJECT_CONTEXT.md](AI_PROJECT_CONTEXT.md)
