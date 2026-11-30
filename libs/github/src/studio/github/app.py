"""The GitHub App itself: it signs a short-lived JWT with its private key to mint installation
tokens, which `GitHubClient` then uses.
"""

import time

import httpx2
import jwt
from pydantic import AwareDatetime, SecretStr

from studio.contracts.registry import RepoName
from studio.github.client import GitHubApi
from studio.github.models import GitHubRequest, GitHubResponse, OrgName


class InstallationToken(GitHubResponse):
    token: SecretStr
    expires_at: AwareDatetime
    """An hour after it was minted."""


class _Installation(GitHubResponse):
    id: int


class _TokenRequest(GitHubRequest):
    repositories: list[str] | None = None
    """Repo names in the installation's org. None means every repo the installation can reach."""


class GitHubApp(GitHubApi):
    """Mints installation tokens. `private_key` is the app's PEM key, from Secret Manager."""

    def __init__(
        self,
        client_id: str,
        private_key: SecretStr,
        *,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        self._client_id = client_id
        self._private_key = private_key
        super().__init__(self._jwt, transport)

    def _jwt(self) -> str:
        now = int(time.time())
        # GitHub refuses a JWT that expires more than 10 minutes ahead. Backdating it by a minute
        # absorbs a minute of clock drift either way.
        claims = {"iat": now - 60, "exp": now + 9 * 60, "iss": self._client_id}
        return jwt.encode(claims, self._private_key.get_secret_value(), algorithm="RS256")

    def repo_token(self, repo: RepoName) -> InstallationToken:
        """A token that can only reach `repo`."""
        org, name = self._repo(repo).split("/")
        return self._token(org, _TokenRequest(repositories=[name]))

    def org_token(self, org: OrgName) -> InstallationToken:
        """A token for every repo the app can reach in `org`, as creating a repo needs."""
        return self._token(org, _TokenRequest())

    def _token(self, org: str, scope: _TokenRequest) -> InstallationToken:
        installation = self._call(_Installation, "GET", f"/orgs/{self._org(org)}/installation")
        path = f"/app/installations/{installation.id}/access_tokens"
        return self._call(InstallationToken, "POST", path, scope)
