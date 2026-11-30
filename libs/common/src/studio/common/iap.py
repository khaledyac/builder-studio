"""The identity IAP signs into each request: the user's ID, email and Okta groups (architecture §9).

IAP sends an ES256-signed JWT in the `x-goog-iap-jwt-assertion` header. `IapVerifier` checks its
signature against IAP's public keys, then its audience, issuer and expiry, and returns the user.
"""

from typing import Literal, Protocol

import jwt
from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from studio.common.settings import Environment
from studio.contracts.common import UserId

IAP_ISSUER = "https://cloud.google.com/iap"
ALGORITHM = "ES256"
CLOCK_SKEW_SECONDS = 30

type RefusalReason = Literal["unknown_key", "signature", "expired", "audience", "issuer"]

# The first entry the error is an instance of gives the reason.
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
    """Read from environment variables (`IAP_AUDIENCE`, ...)."""

    model_config = SettingsConfigDict(
        env_prefix="IAP_", frozen=True, extra="ignore", validate_by_name=True
    )

    env: Environment = Field(default="local", validation_alias="ENV")
    audience: str
    issuer: str = IAP_ISSUER
    groups_claim: str = "groups"


def _reason(error: jwt.PyJWTError) -> RefusalReason:
    return next(reason for kind, reason in _REASONS.items() if isinstance(error, kind))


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

    def verify(self, token: str) -> IapIdentity:
        kid = jwt.get_unverified_header(token)["kid"]
        try:
            claims = jwt.decode(
                token,
                self._signing_key(kid),
                algorithms=[ALGORITHM],
                audience=self._settings.audience,
                issuer=self._settings.issuer,
                leeway=CLOCK_SKEW_SECONDS,
            )
        except tuple(_REASONS) as error:
            raise IapRefused(_reason(error)) from error
        return IapIdentity(
            user_id=claims["sub"].rpartition(":")[2],
            email=claims["email"],
            groups=claims.get(self._settings.groups_claim, ()),
        )

    def _signing_key(self, kid: str) -> jwt.PyJWK:
        for keys in self._key_sets:
            try:
                return keys.get_signing_key(kid)
            except jwt.PyJWKClientError:
                continue
        raise IapRefused("unknown_key")
