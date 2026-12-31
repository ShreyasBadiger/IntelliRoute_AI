"""Deterministic, rule-based request classification (spec FR-004, research R5)."""

from __future__ import annotations

import re
from functools import lru_cache

from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import ClassificationResult, RoutingRequest
from intelliroute.domain.tokens import HeuristicTokenEstimator, TokenEstimator
from intelliroute.domain.types import Classification


@lru_cache(maxsize=512)
def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    # Whole word or phrase, case-insensitive; any run of whitespace separates phrase words.
    words = (re.escape(word) for word in keyword.split())
    return re.compile(r"\b" + r"\s+".join(words) + r"\b", re.IGNORECASE)


def _matched_keywords(keywords: tuple[str, ...], texts: tuple[str, ...]) -> list[str]:
    return [
        f"keyword:{keyword}"
        for keyword in keywords
        if any(_keyword_pattern(keyword).search(text) for text in texts)
    ]


class RuleBasedClassifier:
    """Applies the FR-004.5 rules with the FR-004.4 precedence.

    Every rule is evaluated so `matched_rules` lists all that fired, grouped in precedence order:
    structured extraction, complex reasoning, then moderate.
    """

    def __init__(self, estimator: TokenEstimator | None = None) -> None:
        self._estimator = estimator if estimator is not None else HeuristicTokenEstimator()

    def classify(self, request: RoutingRequest, rules: RoutingRules) -> ClassificationResult:
        tokens = self._estimator.estimate_input_tokens(request)
        turns = request.turn_count

        structured: list[str] = []
        if request.structured_output_requested:
            structured.append("response_format")
        structured += _matched_keywords(rules.extraction_keywords, request.user_texts)

        complex_: list[str] = _matched_keywords(rules.reasoning_keywords, request.user_texts)
        if tokens >= rules.complex_min_tokens:
            complex_.append(f"tokens>={rules.complex_min_tokens}")
        if turns >= rules.complex_min_turns:
            complex_.append(f"turns>={rules.complex_min_turns}")

        moderate: list[str] = []
        if tokens >= rules.moderate_min_tokens:
            moderate.append(f"tokens>={rules.moderate_min_tokens}")
        if turns >= rules.moderate_min_turns:
            moderate.append(f"turns>={rules.moderate_min_turns}")
        if request.has_tools:
            moderate.append("tools")
        if request.image_count > 0:
            moderate.append("images")

        if structured:
            classification = Classification.STRUCTURED_EXTRACTION
        elif complex_:
            classification = Classification.COMPLEX_REASONING
        elif moderate:
            classification = Classification.MODERATE
        else:
            classification = Classification.SIMPLE

        matched = tuple(dict.fromkeys(structured + complex_ + moderate)) or ("default",)
        return ClassificationResult(
            classification=classification,
            matched_rules=matched,
            estimated_input_tokens=tokens,
        )
