"""Required-capability resolution (spec FR-005.1, research R6)."""

from __future__ import annotations

from intelliroute.domain.models import RoutingRules
from intelliroute.domain.routing_types import RoutingRequest
from intelliroute.domain.types import Capability, Classification


def resolve_required_capabilities(
    classification: Classification,
    request: RoutingRequest,
    estimated_tokens: int,
    rules: RoutingRules,
) -> frozenset[Capability]:
    required = {Capability.CHAT}
    required |= rules.classification_capabilities.get(classification, frozenset())
    if request.has_tools:
        required.add(Capability.TOOL_CALLING)
    if request.image_count > 0:
        required.add(Capability.VISION)
    if estimated_tokens >= rules.long_context_min_tokens:
        required.add(Capability.LONG_CONTEXT)
    return frozenset(required)
