"""
Variance Panel — parallel subagents that explain unexpected churn movements.

When churn moves unexpectedly between two periods, spin up three Task subagents:
  - Segment subagent:  "Did the variance come from SMB / Mid-Market / Enterprise?"
  - Time subagent:     "Was it spread across the month or concentrated?"
  - Plan subagent:     "Which subscription plan drove it?"

Each subagent runs concurrently (asyncio.gather), receives its own focused context,
returns a structured VarianceFinding.

The coordinator:
  1. Collects all findings
  2. Picks the winner (highest confidence + largest delta contribution)
  3. Shows losing theories (not hidden — transparency wins the room)

Architecture note:
  Context is passed explicitly in each Task prompt — subagents do NOT inherit
  coordinator state. This matches the Agent SDK pattern for Task subagents.
"""

from __future__ import annotations
import asyncio
import json
import os
from datetime import date, timedelta
from dataclasses import asdict

import anthropic

_USE_BEDROCK = os.getenv("USE_BEDROCK", "false").lower() == "true"
_BEDROCK_REGION = os.getenv("AWS_REGION", "us-east-1")
_AWS_PROFILE = os.getenv("AWS_PROFILE")
_MODEL_DIRECT = "claude-sonnet-4-6"
_MODEL_BEDROCK = os.getenv("BEDROCK_MODEL_ID", "anthropic.claude-sonnet-4-6")

from metric_engine.calculator import ChurnCalculator
from metric_engine.definitions import CANONICAL_KEY
from metric_engine.models import VarianceFinding, PanelResult

DB_PATH = os.getenv("DB_PATH", "data/churn.duckdb")
MODEL = _MODEL_BEDROCK if _USE_BEDROCK else _MODEL_DIRECT


def _parse_period(period: str) -> tuple[date, date]:
    y, m = map(int, period.split("-"))
    start = date(y, m, 1)
    end = date(y + 1, 1, 1) - timedelta(days=1) if m == 12 else date(y, m + 1, 1) - timedelta(days=1)
    return start, end


def _gather_segment_data(calc: ChurnCalculator, period: str) -> dict:
    """Pre-compute segment breakdown for the subagent context."""
    ps, pe = _parse_period(period)
    segments = ["SMB", "Mid-Market", "Enterprise"]
    out = {}
    for seg in segments:
        r = calc.calculate(CANONICAL_KEY, ps, pe, segment=seg)
        out[seg] = {
            "churn_rate": r.churn_rate_pct,
            "churned_count": r.churned_count,
            "active_at_start": r.active_at_start,
            "mrr_churned": r.mrr_churned,
        }
    return out


def _gather_plan_data(calc: ChurnCalculator, period: str) -> dict:
    """Get overall churn for the period — plan breakdown via raw SQL."""
    ps, pe = _parse_period(period)
    import duckdb
    con = duckdb.connect(DB_PATH, read_only=True)
    rows = con.execute("""
        SELECT s.plan,
               COUNT(DISTINCT s.customer_id) as churned,
               COALESCE(SUM(s.mrr), 0) as mrr_lost
        FROM subscriptions s
        WHERE s.effective_churn_date >= ? AND s.effective_churn_date <= ?
          AND s.is_downgrade = false AND s.is_duplicate = false
        GROUP BY s.plan
        ORDER BY mrr_lost DESC
    """, [ps, pe]).fetchall()
    con.close()
    return {r[0]: {"churned": r[1], "mrr_lost": float(r[2])} for r in rows}


