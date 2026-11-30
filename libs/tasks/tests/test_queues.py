"""One suite for both step queues, then what only one of them does.

Cloud Tasks has no emulator, so its queue is observed through a fake of the official client. The
local queue is observed at the receiving end: a local HTTP target. Both run on fake time, so the
delay is checked without waiting.
"""

import re
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import cast

import pytest
from google.api_core.exceptions import AlreadyExists, InvalidArgument
from google.cloud import tasks_v2
from pydantic import AnyHttpUrl

from studio.contracts.agent_step import AgentStep
from studio.contracts.common import CallContext
from studio.contracts.version import CONTRACT_VERSION
from studio.tasks.cloud_tasks import CloudTasksQueue, CloudTasksSettings
from studio.tasks.local_http import LocalHttpQueue
from studio.tasks.queue import StepQueue, TasksSettings

CLOUD_SETTINGS = CloudTasksSettings(
    target_url=AnyHttpUrl("https://agent-service.example.com/steps"),
    project="demo-project",
    location="europe-west9",
    queue="agent-steps",
    service_account="agent-steps@demo-project.iam.gserviceaccount.com",
    audience="https://agent-service.example.com",
)


def agent_step(
    key: str = "s-7f3a9c:msg-42:router", text: str = "Add a filter by store to the request list."
) -> AgentStep:
    return AgentStep(
        contract_version=CONTRACT_VERSION,
        context=CallContext(
            user_id="00u1a2b3c4D5E6F7g8h9", app_id="staff-requests", session_id="s-7f3a9c"
        ),
        kind="router",
        input=text,
        idempotency_key=key,
    )


class FakeCloudTasks:
    """Stands in for `tasks_v2.CloudTasksClient`, with the service's own rules: a task name must
    fit its documented pattern, and reusing a name fails with ALREADY_EXISTS."""

    TASK_NAME = (
        r"projects/[A-Za-z0-9.:-]+/locations/[a-z0-9-]+/queues/[A-Za-z0-9-]{1,100}"
        r"/tasks/[A-Za-z0-9_-]{1,500}"
    )

    def __init__(self) -> None:
        self.now = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
        self.tasks: dict[str, tasks_v2.Task] = {}

    def create_task(self, *, parent: str, task: tasks_v2.Task) -> tasks_v2.Task:
        name = task.name
        if not name.startswith(f"{parent}/tasks/") or not re.fullmatch(self.TASK_NAME, name):
            raise InvalidArgument(f"Invalid task name: {name}")
        if name in self.tasks:
            raise AlreadyExists(f"Requested entity already exists: {name}")
        self.tasks[name] = task
        return task

    def dispatched(self) -> list[tasks_v2.Task]:
        """The tasks whose schedule time has come: Cloud Tasks has sent them to their target."""
        return [task for task in self.tasks.values() if scheduled_at(task) <= self.now]


def scheduled_at(task: tasks_v2.Task) -> datetime:
    # proto-plus hands a Timestamp field back as a datetime, though its stub says Timestamp.
    return cast(datetime, task.schedule_time)


class Target:
    """A local HTTP target. Records the body of every request it accepts, and when it arrived."""

    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.arrived_at: list[float] = []
        self.received = threading.Event()
        self.failures: list[int | None] = []
        """How to fail the next requests, in order, before accepting any: with a status, or, for
        `None`, by hanging up without an answer."""
        target = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if target.failures:
                    if (status := target.failures.pop(0)) is not None:
                        self.send_response(status)
                        self.end_headers()
                    return
                target.bodies.append(body)
                target.arrived_at.append(time.monotonic())
                target.received.set()
                self.send_response(200)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = AnyHttpUrl(f"http://127.0.0.1:{self.server.server_port}/steps")


