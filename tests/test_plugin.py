"""Integration tests for the plugin via pytester."""

from __future__ import annotations

import json
import textwrap

import pytest

SIMPLE_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_simple(snapshot_matplotlib):
        fig, ax = plt.subplots()
        ax.plot([1, 2, 3])
        assert fig == snapshot_matplotlib
""")

PARAMETRIZED_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt
    import pytest

    @pytest.mark.parametrize("color", ["red", "blue"])
    def test_colors(snapshot_matplotlib, color):
        fig, ax = plt.subplots()
        ax.plot([1, 2, 3], color=color)
        assert fig == snapshot_matplotlib
""")

MULTI_SNAPSHOT_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_multi(snapshot_matplotlib):
        fig1, ax = plt.subplots(); ax.plot([1, 2, 3])
        assert fig1 == snapshot_matplotlib
        fig2, ax = plt.subplots(); ax.plot([3, 2, 1])
        assert fig2 == snapshot_matplotlib
        fig3, ax = plt.subplots(); ax.plot([1, 1, 1])
        assert fig3 == snapshot_matplotlib(name="flat")
""")


def list_baselines(pytester: pytest.Pytester) -> list[str]:
    """Return the names of the baselines of `test_plots.py`, sorted.

    Args:
        pytester: The pytester fixture.

    Returns:
        The names of the `.png` files in `__snapshots__/test_plots/`.
    """
    snapshot_dir = pytester.path / "__snapshots__" / "test_plots"
    return sorted(p.name for p in snapshot_dir.glob("*.png"))


# ── Update mode ─────────────────────────────────────────────────────────────


def test_update_creates_baseline(pytester: pytest.Pytester) -> None:
    """`--snapshot-update` creates a `.png` under `__snapshots__/<module>/`."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)

    assert list_baselines(pytester) == ["test_simple.png"]


def test_update_parametrized(pytester: pytest.Pytester) -> None:
    """Update mode creates one baseline per parametrize combo."""
    pytester.makepyfile(test_plots=PARAMETRIZED_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=2)

    assert list_baselines(pytester) == ["test_colors[blue].png", "test_colors[red].png"]


def test_update_multi_snapshot(pytester: pytest.Pytester) -> None:
    """Each `== snapshot_matplotlib` in a test creates its own baseline."""
    pytester.makepyfile(test_plots=MULTI_SNAPSHOT_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)

    assert list_baselines(pytester) == [
        "test_multi.1.png",
        "test_multi.png",
        "test_multi[flat].png",
    ]


# ── Comparison pass / fail ──────────────────────────────────────────────────


def test_comparison_pass(pytester: pytest.Pytester) -> None:
    """After update, a rerun without flags passes."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")
    result = pytester.runpytest("-v")
    result.assert_outcomes(passed=1)


def test_comparison_fail_on_changed_figure(pytester: pytest.Pytester) -> None:
    """A modified figure fails comparison."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 0.01\n")
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(
        test_plots=SIMPLE_TEST.replace(
            "ax.plot([1, 2, 3])",
            'ax.scatter([1, 2, 3], [3, 2, 1], color="red", marker="x")',
        )
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1)


#: Conftest writing to `imported.json`, as the session finishes, which of
#: `matplotlib.testing`'s comparison modules the run imported.
IMPORT_PROBE_CONFTEST = textwrap.dedent("""\
    import json
    import sys

    def pytest_sessionfinish(session):
        imported = [
            name
            for name in (
                "matplotlib.testing.compare",
                "matplotlib.testing.decorators",
            )
            if name in sys.modules
        ]
        (session.config.rootpath / "imported.json").write_text(json.dumps(imported))
""")


def read_imported(pytester: pytest.Pytester) -> list[str]:
    """Return the comparison modules the last run imported.

    Args:
        pytester: The pytester fixture.

    Returns:
        What `IMPORT_PROBE_CONFTEST` recorded.
    """
    return json.loads((pytester.path / "imported.json").read_text())


