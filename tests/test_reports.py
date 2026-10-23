"""Integration tests for HTML/JSON report generation via pytester."""

from __future__ import annotations

import json
import textwrap
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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


def test_report_keeps_a_matching_figure_once(pytester: pytest.Pytester) -> None:
    """A render byte-identical to its baseline leaves one image, named twice.

    Report mode keeps both images of every passing comparison; writing the
    same bytes again as `-expected.png` doubled the report directory of a
    green suite for nothing. The record still names a result and a baseline
    image, so both reports show both. A figure that differs keeps its own
    baseline copy and diff.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.makepyfile(test_plots=CHANGED_TEST)

    pytester.runpytest("--snapshot-matplotlib-report=html,json").assert_outcomes(
        passed=1, failed=1
    )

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
    records = json.loads((report_dir / "results.json").read_text())["results"]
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


#: Conftest whose session finish fails once the tests have run. The session
#: ends in its traceback, without pytest's terminal summary.
FAILING_SESSION_FINISH_CONFTEST = """\
def pytest_sessionfinish(session):
    raise RuntimeError("another plugin's session finish failing")
"""

#: The line its traceback ends with.
FAILING_SESSION_FINISH_ERROR = "RuntimeError: another plugin's session finish failing"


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
    data = json.loads((pytester.path / "figure-report" / "results.json").read_text())
    assert data["summary"]["total"] == 2


def test_report_dir_pruned_when_another_session_finish_fails(
    pytester: pytest.Pytester,
) -> None:
    """Another plugin's failing session finish leaves no empty `figure-report/`.

    The green run clears what the failing one left at session start, and
    prunes the emptied directories at session finish.
    """
    pytester.makepyfile(test_plots=REPORT_TEST)
    pytester.runpytest("--snapshot-update")
    pytester.makepyfile(test_plots=CHANGED_TEST)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)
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
