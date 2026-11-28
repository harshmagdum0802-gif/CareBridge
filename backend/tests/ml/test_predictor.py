"""Tests for app.ml.predictor against the trained artifact.
Skipped when the model has not been trained yet (python scripts/train_model.py)."""
from __future__ import annotations

import csv
import json
import math
import time

import pytest

from app.config import settings
from app.contracts import DRIVER_FEATURES, EXAMPLE_FEATURES, MODIFIABLE_DRIVER_FEATURES, RISK_TIERS
from app.ml import predictor
from app.ml.features import raw_row_to_features

pytestmark = pytest.mark.skipif(not predictor.is_available(), reason="model artifact not trained")


@pytest.fixture(scope="module")
def holdout_features():
    if not settings.holdout_csv.is_file():
        pytest.skip("holdout.csv missing")
    with open(settings.holdout_csv, newline="", encoding="utf-8") as handle:
        rows = [row for _, row in zip(range(3000), csv.DictReader(handle))]
    return rows, [raw_row_to_features(row) for row in rows]


def test_predict_shape_and_consistency():
    prediction = predictor.predict(EXAMPLE_FEATURES)
    assert set(prediction) == {"probability", "risk_score", "percentile", "tier", "baseline_probability",
                               "model_version", "drivers"}
    assert 0.0 < prediction["probability"] < 1.0
    assert prediction["risk_score"] == round(prediction["probability"] * 100)
    assert 0.0 <= prediction["percentile"] <= 100.0
    assert prediction["tier"] in RISK_TIERS
    assert prediction["tier"] == predictor.tier_for(prediction["probability"])
    assert prediction["model_version"] == predictor.model_version() == predictor.get_model_card()["model_version"]
    json.dumps(prediction)  # plain JSON-serialisable Python only

    # The contract example (3 prior admissions, 2 ED visits, heart failure) must rank as high risk.
    assert prediction["tier"] in ("high", "critical")
    assert prediction["drivers"][0]["feature"] == "number_inpatient"
    assert prediction["drivers"][0]["direction"] == "increases"


def test_driver_rules():
    drivers = predictor.predict(EXAMPLE_FEATURES, top_k=8)["drivers"]
    assert 1 <= len(drivers) <= 8
    assert [d["rank"] for d in drivers] == list(range(1, len(drivers) + 1))
    magnitudes = [abs(d["contribution"]) for d in drivers]
    assert magnitudes == sorted(magnitudes, reverse=True)
    assert len({d["feature"] for d in drivers}) == len(drivers)
    for d in drivers:
        assert d["feature"] in DRIVER_FEATURES
        assert d["category"] == DRIVER_FEATURES[d["feature"]]
        assert d["modifiable"] == (d["feature"] in MODIFIABLE_DRIVER_FEATURES)
        assert d["direction"] == ("increases" if d["contribution"] > 0 else "decreases")
        assert abs(d["contribution"]) >= 0.005
        assert 0.0 < d["contribution_pct"] <= 100.0
        assert d["label"] and d["value"] and d["explanation"].endswith(".")
    assert sum(d["contribution_pct"] for d in predictor.predict(EXAMPLE_FEATURES, top_k=24)["drivers"]) <= 100.5
    assert len(predictor.predict(EXAMPLE_FEATURES, top_k=3)["drivers"]) == 3


def test_contributions_reproduce_the_score_exactly(holdout_features):
    """Additivity: baseline log-odds + sum of all 24 contributions == uncalibrated log-odds,
    and the calibrated probability follows from it."""
    import numpy as np

    _, features = holdout_features
    predictor.load()
    model = predictor._get_model()
    X = model.transform(features[:500])
    contributions = model.contributions(X, features[:500])
    log_odds = model.log_odds(X)
    assert contributions.shape == (500, len(DRIVER_FEATURES))
    assert np.allclose(contributions.sum(axis=1) + model.intercept, log_odds, atol=1e-9)
    probabilities = 1.0 / (1.0 + np.exp(-(model.calib_a * log_odds + model.calib_b)))
    batch = predictor.predict_batch(features[:500], with_drivers=False)
    assert np.allclose([p["probability"] for p in batch], probabilities, atol=5e-5)


def test_batch_matches_single_and_is_fast(holdout_features):
    _, features = holdout_features
    started = time.perf_counter()
    batch = predictor.predict_batch(features)
    elapsed = time.perf_counter() - started
    assert len(batch) == len(features)
    assert elapsed < 10.0
    for index in (0, 17, 999):
        assert predictor.predict(features[index]) == batch[index]
    assert predictor.predict_batch(features[:5], with_drivers=False)[0]["drivers"] == []
    assert predictor.predict_batch([]) == []


def test_scores_separate_readmitted_from_not(holdout_features):
    """Sanity check on out-of-sample rows: readmitted patients score higher on average and the
    tier shares are close to the 50 / 30 / 15 / 5 policy."""
    rows, features = holdout_features
    batch = predictor.predict_batch(features, with_drivers=False)
    positives = [p["probability"] for p, row in zip(batch, rows) if row["readmitted"] == "<30"]
    negatives = [p["probability"] for p, row in zip(batch, rows) if row["readmitted"] != "<30"]
    assert sum(positives) / len(positives) > sum(negatives) / len(negatives)
    share = {tier: sum(p["tier"] == tier for p in batch) / len(batch) for tier in RISK_TIERS}
    assert 0.40 < share["low"] < 0.60 and 0.02 < share["critical"] < 0.09


