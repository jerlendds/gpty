"""Which models can be chosen, and which thinking levels each one offers."""

from __future__ import annotations

import re
from dataclasses import dataclass

from gpty.chatgpt import (
    PRO_MODEL,
    THINKING_LEVELS,
    model_family,
    resolve_thinking,
)

# Offered until the account's own list has been fetched, or if it cannot be.
KNOWN_MODELS = {"gpt-5-6": "", "gpt-5-6-thinking": "", PRO_MODEL: ""}


@dataclass(frozen=True)
class Choice:
    """One model family, with the (slug, effort) to send for each level it has."""

    family: str
    title: str
    levels: dict[str, tuple[str, str | None]]

    def nearest(self, level: str) -> str:
        """The offered level closest to the one wanted."""
        order = {name: index for index, name in enumerate(THINKING_LEVELS)}
        # An effort this client does not know by name sits with medium.
        wanted = order.get(level, order["medium"])
        return min(self.levels, key=lambda name: abs(order[name] - wanted))


def family_title(family: str, titles: dict[str, str]) -> str:
    match = re.fullmatch(r"gpt-(\d+[a-z]?)(?:-(\d{1,2}))?((?:-[a-z]+)*)", family)
    if match is None:
        return titles.get(family) or family
    major, minor, rest = match.groups()
    return f"GPT-{major}{'.' + minor if minor else ''}{rest.replace('-', ' ')}"


def choices(titles: dict[str, str], current: str, family: str) -> list[Choice]:
    """Group model slugs into families. The model in use is always offered."""
    slugs = dict.fromkeys([*titles, current])
    families = dict.fromkeys(
        [*([family] if current.startswith(family) or current == PRO_MODEL else []),
         *map(model_family, slugs)]
    )
    result = []
    for name in families:
        levels: dict[str, tuple[str, str | None]] = {}
        for level in THINKING_LEVELS:
            base = name
            if level == "pro" and f"{name}-pro" in slugs:
                base = f"{name}-pro"
            slug, effort = resolve_thinking(base, level, family=name)
            if slug in slugs:
                levels[level] = (slug, effort)
        # The shared Pro model is the top stop of every ladder. Where that is
        # all there is, list it only as the family in use.
        shared = {"pro": PRO_MODEL}
        if {level: slug for level, (slug, _) in levels.items()} != shared or name == family:
            if levels:
                result.append(Choice(name, family_title(name, titles), levels))
    return result
