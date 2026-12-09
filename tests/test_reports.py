"""Integration tests for HTML/JSON report generation via pytester."""

from __future__ import annotations

import json
import textwrap

import pytest

REPORT_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_one(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([1, 2, 3])
        assert fig == snapshot_matplotlib

    def test_two(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([1, 2, 4])
        assert fig == snapshot_matplotlib
""")


def test_html_report_generated(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("--snapshot-matplotlib-report=html", "-v").assert_outcomes(
        passed=2
    )

    report_dir = pytester.path / "figure-report"
    html = report_dir / "report.html"
    assert html.exists()
    assert "test_one" in html.read_text()


def test_basic_html_report_generated(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("--snapshot-matplotlib-report=basic-html", "-v").assert_outcomes(
        passed=2
    )

    report_dir = pytester.path / "figure-report"
    assert (report_dir / "report-basic.html").exists()


def test_json_report_generated(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("--snapshot-matplotlib-report=json", "-v").assert_outcomes(
        passed=2
    )

    report_dir = pytester.path / "figure-report"
    report = report_dir / "results.json"
    assert report.exists()
    data = json.loads(report.read_text())
    assert data["summary"]["total"] == 2
    assert data["summary"]["passed"] == 2


def test_all_report_types_together(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.runpytest(
        "--snapshot-matplotlib-report=html,basic-html,json", "-v"
    ).assert_outcomes(passed=2)

    report_dir = pytester.path / "figure-report"
    assert (report_dir / "report.html").exists()
    assert (report_dir / "report-basic.html").exists()
    assert (report_dir / "results.json").exists()


def test_no_report_flag_all_pass_leaves_no_dir(pytester: pytest.Pytester) -> None:
    """No `--snapshot-matplotlib-report`: an all-pass run leaves no `figure-report/`."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("-v").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_no_report_flag_failure_keeps_artifacts(pytester: pytest.Pytester) -> None:
    """No `--snapshot-matplotlib-report`: failures still write actual+baseline+diff."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_one(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([3, 2, 1])  # changed
                assert fig == snapshot_matplotlib

            def test_two(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 4])
                assert fig == snapshot_matplotlib
        """)
    )
    pytester.runpytest("-v").assert_outcomes(failed=1, passed=1)

    report_dir = pytester.path / "figure-report"
    pngs = {p.name for p in report_dir.rglob("*.png")}
    assert "test_one.png" in pngs
    assert "test_one-expected.png" in pngs
    assert "test_one-diff.png" in pngs
    # test_two passed — no leftover artifacts for it.
    assert "test_two.png" not in pngs