def test_tiers_and_percentiles_are_monotone():
    thresholds = predictor.get_thresholds()
    assert 0 < thresholds["moderate"] < thresholds["high"] < thresholds["critical"] < 1
    assert predictor.tier_for(0.0) == "low"
    assert predictor.tier_for(thresholds["moderate"]) == "moderate"
    assert predictor.tier_for(thresholds["high"]) == "high"
    assert predictor.tier_for(thresholds["critical"]) == "critical"
    assert predictor.tier_for(1.0) == "critical"
    values = [predictor.percentile_for(p / 100) for p in range(0, 101, 5)]
    assert values == sorted(values) and values[0] == 0.0 and values[-1] == 100.0
    assert predictor.percentile_for(thresholds["high"]) >= 80.0


def test_what_if():
    result = predictor.what_if(EXAMPLE_FEATURES, {
        "number_inpatient": 0, "medications": {"metformin": "Steady"}, "med_change": False,
        "race": EXAMPLE_FEATURES["race"],          # unchanged key must not be listed
    })
    assert result["baseline"] == predictor.predict(EXAMPLE_FEATURES)
    assert result["scenario"]["probability"] < result["baseline"]["probability"]
    assert math.isclose(result["delta_probability"],
                        result["scenario"]["probability"] - result["baseline"]["probability"], abs_tol=1e-4)
    assert result["relative_change_pct"] < 0
    assert result["tier_changed"] == (result["baseline"]["tier"] != result["scenario"]["tier"])
    assert {c["feature"] for c in result["changes"]} == {"number_inpatient", "medications.insulin", "med_change"}
    assert result["scenario_features"]["medications"] == {"metformin": "Steady"}
    assert EXAMPLE_FEATURES["number_inpatient"] == 3          # inputs are not mutated
    unchanged = predictor.what_if(EXAMPLE_FEATURES, {})
    assert unchanged["changes"] == [] and unchanged["delta_probability"] == 0.0


def test_more_prior_admissions_never_lower_the_score():
    scores = [predictor.predict({**EXAMPLE_FEATURES, "number_inpatient": n}, top_k=0)["probability"]
              for n in range(0, 8)]
    assert scores == sorted(scores)


def test_model_card_is_complete_and_internally_consistent():
    card = predictor.get_model_card()
    for key in ("model_version", "algorithm", "explanation_method", "trained_at", "dataset", "features",
                "thresholds", "tier_policy", "tiers", "metrics", "roc_curve", "pr_curve", "calibration",
                "confusion", "global_importance", "fairness", "benchmarks", "score_distribution",
                "intended_use", "limitations"):
        assert key in card, key
    metrics = card["metrics"]
    assert 0.5 < metrics["roc_auc"] < 1.0 and metrics["pr_auc"] > metrics["prevalence"]
    assert metrics["n_test"] == card["dataset"]["n_test"]
    dataset = card["dataset"]
    assert dataset["n_train"] + dataset["n_validation"] + dataset["n_test"] == dataset["n_encounters_used"]
    assert card["thresholds"] == predictor.get_thresholds()
    assert [t["tier"] for t in card["tiers"]] == list(RISK_TIERS)
    rates = [t["observed_rate"] for t in card["tiers"]]
    assert rates == sorted(rates)                               # risk rises with the tier
    assert math.isclose(sum(t["share_pct"] for t in card["tiers"]), 100.0, abs_tol=0.1)
    assert len(card["confusion"]) == 3
    for row in card["confusion"]:
        assert row["tp"] + row["fp"] + row["tn"] + row["fn"] == metrics["n_test"]
    assert len(card["calibration"]) == 10
    assert sum(b["count"] for b in card["calibration"]) == metrics["n_test"]
    assert sum(b["count"] for b in card["score_distribution"]) == metrics["n_test"]
    assert len(card["score_distribution"]) == 20
    assert {g["feature"] for g in card["global_importance"]} == set(DRIVER_FEATURES)
    assert math.isclose(sum(g["importance_pct"] for g in card["global_importance"]), 100.0, abs_tol=0.5)
    assert {s["attribute"] for s in card["fairness"]} == {"gender", "race", "age_group", "payer"}
    assert sum(b["deployed"] for b in card["benchmarks"]) == 1 and len(card["benchmarks"]) >= 3
    deployed = next(b for b in card["benchmarks"] if b["deployed"])
    assert deployed["roc_auc"] == metrics["roc_auc"]
    assert len(card["limitations"]) >= 5


def test_holdout_is_raw_format():
    if not settings.holdout_csv.is_file():
        pytest.skip("holdout.csv missing")
    with open(settings.raw_data_csv, newline="", encoding="utf-8") as handle:
        raw_header = next(csv.reader(handle))
    with open(settings.holdout_csv, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        count = sum(1 for _ in reader)
    assert header == raw_header and len(header) == 50
    assert count == predictor.get_model_card()["dataset"]["n_test"]
