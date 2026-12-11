"""Settings kept between runs in ``~/.chatgpt/config.toml``.

Only the model and thinking level chosen last are kept, as::

    [model]
    slug = "gpt-5-6-thinking"
    effort = "extended"    # absent for models that take no thinking effort
    family = "gpt-5-6"

``GPTY_CONFIG`` names another file. Other tables in the file are kept when
it is rewritten.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any


def path() -> Path:
    value = os.environ.get("GPTY_CONFIG", "").strip()
    return Path(value).expanduser() if value else Path.home() / ".chatgpt" / "config.toml"


def load() -> dict[str, Any]:
    """The whole file, or nothing if it is missing or unreadable."""
    try:
        with path().open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def saved_model() -> tuple[str, str | None, str | None] | None:
    """(slug, effort, family) as last chosen, if one was."""
    table = load().get("model")
    if not isinstance(table, dict) or not isinstance(table.get("slug"), str) or not table["slug"]:
        return None
    effort, family = table.get("effort"), table.get("family")
    return (table["slug"], effort if isinstance(effort, str) and effort else None,
            family if isinstance(family, str) and family else None)


def apply_saved_model(client: Any) -> bool:
    """Put the client on the model chosen last; True if there was one."""
    saved = saved_model()
    if saved is None or not hasattr(client, "set_model"):
        return False
    slug, effort, family = saved
    client.set_model(slug, effort, family=family)
    return True


def save_model(client: Any) -> None:
    """Record the client's model and thinking effort. Raises OSError."""
    table: dict[str, Any] = {"slug": client.model}
    effort = getattr(client, "thinking_effort", None)
    if effort:
        table["effort"] = effort
    family = getattr(client, "thinking_family", None)
    if family:
        table["family"] = family
    settings = load()
    settings["model"] = table
    _write(settings)


def _write(settings: dict[str, Any]) -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(dumps(settings), encoding="utf-8")
    os.replace(temporary, target)  # a crash mid-write leaves the old file


def dumps(settings: dict[str, Any]) -> str:
    """TOML for plain values, lists of them, and tables of those."""
    plain = {key: value for key, value in settings.items() if not isinstance(value, dict)}
    lines = [f"{_key(key)} = {_value(value)}" for key, value in plain.items()]
    for key, value in settings.items():
        if isinstance(value, dict):
            lines += _table([key], value)
    return "\n".join(lines).lstrip("\n") + "\n"


def _table(name: list[str], table: dict[str, Any]) -> list[str]:
    lines = ["", f"[{'.'.join(_key(part) for part in name)}]"]
    lines += [f"{_key(key)} = {_value(value)}" for key, value in table.items()
              if not isinstance(value, dict)]
    for key, value in table.items():
        if isinstance(value, dict):
            lines += _table([*name, key], value)
    return lines


def _key(key: str) -> str:
    bare = key and all(ch.isascii() and (ch.isalnum() or ch in "-_") for ch in key)
    return key if bare else _string(key)


def _string(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    for code in range(0x20):
        escaped = escaped.replace(chr(code), f"\\u{code:04x}")
    return f'"{escaped.replace(chr(0x7f), "\\u007f")}"'


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_key(key)} = {_value(item)}" for key, item in value.items()) + "}"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"cannot write {type(value).__name__} to TOML")
