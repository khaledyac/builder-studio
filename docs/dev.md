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
| `task github-record` | records the GitHub client's test fixtures from the sandbox org (step 04) |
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

### Who sent the request: the IAP helper

A service behind IAP gets the user from the token IAP signs into each request, in the `x-goog-iap-jwt-assertion` header:

```python
from typing import Annotated

from fastapi import Depends

from studio.common.iap import IapIdentity, IapSettings, IapVerifier

iap = IapVerifier.from_settings(IapSettings())


@app.get("/me")
def me(identity: Annotated[IapIdentity, Depends(iap.identity)]) -> IapIdentity:
    return identity
```

- **Checks:** the ES256 signature against IAP's public keys, then the audience, the issuer and the expiry, with 30 seconds of clock skew, as [Google's guide](https://cloud.google.com/iap/docs/signed-headers-howto) says. The keys come from `https://www.gstatic.com/iap/verify/public_key-jwk`, and are cached.
- **Identity:** `IapIdentity` holds `user_id`, `email` and `groups`. The user ID is the `sub` claim without IAP's prefix (`sts.google.com:` with Workforce Identity Federation), and must be a `UserId` from the contracts: an Okta user ID. A token without an email is refused: with Workforce Identity Federation, IAP adds the email only when the provider maps `google.email=assertion.email`. A token without the groups claim gives no groups.
- **Refusals:** `iap.verify(token)` raises `IapRefused`, and its `reason` names the check that failed: `missing`, `invalid`, `unknown_key`, `keys_unavailable`, `signature`, `expired`, `audience` or `issuer`. The dependency answers 401 and logs the reason, never the token.
- **Tests:** pass your own keys to `IapVerifier(settings, iap_keys=..., local_keys=...)`. Anything with a `get_signing_key(kid)` method will do, like `jwt.PyJWKClient`. Make the keys in the test, and never commit one.

| Variable | What it holds |
|---|---|
| `IAP_AUDIENCE` | Required. The backend's signed header JWT audience: `/projects/<project number>/global/backendServices/<backend service ID>`. |
| `IAP_GROUPS_CLAIM` | The claim that carries the Okta groups. `groups` by default. Step 08 confirms the real one. |
| `IAP_ISSUER` | `https://cloud.google.com/iap` by default. |
| `IAP_LOCAL_JWKS_URL` | Where the local stand-in for IAP serves its public key. Used only when `ENV=local`. |

Locally, there's no IAP, so a stand-in signs the tokens with a key of its own. It makes the key pair when it starts, keeps the private half in memory, and serves the public half as a JWK set, in the same format as IAP's `public_key-jwk`. Point `IAP_LOCAL_JWKS_URL` at that URL. Its tokens carry the same claims as IAP's: `iss`, `aud` (the service's `IAP_AUDIENCE`), `iat`, `exp`, `sub` (`sts.google.com:<Okta user ID>`), `email` and the groups claim. Their header names the key's `kid`. The helper trusts that key only when `ENV=local`, so a token signed locally is refused everywhere else, and no key is ever written to disk or committed.

## Contracts

The Pydantic models in `contracts/` are the source of truth for `need.yml`, `app.yaml`, registry records, agent steps, events, UI events and the workspace API. `contracts/generated/` holds the JSON Schemas, the OpenAPI and the TypeScript types made from them. Never edit it by hand.

To change a contract, which only a step that says so may do:

1. Change the model in `contracts/src/studio/contracts/`, and add or update its examples in `contracts/examples/`.
2. Bump the version in `contracts/pyproject.toml`, then run `uv lock`. Bump the minor for an additive change, and the major for a breaking one.
3. Run `task contracts-gen`, and commit the generated files with the change.

If you forget step 3, `task contracts-check` fails in CI. [ADR 0002](adr/0002-contracts-and-versioning.md) has the rules, including how to ship a breaking change.

The risk tier comes from `studio.policy.tier.decide_tier(app, classifications)`. It follows the table in architecture §8, and fails safe: any classification other than `internal`, including a missing one, gives tier 3.

