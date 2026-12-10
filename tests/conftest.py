"""Shared pytest fixtures for AML TMS alert investigation tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from aml_tms.config import InvestigationConfig
from aml_tms.contracts import ExecutionMode
from aml_tms.coordinator import InvestigationCoordinator
from aml_tms.database import init_and_seed_database
from aml_tms.tools import ReadOnlyToolbox


@pytest.fixture()
def seeded_db(tmp_path: Path) -> Path:
    """Create and seed an isolated SQLite database for each test."""
    return init_and_seed_database(tmp_path / "test_aml_tms.db", reset=True)


@pytest.fixture()
def toolbox(seeded_db: Path) -> ReadOnlyToolbox:
    """Bounded read-only toolbox bound to the isolated seeded database."""
    return ReadOnlyToolbox(seeded_db)


@pytest.fixture()
def offline_coordinator(seeded_db: Path) -> InvestigationCoordinator:
    """Coordinator configured for deterministic offline execution."""
    config = InvestigationConfig(
        db_path=seeded_db,
        execution_mode=ExecutionMode.OFFLINE,
    )
    return InvestigationCoordinator(config)
