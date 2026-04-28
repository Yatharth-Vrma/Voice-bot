# Assistant Onboarding Playbook (`/call/` Flow)

This document explains common onboarding workflows for the `/call/` API path:

1. Add a new assistant ID and first-message routing.
2. Add a local system prompt (`.md`) for an assistant ID.
3. Add/extend Darwix Direct routing (works even when `company` is missing).

It is based on the current implementation in:
- `app/views.py`
- `app/agent_registry.py`
- `app/vapi_config.py`

---

## 1) Add A New Assistant ID + First Message Routing

Use this flow when you want a new assistant to be callable through `/call/` and speak the correct first message.

### Step 1: Register the company-to-assistant mapping
Edit `app/agent_registry.py`:
- Add the company name and assistant ID in `_AGENT_ID_BY_COMPANY`.

Example:
```python
_AGENT_ID_BY_COMPANY = {
    ...
    "New Company": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
}
```

Why: `trigger_call` calls `resolve_agent_id(company_name)` to get the base assistant ID.

### Step 2: Register Vapi credential profile for that assistant ID
Edit `app/vapi_config.py`:
- Add the same assistant ID to `ASSISTANT_ID_TO_PROFILE`.
- Choose profile (`"DEV"` or `"KUNAL"` or as per environment setup).

Example:
```python
ASSISTANT_ID_TO_PROFILE = {
    ...
    "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx": "DEV",  # New Company
}
```

Why: `resolve_vapi_credentials(assistant_id)` selects API key + phone number ID from this map.

### Step 3: Add first-message templates to `COMPANY_GREETING_MAP`
Edit `app/views.py` in `COMPANY_GREETING_MAP`:
- Add normalized company key block with language variants (`en`, `hi`, etc.).
- Use template vars if needed: `{{agent_name}}`, etc.

Example:
```python
COMPANY_GREETING_MAP = {
    ...
    _normalize_company_name("New Company"): {
        "en": "Hello, this is {{agent_name}} from New Company. How may I help you?",
        "hi": "नमस्ते, मैं {{agent_name}} New Company से बोल रही हूँ। मैं आपकी कैसे सहायता कर सकती हूँ?",
    },
}
```

Why: `_resolve_first_message(...)` picks from this map for standard company-level greetings.

### Step 4: Add specialized routing only if required
Only do this if one company has multiple assistants by `industry`/`useCase`.

Edit `app/views.py`:
- In `trigger_call`, add routing logic to override `AGENT_ID` based on request fields.
- In `_resolve_first_message`, add matching branch to return a specialized first message.

Current examples in code:
- Darwix: welfare survey / safety agent
- Motilal Oswal: lead qualification / cx

### Step 5: Validate end-to-end
Run at least:
```bash
python -m py_compile app/views.py app/agent_registry.py app/vapi_config.py
```

Then test `/call/` with payload containing:
- `company`
- `industry` and `useCase` (if specialized)
- `agent_name`, `language`

Check logs:
- `Resolved agent id ...`
- Vapi payload has expected `assistantId`
- First message matches expected company/use-case route.

---

## 2) Add A Local System Prompt For An Assistant ID

Use this flow when you want to override the assistant system prompt from local markdown instead of dashboard/default prompt behavior.

### Step 1: Create prompt file
Create file:
`prompts/assistants/<company>/<assistant-id>.md`

Example:
`prompts/assistants/tally/71e3ab6a-0c64-4571-965b-21f42d411059.md`

You can use template variables (rendered at runtime):
- `{{agent_name}}`
- `{{client_name}}`
- `{{client_gender}}`
- `{{company_name}}`
- `{{language}}`
- `{{email}}`
- `{{customer_phone}}`
- `{{voice_id}}`
- `{{agent_id}}`
- `{{company_id}}` (if present)
- `{{personality}}` (if present)
- `{{agent_gender}}` (if present)

### Step 2: Map assistant ID to prompt path
Edit `app/views.py` in `ASSISTANT_LOCAL_PROMPT_FILES`:
- Add assistant ID and relative file path.

Example:
```python
ASSISTANT_LOCAL_PROMPT_FILES = {
    ...
    "71e3ab6a-0c64-4571-965b-21f42d411059": "tally/71e3ab6a-0c64-4571-965b-21f42d411059.md",
}
```

### Step 3: Mark status comment (team convention)
Edit `app/vapi_config.py`:
- On same assistant ID line in `ASSISTANT_ID_TO_PROFILE`, add/update done note.

Example:
```python
"71e3ab6a-0c64-4571-965b-21f42d411059": "DEV",  # Tally (DONE: local /call system prompt mapped)
```

### Step 4: Validate
Run:
```bash
python -m py_compile app/views.py app/vapi_config.py
```

Call `/call/` and verify:
- `assistantOverrides.model.messages[0].content` comes from your `.md` prompt.
- Template placeholders are replaced in runtime payload.

---

