"""The identity IAP signs into each request: the user's ID, email and Okta groups (architecture §9).

IAP sends an ES256-signed JWT in the `x-goog-iap-jwt-assertion` header. `IapVerifier` checks its
signature against IAP's public keys, then its audience, issuer and expiry, and returns the user.
Locally, a stand-in for IAP signs the tokens with its own key, which is trusted only when
`ENV=local`.
"""

import logging
from typing import Annotated, Any, Literal, Protocol, Self

import jwt
from fastapi import Header, HTTPException, status
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from studio.common.settings import Environment
from studio.contracts.common import UserId

IAP_HEADER = "x-goog-iap-jwt-assertion"
IAP_ISSUER = "https://cloud.google.com/iap"
IAP_PUBLIC_KEYS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
ALGORITHM = "ES256"
CLOCK_SKEW_SECONDS = 30
REQUIRED_CLAIMS = ["exp", "iat", "aud", "iss", "sub"]

type RefusalReason = Literal[
    "missing",
    "invalid",
    "unknown_key",
    "keys_unavailable",
    "signature",
    "expired",
    "audience",
    "issuer",
]

log = logging.getLogger(__name__)

# The first entry the error is an instance of gives the reason. Any other error is "invalid".
_REASONS: dict[type[jwt.PyJWTError], RefusalReason] = {
    jwt.InvalidSignatureError: "signature",
    jwt.ExpiredSignatureError: "expired",
    jwt.InvalidAudienceError: "audience",
    jwt.InvalidIssuerError: "issuer",
}


class IapRefused(Exception):
    """The token doesn't prove who sent the request. `reason` names the check that failed."""

    def __init__(self, reason: RefusalReason) -> None:
        super().__init__(f"IAP token refused: {reason}")
        self.reason: RefusalReason = reason


class SigningKeys(Protocol):
    """Finds the public key a token was signed with, by its key ID. `jwt.PyJWKClient` is one."""

    def get_signing_key(self, kid: str) -> jwt.PyJWK: ...


class IapIdentity(BaseModel):
    """Who sent the request, as IAP vouches for it."""

    model_config = ConfigDict(frozen=True)

    user_id: UserId
    email: str
    groups: tuple[str, ...] = ()


class IapSettings(BaseSettings):
    """Read from environment variables (`ENV`, `IAP_AUDIENCE`, `IAP_GROUPS_CLAIM`, ...).

    Each backend has its own audience, so `IAP_AUDIENCE` has no default.
    """

    model_config = SettingsConfigDict(
        env_prefix="IAP_", frozen=True, extra="ignore", validate_by_name=True
    )

    env: Environment = Field(default="local", validation_alias="ENV")
    # The backend's signed header JWT audience, such as
    # /projects/<project number>/global/backendServices/<backend service ID>.
    audience: str
    issuer: str = IAP_ISSUER
    # The claim that carries the Okta groups. Step 08 confirms the real one.
    groups_claim: str = "groups"
    # Where the local IAP stand-in serves its public key, as a JWK set. Used only when ENV=local.
    local_jwks_url: AnyHttpUrl | None = None


def _reason(error: jwt.PyJWTError) -> RefusalReason:
    for kind, reason in _REASONS.items():
        if isinstance(error, kind):
            return reason
    return "invalid"


class IapVerifier:
    """Turns the token IAP signs into each request into the user it vouches for."""

    def __init__(
        self,
        settings: IapSettings,
        *,
        iap_keys: SigningKeys,
        local_keys: SigningKeys | None = None,
    ) -> None:
        self._settings = settings
        # The local key signs tokens for the local stand-in, so it is never trusted elsewhere.
        trusted_locally = local_keys if settings.env == "local" else None
        self._key_sets = [keys for keys in (trusted_locally, iap_keys) if keys is not None]

    @classmethod
    def from_settings(cls, settings: IapSettings) -> Self:
        """Fetches IAP's public keys, and the local stand-in's when ENV=local, and caches them."""
        local_url = settings.local_jwks_url
        local_keys = jwt.PyJWKClient(str(local_url)) if local_url else None
        return cls(settings, iap_keys=jwt.PyJWKClient(IAP_PUBLIC_KEYS_URL), local_keys=local_keys)

    def verify(self, token: str | None) -> IapIdentity:
        """The user the token vouches for. Raises `IapRefused` when any check fails."""
        if not token:
            raise IapRefused("missing")
        try:
            claims = self._verified_claims(token)
        except jwt.PyJWTError as error:
            raise IapRefused(_reason(error)) from error
        # IAP prefixes the subject: with Workforce Identity Federation, `sts.google.com:<ID>`.
        user_id = claims["sub"].rpartition(":")[2]
        groups = claims.get(self._settings.groups_claim, ())
        try:
            return IapIdentity.model_validate(
                {"user_id": user_id, "email": claims.get("email"), "groups": groups}
            )
        except ValidationError as error:
            raise IapRefused("invalid") from error

    def identity(
        self, assertion: Annotated[str | None, Header(alias=IAP_HEADER)] = None
    ) -> IapIdentity:
        """A FastAPI dependency: the identity in the request's IAP header, or a 401 response."""
        try:
            return self.verify(assertion)
        except IapRefused as refused:
            log.warning("Refused the IAP token: %s", refused.reason)
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED, "Not signed in through IAP"
            ) from refused

    def _verified_claims(self, token: str) -> dict[str, Any]:
        kid = jwt.get_unverified_header(token).get("kid")
        if kid is None:
            raise IapRefused("invalid")
        return jwt.decode(
            token,
            self._signing_key(kid),
            algorithms=[ALGORITHM],
            audience=self._settings.audience,
            issuer=self._settings.issuer,
            leeway=CLOCK_SKEW_SECONDS,
            options={"require": REQUIRED_CLAIMS},
        )

    def _signing_key(self, kid: str) -> jwt.PyJWK:
        for keys in self._key_sets:
            try:
                return keys.get_signing_key(kid)
            except jwt.PyJWKClientConnectionError as error:
                raise IapRefused("keys_unavailable") from error
            except jwt.PyJWKClientError:
                continue
        raise IapRefused("unknown_key")
