import os
import sys
from pathlib import Path
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import Chroma
from langchain_openai import AzureOpenAIEmbeddings
# Django setup removed as we are using hardcoded keys for this script
# import django
# sys.path.append(str(Path(__file__).resolve().parent.parent))
# os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
# django.setup()
# from django.conf import settings

# Configuration
KB_DIR = Path(__file__).resolve().parent.parent / "ipv_kb"
PERSIST_DIRECTORY = Path(__file__).resolve().parent.parent / "kb_data" / "ipv_vector_store"

# Azure OpenAI Config
AZURE_ENDPOINT = os.getenv("AZURE_ENDPOINT", "https://darwix-open-ai.openai.azure.com/")
AZURE_OPENAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
AZURE_DEPLOYMENT = "text-embedding-3-large"
AZURE_API_VERSION = "2023-05-15"

def ingest_documents():
    if not KB_DIR.exists():
        print(f"Error: Knowledge base directory {KB_DIR} does not exist.")
        return

    print(f"Scanning {KB_DIR} for PDF files...")
    pdf_files = list(KB_DIR.glob("*.pdf"))
    
    if not pdf_files:
        print("No PDF files found.")
        return

    documents = []
    for pdf_file in pdf_files:
        print(f"Loading {pdf_file.name}...")
        try:
            loader = PyPDFLoader(str(pdf_file))
            docs = loader.load()
            documents.extend(docs)
        except Exception as e:
            print(f"Failed to load {pdf_file.name}: {e}")

    print(f"Loaded {len(documents)} document pages.")

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
        separators=["\n\n", "\n", " ", ""]
    )
    
    print("Splitting documents...")
    splits = text_splitter.split_documents(documents)
    print(f"Created {len(splits)} chunks.")

    print("Initializing Azure OpenAI Embeddings...")
    embeddings = AzureOpenAIEmbeddings(
        azure_endpoint=AZURE_ENDPOINT,
        api_key=AZURE_OPENAI_API_KEY,
        azure_deployment=AZURE_DEPLOYMENT,
        openai_api_version=AZURE_API_VERSION,
    )

    print(f"Creating/Updating Vector Store in {PERSIST_DIRECTORY}...")
    # Chroma automatically persists if persist_directory is set
    vectordb = Chroma.from_documents(
        documents=splits,
        embedding=embeddings,
        persist_directory=str(PERSIST_DIRECTORY)
    )
    
    print("Ingestion complete!")

if __name__ == "__main__":
    ingest_documents()
