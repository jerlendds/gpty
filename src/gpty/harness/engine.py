from __future__ import annotations

import asyncio
import itertools
import json
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from gpty.attachments import LocalDocument
from gpty.chatgpt import RateLimitError
from gpty.harness.context import ContextBuilder, ContextConfig
from gpty.harness.model import ModelService
from gpty.harness.protocol import (
    MODEL_RESPONSE_CONTRACT,
    Done,
    ProtocolError,
    TextOutput,
    ToolCall,
    parse_model_response,
)
from gpty.harness.state import (
    FILES_KEY,
    INSTRUCTIONS_KEY,
    PROMPT_OFFSET_KEY,
    Event,
    EventKind,
    HarnessState,
)
from gpty.harness.tools import ToolRegistry, render_tool_result


def load_instructions(path: Path | None = None) -> str:
    """Read the session instructions; no path means no instructions to prefix."""
    if path is None:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise TypeError("no system prompt found at specified path")


@dataclass(frozen=True, slots=True)
class HarnessConfig:
    # None: run until the model answers, yields, or the run is cancelled.
    max_steps: int | None = None
    # Stop a run after this many unparseable model responses in a row.
    max_protocol_errors: int = 5
    max_retries: int = 3
    retry_base_seconds: float = 0.35
    retry_max_seconds: float = 4.0
    context: ContextConfig = ContextConfig()
    # Optional session instructions, separate from the JSON response contract.
    instructions_path: Path | None = None
    inference_interval_seconds: float = 0.0


