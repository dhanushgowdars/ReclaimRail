export type RecoveryDashboardSummary = {
  currency: string;
  revenue_at_risk_minor: number;
  verified_recovered_minor: number;
  /** Amount of recovery links withdrawn after the customer had already paid. */
  duplicate_collection_prevented_minor: number;
  link_withdrawn_count: number;
  possible_double_payment_minor: number;
  possible_double_payment_count: number;
  active_incident_revenue_at_risk_minor: number;
  active_case_count: number;
  recovered_case_count: number;
  pending_outcome_count: number;
  paid_while_address_open_minor: number;
  paid_while_address_open_count: number;
  open_incident_count: number;
  generated_at: string;
};

export type WorkerHealth = {
  name: string;
  status: string;
  instance_id: string | null;
  heartbeat_age_seconds: number | null;
  consecutive_failures: number;
  last_error_type: string | null;
  metrics: Record<string, number | string | boolean | null>;
};

export type WorkerFleetHealth = {
  status: "healthy" | "degraded" | "unavailable";
  healthy_count: number;
  expected_count: number;
  generated_at: string;
  workers: WorkerHealth[];
};

export type RecoveryIncident = {
  incident_id: string;
  status: string;
  severity: string;
  scope: string;
  dimension_value: string;
  currency: string;
  revenue_at_risk_minor: number;
  failure_rate: number;
  baseline_failure_rate: number;
  absolute_uplift: number;
  rate_multiplier: number | null;
  confidence: number;
  occurrence_count: number;
  reason_codes: string[];
  first_detected_at: string;
  last_detected_at: string;
};

export type RecoveryCaseQueueItem = {
  recovery_case_id: string;
  status: string;
  amount_minor: number;
  currency: string;
  payment_method: string | null;
  source_incident_id: string | null;
  recovery_attempt_count: number;
  next_action_at: string | null;
  late_authorization_detected_at: string | null;
  opened_at: string;
  closed_at: string | null;
  updated_at: string;
  latest_action_type: string | null;
  latest_action_status: string | null;
  latest_action_policy_outcome: string | null;
  latest_approval_status: string | null;
  latest_approval_reason: string | null;
  latest_approval_decision_reason: string | null;
  latest_approval_decided_at: string | null;
  latest_approval_decided_by: string | null;
  outcome_status: string | null;
};

export type RecoveryCaseQueuePage = {
  items: RecoveryCaseQueueItem[];
  total_count: number;
  limit: number;
  offset: number;
};

export type RecoveryOutcome = {
  recovery_outcome_id: string;
  recovery_case_id: string;
  recovery_action_id: string | null;
  status: string;
  attribution: string;
  original_amount_minor: number;
  gross_recovered_minor: number;
  reversed_minor: number;
  duplicate_collection_prevented_minor: number;
  currency: string;
  payment_link_id: string | null;
  evidence_event_count: number;
  occurred_at: string;
  updated_at: string;
};

export type RecoveryOutcomePage = {
  items: RecoveryOutcome[];
  total_count: number;
  limit: number;
  offset: number;
};

export type RecoveryApproval = {
  approval_id: string;
  recovery_case_id: string;
  recovery_action_id: string;
  status: string;
  request_reason: string;
  amount_minor: number;
  currency: string;
  threshold_minor: number | null;
  request_context: Record<string, unknown>;
  requested_at: string;
  expires_at: string;
  decided_at: string | null;
  decided_by: string | null;
  decision_reason: string | null;
  invalidated_at: string | null;
  invalidation_reason: string | null;
  invalidation_changes: FactChange[];
  version: number;
  /** create_payment_link, resume_original_order or send_recovery_message. Null for an old approval. */
  action_type: string | null;
  /** What a no does, and also no answer in time. */
  without_a_yes: "open_link_is_withdrawn" | "nothing_is_asked" | null;
};

export type FactChange = { fact: string; before: unknown; after: unknown };

