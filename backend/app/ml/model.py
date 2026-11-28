"""The deployed scoring model: a standardised logistic regression with Platt calibration.

`ScoringModel` wraps the plain-array artifact written by training (no pickled scikit-learn
estimators, so the artifact does not depend on the scikit-learn version at load time):

    log-odds z(x) = intercept + sum_j coef_j * (x_j - mean_j) / scale_j
    probability   = sigmoid(calib_a * z + calib_b)

Because z is additive in the columns, each column's contribution relative to the average
training patient is exactly coef_j * (x_j - mean_j) / scale_j. Columns are summed into
their parent driver key; the prior-visits-total column is split between the three
utilisation drivers with an exact Shapley split (design.utilisation_shares).

Internal to app.ml.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

import numpy as np

from app.ml import design

ARTIFACT_FORMAT = 1


class ScoringModel:
    def __init__(self, artifact: Mapping[str, Any]):
        if artifact.get("format") != ARTIFACT_FORMAT:
            raise ValueError(f"Unsupported model artifact format: {artifact.get('format')!r}")
        self.version: str = str(artifact["model_version"])
        self.encoder = design.Encoder(artifact["spec"])
        self.mean = np.asarray(artifact["mean"], dtype=np.float64)
        self.scale = np.asarray(artifact["scale"], dtype=np.float64)
        self.coef = np.asarray(artifact["coef"], dtype=np.float64)
        self.intercept = float(artifact["intercept"])
        self.calib_a = float(artifact["calib_a"])
        self.calib_b = float(artifact["calib_b"])
        self.share_mean = np.asarray(artifact["share_mean"], dtype=np.float64)
        self.base_rate = float(artifact["base_rate"])
        self.thresholds: dict[str, float] = {k: float(v) for k, v in artifact["thresholds"].items()}
        self.validation_probabilities = np.sort(np.asarray(artifact["validation_probabilities"], dtype=np.float64))
        if not (len(self.mean) == len(self.scale) == len(self.coef) == self.encoder.n_columns):
            raise ValueError("Model artifact is inconsistent with its design specification")
        self._weights = self.coef / self.scale                     # log-odds per raw unit of each column
        self._util_index = [design.DRIVER_INDEX[key] for key in design.UTILISATION_PARENTS]

    # ---- scoring -------------------------------------------------------------------
    def transform(self, features_list: Sequence[Mapping[str, Any]]) -> np.ndarray:
        return self.encoder.transform(features_list)

    def log_odds(self, X: np.ndarray) -> np.ndarray:
        return self.intercept + (X - self.mean) @ self._weights

    def calibrate(self, log_odds: np.ndarray) -> np.ndarray:
        return _sigmoid(self.calib_a * log_odds + self.calib_b)

    def probabilities(self, X: np.ndarray) -> np.ndarray:
        return self.calibrate(self.log_odds(X))

    # ---- explanation ---------------------------------------------------------------
    def contributions(self, X: np.ndarray, features_list: Sequence[Mapping[str, Any]]) -> np.ndarray:
        """(n, 24) signed log-odds contributions per driver key, relative to the average
        training patient. Row sums + intercept == log_odds(X) exactly (up to float error)."""
        per_column = (X - self.mean) * self._weights
        grouped = per_column @ self.encoder.group_matrix
        shares = design.utilisation_shares(design.utilisation_counts(features_list))
        total_weight = self._weights[self.encoder.total_index]
        grouped[:, self._util_index] += total_weight * (shares - self.share_mean)
        return grouped

    # ---- distribution helpers ------------------------------------------------------
    def percentile(self, probability: float) -> float:
        ranks = np.searchsorted(self.validation_probabilities, probability, side="right")
        return float(100.0 * ranks / len(self.validation_probabilities))

    def percentiles(self, probabilities: np.ndarray) -> np.ndarray:
        ranks = np.searchsorted(self.validation_probabilities, probabilities, side="right")
        return 100.0 * ranks / len(self.validation_probabilities)

    def tier(self, probability: float) -> str:
        if probability >= self.thresholds["critical"]:
            return "critical"
        if probability >= self.thresholds["high"]:
            return "high"
        if probability >= self.thresholds["moderate"]:
            return "moderate"
        return "low"


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(values, -40.0, 40.0)))
