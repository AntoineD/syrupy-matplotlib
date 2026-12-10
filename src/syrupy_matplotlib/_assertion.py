"""`SnapshotAssertion` subclass that threads per-call matplotlib kwargs.

Syrupy's `SnapshotAssertion.__call__` accepts a closed set of kwargs
(`name`, `matcher`, `diff`, `exclude`, `include`, `extension_class`) with
no generic passthrough. We subclass to:

1. Accept matplotlib-specific overrides (`tolerance`, `savefig_kwargs`,
   `remove_text`) on `snapshot_matplotlib(...)`.
2. Stamp per-assertion state onto the extension instance just before
   `matches()` runs — `matches()` receives only serialized and snapshot
   data.
"""

from __future__ import annotations

import weakref
from typing import TYPE_CHECKING
from typing import Any

from matplotlib.figure import Figure
from syrupy.assertion import SnapshotAssertion

from ._comparison import build_artifact_paths
from ._comparison import run_comparison
from ._extension import MplFigureExtension
from ._extension import _coerce_bytes
from ._plugin import AUTO_STATE_KEY
from ._reporting import ResultRecord
from ._types import ImageMatchStatus
from ._types import ImageResult

if TYPE_CHECKING:
    from pathlib import Path

    from syrupy.assertion import AssertionResult
    from syrupy.extensions.base import AbstractSyrupyExtension
    from syrupy.location import PyTestLocation
    from syrupy.session import SnapshotSession

    from ._params import SnapshotParams
    from ._reporting import ResultCollector


class _AssertedFigures(weakref.WeakSet[Figure]):
    """The figures compared through one fixture, held weakly.

    Weak, so a closed figure's entry dies with it — a plain `id()` set would
    let a new figure reusing the address masquerade as asserted. The price is
    that the set forgets: a figure asserted, closed and garbage-collected
    before the test ends is gone from it, so an empty set does not mean that
    nothing was compared. `has_compared` keeps that fact.
    """

    has_compared: bool
    """`True` once a figure was added, whether or not it is still alive."""

    executions: int
    """Number of assertions made through the fixture and the assertions
    derived from it, all together. Syrupy names an unnamed snapshot after the
    number of assertions its own assertion object made, so each object counts
    from this shared number instead: two of them counting apart would hand
    the same baseline name to two figures of one test."""

    def __init__(self) -> None:
        """Start empty, with no comparison seen."""
        super().__init__()
        self.has_compared = False
        self.executions = 0

    def add(self, item: Figure) -> None:
        """Add a figure and remember that a comparison ran.

        Args:
            item: The figure being compared.
        """
        super().add(item)
        self.has_compared = True


