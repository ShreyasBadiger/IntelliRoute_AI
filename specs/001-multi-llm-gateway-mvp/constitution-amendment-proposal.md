# Constitution Amendment Proposal: Phased Observability (Principle V)

**Status**: APPROVED and RATIFIED 2026-12-31. Applied to `.specify/memory/constitution.md` as
v1.1.0. The project owner approved the proposal as written, keeping the long-term production
observability requirement.
**Proposed by**: Feature `001-multi-llm-gateway-mvp` planning (checklist item CHK026)
**Date**: 2026-12-31
**Current constitution version**: 1.0.0
**Proposed version**: 1.1.0 (MINOR)

## Problem

Constitution Principle V currently says:

> - Prometheus metrics MUST be exposed for request rate, latency, error rate, fallback rate,
>   per-model/provider usage, and estimated cost.
> - LLM interactions MUST be traceable via Langfuse, respecting the redaction rules in
>   Principle II.

The approved MVP scope (spec FR-007.5, NFR-013, Out of Scope) deliberately defers Prometheus and
Langfuse. The MVP must run as a single application with no external services, and the planning
input lists both as future infrastructure. As written, the MVP would violate a MUST. This
deviation must not be applied silently. Governance requires an explicit, reviewed amendment.

## Proposed change

Add a **phased-adoption clause** to Principle V. The production requirement is unchanged; only a
bounded, pre-production phase is permitted.

```markdown
### V. Observability & Cost Transparency

- Logging MUST be structured (machine-parseable, with request/correlation IDs and tenant ID).
- Prometheus metrics MUST be exposed for request rate, latency, error rate, fallback rate,
  per-model/provider usage, and estimated cost.
- LLM interactions MUST be traceable via Langfuse, respecting the redaction rules in
  Principle II.
- Each request MUST be attributable to a tenant, the selected model, the routing reason, and
  its token usage and estimated cost.
- **Phased adoption**: Pre-production releases (MVP / non-production environments) MAY defer
  Prometheus metrics and Langfuse tracing provided that ALL of the following hold:
  1. Structured logs carry a request ID on every request-scoped entry;
  2. Exactly one routing-decision record is emitted per authenticated request containing the
     selected model, provider, routing reason, latency (total and provider), provider execution
     status, token usage and estimated cost when available;
  3. The routing record is designed so metrics and tracing can be added without changing
     routing logic;
  4. A tracked feature specification for metrics and tracing exists, and is completed
     BEFORE any production deployment serving external traffic.
```

## Version bump rationale

**MINOR (1.0.0 → 1.1.0)**: the change adds materially expanded guidance (a conditional,
time-boxed exception). No principle is removed, and the production MUST requirements are not
redefined. A reviewer who sees any relaxation of a MUST as a redefinition may instead choose
**MAJOR (2.0.0)**. That decision belongs to the reviewer.

## Impact

| Artifact | Impact if approved | Impact if rejected |
|----------|--------------------|--------------------|
| `.specify/memory/constitution.md` | Principle V gains the phased-adoption clause; Sync Impact Report added | No change |
| `specs/001-multi-llm-gateway-mvp/spec.md` | FR-007.5 deferral becomes compliant | FR-007.5 and Out of Scope must be changed to add a Prometheus `/metrics` endpoint and a Langfuse callback to the MVP |
| `specs/001-multi-llm-gateway-mvp/plan.md` | The Complexity Tracking entry for Principle V closes | Plan adds `prometheus-client` and the Langfuse SDK as dependencies; NFR-013 must allow an optional Langfuse endpoint |
| Follow-up feature | Gateway Metrics and Distributed Tracing ([specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md)) required before production | Not needed (in MVP) |

## Approval procedure (per constitution Governance) — completed

1. ✅ The project owner approved the proposal on 2026-12-31.
2. ✅ `constitution.md` was updated to 1.1.0, with a Sync Impact Report. Commit it in its own
   pull request (or its own commit), separate from feature work.
3. ✅ Checklist item CHK026 is resolved. Feature 001 complies with Principle V under the
   phased-adoption clause, once the follow-up spec below is committed (tasks.md Gate G1).
4. ⏳ Open follow-up, required by the clause: the Gateway Metrics and Distributed Tracing feature
   spec was created as a stub on 2026-12-31 at
   [specs/002-gateway-observability/spec.md](../002-gateway-observability/spec.md).
   - It must be **committed** so that it is tracked (Gate G1 in tasks.md), which is still
     pending.
   - It must be **completed** before any production deployment that serves external traffic.
