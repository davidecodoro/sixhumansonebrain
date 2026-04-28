"""
MCP server exposing the semantic layer.

Tools:
  get_metric           — calculate churn for a definition + period
  list_definitions     — all known metric definitions with thresholds
  explain_calculation  — step-by-step audit trail for a result
  compare_periods      — delta between two periods
  get_reconciliation   — all 4 definitions side-by-side + edge-case table
  get_boundary_cases   — the edge cases that cause divergence

Keeping this layer thin: each tool calls the calculator directly,
so the NL agent doesn't need to know SQL.
"""

from __future__ import annotations
import os
import json
from datetime import date, timedelta

import mcp.server.stdio
import mcp.types as types
from mcp.server import Server
from mcp.server.models import InitializationOptions

from metric_engine.calculator import ChurnCalculator
from metric_engine.definitions import DEFINITIONS, ALL_BOUNDARY_CASES, CANONICAL_KEY

DB_PATH = os.getenv("DB_PATH", "data/churn.duckdb")

server = Server("one-metric-semantic-layer")
_calc: ChurnCalculator | None = None


def get_calc() -> ChurnCalculator:
    global _calc
    if _calc is None:
        _calc = ChurnCalculator(DB_PATH)
    return _calc


def _parse_period(period: str) -> tuple[date, date]:
    y, m = map(int, period.split("-"))
    start = date(y, m, 1)
    end = date(y + 1, 1, 1) - timedelta(days=1) if m == 12 else date(y, m + 1, 1) - timedelta(days=1)
    return start, end


# ------------------------------------------------------------------
# Tool definitions
# ------------------------------------------------------------------

