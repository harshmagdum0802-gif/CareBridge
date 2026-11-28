"""Backend test fixtures.

The backend tests run against a temporary SQLite database seeded from a small slice of the raw
dataset. By default the ML and AI packages are replaced by the stand-ins in tests/stubs (fast
and hermetic); tests/test_real_stack.py exercises the real packages when they are available.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import database
from app.services import agent_runs, ai_adapter, ml_adapter, seeding
from tests.stubs import fake_ai, fake_ml

SAMPLE_ROWS = 1500


def write_sample_csv(target: Path, rows: int = SAMPLE_ROWS) -> Path:
    """First `rows` rows of the raw dataset, in the raw column format (same format as holdout.csv)."""
    with settings.raw_data_csv.open(newline="", encoding="utf-8") as source, \
            target.open("w", newline="", encoding="utf-8") as sink:
        reader = csv.reader(source)
        writer = csv.writer(sink)
        for index, row in enumerate(reader):
            if index > rows:
                break
            writer.writerow(row)
    return target


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    folder = tmp_path_factory.mktemp("carebridge")
    path = folder / "test.db"
    database.configure(path)
    ml_adapter.use(predictor=fake_ml.predictor, features=fake_ml.features)
    ai_adapter.use(fake_ai)
    agent_runs.STEP_DELAY_MS = 0
    result = seeding.seed(reset=True, source_csv=write_sample_csv(folder / "sample.csv"), historical=500,
                          inpatient=40, post_discharge=60, pipeline_runs=2, log=lambda message: None)
    assert result["encounters"] == 600
    yield path
    database.configure(None)
    ml_adapter.use()
    ai_adapter.use()


@pytest.fixture()
def client(seeded_db: Path) -> Iterator[TestClient]:
    from app.main import app

    # No context manager: the lifespan (model loading, auto-seeding) is not run in tests.
    yield TestClient(app)


@pytest.fixture()
def db(seeded_db: Path) -> Iterator[database.Connection]:
    conn = database.connect()
    try:
        yield conn
    finally:
        conn.close()


def as_user(user_id: int) -> dict[str, str]:
    return {"X-User-Id": str(user_id)}


CLINICIAN = as_user(1)
COORDINATOR = as_user(6)
PHARMACIST = as_user(10)

HIGH_RISK_FEATURES: dict[str, Any] = {
    "time_in_hospital": 7, "admission_type_id": 1, "admission_source_id": 7, "discharge_disposition_id": 1,
    "num_lab_procedures": 58, "num_procedures": 1, "num_medications": 21, "number_inpatient": 5,
    "number_emergency": 3, "number_outpatient": 0, "diag_1": "428", "diag_2": "250.02", "diag_3": "585",
    "number_diagnoses": 9, "a1c_result": ">8", "medications": {"insulin": "Up", "metformin": "Steady"},
    "med_change": True, "diabetes_med": True,
}
LOW_RISK_FEATURES: dict[str, Any] = {
    "time_in_hospital": 2, "num_medications": 8, "number_inpatient": 0, "number_emergency": 0, "diag_1": "715",
    "number_diagnoses": 4, "medications": {}, "med_change": False, "diabetes_med": False,
}


def create_patient(client: TestClient, features: dict[str, Any] | None = None, **overrides: Any) -> dict[str, Any]:
    body = {"first_name": "Asha", "last_name": "Kulkarni", "age": 74, "gender": "Female", "preferred_language": "mr",
            "lives_alone": True, "features": features or HIGH_RISK_FEATURES, **overrides}
    response = client.post("/api/patients", json=body, headers=CLINICIAN)
    assert response.status_code == 201, response.text
    return response.json()