def test_missing_baseline_writes_rendered_image(pytester: pytest.Pytester) -> None:
    """A missing baseline leaves the rendered figure and links it in the report.

    Syrupy skips `matches()` when there is no baseline, so the artifact has to
    be written from the assertion. Without it the auto-emitted failed-only
    report shows an imageless card for exactly the case where seeing the
    render matters most.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)

    pytester.runpytest("-v").assert_outcomes(failed=2)

    report_dir = pytester.path / "figure-report"
    pngs = {p.name for p in report_dir.rglob("*.png")}
    assert pngs == {"test_one.png", "test_two.png"}
    # No baseline exists, so nothing to compare or diff against.
    assert not list(report_dir.rglob("*-expected.png"))
    assert not list(report_dir.rglob("*-diff.png"))

    report = (report_dir / "report.html").read_text(encoding="utf-8")
    assert 'src="test_plots/test_one.png"' in report


def test_report_includes_failure(pytester: pytest.Pytester) -> None:
    """Failures are surfaced in the JSON report."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_one(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([3, 2, 1])  # changed
                assert fig == snapshot_matplotlib

            def test_two(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 4])
                assert fig == snapshot_matplotlib
        """)
    )
    pytester.runpytest("--snapshot-matplotlib-report=json", "-v").assert_outcomes(
        failed=1, passed=1
    )

    report_dir = pytester.path / "figure-report"
    data = json.loads((report_dir / "results.json").read_text())
    assert data["summary"]["failed"] == 1
    assert data["summary"]["passed"] == 1


def test_auto_failed_only_html_report_on_failure(pytester: pytest.Pytester) -> None:
    """No flag + at least one failure → auto failed-only HTML report.

    Only the failed test is rendered; the passing test is omitted.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_one(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([3, 2, 1])  # changed
                assert fig == snapshot_matplotlib

            def test_two(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 4])
                assert fig == snapshot_matplotlib
        """)
    )
    pytester.runpytest("-v").assert_outcomes(failed=1, passed=1)

    report_dir = pytester.path / "figure-report"
    html = report_dir / "report.html"
    assert html.exists()
    assert (report_dir / "styles.css").exists()
    body = html.read_text()
    assert "test_one" in body
    assert "test_two" not in body


def test_auto_report_absent_when_all_pass(pytester: pytest.Pytester) -> None:
    """No flag + no failures → no auto report and no figure-report/ dir."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("-v").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_auto_report_absent_under_snapshot_update(pytester: pytest.Pytester) -> None:
    """`--snapshot-update` never emits the auto failed-only report.

    Even when fresh baselines are being generated, no `report.html` is
    written: ``GENERATED`` records aren't real failures and the user is
    actively rewriting baselines.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report" / "report.html").exists()


CHANGED_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_one(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([3, 2, 1])  # changed
        assert fig == snapshot_matplotlib

    def test_two(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([1, 2, 4])
        assert fig == snapshot_matplotlib
""")


def test_green_run_clears_the_previous_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """Fixing the suite removes the report the failing run left behind.

    An all-pass run writes no report — so without clearing, `report.html`
    from the previous failing run survives and keeps listing a failure that
    no longer exists.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    assert (pytester.path / "figure-report" / "report.html").exists()

    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest().assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_green_run_clears_stale_comparison_images(pytester: pytest.Pytester) -> None:
    """Artifacts of a test that now passes don't linger under the report dir."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    assert list((pytester.path / "figure-report").rglob("*.png"))

    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-matplotlib-report=json").assert_outcomes(passed=2)

    stale = [p.name for p in (pytester.path / "figure-report").rglob("*diff*")]
    assert stale == []


def test_update_run_clears_the_previous_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """Regenerating baselines also retires the report that motivated it."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    assert (pytester.path / "figure-report" / "report.html").exists()

    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_collect_only_preserves_the_previous_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """`--collect-only` runs no comparison, so it must not wipe the report.

    The session-start sweep exists so the directory describes the last run —
    but a collection pass is not a run, and destroying the report the user
    is inspecting mid-debug is pure loss.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    report = pytester.path / "figure-report" / "report.html"
    assert report.exists()

    pytester.runpytest("--collect-only")

    assert report.exists()
    assert list((pytester.path / "figure-report").rglob("*.png"))


def test_report_dir_flag_relocates_artifacts(pytester: pytest.Pytester) -> None:
    """Reports and comparison images follow `--snapshot-matplotlib-report-dir`.

    Two invocations sharing one config file — `tox -p`, two CI jobs on one
    checkout — otherwise write the same artifact paths for the same test and
    race on them.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest("--snapshot-matplotlib-report-dir=build/run-a").assert_outcomes(
        passed=1, failed=1
    )

    target = pytester.path / "build" / "run-a"
    assert (target / "report.html").exists()
    assert list(target.rglob("*-diff.png"))
    assert not (pytester.path / "figure-report").exists()


def test_report_dir_ini_relocates_artifacts(pytester: pytest.Pytester) -> None:
    """The INI option covers the project-wide rename."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.makeini("[pytest]\nsnapshot_matplotlib_report_dir = .figures\n")
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("--snapshot-matplotlib-report=json").assert_outcomes(passed=2)

    assert (pytester.path / ".figures" / "results.json").exists()
    assert not (pytester.path / "figure-report").exists()


