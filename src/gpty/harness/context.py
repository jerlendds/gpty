from __future__ import annotations

from dataclasses import dataclass

from gpty.harness.state import INSTRUCTIONS_KEY, Event, EventKind, HarnessState


@dataclass(frozen=True, slots=True)
class ContextConfig:
    max_chars: int = 24_000
    reserve_chars: int = 4_000
    compact_at_ratio: float = 0.82
    # Ceiling on the share of the budget the pinned instructions may take, so a
    # small budget cannot evict the task itself.
    instructions_max_ratio: float = 0.5

    @property
    def usable_chars(self) -> int:
        return max(1, self.max_chars - self.reserve_chars)


@dataclass(frozen=True, slots=True)
class Context:
    system: str
    body: str

    def render(self) -> str:
        body = f"<context>\n{self.body}\n</context>"
        return f"{self.system}\n\n{body}" if self.system else body


class ContextBuilder:
    """
    Creates a model request from harness state.

    Context is disposable. HarnessState is authoritative.

    The session contract is not repeated here: it is prefixed to the first user
    event and pinned, so it is sent once and stays addressable as state. A
    caller wanting a per-request preamble anyway can pass ``system``.
    """

    def __init__(
        self,
        config: ContextConfig | None = None,
        *,
        system: str | None = None,
    ) -> None:
        self.config = config or ContextConfig()
        self.system = system

    def build(self, state: HarnessState) -> Context:
        events = state.ancestry()
        body = self._bounded_render(events)
        return Context(
            system=self.system or "",
            body=body,
        )

    def build_delta(self, state: HarnessState, since_id: str) -> Context | None:
        """Render only the events after ``since_id`` the upstream lacks.

        The model's own replies and tool calls are skipped: it wrote them, so
        its conversation already contains them.

        Returns None when ``since_id`` is no longer on the active branch, which
        means the caller's upstream conversation no longer matches this state
        and must be re-anchored with a full context.
        """
        events = state.ancestry()
        index = next(
            (position for position, event in enumerate(events) if event.id == since_id),
            None,
        )
        if index is None:
            return None

        # Instructions were sent with the anchor; repeating them would undo the
        # saving this exists for.
        unseen = [
            event
            for event in events[index + 1 :]
            if event.kind not in (EventKind.MODEL, EventKind.TOOL_CALL)
        ]
        body = self._bounded_render(unseen, pin_instructions=False)
        return Context(system="", body=body)

    def needs_compaction(self, state: HarnessState) -> bool:
        rendered = "\n".join(self._render_event(event) for event in state.ancestry())
        threshold = int(self.config.usable_chars * self.config.compact_at_ratio)
        return len(rendered) >= threshold

    def compact_locally(self, state: HarnessState) -> bool:
        """
        Deterministic fallback compaction.

        Returns True only when the branch was actually rewritten, so callers can
        tell "nothing to compact" apart from "history changed under you".

        This deliberately does not ask the model to become the owner of memory.
        A production harness can replace this with a bounded summarization job
        whose result is still stored as an explicit COMPACTION event.
        """
        events = state.ancestry()
        if len(events) < 8:
            return False

        keep = events[-6:]
        older = events[:-6]
        # The session instructions survive compaction; without them the model
        # loses the response contract mid-run.
        pinned = [event for event in older if event.metadata.get(INSTRUCTIONS_KEY)]
        removed = [event for event in older if not event.metadata.get(INSTRUCTIONS_KEY)]
        if not removed:
            return False

        counts: dict[str, int] = {}
        for event in removed:
            counts[event.kind.value] = counts.get(event.kind.value, 0) + 1

        summary = (
            "Earlier context compacted by harness.\n"
            f"events_removed={len(removed)}\n"
            + "\n".join(f"{kind}={count}" for kind, count in sorted(counts.items()))
        )

        first_kept = keep[0]
        compaction = state.append(
            EventKind.COMPACTION,
            summary,
            metadata={
                "removed_event_ids": [event.id for event in removed],
                "resume_at": first_kept.id,
            },
        )

        # Relink pinned instructions -> compaction -> retained suffix. The
        # dropped events keep their ids and stay addressable for other branches.
        parent = events[0].parent_id
        for event in (*pinned, compaction, *keep):
            state.events[event.id] = Event(
                id=event.id,
                parent_id=parent,
                branch_id=event.branch_id,
                kind=event.kind,
                content=event.content,
                created_at=event.created_at,
                metadata=event.metadata,
            )
            parent = event.id

        state.active_branch.head_id = keep[-1].id
        return True

    def _bounded_render(
        self, events: list[Event], *, pin_instructions: bool = True
    ) -> str:
        budget = self.config.usable_chars
        if pin_instructions:
            pinned = [event for event in events if event.metadata.get(INSTRUCTIONS_KEY)]
            recent = [
                event for event in events if not event.metadata.get(INSTRUCTIONS_KEY)
            ]
        else:
            pinned, recent = [], events

        head, used = self._render_pinned(pinned, budget)

        tail: list[str] = []
        for event in reversed(recent):
            chunk = self._render_event(event)
            cost = len(chunk) + 2

            if cost > budget - used and not tail and not head:
                tail.append("[truncated-event]\n" + chunk[-budget:])
                break

            if used + cost > budget:
                break

            tail.append(chunk)
            used += cost

        tail.reverse()
        return "\n\n".join(head + tail)

    def _render_pinned(self, pinned: list[Event], budget: int) -> tuple[list[str], int]:
        """Always-included prefix, capped so the task itself cannot be evicted."""
        allowance = max(1, int(budget * self.config.instructions_max_ratio))
        rendered: list[str] = []
        used = 0

        for event in pinned:
            chunk = self._render_event(event)
            remaining = allowance - used
            if remaining <= 0:
                break
            if len(chunk) + 2 > remaining:
                rendered.append("[truncated-instructions]\n" + chunk[:remaining])
                used = allowance
                break
            rendered.append(chunk)
            used += len(chunk) + 2

        return rendered, used

    @staticmethod
    def _render_event(event: Event) -> str:
        role = {
            EventKind.USER: "user",
            EventKind.MODEL: "assistant",
            EventKind.TOOL_CALL: "tool-call",
            EventKind.TOOL_RESULT: "tool-result",
            EventKind.SYSTEM: "system",
            EventKind.COMPACTION: "compaction",
            EventKind.ERROR: "error",
        }[event.kind]

        return f"[{role} id={event.id}]\n{event.content}"
