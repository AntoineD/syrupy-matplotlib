"""Integration tests for per-environment baseline variants.

No test can choose the variant tag: it is derived from the installed
matplotlib, and there is no option, environment variable or flag value that
overrides it. Every variant path here is therefore built from `TAG`, never
from a literal like `mpl-3.10`, which would stop exercising the feature the
day CI bumps matplotlib.
"""

from __future__ import annotations

import inspect
import json
import textwrap
from importlib.metadata import version as get_distribution_version
from typing import TYPE_CHECKING

import pytest
import syrupy
from _helpers import FAILING_SESSION_FINISH_CONFTEST
from _helpers import FAILING_SESSION_FINISH_ERROR
from _helpers import read_json_report

if TYPE_CHECKING:
    from pathlib import Path


def _derive_tag() -> str:
    """Return the variant tag the plugin derives for this environment.

    Deliberately a second implementation of `_config.derive_variant_tag`,
    written from the documented rule rather than imported: importing it
    would make the tests agree with the code by construction.

    Returns:
        `mpl-<major>.<minor>` of the installed matplotlib.
    """
    major, _, rest = get_distribution_version("matplotlib").partition(".")
    return f"mpl-{major}.{rest.partition('.')[0]}"


TAG = _derive_tag()

PIN = "--snapshot-matplotlib-pin-variant"

#: Two visibly different figures. Drawing one or the other from the same test
#: name is how these tests make an environment "render differently".
PLOT_A = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_fig(snapshot_matplotlib):
        fig, ax = plt.subplots()
        ax.plot([1, 2, 3])
        assert fig == snapshot_matplotlib
""")

PLOT_B = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_fig(snapshot_matplotlib):
        fig, ax = plt.subplots()
        ax.scatter([1, 2, 3], [3, 1, 2], color="red", marker="x")
        assert fig == snapshot_matplotlib
""")

PLOT_C = textwrap.dedent("""\
    import matplotlib.pyplot as plt

    def test_fig(snapshot_matplotlib):
        fig, ax = plt.subplots()
        ax.bar([1, 2, 3], [3, 1, 2], color="green")
        assert fig == snapshot_matplotlib
""")

#: A plain syrupy snapshot. Requesting the `snapshot` fixture is what brings
#: syrupy's default extension into the session, and its discovery walks the
#: whole `__snapshots__/` tree rather than one module's directory.
PLAIN_SNAPSHOT = textwrap.dedent("""
    def test_text(snapshot):
        assert "hello" == snapshot
""")

#: A snapshot from another *single-file* `.png` extension, which parks a
#: stranger's baseline right in the module snapshot directory.
PNG_SNAPSHOT = textwrap.dedent("""
    from syrupy.extensions.image import PNGImageSnapshotExtension

    def test_raw(snapshot):
        assert b"not a real png" == snapshot.use_extension(PNGImageSnapshotExtension)
""")

CO_TENANT = PLOT_A + PLAIN_SNAPSHOT
CO_TENANT_VARIANT = PLOT_B + PLAIN_SNAPSHOT
CO_TENANT_PNG = PLOT_A + PNG_SNAPSHOT

#: Two parametrizations of one test, drawing different figures.
TWO_PLOTS = textwrap.dedent("""\
    import matplotlib.pyplot as plt
    import pytest

    @pytest.mark.parametrize("n", [1, 2])
    def test_fig(snapshot_matplotlib, n):
        fig, ax = plt.subplots()
        ax.plot([1, 2, 3]) if n == 1 else ax.scatter([1, 2], [2, 1])
        assert fig == snapshot_matplotlib
""")


def canonical_path(pytester: pytest.Pytester) -> Path:
    """Return the canonical baseline path for the shared one-test module.

    Args:
        pytester: The pytester fixture.

    Returns:
        Path to `__snapshots__/test_plots/test_fig.png`.
    """
    return pytester.path / "__snapshots__" / "test_plots" / "test_fig.png"


def variant_path(pytester: pytest.Pytester, tag: str = TAG) -> Path:
    """Return the variant baseline path for the shared one-test module.

    Args:
        pytester: The pytester fixture.
        tag: Variant tag naming the directory.

    Returns:
        Path to `__snapshots_variants__/<tag>/test_plots/test_fig.png`.
    """
    return (
        pytester.path / "__snapshots_variants__" / tag / "test_plots" / "test_fig.png"
    )


def copy_canonical_to(pytester: pytest.Pytester, target: Path) -> None:
    """Copy the canonical baseline to *target*, creating its directory.

    Args:
        pytester: The pytester fixture.
        target: Path of the copy.
    """
    target.parent.mkdir(parents=True)
    target.write_bytes(canonical_path(pytester).read_bytes())


