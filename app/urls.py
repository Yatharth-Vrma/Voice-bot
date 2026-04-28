from django.urls import path
from app.pubsub import (
    pubsub_dashboard, 
    pubsub_dashboard_live,
    pubsub_api_console,
    pubsub_download_leads,
    pubsub_download_results,
    pubsub_add_lead_form, 
    pubsub_process_lead, 
    pubsub_process_batch,
    pubsub_stop_auto_caller,
    pubsub_process_selected_leads,
    pubsub_delete_lead,
    pubsub_delete_selected_leads,
    pubsub_delete_result,
    pubsub_delete_selected_results,
    pubsub_delete_failed_leads,
    pubsub_delete_fetched_results,
    api_push_lead,
    api_pull_results
)
from app.views import recording_redirect
from iifl.views import (
    iifl_campaign_page,
    iifl_download_results,
    iifl_leads_api,
    iifl_start_calling,
    iifl_stop_calling,
    iifl_upload_csv,
)
from app.stats_views import (
    get_call_send_up_stats, 
    get_failure_stats, 
    get_failure_reasons,
    get_journey_stats
)

urlpatterns = [
    # URL Shortener Redirect (with optional .wav extension)
    path('r/<str:short_id>', recording_redirect, name='recording_redirect'),
    
    # 1. Internal Dashboard UI
    path('api/pubsub/dashboard/', pubsub_dashboard, name='pubsub_dashboard'),
    path('api/pubsub/dashboard/live/', pubsub_dashboard_live, name='pubsub_dashboard_live'),
    path('api/pubsub/dashboard/api-console/', pubsub_api_console, name='pubsub_api_console'),
    path('api/pubsub/dashboard/download-leads/', pubsub_download_leads, name='pubsub_download_leads'),
    path('api/pubsub/dashboard/download-results/', pubsub_download_results, name='pubsub_download_results'),
    path('api/pubsub/dashboard/add/', pubsub_add_lead_form, name='pubsub_add_lead_form'),
    path('api/pubsub/dashboard/process/<int:lead_id>/', pubsub_process_lead, name='pubsub_process_lead'),
    path('api/pubsub/dashboard/process-batch/', pubsub_process_batch, name='pubsub_process_batch'),
    path('api/pubsub/dashboard/stop-calling/', pubsub_stop_auto_caller, name='pubsub_stop_auto_caller'),
    path('api/pubsub/dashboard/process-selected-leads/', pubsub_process_selected_leads, name='pubsub_process_selected_leads'),
    path('api/pubsub/dashboard/lead/<int:lead_id>/delete/', pubsub_delete_lead, name='pubsub_delete_lead'),
    path('api/pubsub/dashboard/delete-selected-leads/', pubsub_delete_selected_leads, name='pubsub_delete_selected_leads'),
    path('api/pubsub/dashboard/result/<int:result_id>/delete/', pubsub_delete_result, name='pubsub_delete_result'),
    path('api/pubsub/dashboard/delete-selected-results/', pubsub_delete_selected_results, name='pubsub_delete_selected_results'),
    path('api/pubsub/dashboard/delete-failed-leads/', pubsub_delete_failed_leads, name='pubsub_delete_failed_leads'),
    path('api/pubsub/dashboard/delete-fetched-results/', pubsub_delete_fetched_results, name='pubsub_delete_fetched_results'),

    # 1b. IIFL Campaign UI + APIs
    path('api/pubsub/iifl/', iifl_campaign_page, name='iifl_campaign_page'),
    path('api/pubsub/iifl/upload-csv/', iifl_upload_csv, name='iifl_upload_csv'),
    path('api/pubsub/iifl/leads/', iifl_leads_api, name='iifl_leads_api'),
    path('api/pubsub/iifl/start-calling/', iifl_start_calling, name='iifl_start_calling'),
    path('api/pubsub/iifl/stop-calling/', iifl_stop_calling, name='iifl_stop_calling'),
    path('api/pubsub/iifl/download-results/', iifl_download_results, name='iifl_download_results'),

    # 2. External APIs (Proper Names)
    path('api/v1/lead/push', api_push_lead, name='api_push_lead'),
    path('api/v1/lead/pull', api_pull_results, name='api_pull_results'),
    path('api/v1/callsendup', get_call_send_up_stats, name='api_call_send_up_stats'),
    path('api/v1/failure-stats', get_failure_stats, name='api_failure_stats'),
    path('api/v1/failure-reasons', get_failure_reasons, name='api_failure_reasons'),
    path('api/v1/journey', get_journey_stats, name='api_journey_stats'),
]
