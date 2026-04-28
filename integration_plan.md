# Salesforce & Vapi AI Integration Master Plan

This document details the architecture and implementation plan for integrating Salesforce CRM, Vapi AI, WhatsApp Business API, Email (SMTP/SES), and Google Calendar into the existing Django backend. This guide is designed to help you create a flowchart in Eraser.io and implement the system.

## 1. System Architecture Overview

The system orchestrates voice calls via Vapi AI, manages customer data in Salesforce, and performs automated post-call actions.

### Core Components
1.  **Django Backend**: Central orchestrator. Handles webhooks, processes logic, and communicates with all APIs.
2.  **Vapi AI**: Handles the telephony and conversational AI (Voice Agent).
3.  **Salesforce CRM**: Source of truth for customer data. Triggers calls and stores call logs.
4.  **External Services**:
    *   **WhatsApp Business API**: Direct integration via Meta Cloud API for sending messages.
    *   **Email Services**: Support for **SMTP** (Gmail, Outlook, Custom Domain) and **AWS SES**.
    *   **Google Calendar API**: For blocking time slots.

## 2. Workflows & Data Flow

### Scenario A: Automated Call Trigger (Salesforce -> Django -> Vapi)
1.  **Trigger**: A trigger in Salesforce (e.g., Lead status change, new Task) sends a webhook payload to the Django backend endpoint (`/api/trigger-call/`).
2.  **Processing**: Django validates the request, retrieves necessary context (Agent Name, Script, Customer Details), and formats the payload for Vapi.
3.  **Action**: Django calls Vapi API (`POST /call`) to initiate the phone call to the customer.
4.  **Logging**: Django creates a `CallStatus` record to track this active call.

### Scenario B: Post-Call Automation (Vapi -> Django -> Integrations)
1.  **Trigger**: Call ends. Vapi sends a `POST` request to Django's `vapi_server_webhook`.
2.  **Data Ingestion**: Django receives the payload containing recording, transcript, summary, and analysis.
3.  **Processing & Storage**:
    *   Download audio and upload to S3.
    *   Save detailed logs to `PostCallDetails` database.
4.  **Salesforce Sync**:
    *   Authenticate with Salesforce.
    *   Find the Lead/Contact.
    *   Create a **Task/Call Log** with the summary, recording link, and transcript.
5.  **Post-Call Actions** (Parallel Execution):
    *   **WhatsApp**: Send a template message (e.g., "Thanks for talking...") via **WhatsApp Business API**.
    *   **Email**: Send a follow-up email via **SMTP** or SES.
    *   **Calendar**: If a meeting was booked, use **Google Calendar API** to create an event.

## 3. Detailed Implementation Steps

### Step 1: Salesforce Integration
**Goal**: Automate data syncing.
*   **Library**: `simple-salesforce`.
*   **Auth**: JWT Bearer Token or Username/Password/Security Token.
*   **Action**: Sync call summary and recording URL to Salesforce Task object.

### Step 2: Google Calendar Integration
**Goal**: Block calendar slots.
*   **Library**: `google-api-python-client`.
*   **Auth**: Service Account (`credentials.json`).
*   **Action**: Create events based on "Book Meeting" intent in the transcript.

### Step 3: WhatsApp Business API Integration
**Goal**: Send official WhatsApp messages.
*   **Provider**: Meta (Facebook) Cloud API.
*   **Prerequisites**:
    *   Meta Developer Account & Business Manager.
    *   WhatsApp Business Account (WABA).
    *   System User Access Token.
    *   Verified Phone Number ID.
*   **Implementation**:
    *   Endpoint: `POST https://graph.facebook.com/v17.0/{phone_number_id}/messages`
    *   Headers: `Authorization: Bearer {ACCESS_TOKEN}`
    *   Payload:
        ```json
        {
          "messaging_product": "whatsapp",
          "to": "{customer_phone}",
          "type": "template",
          "template": { "name": "call_followup", "language": { "code": "en_US" } }
        }
        ```

### Step 4: Email Integration (SMTP & SES)
**Goal**: Send follow-up emails.
*   **Configuration**: Use Django's built-in email backend.
*   **Settings (`settings.py`)**:
    ```python
    # SMTP Configuration
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    EMAIL_HOST = 'smtp.gmail.com' # or your provider
    EMAIL_PORT = 587
    EMAIL_USE_TLS = True
    EMAIL_HOST_USER = 'your-email@example.com'
    EMAIL_HOST_PASSWORD = 'your-app-password'
    ```
*   **Logic**: Use `send_mail()` function in Django views.

### Step 5: Webhook Orchestration
Update `vapi_server_webhook` to call these services:

```python
def vapi_server_webhook(request):
    # ... save to DB ...
    
    # Salesforce
    sync_to_salesforce(mobile_number, summary, recording_url)
    
    # WhatsApp
    send_whatsapp_template(mobile_number, "post_call_summary")
    
    # Email (SMTP)
    send_mail(
        subject="Call Summary",
        message=summary,
        from_email=settings.EMAIL_HOST_USER,
        recipient_list=[email_id]
    )
    
    # Calendar
    if meeting_detected:
        create_calendar_event(start_time, end_time)
```

## 4. Eraser.io Flowchart Description

1.  **Start**: Salesforce Trigger.
2.  **Process**: Django initiates Vapi Call.
3.  **Event**: Call Ends -> Webhook to Django.
4.  **Parallel Actions**:
    *   **Salesforce**: Create Task (Log Call).
    *   **WhatsApp**: Call Meta Graph API (Send Template).
    *   **Email**: Connect to SMTP Server (Send Mail).
    *   **Calendar**: Call Google Calendar API (Create Event).
5.  **End**: All systems synced.

## 5. Data Storage & Research

*   **Salesforce**: Ensure Custom Fields (`Call_Recording_URL__c`) exist.
*   **WhatsApp**: Templates must be pre-approved by Meta.
*   **SMTP**: If using Gmail, generate an "App Password" if 2FA is enabled.
