"""Display locally archived chat images with TermVisage's supported CLI."""

from __future__ import annotations

import curses
import os
import subprocess
import sys
from pathlib import Path

IMAGE_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
    ".avif",
    ".ico",
}


def render_style(options):
    """Prefer pixel graphics on known terminals, preserving explicit choices."""
    explicit = options.get("style")
    if explicit and explicit != "auto":
        return explicit, explicit == "iterm2" and os.environ.get(
            "TERM_PROGRAM", ""
        ).lower() == "vscode"
    if options.get("config") and not explicit:
        return None, False
    program = os.environ.get("TERM_PROGRAM", "").lower()
    term = os.environ.get("TERM", "").lower()
    if os.environ.get("KITTY_WINDOW_ID") or term == "xterm-kitty":
        return "kitty", False
    if program == "vscode":
        # term-image 0.7's support probe predates VS Code's iTerm protocol.
        return "iterm2", True
    if program in ("iterm.app", "iterm2", "wezterm"):
        return "iterm2", False
    return explicit, False


def saved_images(client, *, all_images=False):
    root = getattr(client, "archive_path", None)
    if not isinstance(root, (str, Path)):
        return []
    root = Path(root).resolve()
    if all_images:
        candidates = sorted(root.glob("*-image.*")) + sorted(root.glob("*-image-*.*"))
    else:
        manifest = getattr(client, "archive_manifest", [])
        candidates = (
            [
                root / item["file"]
                for item in manifest
                if item.get("status") == "saved" and isinstance(item.get("file"), str)
            ]
            if isinstance(manifest, list)
            else []
        )
    return sorted(
        {
            path.resolve()
            for path in candidates
            if path.suffix.lower() in IMAGE_SUFFIXES
            and path.is_file()
            and path.resolve().parent == root
        }
    )


def show_images(client, *, interactive=False, screen=None, all_images=False):
    if not sys.stdout.isatty() or (interactive and not sys.stdin.isatty()):
        return 0
    paths = saved_images(client, all_images=all_images)
    if not paths:
        return 0
    options = getattr(client, "image_options", {})
    if not isinstance(options, dict):
        options = {}
    command = [
        sys.executable,
        "-m",
        "gpty.termvisage_viewer",
        "--tui" if interactive else "--cli",
        "--no-multi",
        "--log-file",
        str(paths[0].parent / "termvisage.log"),
    ]
    if not interactive:
        command += ["--no-anim", "--fit"]
    style, force = render_style(options)
    if style:
        command += ["--style", style]
    if force:
        command += ["--force-style"]
    if options.get("config"):
        command += ["--config", str(Path(options["config"]).expanduser().resolve())]
    command += ["--", *map(str, paths)]
    if screen is not None:
        curses.def_prog_mode()
        curses.endwin()
    try:
        result = subprocess.run(
            command, check=False, timeout=None if interactive else 30
        )
        if result.returncode:
            raise RuntimeError(f"TermVisage exited with status {result.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(
            f"TermVisage could not display images ({type(exc).__name__})"
        ) from exc
    finally:
        if screen is not None:
            curses.reset_prog_mode()
            screen.clearok(True)
            screen.refresh()
    return len(paths)


def preview_image(client):
    """A preview failure must not turn a delivered reply into a failed send."""
    try:
        return show_images(client)
    except RuntimeError as exc:
        print(
            f"Image preview: {exc}. Saved files are still available.", file=sys.stderr
        )
        return 0
