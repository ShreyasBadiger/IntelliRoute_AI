"""Classification accuracy against the labeled evaluation dataset (T036; spec SC-004, R19).

Part (a) checks the dataset manifest and coverage and prints a dev-split confusion matrix
against the authors' intended classes. The SC-004 accuracy gate runs on the holdout split once
T036 part (b), the human labeling sign-off, is complete: every holdout entry has a `label` and
`classification_eval.holdout.sha256` freezes the holdout. Until then it is skipped.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from pathlib import Path

import pytest

from intelliroute.domain.classification import RuleBasedClassifier
from intelliroute.domain.models import RoutingRules
from intelliroute.domain.types import Classification
from intelliroute.infrastructure.config.loader import load_configuration
from intelliroute.infrastructure.config.settings import Settings
from tests.support.eval_dataset import (
    HOLDOUT_MANIFEST_PATH,
    LABEL_FIELDS,
    EvalEntry,
    holdout_digest,
    load_dataset,
    routing_request,
)

ROOT = Path(__file__).resolve().parents[2]
CLASSES = tuple(Classification)
PER_CLASS = 20
PER_SPLIT = 10
MIN_ACCURACY = 0.90
MIN_RECALL = 0.80


@pytest.fixture(scope="module")
def dataset() -> tuple[int, tuple[EvalEntry, ...]]:
    return load_dataset()


@pytest.fixture(scope="module")
def rules() -> RoutingRules:
    """The default shipped `config/routing.yaml`, loaded through the real loader."""
    settings = Settings(
        models_file=ROOT / "tests" / "fixtures" / "models.test.yaml",
        routing_file=ROOT / "config" / "routing.yaml",
        clients_file=ROOT / "tests" / "fixtures" / "clients.test.yaml",
    )
    return load_configuration(settings, environ={}).rules


def predict(entries: Iterable[EvalEntry], rules: RoutingRules) -> dict[str, Classification]:
    classifier = RuleBasedClassifier()
    return {e.id: classifier.classify(routing_request(e), rules).classification for e in entries}


def confusion_matrix(pairs: Iterable[tuple[Classification, Classification]]) -> str:
    counts = Counter(pairs)
    short = {c: c.value[:10] for c in CLASSES}
    lines = ["actual \\ predicted".ljust(24) + "".join(short[c].rjust(12) for c in CLASSES)]
    for actual in CLASSES:
        row = "".join(str(counts[(actual, p)]).rjust(12) for p in CLASSES)
        lines.append(actual.value.ljust(24) + row)
    return "\n".join(lines)


# --- part (a): manifest and coverage -------------------------------------------------------------


def test_manifest(dataset: tuple[int, tuple[EvalEntry, ...]]) -> None:
    version, entries = dataset
    assert version == 1
    assert len(entries) == len(CLASSES) * PER_CLASS
    assert len({e.id for e in entries}) == len(entries), "ids must be unique"
    assert Counter(e.intended for e in entries) == dict.fromkeys(CLASSES, PER_CLASS)
    assert Counter((e.intended, e.split) for e in entries) == {
        (c, s): PER_SPLIT for c in CLASSES for s in ("dev", "holdout")
    }
    valid_labels = {""} | {c.value for c in CLASSES}
    for entry in entries:
        assert entry.raw["messages"], entry.id
        assert any(m["role"] == "user" for m in entry.raw["messages"]), entry.id
        for name in (*LABEL_FIELDS, "notes"):
            assert isinstance(entry.raw.get(name), str), f"{entry.id}: {name} must be a string"
        for name in LABEL_FIELDS:
            assert entry.raw[name] in valid_labels, f"{entry.id}: invalid {name}"


def test_dataset_covers_the_sc004_cases(
    dataset: tuple[int, tuple[EvalEntry, ...]], rules: RoutingRules
) -> None:
    _, entries = dataset
    classifier = RuleBasedClassifier()
    covered: set[str] = set()
    for entry in entries:
        request = routing_request(entry)
        result = classifier.classify(request, rules)
        rule_set = set(result.matched_rules)
        tokens = result.estimated_input_tokens
        roles = {m["role"] for m in entry.raw["messages"]}
        non_user_text = " ".join(
            m["content"] for m in entry.raw["messages"] if m["role"] != "user"
        ).lower()
        keywords = rules.reasoning_keywords + rules.extraction_keywords
        groups = {
            "structured"
            if r == "response_format" or r.removeprefix("keyword:") in rules.extraction_keywords
            else "complex"
            if r.removeprefix("keyword:") in rules.reasoning_keywords
            or r in (f"tokens>={rules.complex_min_tokens}", f"turns>={rules.complex_min_turns}")
            else "moderate"
            for r in rule_set - {"default"}
        }
        if {"structured", "complex"} <= groups:
            covered.add("mixed_signals")
        if request.turn_count >= rules.moderate_min_turns:
            covered.add("multi_turn")
        if roles - {"user"} and any(k in non_user_text for k in keywords):
            covered.add("non_user_keywords")
        if request.has_tools:
            covered.add("tools")
        if request.image_count:
            covered.add("images")
        for name, threshold in (
            ("moderate_tokens", rules.moderate_min_tokens),
            ("complex_tokens", rules.complex_min_tokens),
        ):
            if 0.9 * threshold <= tokens <= 1.1 * threshold:
                covered.add(f"{name}_{'below' if tokens < threshold else 'at_or_above'}")
        for name, threshold in (
            ("moderate_turns", rules.moderate_min_turns),
            ("complex_turns", rules.complex_min_turns),
        ):
            if request.turn_count == threshold:
                covered.add(name)
    assert covered >= {
        "mixed_signals",
        "multi_turn",
        "non_user_keywords",
        "tools",
        "images",
        "moderate_tokens_below",
        "moderate_tokens_at_or_above",
        "complex_tokens_below",
        "complex_tokens_at_or_above",
        "moderate_turns",
        "complex_turns",
    }


def test_dev_split_confusion_matrix(
    dataset: tuple[int, tuple[EvalEntry, ...]], rules: RoutingRules
) -> None:
    """Informational only: dev predictions against the authors' intended classes."""
    _, entries = dataset
    dev = [e for e in entries if e.split == "dev"]
    predictions = predict(dev, rules)
    assert predictions == predict(dev, rules), "classification must be deterministic"
    print(
        "\nDev split (intended vs predicted):\n"
        + confusion_matrix((e.intended, predictions[e.id]) for e in dev)
    )


