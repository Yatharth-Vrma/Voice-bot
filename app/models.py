from django.db import models

class PostCallDetails(models.Model):
    phone_number = models.CharField(max_length=15)
    conversation_id = models.CharField(max_length=50)
    call_time = models.DateTimeField(auto_now_add=True)
    # Stores n S3 object key (preferred) or a provider recording URL fallback.
    # Needs to accommodate long URLs/presigned URLs.
    s3_key = models.CharField(max_length=2048, blank=True, default="")
    transcript = models.JSONField( null=True)
    output_structure = models.TextField(null=True)
    api_data_status = models.IntegerField(default=0)
    def __str__(self):
        return f"{self.phone_number} - {self.call_time}"

class CallStatus(models.Model):
    STATUS_CHOICES = [
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
    ]
    conversation_id = models.CharField(max_length=100)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    email_id = models.CharField(max_length=100, null=True, blank=True)
    phone_number = models.CharField(max_length=20, null=True, blank=True)
    company_name = models.CharField(max_length=100, null=True, blank=True)
    use_case = models.CharField(max_length=255, null=True, blank=True)

    def __str__(self):
        return f"Call {self.conversation_id} - {self.status}"

class ScheduledTask(models.Model):
    ACTION_CHOICES = [
        ("schedule_callback", "Schedule Callback"),
        ("send_email", "Send Email"),
        ("finalize_vapi_call", "Finalize Vapi Call"),
    ]
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("running", "Running"),
        ("done", "Done"),
        ("failed", "Failed"),
    ]

    action = models.CharField(max_length=32, choices=ACTION_CHOICES)
    call_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)
    payload = models.JSONField()  # all params for the action
    run_at = models.DateTimeField(db_index=True)  # when to execute
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="scheduled", db_index=True)
    attempts = models.IntegerField(default=0)
    last_error = models.TextField(null=True, blank=True)

    # housekeeping
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.action} @ {self.run_at} [{self.status}]"


class FrontendIngestionRecord(models.Model):
    """
    Tracks payloads sent to the frontend ingestion API and their outcomes.
    """
    conversation_id = models.CharField(max_length=100, unique=True)
    payload = models.JSONField()
    response_status = models.IntegerField(null=True, blank=True)
    response_body = models.TextField(null=True, blank=True)
    error_message = models.TextField(null=True, blank=True)
    success = models.BooleanField(default=False)
    attempts = models.IntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Ingestion for {self.conversation_id} ({'ok' if self.success else 'pending'})"

# ==============================================================================
# NEW PUBSUB MODELS
# ==============================================================================

class IncomingLead(models.Model):
    """
    Table 1: Leads to be called (Queue).
    External systems (or our API) insert into this.
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    phone_number = models.CharField(max_length=20)
    unique_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    full_name = models.CharField(max_length=255, blank=True, null=True)
    email = models.EmailField(blank=True, null=True)
    campaign = models.CharField(max_length=255, blank=True, null=True)
    lead_source = models.CharField(max_length=255, blank=True, null=True)
    company = models.CharField(max_length=100, null=True, blank=True, default=None)
    
    # Tracking
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    conversation_id = models.CharField(max_length=100, blank=True, null=True) # Linked after call starts
    error_message = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"{self.phone_number} - {self.status}"


class CallResult(models.Model):
    """
    Table 2: Results for external consumption.
    Populated after the call finishes.
    """
    conversation_id = models.CharField(max_length=100, unique=True)
    phone_number = models.CharField(max_length=20)
    call_time = models.DateTimeField()
    duration_seconds = models.FloatField(null=True, blank=True)
    
    # Analysis
    summary = models.TextField(blank=True, null=True)
    transcript = models.JSONField(blank=True, null=True)
    recording_url = models.CharField(max_length=2048, blank=True, null=True)
    sentiment = models.CharField(max_length=50, blank=True, null=True)
    site_visit_agreed = models.BooleanField(null=True, blank=True, default=None)
    
    created_at = models.DateTimeField(auto_now_add=True)
    pulled_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Result {self.conversation_id}"


class PubSubEvent(models.Model):
    """
    Operational timeline for queue processing and pull activity.
    """
    EVENT_TYPES = [
        ("ingested", "Ingested"),
        ("processing", "Processing"),
        ("call_triggered", "Call Triggered"),
        ("call_connected", "Call Connected"),
        ("call_failed", "Call Failed"),
        ("result_pulled", "Result Pulled"),
        ("deleted", "Deleted"),
        ("system", "System"),
    ]

    lead = models.ForeignKey(
        IncomingLead,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="events",
    )
    conversation_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    event_type = models.CharField(max_length=32, choices=EVENT_TYPES, default="system", db_index=True)
    message = models.CharField(max_length=500)
    payload = models.JSONField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def __str__(self):
        return f"{self.event_type} @ {self.created_at:%Y-%m-%d %H:%M:%S}"


class URLShortener(models.Model):
    """
    URL shortener for recording URLs to fit within Salesforce 255-char limit.
    Maps short IDs to full presigned S3 URLs.
    """
    short_id = models.CharField(max_length=12, unique=True, db_index=True)
    full_url = models.TextField()  # Full presigned URL (can be very long)
    s3_key = models.CharField(max_length=512, blank=True, null=True)  # Store S3 key to regenerate presigned URLs
    conversation_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    access_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)  # Optional expiry

    def __str__(self):
        return f"{self.short_id} → {self.full_url[:50]}..."

    class Meta:
        db_table = 'app_urlshortener'
        indexes = [
            models.Index(fields=['short_id']),
            models.Index(fields=['conversation_id']),
        ]
