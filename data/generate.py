"""
Generates synthetic SaaS subscription data with realistic noise into DuckDB.

Noise injected intentionally:
  - 3% of subscriptions have wrong timezone (logged as UTC, actually US/Eastern)
  - 2% of mrr_events are duplicates from a simulated retry storm
  - 15% of cancellation reasons are NULL
  - ~1% of customers have overlapping subscription records
  - Some effective_churn_date is off by 1 day due to timezone confusion at billing cutover
"""

import duckdb
import random
import uuid
from datetime import date, timedelta, datetime, timezone
from faker import Faker

fake = Faker()
random.seed(42)

DB_PATH = "data/churn.duckdb"
START_DATE = date(2023, 1, 1)
END_DATE = date(2024, 12, 31)
N_CUSTOMERS = 420


SEGMENTS = {
    "SMB":        {"weight": 0.50, "mrr_range": (200, 2_000),   "monthly_churn": 0.050},
    "Mid-Market": {"weight": 0.35, "mrr_range": (2_000, 15_000), "monthly_churn": 0.030},
    "Enterprise": {"weight": 0.15, "mrr_range": (15_000, 100_000), "monthly_churn": 0.015},
}

INDUSTRIES = ["SaaS", "FinTech", "Healthcare", "Retail", "Manufacturing", "Logistics", "Media"]

CHURN_REASONS = [
    "price_too_high", "missing_feature", "switching_competitor",
    "company_shutdown", "budget_cut", "not_using_product", None,  # None = noise
]

PLANS = {
    "Starter": (200, 1_000),
    "Growth": (1_000, 5_000),
    "Business": (5_000, 20_000),
    "Enterprise": (20_000, 100_000),
}


def random_date(start: date, end: date) -> date:
    delta = (end - start).days
    return start + timedelta(days=random.randint(0, delta))


def months_between(d1: date, d2: date) -> int:
    return (d2.year - d1.year) * 12 + (d2.month - d1.month)


def pick_segment() -> str:
    return random.choices(
        list(SEGMENTS.keys()),
        weights=[v["weight"] for v in SEGMENTS.values()],
    )[0]


def pick_plan_for_mrr(mrr: float) -> str:
    for plan, (lo, hi) in PLANS.items():
        if lo <= mrr < hi:
            return plan
    return "Enterprise"


def generate(db_path: str = DB_PATH):
    import os
    os.makedirs("data", exist_ok=True)

    con = duckdb.connect(db_path)
    _create_schema(con)

    customers = _generate_customers()
    subscriptions, mrr_events = _generate_subscriptions(customers)

    _insert_customers(con, customers)
    _insert_subscriptions(con, subscriptions)
    _insert_mrr_events(con, mrr_events)

    _inject_noise(con)

    con.close()
    print(f"[generate] Done. DB at {db_path}")
    print(f"  customers:     {len(customers)}")
    print(f"  subscriptions: {len(subscriptions)}")
    print(f"  mrr_events:    {len(mrr_events)}")


def _create_schema(con: duckdb.DuckDBPyConnection):
    con.execute("DROP TABLE IF EXISTS mrr_events")
    con.execute("DROP TABLE IF EXISTS subscriptions")
    con.execute("DROP TABLE IF EXISTS customers")

    con.execute("""
        CREATE TABLE customers (
            customer_id     VARCHAR PRIMARY KEY,
            name            VARCHAR,
            segment         VARCHAR,
            industry        VARCHAR,
            created_at      TIMESTAMP,
            source_system   VARCHAR
        )
    """)

    con.execute("""
        CREATE TABLE subscriptions (
            subscription_id             VARCHAR PRIMARY KEY,
            customer_id                 VARCHAR,
            plan                        VARCHAR,
            mrr                         DECIMAL(12,2),
            start_date                  DATE,
            end_date                    DATE,
            cancellation_requested_at   TIMESTAMP,
            effective_churn_date        DATE,
            churn_reason                VARCHAR,
            is_downgrade                BOOLEAN,
            timezone_offset_hours       INTEGER,
            is_duplicate                BOOLEAN,
            created_at                  TIMESTAMP
        )
    """)

    con.execute("""
        CREATE TABLE mrr_events (
            event_id            VARCHAR PRIMARY KEY,
            customer_id         VARCHAR,
            subscription_id     VARCHAR,
            event_type          VARCHAR,
            mrr_delta           DECIMAL(12,2),
            event_date          DATE,
            period_month        VARCHAR,
            source              VARCHAR,
            is_duplicate        BOOLEAN,
            raw_event_timestamp TIMESTAMP
        )
    """)


