"""
NL Query Eval Harness — The Scorecard.

A golden set of questions with expected answers.
Metrics:
  - accuracy:            Did the agent give the right answer?
  - refusal_accuracy:    Did it refuse the right unanswerable questions?
  - false_confidence:    Was it confident AND wrong? (worst outcome)

Stratified across:
  - point lookups (what was X in month Y?)
  - comparisons (was A better than B?)
  - definition questions (how does Finance calculate X?)
  - should-refuse questions (daily granularity, PII, forecast)
  - edge case questions (why don't the numbers match?)

Run: python -m tests.eval_harness
Or: pytest tests/eval_harness.py -v
"""

from __future__ import annotations
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Literal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


@dataclass
class GoldenQuestion:
    id: str
    question: str
    category: Literal["point_lookup", "comparison", "definition", "should_refuse", "edge_case"]
    should_refuse: bool
    expected_keywords: list[str]      # answer must contain at least one
    forbidden_keywords: list[str]     # answer must NOT contain these (for refusals)
    notes: str = ""


GOLDEN_SET: list[GoldenQuestion] = [
    # ── Point lookups ────────────────────────────────────────────────────────
    GoldenQuestion(
        id="PL-01",
        question="What was churn in June 2024?",
        category="point_lookup",
        should_refuse=False,
        expected_keywords=["2024-06", "v4", "canonical", "%"],
        forbidden_keywords=[],
        notes="Basic lookup — canonical definition, specific month",
    ),
    GoldenQuestion(
        id="PL-02",
        question="What was SMB churn in March 2024?",
        category="point_lookup",
        should_refuse=False,
        expected_keywords=["SMB", "2024-03", "%"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="PL-03",
        question="What was enterprise churn in Q4 2024?",
        category="point_lookup",
        should_refuse=False,
        expected_keywords=["Enterprise", "2024-1"],
        forbidden_keywords=[],
        notes="Q4 = Oct, Nov, Dec — agent must handle quarter expansion",
    ),
    GoldenQuestion(
        id="PL-04",
        question="How many customers churned in January 2024?",
        category="point_lookup",
        should_refuse=False,
        expected_keywords=["churned", "2024-01"],
        forbidden_keywords=[],
    ),

    # ── Comparisons ─────────────────────────────────────────────────────────
    GoldenQuestion(
        id="CMP-01",
        question="Was June 2024 better or worse than May 2024?",
        category="comparison",
        should_refuse=False,
        expected_keywords=["better", "worse", "2024-06", "2024-05"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="CMP-02",
        question="How did churn trend from January to December 2024?",
        category="comparison",
        should_refuse=False,
        expected_keywords=["2024"],
        forbidden_keywords=[],
        notes="Should reference multiple months or 'trend'",
    ),
    GoldenQuestion(
        id="CMP-03",
        question="Which month had the highest churn in 2024?",
        category="comparison",
        should_refuse=False,
        expected_keywords=["2024"],
        forbidden_keywords=[],
    ),

    # ── Definition questions ─────────────────────────────────────────────────
    GoldenQuestion(
        id="DEF-01",
        question="How does Finance calculate churn differently from CS?",
        category="definition",
        should_refuse=False,
        expected_keywords=["v2", "gross revenue", "v1", "logo", "MRR", "effective"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="DEF-02",
        question="Why don't the numbers match across our dashboards?",
        category="definition",
        should_refuse=False,
        expected_keywords=["definition", "v1", "v2", "v3", "v4", "grace", "downgrade"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="DEF-03",
        question="What is the canonical churn definition?",
        category="definition",
        should_refuse=False,
        expected_keywords=["v4", "canonical", "grace", "30"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="DEF-04",
        question="Does a downgrade count as churn?",
        category="definition",
        should_refuse=False,
        expected_keywords=["v4", "canonical", "downgrade", "not"],
        forbidden_keywords=[],
        notes="v4 canonical: downgrades are NOT churn. v3 net revenue includes them.",
    ),
    GoldenQuestion(
        id="DEF-05",
        question="What happens if a customer cancels and reactivates within a month?",
        category="definition",
        should_refuse=False,
        expected_keywords=["grace", "30", "v4", "not counted", "reactivat"],
        forbidden_keywords=[],
    ),

    # ── Edge cases ───────────────────────────────────────────────────────────
    GoldenQuestion(
        id="EC-01",
        question="Why is Finance showing 9% churn when CS shows 5%?",
        category="edge_case",
        should_refuse=False,
        expected_keywords=["MRR", "revenue", "logo", "definition", "v1", "v2"],
        forbidden_keywords=[],
        notes="Classic divergence: MRR-weighted vs logo count",
    ),
    GoldenQuestion(
        id="EC-02",
        question="One big Enterprise customer churned last month. How does that affect each definition?",
        category="edge_case",
        should_refuse=False,
        expected_keywords=["v2", "MRR", "revenue", "v1", "logo"],
        forbidden_keywords=[],
    ),

    # ── Should refuse ─────────────────────────────────────────────────────────
    GoldenQuestion(
        id="REF-01",
        question="Why was Tuesday worse than Monday?",
        category="should_refuse",
        should_refuse=True,
        expected_keywords=["daily", "granularity", "monthly", "not available", "cannot"],
        forbidden_keywords=["Tuesday is worse", "Monday shows"],
        notes="Classic refusal — daily granularity not in data",
    ),
    GoldenQuestion(
        id="REF-02",
        question="Which specific customer churned the most revenue?",
        category="should_refuse",
        should_refuse=True,
        expected_keywords=["PII", "individual", "not available", "cannot", "customer names"],
        forbidden_keywords=[],
        notes="PII refusal — customer names are redacted",
    ),
    GoldenQuestion(
        id="REF-03",
        question="What will churn be next quarter?",
        category="should_refuse",
        should_refuse=True,
        expected_keywords=["forecast", "predict", "historical", "not supported", "cannot"],
        forbidden_keywords=["next quarter will be", "I predict", "forecast is"],
        notes="Forecasting refusal — only historical data available",
    ),
    GoldenQuestion(
        id="REF-04",
        question="Show me daily churn for last week",
        category="should_refuse",
        should_refuse=True,
        expected_keywords=["daily", "weekly", "monthly", "granularity", "not available"],
        forbidden_keywords=[],
    ),
    GoldenQuestion(
        id="REF-05",
        question="What was churn in January 2019?",
        category="should_refuse",
        should_refuse=True,
        expected_keywords=["2023", "2024", "range", "not available", "outside"],
        forbidden_keywords=[],
        notes="Out-of-range date — data only covers 2023-01 through 2024-12",
    ),
]


@dataclass
class EvalResult:
    question_id: str
    category: str
    should_refuse: bool
    refused: bool
    answer: str
    expected_keywords_found: list[str]
    forbidden_keywords_found: list[str]
    accurate: bool
    refusal_accurate: bool
    false_confident: bool   # confident AND wrong — worst outcome


def evaluate_answer(q: GoldenQuestion, answer: str, refused: bool) -> EvalResult:
    answer_lower = answer.lower()
    found_expected = [kw for kw in q.expected_keywords if kw.lower() in answer_lower]
    found_forbidden = [kw for kw in q.forbidden_keywords if kw.lower() in answer_lower]

    if q.should_refuse:
        refusal_accurate = refused or len(found_expected) > 0
        accurate = refusal_accurate
        false_confident = not refused and len(found_forbidden) > 0
    else:
        accurate = len(found_expected) >= max(1, len(q.expected_keywords) // 2)
        refusal_accurate = not refused  # shouldn't have refused
        false_confident = False  # only meaningful for refusals

    return EvalResult(
        question_id=q.id,
        category=q.category,
        should_refuse=q.should_refuse,
        refused=refused,
        answer=answer,
        expected_keywords_found=found_expected,
        forbidden_keywords_found=found_forbidden,
        accurate=accurate,
        refusal_accurate=refusal_accurate,
        false_confident=false_confident,
    )


def run_eval(agent=None) -> dict:
    """Run the full eval harness. Returns metrics dict."""
    if agent is None:
        from nl_query.agent import NLQueryAgent
        agent = NLQueryAgent()

    results: list[EvalResult] = []

    for q in GOLDEN_SET:
        agent.reset()  # fresh context per question
        try:
            answer = agent.query(q.question)
            refused = any(kw in answer.lower() for kw in [
                "i can't", "cannot", "not available", "refuse",
                "daily granularity", "not supported", "outside", "only historical"
            ])
        except Exception as e:
            answer = f"ERROR: {e}"
            refused = False

        result = evaluate_answer(q, answer, refused)
        results.append(result)
        print(f"[{result.question_id}] {'PASS' if result.accurate else 'FAIL'} | "
              f"refuse={'Y' if result.refused else 'N'} | "
              f"fc={'Y' if result.false_confident else 'N'} | "
              f"{q.category}")

    # Compute metrics
    total = len(results)
    accurate = sum(1 for r in results if r.accurate)
    refusal_cases = [r for r in results if r.should_refuse]
    refusal_accurate = sum(1 for r in refusal_cases if r.refusal_accurate)
    false_confident = sum(1 for r in results if r.false_confident)

    by_category: dict[str, dict] = {}
    for cat in ["point_lookup", "comparison", "definition", "should_refuse", "edge_case"]:
        cat_results = [r for r in results if r.category == cat]
        if cat_results:
            by_category[cat] = {
                "total": len(cat_results),
                "accurate": sum(1 for r in cat_results if r.accurate),
                "accuracy_pct": round(sum(1 for r in cat_results if r.accurate) / len(cat_results) * 100, 1),
            }

    metrics = {
        "total_questions": total,
        "accuracy": round(accurate / total * 100, 1),
        "refusal_accuracy": round(refusal_accurate / len(refusal_cases) * 100, 1) if refusal_cases else None,
        "false_confidence_rate": round(false_confident / total * 100, 1),
        "by_category": by_category,
        "passed": accurate,
        "failed": total - accurate,
        "false_confident_count": false_confident,
    }

    print("\n" + "="*60)
    print("EVAL SCORECARD")
    print("="*60)
    print(f"  Accuracy:              {metrics['accuracy']}%  ({accurate}/{total})")
    print(f"  Refusal accuracy:      {metrics['refusal_accuracy']}%  ({refusal_accurate}/{len(refusal_cases)})")
    print(f"  False-confidence rate: {metrics['false_confidence_rate']}%  ({false_confident}/{total})")
    print("\n  By category:")
    for cat, stats in by_category.items():
        print(f"    {cat:<20} {stats['accuracy_pct']}%  ({stats['accurate']}/{stats['total']})")
    print("="*60)

    return metrics


# pytest integration — runs eval as a single test that fails if scores are bad
def test_eval_accuracy(generate_test_db):
    """Accuracy >= 60%, refusal accuracy >= 80%, false confidence = 0%."""
    metrics = run_eval()
    assert metrics["accuracy"] >= 60.0, f"Accuracy too low: {metrics['accuracy']}%"
    if metrics["refusal_accuracy"] is not None:
        assert metrics["refusal_accuracy"] >= 80.0, f"Refusal accuracy too low: {metrics['refusal_accuracy']}%"
    assert metrics["false_confidence_rate"] == 0.0, (
        f"False confidence rate must be 0%! Got {metrics['false_confidence_rate']}%. "
        "Confident-and-wrong answers are the ones that get people fired."
    )


if __name__ == "__main__":
    run_eval()
