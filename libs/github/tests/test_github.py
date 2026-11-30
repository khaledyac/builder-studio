"""The GitHub client's operations, against responses recorded from the sandbox org.

A replayed request must match its recording: method, URL and JSON body. So each test also checks
what the client sends.
"""

import time
from collections.abc import Iterator
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr, ValidationError

from studio.github.app import GitHubApp
from studio.github.client import GitHubClient, GitHubError
from studio.github.fixtures import REDACTED, FixtureTransport, recording
from studio.github.models import (
    CheckRunOutput,
    CheckRunUpdate,
    IssueUpdate,
    NewCheckRun,
    NewIssue,
    NewPullRequest,
    NewRepo,
)

ORG = "builder-studio-sandbox"
REPO = f"{ORG}/staff-requests"
HEAD_SHA = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
"""The commit at the head of `build/staff-requests` in the sandbox repo."""


@pytest.fixture
def token(client_id: str, private_key_pem: SecretStr) -> SecretStr:
    """The client's token: a placeholder when replaying. Recording mints a real one, live and
    unrecorded, so each fixture holds only the calls its test makes."""
    if not recording():
        return SecretStr(REDACTED)
    with GitHubApp(client_id, private_key_pem) as app:
        return app.org_token(ORG).token


@pytest.fixture
def client(token: SecretStr, transport: FixtureTransport) -> Iterator[GitHubClient]:
    with GitHubClient(token, transport=transport) as client:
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


def test_sends_the_installation_token_and_pins_the_api_version(
    client: GitHubClient, transport: FixtureTransport, token: SecretStr
) -> None:
    client.get_repo(REPO)

    (sent,) = transport.requests
    assert sent.headers["Authorization"] == f"Bearer {token.get_secret_value()}"
    assert sent.headers["X-GitHub-Api-Version"] == "2026-03-10"
    assert sent.headers["Accept"] == "application/vnd.github+json"


@pytest.mark.parametrize("repo", ["staff-requests", f"{REPO}/issues", f"{ORG}/../orgs"])
def test_refuses_a_malformed_repo_name_before_calling_github(
    client: GitHubClient, transport: FixtureTransport, repo: str
) -> None:
    with pytest.raises(ValidationError):
        client.get_repo(repo)

    assert transport.requests == []


def test_refuses_a_malformed_org_name_before_calling_github(
    client: GitHubClient, transport: FixtureTransport
) -> None:
    with pytest.raises(ValidationError):
        client.create_repo(f"{ORG}/..", NewRepo(name="holiday-planner"))

    assert transport.requests == []


def test_creates_and_closes_an_issue(client: GitHubClient) -> None:
    created = client.create_issue(
        REPO,
        NewIssue(
            title="Request form",
            body="Staff submit a request with a date and a reason.",
            labels=["ready-for-agent"],
        ),
    )
    closed = client.update_issue(REPO, created.number, IssueUpdate(state="closed"))

    assert created.state == "open"
    assert [label.name for label in created.labels] == ["ready-for-agent"]
    assert (closed.number, closed.state) == (created.number, "closed")


def test_comments_on_an_issue_and_edits_the_comment(client: GitHubClient) -> None:
    issue = client.create_issue(REPO, NewIssue(title="Request list"))
    comment = client.create_comment(REPO, issue.number, "A worker agent picked this up.")
    edited = client.update_comment(REPO, comment.id, "Done: merged into build/staff-requests.")

    assert comment.body == "A worker agent picked this up."
    assert (edited.id, edited.body) == (comment.id, "Done: merged into build/staff-requests.")


def test_opens_and_reads_a_pull_request(client: GitHubClient) -> None:
    opened = client.create_pull_request(
        REPO,
        NewPullRequest(
            title="Publish staff-requests",
            head="build/staff-requests",
            base="main",
            body="Adds the request form and the request list.",
        ),
    )
    read = client.get_pull_request(REPO, opened.number)

    assert (opened.state, opened.draft, opened.merged) == ("open", False, False)
    assert (opened.head.ref, opened.base.ref) == ("build/staff-requests", "main")
    assert read == opened


def test_creates_and_completes_a_check_run(client: GitHubClient) -> None:
    started = client.create_check_run(
        REPO, NewCheckRun(name="code-review", head_sha=HEAD_SHA, status="in_progress")
    )
    finding = CheckRunOutput(
        title="1 finding", summary="The request form doesn't ask for a reason, as the spec says."
    )
    completed = client.update_check_run(
        REPO,
        started.id,
        CheckRunUpdate(status="completed", conclusion="failure", output=finding),
    )

    assert (started.status, started.conclusion) == ("in_progress", None)
    assert (completed.id, completed.status, completed.conclusion) == (
        started.id,
        "completed",
        "failure",
    )


def test_mints_a_token_scoped_to_one_repo(app: GitHubApp) -> None:
    # The recorded request names the repo, so replaying fails unless the token is scoped to it.
    token = app.repo_token(REPO)

    assert token.token.get_secret_value() == REDACTED
    assert token.expires_at == datetime(2026, 11, 30, 11, 0, tzinfo=UTC)


def test_mints_a_token_for_the_whole_org_to_create_repos(app: GitHubApp) -> None:
    # The recorded request names no repo: the token covers every repo the app can reach.
    token = app.org_token(ORG)

    assert token.expires_at == datetime(2026, 11, 30, 11, 0, tzinfo=UTC)


def test_authenticates_as_the_app_with_a_short_lived_jwt(
    app: GitHubApp, transport: FixtureTransport, client_id: str, private_key: rsa.RSAPrivateKey
) -> None:
    app.org_token(ORG)

    assert len(transport.requests) == 2
    for sent in transport.requests:
        scheme, signed = sent.headers["Authorization"].split(" ")
        # Checks the RS256 signature with the app's public key, the issuer, and that the JWT is
        # valid now: issued in the past, not yet expired.
        claims = jwt.decode(
            signed, private_key.public_key(), algorithms=["RS256"], issuer=client_id
        )
        assert scheme == "Bearer"
        # GitHub refuses a JWT that expires more than 10 minutes into the future.
        assert claims["exp"] <= time.time() + 600
