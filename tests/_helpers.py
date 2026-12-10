"""Helpers shared by the test modules that run pytester sessions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    import pytest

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
