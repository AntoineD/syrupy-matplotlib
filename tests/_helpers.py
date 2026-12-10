"""Helpers shared by the test modules that run pytester sessions."""

from __future__ import annotations

import inspect
import json
from typing import Any

import pytest
import syrupy

#: Conftest whose session finish fails once the tests have run. The session
#: ends in its traceback, without pytest's terminal summary.
FAILING_SESSION_FINISH_CONFTEST = """\
def pytest_sessionfinish(session):
    raise RuntimeError("another plugin's session finish failing")
"""

#: The line its traceback ends with.
FAILING_SESSION_FINISH_ERROR = "RuntimeError: another plugin's session finish failing"


def read_json_report(pytester: pytest.Pytester) -> dict[str, Any]:
    """Return the JSON report the last run wrote to `figure-report/`.

    Args:
        pytester: The pytester fixture.

    Returns:
        The parsed `results.json`.
    """
    return json.loads((pytester.path / "figure-report" / "results.json").read_text())


def skip_without_syrupy_option(option: str) -> None:
    """Skip the running test when the installed syrupy lacks a command-line option.

    The oldest syrupy supported, which the minimum-dependency job of the CI
    installs, has fewer options than the newest.

    Args:
        option: The option, e.g. `"--snapshot-update-new-only"`.
    """
    if option not in inspect.getsource(syrupy.pytest_addoption):
        # Not reached with the syrupy the coverage is measured with.
        pytest.skip(  # pragma: no cover
            f"The installed syrupy has no {option} option."
        )
