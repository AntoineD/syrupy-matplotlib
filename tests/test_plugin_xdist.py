"""Integration tests exercising the xdist code paths in `_plugin.py`."""

from __future__ import annotations

import json
import textwrap

import pytest

XDIST_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt
    import pytest

    @pytest.mark.parametrize("n", [1, 2, 3, 4])
    def test_plots(snapshot_matplotlib, n):
        fig, ax = plt.subplots(); ax.plot([0, n])
        assert fig == snapshot_matplotlib
""")


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_xdist_report_merge(pytester: pytest.Pytester, workers: int) -> None:
    """Workers hand their records to the controller, which writes the report."""
    pytester.makepyfile(test_plots=XDIST_TEST)
    pytester.runpytest("--snapshot-update", "-p", "no:xdist")

    result = pytester.runpytest("-n", str(workers), "--snapshot-matplotlib-report=json")
    result.assert_outcomes(passed=4)

    report_path = pytester.path / "figure-report" / "results.json"
    assert report_path.exists()
    data = json.loads(report_path.read_text())
    assert data["summary"]["total"] == 4
    assert data["summary"]["passed"] == 4


def test_xdist_same_test_name_in_different_modules(pytester: pytest.Pytester) -> None:
    """Two modules with same-named tests don't race on `figure-report/` paths.

    Without per-test subdirectories, both modules' `test_plot[a]` would
    write to `figure-report/test_plot[a].png` and `..-expected.png`, then
    `compare_images` would read whichever bytes were last written —
    producing spurious failures (and all-black diff images) under xdist.
    """
    src = textwrap.dedent("""\
        import matplotlib.pyplot as plt
        import pytest

        @pytest.mark.parametrize("a", ["x", "y"])
        def test_plot(snapshot_matplotlib, a):
            fig, ax = plt.subplots(); ax.plot([1, 2, 3], label=a)
            assert fig == snapshot_matplotlib
    """)
    pkg = pytester.mkpydir("pkg")
    sub = pkg / "sub"
    sub.mkdir()
    (sub / "__init__.py").write_text("")
    (pkg / "test_plots.py").write_text(src)
    (sub / "test_plots.py").write_text(src)

    pytester.runpytest("--snapshot-update", "-p", "no:xdist").assert_outcomes(passed=4)

    # Run with the report flag so MATCH artifacts are kept under their
    # per-module subdirs; without it, an all-pass run leaves no files.
    result = pytester.runpytest("-n", "4", "--snapshot-matplotlib-report=json")
    result.assert_outcomes(passed=4, failed=0, errors=0)

    report = pytester.path / "figure-report"
    pkg_dir = report / "pkg" / "test_plots"
    sub_dir = report / "pkg" / "sub" / "test_plots"
    assert pkg_dir.is_dir()
    assert sub_dir.is_dir()


def test_no_xdist_plugin_report_path(pytester: pytest.Pytester) -> None:
    """With `-p no:xdist`, `pytest_sessionfinish` takes the non-xdist branch."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_one(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib
        """)
    )
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=1)
    pytester.runpytest(
        "-p", "no:xdist", "--snapshot-matplotlib-report=json"
    ).assert_outcomes(passed=1)

    report = pytester.path / "figure-report" / "results.json"
    assert report.exists()


#: Conftest interrupting the controller at the first test report. Unless
#: `REORDERING` is "none", it first replays a change that would put xdist's
#: session finish after this plugin's, were this plugin's ordered by
#: registration: xdist marking it `trylast`, or this plugin registered last.
INTERRUPTING_CONFTEST = textwrap.dedent("""\
    import pytest

    REORDERING = {reordering!r}


    class InterruptController:
        def pytest_runtest_logreport(self, report):
            if report.when == "call":
                raise KeyboardInterrupt


    # `trylast`, to run once xdist has registered its session.
    @pytest.hookimpl(trylast=True)
    def pytest_configure(config):
        if hasattr(config, "workerinput"):
            return
        pm = config.pluginmanager
        pm.register(InterruptController())
        if REORDERING == "xdist-session-finish-trylast":
            # As xdist already marks its session start.
            dsession = pm.unregister(name="dsession")
            finish = type(dsession).pytest_sessionfinish
            finish.pytest_impl = dict(finish.pytest_impl, trylast=True)
            pm.register(dsession, "dsession")
        elif REORDERING == "plugin-registered-after-xdist":
            for name in ("syrupy_matplotlib_plugin", "syrupy_matplotlib_xdist"):
                pm.register(pm.unregister(name=name), name)
