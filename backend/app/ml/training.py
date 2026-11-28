"""Reproducible training of the 30-day readmission model on UCI Diabetes 130-US Hospitals.

Run through `python scripts/train_model.py`. Steps:

1. Read the raw CSV as text, drop death / hospice dispositions, target = readmitted == "<30".
2. Split BY PATIENT (patient_nbr) into train / validation / test = 70 / 10 / 20 (random_state 42),
   so no patient contributes encounters to more than one split.
3. Convert every row with `features.raw_row_to_features` (the same function the application
   uses for seeding and CSV upload) and build the design matrix with `design.Encoder`.
4. Deployed model: class-weighted L2 logistic regression on standardised columns. The
   regularisation strength is chosen on validation ROC AUC; probabilities are calibrated with
   Platt scaling fitted on the validation split.
5. Benchmarks: histogram gradient boosting (class-weighted, number of iterations chosen on
   validation, same calibration) and a prior-admissions-only logistic baseline.
6. Tier thresholds = 50th / 80th / 95th percentile of the calibrated validation scores.
7. Every reported metric is computed on the held-out test split.

Outputs: model.joblib (plain arrays), model_card.json (contracts.ModelCard), holdout.csv.
"""
from __future__ import annotations

import argparse
import json
import time
import warnings
from datetime import datetime, timezone
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, brier_score_loss, log_loss, precision_recall_curve,
                             roc_auc_score, roc_curve)
from sklearn.model_selection import GroupShuffleSplit

from app.common import codes
from app.config import settings
from app.contracts import DRIVER_FEATURES
from app.ml import design, explain
from app.ml.features import feature_schema, raw_row_to_features
from app.ml.model import ARTIFACT_FORMAT, ScoringModel

RANDOM_STATE = 42
C_GRID = (0.001, 0.003, 0.01, 0.03, 0.1)
TIER_PERCENTILES = {"moderate": 50.0, "high": 80.0, "critical": 95.0}
SOURCE_URL = "https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008"


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------

def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-9, 1 - 1e-9)
    return np.log(p / (1 - p))


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -40, 40)))


def _platt(scores_val: np.ndarray, y_val: np.ndarray) -> tuple[float, float]:
    """Platt scaling: logistic regression of the label on the raw score (validation split)."""
    calibrator = LogisticRegression(C=1e6, solver="lbfgs", max_iter=1000)
    calibrator.fit(scores_val.reshape(-1, 1), y_val)
    return float(calibrator.coef_[0, 0]), float(calibrator.intercept_[0])


def _r(value: float, digits: int = 4) -> float:
    return round(float(value), digits)


def _basic_metrics(y: np.ndarray, p: np.ndarray) -> dict[str, float]:
    return {
        "roc_auc": _r(roc_auc_score(y, p)),
        "pr_auc": _r(average_precision_score(y, p)),
        "brier": _r(brier_score_loss(y, p), 5),
    }


def _confusion(label: str, threshold: float, y: np.ndarray, p: np.ndarray) -> dict[str, Any]:
    flagged = p >= threshold
    tp = int(np.sum(flagged & (y == 1)))
    fp = int(np.sum(flagged & (y == 0)))
    fn = int(np.sum(~flagged & (y == 1)))
    tn = int(np.sum(~flagged & (y == 0)))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    specificity = tn / (tn + fp) if tn + fp else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "label": label, "threshold": _r(threshold), "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": _r(precision), "recall": _r(recall), "specificity": _r(specificity), "f1": _r(f1),
        "flagged_pct": _r(100.0 * flagged.mean(), 2),
    }


def _thin(indices_count: int, target: int = 50) -> np.ndarray:
    return np.unique(np.linspace(0, indices_count - 1, min(target, indices_count)).round().astype(int))


def _roc_points(y: np.ndarray, p: np.ndarray) -> list[dict[str, float]]:
    fpr, tpr, thresholds = roc_curve(y, p)
    keep = _thin(len(fpr))
    return [{"x": _r(fpr[i]), "y": _r(tpr[i]), "threshold": _r(min(float(thresholds[i]), 1.0))} for i in keep]


