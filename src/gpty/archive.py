"""Private conversation archives and bounded attachment downloads."""

from __future__ import annotations

import ipaddress
import json
import mimetypes
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

from gpty import api

from .transcript import message_entry

URL = re.compile(
    r'https?://[^\s<>"\]\)]+|sandbox:/[^\s<>"\]\)]+|(?:sediment|file-service)://[^\s<>"\]\)]+'
)
FILE_ID = re.compile(r"\bfile(?:_[A-Za-z0-9]+|-(?!service\b)[A-Za-z0-9]+)\b")
ASSET_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".avif",
    ".pdf",
    ".zip",
    ".csv",
    ".xlsx",
    ".docx",
    ".pptx",
    ".txt",
    ".json",
    ".mp3",
    ".mp4",
    ".wav",
    ".webm",
    ".tar",
    ".gz",
    ".py",
    ".html",
}
# Files ChatGPT made or holds itself, as opposed to links it cited.
GENERATED = ("sandbox:", "sediment:", "file-service:")
MAX_BYTES = 50 * 1024 * 1024


class NoDownload(ValueError):
    """The server answered, but with no download URL."""


def download_url(info):
    url = info.get("download_url")
    if not isinstance(url, str) or not url:
        # Short codes only: anything longer could carry private content.
        codes = [info.get(key) for key in ("status", "error_code", "error_type")]
        codes = [c for c in codes if isinstance(c, str) and re.fullmatch(r"[\w-]{1,40}", c)]
        raise NoDownload(": ".join(["no download URL", *codes]))
    return url


def component(value):
    # Percent-encode separators and dots so server values cannot escape the root.
    return quote(str(value), safe="-_").replace(".", "%2E") or "unknown"


def strings(value, key=""):
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for name, child in value.items():
            yield from strings(child, name)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child, key)


def references(payload):
    found = {}
    for key, value in strings(payload):
        matches = list(URL.finditer(value))
        for match in matches:
            url = match.group().rstrip(".,;")
            suffix = Path(urlsplit(url).path).suffix.lower()
            download = (
                key in ("download_url", "image_url", "asset_url")
                or url.startswith(("sandbox:", "sediment:", "file-service:"))
                or suffix in ASSET_EXTENSIONS
                or "/backend-api/files/download/" in url
                or bool(re.search(r"!\[[^\]]*\]\($", value[: match.start()]))
            )
            found[url] = found.get(url, False) or download
        if not matches and key in ("file_id", "image_asset_pointer", "asset_pointer"):
            for file_id in FILE_ID.findall(value):
                found.setdefault("file-service://" + file_id, True)
    return found


def public_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Unsupported asset URL")
    addresses = socket.getaddrinfo(
        parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
    )
    if not addresses or any(
        not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses
    ):
        raise ValueError("Non-public asset URL")


def download(
    url,
    directory,
    stem,
    *,
    mime_hint=None,
    name_hint=None,
    authenticated_session=None,
    authenticated_headers=None,
):
    """Use a separate cookie-free client; never forward ChatGPT credentials."""
    with api.client(timeout=20, follow_redirects=False) as session:
        for _ in range(6):
            public_url(url)
            parsed = urlsplit(url)
            same_origin = (
                parsed.scheme == "https"
                and parsed.hostname == "chatgpt.com"
                and parsed.port in (None, 443)
            )
            active = (
                authenticated_session
                if same_origin and authenticated_session is not None
                else session
            )
            options = (
                {
                    "headers": authenticated_headers,
                    "timeout": 20,
                    "follow_redirects": False,
                }
                if active is authenticated_session
                else {}
            )
            with active.stream("GET", url, **options) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers["location"])
                    continue
                if response.status_code != 200:
                    raise ValueError(f"Asset HTTP {response.status_code}")
                mime = (
                    response.headers.get("content-type", mime_hint or "")
                    .split(";")[0]
                    .strip()
                )
                suffix = (
                    mimetypes.guess_extension(mime)
                    or Path(name_hint or urlsplit(url).path).suffix
                )
                if not re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", suffix or ""):
                    suffix = ".bin"
                if suffix == ".jpe":
                    suffix = ".jpg"
                kind = (
                    "image"
                    if mime.startswith("image/")
                    or suffix
                    in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"}
                    else "file"
                )
                path = directory / f"{stem}-{kind}{suffix}"
                try:
                    with path.open("xb") as output:
                        path.chmod(0o600)
                        size = 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise ValueError("Asset exceeds 50 MiB")
                            output.write(chunk)
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
                return path.name
        raise ValueError("Too many asset redirects")


