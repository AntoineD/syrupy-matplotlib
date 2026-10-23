"""Unit tests for `_xdist.py`."""

from __future__ import annotations

import json
from dataclasses import fields
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from syrupy_matplotlib._reporting import ResultCollector
from syrupy_matplotlib._reporting import ResultRecord
from syrupy_matplotlib._types import ImageMatchStatus
from syrupy_matplotlib._xdist import _RECORD_FORMAT
from syrupy_matplotlib._xdist import _WORKEROUTPUT_KEY
from syrupy_matplotlib._xdist import XdistCoordinator
from syrupy_matplotlib._xdist import _is_worker
from syrupy_matplotlib._xdist import publish_worker_results

#: A record as a worker serializes it.
RECORD = {"test_name": "t::a", "image_status": "match"}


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


def _wrap(records: object, record_format: object = _RECORD_FORMAT) -> str:
    """Return a worker's payload holding *records* in *record_format*."""
    return json.dumps({"format": record_format, "records": records})


def _make_node_with_a_record(worker_id: str) -> SimpleNamespace:
    """Make a worker that handed over a record, as in a session comparing images."""
    return _make_worker_node(
        worker_id, workeroutput=_publish(_make_collector_with_a_record())
    )


def _merge(coordinator: XdistCoordinator, *nodes: SimpleNamespace) -> None:
    """Run the workers *nodes* through a session, then merge their records."""
    for node in nodes:
        coordinator.pytest_testnodeready(node)
        coordinator.pytest_testnodedown(node)
    coordinator.merge_pending_records()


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

    _merge(
        coordinator,
        _make_worker_node("gw0", workeroutput=_publish(ResultCollector())),
        _make_node_with_a_record("gw1"),
    )

    assert controller.records == _make_collector_with_a_record().records
    assert coordinator.describe_lost_workers() is None


@pytest.mark.parametrize(
    ("attrs", "fate"),
    [
        # Crashed: xdist never received the worker's "finished" event.
        ({}, "died before handing over"),
        # Finished without publishing, e.g. another plugin's session-finish
        # wrapper failed on the worker before this plugin's could start.
        ({"workeroutput": {"exitstatus": 1}}, "finished without handing over"),
    ],
)
def test_coordinator_names_worker_that_never_published(
    attrs: dict[str, object], fate: str
) -> None:
    """A worker that finished is not said to have died."""
    coordinator = XdistCoordinator(ResultCollector())

    _merge(
        coordinator, _make_node_with_a_record("gw0"), _make_worker_node("gw3", **attrs)
    )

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
    _merge(coordinator, _make_node_with_a_record("gw1"))

    assert coordinator.describe_lost_workers() == (
        "xdist worker gw0 finished without handing over its results; any "
        "comparisons it ran are missing from the image counts and the reports."
    )


def test_coordinator_names_worker_down_before_ready() -> None:
    """A worker that went down before it was ready is accounted for too."""
    coordinator = XdistCoordinator(ResultCollector())

    coordinator.pytest_testnodedown(_make_worker_node("gw5"))
    _merge(coordinator, _make_node_with_a_record("gw0"))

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

    _merge(coordinator, _make_node_with_a_record("gw0"))

    assert coordinator.describe_lost_workers() == (
        "xdist worker gw1 died before handing over its results; any "
        "comparisons it ran are missing from the image counts and the reports."
    )


