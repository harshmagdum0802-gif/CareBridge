"""The ONE place where the backend touches the ML package (docs/INTERNAL_INTERFACES.md section 1).

Everything else in `app.services` / `app.api` calls these functions. The real modules
(`app.ml.predictor`, `app.ml.features`) are imported lazily so the application starts even when
the model has not been trained. Tests may inject stand-ins with `use(...)`.
"""
from __future__ import annotations

import importlib
from types import ModuleType
from typing import Any, Mapping

from app.services.errors import ModelUnavailable, ValidationFailed

_predictor: Any = None
_features: Any = None
_injected = False


def use(predictor: Any = None, features: Any = None) -> None:
    """Inject replacement modules (tests only). `use()` with no arguments restores the real ones."""
    global _predictor, _features, _injected
    _predictor, _features = predictor, features
    _injected = predictor is not None or features is not None


def _import(name: str) -> ModuleType:
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise ModelUnavailable(f"The ML package is not installed ({name}): {exc}") from exc


def predictor() -> Any:
    global _predictor
    if _predictor is None:
        _predictor = _import("app.ml.predictor")
    return _predictor


def features_module() -> Any:
    global _features
    if _features is None:
        _features = _import("app.ml.features")
    return _features


def _call(function: Any, *args: Any, **kwargs: Any) -> Any:
    """Run an ML function and translate its documented exceptions."""
    not_trained: type[BaseException] = getattr(predictor(), "ModelNotTrainedError", RuntimeError)
    try:
        invalid: type[BaseException] = getattr(features_module(), "FeatureValidationError", ValueError)
    except ModelUnavailable:
        invalid = ValueError
    try:
        return function(*args, **kwargs)
    except invalid as exc:
        errors = getattr(exc, "errors", None) or {"features": str(exc)}
        raise ValidationFailed({f"features.{key}": str(message) for key, message in errors.items()},
                               "Invalid patient features") from exc
    except not_trained as exc:
        raise ModelUnavailable(str(exc) or "Model artifact not available") from exc


def is_available() -> bool:
    try:
        return bool(predictor().is_available())
    except Exception:  # noqa: BLE001 - any failure means "no model"
        return False


def load() -> bool:
    """Load the model at start-up. Returns False (instead of raising) when it is missing."""
    try:
        _call(predictor().load)
        return True
    except ModelUnavailable:
        return False


def predict(features: Mapping[str, Any], top_k: int = 8) -> dict[str, Any]:
    return _call(predictor().predict, features, top_k=top_k)


def predict_batch(features_list: list[Mapping[str, Any]], top_k: int = 8, with_drivers: bool = True) -> list[dict[str, Any]]:
    if not features_list:
        return []
    return _call(predictor().predict_batch, features_list, top_k=top_k, with_drivers=with_drivers)


def what_if(features: Mapping[str, Any], overrides: Mapping[str, Any], top_k: int = 8) -> dict[str, Any]:
    return _call(predictor().what_if, features, overrides, top_k=top_k)


def tier_for(probability: float) -> str:
    return _call(predictor().tier_for, probability)


def thresholds() -> dict[str, float]:
    return dict(_call(predictor().get_thresholds))


def model_card() -> dict[str, Any]:
    return _call(predictor().get_model_card)


def model_version() -> str:
    return _call(predictor().model_version)


def normalize_features(partial: Mapping[str, Any]) -> dict[str, Any]:
    module = features_module()
    return _call(module.normalize_features, partial)


def raw_row_to_features(row: Mapping[str, Any]) -> dict[str, Any]:
    module = features_module()
    return _call(module.raw_row_to_features, row)


def feature_schema() -> list[dict[str, Any]]:
    try:
        return list(features_module().feature_schema())
    except ModelUnavailable:
        return []


def feature_defaults() -> dict[str, Any]:
    try:
        return dict(features_module().FEATURE_DEFAULTS)
    except ModelUnavailable:
        return {}
