"""Integration tests exercising the xdist code paths in `_plugin.py`."""

from __future__ import annotations

import textwrap

import pytest
from _helpers import read_json_report

XDIST_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt
    import pytest

    @pytest.mark.parametrize("n", [1, 2, 3, 4])
    def test_plots(snapshot_matplotlib, n):
        fig, ax = plt.subplots(); ax.plot([0, n])
        assert fig == snapshot_matplotlib
""")


@pytest.mark.parametrize("workers", [1, 2])
def test_xdist_report_merge(pytester: pytest.Pytester, workers: int) -> None:
    """Workers hand their records to the controller, which writes the report."""
    pytester.makepyfile(test_plots=XDIST_TEST)
    pytester.runpytest("--snapshot-update", "-p", "no:xdist")

    result = pytester.runpytest("-n", str(workers), "--snapshot-matplotlib-report=json")
    result.assert_outcomes(passed=4)

    summary = read_json_report(pytester)["summary"]
    assert summary["total"] == 4
    assert summary["passed"] == 4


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
    pytester.makepyfile(**{
        "pkg/__init__": "",
        "pkg/sub/__init__": "",
        "pkg/test_plots": src,
        "pkg/sub/test_plots": src,
    })

    pytester.runpytest("--snapshot-update", "-p", "no:xdist").assert_outcomes(passed=4)

    # Run with the report flag so MATCH artifacts are kept under their
    # per-module subdirs; without it, an all-pass run leaves no files.
    result = pytester.runpytest("-n", "2", "--snapshot-matplotlib-report=json")
    result.assert_outcomes(passed=4, failed=0, errors=0)

    report = pytester.path / "figure-report"
    pkg_dir = report / "pkg" / "test_plots"
    sub_dir = report / "pkg" / "sub" / "test_plots"
    assert pkg_dir.is_dir()
    assert sub_dir.is_dir()


def test_no_xdist_plugin_report_path(pytester: pytest.Pytester) -> None:
    """With `-p no:xdist`, `pytest_sessionfinish` takes the non-xdist branch."""
    pytester.makepyfile(test_plots=XDIST_TEST)
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=4)
    pytester.runpytest(
        "-p", "no:xdist", "--snapshot-matplotlib-report=json"
    ).assert_outcomes(passed=4)

    report = pytester.path / "figure-report" / "results.json"
    assert report.exists()


#: Conftest interrupting the controller at the first test report. Unless
#: `REORDERING` is "none", it first replays a change that would put xdist's
#: session finish after this plugin's, were this plugin's ordered by
#: registration: xdist marking it `trylast`, or this plugin registered last.
#: The controller's session finish starts by creating a `finishing` file.
INTERRUPTING_CONFTEST = textwrap.dedent("""\
    import pytest

    REORDERING = {reordering!r}


    class InterruptController:
        def pytest_runtest_logreport(self, report):
            if report.when == "call":
                raise KeyboardInterrupt

        @pytest.hookimpl(tryfirst=True)
        def pytest_sessionfinish(self, session):
            (session.config.rootpath / "finishing").touch()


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
    one waits for the controller's session finish to start: its worker is
    still busy then, so its records come in only while xdist's session
    finish waits for it to exit — which must therefore run before the
    reports are written, however the plugins were registered and whether
    xdist's implementation is `trylast` or not.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import os
            import time
            from pathlib import Path

            import matplotlib.pyplot as plt
            import pytest

            @pytest.mark.parametrize("n", [1, 2, 3, 4])
            def test_plots(snapshot_matplotlib, n):
                fig, ax = plt.subplots(); ax.plot([0, n])
                assert fig == snapshot_matplotlib
                if n == 4 and "PYTEST_XDIST_WORKER" in os.environ:
                    finishing = Path(__file__).with_name("finishing")
                    deadline = time.monotonic() + 30
                    while not finishing.exists():
                        assert time.monotonic() < deadline, "no session finish"
                        time.sleep(0.01)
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
    assert read_json_report(pytester)["summary"]["total"] == 4


#: Two tests that compare a figure, which `-n 2` sends one to each worker.
#: They crash on gw1 when `CRASH_ON_GW1` is true.
TWO_WORKERS_TEST = textwrap.dedent("""\
    import os

    import matplotlib.pyplot as plt
    import pytest

    CRASH_ON_GW1 = {crash_on_gw1!r}

    @pytest.mark.parametrize("n", [1, 2])
    def test_plot(snapshot_matplotlib, n):
        if CRASH_ON_GW1 and os.environ.get("PYTEST_XDIST_WORKER") == "gw1":
            os._exit(1)
        fig, ax = plt.subplots(); ax.plot([1, 2, 3])
        assert fig == snapshot_matplotlib
""")


