from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urlencode

from gpty import api
from gpty.challenge import (
    ChallengeRequired,
    CloudflareError,
    FileTokenProvider,
    SentinelTokens,
)
from gpty.protocol import WebProtocol
from gpty.sse import ReplyPending, StreamError, read_reply

BASE = "https://chatgpt.com"
logger = logging.getLogger(__name__)
CONVERSATION = "/backend-api/f/conversation"
PREPARE = CONVERSATION + "/prepare"
SENTINEL = "/backend-api/sentinel/"
# Generated files may take a while to become downloadable after the reply ends.
ASSET_RETRY_DELAYS = (1, 2, 3, 4, 5)

# The web composer converts a paste longer than this into an uploaded document
# instead of inline message text. Defined here so attachments.py can import it
# without a cycle.
BIG_PASTE_CHARS = 2_000
# The thinking slider, lowest to highest, as captured from the composer. Each
# visible level is a (model slug, thinking_effort) pair: Instant and Pro are
# separate slugs, the middle stops are efforts on the family's thinking model.
THINKING_LEVELS = ("instant", "medium", "high", "extra-high", "pro")
LEVEL_LABELS = {
    "instant": "Instant",
    "medium": "Medium",
    "high": "High",
    "extra-high": "Extra High",
    "pro": "Pro",
}
# Wire effort sent for each visible level.
LEVEL_EFFORTS = {
    "instant": None,
    "medium": "standard",
    "high": "extended",
    "extra-high": "max",
    "pro": "standard",
}
# The composer's top stop is the current Pro model, not the family sibling.
PRO_MODEL = "gpt-6-pro"


def model_family(slug):
    """Strip the variant suffix so siblings of one generation resolve together."""
    for suffix in ("-thinking", "-instant", "-pro"):
        if slug.endswith(suffix):
            return slug[: -len(suffix)]
    return slug


def normalize_level(level):
    """Accept the visible level names in any case or spacing."""
    if not isinstance(level, str):
        raise ChatGPTError(f"Thinking level must be text, got {type(level).__name__}")
    key = level.strip().lower().replace(" ", "-").replace("_", "-")
    if key not in THINKING_LEVELS:
        raise ChatGPTError(
            f"Unknown thinking level {level!r}; choose from "
            + ", ".join(THINKING_LEVELS)
        )
    return key


def level_label(level, model=None):
    """'Pro' carries the model generation, as the composer shows '6 Pro'."""
    level = normalize_level(level)
    if level != "pro":
        return LEVEL_LABELS[level]
    generation = (
        (model or PRO_MODEL).removeprefix("gpt-").removesuffix("-pro").replace("-", ".")
    )
    return f"{generation} Pro".strip() if generation else "Pro"


def resolve_thinking(slug, level, *, family=None):
    """Map a visible thinking level onto its (model_slug, thinking_effort) pair.

    Pro is its own slug and does not name the family it was reached from, so
    callers stepping back down the slider pass the family they remembered.
    """
    level = normalize_level(level)
    family = family or model_family(slug)
    if level == "instant":
        return family, None
    if level == "pro":
        target = slug if slug.endswith("-pro") else PRO_MODEL
    else:
        target = slug if slug.endswith("-thinking") else family + "-thinking"
    return target, LEVEL_EFFORTS[level]


def default_effort(slug):
    """The effort a slug is sent with when no level was chosen."""
    if slug.endswith(("-thinking", "-pro")):
        return LEVEL_EFFORTS["medium"]
    return None


def thinking_level(slug, effort):
    """Inverse lookup for display; falls back to the raw effort name."""
    if not effort:
        return "instant"
    if slug.endswith("-pro"):
        return "pro"
    for level, wire in LEVEL_EFFORTS.items():
        if effort == wire:
            return level
    return effort


class ChatGPTError(RuntimeError):
    """Safe-to-display failure; never includes request headers or response bodies."""


class RateLimitError(ChatGPTError):
    def __init__(self, retry_after: float | None):
        self.retry_after = retry_after
        delay = "retry later" if retry_after is None else f"retry in {retry_after:.1f}s"
        super().__init__(f"HTTP 429: rate limited; {delay}")