def test_coordinator_names_every_lost_worker_in_one_sentence() -> None:
    """Each way of losing a worker's records is told apart, in one line."""
    coordinator = XdistCoordinator(ResultCollector())

    _merge(
        coordinator,
        _make_worker_node("gw1"),
        _make_worker_node("gw3"),
        _make_worker_node("gw4", workeroutput={"exitstatus": 0}),
        _make_worker_node(
            "gw2",
            workeroutput={
                _WORKEROUTPUT_KEY: _wrap({"t::a": RECORD}, _RECORD_FORMAT + 1)
            },
        ),
    )

    assert coordinator.describe_lost_workers() == (
        "xdist workers gw1, gw3 died before handing over their results, and "
        "xdist worker gw4 finished without handing over its results, and "
        "xdist worker gw2 handed over results that could not be read "
        f"(ValueError: record format {_RECORD_FORMAT + 1} instead of "
        f"{_RECORD_FORMAT}, from another version of syrupy-matplotlib); any "
        "comparisons they ran are missing from the image counts and the "
        "reports."
    )


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        # Another version of the plugin, whose records are in another format.
        (_wrap({"t::a": RECORD}, _RECORD_FORMAT + 1), "ValueError"),
        # Records from before they were tagged with their format.
        (json.dumps({"t::a": RECORD}), "KeyError"),
        # In this format, but with a field this version does not know.
        (
            _wrap({"t::a": RECORD, "t::b": {**RECORD, "renamed_field": None}}),
            "TypeError",
        ),
        # In this format, but with a status this version does not know.
        (
            _wrap({"t::a": RECORD, "t::b": {**RECORD, "image_status": "other"}}),
            "ValueError",
        ),
        # In this format, but not a mapping of records.
        (_wrap(["t::a"]), "AttributeError"),
        ("{not json", "JSONDecodeError"),
        # Valid JSON, but not an envelope.
        (json.dumps(["t::a"]), "TypeError"),
        # The envelope itself rather than JSON text.
        ({"format": _RECORD_FORMAT, "records": {}}, "TypeError"),
    ],
)
def test_coordinator_sets_aside_records_it_cannot_read(
    payload: object, error: str
) -> None:
    """Unreadable records cost their own worker's comparisons, nothing more.

    Raising from session finish would end the session in a traceback,
    without the reports or the summary; letting a record through that the
    reports cannot read would end it as they are written.
    """
    controller = ResultCollector()
    coordinator = XdistCoordinator(controller)

    _merge(
        coordinator,
        _make_worker_node("gw0", workeroutput={_WORKEROUTPUT_KEY: payload}),
        _make_node_with_a_record("gw1"),
    )

    assert controller.records == _make_collector_with_a_record().records
    message = coordinator.describe_lost_workers()
    assert message is not None
    assert message.startswith(
        f"xdist worker gw0 handed over results that could not be read ({error}: "
    )


@pytest.mark.parametrize(
    "record_format",
    [
        _RECORD_FORMAT,
        # Records this version cannot read still show the session compares
        # images.
        _RECORD_FORMAT + 1,
    ],
)
def test_coordinator_names_lost_worker_once_a_record_came(
    record_format: int,
) -> None:
    """A record from any worker says the session compares images."""
    coordinator = XdistCoordinator(ResultCollector())

    _merge(
        coordinator,
        _make_worker_node("gw0"),
        _make_worker_node(
            "gw1",
            workeroutput={_WORKEROUTPUT_KEY: _wrap({"t::a": RECORD}, record_format)},
        ),
    )

    message = coordinator.describe_lost_workers()
    assert message is not None
    assert message.startswith("xdist worker gw0 died before handing over its results")


@pytest.mark.parametrize("record_format", [_RECORD_FORMAT, _RECORD_FORMAT + 1])
def test_coordinator_keeps_quiet_when_no_record_came(record_format: int) -> None:
    """Without a single record, lost workers go unmentioned.

    The suite compares no image — the plugin is merely installed — so a
    worker that crashes there is none of this plugin's business. Every
    worker hands over its records, though, even when it has none.
    """
    coordinator = XdistCoordinator(ResultCollector())

    _merge(
        coordinator,
        _make_worker_node("gw0"),
        _make_worker_node("gw1", workeroutput={"exitstatus": 0}),
        _make_worker_node("gw2", workeroutput=_publish(ResultCollector())),
        _make_worker_node(
            "gw3", workeroutput={_WORKEROUTPUT_KEY: _wrap({}, record_format)}
        ),
    )

    assert coordinator.describe_lost_workers() is None


def test_record_format_pins_what_a_record_holds() -> None:
    """Changing what a record holds must come with a new `_RECORD_FORMAT`.

    A controller merges a worker's records only in its own format, so that
    one on another version of the plugin sets them aside instead of reading
    them wrong. When this fails, bump `_RECORD_FORMAT` and update the
    expected values here.
    """
    assert (
        _RECORD_FORMAT,
        [(field.name, field.type) for field in fields(ResultRecord)],
        [status.value for status in ImageMatchStatus],
    ) == (
        1,
        [
            ("test_name", "str"),
            ("image_status", "str"),
            ("rms", "float | None"),
            ("tolerance", "float | None"),
            ("result_image", "str | None"),
            ("baseline_image", "str | None"),
            ("diff_image", "str | None"),
            ("error_message", "str | None"),
            ("baseline_variant", "str | None"),
        ],
        ["match", "diff", "missing", "generated"],
    )
