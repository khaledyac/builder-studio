"""Recorded GitHub responses for tests, at the HTTP transport boundary.

A fixture file is a JSON list of interactions: a request (method, URL and JSON body) and the
response GitHub gave it (status and JSON body). Headers aren't recorded, so neither are the JWT
and tokens sent with each request.

Tests replay by default, and replaying never touches the network: a request that isn't in the
file fails loudly. `GITHUB_FIXTURES=record` records from the sandbox org instead, replacing any
token GitHub returns with `REDACTED`.
"""

from pathlib import Path
from typing import Literal

import httpx2
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter
from pydantic_settings import BaseSettings


class _Recorded(BaseModel):
    # Fixture files are edited by hand at times: a misspelled key is an error, not ignored.
    model_config = ConfigDict(frozen=True, extra="forbid")


class RecordedRequest(_Recorded):
    method: str
    url: str
    body: JsonValue = None


class RecordedResponse(_Recorded):
    status: int
    body: JsonValue = None


class Interaction(_Recorded):
    request: RecordedRequest
    response: RecordedResponse


REDACTED = "<redacted>"
"""Stands in for every token in the fixtures, and for the client's token when replaying."""

_INTERACTIONS = TypeAdapter(list[Interaction])
_JSON = TypeAdapter[JsonValue](JsonValue)


class UnrecordedRequestError(Exception):
    """A request has no recorded response, so it was refused instead of reaching GitHub."""


def recorded_request(request: httpx2.Request) -> RecordedRequest:
    content = request.read()
    body = _JSON.validate_json(content) if content else None
    return RecordedRequest(method=request.method, url=str(request.url), body=body)


class ReplayTransport(httpx2.BaseTransport):
    """Answers each request with its recorded response, once, in the order they were recorded."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.requests: list[httpx2.Request] = []
        """Every request received, for tests that check what was sent."""
        self._unplayed = _INTERACTIONS.validate_json(path.read_bytes()) if path.exists() else []

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        sent = recorded_request(request)
        for interaction in self._unplayed:
            if interaction.request == sent:
                self._unplayed.remove(interaction)
                return httpx2.Response(interaction.response.status, json=interaction.response.body)
        body = "" if sent.body is None else f" {_JSON.dump_json(sent.body).decode()}"
        raise UnrecordedRequestError(
            f"No recorded response for {sent.method} {sent.url}{body} in {self.path}. "
            "Record it from the sandbox org: see 'GitHub fixtures' in docs/dev.md."
        )


def _redacted(body: JsonValue) -> JsonValue:
    # GitHub returns a token as a top-level `token`, as when minting an installation token.
    if isinstance(body, dict) and "token" in body:
        return {**body, "token": REDACTED}
    return body


class RecordingTransport(httpx2.BaseTransport):
    """Sends each request on to GitHub, and writes it with its response to `path`."""

    def __init__(self, path: Path, upstream: httpx2.BaseTransport | None = None) -> None:
        self.path = path
        self.requests: list[httpx2.Request] = []
        """Every request sent, for tests that check what was sent."""
        self._upstream = upstream or httpx2.HTTPTransport()
        self._recorded: list[Interaction] = []

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        response = self._upstream.handle_request(request)
        content = response.read()
        body = _JSON.validate_json(content) if content else None
        recorded = RecordedResponse(status=response.status_code, body=_redacted(body))
        self._recorded.append(Interaction(request=recorded_request(request), response=recorded))
        dumped = _INTERACTIONS.dump_json(self._recorded, indent=2, exclude_none=True)
        self.path.write_bytes(dumped + b"\n")
        return response

    def close(self) -> None:
        self._upstream.close()


class FixtureSettings(BaseSettings):
    github_fixtures: Literal["replay", "record"] = "replay"
    """`GITHUB_FIXTURES`. Only recording reaches GitHub, and it needs the sandbox app's
    credentials."""


def recording() -> bool:
    return FixtureSettings().github_fixtures == "record"


type FixtureTransport = ReplayTransport | RecordingTransport


def fixture_transport(path: Path) -> FixtureTransport:
    """Replays the fixtures in `path`, or records them when `GITHUB_FIXTURES=record`."""
    return RecordingTransport(path) if recording() else ReplayTransport(path)