export type RecoveryPurchase = {
  purchase_id: string;
  purchase_reference: string;
  reference_type: string;
  status: string;
  amount_minor: number;
  currency: string;
  order_count: number;
  /** Orders with a payment try that the shop did not register. */
  unregistered_order_count: number;
  /** Always "known_orders_only". Nobody can prove that every order was reported. */
  order_visibility: string;
  registered_orders: Array<{
    registration_id: string;
    provider_order_id: string;
    status: "pending" | "verified" | "refused";
    open: boolean;
    needs_person: boolean;
    review_reason: string | null;
    check_problem: string | null;
    registered_at: string;
    verified_at: string | null;
    payments_checked_at: string | null;
    next_check_at: string | null;
    payment_known: boolean;
  }>;
  new_order_until: string | null;
  join_pending: boolean;
  paid_payment_id: string | null;
  paid_source: string | null;
  extra_payment_id: string | null;
  possible_double_payment: boolean;
  recovery_attempts_used: number;
  recovery_attempts_allowed: number;
  stop_reasons: string[];
  uncertain_failure_until: string | null;
  link_withdrawal_reason: string | null;
  attempts: Array<{
    provider_payment_id: string;
    provider_order_id: string | null;
    state: string;
    amount_minor: number;
    refunded_minor: number;
    refund_started_minor: number;
    refund_unclear_minor: number;
    payment_method: string | null;
    created_at: string;
    failure_reason: string | null;
    failure_kind: "definite" | "uncertain" | "unknown" | null;
    started_recovery: boolean;
    made_on_recovery_link: boolean;
    /** active, retrying, finished, undecided, not_stored, controlled_synthetic, or null before the first check. */
    checks: string | null;
    last_checked_at: string | null;
    next_check_at: string | null;
  }>;
  approvals: Array<{
    approval_id: string;
    recovery_action_id: string;
    status: string;
    usable: boolean;
    not_usable_reason: string | null;
    changes: FactChange[];
    valid_until: string;
    decided_by: string | null;
    decided_at: string | null;
    decision_reason: string | null;
  }>;
  unconfirmed_link: {
    recovery_action_id: string;
    unconfirmed_since: string | null;
    empty_searches: number;
    next_search_at: string | null;
    needs_person: boolean;
  } | null;
  /** Razorpay answered "too many requests" when we last asked for a link. */
  link_retry: {
    recovery_action_id: string;
    refusals: number;
    since: string;
    next_try_at: string | null;
    needs_person: boolean;
  } | null;
  contact: {
    allowed: boolean;
    payment_lab: boolean;
    waiting_for_permission_until: string | null;
    messages_sent: number;
    messages_allowed: number;
    answers: Array<{
      decision: string;
      channel: string | null;
      source: string;
      evidence: string;
      recorded_by: string;
      recorded_at: string;
    }>;
    reminder: {
      status: string;
      due_at: string | null;
      reason: string | null;
      sent_at: string | null;
    } | null;
  };
};

export type RecoveryStop = {
  stop_id: string;
  scope: string;
  account_id: string | null;
  reason: string;
  activated_by: string;
  activated_at: string;
  release_reason: string | null;
  released_by: string | null;
  released_at: string | null;
};

export const LEDGER_ENTRIES = [
  "at_risk",
  "recovered",
  "paid_while_address_open",
  "link_withdrawn",
  "possible_double_payment",
] as const;

export type LedgerEntry = (typeof LEDGER_ENTRIES)[number];

export type LedgerPurchase = {
  purchase_id: string;
  purchase_reference: string | null;
  recovery_case_id: string | null;
  amount_minor: number;
  occurred_at: string;
  paid_payment_id: string | null;
  extra_payment_id: string | null;
};

/** Who made a proposal. The server works it out from the stored record; pages only show it. */
export type DecisionSource = {
  kind: "rules" | "fallback_rules" | "ai_proposal" | "ai_investigation" | "no_ai_investigation" | "test_mode";
  label: string;
  detail: string;
  provider: string | null;
  model: string | null;
};

