"""SC-005: no request is ever routed to an ineligible model (T045; analysis findings L1, L2).

Routes all 80 evaluation-dataset requests for three caller policy profiles against the reference
test registry. Only the request entries are used, never the labels (T036 part (b) is not needed).
"""

from __future__ import annotations

from collections import Counter

import pytest

from intelliroute.domain.errors import NoEligibleModelError, UnsupportedCapabilityError
from intelliroute.domain.models import RoutingRules
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.router import RoutingEngine
from intelliroute.domain.tokens import reserved_output_tokens
from tests.support.eval_dataset import load_dataset, routing_request
from tests.support.routing import client, load_test_config

PROFILES = ("general", "internal-only", "text-only")
# Documented step 2–5 outcomes that mean "no selection" rather than a defect.
NO_SELECTION_ERRORS = (UnsupportedCapabilityError, NoEligibleModelError)


@pytest.fixture(scope="module")
def config() -> tuple[ModelRegistry, RoutingRules]:
    return load_test_config()


@pytest.mark.parametrize("profile", PROFILES)
def test_sc005_no_ineligible_selection(
    config: tuple[ModelRegistry, RoutingRules], profile: str
) -> None:
    registry, rules = config
    engine = RoutingEngine(registry)
    caller = client(profile)
    _, entries = load_dataset()
    outcomes: Counter[str] = Counter()

    for entry in entries:
        request = routing_request(entry)
        try:
            decision = engine.route(request, caller, rules)
        except NO_SELECTION_ERRORS as error:
            outcomes[f"no selection ({type(error).__name__})"] += 1
            continue

        model = decision.selected
        needed_window = decision.classification.estimated_input_tokens + reserved_output_tokens(
            request, rules
        )
        assert model.available, f"{entry.id}: unavailable model {model.model_id}"
        assert decision.required_capabilities <= model.capabilities, entry.id
        assert model.context_window >= needed_window, entry.id
        assert model.allowed_policies & caller.policies, f"{entry.id}: unauthorized selection"
        outcomes[model.model_id] += 1

    print(f"\n{profile}: {dict(sorted(outcomes.items()))}")
    assert sum(outcomes.values()) == len(entries)
    assert any(not key.startswith("no selection") for key in outcomes), "nothing was routed"
