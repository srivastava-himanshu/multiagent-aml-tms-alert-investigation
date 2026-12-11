"""Google ADK 2.0 Workflow graph, independent sub-agent, and AgentLoader verification tests."""

from __future__ import annotations

from pathlib import Path

from google.adk.agents import LlmAgent
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.models import Gemini
from google.adk.workflow import START, Workflow

from aml_tms_agent.agent import build_investigation_workflow, root_agent
from aml_tms_agent.config import DEFAULT_GEMINI_MODEL


def test_root_workflow_has_five_sequential_edges(seeded_db: Path) -> None:
    wf = build_investigation_workflow()
    assert isinstance(wf, Workflow)
    assert wf.name == "aml_tms_investigation_workflow"
    assert len(wf.edges) == 5

    # Verify exact sequential edge chain:
    # START -> auto_alert_agent -> customer_investigation_agent ->
    # transaction_profiler_agent -> negative_media_agent -> summary_agent
    edge_pairs = [(edge[0].name, edge[1].name) for edge in wf.edges]
    assert edge_pairs == [
        (START.name, "auto_alert_agent"),
        ("auto_alert_agent", "customer_investigation_agent"),
        ("customer_investigation_agent", "transaction_profiler_agent"),
        ("transaction_profiler_agent", "negative_media_agent"),
        ("negative_media_agent", "summary_agent"),
    ]

    for _, target_node in wf.edges:
        assert isinstance(target_node, LlmAgent)
        assert isinstance(target_node.model, Gemini)
        assert target_node.model.model == DEFAULT_GEMINI_MODEL == "gemini-3.8-flash"
        assert target_node.model.retry_options is not None
        assert 503 in (target_node.model.retry_options.http_status_codes or [])
        assert 429 in (target_node.model.retry_options.http_status_codes or [])
        assert target_node.disallow_transfer_to_parent is True
        assert target_node.disallow_transfer_to_peers is True
        assert len(target_node.tools) == 1


def test_workflow_respects_custom_gemini_model(seeded_db: Path) -> None:
    wf = build_investigation_workflow(model="gemini-2.5-flash-lite")
    for _, target_node in wf.edges:
        assert isinstance(target_node.model, Gemini)
        assert target_node.model.model == "gemini-2.5-flash-lite"


def test_adk_agent_loader_discovers_root_workflow(seeded_db: Path) -> None:
    loader = AgentLoader("aml_tms_agent")
    assert loader.list_agents() == ["aml_tms_agent"]
    loaded = loader.load_agent("aml_tms_agent")
    assert isinstance(loaded, Workflow)
    assert loaded.name == root_agent.name == "aml_tms_investigation_workflow"
