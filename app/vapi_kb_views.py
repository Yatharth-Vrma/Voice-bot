import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
from openai import OpenAI
from app.services.rag_service import rag_service


def _content_to_text(content):
    """
    Normalize OpenAI-style content (string or list of blocks) into plain text.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        # Some payloads use {"message": "..."} instead of "content"
        return content.get("content") or content.get("message") or ""
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                text_val = (
                    block.get("text")
                    or block.get("content")
                    or block.get("message")
                )
                if isinstance(text_val, str):
                    parts.append(text_val)
        return " ".join(parts)
    return ""


def _extract_latest_query(message: dict) -> str:
    """
    Try to pull the latest user query from the message payload.
    Falls back to the last message content if no explicit user role is present.
    Also handles the OpenAI-formatted list Vapi sometimes sends.
    """
    messages = (
        message.get("messagesOpenAIFormatted")
        or message.get("messages")
        or []
    )
    if not isinstance(messages, list):
        return ""

    user_messages = [m for m in messages if m.get("role") == "user"]
    if user_messages:
        last = user_messages[-1]
        return _content_to_text(
            last.get("content") or last.get("message")
        )

    # Fallback: just take the last message content if present
    if messages and isinstance(messages[-1], dict):
        last = messages[-1]
        return _content_to_text(
            last.get("content") or last.get("message")
        )
    return ""


def should_search_knowledge_base(query_text: str) -> bool:
    """
    Determines if the user's query requires a Knowledge Base search.
    Returns True if it's a question or requires external info.
    Returns False for chit-chat, greetings, or simple acknowledgments.
    """
    if not query_text or len(query_text.strip()) < 2:
        return False

    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system", 
                    "content": (
                        "You are a classifier for a voice bot. "
                        "Determine if the user's input requires searching a Knowledge Base for event details, speakers, or company info. "
                        "Return 'SEARCH' if the user is asking a question or requesting information. "
                        "Return 'SKIP' if the input is just a greeting (Hi), confirmation (Yes/No/Okay), "
                        "closing (Bye/Thank you), or simple phatic expression/acknowledgment. "
                        "Output ONLY 'SEARCH' or 'SKIP'."
                    )
                },
                {"role": "user", "content": query_text}
            ],
            temperature=0,
            max_tokens=10
        )
        decision = response.choices[0].message.content.strip().upper()
        # Concise logging
        print(f"[Custom KB] Classifier decision for '{query_text}': {decision}")
        return "SEARCH" in decision
    except Exception as e:
        print(f"[Custom KB] Classifier error: {e}. Defaulting to SEARCH.")
        return True


@csrf_exempt
def custom_knowledge_base_search(request):
    """
    Endpoint for Vapi Custom Knowledge Base.
    Receives a POST request with the conversation history and returns relevant documents.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    try:
        data = json.loads(request.body)
        message = data.get("message", {})
        
        # Verify it's a KB request
        if message.get("type") != "knowledge-base-request":
            return JsonResponse({"error": "Invalid request type"}, status=400)

        latest_query = _extract_latest_query(message)
        if not latest_query:
            # Concise logging
            print(f"[Custom KB] No query text found.")
            return JsonResponse({"documents": []})

        # Removed raw dump to reduce noise
        print(f"[Custom KB] Extracted Query: {latest_query}")
        
        # Smart Check: Should we even search?
        if not should_search_knowledge_base(latest_query):
            print("[Custom KB] Skipping RAG search (Intent: NO_SEARCH)")
            return JsonResponse({"documents": []})

        # Search using RAG service
        print(f"[Custom KB] Searching RAG for: {latest_query}")
        results = rag_service.search_documents(latest_query)
        
        # Format for Vapi
        documents = []
        for res in results:
            documents.append({
                "content": res["content"],
                "similarity": 1.0, # Vapi expects a float.
                # "uuid": res["metadata"].get("source", "unknown")
            })

        print(f"[Custom KB] Found {len(documents)} documents")
        for idx, doc in enumerate(documents):
            snippet = doc["content"][:200].replace("\n", " ")
            print(f"[Custom KB] Doc {idx+1} (sim={doc['similarity']}): {snippet}...")
        
        return JsonResponse({"documents": documents})

    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    except Exception as e:
        print(f"[Custom KB] Error: {e}")
        return JsonResponse({"error": "Internal server error"}, status=500)