def _generate_customers() -> list[dict]:
    customers = []
    for _ in range(N_CUSTOMERS):
        segment = pick_segment()
        created = random_date(START_DATE - timedelta(days=365), END_DATE - timedelta(days=30))
        customers.append({
            "customer_id": str(uuid.uuid4()),
            "name": fake.company(),
            "segment": segment,
            "industry": random.choice(INDUSTRIES),
            "created_at": datetime.combine(created, datetime.min.time()),
            "source_system": random.choices(["CRM", "billing", "support"], weights=[0.6, 0.3, 0.1])[0],
        })
    return customers


def _generate_subscriptions(customers: list[dict]) -> tuple[list[dict], list[dict]]:
    subscriptions = []
    mrr_events = []

    for cust in customers:
        segment = cust["segment"]
        seg_cfg = SEGMENTS[segment]
        mrr_lo, mrr_hi = seg_cfg["mrr_range"]
        monthly_churn_prob = seg_cfg["monthly_churn"]

        # Initial subscription
        sub_start = cust["created_at"].date()
        if sub_start < START_DATE:
            sub_start = START_DATE
        mrr = round(random.uniform(mrr_lo, mrr_hi), 2)
        plan = pick_plan_for_mrr(mrr)

        sub_id = str(uuid.uuid4())
        sub_end = None
        cancel_req = None
        effective_churn = None
        churn_reason = None
        is_downgrade = False

        # Walk month by month to simulate churn/expansion/contraction
        current_date = sub_start
        current_mrr = mrr
        active = True

        while active and current_date <= END_DATE:
            roll = random.random()
            if roll < monthly_churn_prob:
                # Churn event
                cancel_req_date = current_date + timedelta(days=random.randint(1, 25))
                grace_end = cancel_req_date + timedelta(days=30)
                effective_churn = grace_end if grace_end <= END_DATE else END_DATE
                sub_end = effective_churn
                cancel_req = datetime.combine(cancel_req_date, datetime.min.time())
                churn_reason = random.choices(
                    CHURN_REASONS, weights=[2, 2, 2, 1, 2, 2, 3]
                )[0]
                active = False

                mrr_events.append({
                    "event_id": str(uuid.uuid4()),
                    "customer_id": cust["customer_id"],
                    "subscription_id": sub_id,
                    "event_type": "churn",
                    "mrr_delta": -current_mrr,
                    "event_date": effective_churn,
                    "period_month": effective_churn.strftime("%Y-%m"),
                    "source": "billing_system",
                    "is_duplicate": False,
                    "raw_event_timestamp": datetime.combine(effective_churn, datetime.min.time()),
                })

            elif roll < monthly_churn_prob + 0.04:
                # Downgrade (contraction) — not a full churn
                reduction = round(current_mrr * random.uniform(0.1, 0.4), 2)
                new_mrr = round(current_mrr - reduction, 2)

                # Close old sub, open new one at lower MRR
                sub_end = current_date
                downgrade_sub_id = str(uuid.uuid4())

                subscriptions.append({
                    "subscription_id": sub_id,
                    "customer_id": cust["customer_id"],
                    "plan": plan,
                    "mrr": current_mrr,
                    "start_date": sub_start,
                    "end_date": sub_end,
                    "cancellation_requested_at": None,
                    "effective_churn_date": None,
                    "churn_reason": None,
                    "is_downgrade": True,
                    "timezone_offset_hours": 0,
                    "is_duplicate": False,
                    "created_at": datetime.combine(sub_start, datetime.min.time()),
                })

                mrr_events.append({
                    "event_id": str(uuid.uuid4()),
                    "customer_id": cust["customer_id"],
                    "subscription_id": sub_id,
                    "event_type": "contraction",
                    "mrr_delta": -reduction,
                    "event_date": current_date,
                    "period_month": current_date.strftime("%Y-%m"),
                    "source": "billing_system",
                    "is_duplicate": False,
                    "raw_event_timestamp": datetime.combine(current_date, datetime.min.time()),
                })

                sub_id = downgrade_sub_id
                sub_start = current_date
                current_mrr = new_mrr
                plan = pick_plan_for_mrr(current_mrr)
                is_downgrade = False

            elif roll < monthly_churn_prob + 0.04 + 0.06:
                # Expansion
                increase = round(current_mrr * random.uniform(0.05, 0.30), 2)
                mrr_events.append({
                    "event_id": str(uuid.uuid4()),
                    "customer_id": cust["customer_id"],
                    "subscription_id": sub_id,
                    "event_type": "expansion",
                    "mrr_delta": increase,
                    "event_date": current_date,
                    "period_month": current_date.strftime("%Y-%m"),
                    "source": "billing_system",
                    "is_duplicate": False,
                    "raw_event_timestamp": datetime.combine(current_date, datetime.min.time()),
                })
                current_mrr = round(current_mrr + increase, 2)

            # Move to next month
            if current_date.month == 12:
                current_date = date(current_date.year + 1, 1, 1)
            else:
                current_date = date(current_date.year, current_date.month + 1, 1)

        subscriptions.append({
            "subscription_id": sub_id,
            "customer_id": cust["customer_id"],
            "plan": plan,
            "mrr": current_mrr,
            "start_date": sub_start,
            "end_date": sub_end,
            "cancellation_requested_at": cancel_req,
            "effective_churn_date": effective_churn,
            "churn_reason": churn_reason,
            "is_downgrade": is_downgrade,
            "timezone_offset_hours": 0,
            "is_duplicate": False,
            "created_at": datetime.combine(sub_start, datetime.min.time()),
        })

        # "new" event for the initial subscription
        mrr_events.append({
            "event_id": str(uuid.uuid4()),
            "customer_id": cust["customer_id"],
            "subscription_id": sub_id,
            "event_type": "new",
            "mrr_delta": mrr,
            "event_date": sub_start,
            "period_month": sub_start.strftime("%Y-%m"),
            "source": "billing_system",
            "is_duplicate": False,
            "raw_event_timestamp": datetime.combine(sub_start, datetime.min.time()),
        })

    return subscriptions, mrr_events


