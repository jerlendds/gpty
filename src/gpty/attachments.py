"""Local image references, pasted documents, and the captured upload protocol."""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

from . import api
from .chatgpt import BASE, CONVERSATION, ChatGPTError

REFERENCE = re.compile(r"\[!!([^\]\r\n]+)\]")
MIME_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_DOCUMENT_BYTES = 64 * 1024 * 1024
# mimetypes is platform-dependent; pin the extensions the composer sends.
DOCUMENT_MIME_TYPES = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".py": "text/x-python",
    ".json": "application/json",
    ".csv": "text/csv",
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".yaml": "text/yaml",
    ".yml": "text/yaml",
    ".toml": "text/plain",
    ".rs": "text/plain",
    ".sh": "text/x-sh",
    ".log": "text/plain",
    ".xml": "text/xml",
    ".pdf": "application/pdf",
}


@dataclass(frozen=True)
class LocalImage:
    name: str
    data: bytes
    mime_type: str
    width: int
    height: int


@dataclass(frozen=True)
class LocalDocument:
    """A non-image upload: an attached file, or a paste too long to inline."""

    name: str
    data: bytes
    mime_type: str
    is_big_paste: bool = False


def image_data(name, data):
    if len(data) > MAX_IMAGE_BYTES:
        raise ChatGPTError(f"Image exceeds 20 MiB: {name}")
    try:
        with Image.open(io.BytesIO(data)) as image:
            mime = MIME_TYPES.get(image.format)
            width, height = image.size
            image.verify()
        if not mime:
            raise ValueError("Unsupported format")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ChatGPTError(
            f"Invalid or unsupported image (use PNG, JPEG, WebP, or GIF): {name}"
        ) from exc
    return LocalImage(name, data, mime, width, height)


def extract_images(message):
    """Remove markers verbatim; resolve relative paths against the working directory."""
    images = []

    def replace(match):
        path = Path(match[1]).expanduser()
        try:
            with path.open("rb") as file:
                data = file.read(MAX_IMAGE_BYTES + 1)
        except (OSError, ValueError) as exc:
            raise ChatGPTError(f"Cannot read image: {path}") from exc
        images.append(image_data(path.name, data))
        return ""

    return REFERENCE.sub(replace, message), images


