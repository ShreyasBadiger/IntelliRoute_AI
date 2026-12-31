# Test Coverage Matrix: Intelligent Multi-LLM Gateway MVP

Generated for **T073** against [spec.md](./spec.md). Every automated criterion maps to the test
files and test names that verify it; manual-only criteria point to **T074** or **T082**.

## User Stories — Acceptance Scenarios

### US1 — Unified Gateway

| Criterion | Coverage |
|-----------|----------|
| US1.1 Auto-routing returns OpenAI-compatible response | `tests/integration/test_chat_completions.py::test_us1_auto_routing_returns_an_openai_compatible_completion` |
| US1.2 `intelliroute` body field & `X-IntelliRoute-*` headers | `tests/integration/test_chat_completions.py::test_us1_routing_metadata_in_body_and_headers`, `tests/contract/test_openapi_contract.py::test_non_standard_headers_use_the_reserved_prefix` |
| US1.3 Token usage included when reported | `tests/integration/test_chat_completions.py::test_us1_auto_routing_returns_an_openai_compatible_completion`, `tests/contract/test_openai_sdk_compat.py::test_chat_completion_and_model_list` |
| US1.4 Explicit model selection & routing reason | `tests/integration/test_chat_completions.py::test_us1_explicit_model`, `tests/unit/domain/test_router.py::test_explicit_request_matches_the_data_model_example` |
| US1.5 Unauthenticated `/health` with counts, no model IDs | `tests/integration/test_health.py::test_health_is_ok_with_available_models`, `test_health_is_degraded_with_an_empty_registry`, `test_health_body_contains_no_model_ids`, `test_health_needs_no_authentication_and_leaks_nothing` |
| US1.6 Authenticated `/v1/models` scoped to caller, no secrets | `tests/integration/test_models_endpoint.py::test_only_authorized_models_are_listed`, `test_restricted_models_are_neither_listed_nor_counted`, `test_no_credentials_or_provider_strings`, `test_entries_include_availability_priorities_and_billing` |

### US2 — API Key Authentication

| Criterion | Coverage |
|-----------|----------|
| US2.1 Missing key rejected, no provider call | `tests/integration/test_auth.py::test_rejected_keys_get_identical_401_bodies`, `test_endpoints_requiring_authentication` |
| US2.2 Unknown or disabled key rejected | `tests/integration/test_auth.py::test_rejected_keys_get_identical_401_bodies` |
| US2.3 Rejection log contains no key, hash, or prompt | `tests/integration/test_auth.py::test_rejections_log_auth_rejected_without_secrets_or_records` |
| US2.4 Matching plaintext key authenticates | `tests/integration/test_auth.py::test_valid_key_is_authenticated`, `test_bearer_scheme_is_case_insensitive`, `tests/unit/infrastructure/test_key_store.py` |
| US2.5 Key shorter than 22 chars rejected without hash lookup | `tests/integration/test_auth.py::test_rejected_keys_get_identical_401_bodies`, `tests/unit/infrastructure/test_key_store.py` |
| US2.6 Auth runs before JSON parsing (malformed JSON → 401) | `tests/integration/test_auth.py::test_bad_key_with_malformed_json_is_401_and_body_is_never_parsed`, manual (T074 S16b) |

### US3 — Deterministic Routing

