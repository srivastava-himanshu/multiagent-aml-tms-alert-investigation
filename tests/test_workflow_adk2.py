"""Google ADK 2.0 Workflow graph, declarative Agent sub-agents, and AgentLoader verification tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from google.adk.agents import Agent
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.models import Gemini
from google.adk.workflow import START, Workflow

from aml_tms_agent.agent import root_agent
from aml_tms_agent.config import build_gemini_model, get_gemini_model_name


def test_root_workflow_has_five_sequential_edges(seeded_db: Path) -> None:
    assert isinstance(root_agent, Workflow)
    assert root_agent.name == "aml_tms_investigation_workflow"
    assert len(root_agent.edges) == 5

    # Verify exact sequential edge chain:
    # START -> auto_alert_agent -> customer_investigation_agent ->
    # transaction_profiler_agent -> negative_media_agent -> summary_agent
    edge_pairs = [(edge[0].name, edge[1].name) for edge in root_agent.edges]
    assert edge_pairs == [
        (START.name, "auto_alert_agent"),
        ("auto_alert_agent", "customer_investigation_agent"),
        ("customer_investigation_agent", "transaction_profiler_agent"),
        ("transaction_profiler_agent", "negative_media_agent"),
        ("negative_media_agent", "summary_agent"),
    ]

    for _, target_node in root_agent.edges:
        assert isinstance(target_node, Agent)
        assert isinstance(target_node.model, Gemini)
        assert target_node.model.model == get_gemini_model_name()
        assert target_node.model.retry_options is not None
        assert 503 in (target_node.model.retry_options.http_status_codes or [])
        assert 429 in (target_node.model.retry_options.http_status_codes or [])
        assert target_node.disallow_transfer_to_parent is True
        assert target_node.disallow_transfer_to_peers is True
        assert len(target_node.tools) == 1


def test_gemini_model_respects_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
    model = build_gemini_model()
    assert isinstance(model, Gemini)
    assert model.model == "gemini-2.5-flash-lite"


def test_adk_agent_loader_discovers_root_workflow(seeded_db: Path) -> None:
    loader = AgentLoader("aml_tms_agent")
    assert loader.list_agents() == ["aml_tms_agent"]
    loaded = loader.load_agent("aml_tms_agent")
    assert isinstance(loaded, Workflow)
    assert loaded.name == root_agent.name == "aml_tms_investigation_workflow"
