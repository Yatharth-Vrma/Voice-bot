from __future__ import annotations

from typing import Dict, Optional

# Central place to map a company name to an ElevenLabs agent id.
_AGENT_ID_BY_COMPANY: Dict[str, str] = {
    "WeWork": "agent_0801k2f9vp97fyraxj7jx3n7146s",
    "Seez": "agent_01jyg7yytsfrf88shegvgyxke3",
    "Hero FinCorp": "09006d4e-b644-4f5c-b1d1-9a8df662a9eb",
    "Aditya Birla Sunlife Insurance": "1cab8fca-ff77-4355-a66a-60c86576b022",
    "Darwix.AI": "9f292cb1-3d7c-4e8c-b7f4-0214bd478391",
    "Sumo Save": "432e67bf-6a7a-4c9e-a70f-aad6b859d2bb",
    "Poonawalla Fincorp": "5f05c20b-4e7a-4822-8eac-f018503815b7",
    "Anarock": "5e9924b7-acd8-4919-af0b-a70a5abb33b5",
    "Aditya Birla Health Insurance": "66c0d1ae-d451-4ff4-9a75-0b30cb3ce065",
    "IPV": "32a3cf20-5c09-4bc9-a49d-c33dc974214a",
    "Tally": "71e3ab6a-0c64-4571-965b-21f42d411059",
    "Hinduja": "8b2f0c6b-2b75-4042-bb37-fa5a0b0e3bc6",
    "Motilal Oswal Housing Finance": "08ea81fb-9ecc-4b4a-9973-9aedb825fb60",  # Default - will be overridden by trigger_call routing
    "Stefto": "112546fd-188d-4e1b-be21-befeb89e60ab",
    "SBI Securities": "0d4eb53d-8ace-4297-bad9-6caadb0b4fa6",
    "Generali Central": "4a3be603-c306-4bc2-8ea7-a40235af426b",
    "Godrej Capital": "64e82516-62c9-4b5a-a824-90714d7fa25c",
    "IIFL Finance": "ed6bc119-e6ed-4a3e-b2c9-c9a52f647079",
    "Stellantis": "3af5b9ed-e301-4b6a-9040-77e0aac661ed",
    "APAC": "28a8cf42-8051-4805-8c2f-507ff818c0c4",
    "Tata Capital": "340a1a3b-7da5-4211-b5e9-d2f6fd52c01f",
    "Howden": "3f18ff56-6824-4db0-b8f0-f7f3d92cbb43",
    "Trust MF": "3889b390-4da8-43fd-b921-0c23c8da5f86",
}

DEFAULT_AGENT_ID = "agent_01jxmnndkcfmhr63w71p12zzf5"


def resolve_agent_id(company_name: str | None) -> str:
    """
    Returns the ElevenLabs agent id for a company name. Falls back to a default agent.
    Comparison is case-insensitive to tolerate variations from the frontend.
    """
    if not company_name:
        return DEFAULT_AGENT_ID

    normalized = company_name.strip()
    if not normalized:
        return DEFAULT_AGENT_ID

    # Attempt case-insensitive match while keeping canonical agent ids in a single place.
    for key, agent_id in _AGENT_ID_BY_COMPANY.items():
        if key.casefold() == normalized.casefold():
            return agent_id

    return DEFAULT_AGENT_ID


def resolve_company_name(agent_id: str | None) -> Optional[str]:
    """
    Reverse lookup helper: returns canonical company name for a known assistant id.
    """
    if not agent_id:
        return None
    normalized = str(agent_id).strip()
    if not normalized:
        return None
    for company_name, mapped_agent_id in _AGENT_ID_BY_COMPANY.items():
        if str(mapped_agent_id).strip() == normalized:
            return company_name
    return None
