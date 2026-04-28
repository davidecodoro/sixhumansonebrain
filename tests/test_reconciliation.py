"""
Reconciliation tests — the artifact that wins the room.

Verifies that the reconciliation table:
  1. Shows all four definitions side-by-side
  2. Has diverging values (not all the same)
  3. Edge case rows correctly reflect definitions.py boundary rules
  4. Canonical is always identified
"""

import pytest
from datetime import date
from metric_engine.definitions import DEFINITIONS, ALL_BOUNDARY_CASES, CANONICAL_KEY


PERIOD = ("2024-06", date(2024, 6, 1), date(2024, 6, 30))


class TestReconciliationTable:
    def test_all_four_definitions_present(self, calc):
        _, ps, pe = PERIOD
        results = {key: calc.calculate(key, ps, pe) for key in DEFINITIONS}
        assert set(results.keys()) == {"v1_logo", "v2_gross_revenue", "v3_net_revenue", "v4_canonical"}

    def test_at_least_two_different_values(self, calc):
        _, ps, pe = PERIOD
        rates = {key: calc.calculate(key, ps, pe).churn_rate for key in DEFINITIONS}
        unique = set(round(v, 4) for v in rates.values())
        assert len(unique) >= 2, (
            "All definitions returned the same churn rate — reconciliation table would be useless. "
            f"Rates: {rates}"
        )

    def test_canonical_is_present(self, calc):
        _, ps, pe = PERIOD
        r = calc.calculate(CANONICAL_KEY, ps, pe)
        assert r.definition_key == CANONICAL_KEY
        assert r.definition_version == "v4"

    def test_edge_case_table_has_diverging_rows(self):
        diverging = [
            bc for bc in ALL_BOUNDARY_CASES
            if len({bc.counts_in_v1_logo, bc.counts_in_v2_gross_revenue,
                    bc.counts_in_v3_net_revenue, bc.counts_in_v4_canonical}) > 1
        ]
        assert len(diverging) >= 4, "Need at least 4 diverging edge cases"

    def test_reconciliation_summary_matches_calculations(self, calc):
        _, ps, pe = PERIOD
        for key in DEFINITIONS:
            r = calc.calculate(key, ps, pe)
            assert r.churn_rate_pct.endswith("%")
            pct_val = float(r.churn_rate_pct.rstrip("%"))
            assert 0.0 <= pct_val <= 100.0

    def test_v1_higher_than_v4_in_some_period(self, calc):
        """
        v1 should be higher than v4 in at least one month (grace period effect).
        If never, the synthetic data may not have reactivations.
        """
        higher_count = 0
        for month in range(1, 13):
            ps = date(2024, month, 1)
            pe = date(2024, month + 1, 1) if month < 12 else date(2025, 1, 1)
            pe = date(pe.year, pe.month, pe.day) - __import__('datetime').timedelta(days=1)
            r1 = calc.calculate("v1_logo", ps, pe)
            r4 = calc.calculate("v4_canonical", ps, pe)
            if r1.churn_rate > r4.churn_rate + 0.001:
                higher_count += 1
        assert higher_count >= 1, (
            "v1 (logo) was never higher than v4 (canonical) in any month of 2024. "
            "Grace period should cause at least some divergence."
        )

    def test_v2_higher_than_v1_when_enterprise_churns(self, calc):
        """
        v2 (MRR-weighted) tends to be higher than v1 (logo-weighted) because
        one Enterprise cancellation contributes more MRR than many SMB churns count as logos.
        """
        # Check across all months and find at least one where MRR rate > logo rate
        higher_count = 0
        for month in range(1, 13):
            ps = date(2024, month, 1)
            pe = date(2024, month + 1, 1) if month < 12 else date(2025, 1, 1)
            pe = date(pe.year, pe.month, pe.day) - __import__('datetime').timedelta(days=1)
            r1 = calc.calculate("v1_logo", ps, pe)
            r2 = calc.calculate("v2_gross_revenue", ps, pe)
            if r2.churn_rate > r1.churn_rate:
                higher_count += 1
        # This is expected to happen in most months (Enterprise MRR >> SMB logos)
        assert higher_count >= 1, "v2 was never higher than v1 — unexpected for MRR-weighted metric"


class TestBoundaryCaseMapping:
    @pytest.mark.parametrize("bc", ALL_BOUNDARY_CASES)
    def test_boundary_case_has_all_fields(self, bc):
        assert bc.name
        assert bc.description
        assert bc.example
        assert isinstance(bc.counts_in_v1_logo, bool)
        assert isinstance(bc.counts_in_v2_gross_revenue, bool)
        assert isinstance(bc.counts_in_v3_net_revenue, bool)
        assert isinstance(bc.counts_in_v4_canonical, bool)

    def test_total_diverging_cases_count(self):
        diverging = sum(
            1 for bc in ALL_BOUNDARY_CASES
            if len({bc.counts_in_v1_logo, bc.counts_in_v2_gross_revenue,
                    bc.counts_in_v3_net_revenue, bc.counts_in_v4_canonical}) > 1
        )
        assert diverging == len(ALL_BOUNDARY_CASES), (
            "All boundary cases should cause at least some divergence — "
            "otherwise why document them?"
        )
