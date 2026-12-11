"""Shared pytest fixtures for the native ADK 2.0 AML TMS workflow tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from aml_tms_agent.database import init_and_seed_database


@dataclass
class DummyToolContext:
    """Minimal ToolContext stub backed by a plain session state dict."""

    state: dict[str, Any] = field(default_factory=dict)


@pytest.fixture()
def seeded_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated seeded SQLite DB and bind AML_TMS_DB_PATH to it."""
    db_path = init_and_seed_database(tmp_path / "test_aml_tms.db", reset=True)
    monkeypatch.setenv("AML_TMS_DB_PATH", str(db_path))
    return db_path


@pytest.fixture()
def tool_context() -> DummyToolContext:
    """Fresh session-state container for sub-agent tool handoff tests."""
    return DummyToolContext()
