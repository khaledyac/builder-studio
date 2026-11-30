"""Tests replay GitHub responses recorded from the sandbox org: no network, no credentials.

Each test replays `fixtures/<test name>.json`. With `GITHUB_FIXTURES=record`, each test records
that file from the sandbox org instead, as the sandbox app: see 'GitHub fixtures' in docs/dev.md.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from studio.github.app import GitHubApp
from studio.github.fixtures import FixtureTransport, fixture_transport, recording

FIXTURES = Path(__file__).parent / "fixtures"


def sandbox_credential(name: str) -> str:
    """Only recording reads one, from the environment: the key comes from Secret Manager."""
    value = os.environ.get(name)
    if not value:
        pytest.fail(f"Recording needs {name}: see 'GitHub fixtures' in docs/dev.md.")
    return value


@pytest.fixture
def transport(request: pytest.FixtureRequest) -> FixtureTransport:
    return fixture_transport(FIXTURES / f"{request.node.name}.json")


@pytest.fixture(scope="session")
def client_id() -> str:
    return sandbox_credential("GITHUB_APP_CLIENT_ID") if recording() else "Iv23-replayed-app"


@pytest.fixture(scope="session")
def private_key() -> rsa.RSAPrivateKey:
    """The app's signing key. Replaying generates one for each run, so no key is committed."""
    if not recording():
        return rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = sandbox_credential("GITHUB_APP_PRIVATE_KEY").encode()
    key = serialization.load_pem_private_key(pem, password=None)
    assert isinstance(key, rsa.RSAPrivateKey), "a GitHub App key is an RSA key"
    return key


@pytest.fixture(scope="session")
def private_key_pem(private_key: rsa.RSAPrivateKey) -> SecretStr:
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return SecretStr(pem.decode())


@pytest.fixture
def app(
    client_id: str, private_key_pem: SecretStr, transport: FixtureTransport
) -> Iterator[GitHubApp]:
    with GitHubApp(client_id, private_key_pem, transport=transport) as app:
        yield app
