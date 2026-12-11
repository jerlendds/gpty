"""Preserve and unpack challenge evidence from the local HAR, without network access."""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def extract(source, output):
    # Exclusive destination creation prevents overwriting a previous capture.
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    raw = source.read_bytes()
    har = json.loads(raw)
    (output / "source.har").write_bytes(raw)
    records = []
    blobs = []
    resources = []
    counts = {}
    for index, entry in enumerate(har["log"]["entries"]):
        request = entry["request"]
        parsed = urlsplit(request["url"])
        content = entry["response"].get("content", {})
        is_challenge = bool(
            re.search(
                r"sentinel|turnstile|challenge|cdn-cgi", parsed.path, re.IGNORECASE
            )
            or "cloudflare" in (parsed.hostname or "")
        )
        token_carrier = any(
            "sentinel" in h["name"].lower() or h["name"].lower() == "x-conduit-token"
            for h in request.get("headers", [])
        )
        text = content.get("text", "")
        references_challenge = bool(
            re.search(r"sentinel|turnstile|challenges\.cloudflare", text, re.IGNORECASE)
        )
        category = (
            "challenge"
            if is_challenge
            else "token-carrier"
            if token_carrier
            else "challenge-reference"
            if references_challenge
            else "context"
        )
        counts[category] = counts.get(category, 0) + 1
        leaf = re.sub(r"[^A-Za-z0-9._-]", "_", Path(parsed.path).name or "index")[:90]
        folder = output / "entries" / f"{index:04d}-{leaf}"
        folder.mkdir(parents=True, mode=0o700)
        metadata = copy.deepcopy(entry)
        metadata["response"].get("content", {}).pop("text", None)
        post = metadata["request"].get("postData", {})
        if "text" in post:
            body = post.pop("text")
            (folder / "request-body.txt").write_text(body)
            post["_extracted_text"] = "request-body.txt"
        body_file = None
        body_digest = None
        if "text" in content:
            if content.get("encoding") == "base64":
                body = base64.b64decode(text, validate=True)
            elif content.get("encoding"):
                raise ValueError("Unsupported HAR content encoding")
            else:
                # HAR text is already decoded; this preserves its Unicode as UTF-8.
                body = text.encode("utf-8")
            mime = content.get("mimeType", "").split(";")[0].lower()
            ext = {
                "application/json": ".json",
                "text/html": ".html",
                "text/javascript": ".js",
                "application/javascript": ".js",
                "text/css": ".css",
                "application/wasm": ".wasm",
                "text/event-stream": ".sse",
                "image/png": ".png",
                "image/jpeg": ".jpg",
                "image/svg+xml": ".svg",
                "font/woff2": ".woff2",
                "image/webp": ".webp",
            }.get(mime, ".bin")
            target = folder / ("response-body" + ext)
            target.write_bytes(body)
            body_file = str(target.relative_to(output))
            body_digest = digest(body)
            metadata["response"]["content"]["_extracted_text"] = target.name
            if is_challenge and ext in (".js", ".html", ".wasm"):
                asset = output / "resources" / f"{index:04d}-{leaf}"
                asset.parent.mkdir(exist_ok=True, mode=0o700)
                shutil.copyfile(target, asset)
                resources.append(str(asset.relative_to(output)))
            if is_challenge and mime == "application/json":
                try:
                    payload = json.loads(text)
                except ValueError:
                    payload = {}
                for field in [
                    ("turnstile", "dx"),
                    ("so", "collector_dx"),
                    ("so", "snapshot_dx"),
                ]:
                    value = payload.get(field[0], {}).get(field[1])
                    if not isinstance(value, str):
                        continue
                    name = "-".join(field)
                    (folder / (name + ".base64.txt")).write_text(value)
                    record = {
                        "entry": index,
                        "field": ".".join(field),
                        "base64": str(
                            (folder / (name + ".base64.txt")).relative_to(output)
                        ),
                    }
                    try:
                        decoded = base64.b64decode(value, validate=True)
                    except ValueError:
                        record["decoded"] = False
                    else:
                        binary = folder / (name + ".bin")
                        binary.write_bytes(decoded)
                        record.update(
                            decoded=True,
                            file=str(binary.relative_to(output)),
                            bytes=len(decoded),
                            sha256=digest(decoded),
                        )
                    blobs.append(record)
        write_json(folder / "entry.json", metadata)
        records.append(
            {
                "index": index,
                "category": category,
                "method": request["method"],
                "url": request["url"],
                "status": entry["response"]["status"],
                "startedDateTime": entry.get("startedDateTime"),
                "mimeType": content.get("mimeType"),
                "har_encoding": content.get("encoding"),
                "body_present": "text" in content,
                "response_unavailable": entry["response"]["status"] == 0
                or "text" not in content,
                "body_file": body_file,
                "body_sha256": body_digest,
                "metadata": str((folder / "entry.json").relative_to(output)),
            }
        )
    manifest = {
        "source": str(source),
        "source_sha256": digest(raw),
        "entry_count": len(records),
        "categories": counts,
        "entries": records,
        "challenge_blobs": blobs,
        "resources": resources,
        "missing_challenge_bodies": [
            r["index"]
            for r in records
            if r["category"] == "challenge" and r["response_unavailable"]
        ],
    }
    write_json(output / "manifest.json", manifest)
    subset = copy.deepcopy(har)
    subset["log"]["entries"] = [
        e for e, r in zip(har["log"]["entries"], records) if r["category"] != "context"
    ]
    write_json(output / "challenge.har", subset)
    for path in output.rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)
    # Verify each decoded body against the recorded digest and the source copy.
    assert digest((output / "source.har").read_bytes()) == manifest["source_sha256"]
    for record in records:
        if record["body_file"]:
            assert (
                digest((output / record["body_file"]).read_bytes())
                == record["body_sha256"]
            )
    for blob in blobs:
        if blob["decoded"]:
            assert digest((output / blob["file"]).read_bytes()) == blob["sha256"]
    return {k: manifest[k] for k in ("entry_count", "categories")} | {
        "resources": len(resources),
        "challenge_blobs": len(blobs),
        "missing_challenge_bodies": len(manifest["missing_challenge_bodies"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("challenge"))
    args = parser.parse_args()
    previous_umask = os.umask(0o077)
    try:
        print(json.dumps(extract(args.har, args.output), indent=2))
    finally:
        os.umask(previous_umask)


if __name__ == "__main__":
    main()