def test_matching_figures_never_import_the_comparison_machinery(
    pytester: pytest.Pytester,
) -> None:
    """A run whose figures all match byte for byte leaves `compare` unimported.

    Importing `matplotlib.testing.compare` probes for ImageMagick, Ghostscript
    and Inkscape by running them, which every process using the fixture paid,
    every xdist worker too, though a byte-identical figure is never handed to
    `compare_images`. A report run, which keeps the images of passing
    comparisons, must not import it either. The first figure that differs
    does, and still fails on its RMS.
    """
    pytester.makeconftest(IMPORT_PROBE_CONFTEST)
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)

    pytester.runpytest().assert_outcomes(passed=1)
    assert read_imported(pytester) == []
    pytester.runpytest("--snapshot-matplotlib-report=json").assert_outcomes(passed=1)
    assert read_imported(pytester) == []

    pytester.makepyfile(test_plots=SIMPLE_TEST.replace("[1, 2, 3]", "[3, 2, 1]"))
    result = pytester.runpytest()

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*Images differ (RMS * > tolerance 0.0):*"])
    assert read_imported(pytester) == ["matplotlib.testing.compare"]


# ── Per-call overrides ──────────────────────────────────────────────────────

#: Two figures, each asserted against its own baseline.
TWO_FIGURES_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_two(snapshot_matplotlib):
        f1, a1 = plt.subplots(); a1.plot([1, 2, 3])
        assert f1 == snapshot_matplotlib
        f2, a2 = plt.subplots(); a2.plot([1, 2, 3])
        assert f2 == snapshot_matplotlib
""")

#: `TWO_FIGURES_TEST` with both figures changed.
TWO_FIGURES_CHANGED = TWO_FIGURES_TEST.replace("[1, 2, 3]", "[3, 2, 1]")


def test_per_call_tolerance(pytester: pytest.Pytester) -> None:
    """`snapshot_matplotlib(tolerance=...)` is accepted."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_x(snapshot_matplotlib):
                fig, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib(tolerance=5.0)
        """)
    )
    pytester.runpytest("--snapshot-update")
    result = pytester.runpytest("-v")
    result.assert_outcomes(passed=1)


def test_per_call_override_does_not_persist(pytester: pytest.Pytester) -> None:
    """A per-call override applies to one assertion only; the next reverts to default.

    The first assertion passes a changed figure under a huge tolerance; the
    second (bare) assertion must fail on the same change at the default
    tolerance. If the override leaked, the second assertion would pass too and
    the test would report ``passed=1`` instead of ``failed=1``.
    """
    pytester.makepyfile(test_plots=TWO_FIGURES_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)

    pytester.makepyfile(
        test_plots=TWO_FIGURES_CHANGED.replace(
            "f1 == snapshot_matplotlib", "f1 == snapshot_matplotlib(tolerance=1000)"
        )
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1)
    # The first assertion passed: the override, and the change, did apply.
    result.stdout.fnmatch_lines(["Images: 1 OK, 1 failed"])


def test_set_defaults_applies_to_every_assertion(pytester: pytest.Pytester) -> None:
    """A wrapper fixture's `set_defaults` holds for the whole test.

    Mirror image of `test_per_call_override_does_not_persist`: both figures
    change, and both assertions must ride the wrapper's huge tolerance. With
    `snapshot_matplotlib(tolerance=...)` in the wrapper — the recipe the
    README used to show — the second assertion would fall back to the default
    tolerance and fail.
    """
    pytester.makeconftest("""\
        import pytest

        @pytest.fixture
        def snapshot_matplotlib(snapshot_matplotlib):
            return snapshot_matplotlib.set_defaults(tolerance=1000)
    """)
    pytester.makepyfile(test_plots=TWO_FIGURES_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)

    pytester.makepyfile(test_plots=TWO_FIGURES_CHANGED)
    pytester.runpytest("-v").assert_outcomes(passed=1)


def test_unknown_policy_kwarg_rejected(pytester: pytest.Pytester) -> None:
    """Removed `policy=` kwarg raises a TypeError at call time.

    The test draws no figure: comparing one against its missing baseline
    would fail it whether the kwarg is rejected or not.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            def test_x(snapshot_matplotlib):
                snapshot_matplotlib(policy="image_only")
        """)
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        "*TypeError: *got an unexpected keyword argument 'policy'"
    ])


def test_unknown_policy_cli_rejected(pytester: pytest.Pytester) -> None:
    """Removed `--snapshot-matplotlib-policy` is unknown at parse time."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("--snapshot-matplotlib-policy=image_only")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([
        "*unrecognized arguments: --snapshot-matplotlib-policy=image_only"
    ])


