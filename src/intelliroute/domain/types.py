"""Domain enumerations (data-model.md §1)."""

from __future__ import annotations

from enum import StrEnum


class Classification(StrEnum):
    SIMPLE = "simple"
    MODERATE = "moderate"
    COMPLEX_REASONING = "complex_reasoning"
    STRUCTURED_EXTRACTION = "structured_extraction"


class Capability(StrEnum):
    CHAT = "chat"
    STRUCTURED_OUTPUT = "structured_output"
    TOOL_CALLING = "tool_calling"
    VISION = "vision"
    ADVANCED_REASONING = "advanced_reasoning"
    LONG_CONTEXT = "long_context"


class Provider(StrEnum):
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    VLLM = "vllm"
    MOCK = "mock"


class BillingTier(StrEnum):
    """Configured billing label; never a routing input (spec FR-010.5)."""

    FREE = "free"
    PAID = "paid"


class AvailabilityReason(StrEnum):
    ENABLED = "enabled"
    DISABLED_IN_CONFIG = "disabled_in_config"
    CREDENTIALS_MISSING = "credentials_missing"


class ExclusionReason(StrEnum):
    """Why a candidate was excluded; members are listed in evaluation order (spec FR-005.2)."""

    POLICY_RESTRICTED = "policy_restricted"
    MISSING_CAPABILITY = "missing_capability"
    UNAVAILABLE = "unavailable"
    NOT_CONFIGURED_FOR_CLASSIFICATION = "not_configured_for_classification"
    CONTEXT_WINDOW_EXCEEDED = "context_window_exceeded"


class DecidingFactor(StrEnum):
    EXPLICIT_REQUEST = "explicit_request"
    SINGLE_CANDIDATE = "single_candidate"
    PRIORITY = "priority"
    COST_TIEBREAK = "cost_tiebreak"
    IDENTIFIER_TIEBREAK = "identifier_tiebreak"


class ExecutionStatus(StrEnum):
    SUCCESS = "success"
    INVALID_REQUEST = "invalid_request"
    MODEL_NOT_FOUND = "model_not_found"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    NO_ELIGIBLE_MODEL = "no_eligible_model"
    NO_AVAILABLE_MODELS = "no_available_models"
    PROVIDER_TIMEOUT = "provider_timeout"
    PROVIDER_ERROR = "provider_error"
    INTERNAL_ERROR = "internal_error"


class ProviderErrorCategory(StrEnum):
    """`transient_timeout` and `transient` together are the retryable errors (research R12)."""

    TRANSIENT_TIMEOUT = "transient_timeout"
    TRANSIENT = "transient"
    PERMANENT = "permanent"


class ProviderExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    TIMEOUT = "timeout"
    TRANSIENT_ERROR = "transient_error"
    PERMANENT_ERROR = "permanent_error"
    MALFORMED_RESPONSE = "malformed_response"
    NOT_EXECUTED = "not_executed"


class CredentialPolicy(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"


class MockBehaviorKind(StrEnum):
    ECHO = "echo"
    FIXED = "fixed"
    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"
    TRANSIENT = "transient"
    RATE_LIMITED = "rate_limited"
    ERROR = "error"
    TRANSIENT_THEN_SUCCESS = "transient_then_success"
    NO_USAGE = "no_usage"
    MALFORMED = "malformed"
