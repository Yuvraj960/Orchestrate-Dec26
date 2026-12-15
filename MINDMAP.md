# MINDMAP.md — System Architecture & Data Relationships

## 1. End-to-End Solution Mindmap

```mermaid
flowchart TD
    IN["dataset/ Inputs (Immutable)"] --> REQ["marketing_requests.csv (500 cases) & sample_marketing_requests.csv (37 cases)"]
    IN --> BRIEFS["campaign_briefs/*.md (30 campaigns)"]
    IN --> DB["8 SQLite Databases"]
    IN --> MEDIA["media/ (60 .jpg, 28 .mp4)"]

    MEDIA --> MCACHE["Offline Multimodal Preprocessor\n(Image captions, OCR, Video keyframes, Audio/ASR, Timestamps)"]
    MCACHE --> CACHED_MEDIA["Cached Creative Index (JSON)"]

    REQ --> PIPE["Per-Case Agent Pipeline (code/main.py)"]
    BRIEFS --> PIPE
    DB --> PIPE
    CACHED_MEDIA --> PIPE

    subgraph PIPE_STAGES["Per-Case Processing Stages"]
        S1["1. Scope & Cutoff Resolver\n- case_id -> case_scopes (eligible=1 vs 0, peer=NULL)\n- reported_on <= as_of (latest snapshot)\n- effective_on <= as_of (ad_limits)"]
        S2["2. Deterministic Metric Engine\n- Join delivery -> outcome_reports & secondary_reports\n- Separate funnel vs qualifying outcome\n- Compute primary (CPO / max_outcomes / net_value)\n- Compute secondary rate & limit check (<= / >=)"]
        S3["3. A/B & Video Segment Analyzer\n- ab_tests.sqlite (pool multi-delivery arms)\n- Check varied vs held_fixed\n- video_segment_metrics CTR / drop-off"]
        S4["4. Constraint & Question Parser (LLM + Rules)\n- Extract extra request rules (min outcomes, test prices, deadlines, exclusions, stress tests)"]
        S5["5. Budget Optimizer & Feasibility Check\n- Respect budget_usd, scope.max_spend_usd, ad_limits\n- Compute allocations_json & unallocated_budget_usd\n- Check test fits_budget & fits_deadline"]
        S6["6. Creative & Rationale Synthesizer (LLM)\n- Creative recommendations w/ exact timestamps/copy\n- Comparisons JSON (analyzed & proposed)\n- Evidence refs & concise rationale"]
        S1 --> S2 --> S3 --> S4 --> S5 --> S6
    end

    PIPE --> VERIFY["7. Deterministic Schema & Math Verifier\n- Budget sum + unallocated == budget_usd\n- All source_ids valid & <= as_of\n- JSON contract & types check"]
    VERIFY --> OUT["output.csv (Repo Root, 500 rows)"]

    OUT --> EVAL["Evaluator (code/evaluation/main.py)\n- Evidence audit\n- Reasoning & metric math audit\n- Decision & constraint audit"]
    PIPE --> TRACE["Agent Traces & Token Telemetry"]
    EVAL --> EV_MD["code/evaluation/evaluation.md (500 verdicts)"]
    TRACE --> US_MD["code/evaluation/usage_report.md (Calls, tokens, costs)"]
```

---

## 2. Dataset Entity-Relationship Map

```mermaid
erDiagram
    MARKETING_REQUESTS ||--o{ CASE_SCOPES : "case_id"
    MARKETING_REQUESTS }o--|| CAMPAIGN_BRIEFS : "campaign_id"
    CAMPAIGN_BRIEFS ||--o{ ADS : "campaign_id"
    CASE_SCOPES ||--o{ DELIVERY_REPORT : "scope_id"
    ADS ||--o{ DELIVERY_REPORT : "ad_id"
    CASE_SCOPES ||--o{ AD_LIMITS : "scope_id"
    ADS ||--o{ AD_LIMITS : "ad_id"
    DELIVERY_REPORT ||--o{ OUTCOME_REPORTS : "delivery_id"
    DELIVERY_REPORT ||--o{ SECONDARY_REPORTS : "delivery_id"
    DELIVERY_REPORT ||--o{ VIDEO_SEGMENT_METRICS : "delivery_id"
    DELIVERY_REPORT ||--o{ AB_TESTS : "delivery_id"
```

---

## 3. Decision Logic Hierarchy (What Drives Each Output Column)

```text
Output Row (per case_id)
├── allocations_json
│   ├── Filter: scope.case_id == case_id AND scope.eligible == 1
│   ├── Filter: secondary metric meets_limit == true (status == "confirmed"; pending/failed excluded unless rule states otherwise)
│   ├── Filter: ad_limits.max_spend_usd > 0 and remaining_capacity > 0 (as of cutoff)
│   ├── Rank: by objective (lowest cost_per_outcome | highest max_confirmed_outcomes | highest net_value)
│   └── Cap: min(remaining_budget, scope.max_spend_usd, ad_limits.max_spend_usd, capacity-derived cap)
│
├── unallocated_budget_usd
│   └── budget_usd - sum(allocations_json[*].allocation_usd)   [Note: proposed test cost is NOT deducted here]
│
├── decision_metrics_json
│   ├── All relevant (ad_variant_id, scope_id) pairs affecting the decision
│   ├── primary: {name, value, unit, status}  (spend_usd & qualifying_outcomes where applicable)
│   └── secondary: {name, value, unit, status, operator, limit, meets_limit}
│
├── creative_recommendations_json
│   ├── Triggered when request asks for creative edit/new idea/video cut/copy test
│   ├── Cites exact timestamp (video_segment_metrics + video inspection), image detail, or copy line
│   └── Uses ad_variant_id: null if proposing an entirely new creative concept
│
├── comparisons_json
│   ├── status: "analyzed" -> completed ab_tests.sqlite (reported_on <= as_of), pool multi-delivery arms if valid
│   └── status: "proposed" -> future A/B design (arms, varied, held_fixed, decision_rule + test cost/timing fields if requested)
│
├── evidence_refs_json
│   └── Every claim grounded in source_id: case_XX, scope_XX, ad_XX, ad-limit_XX, delivery_XX, outcome-report_XX, secondary-report_XX, ab-test_XX, video-segment_XX
│
└── rationale
    └── Concise narrative tying objective, secondary limit, cutoff/pending status, caps, and creative/test logic together
```
