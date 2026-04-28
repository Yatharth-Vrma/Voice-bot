from django.conf import settings

# Central mapping for frontend ingestion account_list values.
# Update this map when new manager emails or account lists are added.
DEFAULT_ACCOUNT_LIST = str(getattr(settings, "FRONTEND_ACCOUNT_LIST", "46"))

ACCOUNT_LIST_BY_EMAIL = {
    "manager.ipv@darwix.ai": DEFAULT_ACCOUNT_LIST,
    "manager@darwix.ai": str(getattr(settings, "DARWIX_FRONTEND_ACCOUNT_LIST", "26")),
}


def resolve_account_list(email_id: str | None, fallback: str | None = None) -> str:
    if not email_id:
        return fallback or DEFAULT_ACCOUNT_LIST
    key = email_id.strip().lower()
    return ACCOUNT_LIST_BY_EMAIL.get(key, fallback or DEFAULT_ACCOUNT_LIST)
