# Vapi AI Workflow & Backend Implementation Guide

This document provides a comprehensive research summary and implementation guide for creating a Vapi AI Agent using **Vapi Workflows** and integrating it with your **Django Backend** and **Salesforce**.

## 1. Research: Vapi Workflows vs. Assistants

To implement this system, it is crucial to understand the two ways to build agents in Vapi:

1.  **Assistants (Standard)**: Single-prompt agents with attached tools. Good for general conversations but harder to control for strict processes.
2.  **Workflows (Recommended for this Use Case)**: A visual node-based builder. This is ideal for your requirement because it allows us to define a **structured path**:
    *   *Step 1*: Greet User (Dynamic).
    *   *Step 2*: Qualify/Verify details.
    *   *Step 3*: Check Availability (Tool Call).
    *   *Step 4*: Book Meeting (Tool Call) or Handle Rejection.
    *   *Step 5*: End Call.

**Conclusion**: We will use **Vapi Workflows** for the conversation logic and **Django** for the heavy lifting (Salesforce sync, WhatsApp, Email).

---

## 2. System Architecture & Data Flow

### The "Life of a Call"
1.  **Trigger**: Salesforce Event (e.g., Lead Status = "New") -> Django.
2.  **Initiation**: Django -> Vapi API (Start Call with `workflowId` and `variableValues`).
3.  **Conversation**: Vapi Workflow executes nodes.
    *   *User speaks* -> *Vapi Node* -> *Django Tool Endpoint* -> *Vapi Node*.
4.  **Completion**: Call Ends -> Vapi Server Webhook -> Django.
5.  **Post-Processing**: Django -> Salesforce (Log), WhatsApp (Message), Email (SES).

---

## 3. Vapi Workflow Design (Visual Builder)

You will create this in the Vapi Dashboard -> **Workflows** tab.

### Step 3.1: Define Tools (in Vapi Dashboard)
Before building the flow, define the tools your agent needs. Point these to your Django `serverUrl`.

*   **Tool 1: `check_availability`**
    *   **Description**: Checks if a specific time slot is free.
    *   **Parameters**: `date` (string), `time` (string).
    *   **Server URL**: `https://your-django-url.com/api/vapi/tool-call/`
*   **Tool 2: `book_meeting`**
    *   **Description**: Books the meeting on the calendar.
    *   **Parameters**: `date`, `time`, `email`.
    *   **Server URL**: `https://your-django-url.com/api/vapi/tool-call/`

### Step 3.2: Build the Nodes
1.  **Start Node (Say)**:
    *   **Message**: "Hello {{customer_name}}, this is {{agent_name}} from {{company_name}}. I saw you were interested in our services. Do you have a moment to chat?"
    *   **Next Step**: Wait for user input.

2.  **Logic Node (Condition)**:
    *   *If User says "Yes"*: Go to **Gather Info Node**.
    *   *If User says "No"*: Go to **Reschedule Node**.

3.  **Gather Info Node**:
    *   **Prompt**: "Great! I'd love to schedule a demo for you. What time works best next week?"
    *   **Extraction**: Extract `date` and `time` into variables.

4.  **Tool Call Node (`check_availability`)**:
    *   **Input**: `date`, `time`.
    *   **Output**: `is_available` (boolean).

5.  **Branching Node**:
    *   *If `is_available` is True*: Go to **Book Meeting Node**.
    *   *If `is_available` is False*: Go to **Suggest Alternative Node**.

6.  **End Call Node**:
    *   **Message**: "Perfect, I've sent you a confirmation on WhatsApp. Have a great day!"

---

## 4. Django Backend Implementation

### 4.1. Triggering the Call (`views.py`)
Instead of passing a raw `model` or `assistantId`, we now pass a `workflowId`.

```python
def trigger_call(request):
    # ... fetch data from Salesforce/Request ...
    
    payload = {
      "workflowId": "your-workflow-id-from-vapi",
      "phoneNumberId": VAPI_PHONE_NUMBER_ID,
      "customer": {
        "number": customer_phone,
        "name": customer_name
      },
      "assistantOverrides": {
        "variableValues": {
          "customer_name": customer_name,
          "agent_name": agent_name,
          "company_name": company_name
        }
      }
    }
    requests.post("https://api.vapi.ai/call", json=payload, ...)
```

### 4.2. Handling Tool Calls (`tool_views.py`)
Vapi will hit your Server URL when a tool is called in the workflow.

```python
@csrf_exempt
def vapi_tool_handler(request):
    data = json.loads(request.body)
    tool_call = data.get('message', {}).get('toolCall', {})
    function_name = tool_call.get('function', {}).get('name')
    args = json.loads(tool_call.get('function', {}).get('arguments', '{}'))
    
    result = {}
    if function_name == "check_availability":
        # Logic to check Google Calendar
        is_free = check_google_calendar(args['date'], args['time'])
        result = {"is_available": is_free}
        
    elif function_name == "book_meeting":
        # Logic to book event
        event_link = create_google_calendar_event(args)
        result = {"success": True, "link": event_link}

    return JsonResponse({
        "results": [
            {
                "toolCallId": tool_call.get('id'),
                "result": json.dumps(result)
            }
        ]
    })
```

### 4.3. Post-Call Automation (`webhook_views.py`)
This remains similar to the previous plan but is critical for the "After Call" requirements.

```python
def vapi_server_webhook(request):
    # ... extract summary, recording, transcript ...
    
    # 1. Salesforce Sync
    sf.create_task(
        subject="Vapi Call", 
        description=summary, 
        status="Completed"
    )
    
    # 2. WhatsApp (Meta API)
    send_whatsapp_template(
        to=mobile_number, 
        template="call_summary", 
        params=[customer_name, summary]
    )
    
    # 3. Email (SMTP)
    send_email(
        to=email, 
        subject="Your Call Summary", 
        body=f"Hi {customer_name},\n\n{summary}"
    )
```

---

## 5. Step-by-Step Implementation Checklist

1.  **Salesforce Setup**:
    *   Create Connected App.
    *   Set up "Outbound Message" or Apex Trigger to hit `https://your-api.com/call/`.

2.  **Django Setup**:
    *   Implement `trigger_call` view.
    *   Implement `vapi_tool_handler` view.
    *   Implement `vapi_server_webhook` view.
    *   Configure `settings.py` for SMTP, Salesforce, and Google Credentials.

3.  **Vapi Dashboard**:
    *   Create a new **Workflow**.
    *   Define **Tools** (`check_availability`, `book_meeting`) pointing to your Django URL.
    *   Draw the nodes (Start -> Gather -> Tool -> End).
    *   Test the workflow using the "Talk" button in Vapi.

4.  **Testing**:
    *   Trigger a test lead in Salesforce.
    *   Verify the phone rings.
    *   Talk to the agent and book a slot.
    *   Verify:
        *   Google Calendar event created.
        *   Salesforce Task created.
        *   WhatsApp message received.
        *   Email received.

## 6. Required Environment Variables

```env
# Vapi
VAPI_API_KEY=...
VAPI_PHONE_NUMBER_ID=...

# Salesforce
SF_USERNAME=...
SF_PASSWORD=...
SF_SECURITY_TOKEN=...

# Google
GOOGLE_CREDENTIALS_JSON=...

# WhatsApp (Meta)
META_API_TOKEN=...
META_PHONE_ID=...

# Email
EMAIL_HOST=smtp.gmail.com
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...
```
