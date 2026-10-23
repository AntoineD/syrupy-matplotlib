"""syrupy-matplotlib plugin: hook registration and orchestration.

The plugin owns:

- CLI/INI registration for the `--snapshot-matplotlib-*` options.
- A `Plugin` singleton exposing `config`, `collector`, and `diff_dir` to the
  `snapshot_matplotlib` fixture.
- Session-finish reporting (HTML/JSON), which under xdist covers the records
  the workers hand to the controller (`_xdist`).
- Pruning variant baselines that no canonical baseline backs, which syrupy's
  unused-snapshot cleanup cannot see (`_prune_orphaned_variants`).
"""

from __future__ import annotations

import contextlib
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import pytest

from . import _config
from . import _xdist
from ._config import resolve_config
from ._reporting import ResultCollector
from ._types import ImageMatchStatus

if TYPE_CHECKING:
    import weakref
    from collections.abc import Generator

    from matplotlib.figure import Figure

    from ._assertion import MplSnapshotAssertion
    from ._config import Config
    from ._reporting import ResultRecord

__all__ = ["snapshot_matplotlib"]

# This module is imported at every pytest startup via the plugin entry
# point, so it must stay cheap: matplotlib and syrupy (~400 ms together)
# are only reachable through `_fixture`/`_extension`, which are imported
# lazily, inside the code paths that actually need them.

#: Stashed on `item.stash` so `pytest_runtest_call` can run auto-assertions
#: during the call phase. Populated only when the fixture is requested.
AUTO_STATE_KEY: pytest.StashKey[
    tuple[MplSnapshotAssertion, weakref.WeakSet[Figure]]
] = pytest.StashKey()

#: Top-level files the report generators write. Cleared at session start so a
#: fixed suite's green run cannot leave the previous run's report standing.
_REPORT_FILENAMES = ("report.html", "report-basic.html", "results.json", "styles.css")

#: Name of an xdist result fragment, which each worker wrote to the report
#: directory up to 0.3.0 — `_results-<session uid>-<worker id>.json`, by way
#: of a `.tmp` sibling renamed into place. Nothing writes them any more, but
#: a session that died before merging them left them behind.
_LEGACY_FRAGMENT_NAME = re.compile(r"_results-[0-9a-f]{32}-.+\.json(\.tmp)?")


@pytest.fixture
def snapshot_matplotlib(
    request: pytest.FixtureRequest,
) -> Generator[MplSnapshotAssertion, None, None]:
    """Provide a matplotlib-aware snapshot assertion.

    Thin wrapper so this entry-point module stays cheap to import: the
    matplotlib/syrupy machinery in `_fixture` loads on the first test that
    actually requests the fixture. See `_fixture.generate_snapshot_assertion`
    for the full behavior documentation.

    Args:
        request: Pytest's fixture request object.

    Yields:
        A configured `MplSnapshotAssertion` usable with `==`.
    """
    from ._fixture import generate_snapshot_assertion

    yield from generate_snapshot_assertion(request)