# ── remove_text per-call option ──────────────────────────────────────────────


def test_remove_text_option(pytester: pytest.Pytester) -> None:
    """`snapshot_matplotlib(remove_text=True)` strips ticks before serializing.

    The stripping helper comes from `matplotlib.testing.decorators`, imported
    only when the option is on: the inner test checks it really ran, in a
    process where nothing imported that module before.
    """
    src = textwrap.dedent("""\
        import matplotlib.pyplot as plt

        def test_stripped(snapshot_matplotlib):
            fig, ax = plt.subplots()
            ax.set_title("Title to strip")
            ax.plot([1, 2, 3])
            assert fig == snapshot_matplotlib(remove_text=True)
            assert ax.get_title() == ""
    """)
    pytester.makepyfile(test_plots=src)
    pytester.runpytest("--snapshot-update", "-v").assert_outcomes(passed=1)
    pytester.runpytest("-v").assert_outcomes(passed=1)


def test_remove_text_ini_default(pytester: pytest.Pytester) -> None:
    """INI `snapshot_matplotlib_remove_text = true` applies without override."""
    pytester.makeini("[pytest]\nsnapshot_matplotlib_remove_text = true\n")
    src = textwrap.dedent("""\
        import matplotlib.pyplot as plt

        def test_default_stripped(snapshot_matplotlib):
            fig, ax = plt.subplots()
            ax.set_title("Title to strip")
            ax.plot([1, 2, 3])
            assert fig == snapshot_matplotlib
    """)
    pytester.makepyfile(test_plots=src)
    pytester.runpytest("--snapshot-update", "-v").assert_outcomes(passed=1)
    pytester.runpytest("-v").assert_outcomes(passed=1)


def test_savefig_kwargs_ini_default(pytester: pytest.Pytester) -> None:
    """INI `snapshot_matplotlib_savefig_kwargs` JSON applies without override."""
    pytester.makeini('[pytest]\nsnapshot_matplotlib_savefig_kwargs = {"dpi": 80}\n')
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update", "-v").assert_outcomes(passed=1)
    pytester.runpytest("-v").assert_outcomes(passed=1)


# ── Non-Figure operand raises ────────────────────────────────────────────────


def test_non_figure_operand_raises(pytester: pytest.Pytester) -> None:
    """Comparing something that isn't a Figure surfaces a clear error."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            def test_bad(snapshot_matplotlib):
                assert [1, 2, 3] == snapshot_matplotlib
        """)
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1)
    # Not the missing baseline, which would fail the test just the same.
    result.stdout.fnmatch_lines([
        "*TypeError: snapshot comparison expected a Figure, got list."
    ])


# ── Unused snapshot detection (syrupy's built-in) ───────────────────────────


