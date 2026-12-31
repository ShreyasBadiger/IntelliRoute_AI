"""Rule-based request classification (T031; spec FR-004, US3 scenario 5)."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from dataclasses import dataclass, replace

import pytest

from intelliroute.domain.classification import RuleBasedClassifier
from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.types import Classification

RULES = RoutingRules(
    reasoning_keywords=(
        "step by step",
        "analyze",
        "analyse",
        "compare",
        "prove",
        "derive",
        "trade-off",
        "tradeoffs",
        "root cause",
        "evaluate",
    ),
    extraction_keywords=("extract", "as json", "json schema", "structured output", "parse into"),
)

SIMPLE = Classification.SIMPLE
MODERATE = Classification.MODERATE
COMPLEX = Classification.COMPLEX_REASONING
STRUCTURED = Classification.STRUCTURED_EXTRACTION


@dataclass(frozen=True)
class Spec:
    """A compact description of a request; `tokens` is the exact estimate to produce."""

    texts: tuple[str, ...] = ("hello",)
    tokens: int | None = None
    turns: int = 1
    tools: bool = False
    images: int = 0
    structured: bool = False


def build(spec: Spec) -> RoutingRequest:
    parts = [len(t) for t in spec.texts]
    if spec.tokens is not None:
        base = sum(-(-c // 4) for c in parts) + 4 * spec.turns + 85 * spec.images
        padding = spec.tokens - base
        assert padding >= 0, "spec.tokens is too small for the other parts"
        # The padding is non-user text (for example a system prompt): counted, never matched.
        parts.append(padding * 4)
    return RoutingRequest(
        requested_model="auto",
        user_texts=spec.texts,
        text_part_chars=tuple(parts),
        message_count=spec.turns,
        turn_count=spec.turns,
        image_count=spec.images,
        has_tools=spec.tools,
        structured_output_requested=spec.structured,
        max_output_tokens=None,
    )


def classify(spec: Spec, rules: RoutingRules = RULES) -> tuple[Classification, tuple[str, ...]]:
    result = RuleBasedClassifier().classify(build(spec), rules)
    return result.classification, result.matched_rules


# --- each FR-004.5 rule on its own -------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "expected", "rule"),
    [
        (Spec(structured=True), STRUCTURED, "response_format"),
        (Spec(texts=("Please extract the dates",)), STRUCTURED, "keyword:extract"),
        (Spec(texts=("Return it as JSON",)), STRUCTURED, "keyword:as json"),
        (Spec(texts=("Think step by step",)), COMPLEX, "keyword:step by step"),
        (Spec(texts=("What is the root cause?",)), COMPLEX, "keyword:root cause"),
        (Spec(tokens=2000), COMPLEX, "tokens>=2000"),
        (Spec(turns=8), COMPLEX, "turns>=8"),
        (Spec(tokens=300), MODERATE, "tokens>=300"),
        (Spec(turns=3), MODERATE, "turns>=3"),
        (Spec(tools=True), MODERATE, "tools"),
        (Spec(images=1), MODERATE, "images"),
        (Spec(), SIMPLE, "default"),
    ],
)
def test_each_rule_individually(spec: Spec, expected: Classification, rule: str) -> None:
    classification, matched = classify(spec)
    assert classification is expected
    assert rule in matched


def test_no_signals_is_simple_with_only_the_default_rule() -> None:
    assert classify(Spec()) == (SIMPLE, ("default",))


def test_tools_alone_and_images_alone_are_moderate() -> None:
    assert classify(Spec(tools=True)) == (MODERATE, ("tools",))
    assert classify(Spec(images=1)) == (MODERATE, ("images",))


# --- thresholds: exactly at, one below, one above ----------------------------------------------


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (299, SIMPLE),
        (300, MODERATE),
        (301, MODERATE),
        (1999, MODERATE),
        (2000, COMPLEX),
        (2001, COMPLEX),
    ],
)
def test_token_thresholds(tokens: int, expected: Classification) -> None:
    classification, _ = classify(Spec(tokens=tokens))
    assert classification is expected


@pytest.mark.parametrize(
    ("turns", "expected"),
    [(2, SIMPLE), (3, MODERATE), (4, MODERATE), (7, MODERATE), (8, COMPLEX), (9, COMPLEX)],
)
def test_turn_thresholds(turns: int, expected: Classification) -> None:
    classification, _ = classify(Spec(turns=turns))
    assert classification is expected


def test_thresholds_come_from_routing_rules() -> None:
    custom = replace(RULES, moderate_min_tokens=50, complex_min_tokens=100, moderate_min_turns=2)
    assert classify(Spec(tokens=50), custom)[0] is MODERATE
    assert classify(Spec(tokens=100), custom)[0] is COMPLEX
    assert classify(Spec(turns=2), custom)[0] is MODERATE
    assert "tokens>=100" in classify(Spec(tokens=100), custom)[1]


# --- ambiguous requests: every pair of mixed signals -------------------------------------------

Signal = tuple[Callable[[Spec], Spec], Classification, frozenset[str], str]

SIGNALS: dict[str, Signal] = {
    "response_format": (
        lambda s: replace(s, structured=True),
        STRUCTURED,
        frozenset({"response_format"}),
        "structured",
    ),
    "extraction_keyword": (
        lambda s: replace(s, texts=(*s.texts, "extract the totals")),
        STRUCTURED,
        frozenset({"keyword:extract"}),
        "texts-extract",
    ),
    "reasoning_keyword": (
        lambda s: replace(s, texts=(*s.texts, "compare both options")),
        COMPLEX,
        frozenset({"keyword:compare"}),
        "texts-reason",
    ),
    "complex_tokens": (
        lambda s: replace(s, tokens=2000),
        COMPLEX,
        frozenset({"tokens>=2000", "tokens>=300"}),
        "tokens",
    ),
    "complex_turns": (
        lambda s: replace(s, turns=8),
        COMPLEX,
        frozenset({"turns>=8", "turns>=3"}),
        "turns",
    ),
    "moderate_tokens": (
        lambda s: replace(s, tokens=300),
        MODERATE,
        frozenset({"tokens>=300"}),
        "tokens",
    ),
    "moderate_turns": (
        lambda s: replace(s, turns=3),
        MODERATE,
        frozenset({"turns>=3"}),
        "turns",
    ),
    "tools": (lambda s: replace(s, tools=True), MODERATE, frozenset({"tools"}), "tools"),
    "images": (lambda s: replace(s, images=1), MODERATE, frozenset({"images"}), "images"),
}

PRECEDENCE = (STRUCTURED, COMPLEX, MODERATE, SIMPLE)

PAIRS = [
    (a, b)
    for a, b in itertools.combinations(SIGNALS, 2)
    if SIGNALS[a][3] != SIGNALS[b][3]  # skip pairs that set the same request field
]


@pytest.mark.parametrize(("first", "second"), PAIRS)
def test_mixed_signals_resolve_by_precedence_and_list_every_rule(first: str, second: str) -> None:
    spec = Spec()
    for name in (first, second):
        spec = SIGNALS[name][0](spec)
    expected = min((SIGNALS[first][1], SIGNALS[second][1]), key=PRECEDENCE.index)

    classification, matched = classify(spec)

    assert classification is expected
    assert SIGNALS[first][2] | SIGNALS[second][2] <= set(matched)
    assert "default" not in matched


def test_all_signals_together_resolve_to_structured_extraction() -> None:
    spec = Spec(
        texts=("extract and analyze",), tokens=2500, turns=9, tools=True, images=1, structured=True
    )
    classification, matched = classify(spec)
    assert classification is STRUCTURED
    assert matched == (
        "response_format",
        "keyword:extract",
        "keyword:analyze",
        "tokens>=2000",
        "turns>=8",
        "tokens>=300",
        "turns>=3",
        "tools",
        "images",
    )


# --- keyword matching ----------------------------------------------------------------------------


def test_keywords_outside_user_messages_are_ignored() -> None:
    # System, developer, assistant, and tool text only contribute characters (US3 scenario 5):
    # the padding part in `build` stands for such text and is never matched.
    request = RoutingRequest(
        requested_model="auto",
        user_texts=("What time is it?",),
        text_part_chars=(16, len("Always analyze step by step and extract as JSON.")),
        message_count=2,
        turn_count=1,
        image_count=0,
        has_tools=False,
        structured_output_requested=False,
        max_output_tokens=None,
    )
    result = RuleBasedClassifier().classify(request, RULES)
    assert result.classification is SIMPLE
    assert result.matched_rules == ("default",)


@pytest.mark.parametrize(
    "text",
    ["Analyze this", "ANALYZE this", "please analyze.", "(analyze)", "first, re-analyze it"],
)
def test_keyword_matching_is_case_insensitive_whole_word(text: str) -> None:
    assert classify(Spec(texts=(text,))) == (COMPLEX, ("keyword:analyze",))


@pytest.mark.parametrize(
    "text", ["psychoanalyzed", "analyzed it", "analyzer output", "extraction done", "reprove"]
)
def test_partial_words_do_not_match(text: str) -> None:
    assert classify(Spec(texts=(text,))) == (SIMPLE, ("default",))


def test_phrases_match_case_insensitively_and_across_whitespace() -> None:
    assert classify(Spec(texts=("Go Step By Step",)))[1] == ("keyword:step by step",)
    assert classify(Spec(texts=("go step  by\nstep",)))[1] == ("keyword:step by step",)
    assert classify(Spec(texts=("stepbystep",)))[0] is SIMPLE


def test_keyword_in_any_user_message_matches() -> None:
    spec = Spec(texts=("hello", "now, prove it"))
    assert classify(spec) == (COMPLEX, ("keyword:prove",))


def test_keywords_are_listed_once_in_configured_order() -> None:
    spec = Spec(texts=("evaluate and compare", "compare again; evaluate"))
    assert classify(spec)[1] == ("keyword:compare", "keyword:evaluate")


def test_keywords_come_from_routing_rules() -> None:
    custom = replace(RULES, reasoning_keywords=("ponder",), extraction_keywords=("tabulate",))
    assert classify(Spec(texts=("ponder this",)), custom) == (COMPLEX, ("keyword:ponder",))
    assert classify(Spec(texts=("tabulate it",)), custom) == (STRUCTURED, ("keyword:tabulate",))
    assert classify(Spec(texts=("analyze it",)), custom)[0] is SIMPLE


@pytest.mark.parametrize(
    "text",
    [
        "Please DER\u0130VE it",  # dotted capital I
        "der\u0131ve it",  # dotless i
        "\u017ftep by \u017ftep",  # long s
        "TRADE-OFF and Root  Cause",
        "stra\u00dfe extract",
        "nothing relevant here",
    ],
)
def test_keyword_matching_equals_plain_case_insensitive_regex(text: str) -> None:
    # The substring prefilter must never change which keywords match.
    keywords = RULES.extraction_keywords + RULES.reasoning_keywords
    expected = [
        f"keyword:{k}"
        for k in keywords
        if re.search(r"\b" + r"\s+".join(map(re.escape, k.split())) + r"\b", text, re.IGNORECASE)
    ]
    _, matched = classify(Spec(texts=(text,)))
    assert [r for r in matched if r.startswith("keyword:")] == expected


# --- result contents and determinism -----------------------------------------------------------


def test_result_carries_the_estimated_input_tokens() -> None:
    result = RuleBasedClassifier().classify(build(Spec(tokens=1234)), RULES)
    assert result.estimated_input_tokens == 1234


def test_custom_estimator_is_used() -> None:
    class Fixed:
        def estimate_input_tokens(self, request: RoutingRequest) -> int:
            return 5000

    result = RuleBasedClassifier(Fixed()).classify(build(Spec()), RULES)
    assert result.classification is COMPLEX
    assert result.estimated_input_tokens == 5000


def test_classification_is_deterministic() -> None:
    request = build(Spec(texts=("compare and extract",), tokens=400, turns=4, tools=True))
    results = {RuleBasedClassifier().classify(request, RULES) for _ in range(20)}
    assert len(results) == 1
