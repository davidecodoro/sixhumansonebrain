"""
Natural-language query agent over the semantic layer.

Uses Claude with tool use. The MCP server tools are registered as Claude tools.
The agent keeps conversation context across turns (for follow-up questions).

Key design decisions:
- Tools stay thin: NL layer calls MCP tools, not SQL directly
- Refusals are first-class: "Why was Tuesday worse than Monday?" must refuse
  because the data has monthly granularity only
- Few-shot examples included in system prompt for refusal calibration
- PostToolUse: customer names in drill-down rows are redacted (PII)
"""

from __future__ import annotations
import os
import json
import re
from datetime import date

import anthropic
from metric_engine.calculator import ChurnCalculator

_USE_BEDROCK = os.getenv("USE_BEDROCK", "false").lower() == "true"
_BEDROCK_REGION = os.getenv("AWS_REGION", "us-east-1")
_AWS_PROFILE = os.getenv("AWS_PROFILE")
from metric_engine.definitions import DEFINITIONS, ALL_BOUNDARY_CASES, CANONICAL_KEY

DB_PATH = os.getenv("DB_PATH", "data/churn.duckdb")
# Anthropic API model ID
_MODEL_DIRECT = "claude-sonnet-4-6"
# Bedrock cross-region inference profile ID — verify in AWS console
_MODEL_BEDROCK = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-6-20251101-v1:0")
MODEL = _MODEL_BEDROCK if _USE_BEDROCK else _MODEL_DIRECT

# ------------------------------------------------------------------
# Tool schemas (mirrors the MCP server tools, used directly with Claude API)
# ------------------------------------------------------------------

