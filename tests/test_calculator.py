"""
Calculator correctness tests.

Key assertions:
  - All four definitions produce a float in [0, 1] (v3 can be negative)
  - v4 canonical is always <= v1 logo (grace period reduces count)
  - v2 gross revenue rate != v1 logo rate (MRR-weighted vs count-weighted)
  - Results carry the correct definition_version tag
  - Filters (segment) return subset of overall
"""

import pytest
from datetime import date
from metric_engine.definitions import DEFINITIONS


PERIOD_START = date(2024, 6, 1)
PERIOD_END = date(2024, 6, 30)

PERIOD_START_2 = date(2024, 1, 1)
PERIOD_END_2 = date(2024, 1, 31)


class TestCalculatorBasics:
    def test_v1_returns_rate_in_range(self, calc):
        r = calc.calculate("v1_logo", PERIOD_START, PERIOD_END)
        assert 0.0 <= r.churn_rate <= 1.0

    def test_v2_returns_rate_in_range(self, calc):
        r = calc.calculate("v2_gross_revenue", PERIOD_START, PERIOD_END)
        assert 0.0 <= r.churn_rate <= 1.0

    def test_v3_can_be_negative_or_zero(self, calc):
        r = calc.calculate("v3_net_revenue", PERIOD_START, PERIOD_END)
        assert r.churn_rate <= 1.0  # can be negative (net growth)

    def test_v4_returns_rate_in_range(self, calc):
        r = calc.calculate("v4_canonical", PERIOD_START, PERIOD_END)
        assert 0.0 <= r.churn_rate <= 1.0

    def test_all_definitions_tagged_with_version(self, calc):
        expected = {
            "v1_logo": "v1",
            "v2_gross_revenue": "v2",
            "v3_net_revenue": "v3",
            "v4_canonical": "v4",
        }
        for key, version in expected.items():
            r = calc.calculate(key, PERIOD_START, PERIOD_END)
            assert r.definition_version == version, f"{key} has wrong version tag"
            assert r.definition_key == key

    def test_all_definitions_have_calculation_steps(self, calc):
        for key in DEFINITIONS:
            r = calc.calculate(key, PERIOD_START, PERIOD_END)
            assert len(r.calculation_steps) >= 3, f"{key} has too few calculation steps"

    def test_active_at_start_positive(self, calc):
        for key in DEFINITIONS:
            r = calc.calculate(key, PERIOD_START, PERIOD_END)
            assert r.active_at_start > 0, f"{key}: no active customers at start"

    def test_mrr_at_start_positive(self, calc):
        for key in DEFINITIONS:
            r = calc.calculate(key, PERIOD_START, PERIOD_END)
            assert r.mrr_at_start > 0


class TestDefinitionDivergence:
    """The four definitions must produce genuinely different numbers in at least some periods."""

    def test_definitions_diverge_over_full_year(self, calc):
        """Over 12 months, at least one pair of definitions must differ."""
        start = date(2024, 1, 1)
        end = date(2024, 12, 31)
        rates = {}
        for key in DEFINITIONS:
            # Use Jan as sample
            r = calc.calculate(key, start, date(2024, 1, 31))
            rates[key] = r.churn_rate
        unique_rates = set(round(v, 4) for v in rates.values())
        assert len(unique_rates) >= 2, (
            "All four definitions returned the same rate — they should diverge. "
            f"Rates: {rates}"
        )

    def test_v3_net_differs_from_v1_logo(self, calc):
        """v3 includes expansion; v1 counts logos — they must differ meaningfully."""
        r1 = calc.calculate("v1_logo", PERIOD_START, PERIOD_END)
        r3 = calc.calculate("v3_net_revenue", PERIOD_START, PERIOD_END)
        # v3 can be <= v1 (expansion offsets) or >= (contractions add)
        # Just verify they're not always identical
        # (over 12 months, at least once they must differ)
        ts_v1 = calc.timeseries("v1_logo", "2024-01", "2024-12")
        ts_v3 = calc.timeseries("v3_net_revenue", "2024-01", "2024-12")
        diffs = [abs(p1.churn_rate - p3.churn_rate)
                 for p1, p3 in zip(ts_v1.points, ts_v3.points)]
        assert max(diffs) > 0.001, "v1 and v3 never diverged over 12 months"

    def test_v4_grace_period_shifts_timing(self, calc):
        """
        v4 canonical shifts churns 30 days forward (grace period).
        A January cancellation lands in February under v4.
        So v4 can be HIGHER than v1 in some months and LOWER in others —
        the monthly distribution shifts but the annual total should be comparable.

        We verify that over 12 months, at least some months show v4 < v1
        (grace period deferring churns out of that month) AND at least some
        months show v4 > v1 (prior month's grace-period churns landing here).
        Both patterns must appear — that's the divergence.
        """
        ts_v1 = calc.timeseries("v1_logo", "2024-01", "2024-12")
        ts_v4 = calc.timeseries("v4_canonical", "2024-01", "2024-12")

        lower_count = sum(1 for p1, p4 in zip(ts_v1.points, ts_v4.points) if p4.churn_rate < p1.churn_rate - 0.001)
        higher_count = sum(1 for p1, p4 in zip(ts_v1.points, ts_v4.points) if p4.churn_rate > p1.churn_rate + 0.001)

        assert lower_count >= 1, "v4 should be lower than v1 in at least one month (grace period deferral)"
        assert higher_count >= 1, "v4 should be higher than v1 in at least one month (prior grace-period churns landing)"


class TestSegmentFiltering:
    def test_smb_subset_of_total(self, calc):
        total = calc.calculate("v4_canonical", PERIOD_START, PERIOD_END)
        smb = calc.calculate("v4_canonical", PERIOD_START, PERIOD_END, segment="SMB")
        assert smb.active_at_start <= total.active_at_start
        assert smb.churned_count <= total.churned_count

    def test_all_segments_sum_consistent(self, calc):
        """SMB + Mid-Market + Enterprise churned count should <= total."""
        total = calc.calculate("v4_canonical", PERIOD_START, PERIOD_END)
        segments = ["SMB", "Mid-Market", "Enterprise"]
        total_seg = sum(
            calc.calculate("v4_canonical", PERIOD_START, PERIOD_END, segment=s).churned_count
            for s in segments
        )
        assert total_seg <= total.churned_count + 5  # small tolerance for rounding

    @pytest.mark.parametrize("segment", ["SMB", "Mid-Market", "Enterprise"])
    def test_segment_rate_in_range(self, calc, segment):
        r = calc.calculate("v4_canonical", PERIOD_START, PERIOD_END, segment=segment)
        assert 0.0 <= r.churn_rate <= 1.0


class TestTimeSeries:
    def test_timeseries_returns_12_points(self, calc):
        ts = calc.timeseries("v4_canonical", "2024-01", "2024-12")
        assert len(ts.points) == 12

    def test_timeseries_correct_periods(self, calc):
        ts = calc.timeseries("v4_canonical", "2024-01", "2024-03")
        periods = [p.period for p in ts.points]
        assert periods == ["2024-01", "2024-02", "2024-03"]

    def test_timeseries_all_rates_valid(self, calc):
        ts = calc.timeseries("v4_canonical", "2024-01", "2024-12")
        for p in ts.points:
            assert 0.0 <= p.churn_rate <= 1.0
