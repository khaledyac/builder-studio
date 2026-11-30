# Developer guide

## Prerequisites

uv, Task (v3), Node 24 and Docker. That's all a fresh clone needs: uv installs Python 3.14, and pre-commit installs Go to build gitleaks.

[mise](https://mise.jdx.dev) is optional. `mise install` gives you the exact versions in `mise.toml`, which is what CI uses.

## First time

```bash
task setup
```

This installs the Python packages (`uv sync`), the web packages (`npm ci`) and the git hooks.

## Commands

| Command | What it does |
|---|---|
| `task lint` | ruff, the ruff format check, pyright (strict), ESLint and the TypeScript check |
| `task test` | pytest for every workspace package, and Vitest for `web/` |
| `task fmt` | formats the Python code, and auto-fixes lint findings in the Python and web code |
| `task secrets` | proves the secret scanners catch a fake secret, then scans the current branch's history |
| `task audit` | pip-audit on the locked Python packages, and npm audit (high and critical) |
| `task web:dev` | the Vite dev server for the UI, with hot reload |
| `task web:build`, `task web:preview` | build the UI, and serve the build locally |
| `task contracts-gen` | regenerates the JSON Schemas, the OpenAPI and the TypeScript types from the contracts |
| `task contracts-check` | checks the contract examples, then fails if the generated files drift from the contracts |
| `task dev`, `task dev-down` | start and stop the local stack (step 03) |
| `task tf-validate` | Terraform fmt, validate and security scan (step 06) |

`task --list` shows them all.

## Layout

The top-level folders follow `AGENTS.md`. Each one arrives with the first step that needs it: `contracts/` in step 02, `infra/` in step 06, `workspace/` in step 13, `services/` from step 14, and `jobs/` in steps 25 and 28.

- **Contracts:** `contracts/` holds the Pydantic models every service builds against, and the files generated from them. See [Contracts](#contracts).
- **Python:** one uv workspace, with the contracts and one package per lib, service and job (`libs/*`, `services/*`, `jobs/*`). To add one, create its folder with a `pyproject.toml`, and the workspace picks it up. Libraries share the `studio` namespace, so `libs/common` is imported as `studio.common` ([ADR 0001](adr/0001-monorepo-and-stack.md)).
- **Web:** the UI lives in `web/`, with its own `Taskfile.yml` that the root one includes as `web:`.
- **Repo tooling tests:** `tests/tooling/` tests the tooling itself. For now that's the secret-scanner self-test, which `task secrets` runs.

## Shared helpers in `libs/common`

Every service starts the same way:

```python
from fastapi import FastAPI

from studio.common.health import health_router
from studio.common.logs import configure_logging, log_context
from studio.common.settings import ServiceSettings
from studio.common.telemetry import configure_tracing


class Settings(ServiceSettings):
    service_name: str = "platform-api"


settings = Settings()
configure_logging(settings.log_level)
app = FastAPI()
configure_tracing(settings, app)
app.include_router(health_router(settings.service_name))

with log_context(user_id="u-1", app_id="a-1", session_id="s-1"):
    ...  # every log line in here carries the three IDs
```

- **Logging:** one JSON line per event, with `time`, `severity`, `message` and `logger`. It also includes `user_id`, `app_id` and `session_id` when they're set, either by `log_context` or on one call with `extra=`.
- **Settings:** read from environment variables: `SERVICE_NAME`, `ENV` (`local`, `dev` or `prod`) and `LOG_LEVEL`. Secrets come from Secret Manager, never from settings.
- **Tracing:** when `OTEL_EXPORTER_OTLP_ENDPOINT` holds a collector's base URL, spans go to its `/v1/traces`. When it's unset, nothing is exported. The service's own health check isn't traced.
- **Health:** `GET /health`. Not `/healthz`, because Cloud Run reserves paths that end in `z`.

## Contracts

The Pydantic models in `contracts/` are the source of truth for `need.yml`, `app.yaml`, registry records, agent steps, events, UI events and the workspace API. `contracts/generated/` holds the JSON Schemas, the OpenAPI and the TypeScript types made from them. Never edit it by hand.

To change a contract, which only a step that says so may do:

1. Change the model in `contracts/src/studio/contracts/`, and add or update its examples in `contracts/examples/`.
2. Bump the version in `contracts/pyproject.toml`, then run `uv lock`. Bump the minor for an additive change, and the major for a breaking one.
3. Run `task contracts-gen`, and commit the generated files with the change.

If you forget step 3, `task contracts-check` fails in CI. [ADR 0002](adr/0002-contracts-and-versioning.md) has the rules, including how to ship a breaking change.

The risk tier comes from `studio.policy.tier.decide_tier(app, classifications)`. It follows the table in architecture §8, and fails safe: any classification other than `internal`, including a missing one, gives tier 3.

## Queuing agent steps: `libs/tasks`

Services queue agent steps through one interface, `StepQueue.enqueue(step, delay)`. The step is the contracts' `AgentStep`, and its idempotency key makes it run once: a step queued again with the same key is dropped, and the drop is logged with the step's IDs.

```python
from datetime import timedelta

from studio.tasks.cloud_tasks import CloudTasksQueue, CloudTasksSettings
from studio.tasks.local_http import LocalHttpQueue
from studio.tasks.queue import StepQueue, TasksSettings

if settings.env == "local":
    queue: StepQueue = LocalHttpQueue(TasksSettings())
else:
    queue = CloudTasksQueue(CloudTasksSettings())
queue.enqueue(step, timedelta(seconds=30))  # without a delay, the step goes now
```

- **Cloud Tasks:** `CloudTasksQueue` creates one HTTP task per step. Once the delay has passed, Cloud Tasks posts the step as JSON to `TASKS_TARGET_URL`, with an OIDC token for `TASKS_SERVICE_ACCOUNT`. If the delivery fails, Cloud Tasks retries it, as the queue's retry settings say.
- **Task names:** each task is named after the step's idempotency key. Task IDs allow only letters, digits, `-` and `_`, so the ID is the first 16 hex digits of the key's SHA-256, a `-`, then the key with `.` and `:` turned into `_`. The hash keeps apart two keys that differ only there, and spreads the IDs evenly, as Cloud Tasks recommends. Cloud Tasks refuses a name with `ALREADY_EXISTS` while its task is queued, and for a while after it has run or been deleted: it can take up to 24 hours to free a name. The queue takes that answer to mean the step is already queued. The name, not the instance, holds the key, so a retry from another instance, or after a restart, is dropped too.
- **Local HTTP:** `LocalHttpQueue` posts the step as JSON to `TASKS_TARGET_URL` itself, from a timer thread, once the delay has passed. To drop repeated keys, it keeps the key of every step it queues in a set, in memory, for the life of the process. The set isn't shared or saved: each process has its own, and a restart empties it. A delivery fails on an answer outside 200–299, a lost connection, or no answer within 10 minutes, as with Cloud Tasks. Nothing retries it: the queue logs it with the step's IDs and takes the key out of the set, so the step can be queued again.
- **Tests:** pass a fake client to `CloudTasksQueue(settings, client=...)`: anything with the `create_task(parent=..., task=...)` method of `tasks_v2.CloudTasksClient`. Pass your own timers to `LocalHttpQueue(settings, call_later=...)` to move time on without waiting. `libs/tasks/tests/test_queues.py` runs one suite against both queues.

| Variable | What it holds |
|---|---|
| `TASKS_TARGET_URL` | Required. Where steps are delivered: the agent service's step endpoint. |
| `TASKS_PROJECT` | Required by Cloud Tasks. The project that holds the queue. |
| `TASKS_LOCATION` | Required by Cloud Tasks. The queue's region, such as `europe-west9`. |
| `TASKS_QUEUE` | The queue's name. `agent-steps` by default. |
| `TASKS_SERVICE_ACCOUNT` | Required by Cloud Tasks. The email of the service account the OIDC token is made for. |
| `TASKS_AUDIENCE` | Required by Cloud Tasks. The token's audience: what the agent service checks it against, such as its URL. |

## Git hooks

`task setup` installs them. On each commit they run ruff and ESLint, terraform fmt (through Docker, on Terraform files), and gitleaks on the staged changes. They also check that the message follows [Conventional Commits](https://www.conventionalcommits.org). The first commit takes about a minute, while pre-commit builds gitleaks.

## CI

`.github/workflows/ci.yml` runs on every pull request and on `main`, using the tool versions in `mise.toml`:

- **checks:** `task lint`, `task test`, `task contracts-check` and `task tf-validate`.
- **secret scan:** `task secrets`. It covers every commit reachable from the branch under test, not other branches.
- **dependency audit:** `task audit`.
- **ci:** passes only when the others pass. Make it a required status check in the ruleset for `main`. Until then, a red CI doesn't block a merge.

If the secret scan finds a real secret, rotate it first. Then, if it can't be removed from history, add the finding's fingerprint (printed by gitleaks) to a `.gitleaksignore` file at the root.