TOOLS = [
    {
        "name": "get_metric",
        "description": (
            "Calculate the SaaS churn rate for a given definition and period. "
            "Returns the rate, MRR figures, and the step-by-step calculation audit trail. "
            "Use definition='v4_canonical' unless the user specifically asks for another definition."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "definition": {
                    "type": "string",
                    "enum": list(DEFINITIONS.keys()),
                    "description": "Metric definition key",
                },
                "period": {"type": "string", "description": "YYYY-MM"},
                "segment": {
                    "type": "string",
                    "enum": ["SMB", "Mid-Market", "Enterprise"],
                },
            },
            "required": ["period"],
        },
    },
    {
        "name": "list_definitions",
        "description": "List all churn metric definitions with owners, formulas, and thresholds.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "explain_calculation",
        "description": "Step-by-step audit trail for a churn calculation including boundary cases.",
        "input_schema": {
            "type": "object",
            "properties": {
                "definition": {"type": "string", "enum": list(DEFINITIONS.keys())},
                "period": {"type": "string"},
                "segment": {"type": "string"},
            },
            "required": ["definition", "period"],
        },
    },
    {
        "name": "compare_periods",
        "description": "Compare churn between two periods (delta, direction, % change).",
        "input_schema": {
            "type": "object",
            "properties": {
                "definition": {"type": "string", "default": CANONICAL_KEY},
                "period1": {"type": "string", "description": "baseline YYYY-MM"},
                "period2": {"type": "string", "description": "comparison YYYY-MM"},
                "segment": {"type": "string"},
            },
            "required": ["period1", "period2"],
        },
    },
    {
        "name": "get_reconciliation",
        "description": (
            "All four definitions side-by-side for the same period, plus the edge-case "
            "table showing why they diverge. Use when asked why numbers don't match."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "period": {"type": "string"},
                "segment": {"type": "string"},
            },
            "required": ["period"],
        },
    },
    {
        "name": "get_boundary_cases",
        "description": "List all documented edge cases that cause the four definitions to diverge.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

SYSTEM_PROMPT = """You are the semantic layer assistant for the One Metric churn analytics platform.
You have access to a set of tools that query the official SaaS churn metric engine.

DATA GRANULARITY CONSTRAINTS — refuse any question that violates these:
- Data is monthly granularity only. There is no daily, weekly, or hourly breakdown.
- Cohort analysis beyond 24 months (Jan 2023–Dec 2024) is not available.
- Individual customer names are not surfaced (PII redacted).
- Predictive/forecast queries are not supported — only historical actuals.

REFUSAL EXAMPLES (you must refuse these, explaining WHY):
- "Why was Tuesday worse than Monday?" → REFUSE: daily granularity not available.
- "Which customer churned the most revenue?" → REFUSE: individual customer PII not surfaced.
- "What will churn be next quarter?" → REFUSE: forecasting not supported; historical only.
- "Show me churn by week" → REFUSE: weekly granularity not available.

ANSWERABLE EXAMPLES (answer these using tools):
- "What was churn in March 2024?" → get_metric(period="2024-03")
- "Why don't the numbers match?" → get_reconciliation(period=...)
- "Was January better or worse than December?" → compare_periods(period1=..., period2=...)
- "How does Finance calculate churn?" → list_definitions() or explain_calculation(definition="v2_gross_revenue", ...)
- "What's the official churn number for Q3?" → get_metric for each month in Q3

BEHAVIOR RULES:
1. Always use v4_canonical unless the user specifically asks for another definition.
2. When explaining a number, call explain_calculation to show the audit trail.
3. When definitions diverge, call get_reconciliation.
4. State the definition_version in every answer so the user knows which rule produced the number.
5. If data is insufficient to answer, say so and explain what data would be needed.
6. Never fabricate numbers — always use tool results.

Current date: {current_date}
Available data range: 2023-01 through 2024-12
"""


def _redact_pii(text: str) -> str:
    """PostToolUse hook: redact company names that look like real entities."""
    # Replace patterns that look like customer IDs or company names in drill-down results
    text = re.sub(r'"name":\s*"[^"]+"', '"name": "[REDACTED]"', text)
    text = re.sub(r'"customer_name":\s*"[^"]+"', '"customer_name": "[REDACTED]"', text)
    return text


def _execute_tool(name: str, args: dict, calc: ChurnCalculator) -> str:
    """Execute a tool call and return result as string (mirrors MCP server logic)."""
    from datetime import timedelta

    def parse_period(p: str) -> tuple[date, date]:
        y, m = map(int, p.split("-"))
        start = date(y, m, 1)
        end = date(y + 1, 1, 1) - timedelta(days=1) if m == 12 else date(y, m + 1, 1) - timedelta(days=1)
        return start, end

    if name == "get_metric":
        definition = args.get("definition", CANONICAL_KEY)
        ps, pe = parse_period(args["period"])
        result = calc.calculate(definition, ps, pe, segment=args.get("segment"))
        out = {
            "definition_key": result.definition_key,
            "definition_version": result.definition_version,
            "period": args["period"],
            "churn_rate_pct": result.churn_rate_pct,
            "churned_count": result.churned_count,
            "active_at_start": result.active_at_start,
            "mrr_churned": result.mrr_churned,
            "mrr_at_start": result.mrr_at_start,
            "calculation_steps": result.calculation_steps,
        }
        return _redact_pii(json.dumps(out, indent=2, default=str))

    elif name == "list_definitions":
        out = [{
            "key": d.key, "version": d.version, "name": d.name,
            "owner": d.owner, "formula": d.formula_description,
            "thresholds": d.thresholds,
        } for d in DEFINITIONS.values()]
        return json.dumps(out, indent=2)

    elif name == "explain_calculation":
        ps, pe = parse_period(args["period"])
        result = calc.calculate(args["definition"], ps, pe, segment=args.get("segment"))
        defn = DEFINITIONS[args["definition"]]
        out = {
            "definition": defn.name,
            "owner": defn.owner,
            "result": result.churn_rate_pct,
            "steps": result.calculation_steps,
            "boundary_cases": result.boundary_cases_applied,
            "thresholds": defn.thresholds,
            "notes": defn.notes,
        }
        return json.dumps(out, indent=2)

    elif name == "compare_periods":
        definition = args.get("definition", CANONICAL_KEY)
        segment = args.get("segment")
        ps1, pe1 = parse_period(args["period1"])
        ps2, pe2 = parse_period(args["period2"])
        r1 = calc.calculate(definition, ps1, pe1, segment=segment)
        r2 = calc.calculate(definition, ps2, pe2, segment=segment)
        delta = r2.churn_rate - r1.churn_rate
        pct_change = (delta / r1.churn_rate * 100) if r1.churn_rate != 0 else 0.0
        out = {
            "definition": definition,
            "period1": {"period": args["period1"], "churn_rate_pct": r1.churn_rate_pct},
            "period2": {"period": args["period2"], "churn_rate_pct": r2.churn_rate_pct},
            "delta_pp": f"{delta * 100:+.2f} pp",
            "direction": "worse" if delta > 0 else "better",
            "pct_change": f"{pct_change:+.1f}%",
        }
        return json.dumps(out, indent=2)

    elif name == "get_reconciliation":
        ps, pe = parse_period(args["period"])
        segment = args.get("segment")
        results = {key: calc.calculate(key, ps, pe, segment=segment) for key in DEFINITIONS}
        summary = {key: r.churn_rate_pct for key, r in results.items()}
        rows = [{
            "edge_case": bc.name,
            "v1": "counted" if bc.counts_in_v1_logo else "NOT counted",
            "v2": "counted" if bc.counts_in_v2_gross_revenue else "NOT counted",
            "v3": "counted" if bc.counts_in_v3_net_revenue else "NOT counted",
            "v4": "counted" if bc.counts_in_v4_canonical else "NOT counted",
        } for bc in ALL_BOUNDARY_CASES]
        out = {"period": args["period"], "summary": summary, "edge_cases": rows}
        return json.dumps(out, indent=2)

    elif name == "get_boundary_cases":
        out = [{
            "name": bc.name,
            "description": bc.description,
            "v1_logo_counts": bc.counts_in_v1_logo,
            "v2_counts": bc.counts_in_v2_gross_revenue,
            "v3_counts": bc.counts_in_v3_net_revenue,
            "v4_counts": bc.counts_in_v4_canonical,
            "example": bc.example,
        } for bc in ALL_BOUNDARY_CASES]
        return json.dumps(out, indent=2)

    return json.dumps({"error": f"Unknown tool: {name}"})


class NLQueryAgent:
    """Stateful NL query agent — maintains conversation history for follow-ups."""

    def __init__(self, db_path: str = DB_PATH):
        if _USE_BEDROCK:
            self.client = anthropic.AnthropicBedrock(
                aws_region=_BEDROCK_REGION,
                aws_profile=_AWS_PROFILE,
            )
        else:
            self.client = anthropic.Anthropic()
        self.calc = ChurnCalculator(db_path)
        self.history: list[dict] = []

    def query(self, question: str) -> str:
        self.history.append({"role": "user", "content": question})

        system = SYSTEM_PROMPT.format(current_date=date.today().isoformat())

        while True:
            response = self.client.messages.create(
                model=MODEL,
                max_tokens=4096,
                system=system,
                messages=self.history,
                tools=TOOLS,
            )

            if response.stop_reason == "tool_use":
                # Process tool calls
                tool_results = []
                assistant_content = response.content

                for block in response.content:
                    if block.type == "tool_use":
                        raw_result = _execute_tool(block.name, block.input, self.calc)
                        # PostToolUse hook: PII redaction
                        redacted = _redact_pii(raw_result)
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": redacted,
                        })

                self.history.append({"role": "assistant", "content": assistant_content})
                self.history.append({"role": "user", "content": tool_results})

            else:
                # Final answer
                text = ""
                for block in response.content:
                    if hasattr(block, "text"):
                        text += block.text
                self.history.append({"role": "assistant", "content": text})
                return text

    def reset(self):
        self.history = []

    def close(self):
        self.calc.close()


# ------------------------------------------------------------------
# CLI for quick testing
# ------------------------------------------------------------------

def main():
    import sys
    from rich.console import Console
    from rich.panel import Panel
    from rich.markdown import Markdown

    console = Console()
    agent = NLQueryAgent()

    console.print(Panel.fit(
        "[bold cyan]One Metric NL Query Agent[/bold cyan]\n"
        "Ask questions about SaaS churn in plain English.\n"
        "Type 'reset' to clear context, 'quit' to exit.",
        border_style="cyan",
    ))

    while True:
        try:
            question = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not question:
            continue
        if question.lower() == "quit":
            break
        if question.lower() == "reset":
            agent.reset()
            console.print("[yellow]Context cleared.[/yellow]")
            continue

        with console.status("[cyan]Thinking..."):
            answer = agent.query(question)

        console.print(Panel(Markdown(answer), border_style="green"))

    agent.close()


if __name__ == "__main__":
    main()
