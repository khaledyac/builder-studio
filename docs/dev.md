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
| `task dev` | starts the local stack, and waits until every service is healthy. See [Local stack](#local-stack) |
| `task dev-down` | stops the local stack, and removes its containers, volumes and network |
| `task dev-logs` | shows the local stack's logs. Pass options after `--`, as in `task dev-logs -- --follow pubsub` |
| `task test-integration` | runs the integration tests in `tests/integration/` against the local stack |
| `task tf-validate` | Terraform fmt, validate and security scan (step 06) |

`task --list` shows them all.

## Layout

The top-level folders follow `AGENTS.md`. Each one arrives with the first step that needs it: `contracts/` in step 02, `dev/` in step 03, `infra/` in step 06, `workspace/` in step 13, `services/` from step 14, and `jobs/` in steps 25 and 28.

- **Contracts:** `contracts/` holds the Pydantic models every service builds against, and the files generated from them. See [Contracts](#contracts).
- **Local stack:** `dev/` holds the Docker Compose file that `task dev` runs, and the code of any stand-in the stack builds. See [Local stack](#local-stack).
- **Python:** one uv workspace, with the contracts and one package per lib, service and job (`libs/*`, `services/*`, `jobs/*`). To add one, create its folder with a `pyproject.toml`, and the workspace picks it up. Libraries share the `studio` namespace, so `libs/common` is imported as `studio.common` ([ADR 0001](adr/0001-monorepo-and-stack.md)).
- **Web:** the UI lives in `web/`, with its own `Taskfile.yml` that the root one includes as `web:`.
- **Repo tooling tests:** `tests/tooling/` tests the tooling itself. For now that's the secret-scanner self-test, which `task secrets` runs.
- **Integration tests:** `tests/integration/` holds the tests that need the local stack. Only `task test-integration` runs them.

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

## Local stack

`task dev` runs the platform's local stack in Docker, from `dev/compose.yaml`, and waits until every service is healthy. It needs no cloud access and no credentials.

| Service | What it is | Default address |
|---|---|---|
| `firestore` | the Firestore emulator, in native mode | `127.0.0.1:8080` |
| `pubsub` | the Pub/Sub emulator | `127.0.0.1:8085` |
| `valkey` | Valkey 9.1, the version Memorystore for Valkey uses by default | `127.0.0.1:6379` |

Both emulators are Google's own, from one pinned image. The Pub/Sub emulator starts from its own launcher, because its only gcloud command is in beta ([ADR 0008](adr/0008-pubsub-emulator.md)).

The first `task dev` downloads about 400 MB of images. With the images downloaded, it took 23 to 36 seconds over five runs on an Apple M3 laptop, with Docker Desktop on 4 CPUs and other builds running. The budget is 2 minutes, and `tests/integration/test_stack.py` checks it.

### Run, debug and reset

```bash
task dev               # start the stack, and wait until it's healthy
task test-integration  # run the integration tests against it
task dev-down          # stop it, and remove its containers, volumes and network
```

To debug:

- `task dev-logs -- --follow pubsub` follows one service's logs. Leave out the service for all of them.
- `docker compose --file dev/compose.yaml ps` shows each service's state and health.
- `docker compose --file dev/compose.yaml exec valkey valkey-cli` opens a Valkey shell.
- To point a script or a Python shell at the emulators, set the variables Google's client libraries read. Any project ID works.

  ```bash
  export FIRESTORE_EMULATOR_HOST=127.0.0.1:8080 PUBSUB_EMULATOR_HOST=127.0.0.1:8085
  ```

To reset the stack, run `task dev-down`, then `task dev`. The emulators keep their data in memory and Valkey saves nothing to disk, so the stack always starts empty.

### Several stacks side by side

Each worktree or agent can run its own stack on the same Docker daemon, with its own project name and host ports:

| Variable | Default |
|---|---|
| `COMPOSE_PROJECT_NAME` | `builder-studio` |
| `DEV_FIRESTORE_PORT` | `8080` |
| `DEV_PUBSUB_PORT` | `8085` |
| `DEV_VALKEY_PORT` | `6379` |

Export them before any of the commands. `task dev`, `task dev-logs`, `task test-integration` and `task dev-down` all read them, and so does `docker compose`:

```bash
export COMPOSE_PROJECT_NAME=builder-studio-7 DEV_FIRESTORE_PORT=18080 DEV_PUBSUB_PORT=18085 DEV_VALKEY_PORT=16379
task dev
task test-integration
task dev-down
```

The integration tests read the same variables, so they reach your stack. `task dev-down` removes only the stack that `COMPOSE_PROJECT_NAME` names.

### Add to the stack

More services join the stack over time, starting with the fake Trust Layer, the seed data and the IAP stand-in. For each new service:

1. **Service:** add it to `dev/compose.yaml` with a health check (`<<: *healthcheck` and a `test`), so that `task dev` waits for it. If the stack builds its image, its code and `Dockerfile` go in `dev/<service>/`.
2. **Port:** publish it on 127.0.0.1 through a variable of its own, with a default, as in `"127.0.0.1:${DEV_TRUST_LAYER_PORT:-8090}:8080"`. Don't hard-code a host port or set `container_name`, or two stacks can't run side by side. Add the variable to the table above.
3. **Integration tests:** put them in `tests/integration/test_<service>.py`. Add the port to `Stack` in `tests/integration/conftest.py`, with the same default as in `dev/compose.yaml`, and a fixture there that connects to the service. Tests anywhere else run in `task test`, without the stack.

`tests/integration/test_stack.py` starts a second stack beside yours, with every `DEV_*_PORT` set to 0 so that Docker picks free ports. A hard-coded host port makes it fail.

## Git hooks

`task setup` installs them. On each commit they run ruff and ESLint, terraform fmt (through Docker, on Terraform files), and gitleaks on the staged changes. They also check that the message follows [Conventional Commits](https://www.conventionalcommits.org). The first commit takes about a minute, while pre-commit builds gitleaks.

## CI

`.github/workflows/ci.yml` runs on every pull request and on `main`, using the tool versions in `mise.toml`:

- **checks:** `task lint`, `task test`, `task contracts-check` and `task tf-validate`.
- **secret scan:** `task secrets`. It covers every commit reachable from the branch under test, not other branches.
- **dependency audit:** `task audit`.
- **integration tests:** `task dev`, `task test-integration`, then `task dev-down`. When a step fails, it prints the stack's logs.
- **ci:** passes only when the others pass. Make it a required status check in the ruleset for `main`. Until then, a red CI doesn't block a merge.

If the secret scan finds a real secret, rotate it first. Then, if it can't be removed from history, add the finding's fingerprint (printed by gitleaks) to a `.gitleaksignore` file at the root.
