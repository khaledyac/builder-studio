"""The one interface services use to queue agent steps, and the settings both queues share."""

from datetime import timedelta
from typing import Protocol

from pydantic import AnyHttpUrl
from pydantic_settings import BaseSettings, SettingsConfigDict

from studio.contracts.agent_step import AgentStep


class StepQueue(Protocol):
    def enqueue(self, step: AgentStep, delay: timedelta = timedelta(0)) -> None:
        """Deliver `step` to the target once `delay` has passed."""
        ...


class TasksSettings(BaseSettings):
    """Read from `TASKS_*` environment variables, such as `TASKS_TARGET_URL`."""

    model_config = SettingsConfigDict(env_prefix="TASKS_", frozen=True, extra="ignore")

    target_url: AnyHttpUrl
    """Where steps are delivered: the agent service's step endpoint."""
