"""Google ADK 2.0 Workflow DAG, parallel fan-out/JoinNode, declarative Agent, and AgentLoader tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from google.adk.agents import Agent
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.models import Gemini
from google.adk.workflow import START, JoinNode, Workflow

from aml_tms_agent.agent import join_parallel_investigations, root_agent
from aml_tms_agent.config import build_gemini_model, get_gemini_model_name


def test_root_workflow_has_parallel_profiling_and_media_with_join_node(seeded_db: Path) -> None:
    assert isinstance(root_agent, Workflow)
    assert root_agent.name == "aml_tms_investigation_workflow"
    assert isinstance(join_parallel_investigations, JoinNode)
    assert len(root_agent.edges) == 7

    # Verify diamond DAG:
    # START -> auto_alert_agent -> customer_investigation_agent
    #   ├─> transaction_profiler_agent ─┐
    #   └─> negative_media_agent       ─┴─> join_parallel_investigations -> summary_agent
    edge_pairs = [(edge[0].name, edge[1].name) for edge in root_agent.edges]
    assert edge_pairs == [
        (START.name, "auto_alert_agent"),
        ("auto_alert_agent", "customer_investigation_agent"),
        ("customer_investigation_agent", "transaction_profiler_agent"),
        ("customer_investigation_agent", "negative_media_agent"),
        ("transaction_profiler_agent", "join_parallel_investigations"),
        ("negative_media_agent", "join_parallel_investigations"),
        ("join_parallel_investigations", "summary_agent"),
    ]

    agent_nodes = {
        target_node.name: target_node
        for _, target_node in root_agent.edges
        if isinstance(target_node, Agent)
    }
    assert set(agent_nodes.keys()) == {
        "auto_alert_agent",
        "customer_investigation_agent",
        "transaction_profiler_agent",
        "negative_media_agent",
        "summary_agent",
    }

    for node in agent_nodes.values():
        assert isinstance(node.model, Gemini)
        assert node.model.model == get_gemini_model_name()
        assert node.model.retry_options is not None
        assert 503 in (node.model.retry_options.http_status_codes or [])
        assert 429 in (node.model.retry_options.http_status_codes or [])
        assert node.disallow_transfer_to_parent is True
        assert node.disallow_transfer_to_peers is True
        assert len(node.tools) == 1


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
