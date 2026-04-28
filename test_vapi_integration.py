import os
import django
import json
from unittest.mock import MagicMock, patch

# Setup Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'project.settings')
django.setup()

from django.test import RequestFactory
from app.vapi_views import vapi_tool_handler
from app.views import vapi_server_webhook

def test_check_availability():
    print("Testing check_availability tool...")
    factory = RequestFactory()
    
    payload = {
        "message": {
            "toolCalls": [
                {
                    "id": "call_123",
                    "function": {
                        "name": "check_availability",
                        "arguments": json.dumps({"date": "2023-10-27", "time": "14:00"})
                    }
                }
            ]
        }
    }
    
    request = factory.post(
        '/vapi/tools/', 
        data=json.dumps(payload), 
        content_type='application/json'
    )
    
    # Mock the service function
    with patch('app.vapi_views.check_availability') as mock_check:
        mock_check.return_value = True
        
        response = vapi_tool_handler(request)
        
        assert response.status_code == 200
        data = json.loads(response.content)
        print("Response:", data)
        
        result = json.loads(data['results'][0]['result']) if isinstance(data['results'][0]['result'], str) else data['results'][0]['result']
        assert result['is_available'] == True
        print("✅ check_availability passed")

def test_book_meeting():
    print("\nTesting book_meeting tool...")
    factory = RequestFactory()
    
    payload = {
        "message": {
            "toolCalls": [
                {
                    "id": "call_456",
                    "function": {
                        "name": "book_meeting",
                        "arguments": json.dumps({
                            "date": "2023-10-27", 
                            "time": "14:00",
                            "customer_email": "test@example.com",
                            "customer_name": "John Doe"
                        })
                    }
                }
            ]
        }
    }
    
    request = factory.post(
        '/vapi/tools/', 
        data=json.dumps(payload), 
        content_type='application/json'
    )
    
    with patch('app.vapi_views.create_calendar_event') as mock_create:
        mock_create.return_value = "https://calendar.google.com/event?id=123"
        
        response = vapi_tool_handler(request)
        
        assert response.status_code == 200
        data = json.loads(response.content)
        print("Response:", data)
        
        result = json.loads(data['results'][0]['result']) if isinstance(data['results'][0]['result'], str) else data['results'][0]['result']
        assert result['success'] == True
        assert result['link'] == "https://calendar.google.com/event?id=123"
        print("✅ book_meeting passed")

def test_webhook_notification():
    print("\nTesting webhook notification...")
    factory = RequestFactory()
    
    payload = {
        "message": {
            "type": "end-of-call-report",
            "call": {
                "id": "vapi_call_789",
                "customer": {"number": "+1234567890", "email": "test@example.com"},
                "name": "Test Agent"
            },
            "artifact": {
                "analysis": {
                    "summary": "The customer was interested in the product."
                },
                "recordingUrl": "https://example.com/rec.mp3"
            }
        }
    }
    
    request = factory.post(
        '/webhook/vapi/server/', 
        data=json.dumps(payload), 
        content_type='application/json'
    )
    
    with patch('app.views.send_mail') as mock_email, \
         patch('app.views._process_post_call_artifacts') as mock_process, \
         patch('app.views._fetch_vapi_call_details') as mock_fetch, \
         patch('app.views.ingest_post_call_to_frontend') as mock_ingest, \
         patch('app.views.CallStatus') as mock_call_status:
        
        mock_process.return_value = {
            "s3_key": "s3_key_123",
            "ingestion_recording_ref": "https://example.com/rec.mp3",
            "duration_seconds": 120,
            "transformed_transcript": [],
            "summary_json": "{}",
            "mobile_number": "+1234567890",
            "email_id": "test@example.com",
            "company_name": "Test Agent",
        }
        
        # Mock CallStatus query
        mock_qs = MagicMock()
        mock_qs.first.return_value = None # Simulate no existing status
        mock_call_status.objects.filter.return_value = mock_qs
        
        response = vapi_server_webhook(request)
        
        assert response.status_code == 200
        

        mock_email.assert_called_once()
        print("✅ Webhook notification passed")

if __name__ == "__main__":
    try:
        test_check_availability()
        test_book_meeting()
        test_webhook_notification()
        print("\n🎉 All tests passed!")
    except Exception as e:
        print(f"\n❌ Test failed: {e}")
