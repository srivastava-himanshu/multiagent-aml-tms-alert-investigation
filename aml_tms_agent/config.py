"""Configuration and Gemini model builder for the ADK 2.0 AML TMS Workflow."""

from __future__ import annotations

import os
from pathlib import Path

from google.adk.models import Gemini
from google.genai import types

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = _PROJECT_ROOT / "data" / "aml_tms.db"
DEFAULT_OUTPUT_DIR = _PROJECT_ROOT / "outputs"


def get_db_path() -> Path:
    """Resolve the active SQLite database path from environment or default."""
    return Path(os.getenv("AML_TMS_DB_PATH", str(DEFAULT_DB_PATH)))


def get_output_dir() -> Path:
    """Resolve the local directory for exported investigation dossiers."""
    return Path(os.getenv("AML_TMS_OUTPUT_DIR", str(DEFAULT_OUTPUT_DIR)))


def get_gemini_model_name() -> str:
    """Resolve the configured Gemini model ID from GEMINI_MODEL or default."""
    return os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)


def build_gemini_model(model: str | None = None) -> Gemini:
    """Construct a Google ADK Gemini model with exponential-backoff retries for 429/5xx."""
    model_name = model or get_gemini_model_name()
    return Gemini(
        model=model_name,
        retry_options=types.HttpRetryOptions(
            attempts=6,
            initial_delay=5.0,
            max_delay=35.0,
            exp_base=2.0,
            http_status_codes=[429, 500, 503, 504],
        ),
    )
