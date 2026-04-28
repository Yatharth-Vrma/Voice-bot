from django.http import JsonResponse

# ==============================================================================
# CALL STATS DATA
# ==============================================================================
# Edit the 'y' values below to update the statistics returned by the API.
# This data is returned when hitting the /api/v1/callsendup endpoint.
# ==============================================================================

CALL_STATS_DATA = [
    { "id": "completed", "name": "Completed", "y": 134 },
    { "id": "abandoned", "name": "Abandoned", "y": 174 },
    { "id": "busy", "name": "Busy", "y": 775 },
    { "id": "no_answer", "name": "No answer", "y": 361 },
    { "id": "voicemail", "name": "Voicemail", "y": 126 },
    { "id": "failed", "name": "Failed", "y": 44 },
    { "id": "invalid", "name": "Invalid", "y": 5 }
]

# ==============================================================================
# FAILURE STATS DATA
# ==============================================================================
FAILURE_STATS_DATA = {
    "top_failure_reason": "Call ended mid-flow",
    "failure_percentage": 59.1,
    "winning_calls_percentage": 43.5,
    "failed_calls_percentage": 56.5
}

# ==============================================================================
# FAILURE REASONS DATA
# ==============================================================================
FAILURE_REASONS_DATA = [
    {
        "reason_detail": "Call ended mid-flow",
        "count": 88,
        "percentage": 59.1
    },
    {
        "reason_detail": "Asked to call later",
        "count": 10,
        "percentage": 6.7
    },
    {
        "reason_detail": "Asked to hang up",
        "count": 8,
        "percentage": 5.4
    },
    {
        "reason_detail": "No engagement",
        "count": 10,
        "percentage": 6.7
    },
    {
        "reason_detail": "Misc",
        "count": 33,
        "percentage": 22.1
    }
]

# ==============================================================================
# JOURNEY STATS DATA
# ==============================================================================
JOURNEY_STATS_DATA = [
    {
        "id": "journey_best_conversion",
        "badges": [
            {"text": "Best conversion", "class": "badge-success"},
            {"text": "Completed", "class": "badge-success"},
        ],
        "name": "Nitin pratap jain",
        "meta": "Bangalore · 3m 26s · 11 moments",
        "bar": ["g", "g", "g", "g", "g", "g", "g", "g", "g", "g"],
        "positives": 8,
        "negatives": 1,
        "health": "73% health",
    },
    {
        "id": "journey_long_but_lost",
        "badges": [
            {"text": "Long but lost", "class": "badge-warning"},
            {"text": "Abandoned", "class": "badge-danger"},
        ],
        "name": "Ganesh Nikam",
        "meta": "Mumbai · 1m 37s · 9 moments",
        "bar": ["r", "r", "r", "r", "r", "r", "r", "r", "r", "r"],
        "positives": 1,
        "negatives": 8,
        "health": "11% health",
    },
    {
        "id": "journey_fast_conversion",
        "badges": [
            {"text": "Fast conversion", "class": "badge-success"},
            {"text": "Completed", "class": "badge-success"},
        ],
        "name": "Satish Sonpal Singh",
        "meta": "Mumbai · 1m 6s · 9 moments",
        "bar": ["g", "g", "g", "g", "g", "g", "n", "g", "g", "g"],
        "positives": 7,
        "negatives": 1,
        "health": "78% health",
    },
    {
        "id": "journey_longest_failure",
        "badges": [
            {"text": "Longest failure", "class": "badge-danger"},
            {"text": "Abandoned", "class": "badge-danger"},
        ],
        "name": "Timmappa Naik",
        "meta": "Bangalore · 1m 7s · 9 moments",
        "bar": ["n", "r", "r", "r", "r", "r", "r", "r", "r", "r"],
        "positives": 1,
        "negatives": 7,
        "health": "11% health",
    },
    {
        "id": "journey_objection_mastery",
        "badges": [
            {"text": "Objection mastery", "class": "badge-info"},
            {"text": "Completed", "class": "badge-success"},
        ],
        "name": "Ashwani Sood",
        "meta": "Mumbai · 6m 35s · 11 moments",
        "bar": ["g", "g", "g", "r", "g", "g", "n", "g", "g", "g"],
        "positives": 8,
        "negatives": 2,
        "health": "73% health",
    },
]

def get_call_send_up_stats(request):
    """
    Returns the hardcoded call statistics in JSON format.
    """
    return JsonResponse(CALL_STATS_DATA, safe=False)


def get_failure_stats(request):
    """
    Returns the hardcoded failure statistics in JSON format.
    """
    return JsonResponse(FAILURE_STATS_DATA)


def get_failure_reasons(request):
    """
    Returns the hardcoded failure reasons list in JSON format.
    """
    return JsonResponse(FAILURE_REASONS_DATA, safe=False)


def get_journey_stats(request):
    """
    Returns the hardcoded journey statistics in JSON format.
    """
    return JsonResponse(JOURNEY_STATS_DATA, safe=False)
