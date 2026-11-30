"""Recorded GitHub responses for tests, replayed at the HTTP transport boundary.

A fixture file is a JSON list of interactions: a request (method, URL and JSON body) and the
response GitHub gave it (status and JSON body). Replaying never touches the network: a request
that isn't in the file fails loudly.
"""

from pathlib import Path

import httpx2
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter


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