def strip_assertion(source: str) -> str:
    """Return a `PLOT_*` source without its assertion, for auto-assert to make.

    Args:
        source: Test source asserting its figure explicitly.

    Returns:
        The source without its `assert fig == snapshot_matplotlib` line.
    """
    stripped = source.replace("    assert fig == snapshot_matplotlib\n", "")
    assert stripped != source, "no assertion to strip"
    return stripped


def make_changed(pytester: pytest.Pytester, canonical: str, changed: str) -> None:
    """Baseline the module drawing *canonical*, then leave it drawing *changed*.

    Args:
        pytester: The pytester fixture.
        canonical: Test source whose figure becomes the canonical baseline.
        changed: Test source the module holds from then on.
    """
    pytester.makepyfile(test_plots=canonical)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    pytester.makepyfile(test_plots=changed)


def make_variant(pytester: pytest.Pytester, canonical: str, variant: str) -> None:
    """Set up a module whose canonical and variant baselines differ.

    Leaves the module drawing *variant*, with *canonical* as its canonical
    baseline and *variant* as its variant baseline — i.e. the state of an
    environment that renders differently from the one the baselines were
    authored in. One update run renders both, *variant* from a module of its
    own whose baseline is then moved into the variant tree: these are the
    bytes a pin run writes, a baseline depending on the figure alone. The pin
    run itself is the business of
    `test_variants_live_outside_the_snapshot_directory`.

    Args:
        pytester: The pytester fixture.
        canonical: Test source whose figure becomes the canonical baseline.
        variant: Test source whose figure becomes the variant baseline.
    """
    pytester.makepyfile(test_plots=canonical, test_variant_render=variant)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    rendered = canonical_path(pytester).parents[1] / "test_variant_render"
    target = variant_path(pytester)
    target.parent.mkdir(parents=True)
    (rendered / "test_fig.png").rename(target)
    rendered.rmdir()
    (pytester.path / "test_variant_render.py").unlink()
    pytester.makepyfile(test_plots=variant)


def pin_second_parametrization(pytester: pytest.Pytester) -> Path:
    """Baseline `TWO_PLOTS`, then pin a variant for its second parametrization.

    Leaves the module drawing what that variant holds.

    Args:
        pytester: The pytester fixture.

    Returns:
        Path to the variant.
    """
    pytester.makepyfile(test_plots=TWO_PLOTS)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    pytester.makepyfile(
        test_plots=TWO_PLOTS.replace(
            "ax.scatter([1, 2], [2, 1])", "ax.bar([1, 2], [2, 1])"
        )
    )
    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=2)
    variant = variant_path(pytester).parent / "test_fig[2].png"
    assert variant.exists()
    return variant


def make_orphaned_variant(pytester: pytest.Pytester) -> Path:
    """Leave a variant baseline behind the test it belonged to.

    Pins a variant for the second of two parametrizations, then retires that
    one and lets a canonical re-baseline delete its canonical baseline.

    Args:
        pytester: The pytester fixture.

    Returns:
        Path to the variant, which no canonical baseline backs any more.
    """
    orphan = pin_second_parametrization(pytester)
    # Retire the second parametrization.
    pytester.makepyfile(
        test_plots=TWO_PLOTS.replace("[1, 2]", "[1]", 1).replace(
            "ax.plot([1, 2, 3]) if n == 1 else ax.scatter([1, 2], [2, 1])",
            "ax.plot([1, 2, 3])",
        )
    )
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    assert orphan.exists(), "a canonical re-baseline must leave variants alone"
    return orphan


def read_records(pytester: pytest.Pytester) -> dict:
    """Return the `results` mapping of the JSON report.

    Args:
        pytester: The pytester fixture.

    Returns:
        Mapping of record key to record dictionary.
    """
    return read_json_report(pytester)["results"]


# ── Comparison runs ─────────────────────────────────────────────────────────


def test_unrelated_variant_directory_ignored(pytester: pytest.Pytester) -> None:
    """A variant directory for another environment is invisible to the run.

    The plugin accounts for the tag directory of the environment it runs in
    and for nothing else — no other tag is reported, rewritten or deleted,
    whether or not this environment has variants of its own.
    """
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update")
    stray = variant_path(pytester, "mpl-0.1")
    copy_canonical_to(pytester, stray)

    result = pytester.runpytest()

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*unused*")
    assert stray.exists()


