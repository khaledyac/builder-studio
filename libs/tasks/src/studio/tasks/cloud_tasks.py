"""The Cloud Tasks queue: one HTTP task per step, called with an OIDC token."""

import hashlib
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Protocol

from google.api_core.exceptions import AlreadyExists
from google.cloud import tasks_v2

from studio.contracts.agent_step import AgentStep
from studio.tasks.queue import TasksSettings

logger = logging.getLogger(__name__)


class CloudTasksSettings(TasksSettings):
    project: str
    location: str
    queue: str = "agent-steps"
    service_account: str
    audience: str


class TasksClient(Protocol):
    """The part of `tasks_v2.CloudTasksClient` the queue uses."""

    def create_task(self, *, parent: str, task: tasks_v2.Task) -> tasks_v2.Task: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _task_id(key: str) -> str:
    """The task ID for an idempotency key: the same key always gives the same ID.

    Task IDs allow only letters, digits, "-" and "_", so "." and ":" become "_". A hash of the
    whole key goes first: it keeps apart two keys that differ only there, and spreads the IDs
    evenly, as Cloud Tasks recommends for named tasks.
    """
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    return f"{digest}-{re.sub(r'[.:]', '_', key)}"


class CloudTasksQueue:
    def __init__(
        self,
        settings: CloudTasksSettings,
        *,
        client: TasksClient | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._settings = settings
        self._client: TasksClient = client or tasks_v2.CloudTasksClient()
        self._now = now

    def enqueue(self, step: AgentStep, delay: timedelta = timedelta(0)) -> None:
        settings = self._settings
        parent = tasks_v2.CloudTasksClient.queue_path(
            settings.project, settings.location, settings.queue
        )
        task = tasks_v2.Task(
            name=f"{parent}/tasks/{_task_id(step.idempotency_key)}",
            schedule_time=self._now() + delay,
            http_request=tasks_v2.HttpRequest(
                http_method=tasks_v2.HttpMethod.POST,
                url=str(settings.target_url),
                headers={"Content-Type": "application/json"},
                body=step.model_dump_json().encode(),
                oidc_token=tasks_v2.OidcToken(
                    service_account_email=settings.service_account, audience=settings.audience
                ),
            ),
        )
        try:
            self._client.create_task(parent=parent, task=task)
        except AlreadyExists:
            # A task with this name exists or ran recently: the step is already queued.
            logger.info(
                "Step %s is already queued, so it was dropped.",
                step.idempotency_key,
                extra=step.context.model_dump(),
            )