def test_unused_snapshot_fails(pytester: pytest.Pytester) -> None:
    """An orphan `.png` in `__snapshots__/` fails without `--snapshot-update`."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")

    orphan = pytester.path / "__snapshots__" / "test_plots" / "test_orphan.png"
    orphan.write_bytes(b"not a real png but syrupy treats it as a baseline")

    result = pytester.runpytest("-v")
    # The test passes: what fails the run is the orphan.
    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["*1 snapshot unused*"])


def test_png_in_ignore_list_warns(pytester: pytest.Pytester) -> None:
    """Passing `--snapshot-ignore-file-extensions=png` warns in the summary.

    The warning goes through `Config.issue_config_time_warning`, so it lands
    in pytest's own warnings summary — no `-W default` needed, and it can't
    be lost to the user's stderr filters the way a bare `warnings.warn`
    during `pytest_configure` was.
    """
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")

    result = pytester.runpytest("--snapshot-ignore-file-extensions=png", "-v")
    result.stdout.fnmatch_lines(["*will not detect unused baselines*"])


def test_unused_snapshot_warn_only(pytester: pytest.Pytester) -> None:
    """`--snapshot-warn-unused` downgrades orphans to warnings."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")

    orphan = pytester.path / "__snapshots__" / "test_plots" / "test_orphan.png"
    orphan.write_bytes(b"whatever")

    result = pytester.runpytest("-v", "--snapshot-warn-unused")
    result.assert_outcomes(passed=1)
    # The test passes either way: the run's status is what the flag changes.
    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["*1 snapshot unused*"])


# ── Terminal summary ────────────────────────────────────────────────────────


def test_summary_printed_by_default(pytester: pytest.Pytester) -> None:
    """The image counts block appears without any flag."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")
    result = pytester.runpytest()
    result.stdout.fnmatch_lines([
        "*snapshot-matplotlib*",
        "Images: 1 OK, 0 failed",
    ])


def test_summary_mixed_outcomes(pytester: pytest.Pytester) -> None:
    """One passing + one failing test yields 1 OK / 1 failed image counts."""
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 0.01\n")
    source = textwrap.dedent("""\
        import matplotlib.pyplot as plt

        def test_ok(snapshot_matplotlib):
            fig, ax = plt.subplots(); ax.plot([1, 2, 3])
            assert fig == snapshot_matplotlib

        def test_fail(snapshot_matplotlib):
            fig, ax = plt.subplots(); ax.plot([3, 2, 1])
            assert fig == snapshot_matplotlib
    """)
    pytester.makepyfile(test_plots=source)
    pytester.runpytest("--snapshot-update")
    pytester.makepyfile(
        test_plots=source.replace(
            "ax.plot([3, 2, 1])",
            'ax.scatter([1, 2, 3], [9, 8, 7], color="red", marker="x")',
        )
    )
    result = pytester.runpytest()
    result.stdout.fnmatch_lines(["Images: 1 OK, 1 failed"])


def test_summary_verbose_lists_tests(pytester: pytest.Pytester) -> None:
    """With -v, each non-empty bucket lists its node ids."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update")
    result = pytester.runpytest("-v")
    result.stdout.fnmatch_lines([
        "*snapshot-matplotlib*",
        "Images: 1 OK, 0 failed",
        "*OK images (1):*",
        "*test_plots.py::test_simple*",
    ])


def test_summary_update_shows_created(pytester: pytest.Pytester) -> None:
    """`--snapshot-update` reports one `created` count."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("--snapshot-update")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([
        "*snapshot-matplotlib*",
        "Images: 1 created",
    ])


def test_summary_update_verbose_lists(pytester: pytest.Pytester) -> None:
    """`--snapshot-update -v` expands the `created` bucket with node ids."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.stdout.fnmatch_lines([
        "Images: 1 created",
        "*Created images (1):*",
        "*test_plots.py::test_simple*",
    ])


def test_summary_update_unchanged_not_relabeled_created(
    pytester: pytest.Pytester,
) -> None:
    """Re-running `--snapshot-update` on unchanged baselines reports OK, not created.

    The first update writes the baseline (`1 created`). A second update with an
    identical, deterministically-rendered figure must report the untouched
    baseline as OK — counting it as "created" again would be misleading.
    """
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update").stdout.fnmatch_lines(["Images: 1 created"])

    result = pytester.runpytest("--snapshot-update")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["Images: 1 OK, 0 failed"])