def test_directory_below_the_module_directory_ignored(
    pytester: pytest.Pytester,
) -> None:
    """A `.png` in a subdirectory of the module directory is not accounted for.

    Variants used to live at `__snapshots__/<module>/<tag>/`, so a suite
    upgrading from that layout still has such directories. They are not
    reported as unused (which would fail the run) and not deleted; removing
    them is a `git rm`.
    """
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update")
    legacy = canonical_path(pytester).parent / TAG / "test_fig.png"
    copy_canonical_to(pytester, legacy)

    result = pytester.runpytest()

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*unused*")
    assert result.ret == 0
    assert legacy.exists()


def test_variants_live_outside_the_snapshot_directory(
    pytester: pytest.Pytester,
) -> None:
    """Variants live in their own root, not under `__snapshots__/`.

    Pins the layout itself, which the rest of this module reaches only through
    `variant_path`. Everything under `__snapshots__/` is syrupy's to account
    for, and a variant describing another environment is unused there by
    definition — see the two tests below.
    """
    make_changed(pytester, PLOT_A, PLOT_B)
    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=1)

    assert (
        pytester.path / "__snapshots_variants__" / TAG / "test_plots" / "test_fig.png"
    ).exists()
    assert not (pytester.path / "__snapshots__" / TAG).exists()
    assert not (pytester.path / "__snapshots__" / "test_plots" / TAG).exists()


@pytest.mark.parametrize("source", [CO_TENANT, CO_TENANT_PNG])
def test_plain_snapshots_leave_a_foreign_variant_alone(
    pytester: pytest.Pytester, source: str
) -> None:
    """Another environment's variant survives a suite with ordinary snapshots.

    Requesting the `snapshot` fixture puts syrupy's default extension in the
    session, and it discovers every file under `__snapshots__/`; a single-file
    `.png` extension discovers `__snapshots__/test_plots/`. Neither knows about
    variants, so a variant stored below either root was reported as *its*
    unused snapshot — failing a run whose every test passed — and deleted by
    the next `--snapshot-update`.
    """
    pytester.makepyfile(test_plots=source)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    foreign = variant_path(pytester, "mpl-0.1")
    copy_canonical_to(pytester, foreign)

    result = pytester.runpytest()

    result.assert_outcomes(passed=2)
    result.stdout.no_fnmatch_line("*unused*")
    assert result.ret == 0

    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)

    assert foreign.exists(), "another environment's variant was deleted"


def test_plain_snapshots_do_not_flag_a_shadowed_canonical(
    pytester: pytest.Pytester,
) -> None:
    """Reading a variant still counts as using the canonical baseline.

    Syrupy records the location handed out by `get_location` as the snapshot
    the run used, and reports every other file under `__snapshots__/` as
    unused — which fails the session. Naming the variant there left the
    canonical baseline of every snapshot this environment has a variant for
    looking abandoned.
    """
    pytester.makepyfile(test_plots=CO_TENANT)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    pytester.makepyfile(test_plots=CO_TENANT_VARIANT)
    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=2)
    assert variant_path(pytester).exists()

    result = pytester.runpytest()

    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines([f"Images: 1 OK, 0 failed (variant baselines: {TAG})"])
    result.stdout.no_fnmatch_line("*unused*")
    assert result.ret == 0
    assert canonical_path(pytester).exists()


def test_variant_preferred_over_canonical(pytester: pytest.Pytester) -> None:
    """The variant baseline wins when it exists, and the report says so."""
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(passed=1)
    (record,) = read_records(pytester).values()
    assert record["baseline_variant"] == TAG


def test_fallback_to_canonical(pytester: pytest.Pytester) -> None:
    """With no variant file, the canonical baseline is used and passes."""
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update")

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(passed=1)
    assert not variant_path(pytester).exists()
    (record,) = read_records(pytester).values()
    assert record["baseline_variant"] is None


@pytest.mark.parametrize("explicit", [True, False])
def test_fallback_failure_reports_canonical(
    pytester: pytest.Pytester, explicit: bool
) -> None:
    """No variant plus a mismatching canonical fails against the canonical.

    Parametrized over the explicit `assert fig == snapshot_matplotlib` and
    the auto-assert paths, which reach `matches()` through different call
    sites.

    Args:
        pytester: The pytester fixture.
        explicit: Whether the test asserts explicitly or relies on auto-assert.
    """
    make_changed(
        pytester,
        canonical=PLOT_A if explicit else strip_assertion(PLOT_A),
        changed=PLOT_B if explicit else strip_assertion(PLOT_B),
    )

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(failed=1)
    (record,) = read_records(pytester).values()
    assert record["baseline_variant"] is None
    assert record["image_status"] == "diff"


