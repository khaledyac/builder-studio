"""`task test` stays fast and needs no Docker, because it never collects these integration tests."""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_task_test_collects_no_integration_tests() -> None:
    # `task test` runs pytest from the repo root with no arguments.
    output = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "--quiet"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    tests = [line for line in output.splitlines() if "::" in line]

    assert any(test.startswith("libs/") for test in tests), output
    assert [test for test in tests if test.startswith("tests/integration/")] == []