def test_summary_hidden_when_no_records(pytester: pytest.Pytester) -> None:
    """No snapshot_matplotlib tests -> no summary block."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            def test_nothing():
                assert 1 + 1 == 2
        """)
    )
    result = pytester.runpytest()
    result.stdout.no_fnmatch_line("*snapshot-matplotlib*")


# ── Auto-discovery / auto-assert / auto-close ───────────────────────────────

AUTO_TEST = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_auto(snapshot_matplotlib):
        fig, ax = plt.subplots()
        ax.plot([1, 2, 3])
""")


def test_auto_discovers_and_asserts(pytester: pytest.Pytester) -> None:
    """Unasserted figures are discovered and compared at teardown."""
    pytester.makepyfile(test_plots=AUTO_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)

    assert list_baselines(pytester) == ["test_auto.png"]

    result = pytester.runpytest("-v")
    result.assert_outcomes(passed=1)


def test_auto_fails_on_changed_figure(pytester: pytest.Pytester) -> None:
    """Auto-asserted figure mismatch is a call-phase failure, not a teardown error.

    A `pytest.fail` in fixture teardown would surface as `errors=1`, which
    is not counted as a test failure by CI. The plugin runs auto-assertions
    via a `pytest_runtest_call` hookwrapper to attribute the failure to the
    call phase instead.
    """
    pytester.makepyfile(test_plots=AUTO_TEST)
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 0.01\n")
    pytester.runpytest("--snapshot-update")

    pytester.makepyfile(
        test_plots=AUTO_TEST.replace(
            "ax.plot([1, 2, 3])",
            'ax.scatter([1, 2, 3], [9, 8, 7], color="red", marker="x")',
        )
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1, errors=0)
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])


def test_missing_baseline_recorded_in_summary(pytester: pytest.Pytester) -> None:
    """A missing baseline counts as a failed image in the summary.

    Syrupy's `_assert` skips `extension.matches()` when no baseline exists
    on disk. Without compensation the comparison record would never be
    written, so the summary would report `0 failed` even though the test
    failed.
    """
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])


def test_auto_missing_baseline_recorded_in_summary(pytester: pytest.Pytester) -> None:
    """Auto-asserted figure with no baseline counts in the summary too."""
    pytester.makepyfile(test_plots=AUTO_TEST)
    result = pytester.runpytest("-v")
    result.assert_outcomes(failed=1, errors=0)
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])


def test_serialization_error_recorded_in_summary(pytester: pytest.Pytester) -> None:
    """A figure that cannot be serialized counts as a failed image.

    Syrupy turns the exception into a failed assertion without calling
    `matches()`, and with a baseline on disk nothing else recorded it: the
    summary said `1 OK, 0 failed` next to a failed test.
    """
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    pytester.makeini(
        '[pytest]\nsnapshot_matplotlib_savefig_kwargs = {"format": "pdf"}\n'
    )

    result = pytester.runpytest()

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])


def test_auto_closes_figures(pytester: pytest.Pytester) -> None:
    """Fixture closes figures it auto-discovered."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt
            from matplotlib._pylab_helpers import Gcf

            def test_auto(snapshot_matplotlib):
                fig, ax = plt.subplots()
                ax.plot([1, 2, 3])

            def test_after_auto():
                assert len(Gcf.figs) == 0
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=2)


def test_auto_off_via_call(pytester: pytest.Pytester) -> None:
    """`snapshot_matplotlib(auto=False)` disables auto-assert and auto-close."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import os
            import matplotlib.pyplot as plt
            from matplotlib._pylab_helpers import Gcf

            def test_no_auto(snapshot_matplotlib):
                snapshot_matplotlib(auto=False)
                fig, ax = plt.subplots()
                ax.plot([1, 2, 3])
                os.environ["_FIGNUM"] = str(fig.number)

            def test_still_open():
                num = int(os.environ.pop("_FIGNUM"))
                assert num in Gcf.figs
                plt.close(num)
        """)
    )
    result = pytester.runpytest("-v")
    result.assert_outcomes(passed=2)


