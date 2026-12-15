import json
from pathlib import Path

BRAND = json.loads(
    (Path(__file__).parent / "public" / "branding" / "brand.json").read_text(
        encoding="utf-8"
    )
)