@pytest.mark.parametrize(
    "flag",
    ["--fixtures", "--fixtures-per-test", "--setup-plan", "--cache-show"],
    ids=["fixtures", "fixtures-per-test", "setup-plan", "cache-show"],
)
def test_inspecting_the_suite_preserves_the_previous_failure_report(
    pytester: pytest.Pytester, flag: str
) -> None:
    """Listing fixtures or the cache, or planning setup, runs no test.

    Like `--collect-only`.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
    report = pytester.path / "figure-report" / "report.html"
    images = sorted((pytester.path / "figure-report").rglob("*.png"))
    assert report.exists()
    assert images

    pytester.runpytest(flag)

    assert report.exists()
    assert sorted((pytester.path / "figure-report").rglob("*.png")) == images


def test_missing_baseline_record_keeps_the_per_call_tolerance(
    pytester: pytest.Pytester,
) -> None:
    """The record of a missing baseline names the tolerance of its assertion.

    Syrupy reverts the per-call override before the record is built.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_one(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib(tolerance=7.5)
        """)
    )

    pytester.runpytest("--snapshot-matplotlib-report=json").assert_outcomes(failed=1)

    results = json.loads(
        (pytester.path / "figure-report" / "results.json").read_text(encoding="utf-8")
    )
    (record,) = results["results"].values()
    assert record["image_status"] == "missing"
    assert record["tolerance"] == 7.5


def test_raising_comparison_recorded_as_failed(pytester: pytest.Pytester) -> None:
    """A comparison that raises is a failed image, with its images, in the report.

    A baseline that is not an image — a Git LFS pointer file — makes
    `compare_images` raise instead of returning a mismatch. Syrupy turns the
    exception into a failed assertion, and nothing recorded it: the summary
    counted no failure, no report was written, and the images stayed behind
    with nothing pointing at them.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    baseline = pytester.path / "__snapshots__" / "test_plots" / "test_two.png"
    baseline.write_bytes(b"version https://git-lfs.github.com/spec/v1\n")

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["Images: 1 OK, 1 failed"])
    results = json.loads(
        (pytester.path / "figure-report" / "results.json").read_text(encoding="utf-8")
    )
    record = results["results"]["test_plots.py::test_two::test_two"]
    assert record["image_status"] == "diff"
    assert record["passed"] is False
    assert "The comparison raised an exception: " in record["error_message"]
    assert record["result_image"] == "test_plots/test_two.png"
    assert record["baseline_image"] == "test_plots/test_two-expected.png"


def test_raising_comparison_writes_the_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """Without a report option, a comparison that raises gets the failure report."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    baseline = pytester.path / "__snapshots__" / "test_plots" / "test_two.png"
    baseline.write_bytes(b"version https://git-lfs.github.com/spec/v1\n")

    pytester.runpytest().assert_outcomes(passed=1, failed=1)

    report = pytester.path / "figure-report" / "report.html"
    assert "test_two" in report.read_text(encoding="utf-8")


def test_report_dir_holding_the_tests_keeps_the_baselines(
    pytester: pytest.Pytester,
) -> None:
    """A report directory that contains the tests does not cost the baselines.

    The session-start sweep deletes every `*.png` under the report directory,
    and the session-finish one removes its empty subdirectories; both stay
    out of `__snapshots__/` and `__snapshots_variants__/`.
    """
    tests = pytester.mkdir("tests")
    (tests / "test_plots.py").write_text(REPORT_TEST, encoding="utf-8")
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    baselines = sorted((tests / "__snapshots__").rglob("*.png"))
    assert len(baselines) == 2
    variant = tests / "__snapshots_variants__" / "mpl-0.1" / "test_plots" / "x.png"
    variant.parent.mkdir(parents=True)
    variant.write_bytes(b"another environment's baseline")
    empty = tests / "__snapshots__" / "test_other"
    empty.mkdir()

    result = pytester.runpytest("--snapshot-matplotlib-report-dir=tests")

    result.assert_outcomes(passed=2)
    assert sorted((tests / "__snapshots__").rglob("*.png")) == baselines
    assert variant.exists()
    assert empty.is_dir()
