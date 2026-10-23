"""pytest-xdist coordination for syrupy-matplotlib.

- Each worker publishes its `ResultCollector` records in
  `config.workeroutput` when its session finishes; xdist ships that mapping
  to the controller.
- The controller merges each worker's records as the worker goes down and,
  before writing the reports, those of the workers xdist never reported
  down, as in a run interrupted on the controller. It warns once about every
  worker whose records never arrived or could not be read.
"""

from __future__ import annotations

import json
import warnings
from typing import TYPE_CHECKING
from typing import Any

import pytest

if TYPE_CHECKING:
    from ._reporting import ResultCollector


_WORKEROUTPUT_KEY = "syrupy_matplotlib_records"
"""Key of a worker's records in `config.workeroutput`."""


class XdistCoordinator:
    """Plugin registered on the xdist controller to gather the workers' records."""

    _collector: ResultCollector
    """The controller's collector, which the workers' records are merged into."""

    _pending_workers: dict[str, Any]
    """The xdist `WorkerController` of each worker whose records have not
    arrived, by worker id: whatever is left at session finish is lost."""

    _unreadable_workers: dict[str, str]
    """The error that loading each worker's records raised, by worker id."""

    def __init__(self, collector: ResultCollector) -> None:
        """Args:
        collector: The controller's collector.
        """  # ruff: ignore[missing-blank-line-after-summary]
        self._collector = collector
        self._pending_workers = {}
        self._unreadable_workers = {}

    def pytest_testnodeready(self, node: Any) -> None:
        """Expect the records of a worker about to run tests.

        Args:
            node: The xdist `WorkerController` that is ready.
        """
        self._pending_workers[node.gateway.id] = node

    def pytest_testnodedown(self, node: Any) -> None:
        """Merge a worker's records, or note that they are missing.

        xdist calls this for every worker that goes down, cleanly or not, so
        a worker that crashed, ran out of memory or was killed by a timeout
        lands here too, with nothing published. Whether the records are
        there decides, not the hook's `error` argument: a worker interrupted
        by Ctrl-C finishes cleanly, then goes down a second time with an
        error.

        Args:
            node: The xdist `WorkerController` that went down.
        """
        self._pending_workers[node.gateway.id] = node
        self._merge_records(node)

    def merge_pending_records(self) -> None:
        """Merge the records of the workers xdist never reported down.

        xdist reports a worker down from its test loop, and a controller
        interrupted by Ctrl-C, or left without a worker it can use, quits
        that loop with events unprocessed. The records may have arrived all
        the same: xdist stores them on the node as they come in, and its own
        `pytest_sessionfinish` waits for every worker to exit — which is why
        this must run after that, and before the reports are written.
        """
        for node in list(self._pending_workers.values()):
            self._merge_records(node)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self) -> None:
        """Warn about the workers whose records never made it into the collector.

        Not raised from `pytest_testnodedown`: xdist calls it from the test
        loop, where pytest captures no warnings, so the warning would miss
        the warnings summary. `-W error` turns the warning into an exception,
        hence `trylast`, which lets the reports be written first, and a
        single warning naming every worker, since one per worker would stop
        at the first.
        """
        dead = list(self._pending_workers)
        causes = []
        if dead:
            plural = len(dead) > 1
            causes.append(
                f"xdist worker{'s' if plural else ''} {', '.join(dead)} died "
                f"before handing over {'their' if plural else 'its'} results"
            )
        causes.extend(
            f"xdist worker {worker_id} handed over results that could not be "
            f"read ({error})"
            for worker_id, error in self._unreadable_workers.items()
        )
        if not causes:
            return
        lost = len(dead) + len(self._unreadable_workers)
        warnings.warn(
            f"syrupy-matplotlib: {', and '.join(causes)}; any comparisons "
            f"{'they' if lost > 1 else 'it'} ran are missing from the summary "
            "and reports.",
            stacklevel=1,
        )

    def _merge_records(self, node: Any) -> None:
        """Merge the records a worker published, if they have arrived.

        Records that fail to load — published by another version of this
        plugin, on a worker host of its own — are set aside with their error
        instead of raising, which would end xdist's test loop, and the
        session, with an INTERNALERROR and no summary.

        Args:
            node: The xdist `WorkerController` of the worker.
        """
        payload = getattr(node, "workeroutput", {}).get(_WORKEROUTPUT_KEY)
        if payload is None:
            return
        worker_id = node.gateway.id
        self._pending_workers.pop(worker_id, None)
        try:
            self._collector.merge_serialized(json.loads(payload))
        except (AttributeError, TypeError, ValueError) as error:
            self._unreadable_workers[worker_id] = f"{type(error).__name__}: {error}"


def _is_worker(config: pytest.Config) -> bool:
    """Return ``True`` when *config* belongs to an xdist worker process."""
    return hasattr(config, "workerinput")


def publish_worker_results(config: pytest.Config, collector: ResultCollector) -> None:
    """Hand this worker's records to the controller.

    xdist ships `config.workeroutput` once every `pytest_sessionfinish`
    implementation has run, so this must be called from one. Called even
    with no records, since the controller takes a worker that published
    nothing for one that died.

    The records go as JSON text: execnet serializes only exact builtin
    types, while `to_serializable` promises JSON and nothing more.

    Args:
        config: The worker's pytest `Config`.
        collector: The worker's collector.
    """
    workeroutput: dict[str, Any] = config.workeroutput  # ty: ignore[unresolved-attribute]
    workeroutput[_WORKEROUTPUT_KEY] = json.dumps(collector.to_serializable())
