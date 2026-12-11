import argparse
import os
import sys
from pathlib import Path

from .app import build_app
from .ash_adapter import AshEventSink
from .chatgpt_model import ChatGPTModel, load_chatgpt_model
from .engine import Harness, HarnessConfig
from .model import ModelService, StubModel, load_default_model
from .prompts import Prompt, PromptLibrary
from .protocol import ModelResponse, ToolCall
from .state import HarnessState, load_state, save_state


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] in {"chat", "tui", "resume", "send", "list", "read", "images"}:
        from gpty.main import main as chat_main

        if argv[0] == "chat":
            # Chat client options precede its command; the shorthand is a TUI.
            return chat_main([*argv[1:], "tui"])
        return chat_main(argv)

    parser = argparse.ArgumentParser(
        prog="gpty",
        description="Agent harness TUI backed by the local ChatGPT web client",
        epilog="Use gpty chat for direct chat, or gpty resume ID for existing chats.",
    )
    parser.add_argument(
        "--credentials",
        help="Credentials JSON; overrides CHATGPT_CREDENTIALS and local bundle discovery",
    )
    parser.add_argument(
        "--tokens",
        help="Path to an existing fresh token bundle JSON",
    )
    parser.add_argument("--model", help="Model override (default: gpt-5-6-thinking)")
    parser.add_argument(
        "--thinking",
        metavar="LEVEL",
        help="Thinking level: instant, medium, high, extra-high, pro",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        help="Root directory tools may read (default: current directory)",
    )
    parser.add_argument(
        "--system",
        type=Path,
        help=(
            "Session instructions prefixed to the first message "
            "(default: ASH_SYSTEM_PROMPT's file if set and it exists, else none)"
        ),
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        help=(
            "Persist/resume branch and event state at this path "
            "(default: none, unless ASH_EVENT_FILE is set)"
        ),
    )
    args = parser.parse_args(argv)

    # ash sets ASH_SYSTEM_PROMPT to a per-adapter SYSTEM.md only when one is
    # actually configured; an explicit --system always wins, and when neither
    # is present no system prompt is prefixed at all.
    system = args.system
    if system is None:
        env_path = os.environ.get("ASH_SYSTEM_PROMPT")
        if env_path and Path(env_path).is_file():
            system = Path(env_path)

    try:
        app = build_app(
            credentials=args.credentials,
            tokens=args.tokens,
            model=args.model,
            thinking=args.thinking,
            workspace=args.workspace,
            system=system,
            state_path=args.state_file,
        )
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        print(f"harness: no model backend: {exc}", file=sys.stderr)
        print("Pass --credentials PATH to select a bundle.", file=sys.stderr)
        return 2

    app.run()
    return 0


__all__ = [
    "AshEventSink",
    "ChatGPTModel",
    "Harness",
    "HarnessConfig",
    "HarnessState",
    "ModelResponse",
    "ModelService",
    "Prompt",
    "PromptLibrary",
    "StubModel",
    "ToolCall",
    "load_chatgpt_model",
    "load_default_model",
    "load_state",
    "main",
    "save_state",
]
