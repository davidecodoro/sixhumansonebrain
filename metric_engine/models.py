from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass
class ChurnResult:
    definition_key: str
    definition_version: str
    definition_name: str
    period_start: date
    period_end: date
    churn_rate: float             # 0.0 – 1.0
    churned_count: int            # logo count (or None for revenue-based)
    active_at_start: int          # denominator
    mrr_churned: float            # always populated
    mrr_at_start: float
    filters_applied: dict[str, Any]
    calculation_steps: list[str]  # human-readable audit trail
    boundary_cases_applied: list[str]  # which BCs affected this period

    @property
    def churn_rate_pct(self) -> str:
        return f"{self.churn_rate * 100:.2f}%"


@dataclass
class ReconciliationRow:
    edge_case: str
    description: str
    v1_logo: str
    v2_gross_revenue: str
    v3_net_revenue: str
    v4_canonical: str
    diverges: bool


@dataclass
class ReconciliationTable:
    period: str
    rows: list[ReconciliationRow]
    summary: dict[str, str]   # definition_key -> churn_rate_pct


@dataclass
class TimeSeriesPoint:
    period: str
    churn_rate: float
    churned_count: int
    active_at_start: int
    mrr_churned: float


@dataclass
class TimeSeriesResult:
    definition_key: str
    points: list[TimeSeriesPoint]


@dataclass
class VarianceFinding:
    subagent: str     # "segment" | "time" | "plan"
    hypothesis: str
    evidence: str
    delta_pct: float
    confidence: str   # "high" | "medium" | "low"
    is_winner: bool


@dataclass
class PanelResult:
    period: str
    vs_period: str
    churn_delta: float
    winner: VarianceFinding
    losing_theories: list[VarianceFinding]
    summary: str
