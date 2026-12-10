"""CLI end-to-end verification tests (JSON output, readable summary, missing alert handling)."""

from __future__ import annotations

import json
from pathlib import Path

from aml_tms.cli import main


def test_cli_json_output_for_alt_1001(seeded_db: Path, capsys) -> None:
    exit_code = main(
        ["--alert-id", "ALT-1001", "--mode", "offline", "--db", str(seeded_db), "--format", "json"]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["alert_id"] == "ALT-1001"
    assert payload["advisory_signal"] == "HIGH_PRIORITY_REVIEW"
    assert payload["disposition_authority"] == "HUMAN_REQUIRED"
    assert len(payload["audit_trail"]) == 4


def test_cli_summary_and_json_file_output(seeded_db: Path, tmp_path: Path, capsys) -> None:
    json_out = tmp_path / "dossier_alt_1002.json"
    exit_code = main(
        [
            "--alert-id",
            "ALT-1002",
            "--mode",
            "offline",
            "--db",
            str(seeded_db),
            "--format",
            "summary",
            "--json-out",
            str(json_out),
        ]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "INSUFFICIENT_DATA_ESCALATE" in captured.out
    assert "HUMAN_REQUIRED" in captured.out
    assert "Meridian Offshore Trading Ltd" in captured.out

    saved = json.loads(json_out.read_text(encoding="utf-8"))
    assert saved["alert_id"] == "ALT-1002"
    assert saved["advisory_signal"] == "INSUFFICIENT_DATA_ESCALATE"


def test_cli_missing_alert_returns_nonzero_exit_ac05(seeded_db: Path, capsys) -> None:
    exit_code = main(
        ["--alert-id", "ALT-9999", "--mode", "offline", "--db", str(seeded_db), "--format", "json"]
    )
    assert exit_code != 0
    captured = capsys.readouterr()
    assert "ALT-9999" in captured.err