| Criterion | Coverage |
|-----------|----------|
| US3.1 Simple classification | `tests/unit/domain/test_classification.py::test_no_signals_is_simple_with_only_the_default_rule` |
| US3.2 Structured extraction classification + capability | `tests/unit/domain/test_classification.py::test_each_rule_individually`, `tests/integration/test_chat_completions.py::test_s4_structured_extraction` |
| US3.3 Complex reasoning (keywords, tokens, turns) | `tests/unit/domain/test_classification.py::test_each_rule_individually`, `test_token_thresholds`, `test_turn_thresholds`, `tests/integration/test_chat_completions.py::test_s5_complex_reasoning` |
| US3.4 Moderate (tokens, turns, tools, images) | `tests/unit/domain/test_classification.py::test_tools_alone_and_images_alone_are_moderate`, `test_token_thresholds`, `test_turn_thresholds` |
| US3.5 System/developer keywords ignored | `tests/unit/domain/test_classification.py` (system/developer message tests) |
| US3.6 Priority ordering + cost + model ID tie-breaks | `tests/unit/domain/test_ranking.py::test_highest_priority_wins`, `test_equal_priority_lower_cost_wins`, `test_equal_cost_lowest_model_id_wins`, `tests/unit/domain/test_router.py::test_scenario6_*`, `tests/integration/test_chat_completions.py::test_us3_tie_breaks_are_visible_over_http` |
| US3.7 Determinism across repeats & config order | `tests/unit/domain/test_ranking.py::test_ranking_is_independent_of_input_order`, `tests/unit/domain/test_router.py::test_sc003_routing_is_deterministic_over_the_evaluation_dataset`, `tests/integration/test_chat_completions.py::test_s6_determinism_over_20_calls` |
| US3.8 Unavailable models never selected | `tests/unit/domain/test_router.py::test_scenario8_unavailable_models_are_never_selected` |
| US3.9 Unauthorized models never selected/named/counted | `tests/unit/domain/test_router.py::test_scenario9_restricted_models_are_never_selected_named_or_counted`, `tests/integration/test_models_endpoint.py::test_restricted_models_are_neither_listed_nor_counted` |
| US3.10 Context window exclusion | `tests/unit/domain/test_eligibility.py::test_context_window_boundary`, `tests/unit/domain/test_router.py::test_scenario10_context_window_exclusion` |
| US3.11 Human-readable routing reason | `tests/unit/domain/test_router.py::test_scenario11_reason_matches_the_data_model_example`, `tests/unit/domain/test_explanation.py`, manual (T082 SC-006) |
| US3.12 Missing classification priority exclusion | `tests/unit/domain/test_router.py::test_scenario12_models_without_a_priority_are_excluded` |

### US4 — Configuration Lifecycle

| Criterion | Coverage |
|-----------|----------|
| US4.1 Adding a model takes effect with no code change | `tests/integration/test_configuration_lifecycle.py::test_adding_a_model_changes_routing` |
| US4.2 Marking model unavailable removes it | `tests/integration/test_configuration_lifecycle.py::test_disabling_a_model_removes_it` |
| US4.3 Invalid config fails startup naming entry & field | `tests/integration/test_configuration_lifecycle.py::test_invalid_configuration_fails_startup_naming_the_entry_and_field`, `tests/unit/infrastructure/test_config_schemas.py` |
| US4.4 Credentials loaded from env, never literal | `tests/unit/infrastructure/test_config_loader.py`, `tests/unit/infrastructure/test_config_schemas.py` |
| US4.5 Missing required credential fails startup | `tests/integration/test_configuration_lifecycle.py::test_missing_required_credential_fails_startup`, `tests/unit/infrastructure/test_shipped_config.py::test_real_provider_configuration_requires_openai_credentials` |
| US4.6 Missing optional credential marks `credentials_missing` | `tests/integration/test_configuration_lifecycle.py::test_missing_optional_credential_leaves_the_model_unavailable` |
| US4.7 Mock-only config starts with no credentials | `tests/integration/test_configuration_lifecycle.py::test_mock_only_configuration_starts_without_credentials`, `tests/unit/infrastructure/test_shipped_config.py::test_mock_configuration_loads_without_credentials` |
| US4.8 Groq/OpenRouter optional credentials & availability | `tests/integration/test_free_tier_providers.py::test_explicit_free_tier_requests_reach_litellm`, `test_without_keys_free_tier_models_are_unavailable` |
| US4.9 Free-only client never falls back to paid models | `tests/integration/test_free_tier_providers.py::test_no_paid_fallback_when_free_models_are_unavailable`, `test_no_available_models_anywhere`, `tests/unit/domain/test_router.py::test_free_only_policy_never_falls_back_to_paid_models` |
| US4.10 Paid model on free-only policy / bad prefix fails startup | `tests/integration/test_free_tier_providers.py::test_invalid_free_tier_configuration_fails_startup`, `tests/unit/infrastructure/test_shipped_config.py::test_every_shipped_provider_model_has_its_provider_prefix` |

### US5 — Structured Errors & Retries

