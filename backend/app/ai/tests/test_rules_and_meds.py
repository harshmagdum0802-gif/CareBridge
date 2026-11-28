"""Deterministic recommendation engine, plan header and medication safety rules."""
from __future__ import annotations

import re
import time

from app.ai import service
from app.ai.offline import meds, narrative
from app.ai.util import find_dose_instructions
from app.common.catalog import CATALOG_BY_TYPE
from app.contracts import DRIVER_FEATURES

PRIORITY = {"urgent": 0, "high": 1, "routine": 2}
KEYS = {"type", "title", "description", "rationale", "priority", "linked_drivers", "owner_role", "due_in_days",
        "citations", "source"}


def _check_common(context, items):
    assert all(set(item) == KEYS for item in items)
    types = [item["type"] for item in items]
    assert len(types) == len(set(types)), "duplicate intervention type"
    assert all(t in CATALOG_BY_TYPE for t in types)
    assert [PRIORITY[i["priority"]] for i in items] == sorted(PRIORITY[i["priority"]] for i in items)
    ids: list[str] = []
    flags = set(context["flags"])
    for item in items:
        assert item["source"] == "rules"
        assert item["owner_role"] == CATALOG_BY_TYPE[item["type"]]["owner_role"]
        assert item["citations"], f"{item['type']} has no citation"
        assert "[[" not in item["rationale"] and "[[" not in item["description"]
        referenced = set(re.findall(r"\[(C\d+)\]", item["rationale"]))
        assert referenced == {c["id"] for c in item["citations"]}
        ids += [c["id"] for c in item["citations"]]
        assert all(link in DRIVER_FEATURES or link in flags for link in item["linked_drivers"])
        assert not find_dose_instructions(item["rationale"] + " " + item["description"])
    by_id = {}
    for item in items:
        for citation in item["citations"]:
            assert by_id.setdefault(citation["id"], citation["chunk_id"]) == citation["chunk_id"]


def test_critical_patient_gets_intensive_plan(critical):
    items = service.recommend_interventions(critical)
    _check_common(critical, items)
    types = {item["type"] for item in items}
    assert 5 <= len(items) <= 7
    assert {"followup_call_series", "medication_reconciliation", "insulin_teaching", "home_visit",
            "clinician_discharge_review", "pcp_appointment_7d", "specialist_referral"} == types
    by_type = {item["type"]: item for item in items}
    assert by_type["medication_reconciliation"]["priority"] == "urgent"
    assert "21" in by_type["medication_reconciliation"]["rationale"]
    assert {"num_medications", "insulin"} <= set(by_type["medication_reconciliation"]["linked_drivers"])
    assert "number_inpatient" in by_type["followup_call_series"]["linked_drivers"]
    assert "lives_alone" in by_type["home_visit"]["linked_drivers"]
    assert by_type["specialist_referral"]["title"].startswith("Cardiology")
    assert by_type["home_visit"]["citations"][0]["doc_id"] == "home-visit-criteria"
    assert by_type["medication_reconciliation"]["citations"][0]["doc_id"] == "medication-reconciliation"


def test_high_and_low_tiers_scale_down(copd, low):
    high = service.recommend_interventions(copd)
    _check_common(copd, high)
    assert 4 <= len(high) <= 6
    high_types = {item["type"] for item in high}
    assert "followup_call_48h" in high_types and "social_work_referral" in high_types
    assert "clinician_discharge_review" not in high_types          # the patient is already home
    assert all("before discharge" not in item["description"] for item in high)

    items = service.recommend_interventions(low)
    _check_common(low, items)
    assert 1 <= len(items) <= 2
    assert items[0]["type"] == "discharge_teach_back"


def test_recommendations_are_deterministic_and_fast(critical):
    first = service.recommend_interventions(critical)
    started = time.perf_counter()
    second = service.recommend_interventions(critical)
    assert (time.perf_counter() - started) < 0.05
    assert first == second


def test_summarize_plan_reuses_intervention_citations(critical):
    items = service.recommend_interventions(critical)
    header = service.summarize_plan(critical, items)
    assert set(header) == {"summary", "rationale", "goals", "citations"}
    assert "Critical readmission risk" in header["summary"] and "clinician review" in header["summary"].lower()
    assert 3 <= len(header["goals"]) <= 6
    union = {c["id"] for item in items for c in item["citations"]}
    assert {c["id"] for c in header["citations"]} == union
    assert set(re.findall(r"\[(C\d+)\]", header["rationale"])) == union
    assert not find_dose_instructions(header["summary"] + header["rationale"])


def test_risk_narrative_separates_modifiable_from_fixed(critical):
    analysis = narrative.analyse(critical)
    assert analysis["top_increasing"] == ["number_inpatient", "primary_diagnosis", "insulin"]
    assert "insulin" in analysis["modifiable_drivers"] and "number_inpatient" in analysis["fixed_drivers"]
    text = narrative.narrative(critical)
    assert "Critical readmission risk" in text and "41%" in text
    assert "not causes" in text and "clinician must review" in text
    assert "lives alone" in text


def test_medication_rules_flag_the_known_risks(critical, copd, low):
    review = meds.review(critical)
    by_med = {finding["medication"]: finding for finding in review["findings"]}
    assert by_med["insulin"]["severity"] == "warning"
    assert by_med["metformin"]["severity"] == "warning" and "kidney" in by_med["metformin"]["issue"]
    assert by_med["regimen"]["severity"] == "caution" and "21" in by_med["regimen"]["issue"]
    assert review["reconciliation_required"] is True
    severities = [finding["severity"] for finding in review["findings"]]
    assert severities == sorted(severities, key=["warning", "caution", "info"].index)
    for finding in review["findings"]:
        assert finding["citations"], finding["medication"]
        assert "[[" not in finding["recommendation"]
        assert not find_dose_instructions(finding["issue"] + finding["recommendation"])
    assert not find_dose_instructions(review["summary"])

    copd_review = meds.review(copd)
    assert any(f["medication"] == "glipizide" and "sulfonylurea" in f["issue"] for f in copd_review["findings"])

    low_review = meds.review(low)
    assert [f["severity"] for f in low_review["findings"]] == ["info"]
    assert low_review["reconciliation_required"] is False


def test_glitazone_with_heart_failure_is_flagged(critical):
    critical["features"]["medications"]["pioglitazone"] = "Steady"
    critical["medications"].append({"name": "pioglitazone", "drug_class": "Thiazolidinedione", "status": "Steady",
                                    "change_text": "continued, no change"})
    review = meds.review(critical)
    finding = next(f for f in review["findings"] if f["medication"] == "pioglitazone")
    assert finding["severity"] == "warning" and "fluid retention" in finding["issue"]
    assert finding["citations"][0]["doc_id"] == "heart-failure-discharge"
