"""Shared fixtures for syrupy-matplotlib tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

    from matplotlib.figure import Figure

pytest_plugins = ["pytester"]

# Force the headless Agg backend before matplotlib gets imported by any test
# (including pytester subprocesses, which inherit this env var). Without it,
# tests that touch `plt.figure()` at module scope blow up under CI / SSH with
# `_tkinter.TclError: no display name and no $DISPLAY environment variable`.
os.environ.setdefault("MPLBACKEND", "agg")
# One BLAS thread per interpreter. Otherwise numpy's OpenBLAS starts a
# busy-waiting thread per core in every pytester subprocess and xdist worker,
# which multiplies their CPU time for nothing: neither rendering nor the RMS
# comparison uses BLAS.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def pytest_configure(config: pytest.Config) -> None:
    """Propagate coverage to pytester subprocesses via ``COVERAGE_PROCESS_START``.

    ``--runpytest=subprocess`` spawns fresh Python processes that do not
    inherit the parent's coverage tracer. The ``coverage`` package ships a
    site ``.pth`` that calls ``coverage.process_startup()`` when this env
    var is set, so subprocesses start measuring on import.
    """
    if config.pluginmanager.hasplugin("_cov"):  # pragma: no branch
        os.environ.setdefault(
            "COVERAGE_PROCESS_START",
            str(Path(__file__).parent.parent / ".coveragerc"),
        )


@pytest.fixture(autouse=True)
def isolate_from_outer_xdist(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide this run's xdist identity from pytester subprocesses.

    ``--runpytest=subprocess`` spawns a plain ``python -m pytest`` that
    inherits ``os.environ``. When *this* suite runs under ``pytest -n``,
    ``PYTEST_XDIST_WORKER`` leaks into that subprocess and syrupy's
    ``is_xdist_worker()`` reads it as proof of a controller. It then publishes
    a worker report and returns the exit status untouched, skipping unused
    snapshot detection — so ``test_unused_snapshot_fails`` saw a green inner
    run and the whole suite only failed under ``-n``.

    The inner pytest is standalone; nothing collects its worker report.
    """
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.delenv("PYTEST_XDIST_WORKER_COUNT", raising=False)


@pytest.fixture(autouse=True)
def disable_bytecode_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep pytester subprocesses from caching the test modules they import.

    Tests rewrite ``test_plots.py`` between two ``runpytest`` calls. The inner
    pytest reuses the ``.pyc`` it cached on the first call while the source's
    size and mtime, to the second, are unchanged, so a same-size rewrite within
    one second runs the old test: ``figsize=(3, 3)`` rewritten as
    ``figsize=(5, 4)`` made
    ``test_pin_over_a_resized_canonical_writes_a_variant`` pin no variant, now
    and then.

    Args:
        monkeypatch: The monkeypatch fixture.
    """
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")


@pytest.fixture(autouse=True, scope="session")
def share_matplotlib_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Let every pytester subprocess reuse one matplotlib font cache.

    Pytester points ``HOME`` at each test's own directory, so the first inner
    run of every test rebuilt matplotlib's font list, about 0.3 s, in a cache
    of its own. The session-wide directory holds no ``matplotlibrc`` either,
    so the inner runs stay isolated from the user's.

    Args:
        tmp_path_factory: The tmp_path_factory fixture.

    Yields:
        Nothing; ``MPLCONFIGDIR`` is restored at session end.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path_factory.mktemp("mplconfig")))
        yield


@pytest.fixture
def fig() -> Iterator[Figure]:
    """Yield a pyplot figure with a line drawn, and close it afterwards.

    Yields:
        The figure.
    """
    # Not at the top: this module's imports run before `MPLBACKEND` is set.
    import matplotlib.pyplot as plt

    f, ax = plt.subplots()
    ax.plot([0, 1], [0, 1])
    yield f
    plt.close(f)