def _pr_points(y: np.ndarray, p: np.ndarray) -> list[dict[str, float]]:
    precision, recall, thresholds = precision_recall_curve(y, p)
    # precision_recall_curve returns recall descending; present it ascending.
    points: list[dict[str, float]] = []
    grid = np.linspace(0.0, 1.0, 51)[1:]
    order = np.argsort(recall)
    recall_sorted, precision_sorted = recall[order], precision[order]
    threshold_full = np.append(thresholds, 1.0)[order]
    for target in grid:
        i = int(np.searchsorted(recall_sorted, target, side="left"))
        i = min(i, len(recall_sorted) - 1)
        points.append({"x": _r(recall_sorted[i]), "y": _r(precision_sorted[i]), "threshold": _r(threshold_full[i])})
    return points


def _calibration_bins(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict[str, Any]]:
    order = np.argsort(p, kind="stable")
    result = []
    for chunk in np.array_split(order, bins):
        result.append({
            "bin_lower": _r(p[chunk].min()), "bin_upper": _r(p[chunk].max()),
            "mean_predicted": _r(p[chunk].mean()), "observed_rate": _r(y[chunk].mean()),
            "count": int(len(chunk)),
        })
    return result


def _age_group(age_band: str) -> str:
    low = int(age_band.strip("[)").split("-")[0])
    if low < 40:
        return "<40"
    if low < 60:
        return "40-59"
    if low < 70:
        return "60-69"
    if low < 80:
        return "70-79"
    return "80+"


def _payer_group(payer: str) -> str:
    if payer == "MC":
        return "Medicare"
    if payer == "MD":
        return "Medicaid"
    if payer in ("SP", "UN", "FR"):
        return "Self-pay/uninsured"
    if payer == "Unknown":
        return "Unknown"
    return "Private/other"


def _fairness(features: list[dict[str, Any]], y: np.ndarray, p: np.ndarray, high: float) -> list[dict[str, Any]]:
    attributes: list[tuple[str, list[str], list[str]]] = [
        ("gender", [f["gender"] for f in features], ["Female", "Male", "Unknown"]),
        ("race", [f["race"] for f in features], list(codes.RACES)),
        ("age_group", [_age_group(f["age_band"]) for f in features], ["<40", "40-59", "60-69", "70-79", "80+"]),
        ("payer", [_payer_group(f["payer_code"]) for f in features],
         ["Medicare", "Medicaid", "Private/other", "Self-pay/uninsured", "Unknown"]),
    ]
    race_names = {"AfricanAmerican": "African American"}
    slices: list[dict[str, Any]] = []
    for attribute, values, order in attributes:
        values_arr = np.array(values)
        for group in order:
            mask = values_arr == group
            n = int(mask.sum())
            if n == 0:
                continue
            ys, ps = y[mask], p[mask]
            flagged = ps >= high
            positives = int(ys.sum())
            both_classes = 0 < positives < n
            slices.append({
                "attribute": attribute,
                "group": race_names.get(group, group) if attribute == "race" else group,
                "n": n,
                "prevalence": _r(ys.mean()),
                "mean_predicted": _r(ps.mean()),
                "roc_auc": _r(roc_auc_score(ys, ps)) if n >= 200 and both_classes else None,
                "flagged_pct": _r(100.0 * flagged.mean(), 2),
                "recall": _r((flagged & (ys == 1)).sum() / positives) if positives else None,
                "precision": _r((flagged & (ys == 1)).sum() / flagged.sum()) if flagged.sum() else None,
            })
    return slices


def _bootstrap_auc_interval(y: np.ndarray, p: np.ndarray, rounds: int = 200) -> list[float]:
    rng = np.random.default_rng(RANDOM_STATE)
    n = len(y)
    values = []
    for _ in range(rounds):
        sample = rng.integers(0, n, n)
        if 0 < y[sample].sum() < n:
            values.append(roc_auc_score(y[sample], p[sample]))
    return [_r(np.percentile(values, 2.5)), _r(np.percentile(values, 97.5))]


# --------------------------------------------------------------------------------------
# Training
# --------------------------------------------------------------------------------------

