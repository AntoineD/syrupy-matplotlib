"""Unit tests for `_comparison.py`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import matplotlib.pyplot as plt
import pytest

from syrupy_matplotlib._comparison import run_comparison
from syrupy_matplotlib._figures import save_figure_to_bytes
from syrupy_matplotlib._types import ImageMatchStatus
from syrupy_matplotlib._types import is_passing

if TYPE_CHECKING:
    from pathlib import Path


def _png_bytes(data: list[float], figsize: tuple[float, float] | None = None) -> bytes:
    fig, ax = plt.subplots(figsize=figsize)
    ax.plot(data)
    png = save_figure_to_bytes(fig, "png", {})
    plt.close(fig)
    return png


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


@pytest.mark.parametrize("keep_on_match", [True, False])
def test_run_comparison_diff_keeps_artifacts(
    tmp_path: Path, keep_on_match: bool
) -> None:
    """A difference keeps all three images, whether matches keep theirs or not."""
    result = run_comparison(
        test_bytes=_png_bytes([1, 2, 3]),
        baseline_bytes=_png_bytes([3, 2, 1]),
        tolerance=0.01,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=keep_on_match,
    )
    assert result.status == ImageMatchStatus.DIFF
    assert not is_passing(result.status)
    assert result.rms is not None
    assert result.rms > 0
    assert result.actual_path is not None
    assert result.actual_path.exists()
    assert result.baseline_path is not None
    assert result.baseline_path.exists()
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


def test_run_comparison_equal_bytes_skips_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Byte-identical images never reach `compare_images`, nor even import it.

    Deterministic rendering makes the green path byte-identical, so report
    mode (which calls `run_comparison` for every passing test to keep its
    artifacts) must not pay the double PNG decode — nor the import of
    `matplotlib.testing.compare`, which probes for external converters by
    running them. `None` in `sys.modules` makes that import raise.
    """
    monkeypatch.setitem(sys.modules, "matplotlib.testing.compare", None)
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


def test_run_comparison_equal_bytes_writes_one_file(tmp_path: Path) -> None:
    """A render byte-identical to its baseline is written once, named twice.

    Report mode keeps both images of every passing comparison; writing the
    same bytes a second time, as `-expected.png`, doubled the report
    directory of a green suite for nothing.
    """
    png = _png_bytes([1, 2, 3])
    result = run_comparison(
        test_bytes=png,
        baseline_bytes=png,
        tolerance=0.0,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=True,
    )
    assert result.actual_path == tmp_path / "foo.png"
    assert result.baseline_path == result.actual_path
    assert result.diff_path is None
    assert list(tmp_path.iterdir()) == [result.actual_path]
    assert result.actual_path.read_bytes() == png


def test_run_comparison_match_within_tolerance_keeps_both_images(
    tmp_path: Path,
) -> None:
    """Different bytes that pass the tolerance still keep two images.

    Only byte-identical images may share a file: these differ, and the
    report shows what the tolerance let through.
    """
    png_a = _png_bytes([1, 2, 3])
    png_b = _png_bytes([1, 2, 4])
    result = run_comparison(
        test_bytes=png_a,
        baseline_bytes=png_b,
        tolerance=100.0,
        diff_dir=tmp_path,
        stem="foo",
        keep_on_match=True,
    )
    assert result.status == ImageMatchStatus.MATCH
    assert result.actual_path == tmp_path / "foo.png"
    assert result.baseline_path == tmp_path / "foo-expected.png"
    assert result.actual_path.read_bytes() == png_a
    assert result.baseline_path.read_bytes() == png_b
    assert result.diff_path is None


def test_run_comparison_size_mismatch_reports_diff(tmp_path: Path) -> None:
    """Different pixel dimensions fail as a DIFF result, not a raw traceback.

    `compare_images` raises `ImageComparisonFailure` for size mismatches
    (a figsize or dpi change) instead of returning a result dict; the wrapper
    must translate that into a failing `ImageResult` so the record still
    reaches the summary and reports.
    """
    result = run_comparison(
        test_bytes=_png_bytes([1, 2, 3], figsize=(3, 3)),
        baseline_bytes=_png_bytes([1, 2, 3], figsize=(4, 3)),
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
