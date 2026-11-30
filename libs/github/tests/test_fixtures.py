"""Recorded fixtures: replaying never reaches GitHub and refuses anything that wasn't recorded,
and recording never writes a token.
"""

import json
import secrets
from pathlib import Path

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from studio.github.app import GitHubApp
from studio.github.client import GitHubClient
from studio.github.fixtures import (
    REDACTED,
    RecordingTransport,
    ReplayTransport,
    UnrecordedRequestError,
    fixture_transport,
)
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


def test_fixtures_replay_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GITHUB_FIXTURES", raising=False)
    transport = fixture_transport(tmp_path / "nothing-recorded.json")

    with (
        GitHubClient(SecretStr(REDACTED), transport=transport) as client,
        pytest.raises(UnrecordedRequestError),
    ):
        client.get_repo(f"{ORG}/holiday-planner")


def test_an_unknown_fixture_mode_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GITHUB_FIXTURES", "recrod")

    with pytest.raises(ValidationError):
        fixture_transport(tmp_path / "fixture.json")


def test_what_is_recorded_replays_the_same(tmp_path: Path) -> None:
    fixture = tmp_path / "recorded.json"
    github = httpx2.MockTransport(lambda request: httpx2.Response(200, json=REPO))

    with GitHubClient(SecretStr("live"), transport=RecordingTransport(fixture, github)) as live:
        recorded = live.get_repo(f"{ORG}/holiday-planner")
    with GitHubClient(SecretStr(REDACTED), transport=ReplayTransport(fixture)) as replay:
        replayed = replay.get_repo(f"{ORG}/holiday-planner")

    assert replayed == recorded


def test_recordings_never_hold_a_token(tmp_path: Path, private_key_pem: SecretStr) -> None:
    minted = secrets.token_urlsafe(32)

    def github(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/installation"):
            return httpx2.Response(200, json={"id": 400001})
        return httpx2.Response(201, json={"token": minted, "expires_at": "2026-11-30T11:00:00Z"})

    fixture = tmp_path / "recorded.json"
    transport = RecordingTransport(fixture, httpx2.MockTransport(github))
    with GitHubApp("Iv23-sandbox-app", private_key_pem, transport=transport) as app:
        token = app.org_token(ORG)

    recorded = fixture.read_text()
    sent_jwt = transport.requests[0].headers["Authorization"].removeprefix("Bearer ")
    assert token.token.get_secret_value() == minted
    assert minted not in recorded
    assert sent_jwt not in recorded
    assert REDACTED in recorded
