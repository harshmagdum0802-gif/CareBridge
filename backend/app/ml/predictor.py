"""Public scoring facade (docs/INTERNAL_INTERFACES.md section 1.3).

Importing this module is cheap and never fails: numpy / joblib and the artifact are only
loaded on first use. All functions are synchronous and thread-safe.
"""
from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any, Mapping

from app.config import settings
from app.contracts import ModelCard, RiskPrediction, RiskTier, TierThresholds, WhatIfChange, WhatIfResult
from app.ml import explain
from app.ml.features import FEATURE_DEFAULTS, normalize_features

if TYPE_CHECKING:  # pragma: no cover
    from app.ml.model import ScoringModel

__all__ = [
    "ModelNotTrainedError", "load", "is_loaded", "is_available", "predict", "predict_batch", "what_if",
    "tier_for", "get_thresholds", "get_model_card", "model_version", "percentile_for",
]

#: Drivers with a smaller absolute log-odds contribution are not reported.
MIN_DRIVER_CONTRIBUTION = 0.005


class ModelNotTrainedError(RuntimeError):
    """Model artifact or model card missing. Backend maps it to HTTP 503 model_unavailable."""


_lock = threading.RLock()
_model: "ScoringModel | None" = None
_card: ModelCard | None = None


# --------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------

def is_available() -> bool:
    """True if the artifacts exist on disk (does not load them)."""
    return settings.model_path.is_file() and settings.model_card_path.is_file()


def is_loaded() -> bool:
    return _model is not None and _card is not None


def load(force: bool = False) -> None:
    """Load model.joblib + model_card.json into module state. Idempotent and thread-safe.
    Raises ModelNotTrainedError if the artifacts do not exist or cannot be read."""
    global _model, _card
    if is_loaded() and not force:
        return
    with _lock:
        if is_loaded() and not force:
            return
        if not is_available():
            raise ModelNotTrainedError(
                f"Model artifacts not found in {settings.model_dir}. Run: python scripts/train_model.py"
            )
        try:
            import joblib

            from app.ml.model import ScoringModel

            artifact = joblib.load(settings.model_path)
            model = ScoringModel(artifact)
            with open(settings.model_card_path, "r", encoding="utf-8") as handle:
                card = json.load(handle)
        except ModelNotTrainedError:
            raise
        except Exception as exc:  # corrupt or incompatible artifact
            raise ModelNotTrainedError(f"Model artifacts could not be loaded: {exc}") from exc
        _model, _card = model, card


def _get_model() -> "ScoringModel":
    if _model is None:
        load()
    assert _model is not None
    return _model


# --------------------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------------------

def predict_batch(features_list: list[Mapping[str, Any]], top_k: int = 8,
                  with_drivers: bool = True) -> list[RiskPrediction]:
    """Vectorised scoring, same order as the input. with_drivers=False returns drivers == []."""
    model = _get_model()
    if not features_list:
        return []
    normalized = [normalize_features(features) for features in features_list]
    X = model.transform(normalized)
    probabilities = model.probabilities(X).round(4)
    percentiles = model.percentiles(probabilities)
    contributions = model.contributions(X, normalized) if with_drivers and top_k > 0 else None

    results: list[RiskPrediction] = []
    for row, features in enumerate(normalized):
        probability = float(probabilities[row])
        drivers = []
        if contributions is not None:
            values = contributions[row]
            magnitudes = abs(values)
            total = float(magnitudes.sum())
            order = magnitudes.argsort()[::-1][:top_k]
            for index in order:
                magnitude = float(magnitudes[index])
                if magnitude < MIN_DRIVER_CONTRIBUTION:
                    break
                feature = _driver_keys()[int(index)]
                drivers.append(explain.build_driver(
                    len(drivers) + 1, feature, features, float(values[index]),
                    100.0 * magnitude / total if total > 0 else 0.0,
                ))
        results.append({
            "probability": probability,
            "risk_score": int(round(probability * 100)),
            "percentile": round(float(percentiles[row]), 1),
            "tier": model.tier(probability),  # type: ignore[typeddict-item]
            "baseline_probability": round(model.base_rate, 4),
            "model_version": model.version,
            "drivers": drivers,
        })
    return results


def predict(features: Mapping[str, Any], top_k: int = 8) -> RiskPrediction:
    """Score one encounter. `features` may be partial. Loads lazily."""
    return predict_batch([features], top_k=top_k, with_drivers=True)[0]


def what_if(features: Mapping[str, Any], overrides: Mapping[str, Any], top_k: int = 8) -> WhatIfResult:
    """Baseline = features; scenario = {**features, **overrides} (a `medications` override
    replaces the whole map). `changes` lists only keys whose normalised value differs."""
    baseline_features = normalize_features(features)
    scenario_features = normalize_features({**baseline_features, **dict(overrides or {})})
    baseline, scenario = predict_batch([baseline_features, scenario_features], top_k=top_k)

    changes: list[WhatIfChange] = []
    for key in FEATURE_DEFAULTS:
        before, after = baseline_features[key], scenario_features[key]  # type: ignore[literal-required]
        if before == after:
            continue
        if key == "medications":
            for name in sorted(set(before) | set(after), key=lambda n: (n != "insulin", n)):
                old, new = before.get(name, "No"), after.get(name, "No")
                if old != new:
                    changes.append({
                        "feature": f"medications.{name}",
                        "label": name[0].upper() + name[1:],
                        "before": explain._STATUS_TEXT[old],
                        "after": explain._STATUS_TEXT[new],
                    })
            continue
        changes.append({
            "feature": key,
            "label": explain.FEATURE_LABELS[key],
            "before": explain.feature_display(key, before),
            "after": explain.feature_display(key, after),
        })

    delta = round(scenario["probability"] - baseline["probability"], 4)
    relative = 100.0 * delta / baseline["probability"] if baseline["probability"] > 0 else 0.0
    return {
        "baseline": baseline,
        "scenario": scenario,
        "delta_probability": delta,
        "relative_change_pct": round(relative, 1),
        "tier_changed": baseline["tier"] != scenario["tier"],
        "changes": changes,
        "scenario_features": scenario_features,
    }


# --------------------------------------------------------------------------------------
# Thresholds, percentiles, model card
# --------------------------------------------------------------------------------------

def tier_for(probability: float) -> RiskTier:
    """The single place where probability -> tier is decided (thresholds from the model card)."""
    return _get_model().tier(float(probability))  # type: ignore[return-value]


def get_thresholds() -> TierThresholds:
    thresholds = _get_model().thresholds
    return {"moderate": thresholds["moderate"], "high": thresholds["high"], "critical": thresholds["critical"]}


def get_model_card() -> ModelCard:
    """Parsed model_card.json (cached). Treat the returned dict as read-only."""
    if _card is None:
        load()
    assert _card is not None
    return _card


def model_version() -> str:
    return _get_model().version


def percentile_for(probability: float) -> float:
    """Percentile (0..100) of a probability within the validation score distribution."""
    return round(_get_model().percentile(float(probability)), 1)


def _driver_keys() -> tuple[str, ...]:
    from app.ml.design import DRIVER_KEYS

    return DRIVER_KEYS