@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_metric",
            description=(
                "Calculate the SaaS churn rate for a given definition and period. "
                "Returns the rate, count, MRR figures, and the step-by-step calculation audit trail. "
                "Use definition='v4_canonical' for the official number."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "definition": {
                        "type": "string",
                        "enum": list(DEFINITIONS.keys()),
                        "description": "Metric definition key. Use v4_canonical for official number.",
                        "default": CANONICAL_KEY,
                    },
                    "period": {
                        "type": "string",
                        "description": "Period in YYYY-MM format (e.g. '2024-03')",
                    },
                    "segment": {
                        "type": "string",
                        "enum": ["SMB", "Mid-Market", "Enterprise"],
                        "description": "Optional customer segment filter",
                    },
                },
                "required": ["period"],
            },
        ),
        types.Tool(
            name="list_definitions",
            description=(
                "List all churn metric definitions with their owners, formulas, and thresholds. "
                "Use this to understand why four stakeholders get four different numbers."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="explain_calculation",
            description=(
                "Get a detailed step-by-step explanation of how a churn figure was calculated, "
                "including which boundary cases applied and why."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "definition": {"type": "string", "enum": list(DEFINITIONS.keys())},
                    "period": {"type": "string", "description": "YYYY-MM"},
                    "segment": {"type": "string"},
                },
                "required": ["definition", "period"],
            },
        ),
        types.Tool(
            name="compare_periods",
            description=(
                "Compare churn between two periods for a given definition. "
                "Returns the delta, percentage change, and which direction it moved."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "definition": {"type": "string", "default": CANONICAL_KEY},
                    "period1": {"type": "string", "description": "YYYY-MM — baseline period"},
                    "period2": {"type": "string", "description": "YYYY-MM — comparison period"},
                    "segment": {"type": "string"},
                },
                "required": ["period1", "period2"],
            },
        ),
        types.Tool(
            name="get_reconciliation",
            description=(
                "Get all four churn definitions calculated for the same period side-by-side, "
                "plus a table showing which edge cases cause them to diverge. "
                "This is the artifact that wins the room."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "period": {"type": "string", "description": "YYYY-MM"},
                    "segment": {"type": "string"},
                },
                "required": ["period"],
            },
        ),
        types.Tool(
            name="get_boundary_cases",
            description=(
                "List all documented edge cases that cause the four definitions to diverge, "
                "with concrete examples and which definitions count them."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
    ]


# ------------------------------------------------------------------
# Tool call handlers
# ------------------------------------------------------------------

@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    calc = get_calc()

    if name == "get_metric":
        definition = arguments.get("definition", CANONICAL_KEY)
        period = arguments["period"]
        segment = arguments.get("segment")
        ps, pe = _parse_period(period)
        result = calc.calculate(definition, ps, pe, segment=segment)
        out = {
            "definition_key": result.definition_key,
            "definition_version": result.definition_version,
            "definition_name": result.definition_name,
            "period": period,
            "churn_rate_pct": result.churn_rate_pct,
            "churn_rate": result.churn_rate,
            "churned_count": result.churned_count,
            "active_at_start": result.active_at_start,
            "mrr_churned": result.mrr_churned,
            "mrr_at_start": result.mrr_at_start,
            "calculation_steps": result.calculation_steps,
            "boundary_cases_applied": result.boundary_cases_applied,
            "filters": result.filters_applied,
        }
        return [types.TextContent(type="text", text=json.dumps(out, indent=2, default=str))]

    elif name == "list_definitions":
        out = []
        for d in DEFINITIONS.values():
            out.append({
                "key": d.key,
                "version": d.version,
                "name": d.name,
                "owner": d.owner,
                "short_description": d.short_description,
                "formula": d.formula_description,
                "thresholds": d.thresholds,
                "notes": d.notes,
            })
        return [types.TextContent(type="text", text=json.dumps(out, indent=2))]

    elif name == "explain_calculation":
        definition = arguments["definition"]
        period = arguments["period"]
        segment = arguments.get("segment")
        ps, pe = _parse_period(period)
        result = calc.calculate(definition, ps, pe, segment=segment)
        defn = DEFINITIONS[definition]
        explanation = {
            "definition": defn.name,
            "owner": defn.owner,
            "period": period,
            "formula": defn.formula_description,
            "thresholds": defn.thresholds,
            "result": result.churn_rate_pct,
            "steps": result.calculation_steps,
            "boundary_cases_that_affected_this_period": result.boundary_cases_applied,
            "notes": defn.notes,
        }
        return [types.TextContent(type="text", text=json.dumps(explanation, indent=2))]

    elif name == "compare_periods":
        definition = arguments.get("definition", CANONICAL_KEY)
        segment = arguments.get("segment")
        ps1, pe1 = _parse_period(arguments["period1"])
        ps2, pe2 = _parse_period(arguments["period2"])
        r1 = calc.calculate(definition, ps1, pe1, segment=segment)
        r2 = calc.calculate(definition, ps2, pe2, segment=segment)
        delta = r2.churn_rate - r1.churn_rate
        pct_change = (delta / r1.churn_rate * 100) if r1.churn_rate != 0 else 0.0
        out = {
            "definition": definition,
            "period1": {"period": arguments["period1"], "churn_rate": r1.churn_rate_pct, "churned": r1.churned_count},
            "period2": {"period": arguments["period2"], "churn_rate": r2.churn_rate_pct, "churned": r2.churned_count},
            "delta_absolute": round(delta, 4),
            "delta_pct_points": f"{delta * 100:+.2f} pp",
            "direction": "worse" if delta > 0 else "better",
            "pct_change_vs_baseline": f"{pct_change:+.1f}%",
        }
        return [types.TextContent(type="text", text=json.dumps(out, indent=2))]

    elif name == "get_reconciliation":
        period = arguments["period"]
        segment = arguments.get("segment")
        ps, pe = _parse_period(period)
        results = {key: calc.calculate(key, ps, pe, segment=segment) for key in DEFINITIONS}
        summary = {key: r.churn_rate_pct for key, r in results.items()}
        rows = []
        for bc in ALL_BOUNDARY_CASES:
            rows.append({
                "edge_case": bc.name,
                "description": bc.description,
                "v1_logo": "counted" if bc.counts_in_v1_logo else "NOT counted",
                "v2_gross_revenue": "counted" if bc.counts_in_v2_gross_revenue else "NOT counted",
                "v3_net_revenue": "counted" if bc.counts_in_v3_net_revenue else "NOT counted",
                "v4_canonical": "counted" if bc.counts_in_v4_canonical else "NOT counted",
                "diverges": len({bc.counts_in_v1_logo, bc.counts_in_v2_gross_revenue,
                                  bc.counts_in_v3_net_revenue, bc.counts_in_v4_canonical}) > 1,
            })
        out = {
            "period": period,
            "summary": summary,
            "interpretation": (
                f"The four definitions produce {len(set(summary.values()))} distinct values for {period}. "
                f"Canonical (v4) = {summary.get('v4_canonical', 'N/A')}. "
                "See edge_cases table for why they diverge."
            ),
            "edge_cases": rows,
        }
        return [types.TextContent(type="text", text=json.dumps(out, indent=2))]

    elif name == "get_boundary_cases":
        out = []
        for bc in ALL_BOUNDARY_CASES:
            out.append({
                "name": bc.name,
                "description": bc.description,
                "v1_logo_counts": bc.counts_in_v1_logo,
                "v2_gross_revenue_counts": bc.counts_in_v2_gross_revenue,
                "v3_net_revenue_counts": bc.counts_in_v3_net_revenue,
                "v4_canonical_counts": bc.counts_in_v4_canonical,
                "example": bc.example,
            })
        return [types.TextContent(type="text", text=json.dumps(out, indent=2))]

    else:
        raise ValueError(f"Unknown tool: {name}")


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------

async def main():
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name="one-metric-semantic-layer",
                server_version="1.0.0",
                capabilities=server.get_capabilities(
                    notification_options=None,
                    experimental_capabilities={},
                ),
            ),
        )


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