@pytest.mark.parametrize("explicit", [True, False])
def test_variant_preferred_on_both_assertion_paths(
    pytester: pytest.Pytester, explicit: bool
) -> None:
    """Auto-assert honors the variant exactly as the explicit path does.

    Args:
        pytester: The pytester fixture.
        explicit: Whether the test asserts explicitly or relies on auto-assert.
    """
    make_variant(
        pytester,
        canonical=PLOT_A if explicit else strip_assertion(PLOT_A),
        variant=PLOT_B if explicit else strip_assertion(PLOT_B),
    )

    pytester.runpytest().assert_outcomes(passed=1)


def test_variant_mismatch_fails_against_variant(pytester: pytest.Pytester) -> None:
    """A figure matching neither baseline fails against the variant."""
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    pytester.makepyfile(test_plots=PLOT_C)

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(failed=1)
    (record,) = read_records(pytester).values()
    assert record["baseline_variant"] == TAG


def test_both_baselines_missing(pytester: pytest.Pytester) -> None:
    """No variant and no canonical fails as a missing baseline."""
    pytester.makepyfile(test_plots=PLOT_A)

    result = pytester.runpytest("--snapshot-matplotlib-report=json")

    result.assert_outcomes(failed=1)
    (record,) = read_records(pytester).values()
    assert record["image_status"] == "missing"


def test_variant_without_canonical_fails_a_comparison_run(
    pytester: pytest.Pytester,
) -> None:
    """A variant whose canonical baseline is gone fails instead of passing.

    The variant satisfies the read, so the comparison passed and the run said
    nothing: a baseline had been lost, the variant shadowing it could no
    longer be regenerated (a pin run compares against the canonical), and
    every environment without that variant was failing meanwhile.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    canonical_path(pytester).unlink()

    result = pytester.runpytest()

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines([
        f"*canonical baseline missing for 'test_fig'.*shadows it at *{TAG}*"
    ])
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])


def test_tolerance_respected_on_canonical_fallback(
    pytester: pytest.Pytester,
) -> None:
    """A sub-tolerance canonical difference passes without any variant."""
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 100\n")
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)

    result = pytester.runpytest()

    result.assert_outcomes(passed=1)
    assert not variant_path(pytester).exists()


# ── Update runs ─────────────────────────────────────────────────────────────


def test_variant_created_leaving_canonical_intact(
    pytester: pytest.Pytester,
) -> None:
    """Pinning writes the variant and does not touch the canonical bytes."""
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)
    canonical_bytes = canonical_path(pytester).read_bytes()

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["Images: 1 created"])
    result.stdout.no_fnmatch_line("*Can not relate snapshot location*")
    assert variant_path(pytester).exists()
    assert canonical_path(pytester).read_bytes() == canonical_bytes


def test_stale_variant_deleted(pytester: pytest.Pytester) -> None:
    """A variant the environment no longer needs is removed, canonical kept.

    The deletion is listed by record key, like every other bucket: a bare
    stem would be ambiguous the moment two modules declare a test of the
    same name.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    canonical_bytes = canonical_path(pytester).read_bytes()
    # This environment now renders what the canonical baseline holds.
    pytester.makepyfile(test_plots=PLOT_A)

    result = pytester.runpytest("--snapshot-update", PIN, "-v")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([
        "*1 variant deleted*",
        "*Deleted variant images (1):*",
        "    test_plots.py::test_fig::test_fig",
    ])
    assert not variant_path(pytester).exists()
    assert canonical_path(pytester).read_bytes() == canonical_bytes


def test_emptied_variant_directory_is_removed(pytester: pytest.Pytester) -> None:
    """Deleting the last variant takes its tag directory with it.

    An empty `mpl-<x>.<y>/` is not "an environment with variants", and a pin
    run that writes nothing never creates one — leaving it behind would make
    the next canonical re-baseline warn about variants that no longer exist.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    pytester.makepyfile(test_plots=PLOT_A)

    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=1)

    assert not variant_path(pytester).parent.exists()
    assert not variant_path(pytester).parent.parent.exists(), (
        "the tag directory outlived the last module it held variants for"
    )

    pytester.makepyfile(test_plots=PLOT_C)
    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*may now be stale*")


def test_empty_variant_directory_is_not_stale(pytester: pytest.Pytester) -> None:
    """A tag directory holding no baseline is not warned about.

    Guards the check independently of the deletion path above: the directory
    can also be emptied by hand or by a `git` checkout.
    """
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)
    variant_path(pytester).parent.mkdir(parents=True)

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*may now be stale*")


def test_stale_warning_scoped_to_the_rewritten_directory(
    pytester: pytest.Pytester,
) -> None:
    """Rewriting one module does not warn about another module's variants.

    The tags are collected from the snapshot directory being overwritten, so
    a module with no variants next to it stays silent no matter what sits in
    a sibling module's snapshot directory.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    # Back to the canonical render, so the updates below rewrite nothing here.
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.makepyfile(test_other=PLOT_A)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    # Only the module without variants renders something else from here on.
    pytester.makepyfile(test_other=PLOT_C)

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["Images: 1 OK, 0 failed, 1 created"])
    result.stdout.no_fnmatch_line("*may now be stale*")
    assert variant_path(pytester).exists()