# ── CLI / INI registration ──────────────────────────────────────────────────


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register `--snapshot-matplotlib-*` CLI flags and INI options.

    Args:
        parser: The pytest argument parser.
    """
    group = parser.getgroup("syrupy-matplotlib", "Matplotlib figure comparison")
    group.addoption(
        "--snapshot-matplotlib-report",
        metavar="TYPES",
        nargs="?",
        const="html",
        default=None,
        help=(
            "Generate a report. TYPES is a comma-separated list of "
            "html (default), json, basic-html. Write "
            "--snapshot-matplotlib-report=TYPES when a test path follows, "
            "or the path is read as TYPES."
        ),
    )
    group.addoption(
        "--snapshot-matplotlib-report-dir",
        metavar="DIR",
        default=None,
        help=(
            "Directory for comparison artifacts and reports "
            f"(default: {_config.DEFAULT_REPORT_DIR}, relative to the rootdir). "
            "Overrides snapshot_matplotlib_report_dir."
        ),
    )
    group.addoption(
        "--snapshot-matplotlib-pin-variant",
        action="store_true",
        default=False,
        help=(
            "With --snapshot-update, write the baselines this run renders as "
            "variants pinned to the installed matplotlib "
            "(__snapshots_variants__/mpl-<major>.<minor>/<module>/) instead of "
            "rewriting the canonical baselines. Comparison runs pick those up "
            "automatically and need no flag."
        ),
    )
    parser.addini(
        "snapshot_matplotlib_report_dir",
        help="Default directory for comparison artifacts and reports.",
        default=_config.DEFAULT_REPORT_DIR,
    )
    parser.addini(
        "snapshot_matplotlib_tolerance",
        help="Default RMS tolerance.",
        default=_config.DEFAULT_TOLERANCE,
    )
    parser.addini(
        "snapshot_matplotlib_style",
        help="Default matplotlib style.",
        default=_config.DEFAULT_STYLE,
    )
    parser.addini(
        "snapshot_matplotlib_backend",
        help="Default matplotlib backend.",
        default=_config.DEFAULT_BACKEND,
    )
    parser.addini(
        "snapshot_matplotlib_auto",
        help="Default auto-discover / auto-assert / auto-close behavior (true/false).",
        default=_config.DEFAULT_AUTO,
    )
    parser.addini(
        "snapshot_matplotlib_remove_text",
        help="Default remove-text behavior (true/false).",
        default=_config.DEFAULT_REMOVE_TEXT,
    )
    parser.addini(
        "snapshot_matplotlib_savefig_kwargs",
        help="Default Figure.savefig() kwargs as a JSON object, e.g. '{\"dpi\": 150}'.",
        default=_config.DEFAULT_SAVEFIG_KWARGS,
    )


# ── Plugin registration ─────────────────────────────────────────────────────


def pytest_configure(config: pytest.Config) -> None:
    """Create the `Plugin` singleton and hook up xdist when present.

    Args:
        config: The pytest `Config` object.

    Raises:
        pytest.UsageError: If the syrupy plugin is not registered, or if any
            `--snapshot-matplotlib-*` flag or `snapshot_matplotlib_*` INI
            value is malformed.
    """
    # Everything downstream reads syrupy's options (`update_snapshots`,
    # `ignore_file_extensions`) and its session object; without the plugin
    # those lookups surface as AttributeError INTERNALERROR tracebacks.
    if not config.pluginmanager.hasplugin("syrupy"):
        msg = (
            "syrupy-matplotlib requires the syrupy pytest plugin, "
            "which is not registered (disabled via -p no:syrupy?)."
        )
        raise pytest.UsageError(msg)

    # A bare `ValueError` escaping `pytest_configure` renders as a pluggy
    # INTERNALERROR traceback; `UsageError` gets pytest's one-line treatment,
    # which is what a typo'd flag deserves.
    try:
        mpl_config = resolve_config(config)
    except ValueError as e:
        raise pytest.UsageError(str(e)) from e
    diff_dir = mpl_config.report_dir

    is_xdist = config.pluginmanager.hasplugin("xdist")
    is_xdist_worker = is_xdist and _xdist._is_worker(config)
    plugin = Plugin(
        config=mpl_config,
        diff_dir=diff_dir,
        rootpath=Path(config.rootpath),
        update_snapshots=bool(config.option.update_snapshots),
        is_xdist_worker=is_xdist_worker,
    )
    config.pluginmanager.register(plugin, name="syrupy_matplotlib_plugin")

    _warn_if_png_ignored(config)

    if is_xdist and not is_xdist_worker:
        plugin.xdist_coordinator = _xdist.XdistCoordinator(plugin.collector)
        config.pluginmanager.register(
            plugin.xdist_coordinator, name="syrupy_matplotlib_xdist"
        )


def pytest_unconfigure(config: pytest.Config) -> None:
    """Reset the class-level extension bindings made during the session.

    Without this, a later pytest session in the same process (repeated
    `pytest.main()` calls, pytester's in-process runner) reads the previous
    session's collector and rootpath.

    The extension module is looked up in `sys.modules` rather than imported:
    a session that never used the fixture never loaded matplotlib, and
    unconfigure must not become the thing that loads it.

    Args:
        config: The pytest `Config` object (unused).
    """
    ext_module = sys.modules.get(f"{__package__}._extension")
    if ext_module is None:
        return
    ext_module.MplFigureExtension._mpl_collector = None
    ext_module.MplFigureExtension._mpl_rootpath = None
    ext_module.MplFigureExtension._mpl_update_snapshots = False
    ext_module.MplFigureExtension._mpl_keep_match_artifacts = False
    ext_module.MplFigureExtension._mpl_variant = ""
    ext_module.MplFigureExtension._mpl_write_variants = False
    ext_module.MplFigureExtension._mpl_scanned_dirs.clear()


def _print_comparison_summary(
    terminalreporter: Any,
    records: list[ResultRecord],
    *,
    verbose: bool,
    deleted_variants: list[str] | None = None,
    lost_workers: str | None = None,
) -> None:
    """Write the image counts block to the pytest terminal.

    Only records that actually ran an image comparison contribute (update
    mode emits ``GENERATED`` records that count as "created").

    Args:
        terminalreporter: Pytest's terminal reporter.
        records: All comparison records collected this session.
        verbose: When ``True``, list the node ids under each bucket.
        deleted_variants: Snapshots whose variant baseline was removed as
            redundant, or ``None`` when none were.
        lost_workers: The sentence naming the xdist workers whose records
            are missing from *records*, or ``None`` to name none.
    """
    deleted = deleted_variants or []
    ok_images: list[str] = []
    created_images: list[str] = []
    failed_images: list[str] = []

    for r in records:
        # `image_status` is the enum's str value; str-enum equality lets the
        # member patterns match it directly. `_` covers DIFF and MISSING.
        match r.image_status:
            case ImageMatchStatus.MATCH:
                ok_images.append(r.test_name)
            case ImageMatchStatus.GENERATED:
                created_images.append(r.test_name)
            case _:
                failed_images.append(r.test_name)

    # Lost workers alone still print the counts: they are what the sentence
    # says is short.
    if not (ok_images or created_images or failed_images or deleted or lost_workers):
        return

    terminalreporter.write_sep("=", "snapshot-matplotlib")
    line = _format_category_line("Images", ok_images, created_images, failed_images)
    if deleted:
        noun = "variant" if len(deleted) == 1 else "variants"
        line += f", {len(deleted)} {noun} deleted"
    variants_used = sorted({r.baseline_variant for r in records if r.baseline_variant})
    if variants_used:
        # Only when a variant baseline was really compared against: a suite
        # without variant directories must read exactly as it did before.
        line += f" (variant baselines: {', '.join(variants_used)})"
    terminalreporter.write_line(line)

    if verbose:
        _write_bucket(terminalreporter, "OK images", ok_images)
        _write_bucket(terminalreporter, "Created images", created_images)
        _write_bucket(terminalreporter, "Failed images", failed_images)
        _write_bucket(terminalreporter, "Deleted variant images", deleted)

    if lost_workers:
        # A line of the summary rather than a warning: raised from session
        # finish, a warning turned into an error by `-W error` or
        # `filterwarnings = error` ended the run in a traceback, without the
        # rest of the summary.
        terminalreporter.write_line(lost_workers)


def _format_category_line(
    title: str,
    ok: list[str],
    created: list[str],
    failed: list[str],
) -> str:
    """Format one summary line.

    Pure update-mode runs collapse to ``"Title: N created"``. Otherwise the
    classic ``"N OK, M failed"`` format is preserved, with an optional
    trailing ``", K created"`` fragment when both styles appear together.

    Args:
        title: Bucket label (e.g. ``"Images"``).
        ok: Node ids that passed.
        created: Node ids whose baselines were just written.
        failed: Node ids that failed.

    Returns:
        A single formatted line.
    """
    if created and not (ok or failed):
        return f"{title}: {len(created)} created"
    line = f"{title}: {len(ok)} OK, {len(failed)} failed"
    if created:
        line += f", {len(created)} created"
    return line


def _write_bucket(terminalreporter: Any, title: str, names: list[str]) -> None:
    """Render one labelled group of test node ids.

    Args:
        terminalreporter: Pytest's terminal reporter.
        title: Heading for the bucket.
        names: Node ids to list under the heading.
    """
    if not names:
        return
    terminalreporter.write_line(f"  {title} ({len(names)}):")
    for n in names:
        terminalreporter.write_line(f"    {n}")


def _warn_if_png_ignored(config: pytest.Config) -> None:
    """Emit a warning when `--snapshot-ignore-file-extensions` includes `png`.

    Syrupy walks `__snapshots__/` for unused-snapshot detection and skips
    files whose extension is in the ignore list; ignoring `png` would
    silently disable figure discovery.

    Routed through `issue_config_time_warning`: a bare `warnings.warn`
    during `pytest_configure` runs before pytest's warning capture is
    installed, so it bypassed the warnings summary and only surfaced on
    stderr when the user's filters happened to allow it.

    Args:
        config: The pytest `Config` object.
    """
    exts = config.option.ignore_file_extensions or []
    if any(e.strip().lstrip(".").lower() == "png" for e in exts):
        # ASCII only: the message travels through the terminal writer, whose
        # encoding on Windows is cp1252 — an em-dash arrives as byte 0x97 and
        # breaks any UTF-8 consumer of the output (pytester, CI log viewers).
        config.issue_config_time_warning(
            UserWarning(
                "--snapshot-ignore-file-extensions includes 'png'; "
                "syrupy-matplotlib will not detect unused baselines."
            ),
            stacklevel=2,
        )


# ── Plugin class ────────────────────────────────────────────────────────────


class Plugin:
    """Singleton holding session-wide state the fixture reads from.

    Exposes `config`, `collector`, and `diff_dir` as public attributes so
    `_fixture.py` can assemble a `MplSnapshotAssertion` without importing
    module-level globals.
    """

    config: Config
    """Resolved plugin configuration."""

    diff_dir: Path
    """Directory where pixel-comparison artifacts and reports land."""

    rootpath: Path
    """Pytest rootpath; namespaces artifact paths under `figure-report/`."""

    update_snapshots: bool
    """`True` when `--snapshot-update` is active."""

    collector: ResultCollector
    """Accumulates comparison outcomes across the session."""

    xdist_coordinator: _xdist.XdistCoordinator | None
    """Gathers the workers' records into `collector` on the xdist controller;
    `None` everywhere else."""

    _is_xdist_worker: bool
    """`True` when running as an xdist worker."""

    _pruned_variants: list[Path]
    """Orphaned variant baselines a variant-writing run deleted, for the
    terminal summary."""

    def __init__(
        self,
        config: Config,
        diff_dir: Path,
        rootpath: Path,
        update_snapshots: bool,
        is_xdist_worker: bool = False,
    ) -> None:
        """Args:
        config: Resolved plugin configuration.
        diff_dir: Directory where pixel-comparison artifacts are written.
        rootpath: Pytest rootpath, used to namespace artifact paths.
        update_snapshots: Value of `--snapshot-update`.
        is_xdist_worker: `True` when this process is an xdist worker.
        """  # ruff: ignore[missing-blank-line-after-summary]
        self.config = config
        self.diff_dir = diff_dir
        self.rootpath = rootpath
        self.update_snapshots = update_snapshots
        self.collector = ResultCollector(results_root=diff_dir)
        self.xdist_coordinator = None
        self._is_xdist_worker = is_xdist_worker
        self._pruned_variants = []

    def bind_extension_class(self) -> None:
        """Stamp session-wide state onto `MplFigureExtension` class attributes.

        Called from fixture setup rather than `pytest_configure` so the
        entry-point module never imports the matplotlib-heavy extension at
        startup. The first call is also what looks the variant tag up
        (`Config.variant`), so a run that pins no variant and never requests
        the fixture never reads matplotlib's version metadata. Idempotent —
        every fixture instance re-stamps the same session values.
        """
        from ._extension import MplFigureExtension

        MplFigureExtension._mpl_collector = self.collector
        MplFigureExtension._mpl_rootpath = self.rootpath
        MplFigureExtension._mpl_update_snapshots = self.update_snapshots
        MplFigureExtension._mpl_keep_match_artifacts = bool(self.config.report)
        MplFigureExtension._mpl_variant = self.config.variant
        MplFigureExtension._mpl_write_variants = self.config.write_variants

    def pytest_report_header(self) -> str | None:
        """Announce that this run pins baselines to its environment.

        Only variant-writing runs get a header line. A comparison run cannot
        know whether any variant exists until tests execute, and printing the
        tag unconditionally would put a line in front of every suite that has
        the plugin installed and never renders a figure. Comparison runs that
        do read a variant say so in the terminal summary instead.

        Returns:
            The header line, or `None` when this run writes canonical
            baselines.
        """
        if not self.config.write_variants:
            return None
        # ASCII only: this line goes through the terminal writer, whose
        # encoding on Windows is cp1252.
        return (
            f"snapshot-matplotlib: environment '{self.config.variant}' "
            "-> pinning variant baselines"
        )

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_call(self, item: pytest.Item) -> Generator[None, None, None]:
        """Run auto-assertions during the call phase, not teardown.

        A mismatch raised here is recorded as a test failure (the call phase
        propagates it), so it shows up under "FAILED" in the terminal and
        gets the standard pytest treatment. Doing this during teardown would
        produce an "ERROR at teardown" report instead, which doesn't count
        as a test failure.

        Args:
            item: The pytest item being executed.

        Returns:
            The result produced by the wrapped `pytest_runtest_call` hook.

        Yields:
            Control to the inner hookimpls so the test body runs first.
        """
        result = yield
        # Guard on the stash key before importing: this wrapper runs for
        # every test, and `_fixture` must only load when the fixture was
        # actually requested somewhere.
        if AUTO_STATE_KEY in item.stash:
            from ._fixture import run_auto_assertions

            run_auto_assertions(item)
        return result

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        """Clear what an earlier session left in the artifact directory.

        Controller-only: a worker shares the directory with its siblings and
        would delete artifacts they are still writing. Skipped under
        ``--collect-only``, which runs no comparison and writes nothing — a
        quick collection pass must not destroy the failure report the user
        may be reading.

        Args:
            session: The current pytest session.
        """
        if self._is_xdist_worker or session.config.option.collectonly:
            return
        _clear_previous_artifacts(self.diff_dir)

    @pytest.hookimpl(wrapper=True, trylast=True)
    def pytest_sessionfinish(
        self,
        session: pytest.Session,
        exitstatus: int,
    ) -> Generator[None, None, None]:
        """Write the configured reports, or hand a worker's records over.

        A `trylast` wrapper: its code past the `yield` runs after every plain
        implementation, whatever their `tryfirst` or `trylast` — an order
        pluggy guarantees, unlike the order in which the plugins were
        registered, which is all a plain implementation could go by. It also
        runs before the code past the `yield` of every other wrapper, pytest's
        terminal reporter and xdist among them, but for a `trylast` one
        registered after this plugin, such as one in a conftest loaded during
        collection.

        On the xdist controller, the records of every worker are merged here
        (`_xdist.XdistCoordinator`): after xdist's own session finish, a
        plain implementation, has waited for the workers to exit — the
        records of a worker an interrupted run never reported down arrive
        only then — and ahead of the reports and of the terminal summary,
        which pytest's terminal reporter writes past its wrapper's `yield`.
        On a worker, xdist's wrapper ships `config.workeroutput` past its own
        `yield`, so the records published here still go with it.

        A wrapped implementation that raises does not cancel any of this:
        one plugin's failure must not cost the run the records of a worker,
        or the reports. It does cancel the deletion of orphaned variants
        (`_prune_orphaned_variants`), which takes a clean run: this one ends
        in a traceback, without the terminal summary that would list them.
        The exception then goes on as it came, and is the one pytest
        reports, even should this work fail too.

        Args:
            session: The current pytest session.
            exitstatus: Session exit code; a variant-writing run prunes
                orphaned variants only when it is zero.

        Returns:
            The result of the wrapped `pytest_sessionfinish` implementations.

        Yields:
            Control to the wrapped implementations, which run first.
        """
        try:
            result = yield
        except BaseException:
            # Raised now, an error of this plugin's would take the place of
            # the one going on.
            with contextlib.suppress(Exception):
                self._finish_session(session, clean=False)
            raise
        self._finish_session(session, clean=exitstatus == 0)
        return result

    def pytest_terminal_summary(
        self,
        terminalreporter: Any,
        exitstatus: int,
        config: pytest.Config,
    ) -> None:
        """Print an image counts summary at the end of the run.

        Runs only on the xdist controller (or in non-xdist mode), where it
        also names the workers whose comparisons the counts miss — when a
        worker handed over a comparison at all, so that a suite comparing no
        image hears nothing of a worker that crashed. With ``-v`` (or higher
        verbosity), each bucket is expanded to list the pytest node ids that
        landed in it.

        Args:
            terminalreporter: Pytest's terminal reporter.
            exitstatus: Session exit code (unused).
            config: The pytest `Config` object.
        """
        if self._is_xdist_worker:
            return
        _print_comparison_summary(
            terminalreporter,
            self.collector.records,
            verbose=int(config.option.verbose) >= 1,
            deleted_variants=self.collector.deleted_variants,
            lost_workers=(
                None
                if self.xdist_coordinator is None
                else self.xdist_coordinator.describe_lost_workers()
            ),
        )
        self._report_pruned_variants(terminalreporter)
        self._warn_about_stale_variants(terminalreporter)

    def _finish_session(self, session: pytest.Session, *, clean: bool) -> None:
        """Write the configured reports, or hand a worker's records over.

        Skipped under ``--collect-only`` — no comparisons ran, and an empty
        report would overwrite what the previous real run wrote.

        Args:
            session: The current pytest session.
            clean: Whether the session exits with status zero and every other
                `pytest_sessionfinish` implementation returned; a
                variant-writing run prunes orphaned variants only then.
        """
        if session.config.option.collectonly:
            return
        if self._is_xdist_worker:
            _xdist.publish_worker_results(session.config, self.collector)
            return
        if self.xdist_coordinator is not None:
            self.xdist_coordinator.merge_pending_records()

        # Only a clean variant-writing run prunes: a failed one may be failing
        # *because* a canonical baseline went missing, and deleting the variant
        # that reported it would destroy the copy the user is about to restore
        # the canonical baseline from.
        if self.config.write_variants and clean:
            self._pruned_variants = _prune_orphaned_variants(
                session, self.config.variant
            )

        if self.config.report:
            self._write_reports()
        elif self._should_auto_emit_failed_report(session):
            self._write_failed_only_html_report()
        else:
            _remove_empty_subtree(self.diff_dir)

    def _report_pruned_variants(self, terminalreporter: Any) -> None:
        """List the orphaned variant baselines this run deleted.

        Reported separately from the variants deleted because the environment
        stopped needing them: those name a test that ran, these name a file
        whose test is gone.

        Args:
            terminalreporter: Pytest's terminal reporter.
        """
        if not self._pruned_variants:
            return
        count = len(self._pruned_variants)
        plural = "" if count == 1 else "s"
        # ASCII only: see the note in `_warn_if_png_ignored`.
        terminalreporter.write_line(
            f"Deleted {count} orphaned variant baseline{plural} (no canonical "
            "baseline left):"
        )
        for path in self._pruned_variants:
            terminalreporter.write_line(f"    {path}")

    def _warn_about_stale_variants(self, terminalreporter: Any) -> None:
        """Warn that a canonical re-baseline may have outdated the variants.

        The tags come from `MplFigureExtension`, which collects them only
        while overwriting a canonical baseline with different bytes, and only
        from the directory being overwritten. So an idempotent
        `--snapshot-update` stays quiet — the warning claims a rewrite — and
        so does one that rewrote a module with no variants next to it.

        Only the environment a variant was generated in can say whether it
        still differs from the canonical baseline, so the plugin cannot
        refresh or verify them here — the other environments' runs will fail,
        which is the signal to regenerate.

        Silent under xdist: the directories are seen by the workers, this
        runs on the controller, and the tags are not part of the records the
        workers hand over — a documented limitation (the README tells users
        to re-baseline without `-n`), not an oversight.

        Args:
            terminalreporter: Pytest's terminal reporter.
        """
        tags = self.collector.variant_dirs_present
        if not tags:
            return
        # ASCII only: see the note in `_warn_if_png_ignored`.
        terminalreporter.write_line(
            "canonical baselines rewritten; variant baselines for "
            f"{', '.join(sorted(tags))} may now be stale. Regenerate them with "
            "--snapshot-update --snapshot-matplotlib-pin-variant in each of "
            "those environments."
        )

    def _write_reports(self) -> None:
        """Generate all configured report formats under `self.diff_dir`."""
        from ._html_report import generate_basic_html_report
        from ._html_report import generate_html_report
        from ._json_report import generate_json_report

        if "html" in self.config.report:
            generate_html_report(self.collector, self.diff_dir)
        if "basic-html" in self.config.report:
            generate_basic_html_report(self.collector, self.diff_dir)
        if "json" in self.config.report:
            generate_json_report(self.collector, self.diff_dir)

    def _should_auto_emit_failed_report(self, session: pytest.Session) -> bool:
        """Decide whether to emit the default failed-only HTML report.

        Returns ``False`` under ``--snapshot-update`` (where ``GENERATED``
        records aren't real failures) and when the session had no failed
        comparisons.

        Args:
            session: The current pytest session.

        Returns:
            ``True`` when at least one record failed and update mode is off.
        """
        if session.config.option.update_snapshots:
            return False
        return self.collector.compute_summary().failed > 0

    def _write_failed_only_html_report(self) -> None:
        """Generate `figure-report/report.html` containing only failures."""
        from ._html_report import generate_failed_only_html_report

        generate_failed_only_html_report(self.collector, self.diff_dir)


def _clear_previous_artifacts(diff_dir: Path) -> None:
    """Delete the reports and comparison images an earlier session wrote.

    `figure-report/` is meant to describe the run that just finished. A
    failing run writes `report.html` plus actual/baseline/diff PNGs; once
    the suite is fixed, the next run writes no report at all — and left
    alone the old one stays, still listing failures that no longer exist.
    A CI job archiving the directory out of a cached workspace then
    publishes a report contradicting the run it came from.

    Only files this plugin writes are removed: the reports by name, the
    comparison artifacts by extension. A report is a final output that its
    own session rewrites at session end, so a concurrent run loses nothing
    here that it will not rewrite.

    The xdist result fragments an older version left behind go too
    (`_LEGACY_FRAGMENT_NAME`): nothing else deletes them now, and they would
    keep `figure-report/` from ever being pruned as empty.

    Args:
        diff_dir: The artifact directory to clear.
    """
    for name in _REPORT_FILENAMES:
        with contextlib.suppress(OSError):
            (diff_dir / name).unlink(missing_ok=True)
    for fragment in diff_dir.glob("_results-*"):
        if _LEGACY_FRAGMENT_NAME.fullmatch(fragment.name):
            with contextlib.suppress(OSError):
                fragment.unlink()
    # Hardcoded rather than read off `MplFigureExtension.file_extension`:
    # this module must not import the matplotlib-heavy extension.
    for image in diff_dir.rglob("*.png"):
        with contextlib.suppress(OSError):
            image.unlink()


def _prune_orphaned_variants(session: pytest.Session, tag: str) -> list[Path]:
    """Delete this environment's variants that no canonical baseline backs.

    A variant whose canonical baseline is gone — the test was renamed, retired,
    or its module deleted — is unusable: comparison runs refuse it, and it
    cannot be regenerated, since pinning compares a render against the
    canonical baseline. The test that owned it no longer runs, so no assertion
    can collect it; a variant-writing run sweeps the whole tag directory
    instead.

    "No canonical baseline" is a property of the files, not of the run, so
    narrowing the run (`-k`, `--lf`) cannot make a variant look orphaned. That
    is what syrupy's own unused-snapshot cleanup — which this replaces for
    variants, having no way to see them — needs its ran-everything guard for.

    Only variant roots beside a test file this session collected are swept: a
    root whose entire test directory is gone is left alone rather than hunted
    for across the tree. The caller restricts this to clean runs.

    Args:
        session: The current pytest session.
        tag: Variant tag of this environment.

    Returns:
        The deleted files, in the order they were swept.
    """
    # Syrupy's `--snapshot-dirname`, which is where the canonical baselines are.
    snapshot_dirname = str(session.config.option.snapshot_dirname)
    roots = {item.path.parent / _config.VARIANT_ROOT_DIRNAME for item in session.items}
    pruned: list[Path] = []
    for root in sorted(roots):
        tag_dir = root / tag
        if not tag_dir.is_dir():
            continue
        # `<tag>/<module_stem>/<name>.png` is the whole layout; anything
        # deeper, or not a baseline, is not this plugin's to delete.
        for variant in sorted(tag_dir.glob("*/*.png")):
            canonical = (
                root.parent / snapshot_dirname / variant.parent.name / variant.name
            )
            if canonical.exists():
                continue
            variant.unlink()
            pruned.append(variant)
        _remove_empty_subtree(root)
    return pruned


def _remove_empty_subtree(root: Path) -> None:
    """Remove *root* and any empty descendants. No-op if *root* is missing.

    Walks bottom-up so a directory whose children all become empty is
    itself eligible for removal in the same pass.

    Args:
        root: Directory to prune; left untouched if it contains files.
    """
    if not root.exists():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        with contextlib.suppress(OSError):
            d.rmdir()
    with contextlib.suppress(OSError):
        root.rmdir()
