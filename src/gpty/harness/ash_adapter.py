"""Bridge between the harness engine and the ash daemon's generic adapter protocol.

ash (https://github.com/.../ash, see ash/daemon/src/engine.rs and events.rs)
spawns whatever ``command``/``args`` an adapters.toml entry names as an
ordinary interactive process attached to a PTY -- it does not know this is
gpty, and gpty does not link against ash. The only contract is:

* ash always creates one JSONL file per session and exports its path as the
  ``ASH_EVENT_FILE`` environment variable, along with ``ASH_SESSION_ID``.
* an adapter with no ``state_command`` configured is expected to append
  newline-delimited JSON objects to that file itself, of the shape
  ``{"kind": <str>, "data": <value>}``; ash tails the file and republishes
  each record as one of its own session events (kind + data pass straight
  through). A first line shaped ``{"protocol": 1, "type": "hello", ...}``
  is reported as adapter capabilities.
* ash prefixes a user's very first message in a session with a
  ``[ASH_BIND:<id>; session metadata only]`` line, used by adapters that
  bind to another provider's own transcript file on disk (codex, claude).
  gpty reports its own state directly and has no use for that marker, so it
  is stripped before the harness ever sees it.

This module owns both halves of that contract for gpty: emitting the event
stream (:class:`AshEventSink`) and stripping the marker (:func:`strip_bind_marker`).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from gpty.harness.state import PROMPT_OFFSET_KEY, Event, EventKind

_BIND_MARKER = re.compile(r"^\[ASH_BIND:[^\]\n]*; session metadata only\]\n?")

# Mirrors ash/daemon/src/events.rs::tool_kind, so gpty's tool calls render
# with the same event kinds (file_read/file_edit/shell_exec/question) that
# ash's own codex/claude normalization already produces, instead of a single
# generic bucket the panel has no special rendering for.
_READ_TOOLS = frozenset({"read", "read_file", "view", "glob", "grep"})
_SHELL_TOOLS = frozenset({"bash", "shell", "exec_command", "shell_command"})

CAPABILITIES = ("message", "thinking", "tool_call", "tool_result", "status", "error")


def tool_kind(name: str) -> str:
    lowered = name.lower()
    if "askuser" in lowered or "request_user_input" in lowered:
        return "question"
    if lowered in _READ_TOOLS:
        return "file_read"
    if "edit" in lowered or "patch" in lowered or lowered == "write":
        return "file_edit"
    if lowered in _SHELL_TOOLS:
        return "shell_exec"
    return "tool_call"


def strip_bind_marker(text: str) -> str:
    """Drop a leading ash session-binding line, if present. See module docstring."""
    return _BIND_MARKER.sub("", text, count=1)


class AshEventSink:
    """Appends harness :class:`Event` objects to ash's per-session event file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._file = self.path.open("a", encoding="utf-8")
        self._write(
            {
                "protocol": 1,
                "type": "hello",
                "agent": "gpty",
                "capabilities": list(CAPABILITIES),
            }
        )

    @classmethod
    def open(cls, path: str | Path | None) -> "AshEventSink | None":
        """Best-effort constructor: a broken sink must never take gpty down with it."""
        if not path:
            return None
        try:
            return cls(Path(path))
        except OSError as exc:
            print(
                f"gpty: could not open ASH_EVENT_FILE ({exc}); continuing without it",
                file=sys.stderr,
            )
            return None

    def _write(self, record: dict) -> None:
        try:
            self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._file.flush()
        except OSError:
            pass

    def status(self, state: str) -> None:
        self._write({"kind": "status", "data": {"state": state}})

    def handle(self, event: Event) -> None:
        kind, data = self._normalize(event)
        if kind is not None:
            self._write({"kind": kind, "data": data})

    def close(self) -> None:
        try:
            self._file.close()
        except OSError:
            pass

    @staticmethod
    def _normalize(event: Event) -> tuple[str | None, dict]:
        # The session contract rides on the first user event; show the task,
        # not the whole contract, matching the TUI's own event-log rendering.
        content = event.content
        offset = event.metadata.get(PROMPT_OFFSET_KEY)
        if isinstance(offset, int) and 0 < offset <= len(content):
            content = content[offset:].lstrip("\n")

        if event.kind is EventKind.USER:
            return "message", {"role": "user", "text": content}
        if event.kind is EventKind.MODEL:
            return "message", {"role": "assistant", "text": content}

        if event.kind is EventKind.TOOL_CALL:
            try:
                call = json.loads(event.content)
            except ValueError:
                call = {}
            name = call.get("name") or event.metadata.get("tool") or "tool"
            return tool_kind(name), {
                "name": name,
                "call_id": event.id,
                "input": call.get("arguments"),
            }

        if event.kind is EventKind.TOOL_RESULT:
            try:
                output = json.loads(event.content)
            except ValueError:
                output = event.content
            is_error = isinstance(output, dict) and "error" in output
            return "tool_result", {
                "call_id": event.metadata.get("call_id"),
                "output": output,
                "is_error": is_error,
            }

        if event.kind is EventKind.ERROR:
            return "error", {"text": content}

        # SYSTEM/COMPACTION are harness-internal bookkeeping the panel has no
        # dedicated rendering for; preserve them in the raw journal without
        # asking it to render them, same as codex/claude's own internal
        # records that fall through to provider_extension in ash's normalize.
        return "provider_extension", {"kind": event.kind.value, "text": content}
