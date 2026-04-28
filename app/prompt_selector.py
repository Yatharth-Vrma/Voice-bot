from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Optional, Tuple

from django.conf import settings

logger = logging.getLogger(__name__)


def _project_root() -> Path:
    base_dir = getattr(settings, "BASE_DIR", None)
    if isinstance(base_dir, Path):
        return base_dir
    if base_dir:
        return Path(base_dir)
    return Path(__file__).resolve().parents[1]


PROMPTS_DIR = _project_root() / "prompts"

_PROMPT_FILES: dict[Tuple[str, str], str] = {
    ("retail", "feedback"): "assistants/darwix/retail_feedback.md",
    ("bfsi", "pre dues collection"): "assistants/darwix/bfsi_pre_dues.md",
    ("bfsi", "lead qualification"): "assistants/darwix/bfsi_lead_qualification.md",
    ("bfsi", "wealth management"): "assistants/darwix/bfsi_wealth_management.md",
    ("real estate", "pre sales"): "assistants/darwix/real_estate_pre_sales.md",
    ("welfare", "survey agent"): "assistants/darwix/welfare_survey_agent.md",
}

_COMPANY_PAIR_PROMPT_FILES: dict[Tuple[str, str, str], str] = {
    ("sbisecurities", "bfsi", "sales"): "assistants/sbi_securities/0d4eb53d-8ace-4297-bad9-6caadb0b4fa6.md",
    ("sbisecurities", "bfsi", "welcome call"): "assistants/sbi_securities/sbi_welcome_call.md",
    ("generalicentral", "bfsi", "lead qualification"): "assistants/generali_central/4a3be603-c306-4bc2-8ea7-a40235af426b.md",
    ("generalicentral", "bfsi", "cx"): "assistants/generali_central/generali_cx.md",
    ("generalicentral", "bfsi", "welcome call"): "assistants/generali_central/generali_welcome_call.md",
    ("poonawallafincorp", "bfsi", "welcome call"): "assistants/poonawalla_fincorp/poonawalla_welcome_call.md",
    ("godrejcapital", "bfsi", "welcome call"): "assistants/godrej_capital/godrej_welcome_call.md",
    ("iiflfinance", "bfsi", "welcome call"): "assistants/iifl_finance/iifl_welcome_call.md",
}

_COMPANY_PROMPT_FILES: dict[str, str] = {
    "sbisecurities": "assistants/sbi_securities/0d4eb53d-8ace-4297-bad9-6caadb0b4fa6.md",
    "generalicentral": "assistants/generali_central/4a3be603-c306-4bc2-8ea7-a40235af426b.md",
    "godrejcapital": "assistants/godrej_capital/64e82516-62c9-4b5a-a824-90714d7fa25c.md",
    "iiflfinance": "assistants/iifl_finance/ed6bc119-e6ed-4a3e-b2c9-c9a52f647079.md",
    "stellantis": "assistants/stellantis/3af5b9ed-e301-4b6a-9040-77e0aac661ed.md",
    "apac": "assistants/apac/28a8cf42-8051-4805-8c2f-507ff818c0c4.md",
    "tatacapital": "assistants/tata_capital/340a1a3b-7da5-4211-b5e9-d2f6fd52c01f.md",
    "howden": "assistants/howden/3f18ff56-6824-4db0-b8f0-f7f3d92cbb43.md",
    "trustmf": "assistants/trust_mf/3889b390-4da8-43fd-b921-0c23c8da5f86.md",
}


def _normalize_company(value: Optional[str]) -> str:
    if not value:
        return ""
    alnum_only = "".join(ch for ch in value if ch.isalnum())
    if not alnum_only:
        return ""
    return alnum_only.casefold()


def _normalize_field(value: Optional[str]) -> str:
    if not value:
        return ""
    cleaned = value.replace("-", " ").replace("_", " ")
    cleaned = " ".join(cleaned.split())
    return cleaned.casefold()


@lru_cache(maxsize=None)
def _load_prompt(file_name: str) -> str:
    prompt_path = PROMPTS_DIR / file_name
    try:
        return prompt_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.warning("Prompt file not found: %s", prompt_path)
    except OSError as exc:
        logger.error("Failed to read prompt file %s: %s", prompt_path, exc)
    return ""


def resolve_prompt(company_name: Optional[str], industry: Optional[str], use_case: Optional[str]) -> Optional[str]:
    """
    Returns a prompt by company+industry+use_case route first, then falls back
    to global industry/use_case and company-level mappings.
    """
    pair = (_normalize_field(industry), _normalize_field(use_case))
    company_key = _normalize_company(company_name)
    file_name = _COMPANY_PAIR_PROMPT_FILES.get((company_key, pair[0], pair[1]))
    if not file_name:
        file_name = _PROMPT_FILES.get(pair)
    if not file_name:
        file_name = _COMPANY_PROMPT_FILES.get(company_key)
        if not file_name:
            return None

    content = _load_prompt(file_name)
    return content or None


def build_gemini_model_override(company_name: Optional[str], industry: Optional[str], use_case: Optional[str]) -> Optional[dict]:
    """
    Constructs the Vapi model override payload for Google Gemini if the request
    should use a Darwix-specific prompt.
    """
    prompt = resolve_prompt(company_name, industry, use_case)
    if not prompt:
        return None

    return {
        "provider": "google",
        "model": "gemini-2.5-flash",
        "messages": [
            {
                "role": "system",
                "content": prompt,
            }
        ],
    }
