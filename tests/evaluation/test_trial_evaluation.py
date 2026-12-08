"""Evaluation tests for clinical trial retrieval and zero false-eligible rate."""

from backend.app.evaluation.trial_benchmark import run_trial_benchmark


async def test_trial_benchmark_metrics_and_safety():
    report = await run_trial_benchmark()
    assert report["eligibility"]["classification_accuracy"] == 1.0
    assert report["eligibility"]["false_eligible_rate"] == 0.0
    assert report["retrieval_comparison"]["hybrid"]["recall_at_20"] >= 0.8
    assert report["retrieval_comparison"]["hybrid"]["ndcg_at_20"] >= 0.7
