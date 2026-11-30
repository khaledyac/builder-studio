"""Tests replay GitHub responses recorded from the sandbox org: no network, no credentials.

Each test replays `fixtures/<test name>.json`.
"""

from pathlib import Path

import pytest

from studio.github.fixtures import ReplayTransport

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def transport(request: pytest.FixtureRequest) -> ReplayTransport:
    return ReplayTransport(FIXTURES / f"{request.node.name}.json")
