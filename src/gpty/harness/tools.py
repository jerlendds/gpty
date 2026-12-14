from __future__ import annotations

import asyncio
import json
import os
import signal
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from gpty.harness.protocol import JsonValue

SHELL_TIMEOUT_SECONDS = 300.0
# bash -c, not -lc: a login profile is slow and may print or change the env.
_SHELL = shutil.which("bash") or "sh"

ToolFn = Callable[[dict[str, JsonValue]], Awaitable[JsonValue]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    fn: ToolFn


@dataclass(slots=True)
class ToolRegistry:
    tools: dict[str, ToolSpec] = field(default_factory=dict)

    def register(
        self,
        name: str,
        description: str,
        fn: ToolFn,
    ) -> None:
        self.tools[name] = ToolSpec(
            name=name,
            description=description,
            fn=fn,
        )

    async def execute(
        self,
        name: str,
        arguments: dict[str, JsonValue],
    ) -> JsonValue:
        spec = self.tools.get(name)
        if spec is None:
            return {
                "error": "unknown_tool",
                "name": name,
                "available": sorted(self.tools),
            }

        try:
            return await spec.fn(arguments)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return {
                "error": type(exc).__name__,
                "message": str(exc),
            }

    def prompt_manifest(self) -> str:
        if not self.tools:
            return "No tools are registered."

        return "\n".join(
            f"- {spec.name}: {spec.description}"
            for spec in sorted(self.tools.values(), key=lambda tool: tool.name)
        )


def default_tools(root: Path | None = None) -> ToolRegistry:
    root = (root or Path.cwd()).resolve()
    registry = ToolRegistry()

    async def read_file(args: dict[str, JsonValue]) -> JsonValue:
        raw = args.get("path")
        if not isinstance(raw, str):
            return {"error": "'path' must be a string"}

        path = _inside_root(root, raw)
        return {
            "path": str(path.relative_to(root)),
            "content": path.read_text(encoding="utf-8"),
        }

    async def list_files(args: dict[str, JsonValue]) -> JsonValue:
        raw = args.get("path", ".")
        if not isinstance(raw, str):
            return {"error": "'path' must be a string"}

        path = _inside_root(root, raw)
        if not path.is_dir():
            return {"error": "not_a_directory", "path": raw}

        entries = []
        for child in sorted(
            path.iterdir(), key=lambda item: (not item.is_dir(), item.name)
        ):
            entries.append(
                {
                    "name": child.name,
                    "type": "dir" if child.is_dir() else "file",
                }
            )
        return {"path": raw, "entries": entries[:500]}

    async def shell(args: dict[str, JsonValue]) -> JsonValue:
        raw = args.get("command")
        # A string is a shell command line: models write pipes, `;` and `&&`
        # whether told to or not, and splitting it without a shell turns those
        # into stray arguments. A list is exact argv and skips the shell.
        if isinstance(raw, str):
            argv = [_SHELL, "-c", raw] if raw.strip() else []
        elif isinstance(raw, list) and all(isinstance(part, str) for part in raw):
            argv = list(raw)
        else:
            return {"error": "'command' must be a string or a list of strings"}
        if not argv:
            return {"error": "empty command"}

        # The TUI owns the terminal. A child that inherits it as stdin (or
        # opens /dev/tty) would block on prompts such as npx's "Ok to
        # proceed?" and steal the TUI's input bytes, leaking mouse-report
        # escape sequences into the composer. Give it no stdin and its own
        # session, which also drops the controlling terminal.
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=root,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        timed_out = False
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), SHELL_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            timed_out = True
            _kill_group(proc)
            stdout, stderr = await proc.communicate()
        except BaseException:
            _kill_group(proc)
            raise

        result: dict[str, JsonValue] = {
            "exit_code": proc.returncode,
            "stdout": stdout.decode(errors="replace")[-16_000:],
            "stderr": stderr.decode(errors="replace")[-16_000:],
        }
        if timed_out:
            result["error"] = "timeout"
            result["message"] = (
                f"command killed after {SHELL_TIMEOUT_SECONDS:g}s; "
                "it has no stdin, so pass flags that skip interactive prompts"
            )
        return result

    registry.register("read_file", "Read a UTF-8 file inside the workspace.", read_file)
    registry.register(
        "list_files", "List a directory inside the workspace.", list_files
    )
    registry.register(
        "shell",
        "Run a command in the workspace: a string runs in bash; a list is exact argv.",
        shell,
    )

    return registry


def render_tool_result(value: JsonValue) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)


def _inside_root(root: Path, raw: str) -> Path:
    candidate = (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"path escapes workspace: {raw}") from exc
    return candidate


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    """Kill the command and anything it spawned (it leads its own session)."""
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