def test_auto_off_via_ini(pytester: pytest.Pytester) -> None:
    """`snapshot_matplotlib_auto = false` (INI) globally disables auto."""
    pytester.makepyfile(test_plots=AUTO_TEST)
    pytester.makeini("[pytest]\nsnapshot_matplotlib_auto = false\n")
    result = pytester.runpytest("-v")
    result.assert_outcomes(passed=1)


def test_explicit_assertion_not_duplicated(pytester: pytest.Pytester) -> None:
    """Explicitly asserted figures are not re-asserted by auto teardown."""
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)

    assert list_baselines(pytester) == ["test_simple.png"]


def test_auto_ignores_pre_existing_figures(pytester: pytest.Pytester) -> None:
    """Figures open before fixture setup are not auto-asserted or auto-closed."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt
            from matplotlib._pylab_helpers import Gcf

            _PRE_FIG = plt.figure()

            def test_auto(snapshot_matplotlib):
                fig, ax = plt.subplots()
                ax.plot([1, 2, 3])

            def test_pre_fig_still_open():
                assert _PRE_FIG.number in Gcf.figs
                plt.close(_PRE_FIG)
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=2)
    assert list_baselines(pytester) == ["test_auto.png"]


def test_auto_discovers_figure_reusing_a_closed_number(
    pytester: pytest.Pytester,
) -> None:
    """A figure recycling a closed pre-existing figure's number is still seen.

    matplotlib numbers a new figure `max(live numbers) + 1`, so closing the
    only open figure hands its number to the next one. Number-based baseline
    tracking treated that newcomer as pre-existing: no auto-assert, no
    auto-close, and the test passed green having compared nothing.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt
            from matplotlib._pylab_helpers import Gcf

            _PRE_FIG = plt.figure()

            def test_reused_number(snapshot_matplotlib):
                pre_num = _PRE_FIG.number
                plt.close(_PRE_FIG)
                fig, ax = plt.subplots()
                assert fig.number == pre_num  # the number really is recycled
                ax.plot([1, 2, 3])

            def test_new_figure_was_closed():
                assert len(Gcf.figs) == 0
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=2)
    assert list_baselines(pytester) == ["test_reused_number.png"]


def test_auto_asserts_multiple_figures(pytester: pytest.Pytester) -> None:
    """Multiple unasserted figures all get auto-asserted and auto-closed."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt
            from matplotlib._pylab_helpers import Gcf

            def test_two_figs(snapshot_matplotlib):
                f1, a1 = plt.subplots(); a1.plot([1, 2, 3])
                f2, a2 = plt.subplots(); a2.plot([3, 2, 1])

            def test_after():
                assert len(Gcf.figs) == 0
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=2)
    assert list_baselines(pytester) == ["test_two_figs.1.png", "test_two_figs.png"]


def test_auto_warns_when_nothing_compared(pytester: pytest.Pytester) -> None:
    """A bare `Figure()` is invisible to auto-discovery, so the run warns.

    Without the warning the test passes green while comparing nothing at
    all — the failure mode is indistinguishable from a real pass.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            from matplotlib.figure import Figure

            def test_bare_figure(snapshot_matplotlib):
                fig = Figure()
                fig.subplots().plot([1, 2, 3])
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["*snapshot_matplotlib compared no figure*"])


def test_explicit_assertion_of_bare_figure_does_not_warn(
    pytester: pytest.Pytester,
) -> None:
    """An explicit assertion counts as a comparison even for a non-pyplot figure."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            from matplotlib.figure import Figure

            def test_bare_figure(snapshot_matplotlib):
                fig = Figure()
                fig.subplots().plot([1, 2, 3])
                assert fig == snapshot_matplotlib
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)
    # Counting warnings would be hostage to whatever the installed matplotlib
    # deprecates this release; the message is the contract.
    result.stdout.no_fnmatch_line("*compared no figure*")


def test_auto_off_does_not_warn(pytester: pytest.Pytester) -> None:
    """`auto=False` opts out of the check along with the rest of auto mode."""
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            def test_no_figures(snapshot_matplotlib):
                snapshot_matplotlib(auto=False)
        """)
    )
    result = pytester.runpytest("--snapshot-update", "-v")
    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*compared no figure*")