export type RecoveryCaseDetail = {
  recovery_case: {
    recovery_case_id: string;
    status: string;
    amount_minor: number;
    currency: string;
    payment_method: string | null;
    source_incident_id: string | null;
    recovery_attempt_count: number;
    active_payment_link_id: string | null;
    next_action_at: string | null;
    late_authorization_detected_at: string | null;
    opened_at: string;
    recovered_at: string | null;
    closed_at: string | null;
    close_reason: string | null;
  };
  payment_lifecycle: {
    payment_attempt_id: string;
    current_state: string;
    state_version: number;
    amount_minor: number;
    currency: string;
    payment_method: string | null;
    error_code: string | null;
    error_source: string | null;
    error_step: string | null;
    error_reason: string | null;
    recovery_eligible: boolean;
    recovery_stopped_at: string | null;
    recovery_stop_reason: string | null;
    late_authorization_detected_at: string | null;
  };
  agent_runs: Array<{
    agent_run_id: string;
    run_number: number;
    status: string;
    planner_provider: string;
    model_name: string | null;
    prompt_version: string;
    reasoning_summary: string | null;
    proposed_action_count: number;
    failure_code: string | null;
    started_at: string;
    completed_at: string | null;
    ai_trace: {
      root_cause_category: string | null;
      recoverability_assessment: string | null;
      recommended_action: string | null;
      operator_explanation: string | null;
      evidence_references: string[];
      evidence_citations: Array<{
        reference: string;
        label: string;
        observations: string[];
      }>;
      reasoning_items: Array<{
        evidence_references: string[];
        interpretation: string;
        action_impact: string;
      }>;
      alternatives_considered: Array<{
        action_type: string;
        disposition: string;
        reason: string;
        evidence_references: string[];
      }>;
      known_uncertainties: string[];
      evidence_codes: string[];
      evidence_tool_names: string[];
      input_token_count: number | null;
      output_token_count: number | null;
      fallback_used: boolean | null;
      fallback_reason: string | null;
    };
    decision_source: DecisionSource;
  }>;
  actions: Array<{
    recovery_action_id: string;
    agent_run_id: string;
    sequence_number: number;
    action_type: string;
    status: string;
    proposal_reason: string;
    amount_minor: number | null;
    currency: string | null;
    channel: string | null;
    target_payment_method: string | null;
    execute_after: string | null;
    policy_outcome: string;
    policy_guardrails: string[];
    policy_check_results: Array<{
      code: string;
      label: string;
      actual_value: string;
      rule: string;
      result: "passed" | "failed" | "not_applicable" | "requires_review";
    }>;
    policy_explanation: string;
    policy_version: string;
    policy_evaluated_at: string;
    execution_attempt_count: number;
    provider_action_id: string | null;
    provider_action_status: string | null;
    provider_action_url: string | null;
    provider_action_expires_at: string | null;
    last_error: string | null;
    started_at: string | null;
    completed_at: string | null;
  }>;
  approvals: Array<{
    approval_id: string;
    recovery_action_id: string;
    status: string;
    request_reason: string;
    amount_minor: number;
    currency: string;
    threshold_minor: number | null;
    requested_at: string;
    expires_at: string;
    decided_at: string | null;
    decided_by: string | null;
    decision_reason: string | null;
    version: number;
  }>;
  outcome: {
    recovery_outcome_id: string;
    status: string;
    attribution: string;
    recovery_action_id: string | null;
    payment_link_id: string | null;
    gross_recovered_minor: number;
    reversed_minor: number;
    duplicate_collection_prevented_minor: number;
    evidence_event_count: number;
    occurred_at: string;
    updated_at: string;
  } | null;
  payment_transitions: Array<{
    event_type: string;
    previous_state: string;
    incoming_state: string;
    resulting_state: string;
    resulting_version: number;
    outcome: string;
    reason: string;
    evidence_source: string;
    delivery_classification: string;
    delivery_latency_ms: number;
    late_authorization: boolean;
    stop_recovery: boolean;
    event_created_at: string;
    processed_at: string;
  }>;
  payment_evidence: Array<{
    evidence_id: string;
    source: string;
    source_reference: string;
    fact_name: string;
    fact_value: string;
    content_sha256: string;
    observed_at: string;
    event_at: string | null;
    fresh_until: string | null;
    verified: boolean;
    signature_verified: boolean | null;
    normalized_fields: Record<string, unknown>;
    reliability: string;
    unavailable_reason: string | null;
  }>;
  payment_truth: Array<{
    truth_snapshot_id: string;
    version: number;
    state: string;
    evidence_refs: string[];
    conflict_codes: string[];
    evidence_digest: string;
    resolver_version: string;
    resolved_at: string;
  }>;
  investigations: Array<{
    session_id: string;
    case_version: number;
    truth_version: number;
    evidence_cutoff_at: string;
    status: string;
    provider: string;
    model_name: string | null;
    model_version: string | null;
    prompt_version: string;
    tool_registry_version: string;
    shadow_mode: boolean;
    tool_call_count: number;
    input_token_count: number;
    output_token_count: number;
    terminal_reason: string | null;
    decision_source: DecisionSource;
    result_summary: string | null;
    result_evidence_ids: string[];
    result_digest: string | null;
    started_at: string;
    completed_at: string | null;
    steps: Array<{
      sequence_number: number;
      tool_name: string;
      outcome: string;
      evidence_ids: string[];
      error_code: string | null;
      started_at: string;
      completed_at: string;
      cumulative_tool_calls: number;
      cumulative_total_tokens: number;
      elapsed_ms: number;
    }>;
    hypotheses: Array<{
      hypothesis_key: string;
      claim: string;
      status: string;
      supporting_evidence_ids: string[];
      contradicting_evidence_ids: string[];
      missing_questions: string[];
      next_observation: string | null;
      first_step: number;
      last_step: number;
      version: number;
    }>;
    provider_attempts: Array<{
      sequence_number: number; provider: string; requested_model: string;
      returned_model: string | null; model_version: string | null;
      started_at: string; completed_at: string | null; latency_ms: number;
      status: string; failure_kind: string | null; http_status_code: number | null;
      input_token_count: number; output_token_count: number; selected_result: boolean;
    }>;
  }>;
  audit_chain: {
    valid: boolean;
    reason: string;
    checked_event_count: number;
    broken_sequence_number: number | null;
    total_event_count: number;
    timeline_truncated: boolean;
    events: Array<{
      sequence_number: number;
      event_type: string;
      actor_type: string;
      recovery_action_id: string | null;
      previous_event_hash: string | null;
      event_hash: string;
      hash_algorithm: string;
      occurred_at: string;
      provider_status: string | null;
      outcome_status: string | null;
    }>;
  };
};

