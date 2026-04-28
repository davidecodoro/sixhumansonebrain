"""
Versioned churn metric definitions.

Each definition is the first-class citizen of the semantic layer.
Every calculation result carries the version that produced it.
Vague modifiers are replaced with concrete thresholds (no "recent", "significant").
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BoundaryCase:
    """An explicit edge case that causes the four definitions to diverge."""
    name: str
    description: str
    counts_in_v1_logo: bool
    counts_in_v2_gross_revenue: bool
    counts_in_v3_net_revenue: bool
    counts_in_v4_canonical: bool
    example: str


@dataclass(frozen=True)
class MetricDefinition:
    version: str          # e.g. "v1"
    key: str              # e.g. "v1_logo"
    name: str
    owner: str
    short_description: str
    formula_description: str
    thresholds: dict[str, Any]
    boundary_cases: list[BoundaryCase]
    notes: str = ""


# ---------------------------------------------------------------------------
# Boundary cases shared across definitions
# ---------------------------------------------------------------------------

BC_GRACE_PERIOD_REACTIVATION = BoundaryCase(
    name="grace_period_reactivation",
    description=(
        "Customer requests cancellation on Jan 15 but reactivates on Jan 28 "
        "(before the 30-day grace period expires on Feb 14)."
    ),
    counts_in_v1_logo=True,   # v1 counts request date, Jan = churn
    counts_in_v2_gross_revenue=False,  # MRR was never lost (billing continued)
    counts_in_v3_net_revenue=False,
    counts_in_v4_canonical=False,  # Reactivation within grace → not counted
    example="customer_id=CUST-042, period=2024-01",
)

BC_DOWNGRADE_NOT_CANCELLATION = BoundaryCase(
    name="downgrade_not_cancellation",
    description=(
        "Customer reduces MRR from $10,000 to $4,000 on Jan 10 "
        "without cancelling the account."
    ),
    counts_in_v1_logo=False,   # Account still exists
    counts_in_v2_gross_revenue=False,  # Gross revenue churn = full cancellations only
    counts_in_v3_net_revenue=True,     # Net includes contraction
    counts_in_v4_canonical=False,      # Canonical: downgrades are NOT churn
    example="customer_id=CUST-107, period=2024-01",
)

BC_EFFECTIVE_DATE_STRADDLES_MONTH = BoundaryCase(
    name="effective_date_straddles_month",
    description=(
        "Customer requests cancellation on Jan 27 (3 days before period end). "
        "Billing system sets effective_churn_date = Feb 27 (end of billing period). "
        "v1 counts in January (request date). v4 counts in February (effective date)."
    ),
    counts_in_v1_logo=True,    # Uses cancellation_requested_at month
    counts_in_v2_gross_revenue=False,  # Uses invoice/effective date = Feb
    counts_in_v3_net_revenue=False,
    counts_in_v4_canonical=False,  # Partial month rule: <15 days left → next period
    example="customer_id=CUST-219, period=2024-01",
)

BC_PARTIAL_MONTH_15_DAY_RULE = BoundaryCase(
    name="partial_month_15_day_rule",
    description=(
        "Subscription ended on Jan 20 (11 days into the month). "
        "v4 canonical defers to February because <15 calendar days remained in January."
    ),
    counts_in_v1_logo=True,
    counts_in_v2_gross_revenue=True,
    counts_in_v3_net_revenue=True,
    counts_in_v4_canonical=False,  # 15-day deferral rule
    example="customer_id=CUST-301, period=2024-01",
)

BC_ENTERPRISE_EXPANSION_MASKS_CHURN = BoundaryCase(
    name="enterprise_expansion_masks_churn",
    description=(
        "Two SMB customers churn ($1,500 MRR total). One Enterprise customer "
        "expands by $30,000. v3 net revenue shows negative churn (NRR > 100%). "
        "v1 still reports 2 logos lost."
    ),
    counts_in_v1_logo=True,    # 2 churns
    counts_in_v2_gross_revenue=True,   # $1,500 MRR lost
    counts_in_v3_net_revenue=False,    # Net = negative (expansion offsets)
    counts_in_v4_canonical=True,       # 2 churns (canonical is logo-based)
    example="period=2024-06",
)

BC_TIMEZONE_OFF_BY_ONE = BoundaryCase(
    name="timezone_off_by_one",
    description=(
        "Billing system recorded effective_churn_date as Feb 1 00:00 UTC "
        "but the customer is US/Eastern (UTC-5), making the actual date Jan 31. "
        "Affects ~3% of records (known data quality issue)."
    ),
    counts_in_v1_logo=False,   # v1 uses cancellation_requested_at (not affected)
    counts_in_v2_gross_revenue=True,   # v2 uses effective date = off by 1 day
    counts_in_v3_net_revenue=True,
    counts_in_v4_canonical=False,      # v4 normalises to US/Eastern before comparison
    example="subscription_id=SUB-timezone-noise, period=2024-01/2024-02",
)

ALL_BOUNDARY_CASES = [
    BC_GRACE_PERIOD_REACTIVATION,
    BC_DOWNGRADE_NOT_CANCELLATION,
    BC_EFFECTIVE_DATE_STRADDLES_MONTH,
    BC_PARTIAL_MONTH_15_DAY_RULE,
    BC_ENTERPRISE_EXPANSION_MASKS_CHURN,
    BC_TIMEZONE_OFF_BY_ONE,
]


# ---------------------------------------------------------------------------
# The four definitions
# ---------------------------------------------------------------------------

V1_LOGO = MetricDefinition(
    version="v1",
    key="v1_logo",
    name="Logo Churn Rate",
    owner="VP Sales / Customer Success",
    short_description="Percentage of customer accounts that cancelled in the period.",
    formula_description=(
        "customers_with_cancellation_requested_in_period "
        "/ customers_active_at_period_start"
    ),
    thresholds={
        "period_boundary": "cancellation_requested_at falls within [period_start, period_end)",
        "active_at_start": "subscription start_date <= period_start AND (end_date IS NULL OR end_date > period_start)",
        "grace_period_days": None,   # v1 ignores grace period
        "downgrade_counts": False,
        "reactivation_within_grace_counts_as_churn": True,
        "timezone_normalisation": "none",
        "partial_month_deferral_days": None,
    },
    boundary_cases=ALL_BOUNDARY_CASES,
    notes=(
        "Used by CS team since 2019. Counts by request date, not effective date. "
        "Over-counts churn in months with many short-notice cancellations that later reactivate. "
        "Does not penalise revenue losses from downgrades."
    ),
)

V2_GROSS_REVENUE = MetricDefinition(
    version="v2",
    key="v2_gross_revenue",
    name="Gross Revenue Churn Rate",
    owner="Finance / CFO",
    short_description="Percentage of MRR lost to full cancellations (not downgrades).",
    formula_description=(
        "mrr_lost_to_full_cancellations_in_period "
        "/ mrr_at_period_start"
    ),
    thresholds={
        "period_boundary": "effective_churn_date falls within [period_start, period_end)",
        "active_at_start": "subscription start_date <= period_start AND (end_date IS NULL OR end_date > period_start)",
        "grace_period_days": None,
        "downgrade_counts": False,   # Finance separates churn from contraction
        "reactivation_within_grace_counts_as_churn": True,
        "timezone_normalisation": "none",   # Does NOT normalise → affected by timezone noise
        "partial_month_deferral_days": None,
        "uses_invoice_date": True,    # Uses billing effective date, not request date
    },
    boundary_cases=ALL_BOUNDARY_CASES,
    notes=(
        "Finance definition used for board reporting. MRR-weighted so one big cancellation "
        "dominates. Sensitive to timezone off-by-one errors in billing system. "
        "Cannot go below 0% (unlike NRR). Does not reflect expansion."
    ),
)

V3_NET_REVENUE = MetricDefinition(
    version="v3",
    key="v3_net_revenue",
    name="Net Revenue Retention (inverted as churn)",
    owner="Legacy Analyst Dashboard (2021 build)",
    short_description=(
        "Revenue-weighted churn including expansion and contraction. "
        "Can be negative (net growth). Reported as 1 - NRR."
    ),
    formula_description=(
        "1 - ((mrr_at_period_end - mrr_at_period_start_from_same_cohort) "
        "/ mrr_at_period_start_from_same_cohort)"
        "\nEquivalent to: (cancellation_mrr + contraction_mrr - expansion_mrr) / mrr_at_start"
    ),
    thresholds={
        "period_boundary": "event_date falls within [period_start, period_end)",
        "active_at_start": "subscription start_date <= period_start AND (end_date IS NULL OR end_date > period_start)",
        "grace_period_days": None,
        "downgrade_counts": True,    # Contractions are included
        "expansion_offsets_churn": True,  # Expansion reduces net churn
        "reactivation_within_grace_counts_as_churn": True,
        "timezone_normalisation": "none",
        "partial_month_deferral_days": None,
        "excludes_new_mrr": True,    # New logos not included in cohort
    },
    boundary_cases=ALL_BOUNDARY_CASES,
    notes=(
        "Dashboard built by previous analyst in 2021. Conflates churn signal with "
        "expansion, masking logo losses in good expansion months. "
        "A 10% expansion from one Enterprise customer can hide 5 SMB churns. "
        "Includes duplicate events from retry storm (known bug, not yet fixed)."
    ),
)

V4_CANONICAL = MetricDefinition(
    version="v4",
    key="v4_canonical",
    name="Adjusted Logo Churn Rate (Canonical)",
    owner="Canonical — adopted 2024-Q1 by VP Analytics",
    short_description=(
        "Logo-based churn with 30-day grace period, timezone normalisation, "
        "and 15-day partial-month deferral. The one number everyone defends."
    ),
    formula_description=(
        "customers_effectively_churned_after_30d_grace_in_period "
        "/ customers_active_at_period_start"
    ),
    thresholds={
        "period_boundary": (
            "effective_churn_date (= cancellation_requested_at + 30 calendar days) "
            "falls within [period_start, period_end)"
        ),
        "active_at_start": "subscription start_date <= period_start AND (end_date IS NULL OR end_date > period_start)",
        "grace_period_days": 30,
        "downgrade_counts": False,
        "reactivation_within_grace_counts_as_churn": False,
        "timezone_normalisation": "US/Eastern (UTC-5 standard, UTC-4 DST)",
        "partial_month_deferral_days": 15,
        "deduplication": "is_duplicate = false",
        "definition_version_tag": "v4",
    },
    boundary_cases=ALL_BOUNDARY_CASES,
    notes=(
        "Canonical definition. Resolves all known divergence sources:\n"
        "1. Grace period: cancellation_requested_at + 30 calendar days = effective date\n"
        "2. Reactivation within 30 days: NOT counted as churn\n"
        "3. Downgrades: NOT counted (tracked separately as contraction rate)\n"
        "4. Timezone: all timestamps normalised to US/Eastern before date comparison\n"
        "5. Partial month: if effective_churn_date falls within first 15 calendar days "
        "of a month, churn is attributed to that month; otherwise deferred to next month\n"
        "6. Deduplication: is_duplicate = false filter applied\n"
        "Supersedes v1 (logo), v2 (gross revenue), v3 (net revenue) for all official reporting."
    ),
)

DEFINITIONS: dict[str, MetricDefinition] = {
    "v1_logo": V1_LOGO,
    "v2_gross_revenue": V2_GROSS_REVENUE,
    "v3_net_revenue": V3_NET_REVENUE,
    "v4_canonical": V4_CANONICAL,
}

CANONICAL_KEY = "v4_canonical"
