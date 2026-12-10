"""Tests for _config.py: Config resolution from CLI and INI."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from typing import TYPE_CHECKING

import pytest

from syrupy_matplotlib import _config
from syrupy_matplotlib._config import Config
from syrupy_matplotlib._config import resolve_config

if TYPE_CHECKING:
    from pathlib import Path


def make_default_config(pytester: pytest.Pytester) -> Config:
    """Return the `Config` a run that sets no option resolves to.

    Args:
        pytester: The pytester fixture.

    Returns:
        The default configuration.
    """
    return Config(
        report=frozenset(),
        tolerance=0.0,
        style=("default",),
        backend="agg",
        auto=True,
        remove_text=False,
        savefig_kwargs={},
        report_dir=pytester.path / "figure-report",
        write_variants=False,
    )


def test_defaults(pytester: pytest.Pytester) -> None:
    """Config resolves sensible defaults with no CLI flags."""
    pytester.makeini("[pytest]")
    assert resolve_config(pytester.parseconfigure()) == make_default_config(pytester)


@pytest.mark.parametrize("option", ["auto", "remove_text"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("yes", True),
        ("true", True),
        ("1", True),
        ("no", False),
        ("false", False),
        ("0", False),
    ],
)
def test_boolean_ini_values(
    pytester: pytest.Pytester, option: str, value: str, expected: bool
) -> None:
    pytester.makeini(f"[pytest]\nsnapshot_matplotlib_{option} = {value}\n")
    cfg = resolve_config(pytester.parseconfigure())
    assert getattr(cfg, option) is expected


@pytest.mark.parametrize(
    ("line", "match"),
    [
        ("snapshot_matplotlib_auto = maybe", "Invalid snapshot_matplotlib_auto"),
        (
            "snapshot_matplotlib_tolerance = loose",
            "Invalid snapshot_matplotlib_tolerance",
        ),
        # A negative RMS threshold fails every comparison; name the mistake early.
        ("snapshot_matplotlib_tolerance = -1", "value '-1'.*non-negative"),
        # So does a NaN one, for every comparison that is not byte-identical:
        # NaN compares false with everything, `< 0` included.
        ("snapshot_matplotlib_tolerance = nan", "value 'nan'.*non-negative"),
        (
            "snapshot_matplotlib_remove_text = sometimes",
            "Invalid snapshot_matplotlib_remove_text",
        ),
        (
            "snapshot_matplotlib_savefig_kwargs = {not json}",
            "Invalid snapshot_matplotlib_savefig_kwargs JSON",
        ),
        ("snapshot_matplotlib_savefig_kwargs = [1, 2, 3]", "must be a JSON object"),
    ],
)
def test_invalid_ini_value_is_a_usage_error(
    pytester: pytest.Pytester, line: str, match: str
) -> None:
    pytester.makeini(f"[pytest]\n{line}\n")
    with pytest.raises(pytest.UsageError, match=match):
        pytester.parseconfigure()


def test_report_flag_default_html(pytester: pytest.Pytester) -> None:
    config = pytester.parseconfigure("--snapshot-matplotlib-report")
    cfg = resolve_config(config)
    assert cfg.report == frozenset({"html"})


def test_report_flag_multiple(pytester: pytest.Pytester) -> None:
    config = pytester.parseconfigure("--snapshot-matplotlib-report=html,json")
    cfg = resolve_config(config)
    assert cfg.report == frozenset({"html", "json"})


def test_invalid_report_type(pytester: pytest.Pytester) -> None:
    """`pytest_configure` translates the `ValueError` into a `UsageError`."""
    with pytest.raises(pytest.UsageError, match="Invalid --snapshot-matplotlib-report"):
        pytester.parseconfigure("--snapshot-matplotlib-report=pdf")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["--snapshot-matplotlib-report=pdf"],
            "*Invalid --snapshot-matplotlib-report type(s)*",
        ),
        # `pytest_configure` and the fixture read syrupy's options and session;
        # without the gate those lookups die as AttributeError tracebacks.
        (["-p", "no:syrupy"], "*requires the syrupy pytest plugin*"),
    ],
)
def test_usage_error_reports_cleanly(
    pytester: pytest.Pytester, args: list[str], message: str
) -> None:
    """A malformed flag, or `-p no:syrupy`, is a usage error.

    Not an INTERNALERROR traceback, which pytest exits with another status.
    """
    pytester.makepyfile(test_noop="def test_noop(): pass")
    result = pytester.runpytest(*args)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([message])


def test_ini_tolerance(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nsnapshot_matplotlib_tolerance = 5.5\n")
    config = pytester.parseconfigure()
    cfg = resolve_config(config)
    assert cfg.tolerance == 5.5


def test_savefig_kwargs_ini(pytester: pytest.Pytester) -> None:
    pytester.makeini(
        "[pytest]\n"
        'snapshot_matplotlib_savefig_kwargs = {"dpi": 150, "bbox_inches": "tight"}\n'
    )
    cfg = resolve_config(pytester.parseconfigure())
    assert cfg.savefig_kwargs == {"dpi": 150, "bbox_inches": "tight"}


def test_auto_whitespace_only_uses_default(pytester: pytest.Pytester) -> None:
    """An all-whitespace value is unset, not a malformed boolean.

    Written against `pyproject.toml` deliberately: configparser strips `.ini`
    values, so only a TOML source can deliver whitespace to `getini()`.
    """
    pytester.makepyprojecttoml(
        '[tool.pytest.ini_options]\nsnapshot_matplotlib_auto = "   "\n'
    )
    cfg = resolve_config(pytester.parseconfigure())
    assert cfg.auto is True


@pytest.mark.parametrize(
    "option",
    [
        "snapshot_matplotlib_tolerance",
        "snapshot_matplotlib_style",
        "snapshot_matplotlib_backend",
        "snapshot_matplotlib_auto",
        "snapshot_matplotlib_remove_text",
        "snapshot_matplotlib_savefig_kwargs",
    ],
)
def test_blank_ini_value_uses_default(pytester: pytest.Pytester, option: str) -> None:
    """A blank value means "unset" for every option, not just some of them.

    `snapshot_matplotlib_remove_text =` used to abort the run with
    "Expected true/false" while the same blank under
    `snapshot_matplotlib_auto` fell back to the default.
    """
    pytester.makeini(f"[pytest]\n{option} =\n")
    assert resolve_config(pytester.parseconfigure()) == make_default_config(pytester)


def test_style_accepts_a_composed_list(pytester: pytest.Pytester) -> None:
    """A comma-separated value composes styles the way matplotlib does.

    `plt.style.context()` applies styles left to right — that is how
    matplotlib's own suite reaches `("classic", "_classic_test_patch")`.
    Passing the whole string through raised an opaque `OSError` out of
    every test instead.
    """
    pytester.makeini(
        "[pytest]\nsnapshot_matplotlib_style = classic, _classic_test_patch\n"
    )
    cfg = resolve_config(pytester.parseconfigure())
    assert cfg.style == ("classic", "_classic_test_patch")


def test_report_dir_defaults_under_rootpath(pytester: pytest.Pytester) -> None:
    cfg = resolve_config(pytester.parseconfigure())
    assert cfg.report_dir == pytester.path / "figure-report"


def test_report_dir_ini_is_relative_to_rootpath(pytester: pytest.Pytester) -> None:
    pytester.makeini("[pytest]\nsnapshot_matplotlib_report_dir = build/figures\n")
    cfg = resolve_config(pytester.parseconfigure())
    assert cfg.report_dir == pytester.path / "build" / "figures"


def test_report_dir_cli_overrides_ini(pytester: pytest.Pytester) -> None:
    """The racing case is two invocations sharing one config file."""
    pytester.makeini("[pytest]\nsnapshot_matplotlib_report_dir = from-ini\n")
    cfg = resolve_config(
        pytester.parseconfigure("--snapshot-matplotlib-report-dir=from-cli")
    )
    assert cfg.report_dir == pytester.path / "from-cli"


def test_report_dir_accepts_an_absolute_path(
    pytester: pytest.Pytester, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere"
    cfg = resolve_config(
        pytester.parseconfigure(f"--snapshot-matplotlib-report-dir={target}")
    )
    assert cfg.report_dir == target


def test_report_dir_rejects_the_rootpath(pytester: pytest.Pytester) -> None:
    """The plugin clears `*.png` under this directory; the rootpath is off limits."""
    with pytest.raises(pytest.UsageError, match="resolves to the pytest rootpath"):
        pytester.parseconfigure("--snapshot-matplotlib-report-dir=.")


@pytest.mark.parametrize("raw", ["..", "../..", "figure-report/../.."])
def test_report_dir_rejects_relative_ancestors(
    pytester: pytest.Pytester, raw: str
) -> None:
    """`..` segments must not sneak the clearing sweep above the rootpath.

    The old guard compared the unresolved path against the rootpath alone, so
    `--snapshot-matplotlib-report-dir=..` passed — and the session-start sweep
    then deleted every `*.png` under the rootpath's parent, including the
    project's own `__snapshots__/` baselines.
    """
    with pytest.raises(pytest.UsageError, match="rootpath or one of its ancestors"):
        pytester.parseconfigure(f"--snapshot-matplotlib-report-dir={raw}")


def test_report_dir_rejects_an_absolute_ancestor(pytester: pytest.Pytester) -> None:
    """An absolute path above the rootpath is rejected like a relative one."""
    with pytest.raises(pytest.UsageError, match="rootpath or one of its ancestors"):
        pytester.parseconfigure(
            f"--snapshot-matplotlib-report-dir={pytester.path.parent}"
        )


def test_report_dir_accepts_a_sibling_directory(pytester: pytest.Pytester) -> None:
    """A `..` path that lands *beside* the rootpath, not above it, is fine."""
    cfg = resolve_config(
        pytester.parseconfigure("--snapshot-matplotlib-report-dir=../run-figures")
    )
    assert cfg.report_dir == pytester.path / ".." / "run-figures"


def test_variant_tag_is_empty_without_matplotlib_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A matplotlib without distribution metadata switches variants off.

    Rather than guess a version from `matplotlib.__version__`, which the tag
    deliberately does not read, an unreadable distribution yields no tag —
    and no tag means every comparison uses the canonical baseline.
    """

    def raise_not_found(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(_config, "get_distribution_version", raise_not_found)

    assert _config.derive_variant_tag() == ""


def count_version_lookups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make matplotlib's version metadata report 9.9.1, counting each lookup.

    Args:
        monkeypatch: The monkeypatch fixture.

    Returns:
        The distribution names looked up, in order, as the lookups happen.
    """
    lookups: list[str] = []

    def look_up(name: str) -> str:
        lookups.append(name)
        return "9.9.1"

    monkeypatch.setattr(_config, "get_distribution_version", look_up)
    return lookups


def test_plain_run_does_not_look_up_the_version(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configuring a run that pins no variant leaves the metadata unread.

    The lookup takes several milliseconds, which every pytest run of a project
    with the plugin installed paid at configure time, in every xdist worker
    too, even a run that never renders a figure. The tag is looked up on first
    use instead, and only once.
    """
    lookups = count_version_lookups(monkeypatch)

    config = pytester.parseconfigure()

    assert lookups == []
    plugin = config.pluginmanager.get_plugin("syrupy_matplotlib_plugin")
    assert plugin.config.variant == "mpl-9.9"
    assert plugin.config.variant == "mpl-9.9"
    assert lookups == ["matplotlib"]


def test_pin_run_looks_up_the_version_once(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pin run looks the tag up as it is configured, and never again.

    It has to, to refuse a run with no tag to pin to; the report header and
    the pruning of orphaned variants reuse that lookup.
    """
    lookups = count_version_lookups(monkeypatch)

    config = pytester.parseconfigure(
        "--snapshot-update", "--snapshot-matplotlib-pin-variant"
    )

    assert lookups == ["matplotlib"]
    plugin = config.pluginmanager.get_plugin("syrupy_matplotlib_plugin")
    assert plugin.config.variant == "mpl-9.9"
    assert lookups == ["matplotlib"]


def test_pin_without_a_variant_tag_is_an_error(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinning cannot name a directory when the tag is empty, so it refuses.

    Silently writing canonical baselines instead would make the pin run look
    like it recorded variants while overwriting the images it was meant to
    leave alone.
    """
    monkeypatch.setattr(_config, "derive_variant_tag", lambda: "")

    with pytest.raises(pytest.UsageError, match="version metadata"):
        pytester.parseconfigure(
            "--snapshot-update", "--snapshot-matplotlib-pin-variant"
        )


def test_pin_with_an_absolute_snapshot_dirname_is_an_error(
    pytester: pytest.Pytester,
) -> None:
    """Variants live beside the test files, which an absolute snapshot
    directory does not have; lookup is off there, so a pin run would record
    baselines nothing ever reads.
    """
    with pytest.raises(pytest.UsageError, match="does not support an absolute"):
        pytester.parseconfigure(
            "--snapshot-update",
            "--snapshot-matplotlib-pin-variant",
            "--snapshot-dirname",
            str(pytester.path / "abs-snapshots"),
        )


@pytest.mark.parametrize(
    "raw",
    [
        "tests/__snapshots__",
        "tests/__snapshots__/reports",
        "tests/__snapshots_variants__/reports",
    ],
    ids=["snapshot-dir", "below-snapshot-dir", "below-variant-root"],
)
def test_report_dir_rejects_a_directory_holding_baselines(
    pytester: pytest.Pytester, raw: str
) -> None:
    """The directory the plugin clears cannot be one the baselines live in."""
    with pytest.raises(pytest.UsageError, match="which holds baselines"):
        pytester.parseconfigure(f"--snapshot-matplotlib-report-dir={raw}")


def test_report_dir_rejects_a_custom_snapshot_dirname(
    pytester: pytest.Pytester,
) -> None:
    """The snapshot directory is the one `--snapshot-dirname` names."""
    with pytest.raises(pytest.UsageError, match="which holds baselines"):
        pytester.parseconfigure(
            "--snapshot-dirname=baselines",
            "--snapshot-matplotlib-report-dir=tests/baselines",
        )


def test_report_dir_rejects_an_absolute_snapshot_dirname(
    pytester: pytest.Pytester,
) -> None:
    """An absolute `--snapshot-dirname` is one directory, wherever it is."""
    baselines = pytester.path / "baselines"
    with pytest.raises(pytest.UsageError, match="which holds baselines"):
        pytester.parseconfigure(
            f"--snapshot-dirname={baselines}",
            f"--snapshot-matplotlib-report-dir={baselines}",
        )


def test_pin_without_update_is_an_error(pytester: pytest.Pytester) -> None:
    """Pinning is a modifier on `--snapshot-update`, not a mode of its own."""
    with pytest.raises(pytest.UsageError, match="--snapshot-update"):
        pytester.parseconfigure("--snapshot-matplotlib-pin-variant")


def test_pin_with_dist_but_no_workers_is_allowed(pytester: pytest.Pytester) -> None:
    """`--dist` without `--tx` or `-n` names no worker to run the tests in.

    Checked at configure time: what xdist makes of these options later
    depends on its version, which runs the tests itself or refuses them.
    """
    config = pytester.parseconfigure(
        "--snapshot-update", "--snapshot-matplotlib-pin-variant", "--dist", "load"
    )

    assert resolve_config(config).write_variants


def test_pin_under_xdist_is_an_error(pytester: pytest.Pytester) -> None:
    """Variant generation is single-process by construction.

    Redundant-variant deletions and their reporting are per-worker
    bookkeeping that would silently vanish from the controller's summary.
    The distribution mode and the workers are given separately here: xdist
    turns `-n` into them only once the configuration is over, see
    `test_pin_refuses_numprocesses`.
    """
    with pytest.raises(pytest.UsageError, match="does not run under pytest-xdist"):
        pytester.parseconfigure(
            "--snapshot-update",
            "--snapshot-matplotlib-pin-variant",
            "--dist",
            "load",
            "--tx",
            "2*popen",
        )