function getApiBaseUrl(): string {
  return (
    process.env.RECLAIMRAIL_API_BASE_URL?.replace(/\/$/, "") ??
    "http://127.0.0.1:8000"
  );
}

async function getRecoveryApiJson<T>(path: string): Promise<T> {
  const reviewerAccessToken = process.env.RECLAIMRAIL_REVIEWER_ACCESS_TOKEN?.trim();
  if (!reviewerAccessToken) {
    throw new Error("Reviewer API access is not configured");
  }
  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    cache: "no-store",
    headers: {
      Accept: "application/json",
      "X-ReclaimRail-Reviewer-Token": reviewerAccessToken,
    },
  });

  if (!response.ok) {
    throw new Error(`Recovery API request failed (${response.status})`);
  }

  return (await response.json()) as T;
}

export async function loadRecoveryDashboard(caseLimit = 8, outcomeLimit = 6): Promise<{
  summary: RecoveryDashboardSummary;
  incidents: RecoveryIncident[];
  cases: RecoveryCaseQueuePage;
  outcomes: RecoveryOutcomePage;
}> {
  const [summary, incidents, cases, outcomes] = await Promise.all([
    getRecoveryApiJson<RecoveryDashboardSummary>("/recovery/dashboard/summary"),
    getRecoveryApiJson<RecoveryIncident[]>("/recovery/dashboard/incidents?limit=5"),
    getRecoveryApiJson<RecoveryCaseQueuePage>(`/recovery/dashboard/cases?limit=${caseLimit}`),
    getRecoveryApiJson<RecoveryOutcomePage>(`/recovery/dashboard/outcomes?limit=${outcomeLimit}`),
  ]);

  return { summary, incidents, cases, outcomes };
}