def clipboard_copy(text):
    """Hand text to the desktop clipboard; terminals may ignore the escape code for it."""
    if os.environ.get("SSH_CONNECTION"):
        return  # that would be the remote machine's clipboard
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        command = ["wl-copy"]
    elif os.environ.get("DISPLAY") and shutil.which("xclip"):
        command = ["xclip", "-selection", "clipboard"]
    else:
        return
    try:
        # Both stay behind to serve the text, so they must not hold a pipe open.
        subprocess.run(command, input=text.encode(), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, start_new_session=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        pass


def clipboard_paste(directory):
    """Prefer image bytes, falling back to text. No shell evaluation of clipboard data."""
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        types_command = ["wl-paste", "--list-types"]
        command = lambda mime: ["wl-paste", "--no-newline", "--type", mime]
        text_types = ("text/plain;charset=utf-8", "text/plain", "UTF8_STRING")
    elif shutil.which("xclip"):
        types_command = ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"]
        command = lambda mime: ["xclip", "-selection", "clipboard", "-o", "-t", mime]
        text_types = ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING")
    else:
        raise ChatGPTError("Clipboard paste requires wl-paste (Wayland) or xclip (X11)")

    def read(args):
        try:
            return subprocess.run(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
                timeout=3,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise ChatGPTError("Cannot read the clipboard") from exc

    targets = read(types_command).decode("utf-8", errors="replace").splitlines()
    for mime in MIME_TYPES.values():
        if mime in targets:
            data = read(command(mime))
            image = image_data("clipboard", data)
            suffix = {
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/webp": ".webp",
                "image/gif": ".gif",
            }[image.mime_type]
            path = Path(directory) / f"clipboard-{uuid.uuid4().hex[:12]}{suffix}"
            try:
                path.write_bytes(data)
            except OSError as exc:
                raise ChatGPTError("Cannot save clipboard image") from exc
            return f"[!!{path}]"
    for mime in text_types:
        if mime in targets:
            text = read(command(mime)).decode("utf-8", errors="replace")
            return "".join(c for c in text if c.isprintable() or c in "\n\t")
    raise ChatGPTError("Clipboard contains no supported image or text")


def document_mime_type(name):
    """Resolve from the filename extension, as the composer does."""
    suffix = Path(name).suffix.lower()
    return (
        DOCUMENT_MIME_TYPES.get(suffix)
        or mimetypes.guess_type(name)[0]
        or "application/octet-stream"
    )


def document_data(name, data, *, mime_type=None, is_big_paste=False):
    if not data:
        raise ChatGPTError(f"Document is empty: {name}")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ChatGPTError(
            f"Document exceeds {MAX_DOCUMENT_BYTES // (1024 * 1024)} MiB: {name}"
        )
    return LocalDocument(
        name, data, mime_type or document_mime_type(name), is_big_paste
    )


def load_document(path):
    """Read an attachment from disk, keeping its basename as the upload name."""
    if isinstance(path, LocalDocument):
        return path
    path = Path(path).expanduser()
    try:
        with path.open("rb") as file:
            data = file.read(MAX_DOCUMENT_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise ChatGPTError(f"Cannot read document: {path}") from exc
    return document_data(path.name, data)


def big_paste(text, *, index=1, name=None, mime_type="text/markdown"):
    """Build the document the web composer generates from an over-long paste."""
    if name is None:
        suffix = ".md" if mime_type == "text/markdown" else ".txt"
        stem = "Pasted markdown" if mime_type == "text/markdown" else "Pasted text"
        name = f"{stem}{suffix}" if index <= 1 else f"{stem} ({index}){suffix}"
    return document_data(
        name, text.encode("utf-8"), mime_type=mime_type, is_big_paste=True
    )


def _upload(
    client,
    *,
    referer,
    name,
    data,
    mime_type,
    use_case,
    selection_method,
    index_for_retrieval,
    mime_resolution_source=None,
    library_file_info=None,
    failure="Upload failed; message was not sent",
):
    """Create a file, PUT bytes to its signed URL, and wait for processing.

    Returns (file_id, library_id, library_name); the library values are None
    until the server reports them.
    """

    def headers(path, content, accept="application/json"):
        return client.headers(
            CONVERSATION,
            referer=referer,
            content_length=len(content),
            extra={
                "accept": accept,
                "content-type": "application/json",
                "x-openai-target-path": path,
                "x-openai-target-route": path,
            },
        )

    create_path = "/backend-api/files"
    create = {
        "file_name": name,
        "file_size": len(data),
        "use_case": use_case,
        "timezone_offset_min": int(time.localtime().tm_gmtoff / -60),
        "reset_rate_limits": False,
        "supports_direct_azure_multipart": True,
        "mime_type": mime_type,
        "entry_surface": "chat_composer",
        "selection_method": selection_method,
        "client_resolved_mime_type": mime_type,
        **(
            {"mime_resolution_source": mime_resolution_source}
            if mime_resolution_source
            else {}
        ),
        "store_in_library": True,
        "library_persistence_mode": "opportunistic",
    }
    metadata = {
        "store_in_library": True,
        "is_temporary_chat": False,
        "library_eligibility_reason": "eligible",
        "is_project_thread": False,
    }
    if library_file_info:
        metadata["library_file_info"] = library_file_info
    try:
        content = json.dumps(create).encode()
        response = client.session.post(
            create_path, content=content, headers=headers(create_path, content)
        )
        client._check(response, create_path)
        result = response.json()
        file_id, upload_url = result["file_id"], result["upload_url"]
        if (
            not isinstance(file_id, str)
            or not file_id
            or not isinstance(upload_url, str)
        ):
            raise ValueError("Invalid file response")
        url = urlsplit(upload_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError("Invalid upload URL")
        # Separate session: no ChatGPT cookies or Authorization on the signed storage request.
        with api.client(follow_redirects=False) as storage:
            response = storage.put(
                upload_url,
                content=data,
                headers={
                    "Content-Type": mime_type,
                    "x-ms-blob-type": "BlockBlob",
                    "x-ms-version": "2020-04-08",
                    "Origin": BASE,
                },
            )
            client._check(response, "Storage upload")
        path = "/backend-api/files/process_upload_stream"
        content = json.dumps(
            {
                "file_id": file_id,
                "use_case": use_case,
                "index_for_retrieval": index_for_retrieval,
                "file_name": name,
                "library_persistence_mode": "opportunistic",
                "entry_surface": "chat_composer",
                "metadata": metadata,
            }
        ).encode()
        completed, library_id, library_name = False, None, None
        with client.session.stream(
            "POST",
            path,
            content=content,
            headers=headers(path, content, "text/event-stream"),
        ) as response:
            client._check(response, path)
            for line in response.iter_lines():
                if isinstance(line, bytes):
                    line = line.decode("utf-8")
                line = line.strip()
                if not line or line.startswith((":", "event:", "id:", "retry:")):
                    continue
                if line.startswith("data:"):
                    line = line[5:].strip()
                if line == "[DONE]":
                    break
                event = json.loads(line)
                if event.get("file_id") != file_id:
                    raise ValueError("Mismatched processing file")
                # Documents report the library identity on file.indexing.completed,
                # ahead of the terminal event; images report it on completion.
                extra = event.get("extra") or {}
                library_id = extra.get("metadata_object_id") or library_id
                library_name = extra.get("library_file_name") or library_name
                if event.get("event") == "file.processing.completed":
                    completed = True
                    break
                if event.get("error") or any(
                    word in event.get("event", "") for word in ("error", "failed")
                ):
                    raise ChatGPTError("File processing failed")
        if not completed:
            raise ChatGPTError("File processing did not complete; message was not sent")
    except ChatGPTError:
        raise
    except Exception as exc:
        # Name the type only: exception text can contain the signed upload URL.
        raise ChatGPTError(f"{failure} ({type(exc).__name__})") from exc
    return file_id, library_id, library_name


def upload_image(client, image, *, referer):
    """Create a file, PUT bytes to its signed URL, and wait for processing."""
    file_id, library_id, _ = _upload(
        client,
        referer=referer,
        name=image.name,
        data=image.data,
        mime_type=image.mime_type,
        use_case="multimodal",
        selection_method="file_picker",
        index_for_retrieval=False,
        failure="Image upload failed; message was not sent",
    )
    part = {
        "content_type": "image_asset_pointer",
        "asset_pointer": f"sediment://{file_id}",
        "size_bytes": len(image.data),
        "width": image.width,
        "height": image.height,
    }
    attachment = {
        "id": file_id,
        "size": len(image.data),
        "name": image.name,
        "mime_type": image.mime_type,
        "width": image.width,
        "height": image.height,
        "source": "local",
        "is_big_paste": False,
    }
    if library_id:
        attachment["library_file_id"] = library_id
    return part, attachment


def upload_document(
    client, document, *, referer, conversation_id=None, parent_message_id=None
):
    """Upload a document the way the composer uploads a big paste or picked file.

    Documents contribute no message part: the model sees them through the
    attachment entry alone, so the message keeps content_type 'text'.
    """
    library_file_info = None
    if (
        conversation_id
        and parent_message_id
        and parent_message_id != "client-created-root"
    ):
        library_file_info = {
            "origination_message_id": parent_message_id,
            "origination_thread_id": conversation_id,
            "library_artifact_type": "writing_block",
        }
    file_id, library_id, library_name = _upload(
        client,
        referer=referer,
        name=document.name,
        data=document.data,
        mime_type=document.mime_type,
        use_case="my_files",
        selection_method="generated_big_paste"
        if document.is_big_paste
        else "file_picker",
        index_for_retrieval=True,
        mime_resolution_source="filename_extension",
        library_file_info=library_file_info,
        failure="Document upload failed; message was not sent",
    )
    attachment = {
        "id": file_id,
        "size": len(document.data),
        "name": library_name or document.name,
        "mime_type": document.mime_type,
        "source": "local",
        "is_big_paste": document.is_big_paste,
    }
    if library_id:
        attachment["library_file_id"] = library_id
    return attachment
