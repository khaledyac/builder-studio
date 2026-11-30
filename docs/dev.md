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

## Git hooks

`task setup` installs them. On each commit they run ruff and ESLint, terraform fmt (through Docker, on Terraform files), and gitleaks on the staged changes. They also check that the message follows [Conventional Commits](https://www.conventionalcommits.org). The first commit takes about a minute, while pre-commit builds gitleaks.

## CI

`.github/workflows/ci.yml` runs on every pull request and on `main`, using the tool versions in `mise.toml`:

- **checks:** `task lint`, `task test`, `task contracts-check` and `task tf-validate`.
- **secret scan:** `task secrets`. It covers every commit reachable from the branch under test, not other branches.
- **dependency audit:** `task audit`.
- **ci:** passes only when the others pass. Make it a required status check in the ruleset for `main`. Until then, a red CI doesn't block a merge.

If the secret scan finds a real secret, rotate it first. Then, if it can't be removed from history, add the finding's fingerprint (printed by gitleaks) to a `.gitleaksignore` file at the root.
