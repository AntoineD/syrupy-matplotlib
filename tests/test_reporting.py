"""Tests for _reporting.py: data model and result collection."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from syrupy_matplotlib._reporting import ResultCollector
from syrupy_matplotlib._reporting import ResultRecord
from syrupy_matplotlib._types import ImageMatchStatus
from syrupy_matplotlib._types import ImageResult


def _passed_result() -> ImageResult:
    return ImageResult(
        status=ImageMatchStatus.MATCH,
        tolerance=2.0,
        actual_path=Path("/tmp/result.png"),
        baseline_path=Path("/tmp/baseline.png"),
    )


def _failed_result() -> ImageResult:
    return ImageResult(
        status=ImageMatchStatus.DIFF,
        rms=12.3,
        tolerance=2.0,
        actual_path=Path("/tmp/result.png"),
        baseline_path=Path("/tmp/baseline.png"),
        diff_path=Path("/tmp/diff.png"),
        error_message="Images differ",
    )


def test_record_from_passed_result() -> None:
    record = ResultRecord.from_image_result("test::foo", _passed_result())
    assert record.test_name == "test::foo"
    assert record.passed is True
    assert record.image_status == "match"
    assert record.error_message is None


def test_record_from_failed_result() -> None:
    record = ResultRecord.from_image_result("test::bar", _failed_result())
    assert record.passed is False
    assert record.image_status == "diff"
    assert record.rms == pytest.approx(12.3)
    assert record.error_message == "Images differ"


def test_record_requires_image_status() -> None:
    """Every record describes a comparison that ran — no "pending" state."""
    with pytest.raises(TypeError, match="image_status"):
        ResultRecord(test_name="t::pending")  # ty: ignore[missing-argument]


def test_record_rejects_unknown_image_status() -> None:
    """A status this version does not know fails the record as it is built.

    Left to `passed`, it would fail the reports instead, as they are written.
    """
    with pytest.raises(ValueError, match="variant-generated"):
        ResultRecord(test_name="t::a", image_status="variant-generated")


def test_collector_record_and_retrieve() -> None:
    collector = ResultCollector()
    r = ResultRecord.from_image_result("test::foo", _passed_result())
    collector.record(r)
    assert len(collector.records) == 1
    assert collector.records[0].test_name == "test::foo"


def test_collector_summary() -> None:
    collector = ResultCollector()
    collector.record(ResultRecord.from_image_result("t::a", _passed_result()))
    collector.record(ResultRecord.from_image_result("t::b", _failed_result()))
    collector.record(ResultRecord.from_image_result("t::c", _failed_result()))

    summary = collector.compute_summary()
    assert summary.total == 3
    assert summary.passed == 1
    assert summary.failed == 2
    # Every record is classified, so the three fields stay consistent.
    assert summary.total == summary.passed + summary.failed


def test_record_relpath_outside_results_root() -> None:
    """A result image outside the results root keeps its absolute path.

    In posix form on every platform — the string feeds URLs and JSON, and
    `str(Path(...))` would produce backslashes on Windows.
    """
    result = ImageResult(
        status=ImageMatchStatus.MATCH,
        tolerance=2.0,
        actual_path=Path("/elsewhere/result.png"),
        baseline_path=Path("/elsewhere/baseline.png"),
    )
    r = ResultRecord.from_image_result("t::a", result, results_root=Path("/somewhere"))
    # Falls back to the absolute path when relative_to() raises ValueError.
    assert r.result_image == "/elsewhere/result.png"


def test_collector_serialization_roundtrip() -> None:
    collector = ResultCollector()
    collector.record(ResultRecord.from_image_result("t::a", _passed_result()))

    serialized = collector.to_serializable()
    assert "t::a" in serialized
    assert serialized["t::a"]["passed"] is True

    collector2 = ResultCollector()
    collector2.merge_serialized(serialized)
    assert len(collector2.records) == 1
    assert collector2.records[0].test_name == "t::a"
    assert collector2.records[0].passed is True


@pytest.mark.parametrize(
    ("change", "error", "match"),
    [
        # A field this version does not know.
        ({"renamed_field": None}, TypeError, "renamed_field"),
        # A status this version does not know: rejected now, rather than
        # when the reports read `passed`, too late to set the records aside.
        ({"image_status": "variant-generated"}, ValueError, "variant-generated"),
    ],
)
def test_merge_serialized_is_all_or_nothing(
    change: dict[str, object], error: type[Exception], match: str
) -> None:
    """A record that does not load keeps the others out of the collector too.

    Merging half a worker's records would make the summary line saying its
    results are missing wrong about the half that is there.
    """
    worker = ResultCollector()
    worker.record(ResultRecord.from_image_result("t::a", _passed_result()))
    serialized = worker.to_serializable()
    serialized["t::b"] = {**serialized["t::a"], **change}
    collector = ResultCollector()

    with pytest.raises(error, match=match):
        collector.merge_serialized(serialized)

    assert collector.records == []


def test_json_report(tmp_path: Path) -> None:
    from syrupy_matplotlib._json_report import generate_json_report

    collector = ResultCollector()
    collector.record(ResultRecord.from_image_result("t::a", _passed_result()))

    out = generate_json_report(collector, tmp_path)
    data = json.loads(out.read_text())

    assert data["metadata"]["version"] == 3
    assert data["summary"]["total"] == 1
    assert "t::a" in data["results"]
    assert data["results"]["t::a"]["passed"] is True
    assert data["results"]["t::a"]["image_status"] == "match"
