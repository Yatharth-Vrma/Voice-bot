import sys
import os
from pathlib import Path

# Add project root to sys.path
sys.path.append(str(Path(__file__).resolve().parent.parent))

# Setup Django environment (needed if RAGService depends on settings, though currently it doesn't)
# os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
# import django
# django.setup()

from app.services.rag_service import rag_service

def test_search():
    query = "Wealth X"
    print(f"Testing RAG search for query: '{query}'")
    
    results = rag_service.search_documents(query)
    
    if results:
        print(f"Success! Found {len(results)} documents.")
        for i, res in enumerate(results):
            print(f"\n--- Result {i+1} ---")
            print(f"Content: {res['content'][:200]}...") # Print first 200 chars
            print(f"Similarity: {res.get('similarity')}")
    else:
        print("Failed. No documents found.")

if __name__ == "__main__":
    test_search()