def test_pin_run_clears_orphaned_variants(pytester: pytest.Pytester) -> None:
    """A variant whose test is gone is dropped by the next pin run.

    No assertion can report it — the test that owned it no longer runs — so a
    variant-writing run sweeps the tag directory for variants left without a
    canonical baseline, which is what makes them unusable.
    """
    orphan = make_orphaned_variant(pytester)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([
        "Deleted 1 orphaned variant baseline (no canonical baseline left):"
    ])
    # Not through `fnmatch_lines`: a parametrize id makes the path a glob.
    assert str(orphan) in result.stdout.str()
    assert not orphan.exists()


@pytest.mark.parametrize(
    "narrowing",
    [
        ["test_other.py"],
        ["test_plots.py::test_one"],
        ["-k", "test_one or test_fig"],
        ["--deselect", "test_plots.py::test_two"],
        ["--lf"],
    ],
    ids=["other-module", "node-id", "keyword", "deselect", "last-failed"],
)
def test_narrowed_pin_run_keeps_variants_of_tests_left_out(
    pytester: pytest.Pytester, narrowing: list[str]
) -> None:
    """A pin run that leaves a test out does not take its variant for an orphan.

    The canonical baseline of `test_two` is lost by accident, and its variant
    is the copy to restore it from. A full pin run fails that test, which
    keeps the variant; a run that never ran it is clean, and must not sweep
    what it could not judge.
    """
    two_tests = textwrap.dedent("""\
        import matplotlib.pyplot as plt

        def test_one(snapshot_matplotlib):
            fig, ax = plt.subplots()
            ax.plot(DATA)
            assert fig == snapshot_matplotlib

        def test_two(snapshot_matplotlib):
            fig, ax = plt.subplots()
            ax.plot(DATA[::-1])
            assert fig == snapshot_matplotlib
    """)
    pytester.makepyfile(test_plots=f"DATA = [1, 2, 3]\n{two_tests}", test_other=PLOT_A)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=3)
    pytester.makepyfile(test_plots=f"DATA = [1, 3, 2]\n{two_tests}")
    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=3)
    variant = variant_path(pytester).parent / "test_two.png"
    assert variant.exists()
    (canonical_path(pytester).parent / "test_two.png").unlink()
    # What `--lf` reads: `test_one` failed last time, and nothing else.
    cache = pytester.path / ".pytest_cache" / "v" / "cache" / "lastfailed"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"test_plots.py::test_one": True}))

    result = pytester.runpytest("--snapshot-update", PIN, *narrowing)

    assert result.ret == 0
    result.stdout.no_fnmatch_line("*orphaned variant baseline*")
    assert variant.exists()


@pytest.mark.parametrize(
    ("decorator", "first_line"),
    [
        ("@pytest.mark.skip", "pass"),
        ("@pytest.mark.xfail", "pass"),
        ("", "pytest.skip('not here')"),
    ],
    ids=["skip-mark", "xfail", "skip-in-body"],
)
def test_pin_run_keeps_variants_of_a_module_with_a_test_that_did_not_pass(
    pytester: pytest.Pytester, decorator: str, first_line: str
) -> None:
    """A pin run does not sweep a module one of whose tests did not pass.

    The canonical baseline of `test_two` is lost by accident, and its variant
    is the copy to restore it from. Skipped or xfailed, `test_two` cannot
    fail the run over it: the run is clean, and must not sweep what it could
    not judge.
    """
    two_tests = textwrap.dedent("""\
        import matplotlib.pyplot as plt
        import pytest

        def test_one(snapshot_matplotlib):
            fig, ax = plt.subplots()
            ax.plot(DATA)
            assert fig == snapshot_matplotlib

        DECORATOR
        def test_two(snapshot_matplotlib):
            FIRST_LINE
            fig, ax = plt.subplots()
            ax.plot(DATA[::-1])
            assert fig == snapshot_matplotlib
    """)
    plain = two_tests.replace("DECORATOR\n", "").replace("FIRST_LINE", "pass")
    pytester.makepyfile(test_plots=f"DATA = [1, 2, 3]\n{plain}")
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    pytester.makepyfile(test_plots=f"DATA = [1, 3, 2]\n{plain}")
    pytester.runpytest("--snapshot-update", PIN).assert_outcomes(passed=2)
    variant = variant_path(pytester).parent / "test_two.png"
    assert variant.exists()
    (canonical_path(pytester).parent / "test_two.png").unlink()
    marked = two_tests.replace("DECORATOR", decorator).replace("FIRST_LINE", first_line)
    pytester.makepyfile(test_plots=f"DATA = [1, 3, 2]\n{marked}")

    result = pytester.runpytest("--snapshot-update", PIN)

    assert result.ret == 0
    result.stdout.no_fnmatch_line("*orphaned variant baseline*")
    assert variant.exists()


