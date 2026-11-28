"""The AI test suite lives next to the code in app/ai/tests. This folder re-exports it so that
`python -m pytest tests` (the documented backend command) runs it too."""
from app.ai.tests.conftest import _offline_llm, copd, critical, low, make_live  # noqa: F401
