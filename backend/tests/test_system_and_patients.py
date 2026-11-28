"""System endpoints, error envelope, patient directory, ingestion, encounter life-cycle, risk."""
from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import CLINICIAN, COORDINATOR, HIGH_RISK_FEATURES, LOW_RISK_FEATURES, create_patient


def test_health_and_status(client: TestClient) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    status = client.get("/api/system/status").json()
    assert status["llm"]["mode"] == "offline" and status["llm"]["key_present"] is False
    assert status["model"]["available"] is True and status["model"]["thresholds"]["critical"] > 0
    assert status["database"]["historical_encounters"] == 500
    assert status["database"]["active_encounters"] >= 100
    assert "Clinician review required" in status["disclaimer"]


def test_reference_data(client: TestClient) -> None:
    reference = client.get("/api/system/reference").json()
    assert len(reference["departments"]) == 12
    assert len(reference["intervention_catalog"]) == 15
    assert [tier["tier"] for tier in reference["tiers"]] == ["low", "moderate", "high", "critical"]
    assert [tier["review_required"] for tier in reference["tiers"]] == [False, False, True, True]
    assert {spec["key"] for spec in reference["feature_schema"]} >= {"time_in_hospital", "medications"}
    assert len(reference["users"]) == 15 and len(reference["languages"]) == 7


def test_identity_header(client: TestClient) -> None:
    assert client.get("/api/users/me").json()["id"] == 1                      # default = clinician 1
    assert client.get("/api/users/me", headers=COORDINATOR).json()["role"] == "coordinator"
    assert client.get("/api/users/me", headers={"X-User-Id": "9999"}).json()["id"] == 1
    assert {user["role"] for user in client.get("/api/users", params={"role": "nurse"}).json()} == {"nurse"}