def train(quick: bool = False, write: bool = True, verbose: bool = True) -> dict[str, Any]:
    """Train, evaluate and (optionally) write the artifacts. Returns the model card."""
    started = time.time()

    def log(message: str) -> None:
        if verbose:
            print(f"[{time.time() - started:6.1f}s] {message}", flush=True)

    # ---- 1. data -----------------------------------------------------------------
    raw = pd.read_csv(settings.raw_data_csv, dtype=str, keep_default_na=False)
    n_raw = len(raw)
    disposition = raw["discharge_disposition_id"].astype(int)
    excluded = disposition.isin(codes.EXCLUDED_DISCHARGE_DISPOSITIONS)
    data = raw.loc[~excluded].reset_index(drop=True)
    if quick:
        patients = data["patient_nbr"].drop_duplicates().sample(n=12000, random_state=RANDOM_STATE)
        data = data[data["patient_nbr"].isin(patients)].reset_index(drop=True)
    y_all = (data["readmitted"] == "<30").to_numpy().astype(int)
    groups = data["patient_nbr"].to_numpy()
    log(f"Loaded {n_raw:,} encounters; excluded {int(excluded.sum()):,} death/hospice; using {len(data):,} "
        f"({data['patient_nbr'].nunique():,} patients), positive rate {y_all.mean():.4f}")

    # ---- 2. grouped split 70 / 10 / 20 ---------------------------------------------
    outer = GroupShuffleSplit(n_splits=1, test_size=0.20, random_state=RANDOM_STATE)
    rest_idx, test_idx = next(outer.split(data, y_all, groups))
    inner = GroupShuffleSplit(n_splits=1, test_size=0.125, random_state=RANDOM_STATE)   # 0.125 * 0.8 = 0.10
    train_rel, val_rel = next(inner.split(rest_idx, y_all[rest_idx], groups[rest_idx]))
    train_idx, val_idx = rest_idx[train_rel], rest_idx[val_rel]
    patient_sets = [set(groups[idx]) for idx in (train_idx, val_idx, test_idx)]
    assert not (patient_sets[0] & patient_sets[1]) and not (patient_sets[0] & patient_sets[2]) \
        and not (patient_sets[1] & patient_sets[2]), "patient leakage between splits"
    log(f"Split by patient: train {len(train_idx):,} / validation {len(val_idx):,} / test {len(test_idx):,}")

    # ---- 3. features ---------------------------------------------------------------
    features_all = [raw_row_to_features(row) for row in data.to_dict("records")]
    feats_train = [features_all[i] for i in train_idx]
    feats_val = [features_all[i] for i in val_idx]
    feats_test = [features_all[i] for i in test_idx]
    y_train, y_val, y_test = y_all[train_idx], y_all[val_idx], y_all[test_idx]

    spec = design.fit_spec(feats_train)
    encoder = design.Encoder(spec)
    X_train, X_val, X_test = (encoder.transform(f) for f in (feats_train, feats_val, feats_test))
    mean = X_train.mean(axis=0)
    scale = X_train.std(axis=0)
    scale[scale < 1e-9] = 1.0
    Z_train, Z_val = (X_train - mean) / scale, (X_val - mean) / scale
    log(f"Design matrix: {X_train.shape[1]} columns")

    # ---- 4. deployed model: logistic regression --------------------------------------
    selection = []
    best: tuple[float, float, LogisticRegression] | None = None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for C in C_GRID:
            candidate = LogisticRegression(C=C, class_weight="balanced", solver="lbfgs", max_iter=500)
            candidate.fit(Z_train, y_train)
            auc = roc_auc_score(y_val, candidate.decision_function(Z_val))
            selection.append({"C": C, "validation_roc_auc": _r(auc)})
            log(f"  logistic regression C={C}: validation ROC AUC {auc:.4f}")
            if best is None or auc > best[0] + 1e-5:
                best = (auc, C, candidate)
    assert best is not None
    _, best_C, lr = best
    coef = lr.coef_[0].astype(np.float64)
    intercept = float(lr.intercept_[0])
    val_scores = intercept + Z_val @ coef
    calib_a, calib_b = _platt(val_scores, y_val)

    share_mean = design.utilisation_shares(design.utilisation_counts(feats_train)).mean(axis=0)
    base_rate = float(y_train.mean())
    trained_at = datetime.now(timezone.utc)
    version = f"readmit-lr-{trained_at:%Y.%m.%d}"

    val_prob = _sigmoid(calib_a * val_scores + calib_b).round(4)
    thresholds = {tier: _r(np.percentile(val_prob, pct)) for tier, pct in TIER_PERCENTILES.items()}
    artifact = {
        "format": ARTIFACT_FORMAT, "model_version": version, "spec": spec,
        "mean": mean, "scale": scale, "coef": coef, "intercept": intercept,
        "calib_a": calib_a, "calib_b": calib_b, "share_mean": share_mean, "base_rate": base_rate,
        "thresholds": thresholds, "validation_probabilities": np.sort(val_prob),
        "trained_at": trained_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    model = ScoringModel(artifact)
    p_test = model.probabilities(X_test).round(4)
    contributions = model.contributions(X_test, feats_test)
    additive_error = float(np.max(np.abs(contributions.sum(axis=1) + intercept - model.log_odds(X_test))))
    assert additive_error < 1e-8, f"contributions do not reproduce the score (max error {additive_error})"
    log(f"Chosen C={best_C}; Platt calibration a={calib_a:.3f} b={calib_b:.3f}; "
        f"additivity check max error {additive_error:.2e}")

    # ---- 5. benchmarks ---------------------------------------------------------------
    gb_probe = HistGradientBoostingClassifier(
        learning_rate=0.05, max_iter=400, max_leaf_nodes=15, min_samples_leaf=80, l2_regularization=1.0,
        class_weight="balanced", early_stopping=False, random_state=RANDOM_STATE,
    )
    gb_probe.fit(X_train, y_train)
    staged = [roc_auc_score(y_val, s) for s in gb_probe.staged_decision_function(X_val)]
    gb_iterations = int(np.argmax(staged)) + 1
    gb = HistGradientBoostingClassifier(
        learning_rate=0.05, max_iter=gb_iterations, max_leaf_nodes=15, min_samples_leaf=80,
        l2_regularization=1.0, class_weight="balanced", early_stopping=False, random_state=RANDOM_STATE,
    )
    gb.fit(X_train, y_train)
    gb_a, gb_b = _platt(gb.decision_function(X_val), y_val)
    p_gb = _sigmoid(gb_a * gb.decision_function(X_test) + gb_b)
    log(f"  gradient boosting: {gb_iterations} iterations, validation ROC AUC {max(staged):.4f}")

    def inpatient_only(feats: list[dict[str, Any]]) -> np.ndarray:
        return np.log1p(np.array([[f["number_inpatient"]] for f in feats], dtype=float))

    base_model = LogisticRegression(C=1e6, class_weight="balanced", max_iter=1000)
    base_model.fit(inpatient_only(feats_train), y_train)
    base_a, base_b = _platt(base_model.decision_function(inpatient_only(feats_val)), y_val)
    p_base = _sigmoid(base_a * base_model.decision_function(inpatient_only(feats_test)) + base_b)

    # ---- 6. evaluation on the test split ---------------------------------------------
    prevalence = float(y_test.mean())
    metrics = {
        **_basic_metrics(y_test, p_test),
        "log_loss": _r(log_loss(y_test, np.clip(p_test, 1e-6, 1 - 1e-6)), 5),
        "prevalence": _r(prevalence),
        "n_test": int(len(y_test)),
    }
    benchmarks = [
        {"name": "Logistic regression (deployed)", **_basic_metrics(y_test, p_test), "deployed": True},
        {"name": "Gradient boosting (HistGradientBoosting)", **_basic_metrics(y_test, p_gb), "deployed": False},
        {"name": "Prior-admissions-only baseline", **_basic_metrics(y_test, p_base), "deployed": False},
    ]

    bounds = [("low", 0.0, thresholds["moderate"]), ("moderate", thresholds["moderate"], thresholds["high"]),
              ("high", thresholds["high"], thresholds["critical"]), ("critical", thresholds["critical"], None)]
    tiers = []
    for tier, low, high in bounds:
        mask = (p_test >= low) & ((p_test < high) if high is not None else True)
        rate = float(y_test[mask].mean()) if mask.any() else 0.0
        tiers.append({
            "tier": tier, "min_probability": _r(low), "max_probability": _r(high) if high is not None else None,
            "share_pct": _r(100.0 * mask.mean(), 2), "observed_rate": _r(rate), "lift": _r(rate / prevalence, 2),
        })

    confusion = [
        _confusion("moderate+", thresholds["moderate"], y_test, p_test),
        _confusion("high+ (review required)", thresholds["high"], y_test, p_test),
        _confusion("critical", thresholds["critical"], y_test, p_test),
    ]

    decile_cut = float(np.percentile(p_test, 90))
    top = p_test >= decile_cut
    top_decile = {
        "threshold": _r(decile_cut), "share_pct": _r(100.0 * top.mean(), 2),
        "precision": _r(y_test[top].mean()), "recall": _r(y_test[top].sum() / y_test.sum()),
        "lift": _r(y_test[top].mean() / prevalence, 2),
    }

    importance = np.abs(contributions).mean(axis=0)
    importance_total = float(importance.sum())
    global_importance = sorted(
        ({"feature": key, "label": explain.DRIVER_LABELS[key], "importance": _r(importance[i]),
          "importance_pct": _r(100.0 * importance[i] / importance_total, 2), "category": DRIVER_FEATURES[key]}
         for i, key in enumerate(design.DRIVER_KEYS)),
        key=lambda item: -item["importance"],
    )

    edges = [round(0.025 * i, 3) for i in range(20)] + [1.0]
    score_distribution = []
    for i in range(20):
        upper_inclusive = i == 19
        mask = (p_test >= edges[i]) & ((p_test <= edges[i + 1]) if upper_inclusive else (p_test < edges[i + 1]))
        score_distribution.append({"bin_lower": edges[i], "bin_upper": edges[i + 1],
                                   "count": int(mask.sum()), "readmitted": int(y_test[mask].sum())})

    gap = benchmarks[1]["roc_auc"] - benchmarks[0]["roc_auc"]
    excluded_labels = ", ".join(f"{i} ({codes.DISCHARGE_DISPOSITIONS[i]})"
                                for i in sorted(codes.EXCLUDED_DISCHARGE_DISPOSITIONS))
    card: dict[str, Any] = {
        "model_version": version,
        "algorithm": "Logistic regression (L2, class-weighted) with Platt (sigmoid) calibration",
        "explanation_method": (
            "Exact additive log-odds contributions of the deployed logistic regression, relative to the average "
            "training patient and grouped by source feature (one-hot and engineered columns summed into their "
            "parent; the prior-visits total is split between inpatient, emergency and outpatient counts with an "
            "exact Shapley split). Contributions plus the baseline log-odds reproduce the uncalibrated score "
            "exactly; no sampling or surrogate model is involved (SHAP is not used)."
        ),
        "trained_at": artifact["trained_at"],
        "dataset": {
            "name": "UCI Diabetes 130-US Hospitals for Years 1999-2008",
            "source_url": SOURCE_URL,
            "n_encounters_raw": int(n_raw),
            "n_encounters_used": int(len(data)),
            "n_patients": int(data["patient_nbr"].nunique()),
            "n_train": int(len(train_idx)),
            "n_validation": int(len(val_idx)),
            "n_test": int(len(test_idx)),
            "exclusions": [
                f"{int(excluded.sum()):,} encounters with a death or hospice discharge disposition "
                f"(ids {excluded_labels}) because they cannot be readmitted",
            ] + (["QUICK MODE: subsample of 12,000 patients, not the full dataset"] if quick else []),
            "target": 'readmitted == "<30" (readmission within 30 days of discharge)',
            "positive_rate": _r(y_all.mean()),
            "split": "grouped by patient_nbr, 70/10/20",
        },
        "features": feature_schema(),
        "thresholds": thresholds,
        "tier_policy": (
            "Tier cut-offs are fixed at training time from the calibrated score distribution of the validation "
            "split: critical = at or above the 95th percentile (top 5% of patients), high = 80th to 95th "
            "percentile (next 15%), moderate = 50th to 80th percentile (next 30%), low = below the median. "
            "High and critical flags require clinician review. The cut-offs are capacity-based: they keep the "
            "review workload at about one patient in five; observed readmission rates per tier are measured on "
            "the held-out test split."
        ),
        "tiers": tiers,
        "metrics": metrics,
        "roc_curve": _roc_points(y_test, p_test),
        "pr_curve": _pr_points(y_test, p_test),
        "calibration": _calibration_bins(y_test, p_test),
        "confusion": confusion,
        "global_importance": global_importance,
        "fairness": _fairness(feats_test, y_test, p_test, thresholds["high"]),
        "benchmarks": benchmarks,
        "score_distribution": score_distribution,
        "intended_use": (
            "Decision support for care coordinators and clinicians: ranks adult diabetic inpatients by estimated "
            "risk of an unplanned readmission within 30 days of discharge so that transitional-care resources go "
            "to the patients most likely to benefit. It does not diagnose, does not decide discharge, and every "
            "high or critical flag and every intervention plan must be reviewed by a clinician."
        ),
        "limitations": [
            "Trained on US hospital data from 1999-2008 (130 hospitals); practice patterns, coding (ICD-9) and "
            "populations differ from a present-day hospital, so the model must be re-validated locally before "
            "any real use.",
            "Covers inpatient encounters of patients with diabetes only; it is not validated for other populations.",
            "No vital signs, lab values beyond HbA1c / glucose categories, clinical notes, functional status or "
            "social determinants are available in the dataset; the social screening flags shown in the app are "
            "synthetic and are not model inputs.",
            f"Discrimination is modest, as is typical for this dataset: test ROC AUC {metrics['roc_auc']:.3f} "
            f"(gradient boosting benchmark {benchmarks[1]['roc_auc']:.3f}, difference {gap:+.3f}). The score "
            "prioritises attention; it cannot rule readmission in or out for an individual.",
            "The logistic model was deployed instead of gradient boosting because its per-patient explanations "
            "are exact; the benchmark table shows what that choice costs in accuracy.",
            "Drivers describe statistical associations in historical data, not causes; changing a factor in the "
            "what-if simulator shows how the score would change, not a guaranteed change in outcome.",
            "Demographic attributes (age, gender, race, payer) are model inputs; the fairness table reports "
            "performance and flag rates per group and should be reviewed before deployment.",
            "Calendar dates, patient identities and contact details in the application are synthetic; the "
            "dataset contains no dates, so trends over time in the dashboard are illustrative.",
        ],
        # Additional, non-contract information (safe to ignore by consumers).
        "extras": {
            "top_decile": top_decile,
            "roc_auc_ci95_bootstrap": _bootstrap_auc_interval(y_test, p_test),
            "calibration_method": "Platt scaling fitted on the validation split",
            "calibration_slope": _r(calib_a),
            "calibration_intercept": _r(calib_b),
            "class_imbalance": "class_weight='balanced' during fitting, then probability calibration",
            "hyperparameter_selection": selection,
            "chosen_C": best_C,
            "gradient_boosting_iterations": gb_iterations,
            "n_model_columns": int(X_train.shape[1]),
            "validation_roc_auc": _r(roc_auc_score(y_val, val_prob)),
            "random_state": RANDOM_STATE,
            "quick_mode": quick,
            "fairness_age_groups_note": "Age groups follow the dataset's 10-year bands (<40, 40-59, 60-69, 70-79, 80+).",
        },
    }

    # ---- 7. write ----------------------------------------------------------------------
    if write:
        settings.model_dir.mkdir(parents=True, exist_ok=True)
        settings.processed_dir.mkdir(parents=True, exist_ok=True)
        joblib.dump(artifact, settings.model_path, compress=3)
        with open(settings.model_card_path, "w", encoding="utf-8") as handle:
            json.dump(card, handle, indent=2, ensure_ascii=False)
        data.iloc[test_idx].to_csv(settings.holdout_csv, index=False)
        log(f"Wrote {settings.model_path.name}, {settings.model_card_path.name}, {settings.holdout_csv.name} "
            f"({len(test_idx):,} rows)")

    if verbose:
        print("\n=== Held-out test metrics ===")
        for bench in benchmarks:
            print(f"  {bench['name']:<42} ROC AUC {bench['roc_auc']:.4f}  PR AUC {bench['pr_auc']:.4f}  "
                  f"Brier {bench['brier']:.5f}")
        print(f"  prevalence {prevalence:.4f}, n_test {len(y_test):,}, log loss {metrics['log_loss']:.5f}, "
              f"ROC AUC 95% CI {card['extras']['roc_auc_ci95_bootstrap']}")
        print(f"  thresholds: {thresholds}")
        for tier in tiers:
            print(f"  tier {tier['tier']:<9} share {tier['share_pct']:5.1f}%  observed {tier['observed_rate']:.4f}  "
                  f"lift {tier['lift']:.2f}")
        for row in confusion:
            print(f"  {row['label']:<24} precision {row['precision']:.4f} recall {row['recall']:.4f} "
                  f"flagged {row['flagged_pct']:.1f}%  tp {row['tp']} fp {row['fp']} fn {row['fn']} tn {row['tn']}")
        print(f"  top decile: precision {top_decile['precision']:.4f} recall {top_decile['recall']:.4f} "
              f"lift {top_decile['lift']:.2f}")
        print(f"  total time {time.time() - started:.1f}s")
    return card


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train the 30-day readmission model (UCI Diabetes 130-US).")
    parser.add_argument("--quick", action="store_true",
                        help="Smoke run on a 12,000-patient subsample. Does not overwrite the artifacts "
                             "unless --write is also given.")
    parser.add_argument("--write", action="store_true", help="With --quick: write the artifacts anyway.")
    args = parser.parse_args(argv)
    train(quick=args.quick, write=(not args.quick) or args.write)
    return 0
