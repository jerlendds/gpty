"""Prompts to reuse: the built-in ones, and those saved in ``~/.chatgpt/prompts``.

A saved prompt is a Markdown file, so it can be written or edited by hand::

    ---
    title: Review a diff
    tags: review, coding
    ---
    Review this change for correctness bugs…
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from gpty import config


@dataclass(frozen=True, slots=True)
class Prompt:
    id: str
    title: str
    body: str
    tags: tuple[str, ...] = ()
    path: Path | None = None  # None for a built-in prompt

    @property
    def builtin(self) -> bool:
        return self.path is None


def prompts_dir() -> Path:
    """Where saved prompts live: beside the config file."""
    return config.path().parent / "prompts"


def parse_tags(text: str) -> tuple[str, ...]:
    """Tags from "a, b c": split on commas and spaces, lowercased, no repeats."""
    return tuple(dict.fromkeys(tag.lower() for tag in re.split(r"[,\s]+", text) if tag))


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "prompt"


def _read(path: Path) -> Prompt | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    title, tags, body = path.stem.replace("-", " "), (), text
    if text.startswith("---\n") and (end := text.find("\n---\n", 3)) != -1:
        for line in text[4:end].splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
            elif key.strip() == "tags":
                tags = parse_tags(value)
        body = text[end + 5:]
    body = body.strip("\n")
    return Prompt(id=path.stem, title=title, body=body, tags=tags, path=path) if body else None


def _render(title: str, body: str, tags: tuple[str, ...]) -> str:
    title = " ".join(title.split())
    return f"---\ntitle: {title}\ntags: {', '.join(tags)}\n---\n{body.strip(chr(10))}\n"


SYSTEM_PATH = Path(__file__).with_name("SYSTEM.md")
SYSTEM_PROMPT = SYSTEM_PATH.read_text(encoding="utf-8")

DEFAULT_PROMPTS = (
    Prompt(
        id="tests",
        title="Generate tests",
        tags=("testing", "coding"),
        body=SYSTEM_PROMPT,
    ),
)


@dataclass(slots=True)
class PromptLibrary:
    prompts: dict[str, Prompt] = field(
        default_factory=lambda: {prompt.id: prompt for prompt in DEFAULT_PROMPTS}
    )
    directory: Path | None = None  # where added prompts are saved; None keeps them in memory

    @classmethod
    def load(cls, directory: Path | None = None) -> PromptLibrary:
        """The built-in prompts and every readable one saved in ``directory``."""
        directory = prompts_dir() if directory is None else directory
        library = cls(directory=directory)
        for path in sorted(directory.glob("*.md")) if directory.is_dir() else ():
            if (prompt := _read(path)) is not None:
                library.prompts[prompt.id] = prompt
        return library

    def add(self, title: str, body: str, tags: tuple[str, ...] = ()) -> Prompt:
        """Save a new prompt. Raises ValueError without a title or body, OSError if unsaved."""
        title, body = " ".join(title.split()), body.strip("\n")
        if not title or not body.strip():
            raise ValueError("A prompt needs a title and some text.")
        base = _slug(title)
        prompt_id, n = base, 2
        while prompt_id in self.prompts or (
                self.directory is not None and (self.directory / f"{prompt_id}.md").exists()):
            prompt_id, n = f"{base}-{n}", n + 1
        path = None
        if self.directory is not None:
            path = self.directory / f"{prompt_id}.md"
            self.directory.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(_render(title, body, tags), encoding="utf-8")
            os.replace(temporary, path)
        prompt = Prompt(id=prompt_id, title=title, body=body, tags=tags,
                        path=path or Path(f"{prompt_id}.md"))
        self.prompts[prompt_id] = prompt
        return prompt

    def remove(self, prompt_id: str) -> Prompt:
        """Delete a saved prompt. Raises ValueError for a built-in one, OSError if it stays."""
        prompt = self.prompts[prompt_id]
        if prompt.builtin:
            raise ValueError(f"{prompt.title!r} is built in and cannot be removed.")
        if self.directory is not None:
            prompt.path.unlink(missing_ok=True)
        del self.prompts[prompt_id]
        return prompt

    def all(self) -> list[Prompt]:
        return sorted(self.prompts.values(), key=lambda prompt: prompt.title.lower())

    def search(self, query: str) -> list[Prompt]:
        query = query.strip().lower()
        if not query:
            return self.all()

        words = query.split()
        scored: list[tuple[int, Prompt]] = []

        for prompt in self.prompts.values():
            haystack = " ".join(
                (prompt.id, prompt.title, *prompt.tags, prompt.body)
            ).lower()

            score = sum(
                4
                if word in prompt.title.lower()
                else 2
                if word in prompt.tags
                else 1
                if word in haystack
                else 0
                for word in words
            )

            if score:
                scored.append((score, prompt))

        return [
            prompt
            for _, prompt in sorted(
                scored,
                key=lambda item: (-item[0], item[1].title.lower()),
            )
        ]

    def get(self, prompt_id: str) -> Prompt:
        return self.prompts[prompt_id]
