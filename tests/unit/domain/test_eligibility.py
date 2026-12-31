"""Eligibility steps 0–5 (T037; spec FR-005.2, research R6–R8)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from intelliroute.domain.eligibility import Eligibility, evaluate_candidates
from intelliroute.domain.errors import (
    ModelNotFoundError,
    NoAuthorizedModelsError,
    NoAvailableModelsError,
    NoEligibleModelError,
    UnsupportedCapabilityError,
)
from intelliroute.domain.models import ClientContext, ModelDefinition
from intelliroute.domain.registry import ModelRegistry
from intelliroute.domain.types import Capability, Classification, ExclusionReason
from tests.support.routing import client, make_model

CHAT = frozenset({Capability.CHAT})
SIMPLE = Classification.SIMPLE
POLICIES = {"general", "secret"}


def evaluate(
    models: list[ModelDefinition],
    *,
    caller: ClientContext | None = None,
    model: str = "auto",
    classification: Classification = SIMPLE,
    required: frozenset[Capability] = CHAT,
    tokens: int = 100,
    reserve: int = 1024,
) -> Eligibility:
    return evaluate_candidates(
        ModelRegistry(models, POLICIES),
        caller if caller is not None else client("general"),
        model,
        classification,
        required,
        tokens,
        reserve,
    )


# --- step 0 --------------------------------------------------------------------------------------


@pytest.mark.parametrize("model", ["auto", "anything"])
def test_step0_empty_registry(model: str) -> None:
    with pytest.raises(NoAvailableModelsError):
        evaluate([], model=model, required=frozenset({Capability.CHAT, Capability.LONG_CONTEXT}))


@pytest.mark.parametrize("model", ["auto", "a"])
def test_step0_all_unavailable_even_with_unsupported_capability(model: str) -> None:
    models = [make_model("a", available=False), make_model("b", available=False)]
    with pytest.raises(NoAvailableModelsError):
        evaluate(models, model=model, required=frozenset({Capability.CHAT, Capability.VISION}))


# --- step 1 --------------------------------------------------------------------------------------


def test_step1_auto_with_no_authorized_models() -> None:
    with pytest.raises(NoAuthorizedModelsError):
        evaluate([make_model("a", policies=["secret"])])


def test_step1_explicit_unknown_and_unauthorized_are_indistinguishable() -> None:
    models = [make_model("visible"), make_model("hidden-model", policies=["secret"])]
    with pytest.raises(ModelNotFoundError) as unknown:
        evaluate(models, model="no-such-model")
    with pytest.raises(ModelNotFoundError) as unauthorized:
        evaluate(models, model="hidden-model")

    unknown_text = str(unknown.value).replace("no-such-model", "<id>")
    unauthorized_text = str(unauthorized.value).replace("hidden-model", "<id>")
    assert unknown_text == unauthorized_text
    # Only the caller's own input is echoed; nothing reveals that the model exists.
    assert "visible" not in str(unauthorized.value)
    assert "secret" not in str(unauthorized.value)


# --- step 2 --------------------------------------------------------------------------------------


def test_step2_capability_only_on_a_restricted_model() -> None:
    models = [
        make_model("plain"),
        make_model("restricted-vision", capabilities=[Capability.VISION], policies=["secret"]),
    ]
    required = frozenset({Capability.CHAT, Capability.VISION})
    with pytest.raises(UnsupportedCapabilityError) as error:
        evaluate(models, required=required)
    assert error.value.unsatisfied == {Capability.VISION}
    assert "restricted-vision" not in str(error.value)


def test_step2_capabilities_spread_across_models_lists_the_whole_combination() -> None:
    models = [
        make_model("tools", capabilities=[Capability.TOOL_CALLING]),
        make_model("vision", capabilities=[Capability.VISION]),
    ]
    required = frozenset({Capability.CHAT, Capability.TOOL_CALLING, Capability.VISION})
    with pytest.raises(UnsupportedCapabilityError) as error:
        evaluate(models, required=required)
    assert error.value.unsatisfied == required


def test_step2_ignores_availability() -> None:
    models = [
        make_model("off-vision", capabilities=[Capability.VISION], available=False),
        make_model("on"),
    ]
    required = frozenset({Capability.CHAT, Capability.VISION})
    with pytest.raises(NoEligibleModelError) as error:
        evaluate(models, required=required)
    assert error.value.excluded_counts == {
        ExclusionReason.MISSING_CAPABILITY: 1,
        ExclusionReason.UNAVAILABLE: 1,
    }


# --- steps 3–5 -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "reason"),
    [
        (make_model("m", available=False), ExclusionReason.UNAVAILABLE),
        (
            make_model("m", priorities={Classification.MODERATE: 1}),
            ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION,
        ),
        (make_model("m", context_window=1000), ExclusionReason.CONTEXT_WINDOW_EXCEEDED),
    ],
)
def test_steps_3_to_5_raise_no_eligible_model(
    model: ModelDefinition, reason: ExclusionReason
) -> None:
    # A second, available model keeps step 0 from firing; it is restricted, so it never counts.
    others = [make_model("z-restricted", policies=["secret"])]
    with pytest.raises(NoEligibleModelError) as error:
        evaluate([model, *others])
    assert error.value.excluded_counts == {reason: 1}


def test_context_window_boundary() -> None:
    fits = evaluate([make_model("m", context_window=1124)], tokens=100, reserve=1024)
    assert [c.model_id for c in fits.eligible] == ["m"]
    with pytest.raises(NoEligibleModelError):
        evaluate([make_model("m", context_window=1123)], tokens=100, reserve=1024)


def test_each_model_records_the_first_rejecting_step() -> None:
    models = [
        make_model("a-restricted", policies=["secret"], available=False),
        make_model("b-no-vision", available=False),
        make_model(
            "c-off",
            capabilities=[Capability.VISION],
            available=False,
            priorities={Classification.MODERATE: 1},
        ),
        make_model(
            "d-unconfigured",
            capabilities=[Capability.VISION],
            context_window=10,
            priorities={Classification.MODERATE: 1},
        ),
        make_model("e-small", capabilities=[Capability.VISION], context_window=10),
        make_model("f-ok", capabilities=[Capability.VISION]),
    ]
    result = evaluate(models, required=frozenset({Capability.CHAT, Capability.VISION}))

    assert [(c.model_id, c.exclusion) for c in result.candidates] == [
        ("a-restricted", ExclusionReason.POLICY_RESTRICTED),
        ("b-no-vision", ExclusionReason.MISSING_CAPABILITY),
        ("c-off", ExclusionReason.UNAVAILABLE),
        ("d-unconfigured", ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION),
        ("e-small", ExclusionReason.CONTEXT_WINDOW_EXCEEDED),
        ("f-ok", None),
    ]
    assert result.considered_count == 5
    assert result.policy_restricted_count == 1
    assert result.excluded_counts == {
        ExclusionReason.MISSING_CAPABILITY: 1,
        ExclusionReason.UNAVAILABLE: 1,
        ExclusionReason.NOT_CONFIGURED_FOR_CLASSIFICATION: 1,
        ExclusionReason.CONTEXT_WINDOW_EXCEEDED: 1,
    }
    assert ExclusionReason.POLICY_RESTRICTED not in result.excluded_counts


def test_eligible_candidates_carry_priority_and_exact_cost() -> None:
    model = make_model("m", priorities={SIMPLE: 7}, input_price="3.00", output_price="15.00")
    (candidate,) = evaluate([model], tokens=1000, reserve=1024).eligible
    assert candidate.eligible
    assert candidate.priority == 7
    assert candidate.estimated_cost_usd == Decimal("0.01836")


def test_auto_mode_candidates_cover_the_whole_registry_in_id_order() -> None:
    models = [make_model("z"), make_model("a", policies=["secret"]), make_model("m")]
    result = evaluate(models)
    assert result.mode == "auto"
    assert [c.model_id for c in result.candidates] == ["a", "m", "z"]


# --- explicit requests (research R8) -------------------------------------------------------------


def test_step4_is_skipped_for_explicit_requests() -> None:
    model = make_model("named", priorities={Classification.MODERATE: 1})
    result = evaluate([model], model="named", classification=SIMPLE)
    assert [c.model_id for c in result.eligible] == ["named"]


def test_explicit_evaluates_only_the_named_model() -> None:
    models = [
        make_model("named", priorities={SIMPLE: 1}),
        make_model("better", priorities={SIMPLE: 999}),
        make_model("restricted", policies=["secret"]),
    ]
    result = evaluate(models, model="named")
    assert result.mode == "explicit"
    assert [c.model_id for c in result.candidates] == ["named"]
    assert result.considered_count == 1
    assert result.excluded_counts == {}
    assert result.policy_restricted_count == 0


def test_explicit_missing_capability_lists_only_what_the_named_model_lacks() -> None:
    models = [
        make_model("named", capabilities=[Capability.TOOL_CALLING]),
        make_model(
            "capable",
            capabilities=[Capability.TOOL_CALLING, Capability.VISION, Capability.LONG_CONTEXT],
        ),
    ]
    required = frozenset(
        {Capability.CHAT, Capability.TOOL_CALLING, Capability.VISION, Capability.LONG_CONTEXT}
    )
    with pytest.raises(UnsupportedCapabilityError) as error:
        evaluate(models, model="named", required=required)
    assert error.value.unsatisfied == {Capability.VISION, Capability.LONG_CONTEXT}
    assert "capable" not in str(error.value)


def test_explicit_unavailable_model_is_not_replaced() -> None:
    models = [make_model("named", available=False), make_model("fallback")]
    with pytest.raises(NoEligibleModelError) as error:
        evaluate(models, model="named")
    assert error.value.excluded_counts == {ExclusionReason.UNAVAILABLE: 1}


def test_explicit_context_window_too_small_is_not_replaced() -> None:
    models = [make_model("named", context_window=500), make_model("big", context_window=100000)]
    with pytest.raises(NoEligibleModelError) as error:
        evaluate(models, model="named")
    assert error.value.excluded_counts == {ExclusionReason.CONTEXT_WINDOW_EXCEEDED: 1}


def test_explicit_authorization_runs_before_capability_checks() -> None:
    models = [make_model("hidden", policies=["secret"]), make_model("visible")]
    required = frozenset({Capability.CHAT, Capability.VISION})
    with pytest.raises(ModelNotFoundError):
        evaluate(models, model="hidden", required=required)
