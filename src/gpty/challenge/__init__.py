class CloudflareError(RuntimeError):
    """Safe-to-display failure; never includes request headers or response bodies."""


class ChallengeRequired(CloudflareError):
    pass


# .challenge and .token both import ChallengeRequired/CloudflareError back from
# this package; defined above the import so they exist on this (already
# executing) module object by the time those submodules run.
from .challenge import AutomaticTokenProvider
from .token import FileTokenProvider, SentinelTokens


__all__ = [
    "AutomaticTokenProvider",
    "ChallengeRequired",
    "CloudflareError",
    "FileTokenProvider",
    "SentinelTokens",
]
