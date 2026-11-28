"""System status and static reference data."""
from __future__ import annotations

import sqlite3
from typing import Any

from app.common import catalog, codes
from app.config import settings
from app.contracts import LANGUAGES
from app.db import database
from app.services import ai_adapter, followups, ml_adapter, reminders, users, util
from app.services.errors import ApiError

DISCLAIMER = ("Clinical decision support on de-identified public data. Synthetic names and contacts. "
              "Clinician review required.")
DATA_PROVENANCE = [
    "Clinical features, diagnoses, utilisation, medications and 30-day readmission outcomes: UCI Diabetes 130-US "
    "Hospitals dataset (1999-2008), real and de-identified",
    "Risk model, metrics, thresholds and drivers: computed by scripts/train_model.py on that dataset; the app is "
    "seeded only from the held-out test split, so every score shown is out-of-sample",
    "Patient names, MRNs, phone numbers, emails, exact ages, preferred languages: synthetic",
    "Social screening flags (lives alone, caregiver, transport): synthetic, not model inputs",
    "Calendar dates: synthetic (the dataset has none); historical outcomes are the real dataset labels",
    "Staff, department bed counts, intervention catalog, costs and assumed effect sizes: synthetic planning assumptions",
    "Seeded follow-up tasks, reminders and reviews: synthetic demo activity",
    "Reminder delivery is simulated: no message ever leaves this machine",
]
TIER_TEXT = {
    "low": ("Low", "Below the median risk. Standard discharge; review not required."),
    "moderate": ("Moderate", "Between the 50th and 80th percentile. Light-touch plan; a coordinator or clinician may approve."),
    "high": ("High", "Between the 80th and 95th percentile. Full plan, call within 48 hours, medication reconciliation. "
                     "Clinician review mandatory."),
    "critical": ("Critical", "Top 5% of risk. Full plan, home visit considered, call series. Clinician review mandatory."),
}


def model_status() -> dict[str, Any]:
    empty = {"available": False, "model_version": None, "algorithm": None, "trained_at": None, "roc_auc": None,
             "pr_auc": None, "brier": None, "thresholds": None}
    if not ml_adapter.is_available():
        return empty
    try:
        card = ml_adapter.model_card()
    except ApiError:
        return empty
    metrics = card.get("metrics") or {}
    return {
        "available": True, "model_version": card.get("model_version"), "algorithm": card.get("algorithm"),
        "trained_at": card.get("trained_at"), "roc_auc": metrics.get("roc_auc"), "pr_auc": metrics.get("pr_auc"),
        "brier": metrics.get("brier"), "thresholds": card.get("thresholds"),
    }


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    counts = conn.execute(
        "SELECT (SELECT COUNT(*) FROM patients) AS patients, (SELECT COUNT(*) FROM encounters) AS encounters,"
        " (SELECT COUNT(*) FROM encounters WHERE cohort = 'active') AS active,"
        " (SELECT COUNT(*) FROM encounters WHERE cohort = 'historical') AS historical"
    ).fetchone()
    return {
        "app_name": settings.app_name, "app_version": settings.app_version, "hospital_name": settings.hospital_name,
        "llm": ai_adapter.llm_status(), "model": model_status(), "knowledge_base": ai_adapter.kb_stats(),
        "database": {"patients": counts["patients"], "encounters": counts["encounters"],
                     "active_encounters": counts["active"], "historical_encounters": counts["historical"],
                     "seeded_at": database.get_meta(conn, "seeded_at")},
        "disclaimer": DISCLAIMER, "data_provenance": DATA_PROVENANCE, "server_time": util.now_iso(),
    }


def tier_infos() -> list[dict[str, Any]]:
    try:
        thresholds = ml_adapter.thresholds()
    except ApiError:
        return []
    bounds = [("low", 0.0, thresholds["moderate"]), ("moderate", thresholds["moderate"], thresholds["high"]),
              ("high", thresholds["high"], thresholds["critical"]), ("critical", thresholds["critical"], None)]
    return [
        {"tier": tier, "label": TIER_TEXT[tier][0], "min_probability": low, "max_probability": high,
         "review_required": tier in settings.review_required_tiers, "description": TIER_TEXT[tier][1]}
        for tier, low, high in bounds
    ]


def _choices(mapping: dict[Any, str]) -> list[dict[str, Any]]:
    return [{"value": key, "label": label} for key, label in mapping.items()]


def reference(conn: sqlite3.Connection) -> dict[str, Any]:
    departments = [{"name": row["name"], "beds": row["beds"]}
                   for row in conn.execute("SELECT name, beds FROM departments ORDER BY name")]
    if not departments:
        departments = [{"name": name, "beds": codes.DEPARTMENT_BEDS[name]} for name in codes.DEPARTMENTS]
    return {
        "departments": departments,
        "admission_types": _choices(codes.ADMISSION_TYPES),
        "discharge_dispositions": _choices({key: label for key, label in codes.DISCHARGE_DISPOSITIONS.items()
                                            if key not in codes.EXCLUDED_DISCHARGE_DISPOSITIONS}),
        "admission_sources": _choices(codes.ADMISSION_SOURCES),
        "payers": _choices(codes.PAYER_CODES),
        "races": list(codes.RACES), "genders": list(codes.GENDERS), "age_bands": list(codes.AGE_BANDS),
        "glucose_results": list(codes.GLUCOSE_RESULTS), "a1c_results": list(codes.A1C_RESULTS),
        "medications": [{"name": name, "drug_class": drug_class} for name, drug_class in codes.MEDICATION_CLASSES.items()],
        "diagnosis_groups": list(codes.DIAGNOSIS_GROUPS),
        "common_diagnoses": [{"code": code, "description": description, "group": codes.diagnosis_group(code)}
                             for code, description in codes.ICD9_DESCRIPTIONS.items()],
        "languages": _choices(dict(LANGUAGES)),
        "tiers": tier_infos(),
        "feature_schema": ml_adapter.feature_schema(),
        "intervention_catalog": list(catalog.INTERVENTION_CATALOG),
        "task_outcomes": _choices(followups.TASK_OUTCOMES),
        "reminder_purposes": _choices(reminders.PURPOSES),
        "users": users.list_users(conn),
        "currency": settings.currency,
    }
