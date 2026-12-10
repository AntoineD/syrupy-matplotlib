"""Pure comparison functions used by `MplFigureExtension.matches`.

`run_comparison()` writes diagnostic artifacts under *diff_dir* and returns
an immutable `ImageResult` that `_reporting.py` consumes.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from matplotlib.testing.exceptions import ImageComparisonFailure

from ._types import ImageMatchStatus
from ._types import ImageResult


def build_artifact_paths(
    diff_dir: Path, stem: str, ext: str = "png"
) -> tuple[Path, Path]:
    """Return where `run_comparison` writes the images it compares.

    Args:
        diff_dir: Directory the artifacts of the snapshot are written to.
        stem: Filename stem of the snapshot.
        ext: Image format extension without a leading dot.

    Returns:
        The path of the rendered image, then the path of the baseline copy.
    """
    return diff_dir / f"{stem}.{ext}", diff_dir / f"{stem}-expected.{ext}"


def build_diff_path(diff_dir: Path, stem: str, ext: str = "png") -> Path:
    """Return where `run_comparison` puts the diff image of a mismatch.

    Args:
        diff_dir: Directory the artifacts of the snapshot are written to.
        stem: Filename stem of the snapshot.
        ext: Image format extension without a leading dot.

    Returns:
        The path of the diff image.
    """
    return diff_dir / f"{stem}-diff.{ext}"


def remove_stale_diff(diff_dir: Path, stem: str, ext: str = "png") -> None:
    """Delete the diff image an earlier comparison of the snapshot left.

    A snapshot can be compared more than once in a session (a rerun plugin,
    xdist's `--dist each`): the diff image of a first mismatch must not
    outlive a later comparison that produces none.

    Args:
        diff_dir: Directory the artifacts of the snapshot are written to.
        stem: Filename stem of the snapshot.
        ext: Image format extension without a leading dot.
    """
    with contextlib.suppress(OSError):
        build_diff_path(diff_dir, stem, ext).unlink(missing_ok=True)


def run_comparison(
    test_bytes: bytes,
    baseline_bytes: bytes | None,
    tolerance: float,
    diff_dir: Path,
    stem: str,
    ext: str = "png",
    keep_on_match: bool = True,
) -> ImageResult:
    """Compare a freshly-rendered figure against the stored baseline.

    Wraps `matplotlib.testing.compare.compare_images()` with an RMS
    tolerance. The actual + baseline blobs are written under *diff_dir*
    (`compare_images` reads them by path), and matplotlib's auto-generated
    diff PNG is moved into place in the same directory, over the one an
    earlier comparison of the same snapshot left. That earlier diff image is
    deleted when this comparison produces none (a match, a missing baseline,
    images of different sizes).

    A render byte-identical to its baseline is not compared, and is written
    once: the result's `actual_path` and `baseline_path` both name that file.

    Args:
        test_bytes: Bytes freshly serialized from the test figure.
        baseline_bytes: Bytes loaded from the baseline, or `None` when no
            baseline exists on disk.
        tolerance: RMS threshold used for the comparison.
        diff_dir: Directory where result/baseline/diff artifacts are
            written. Created if absent.
        stem: Filename stem used for the copied artifacts (e.g.
            `test_multi.1`).
        ext: Image format extension without a leading dot.
        keep_on_match: When `False`, a successful match leaves no file under
            *diff_dir*, so `figure-report/` only retains artifacts for
            failures.

    Returns:
        An `ImageResult` describing the outcome and any diagnostic paths
        for the HTML report.
    """
    # Identical bytes decode to identical pixels: skip compare_images' double
    # PNG decode (~8 ms/pair), which report mode would otherwise pay for every
    # passing test. Nor are there two images to keep: one file stands for
    # both, which halves what report mode writes for a green suite.
    identical = test_bytes == baseline_bytes
    if identical and not keep_on_match:
        # An earlier comparison of this snapshot in the session (a rerun
        # plugin) may have failed and left a diff image this match
        # contradicts.
        remove_stale_diff(diff_dir, stem, ext)
        return ImageResult(status=ImageMatchStatus.MATCH, tolerance=tolerance)

    diff_dir.mkdir(parents=True, exist_ok=True)
    actual_path, baseline_path = build_artifact_paths(diff_dir, stem, ext)
    actual_path.write_bytes(test_bytes)
    # Before any outcome is known: every return below that carries no diff
    # image must leave none behind either.
    remove_stale_diff(diff_dir, stem, ext)

    if identical:
        return ImageResult(
            status=ImageMatchStatus.MATCH,
            tolerance=tolerance,
            actual_path=actual_path,
            baseline_path=actual_path,
        )

    if baseline_bytes is None:
        return ImageResult(
            status=ImageMatchStatus.MISSING,
            tolerance=tolerance,
            actual_path=actual_path,
            error_message="Baseline image not found on disk.",
        )

    baseline_path.write_bytes(baseline_bytes)

    # Deferred to the first figure that differs from its baseline: importing
    # `matplotlib.testing.compare` probes for ImageMagick, Ghostscript and
    # Inkscape by running them (~13 ms), which a process whose figures all
    # match byte for byte would pay for nothing.
    from matplotlib.testing.compare import compare_images

    try:
        err = compare_images(
            str(baseline_path), str(actual_path), tol=tolerance, in_decorator=True
        )
    except ImageComparisonFailure as e:
        # Raised (instead of a result dict) when the images have different
        # pixel dimensions — `crop_to_same` only crops eps/pdf conversions.
        # Typically a figsize/dpi change; no RMS or diff image is available.
        return ImageResult(
            status=ImageMatchStatus.DIFF,
            tolerance=tolerance,
            actual_path=actual_path,
            baseline_path=baseline_path,
            error_message=(
                f"Images differ ({e}):\n"
                f"  actual:   {actual_path}\n"
                f"  expected: {baseline_path}"
            ),
        )

    if err is None:
        if not keep_on_match:
            actual_path.unlink(missing_ok=True)
            baseline_path.unlink(missing_ok=True)
            return ImageResult(status=ImageMatchStatus.MATCH, tolerance=tolerance)
        return ImageResult(
            status=ImageMatchStatus.MATCH,
            tolerance=tolerance,
            actual_path=actual_path,
            baseline_path=baseline_path,
        )

    diff_dest: Path | None = None
    if err.get(
        "diff"
    ):  # pragma: no branch — matplotlib populates "diff" on a real failure
        diff_src = Path(str(err["diff"]))
        candidate = build_diff_path(diff_dir, stem, ext)
        try:
            # Not `rename`, which on Windows refuses an existing target.
            diff_src.replace(candidate)
            diff_dest = candidate
        except OSError:  # pragma: no cover
            diff_dest = None

    return ImageResult(
        status=ImageMatchStatus.DIFF,
        rms=float(err["rms"]),
        tolerance=tolerance,
        actual_path=actual_path,
        baseline_path=baseline_path,
        diff_path=diff_dest,
        error_message=(
            f"Images differ (RMS {err['rms']:.3f} > tolerance {tolerance}):\n"
            f"  actual:   {actual_path}\n"
            f"  expected: {baseline_path}\n"
            f"  diff:     {diff_dest if diff_dest is not None else 'n/a'}"
        ),
    )
