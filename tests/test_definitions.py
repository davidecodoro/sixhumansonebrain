"""
Tests for metric definitions — boundary cases and threshold completeness.

Every boundary case must have a concrete numeric threshold (no vague modifiers).
The definitions themselves are the first-class artifacts under test.
"""

import pytest
from metric_engine.definitions import (
    DEFINITIONS, ALL_BOUNDARY_CASES, CANONICAL_KEY,
    V1_LOGO, V2_GROSS_REVENUE, V3_NET_REVENUE, V4_CANONICAL,
)


class TestDefinitionCompleteness:
    def test_all_definitions_have_keys(self):
        for key, defn in DEFINITIONS.items():
            assert defn.key == key
            assert defn.version
            assert defn.name
            assert defn.owner

    def test_canonical_is_v4(self):
        assert CANONICAL_KEY == "v4_canonical"
        assert DEFINITIONS[CANONICAL_KEY].version == "v4"

    def test_no_vague_modifiers_in_thresholds(self):
        """Thresholds must not contain 'recent', 'significant', 'material', etc."""
        vague = ["recent", "significant", "material", "large", "small", "high", "low"]
        for key, defn in DEFINITIONS.items():
            for threshold_key, val in defn.thresholds.items():
                if isinstance(val, str):
                    for word in vague:
                        assert word not in val.lower(), (
                            f"{key}.thresholds[{threshold_key!r}] contains vague modifier '{word}': {val!r}"
                        )

    def test_v4_grace_period_is_concrete(self):
        gp = V4_CANONICAL.thresholds.get("grace_period_days")
        assert isinstance(gp, int), "Grace period must be an integer number of days"
        assert gp == 30

    def test_v4_partial_month_rule_is_concrete(self):
        pm = V4_CANONICAL.thresholds.get("partial_month_deferral_days")
        assert isinstance(pm, int), "Partial month threshold must be an integer"
        assert pm == 15

    def test_v4_downgrades_not_counted(self):
        assert V4_CANONICAL.thresholds["downgrade_counts"] is False

    def test_v1_has_no_grace_period(self):
        assert V1_LOGO.thresholds.get("grace_period_days") is None

    def test_v3_includes_expansion(self):
        assert V3_NET_REVENUE.thresholds.get("expansion_offsets_churn") is True

    def test_v2_uses_invoice_date(self):
        assert V2_GROSS_REVENUE.thresholds.get("uses_invoice_date") is True

    def test_four_definitions_exist(self):
        assert len(DEFINITIONS) == 4

    def test_all_have_notes(self):
        for key, defn in DEFINITIONS.items():
            assert defn.notes, f"{key} has no notes"


class TestBoundaryCases:
    def test_all_boundary_cases_have_examples(self):
        for bc in ALL_BOUNDARY_CASES:
            assert bc.example, f"Boundary case {bc.name!r} has no example"
            assert bc.name
            assert bc.description

    def test_grace_period_reactivation_v4_excludes(self):
        """A reactivation within grace period must NOT count in canonical."""
        from metric_engine.definitions import BC_GRACE_PERIOD_REACTIVATION as bc
        assert bc.counts_in_v4_canonical is False
        assert bc.counts_in_v1_logo is True  # v1 counts by request date

    def test_downgrade_only_counts_in_v3(self):
        """Downgrades should only be counted as churn in v3 (net revenue)."""
        from metric_engine.definitions import BC_DOWNGRADE_NOT_CANCELLATION as bc
        assert bc.counts_in_v3_net_revenue is True
        assert bc.counts_in_v1_logo is False
        assert bc.counts_in_v2_gross_revenue is False
        assert bc.counts_in_v4_canonical is False

    def test_timezone_off_by_one_affects_v2_not_v4(self):
        from metric_engine.definitions import BC_TIMEZONE_OFF_BY_ONE as bc
        assert bc.counts_in_v2_gross_revenue is True   # v2 doesn't normalise
        assert bc.counts_in_v4_canonical is False       # v4 normalises

    def test_partial_month_v4_defers(self):
        from metric_engine.definitions import BC_PARTIAL_MONTH_15_DAY_RULE as bc
        assert bc.counts_in_v4_canonical is False
        assert bc.counts_in_v1_logo is True

    def test_at_least_one_diverging_case(self):
        diverging = [
            bc for bc in ALL_BOUNDARY_CASES
            if len({bc.counts_in_v1_logo, bc.counts_in_v2_gross_revenue,
                    bc.counts_in_v3_net_revenue, bc.counts_in_v4_canonical}) > 1
        ]
        assert len(diverging) >= 4, "Need at least 4 diverging boundary cases to justify the reconciliation"

    def test_enterprise_expansion_masks_logo_churn(self):
        from metric_engine.definitions import BC_ENTERPRISE_EXPANSION_MASKS_CHURN as bc
        # v3 net revenue can hide logo churn due to expansion
        assert bc.counts_in_v3_net_revenue is False  # net negative = no churn shown
        assert bc.counts_in_v1_logo is True
        assert bc.counts_in_v4_canonical is True
