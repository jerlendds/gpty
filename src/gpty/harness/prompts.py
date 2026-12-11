from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Prompt:
    id: str
    title: str
    body: str
    tags: tuple[str, ...] = ()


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
