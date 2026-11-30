"""Tests replay GitHub responses recorded from the sandbox org: no network, no credentials.

Each test replays `fixtures/<test name>.json`.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from studio.github.app import GitHubApp
from studio.github.fixtures import ReplayTransport

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def transport(request: pytest.FixtureRequest) -> ReplayTransport:
    return ReplayTransport(FIXTURES / f"{request.node.name}.json")


@pytest.fixture(scope="session")
def client_id() -> str:
    return "Iv23-replayed-app"


@pytest.fixture(scope="session")
def private_key() -> rsa.RSAPrivateKey:
    """The app's signing key, generated for each test run: no key is ever committed."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def app(
    client_id: str, private_key: rsa.RSAPrivateKey, transport: ReplayTransport
) -> Iterator[GitHubApp]:
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    with GitHubApp(client_id, SecretStr(pem.decode()), transport=transport) as app:
        yield app
