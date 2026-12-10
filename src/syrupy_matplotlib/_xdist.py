"""pytest-xdist coordination for syrupy-matplotlib.

- Each worker publishes its `ResultCollector` records in
  `config.workeroutput` when its session finishes, tagged with the format
  they are written in; xdist ships that mapping to the controller.
- Once xdist has shut the workers down at session finish, the controller
  merges the records of every worker, provided they are in its own format.
  In a session that compares images, the terminal summary names every
  worker whose records never arrived or could not be read.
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

_RECORD_FORMAT = 1
"""Format of the records a worker hands over.

A controller merges only records in its own format, and sets aside those of a
worker running a version of the plugin that writes another — so bump it with
any change to what `ResultCollector.to_serializable` writes: a `ResultRecord`
field added, removed, renamed, retyped or given another meaning, an
`ImageMatchStatus` added. A test pinning the fields, their types and the
statuses fails until it is bumped, for every change but a new meaning.

The records go in an envelope, `{"format": ..., "records": ...}`, which no
format may reshape: it is how a controller tells records it can read from
those it cannot, and whether the latter held any.
"""


class XdistCoordinator:
    """Plugin registered on the xdist controller to gather the workers' records."""

    _collector: ResultCollector
    """The controller's collector, which the workers' records are merged into."""

    _pending_workers: dict[str, Any]
    """The xdist `WorkerController` of each worker whose records have not been
    merged, by worker id: whatever is left once they are is lost."""

    _unreadable_workers: dict[str, str]
    """The error that loading each worker's records raised, by worker id."""

    _received_records: bool
    """Whether a worker handed over at least one record, readable or not: the
    sign that the session compares images."""

    def __init__(self, collector: ResultCollector) -> None:
        """Args:
        collector: The controller's collector.
        """  # ruff: ignore[missing-blank-line-after-summary]
        self._collector = collector
        self._pending_workers = {}
        self._unreadable_workers = {}
        self._received_records = False

    def pytest_testnodeready(self, node: Any) -> None:
        """Expect the records of a worker about to run tests.

        Args:
            node: The xdist `WorkerController` that is ready.
        """
        self._pending_workers[node.gateway.id] = node

    def pytest_testnodedown(self, node: Any) -> None:
        """Expect the records of a worker that went down, ready or not.

        xdist calls this for every worker that goes down, cleanly or not — a
        worker that crashed, ran out of memory or was killed by a timeout
        lands here too, even one that went down before it was ready and that
        `pytest_testnodeready` never saw. A worker interrupted by Ctrl-C
        lands here twice, as it finishes and then as it fails; its records
        are merged once all the same, with every other worker's, by
        `merge_pending_records`.

        Args:
            node: The xdist `WorkerController` that went down.
        """
        self.pytest_testnodeready(node)

    def merge_pending_records(self) -> None:
        """Merge the records of every worker into the collector.

        This must run once xdist's own `pytest_sessionfinish` has waited for
        every worker to exit, and before the reports are written. xdist
        stores a worker's records on its node as they come in, but a
        controller interrupted by Ctrl-C, or left without a worker it can
        use, quits its test loop with events unprocessed: the records of a
        worker it never reported down arrive only while xdist waits.

        Records that fail to load — in another format, published by another
        version of this plugin on a worker host of its own — are set aside
        with their error instead of raising, which would end the session in
        a traceback, without the reports or the summary.
        """
        for worker_id, node in list(self._pending_workers.items()):
            payload = getattr(node, "workeroutput", {}).get(_WORKEROUTPUT_KEY)
            if payload is None:
                continue
            del self._pending_workers[worker_id]
            try:
                self._merge_records(payload)
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                self._unreadable_workers[worker_id] = f"{type(error).__name__}: {error}"

    def describe_lost_workers(self) -> str | None:
        """Describe the workers whose records never made it into the collector.

        A worker that died — a crash, out of memory, a timeout — never sent
        xdist its `workeroutput`, which xdist stores on the node once the
        worker's session has finished. One that sent it without the records
        finished its session, but not this plugin's part of it: another
        plugin's session-finish wrapper failed before this plugin's could
        start, say.

        Only a session in which a worker handed over a record, readable or
        not, hears of them: a suite that compares no image, and merely has
        the plugin installed, must not hear about every worker that crashes.

        Returns:
            A sentence naming every such worker, for the terminal summary, or
            `None` when every worker's records were merged, or when no worker
            handed over a single record.
        """
        lost = len(self._pending_workers) + len(self._unreadable_workers)
        if not (self._received_records and lost):
            return None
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
        return (
            f"{', and '.join(causes)}; any comparisons "
            f"{'they' if lost > 1 else 'it'} ran are missing from the image "
            "counts and the reports."
        )

    def _merge_records(self, payload: Any) -> None:
        """Merge the records one worker published, all or nothing.

        Data that does not load raises whatever reading it raised.

        Args:
            payload: What the worker published under `_WORKEROUTPUT_KEY`.

        Raises:
            ValueError: If the records are in another format than this
                version's (`_RECORD_FORMAT`).
        """
        envelope = json.loads(payload)
        records = envelope["records"]
        # Noted whatever their format: records this version cannot read still
        # tell a session that compares images.
        self._received_records = self._received_records or bool(records)
        if envelope["format"] != _RECORD_FORMAT:
            msg = (
                f"record format {envelope['format']!r} instead of "
                f"{_RECORD_FORMAT}, from another version of syrupy-matplotlib"
            )
            raise ValueError(msg)
        self._collector.merge_serialized(records)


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


def has_xdist_plugin(config: pytest.Config) -> bool:
    """Tell whether the pytest-xdist plugin is registered.

    Its name depends on how it was loaded: `xdist` through its entry point
    (autoload, or `-p xdist`), `xdist.plugin` when the module is named
    (`-p xdist.plugin`, as with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`). Syrupy
    accepts both too.

    Args:
        config: The pytest `Config` object.

    Returns:
        `True` when xdist is registered under either name.
    """
    return any(
        config.pluginmanager.hasplugin(name) for name in ("xdist", "xdist.plugin")
    )


def _is_worker(config: pytest.Config) -> bool:
    """Tell whether *config* belongs to an xdist worker process.

    Read off `workerinput`, which only xdist sets, rather than off the name
    of its plugin (see `has_xdist_plugin`).

    Args:
        config: The pytest `Config` object.

    Returns:
        `True` in an xdist worker.
    """
    return hasattr(config, "workerinput")


def publish_worker_results(config: pytest.Config, collector: ResultCollector) -> None:
    """Hand this worker's records to the controller.

    xdist ships `config.workeroutput` from its `pytest_sessionfinish`
    wrapper, once the implementations inside it have run, so this must be
    called from one of those. Called even with no records, since the
    controller takes a worker that published nothing for one that lost them.

    The records go as JSON text, in the envelope `_RECORD_FORMAT` describes:
    execnet serializes only exact builtin types, while `to_serializable`
    promises JSON and nothing more.

    Args:
        config: The worker's pytest `Config`.
        collector: The worker's collector.
    """
    workeroutput: dict[str, Any] = config.workeroutput  # ty: ignore[missing-attribute]
    workeroutput[_WORKEROUTPUT_KEY] = json.dumps({
        "format": _RECORD_FORMAT,
        "records": collector.to_serializable(),
    })
