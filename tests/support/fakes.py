"""In-memory stand-ins for the app's outbound collaborators.

Each one implements the Protocol the app depends on, so they are installed
through `app.dependency_overrides` / `app.state` rather than by patching.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import jwt

from fastapi_base.modules.auth.google import GoogleIdentity
from tests.support.factories import token_from

MIN_ID_TOKEN_LENGTH = 100
"""GoogleLoginDTO requires 100 <= len(id_token) <= 4096."""


def fake_id_token(label: str) -> str:
    """An opaque string long enough to pass GoogleLoginDTO validation."""
    return f"{label}.".ljust(MIN_ID_TOKEN_LENGTH + 20, "x")


@dataclass(frozen=True, slots=True)
class SentEmail:
    to: str
    subject: str
    body: str

    @property
    def token(self) -> str:
        return token_from(self.body)


@dataclass(slots=True)
class FakeEmailSender:
    """EmailSender that records messages instead of talking to SMTP."""

    messages: list[SentEmail] = field(default_factory=list)

    async def send(self, to: str, subject: str, body: str) -> None:
        self.messages.append(SentEmail(to=to, subject=subject, body=body))

    def to(self, address: str) -> list[SentEmail]:
        return [message for message in self.messages if message.to == address]

    def last_to(self, address: str) -> SentEmail:
        received = self.to(address)
        if not received:
            raise AssertionError(
                f"no e-mail was sent to {address}; "
                f"recipients so far: {[m.to for m in self.messages]}"
            )
        return received[-1]

    def token_for(self, address: str) -> str:
        """The action token from the most recent e-mail sent to `address`."""
        return self.last_to(address).token

    def clear(self) -> None:
        self.messages.clear()


@dataclass(slots=True)
class FakeGoogleVerifier:
    """GoogleVerifier driven by identities the test registers.

    An unregistered id_token raises jwt.InvalidTokenError, which is what
    LoginService._verify_google turns into a 401.
    """

    outcomes: dict[str, GoogleIdentity | jwt.PyJWTError] = field(default_factory=dict)

    def register(self, identity: GoogleIdentity, *, id_token: str | None = None) -> str:
        token = id_token or fake_id_token(identity.subject)
        self.outcomes[token] = identity
        return token

    def reject(
        self, error: jwt.PyJWTError | None = None, *, id_token: str | None = None
    ) -> str:
        token = id_token or fake_id_token("rejected")
        self.outcomes[token] = error or jwt.InvalidTokenError("invalid test token")
        return token

    async def verify(self, id_token: str) -> GoogleIdentity:
        outcome = self.outcomes.get(id_token)
        if outcome is None:
            raise jwt.InvalidTokenError("id_token was not registered in the test")
        if isinstance(outcome, jwt.PyJWTError):
            raise outcome
        return outcome


class NoOpRateLimiter:
    """RateLimiter that never limits.

    Installed by default: login allows 10 hits per IP per minute and every test
    shares the same client address, so the real limiter would starve unrelated
    tests. The rate-limit cases ask for the `rate_limited` fixture.
    """

    async def hit(self, key: str, limit: int, window_s: int) -> bool:
        return True