def test_auto_reports_serialization_error_not_mismatch(
    pytester: pytest.Pytester,
) -> None:
    """A serialize failure under auto mode names the real error.

    Syrupy's `_assert` swallows every exception and returns `False`, so the
    auto path sees a plain failure with no comparison message behind it.
    Falling back to "figure mismatch" would blame the figure for a bad
    `savefig_kwargs` and send the user hunting a pixel diff that never ran.
    """
    pytester.makepyfile(test_plots=AUTO_TEST)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)

    pytester.makeini(
        '[pytest]\nsnapshot_matplotlib_savefig_kwargs = {"format": "pdf"}\n'
    )
    result = pytester.runpytest()

    result.assert_outcomes(failed=1, errors=0)
    result.stdout.fnmatch_lines(["*ValueError: savefig_kwargs must not set 'format'*"])
    result.stdout.no_fnmatch_line("*figure mismatch*")


def test_composed_style_list_renders(pytester: pytest.Pytester) -> None:
    """A multi-style INI value reaches `plt.style.context` as a list.

    Handed the raw `"classic,_classic_test_patch"` string, matplotlib
    raised `OSError` during fixture setup and every test in the suite
    errored out before its body ran.
    """
    pytester.makepyfile(test_plots=SIMPLE_TEST)
    pytester.makeini(
        "[pytest]\nsnapshot_matplotlib_style = classic, _classic_test_patch\n"
    )

    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    pytester.runpytest("-v").assert_outcomes(passed=1, errors=0)


# ── Derived assertions ──────────────────────────────────────────────────────


