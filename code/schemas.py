"""Typed Pydantic v2 contracts for dataset records, intermediate metrics, outputs, and telemetry."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class MarketingRequest(BaseModel):
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
    success_event: str
    outcome_value_usd: float | None = None
    incentive_cost_usd: float | None = None
    secondary_metric: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: float


class ScopeRecord(BaseModel):
    scope_id: str
    case_id: str | None = None
    country: str
    region: str | None = None
    audience: str
    platform: str
    channel: str
    device: str | None = None
    os: str | None = None
    language: str | None = None
    age_band: str | None = None
    eligible: int | None = None
    max_spend_usd: float | None = None


class AdRecord(BaseModel):
    ad_id: str
    campaign_id: str
    ad_copy: str | None = None
    cta: str | None = None
    media_path: str = ""
    ad_source: Literal["campaign", "peer"]
    brand: str


class AdLimitRecord(BaseModel):
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float | None = None
    remaining_capacity: int | None = None
    effective_on: str
    reported_on: str
    reason: str


class DeliveryRecord(BaseModel):
    delivery_id: str
    scope_id: str
    delivery_date: str
    impressions: int
    clicks: int
    interactions: int | None = None
    video_starts: int | None = None
    spend_usd: float
    ad_id: str


class OutcomeReportRecord(BaseModel):
    report_id: str
    delivery_id: str
    event: str
    stage: Literal["funnel", "outcome"]
    count: int | None = None
    reported_on: str
    settles_on: str | None = None
    measurement_definition: str | None = None


class SecondaryReportRecord(BaseModel):
    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None = None
    denominator: int | None = None
    window_days: int
    reported_on: str
    settles_on: str | None = None


class ABTestRow(BaseModel):
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: str


class VideoSegmentRecord(BaseModel):
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None = None
    reported_on: str


class SharedCapRule(BaseModel):
    ad_ids: list[str]
    cap_usd: float
    effective_on: str | None = None
    published_on: str | None = None


class QuestionSpec(BaseModel):
    min_confirmed_outcomes: int | None = None
    per_ad_unit_value_usd: dict[str, float] = Field(default_factory=dict)
    shared_caps: list[SharedCapRule] = Field(default_factory=list)
    mutually_exclusive_full_budget: bool = False
    projected_reservation_mode: bool = False
    per_arm_test_cost_usd: float | None = None
    one_time_test_fee_usd: float = 0.0
    test_deadline: str | None = None
    test_duration_days: int | None = None
    requires_creative_rec: bool = False
    requires_new_creative_brief: bool = False
    requires_proposed_test: bool = False
    requires_analyzed_test: bool = False
    requires_video_segment_analysis: bool = False
    requires_peer_analysis: bool = False
    image_crop_top_pct: float | None = None
    image_locked_full: bool = False
    required_location_check: str | None = None
    placement_approval_requirement: str | None = None
    fixed_bundle_mode: bool = False
    per_market_secondary_limit_pct: float | None = None
    excluded_ad_ids: list[str] = Field(default_factory=list)
    excluded_scope_ids: list[str] = Field(default_factory=list)
    sub_questions: list[str] = Field(default_factory=list)


MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]


class PrimaryMetric(BaseModel):
    name: str
    value: float | int | None
    unit: str
    status: MetricStatus


class SecondaryMetric(BaseModel):
    name: str
    value: float | None
    unit: str = "percent"
    status: MetricStatus
    operator: Literal["<=", ">="]
    limit: float
    meets_limit: bool | None
    numerator: int | None = None
    denominator: int | None = None


class CohortMetrics(BaseModel):
    ad_variant_id: str
    scope_id: str
    scope_eligible: bool
    scope_region: str | None = None
    scope_max_spend_usd: float | None = None
    effective_ad_cap_usd: float | None = None
    effective_cap_usd: float | None = None
    ad_limit_record: AdLimitRecord | None = None
    delivery_ids: list[str]
    spend_usd: float
    qualifying_outcomes: int | None
    primary: PrimaryMetric
    secondary: SecondaryMetric
    funnel_events: dict[str, int | None] = Field(default_factory=dict)
    outcome_report_ids: list[str] = Field(default_factory=list)
    secondary_report_ids: list[str] = Field(default_factory=list)
    partial_window_notes: list[str] = Field(default_factory=list)
    pending_settles_on: str | None = None
    unit_value_usd: float | None = None
    incentive_cost_usd: float = 0.0


class ABArmSummary(BaseModel):
    arm_id: str
    ad_id: str | None = None
    scope_id: str | None = None
    delivery_ids: list[str]
    pooling_valid: bool
    pooling_note: str
    spend_usd: float
    qualifying_outcomes: int | None
    cost_per_outcome: float | None
    secondary_numerator: int | None = None
    secondary_denominator: int | None = None
    secondary_rate_pct: float | None = None
    secondary_meets_limit: bool | None = None
    secondary_status: MetricStatus = "unavailable"
    changed_element: str
    held_fixed: str
    assignment_method: str


class ABComparisonSummary(BaseModel):
    comparison_id: str
    reported_on: str
    arms: list[ABArmSummary]
    all_arms_pooled_valid: bool


class VideoSegmentSummary(BaseModel):
    segment_report_id: str
    delivery_id: str
    ad_id: str
    scope_id: str
    segment_start_ms: int
    segment_end_ms: int
    timestamp_label: str
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None
    cta_per_100_playbacks: float | None
    retention_pct: float | None


class ScopeRef(BaseModel):
    scope_id: str


class AllocationItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    allocation_usd: int | float


class DecisionMetricItem(BaseModel):
    ad_variant_id: str
    scope: ScopeRef
    spend_usd: float | None = None
    qualifying_outcomes: int | None = None
    primary: PrimaryMetric
    secondary: SecondaryMetric


class CreativeRecommendationItem(BaseModel):
    ad_variant_id: str | None
    element: str
    reference: str | None = None
    proposed_change: str
    reason: str | None = None
    source_id: str | None = None


class AnalyzedComparisonItem(BaseModel):
    status: Literal["analyzed"] = "analyzed"
    comparison_id: str
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: str


class ProposedComparisonItem(BaseModel):
    status: Literal["proposed"] = "proposed"
    comparison_id: None = None
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    estimated_cost_usd: float | int | None = None
    available_for_test_usd: float | int | None = None
    fits_budget: bool | None = None
    fits_deadline: bool | None = None
    decision_rule: str


class EvidenceRefItem(BaseModel):
    source_id: str
    detail: str


class CaseOutputRecord(BaseModel):
    case_id: str
    allocations_json: list[AllocationItem]
    unallocated_budget_usd: float | int
    decision_metrics_json: list[DecisionMetricItem]
    creative_recommendations_json: list[CreativeRecommendationItem]
    comparisons_json: list[dict[str, Any]]
    evidence_refs_json: list[EvidenceRefItem]
    rationale: str


class CaseEvidenceBundle(BaseModel):
    request: MarketingRequest
    brief_text: str
    client_scopes: list[ScopeRecord]
    peer_scopes: list[ScopeRecord]
    ads_by_id: dict[str, AdRecord]
    deliveries: list[DeliveryRecord]
    peer_deliveries: list[DeliveryRecord]
    outcome_reports: dict[str, dict[str, OutcomeReportRecord]]
    secondary_reports: dict[str, dict[str, SecondaryReportRecord]]
    ad_limits: dict[tuple[str, str], AdLimitRecord]
    all_ad_limits_for_case: list[AdLimitRecord]
    ab_comparisons: list[ABComparisonSummary]
    video_segments: list[VideoSegmentSummary]
    valid_source_ids: set[str]
    future_excluded_source_ids: set[str]


class LLMCallMetric(BaseModel):
    timestamp: str
    run_id: str
    case_id: str | None = None
    stage: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cached: bool = False
    latency_ms: int = 0
    estimated_cost_usd: float = 0.0


class CaseTrace(BaseModel):
    case_id: str
    as_of: str
    question_spec: QuestionSpec
    cohorts: list[CohortMetrics]
    allocations: list[AllocationItem]
    unallocated_budget_usd: float | int
    test_feasibility: dict[str, Any] = Field(default_factory=dict)
    verifier_errors: list[str] = Field(default_factory=list)
    repair_attempts: int = 0
    valid_source_ids_count: int = 0
    future_excluded_count: int = 0
    output: CaseOutputRecord
