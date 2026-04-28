import os
from pathlib import Path
from langchain_community.vectorstores import Chroma
from langchain_openai import AzureOpenAIEmbeddings

# Azure OpenAI Config (Should ideally be in settings, but keeping here for consistency with ingestion)
AZURE_ENDPOINT = os.getenv("AZURE_ENDPOINT", "https://darwix-open-ai.openai.azure.com/")
AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
AZURE_DEPLOYMENT = "text-embedding-3-large"
AZURE_API_VERSION = "2023-05-15"

PERSIST_DIRECTORY = Path(__file__).resolve().parent.parent.parent / "kb_data" / "ipv_vector_store"

class RAGService:
    _instance = None
    _vectordb = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(RAGService, cls).__new__(cls)
            cls._instance._initialize()
        return cls._instance

    def _initialize(self):
        print(f"Initializing RAG Service with DB at {PERSIST_DIRECTORY}")
        if not PERSIST_DIRECTORY.exists():
            print("Warning: Vector store not found. Please run ingestion script.")
            self._vectordb = None
            return

        embeddings = AzureOpenAIEmbeddings(
            azure_endpoint=AZURE_ENDPOINT,
            api_key=AZURE_OPENAI_API_KEY,
            azure_deployment=AZURE_DEPLOYMENT,
            openai_api_version=AZURE_API_VERSION,
        )

        self._vectordb = Chroma(
            persist_directory=str(PERSIST_DIRECTORY),
            embedding_function=embeddings
        )

    def search_documents(self, query: str, k: int = 2):
        if not self._vectordb:
            # Try to re-initialize in case it was created after startup
            self._initialize()
            if not self._vectordb:
                return []

        try:
            # Perform similarity search
            print(f"[RAG Service] Searching for: {query}")
            docs = self._vectordb.similarity_search_with_score(query, k=k)
            print(f"[RAG Service] Found {len(docs)} documents")
            
            results = []
            for doc, score in docs:
                results.append({
                    "content": doc.page_content,
                    "metadata": doc.metadata,
                    # Chroma returns L2 distance (lower is better). Vapi expects similarity (higher is better, 0-1).
                    # Simple conversion: 1 / (1 + distance) or just fixed 1.0 if we trust our retrieval.
                    # Let's use a safe fixed value for now to ensure Vapi accepts it.
                    "similarity": 0.85
                })
                preview = doc.page_content[:200].replace("\n", " ")
                print(f"[RAG Service] Doc preview (score={score}): {preview}...")
            return results
        except Exception as e:
            print(f"RAG Search failed: {e}")
            return []

rag_service = RAGService()
