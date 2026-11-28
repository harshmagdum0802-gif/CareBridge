"""Train the readmission model and write the artifacts.

Usage (from backend/):
    .venv\\Scripts\\python.exe scripts/train_model.py            full training, writes artifacts
    .venv\\Scripts\\python.exe scripts/train_model.py --quick    smoke run on a subsample, writes nothing

Writes app/ml/artifacts/model.joblib, app/ml/artifacts/model_card.json and
data/processed/holdout.csv (the raw-format rows of the held-out test split).
The logic lives in app/ml/training.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ml.training import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