## GitHub client in `libs/github`

The platform calls GitHub as its GitHub App, through `studio.github`:

```python
from studio.github.app import GitHubApp
from studio.github.client import GitHubClient
from studio.github.models import NewIssue

repo = "builder-apps/staff-requests"
with GitHubApp(client_id, private_key) as app:  # the key is a SecretStr, from Secret Manager
    token = app.repo_token(repo)
with GitHubClient(token.token) as github:
    github.create_issue(repo, NewIssue(title="Request form", labels=["ready-for-agent"]))
```

- **Tokens:** `GitHubApp` signs a short-lived JWT with the app's private key, and uses it to mint installation tokens. `repo_token(repo)` gives a token that can only reach that repo. `org_token(org)` covers every repo the app can reach in the org, which creating a repo needs. Both last an hour.
- **Operations:** `GitHubClient` creates and reads repos, creates and updates issues and comments, opens and reads pull requests, and creates and updates check runs. It pins the REST API version to `2026-03-10`, and refuses an org or repo name that isn't valid before anything is sent.
- **Models:** requests and responses are Pydantic models, in `studio.github.models`. Responses keep only the fields the platform needs and ignore the rest. A status other than 2xx raises `GitHubError`, with its `status_code`.

### GitHub fixtures

By default, tests never reach GitHub. They replay responses recorded from the sandbox org, at the HTTP transport (`studio.github.fixtures`). Each test in `libs/github/tests` replays `fixtures/<test name>.json`, and other packages can replay their own files with `fixture_transport(path)`:

- A request must match its recording (method, URL and JSON body), so a test also checks what the client sends.
- A request that isn't recorded fails with `UnrecordedRequestError`, which names what was sent.
- Replaying needs no credentials. The tests sign their JWT with a key generated for each run, so no key is ever committed.

`task github-record` sets `GITHUB_FIXTURES=record`, and the tests record their fixtures from the sandbox org instead, as the sandbox app:

```bash
GITHUB_APP_CLIENT_ID=<the sandbox app's client ID> \
GITHUB_APP_PRIVATE_KEY="$(gcloud secrets versions access latest --secret=<its key> --project=<project>)" \
task github-record
```

- `task github-record -- -k <test name>` records one test.
- Recording runs the tests against the sandbox org named in `libs/github/tests/test_github.py`, so it creates real repos, issues, pull requests and check runs. The app must be installed there, and a `staff-requests` repo must have a `build/staff-requests` branch ahead of `main`, with `HEAD_SHA` in the same file set to that branch's head. Before recording again, delete the `holiday-planner` repo and close the test pull request.
- Headers aren't recorded, and a token in a response becomes `<redacted>`. Still, read the diff and run `task secrets` before you commit.
- Then run `task test`, which replays the new recordings, and update any assertion on a recorded value, such as an issue number.

Until step 04 provides the sandbox org, the fixtures are written by hand from the GitHub REST API docs. **Follow-up for step 04:** integration tests against the sandbox org, and recording these fixtures from it.

## Git hooks

`task setup` installs them. On each commit they run ruff and ESLint, terraform fmt (through Docker, on Terraform files), and gitleaks on the staged changes. They also check that the message follows [Conventional Commits](https://www.conventionalcommits.org). The first commit takes about a minute, while pre-commit builds gitleaks.

## CI

`.github/workflows/ci.yml` runs on every pull request and on `main`, using the tool versions in `mise.toml`:

- **checks:** `task lint`, `task test`, `task contracts-check` and `task tf-validate`.
- **secret scan:** `task secrets`. It covers every commit reachable from the branch under test, not other branches.
- **dependency audit:** `task audit`.
- **ci:** passes only when the others pass. Make it a required status check in the ruleset for `main`. Until then, a red CI doesn't block a merge.

If the secret scan finds a real secret, rotate it first. Then, if it can't be removed from history, add the finding's fingerprint (printed by gitleaks) to a `.gitleaksignore` file at the root.
