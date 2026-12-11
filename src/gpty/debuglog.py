"""An opt-in trace of what the interface saw and did, for chasing touch problems.

Set ``GPTY_DEBUG=1`` to append to ``~/.cache/gpty/debug.log``, or set it to a
path. It records events, sizes and widget names, never what is typed or said.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

_path: Path | None = None
_checked = False


def _target() -> Path | None:
    global _path, _checked
    if not _checked:
        _checked = True
        value = os.environ.get("GPTY_DEBUG", "").strip()
        if value and value != "0":
            _path = (Path.home() / ".cache" / "gpty" / "debug.log" if value in ("1", "true", "yes")
                     else Path(value).expanduser())
    return _path


def enabled() -> bool:
    return _target() is not None


def log(what: str, **fields: object) -> None:
    path = _target()
    if path is None:
        return
    detail = " ".join(f"{key}={value!r}" for key, value in fields.items())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 1000) % 1000:03d} {what} {detail}\n")
    except OSError:
        pass  # a trace must never take the app down


def name(widget: object) -> str:
    """A widget as ``Type#id``, without any of its content."""
    if widget is None:
        return "none"
    ident = getattr(widget, "id", None)
    return f"{type(widget).__name__}#{ident}" if ident else type(widget).__name__
