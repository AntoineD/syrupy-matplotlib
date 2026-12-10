"""Unit tests for `_assertion.py`."""

from __future__ import annotations

import gc

import matplotlib.pyplot as plt
import pytest
from syrupy.assertion import SnapshotAssertion
from syrupy.location import PyTestLocation
from syrupy.session import SnapshotSession

from syrupy_matplotlib._assertion import MplSnapshotAssertion
from syrupy_matplotlib._extension import MplFigureExtension
from syrupy_matplotlib._fixture import _describe_failure
from syrupy_matplotlib._params import SnapshotParams
from syrupy_matplotlib._reporting import ResultCollector
from syrupy_matplotlib._types import ImageMatchStatus


@pytest.fixture
def snap(request: pytest.FixtureRequest) -> MplSnapshotAssertion:
    """Return an assertion located at the running test, at tolerance 2.

    Args:
        request: The request fixture.

    Returns:
        The assertion.
    """
    return MplSnapshotAssertion(
        session=SnapshotSession(pytest_session=request.session),
        extension_class=MplFigureExtension,
        test_location=PyTestLocation(request.node),
        update_snapshots=False,
        mpl_params=SnapshotParams(
            tolerance=2.0,
            style=("classic",),
            backend="agg",
            remove_text=False,
        ),
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"matcher": lambda **_: None},
        {"exclude": lambda **_: False},
        {"include": lambda **_: True},
        {"extension_class": MplFigureExtension},
    ],
    ids=["matcher", "exclude", "include", "extension_class"],
)
def test_call_forwards_syrupy_kwargs(snap: MplSnapshotAssertion, kwargs: dict) -> None:
    """Each syrupy-native kwarg passes straight through to the parent."""
    assert snap(**kwargs) is snap


def test_call_rejects_diff(snap: MplSnapshotAssertion) -> None:
    """Syrupy's `diff` turns the image into a text diff, which cannot compare."""
    with pytest.raises(TypeError, match="image snapshots do not support `diff`"):
        snap(diff=0)


def test_call_stores_mpl_overrides(snap: MplSnapshotAssertion) -> None:
    snap(tolerance=10.0, remove_text=True)
    assert snap._mpl_params.tolerance == 10.0
    assert snap._mpl_params.remove_text is True


def test_call_override_reverts_after_post_assert(snap: MplSnapshotAssertion) -> None:
    """A per-call override is undone by syrupy's post-assert cleanup.

    `__call__` stashes the override on `self` and registers a revert in
    `_post_assert_actions`; syrupy drains those after each assertion. Simulate
    that drain and confirm `_mpl_params` returns to the fixture default, so the
    override cannot leak into a later assertion in the same test.
    """
    assert snap._mpl_params.tolerance == 2.0

    snap(tolerance=99.0)
    assert snap._mpl_params.tolerance == 99.0

    snap._post_assert()
    assert snap._mpl_params.tolerance == 2.0


def test_set_defaults_survives_post_assert(snap: MplSnapshotAssertion) -> None:
    """`set_defaults` rebinds the fixture params, so the drain doesn't undo it."""
    assert snap.set_defaults(tolerance=99.0, remove_text=True, auto=False) is snap
    snap._post_assert()

    assert snap._mpl_params.tolerance == 99.0
    assert snap._mpl_params.remove_text is True
    assert snap._mpl_auto is False


def test_set_defaults_no_args_keeps_params(snap: MplSnapshotAssertion) -> None:
    """Every argument is optional; omitting all of them changes nothing."""
    snap.set_defaults()
    assert snap._mpl_params.tolerance == 2.0
    assert snap._mpl_auto is True


def test_set_defaults_savefig_kwargs_replaces(snap: MplSnapshotAssertion) -> None:
    """`savefig_kwargs` replaces wholesale, matching `merge()`."""
    snap.set_defaults(savefig_kwargs={"dpi": 150})
    assert snap._mpl_params.savefig_kwargs == {"dpi": 150}


def test_asserted_figs_entry_dies_with_the_figure(snap: MplSnapshotAssertion) -> None:
    """Closed figures drop out of the asserted set.

    With a plain `id()` set, a new figure allocated at a dead figure's
    address would be treated as already asserted and silently skipped by
    the auto path. Weak tracking removes the entry as soon as the figure
    is garbage collected.
    """
    fig = plt.figure()
    snap._mpl_asserted_figs.add(fig)
    assert fig in snap._mpl_asserted_figs

    plt.close(fig)
    del fig
    gc.collect()
    assert len(snap._mpl_asserted_figs) == 0


def test_call_auto_override_persists_across_post_assert(
    snap: MplSnapshotAssertion,
) -> None:
    """`auto` is deliberately not reverted — it governs once-per-test teardown."""
    assert snap._mpl_auto is True

    snap(auto=False)
    assert snap._mpl_auto is False

    snap._post_assert()
    assert snap._mpl_auto is False


def test_describe_failure_falls_back_without_an_execution(
    snap: MplSnapshotAssertion,
) -> None:
    """No execution recorded yet → the comparison message is the only source."""
    ext = MplFigureExtension()
    ext._mpl_last_failure_message = "Images differ (RMS 3.000 > tolerance 0.0)"

    assert _describe_failure(snap, ext) == "Images differ (RMS 3.000 > tolerance 0.0)"


def test_with_defaults_derives_a_matplotlib_assertion(
    snap: MplSnapshotAssertion,
) -> None:
    """The derived assertion keeps the matplotlib state syrupy knows nothing of."""

    class CustomExtension(MplFigureExtension):
        pass

    snap.set_defaults(tolerance=7.0, auto=False)

    def matcher(**_: object) -> None:  # pragma: no cover
        return None

    derived = snap.with_defaults(extension_class=CustomExtension, matcher=matcher)

    assert isinstance(derived, MplSnapshotAssertion)
    assert derived is not snap
    assert derived.extension_class is CustomExtension
    assert derived.matcher is matcher
    assert derived._mpl_params == snap._mpl_params
    assert derived._mpl_auto is False
    assert derived._mpl_asserted_figs is snap._mpl_asserted_figs


def test_asserted_figs_remember_a_collected_figure(
    snap: MplSnapshotAssertion,
) -> None:
    """The weak set forgets a dead figure, but not that it was compared."""
    assert snap._mpl_asserted_figs.has_compared is False
    fig = plt.figure()
    snap._mpl_asserted_figs.add(fig)

    plt.close(fig)
    del fig
    gc.collect()

    assert len(snap._mpl_asserted_figs) == 0
    assert snap._mpl_asserted_figs.has_compared is True


def test_get_assert_diff_is_syrupy_s_before_any_comparison(
    snap: MplSnapshotAssertion, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no extension that ran a comparison, syrupy's own lines are returned."""
    monkeypatch.setattr(
        SnapshotAssertion, "get_assert_diff", lambda _self, **_kwargs: ["syrupy's"]
    )

    assert snap.get_assert_diff() == ["syrupy's"]


def test_missing_result_has_no_image_without_a_report_root(
    snap: MplSnapshotAssertion,
) -> None:
    """A collector with nowhere to write still gets the `MISSING` result."""
    ext = snap.extension
    ext._mpl_params = snap._mpl_params
    ext._mpl_last_stem = "test_it"

    result = snap._build_missing_result(
        ext, ResultCollector(results_root=None), b"png", "test_it"
    )

    assert result.status is ImageMatchStatus.MISSING
    assert result.tolerance == 2.0
    assert result.actual_path is None
