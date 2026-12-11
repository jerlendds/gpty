"""PyO3-backed captured PoW; browser config collection remains a caller input.

Build/install locally with: maturin develop --release --offline
The native module performs JS-compatible serialization and all nonce searching.
"""

from __future__ import annotations

import base64
import json


def native():
    try:
        from gpty import _pow
    except ImportError as exc:
        raise RuntimeError(
            "Build the Rust PoW extension with: maturin develop --release --offline"
        ) from exc
    return _pow


def config_json(config):
    if isinstance(config, str):
        return config
    # ASCII escapes preserve lone UTF-16 surrogates for Rust's well-formed JS
    # serializer. Rust normalizes Python number spellings to JS binary64 output.
    return json.dumps(config, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def config_from_requirements(p):
    if not isinstance(p, str) or not p.startswith("gAAAAAC"):
        raise ValueError("Requirements p must start with gAAAAAC")
    try:
        config = json.loads(base64.b64decode(p[7:].removesuffix("~S"), validate=True))
    except (ValueError, UnicodeError) as exc:
        raise ValueError(
            "Requirements p does not contain a valid config vector"
        ) from exc
    if not isinstance(config, list) or len(config) != 25:
        raise ValueError("Requirements config must contain 25 values")
    return config


def solve(seed, difficulty, config, *, elapsed_ms=None, max_attempts=500_000):
    """Port of synchronous enforcement; fixed elapsed_ms is for reproducible tests."""
    return native().solve(
        seed,
        difficulty,
        config_json(config),
        elapsed_ms=elapsed_ms,
        max_attempts=max_attempts,
    )


class ProofOfWork:
    """Preserve captured caching by seed across a client's calls."""

    def __init__(self):
        self._engine = native().ProofOfWork()

    def get_enforcement_token(
        self, challenge, config, *, elapsed_ms=None, max_attempts=500_000
    ):
        return self._engine.get_enforcement_token(
            json.dumps(challenge, ensure_ascii=True, separators=(",", ":")),
            config_json(config),
            elapsed_ms=elapsed_ms,
            max_attempts=max_attempts,
        )
