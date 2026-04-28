# One Metric — SaaS Churn Rate

> *40 dashboards, one metric, four answers. We fixed it.*

Hackathon submission for **Scenario 4: Data & Analytics**.

---

## The Problem

A SaaS company has 40 dashboards across three BI tools. Four stakeholders look at
the same month and see four different churn numbers:

| Stakeholder | Definition | Last Month |
|---|---|---|
| VP Sales / CS | Logo churn (by cancellation request date) | 5.2% |
| Finance / CFO | Gross revenue churn (MRR-weighted, invoice date) | 9.1% |
| Legacy Analyst | Net revenue churn (includes expansion, duplicates) | 2.7% |
| **Canonical (v4)** | Adjusted logo churn (grace period, timezone-normalised) | **4.0%** |

All four numbers come from the same data. None of them are wrong by the logic used
to produce them. That's the problem.

---

## What We Built

### 1. The Definition (first-class citizen)

`metric_engine/definitions.py` — Four versioned churn definitions with:
- **Explicit thresholds** — no vague modifiers ("recent" → "within 30 calendar days")
- **Boundary cases** — 6 documented edge cases, each showing which definition counts it
- **Ownership** — every definition names its stakeholder
- **Version tag** — every result carries the definition version that produced it

### 2. The Engine

`metric_engine/` — FastAPI metric engine:
- `GET /metric/churn?definition=v4_canonical&period=2024-06`
- `GET /metric/reconciliation?period=2024-06` — all 4 definitions side-by-side
- `GET /metric/timeseries` — 12-month trend
- Every result JSON includes `definition_version`, `calculation_steps`, `boundary_cases_applied`

### 3. The Semantic Layer (MCP)

`mcp_server/server.py` — MCP server with 6 tools:
```
get_metric · list_definitions · explain_calculation
compare_periods · get_reconciliation · get_boundary_cases
```
The NL layer calls tools, never SQL. Swap the LLM; keep the semantic layer.

### 4. The One Dashboard

`dashboard/` — Single-page dashboard replacing the 40:
- **Hero number**: THE CHURN RATE (v4 canonical, front and center)
- **Reconciliation table**: all 4 definitions, same period, same data
- **Edge-case table**: which boundary cases cause each definition to diverge
- **Time series chart**: 12-month trend, switchable per definition
- **NL query**: ask questions in plain English
- **Variance Panel**: 3 parallel subagents explain unexpected movements

### 5. The Question (NL Query)

`nl_query/agent.py` — Claude with tool use:
- Calls MCP tools, never writes SQL directly
- **PostToolUse PII redaction**: customer names redacted deterministically before LLM sees them
- **Explicit refusals**: refuses daily granularity, PII, forecast queries
- **Stateful context**: follow-up questions work across turns

### 6. The Panel (Agentic, Stretch)

`panel/agents.py` — 3 parallel subagents for variance explanation:
- **Segment subagent**: SMB / Mid-Market / Enterprise breakdown
- **Time subagent**: structural trend vs noise analysis
- **Plan subagent**: which subscription tier drove the movement
- Coordinator picks winner, shows losing theories — transparency wins the room
- Each subagent receives explicit context; no inherited state (Agent SDK pattern)

### 7. The Scorecard (Eval Harness)

`tests/eval_harness.py` — 20 golden questions, stratified:

| Category | Count |
|---|---|
| Point lookups | 4 |
| Comparisons | 3 |
| Definition questions | 5 |
| Should-refuse | 5 |
| Edge cases | 3 |

**Metrics:**
- **Accuracy**: did the agent answer correctly?
- **Refusal accuracy**: did it refuse the unanswerable questions?
- **False-confidence rate**: confident AND wrong (must be 0% — this is the one that gets people fired)

---

## The Reconciliation Table (The Artifact That Wins the Room)

| Edge Case | v1 Logo | v2 Gross Rev | v3 Net Rev | v4 Canonical |
|---|---|---|---|---|
| Customer reactivates within 30-day grace | counted | not | not | **not** |
| Downgrade (not cancellation) | not | not | counted | **not** |
| Cancellation requested Jan 27, effective Feb 27 | counted (Jan) | not (Feb) | not | **not (Feb)** |
| Subscription ends in first 15 days of month | counted | counted | counted | **deferred** |
| Enterprise expands +$50K; 2 SMB churn | 2 logos | 2 logos | **negative churn** | 2 logos |
| Timezone off-by-one (~3% of billing records) | not affected | **affected** | affected | not affected |

---

## The Mess (Data Quality)

`data/generate.py` generates 420 synthetic SaaS customers with:
- 24 months of subscription history (Jan 2023 – Dec 2024)
- **3% of subscriptions**: wrong timezone logged (UTC vs US/Eastern = effective_churn_date off by 1 day)
- **2% of mrr_events**: duplicates from a simulated billing system retry storm
- **15% of churn reasons**: NULL (no reason recorded)
- **~1% of customers**: billing system gap day (subscription start shifted by 1 day)

---

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure
cp .env.example .env
# Add your ANTHROPIC_API_KEY to .env

# 3. Generate data
python -m data.generate

# 4. Start API
uvicorn metric_engine.api:app --reload --port 8000

# 5. Open dashboard
# Open dashboard/index.html in a browser

# 6. Run tests
pytest tests/ -v

# 7. Run eval harness (requires ANTHROPIC_API_KEY)
python -m tests.eval_harness

# 8. NL CLI
python -m nl_query.agent

# 9. Panel variance explanation
python -m panel.agents 2024-05 2024-06

# 10. MCP server
python -m mcp_server.server
```

---

## Project Structure

```
hackathon/
├── data/
│   └── generate.py            # Synthetic data with realistic noise
├── metric_engine/
│   ├── definitions.py         # THE definitions (versioned, explicit thresholds)
│   ├── models.py              # Pydantic/dataclass models
│   ├── calculator.py          # One method per definition, auditable SQL
│   ├── api.py                 # FastAPI — /metric/*, /nl/*, /panel/*
│   └── nl_routes.py           # NL + Panel routes
├── mcp_server/
│   └── server.py              # MCP semantic layer (6 tools)
├── nl_query/
│   └── agent.py               # Claude NL agent with tool use + PII redaction
├── panel/
│   └── agents.py              # 3 parallel variance subagents
├── dashboard/
│   ├── index.html             # The One Dashboard
│   ├── app.js
│   └── style.css
├── tests/
│   ├── conftest.py
│   ├── test_definitions.py    # 20+ boundary case assertions
│   ├── test_calculator.py     # 25+ calculator correctness tests
│   ├── test_reconciliation.py # Divergence verification
│   └── eval_harness.py        # 20-question NL eval (accuracy + refusal + false-confidence)
├── CLAUDE.md                  # How we configured the tool
├── README.md
└── presentation.html          # 5-minute pitch
```

---

## What's Next

- **CI**: GitHub Actions running pytest + eval_harness on every push
- **Definition migration**: auto-recalculate historical series when v4 → v5
- **Streaming NL**: SSE endpoint for real-time answer streaming
- **More domains**: Fintech (default rate), Logistics (on-time delivery), same pattern

---

*Built at the Accenture × Anthropic hackathon, April 2026.*
*Stack: Python 3.11 · DuckDB · FastAPI · Claude API (claude-sonnet-4-6) · MCP · vanilla JS*
