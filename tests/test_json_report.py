"""Isolated unit tests for `_json_report.py` rendering."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import Any

import pytest

from syrupy_matplotlib._json_report import generate_json_report
from syrupy_matplotlib._reporting import ResultCollector
from syrupy_matplotlib._reporting import ResultRecord
from syrupy_matplotlib._types import ImageMatchStatus

if TYPE_CHECKING:
    from pathlib import Path


def _populated_collector() -> ResultCollector:
    c = ResultCollector()
    c.record(
        ResultRecord(test_name="test_a", image_status=ImageMatchStatus.MATCH.value)
    )
    c.record(
        ResultRecord(
            test_name="test_b",
            image_status=ImageMatchStatus.DIFF.value,
            rms=5.0,
            tolerance=2.0,
            error_message="differs",
        )
    )
    return c


@pytest.fixture
def report(tmp_path: Path) -> dict[str, Any]:
    """The JSON report of `_populated_collector`, parsed."""
    out = generate_json_report(_populated_collector(), tmp_path)
    return json.loads(out.read_text())


def test_json_report_path_and_filename(tmp_path: Path) -> None:
    out = generate_json_report(_populated_collector(), tmp_path)
    assert out == tmp_path / "results.json"
    assert out.exists()


def test_json_report_metadata_version(report: dict[str, Any]) -> None:
    assert report["metadata"]["version"] == 3
    assert report["metadata"]["generator"] == "syrupy-matplotlib"


def test_json_report_summary_counts(report: dict[str, Any]) -> None:
    assert report["summary"] == {"total": 2, "passed": 1, "failed": 1}


def test_json_report_per_record_fields(report: dict[str, Any]) -> None:
    a = report["results"]["test_a"]
    b = report["results"]["test_b"]
    assert a["passed"] is True
    assert a["image_status"] == "match"
    assert b["passed"] is False
    assert b["rms"] == 5.0
    assert b["tolerance"] == 2.0
    assert b["error_message"] == "differs"


def test_json_report_creates_missing_dir(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "out"
    out = generate_json_report(_populated_collector(), target)
    assert out.exists()


def test_json_report_empty_collector(tmp_path: Path) -> None:
    out = generate_json_report(ResultCollector(), tmp_path)
    data = json.loads(out.read_text())
    assert data["summary"] == {"total": 0, "passed": 0, "failed": 0}
    assert data["results"] == {}
