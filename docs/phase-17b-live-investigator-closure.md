# Phase 17B — Live Investigator Closure

## Reason

The core investigator is real and merged, but scripted providers proved orchestration rather than
live Gemini quality. This corrective closure prevents that distinction from being hidden.

## Mandatory closure items

- [x] Policy summary derives limits and capability state from the deterministic policy and case.
- [x] Similar outcomes use account, currency and payment-method scope, exclude the current case,
  expose aggregates only and require a privacy cohort of at least three.
- [x] The scripted-sequence test is labelled scripted rather than live.
- [x] Ten frozen scenarios cover failure, timeout/capture, missing webhook, source conflict,
  provider outage, active recovery, late authorization, prompt injection, confirmed recovery and
  route incident.
- [x] The runner records terminal compatibility, tool correctness and efficiency, citation validity,
  abstention, malformed output, provider failures, fail-safe frequency, p50/p95 latency and token
  usage. Monetary cost is explicitly unavailable until model pricing is pinned.
- [x] Provider failures retain only the adapter's sanitized error class/status taxonomy, never raw
  provider payloads, credentials or request contents.
- [x] Transient `429/500/502/503/504` failures use bounded exponential backoff with jitter; a missing
  model may move to the next configured route, while invalid requests and permission failures do
  not create retry storms.
- [x] Runtime model routing is explicit and ordered. Each attempt records model, attempt number,
  safe outcome, latency, code and status in benchmark evidence.
- [x] Exhausting the provider route returns one labelled deterministic fallback instead of causing
  the orchestration layer to repeat the complete cascade.
- [x] Model selection requires zero citation, malformed-output and provider-failure violations plus
  minimum 80% truth-compatibility, tool-selection and abstention scores.
- [x] Unsupported semantic-claim measurement is labelled unavailable until the Phase 18 validator.
- [ ] Run the corpus using the real configured Gemini adapter.
- [ ] Review the report without weakening failed safety expectations.
- [ ] Record final gates, PR and merge evidence.

## Live finding and corrective decision

The first real call to `gemini-3.5-flash` failed as `503 UNAVAILABLE`. This is provider capacity,
not a prompt, schema, credential or payment-domain failure. The result is retained as failed-safe
evidence; it is not presented as model-quality evidence. The correction follows the provider's
documented guidance: bounded exponential backoff with jitter plus an explicit model route. The
route defaults to current stable Flash families and remains configurable and benchmark-gated.

The retry layer never retries structured-output validation failures, citation violations, unsafe
tool requests or `400/403` provider responses. Availability fallback cannot authorize recovery.

## Non-claims

This closure does not claim that a model is production-calibrated. It does not allow Gemini to
authorize actions, resolve trusted coordinates or mutate Razorpay. It does not treat a scripted
provider test as live-model evidence.
