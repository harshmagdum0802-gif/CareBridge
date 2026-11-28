"""Deterministic clinician-facing risk narrative built from the model's drivers."""
from __future__ import annotations

from typing import Any

from app.ai import clinical as cx
from app.ai.util import join_list
from app.contracts import MODIFIABLE_DRIVER_FEATURES, PatientContext

_FLAG_LABELS = (
    ("lives_alone", "lives alone"), ("no_caregiver", "no caregiver at home"),
    ("transport_barrier", "transport barrier"), ("non_english_speaker", "prefers a language other than English"),
    ("ama_discharge", "leaving against medical advice"),
)


def _ordinal(value: float) -> str:
    whole = int(round(value))
    suffix = "th" if 10 <= whole % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(whole % 10, "th")
    return f"{whole}{suffix}"


def analyse(context: PatientContext) -> dict[str, Any]:
    """Structured risk analysis: which drivers push the score up or down and which are actionable."""
    increasing = cx.increasing_drivers(context)
    decreasing = cx.decreasing_drivers(context)
    modifiable = [d["feature"] for d in increasing if d["feature"] in MODIFIABLE_DRIVER_FEATURES]
    fixed = [d["feature"] for d in increasing if d["feature"] not in MODIFIABLE_DRIVER_FEATURES]
    social = [label for name, label in _FLAG_LABELS if cx.flag(context, name)]
    return {
        "tier": cx.tier(context), "model_tier": context["risk"].get("tier"),
        "probability": context["risk"].get("probability"), "percentile": context["risk"].get("percentile"),
        "top_increasing": [d["feature"] for d in increasing[:3]],
        "modifiable_drivers": modifiable, "fixed_drivers": fixed,
        "protective_drivers": [d["feature"] for d in decreasing[:3]],
        "social_context": social,
    }


def narrative(context: PatientContext) -> str:
    risk = context["risk"]
    tier = cx.tier(context)
    probability = float(risk.get("probability") or 0.0)
    baseline = float(risk.get("baseline_probability") or 0.0)
    percentile = float(risk.get("percentile") or 0.0)
    increasing = cx.increasing_drivers(context)
    decreasing = cx.decreasing_drivers(context)

    lines = [f"**{tier.capitalize()} readmission risk.** The model estimates a {probability * 100:.0f}% chance of "
             f"readmission within 30 days ({_ordinal(percentile)} percentile; cohort base rate {baseline * 100:.0f}%)."]
    if risk.get("tier") and risk.get("tier") != tier:
        lines.append(f"The model tier was {risk['tier']}; a clinician set the effective tier to {tier}.")

    if increasing:
        lines.append("")
        lines.append("**What pushes the score up**")
        for drv in increasing[:5]:
            kind = "modifiable" if drv["feature"] in MODIFIABLE_DRIVER_FEATURES else "fixed"
            explanation = str(drv.get("explanation") or "").strip()
            lines.append(f"- **{drv['label']}** ({drv['value']}, {kind}): {explanation}".rstrip(": "))
    if decreasing:
        lines.append("")
        lines.append("**What pulls it down**")
        for drv in decreasing[:2]:
            lines.append(f"- {drv['label']} ({drv['value']})")

    modifiable = [d["label"].lower() for d in increasing if d["feature"] in MODIFIABLE_DRIVER_FEATURES]
    fixed = [d["label"].lower() for d in increasing if d["feature"] not in MODIFIABLE_DRIVER_FEATURES]
    lines.append("")
    if modifiable:
        lines.append(f"**Actionable before discharge:** {join_list(modifiable[:4])}.")
    else:
        lines.append("**Actionable before discharge:** none of the leading drivers is directly modifiable.")
    if fixed:
        lines.append(f"**Not modifiable (answer with closer follow-up):** {join_list(fixed[:4])}.")
    social = [label for name, label in _FLAG_LABELS if cx.flag(context, name)]
    if social:
        lines.append(f"**Context outside the model:** {join_list(social)}. These screening flags are not model "
                     "inputs but change what the plan needs.")
    lines.append("")
    lines.append("Drivers are associations in historical data, not causes. This is decision support: "
                 "a clinician must review the flag and the plan.")
    return "\n".join(lines)
