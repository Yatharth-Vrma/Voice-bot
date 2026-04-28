from __future__ import annotations

import json
import os
from typing import Any, Dict, List
from uuid import uuid4

from django.conf import settings
from django.http import JsonResponse
from django.utils.text import slugify
from django.views.decorators.csrf import csrf_exempt
from elevenlabs import ElevenLabs
from elevenlabs.core.api_error import ApiError
from elevenlabs.errors.unprocessable_entity_error import UnprocessableEntityError

from .agent_registry import resolve_agent_id


def _get_elevenlabs_client() -> ElevenLabs:
    api_key = getattr(settings, "ELEVEN_API_KEY", None)
    if not api_key:
        raise RuntimeError("ELEVEN_API_KEY is not configured")
    return ElevenLabs(api_key=api_key)


def _generate_unique_name(company_name: str | None, kb_type: str) -> str:
    base = slugify(company_name or "agent") or "agent"
    return f"{base}-{kb_type}-{uuid4().hex[:8]}"


def _generate_unique_filename(company_name: str | None, original_name: str | None) -> str:
    base = slugify(company_name or "agent") or "agent"
    extension = os.path.splitext(original_name or "")[1] or ".bin"
    return f"{base}-{uuid4().hex}{extension}"


def _extract_existing_kb_entries(client: ElevenLabs, agent_id: str) -> List[Dict[str, Any]]:
    agent = client.conversational_ai.agents.get(agent_id)
    conversation_config = getattr(agent, "conversation_config", None)
    agent_config = getattr(conversation_config, "agent", None)
    prompt_config = getattr(agent_config, "prompt", None)

    existing_entries: List[Dict[str, Any]] = []
    if prompt_config and getattr(prompt_config, "knowledge_base", None):
        for entry in prompt_config.knowledge_base:  # type: ignore[attr-defined]
            entry_type = getattr(entry.type, "value", getattr(entry, "type", "text"))
            document: Dict[str, Any] = {
                "type": entry_type,
                "name": entry.name,
                "id": entry.id,
            }
            usage_mode = getattr(entry, "usage_mode", None)
            if usage_mode:
                document["usage_mode"] = getattr(usage_mode, "value", usage_mode)
            existing_entries.append(document)
    return existing_entries


def _apply_knowledge_base_update(
    client: ElevenLabs,
    agent_id: str,
    knowledge_entries: List[Dict[str, Any]],
) -> None:
    ids = [entry["id"] for entry in knowledge_entries]
    payload = {
        "agent": {
            "prompt": {
                "knowledge_base": knowledge_entries,
                "knowledge_base_document_ids": ids,
            }
        }
    }
    client.conversational_ai.agents.update(agent_id=agent_id, conversation_config=payload)  # type: ignore[arg-type]


def _error_response(message: str, status: int = 400, details: Any | None = None) -> JsonResponse:
    body: Dict[str, Any] = {"error": message}
    if details is not None:
        body["details"] = details
    return JsonResponse(body, status=status)


def _success_response(agent_id: str, document: Dict[str, Any], total_documents: int) -> JsonResponse:
    return JsonResponse(
        {
            "agent_id": agent_id,
            "document": document,
            "knowledge_base_count": total_documents,
        },
        status=201,
    )


@csrf_exempt
def upload_text_knowledge_base(request):
    if request.method != "POST":
        return _error_response("Invalid request method", status=405)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error_response("Invalid JSON body")

    company_name = payload.get("company_name")
    text_content = payload.get("content")

    if not text_content:
        return _error_response("Field 'content' is required")

    agent_id = resolve_agent_id(company_name)
    name = _generate_unique_name(company_name, "text")

    try:
        client = _get_elevenlabs_client()
        document = client.conversational_ai.knowledge_base.documents.create_from_text(
            text=text_content,
            name=name,
        )
        knowledge_entries = _extract_existing_kb_entries(client, agent_id)
        entry = {"type": "text", "name": document.name, "id": document.id}
        knowledge_entries = [doc for doc in knowledge_entries if doc["id"] != document.id]
        knowledge_entries.append(entry)
        _apply_knowledge_base_update(client, agent_id, knowledge_entries)
    except (ApiError, UnprocessableEntityError) as exc:
        return _error_response("ElevenLabs API error", status=502, details=getattr(exc, "body", str(exc)))
    except Exception as exc:
        return _error_response(str(exc), status=500)

    return _success_response(agent_id, entry, len(knowledge_entries))


@csrf_exempt
def upload_url_knowledge_base(request):
    if request.method != "POST":
        return _error_response("Invalid request method", status=405)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _error_response("Invalid JSON body")

    company_name = payload.get("company_name")
    url = payload.get("url")

    if not url:
        return _error_response("Field 'url' is required")

    agent_id = resolve_agent_id(company_name)
    name = _generate_unique_name(company_name, "url")

    try:
        client = _get_elevenlabs_client()
        document = client.conversational_ai.knowledge_base.documents.create_from_url(
            url=url,
            name=name,
        )
        knowledge_entries = _extract_existing_kb_entries(client, agent_id)
        entry = {"type": "url", "name": document.name, "id": document.id}
        knowledge_entries = [doc for doc in knowledge_entries if doc["id"] != document.id]
        knowledge_entries.append(entry)
        _apply_knowledge_base_update(client, agent_id, knowledge_entries)
    except (ApiError, UnprocessableEntityError) as exc:
        return _error_response("ElevenLabs API error", status=502, details=getattr(exc, "body", str(exc)))
    except Exception as exc:
        return _error_response(str(exc), status=500)

    return _success_response(agent_id, entry, len(knowledge_entries))


@csrf_exempt
def upload_file_knowledge_base(request):
    if request.method != "POST":
        return _error_response("Invalid request method", status=405)

    company_name = request.POST.get("company_name")
    upload = request.FILES.get("file")

    if not upload:
        return _error_response("File upload is required")

    agent_id = resolve_agent_id(company_name)
    document_name = _generate_unique_name(company_name, "file")
    storage_name = _generate_unique_filename(company_name, upload.name)
    content_type = getattr(upload, "content_type", None) or "application/octet-stream"
    upload.file.seek(0)
    file_payload = (storage_name, upload.file, content_type)

    try:
        client = _get_elevenlabs_client()
        document = client.conversational_ai.knowledge_base.documents.create_from_file(
            file=file_payload,
            name=document_name,
        )
        knowledge_entries = _extract_existing_kb_entries(client, agent_id)
        entry = {"type": "file", "name": document.name, "id": document.id}
        knowledge_entries = [doc for doc in knowledge_entries if doc["id"] != document.id]
        knowledge_entries.append(entry)
        _apply_knowledge_base_update(client, agent_id, knowledge_entries)
    except (ApiError, UnprocessableEntityError) as exc:
        return _error_response("ElevenLabs API error", status=502, details=getattr(exc, "body", str(exc)))
    except Exception as exc:
        return _error_response(str(exc), status=500)

    return _success_response(agent_id, entry, len(knowledge_entries))
