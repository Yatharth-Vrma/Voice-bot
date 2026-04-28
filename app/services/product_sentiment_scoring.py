import csv
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List

from django.conf import settings
from openai import OpenAI

logger = logging.getLogger(__name__)

DEFAULT_SCORECARD_CSV = "VB Scoring Category Grid (1).csv"
DEFAULT_SCORECARD_JSON = "vb_scoring_category_grid.json"
MAX_TRANSCRIPT_CHARS = 18000
VALID_SCORE_VALUES = ("Yes", "Partial Yes", "No")
MIN_RUBRIC_MATCH_RATIO = 0.8
MAX_LLM_SCORING_ATTEMPTS = 2

_RUBRIC_CACHE: List[Dict[str, Any]] | None = None
_RUBRIC_CACHE_PATH: Path | None = None


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _slugify(text: str) -> str:
    if not text:
        return ""
    lowered = text.strip().lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", "_", lowered)
    return cleaned.strip("_")


def _load_rubric_from_csv(scorecard_path: Path) -> List[Dict[str, Any]]:
    def _read_rows() -> List[dict]:
        for encoding in ("utf-8-sig", "cp1252"):
            try:
                with open(scorecard_path, newline="", encoding=encoding) as handle:
                    return list(csv.DictReader(handle))
            except UnicodeDecodeError:
                continue
        with open(scorecard_path, newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    rubric: List[Dict[str, Any]] = []
    try:
        for row in _read_rows():
            category = (row.get("Category") or "").strip()
            subcategory = (row.get("Subcategory") or "").strip()
            description = (
                (row.get("Description") or row.get("Description ") or "").strip()
            )
            max_score = _safe_float(row.get("Score"), 0.0)
            if not category or not subcategory:
                continue
            rubric.append(
                {
                    "category_title": category,
                    "subcategory_title": subcategory,
                    "description": description,
                    "max_score": max_score,
                    "category_slug": _slugify(category),
                    "subcategory_slug": _slugify(subcategory),
                }
            )
    except Exception as exc:
        logger.exception("[product_sentiment] failed to load scorecard CSV: %s", exc)
        return []
    return rubric


def _load_rubric_from_json(scorecard_path: Path) -> List[Dict[str, Any]]:
    try:
        with open(scorecard_path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception as exc:
        logger.exception("[product_sentiment] failed to load scorecard JSON: %s", exc)
        return []

    items = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        logger.warning("[product_sentiment] invalid JSON rubric format at %s", scorecard_path)
        return []

    rubric: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        category = str(item.get("category_title") or item.get("category") or "").strip()
        subcategory = str(item.get("subcategory_title") or item.get("subcategory") or "").strip()
        description = str(item.get("description") or "").strip()
        max_score = _safe_float(item.get("max_score"), 0.0)
        if not category or not subcategory:
            continue
        rubric.append(
            {
                "category_title": category,
                "subcategory_title": subcategory,
                "description": description,
                "max_score": max_score,
                "category_slug": _slugify(str(item.get("category_slug") or category)),
                "subcategory_slug": _slugify(str(item.get("subcategory_slug") or subcategory)),
            }
        )
    return rubric


def _load_rubric(scorecard_path: Path | None = None) -> List[Dict[str, Any]]:
    global _RUBRIC_CACHE, _RUBRIC_CACHE_PATH
    base_dir = Path(settings.BASE_DIR)
    default_json = base_dir / DEFAULT_SCORECARD_JSON
    default_csv = base_dir / DEFAULT_SCORECARD_CSV

    if scorecard_path is None:
        scorecard_path = default_json if default_json.exists() else default_csv

    if _RUBRIC_CACHE is not None and _RUBRIC_CACHE_PATH == scorecard_path:
        return _RUBRIC_CACHE

    if not scorecard_path.exists():
        logger.warning("[product_sentiment] scorecard missing at %s", scorecard_path)
        return []

    if scorecard_path.suffix.lower() == ".json":
        rubric = _load_rubric_from_json(scorecard_path)
    else:
        rubric = _load_rubric_from_csv(scorecard_path)

    if rubric and scorecard_path in (default_json, default_csv):
        _RUBRIC_CACHE = rubric
        _RUBRIC_CACHE_PATH = scorecard_path
    return rubric


def _coerce_transcript(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return {}
    return {}


def _build_transcript_text(transcript_payload: Any) -> str:
    payload = _coerce_transcript(transcript_payload)
    if not isinstance(payload, dict):
        return ""

    segments = payload.get("results", {}).get("audio_segments") or []
    lines: List[str] = []
    if isinstance(segments, list):
        for segment in segments:
            if not isinstance(segment, dict):
                continue
            speaker = str(segment.get("speaker_label") or segment.get("speaker") or "")
            speaker_lower = speaker.lower()
            label = "Agent" if speaker_lower in ("agent", "assistant", "ai", "bot") else "Customer"
            text = str(segment.get("transcript") or segment.get("text") or "").strip()
            if not text:
                continue
            lines.append(f"{label}: {text}")

    if not lines:
        fallback = (
            payload.get("results", {})
            .get("transcripts", {})
            .get("transcript")
        ) or (
            payload.get("results", {})
            .get("full_transcription", {})
            .get("transcript")
        )
        if isinstance(fallback, str):
            lines.append(fallback.strip())

    # Some code paths store a simplified transcript format like:
    # {"transcript": [{"speaker": "bot", "text": "..."}, ...]}
    if not lines:
        turns = payload.get("transcript")
        if isinstance(turns, list):
            for turn in turns:
                if not isinstance(turn, dict):
                    continue
                speaker = str(turn.get("speaker") or turn.get("role") or "").strip().lower()
                label = "Agent" if speaker in ("bot", "agent", "assistant", "ai") else "Customer"
                text = str(turn.get("text") or turn.get("message") or "").strip()
                if not text:
                    continue
                lines.append(f"{label}: {text}")

    transcript_text = "\n".join(line for line in lines if line)
    if len(transcript_text) > MAX_TRANSCRIPT_CHARS:
        transcript_text = transcript_text[-MAX_TRANSCRIPT_CHARS:]
    return transcript_text.strip()


def _score_from_value(value: str, max_score: float) -> float:
    """
    Deterministic scoring aligned with the rubric:
    - Yes -> full points
    - Partial Yes -> half points
    - No -> 0
    """
    if max_score <= 0:
        return 0.0
    if value == "Yes":
        return float(max_score)
    if value == "Partial Yes":
        return float(max_score) / 2.0
    return 0.0


def _normalize_score_value(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("yes", "y"):
        return "Yes"
    if text in ("partial yes", "partial_yes", "partial", "partially", "maybe"):
        return "Partial Yes"
    return "No"


def _parse_json_payload(raw: str) -> Any:
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start_list = text.find("[")
        end_list = text.rfind("]")
        if start_list != -1 and end_list != -1 and end_list > start_list:
            snippet = text[start_list : end_list + 1]
            try:
                return json.loads(snippet)
            except json.JSONDecodeError:
                pass
        start_obj = text.find("{")
        end_obj = text.rfind("}")
        if start_obj != -1 and end_obj != -1 and end_obj > start_obj:
            snippet = text[start_obj : end_obj + 1]
            try:
                return json.loads(snippet)
            except json.JSONDecodeError:
                pass
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _build_rubric_indexes(
    rubric: List[Dict[str, Any]],
) -> tuple[set[tuple[str, str]], dict[tuple[str, str], tuple[str, str]]]:
    valid_pairs: set[tuple[str, str]] = set()
    title_to_slug: dict[tuple[str, str], tuple[str, str]] = {}
    for item in rubric:
        cat_slug = _slugify(item.get("category_slug") or "")
        sub_slug = _slugify(item.get("subcategory_slug") or "")
        if not cat_slug or not sub_slug:
            continue
        valid_pairs.add((cat_slug, sub_slug))
        title_key = (
            _slugify(item.get("category_title") or ""),
            _slugify(item.get("subcategory_title") or ""),
        )
        title_to_slug[title_key] = (cat_slug, sub_slug)
    return valid_pairs, title_to_slug


def _flatten_scored_items(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []

    for key in ("items", "scores", "results", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]

    category_items = payload.get("categories")
    flattened: List[Dict[str, Any]] = []
    if isinstance(category_items, list):
        for category in category_items:
            if not isinstance(category, dict):
                continue
            cat_name = (
                category.get("category_slug")
                or category.get("category")
                or category.get("category_title")
                or category.get("title")
            )
            sub_items = category.get("subcategories") or category.get("items") or []
            if not isinstance(sub_items, list):
                continue
            for sub in sub_items:
                if not isinstance(sub, dict):
                    continue
                merged = dict(sub)
                merged.setdefault("category_slug", cat_name)
                flattened.append(merged)
        if flattened:
            return flattened

    return []


def _normalize_scored_payload(
    payload: Any, rubric: List[Dict[str, Any]]
) -> tuple[Dict[tuple[str, str], Dict[str, Any]], int]:
    valid_pairs, title_to_slug = _build_rubric_indexes(rubric)
    raw_items = _flatten_scored_items(payload)
    score_map: Dict[tuple[str, str], Dict[str, Any]] = {}
    unknown_count = 0

    for item in raw_items:
        cat_value = item.get("category_slug")
        if isinstance(cat_value, dict):
            cat_value = (
                cat_value.get("slug")
                or cat_value.get("title")
                or cat_value.get("name")
            )
        if not cat_value:
            cat_value = item.get("category") or item.get("category_title")

        sub_value = item.get("subcategory_slug")
        if isinstance(sub_value, dict):
            sub_value = (
                sub_value.get("slug")
                or sub_value.get("title")
                or sub_value.get("name")
            )
        if not sub_value:
            sub_value = (
                item.get("subcategory")
                or item.get("subcategory_title")
                or item.get("metric")
                or item.get("title")
            )

        pair = (_slugify(cat_value or ""), _slugify(sub_value or ""))
        canonical_pair = None
        if pair in valid_pairs:
            canonical_pair = pair
        else:
            canonical_pair = title_to_slug.get(pair)

        if not canonical_pair:
            unknown_count += 1
            continue

        score_map[canonical_pair] = {
            "value": _normalize_score_value(item.get("value")),
            "reason": _as_text(item.get("reason")),
            "sentence": _as_text(item.get("sentence")),
            "nudges": _as_text(item.get("nudges")),
        }

    return score_map, unknown_count


def _build_scoring_prompt(
    prompt_items: List[Dict[str, Any]], transcript_text: str, strict: bool = False
) -> str:
    output_shape = (
        "{\"items\":[{\"category_slug\":\"...\",\"subcategory_slug\":\"...\","
        "\"value\":\"Yes|Partial Yes|No\",\"reason\":\"...\",\"sentence\":\"...\",\"nudges\":\"...\"}]}"
    )
    strict_note = ""
    if strict:
        strict_note = (
            "STRICT MODE: Output must be exactly one JSON object with one key 'items'. "
            "Each item must include all required keys. Do not add extra keys.\n"
        )
    return (
        "You are scoring a voice call transcript against a rubric.\n"
        f"{strict_note}"
        "Return ONLY valid JSON object in this exact shape:\n"
        f"{output_shape}\n"
        "Rules:\n"
        "- category_slug and subcategory_slug must exactly match rubric slugs.\n"
        f"- value must be one of: {', '.join(VALID_SCORE_VALUES)}.\n"
        "- reason/sentence/nudges should be concise strings.\n\n"
        f"Rubric:\n{json.dumps(prompt_items, ensure_ascii=True)}\n\n"
        f"Transcript:\n{transcript_text}\n"
    )


def build_product_sentiment(
    transcript_payload: Any,
    duration_seconds: Any = None,
    scorecard_path: Path | None = None,
) -> tuple[Dict[str, Any], float]:
    rubric = _load_rubric(scorecard_path)
    if not rubric:
        return {}, 0.0

    transcript_text = _build_transcript_text(transcript_payload)
    if not transcript_text:
        product_sentiment = _build_default_sentiment(rubric, "No transcript available.")
        return product_sentiment, 0.0
    if not getattr(settings, "OPENAI_API_KEY", None):
        product_sentiment = _build_default_sentiment(rubric, "Scoring disabled: missing OPENAI_API_KEY.")
        return product_sentiment, 0.0

    prompt_items = [
        {
            "category_slug": item["category_slug"],
            "subcategory_slug": item["subcategory_slug"],
            "category_title": item["category_title"],
            "subcategory_title": item["subcategory_title"],
            "description": item["description"],
            "max_score": item["max_score"],
        }
        for item in rubric
    ]
    score_map: Dict[tuple[str, str], Dict[str, Any]] = {}
    unknown_count = 0
    try:
        client = OpenAI(api_key=settings.OPENAI_API_KEY)
        expected_items = len(rubric)
        minimum_matches = max(1, int(expected_items * MIN_RUBRIC_MATCH_RATIO))

        for attempt in range(MAX_LLM_SCORING_ATTEMPTS):
            strict_attempt = attempt > 0
            attempt_prompt = _build_scoring_prompt(prompt_items, transcript_text, strict=strict_attempt)
            response = client.chat.completions.create(
                model="gpt-5-mini",
                messages=[
                    {"role": "system", "content": "You return strictly valid JSON only."},
                    {"role": "user", "content": attempt_prompt},
                ],
                reasoning_effort="medium",
            )
            raw = (response.choices[0].message.content or "").strip()
            parsed_payload = _parse_json_payload(raw)
            attempt_score_map, attempt_unknown_count = _normalize_scored_payload(parsed_payload, rubric)
            logger.info(
                "[product_sentiment] attempt=%s matched=%s/%s unknown=%s",
                attempt + 1,
                len(attempt_score_map),
                expected_items,
                attempt_unknown_count,
            )

            if len(attempt_score_map) > len(score_map):
                score_map = attempt_score_map
                unknown_count = attempt_unknown_count

            if len(score_map) >= minimum_matches:
                break
    except Exception as exc:
        logger.exception("[product_sentiment] scoring failed: %s", exc)
        product_sentiment = _build_default_sentiment(rubric, "Scoring failed.")
        return product_sentiment, 0.0

    if not score_map:
        logger.warning("[product_sentiment] no rubric items matched; using parse-mismatch fallback")
        product_sentiment = _build_default_sentiment(rubric, "Scoring parse mismatch.")
        return product_sentiment, 0.0

    total_score = 0.0
    product_sentiment: Dict[str, Any] = {}
    parse_mismatch = len(score_map) < len(rubric)
    if parse_mismatch:
        logger.warning(
            "[product_sentiment] partial rubric match matched=%s/%s unknown=%s",
            len(score_map),
            len(rubric),
            unknown_count,
        )
    for item in rubric:
        cat = item["category_slug"]
        sub = item["subcategory_slug"]
        max_score = _safe_float(item.get("max_score"), 0.0)
        scored = score_map.get((cat, sub), {})

        value = _normalize_score_value(scored.get("value"))
        score_val = _score_from_value(value, max_score)
        reason = _as_text(scored.get("reason"))
        sentence = _as_text(scored.get("sentence"))
        nudges = _as_text(scored.get("nudges"))
        if parse_mismatch and not scored:
            reason = "Scoring parse mismatch."
            nudges = "Review transcript and rerun scoring for this rubric item."

        category_entry = product_sentiment.setdefault(
            cat, {"title": item["category_title"]}
        )
        category_entry[sub] = {
            "title": item["subcategory_title"],
            "value": value,
            "reason": reason,
            "sentence": sentence,
            "total_score": max_score,
            "score": score_val,
            "nudges": nudges,
        }
        total_score += score_val

    return product_sentiment, total_score


def _build_default_sentiment(rubric: List[Dict[str, Any]], reason: str) -> Dict[str, Any]:
    product_sentiment: Dict[str, Any] = {}
    for item in rubric:
        category_entry = product_sentiment.setdefault(
            item["category_slug"], {"title": item["category_title"]}
        )
        category_entry[item["subcategory_slug"]] = {
            "title": item["subcategory_title"],
            "value": "No",
            "reason": reason,
            "sentence": "",
            "total_score": _safe_float(item.get("max_score"), 0.0),
            "score": 0.0,
            "nudges": "Add clear evidence in the transcript.",
        }
    return product_sentiment
