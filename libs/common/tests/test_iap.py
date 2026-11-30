import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Annotated

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm
from jwt.types import JWKDict
from pydantic import AnyHttpUrl

from studio.common.iap import IAP_HEADER, IapIdentity, IapRefused, IapSettings, IapVerifier
from studio.common.settings import Environment

AUDIENCE = "/projects/123456789/global/backendServices/987654321"
USER_ID = "00u1a2b3c4d5e6f7g8h9"


@dataclass(frozen=True)
class SigningKey:
    """An ES256 key pair made for the test, like the ones IAP signs with."""

    kid: str
    private: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )

    def public_jwk(self) -> JWKDict:
        """The public half, as IAP publishes its keys."""
        jwk = ECAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
        return {**jwk, "kid": self.kid, "alg": "ES256", "use": "sig"}


class Keys:
    """A trusted key set, like IAP's, holding only keys made for the test."""

    def __init__(self, *keys: SigningKey) -> None:
        self._keys = {key.kid: jwt.PyJWK(key.public_jwk()) for key in keys}

    def get_signing_key(self, kid: str) -> jwt.PyJWK:
        if kid not in self._keys:
            raise jwt.PyJWKClientError(f"no key {kid}")
        return self._keys[kid]


IAP_KEY = SigningKey("iap-key")
LOCAL_KEY = SigningKey("local-key")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ENV", "IAP_AUDIENCE", "IAP_ISSUER", "IAP_GROUPS_CLAIM", "IAP_LOCAL_JWKS_URL"):
        monkeypatch.delenv(name, raising=False)


def claims(**changes: object) -> dict[str, object]:
    """What IAP signs for an Okta user, with the given claims changed. None drops a claim."""
    now = int(time.time())
    signed: dict[str, object] = {
        "iss": "https://cloud.google.com/iap",
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + 600,
        "sub": f"sts.google.com:{USER_ID}",
        "email": "builder@example.com",
        "groups": ["studio-builders", "retail"],
        **changes,
    }
    return {name: value for name, value in signed.items() if value is not None}


def sign(payload: dict[str, object] | None = None, key: SigningKey = IAP_KEY) -> str:
    return jwt.encode(payload or claims(), key.private, algorithm="ES256", headers={"kid": key.kid})


def verifier(env: Environment = "prod", groups_claim: str = "groups") -> IapVerifier:
    settings = IapSettings(env=env, audience=AUDIENCE, groups_claim=groups_claim)
    return IapVerifier(settings, iap_keys=Keys(IAP_KEY), local_keys=Keys(LOCAL_KEY))


def test_a_valid_token_gives_the_user_their_email_and_groups() -> None:
    identity = verifier().verify(sign())

    assert identity == IapIdentity(
        user_id=USER_ID, email="builder@example.com", groups=("studio-builders", "retail")
    )


def test_an_expired_token_is_refused() -> None:
    now = int(time.time())

    with pytest.raises(IapRefused) as refused:
        verifier().verify(sign(claims(iat=now - 660, exp=now - 60)))

    assert refused.value.reason == "expired"


def test_up_to_30_seconds_of_clock_skew_is_allowed() -> None:
    # Google's guidance for IAP tokens: allow 30 seconds of skew on `exp` and `iat`.
    now = int(time.time())

    assert verifier().verify(sign(claims(iat=now + 10, exp=now - 10))).user_id == USER_ID


def test_a_token_for_another_backend_is_refused() -> None:
    other_backend = "/projects/123456789/global/backendServices/111111111"

    with pytest.raises(IapRefused) as refused:
        verifier().verify(sign(claims(aud=other_backend)))

    assert refused.value.reason == "audience"


def test_a_token_from_another_issuer_is_refused() -> None:
    with pytest.raises(IapRefused) as refused:
        verifier().verify(sign(claims(iss="https://accounts.google.com")))

    assert refused.value.reason == "issuer"


def test_a_token_with_a_forged_signature_is_refused() -> None:
    forger = SigningKey(IAP_KEY.kid)  # claims IAP's key ID, but signs with another key

    with pytest.raises(IapRefused) as refused:
        verifier().verify(sign(key=forger))

    assert refused.value.reason == "signature"


def test_the_local_key_is_trusted_when_env_is_local() -> None:
    assert verifier(env="local").verify(sign(key=LOCAL_KEY)).user_id == USER_ID


@pytest.mark.parametrize("env", ["dev", "prod"])
def test_the_local_key_is_refused_outside_local(env: Environment) -> None:
    with pytest.raises(IapRefused) as refused:
        verifier(env=env).verify(sign(key=LOCAL_KEY))

    assert refused.value.reason == "unknown_key"


