"""Configuration and runtime settings for the AML TMS investigation prototype."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from aml_tms.contracts import ExecutionMode

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
DEFAULT_DB_PATH = Path("data") / "aml_tms.db"


@dataclass(frozen=True)
class InvestigationConfig:
    """Immutable runtime settings for the investigation coordinator."""

    db_path: Path = DEFAULT_DB_PATH
    execution_mode: ExecutionMode = ExecutionMode.OFFLINE
    gemini_model: str = DEFAULT_GEMINI_MODEL
    app_name: str = "aml_tms_investigation"

    @classmethod
    def from_env(
        cls,
        *,
        db_path: str | Path | None = None,
        execution_mode: ExecutionMode | str | None = None,
        gemini_model: str | None = None,
    ) -> InvestigationConfig:
        """Build configuration from explicit overrides and environment variables."""
        resolved_db = Path(
            db_path if db_path is not None else os.getenv("AML_TMS_DB_PATH", str(DEFAULT_DB_PATH))
        )
        raw_mode = (
            execution_mode
            if execution_mode is not None
            else os.getenv("AML_TMS_EXECUTION_MODE", ExecutionMode.OFFLINE.value)
        )
        resolved_mode = (
            raw_mode if isinstance(raw_mode, ExecutionMode) else ExecutionMode(raw_mode)
        )
        resolved_model = (
            gemini_model
            if gemini_model is not None
            else os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        )
        return cls(
            db_path=resolved_db,
            execution_mode=resolved_mode,
            gemini_model=resolved_model,
        )
