"""The local queue: posts each step to the target URL once its delay has passed."""

from collections.abc import Callable
from datetime import timedelta

import httpx2

from studio.contracts.agent_step import AgentStep
from studio.tasks.queue import TasksSettings

type CallLater = Callable[[float, Callable[[], None]], None]
"""Runs the callback once the given number of seconds has passed."""


class LocalHttpQueue:
    def __init__(self, settings: TasksSettings, *, call_later: CallLater) -> None:
        self._url = str(settings.target_url)
        self._call_later = call_later

    def enqueue(self, step: AgentStep, delay: timedelta = timedelta(0)) -> None:
        self._call_later(delay.total_seconds(), lambda: self._post(step))

    def _post(self, step: AgentStep) -> None:
        httpx2.post(
            self._url,
            content=step.model_dump_json(),
            headers={"Content-Type": "application/json"},
        )