@pytest.mark.parametrize(
    "option", ["--snapshot-no-cleanup", "--snapshot-disable-unused"]
)
def test_pin_run_keeps_orphaned_variants_when_cleanup_is_off(
    pytester: pytest.Pytester, option: str
) -> None:
    """A pin run deletes no orphaned variant when the user turned cleanup off.

    The prune stands in for syrupy's deletion of unused snapshots, which
    these two options disable.
    """
    if option not in inspect.getsource(syrupy.pytest_addoption):
        # Not reached with a syrupy that has both options.
        pytest.skip(  # pragma: no cover
            f"The installed syrupy has no {option} option."
        )
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    orphan = variant_path(pytester).parent / "test_gone.png"
    orphan.write_bytes(variant_path(pytester).read_bytes())

    result = pytester.runpytest("--snapshot-update", PIN, option)

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*orphaned variant baseline*")
    assert orphan.exists()


def test_pin_run_keeps_orphaned_variants_when_another_session_finish_fails(
    pytester: pytest.Pytester,
) -> None:
    """A pin run that ends in another plugin's traceback deletes no variant.

    Every test passes, but the run is not clean: it ends in that traceback,
    without the terminal summary that would list the deleted variants.
    """
    orphan = make_orphaned_variant(pytester)
    pytester.makeconftest(FAILING_SESSION_FINISH_CONFTEST)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.stderr.fnmatch_lines([FAILING_SESSION_FINISH_ERROR])
    assert orphan.exists()


def test_matching_canonical_writes_nothing(pytester: pytest.Pytester) -> None:
    """Pinning an unchanged figure creates no variant directory at all."""
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update")

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    assert not variant_path(pytester).parent.exists()


def test_variant_generation_is_idempotent(pytester: pytest.Pytester) -> None:
    """Re-pinning an unchanged variant reports a match, not a creation.

    The record is the one a comparison run would produce — a match against
    the variant baseline — so the summary and the report name the variant
    instead of claiming the render matches the canonical baseline it just
    differed from.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    variant_bytes = variant_path(pytester).read_bytes()

    result = pytester.runpytest(
        "--snapshot-update", PIN, "--snapshot-matplotlib-report=json"
    )

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([f"Images: 1 OK, 0 failed (variant baselines: {TAG})"])
    result.stdout.no_fnmatch_line("*created*")
    assert variant_path(pytester).read_bytes() == variant_bytes
    (record,) = read_records(pytester).values()
    assert record["image_status"] == "match"
    assert record["baseline_variant"] == TAG


def test_pin_run_leaves_no_stray_artifacts(pytester: pytest.Pytester) -> None:
    """Without a report, a variant-writing run leaves nothing in figure-report.

    The canonical comparison behind the write decision produces
    actual/expected/diff files; no record references them, so they must not
    outlive the run.
    """
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    assert variant_path(pytester).exists()
    assert not (pytester.path / "figure-report").exists()


def test_pin_over_a_resized_canonical_writes_a_variant(
    pytester: pytest.Pytester,
) -> None:
    """A figsize change makes the canonical comparison a shape mismatch.

    `compare_images` raises instead of returning an RMS there, so the result
    carries no diff image. The pin run must still read it as "differs", write
    the variant, and clean up the partial artifact set behind it.
    """
    make_changed(
        pytester,
        canonical=PLOT_A.replace("plt.subplots()", "plt.subplots(figsize=(3, 3))"),
        changed=PLOT_A.replace("plt.subplots()", "plt.subplots(figsize=(5, 4))"),
    )

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    assert variant_path(pytester).exists()
    assert not (pytester.path / "figure-report").exists()


def test_pin_report_shows_the_canonical_comparison(
    pytester: pytest.Pytester,
) -> None:
    """With a report, the GENERATED record carries the canonical comparison.

    The images show what the variant answers; the mismatch message is
    dropped, since a generated baseline is not a failure.
    """
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)

    result = pytester.runpytest(
        "--snapshot-update", PIN, "--snapshot-matplotlib-report=json"
    )

    result.assert_outcomes(passed=1)
    (record,) = read_records(pytester).values()
    assert record["image_status"] == "generated"
    assert record["rms"] is not None
    assert record["result_image"] is not None
    assert record["baseline_image"] is not None
    assert record["error_message"] is None
    assert record["baseline_variant"] is None


def test_missing_canonical_refuses_to_pin(pytester: pytest.Pytester) -> None:
    """A snapshot cannot exist as a variant only."""
    pytester.makepyfile(test_plots=PLOT_A)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*canonical baseline missing*"])
    assert not canonical_path(pytester).exists()
    assert not variant_path(pytester).parent.exists()


def test_missing_canonical_with_existing_variant_refuses(
    pytester: pytest.Pytester,
) -> None:
    """Deleting the canonical does not let its variant live on alone.

    The variant satisfies the baseline read, so without the read-time check
    this run passed silently (the render is byte-equal to the variant) and
    left a variant-only snapshot behind — failing every other environment.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    canonical_path(pytester).unlink()
    variant_bytes = variant_path(pytester).read_bytes()

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*canonical baseline missing*"])
    result.stdout.no_fnmatch_line("*created*")
    assert variant_path(pytester).read_bytes() == variant_bytes