# --- part (b): SC-004 gate on the labeled, frozen holdout --------------------------------------


def test_holdout_accuracy(dataset: tuple[int, tuple[EvalEntry, ...]], rules: RoutingRules) -> None:
    version, entries = dataset
    holdout = [e for e in entries if e.split == "holdout"]
    if any(not e.label for e in holdout) or not HOLDOUT_MANIFEST_PATH.exists():
        pytest.skip(
            "SC-004 accuracy gate awaits T036 part (b): holdout labels are not signed off and "
            "frozen in classification_eval.holdout.sha256 yet"
        )

    frozen = HOLDOUT_MANIFEST_PATH.read_text(encoding="utf-8").strip()
    assert frozen == holdout_digest(), (
        "the holdout changed after it was frozen; bump the dataset version and re-freeze"
    )

    predictions = predict(holdout, rules)
    pairs = [(Classification(e.label), predictions[e.id]) for e in holdout]
    accuracy = sum(actual is predicted for actual, predicted in pairs) / len(pairs)
    recalls = {
        c: sum(1 for a, p in pairs if a is c and p is c)
        / max(1, sum(1 for a, _ in pairs if a is c))
        for c in CLASSES
    }
    agreement = sum(1 for e in holdout if e.raw["labeler_a"] == e.raw["labeler_b"]) / len(holdout)
    print(
        f"\nHoldout v{version}: accuracy {accuracy:.1%}; labeler agreement {agreement:.1%}\n"
        + confusion_matrix(pairs)
    )

    assert accuracy >= MIN_ACCURACY
    for classification, recall in recalls.items():
        assert recall >= MIN_RECALL, f"recall for {classification.value} is {recall:.1%}"
