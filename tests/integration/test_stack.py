"""`task dev` and `task dev-down`, observed from outside.

They run a stack of their own, beside the one the other integration tests use: a fresh Compose
project name, and every `DEV_*_PORT` set to 0 so that Docker picks free host ports. The stack comes
up and goes down once, and each test checks one thing about that run.
"""

import os
import re
import subprocess
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from pydantic import BaseModel, Field

REPO = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO / "dev" / "compose.yaml"


class Container(BaseModel):
    """One line of `docker compose ps --format json`."""

    service: str = Field(alias="Service")
    health: str = Field(alias="Health")


@dataclass(frozen=True)
class StackRun:
    """What `task dev`, then `task dev-down`, did."""

    dev_seconds: float
    health: dict[str, str]
    leftovers: list[str]


def run(env: dict[str, str], *args: str) -> str:
    result = subprocess.run(args, cwd=REPO, env=env, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(f"`{' '.join(args)}` failed:\n{result.stdout}{result.stderr}", pytrace=False)
    return result.stdout


def compose(env: dict[str, str], *args: str) -> str:
    return run(env, "docker", "compose", "--file", str(COMPOSE_FILE), *args)


def service_health(env: dict[str, str]) -> dict[str, str]:
    lines = compose(env, "ps", "--all", "--format", "json").splitlines()
    containers = [Container.model_validate_json(line) for line in lines]
    return {container.service: container.health for container in containers}


def leftovers(env: dict[str, str]) -> list[str]:
    """The containers, volumes and networks that Compose labelled with the stack's project name."""
    label = f"label=com.docker.compose.project={env['COMPOSE_PROJECT_NAME']}"
    return [
        *run(env, "docker", "ps", "--all", "--filter", label, "--format", "{{.Names}}").split(),
        *run(env, "docker", "volume", "ls", "--filter", label, "--format", "{{.Name}}").split(),
        *run(env, "docker", "network", "ls", "--filter", label, "--format", "{{.Name}}").split(),
    ]


@pytest.fixture(scope="module")
def stack_run() -> Iterator[StackRun]:
    ports = set(re.findall(r"\$\{(DEV_\w+_PORT)", COMPOSE_FILE.read_text()))
    env = os.environ | {"COMPOSE_PROJECT_NAME": f"stack-test-{uuid.uuid4().hex[:8]}"}
    env |= dict.fromkeys(ports, "0")
    # The time budget assumes the images are already downloaded.
    compose(env, "pull", "--policy", "missing", "--quiet")
    try:
        started = time.monotonic()
        run(env, "task", "dev")
        dev_seconds = time.monotonic() - started
        health = service_health(env)
        run(env, "task", "dev-down")
        yield StackRun(dev_seconds=dev_seconds, health=health, leftovers=leftovers(env))
    finally:
        compose(env, "down", "--volumes", "--remove-orphans")


def test_task_dev_brings_every_service_up_healthy(stack_run: StackRun) -> None:
    assert stack_run.health.keys() >= {"firestore", "pubsub", "valkey"}
    assert set(stack_run.health.values()) == {"healthy"}, stack_run.health


def test_task_dev_takes_under_two_minutes_once_the_images_are_downloaded(
    stack_run: StackRun,
) -> None:
    assert stack_run.dev_seconds < 120


def test_task_dev_down_leaves_no_containers_volumes_or_networks(stack_run: StackRun) -> None:
    assert stack_run.leftovers == []
