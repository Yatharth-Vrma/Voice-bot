from django.contrib import admin
from .models import PostCallDetails, CallStatus, ScheduledTask, FrontendIngestionRecord, IncomingLead, CallResult, URLShortener

@admin.register(PostCallDetails)
class PostCallDetailsAdmin(admin.ModelAdmin):
    list_display = ('phone_number', 'call_time', 'conversation_id', 'api_data_status')
    search_fields = ('phone_number', 'conversation_id')
    list_filter = ('call_time', 'api_data_status')

@admin.register(CallStatus)
class CallStatusAdmin(admin.ModelAdmin):
    list_display = ('conversation_id', 'status', 'phone_number', 'company_name', 'email_id')
    search_fields = ('conversation_id', 'phone_number', 'email_id')
    list_filter = ('status',)

@admin.register(ScheduledTask)
class ScheduledTaskAdmin(admin.ModelAdmin):
    list_display = ('action', 'run_at', 'status', 'attempts')
    list_filter = ('status', 'action')
    search_fields = ('action', 'last_error')

@admin.register(FrontendIngestionRecord)
class FrontendIngestionRecordAdmin(admin.ModelAdmin):
    list_display = ('conversation_id', 'success', 'created_at', 'response_status')
    list_filter = ('success', 'created_at')
    search_fields = ('conversation_id',)

@admin.register(IncomingLead)
class IncomingLeadAdmin(admin.ModelAdmin):
    list_display = ('unique_id', 'phone_number', 'company', 'status', 'created_at', 'conversation_id')
    list_filter = ('status', 'created_at')
    search_fields = ('unique_id', 'phone_number', 'conversation_id', 'company')

@admin.register(CallResult)
class CallResultAdmin(admin.ModelAdmin):
    list_display = ('phone_number', 'call_time', 'duration_seconds', 'conversation_id', 'sentiment', 'site_visit_agreed')
    list_filter = ('call_time',)
    search_fields = ('phone_number', 'conversation_id')

@admin.register(URLShortener)
class URLShortenerAdmin(admin.ModelAdmin):
    list_display = ('short_id', 'conversation_id', 'access_count', 'created_at', 'expires_at')
    list_filter = ('created_at', 'expires_at')
    search_fields = ('short_id', 'conversation_id', 'full_url')
    readonly_fields = ('short_id', 'full_url', 'created_at', 'access_count')