## 3) Darwix Direct Onboarding (No `company` Required)

Use this flow when the caller payload does not send `company`, and routing should still work from `industry + useCase` (or explicit `assistant_id`).

### Current Darwix Direct Routing Points

- Assistant resolution: `app/views.py::_resolve_assistant_context`
- Industry/use-case -> assistant map: `app/views.py::USE_CASE_ASSISTANT_ID_MAP`
- Industry/use-case -> prompt file map: `app/prompt_selector.py::_PROMPT_FILES`
- Optional explicit override from payload: `assistant_id` / `assistantId` / `agent_id`

### Step 1: Add assistant credential profile

Edit `app/vapi_config.py`:
- Add the new assistant ID in `ASSISTANT_ID_TO_PROFILE`.
- Choose profile (`DEV`/`KUNAL`) as required.

### Step 2: Add Darwix Direct assistant routing

Edit `app/views.py` in `USE_CASE_ASSISTANT_ID_MAP`:
- Add new `(industry, useCase)` pair mapped to your new assistant ID.
- Keep keys normalized style (lowercase words, spaces instead of `-`/`_`).

Example:
```python
USE_CASE_ASSISTANT_ID_MAP = {
    ...
    ("bfsi", "renewals"): "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
}
```

### Step 3: Add prompt file for the new Darwix use case

Create prompt markdown under:
- `prompts/assistants/darwix/<use_case_file>.md`

Then edit `app/prompt_selector.py` in `_PROMPT_FILES`:
- Map the same normalized pair to the new path.

Example:
```python
_PROMPT_FILES = {
    ...
    ("bfsi", "renewals"): "assistants/darwix/bfsi_renewals.md",
}
```

### Step 4 (Optional): Force a dedicated local prompt by assistant ID

If you want assistant-ID-specific prompt precedence (independent of pair mapping), add:
- `app/views.py::ASSISTANT_LOCAL_PROMPT_FILES`

Example:
```python
ASSISTANT_LOCAL_PROMPT_FILES = {
    ...
    "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx": "darwix/bfsi_renewals.md",
}
```

### Step 5 (Optional): Add specialized first message behavior

If this new Darwix agent needs a unique first message:
- Add constant/message in `app/views.py`
- Branch in `_resolve_first_message(...)` by `industry/use_case`

### Step 6: Validate payload behaviors

Test both request styles:

1. Pair-based (no `company`):
```json
{
  "action": "make_call",
  "industry": "bfsi",
  "useCase": "renewals",
  "agent_name": "Priya",
  "client_name": "Aman",
  "client_gender": "Male"
}
```

2. Explicit assistant override:
```json
{
  "action": "make_call",
  "assistant_id": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
  "industry": "bfsi",
  "useCase": "renewals"
}
```

Expected:
- `assistantId` resolves to your new agent
- Prompt is loaded from `prompts/assistants/darwix/...`
- Dynamic placeholders are rendered in `firstMessage` and model prompt

---

## Prompt Selection Precedence (Current Behavior)

Inside `trigger_call`:

1. Resolve assistant by priority:
   - `assistant_id`/`assistantId`/`agent_id` from payload (if present)
   - company-based routing (if `company` is present)
   - Darwix Direct `industry/useCase` map (when `company` is missing)
2. Try local prompt by assistant ID (`ASSISTANT_LOCAL_PROMPT_FILES`).
3. If local prompt is not found, fallback to `build_gemini_model_override(...)` via pair mapping.
4. If neither applies, assistant runs without model override (dashboard/default behavior).

Important caveat:
- `company_label == "IPV"` logic later sets `assistant_overrides["model"]["messages"]` for KB behavior, so IPV-specific model messages may override earlier model message settings.

---

## Quick Checklist

For new assistant + first message:
- [ ] Added in `app/agent_registry.py`
- [ ] Added in `app/vapi_config.py`
- [ ] Added in `COMPANY_GREETING_MAP` in `app/views.py`
- [ ] Added specialized routing (if needed) in `trigger_call` + `_resolve_first_message`
- [ ] Syntax check passed
- [ ] `/call/` tested

For local prompt:
- [ ] Prompt file created under `prompts/assistants/...`
- [ ] Added mapping in `ASSISTANT_LOCAL_PROMPT_FILES` (`app/views.py`)
- [ ] Added done-comment in `app/vapi_config.py`
- [ ] Syntax check passed
- [ ] `/call/` tested with payload inspection

For Darwix Direct (no-company payload):
- [ ] Added assistant ID in `app/vapi_config.py`
- [ ] Added pair -> assistant in `app/views.py::USE_CASE_ASSISTANT_ID_MAP`
- [ ] Added pair -> prompt path in `app/prompt_selector.py::_PROMPT_FILES`
- [ ] Prompt file created under `prompts/assistants/darwix/`
- [ ] Syntax check passed
- [ ] Tested both pair-based and `assistant_id` payloads
