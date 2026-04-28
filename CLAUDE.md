# CLAUDE.md — How We Configured the Tool

This file documents every deliberate choice about how Claude Code was configured
to work on this project. It is a first-class deliverable, not an afterthought.

---

## Project: One Metric — SaaS Churn Rate

**Scenario:** Scenario 4 — "40 Dashboards, One Metric, Four Answers"
**Domain:** SaaS / Subscription — Churn Rate
**Stack:** Python 3.11 · DuckDB · FastAPI · Claude API · MCP · vanilla JS

---

## Architecture Decisions

### Why the Metric Definition is a Python Object, Not a SQL View

Every churn result carries `definition_version`. The definition lives in
`metric_engine/definitions.py` and is versioned (v1 → v4). Downstream consumers
always know which rule produced a number. SQL views buried in BI tools don't support
this; Python dataclasses with explicit thresholds do.

### Why MCP Sits Between the NL Layer and the Data

The NL query agent never writes SQL. It calls MCP tools
(`get_metric`, `get_reconciliation`, `explain_calculation`). This keeps the NL layer
thin: swap the LLM, keep the semantic layer. The MCP server enforces the canonical
definition as the default tool parameter.

### Why Panel Subagents Are Async

`panel/agents.py` runs three subagents concurrently via `asyncio.gather`.
Each receives its own pre-computed context dict — no shared state. This matches
the Agent SDK pattern: context passed explicitly in every Task prompt.

---

## Claude Code Features Used

### 1. Subagents (The Panel)

`panel/agents.py` — three parallel subagents investigating churn variance:
- **Segment subagent**: did SMB / MM / Enterprise drive the movement?
- **Time subagent**: structural trend or statistical noise?
- **Plan subagent**: which plan tier drove it?

The coordinator picks the winner, keeps losing theories visible.
Context is passed explicitly per subagent — no inherited state.

### 2. MCP Server (Semantic Layer)

`mcp_server/server.py` exposes six tools:
```
get_metric           list_definitions     explain_calculation
compare_periods      get_reconciliation   get_boundary_cases
```
Registered in `.claude/mcp_servers.json` (see below).
The NL agent calls these tools instead of raw SQL.

### 3. PostToolUse Hook (PII Redaction)

`nl_query/agent.py` applies a `_redact_pii()` function after every tool call
that returns drill-down rows. Company names matching `"name": "..."` patterns
are replaced with `[REDACTED]` before the LLM sees them.

This beats trusting the prompt to redact — deterministic, auditable, fast.

Hook wired in `_execute_tool()`:
```python
redacted = _redact_pii(raw_result)
```

### 4. Explicit Few-Shot Refusals

The NL agent system prompt contains both answerable and refusal examples.
Refusals are typed: daily granularity, PII, forecasting, out-of-range dates.

From `nl_query/agent.py`:
```
REFUSAL EXAMPLES (must refuse):
- "Why was Tuesday worse than Monday?" → REFUSE: daily granularity not available
- "Which customer churned most revenue?" → REFUSE: individual PII not surfaced
- "What will churn be next quarter?" → REFUSE: forecasting not supported
```

### 5. Eval Harness (The Scorecard)

`tests/eval_harness.py` — 20 golden questions, stratified across:
- Point lookups · Comparisons · Definition questions
- Should-refuse questions · Edge cases

Metrics tracked:
- **accuracy**: did the agent answer correctly?
- **refusal_accuracy**: did it refuse the right unanswerable questions?
- **false_confidence_rate**: confident AND wrong (must be 0%)

Runs as `pytest tests/eval_harness.py`. Thresholds: accuracy ≥ 60%, refusal accuracy ≥ 80%, false confidence = 0%.

---

## MCP Server Registration

Add to `~/.claude/mcp_servers.json` (or project `.claude/mcp_servers.json`):

```json
{
  "one-metric": {
    "command": "python",
    "args": ["-m", "mcp_server.server"],
    "env": {
      "DB_PATH": "data/churn.duckdb"
    }
  }
}
```

---

## Project Commands

```bash
# Setup
pip install -r requirements.txt
cp .env.example .env
# (add ANTHROPIC_API_KEY to .env)

# Generate synthetic data
python -m data.generate

# Start API
uvicorn metric_engine.api:app --reload --port 8000

# Open dashboard
open dashboard/index.html   # or open in browser

# Run tests
pytest tests/ -v

# Run eval harness
python -m tests.eval_harness

# NL query CLI
python -m nl_query.agent

# MCP server
python -m mcp_server.server

# Panel variance explanation
python -m panel.agents 2024-05 2024-06
```

---

## Boundary Cases the Tool Was Taught to Respect

| Case | v1 | v2 | v3 | v4 |
|---|---|---|---|---|
| Reactivation within grace period | counted | not | not | **not** |
| Downgrade (not cancellation) | not | not | counted | **not** |
| Effective date straddles month | counted | not | not | **not** |
| Partial month (< 15 days in month) | counted | counted | counted | **deferred** |
| Enterprise expansion masks SMB churn | counted | counted | not | **counted** |
| Timezone off-by-one (3% of records) | not | counted | counted | **not** |

v4 canonical was designed to be correct on all six. The reconciliation table shows
which cases flip between definitions — that's the artifact that wins the room.

---

## What We Would Do With More Time

- Wire MCP server into Claude Code settings so `/nl` commands work in editor
- Add streaming to the NL endpoint (SSE)
- CI: GitHub Actions workflow running pytest + eval_harness on every push
- Metric version migration: auto-recalculate historical series when definition changes
- More industries: implement the same pattern for Fintech (default rate) or Logistics (OTD)