def test_error_envelope(client: TestClient) -> None:
    for path in ("/api/encounters/999999", "/api/patients/999999", "/api/plans/999999", "/api/no/such/endpoint"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
    bad = client.get("/api/encounters/not-a-number")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_request"
    invalid = client.post("/api/patients", json={"gender": "Female", "features": {}})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error" and "age" in invalid.json()["error"]["details"]["fields"]


def test_patient_list_filters_and_paging(client: TestClient) -> None:
    page = client.get("/api/patients", params={"page_size": 10}).json()
    assert page["page_size"] == 10 and len(page["items"]) == 10 and page["total"] >= 100
    assert all(item["cohort"] == "active" for item in page["items"])
    risks = [item["risk"]["probability"] for item in page["items"]]
    assert risks == sorted(risks, reverse=True)                                # default sort: risk desc
    assert client.get("/api/patients", params={"page_size": 5000}).json()["page_size"] == 200
    historical = client.get("/api/patients", params={"cohort": "historical", "outcome": "readmitted_30d"}).json()
    assert historical["total"] > 0 and all(item["outcome"] == "readmitted_30d" for item in historical["items"])
    inpatients = client.get("/api/patients", params={"status": "inpatient", "tier": "high,critical"}).json()
    assert all(item["status"] == "inpatient" and item["risk"]["effective_tier"] in ("high", "critical")
               for item in inpatients["items"])
    first = page["items"][0]
    found = client.get("/api/patients", params={"q": first["mrn"]}).json()
    assert found["total"] == 1 and found["items"][0]["patient_id"] == first["patient_id"]
    detail = client.get(f"/api/patients/{first['patient_id']}").json()
    assert detail["current_encounter_id"] == first["encounter_id"]


def test_create_patient_scores_and_drafts_plan(client: TestClient) -> None:
    detail = create_patient(client)
    assert detail["patient"]["name"] == "Asha Kulkarni" and detail["patient"]["mrn"].startswith("MRN-")
    assert detail["encounter"]["status"] == "inpatient" and detail["encounter"]["department"] == "Cardiology"
    assert detail["features"]["age_band"] == "[70-80)" and detail["features"]["gender"] == "Female"
    assert [d["code"] for d in detail["diagnoses"]] == ["428", "250.02", "585"]
    assert detail["medications"][0]["name"] == "insulin" and detail["medications"][0]["change_text"] == "dose increased"
    assert detail["flags"]["lives_alone"] and detail["flags"]["polypharmacy"] and detail["flags"]["non_english_speaker"]
    risk = detail["risk"]
    assert risk["tier"] in ("high", "critical") and risk["review_required"] and risk["review_status"] == "pending"
    assert risk["drivers"] and risk["drivers"][0]["rank"] == 1
    # Mandatory review: the plan of a high-risk patient is a draft awaiting a clinician, never active.
    plan = detail["plan"]
    assert plan["status"] == "pending_review" and plan["is_active"] is False and plan["source"] == "rules"
    assert detail["active_plan_id"] is None and detail["tasks"] == []
    assert all(item["status"] == "proposed" for item in plan["interventions"])
    assert {ref["target_type"] for ref in detail["pending_reviews"]} == {"risk_flag", "plan"}
    # Citation ids are unified across the plan and every [C#] marker resolves.
    ids = [citation["id"] for citation in plan["citations"]]
    assert len(ids) == len(set(ids)) and len({c["chunk_id"] for c in plan["citations"]}) == len(ids)
    for intervention in plan["interventions"]:
        assert all(f"[{citation['id']}]" in intervention["rationale"] for citation in intervention["citations"])
        assert {citation["id"] for citation in intervention["citations"]} <= set(ids)
    actions = [event["action"] for event in client.get(f"/api/encounters/{detail['encounter']['id']}/timeline").json()]
    assert {"patient.created", "risk.scored", "plan.generated"} <= set(actions)


def test_create_patient_validation(client: TestClient) -> None:
    response = client.post("/api/patients", json={"age": 70, "gender": "Female",
                                                  "features": {"time_in_hospital": 40, "diag_1": "not-a-code",
                                                               "medications": {"aspirin": "Up"}}})
    assert response.status_code == 422
    fields = response.json()["error"]["details"]["fields"]
    assert fields["features.time_in_hospital"] == "must be between 1 and 14"
    assert "features.diag_1" in fields and "features.medications.aspirin" in fields
    expired = client.post("/api/patients", json={"age": 70, "gender": "Male", "features": {"discharge_disposition_id": 11}})
    assert expired.status_code == 422
    bad_gender = client.post("/api/patients", json={"age": 300, "gender": "X", "features": {}})
    assert set(bad_gender.json()["error"]["details"]["fields"]) >= {"age", "gender"}


def test_csv_template_and_upload(client: TestClient) -> None:
    template = client.get("/api/patients/upload/template")
    assert template.status_code == 200 and "attachment" in template.headers["content-disposition"]
    lines = template.text.strip().split("\n")
    assert len(lines) == 4 and lines[0].startswith("first_name,last_name")
    bad_row = lines[1].replace(",7,MC,", ",99,MC,")                           # time_in_hospital out of range
    assert bad_row != lines[1]
    payload = "\n".join([*lines, bad_row]) + "\n"
    response = client.post("/api/patients/upload", files={"file": ("patients.csv", payload, "text/csv")},
                           headers=COORDINATOR)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["rows_received"] == 4 and result["created"] == 3 and result["failed"] == 1
    assert result["errors"][0]["row"] == 4 and "time_in_hospital" in result["errors"][0]["message"]
    assert sum(result["tier_counts"].values()) == 3 and len(result["preview"]) == 3
    imported = client.get(f"/api/encounters/{result['encounter_ids'][0]}").json()
    assert imported["patient"]["source"] == "csv" and imported["risk"] is not None and imported["plan"] is not None
    empty = client.post("/api/patients/upload", files={"file": ("x.csv", "foo,bar\n1,2\n", "text/csv")})
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "bad_request"


def test_feature_update_rescores_and_escalates_plan(client: TestClient) -> None:
    detail = create_patient(client, LOW_RISK_FEATURES, first_name="Low", last_name="Risk", age=45, gender="Male")
    encounter_id = detail["encounter"]["id"]
    assert detail["risk"]["tier"] == "low" and detail["risk"]["review_status"] == "not_required"
    assert detail["plan"]["status"] == "draft"
    updated = client.patch(f"/api/encounters/{encounter_id}", json={
        "features": {"number_inpatient": 6, "number_emergency": 4},
        "patient": {"phone": "+91 90000 00000", "lives_alone": True}}, headers=CLINICIAN).json()
    assert updated["risk"]["tier"] in ("high", "critical") and updated["risk"]["trigger"] == "feature_update"
    assert updated["risk"]["review_status"] == "pending"
    assert updated["plan"]["status"] == "pending_review"       # the unreviewed draft now needs a clinician
    assert updated["patient"]["phone"] == "+91 90000 00000" and updated["patient"]["lives_alone"] is True
    history = client.get(f"/api/encounters/{encounter_id}/risk/history").json()
    assert len(history) == 2 and history[0]["is_current"] and not history[1]["is_current"]
    rescored = client.post(f"/api/encounters/{encounter_id}/rescore", headers=CLINICIAN)
    assert rescored.status_code == 200 and rescored.json()["trigger"] == "rescore"
    invalid = client.patch(f"/api/encounters/{encounter_id}", json={"coordinator_id": 1})
    assert invalid.status_code == 422                           # user 1 is not a coordinator


def test_discharge_and_outcome(client: TestClient) -> None:
    detail = create_patient(client)
    encounter_id = detail["encounter"]["id"]
    assert client.post(f"/api/encounters/{encounter_id}/outcome", json={"outcome": "not_readmitted"}).status_code == 409
    discharged = client.post(f"/api/encounters/{encounter_id}/discharge", json={}, headers=CLINICIAN)
    assert discharged.status_code == 200
    body = discharged.json()
    assert body["encounter"]["status"] == "discharged" and body["encounter"]["days_since_discharge"] == 0
    assert body["encounter"]["followup_window_ends"] is not None
    assert client.post(f"/api/encounters/{encounter_id}/discharge", json={}).status_code == 409
    outcome = client.post(f"/api/encounters/{encounter_id}/outcome", json={"outcome": "readmitted_30d", "notes": "ED"})
    assert outcome.status_code == 200
    assert outcome.json()["encounter"]["outcome"] == "readmitted_30d"
    assert outcome.json()["encounter"]["outcome_source"] == "manual"
    worklist_ids = [item["encounter_id"] for item in client.get("/api/worklist", params={"page_size": 200}).json()["items"]]
    assert encounter_id not in worklist_ids                     # outcome known: off the worklist


def test_what_if_and_adhoc_score(client: TestClient) -> None:
    detail = create_patient(client)
    response = client.post("/api/risk/what-if", json={
        "encounter_id": detail["encounter"]["id"], "overrides": {"number_inpatient": 0, "number_emergency": 0}})
    assert response.status_code == 200
    result = response.json()
    assert result["delta_probability"] < 0 and result["scenario"]["probability"] < result["baseline"]["probability"]
    assert {change["feature"] for change in result["changes"]} == {"number_inpatient", "number_emergency"}
    history = client.get(f"/api/encounters/{detail['encounter']['id']}/risk/history").json()
    assert len(history) == 1                                    # nothing persisted
    assert client.post("/api/risk/what-if", json={"overrides": {}}).status_code == 400
    assert client.post("/api/risk/what-if", json={"encounter_id": detail["encounter"]["id"],
                                                  "overrides": {"time_in_hospital": 99}}).status_code == 422
    scored = client.post("/api/risk/score", json={"features": HIGH_RISK_FEATURES}).json()
    assert 0 < scored["probability"] < 1 and scored["tier"] in ("high", "critical")
    assert client.get("/api/model/card").json()["model_version"] == scored["model_version"]
