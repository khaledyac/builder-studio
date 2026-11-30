"""What the client sends to GitHub and reads back, as Pydantic models.

Responses keep only the fields the platform needs and ignore the rest. Requests refuse unknown
fields, so a misspelled one fails instead of being dropped.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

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