class Harness:
    """
    Agent orchestration boundary.

    The model is one stateless transition proposal:
        bounded text context -> small structured response

    Everything durable or effectful remains here.
    """

    def __init__(
        self,
        model: ModelService,
        tools: ToolRegistry,
        *,
        config: HarnessConfig | None = None,
        state: HarnessState | None = None,
        instructions: str | None = None,
    ) -> None:
        self.model = model
        self.tools = tools
        self.config = config or HarnessConfig()
        self.state = state or HarnessState.empty()
        self.instructions = (
            load_instructions(self.config.instructions_path)
            if instructions is None
            else instructions.strip()
        )
        # Session instructions are stored separately from the response format.
        self.context = ContextBuilder(self.config.context)

        self._run_lock = asyncio.Lock()
        self._cancel_event = asyncio.Event()
        self._next_inference_at = 0.0
        self.on_event: Callable[[Event], None] | None = None

        # A model that keeps its own conversation is sent only what is new since
        # the last step; these track what it has already been told.
        self._anchor_event_id: str | None = None
        self._anchor_branch_id: str | None = None

    @property
    def running(self) -> bool:
        return self._run_lock.locked()

    def cancel(self) -> None:
        self._cancel_event.set()

    def fork(self, name: str | None = None) -> str:
        return self.state.fork(name).id

    def switch_branch(self, branch_id: str) -> None:
        if self.running:
            raise RuntimeError("cannot switch branch during active run")
        self.state.switch_branch(branch_id)

    @property
    def continues_conversation(self) -> bool:
        """Whether the backend keeps a conversation the harness can extend."""
        return bool(getattr(self.model, "continues_conversation", False)) and callable(
            getattr(self.model, "reset_conversation", None)
        )

    def reset_conversation(self) -> None:
        """Drop the upstream thread; the next request re-sends full context."""
        self._anchor_event_id = None
        self._anchor_branch_id = None
        reset = getattr(self.model, "reset_conversation", None)
        if callable(reset):
            reset()

    async def submit(
        self, text: str, *, documents: tuple[LocalDocument, ...] = (),
        image_markers: tuple[str, ...] = (),
    ) -> None:
        if not text.strip():
            return

        first_inference = self.model.infer
        if documents or image_markers:
            attach = getattr(self.model, "infer_with_attachments", None)
            if not callable(attach):
                raise ValueError("This backend does not support attachments")
            first_inference = partial(attach, documents=documents, image_markers=image_markers)

        async with self._run_lock:
            self._cancel_event.clear()
            self._append_user(text.rstrip())

            limit = self.config.max_steps
            steps = itertools.count() if limit is None else range(limit)
            protocol_errors = 0
            for step in steps:
                if self._cancel_event.is_set():
                    self._append(
                        EventKind.SYSTEM,
                        "run cancelled by harness",
                        metadata={"step": step},
                    )
                    return

                # A live thread is only sent deltas, so the size of the full
                # history does not matter until it has to be re-sent.
                if (
                    not self._thread_is_current()
                    and self.context.needs_compaction(self.state)
                    and self.context.compact_locally(self.state)
                ):
                    # Only a compaction that actually rewrote the branch
                    # invalidates the thread; "too small to compact" must not
                    # abandon a perfectly good conversation.
                    self.reset_conversation()

                infer = first_inference if step == 0 else self.model.infer
                raw = await self._infer_with_retry(step=step, infer=infer)

                files = list(getattr(self.model, "reply_files", None) or ())
                produced = {FILES_KEY: files} if files else {}

                try:
                    response = parse_model_response(raw)
                except ProtocolError as exc:
                    if files:
                        # Image tools answer with a file and no protocol text.
                        # That is the answer; asking again would repeat the work.
                        self._append(
                            EventKind.MODEL,
                            raw.strip() or "Generated a file.",
                            metadata=produced,
                        )
                        return
                    self._append(
                        EventKind.ERROR,
                        str(exc),
                        metadata={
                            "protocol": True,
                            "raw": raw[-4_000:],
                            "step": step,
                        },
                    )
                    protocol_errors += 1
                    if protocol_errors >= self.config.max_protocol_errors:
                        self._append(
                            EventKind.ERROR,
                            f"stopped after {protocol_errors} invalid model "
                            "responses in a row",
                            metadata={"protocol_limit": True, "step": step},
                        )
                        return
                    continue

                protocol_errors = 0

                if isinstance(response, TextOutput):
                    self._append(
                        EventKind.MODEL, response.content, metadata=produced
                    )
                    return

                if isinstance(response, Done) and files:
                    self._append(
                        EventKind.MODEL, "Generated a file.", metadata=produced
                    )
                    return

                if isinstance(response, Done):
                    self._append(
                        EventKind.SYSTEM,
                        "model yielded control",
                        metadata={"step": step},
                    )
                    return

                if isinstance(response, ToolCall):
                    call = self._append(
                        EventKind.TOOL_CALL,
                        json.dumps(
                            {
                                "name": response.name,
                                "arguments": response.arguments,
                            },
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        metadata={"tool": response.name, "step": step, **produced},
                    )

                    result = await self.tools.execute(
                        response.name,
                        response.arguments or {},
                    )

                    self._append(
                        EventKind.TOOL_RESULT,
                        render_tool_result(result),
                        metadata={
                            "tool": response.name,
                            "call_id": call.id,
                            "step": step,
                        },
                    )
                    continue

                raise AssertionError(f"unhandled response: {response!r}")

            self._append(
                EventKind.ERROR,
                f"step limit reached ({self.config.max_steps})",
                metadata={"step_limit": True},
            )

    def _append_user(self, text: str) -> Event:
        """The first message of a session carries SYSTEM.md above the task."""
        if self.instructions_sent:
            return self._append(EventKind.USER, text)
        if not self.instructions:
            return self._append(EventKind.USER, text)
        prefix = f"{self.instructions}\n\n"
        return self._append(
            EventKind.USER,
            prefix + text,
            metadata={INSTRUCTIONS_KEY: True, PROMPT_OFFSET_KEY: len(prefix)},
        )

    @property
    def instructions_sent(self) -> bool:
        return any(
            event.metadata.get(INSTRUCTIONS_KEY) for event in self.state.ancestry()
        )

    def _model_request(self) -> str:
        """Full context when re-anchoring, otherwise only what is new."""
        if self._thread_is_current():
            delta = self.context.build_delta(self.state, self._anchor_event_id)
            if delta is not None:
                return f"<new-events>\n{delta.body}\n</new-events>\n"

        if self.continues_conversation and self._anchor_event_id is not None:
            # The open thread no longer matches this branch.
            self.reset_conversation()

        context = self.context.build(self.state)
        manifest = self.tools.prompt_manifest()

        return (
            f"{context.render()}\n\n<available-tools>\n{manifest}\n</available-tools>\n"
        )

    def _thread_is_current(self) -> bool:
        """Whether the upstream thread holds this branch up to the anchor."""
        return (
            self.continues_conversation
            and self._anchor_event_id is not None
            and self._anchor_branch_id == self.state.active_branch_id
        )

    async def _infer_with_retry(
        self, *, step: int, infer: Callable[[str], Awaitable[str]],
    ) -> str:
        attempt = 0
        clock = asyncio.get_running_loop().time
        interval = self.config.inference_interval_seconds

        while True:
            if self._cancel_event.is_set():
                raise asyncio.CancelledError

            delay = self._next_inference_at - clock()
            if delay > 0:
                try:
                    await asyncio.wait_for(self._cancel_event.wait(), timeout=delay)
                except TimeoutError:
                    if self._cancel_event.is_set():
                        raise asyncio.CancelledError
                else:
                    raise asyncio.CancelledError

            # Rebuilt per attempt: a failure drops the thread, so a retry must
            # carry full context rather than the delta that failed.
            head = self.state.active_branch.head_id
            branch_id = self.state.active_branch_id
            prompt = f"{self._model_request()}\n{MODEL_RESPONSE_CONTRACT}"

            try:
                reply = await infer(prompt)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                attempt += 1
                retryable = attempt <= self.config.max_retries
                # Delivery was uncertain, so the next attempt cannot be a delta.
                self.reset_conversation()

                delay = interval
                if retryable:
                    exponential = self.config.retry_base_seconds * (2 ** (attempt - 1))
                    jitter = random.uniform(0.8, 1.2)
                    backoff = min(self.config.retry_max_seconds, exponential * jitter)
                    delay = max(delay, backoff)
                if isinstance(exc, RateLimitError) and exc.retry_after is not None:
                    delay = max(delay, exc.retry_after)
                self._next_inference_at = clock() + delay

                self._append(
                    EventKind.ERROR,
                    f"model inference failed: {type(exc).__name__}: {exc}",
                    metadata={
                        "step": step,
                        "attempt": attempt,
                        "retryable": retryable,
                    },
                )

                if not retryable:
                    raise
            else:
                self._next_inference_at = clock() + interval
                # Delivered: the thread now holds everything up to ``head``.
                self._anchor_event_id = head
                self._anchor_branch_id = branch_id
                return reply

    def _append(
        self,
        kind: EventKind,
        content: str,
        *,
        metadata: dict[str, object] | None = None,
    ) -> Event:
        event = self.state.append(kind, content, metadata=metadata)
        if self.on_event is not None:
            self.on_event(event)
        return event
