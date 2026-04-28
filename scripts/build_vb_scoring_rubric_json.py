import argparse
import csv
import json
import re
from pathlib import Path
from typing import List

from langchain_core.output_parsers import PydanticOutputParser
from pydantic import BaseModel, Field


class RubricItem(BaseModel):
    category_title: str = Field(..., min_length=1)
    subcategory_title: str = Field(..., min_length=1)
    description: str = ""
    max_score: float = 0.0
    winning_pitch_phrase: str = ""
    category_slug: str = Field(..., min_length=1)
    subcategory_slug: str = Field(..., min_length=1)


class RubricDocument(BaseModel):
    version: int = 1
    source_csv: str
    items: List[RubricItem]


def _slugify(text: str) -> str:
    if not text:
        return ""
    lowered = text.strip().lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9]+", "_", lowered)
    return cleaned.strip("_")


def _safe_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _read_csv_rows(csv_path: Path) -> List[dict]:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            with open(csv_path, newline="", encoding=encoding) as handle:
                return list(csv.DictReader(handle))
        except UnicodeDecodeError:
            continue
    with open(csv_path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _load_csv_items(csv_path: Path) -> List[RubricItem]:
    items: List[RubricItem] = []
    rows = _read_csv_rows(csv_path)
    for row in rows:
        category = (row.get("Category") or "").strip()
        subcategory = (row.get("Subcategory") or "").strip()
        if not category or not subcategory:
            continue
        description = (row.get("Description") or row.get("Description ") or "").strip()
        winning_pitch = (row.get("Winning Pitch Phrase") or "").strip()
        max_score = _safe_float(row.get("Score"))
        items.append(
            RubricItem(
                category_title=category,
                subcategory_title=subcategory,
                description=description,
                max_score=max_score,
                winning_pitch_phrase=winning_pitch,
                category_slug=_slugify(category),
                subcategory_slug=_slugify(subcategory),
            )
        )
    return items


def build_rubric_json(csv_path: Path, output_path: Path) -> None:
    items = _load_csv_items(csv_path)
    document = RubricDocument(
        source_csv=csv_path.name,
        items=items,
    )

    parser = PydanticOutputParser(pydantic_object=RubricDocument)
    validated = parser.parse(document.model_dump_json())
    payload = validated.model_dump()

    output_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    default_csv = repo_root / "VB Scoring Category Grid (1).csv"
    default_out = repo_root / "vb_scoring_category_grid.json"

    parser = argparse.ArgumentParser(description="Build rubric JSON from VB scoring CSV.")
    parser.add_argument("--csv", type=Path, default=default_csv, help="Path to the input CSV.")
    parser.add_argument("--out", type=Path, default=default_out, help="Path to the output JSON file.")
    args = parser.parse_args()

    csv_path = args.csv
    output_path = args.out
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path}")

    build_rubric_json(csv_path, output_path)
    print(f"Wrote rubric JSON to {output_path}")


if __name__ == "__main__":
    main()
