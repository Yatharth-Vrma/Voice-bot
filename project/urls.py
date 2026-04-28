from django.contrib import admin
from django.urls import path, include

from app.views import (
    CheckCallStatus,
    api_data,
    call_details_view,
    eleven_init,
    elevenlabs_action_webhook,
    elevenlabs_postcall_webhook,
    transcript_viewer,
    trigger_call,
    twilio_stream,
    update_f2f_status,
    vapi_postcall_webhook,
    vapi_server_webhook,
    start_campaign_view,
    start_ipv_meta_campaign_view,
    start_ipv_reminder_campaign_view,
    start_ipv_consultation_campaign_view,
    start_ipv_ahmedabad_campaign_view,
)
from app.web_session_views import web_vapi_session, web_vapi_tester, vapi_sdk_proxy
from app.knowledge_base_views import (
    upload_file_knowledge_base,
    upload_text_knowledge_base,
    upload_url_knowledge_base,
)
from app.vapi_kb_views import custom_knowledge_base_search
from app.vapi_views import vapi_tool_handler
from django.conf import settings
from django.views.static import serve

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('app.urls')), # Include the app-specific URLs (Pub/Sub)
    path('twilio/stream/', twilio_stream),
    path('elevenlabs/initiate/', eleven_init),
    path('call/', trigger_call, name='trigger-call'),
    path('transcripts/', call_details_view, name='call_details_view'),
    path('webhook/post-call/', elevenlabs_postcall_webhook, name='post_call_webhook'),
    path('webhook/vapi/post-call/', vapi_postcall_webhook, name='vapi_post_call_webhook'),
    path('webhook/vapi/server/', vapi_server_webhook, name='vapi_server_webhook'),
    path('api_data/', api_data, name='api_data'),
    path('update_f2f_status/', update_f2f_status, name='update_f2f_status'),
    path('call_status/', CheckCallStatus, name='call_status'),
    path('elevenlabs/action/', elevenlabs_action_webhook, name='elevenlabs_action_webhook'),
    path('knowledge-base/text/', upload_text_knowledge_base, name='knowledge_base_text'),
    path('knowledge-base/url/', upload_url_knowledge_base, name='knowledge_base_url'),
    path('knowledge-base/file/', upload_file_knowledge_base, name='knowledge_base_file'),
    path('transcript-viewer/<str:call_id>/', transcript_viewer, name='transcript_viewer'),
    path('api/vapi/web-session/', web_vapi_session, name='vapi_web_session'),
    path('vapi/web-test/', web_vapi_tester, name='vapi_web_tester'),
    path('vapi/sdk.js', vapi_sdk_proxy, name='vapi_sdk_proxy'),
    path('vapi/tools/', vapi_tool_handler, name='vapi_tool_handler'),
    path('api/start-campaign/', start_campaign_view, name='start_campaign'),
    path('api/start-ipv-meta-campaign/', start_ipv_meta_campaign_view, name='start_ipv_meta_campaign'),
    path('api/start-ipv-reminder-campaign/', start_ipv_reminder_campaign_view, name='start_ipv_reminder_campaign'),
    path('api/start-ipv-consultation-campaign/', start_ipv_consultation_campaign_view, name='start_ipv_consultation_campaign'),
    path('api/start-ipv-ahmedabad-campaign/', start_ipv_ahmedabad_campaign_view, name='start_ipv_ahmedabad_campaign'),
    path('vapi/custom-kb/ipv/', custom_knowledge_base_search, name='custom_knowledge_base_search'),
]

# Static files serving fallback (useful with DEBUG=False in dev)
urlpatterns += [
    path('static/<path:path>', serve, {'document_root': settings.BASE_DIR / 'app' / 'static'}),
]