| Criterion | Coverage |
|-----------|----------|
| US5.1 Malformed request returns 400 with `param` | `tests/integration/test_errors.py::test_invalid_requests_are_400_with_param` |
| US5.2 Unsupported capability returns 422 without naming restricted models | `tests/integration/test_errors.py::test_capability_only_on_a_restricted_model_is_422_without_naming_it` |
| US5.3 Authorized but ineligible returns 503 `no_eligible_model` | `tests/integration/test_errors.py::test_authorized_capable_but_unavailable_is_503_no_eligible_model`, `test_context_window_exceeded_everywhere_is_503` |
| US5.4 Empty/unavailable registry returns 503 `no_available_models` | `tests/integration/test_errors.py::test_empty_registry_is_503_no_available_models`, `test_all_unavailable_registry_is_503_no_available_models` |
| US5.5 Unknown vs restricted model identical 404 | `tests/integration/test_errors.py::test_unknown_and_restricted_models_get_identical_404s` |
| US5.6 Timeout retries same model, returns 504 | `tests/integration/test_errors.py::test_timeout_is_504_after_all_attempts`, `test_slow_model_with_short_timeout_is_504` |
| US5.7 Non-retryable error returns 502 with 1 attempt | `tests/integration/test_errors.py::test_permanent_error_is_502_without_retry`, `tests/integration/test_free_tier_providers.py::test_auth_and_payment_errors_are_not_retried` |
| US5.8 Retryable error then success records 2 attempts | `tests/integration/test_errors.py::test_flaky_model_succeeds_on_the_second_attempt` |
| US5.9 OpenAI-compatible error envelope with `request_id` | `tests/contract/test_openapi_contract.py::test_error_responses_conform`, `tests/integration/test_errors.py` (`error()` helper) |
| US5.10 `Retry-After` beyond deadline stops immediately | `tests/integration/test_errors.py::test_retry_after_beyond_the_deadline_is_502_with_one_attempt`, `tests/unit/application/test_retry.py` |
| US5.11 Oversized body returns 413 `payload_too_large` | `tests/integration/test_errors.py::test_oversized_body_is_413_for_declared_and_streamed_bodies`, `tests/unit/api/test_middleware.py` |
| US5.12 Too many messages / images return 400 with `param` | `tests/integration/test_errors.py::test_too_many_messages_is_400`, `test_image_with_default_limit_is_400_pointing_at_the_part` |
| US5.13 Auth'd malformed JSON → 400 + `invalid_request` record | `tests/integration/test_auth.py::test_valid_key_with_malformed_json_is_400`, `tests/integration/test_routing_metadata.py::test_malformed_json_record` |

### US6 — Routing Metadata

| Criterion | Coverage |
|-----------|----------|
| US6.1 Exactly one routing record per authenticated request | `tests/integration/test_routing_metadata.py::test_exactly_one_record_per_authenticated_request`, `test_rejected_requests_produce_no_record` |
| US6.2 Failure before selection records empty model/provider | `tests/integration/test_routing_metadata.py::test_malformed_json_record`, `tests/unit/application/test_records.py::test_minimal_record_has_only_the_always_present_fields` |
| US6.3 No key, credential, prompt, or response in record | `tests/integration/test_routing_metadata.py::test_nothing_sensitive_in_records_headers_bodies_or_logs` |
| US6.4 `user` field forwarded only, never logged/echoed (FR-001.9) | `tests/integration/test_errors.py::test_no_body_ever_echoes_prompt_or_user_markers`, `tests/integration/test_routing_metadata.py::test_nothing_sensitive_in_records_headers_bodies_or_logs`, `tests/unit/application/test_records.py::test_record_never_holds_a_user_value` |
| US6.5 `client_id`, finalized `latency_ms`, `provider_latency_ms`, `overhead_ms` | `tests/integration/test_routing_metadata.py::test_success_record_has_every_field_and_body_latency_is_provisional`, `test_request_scoped_logs_carry_request_and_client_ids`, `tests/unit/application/test_records.py::test_finalize_sets_latency_and_overhead` |

## Edge Cases

