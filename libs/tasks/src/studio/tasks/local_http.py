"""The local queue: posts each step to the target URL once its delay has passed."""

import logging
import threading
from collections.abc import Callable
from datetime import timedelta

import httpx2

from studio.contracts.agent_step import AgentStep
from studio.tasks.queue import TasksSettings

logger = logging.getLogger(__name__)

DISPATCH_DEADLINE = timedelta(minutes=10)
"""How long the target has to answer: Cloud Tasks' default for HTTP targets."""

type CallLater = Callable[[float, Callable[[], None]], None]
"""Runs the callback once the given number of seconds has passed."""


def _call_later_in_a_thread(seconds: float, callback: Callable[[], None]) -> None:
    timer = threading.Timer(seconds, callback)
    timer.daemon = True
    timer.start()


class LocalHttpQueue:
    """For the local stack and tests. It remembers every key it has queued, for the life of the
    process, and drops a step whose key it has seen. A step it fails to deliver is logged, and its
    key forgotten."""

    def __init__(
        self, settings: TasksSettings, *, call_later: CallLater = _call_later_in_a_thread
    ) -> None:
        self._url = str(settings.target_url)
        self._call_later = call_later
        self._keys: set[str] = set()
        self._lock = threading.Lock()

    def enqueue(self, step: AgentStep, delay: timedelta = timedelta(0)) -> None:
        with self._lock:
            seen = step.idempotency_key in self._keys
            self._keys.add(step.idempotency_key)
        if seen:
            logger.info(
                "Step %s is already queued, so it was dropped.",
                step.idempotency_key,
                extra=step.context.model_dump(),
            )
            return
        self._call_later(delay.total_seconds(), lambda: self._post(step))

    def _post(self, step: AgentStep) -> None:
        try:
            httpx2.post(
                self._url,
                content=step.model_dump_json(),
                headers={"Content-Type": "application/json"},
                timeout=DISPATCH_DEADLINE.total_seconds(),
            ).raise_for_status()
        except httpx2.HTTPError as error:
            # Unlike Cloud Tasks, nothing here retries: forget the key, so a retry can deliver it.
            with self._lock:
                self._keys.discard(step.idempotency_key)
            logger.error(
                "Step %s was not delivered, so it can be queued again: %s",
                step.idempotency_key,
                error,
                extra=step.context.model_dump(),
            )
