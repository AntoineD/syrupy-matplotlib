"""Unit tests for `_comparison.py`."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import matplotlib.pyplot as plt
import pytest

from syrupy_matplotlib._comparison import run_comparison
from syrupy_matplotlib._types import ImageMatchStatus
from syrupy_matplotlib._types import is_passing

if TYPE_CHECKING:
    from pathlib import Path


def _png_bytes(data: list[float]) -> bytes:
    fig, ax = plt.subplots()
    ax.plot(data)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", metadata={"Software": None})
    plt.close(fig)
    return buf.getvalue()


def test_run_comparison_match(tmp_path: Path) -> None:
    png = _png_bytes([1, 2, 3])
    result = run_comparison(
        test_bytes=png,
        baseline_bytes=png,
        tolerance=2.0,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert result.status == ImageMatchStatus.MATCH
    assert is_passing(result.status)


def test_run_comparison_diff(tmp_path: Path) -> None:
    png_a = _png_bytes([1, 2, 3])
    png_b = _png_bytes([3, 2, 1])
    result = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_b,
        tolerance=0.01,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert result.status == ImageMatchStatus.DIFF
    assert not is_passing(result.status)
    assert result.rms is not None
    assert result.rms > 0
    assert result.diff_path is not None
    assert result.diff_path.exists()


def test_run_comparison_match_keep_on_match_false_unlinks_files(tmp_path: Path) -> None:
    png = _png_bytes([1, 2, 3])
    result = run_comparison(
        test_bytes=png,
        baseline_bytes=png,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=False,
    )
    assert result.status == ImageMatchStatus.MATCH
    assert result.actual_path is None
    assert result.baseline_path is None
    assert list(tmp_path.iterdir()) == []


def test_run_comparison_diff_keep_on_match_false_keeps_artifacts(
    tmp_path: Path,
) -> None:
    png_a = _png_bytes([1, 2, 3])
    png_b = _png_bytes([3, 2, 1])
    result = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_b,
        tolerance=0.01,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=False,
    )
    assert result.status == ImageMatchStatus.DIFF
    assert result.actual_path is not None
    assert result.actual_path.exists()
    assert result.baseline_path is not None
    assert result.baseline_path.exists()
    assert result.diff_path is not None
    assert result.diff_path.exists()


def test_run_comparison_equal_bytes_skips_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Byte-identical images never reach `compare_images`.

    Deterministic rendering makes the green path byte-identical, so report
    mode (which calls `run_comparison` for every passing test to keep its
    artifacts) must not pay the double PNG decode.
    """
    import syrupy_matplotlib._comparison as comparison

    monkeypatch.setattr(
        comparison,
        "compare_images",
        lambda *args, **kwargs: pytest.fail(
            "compare_images must not be called for identical bytes"
        ),
    )
    png = _png_bytes([1, 2, 3])
    result = run_comparison(
        test_bytes=png,
        baseline_bytes=png,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=True,
    )
    assert result.status == ImageMatchStatus.MATCH
    assert result.actual_path is not None
    assert result.actual_path.exists()
    assert result.baseline_path is not None
    assert result.baseline_path.exists()


def _png_bytes_with_figsize(figsize: tuple[float, float]) -> bytes:
    fig = plt.figure(figsize=figsize)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", metadata={"Software": None})
    plt.close(fig)
    return buf.getvalue()


def test_run_comparison_size_mismatch_reports_diff(tmp_path: Path) -> None:
    """Different pixel dimensions fail as a DIFF result, not a raw traceback.

    `compare_images` raises `ImageComparisonFailure` for size mismatches
    (a figsize or dpi change) instead of returning a result dict; the wrapper
    must translate that into a failing `ImageResult` so the record still
    reaches the summary and reports.
    """
    result = run_comparison(
        test_bytes=_png_bytes_with_figsize((3, 3)),
        baseline_bytes=_png_bytes_with_figsize((4, 3)),
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert result.status == ImageMatchStatus.DIFF
    assert not is_passing(result.status)
    assert result.rms is None
    assert result.diff_path is None
    assert result.error_message is not None
    assert "sizes do not match" in result.error_message
    assert result.actual_path is not None
    assert result.actual_path.exists()
    assert result.baseline_path is not None
    assert result.baseline_path.exists()


def test_run_comparison_missing_baseline(tmp_path: Path) -> None:
    png = _png_bytes([1, 2, 3])
    result = run_comparison(
        test_bytes=png,
        baseline_bytes=None,
        tolerance=2.0,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert result.status == ImageMatchStatus.MISSING
    assert not is_passing(result.status)
    assert result.error_message is not None


@pytest.mark.parametrize("keep_on_match", [True, False], ids=["kept", "not-kept"])
def test_run_comparison_match_after_diff_removes_the_diff_image(
    tmp_path: Path, keep_on_match: bool
) -> None:
    """A snapshot compared twice keeps no diff image once it matches.

    A rerun plugin compares the same snapshot again in the same session: the
    diff image of the first, failed attempt contradicts the match.
    """
    png_a = _png_bytes([1, 2, 3])
    png_b = _png_bytes([3, 2, 1])
    first = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_b,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert first.diff_path is not None
    assert first.diff_path.exists()

    result = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_a,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=keep_on_match,
    )

    assert result.status == ImageMatchStatus.MATCH
    assert not first.diff_path.exists()


def test_run_comparison_diff_twice_keeps_the_diff_image(tmp_path: Path) -> None:
    """A second mismatch of a snapshot replaces the diff image of the first.

    Moving the new diff image must not fail on the one already in place
    (`Path.rename` does on Windows), which would drop it from the result.
    """
    png_a = _png_bytes([1, 2, 3])
    png_b = _png_bytes([3, 2, 1])
    png_c = _png_bytes([2, 2, 2])
    first = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_b,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
    )
    assert first.diff_path is not None
    first_diff = first.diff_path.read_bytes()

    result = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_c,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
    )

    assert result.status == ImageMatchStatus.DIFF
    assert result.diff_path == first.diff_path
    assert result.diff_path.read_bytes() != first_diff
