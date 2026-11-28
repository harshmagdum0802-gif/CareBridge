"""Application settings. FROZEN, architect-owned. Everyone imports `settings` from here.

Values come from environment variables, optionally loaded from backend/.env
(python-dotenv). Never read os.environ elsewhere in the code base.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR: Path = Path(__file__).resolve().parents[1]          # .../backend
PROJECT_ROOT: Path = BACKEND_DIR.parent

load_dotenv(BACKEND_DIR / ".env", override=False)


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value is not None and value.strip() != "" else default


def _env_int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _env_float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def _env_bool(name: str, default: bool) -> bool:
    return _env(name, "true" if default else "false").lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    app_name: str = "CareBridge AI - Readmission Risk & Care Coordination Assistant"
    app_version: str = "1.0.0"
    hospital_name: str = field(default_factory=lambda: _env("HOSPITAL_NAME", "CareBridge General Hospital"))
    callback_phone: str = field(default_factory=lambda: _env("CALLBACK_PHONE", "+91 20 5550 0100"))

    # ---- paths -------------------------------------------------------------------
    backend_dir: Path = BACKEND_DIR
    project_root: Path = PROJECT_ROOT
    raw_data_csv: Path = BACKEND_DIR / "data" / "raw" / "diabetic_data.csv"
    ids_mapping_csv: Path = BACKEND_DIR / "data" / "raw" / "IDS_mapping.csv"
    processed_dir: Path = BACKEND_DIR / "data" / "processed"
    #: Raw-format rows of the held-out TEST split, written by scripts/train_model.py.
    holdout_csv: Path = BACKEND_DIR / "data" / "processed" / "holdout.csv"
    model_dir: Path = BACKEND_DIR / "app" / "ml" / "artifacts"
    model_path: Path = BACKEND_DIR / "app" / "ml" / "artifacts" / "model.joblib"
    model_card_path: Path = BACKEND_DIR / "app" / "ml" / "artifacts" / "model_card.json"
    knowledge_base_dir: Path = BACKEND_DIR / "knowledge_base"
    frontend_dist: Path = PROJECT_ROOT / "frontend" / "dist"
    database_path: Path = field(
        default_factory=lambda: Path(_env("DATABASE_PATH", str(BACKEND_DIR / "data" / "app.db")))
    )

    # ---- LLM ---------------------------------------------------------------------
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-opus-5-5"))
    #: Cheaper model for short drafts (reminders, translations). Defaults to the main model.
    anthropic_fast_model: str = field(
        default_factory=lambda: _env("ANTHROPIC_FAST_MODEL", _env("ANTHROPIC_MODEL", "claude-opus-5-5"))
    )
    llm_max_tokens: int = field(default_factory=lambda: _env_int("LLM_MAX_TOKENS", 4000))
    llm_timeout_seconds: float = field(default_factory=lambda: _env_float("LLM_TIMEOUT_SECONDS", 90.0))
    #: Force the offline engine even when a key is present (demo safety switch).
    llm_force_offline: bool = field(default_factory=lambda: _env_bool("LLM_FORCE_OFFLINE", False))

    # ---- server ------------------------------------------------------------------
    host: str = field(default_factory=lambda: _env("HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("PORT", 8000))
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    # ---- seeding (scripts/seed.py) -------------------------------------------------
    seed_random_state: int = field(default_factory=lambda: _env_int("SEED_RANDOM_STATE", 42))
    seed_historical: int = field(default_factory=lambda: _env_int("SEED_HISTORICAL", 6000))
    seed_inpatient: int = field(default_factory=lambda: _env_int("SEED_INPATIENT", 140))
    seed_post_discharge: int = field(default_factory=lambda: _env_int("SEED_POST_DISCHARGE", 220))
    history_months: int = 12

    # ---- policy ------------------------------------------------------------------
    followup_window_days: int = 30
    #: Tiers whose risk flag and plan MUST be reviewed by a clinician.
    review_required_tiers: tuple[str, ...] = ("high", "critical")
    top_k_drivers: int = 8

    # ---- capacity defaults (assumptions, editable in the what-if simulator) ---------
    currency: str = field(default_factory=lambda: _env("CURRENCY", "USD"))
    cost_per_bed_day: float = field(default_factory=lambda: _env_float("COST_PER_BED_DAY", 2500.0))

    @property
    def llm_key_present(self) -> bool:
        return bool(self.anthropic_api_key)


settings = Settings()