def test_pin_against_an_unreadable_canonical_counts_as_failed(
    pytester: pytest.Pytester,
) -> None:
    """A pin run whose comparison raises reports a failure, not a creation.

    The write is counted as created before the canonical comparison runs; a
    canonical baseline that is not an image makes that comparison raise, and
    the count must not survive it.
    """
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=1)
    canonical_path(pytester).write_bytes(b"version https://git-lfs.github.com/\n")

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["Images: 0 OK, 1 failed"])
    result.stdout.no_fnmatch_line("*created*")
    assert not variant_path(pytester).exists()


def test_sub_tolerance_difference_writes_no_variant(
    pytester: pytest.Pytester,
) -> None:
    """A difference the tolerance absorbs is not worth a variant file."""
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 100\n")
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    assert not variant_path(pytester).parent.exists()


def test_update_without_the_flag_leaves_variants_alone(
    pytester: pytest.Pytester,
) -> None:
    """A canonical re-baseline neither deletes nor rewrites variants.

    Before the `discover_snapshots` override this printed
    `1 unused snapshot deleted` and unlinked the variant.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    variant_bytes = variant_path(pytester).read_bytes()
    pytester.makepyfile(test_plots=PLOT_C)

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*unused snapshot*")
    result.stdout.fnmatch_lines([f"*variant baselines for {TAG} may now be stale*"])
    assert variant_path(pytester).read_bytes() == variant_bytes


def test_stale_warning_ignores_unrelated_directories(
    pytester: pytest.Pytester,
) -> None:
    """Only directories shaped like a variant tag are reported stale."""
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    (pytester.path / "__snapshots__" / "test_plots" / "archive").mkdir()
    pytester.makepyfile(test_plots=PLOT_C)

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines([f"*variant baselines for {TAG} may now be stale*"])
    result.stdout.no_fnmatch_line("*archive*")


def test_no_stale_warning_when_nothing_rewritten(pytester: pytest.Pytester) -> None:
    """An idempotent `--snapshot-update` does not cry stale.

    The warning says "canonical baselines rewritten"; a run whose figures
    all match the canonical baselines rewrote nothing.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)
    pytester.makepyfile(test_plots=PLOT_A)

    result = pytester.runpytest("--snapshot-update")

    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["Images: 1 OK, 0 failed"])
    result.stdout.no_fnmatch_line("*may now be stale*")


def test_pinning_does_not_flag_canonical_unused(pytester: pytest.Pytester) -> None:
    """A variant-writing run counts the canonical baselines it read as used.

    Mirror of the previous test, on the mode that would lose the most: syrupy
    deletes what it reports unused when updating, so a pin run that named
    variant locations as the snapshots it used would delete the canonical
    baselines it exists to compare against.
    """
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*unused snapshot*")
    assert canonical_path(pytester).exists()