class MplSnapshotAssertion(SnapshotAssertion):
    """Matplotlib-aware `SnapshotAssertion`.

    Not a dataclass: syrupy's base is, but we define an explicit `__init__`
    so our extra fields don't have to satisfy dataclass ordering rules. The
    annotations below therefore declare plain attributes, not dataclass
    fields.
    """

    _mpl_params: SnapshotParams
    """Parameters the next assertion runs with: the fixture's defaults, plus
    the overrides of a pending `snapshot_matplotlib(...)` call."""

    _mpl_auto: bool
    """Whether the fixture auto-discovers, auto-asserts and auto-closes the
    figures the test opened."""

    _mpl_asserted_figs: _AssertedFigures
    """Figures already compared, which the auto path skips, and the number
    of assertions made. Shared with the assertions derived from this one by
    `with_defaults` / `use_extension`."""

    _mpl_last_extension: AbstractSyrupyExtension | None
    """The extension instance the latest assertion ran with, or `None` before
    the first one. Syrupy drops the instance of
    `snapshot_matplotlib(extension_class=...)` as soon as the assertion ends,
    while the failure message is read after that, and is on that instance."""

    def __init__(
        self,
        *,
        session: SnapshotSession,
        extension_class: type[AbstractSyrupyExtension],
        test_location: PyTestLocation,
        update_snapshots: bool,
        mpl_params: SnapshotParams,
        auto: bool = True,
        update_new_snapshots_only: bool = False,
        include: Any = None,
        exclude: Any = None,
        matcher: Any = None,
        asserted_figs: _AssertedFigures | None = None,
    ) -> None:
        """Args:
        session: Active syrupy `SnapshotSession` (from `config._syrupy`).
        extension_class: Extension class used to serialize and compare.
        test_location: Syrupy's wrapper around the current pytest node.
        update_snapshots: Value of `--snapshot-update`.
        mpl_params: Default per-assertion parameters for this fixture.
        auto: Initial value for the auto-discover / auto-assert /
            auto-close behavior. May be flipped per-test via
            ``snapshot_matplotlib(auto=...)``.
        update_new_snapshots_only: Value of `--snapshot-update-new-only`.
        include: Syrupy property filter kept between assertions.
        exclude: Syrupy property filter kept between assertions.
        matcher: Syrupy property matcher kept between assertions.
        asserted_figs: The compared-figures set of the assertion this one
            derives from, or `None` to start an empty one.
        """  # ruff: ignore[missing-blank-line-after-summary]
        syrupy_kwargs: dict[str, Any] = {
            "include": include,
            "exclude": exclude,
            "matcher": matcher,
        }
        # Passed only when set: the oldest supported syrupy has no
        # `--snapshot-update-new-only`, and no such field either.
        if update_new_snapshots_only:
            syrupy_kwargs["update_new_snapshots_only"] = True
        super().__init__(
            session=session,
            extension_class=extension_class,
            test_location=test_location,
            update_snapshots=update_snapshots,
            **syrupy_kwargs,
        )
        self._mpl_params = mpl_params
        self._mpl_auto = auto
        self._mpl_asserted_figs = (
            _AssertedFigures() if asserted_figs is None else asserted_figs
        )
        self._mpl_last_extension = None

    def with_defaults(
        self,
        *,
        exclude: Any = None,
        include: Any = None,
        matcher: Any = None,
        extension_class: type[AbstractSyrupyExtension] | None = None,
    ) -> MplSnapshotAssertion:
        """Derive an assertion that keeps the given syrupy values between assertions.

        Syrupy's own implementation, which `use_extension` goes through,
        rebuilds the assertion from syrupy's fields alone and so cannot
        build this class. The derived assertion carries the matplotlib
        parameters and the `auto` setting of this one, shares its record of
        compared figures, and takes over the auto-assert / auto-close duty at
        the end of the test — so a wrapper fixture can return it in place of
        the fixture it wraps::

            @pytest.fixture
            def snapshot_matplotlib(snapshot_matplotlib):
                return snapshot_matplotlib.use_extension(MyFigureExtension)

        Unlike syrupy's, it continues the assertion index: this assertion
        and the ones derived from it number their snapshots together, in the
        order the assertions run, so no two figures of a test share a
        baseline name. Syrupy restarts the index at 0, which is harmless
        between two extensions that write different files, while every
        assertion here writes `<test name>.png`.

        Args:
            exclude: Syrupy property filter.
            include: Syrupy property filter.
            matcher: Syrupy property matcher.
            extension_class: Extension class of the derived assertion.

        Returns:
            The derived assertion.
        """
        derived = type(self)(
            session=self.session,
            extension_class=extension_class or self.extension_class,
            test_location=self.test_location,
            update_snapshots=self.update_snapshots,
            mpl_params=self._mpl_params,
            auto=self._mpl_auto,
            update_new_snapshots_only=self._is_creating_new_only(),
            include=include or self.include,
            exclude=exclude or self.exclude,
            matcher=matcher or self.matcher,
            asserted_figs=self._mpl_asserted_figs,
        )
        # The auto path asserts the figures the test left unasserted, and
        # reads `auto` when the test ends: both must come from the assertion
        # the test is using, which is the derived one from here on.
        stash = self.test_location.item.stash
        if AUTO_STATE_KEY in stash:
            stash[AUTO_STATE_KEY] = (derived, stash[AUTO_STATE_KEY][1])
        return derived

    def _is_creating_new_only(self) -> bool:
        """Tell whether `--snapshot-update-new-only` is active.

        Returns:
            `True` when a missing baseline is written instead of failing the
            assertion; always `False` on a syrupy without the option.
        """
        return bool(getattr(self, "update_new_snapshots_only", False))

    def __call__(  # ty: ignore[incompatible-method-override]
        self,
        *,
        tolerance: float | None = None,
        savefig_kwargs: dict[str, Any] | None = None,
        remove_text: bool | None = None,
        auto: bool | None = None,
        name: str | None = None,
        matcher: Any = None,
        diff: Any = None,
        exclude: Any = None,
        include: Any = None,
        extension_class: Any = None,
    ) -> MplSnapshotAssertion:
        """Configure the next `== snapshot_matplotlib` assertion.

        Matplotlib-specific kwargs are stashed temporarily on `self`;
        syrupy-native kwargs forward to the parent's `__call__`. All
        overrides are reverted by `_post_assert` after the assertion runs —
        use `set_defaults()` for values that must hold for the whole test.

        Args:
            tolerance: RMS threshold override.
            savefig_kwargs: Override for extra `Figure.savefig()` kwargs.
            remove_text: Whether to strip tick labels and titles before
                serializing.
            auto: Enable/disable the fixture's auto-discover / auto-assert /
                auto-close behavior for the rest of the test. Unlike the other
                overrides, this value persists (not reverted after one
                assertion) since auto teardown runs once. This is the only
                supported way to toggle the behavior per test.
            name: Explicit snapshot name (disables auto-indexing).
            matcher: Syrupy property matcher.
            diff: Not supported, must be `None`. Syrupy's parameter, kept in
                the signature to refuse it by name: it replaces the serialized
                data with a text diff against another snapshot, which is not
                an image to compare.
            exclude: Syrupy property filter.
            include: Syrupy property filter.
            extension_class: Alternative extension class for this assertion.

        Returns:
            `self` (same instance, with temporary overrides applied).

        Raises:
            TypeError: If `diff` is not `None`.
        """
        if diff is not None:
            msg = (
                f"snapshot_matplotlib() got diff={diff!r}, but image snapshots do "
                "not support `diff`: a figure is compared pixel by pixel against "
                "its own baseline, not as a text diff against another snapshot. "
                "Expected `diff` to be left out."
            )
            raise TypeError(msg)
        if any(v is not None for v in (tolerance, savefig_kwargs, remove_text)):
            old_cfg = self._mpl_params
            self._mpl_params = old_cfg.merge(
                tolerance=tolerance,
                savefig_kwargs=savefig_kwargs,
                remove_text=remove_text,
            )
            self._post_assert_actions.append(
                lambda: setattr(self, "_mpl_params", old_cfg)
            )
        if auto is not None:
            self._mpl_auto = bool(auto)
        return super().__call__(  # ty: ignore[invalid-explicit-return]
            name=name,
            matcher=matcher,
            exclude=exclude,
            include=include,
            extension_class=extension_class,
        )

    def set_defaults(
        self,
        *,
        tolerance: float | None = None,
        savefig_kwargs: dict[str, Any] | None = None,
        remove_text: bool | None = None,
        auto: bool | None = None,
    ) -> MplSnapshotAssertion:
        """Set defaults for every later assertion made through this fixture.

        `snapshot_matplotlib(...)` applies its overrides to the next
        assertion only — they are reverted by `_post_assert`. This method
        rebinds the fixture's own params instead, so the values hold for
        every assertion in the test, including the ones the auto path makes
        at the end of the call phase.

        Intended for wrapper fixtures that raise the bar for a whole
        package::

            @pytest.fixture
            def snapshot_matplotlib(snapshot_matplotlib):
                return snapshot_matplotlib.set_defaults(tolerance=5.0)

        `style` and `backend` are absent for the same reason `merge()`
        omits them: they must be active before the figure is drawn.

        Args:
            tolerance: RMS threshold for every later assertion.
            savefig_kwargs: Extra `Figure.savefig()` kwargs (replaces, does
                not merge).
            remove_text: Whether to strip tick labels and titles.
            auto: Enable/disable auto-discover / auto-assert / auto-close.

        Returns:
            `self`, so the call can be returned straight from a fixture.
        """
        self._mpl_params = self._mpl_params.merge(
            tolerance=tolerance,
            savefig_kwargs=savefig_kwargs,
            remove_text=remove_text,
        )
        if auto is not None:
            self._mpl_auto = bool(auto)
        return self

    def _assert(self, data: Any) -> bool:
        """Stamp per-call state onto the extension, then delegate to syrupy.

        When the on-disk baseline is missing, syrupy's `_assert` returns
        `False` without calling `extension.matches()`, so no comparison
        record is written and the session summary undercounts the failure.
        We build the `MISSING` record afterwards to keep the summary
        consistent, writing the rendered figure to `figure-report/` so the
        report has something to show.

        Syrupy's `_assert` also returns `False` for any exception raised
        while serializing or comparing, which leaves no record either — or
        the `GENERATED` one `serialize()` wrote before a later step raised.
        A failing record takes its place, see `_build_error_result`.

        Args:
            data: The left-hand operand of `==` (a `Figure` for the default
                extension).

        Returns:
            `True` on PASS (or update-mode write), `False` otherwise.
        """
        # Syrupy reads the index of the snapshot off `_executions`: continue
        # the count shared with the assertions derived from this one, or from
        # which it derives, rather than this object's own.
        self._executions = self._mpl_asserted_figs.executions
        # Read before syrupy's `_assert`, whose `_post_assert` puts the default
        # instance back in place of a per-call `extension_class` one.
        ext = self.extension
        self._mpl_last_extension = ext
        stem = ext.get_snapshot_name(test_location=self.test_location, index=self.index)
        if isinstance(ext, MplFigureExtension):  # pragma: no branch
            ext._mpl_params = self._mpl_params
            ext._mpl_nodeid = self.test_location.nodeid
            ext._mpl_test_filepath = self.test_location.filepath
            ext._mpl_last_stem = stem
            ext._mpl_last_failure_message = None
            ext._mpl_create_missing = self._is_creating_new_only()
            ext._mpl_baseline_absent = False
        if isinstance(data, Figure):
            self._mpl_asserted_figs.add(data)

        try:
            success = super()._assert(data)
        finally:
            self._mpl_asserted_figs.executions = self._executions

        if success or not isinstance(ext, MplFigureExtension):
            return success
        # `_execution_results`, `_executions`, `exception` and `recalled_data`
        # are syrupy private API. The `syrupy>=5.1,<6.2` pin in pyproject.toml
        # is therefore load-bearing for the detection of a raised exception
        # and of a missing baseline; any syrupy minor bump must re-validate
        # it. `test_missing_baseline_fails` and
        # `test_raising_comparison_recorded_as_failed` guard the path.
        latest = self._execution_results.get(self._executions - 1)
        collector = ext._mpl_collector
        if latest is None or collector is None:  # pragma: no cover
            return success
        if latest.exception is not None:
            # In every mode, the update ones included: the test fails, and
            # this record replaces the `GENERATED` one of the same snapshot.
            failed = self._build_error_result(ext, collector, latest, stem)
        elif (
            self.update_snapshots
            or self._is_creating_new_only()
            or latest.recalled_data is not None
        ):
            # A mismatch, which `matches()` recorded.
            return success
        else:
            # Syrupy bypassed `matches()` due to missing baseline. Record it.
            failed = self._build_missing_result(
                ext, collector, latest.asserted_data, stem
            )
            ext._mpl_last_failure_message = failed.error_message
        collector.record(
            ResultRecord.from_image_result(
                test_name=f"{self.test_location.nodeid}::{stem}",
                result=failed,
                results_root=collector.results_root,
                # Blank for a missing baseline, as the reports expect.
                baseline_variant=(
                    ext._mpl_baseline_variant
                    if failed.status is ImageMatchStatus.DIFF
                    else None
                ),
            )
        )
        return success

    def get_assert_diff(self, **kwargs: Any) -> list[str]:
        """Build the lines pytest prints for the assertion that just failed.

        Syrupy asks `self.extension` for the diff lines, which is the default
        instance again by the time pytest explains the failure. The message
        of the comparison is on the instance that ran it — the one of
        `snapshot_matplotlib(extension_class=...)` when given — so that
        instance answers instead.

        Args:
            **kwargs: Syrupy's own arguments (`diff_mode`), passed through.

        Returns:
            The lines describing the failure.
        """
        ran = self._mpl_last_extension
        if ran is None:
            return super().get_assert_diff(**kwargs)
        restored = self._extension
        self._extension = ran
        try:
            return super().get_assert_diff(**kwargs)
        finally:
            self._extension = restored

    def _build_error_result(
        self,
        ext: MplFigureExtension,
        collector: ResultCollector,
        latest: AssertionResult,
        stem: str,
    ) -> ImageResult:
        """Build the failing result of an assertion that raised.

        The result is `MISSING` when no baseline answers for the snapshot —
        none on disk, or a variant with no canonical baseline behind it —
        and `DIFF` otherwise, as for the baseline whose size differs: the
        figure was not shown to match its baseline. The message is the
        exception, which is what tells the two apart from a pixel mismatch.

        The images `run_comparison` wrote before raising are linked from the
        result, so the report shows what was rendered.

        Args:
            ext: The stamped extension instance.
            collector: Collector holding the artifact root.
            latest: Syrupy's record of the assertion, carrying the exception.
            stem: Filename stem of the current snapshot.

        Returns:
            A `MISSING` or `DIFF` `ImageResult` whose message names the
            exception.
        """
        exception = latest.exception
        no_baseline = latest.recalled_data is None or ext._mpl_canonical_missing
        actual_path: Path | None = None
        baseline_path: Path | None = None
        # Only when serialization succeeded: before that, nothing was written
        # for this assertion, and a file of that name is an earlier one's.
        if latest.asserted_data is not None and collector.results_root is not None:
            written = build_artifact_paths(
                collector.results_root / ext._artifact_subdir(),
                stem,
                ext.file_extension,
            )
            actual_path, baseline_path = (
                path if path.exists() else None for path in written
            )
        return ImageResult(
            status=ImageMatchStatus.MISSING if no_baseline else ImageMatchStatus.DIFF,
            tolerance=ext._stamped_state()[0].tolerance,
            actual_path=actual_path,
            baseline_path=baseline_path,
            error_message=(
                "The comparison raised an exception: "
                f"{type(exception).__name__}: {exception}"
            ),
        )

    def _build_missing_result(
        self,
        ext: MplFigureExtension,
        collector: ResultCollector,
        serialized: Any,
        stem: str,
    ) -> ImageResult:
        """Build the `MISSING` result, saving the rendered figure when possible.

        A missing baseline is the one failure mode where the user has nothing
        to compare against, which makes seeing what was actually drawn more
        useful than usual — so the serialized PNG is written under
        `figure-report/` and linked from the result, exactly as a `DIFF`
        would be.

        Args:
            ext: The stamped extension instance.
            collector: Collector holding the artifact root.
            serialized: Bytes syrupy serialized for this assertion, or `None`
                when serialization raised.
            stem: Filename stem of the current snapshot.

        Returns:
            A `MISSING` `ImageResult`, carrying `actual_path` when the
            rendered figure could be written.
        """
        # From the extension, not `self._mpl_params`: syrupy's `_post_assert`
        # has already reverted the `snapshot_matplotlib(tolerance=...)`
        # override there, while the extension keeps what `_assert` stamped.
        tolerance = ext._stamped_state()[0].tolerance
        if serialized is None or collector.results_root is None:
            return ImageResult(
                status=ImageMatchStatus.MISSING,
                tolerance=tolerance,
                error_message="Baseline image not found on disk.",
            )
        return run_comparison(
            test_bytes=_coerce_bytes(serialized),
            baseline_bytes=None,
            tolerance=tolerance,
            diff_dir=collector.results_root / ext._artifact_subdir(),
            stem=stem,
            ext=ext.file_extension,
        )
