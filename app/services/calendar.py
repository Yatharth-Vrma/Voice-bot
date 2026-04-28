import datetime
import os
from google.oauth2 import service_account
from googleapiclient.discovery import build
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

SCOPES = ['https://www.googleapis.com/auth/calendar']

def get_calendar_service():
    """
    Authenticates with Google Calendar API using Service Account.
    """
    creds_path = settings.GOOGLE_SERVICE_ACCOUNT_JSON
    
    if not creds_path or not os.path.exists(creds_path):
        logger.error(f"Google Service Account JSON not found at: {creds_path}")
        return None

    try:
        creds = service_account.Credentials.from_service_account_file(
            creds_path, scopes=SCOPES
        )
        service = build('calendar', 'v3', credentials=creds)
        return service
    except Exception as e:
        logger.error(f"Failed to create Google Calendar service: {e}")
        return None

def check_availability(start_time_iso, end_time_iso, calendar_id='primary'):
    """
    Checks if the calendar is free during the specified time range.
    
    Args:
        start_time_iso (str): Start time in ISO format (e.g., '2023-10-27T14:00:00Z').
        end_time_iso (str): End time in ISO format.
        calendar_id (str): Calendar ID to check (default: 'primary').
        
    Returns:
        bool: True if available, False if busy.
    """
    service = get_calendar_service()
    if not service:
        return False

    body = {
        "timeMin": start_time_iso,
        "timeMax": end_time_iso,
        "items": [{"id": calendar_id}]
    }

    try:
        events_result = service.freebusy().query(body=body).execute()
        calendars = events_result.get('calendars', {})
        busy_intervals = calendars.get(calendar_id, {}).get('busy', [])
        
        return len(busy_intervals) == 0
    except Exception as e:
        logger.error(f"Error checking availability: {e}")
        return False

def create_calendar_event(summary, start_time_iso, end_time_iso, attendee_email=None, description="", calendar_id='primary'):
    """
    Creates an event on the Google Calendar.
    
    Args:
        summary (str): Event title.
        start_time_iso (str): Start time in ISO format.
        end_time_iso (str): End time in ISO format.
        attendee_email (str): Email of the attendee to invite.
        description (str): Event description.
        calendar_id (str): Calendar ID (default: 'primary').
        
    Returns:
        dict: A dictionary containing the HTML link and event ID, or None if failed.
    """
    service = get_calendar_service()
    if not service:
        return None

    event = {
        'summary': summary,
        'description': description,
        'start': {
            'dateTime': start_time_iso,
            'timeZone': 'UTC', # Adjust as needed or make dynamic
        },
        'end': {
            'dateTime': end_time_iso,
            'timeZone': 'UTC',
        },
    }
    
    if attendee_email:
        event['attendees'] = [{'email': attendee_email}]

    try:
        event_result = service.events().insert(calendarId='primary', body=event).execute()
        logger.info(f"Event created: {event_result.get('htmlLink')}")
        return {
            "link": event_result.get('htmlLink'),
            "id": event_result.get('id')
        }
    except Exception as e:
        logger.error(f"Error creating event with attendees: {e}")
        # Retry without attendees if it's a permission issue (Service Account limitation)
        if 'forbiddenForServiceAccounts' in str(e) or '403' in str(e):
            try:
                logger.info("Retrying event creation without attendees...")
                if 'attendees' in event:
                    del event['attendees']
                event_result = service.events().insert(calendarId='primary', body=event).execute()
                logger.info(f"Event created (no attendees): {event_result.get('htmlLink')}")
                return {
                    "link": event_result.get('htmlLink'),
                    "id": event_result.get('id')
                }
            except Exception as retry_e:
                logger.error(f"Error creating event on retry: {retry_e}")
                return None
        return None

def get_alternative_sessions():
    """
    Returns a list of alternative sessions.
    In a real app, this would query the calendar for open slots.
    """
    # Mock data
    return [
        "Thursday, November 30th at 2:00 PM",
        "Friday, December 1st at 10:00 AM",
        "Monday, December 4th at 4:00 PM"
    ]

def set_reminders(event_id, reminders_type):
    """
    Updates an event to set reminders.
    reminders_type: '24h', '1h', or 'both'
    """
    service = get_calendar_service()
    if not service:
        logger.error("Google Calendar service not available for setting reminders.")
        return False
    
    overrides = []
    if reminders_type in ['24h', 'both']:
        overrides.append({'method': 'email', 'minutes': 24 * 60})
    if reminders_type in ['1h', 'both']:
        overrides.append({'method': 'popup', 'minutes': 60})
    
    try:
        event = service.events().get(calendarId='primary', eventId=event_id).execute()
        event['reminders'] = {
            'useDefault': False,
            'overrides': overrides
        }
        
        updated_event = service.events().update(calendarId='primary', eventId=event_id, body=event).execute()
        logger.info(f"Reminders set for event {event_id}. Updated event: {updated_event.get('htmlLink')}")
        return True
    except Exception as e:
        logger.error(f"Error setting reminders for event {event_id}: {e}")
        return False