def test_the_groups_come_from_the_configured_claim() -> None:
    token = sign(claims(groups=None, okta_groups=["retail-owners"]))

    assert verifier(groups_claim="okta_groups").verify(token).groups == ("retail-owners",)


def test_a_token_without_the_groups_claim_gives_no_groups() -> None:
    # IAP with Workforce Identity Federation passes no custom IdP claims: no groups, no roles.
    assert verifier().verify(sign(claims(groups=None))).groups == ()


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"exp": None}, id="never expires"),
        pytest.param({"email": None}, id="no email"),
        pytest.param({"sub": "sts.google.com:not/an-okta-id"}, id="not an Okta user ID"),
        pytest.param({"groups": "studio-builders"}, id="groups not a list"),
    ],
)
def test_a_token_with_missing_or_malformed_claims_is_refused(changes: dict[str, object]) -> None:
    with pytest.raises(IapRefused) as refused:
        verifier().verify(sign(claims(**changes)))

    assert refused.value.reason == "invalid"


@pytest.mark.parametrize("token", [None, ""], ids=["no header", "empty header"])
def test_a_request_without_a_token_is_refused(token: str | None) -> None:
    with pytest.raises(IapRefused) as refused:
        verifier().verify(token)

    assert refused.value.reason == "missing"


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("not-a-jwt", id="not a JWT"),
        pytest.param(
            jwt.encode(claims(), "", algorithm="none", headers={"kid": IAP_KEY.kid}), id="unsigned"
        ),
        pytest.param(jwt.encode(claims(), IAP_KEY.private, algorithm="ES256"), id="no key ID"),
    ],
)
def test_a_token_that_is_not_a_signed_jwt_is_refused(token: str) -> None:
    with pytest.raises(IapRefused) as refused:
        verifier().verify(token)

    assert refused.value.reason == "invalid"


class Unreachable:
    """A key set whose endpoint can't be reached."""

    def get_signing_key(self, kid: str) -> jwt.PyJWK:
        raise jwt.PyJWKClientConnectionError(f"can't fetch {kid}")


def test_a_token_is_refused_when_the_keys_cannot_be_fetched() -> None:
    settings = IapSettings(env="prod", audience=AUDIENCE)

    with pytest.raises(IapRefused) as refused:
        IapVerifier(settings, iap_keys=Unreachable()).verify(sign())

    assert refused.value.reason == "keys_unavailable"


def test_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("IAP_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("IAP_GROUPS_CLAIM", "okta_groups")
    monkeypatch.setenv("IAP_LOCAL_JWKS_URL", "http://iap:8080/public_key-jwk")

    settings = IapSettings()  # pyright: ignore[reportCallIssue]

    assert settings.env == "local"
    assert settings.audience == AUDIENCE
    assert settings.issuer == "https://cloud.google.com/iap"
    assert settings.groups_claim == "okta_groups"
    assert str(settings.local_jwks_url) == "http://iap:8080/public_key-jwk"


@pytest.fixture
def stand_in_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[AnyHttpUrl]:
    """Serves the local key as a JWK set on loopback, as the local IAP stand-in does."""
    body = json.dumps({"keys": [LOCAL_KEY.public_jwk()]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "127.0.0.1")
    yield AnyHttpUrl(f"http://127.0.0.1:{server.server_port}/public_key-jwk")
    server.shutdown()
    server.server_close()


def test_from_settings_trusts_the_key_the_local_stand_in_serves(stand_in_keys: AnyHttpUrl) -> None:
    settings = IapSettings(env="local", audience=AUDIENCE, local_jwks_url=stand_in_keys)

    assert IapVerifier.from_settings(settings).verify(sign(key=LOCAL_KEY)).user_id == USER_ID


def whoami(iap: IapVerifier) -> TestClient:
    """A placeholder service behind IAP that shows who is signed in."""
    app = FastAPI()

    @app.get("/whoami")
    def show(  # pyright: ignore[reportUnusedFunction]
        identity: Annotated[IapIdentity, Depends(iap.identity)],
    ) -> IapIdentity:
        return identity

    return TestClient(app)


def test_an_endpoint_gets_the_identity_from_the_iap_header() -> None:
    response = whoami(verifier()).get("/whoami", headers={IAP_HEADER: sign()})

    assert response.status_code == 200
    assert response.json() == {
        "user_id": USER_ID,
        "email": "builder@example.com",
        "groups": ["studio-builders", "retail"],
    }


@pytest.mark.parametrize(
    "headers", [{}, {IAP_HEADER: "not-a-jwt"}], ids=["no header", "invalid token"]
)
def test_an_endpoint_refuses_a_request_without_a_valid_iap_header(headers: dict[str, str]) -> None:
    assert whoami(verifier()).get("/whoami", headers=headers).status_code == 401
