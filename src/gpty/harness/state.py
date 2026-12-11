from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

# Event.metadata flag marking the message that carries session instructions.
# It is prefixed once and then pinned against compaction and context trimming.
INSTRUCTIONS_KEY = "instructions"
# Offset of the user's own text within such an event, so the rendered log can
# show the task rather than the whole contract.
PROMPT_OFFSET_KEY = "prompt_offset"
# Files the model produced with this event: [{"source": str, "path": str | None}].
FILES_KEY = "files"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def utcnow() -> datetime:
    return datetime.now(UTC)


class EventKind(StrEnum):
    USER = "user"
    MODEL = "model"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    SYSTEM = "system"
    COMPACTION = "compaction"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Event:
    id: str
    parent_id: str | None
    branch_id: str
    kind: EventKind
    content: str
    created_at: datetime = field(default_factory=utcnow)
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class Branch:
    id: str
    name: str
    head_id: str | None
    parent_branch_id: str | None = None
    created_at: datetime = field(default_factory=utcnow)


@dataclass(slots=True)
class HarnessState:
    """
    Persistent logical state.

    The rendered chat/event log is a projection of this object. It is never
    read back from the TUI to reconstruct agent state.
    """

    events: dict[str, Event] = field(default_factory=dict)
    branches: dict[str, Branch] = field(default_factory=dict)
    active_branch_id: str = ""

    @classmethod
    def empty(cls) -> "HarnessState":
        branch = Branch(
            id=new_id("branch"),
            name="main",
            head_id=None,
        )
        return cls(
            branches={branch.id: branch},
            active_branch_id=branch.id,
        )

    @property
    def active_branch(self) -> Branch:
        return self.branches[self.active_branch_id]

    def append(
        self,
        kind: EventKind,
        content: str,
        *,
        metadata: dict[str, object] | None = None,
    ) -> Event:
        branch = self.active_branch
        event = Event(
            id=new_id("event"),
            parent_id=branch.head_id,
            branch_id=branch.id,
            kind=kind,
            content=content,
            metadata=metadata or {},
        )
        self.events[event.id] = event
        branch.head_id = event.id
        return event

    def ancestry(self, head_id: str | None = None) -> list[Event]:
        current = head_id if head_id is not None else self.active_branch.head_id
        chain: list[Event] = []

        seen: set[str] = set()
        while current is not None:
            if current in seen:
                raise RuntimeError(f"event graph cycle detected at {current}")
            seen.add(current)

            event = self.events[current]
            chain.append(event)
            current = event.parent_id

        chain.reverse()
        return chain

    def fork(self, name: str | None = None) -> Branch:
        source = self.active_branch
        branch = Branch(
            id=new_id("branch"),
            name=name or f"{source.name}-fork",
            head_id=source.head_id,
            parent_branch_id=source.id,
        )
        self.branches[branch.id] = branch
        self.active_branch_id = branch.id
        return branch

    def new_chat(self) -> Branch:
        """Start an empty branch; an active branch that is still empty is reused."""
        if self.active_branch.head_id is None:
            return self.active_branch
        taken = {branch.name for branch in self.branches.values()}
        number = 2
        while f"chat {number}" in taken:
            number += 1
        branch = Branch(id=new_id("branch"), name=f"chat {number}", head_id=None)
        self.branches[branch.id] = branch
        self.active_branch_id = branch.id
        return branch

    def switch_branch(self, branch_id: str) -> None:
        if branch_id not in self.branches:
            raise KeyError(branch_id)
        self.active_branch_id = branch_id

    def reset_branch_head(self, event_id: str | None) -> None:
        if event_id is not None and event_id not in self.events:
            raise KeyError(event_id)
        self.active_branch.head_id = event_id

    def to_dict(self) -> dict:
        """JSON-safe snapshot. See :func:`save_state`/:func:`load_state`."""
        return {
            "version": 1,
            "active_branch_id": self.active_branch_id,
            "branches": [
                {
                    "id": branch.id,
                    "name": branch.name,
                    "head_id": branch.head_id,
                    "parent_branch_id": branch.parent_branch_id,
                    "created_at": branch.created_at.isoformat(),
                }
                for branch in self.branches.values()
            ],
            "events": [
                {
                    "id": event.id,
                    "parent_id": event.parent_id,
                    "branch_id": event.branch_id,
                    "kind": event.kind.value,
                    "content": event.content,
                    "created_at": event.created_at.isoformat(),
                    "metadata": event.metadata,
                }
                for event in self.events.values()
            ],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "HarnessState":
        branches = {
            raw["id"]: Branch(
                id=raw["id"],
                name=raw["name"],
                head_id=raw.get("head_id"),
                parent_branch_id=raw.get("parent_branch_id"),
                created_at=datetime.fromisoformat(raw["created_at"]),
            )
            for raw in data["branches"]
        }
        events = {
            raw["id"]: Event(
                id=raw["id"],
                parent_id=raw.get("parent_id"),
                branch_id=raw["branch_id"],
                kind=EventKind(raw["kind"]),
                content=raw["content"],
                created_at=datetime.fromisoformat(raw["created_at"]),
                metadata=raw.get("metadata") or {},
            )
            for raw in data["events"]
        }
        active_branch_id = data["active_branch_id"]
        if active_branch_id not in branches:
            raise ValueError("active_branch_id is not one of the saved branches")
        return cls(events=events, branches=branches, active_branch_id=active_branch_id)


def save_state(state: HarnessState, path: Path) -> None:
    """Atomically persist ``state`` as JSON; a crash mid-write leaves the old file intact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(
        json.dumps(state.to_dict(), ensure_ascii=False), encoding="utf-8"
    )
    os.replace(tmp, path)


def load_state(path: Path) -> HarnessState | None:
    """Best-effort restore. Missing, unreadable, or invalid state is not fatal
    -- callers fall back to :meth:`HarnessState.empty`, which is always safe:
    losing history is recoverable, corrupting a session on a bad load is not."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
        data = json.loads(raw)
        return HarnessState.from_dict(data)
    except (OSError, ValueError, KeyError):
        return None
