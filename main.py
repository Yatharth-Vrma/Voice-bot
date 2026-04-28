import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# DJANGO_URL = "https://callingagent.darwix.ai/call/"
DJANGO_URL = "http://127.0.0.1:8000/call/"


phone_number = "+918299585776"
#nikita marathi voice
# voice_id = "EYwkF67LCinwG7UidYKD"

voice_id = "vf3p5UC9qKBOiaOYxUDl" # female indian
# voice_id = "e1J3Gw580h7lGfztCicy" # male indian
# voice_id = "vO7hjeAjmsdlGgUdvPpe"
agent_name = "Amit"
language = "bn"
# company_name = "Aditya Birla Sunlife Insurance"
# company_name = "Aditya Birla Sunlife Insurance"
company_name = "Darwix.AI"
# company_name = "Hero FinCorp"
agent_personality = "friendly"
# opening_greeting = f"Hello, this is {agent_name} from Darwix AI. How may I help you today?"

response = requests.post(DJANGO_URL, data={
    "to": phone_number,
    "voice_id": voice_id,
    "agent_name": agent_name,
    "company": company_name,
    "email": "ankit.khilnaney@darwix.ai",
    "language": language,
    "gender": "female",
    "agent_personality": agent_personality, 
    "industry": "welfare",
    "useCase": "survey agent",
},verify=False,)

print(response)
print("Status Code:", response.status_code)
print("Response:", response.json())
