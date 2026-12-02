"""What the client sends to GitHub and reads back, as Pydantic models.

Responses keep only the fields the platform needs and ignore the rest. Requests refuse unknown
fields, so a misspelled one fails instead of being dropped.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from studio.contracts.common import BranchName, CommitSha

type OrgName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+$")]
"""A GitHub organisation, the owner part of the contracts' `RepoName` (`owner/name`)."""


class GitHubResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class GitHubRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Repo(GitHubResponse):
    id: int
    name: str
    full_name: str
    """`owner/name`."""
    private: bool
    default_branch: str
    html_url: str
    clone_url: str


class NewRepo(GitHubRequest):
    name: str
    description: str | None = None
    private: bool = True


type IssueState = Literal["open", "closed"]


class Label(GitHubResponse):
    name: str


class Issue(GitHubResponse):
    number: int
    title: str
    body: str | None
    state: IssueState
    labels: list[Label]
    html_url: str


class NewIssue(GitHubRequest):
    title: str
    body: str | None = None
    labels: list[str] = Field(default_factory=list[str])


class IssueUpdate(GitHubRequest):
    """Only the fields that are set change."""

    title: str | None = None
    body: str | None = None
    state: IssueState | None = None
    labels: list[str] | None = None


class Comment(GitHubResponse):
    id: int
    body: str
    html_url: str


class CommentBody(GitHubRequest):
    body: str


class Branch(GitHubResponse):
    """A pull request's head or base: the branch, and the commit it pointed at."""

    ref: str
    sha: str


class PullRequest(GitHubResponse):
    number: int
    title: str
    body: str | None
    state: IssueState
    draft: bool = False
    merged: bool
    head: Branch
    base: Branch
    html_url: str


class NewPullRequest(GitHubRequest):
    title: str
    head: BranchName
    base: BranchName
    body: str | None = None
    draft: bool = False


type CheckStatus = Literal["queued", "in_progress", "completed", "waiting", "requested", "pending"]
type AppCheckStatus = Literal["queued", "in_progress", "completed"]
"""The statuses an app can set. GitHub Actions sets the others."""
type CheckConclusion = Literal[
    "action_required", "cancelled", "failure", "neutral", "success", "skipped", "stale", "timed_out"
]


class CheckRun(GitHubResponse):
    id: int
    name: str
    head_sha: str
    status: CheckStatus
    conclusion: CheckConclusion | None
    html_url: str | None


class CheckRunOutput(GitHubRequest):
    title: str
    summary: str
    """Markdown."""
    text: str | None = None
    """Markdown, for the details."""


class NewCheckRun(GitHubRequest):
    name: str
    head_sha: CommitSha
    status: AppCheckStatus | None = None
    conclusion: CheckConclusion | None = None
    output: CheckRunOutput | None = None


class CheckRunUpdate(GitHubRequest):
    """Only the fields that are set change. A conclusion completes the run."""

    status: AppCheckStatus | None = None
    conclusion: CheckConclusion | None = None
    output: CheckRunOutput | None = None
