"""Unit tests for `_xdist.py`."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from syrupy_matplotlib._reporting import ResultCollector
from syrupy_matplotlib._reporting import ResultRecord
from syrupy_matplotlib._types import ImageMatchStatus
from syrupy_matplotlib._xdist import _WORKEROUTPUT_KEY
from syrupy_matplotlib._xdist import XdistCoordinator
from syrupy_matplotlib._xdist import _is_worker
from syrupy_matplotlib._xdist import publish_worker_results


def _controller_config() -> MagicMock:
    return MagicMock(spec=[])
    # No workerinput → controller


def _worker_config() -> MagicMock:
    cfg = MagicMock(spec=["workerinput", "workeroutput"])
    cfg.workerinput = {}
    cfg.workeroutput = {}
    return cfg


def _make_worker_node(worker_id: str, **attrs: object) -> SimpleNamespace:
    """Mimic the parts of an xdist `WorkerController` the coordinator reads."""
    return SimpleNamespace(gateway=SimpleNamespace(id=worker_id), **attrs)


def _publish(collector: ResultCollector) -> dict[str, object]:
    """Return the `workeroutput` of a worker that publishes *collector*."""
    config = _worker_config()
    publish_worker_results(config, collector)
    return config.workeroutput


def _make_collector_with_a_record() -> ResultCollector:
    collector = ResultCollector()
    collector.record(ResultRecord("t::a", ImageMatchStatus.MATCH.value, tolerance=0.5))
    return collector


def test_is_worker_detects_workerinput() -> None:
    assert _is_worker(_worker_config()) is True
    assert _is_worker(_controller_config()) is False


def test_coordinator_merges_published_records() -> None:
    """What a worker publishes lands in the controller's collector.

    A worker interrupted by Ctrl-C is reported down twice — cleanly, then
    with an error — and must not be taken for one that lost its records.
    """
    worker = _make_collector_with_a_record()
    controller = ResultCollector()
    coordinator = XdistCoordinator(controller)
    node = _make_worker_node("gw0", workeroutput=_publish(worker))

    coordinator.pytest_testnodeready(node)
    coordinator.pytest_testnodedown(node)
    coordinator.pytest_testnodedown(node)
    coordinator.merge_pending_records()

    assert controller.records == worker.records
    assert coordinator.describe_lost_workers() is None


def test_coordinator_does_not_lose_worker_without_records() -> None:
    """A worker that ran no comparison still publishes, and is not lost."""
    controller = ResultCollector()
    coordinator = XdistCoordinator(controller)
    node = _make_worker_node("gw0", workeroutput=_publish(ResultCollector()))

    coordinator.pytest_testnodeready(node)
    coordinator.pytest_testnodedown(node)

    assert controller.records == []
    assert coordinator.describe_lost_workers() is None


@pytest.mark.parametrize(
    ("attrs", "fate"),
    [
        # Crashed: xdist never received the worker's "finished" event.
        ({}, "died before handing over"),
        # Finished without publishing, e.g. another plugin's session finish
        # failed on the worker.
        ({"workeroutput": {"exitstatus": 1}}, "finished without handing over"),
    ],
)
def test_coordinator_names_worker_that_never_published(
    attrs: dict[str, object], fate: str
) -> None:
    """A worker that finished is not said to have died."""
    coordinator = XdistCoordinator(ResultCollector())
    node = _make_worker_node("gw3", **attrs)

    coordinator.pytest_testnodeready(node)
    coordinator.pytest_testnodedown(node)
    coordinator.merge_pending_records()

    assert coordinator.describe_lost_workers() == (
        f"xdist worker gw3 {fate} its results; any comparisons it ran are "
        "missing from the image counts and the reports."
    )


def test_coordinator_names_worker_down_twice_once() -> None:
    """A worker interrupted before publishing is reported down twice.

    xdist reports it down once as finished, then again as failed because
    its exit status says Ctrl-C; that is still one lost worker.
    """
    coordinator = XdistCoordinator(ResultCollector())
    node = _make_worker_node("gw0", workeroutput={"exitstatus": 2})

    coordinator.pytest_testnodeready(node)
    coordinator.pytest_testnodedown(node)
    coordinator.pytest_testnodedown(node)

    assert coordinator.describe_lost_workers() == (
        "xdist worker gw0 finished without handing over its results; any "
        "comparisons it ran are missing from the image counts and the reports."
    )


def test_coordinator_names_worker_down_before_ready() -> None:
    """A worker that went down before it was ready is accounted for too."""
    coordinator = XdistCoordinator(ResultCollector())

    coordinator.pytest_testnodedown(_make_worker_node("gw5"))

    assert coordinator.describe_lost_workers() == (
        "xdist worker gw5 died before handing over its results; any "
        "comparisons it ran are missing from the image counts and the reports."
    )


def test_coordinator_merges_records_of_worker_never_reported_down() -> None:
    """The records of a worker an interrupted controller lost track of count.

    Ctrl-C on the controller ends xdist's test loop before it reports the
    workers down, but the records still reach the node as they shut down.
    """
    worker = _make_collector_with_a_record()
    controller = ResultCollector()
    coordinator = XdistCoordinator(controller)
    node = _make_worker_node("gw0")
    coordinator.pytest_testnodeready(node)
    node.workeroutput = _publish(worker)

    coordinator.merge_pending_records()

    assert controller.records == worker.records
    assert coordinator.describe_lost_workers() is None


def test_coordinator_names_worker_never_reported_down() -> None:
    """A worker the controller lost track of, and whose records never came."""
    coordinator = XdistCoordinator(ResultCollector())
    coordinator.pytest_testnodeready(_make_worker_node("gw1"))

    coordinator.merge_pending_records()

    assert coordinator.describe_lost_workers() == (
        "xdist worker gw1 died before handing over its results; any "
        "comparisons it ran are missing from the image counts and the reports."
    )


def test_coordinator_names_every_lost_worker_in_one_sentence() -> None:
    """Each way of losing a worker's records is told apart, in one line."""
    coordinator = XdistCoordinator(ResultCollector())
    for node in (
        _make_worker_node("gw1"),
        _make_worker_node("gw3"),
        _make_worker_node("gw4", workeroutput={"exitstatus": 0}),
        _make_worker_node("gw2", workeroutput={_WORKEROUTPUT_KEY: "[]"}),
    ):
        coordinator.pytest_testnodeready(node)
        coordinator.pytest_testnodedown(node)

    assert coordinator.describe_lost_workers() == (
        "xdist workers gw1, gw3 died before handing over their results, and "
        "xdist worker gw4 finished without handing over its results, and "
        "xdist worker gw2 handed over results that could not be read "
        "(AttributeError: 'list' object has no attribute 'items'); any "
        "comparisons they ran are missing from the image counts and the "
        "reports."
    )


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        # Another version of the plugin, whose records have other fields.
        (
            json.dumps({
                "t::a": {
                    "test_name": "t::a",
                    "image_status": "match",
                    "renamed_field": None,
                },
                "t::b": {"test_name": "t::b", "image_status": "match"},
            }),
            "TypeError",
        ),
        # Another version of the plugin, with a status this one lacks.
        (
            json.dumps({
                "t::a": {"test_name": "t::a", "image_status": "match"},
                "t::b": {"test_name": "t::b", "image_status": "variant-generated"},
            }),
            "ValueError",
        ),
        ("{not json", "JSONDecodeError"),
        # Valid JSON, but not a mapping of records.
        (json.dumps(["t::a"]), "AttributeError"),
        # The mapping itself rather than JSON text.
        ({"t::a": {}}, "TypeError"),
    ],
)
def test_coordinator_sets_aside_records_it_cannot_read(
    payload: object, error: str
) -> None:
    """Unreadable records cost their own worker's comparisons, nothing more.

    Raising from `pytest_testnodedown` would end xdist's test loop, and the
    session, with an INTERNALERROR and no summary; letting a record through
    that the reports cannot read would end the session as they are written.
    """
    controller = ResultCollector()
    coordinator = XdistCoordinator(controller)
    node = _make_worker_node("gw0", workeroutput={_WORKEROUTPUT_KEY: payload})
    coordinator.pytest_testnodeready(node)

    coordinator.pytest_testnodedown(node)

    assert controller.records == []
    message = coordinator.describe_lost_workers()
    assert message is not None
    assert message.startswith(
        f"xdist worker gw0 handed over results that could not be read ({error}: "
    )
