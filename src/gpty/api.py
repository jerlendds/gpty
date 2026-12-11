"""Shared httpxp transport; Firefox 151 TLS with explicit HTTP headers."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import httpxp

FIREFOX_PRIVACY_OPTIONS = {
    "emulation": "Firefox151",
    "tls_cert_verification": True,
    "cookie_store": True,
}


def _options(kwargs: dict[str, Any]) -> dict[str, Any]:
    options = {"http2": True, "follow_redirects": True, "timeout": 25.0, **kwargs}
    privacy = deepcopy(FIREFOX_PRIVACY_OPTIONS)
    privacy.update(options.pop("privacy_options", None) or {})
    options["privacy_options"] = privacy
    return options


def client(**kwargs: Any) -> httpxp.Client:
    """Create a synchronous Firefox session; close it or use a with block."""
    return httpxp.Client(**_options(kwargs))


def async_client(**kwargs: Any) -> httpxp.AsyncClient:
    """Create an asynchronous Firefox session for one event loop."""
    return httpxp.AsyncClient(**_options(kwargs))


def transport(**kwargs: Any) -> httpxp.HTTPTransport:
    """Configure native transport options when explicit connection retries are needed."""
    options = _options(kwargs)
    options.pop("follow_redirects")
    options.pop("timeout")
    return httpxp.HTTPTransport(**options)
