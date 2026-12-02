"""Clients for the local stack that `task dev` starts.

They find the stack through the same `DEV_*_PORT` variables that `dev/compose.yaml` publishes its
ports with, so the tests follow a stack started on other ports (docs/dev.md).
"""

import socket
from collections.abc import Iterator

import pytest
from google.cloud import firestore, pubsub_v1
from pydantic_settings import BaseSettings, SettingsConfigDict


class Stack(BaseSettings):
    """The stack's published ports. Keep the defaults in step with `dev/compose.yaml`."""

    model_config = SettingsConfigDict(env_prefix="DEV_")

    firestore_port: int = 8080
    pubsub_port: int = 8085


def address(port: int, service: str) -> str:
    """`127.0.0.1:<port>`, failing at once with a hint when nothing listens there."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
    except OSError:
        pytest.fail(
            f"Nothing answers for {service} on 127.0.0.1:{port}. Start the stack with `task dev`.",
            pytrace=False,
        )
    return f"127.0.0.1:{port}"


@pytest.fixture(scope="session")
def stack() -> Stack:
    return Stack()


@pytest.fixture
def project_id() -> str:
    """The emulators accept any project ID. `task dev` loads the seed data into this one."""
    return "builder-studio-local"


@pytest.fixture
def firestore_client(
    stack: Stack, project_id: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[firestore.Client]:
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", address(stack.firestore_port, "Firestore"))
    client = firestore.Client(project=project_id)
    yield client
    client.close()


@pytest.fixture
def publisher(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> Iterator[pubsub_v1.PublisherClient]:
    monkeypatch.setenv("PUBSUB_EMULATOR_HOST", address(stack.pubsub_port, "Pub/Sub"))
    client = pubsub_v1.PublisherClient()
    with client:
        yield client


@pytest.fixture
def subscriber(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> Iterator[pubsub_v1.SubscriberClient]:
    monkeypatch.setenv("PUBSUB_EMULATOR_HOST", address(stack.pubsub_port, "Pub/Sub"))
    client = pubsub_v1.SubscriberClient()
    with client:
        yield client