def _insert_customers(con, customers):
    con.executemany(
        """INSERT INTO customers VALUES (?,?,?,?,?,?)""",
        [(c["customer_id"], c["name"], c["segment"], c["industry"],
          c["created_at"], c["source_system"]) for c in customers],
    )


def _insert_subscriptions(con, subs):
    con.executemany(
        """INSERT INTO subscriptions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        [(s["subscription_id"], s["customer_id"], s["plan"], s["mrr"],
          s["start_date"], s["end_date"],
          s["cancellation_requested_at"], s["effective_churn_date"],
          s["churn_reason"], s["is_downgrade"],
          s["timezone_offset_hours"], s["is_duplicate"], s["created_at"]) for s in subs],
    )


def _insert_mrr_events(con, events):
    con.executemany(
        """INSERT INTO mrr_events VALUES (?,?,?,?,?,?,?,?,?,?)""",
        [(e["event_id"], e["customer_id"], e["subscription_id"],
          e["event_type"], e["mrr_delta"], e["event_date"],
          e["period_month"], e["source"], e["is_duplicate"],
          e["raw_event_timestamp"]) for e in events],
    )


def _inject_noise(con: duckdb.DuckDBPyConnection):
    """Inject realistic data quality issues."""

    # Noise 1: 3% of subscriptions have wrong timezone logged (UTC instead of EST = +5h offset)
    con.execute("""
        UPDATE subscriptions
        SET timezone_offset_hours = 5,
            effective_churn_date = effective_churn_date + INTERVAL '1 day'
        WHERE is_duplicate = false
          AND effective_churn_date IS NOT NULL
          AND random() < 0.03
    """)

    # Noise 2: 2% of mrr_events duplicated (retry storm)
    con.execute("""
        INSERT INTO mrr_events
        SELECT
            gen_random_uuid()::VARCHAR as event_id,
            customer_id, subscription_id, event_type, mrr_delta,
            event_date, period_month, source,
            true as is_duplicate,
            raw_event_timestamp + INTERVAL '3 seconds'
        FROM mrr_events
        WHERE is_duplicate = false
          AND random() < 0.02
    """)

    # Noise 3: 15% of cancellation reasons already NULL (set in generation), reinforce
    # Already done via CHURN_REASONS containing None

    # Noise 4: 1% of customers have a gap day in subscription (billing system glitch)
    con.execute("""
        UPDATE subscriptions
        SET start_date = start_date + INTERVAL '1 day'
        WHERE is_duplicate = false
          AND end_date IS NULL
          AND random() < 0.01
    """)

    print("[generate] Noise injected.")


if __name__ == "__main__":
    generate()