class ConversationArchive:
    def __init__(self, root=None):
        self.root = (
            Path(root).expanduser() if root is not None else Path.home() / ".chatgpt"
        )

    def save(
        self,
        model,
        conversation_id,
        payload,
        *,
        prompt=None,
        resolve=None,
        resolve_sandbox=None,
        fetch=None,
        retry_delays=(),
        retryable=lambda exc: True,
    ):
        """retry_delays: waits, in seconds, between attempts at a generated file.

        A new image can be announced seconds before it can be downloaded. The
        delays are one allowance for the whole save, not one per file.
        """
        delays = iter(retry_delays)
        directory = self.root
        for part in (None, component(model), component(conversation_id)):
            if part is not None:
                directory = directory / part
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if directory.is_symlink():
                raise OSError("Archive directory cannot be a symlink")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S.%fZ")

        def write(suffix, text):
            path = directory / f"{stamp}-{suffix}"
            with path.open("x", encoding="utf-8") as output:
                path.chmod(0o600)
                output.write(text)

        write("response.json", json.dumps(payload, ensure_ascii=False, indent=2))
        messages = payload.get("messages")
        if messages is None:
            messages = [
                node.get("message")
                for node in payload.get("mapping", {}).values()
                if isinstance(node, dict)
            ]
        lines = [
            f"Model: {model}",
            f"Conversation: {conversation_id}",
            f"Saved: {stamp}",
            "",
        ]
        if prompt is not None:
            lines.extend(["[user]", prompt, ""])
        for message in messages:
            entry = message_entry(message)
            if entry is None:
                continue
            lines.extend([f"[{entry['label']}]", entry["text"]])
            lines.append("")
        write("log.txt", "\n".join(lines))
        manifest = []
        # Persist references before network IO so interruption cannot lose links.
        refs = references(
            {key: value for key, value in payload.items() if key != "events"}
        )
        write("urls.txt", "\n".join(refs) + ("\n" if refs else ""))
        for index, (source, is_asset) in enumerate(refs.items(), 1):
            item = {"source": source, "status": "link"}
            manifest.append(item)
            if not is_asset:
                continue
            while True:
                try:
                    url, info = source, {}
                    file_id = FILE_ID.search(source)
                    if source.startswith("sandbox:"):
                        message_id = next(
                            (
                                message.get("id")
                                for message in messages
                                if isinstance(message, dict)
                                and source in json.dumps(message)
                            ),
                            None,
                        )
                        if resolve_sandbox is None or not message_id:
                            item["status"] = "unresolved"
                            break
                        info = resolve_sandbox(source.removeprefix("sandbox:"), message_id)
                        url = download_url(info)
                        item["download_url"] = url
                    elif (
                        source.startswith(("sediment:", "file-service:"))
                        or "/backend-api/files/download/" in source
                    ):
                        if not file_id or resolve is None:
                            item["status"] = "unresolved"
                            break
                        info = resolve(file_id.group())
                        url = download_url(info)
                        item["download_url"] = url
                    item["file"] = (fetch or download)(
                        url,
                        directory,
                        stamp if index == 1 else f"{stamp}-{index:03d}",
                        mime_hint=info.get("mime_type"),
                        name_hint=info.get("file_name"),
                    )
                    item["status"] = "saved"
                    item.pop("error", None)
                    break
                except Exception as exc:
                    # Do not expose signed URLs or auth in terminal diagnostics.
                    reason = str(exc) if isinstance(exc, NoDownload) else ""
                    item.update(status="failed", error=reason or type(exc).__name__)
                    if source.startswith("sandbox:") and any(
                        other["status"] == "saved"
                        and other["source"].startswith(GENERATED)
                        for other in manifest
                    ):
                        # The real file is already here. The model often adds a
                        # made-up path to it, which will never become ready.
                        break
                    if not source.startswith(GENERATED) or not retryable(exc):
                        break
                    delay = next(delays, None)
                    if delay is None:
                        break
                    time.sleep(delay)
        write("files.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        return directory, manifest