def test_xdist_names_dead_worker_in_summary(pytester: pytest.Pytester) -> None:
    """A worker that dies mid-run is named in the summary, not silently dropped.

    Its records die with it, so the image counts and the reports miss its
    comparisons; the summary names the worker they came from. As a line
    rather than a warning: raised from session finish, the warning became,
    where warnings are errors, an error that replaced the rest of the
    summary with a traceback.
    """
    pytester.makepyfile(test_plots=TWO_WORKERS_TEST.format(crash_on_gw1=True))
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=2)
    # Only the plugin's own warnings are errors: those of its dependencies,
    # which come and go with their versions, are not this test's business.
    pytester.makeini("[pytest]\nfilterwarnings =\n    error:::syrupy_matplotlib\n")

    result = pytester.runpytest("-n", "2", "--max-worker-restart=0")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines([
        "*= FAILURES =*",
        "*= snapshot-matplotlib =*",
        "Images: 1 OK, 0 failed",
        (
            "xdist worker gw1 died before handing over its results; any "
            "comparisons it ran are missing from the image counts and the reports."
        ),
        "*= short test summary info =*",
        "FAILED test_plots.py::test_plot*",
    ])


def test_xdist_keeps_quiet_about_dead_worker_in_suite_without_figures(
    pytester: pytest.Pytester,
) -> None:
    """A suite that compares no image hears nothing of a worker that crashed.

    It has the plugin installed, but the crash is none of its business: no
    worker handed over a record that would say images were compared.
    """
    pytester.makepyfile(
        test_plain=textwrap.dedent("""\
            import os

            def test_a_pass():
                pass

            def test_b_crash():
                os._exit(1)
        """)
    )

    result = pytester.runpytest("-n", "2")

    result.assert_outcomes(passed=1, failed=1)
    result.stdout.no_fnmatch_line("*= snapshot-matplotlib =*")
    result.stdout.no_fnmatch_line("*handing over*")


def test_xdist_names_worker_that_finished_without_its_records(
    pytester: pytest.Pytester,
) -> None:
    """A worker that finished without handing its records over did not die.

    Here another plugin's session-finish wrapper fails on gw1 before this
    plugin's could start, so it never publishes; xdist still ships the rest
    of the worker's output, which tells the controller that the worker
    finished.
    """
    pytester.makepyfile(test_plots=TWO_WORKERS_TEST.format(crash_on_gw1=False))
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=2)
    pytester.makeconftest("""\
        import os

        import pytest


        @pytest.hookimpl(wrapper=True)
        def pytest_sessionfinish(session):
            if os.environ.get("PYTEST_XDIST_WORKER") == "gw1":
                raise RuntimeError("another plugin's session-finish wrapper failing")
            return (yield)
    """)

    result = pytester.runpytest("-n", "2")

    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines([
        "Images: 1 OK, 0 failed",
        (
            "xdist worker gw1 finished without handing over its results; any "
            "comparisons it ran are missing from the image counts and the reports."
        ),
    ])


@pytest.mark.parametrize(
    "xdist_plugin", ["xdist", "xdist.plugin"], ids=["entry-point", "module"]
)
def test_xdist_recognized_under_either_plugin_name(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, xdist_plugin: str
) -> None:
    """The controller gathers the workers' records however xdist was loaded.

    Without plugin autoload, `-p xdist.plugin` registers xdist under the name
    of its module rather than of its entry point. Workers taken for
    controllers would each write a report of their own records, and the
    controller would print no summary.
    """
    pytester.makepyfile(test_plots=XDIST_TEST)
    pytester.runpytest("--snapshot-update", "-p", "no:xdist")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

    result = pytester.runpytest(
        "-p",
        xdist_plugin,
        "-p",
        "syrupy",
        "-p",
        "syrupy_matplotlib._plugin",
        "-n",
        "2",
        "--snapshot-matplotlib-report=json",
    )

    result.assert_outcomes(passed=4)
    result.stdout.fnmatch_lines(["Images: 4 OK, 0 failed"])
    assert read_json_report(pytester)["summary"]["total"] == 4


def test_xdist_counts_records_of_worker_whose_session_finish_fails(
    pytester: pytest.Pytester,
) -> None:
    """Another plugin's failing session finish costs a worker nothing here.

    This plugin hands the worker's records over once every plain session
    finish has run, failing or not — as 0.3.0 did, whose session finish ran
    before a root conftest's.
    """
    pytester.makepyfile(test_plots=XDIST_TEST)
    pytester.runpytest("-p", "no:xdist", "--snapshot-update").assert_outcomes(passed=4)
    pytester.makeconftest("""\
        import os


        def pytest_sessionfinish(session):
            if "PYTEST_XDIST_WORKER" in os.environ:
                raise RuntimeError("another plugin's session finish failing")
    """)

    result = pytester.runpytest("-n", "2", "--snapshot-matplotlib-report=json")

    result.assert_outcomes(passed=4)
    result.stdout.fnmatch_lines(["Images: 4 OK, 0 failed"])
    result.stdout.no_fnmatch_line("*handing over*")
    assert read_json_report(pytester)["summary"]["total"] == 4
