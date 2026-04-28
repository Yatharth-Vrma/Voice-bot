import requests
import os
from django.conf import settings

# Configuration
VAPI_API_KEY = "a74ecc0a-d64a-48a5-bc4e-f828fb53985b"# Ensure this is set in your .env
# REPLACE THIS WITH YOUR PUBLIC URL (e.g., https://your-app.com/vapi/custom-kb/ipv/)
SERVER_URL = "https://20fea634533e.ngrok-free.app/vapi/custom-kb/ipv/" 
SECRET = "your-webhook-secret" # Optional

def register_knowledge_base():
    if not VAPI_API_KEY:
        print("Error: VAPI_API_KEY not found in environment variables.")
        return

    url = "https://api.vapi.ai/knowledge-base"
    headers = {
        "Authorization": f"Bearer {VAPI_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "provider": "custom-knowledge-base",
        "server": {
            "url": SERVER_URL,
            "secret": SECRET
        }
    }

    try:
        response = requests.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
        print("Success! Knowledge Base created.")
        print(f"Knowledge Base ID: {data.get('id')}")
        print("Please update this ID in app/views.py")
    except requests.exceptions.RequestException as e:
        print(f"Error registering Knowledge Base: {e}")
        if response.text:
            print(f"Response: {response.text}")

if __name__ == "__main__":
    register_knowledge_base()