| Edge Case | Coverage |
|-----------|----------|
| Empty/whitespace user content | `tests/integration/test_errors.py::test_invalid_requests_are_400_with_param` (`blank-user-text`) |
| Context window exceeded everywhere | `tests/integration/test_errors.py::test_context_window_exceeded_everywhere_is_503` |
| Explicit unknown/restricted/unavailable/too-small/incapable | `tests/integration/test_errors.py::test_unknown_and_restricted_models_get_identical_404s`, `test_authorized_capable_but_unavailable_is_503_no_eligible_model`, `tests/unit/domain/test_eligibility.py::test_explicit_*` |
| Mixed classification precedence | `tests/unit/domain/test_classification.py::test_mixed_signals_resolve_by_precedence_and_list_every_rule`, `test_all_signals_together_resolve_to_structured_extraction` |
| Empty / all-unavailable registry | `tests/integration/test_health.py::test_health_is_degraded_with_an_empty_registry`, `tests/integration/test_errors.py::test_empty_registry_is_503_no_available_models`, `test_all_unavailable_registry_is_503_no_available_models` |
| Caller authorized for no models | `tests/integration/test_errors.py::test_client_with_no_authorized_models`, `tests/integration/test_models_endpoint.py::test_client_with_no_authorized_models_gets_an_empty_list` |
| Optional credentials missing | `tests/integration/test_configuration_lifecycle.py::test_missing_optional_credential_leaves_the_model_unavailable` |
| Required credentials missing | `tests/integration/test_configuration_lifecycle.py::test_missing_required_credential_fails_startup` |
| Provider returns no token usage | `tests/integration/test_errors.py::test_malformed_and_no_usage`, `tests/unit/application/test_records.py::test_no_usage_means_no_cost` |
| Malformed provider response | `tests/integration/test_errors.py::test_malformed_and_no_usage` |
| Streaming / `n > 1` rejected | `tests/integration/test_errors.py::test_invalid_requests_are_400_with_param` (`stream`, `n`) |
| Tools & images routing / limits | `tests/integration/test_chat_completions.py::test_tool_definitions_route_to_tool_calling_models_and_tool_calls_pass_through`, `test_images_route_only_to_vision_models`, `tests/integration/test_errors.py::test_image_with_default_limit_is_400_pointing_at_the_part`, `test_image_with_raised_limit_routes_to_a_vision_model` |
| Oversized body (declared vs streamed) | `tests/integration/test_errors.py::test_oversized_body_is_413_for_declared_and_streamed_bodies`, `tests/unit/api/test_middleware.py` |
| Unknown path (404) / wrong method (405) | `tests/integration/test_errors.py::test_unknown_path_is_normalized_404_without_echoing_path`, `test_wrong_method_is_normalized_405_keeping_allow_header`, `test_docs_endpoints_enabled_by_default_and_disabled_by_setting` |
| Too many messages | `tests/integration/test_errors.py::test_too_many_messages_is_400` |
| `Retry-After` beyond deadline | `tests/integration/test_errors.py::test_retry_after_beyond_the_deadline_is_502_with_one_attempt` |
| Determinism across repeats | `tests/integration/test_chat_completions.py::test_s6_determinism_over_20_calls`, `tests/unit/domain/test_router.py::test_sc003_routing_is_deterministic_over_the_evaluation_dataset` |
| Unknown request fields ignored | `tests/integration/test_chat_completions.py::test_unknown_fields_are_ignored_and_not_forwarded`, `tests/contract/test_openapi_contract.py::test_request_intelliroute_field_is_ignored_and_never_echoed` |

## FR-009.2 Status & Code Matrix

