"""Shared pytest fixtures for the native ADK 2.0 AML TMS workflow tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from aml_tms_agent.database import init_and_seed_database


@dataclass
class DummyToolContext:
    """Minimal ToolContext stub backed by plain state and artifact dicts."""

    state: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, Any] = field(default_factory=dict)

    async def save_artifact(
        self,
        filename: str,
        artifact: Any,
        custom_metadata: dict[str, Any] | None = None,
    ) -> int:
        self.artifacts[filename] = artifact
        return 0


@pytest.fixture()
def seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated seeded SQLite DB and isolated output dir for each test."""
    db_path = init_and_seed_database(tmp_path / "test_aml_tms.db", reset=True)
    monkeypatch.setenv("AML_TMS_DB_PATH", str(db_path))
    monkeypatch.setenv("AML_TMS_OUTPUT_DIR", str(tmp_path / "outputs"))
    return db_path


@pytest.fixture()
def tool_context() -> DummyToolContext:
    """Fresh session-state container for sub-agent tool handoff tests."""
    return DummyToolContext()