async def _run_subagent(
    client: anthropic.AsyncAnthropic,
    subagent_name: str,
    system_prompt: str,
    user_prompt: str,
) -> VarianceFinding:
    """Run a single subagent and parse its structured JSON finding."""
    response = await client.messages.create(
        model=MODEL,
        max_tokens=1024,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    text = "".join(b.text for b in response.content if hasattr(b, "text"))

    # Extract JSON from the response
    try:
        # Try to find JSON block
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            data = json.loads(text[start:end])
            return VarianceFinding(
                subagent=subagent_name,
                hypothesis=data.get("hypothesis", ""),
                evidence=data.get("evidence", ""),
                delta_pct=float(data.get("delta_contribution_pct", 0)),
                confidence=data.get("confidence", "low"),
                is_winner=False,
            )
    except Exception:
        pass

    # Fallback: extract key info from free text
    return VarianceFinding(
        subagent=subagent_name,
        hypothesis=text[:200],
        evidence=text,
        delta_pct=0.0,
        confidence="low",
        is_winner=False,
    )


async def _segment_subagent(
    client: anthropic.AsyncAnthropic,
    period1: str,
    period2: str,
    data1: dict,
    data2: dict,
    overall_delta_pp: float,
) -> VarianceFinding:
    system = (
        "You are a data analyst specialising in customer segment analysis. "
        "You receive pre-computed churn data for two periods broken down by customer segment. "
        "Your job: identify whether the churn variance is driven by a specific segment. "
        "Return ONLY a JSON object with these exact keys: "
        "hypothesis, evidence, delta_contribution_pct (float, 0-100), confidence (high/medium/low). "
        "Be specific. Name the segment if one dominates. Do not include prose outside the JSON."
    )
    user = (
        f"Period baseline: {period1}\n"
        f"Segment data: {json.dumps(data1, indent=2)}\n\n"
        f"Period comparison: {period2}\n"
        f"Segment data: {json.dumps(data2, indent=2)}\n\n"
        f"Overall churn delta: {overall_delta_pp:+.2f} pp\n\n"
        "Which segment drove this variance? How much of the delta is explained by that segment?"
    )
    return await _run_subagent(client, "segment", system, user)


async def _time_subagent(
    client: anthropic.AsyncAnthropic,
    period1: str,
    period2: str,
    r1_churned: int,
    r2_churned: int,
    r1_active: int,
    r2_active: int,
    overall_delta_pp: float,
) -> VarianceFinding:
    system = (
        "You are a data analyst specialising in temporal churn patterns. "
        "You receive summary churn statistics for two months. "
        "Your job: reason about whether the change is structural (trend) or noise. "
        "Note: data is monthly granularity only — daily breakdown is NOT available. "
        "Return ONLY a JSON object: hypothesis, evidence, delta_contribution_pct, confidence."
    )
    user = (
        f"Period {period1}: {r1_churned} churned out of {r1_active} active "
        f"= {r1_churned/r1_active*100:.2f}% if r1_active > 0 else 0%.\n"
        f"Period {period2}: {r2_churned} churned out of {r2_active} active "
        f"= {r2_churned/r2_active*100:.2f}% if r2_active > 0 else 0%.\n"
        f"Delta: {overall_delta_pp:+.2f} pp\n\n"
        "Is this variance likely structural (e.g., cohort effect, seasonality) or statistical noise? "
        "What percentage of the delta does your hypothesis explain?"
    )
    return await _run_subagent(client, "time", system, user)


async def _plan_subagent(
    client: anthropic.AsyncAnthropic,
    period1: str,
    period2: str,
    plan_data1: dict,
    plan_data2: dict,
    overall_delta_pp: float,
) -> VarianceFinding:
    system = (
        "You are a data analyst specialising in subscription plan analysis. "
        "You receive churn data broken down by subscription plan for two periods. "
        "Your job: identify whether a specific plan drove the variance. "
        "Return ONLY a JSON object: hypothesis, evidence, delta_contribution_pct, confidence."
    )
    user = (
        f"Period {period1} by plan:\n{json.dumps(plan_data1, indent=2)}\n\n"
        f"Period {period2} by plan:\n{json.dumps(plan_data2, indent=2)}\n\n"
        f"Overall churn delta: {overall_delta_pp:+.2f} pp\n\n"
        "Which plan tier drove the most variance? "
        "What percentage of the overall delta is explained by that plan?"
    )
    return await _run_subagent(client, "plan", system, user)


async def run_panel(period1: str, period2: str) -> PanelResult:
    """
    Coordinator: spin up 3 parallel subagents, synthesise results.
    Each subagent receives its context explicitly — no shared state.
    """
    calc = ChurnCalculator(DB_PATH)
    if _USE_BEDROCK:
        client = anthropic.AsyncAnthropicBedrock(
            aws_region=_BEDROCK_REGION,
            aws_profile=_AWS_PROFILE,
        )
    else:
        client = anthropic.AsyncAnthropic()

    ps1, pe1 = _parse_period(period1)
    ps2, pe2 = _parse_period(period2)

    r1 = calc.calculate(CANONICAL_KEY, ps1, pe1)
    r2 = calc.calculate(CANONICAL_KEY, ps2, pe2)
    delta_pp = (r2.churn_rate - r1.churn_rate) * 100

    # Gather context for each subagent upfront
    seg1 = _gather_segment_data(calc, period1)
    seg2 = _gather_segment_data(calc, period2)
    plan1 = _gather_plan_data(calc, period1)
    plan2 = _gather_plan_data(calc, period2)

    # Launch all 3 subagents concurrently
    findings = await asyncio.gather(
        _segment_subagent(client, period1, period2, seg1, seg2, delta_pp),
        _time_subagent(client, period1, period2,
                       r1.churned_count, r2.churned_count,
                       r1.active_at_start, r2.active_at_start, delta_pp),
        _plan_subagent(client, period1, period2, plan1, plan2, delta_pp),
    )

    # Coordinator picks winner by confidence + delta contribution
    confidence_score = {"high": 3, "medium": 2, "low": 1}
    sorted_findings = sorted(
        findings,
        key=lambda f: (confidence_score.get(f.confidence, 0), f.delta_pct),
        reverse=True,
    )

    winner = sorted_findings[0]
    winner.is_winner = True
    losers = sorted_findings[1:]

    calc.close()

    return PanelResult(
        period=period2,
        vs_period=period1,
        churn_delta=r2.churn_rate - r1.churn_rate,
        winner=winner,
        losing_theories=losers,
        summary=(
            f"Churn moved {delta_pp:+.2f} pp from {period1} to {period2} "
            f"({r1.churn_rate_pct} → {r2.churn_rate_pct}). "
            f"Best explanation: {winner.hypothesis} "
            f"(confidence: {winner.confidence}, covers ~{winner.delta_pct:.0f}% of delta). "
            f"{len(losers)} alternative theories considered and shown below."
        ),
    )


def explain_variance(period1: str, period2: str) -> dict:
    """Synchronous wrapper for the async panel."""
    result = asyncio.run(run_panel(period1, period2))
    return {
        "summary": result.summary,
        "churn_delta_pp": f"{result.churn_delta * 100:+.2f} pp",
        "winner": {
            "subagent": result.winner.subagent,
            "hypothesis": result.winner.hypothesis,
            "evidence": result.winner.evidence,
            "confidence": result.winner.confidence,
            "delta_coverage_pct": result.winner.delta_pct,
        },
        "losing_theories": [
            {
                "subagent": f.subagent,
                "hypothesis": f.hypothesis,
                "confidence": f.confidence,
            }
            for f in result.losing_theories
        ],
    }


if __name__ == "__main__":
    import sys
    p1 = sys.argv[1] if len(sys.argv) > 1 else "2024-06"
    p2 = sys.argv[2] if len(sys.argv) > 2 else "2024-07"
    result = explain_variance(p1, p2)
    print(json.dumps(result, indent=2))