class FakeTimers:
    """Stands in for real timers: `advance` runs each callback whose delay has passed."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self.pending: list[tuple[float, Callable[[], None]]] = []

    def call_later(self, seconds: float, callback: Callable[[], None]) -> None:
        self.pending.append((self.elapsed + seconds, callback))

    def advance(self, delta: timedelta) -> None:
        self.elapsed += delta.total_seconds()
        due = [entry for entry in self.pending if entry[0] <= self.elapsed]
        self.pending = [entry for entry in self.pending if entry[0] > self.elapsed]
        for _, callback in sorted(due, key=lambda entry: entry[0]):
            callback()


class CloudTasksHarness:
    def __init__(self) -> None:
        self.cloud_tasks = FakeCloudTasks()
        self.queue: StepQueue = CloudTasksQueue(
            CLOUD_SETTINGS, client=self.cloud_tasks, now=lambda: self.cloud_tasks.now
        )

    def advance(self, delta: timedelta) -> None:
        self.cloud_tasks.now += delta

    def delivered(self) -> list[AgentStep]:
        return [
            AgentStep.model_validate_json(task.http_request.body)
            for task in self.cloud_tasks.dispatched()
        ]


class LocalHttpHarness:
    def __init__(self, target: Target) -> None:
        self.target = target
        self.timers = FakeTimers()
        self.queue: StepQueue = LocalHttpQueue(
            TasksSettings(target_url=target.url), call_later=self.timers.call_later
        )

    def advance(self, delta: timedelta) -> None:
        self.timers.advance(delta)

    def delivered(self) -> list[AgentStep]:
        return [AgentStep.model_validate_json(body) for body in self.target.bodies]


type Harness = CloudTasksHarness | LocalHttpHarness


@pytest.fixture
def target() -> Iterator[Target]:
    target = Target()
    # A short poll interval, so shutting the server down takes milliseconds, not half a second.
    threading.Thread(
        target=target.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    yield target
    target.server.shutdown()
    target.server.server_close()


@pytest.fixture(params=["cloud-tasks", "local-http"])
def harness(request: pytest.FixtureRequest) -> Harness:
    if request.param == "local-http":
        return LocalHttpHarness(request.getfixturevalue("target"))
    return CloudTasksHarness()


# The suite both queues pass.


def test_a_step_arrives_as_the_same_valid_agent_step(harness: Harness) -> None:
    step = agent_step()

    harness.queue.enqueue(step)
    harness.advance(timedelta(0))

    assert harness.delivered() == [step]


def test_a_step_waits_for_its_delay(harness: Harness) -> None:
    step = agent_step()

    harness.queue.enqueue(step, timedelta(seconds=30))
    harness.advance(timedelta(seconds=29))
    assert harness.delivered() == []

    harness.advance(timedelta(seconds=1))
    assert harness.delivered() == [step]


def test_a_retry_with_the_same_key_is_dropped(harness: Harness) -> None:
    step = agent_step()
    retry = agent_step(text="The same step, sent again by a retry.")

    harness.queue.enqueue(step)
    harness.queue.enqueue(retry)
    harness.advance(timedelta(0))

    assert harness.delivered() == [step]


def test_a_retry_after_delivery_is_dropped_too(harness: Harness) -> None:
    step = agent_step()
    retry = agent_step(text="The same step, sent again by a retry.")

    harness.queue.enqueue(step)
    harness.advance(timedelta(0))
    harness.queue.enqueue(retry)
    harness.advance(timedelta(0))

    assert harness.delivered() == [step]


def test_steps_with_different_keys_are_each_delivered(harness: Harness) -> None:
    # Keys may hold "." and ":", which Cloud Tasks task names can't.
    steps = [agent_step(key) for key in ("s-7f3a9c:msg-42.1", "s-7f3a9c_msg-42_1")]

    for step in steps:
        harness.queue.enqueue(step)
    harness.advance(timedelta(0))

    assert harness.delivered() == steps


# What only the Cloud Tasks queue does.


def test_cloud_tasks_posts_to_the_target_with_an_oidc_token() -> None:
    cloud_tasks = FakeCloudTasks()

    CloudTasksQueue(CLOUD_SETTINGS, client=cloud_tasks).enqueue(agent_step())

    (task,) = cloud_tasks.tasks.values()
    request = task.http_request
    assert request.http_method == tasks_v2.HttpMethod.POST
    assert request.url == "https://agent-service.example.com/steps"
    assert request.headers["Content-Type"] == "application/json"
    token = request.oidc_token
    assert token.service_account_email == "agent-steps@demo-project.iam.gserviceaccount.com"
    assert token.audience == "https://agent-service.example.com"


def test_cloud_tasks_drops_a_retry_from_another_instance() -> None:
    # The task's name, not the instance's memory, makes the step run once: a step retried after
    # an instance restarts still has the same key.
    cloud_tasks = FakeCloudTasks()

    for _ in range(2):
        CloudTasksQueue(CLOUD_SETTINGS, client=cloud_tasks).enqueue(agent_step())

    assert len(cloud_tasks.tasks) == 1


# What only the local queue does.


def test_the_local_queue_waits_in_real_time_by_default(target: Target) -> None:
    queue = LocalHttpQueue(TasksSettings(target_url=target.url))
    step = agent_step()

    start = time.monotonic()
    queue.enqueue(step, timedelta(milliseconds=50))

    assert target.received.wait(timeout=5)
    assert target.arrived_at[0] - start >= 0.05
    assert AgentStep.model_validate_json(target.bodies[0]) == step


@pytest.mark.parametrize("failure", [503, None], ids=["refused", "hung-up"])
def test_a_step_the_local_target_failed_can_be_queued_again(
    target: Target, failure: int | None
) -> None:
    # Cloud Tasks retries a failed delivery itself. The local queue doesn't, so a retry must
    # not be dropped as if the step had been delivered.
    harness = LocalHttpHarness(target)
    target.failures = [failure]
    step = agent_step()

    harness.queue.enqueue(step)
    harness.advance(timedelta(0))
    assert harness.delivered() == []

    harness.queue.enqueue(step)
    harness.advance(timedelta(0))
    assert harness.delivered() == [step]