def test_last_failed_narrows_generation(pytester: pytest.Pytester) -> None:
    """`--lf` writes variants for the failing tests only."""
    pytester.makepyfile(
        test_plots=TWO_PLOTS.replace(" if n == 1 else ax.scatter([1, 2], [2, 1])", "")
    )
    pytester.runpytest("--snapshot-update").assert_outcomes(passed=2)
    # Only the second parametrization renders something else from here on.
    pytester.makepyfile(test_plots=TWO_PLOTS)
    pytester.runpytest().assert_outcomes(passed=1, failed=1)

    result = pytester.runpytest("--snapshot-update", PIN, "--lf")

    result.assert_outcomes(passed=1)
    variant_dir = variant_path(pytester).parent
    assert [p.name for p in variant_dir.iterdir()] == ["test_fig[2].png"]


# ── Derivation, flag errors, header ─────────────────────────────────────────


def test_tag_follows_installed_matplotlib(pytester: pytest.Pytester) -> None:
    """The directory is named after the installed matplotlib, nothing else."""
    make_changed(pytester, canonical=PLOT_A, changed=PLOT_B)

    result = pytester.runpytest("--snapshot-update", PIN)

    result.stdout.fnmatch_lines([f"snapshot-matplotlib: environment '{TAG}'*"])
    assert variant_path(pytester).exists()


def test_absolute_snapshot_dirname_disables_variants(
    pytester: pytest.Pytester,
) -> None:
    """Variants are inert when syrupy's `--snapshot-dirname` is absolute.

    The variant root sits beside the test files, which a detached snapshot
    tree does not have. Every mode must fall back to canonical-only behavior
    rather than crash walking `module_dir.parents` past the filesystem root —
    including a rewrite, whose stale-variant scan has no root to look in.
    """
    dirname = ("--snapshot-dirname", str(pytester.path / "abs-snapshots"))
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update", *dirname).assert_outcomes(passed=1)
    pytester.makepyfile(test_plots=PLOT_B)
    result = pytester.runpytest("--snapshot-update", *dirname)
    result.assert_outcomes(passed=1)
    result.stdout.no_fnmatch_line("*may now be stale*")

    result = pytester.runpytest(*dirname)

    result.assert_outcomes(passed=1)
    assert not (pytester.path / "__snapshots_variants__").exists()


def test_pin_refuses_numprocesses(pytester: pytest.Pytester) -> None:
    """`-n` is refused like the distribution mode and the workers it stands for.

    A real run: xdist turns `-n` into them in `pytest_cmdline_main`, which
    `parseconfigure` does not run.
    """
    pytester.makepyfile(test_plots=PLOT_A)

    result = pytester.runpytest("--snapshot-update", PIN, "-n", "2")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*{PIN} does not run under pytest-xdist*"])


@pytest.mark.parametrize(
    "xdist_args",
    [("-n", "0"), ("--dist", "load"), ("-p", "no:xdist")],
    ids=["no-workers", "dist-without-workers", "xdist-disabled"],
)
def test_pin_runs_when_xdist_does_not_distribute(
    pytester: pytest.Pytester, xdist_args: tuple[str, ...]
) -> None:
    """xdist installed, or even asked for, is not xdist distributing the tests."""
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update", "-p", "no:xdist")

    result = pytester.runpytest("--snapshot-update", PIN, *xdist_args)

    result.assert_outcomes(passed=1)


def test_header_absent_without_pinning(pytester: pytest.Pytester) -> None:
    """A comparison run says nothing in the header.

    The tag is only interesting when the run acts on it; a suite that never
    renders a figure must not gain a header line from having the plugin
    installed.
    """
    pytester.makepyfile(test_plots=PLOT_A)
    pytester.runpytest("--snapshot-update")

    result = pytester.runpytest()

    result.stdout.no_fnmatch_line("*snapshot-matplotlib: environment*")


def test_summary_names_the_variant_actually_used(pytester: pytest.Pytester) -> None:
    """A comparison that reads a variant says so in the summary line."""
    make_variant(pytester, canonical=PLOT_A, variant=PLOT_B)

    result = pytester.runpytest()

    result.stdout.fnmatch_lines([f"Images: 1 OK, 0 failed (variant baselines: {TAG})"])


# ── xdist ───────────────────────────────────────────────────────────────────


def test_variant_read_under_xdist(pytester: pytest.Pytester) -> None:
    """Variant lookup works on workers, which is what CI actually runs."""
    pin_second_parametrization(pytester)

    result = pytester.runpytest("-n", "2")

    result.assert_outcomes(passed=2)
    result.stdout.no_fnmatch_line("*unused snapshot*")
