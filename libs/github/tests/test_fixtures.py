"""Replaying recorded fixtures never reaches GitHub, and refuses anything that wasn't recorded."""

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from studio.github.client import GitHubClient
from studio.github.fixtures import REDACTED, ReplayTransport, UnrecordedRequestError
from studio.github.models import NewRepo

ORG = "builder-studio-sandbox"
REPO = {
    "id": 700002,
    "name": "holiday-planner",
    "full_name": f"{ORG}/holiday-planner",
    "private": True,
    "default_branch": "main",
    "html_url": f"https://github.com/{ORG}/holiday-planner",
    "clone_url": f"https://github.com/{ORG}/holiday-planner.git",
}


@pytest.fixture
def replayed(tmp_path: Path) -> GitHubClient:
    """A client replaying one recorded request: creating a private `holiday-planner` repo."""
    fixture = tmp_path / "fixture.json"
    request = {
        "method": "POST",
        "url": f"https://api.github.com/orgs/{ORG}/repos",
        "body": {"name": "holiday-planner", "private": True},
    }
    response = {"status": 201, "body": REPO}
    fixture.write_text(json.dumps([{"request": request, "response": response}]))
    return GitHubClient(SecretStr(REDACTED), transport=ReplayTransport(fixture))


def test_a_request_missing_from_the_fixtures_fails_loudly(replayed: GitHubClient) -> None:
    sent = r"GET https://api\.github\.com/repos/builder-studio-sandbox/holiday-planner"

    with pytest.raises(UnrecordedRequestError, match=sent):
        replayed.get_repo(f"{ORG}/holiday-planner")


def test_a_request_with_another_body_is_missing_from_the_fixtures(replayed: GitHubClient) -> None:
    with pytest.raises(UnrecordedRequestError, match=r'"private":false'):
        replayed.create_repo(ORG, NewRepo(name="holiday-planner", private=False))
