"""Read saved conversations back out of the private archive.

Only files the archive itself wrote, at ``<model>/<conversation>/<stamp>-*``, are
ever opened. Credentials live at the archive root and are never touched.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from gpty.transcript import message_entry

SAVE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d\.\d+Z)-response\.json$")
EVENT = re.compile(
    r"^\[(user|assistant|tool-call|tool-result|system|compaction|error) id=event_\w+\]\n",
    re.MULTILINE,
)
TITLE = re.compile(r'^  "title": ("(?:[^"\\]|\\.)+")', re.MULTILINE)
REPLY = re.compile(r"\n\n\[(?:assistant|Thinking|Progress|Tool)[^\]\n]*\]\n")
HEAD_BYTES = 64 * 1024


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    model: str
    updated: datetime
    saves: tuple[Path, ...]  # oldest first


@dataclass(frozen=True)
class Turn:
    role: str  # user, assistant, tool, trace
    label: str
    text: str


def _stamp(path: Path) -> str:
    match = SAVE.match(path.name)
    return match[1] if match else ""


def _log(save: Path) -> Path:
    return save.with_name(f"{_stamp(save)}-log.txt")


def _instructions() -> str:
    from gpty.harness.prompts import SYSTEM_PROMPT  # app imports this module

    return SYSTEM_PROMPT.strip()


def _harness_turns(prompt: str) -> list[Turn] | None:
    """Unpack a prompt the harness composed, or None for an ordinary message."""
    opening = re.match(r"<(context|new-events)>\n", prompt)
    if opening is None:
        return None
    body = prompt[opening.end():].split(f"\n</{opening[1]}>", 1)[0]
    parts = EVENT.split(body)
    # A delta repeats what the model itself just said; only the rest is news.
    repeated = {"assistant", "tool-call"} if opening[1] == "new-events" else set()
    turns = []
    for kind, text in zip(parts[1::2], parts[2::2], strict=True):
        if kind in repeated:
            continue
        text = text.strip()
        if kind == "user":
            text = text.removeprefix(_instructions()).strip()
        role = {"user": "user", "assistant": "assistant"}.get(kind, "tool")
        turns.append(Turn(role, kind.replace("-", " "), text))
    return turns


def _harness_reply(text: str) -> Turn | None:
    from gpty.harness.protocol import Done, ProtocolError, TextOutput, parse_model_response

    try:
        reply = parse_model_response(text)
    except ProtocolError:
        return Turn("assistant", "assistant", text)
    if isinstance(reply, Done):
        return None
    if isinstance(reply, TextOutput):
        return Turn("assistant", "assistant", reply.content)
    arguments = json.dumps(reply.arguments, ensure_ascii=False)
    return Turn("tool", f"tool call · {reply.name}", arguments)


def _sent_prompt(save: Path, entries: list[dict]) -> str | None:
    """The message that produced a save. The archive keeps it only in the log."""
    try:
        parts = _log(save).read_text(encoding="utf-8").split("\n", 4)
    except (OSError, UnicodeDecodeError):
        return None
    if len(parts) < 5 or not parts[4].startswith("[user]\n"):
        return None
    body = parts[4].removeprefix("[user]\n")
    replies = "\n".join(f"[{entry['label']}]\n{entry['text']}\n" for entry in entries)
    if replies and body.endswith("\n\n" + replies):
        return body[: -len(replies) - 2]
    reply = REPLY.search(body)
    return (body[: reply.start()] if reply else body).strip("\n")


def _entries(messages: list) -> list[dict]:
    return [entry for message in messages if (entry := message_entry(message))]


def _turn(entry: dict) -> Turn:
    role = entry["label"] if entry["label"] in ("user", "assistant") else "trace"
    return Turn(role, entry["label"], entry["text"])


def _active_branch(payload: dict) -> list:
    mapping, messages, seen = payload["mapping"], [], set()
    node_id = payload.get("current_node")
    while node_id and node_id not in seen and isinstance(mapping.get(node_id), dict):
        seen.add(node_id)
        messages.append(mapping[node_id].get("message"))
        node_id = mapping[node_id].get("parent")
    return messages[::-1]


def read(conversation: Conversation) -> list[Turn]:
    """Every turn we hold: the newest full snapshot plus whatever was sent since."""
    turns: list[Turn] = []
    for save in conversation.saves:
        try:
            payload = json.loads(save.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        if isinstance(payload.get("mapping"), dict):
            turns, harness = [], False
            for entry in _entries(_active_branch(payload)):
                turn = _turn(entry)
                unpacked = _harness_turns(turn.text) if turn.role == "user" else None
                if turn.role == "user":
                    harness = unpacked is not None
                if unpacked is not None:
                    turns += unpacked
                elif harness and turn.role == "assistant":
                    if reply := _harness_reply(turn.text):
                        turns.append(reply)
                else:
                    turns.append(turn)
            continue

        messages = payload.get("messages")
        entries = _entries(messages if isinstance(messages, list) else [])
        prompt = _sent_prompt(save, entries)
        unpacked = _harness_turns(prompt) if prompt else None
        if unpacked is not None:
            turns += unpacked
        elif prompt:
            turns.append(Turn("user", "user", prompt))
        for entry in entries:
            turn = _turn(entry)
            if turn.role == "user" and prompt is not None:
                continue  # the server echoing the prompt back
            if unpacked is not None and turn.role == "assistant":
                if reply := _harness_reply(turn.text):
                    turns.append(reply)
            else:
                turns.append(turn)
    return turns


def _head(path: Path) -> str:
    try:
        with path.open("rb") as file:
            return file.read(HEAD_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""


def _title(saves: list[Path]) -> str:
    for save in reversed(saves):
        # Listing must stay quick, so look for a title without parsing the file.
        if match := TITLE.search(_head(save)[:4096]):
            return json.loads(match[1])
    parts = _head(_log(saves[0])).split("\n", 4)
    if len(parts) < 5 or not parts[4].startswith("[user]\n"):
        return "Untitled"
    prompt = REPLY.split(parts[4].removeprefix("[user]\n"), maxsplit=1)[0]
    if (unpacked := _harness_turns(prompt)) is not None:
        prompt = next((turn.text for turn in unpacked if turn.role == "user"), "")
        if len(prompt) > 1500:
            # Session instructions precede the task, which is what was asked.
            prompt = prompt.rsplit("\n\n", 1)[-1]
    return " ".join(prompt.split())[:120] or "Untitled"


def conversations(root: Path) -> list[Conversation]:
    """Archived conversations, most recently updated first."""
    found: dict[str, list[Path]] = {}
    try:
        paths = list(root.glob("*/*/*-response.json"))
    except OSError:
        return []
    for path in paths:
        if _stamp(path) and not path.is_symlink() and not path.parent.is_symlink():
            # One conversation can span models, hence directories.
            found.setdefault(path.parent.name, []).append(path)
    result = []
    for name, saves in found.items():
        saves.sort(key=_stamp)
        updated = datetime.strptime(_stamp(saves[-1]), "%Y-%m-%dT%H-%M-%S.%fZ")
        result.append(Conversation(
            id=name, title=_title(saves), model=saves[-1].parent.parent.name,
            updated=updated.replace(tzinfo=UTC), saves=tuple(saves),
        ))
    return sorted(result, key=lambda conversation: conversation.updated, reverse=True)


def when(moment: datetime, now: datetime | None = None) -> str:
    moment = moment.astimezone()
    now = (now or datetime.now(UTC)).astimezone()
    days = (now.date() - moment.date()).days
    if days == 0:
        return f"{moment:%H:%M}"
    if days == 1:
        return "yesterday"
    return f"{moment:%b} {moment.day}" + ("" if moment.year == now.year else f" {moment.year}")
