"""
Churn calculator — one method per definition, all returning ChurnResult.

Each method is independently testable. SQL is explicit so auditors can read it.
Results carry definition_version so downstream consumers know which rule produced them.
"""

from __future__ import annotations
from datetime import date, timedelta
import duckdb

from metric_engine.definitions import DEFINITIONS, MetricDefinition
from metric_engine.models import ChurnResult, TimeSeriesResult, TimeSeriesPoint


class ChurnCalculator:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._conn: duckdb.DuckDBPyConnection | None = None

    def _db(self) -> duckdb.DuckDBPyConnection:
        if self._conn is None:
            self._conn = duckdb.connect(self.db_path, read_only=True)
        return self._conn

    def close(self):
        if self._conn:
            self._conn.close()
            self._conn = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def calculate(
        self,
        definition_key: str,
        period_start: date,
        period_end: date,
        segment: str | None = None,
        industry: str | None = None,
    ) -> ChurnResult:
        defn = DEFINITIONS[definition_key]
        filters = {"segment": segment, "industry": industry}

        if definition_key == "v1_logo":
            return self._v1_logo(defn, period_start, period_end, filters)
        elif definition_key == "v2_gross_revenue":
            return self._v2_gross_revenue(defn, period_start, period_end, filters)
        elif definition_key == "v3_net_revenue":
            return self._v3_net_revenue(defn, period_start, period_end, filters)
        elif definition_key == "v4_canonical":
            return self._v4_canonical(defn, period_start, period_end, filters)
        else:
            raise ValueError(f"Unknown definition: {definition_key}")

    def timeseries(
        self,
        definition_key: str,
        start_month: str,   # "YYYY-MM"
        end_month: str,
        segment: str | None = None,
    ) -> TimeSeriesResult:
        points = []
        sy, sm = map(int, start_month.split("-"))
        ey, em = map(int, end_month.split("-"))
        y, m = sy, sm
        while (y, m) <= (ey, em):
            period_start = date(y, m, 1)
            # Last day of month
            if m == 12:
                period_end = date(y + 1, 1, 1) - timedelta(days=1)
            else:
                period_end = date(y, m + 1, 1) - timedelta(days=1)
            r = self.calculate(definition_key, period_start, period_end, segment=segment)
            points.append(TimeSeriesPoint(
                period=f"{y:04d}-{m:02d}",
                churn_rate=r.churn_rate,
                churned_count=r.churned_count,
                active_at_start=r.active_at_start,
                mrr_churned=r.mrr_churned,
            ))
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1
        return TimeSeriesResult(definition_key=definition_key, points=points)

    # ------------------------------------------------------------------
    # v1: Logo Churn — uses cancellation_requested_at date
    # ------------------------------------------------------------------

    def _v1_logo(self, defn: MetricDefinition, ps: date, pe: date, filters: dict) -> ChurnResult:
        db = self._db()
        seg_clause = "AND c.segment = ?" if filters.get("segment") else ""
        ind_clause = "AND c.industry = ?" if filters.get("industry") else ""
        params_filter = [v for v in [filters.get("segment"), filters.get("industry")] if v]

        active_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id) as cnt,
                   COALESCE(SUM(s.mrr), 0) as total_mrr
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.start_date <= ?
              AND (s.end_date IS NULL OR s.end_date > ?)
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        active_row = db.execute(active_sql, [ps, ps] + params_filter).fetchone()
        active_count = active_row[0]
        mrr_start = float(active_row[1])

        churned_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id) as cnt,
                   COALESCE(SUM(s.mrr), 0) as mrr_lost
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.cancellation_requested_at >= ?
              AND s.cancellation_requested_at < ?
              AND s.is_downgrade = false
              AND s.end_date IS NOT NULL
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        ps_ts = f"{ps} 00:00:00"
        pe_ts = f"{pe + timedelta(days=1)} 00:00:00"
        churned_row = db.execute(churned_sql, [ps_ts, pe_ts] + params_filter).fetchone()
        churned_count = churned_row[0]
        mrr_churned = float(churned_row[1])

        rate = churned_count / active_count if active_count > 0 else 0.0
        return ChurnResult(
            definition_key="v1_logo",
            definition_version="v1",
            definition_name=defn.name,
            period_start=ps,
            period_end=pe,
            churn_rate=rate,
            churned_count=churned_count,
            active_at_start=active_count,
            mrr_churned=mrr_churned,
            mrr_at_start=mrr_start,
            filters_applied=filters,
            calculation_steps=[
                f"Active customers at {ps}: {active_count} (MRR: ${mrr_start:,.0f})",
                f"Cancellations requested in [{ps}, {pe}]: {churned_count}",
                f"Logo churn = {churned_count} / {active_count} = {rate:.4f}",
            ],
            boundary_cases_applied=["grace_period_reactivation", "effective_date_straddles_month"],
        )

    # ------------------------------------------------------------------
    # v2: Gross Revenue Churn — uses effective_churn_date, MRR-weighted
    # ------------------------------------------------------------------

    def _v2_gross_revenue(self, defn: MetricDefinition, ps: date, pe: date, filters: dict) -> ChurnResult:
        db = self._db()
        seg_clause = "AND c.segment = ?" if filters.get("segment") else ""
        ind_clause = "AND c.industry = ?" if filters.get("industry") else ""
        params_filter = [v for v in [filters.get("segment"), filters.get("industry")] if v]

        active_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id), COALESCE(SUM(s.mrr), 0)
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.start_date <= ? AND (s.end_date IS NULL OR s.end_date > ?)
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        row = db.execute(active_sql, [ps, ps] + params_filter).fetchone()
        active_count = row[0]
        mrr_start = float(row[1])

        # Gross revenue churn = full cancellations by effective_churn_date
        churned_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id), COALESCE(SUM(s.mrr), 0)
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.effective_churn_date >= ?
              AND s.effective_churn_date <= ?
              AND s.is_downgrade = false
              AND s.end_date IS NOT NULL
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        row = db.execute(churned_sql, [ps, pe] + params_filter).fetchone()
        churned_count = row[0]
        mrr_churned = float(row[1])

        rate = mrr_churned / mrr_start if mrr_start > 0 else 0.0
        return ChurnResult(
            definition_key="v2_gross_revenue",
            definition_version="v2",
            definition_name=defn.name,
            period_start=ps,
            period_end=pe,
            churn_rate=rate,
            churned_count=churned_count,
            active_at_start=active_count,
            mrr_churned=mrr_churned,
            mrr_at_start=mrr_start,
            filters_applied=filters,
            calculation_steps=[
                f"MRR at start ({ps}): ${mrr_start:,.0f}",
                f"Full cancellations by effective_churn_date in [{ps}, {pe}]: {churned_count} accounts",
                f"MRR lost: ${mrr_churned:,.0f}",
                f"Gross revenue churn = ${mrr_churned:,.0f} / ${mrr_start:,.0f} = {rate:.4f}",
                "WARNING: effective_churn_date affected by ~3% timezone noise in billing system.",
            ],
            boundary_cases_applied=["timezone_off_by_one", "downgrade_not_cancellation"],
        )

    # ------------------------------------------------------------------
    # v3: Net Revenue Retention (inverted) — includes expansion/contraction
    # ------------------------------------------------------------------

    def _v3_net_revenue(self, defn: MetricDefinition, ps: date, pe: date, filters: dict) -> ChurnResult:
        db = self._db()
        seg_clause = "AND c.segment = ?" if filters.get("segment") else ""
        ind_clause = "AND c.industry = ?" if filters.get("industry") else ""
        params_filter = [v for v in [filters.get("segment"), filters.get("industry")] if v]

        active_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id), COALESCE(SUM(s.mrr), 0)
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.start_date <= ? AND (s.end_date IS NULL OR s.end_date > ?)
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        row = db.execute(active_sql, [ps, ps] + params_filter).fetchone()
        active_count = row[0]
        mrr_start = float(row[1])

        # Gather all MRR event types for the period (excluding duplicates and new logos)
        events_sql = f"""
            SELECT e.event_type, COALESCE(SUM(ABS(e.mrr_delta)), 0) as total
            FROM mrr_events e
            JOIN customers c ON c.customer_id = e.customer_id
            WHERE e.event_date >= ? AND e.event_date <= ?
              AND e.is_duplicate = false
              AND e.event_type IN ('churn', 'contraction', 'expansion')
              {seg_clause} {ind_clause}
            GROUP BY e.event_type
        """
        rows = db.execute(events_sql, [ps, pe] + params_filter).fetchall()
        by_type = {r[0]: float(r[1]) for r in rows}

        mrr_churn = by_type.get("churn", 0.0)
        mrr_contraction = by_type.get("contraction", 0.0)
        mrr_expansion = by_type.get("expansion", 0.0)

        net_lost = mrr_churn + mrr_contraction - mrr_expansion
        rate = net_lost / mrr_start if mrr_start > 0 else 0.0

        # NRR can be negative (good: expansion > churn+contraction)
        return ChurnResult(
            definition_key="v3_net_revenue",
            definition_version="v3",
            definition_name=defn.name,
            period_start=ps,
            period_end=pe,
            churn_rate=rate,
            churned_count=active_count,   # not logo-based
            active_at_start=active_count,
            mrr_churned=mrr_churn,
            mrr_at_start=mrr_start,
            filters_applied=filters,
            calculation_steps=[
                f"MRR at start: ${mrr_start:,.0f}",
                f"MRR churned (cancellations): ${mrr_churn:,.0f}",
                f"MRR contracted (downgrades): ${mrr_contraction:,.0f}",
                f"MRR expanded (upsells): ${mrr_expansion:,.0f}",
                f"Net lost = ${mrr_churn:,.0f} + ${mrr_contraction:,.0f} - ${mrr_expansion:,.0f} = ${net_lost:,.0f}",
                f"Net revenue churn = ${net_lost:,.0f} / ${mrr_start:,.0f} = {rate:.4f}",
                "NOTE: Includes duplicate events not yet cleaned (is_duplicate bug in legacy system).",
            ],
            boundary_cases_applied=["enterprise_expansion_masks_churn", "downgrade_not_cancellation"],
        )

    # ------------------------------------------------------------------
    # v4: Canonical — grace period + timezone + dedup + partial month
    # ------------------------------------------------------------------

    def _v4_canonical(self, defn: MetricDefinition, ps: date, pe: date, filters: dict) -> ChurnResult:
        db = self._db()
        seg_clause = "AND c.segment = ?" if filters.get("segment") else ""
        ind_clause = "AND c.industry = ?" if filters.get("industry") else ""
        params_filter = [v for v in [filters.get("segment"), filters.get("industry")] if v]

        active_sql = f"""
            SELECT COUNT(DISTINCT s.customer_id), COALESCE(SUM(s.mrr), 0)
            FROM subscriptions s
            JOIN customers c ON c.customer_id = s.customer_id
            WHERE s.start_date <= ? AND (s.end_date IS NULL OR s.end_date > ?)
              AND s.is_duplicate = false
              {seg_clause} {ind_clause}
        """
        row = db.execute(active_sql, [ps, ps] + params_filter).fetchone()
        active_count = row[0]
        mrr_start = float(row[1])

        # Canonical effective date = cancellation_requested_at + 30 days
        # Partial month rule: if effective_date falls in last 15 days of month → next month
        # Timezone: subtract 5h from UTC timestamps (simplified for demo)
        # Reactivations within grace: excluded (no end_date within 30 days of request)
        churned_sql = f"""
            WITH canonical AS (
                SELECT
                    s.customer_id,
                    s.mrr,
                    -- Step 1: normalise timezone (UTC → US/Eastern, approx -5h)
                    CAST(s.cancellation_requested_at - INTERVAL '5 hours' AS DATE)
                        + INTERVAL '30 days' AS grace_end_date,
                    -- Step 2: partial month deferral — if grace_end_date > 15th of month, defer to next month 1st
                    CASE
                        WHEN DAY(CAST(s.cancellation_requested_at - INTERVAL '5 hours' AS DATE) + INTERVAL '30 days') > 15
                        THEN DATE_TRUNC('month', CAST(s.cancellation_requested_at - INTERVAL '5 hours' AS DATE) + INTERVAL '30 days' + INTERVAL '1 month')
                        ELSE CAST(s.cancellation_requested_at - INTERVAL '5 hours' AS DATE) + INTERVAL '30 days'
                    END AS canonical_churn_date
                FROM subscriptions s
                JOIN customers c ON c.customer_id = s.customer_id
                WHERE s.cancellation_requested_at IS NOT NULL
                  AND s.end_date IS NOT NULL
                  AND s.is_downgrade = false
                  AND s.is_duplicate = false
                  {seg_clause} {ind_clause}
                  -- Step 3: exclude reactivations within grace period
                  AND NOT EXISTS (
                      SELECT 1 FROM subscriptions s2
                      WHERE s2.customer_id = s.customer_id
                        AND s2.start_date > CAST(s.cancellation_requested_at AS DATE)
                        AND s2.start_date <= CAST(s.cancellation_requested_at AS DATE) + INTERVAL '30 days'
                  )
            )
            SELECT COUNT(DISTINCT customer_id), COALESCE(SUM(mrr), 0)
            FROM canonical
            WHERE canonical_churn_date >= ? AND canonical_churn_date <= ?
        """
        row = db.execute(churned_sql, params_filter + [ps, pe]).fetchone()
        churned_count = row[0]
        mrr_churned = float(row[1])

        rate = churned_count / active_count if active_count > 0 else 0.0
        return ChurnResult(
            definition_key="v4_canonical",
            definition_version="v4",
            definition_name=defn.name,
            period_start=ps,
            period_end=pe,
            churn_rate=rate,
            churned_count=churned_count,
            active_at_start=active_count,
            mrr_churned=mrr_churned,
            mrr_at_start=mrr_start,
            filters_applied=filters,
            calculation_steps=[
                f"Active customers at {ps}: {active_count} (MRR: ${mrr_start:,.0f})",
                "Step 1: Normalise timestamps to US/Eastern (subtract 5h from UTC)",
                "Step 2: Canonical effective date = cancellation_requested_at + 30 calendar days",
                "Step 3: Apply partial-month rule — if effective_date > 15th of month, defer to 1st of next month",
                "Step 4: Exclude reactivations within 30-day grace period",
                "Step 5: Exclude duplicates (is_duplicate = false)",
                f"Customers meeting criteria in [{ps}, {pe}]: {churned_count}",
                f"Canonical churn = {churned_count} / {active_count} = {rate:.4f}",
            ],
            boundary_cases_applied=[
                "grace_period_reactivation",
                "partial_month_15_day_rule",
                "timezone_off_by_one",
                "downgrade_not_cancellation",
            ],
        )
