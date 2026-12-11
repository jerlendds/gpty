from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal, TypeAlias

type JsonValue = (
    None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
)

MODEL_RESPONSE_CONTRACT = """Return exactly one JSON object, without prose or Markdown outside it:
{"type":"text","content":"user-facing answer"}
{"type":"tool","name":"listed harness tool","arguments":{}}
{"type":"done"}
Use "text" to answer the user, "tool" to request one tool from <available-tools>,
or "done" to yield without a message."""


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class TextOutput:
    type: Literal["text"] = "text"
    content: str = ""


@dataclass(frozen=True, slots=True)
class ToolCall:
    type: Literal["tool"] = "tool"
    name: str = ""
    arguments: dict[str, JsonValue] | None = None

    def __post_init__(self) -> None:
        if self.arguments is None:
            object.__setattr__(self, "arguments", {})


@dataclass(frozen=True, slots=True)
class Done:
    type: Literal["done"] = "done"


type ModelResponse = TextOutput | ToolCall | Done


def extract_json_object(text: str) -> str:
    """
    Recover the default SYSTEM_PROMPT protocol object from a chat-shaped reply.

    Providers tuned for humans wrap JSON in fences or a sentence of prose. The
    protocol stays strict about *shape*; this only removes the packaging.
    """
    text = text.strip()

    if text.startswith("```"):
        body = text[3:]
        newline = body.find("\n")
        if newline != -1 and (
            body[:newline].strip().isalnum() or not body[:newline].strip()
        ):
            # Drop an optional language tag on the opening fence.
            body = body[newline + 1 :]

        closing = body.rfind("```")
        text = (body[:closing] if closing != -1 else body).strip()

    if text.startswith("{"):
        return text

    start = text.find("{")
    if start == -1:
        return text

    depth = 0
    in_string = False
    escaped = False

    for index in range(start, len(text)):
        char = text[index]

        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]

    return text


_TEXT_OPENING = re.compile(
    r'\s*(?:```\w*\s*)?\{\s*"type"\s*:\s*"text"\s*,\s*"content"\s*:\s*"'
)
_STRING_BODY = re.compile(r'(?:[^"\\]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*')


def partial_text(raw: str) -> str:
    """The user-facing text in a reply that is still arriving, if it has any."""
    opening = _TEXT_OPENING.match(raw)
    if opening is None:
        return ""
    # Stops short of an escape sequence that has only half arrived.
    body = _STRING_BODY.match(raw, opening.end())
    text = json.loads(f'"{body[0]}"', strict=False)
    return text[:-1] if text and "\ud800" <= text[-1] <= "\udbff" else text


def parse_model_response(raw: str) -> ModelResponse:
    text = extract_json_object(raw)
    if not text:
        raise ProtocolError("model returned an empty response")

    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(
            f"model response is not valid JSON: {exc.msg} at {exc.pos}"
        ) from exc

    if not isinstance(value, dict):
        raise ProtocolError("protocol root must be a JSON object")

    kind = value.get("type")

    if kind == "text":
        content = value.get("content")
        if not isinstance(content, str):
            raise ProtocolError("'text' response requires string 'content'")
        return TextOutput(content=content)

    if kind == "tool":
        name = value.get("name")
        arguments = value.get("arguments", {})

        if not isinstance(name, str) or not name:
            raise ProtocolError("'tool' response requires non-empty string 'name'")
        if not isinstance(arguments, dict):
            raise ProtocolError("'tool.arguments' must be a JSON object")

        return ToolCall(name=name, arguments=arguments)

    if kind == "done":
        return Done()

    raise ProtocolError(f"unknown protocol response type: {kind!r}")