def test_use_extension_wrapper_fixture(pytester: pytest.Pytester) -> None:
    """A wrapper fixture may return `snapshot_matplotlib.use_extension(...)`.

    Syrupy rebuilds the assertion from its own fields, which cannot build
    this plugin's class. The derived assertion also takes over the auto
    path, so a figure the test leaves unasserted goes through the custom
    extension too, and an explicit assertion is not compared a second time.
    """
    pytester.makeconftest(
        textwrap.dedent("""\
            from pathlib import Path

            import pytest
            from syrupy_matplotlib import MplFigureExtension

            class LoggingExtension(MplFigureExtension):
                def serialize(self, data, **kwargs):
                    with Path("serialized.txt").open("a") as log:
                        log.write(f"{self._mpl_last_stem}\\n")
                    return super().serialize(data, **kwargs)

            @pytest.fixture
            def snapshot_matplotlib(snapshot_matplotlib):
                return snapshot_matplotlib.use_extension(LoggingExtension)
        """)
    )
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt

            def test_explicit(snapshot_matplotlib):
                fig, ax = plt.subplots()
                ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib

            def test_auto(snapshot_matplotlib):
                fig, ax = plt.subplots()
                ax.plot([3, 2, 1])
        """)
    )

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["Images: 2 created"])
    assert "compared no figure" not in result.stdout.str()
    serialized = (pytester.path / "serialized.txt").read_text().split()
    assert serialized == ["test_explicit", "test_auto"]


def test_derived_assertion_continues_the_snapshot_index(
    pytester: pytest.Pytester,
) -> None:
    """A figure asserted after `use_extension()` gets a baseline of its own.

    Syrupy restarts the index of a derived assertion at 0, which names the
    next figure after the test alone — the name the first figure already
    took, so one baseline file held the second figure for both.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import matplotlib.pyplot as plt
            from syrupy_matplotlib import MplFigureExtension

            def test_derive(snapshot_matplotlib):
                fig1, ax = plt.subplots(); ax.plot([1, 2, 3])
                assert fig1 == snapshot_matplotlib
                derived = snapshot_matplotlib.use_extension(MplFigureExtension)
                fig2, ax = plt.subplots(); ax.plot([3, 2, 1])
                assert fig2 == derived
                fig3, ax = plt.subplots(); ax.plot([1, 1, 1])
                assert fig3 == snapshot_matplotlib
                fig4, ax = plt.subplots(); ax.plot([2, 2, 2])  # left to auto
        """)
    )

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["Images: 4 created"])
    snap_dir = pytester.path / "__snapshots__" / "test_plots"
    assert sorted(p.name for p in snap_dir.glob("*.png")) == [
        "test_derive.1.png",
        "test_derive.2.png",
        "test_derive.3.png",
        "test_derive.png",
    ]
    assert len({p.read_bytes() for p in snap_dir.glob("*.png")}) == 4
    pytester.runpytest().assert_outcomes(passed=1)


# ── Garbage-collected figures ───────────────────────────────────────────────


def test_collected_figure_still_counts_as_compared(pytester: pytest.Pytester) -> None:
    """A figure asserted, closed and garbage-collected was still compared.

    The set of asserted figures is weak, so such a figure leaves it before
    the test ends; the "compared no figure" warning must not read the empty
    set as a test that compared nothing.
    """
    pytester.makepyfile(
        test_plots=textwrap.dedent("""\
            import gc

            import matplotlib.pyplot as plt

            def compare(snapshot_matplotlib):
                fig, ax = plt.subplots()
                ax.plot([1, 2, 3])
                assert fig == snapshot_matplotlib
                plt.close(fig)

            def test_helper(snapshot_matplotlib):
                compare(snapshot_matplotlib)
                gc.collect()
        """)
    )

    result = pytester.runpytest("--snapshot-update", "-v")

    result.assert_outcomes(passed=1)
    assert "compared no figure" not in result.stdout.str()


PER_CALL_EXTENSION_TESTS = {
    "explicit": """\
        def test_fig(snapshot_matplotlib):
            first, ax = plt.subplots(); ax.plot(FIRST)
            stale = first == snapshot_matplotlib(name="first")
            second, ax = plt.subplots(); ax.plot(SECOND)
            assert second == snapshot_matplotlib(name="second", extension_class=MyExt)
    """,
    "auto": """\
        def test_fig(snapshot_matplotlib):
            first, ax = plt.subplots(); ax.plot(FIRST)
            stale = first == snapshot_matplotlib(name="first")
            second, ax = plt.subplots(); ax.plot(SECOND)
            snapshot_matplotlib(name="second", extension_class=MyExt)
    """,
}


@pytest.mark.parametrize("path", ["explicit", "auto"], ids=["explicit", "auto"])
def test_per_call_extension_class_mismatch_is_explained(
    pytester: pytest.Pytester, path: str
) -> None:
    """A mismatch under `extension_class=` reports its RMS and its images.

    Syrupy puts the default extension instance back as soon as the assertion
    ends, so the message has to come from the instance that compared — and
    not from the default one, which still holds the message of the earlier
    failed assertion.
    """
    header = textwrap.dedent("""\
        import matplotlib.pyplot as plt
        from syrupy_matplotlib import MplFigureExtension

        class MyExt(MplFigureExtension):
            pass

    """)
    body = textwrap.dedent(PER_CALL_EXTENSION_TESTS[path])
    pytester.makepyfile(
        test_plots=f"{header}FIRST, SECOND = [1, 2, 3], [3, 2, 1]\n\n{body}"
    )
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    pytester.makepyfile(
        test_plots=f"{header}FIRST, SECOND = [1, 3, 2], [2, 3, 1]\n\n{body}"
    )

    result = pytester.runpytest()

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*Images differ (RMS *", "*test_fig?second?-diff.png"])
    result.stdout.no_fnmatch_line("*test_fig?first?-diff.png")
