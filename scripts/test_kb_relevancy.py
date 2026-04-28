import sys
import os
import django
import json

# Setup Django environment
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'project.settings')
django.setup()

from app.vapi_kb_views import should_search_knowledge_base

def test_classifier():
    test_cases = [
        ("Hi", False),
        ("Hello there", False),
        ("Yes, I am interested", False),
        ("No thank you", False),
        ("Bye", False),
        ("Okay", False),
        ("That sounds good", False),
        ("Who is the speaker?", True),
        ("What is the event about?", True),
        ("Where is it happening?", True),
        ("Tell me more about IPV", True),
        ("Is there a registration fee?", True),
    ]

    print("Running Classifier Tests...")
    print("-" * 50)
    
    passed = 0
    for query, expected in test_cases:
        result = should_search_knowledge_base(query)
        status = "PASS" if result == expected else "FAIL"
        if status == "PASS":
            passed += 1
        print(f"[{status}] Query: '{query}' -> Result: {'SEARCH' if result else 'NO_SEARCH'} (Expected: {'SEARCH' if expected else 'NO_SEARCH'})")

    print("-" * 50)
    print(f"Total Passed: {passed}/{len(test_cases)}")

if __name__ == "__main__":
    test_classifier()
