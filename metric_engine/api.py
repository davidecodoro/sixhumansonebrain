"""FastAPI metric engine — every result is tagged with definition_version."""

from __future__ import annotations
import os
from contextlib import asynccontextmanager
from dotenv import load_dotenv
load_dotenv()
from datetime import date, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from metric_engine.calculator import ChurnCalculator
from metric_engine.definitions import DEFINITIONS, ALL_BOUNDARY_CASES, CANONICAL_KEY
from metric_engine.models import ChurnResult, ReconciliationRow, ReconciliationTable

DB_PATH = os.getenv("DB_PATH", "data/churn.duckdb")

_calculator: ChurnCalculator | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _calculator
    _calculator = ChurnCalculator(DB_PATH)
    yield
    if _calculator:
        _calculator.close()


app = FastAPI(
    title="One Metric API",
    description="Versioned SaaS churn rate engine. Every result carries definition_version.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _calc() -> ChurnCalculator:
    if _calculator is None:
        raise HTTPException(503, "Calculator not ready")
    return _calculator


def _parse_period(period: str) -> tuple[date, date]:
    """Accept 'YYYY-MM' and return (first_day, last_day)."""
    try:
        y, m = map(int, period.split("-"))
        start = date(y, m, 1)
        if m == 12:
            end = date(y + 1, 1, 1) - timedelta(days=1)
        else:
            end = date(y, m + 1, 1) - timedelta(days=1)
        return start, end
    except Exception:
        raise HTTPException(400, f"period must be YYYY-MM, got: {period!r}")


# ------------------------------------------------------------------
# Response models
# ------------------------------------------------------------------

class ChurnResponse(BaseModel):
    definition_key: str
    definition_version: str
    definition_name: str
    period: str
    churn_rate: float
    churn_rate_pct: str
    churned_count: int
    active_at_start: int
    mrr_churned: float
    mrr_at_start: float
    filters_applied: dict[str, Any]
    calculation_steps: list[str]
    boundary_cases_applied: list[str]


class DefinitionResponse(BaseModel):
    key: str
    version: str
    name: str
    owner: str
    short_description: str
    formula_description: str
    thresholds: dict[str, Any]
    notes: str


class ReconciliationResponse(BaseModel):
    period: str
    summary: dict[str, str]
    rows: list[dict]


class TimeSeriesResponse(BaseModel):
    definition_key: str
    periods: list[str]
    churn_rates: list[float]
    churned_counts: list[int]
    active_counts: list[int]


def _to_response(r: ChurnResult, period: str) -> ChurnResponse:
    return ChurnResponse(
        definition_key=r.definition_key,
        definition_version=r.definition_version,
        definition_name=r.definition_name,
        period=period,
        churn_rate=r.churn_rate,
        churn_rate_pct=r.churn_rate_pct,
        churned_count=r.churned_count,
        active_at_start=r.active_at_start,
        mrr_churned=r.mrr_churned,
        mrr_at_start=r.mrr_at_start,
        filters_applied=r.filters_applied,
        calculation_steps=r.calculation_steps,
        boundary_cases_applied=r.boundary_cases_applied,
    )


# ------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok", "db": DB_PATH}


@app.get("/definitions", response_model=list[DefinitionResponse])
def list_definitions():
    return [
        DefinitionResponse(
            key=d.key,
            version=d.version,
            name=d.name,
            owner=d.owner,
            short_description=d.short_description,
            formula_description=d.formula_description,
            thresholds=d.thresholds,
            notes=d.notes,
        )
        for d in DEFINITIONS.values()
    ]


@app.get("/definitions/{key}", response_model=DefinitionResponse)
def get_definition(key: str):
    if key not in DEFINITIONS:
        raise HTTPException(404, f"Definition not found: {key}")
    d = DEFINITIONS[key]
    return DefinitionResponse(
        key=d.key, version=d.version, name=d.name, owner=d.owner,
        short_description=d.short_description,
        formula_description=d.formula_description,
        thresholds=d.thresholds, notes=d.notes,
    )


@app.get("/metric/churn", response_model=ChurnResponse)
def get_churn(
    period: str = Query(..., description="YYYY-MM"),
    definition: str = Query(CANONICAL_KEY, description="Definition key"),
    segment: str | None = Query(None),
    industry: str | None = Query(None),
):
    if definition not in DEFINITIONS:
        raise HTTPException(400, f"Unknown definition: {definition}")
    ps, pe = _parse_period(period)
    result = _calc().calculate(definition, ps, pe, segment=segment, industry=industry)
    return _to_response(result, period)


@app.get("/metric/reconciliation", response_model=ReconciliationResponse)
def get_reconciliation(
    period: str = Query(..., description="YYYY-MM"),
    segment: str | None = Query(None),
):
    ps, pe = _parse_period(period)
    calc = _calc()

    results = {}
    for key in DEFINITIONS:
        results[key] = calc.calculate(key, ps, pe, segment=segment)

    summary = {key: r.churn_rate_pct for key, r in results.items()}

    rows = []
    for bc in ALL_BOUNDARY_CASES:
        rows.append({
            "edge_case": bc.name,
            "description": bc.description,
            "v1_logo": "counted" if bc.counts_in_v1_logo else "not counted",
            "v2_gross_revenue": "counted" if bc.counts_in_v2_gross_revenue else "not counted",
            "v3_net_revenue": "counted" if bc.counts_in_v3_net_revenue else "not counted",
            "v4_canonical": "counted" if bc.counts_in_v4_canonical else "not counted",
            "diverges": not all([
                bc.counts_in_v1_logo == bc.counts_in_v2_gross_revenue,
                bc.counts_in_v2_gross_revenue == bc.counts_in_v3_net_revenue,
                bc.counts_in_v3_net_revenue == bc.counts_in_v4_canonical,
            ]),
        })

    return ReconciliationResponse(period=period, summary=summary, rows=rows)


@app.get("/metric/timeseries", response_model=TimeSeriesResponse)
def get_timeseries(
    definition: str = Query(CANONICAL_KEY),
    start: str = Query("2024-01"),
    end: str = Query("2024-12"),
    segment: str | None = Query(None),
):
    if definition not in DEFINITIONS:
        raise HTTPException(400, f"Unknown definition: {definition}")
    ts = _calc().timeseries(definition, start, end, segment=segment)
    return TimeSeriesResponse(
        definition_key=definition,
        periods=[p.period for p in ts.points],
        churn_rates=[p.churn_rate for p in ts.points],
        churned_counts=[p.churned_count for p in ts.points],
        active_counts=[p.active_at_start for p in ts.points],
    )


try:
    from metric_engine.nl_routes import router as nl_router
    app.include_router(nl_router)
except Exception:
    pass  # NL routes optional if anthropic SDK not installed


@app.get("/metric/compare", response_model=dict)
def compare_all_definitions(
    period: str = Query(..., description="YYYY-MM"),
    segment: str | None = Query(None),
):
    """Return all 4 definitions side-by-side for a period — the panel's entry point."""
    ps, pe = _parse_period(period)
    calc = _calc()
    out = {}
    for key in DEFINITIONS:
        r = calc.calculate(key, ps, pe, segment=segment)
        out[key] = {
            "version": r.definition_version,
            "name": r.definition_name,
            "churn_rate": r.churn_rate,
            "churn_rate_pct": r.churn_rate_pct,
            "churned_count": r.churned_count,
            "active_at_start": r.active_at_start,
            "mrr_churned": r.mrr_churned,
            "mrr_at_start": r.mrr_at_start,
        }
    return {"period": period, "definitions": out}
