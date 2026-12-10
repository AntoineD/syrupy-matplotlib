"""Integration tests for HTML/JSON report generation via pytester."""

from __future__ import annotations

import textwrap

import pytest
from _helpers import FAILING_SESSION_FINISH_CONFTEST
from _helpers import FAILING_SESSION_FINISH_ERROR
from _helpers import read_json_report

REPORT_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_one(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([1, 2, 3])
        assert fig == snapshot_matplotlib

    def test_two(snapshot_matplotlib):
        fig, ax = plt.subplots(); ax.plot([1, 2, 4])
        assert fig == snapshot_matplotlib
""")

#: `REPORT_TEST` with the figure of `test_one` changed.
CHANGED_TEST = REPORT_TEST.replace("[1, 2, 3]", "[3, 2, 1]")


def run_changed_figure(pytester: pytest.Pytester, *args: str) -> None:
    """Baseline `REPORT_TEST`, then run `CHANGED_TEST`, where `test_one` fails.

    Args:
        pytester: The pytester fixture.
        *args: The arguments of the failing run.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest(*args).assert_outcomes(passed=1, failed=1)


@pytest.mark.parametrize(
    ("report_type", "filename"),
    [
        ("html", "report.html"),
        ("basic-html", "report-basic.html"),
        ("json", "results.json"),
    ],
)
def test_report_generated(
    pytester: pytest.Pytester, report_type: str, filename: str
) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest(
        f"--snapshot-matplotlib-report={report_type}", "-v"
    ).assert_outcomes(passed=2)

    assert (pytester.path / "figure-report" / filename).exists()


def test_all_report_types_together(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.runpytest(
        "--snapshot-matplotlib-report=html,basic-html,json", "-v"
    ).assert_outcomes(passed=2)

    report_dir = pytester.path / "figure-report"
    assert "test_one" in (report_dir / "report.html").read_text()
    assert (report_dir / "report-basic.html").exists()
    summary = read_json_report(pytester)["summary"]
    assert summary["total"] == 2
    assert summary["passed"] == 2


def test_no_report_flag_all_pass_leaves_no_dir(pytester: pytest.Pytester) -> None:
    """No `--snapshot-matplotlib-report`: an all-pass run leaves no `figure-report/`."""
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")

    pytester.runpytest("-v").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_no_report_flag_failure_keeps_artifacts(pytester: pytest.Pytester) -> None:
    """No `--snapshot-matplotlib-report`: failures still write actual+baseline+diff."""
    run_changed_figure(pytester, "-v")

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
    run_changed_figure(pytester, "--snapshot-matplotlib-report=json", "-v")

    summary = read_json_report(pytester)["summary"]
    assert summary["failed"] == 1
    assert summary["passed"] == 1


def test_auto_failed_only_html_report_on_failure(pytester: pytest.Pytester) -> None:
    """No flag + at least one failure → auto failed-only HTML report.

    Only the failed test is rendered; the passing test is omitted.
    """
    run_changed_figure(pytester, "-v")

    report_dir = pytester.path / "figure-report"
    html = report_dir / "report.html"
    assert html.exists()
    assert (report_dir / "styles.css").exists()
    body = html.read_text()
    assert "test_one" in body
    assert "test_two" not in body


def test_auto_report_absent_under_snapshot_update(pytester: pytest.Pytester) -> None:
    """`--snapshot-update` never emits the auto failed-only report.

    Even when fresh baselines are being generated, no `report.html` is
    written: ``GENERATED`` records aren't real failures and the user is
    actively rewriting baselines.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report" / "report.html").exists()


def test_report_keeps_a_matching_figure_once(pytester: pytest.Pytester) -> None:
    """A render byte-identical to its baseline leaves one image, named twice.

    Report mode keeps both images of every passing comparison; writing the
    same bytes again as `-expected.png` doubled the report directory of a
    green suite for nothing. The record still names a result and a baseline
    image, so both reports show both. A figure that differs keeps its own
    baseline copy and diff.
    """
    run_changed_figure(pytester, "--snapshot-matplotlib-report=html,json")

    report_dir = pytester.path / "figure-report"
    pngs = sorted(
        p.relative_to(report_dir).as_posix() for p in report_dir.rglob("*.png")
    )
    assert pngs == [
        "test_plots/test_one-diff.png",
        "test_plots/test_one-expected.png",
        "test_plots/test_one.png",
        "test_plots/test_two.png",
    ]
    records = read_json_report(pytester)["results"]
    matching = records["test_plots.py::test_two::test_two"]
    assert matching["result_image"] == "test_plots/test_two.png"
    assert matching["baseline_image"] == "test_plots/test_two.png"
    assert matching["diff_image"] is None
    differing = records["test_plots.py::test_one::test_one"]
    assert differing["result_image"] == "test_plots/test_one.png"
    assert differing["baseline_image"] == "test_plots/test_one-expected.png"
    assert differing["diff_image"] == "test_plots/test_one-diff.png"
    html = (report_dir / "report.html").read_text(encoding="utf-8")
    assert html.count('src="test_plots/test_two.png"') == 2


def test_green_run_clears_the_previous_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """Fixing the suite removes the report the failing run left behind.

    An all-pass run writes no report — so without clearing, `report.html`
    from the previous failing run survives and keeps listing a failure that
    no longer exists.
    """
    run_changed_figure(pytester)
    assert (pytester.path / "figure-report" / "report.html").exists()

    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest().assert_outcomes(passed=2)

    assert not (pytester.path / "figure-report").exists()


def test_green_run_clears_stale_comparison_images(pytester: pytest.Pytester) -> None:
    """Artifacts of a test that now passes don't linger under the report dir."""
    run_changed_figure(pytester)
    assert list((pytester.path / "figure-report").rglob("*.png"))

    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-matplotlib-report=json").assert_outcomes(passed=2)

    stale = [p.name for p in (pytester.path / "figure-report").rglob("*diff*")]
    assert stale == []


def test_update_run_clears_the_previous_failure_report(
    pytester: pytest.Pytester,
) -> None:
    """Regenerating baselines also retires the report that motivated it."""
    run_changed_figure(pytester)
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
    run_changed_figure(pytester)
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
    run_changed_figure(pytester, "--snapshot-matplotlib-report-dir=build/run-a")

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

    results = read_json_report(pytester)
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
    results = read_json_report(pytester)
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


def test_report_written_when_another_session_finish_fails(
    pytester: pytest.Pytester,
) -> None:
    """Another plugin's failing session finish does not cost the run its report.

    The report is written once every plain session finish has run, failing
    or not — as 0.3.0 did, whose session finish ran before a root
    conftest's.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.makeconftest(FAILING_SESSION_FINISH_CONFTEST)

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.stderr.fnmatch_lines([FAILING_SESSION_FINISH_ERROR])
    assert read_json_report(pytester)["summary"]["total"] == 2


def test_report_dir_pruned_when_another_session_finish_fails(
    pytester: pytest.Pytester,
) -> None:
    """Another plugin's failing session finish leaves no empty `figure-report/`.

    The green run clears what the failing one left at session start, and
    prunes the emptied directories at session finish.
    """
    run_changed_figure(pytester)
    assert (pytester.path / "figure-report" / "report.html").exists()
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.makeconftest(FAILING_SESSION_FINISH_CONFTEST)

    result = pytester.runpytest()

    result.stderr.fnmatch_lines([FAILING_SESSION_FINISH_ERROR])
    assert not (pytester.path / "figure-report").exists()


def test_failing_session_finish_reported_over_report_failure(
    pytester: pytest.Pytester,
) -> None:
    """The report failing too does not hide another plugin's failure.

    `results.json` is a directory here, so writing the report fails, with an
    error naming it that pytest would report on its own. Raised while the
    other plugin's error goes on, it would take its place.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.makeconftest(FAILING_SESSION_FINISH_CONFTEST)
    (pytester.path / "figure-report" / "results.json").mkdir(parents=True)

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.stderr.fnmatch_lines([FAILING_SESSION_FINISH_ERROR])
    result.stderr.no_fnmatch_line("*results.json*")
    result.stdout.no_fnmatch_line("*results.json*")
