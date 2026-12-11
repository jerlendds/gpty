from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ModelService(Protocol):
    """
    Text-only bounded-context inference interface.

    Input: one complete prompt.
    Output: one text response.

    The service has no persistent conversational authority.
    """

    async def infer(self, prompt: str) -> str: ...


def describe_model(model: object) -> str:
    """Best-effort label for the inspector; never raises."""
    description = getattr(model, "description", None)
    if isinstance(description, str) and description:
        return description
    return type(model).__name__


@dataclass(slots=True)
class CallableModel:
    fn: Callable[[str], str | Awaitable[str]]

    @property
    def description(self) -> str:
        return f"callable · {getattr(self.fn, '__name__', type(self.fn).__name__)}"

    async def infer(self, prompt: str) -> str:
        result = self.fn(prompt)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, str):
            raise TypeError(
                f"model callable must return str, got {type(result).__name__}"
            )
        return result


@dataclass(slots=True)
class ObjectModel:
    obj: Any
    method_name: str

    @property
    def description(self) -> str:
        return f"object · {type(self.obj).__name__}.{self.method_name}"

    async def infer(self, prompt: str) -> str:
        method = getattr(self.obj, self.method_name)
        result = method(prompt)
        if inspect.isawaitable(result):
            result = await result

        if isinstance(result, str):
            return result

        # Accommodate simple SDK-shaped response wrappers while keeping all
        # provider quirks outside the harness core.
        for attr in ("text", "content", "output_text"):
            value = getattr(result, attr, None)
            if isinstance(value, str):
                return value

        raise TypeError(
            f"{type(self.obj).__name__}.{self.method_name} returned unsupported "
            f"{type(result).__name__}"
        )


@dataclass(slots=True)
class StubModel:
    """Inert backend used when no real provider could be constructed."""

    reason: str = "no model backend configured"

    @property
    def description(self) -> str:
        return f"stub · {self.reason}"

    async def infer(self, prompt: str) -> str:
        await asyncio.sleep(0.05)
        return json.dumps(
            {
                "type": "text",
                "content": f"No model backend is active ({self.reason}).",
            }
        )


def load_default_model(**kwargs: Any) -> ModelService:
    """
    Construct the project's default backend: the local ChatGPT web client.

    Keyword arguments are forwarded to
    :func:`harness.chatgpt_model.load_chatgpt_model`. Any construction failure
    (missing/expired credentials, unavailable dependencies) degrades to
    :class:`StubModel` so the TUI still starts and can report the reason.
    """
    from .chatgpt_model import load_chatgpt_model

    try:
        return load_chatgpt_model(**kwargs)
    except Exception as exc:  # noqa: BLE001 - surfaced to the operator as text
        return StubModel(reason=f"{type(exc).__name__}: {exc}")
