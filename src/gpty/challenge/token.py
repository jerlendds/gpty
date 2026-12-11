from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

from gpty.challenge import ChallengeRequired, CloudflareError


@dataclass(frozen=True, repr=False)
class SentinelTokens:
    chat_requirements: str
    turnstile: str | None
    proof: str | None
    # Optional current per-request observation headers supplied by the browser.
    headers: dict[str, str] = field(default_factory=dict)

    def request_headers(self):
        if not self.chat_requirements:
            raise ChallengeRequired("A fresh chat-requirements token is required")
        allowed = {"x-oai-is-pending-updates", "x-oai-is-client-observation"}
        if any(k.lower() not in allowed for k in self.headers):
            raise CloudflareError(
                "Token provider supplied an unsupported observation header"
            )
        return {
            "openai-sentinel-chat-requirements-token": self.chat_requirements,
            **(
                {"openai-sentinel-turnstile-token": self.turnstile}
                if self.turnstile
                else {}
            ),
            **({"openai-sentinel-proof-token": self.proof} if self.proof else {}),
            **{k.lower(): v for k, v in self.headers.items()},
        }


class FileTokenProvider:
    """Reload a fresh token bundle per turn. Never reuse a bundle in this process.

    JSON: issued_at (epoch seconds), chatreq, turnstile, proof, optional headers.
    A turnstile-only bundle invokes the captured sentinel mint flow; this does
    not establish that the browser and HTTP session bindings are compatible.
    """

    def __init__(self, path):
        self.path = Path(path).expanduser()
        self.used = set()

    def _load(self):
        """Read and validate without consuming a bundle."""
        try:
            raw = self.path.read_text()
        except FileNotFoundError as exc:
            raise ChallengeRequired(f"token file not found: {self.path}") from exc
        except (OSError, UnicodeError) as exc:
            raise ChallengeRequired(f"cannot read token file: {self.path}") from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ChallengeRequired(
                f"Token file contains invalid JSON: {self.path}"
            ) from exc
        if not isinstance(data, dict):
            raise ChallengeRequired("Token file must contain a JSON object")
        issued_at = data.get("issued_at")
        if issued_at is None:
            raise ChallengeRequired(
                "Token file is missing issued_at; export a freshly obtained token bundle"
            )
        if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
            raise ChallengeRequired(
                "Token issued_at must be a Unix timestamp in seconds"
            )
        try:
            finite = math.isfinite(issued_at)
        except OverflowError:
            finite = False
        if not finite:
            raise ChallengeRequired("Token issued_at must be a finite Unix timestamp")
        turnstile = data.get("turnstile")
        if not isinstance(turnstile, str) or not turnstile.strip():
            raise ChallengeRequired("Token file is missing a valid turnstile result")
        for field in ("chatreq", "proof"):
            value = data.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ChallengeRequired(
                    f"Token field {field} must be a nonempty string"
                )
        if bool(data.get("chatreq")) != bool(data.get("proof")):
            raise ChallengeRequired(
                "A complete token bundle needs both chatreq and proof"
            )
        extra = data.get("headers", {})
        if not isinstance(extra, dict) or any(
            not isinstance(k, str)
            or not isinstance(v, str)
            or k.lower()
            not in {"x-oai-is-pending-updates", "x-oai-is-client-observation"}
            for k, v in extra.items()
        ):
            raise ChallengeRequired(
                "Token headers must be a mapping of supported observation headers to strings"
            )
        if data.get("prepared") is not None:
            if not isinstance(data["prepared"], dict) or not data["prepared"].get(
                "prepare_token"
            ):
                raise ChallengeRequired(
                    "Token prepared field must contain a prepare response"
                )
            if not isinstance(data.get("p"), str) or not data["p"]:
                raise ChallengeRequired(
                    "A prepared challenge requires its original p value"
                )
        age = time.time() - issued_at
        if age < -5:
            raise ChallengeRequired(
                "Token issued_at is in the future; check its timestamp"
            )
        # issued_at is bookmarklet acquisition time, not server mint time. It
        # cannot establish expiry. Only enforce an explicitly supplied deadline.
        expires_at = data.get("expires_at", data.get("expire_at"))
        if expires_at is not None:
            if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
                raise ChallengeRequired(
                    "Token expires_at must be a Unix timestamp in seconds"
                )
            try:
                valid_expiry = math.isfinite(expires_at)
            except OverflowError:
                valid_expiry = False
            if not valid_expiry:
                raise ChallengeRequired("Token expires_at must be finite")
            if time.time() >= expires_at:
                raise ChallengeRequired(
                    "Token bundle has reached its supplied expiry; obtain a new bundle"
                )
        digest = hashlib.sha256(turnstile.encode()).hexdigest()
        if digest in self.used:
            raise ChallengeRequired(
                "Token bundle was already attempted; supply a fresh bundle"
            )
        return data, digest

    def check_ready(self):
        """Check local file readiness only; this does not prove server validity."""
        self._load()

    def __call__(self, client):
        data, digest = self._load()
        turnstile = data["turnstile"]
        self.used.add(digest)
        if data.get("chatreq") and data.get("proof"):
            return SentinelTokens(
                data["chatreq"], turnstile, data["proof"], data.get("headers", {})
            )
        return client.mint_tokens(
            turnstile,
            observation_headers=data.get("headers", {}),
            requirements_p=data.get("p"),
            prepared=data.get("prepared"),
            proof_config=data.get("proof_config"),
        )
