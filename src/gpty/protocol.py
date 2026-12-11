"""Explicit web request definitions, independent of browser capture files."""

import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

BASE = "https://chatgpt.com"
CONVERSATION = "/backend-api/f/conversation"
PREPARE = CONVERSATION + "/prepare"
SENTINEL = "/backend-api/sentinel/"


class WebProtocol:
    def __init__(self):
        self.started = time.monotonic()
        self.requests = {}
        for path in (
            CONVERSATION,
            PREPARE,
            *(
                SENTINEL + suffix
                for suffix in (
                    "chat-requirements/prepare",
                    "chat-requirements/finalize",
                    "req",
                )
            ),
        ):
            headers = [
                ("Host", "chatgpt.com"),
                (
                    "User-Agent",
                    "Mozilla/5.0 (X11; Linux x86_64; rv:156.0) Gecko/20100101 Firefox/156.0",
                ),
                ("Accept", "text/event-stream" if path == CONVERSATION else "*/*"),
                ("Accept-Language", "en-US,en;q=0.5"),
                ("Accept-Encoding", "gzip, deflate, br, zstd"),
                ("Referer", BASE + "/"),
                ("Authorization", ""),
                ("Content-Type", "application/json"),
                ("OAI-Device-Id", ""),
                ("OAI-Session-Id", ""),
                ("OAI-Client-Version", ""),
                ("OAI-Client-Build-Number", ""),
                ("OAI-Language", ""),
                ("chatgpt-account-id", ""),
                ("X-OpenAI-Target-Path", path),
                ("X-OpenAI-Target-Route", path),
            ]
            if path in (CONVERSATION, PREPARE):
                headers.append(("oai-genui-client-actions", ""))
            if path == CONVERSATION:
                headers.extend([("OAI-Echo-Logs", ""), ("OAI-Telemetry", "")])
            headers.extend(
                [
                    ("Content-Length", ""),
                    ("Origin", BASE),
                    ("Connection", "keep-alive"),
                    ("Sec-Fetch-Dest", "empty"),
                    ("Sec-Fetch-Mode", "cors"),
                    ("Sec-Fetch-Site", "same-origin"),
                    ("Priority", "u=1"),
                    ("TE", "trailers"),
                ]
            )
            self.requests[path] = {
                "headers": [{"name": k, "value": v} for k, v in headers]
            }

    def body(self, path, *, thinking_effort="standard"):
        """thinking_effort None omits the field, as instant models do."""
        if path not in (CONVERSATION, PREPARE):
            raise ValueError("Sentinel bodies require fresh per-turn values")
        timezone = os.environ.get("TZ") or "UTC"
        now = datetime.now(ZoneInfo(timezone))
        body = {
            "action": "next",
            "parent_message_id": "client-created-root",
            "client_prepare_state": "none",
            "timezone_offset_min": -int(now.utcoffset().total_seconds() / 60),
            "timezone": timezone,
            "conversation_mode": {"kind": "primary_assistant"},
            "system_hints": [],
            "model_response_contracts": [
                {
                    "id": "photo_upload_action.v1",
                    "protocol_version": 1,
                    "presets": ["cap:image", "placement:end"],
                }
            ],
            "supports_buffering": True,
            "supported_encodings": ["v1"],
            "client_contextual_info": {
                "app_name": "chatgpt.com",
                "has_web_push_capabilities": False,
                "web_push_notification_permission": "default",
            },
            **(
                {"thinking_effort": thinking_effort}
                if thinking_effort is not None
                else {}
            ),
            "local_function_names": ["local.continue_in_work"],
        }
        if path == CONVERSATION:
            body.update(
                messages=[
                    {
                        "author": {"role": "user"},
                        "metadata": {
                            "selected_sources": [],
                            "submission_mode": "manual_send",
                        },
                    }
                ],
                enable_message_followups=True,
                paragen_cot_summary_display_override="allow",
                force_parallel_switch="auto",
            )
            body["model_response_contracts"][0]["presets"].insert(1, "cap:file")
            body["client_contextual_info"]["time_since_loaded"] = int(
                time.monotonic() - self.started
            )
        return body
