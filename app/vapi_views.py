import json
import logging
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.core.mail import send_mail
from django.conf import settings
from dateutil import parser
import datetime

from app.services.calendar import check_availability, create_calendar_event, get_alternative_sessions, set_reminders

logger = logging.getLogger(__name__)

@csrf_exempt
def vapi_tool_handler(request):
    """
    Handles tool calls from Vapi.
    Expected tools: 'check_availability', 'book_meeting'
    """
    if request.method != 'POST':
        return JsonResponse({"error": "Method not allowed"}, status=405)

    try:
        data = json.loads(request.body)
        message = data.get('message', {})
        tool_call_list = message.get('toolCalls', [])
        
        # Vapi might send a single toolCall object or a list. 
        # The documentation says 'toolCalls' is a list in the Server URL payload.
        # But sometimes it might be just 'toolCall' in older versions? 
        # Let's handle the list format as per recent docs.
        
        results = []
        
        for tool_call in tool_call_list:
            function = tool_call.get('function', {})
            function_name = function.get('name')
            arguments = function.get('arguments', {})
            
            # Arguments come as a dict directly in the payload from Vapi Server URL
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    pass

            tool_result = {}
            
            if function_name == "check_availability":
                date_str = arguments.get('date')
                time_str = arguments.get('time')
                
                # Simple parsing logic - enhance as needed
                try:
                    dt_str = f"{date_str} {time_str}"
                    start_dt = parser.parse(dt_str)
                    end_dt = start_dt + datetime.timedelta(minutes=30) # Assume 30 min slots
                    
                    is_available = check_availability(
                        start_dt.isoformat(), 
                        end_dt.isoformat()
                    )
                    tool_result = {"is_available": is_available}
                except Exception as e:
                    logger.error(f"Error in check_availability: {e}")
                    tool_result = {"is_available": False, "error": str(e)}

            elif function_name == "book_meeting":
                date_str = arguments.get('date')
                time_str = arguments.get('time')
                customer_email = arguments.get('customer_email')
                customer_name = arguments.get('customer_name')
                
                try:
                    dt_str = f"{date_str} {time_str}"
                    start_dt = parser.parse(dt_str)
                    end_dt = start_dt + datetime.timedelta(minutes=30)
                    
                    result = create_calendar_event(
                        summary=f"Meeting with {customer_name}",
                        start_time_iso=start_dt.isoformat(),
                        end_time_iso=end_dt.isoformat(),
                        attendee_email=customer_email,
                        description="Booked via Vapi Voice Agent"
                    )
                    
                    if result:
                        tool_result = {"success": True, "link": result.get('link'), "event_id": result.get('id')}
                    else:
                        tool_result = {"success": False, "error": "Failed to create event"}
                except Exception as e:
                    logger.error(f"Error in book_meeting: {e}")
                    tool_result = {"success": False, "error": str(e)}

            elif function_name == "get_alternative_sessions":
                try:
                    sessions = get_alternative_sessions()
                    tool_result = {"sessions": sessions}
                except Exception as e:
                    logger.error(f"Error in get_alternative_sessions: {e}")
                    tool_result = {"error": str(e)}

            elif function_name == "set_reminders":
                event_id = arguments.get('event_id')
                reminders_type = arguments.get('reminders_type') # '24h', '1h', 'both'
                
                try:
                    success = set_reminders(event_id, reminders_type)
                    tool_result = {"success": success}
                except Exception as e:
                    logger.error(f"Error in set_reminders: {e}")
                    tool_result = {"success": False, "error": str(e)}
            
            else:
                tool_result = {"error": f"Unknown function: {function_name}"}

            results.append({
                "toolCallId": tool_call.get('id'),
                "result": tool_result
            })

        # Return the response in the format Vapi expects
        # For Server URL, we return a 'results' list
        response_data = {
            "results": results
        }
        return JsonResponse(response_data)

    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    except Exception as e:
        logger.error(f"Unexpected error in vapi_tool_handler: {e}")
        return JsonResponse({"error": str(e)}, status=500)

@csrf_exempt
def vapi_server_webhook(request):
    """
    Handles Vapi Server Webhooks (e.g., call.completed).
    """
    if request.method != 'POST':
        return JsonResponse({"error": "Method not allowed"}, status=405)

    try:
        data = json.loads(request.body)
        message = data.get('message', {})
        type_ = message.get('type')
        
        if type_ == "end-of-call-report":
            # Extract details
            analysis = message.get('analysis', {})
            summary = analysis.get('summary', "No summary provided.")
            customer = message.get('customer', {})
            customer_number = customer.get('number')
            
            # We might need to extract email from the conversation artifacts or variables
            # For now, let's assume it's passed in artifact or we just send SMS
            
            # 1. Send WhatsApp Summary
            # if customer_number:
            #     # Format: "Hi! Here is the summary of our call: ..."
            #     whatsapp_body = f"Thanks for speaking with us! Here's a summary: {summary}"
            #     # send_whatsapp_message(customer_number, whatsapp_body)
            
            # 2. Send Email (if email is known - maybe from variables?)
            # Let's check if 'email' is in the call inputs or extracted data
            # This depends on how we stored it. For now, I'll check a hypothetical variable.
            # artifact = message.get('artifact', {})
            # email = artifact.get('variables', {}).get('email')
            
            # if email:
            #     send_mail(
            #         subject="Call Summary",
            #         message=summary,
            #         from_email=settings.EMAIL_HOST_USER,
            #         recipient_list=[email],
            #         fail_silently=True
            #     )
                
        return JsonResponse({"status": "ok"})

    except Exception as e:
        logger.error(f"Error in vapi_server_webhook: {e}")
        return JsonResponse({"error": str(e)}, status=500)
