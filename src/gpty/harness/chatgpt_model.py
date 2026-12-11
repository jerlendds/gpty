"""Adapter: the local ChatGPT web client as a harness backend.

Every provider quirk lives here. The harness core only sees
``ModelService.infer(prompt) -> str``.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "gpt-5-6-thinking"

# src/chatgpt.py rewrites "[!!path]" into an image upload. Harness prompts carry
# arbitrary file content and tool output, so the marker is disarmed on the way
# out with a zero-width space that keeps the text visually identical.
_IMAGE_MARKER = re.compile(r"\[(?=!!)")


def _disarm_attachment_markers(text: str) -> str:
    return _IMAGE_MARKER.sub("[​", text)


class ChatGPTModel:
    """
    One harness run -> one ChatGPT conversation; one inference step -> one turn.

    A conversation is opened on the first step and reused for every following
    step of that run, so a task and its tool calls stay in a single thread. The
    harness sends only what is new each step; the server already holds the rest.

    :meth:`reset_conversation` ends the current thread, and the next step opens
    a new one. The harness calls it whenever its own history stops matching the
    server's -- a branch switch, a compaction, or a failed turn whose delivery
    is unknown -- because from then on a delta would be read against the wrong
    history.

    ``per_step_conversation=True`` restores a fresh thread per step. It costs a
    challenge mint and a new conversation record per tool call, and every step
    resends the whole context, so it is only useful for debugging one step in
    isolation.
    """

    def __init__(
        self,
        client: Any,
        *,
        owns_client: bool = True,
    ) -> None:
        self.client = client
        self.owns_client = owns_client
        self.conversation_id: str | None = None
        self.turns = 0
        # Files produced by the latest reply; see ChatGPTClient.reply_files.
        self.reply_files: list[dict] = []
        # Given the raw reply so far as it streams in, from a worker thread.
        self.on_text: Callable[[str], None] | None = None
        self.per_step_conversation = False
        self._lock = asyncio.Lock()

    @property
    def continues_conversation(self) -> bool:
        """The server keeps the thread, so the harness need only send what is new."""
        return not self.per_step_conversation

    def reset_conversation(self) -> None:
        """Start a new upstream conversation on the next step."""
        self.client.new()
        self.conversation_id = None
        self.turns = 0

    @property
    def thinking(self) -> str:
        return getattr(self.client, "thinking", "unknown")

    def set_thinking(self, level: str) -> str:
        """Change the slider level; Instant and Pro also change the model slug."""
        return self.client.set_thinking(level)

    @property
    def description(self) -> str:
        mode = f"1 chat · {self.turns} turn{'' if self.turns == 1 else 's'}"
        return f"chatgpt · {self.client.model} · {self.thinking} · {mode}"

    async def infer(self, prompt: str) -> str:
        # ChatGPTClient is synchronous and single-turn; serialize the blocking
        # send so concurrent branches cannot interleave one client's per-turn
        # tokens and parent-message bookkeeping.
        async with self._lock:
            return await asyncio.to_thread(self._send, prompt)

    async def infer_with_attachments(self, prompt: str, *, documents, image_markers) -> str:
        async with self._lock:
            return await asyncio.to_thread(self._send, prompt, documents, image_markers)

    def _send(self, prompt: str, documents=(), image_markers=()) -> str:
        # big_paste=False: the harness prompt carries the protocol contract and
        # must stay inline, however long it grows. ContextBuilder bounds it.
        if self.per_step_conversation:
            self.reset_conversation()
        prompt = _disarm_attachment_markers(prompt)
        if image_markers:
            prompt += "\n" + " ".join(image_markers)
        self.reply_files = []
        kwargs = {"documents": documents} if documents else {}
        if self.on_text is not None:
            kwargs["on_text"] = self.on_text
        try:
            text = self.client.send(prompt, self.conversation_id, big_paste=False, **kwargs)
        except Exception:
            # Delivery is uncertain, so the server's history may or may not
            # include this turn. Abandon the thread rather than send a delta
            # against a history we can no longer predict.
            self.reset_conversation()
            raise
        self.conversation_id = self.client.conversation_id
        self.turns += 1
        if callable(files := getattr(self.client, "reply_files", None)):
            self.reply_files = files()
        return text

    def close(self) -> None:
        if self.owns_client:
            self.client.close()


def load_chatgpt_model(
    *,
    client: Any | None = None,
    credentials: str | Path | None = None,
    tokens: str | Path | None = None,
    model: str | None = None,
    thinking: str | None = None,
    timeout: float = 300.0,
) -> ChatGPTModel:
    """
    Build a :class:`ChatGPTModel`, reusing the direct client's credential discovery.

    Raises whatever the client raises (``ChatGPTError`` for missing or invalid
    credentials); :func:`harness.model.load_default_model` turns that into a
    stub backend carrying the reason.
    """
    if client is not None:
        if thinking is not None:
            client.set_thinking(thinking)
        return ChatGPTModel(
            client,
            owns_client=False,
        )

    from ..chatgpt import ChatGPTClient, FileTokenProvider
    from ..main import credentials_path

    resolved = credentials_path(
        str(credentials) if credentials else None,
        str(tokens) if tokens else None,
    )
    built = ChatGPTClient(
        resolved,
        model=model or DEFAULT_MODEL,
        token_provider=FileTokenProvider(tokens) if tokens else None,
        timeout=timeout,
        thinking=thinking,
    )
    from ..config import apply_saved_model

    if model is None and apply_saved_model(built) and thinking is not None:
        built.set_thinking(thinking)
    return ChatGPTModel(built)
