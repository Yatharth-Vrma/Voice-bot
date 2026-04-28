from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from django.conf import settings


@dataclass(frozen=True)
class VapiCredentials:
    api_key: Optional[str]
    phone_number_id: Optional[str]
    profile: str


ASSISTANT_ID_TO_PROFILE = {
    # Sheet 1 (DEV)
    "09006d4e-b644-4f5c-b1d1-9a8df662a9eb": "DEV",  # Hero FinCorp (DONE: local /call system prompt mapped)
    "1cab8fca-ff77-4355-a66a-60c86576b022": "DEV",  # Aditya Birla Sunlife Insurance (DONE: local /call system prompt mapped)
    "9f292cb1-3d7c-4e8c-b7f4-0214bd478391": "DEV",  # Darwix.AI (DONE: local /call system prompt mapped)
    "432e67bf-6a7a-4c9e-a70f-aad6b859d2bb": "DEV",  # Sumo Save (DONE: local /call system prompt mapped)
    "5f05c20b-4e7a-4822-8eac-f018503815b7": "KUNAL",  # Poonawalla Fincorp (DONE: local /call system prompt mapped)
    "5e9924b7-acd8-4919-af0b-a70a5abb33b5": "DEV",  # Anarock
    "66c0d1ae-d451-4ff4-9a75-0b30cb3ce065": "DEV",  # Aditya Birla Health Insurance (DONE: local /call system prompt mapped)
    "32a3cf20-5c09-4bc9-a49d-c33dc974214a": "DEV",  # IPV (DONE: local /call system prompt mapped)
    "71e3ab6a-0c64-4571-965b-21f42d411059": "DEV",  # Tally (DONE: local /call system prompt mapped)
    "8b2f0c6b-2b75-4042-bb37-fa5a0b0e3bc6": "DEV",  # Hinduja (DONE: local /call system prompt mapped)
    "e5990a2e-2410-4501-8490-423f5858e82a": "DEV",  # Darwix Welfare Survey (DONE: local /call system prompt mapped)
    "f4d7c208-d391-4638-bbb0-b1ee7aaf525f": "DEV",  # Darwix Safety Agent (DONE: local /call system prompt mapped)
    "0d4eb53d-8ace-4297-bad9-6caadb0b4fa6": "DEV",  # SBI Securities (DONE: local /call system prompt mapped)
    "db65b0ad-1af9-4277-80b5-2c84ee30d65e": "DEV",  # IPV Ahmedabad
    "c442c153-9f59-4098-9f8e-3034016bf306": "DEV",  # IPV Consultation
    "381518b3-c0fc-445d-a9f2-89bba2e3d285": "DEV",  # IPV Reminder
    "c68b5fc0-73d5-4655-8940-701c6e319bcb": "DEV",  # Anarock Earthscape
    "d73c9a36-cfc0-4835-9a2c-d2f2f70a0026": "DEV",  # Anarock Kohinoor Eden
    "b982ec83-7e3a-4745-8416-496e98b2846c": "DEV",  # Anarock Raheja Lunaris
    "c31d2a1c-fbd9-4d2a-a128-a481fb68a366": "DEV",  # Anarock Ramsons Trendsquares
    "3af5b9ed-e301-4b6a-9040-77e0aac661ed": "DEV",  # Stellantis (DONE: local /call system prompt mapped)
    "28a8cf42-8051-4805-8c2f-507ff818c0c4": "DEV",  # APAC (DONE: local /call system prompt mapped)
    "3f18ff56-6824-4db0-b8f0-f7f3d92cbb43": "DEV",  # Howden (DONE: local /call system prompt mapped)
    "3889b390-4da8-43fd-b921-0c23c8da5f86": "DEV",  # Trust MF (DONE: local /call system prompt mapped)
    # Sheet 2 (KUNAL)
    "08ea81fb-9ecc-4b4a-9973-9aedb825fb60": "KUNAL",  # Motilal Oswal Lead Qualification / default (DONE: local /call system prompt mapped)
    "80ef8daf-f56c-4b0d-9f72-d45aff46a3f0": "KUNAL",  # Motilal Oswal CX (DONE: local /call system prompt mapped)
    "112546fd-188d-4e1b-be21-befeb89e60ab": "KUNAL",  # Stefto (DONE: local /call system prompt mapped)
    "464ad621-7606-41ba-a278-02d2dae93e95": "KUNAL",  # IPV Meta
    "4a3be603-c306-4bc2-8ea7-a40235af426b": "KUNAL",  # Generali Central (DONE: local /call system prompt mapped)
    "64e82516-62c9-4b5a-a824-90714d7fa25c": "KUNAL",  # Godrej Capital (DONE: local /call system prompt mapped)
    "ed6bc119-e6ed-4a3e-b2c9-c9a52f647079": "KUNAL",  # IIFL Finance (DONE: local /call system prompt mapped)
    "890d94cf-d70a-4190-9c20-7b34b1cb3768": "KUNAL",  # IIFL BOT IMP (user-provided assistant id)
    "340a1a3b-7da5-4211-b5e9-d2f6fd52c01f": "KUNAL",  # Tata Capital (DONE: local /call system prompt mapped)
}


def _normalize_profile(profile: Optional[str]) -> str:
    if not profile:
        return "DEFAULT"
    return str(profile).strip().upper() or "DEFAULT"


def resolve_vapi_credentials(assistant_id: Optional[str] = None) -> VapiCredentials:
    profile = _normalize_profile(ASSISTANT_ID_TO_PROFILE.get(assistant_id) or settings.VAPI_DEFAULT_PROFILE)

    if profile == "DEV":
        api_key = settings.VAPI_API_KEY_DEV or settings.VAPI_API_KEY
        phone_number_id = settings.VAPI_PHONE_NUMBER_ID_DEV or settings.VAPI_PHONE_NUMBER_ID
    elif profile == "KUNAL":
        api_key = settings.VAPI_API_KEY_KUNAL or settings.VAPI_API_KEY
        phone_number_id = settings.VAPI_PHONE_NUMBER_ID_KUNAL or settings.VAPI_PHONE_NUMBER_ID
    else:
        api_key = settings.VAPI_API_KEY
        phone_number_id = settings.VAPI_PHONE_NUMBER_ID
        profile = "DEFAULT"

    return VapiCredentials(api_key=api_key, phone_number_id=phone_number_id, profile=profile)