def _retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        value = value.strip()
        if value.isascii() and value.isdecimal():
            return float(int(value))
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0.0, date.timestamp() - time.time())
    except (ValueError, OverflowError, OSError):
        return None


class ChatGPTClient:
    def __init__(
        self,
        credentials=None,
        *,
        token_provider: Callable | None = None,
        model="gpt-5-6-thinking",
        timeout=120.0,
        session=None,
        archive_root=None,
        big_paste_chars=BIG_PASTE_CHARS,
        thinking=None,
    ):
        """credentials: mapping or JSON path; default CHATGPT_CREDENTIALS or handoff path.

        send(message) continues this client's last active conversation
        (self.conversation_id); the first call has none yet, so it starts one.
        Call new() to end the current thread and have the next send() start a
        fresh one. Passing a conversation_id resumes that chat instead; an
        external existing chat additionally requires parent_message_id.
        """
        if credentials is None:
            credentials = os.environ.get("CHATGPT_CREDENTIALS", "~/.chatgpt/creds.json")
        credential_source = "Credentials mapping"
        if isinstance(credentials, (str, Path)):
            credential_path = Path(credentials).expanduser().resolve()
            credential_source = f"Credentials file {credential_path}"
            try:
                credentials = json.loads(credential_path.read_text())
            except (OSError, ValueError, UnicodeError) as exc:
                raise ChatGPTError(
                    f"{credential_source}: cannot read valid JSON"
                ) from exc
        if not isinstance(credentials, dict):
            raise ChatGPTError(f"{credential_source}: expected a JSON object")
        missing = [key for key in ("auth", "cookie") if not credentials.get(key)]
        if missing:
            raise ChatGPTError(
                f"{credential_source}: missing {', '.join(missing)}. Select the full bundle with --credentials."
            )
        self.credentials = dict(credentials)
        self.protocol = WebProtocol()
        if token_provider is None:
            from .challenge import AutomaticTokenProvider

            token_provider = AutomaticTokenProvider()
        self.token_provider = token_provider
        self.model = model
        # Instant models omit thinking_effort entirely; thinking and pro models
        # carry the effort chosen on the composer's slider.
        self.thinking_effort = default_effort(model)
        # Pro slugs do not name their family, so remember the last one that did.
        self.thinking_family = model_family(model)
        if thinking is not None:
            self._select_thinking(thinking)
        # Text longer than this is uploaded as a document instead of inlined,
        # matching the web composer. Set to 0/None to always inline.
        self.big_paste_chars = big_paste_chars
        self.big_paste_note = "See the attached {name}."
        from .archive import ConversationArchive

        self.archive = ConversationArchive(archive_root)
        self.archive_path = None
        self.archive_manifest = []
        self.conversation_id = None
        self.message_id = None
        self.parents = {}
        self.resumed_messages = []
        self.last_reply = None
        self._used_tokens = set()
        self._proof_of_work = None
        self._owns_session = session is None
        self.session = session or api.client(
            base_url=BASE, timeout=timeout, follow_redirects=False
        )
        # Remove httpxp defaults; every request supplies explicit headers.
        self.session.headers.clear()
        cookie = self.credentials["cookie"]
        if isinstance(cookie, str):
            cookies = {}
            for item in cookie.split(";"):
                name, separator, value = item.strip().partition("=")
                if separator:
                    cookies[name] = value
        elif isinstance(cookie, dict):
            cookies = cookie
        else:
            raise ChatGPTError("cookie must be a Cookie string or mapping")
        for name, value in cookies.items():
            self.session.cookies.set(name, value, domain="chatgpt.com", path="/")

    def close(self):
        close_provider = getattr(self.token_provider, "close", None)
        if close_provider:
            close_provider()
        if self._owns_session:
            self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    @property
    def thinking(self):
        """The visible slider level for the current model/effort pair."""
        return thinking_level(self.model, self.thinking_effort)

    def set_thinking(self, level, *, persist=False):
        """Select a slider level, optionally recording it as the account default."""
        self._select_thinking(level)
        if persist:
            self.record_model_config()
        return self.thinking

    def _select_thinking(self, level):
        self.model, self.thinking_effort = resolve_thinking(
            self.model, level, family=self.thinking_family
        )
        if not self.model.endswith("-pro"):
            self.thinking_family = model_family(self.model)

    def set_model(self, slug, effort=None, *, family=None):
        """Send later messages to this model; effort None omits the field."""
        self.model, self.thinking_effort = slug, effort
        if family:
            self.thinking_family = family
        elif not slug.endswith("-pro"):
            self.thinking_family = model_family(slug)

    def list_models(self):
        """The account's models, as {slug: title}."""
        models = self._get("/backend-api/models", timeout=20).get("models")
        found = {
            item["slug"]: str(item.get("title") or "")
            for item in (models if isinstance(models, list) else [])
            # Slugs reach the screen and the wire, so accept only plain ones.
            if isinstance(item, dict)
            and isinstance(item.get("slug"), str)
            and re.fullmatch(r"[\w.:-]{1,80}", item["slug"])
        }
        if not found:
            raise ChatGPTError("Model list response is missing models")
        return found

    def record_model_config(self):
        """PATCH the last-used model config, as the composer does on change."""
        path = "/backend-api/settings/user_last_used_model_config"
        query = {"model_slug": self.model}
        if self.thinking_effort:
            query["thinking_effort"] = self.thinking_effort
        target = path + "?" + urlencode(query)
        response = self.session.patch(
            target,
            headers=self.headers(
                CONVERSATION,
                extra={
                    "accept": "*/*",
                    "x-openai-target-path": target,
                    "x-openai-target-route": target,
                },
            ),
        )
        self._check(response, path)
        return response.json()

    @property
    def conversation_url(self):
        return f"{BASE}/c/{self.conversation_id}" if self.conversation_id else None

    def headers(self, path, *, referer=None, extra=None, content_length=None):
        """Build endpoint headers with current credentials and per-turn tokens."""
        aliases = {
            "authorization": "auth",
            "oai-device-id": "device",
            "oai-client-version": "version",
            "oai-client-build-number": "build",
            "oai-session-id": "session",
            "oai-language": "lang",
            "oai-echo-logs": "echo",
            "oai-telemetry": "telemetry",
            "oai-genui-client-actions": "genui",
            "chatgpt-account-id": "account",
        }
        changes = {k.lower(): str(v) for k, v in (extra or {}).items()}
        headers = []
        for header in self.protocol.requests[path]["headers"]:
            name, value = header["name"], header["value"]
            key = name.lower()
            if key == "cookie":
                continue
            if key == "content-length":
                if content_length is None:
                    continue
                value = str(content_length)
            if (
                key.startswith("openai-sentinel-") or key == "x-conduit-token"
            ) and key not in changes:
                continue
            if key in aliases:
                credential = self.credentials.get(aliases[key])
                if credential is None:
                    if key == "authorization":
                        raise ChatGPTError("Credentials missing auth")
                    # The browser export only includes metadata headers it
                    # observed. Forward supplied values without inventing others.
                    continue
                value = str(credential)
                if key == "authorization" and not value.lower().startswith("bearer "):
                    value = "Bearer " + value
            if key == "referer" and referer:
                value = referer
            value = changes.pop(key, value)
            headers.append((name, value))
        headers.extend(changes.items())
        return headers

    @staticmethod
    def _check(response, path):
        if response.status_code == 403:
            raise ChallengeRequired(
                f"{path}: HTTP 403; refresh the browser challenge/session before retrying"
            )
        if response.status_code == 401:
            raise ChatGPTError("HTTP 401: refresh the signed-in credentials")
        if response.status_code == 429:
            raise RateLimitError(_retry_after_seconds(response.headers.get("retry-after")))
        if not 200 <= response.status_code < 300:
            raise ChatGPTError(f"{path}: HTTP {response.status_code}")

    def _post(self, path, body, *, referer=None, extra=None):
        try:
            content = json.dumps(
                body, separators=(",", ":"), ensure_ascii=False
            ).encode()
            response = self.session.post(
                path,
                content=content,
                headers=self.headers(
                    path, referer=referer, extra=extra, content_length=len(content)
                ),
            )
            self._check(response, path)
            result = response.json()
            if not isinstance(result, dict):
                raise TypeError(f" {path}: transport or JSON response failure")
            return result
        except ChatGPTError:
            raise
        except Exception as exc:
            raise ChatGPTError(f"{path}: transport or JSON response failure") from exc

    def _get(self, path, *, params=None, timeout=None):
        """Authenticated reads do not consume per-turn Sentinel tokens."""
        started = time.monotonic()
        label = (
            "/backend-api/conversation/<id>"
            if path.startswith("/backend-api/conversation/")
            else path
        )
        logger.info(
            "GET %s%s",
            label,
            f" offset={params['offset']} limit={params['limit']}"
            if params and "offset" in params
            else "",
        )
        try:
            response = self.session.get(
                path,
                params=params,
                **({"timeout": timeout} if timeout is not None else {}),
                headers=self.headers(
                    CONVERSATION,
                    referer=BASE + "/",
                    extra={"accept": "application/json"},
                ),
            )
            logger.info(
                "HTTP %s in %.2fs", response.status_code, time.monotonic() - started
            )
            self._check(response, path)
            result = response.json()
            if not isinstance(result, dict):
                raise TypeError(f"{path}: transport or JSON response failure")
            return result
        except ChatGPTError:
            raise
        except Exception as exc:
            raise ChatGPTError(
                f"{label}: {type(exc).__name__} after {time.monotonic() - started:.2f}s "
                "(transport or JSON response failure)"
            ) from exc

    def list_conversations(self, *, offset=0, limit=100, archived=False):
        """Return one page, preserving titles and all server metadata."""
        return self._get(
            "/backend-api/conversations",
            params={
                "offset": offset,
                "limit": limit,
                "order": "updated",
                "is_archived": str(archived).lower(),
            },
        )

    def all_conversations(self, *, limit=100, archived=False):
        """Collect every page in the selected archive view."""
        items, offset, seen = [], 0, set()
        while True:
            page = self.list_conversations(
                offset=offset, limit=limit, archived=archived
            )
            batch = page.get("items")
            if not isinstance(batch, list):
                raise ChatGPTError("Conversation list response is missing items")
            if not batch:
                break
            fingerprint = json.dumps(batch, sort_keys=True)
            if fingerprint in seen:
                raise ChatGPTError("Conversation pagination repeated a page")
            seen.add(fingerprint)
            items.extend(batch)
            offset += len(batch)
            total = page.get("total")
            logger.info("Fetched %s conversations; server total=%s", offset, total)
            if isinstance(total, int) and offset >= total:
                break
        return {"items": items, "total": len(items), "offset": 0, "limit": limit}

    def get_conversation(self, conversation_id):
        """Return full history, including the message tree and metadata."""
        conversation_id = conversation_id.strip().removeprefix("WEB:")
        if not conversation_id:
            raise ChatGPTError("A conversation ID is required")
        result = self._get(
            "/backend-api/conversation/" + quote(conversation_id, safe="")
        )
        self._archive_conversation(conversation_id, result)
        return result

    def _archive_conversation(self, conversation_id, payload, *, prompt=None, retry_delays=()):
        """Local persistence must never turn a delivered message into a retry."""
        self.archive_path, self.archive_manifest = None, []
        try:
            model = payload.get("default_model_slug") or self.model
            messages = payload.get("messages", [])
            current = payload.get("mapping", {}).get(payload.get("current_node"), {})
            if current.get("message"):
                messages = [*messages, current["message"]]
            for message in reversed(messages):
                if message.get("author", {}).get("role") == "assistant":
                    model = message.get("metadata", {}).get("model_slug") or model
                    break
            self.archive_path, manifest = self.archive.save(
                model,
                conversation_id,
                payload,
                prompt=prompt,
                resolve=lambda file_id: self._get(
                    "/backend-api/files/download/" + quote(file_id, safe=""),
                    params={"conversation_id": conversation_id, "inline": "false"},
                ),
                resolve_sandbox=lambda path, message_id: self._get(
                    "/backend-api/conversation/"
                    + quote(conversation_id, safe="")
                    + "/interpreter/download",
                    params={"message_id": message_id, "sandbox_path": path},
                ),
                fetch=self._download_asset,
                retry_delays=retry_delays,
                retryable=lambda exc: not isinstance(
                    exc, (ChallengeRequired, RateLimitError)
                ),
            )
            self.archive_manifest = manifest
            incomplete = sum(
                item["status"] in ("failed", "unresolved") for item in manifest
            )
            if incomplete:
                logger.warning(
                    "Archived conversation; %s assets could not be downloaded (see files.json)",
                    incomplete,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Reply received, but local archive failed (%s); do not resend the message",
                type(exc).__name__,
            )

    def reply_files(self):
        """Files ChatGPT produced in the last reply, with where each was saved.

        Each is ``{"source", "path"}``; path is None when the download failed.
        The user's own uploads and cited web links are not included.
        """
        from .archive import GENERATED, references
        from .images import IMAGE_SUFFIXES

        if self.last_reply is None:
            return []
        produced = references(
            [
                message
                for message in self.last_reply.messages
                if (message.get("author") or {}).get("role") in ("assistant", "tool")
            ]
        )
        saved = {
            item["source"]: str(self.archive_path / item["file"])
            for item in self.archive_manifest
            if item.get("status") == "saved" and item.get("file")
        }
        files = [
            {"source": source, "path": saved.get(source)}
            for source in produced
            if source.startswith(GENERATED)
        ]
        # Replies often link a generated image by a sandbox path that does not
        # exist. With only one image it is clear which one was meant.
        images = {
            file["path"]
            for file in files
            if file["path"] and Path(file["path"]).suffix.lower() in IMAGE_SUFFIXES
        }
        if len(images) == 1:
            (image,) = images
            for file in files:
                source = file["source"]
                if (
                    file["path"] is None
                    and source.startswith("sandbox:")
                    and Path(source).suffix.lower() in IMAGE_SUFFIXES
                ):
                    file["path"] = image
        return files

    def _download_asset(self, url, directory, stem, **kwargs):
        from .archive import download

        return download(
            url,
            directory,
            stem,
            **kwargs,
            authenticated_session=self.session,
            authenticated_headers=self.headers(CONVERSATION, extra={"accept": "*/*"}),
        )

    def resume_conversation(self, conversation_id, *, model=None):
        """Load the active branch and retain its parent ID for subsequent sends."""
        conversation_id = conversation_id.strip().removeprefix("WEB:")
        history = self.get_conversation(conversation_id)
        mapping = history.get("mapping")
        current = history.get("current_node")
        if not isinstance(mapping, dict) or not current or current not in mapping:
            raise ChatGPTError("Conversation history has no current message to resume")
        branch, seen, node_id = [], set(), current
        while node_id:
            if node_id in seen or not isinstance(mapping.get(node_id), dict):
                raise ChatGPTError("Conversation history has an invalid active branch")
            seen.add(node_id)
            node = mapping[node_id]
            if isinstance(node.get("message"), dict):
                branch.append(node["message"])
            node_id = node.get("parent")
        parent = (mapping[current].get("message") or {}).get("id") or current
        active_model = next(
            (
                m.get("metadata", {}).get("model_slug")
                for m in branch
                if m.get("author", {}).get("role") == "assistant"
                and m.get("metadata", {}).get("model_slug")
            ),
            None,
        )
        active_effort = next(
            (
                m.get("metadata", {}).get("thinking_effort")
                for m in branch
                if m.get("author", {}).get("role") == "assistant"
                and m.get("metadata", {}).get("thinking_effort")
            ),
            None,
        )
        self.model = (
            model or active_model or history.get("default_model_slug") or self.model
        )
        # Keep the thinking level the branch was written with unless the caller
        # chose a different model.
        self.thinking_effort = (
            default_effort(self.model)
            if model
            else active_effort or default_effort(self.model)
        )
        if not self.model.endswith("-pro"):
            self.thinking_family = model_family(self.model)
        self.conversation_id, self.message_id = conversation_id, parent
        self.parents[conversation_id] = parent
        self.resumed_messages = list(reversed(branch))
        return history

    def _wait_for_reply(self, pending, user_message_id, *, timeout=180):
        """Read asynchronous results for this turn only; never resend a prompt."""
        conversation_id = pending.conversation_id
        self.conversation_id = conversation_id
        logger.warning(
            "Waiting for the generated result in conversation %s (up to %ss)",
            conversation_id,
            timeout,
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            history = self._get(
                "/backend-api/conversation/" + quote(conversation_id, safe=""),
                timeout=max(0.1, min(20, deadline - time.monotonic())),
            )
            mapping = history.get("mapping", {})
            # Include every descendant of our submitted user message. Async
            # images can be siblings of the final text on the mapping tree.
            roots = {
                key
                for key, node in mapping.items()
                if (node.get("message") or {}).get("id") == user_message_id
            }
            selected = set(roots)
            while True:
                children = {
                    key
                    for key, node in mapping.items()
                    if node.get("parent") in selected
                }
                if children <= selected:
                    break
                selected.update(children)
            messages = [
                node["message"]
                for key, node in mapping.items()
                if key in selected and isinstance(node.get("message"), dict)
            ]
            generating = any(
                m.get("author", {}).get("role") == "assistant"
                and m.get("status") == "in_progress"
                for m in messages
            )
            if messages and not generating:
                lines = []
                for message in messages:
                    lines.extend(
                        [
                            "data: "
                            + json.dumps(
                                {"conversation_id": conversation_id, "message": message}
                            ),
                            "",
                        ]
                    )
                lines.extend(["data: [DONE]", ""])
                try:
                    result = read_reply(lines)
                    return replace(result, events=[*pending.events, *result.events])
                except ReplyPending:
                    pass
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(2, remaining))
        self._archive_conversation(
            conversation_id,
            {
                "conversation_id": conversation_id,
                "messages": pending.messages,
                "events": pending.events,
                "status": "pending",
            },
        )
        raise ChatGPTError(
            f"Generation is still pending in conversation {conversation_id}; "
            f"use read {conversation_id} later. The prompt was not resent."
        )

    def mint_tokens(
        self,
        turnstile,
        *,
        observation_headers=None,
        requirements_p=None,
        prepared=None,
        proof_config=None,
    ):
        """Solve PoW in Rust and finalize the same prepare challenge.

        turnstile may be a callable(prepared, p) that supplies the result for that
        exact challenge. For an already solved browser challenge, supply both
        prepared and its original requirements_p. This does not implement dx.
        proof_config accepts the browser's 25-element vector (or a callable that
        collects one); falling back to p preserves captured, possibly stale signals.
        """
        from .pow import ProofOfWork, config_from_requirements

        if prepared is not None and not requirements_p:
            raise ChallengeRequired(
                "An existing prepare response requires its original requirements_p"
            )
        p = requirements_p or self.credentials.get("p")
        if not p:
            raise ChallengeRequired(
                "Token minting requires fresh requirements_p or credentials p"
            )
        try:
            config = proof_config() if callable(proof_config) else proof_config
            if config is None:
                config = config_from_requirements(p)
            if self._proof_of_work is None:
                self._proof_of_work = ProofOfWork()
        except (ValueError, RuntimeError) as exc:
            raise ChallengeRequired(str(exc)) from exc
        if prepared is None:
            prepared = self._post(
                SENTINEL + "chat-requirements/prepare",
                {"p": p},
                extra=observation_headers,
            )
        if not prepared.get("prepare_token"):
            raise ChallengeRequired("Sentinel did not return a prepare token")
        try:
            proof = self._proof_of_work.get_enforcement_token(prepared, config)
        except (ValueError, TypeError) as exc:
            raise ChallengeRequired(
                "Invalid proof-of-work challenge or browser config"
            ) from exc
        if prepared.get("proofofwork", {}).get("required") and (
            not proof or not proof.endswith("~S")
        ):
            raise ChallengeRequired(
                "Proof-of-work exhausted the captured attempt limit"
            )
        if callable(turnstile):
            turnstile = turnstile(prepared, p)
        if prepared.get("turnstile", {}).get("required") and not turnstile:
            raise ChallengeRequired(
                "This prepare challenge requires its matching Turnstile result"
            )
        finalize_body = {"prepare_token": prepared["prepare_token"]}
        if proof:
            finalize_body["proofofwork"] = proof
        if turnstile:
            finalize_body["turnstile"] = turnstile
        finalized = self._post(
            SENTINEL + "chat-requirements/finalize",
            finalize_body,
            extra=observation_headers,
        )
        if not finalized.get("token"):
            raise ChallengeRequired("Sentinel did not return a requirements token")
        return SentinelTokens(
            finalized["token"], turnstile, proof, observation_headers or {}
        )

    def new(self):
        """End the active thread; the next send() starts a fresh conversation."""
        self.conversation_id = None
        self.message_id = None

    def send(
        self,
        message,
        conversation_id=None,
        *,
        parent_message_id=None,
        documents=(),
        big_paste=None,
        thinking=None,
        on_text=None,
    ):
        """documents: paths or LocalDocument values uploaded alongside the message.

        conversation_id defaults to self.conversation_id, the last active
        conversation on this client (None until something's been sent, so the
        first call starts one). Call new() first to start a fresh conversation.

        big_paste overrides self.big_paste_chars for this turn: a positive
        threshold uploads over-long text as a generated document instead of
        inlining it; 0 or False always inlines.

        thinking overrides the slider level for this turn only; it may change the
        model slug, since Instant and Pro are separate models.

        on_text is called with the answer so far as it streams in, on the
        calling thread.
        """
        from .attachments import big_paste as make_big_paste
        from .attachments import (
            extract_images,
            load_document,
            upload_document,
            upload_image,
        )

        conversation_id = conversation_id or self.conversation_id
        self.last_reply = None
        if not isinstance(message, str) or not message.strip():
            raise ChatGPTError("Message must be nonempty text")
        message, images = extract_images(message)
        if not message.strip() and not images:
            raise ChatGPTError("Message must contain text or an image")
        # Validate every local file before any network call or token mint.
        files = [load_document(document) for document in documents]
        transcript = message
        threshold = self.big_paste_chars if big_paste is None else big_paste
        if threshold and len(message) > threshold:
            paste = make_big_paste(message)
            files.insert(0, paste)
            message = self.big_paste_note.format(
                name=paste.name, characters=len(message)
            )
        if conversation_id:
            conversation_id = conversation_id.removeprefix("WEB:")
            parent = parent_message_id or self.parents.get(conversation_id)
            if not parent:
                raise ChatGPTError("Existing conversation requires parent_message_id")
        else:
            parent = "client-created-root"
        if self.token_provider is None:
            raise ChallengeRequired("Supply a fresh token_provider or --tokens file")
        referer = (
            f"{BASE}/c/{conversation_id}"
            if conversation_id
            else f"{BASE}/c/WEB:{uuid.uuid4()}"
        )
        # Finish uploads before minting short-lived tokens.
        uploaded = [upload_image(self, image, referer=referer) for image in images]
        attached = [
            upload_document(
                self,
                document,
                referer=referer,
                conversation_id=conversation_id,
                parent_message_id=parent,
            )
            for document in files
        ]
        tokens = self.token_provider(self)
        if not isinstance(tokens, SentinelTokens):
            raise ChallengeRequired("Token provider must return SentinelTokens")
        extra = tokens.request_headers()
        digest = hashlib.sha256(
            (tokens.turnstile or tokens.chat_requirements).encode()
        ).hexdigest()
        if digest in self._used_tokens:
            raise ChallengeRequired(
                "Turnstile token was already attempted; obtain fresh tokens"
            )
        self._used_tokens.add(digest)
        trace_id = str(uuid.uuid4())
        model, effort = (
            (self.model, self.thinking_effort)
            if thinking is None
            else resolve_thinking(self.model, thinking, family=self.thinking_family)
        )
        prepare = self.protocol.body(PREPARE, thinking_effort=effort)
        body = self.protocol.body(CONVERSATION, thinking_effort=effort)
        for payload in (prepare, body):
            payload["parent_message_id"] = parent
            payload["model"] = model
            if conversation_id:
                payload["conversation_id"] = conversation_id
            else:
                payload.pop("conversation_id", None)
        prepare.update(
            client_prepare_dispatch="immediate",
            client_prepare_source="file_picker"
            if (images or files)
            else "context_change",
        )
        prepare.pop("partial_query", None)
        prepare.pop("attachment_mime_types", None)
        if images or files:
            prepare["attachment_mime_types"] = list(
                dict.fromkeys(item.mime_type for item in (*images, *files))
            )
        prepared = self._post(
            PREPARE,
            prepare,
            referer=referer,
            extra={"x-oai-turn-trace-id": trace_id, **tokens.headers},
        )
        conduit_token = prepared.get("conduit_token")
        if not isinstance(conduit_token, str) or not conduit_token.strip():
            if prepared.get("error") or prepared.get("detail"):
                raise ChatGPTError(
                    "Conversation prepare returned an error without a conduit token; "
                    "message not submitted"
                )
            raise ChatGPTError(
                "Conversation prepare did not return a usable conduit token; "
                "message not submitted"
            )
        user_message = copy.deepcopy(body["messages"][0])
        user_message.update(id=str(uuid.uuid4()), create_time=time.time())
        user_message["content"] = {"content_type": "text", "parts": [message]}
        metadata = user_message.setdefault("metadata", {})
        metadata.pop("attachments", None)
        metadata["serialization_metadata"] = {"custom_symbol_offsets": []}
        if uploaded:
            user_message["content"] = {
                "content_type": "multimodal_text",
                "parts": [part for part, _ in uploaded]
                + ([message] if message else []),
            }
        # Documents carry no message part; the attachment entry is the reference.
        if uploaded or attached:
            metadata["attachments"] = [
                attachment for _, attachment in uploaded
            ] + attached
        body["messages"] = [user_message]
        body["client_prepare_state"] = "success"
        extra.update(
            {
                "x-conduit-token": conduit_token,
                "x-oai-turn-trace-id": trace_id,
            }
        )
        try:
            content = json.dumps(
                body, separators=(",", ":"), ensure_ascii=False
            ).encode()
            with self.session.stream(
                "POST",
                CONVERSATION,
                content=content,
                headers=self.headers(
                    CONVERSATION,
                    referer=referer,
                    extra=extra,
                    content_length=len(content),
                ),
            ) as response:
                self._check(response, CONVERSATION)
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raise ChatGPTError(
                        "Expected a text/event-stream conversation response"
                    )
                reply = read_reply(response.iter_lines(), on_text)
        except ReplyPending as pending:
            reply = self._wait_for_reply(pending, user_message["id"])
        except (ChatGPTError, CloudflareError):
            # A rejected turn (403 challenge, 401) was never delivered; report
            # it as is rather than as an uncertain transport failure.
            raise
        except StreamError as exc:
            raise ChatGPTError(str(exc)) from exc
        except Exception as exc:
            raise ChatGPTError(
                "Conversation transport failed; delivery is uncertain, do not automatically retry"
            ) from exc
        self.conversation_id, self.message_id = reply.conversation_id, reply.message_id
        self.last_reply = reply
        self.parents[reply.conversation_id] = reply.message_id
        self._archive_conversation(
            reply.conversation_id,
            {
                "conversation_id": reply.conversation_id,
                "message_id": reply.message_id,
                "messages": reply.messages,
                "events": reply.events,
            },
            prompt=transcript,
            retry_delays=ASSET_RETRY_DELAYS,
        )
        return reply.text
