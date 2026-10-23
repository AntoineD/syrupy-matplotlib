"""pytest-xdist coordination for syrupy-matplotlib.

- Each worker publishes its `ResultCollector` records in
  `config.workeroutput` when its session finishes; xdist ships that mapping
  to the controller.
- The controller merges each worker's records as the worker goes down and,
  once xdist has shut the workers down at session finish, those of the
  workers it never reported down, as in a run interrupted on the controller.
  The terminal summary names every worker whose records never arrived or
  could not be read.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    import pytest

    from ._reporting import ResultCollector


_WORKEROUTPUT_KEY = "syrupy_matplotlib_records"
"""Key of a worker's records in `config.workeroutput`."""


class XdistCoordinator:
    """Plugin registered on the xdist controller to gather the workers' records."""

    _collector: ResultCollector
    """The controller's collector, which the workers' records are merged into."""

    _pending_workers: dict[str, Any]
    """The xdist `WorkerController` of each worker whose records have not
    arrived, by worker id: whatever is left once xdist has shut the workers
    down is lost."""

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
        lands here too, with nothing published — even one that went down
        before it was ready. Whether the records are there decides, not the
        hook's `error` argument: a worker interrupted by Ctrl-C finishes
        cleanly, then goes down a second time with an error.

        Args:
            node: The xdist `WorkerController` that went down.
        """
        if not self._merge_records(node):
            self._pending_workers[node.gateway.id] = node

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

    def describe_lost_workers(self) -> str | None:
        """Describe the workers whose records never made it into the collector.

        A worker that died — a crash, out of memory, a timeout — never sent
        xdist its `workeroutput`, which xdist stores on the node once the
        worker's session has finished. One that sent it without the records
        finished its session, but not this plugin's part of it: another
        plugin's session finish failed, say, or the worker runs another
        version of this plugin.

        Returns:
            A sentence naming every such worker, for the terminal summary, or
            `None` when every worker's records were merged.
        """
        died = []
        finished = []
        for worker_id, node in self._pending_workers.items():
            if hasattr(node, "workeroutput"):
                finished.append(worker_id)
            else:
                died.append(worker_id)
        causes = []
        if died:
            causes.append(_describe_workers(died, "died before handing over"))
        if finished:
            causes.append(_describe_workers(finished, "finished without handing over"))
        causes.extend(
            f"xdist worker {worker_id} handed over results that could not be "
            f"read ({error})"
            for worker_id, error in self._unreadable_workers.items()
        )
        if not causes:
            return None
        lost = len(self._pending_workers) + len(self._unreadable_workers)
        return (
            f"{', and '.join(causes)}; any comparisons "
            f"{'they' if lost > 1 else 'it'} ran are missing from the image "
            "counts and the reports."
        )

    def _merge_records(self, node: Any) -> bool:
        """Merge the records a worker published, if they have arrived.

        Records that fail to load — published by another version of this
        plugin, on a worker host of its own — are set aside with their error
        instead of raising, which would end xdist's test loop, and the
        session, with an INTERNALERROR and no summary.

        Args:
            node: The xdist `WorkerController` of the worker.

        Returns:
            Whether the worker's records had arrived, readable or not.
        """
        payload = getattr(node, "workeroutput", {}).get(_WORKEROUTPUT_KEY)
        if payload is None:
            return False
        worker_id = node.gateway.id
        self._pending_workers.pop(worker_id, None)
        try:
            self._collector.merge_serialized(json.loads(payload))
        except (AttributeError, TypeError, ValueError) as error:
            self._unreadable_workers[worker_id] = f"{type(error).__name__}: {error}"
        return True


def _describe_workers(worker_ids: list[str], fate: str) -> str:
    """Name the workers whose records went the same way.

    Args:
        worker_ids: The ids of the workers.
        fate: What befell them, up to their records, e.g. `"died before
            handing over"`.

    Returns:
        A clause naming the workers and their fate.
    """
    plural = len(worker_ids) > 1
    return (
        f"xdist worker{'s' if plural else ''} {', '.join(worker_ids)} {fate} "
        f"{'their' if plural else 'its'} results"
    )


def _is_worker(config: pytest.Config) -> bool:
    """Return ``True`` when *config* belongs to an xdist worker process."""
    return hasattr(config, "workerinput")


def publish_worker_results(config: pytest.Config, collector: ResultCollector) -> None:
    """Hand this worker's records to the controller.

    xdist ships `config.workeroutput` from its `pytest_sessionfinish`
    wrapper, once the implementations inside it have run, so this must be
    called from one of those. Called even with no records, since the
    controller takes a worker that published nothing for one that lost them.

    The records go as JSON text: execnet serializes only exact builtin
    types, while `to_serializable` promises JSON and nothing more.

    Args:
        config: The worker's pytest `Config`.
        collector: The worker's collector.
    """
    workeroutput: dict[str, Any] = config.workeroutput  # ty: ignore[unresolved-attribute]
    workeroutput[_WORKEROUTPUT_KEY] = json.dumps(collector.to_serializable())
