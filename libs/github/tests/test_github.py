"""The GitHub client's operations, against responses recorded from the sandbox org.

A replayed request must match its recording: method, URL and JSON body. So each test also checks
what the client sends.
"""

from collections.abc import Iterator

import httpx2
import pytest
from pydantic import SecretStr

from studio.github.client import GitHubClient, GitHubError
from studio.github.fixtures import REDACTED
from studio.github.models import NewRepo

ORG = "builder-studio-sandbox"


@pytest.fixture
def client(transport: httpx2.BaseTransport) -> Iterator[GitHubClient]:
    with GitHubClient(SecretStr(REDACTED), transport=transport) as client:
        yield client


def test_creates_and_reads_a_repo(client: GitHubClient) -> None:
    created = client.create_repo(
        ORG, NewRepo(name="holiday-planner", description="Plan the team's holidays.")
    )
    read = client.get_repo(f"{ORG}/holiday-planner")

    assert created.full_name == "builder-studio-sandbox/holiday-planner"
    assert created.private
    assert created.default_branch == "main"
    assert created.clone_url == "https://github.com/builder-studio-sandbox/holiday-planner.git"
    assert read == created


def test_reading_a_missing_repo_raises_not_found(client: GitHubClient) -> None:
    with pytest.raises(GitHubError, match="Not Found") as error:
        client.get_repo(f"{ORG}/no-such-app")

    assert error.value.status_code == 404
