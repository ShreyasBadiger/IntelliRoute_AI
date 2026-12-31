"""Classification evaluation dataset helpers (T036; research R19, spec SC-004).

The dataset lives in `tests/fixtures/classification_eval.yaml`. The intended classification of
each entry is the prefix of its `id` (for example `complex_reasoning-07`); human labels go in
`label`, `labeler_a`, and `labeler_b` (T036 part (b)). T045 reuses `routing_request` to route the
same entries.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.tokens import count_message_parts
from intelliroute.domain.types import Classification

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DATASET_PATH = FIXTURES / "classification_eval.yaml"
HOLDOUT_MANIFEST_PATH = FIXTURES / "classification_eval.holdout.sha256"

LABEL_FIELDS = ("label", "labeler_a", "labeler_b")
STRUCTURED_FORMATS = frozenset({"json_object", "json_schema"})


@dataclass(frozen=True)
class EvalEntry:
    id: str
    split: str
    raw: dict[str, Any]

    @property
    def intended(self) -> Classification:
        return Classification(self.id.rsplit("-", 1)[0])

    @property
    def label(self) -> str:
        return str(self.raw.get("label") or "")


def load_dataset(path: Path = DATASET_PATH) -> tuple[int, tuple[EvalEntry, ...]]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = tuple(
        EvalEntry(id=item["id"], split=item["split"], raw=item) for item in document["entries"]
    )
    return int(document["version"]), entries


def routing_request(entry: EvalEntry) -> RoutingRequest:
    """Map a dataset entry to the domain's `RoutingRequest`, as `api/mappers.py` will.

    Counting is delegated to the shared `count_message_parts` (research R11); only the dataset's
    extra `images` field is handled here.
    """
    raw = entry.raw
    parts = count_message_parts(raw["messages"])
    response_format = raw.get("response_format") or {}
    return RoutingRequest(
        requested_model="auto",
        user_texts=parts.user_texts,
        text_part_chars=parts.text_part_chars,
        message_count=parts.message_count,
        turn_count=parts.turn_count,
        image_count=parts.image_count + len(raw.get("images") or []),
        has_tools=bool(raw.get("tools")),
        structured_output_requested=response_format.get("type") in STRUCTURED_FORMATS,
        max_output_tokens=None,
    )


def holdout_digest(path: Path = DATASET_PATH) -> str:
    """SHA-256 over the dataset version and the holdout entries, including their labels.

    T036 part (b) writes this value to `classification_eval.holdout.sha256` to freeze the
    holdout: `uv run python -c "from tests.support.eval_dataset import holdout_digest;
    print(holdout_digest())"`.
    """
    version, entries = load_dataset(path)
    holdout = [
        {k: v for k, v in e.raw.items() if k not in ("labeler_a", "labeler_b", "notes")}
        for e in entries
        if e.split == "holdout"
    ]
    canonical = json.dumps(
        {"version": version, "holdout": holdout},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