| Status | `code` | Coverage |
|--------|--------|----------|
| 401 | `invalid_api_key` | `tests/integration/test_auth.py::test_rejected_keys_get_identical_401_bodies` |
| 413 | `payload_too_large` | `tests/integration/test_errors.py::test_oversized_body_is_413_for_declared_and_streamed_bodies` |
| 400 | `invalid_request` | `tests/integration/test_errors.py::test_invalid_requests_are_400_with_param`, `test_malformed_json_is_400_with_null_param`, `test_too_many_messages_is_400`, `test_image_with_default_limit_is_400_pointing_at_the_part` |
| 404 | `model_not_found` | `tests/integration/test_errors.py::test_unknown_and_restricted_models_get_identical_404s` |
| 422 | `unsupported_capability` | `tests/integration/test_errors.py::test_capability_only_on_a_restricted_model_is_422_without_naming_it` |
| 403 | `no_eligible_model` | `tests/integration/test_errors.py::test_client_with_no_authorized_models` |
| 503 | `no_eligible_model` | `tests/integration/test_errors.py::test_authorized_capable_but_unavailable_is_503_no_eligible_model`, `test_context_window_exceeded_everywhere_is_503` |
| 503 | `no_available_models` | `tests/integration/test_errors.py::test_empty_registry_is_503_no_available_models`, `test_all_unavailable_registry_is_503_no_available_models` |
| 504 | `provider_timeout` | `tests/integration/test_errors.py::test_timeout_is_504_after_all_attempts` |
| 502 | `provider_error` | `tests/integration/test_errors.py::test_retryable_failures_end_in_502_after_retries`, `test_permanent_error_is_502_without_retry` |
| 500 | `internal_error` | `tests/integration/test_errors.py::test_unexpected_exception_after_authentication_is_a_sanitized_500`, `test_unexpected_exception_before_authentication_has_no_record` |
| 404 | `invalid_request` (unknown path) | `tests/integration/test_errors.py::test_unknown_path_is_normalized_404_without_echoing_path` |
| 405 | `invalid_request` (wrong method) | `tests/integration/test_errors.py::test_wrong_method_is_normalized_405_keeping_allow_header` |

## Non-Functional & Success Criteria

| Criterion | Coverage |
|-----------|----------|
| NFR-011 Structured non-blocking logs with `request_id` & post-auth `client_id` | `tests/unit/infrastructure/test_logging.py`, `tests/integration/test_routing_metadata.py::test_request_scoped_logs_carry_request_and_client_ids`, `tests/integration/test_errors.py::test_unexpected_exception_after_authentication_is_a_sanitized_500` (`request_failed` carries `client_id`), `test_oversized_body_is_413_for_declared_and_streamed_bodies` (`request_rejected` carries `client_id` post-auth) |
| NFR-014 (1) Serializable routing records | `tests/unit/application/test_records.py::test_log_dict_round_trips_through_json` |
| NFR-014 (2) Provider-independent routing logic | `tests/unit/test_layering.py::test_project_respects_layering` |
| NFR-014 (3) Passing architecture dependency tests | `tests/unit/test_layering.py::test_project_respects_layering`, `test_forbidden_import_is_reported`, `test_allowed_import_is_not_reported` |
| NFR-014 (4) Config-driven provider integration | `tests/integration/test_configuration_lifecycle.py` (LiteLLM dispatch test) |
| FR-001.9 `user` field privacy | `tests/integration/test_errors.py::test_no_body_ever_echoes_prompt_or_user_markers`, `tests/integration/test_routing_metadata.py::test_nothing_sensitive_in_records_headers_bodies_or_logs` |
| SC-001a Unmodified OpenAI SDK compatibility | `tests/contract/test_openai_sdk_compat.py::test_chat_completion_and_model_list`, `test_status_codes_raise_the_standard_sdk_exceptions` |
| SC-002 100% invalid/missing key rejected | `tests/integration/test_auth.py::test_rejected_keys_get_identical_401_bodies`, `test_malformed_authorization_headers_get_401` |
| SC-003 Deterministic routing (eval dataset) | `tests/unit/domain/test_router.py::test_sc003_routing_is_deterministic_over_the_evaluation_dataset` |
| SC-005 No ineligible selection (eval dataset) | `tests/eval/test_routing_eligibility.py::test_sc005_no_ineligible_selection` |
| SC-007 FR-009.2 statuses, codes, no leaks | All rows in the FR-009.2 table above + `test_no_body_ever_echoes_prompt_or_user_markers` |
| SC-008 Config changes take effect without code change | `tests/integration/test_configuration_lifecycle.py::test_adding_a_model_changes_routing`, `test_swapping_priorities_changes_routing`, `test_reasoning_keyword_added_and_removed` |
| SC-010 Offline network guard & cleared credentials | `tests/unit/test_network_guard.py` (autouse fixture in `tests/conftest.py`) |
| SC-001b / SC-004 / SC-006 / SC-009 | manual (T074/T082) — SC-004 awaits T036 part (b) holdout labeling |