export async function loadWorkerFleetHealth(): Promise<WorkerFleetHealth> {
  return getRecoveryApiJson<WorkerFleetHealth>("/health/workers");
}

const OUTCOME_HISTORY_PAGE_SIZE = 100;
const OUTCOME_HISTORY_MAX_OFFSET = 10_000;

/** Load durable ledger history instead of silently displaying one small page. */
export async function loadRecoveryOutcomeHistory(): Promise<RecoveryOutcome[]> {
  const items: RecoveryOutcome[] = [];
  let offset = 0;
  let totalCount: number | null = null;

  while (offset <= OUTCOME_HISTORY_MAX_OFFSET && (totalCount === null || offset < totalCount)) {
    const page = await getRecoveryApiJson<RecoveryOutcomePage>(
      `/recovery/dashboard/outcomes?limit=${OUTCOME_HISTORY_PAGE_SIZE}&offset=${offset}`,
    );
    items.push(...page.items);
    totalCount = page.total_count;
    if (page.items.length === 0) break;
    offset += page.items.length;
  }

  return items;
}

export async function loadRecoveryApprovals(
  status: "pending" | "approved" | "rejected" | "expired" | "invalidated" = "pending",
): Promise<RecoveryApproval[]> {
  const operatorToken = process.env.RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN?.trim();
  if (!operatorToken) throw new Error("Protected-review access is not configured");
  const response = await fetch(`${getApiBaseUrl()}/recovery/approvals?status=${status}&limit=100`, {
    cache: "no-store",
    headers: { Accept: "application/json", "X-ReclaimRail-Operator-Token": operatorToken },
  });
  if (!response.ok) throw new Error(`Recovery approval request failed (${response.status})`);
  const payload = (await response.json()) as { approvals: RecoveryApproval[] };
  return payload.approvals;
}

export async function loadRecoveryCaseDetail(
  recoveryCaseId: string,
): Promise<RecoveryCaseDetail> {
  return getRecoveryApiJson<RecoveryCaseDetail>(
    `/recovery/dashboard/cases/${encodeURIComponent(recoveryCaseId)}`,
  );
}

export async function loadRecoveryPurchase(recoveryCaseId: string): Promise<RecoveryPurchase> {
  return getRecoveryApiJson<RecoveryPurchase>(
    `/recovery/dashboard/cases/${encodeURIComponent(recoveryCaseId)}/purchase`,
  );
}

export async function loadRecoveryStops(): Promise<RecoveryStop[]> {
  return (await getRecoveryApiJson<{ stops: RecoveryStop[] }>("/recovery/stops")).stops;
}

/** Every purchase behind one total, so the list always adds up to it. */
export async function loadLedgerPurchases(entry: LedgerEntry): Promise<LedgerPurchase[]> {
  const purchases: LedgerPurchase[] = [];
  for (let offset = 0; offset <= OUTCOME_HISTORY_MAX_OFFSET; offset += OUTCOME_HISTORY_PAGE_SIZE) {
    const page = await getRecoveryApiJson<{ items: LedgerPurchase[] }>(
      `/recovery/dashboard/ledger?entry=${entry}&limit=${OUTCOME_HISTORY_PAGE_SIZE}&offset=${offset}`,
    );
    purchases.push(...page.items);
    if (page.items.length < OUTCOME_HISTORY_PAGE_SIZE) break;
  }
  return purchases;
}
