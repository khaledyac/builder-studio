"""The GitHub REST API: `GitHubClient` calls it with an installation token from `GitHubApp`."""

from collections.abc import Callable
from types import TracebackType
from typing import Self

import httpx2
from pydantic import BaseModel, SecretStr, TypeAdapter

from studio.contracts.registry import RepoName
from studio.github.models import (
    CheckRun,
    CheckRunUpdate,
    Comment,
    CommentBody,
    Issue,
    IssueUpdate,
    NewCheckRun,
    NewIssue,
    NewPullRequest,
    NewRepo,
    OrgName,
    PullRequest,
    Repo,
)

API_URL = "https://api.github.com"
API_VERSION = "2026-03-10"

# Names go into URL paths: validated, so a `/` or `..` can't reach another endpoint.
_ORG = TypeAdapter[str](OrgName)
_REPO = TypeAdapter[str](RepoName)


class GitHubError(Exception):
    """GitHub answered with a status other than 2xx, such as 404 or 422."""

    def __init__(self, response: httpx2.Response) -> None:
        self.status_code = response.status_code
        request = response.request
        super().__init__(
            f"{request.method} {request.url} returned {response.status_code}: {response.text}"
        )


class GitHubApi:
    """What every GitHub caller shares: the API's headers, its errors, and response parsing.

    `bearer` gives the token for each request's `Authorization` header.
    """

    def __init__(self, bearer: Callable[[], str], transport: httpx2.BaseTransport | None) -> None:
        def authorize(request: httpx2.Request) -> httpx2.Request:
            request.headers["Authorization"] = f"Bearer {bearer()}"
            return request

        self._http = httpx2.Client(
            base_url=API_URL,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "builder-studio",
            },
            auth=authorize,
            transport=transport,
            timeout=30,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @staticmethod
    def _org(org: str) -> str:
        return _ORG.validate_python(org)

    @staticmethod
    def _repo(repo: str) -> str:
        return _REPO.validate_python(repo)

    def _call[M: BaseModel](
        self, model: type[M], method: str, path: str, body: BaseModel | None = None
    ) -> M:
        payload = None if body is None else body.model_dump(mode="json", exclude_none=True)
        response = self._http.request(method, path, json=payload)
        if not response.is_success:
            raise GitHubError(response)
        return model.model_validate_json(response.content)


class GitHubClient(GitHubApi):
    """Repos, issues, pull requests and check runs, with an installation token."""

    def __init__(self, token: SecretStr, *, transport: httpx2.BaseTransport | None = None) -> None:
        super().__init__(token.get_secret_value, transport)

    def create_repo(self, org: OrgName, repo: NewRepo) -> Repo:
        """Needs a token for the whole installation (`GitHubApp.org_token`): the repo is new."""
        return self._call(Repo, "POST", f"/orgs/{self._org(org)}/repos", repo)

    def get_repo(self, repo: RepoName) -> Repo:
        return self._call(Repo, "GET", f"/repos/{self._repo(repo)}")

    def create_issue(self, repo: RepoName, issue: NewIssue) -> Issue:
        return self._call(Issue, "POST", f"/repos/{self._repo(repo)}/issues", issue)

    def update_issue(self, repo: RepoName, number: int, update: IssueUpdate) -> Issue:
        return self._call(Issue, "PATCH", f"/repos/{self._repo(repo)}/issues/{number}", update)

    def create_comment(self, repo: RepoName, number: int, body: str) -> Comment:
        """Comments on an issue or a pull request: GitHub treats both as issues here."""
        path = f"/repos/{self._repo(repo)}/issues/{number}/comments"
        return self._call(Comment, "POST", path, CommentBody(body=body))

    def update_comment(self, repo: RepoName, comment_id: int, body: str) -> Comment:
        path = f"/repos/{self._repo(repo)}/issues/comments/{comment_id}"
        return self._call(Comment, "PATCH", path, CommentBody(body=body))

    def create_pull_request(self, repo: RepoName, pull: NewPullRequest) -> PullRequest:
        return self._call(PullRequest, "POST", f"/repos/{self._repo(repo)}/pulls", pull)

    def get_pull_request(self, repo: RepoName, number: int) -> PullRequest:
        return self._call(PullRequest, "GET", f"/repos/{self._repo(repo)}/pulls/{number}")

    def create_check_run(self, repo: RepoName, check: NewCheckRun) -> CheckRun:
        """Only a GitHub App can create check runs: personal tokens can't."""
        return self._call(CheckRun, "POST", f"/repos/{self._repo(repo)}/check-runs", check)

    def update_check_run(
        self, repo: RepoName, check_run_id: int, update: CheckRunUpdate
    ) -> CheckRun:
        path = f"/repos/{self._repo(repo)}/check-runs/{check_run_id}"
        return self._call(CheckRun, "PATCH", path, update)