""")


@pytest.mark.parametrize(
    "reordering",
    ["none", "xdist-session-finish-trylast", "plugin-registered-after-xdist"],
)
def test_xdist_keeps_worker_records_when_controller_interrupted(
    pytester: pytest.Pytester, reordering: str
) -> None:
    """Interrupting the controller does not lose what the workers ran.

    The controller leaves xdist's test loop with the workers' "finished"
    events unprocessed, so xdist never reports them down; their records
    arrive all the same as they shut down, and must reach the summary and
    the report. Four tests on two workers are all sent out at once, so the
    workers run every one of them whatever the controller does. The last
    one sleeps: its worker is still busy when the controller finishes, so
    its records come in only while xdist's session finish waits for it to
    exit — which must therefore run before the reports are written, however
    the plugins were registered and whether xdist's implementation is
    `trylast` or not.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import time

            import matplotlib.pyplot as plt
            import pytest

            @pytest.mark.parametrize("n", [1, 2, 3, 4])
            def test_plots(snapshot_matplotlib, n):
                fig, ax = plt.subplots(); ax.plot([0, n])
                assert fig == snapshot_matplotlib
                if n == 4:
                    time.sleep(1)
        """)
    )
    pytester.runpytest("--snapshot-update", "-p", "no:xdist").assert_outcomes(passed=4)
    # Written only now: without xdist, the run above is no worker either,
    # and would be interrupted as well.
    pytester.makeconftest(INTERRUPTING_CONFTEST.format(reordering=reordering))

    result = pytester.runpytest("-n", "2", "--snapshot-matplotlib-report=json")

    assert result.ret == pytest.ExitCode.INTERRUPTED
    result.stdout.fnmatch_lines(["Images: 4 OK, 0 failed"])
    result.stdout.no_fnmatch_line("*xdist worker*")
    report = json.loads((pytester.path / "figure-report" / "results.json").read_text())
    assert report["summary"]["total"] == 4


def test_xdist_names_dead_worker_in_summary(pytester: pytest.Pytester) -> None:
    """A worker that dies mid-run is named in the summary, not silently dropped.

    Its records die with it, so the image counts and the reports miss its
    comparisons; the summary names the worker they came from. Under
    `-W error`, as a line rather than a warning: raised from session finish,
    the warning became an error that replaced the rest of the summary with
    a traceback.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import os

            import matplotlib.pyplot as plt

            def test_a_plot(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib

            def test_b_crash():
                os._exit(1)
        """)
    )
    pytester.runpytest(
        "-p", "no:xdist", "--snapshot-update", "-k", "test_a_plot"
    ).assert_outcomes(passed=1, deselected=1)

    result = pytester.runpytest("-W", "error", "-n", "1", "--max-worker-restart=0")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines([
        "*= FAILURES =*",
        "*= snapshot-matplotlib =*",
        "Images: 0 OK, 0 failed",
        (
            "xdist worker gw0 died before handing over its results; any "
            "comparisons it ran are missing from the image counts and the reports."
        ),
        "*= short test summary info =*",
        "FAILED test_plots.py::test_b_crash*",
    ])


def test_xdist_names_worker_that_finished_without_its_records(
    pytester: pytest.Pytester,
) -> None:
    """A worker that finished without handing its records over did not die.

    Here another plugin's session finish fails on the worker, so this
    plugin's never publishes; xdist still ships the rest of the worker's
    output, which tells the controller that the worker finished.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_a_plot(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib
        """)
    )
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=1)
    pytester.makeconftest("""\
        import pytest


        @pytest.hookimpl(tryfirst=True)
        def pytest_sessionfinish(session):
            if hasattr(session.config, "workerinput"):
                raise RuntimeError("another plugin's session finish failing")
    """)

    result = pytester.runpytest("-n", "1")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([
        (
            "xdist worker gw0 finished without handing over its results; any "
            "comparisons it ran are missing from the image counts and the reports."
        ),
    ])
