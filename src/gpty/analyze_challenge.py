"""Offline HAR correlation and static challenge unpacking. Never executes captured JS."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

SOURCE = Path(__file__).with_name("chatgpt.com_Archive [26-09-06 13-25-26].har")
ROOT = Path("challenge")
OUT = ROOT / "analysis"


def sha(value):
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def write(name, data):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    path.chmod(0o600)


def body(entry, response=False):
    obj = (
        entry["response"].get("content", {})
        if response
        else entry["request"].get("postData", {})
    )
    try:
        return json.loads(obj.get("text", ""))
    except (ValueError, TypeError):
        return None


def headers(entry, response=False):
    return {
        h["name"].lower(): h["value"]
        for h in entry["response" if response else "request"]["headers"]
    }


def fields(value, prefix=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from fields(
                item, prefix + "/" + key.replace("~", "~0").replace("/", "~1")
            )
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from fields(item, prefix + "/" + str(index))
    else:
        yield prefix, value


def shape(value):
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return {
            "type": "array",
            "length": len(value),
            "item_shapes": [shape(v) for v in value[:3]],
        }
    if isinstance(value, str):
        return {"type": "string", "length": len(value), "sha256": sha(value)}
    return {"type": type(value).__name__, "value": value}


def route(url):
    u = urlsplit(url)
    path = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27,}", "{uuid}", u.path)
    path = re.sub(r"file_[0-9a-f]+", "{file_id}", path)
    path = re.sub(r"g-p-[0-9a-f]+", "{project_id}", path)
    path = re.sub(r"/user-[^/]+", "/{user_id}", path)
    return u.hostname + path


def captured_hash(text):
    # Captured ePt: FNV-style accumulation followed by 32-bit avalanche mixing.
    h = 2166136261
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        h = ((h ^ int.from_bytes(units[i : i + 2], "little")) * 16777619) & 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 2246822507) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 3266489909) & 0xFFFFFFFF
    h ^= h >> 16
    return f"{h:08x}"


CONFIG = [
    "screen.width + screen.height",
    "String(new Date)",
    "performance.memory.jsHeapSizeLimit",
    "nonce/random (blocking requirements overwrites with 1)",
    "navigator.userAgent",
    "random document script src",
    "script path match or document data-build",
    "navigator.language",
    "navigator.languages joined by comma",
    "elapsed milliseconds/random",
    "random navigator prototype property and its string value",
    "random document key",
    "random window key",
    "performance.now()",
    "proof-generator sid (UUID)",
    "window URL query parameter names joined by comma",
    "navigator.hardwareConcurrency",
    "performance.timeOrigin",
    "window has ai",
    "window has createPRNG",
    "window has cache",
    "window has data",
    "window has solana",
    "window has dump",
    "window has InstallTrigger",
]

OPCODES = {
    0: "nested VM",
    1: "XOR registers",
    2: "set literal",
    3: "resolve base64",
    4: "reject base64",
    5: "add or array push",
    6: "property get",
    7: "call function with register arguments",
    8: "copy register",
    9: "instruction queue register",
    10: "window register",
    11: "script URL regex search",
    12: "expose register map",
    13: "call with literal arguments/catch",
    14: "JSON parse",
    15: "JSON stringify",
    16: "challenge key register",
    17: "call/store result with async support",
    18: "base64 decode register",
    19: "base64 encode register",
    20: "equality branch",
    21: "absolute-difference branch",
    22: "execute nested instruction list",
    23: "defined-value branch",
    24: "bound method get",
    25: "no-op",
    26: "no-op",
    27: "subtract or array splice",
    28: "no-op",
    29: "less-than comparison",
    30: "create closure",
    33: "multiply",
    34: "await/store",
    35: "divide (zero -> 0)",
}


def annotate(program):
    # Resolve only straight-line function-register copies. Do not call browser
    # methods, run closures, follow branches, or execute decoded instructions.
    aliases = {k: k for k in OPCODES if k not in (9, 10, 16)}
    result = []
    for index, instruction in enumerate(program):
        if not isinstance(instruction, list) or not instruction:
            result.append({"index": index, "instruction": instruction})
            continue
        op = aliases.get(instruction[0])
        result.append(
            {
                "index": index,
                "resolved_builtin": op,
                "meaning": OPCODES.get(op, "dynamic or overwritten register"),
                "instruction": instruction,
            }
        )
        if op == 8 and len(instruction) >= 3:
            target = aliases.get(instruction[2])
            if target is not None:
                aliases[instruction[1]] = target
            else:
                aliases.pop(instruction[1], None)
        elif (
            op in (2, 6, 12, 14, 15, 17, 24, 29, 30, 33, 34, 35)
            and len(instruction) > 1
        ):
            aliases.pop(instruction[1], None)
        elif op in (1, 5, 18, 19, 27) and len(instruction) > 1:
            aliases.pop(instruction[1], None)
        elif op in (0, 7, 13, 20, 21, 22, 23):
            # Arbitrary calls/control flow can mutate any register. Preserve
            # evidence, but stop claiming straight-line alias resolution.
            aliases.clear()
    return result


def main():
    OUT.mkdir(exist_ok=True, mode=0o700)
    raw = SOURCE.read_bytes()
    capture = json.loads(raw)
    entries = capture["log"]["entries"]
    manifest = json.loads((ROOT / "manifest.json").read_text())
    assert (
        sha(raw) == sha((ROOT / "source.har").read_bytes()) == manifest["source_sha256"]
    )
    verified = 0
    for record, entry in zip(manifest["entries"], entries, strict=True):
        if record["body_file"]:
            c = entry["response"]["content"]
            expected = (
                base64.b64decode(c["text"])
                if c.get("encoding") == "base64"
                else c["text"].encode()
            )
            assert (ROOT / record["body_file"]).read_bytes() == expected
            verified += 1
    grouped = defaultdict(list)
    origins = defaultdict(list)
    rows = []
    vectors, programs, finalize = [], [], []
    for i, e in enumerate(entries):
        r, h, rh = e["request"], headers(e), headers(e, True)
        parsed = urlsplit(r["url"])
        req, resp = body(e), body(e, True)
        endpoint = r["method"] + " " + route(r["url"])
        grouped[endpoint].append(
            {
                "entry": i,
                "status": e["response"]["status"],
                "http_version": r.get("httpVersion"),
                "query": r.get("queryString", []),
                "request_headers": r["headers"],
                "response_headers": e["response"]["headers"],
                "request_shape": shape(req),
                "response_shape": shape(resp),
                "request_body_file": str(
                    Path(manifest["entries"][i]["metadata"]).parent / "request-body.txt"
                )
                if "postData" in r and "text" in r["postData"]
                else None,
                "response_body_file": manifest["entries"][i]["body_file"],
            }
        )
        rows.append(
            [
                i,
                e.get("startedDateTime"),
                r["method"],
                parsed.hostname,
                parsed.path,
                ",".join(k for k, v in parse_qsl(parsed.query)),
                e["response"]["status"],
                r.get("httpVersion"),
                e.get("time"),
                e["response"].get("content", {}).get("mimeType", ""),
            ]
        )
        if (
            "/sentinel/" in parsed.path
            or parsed.path.endswith("/f/conversation/prepare")
            or "/celsius/" in parsed.path
        ):
            for path, value in fields(resp):
                if isinstance(value, str) and len(value) > 16:
                    origins[value].append(
                        {"entry": i, "channel": "response-body", "field": path}
                    )
        if "/sentinel/" in parsed.path:
            for path, value in fields(req):
                if isinstance(value, str) and len(value) > 16:
                    origins[value].append(
                        {"entry": i, "channel": "request-body", "field": path}
                    )
        for name, value in rh.items():
            if name.startswith("x-oai-is"):
                origins[value].append(
                    {"entry": i, "channel": "response-header", "field": name}
                )
        if isinstance(req, dict) and "/sentinel/" in parsed.path:
            for name in ("p", "proofofwork"):
                value = req.get(name)
                if isinstance(value, str) and value.startswith(("gAAAAAC", "gAAAAAB")):
                    try:
                        config = json.loads(
                            base64.b64decode(value[7:].removesuffix("~S"))
                        )
                    except (ValueError, UnicodeError):
                        continue
                    vectors.append(
                        {
                            "entry": i,
                            "field": name,
                            "prefix": value[:7],
                            "success_suffix": value.endswith("~S"),
                            "values": config,
                            "named_values": dict(zip(CONFIG, config, strict=True)),
                        }
                    )
            if isinstance(resp, dict) and req.get("p"):
                key = req["p"]
                for group, field in [
                    ("turnstile", "dx"),
                    ("so", "collector_dx"),
                    ("so", "snapshot_dx"),
                ]:
                    dx = resp.get(group, {}).get(field)
                    if not dx:
                        continue
                    encoded = base64.b64decode(dx)
                    decoded = bytes(
                        c ^ ord(key[j % len(key)]) for j, c in enumerate(encoded)
                    )
                    program = json.loads(decoded)
                    name = f"programs/{i:04d}-{group}-{field}.json"
                    write(name, program)
                    write(name.replace(".json", ".annotated.json"), annotate(program))
                    programs.append(
                        {
                            "entry": i,
                            "field": f"{group}.{field}",
                            "file": name,
                            "instructions": len(program),
                            "sha256": sha(decoded),
                            "key_source": f"request body /p at entry {i}",
                        }
                    )
    write("endpoint-catalog.private.json", dict(grouped))
    write("config-vectors.private.json", vectors)
    write("program-index.json", programs)
    write("vm-opcodes.json", OPCODES)
    csv_text = io.StringIO()
    writer = csv.writer(csv_text)
    writer.writerow(
        [
            "entry",
            "started",
            "method",
            "host",
            "path",
            "query_names",
            "status",
            "http_version",
            "duration_ms",
            "mime",
        ]
    )
    writer.writerows(rows)
    (OUT / "timeline.csv").write_text(csv_text.getvalue())
    lineage, chats, integrity, websocket, pings = [], [], [], [], []
    for i, e in enumerate(entries):
        r, h, rh = e["request"], headers(e), headers(e, True)
        req, resp = body(e), body(e, True)
        path = urlsplit(r["url"]).path
        for name, value in h.items():
            if name.startswith("openai-sentinel-") or name == "x-conduit-token":
                lineage.append(
                    {
                        "entry": i,
                        "header": name,
                        "length": len(value),
                        "sha256": sha(value),
                        "exact_matches": [
                            o for o in origins.get(value, []) if o["entry"] <= i
                        ],
                    }
                )
        if path.endswith("/chat-requirements/finalize"):
            source = next(
                (
                    o["entry"]
                    for o in origins.get(req.get("prepare_token"), [])
                    if o["channel"] == "response-body" and o["entry"] < i
                ),
                None,
            )
            proof = req.get("proofofwork", "")
            prepared = body(entries[source], True) if source is not None else {}
            check = None
            if proof.startswith("gAAAAAB") and proof.endswith("~S"):
                config_b64 = proof[7:-2]
                challenge = prepared["proofofwork"]
                hashed = captured_hash(challenge["seed"] + config_b64)
                check = {
                    "hash": hashed,
                    "difficulty": challenge["difficulty"],
                    "passes_captured_comparison": hashed[: len(challenge["difficulty"])]
                    <= challenge["difficulty"],
                }
            finalize.append(
                {
                    "entry": i,
                    "prepare_entry": source,
                    "fields": list(req),
                    "proof_check": check,
                    "persona": resp.get("persona"),
                    "expire_after": resp.get("expire_after"),
                    "expire_at": resp.get("expire_at"),
                }
            )
        if path.endswith("/f/conversation"):

            def matches(header, channel):
                return [
                    o
                    for o in origins.get(h.get(header), [])
                    if o["entry"] <= i and o["channel"] == channel
                ]

            chats.append(
                {
                    "entry": i,
                    "status": e["response"]["status"],
                    "body_fields": list(req),
                    "has_conversation_id": "conversation_id" in req,
                    "is_client_root": req.get("parent_message_id")
                    == "client-created-root",
                    "referer": h.get("referer"),
                    "conduit_sources": matches("x-conduit-token", "response-body"),
                    "requirements_sources": matches(
                        "openai-sentinel-chat-requirements-token", "response-body"
                    ),
                    "proof_sources": matches(
                        "openai-sentinel-proof-token", "request-body"
                    ),
                    "turnstile_sources": matches(
                        "openai-sentinel-turnstile-token", "request-body"
                    ),
                    "proof_matches_req_response": bool(
                        matches("openai-sentinel-proof-token", "response-body")
                    ),
                }
            )
        if any(k.startswith("x-oai-is") for k in h) or any(
            k.startswith("x-oai-is") for k in rh
        ):
            pending = (
                json.loads(h["x-oai-is-pending-updates"])
                if "x-oai-is-pending-updates" in h
                else None
            )
            obs = h.get("x-oai-is-client-observation", "").split(".")
            cookie = h.get("cookie", "")
            state_cookies = []
            for item in cookie.split(";"):
                name, _, value = item.strip().partition("=")
                if value.startswith("ois1."):
                    state_cookies.append(
                        {
                            "name": name,
                            "nonce_matches_observation": len(obs) == 4
                            and value.split(".")[2] == obs[3],
                        }
                    )
            integrity.append(
                {
                    "entry": i,
                    "observation": ".".join(obs[:3]),
                    "state_cookie_matches": state_cookies,
                    "pending_version": pending.get("v") if pending else None,
                    "pending_count": len(pending["updates"]) if pending else None,
                    "response_header_names": [
                        k for k in rh if k.startswith("x-oai-is")
                    ],
                    "ack": rh.get("x-oai-is-pending-updates-ack"),
                    "update_sha256": sha(rh["x-oai-is-update"])
                    if "x-oai-is-update" in rh
                    else None,
                }
            )
        if path.endswith("/sentinel/ping"):
            value = h.get("openai-sentinel-extra-data")
            extra = json.loads(base64.b64decode(value)) if value else None
            pings.append(
                {
                    "entry": i,
                    "status": e["response"]["status"],
                    "has_body": "postData" in r,
                    "sentinel_header_names": [
                        k for k in h if k.startswith("openai-sentinel")
                    ],
                    "extra": extra,
                }
            )
        if e["response"]["status"] == 101 or "/celsius/" in path:
            websocket.append(
                {
                    "entry": i,
                    "url": r["url"],
                    "request": r,
                    "response": e["response"],
                    "websocket_frame_fields": [
                        k for k in e if "websocket" in k.lower()
                    ],
                }
            )
    write("token-lineage.json", lineage)
    write("conversation-flows.json", chats)
    write("finalize-proof-validation.json", finalize)
    write("integrity-state.json", integrity)
    write("ping-payloads.private.json", pings)
    write("websocket.private.json", websocket)
    # Preserve readable evidence windows, with zero-based character offsets into
    # the original captured JS. These excerpts are not transformed executable code.
    app_path = ROOT / manifest["entries"][8]["body_file"]
    app = app_path.read_text()
    sdk = (ROOT / "resources/0484-sdk.js").read_text()
    windows = [
        ("application-config-and-proof", 1793800, 1797350),
        ("application-vm-and-session-observer", 1797290, 1804700),
        ("application-turnstile-branches", 1804700, 1809400),
        ("application-prepare-finalize", 1809400, 1814000),
        ("application-sdk-wrappers", 1814000, 1819020),
        ("integrity-format-cookie-rotation", 84600, 89200),
        ("integrity-queue", 318000, 326000),
        ("integrity-ack", 329700, 330650),
    ]
    sources = []
    for name, start, end in windows:
        file = OUT / "sources" / (name + ".txt")
        file.parent.mkdir(exist_ok=True, mode=0o700)
        file.write_text(
            f"Source: {app_path}\nCharacter offsets: [{start}, {end})\n\n"
            + app[start:end]
        )
        sources.append(
            {
                "name": name,
                "entry": 8,
                "start": start,
                "end": end,
                "file": str(file.relative_to(OUT)),
            }
        )
    for name, start, end in [
        ("sdk-config-and-proof", 2500, 7700),
        ("sdk-vms", 8000, 18300),
        ("sdk-iframe-flow", 24400, len(sdk)),
    ]:
        file = OUT / "sources" / (name + ".txt")
        file.write_text(
            f"Source: challenge/resources/0484-sdk.js\nCharacter offsets: [{start}, {end})\n\n"
            + sdk[start:end]
        )
        sources.append(
            {
                "name": name,
                "entry": 484,
                "start": start,
                "end": end,
                "file": str(file.relative_to(OUT)),
            }
        )
    write("source-index.json", sources)
    summary = {
        "source_sha256": sha(raw),
        "entries": len(entries),
        "extracted_bodies_verified": verified,
        "hosts": dict(Counter(urlsplit(e["request"]["url"]).hostname for e in entries)),
        "http_versions": dict(Counter(e["request"]["httpVersion"] for e in entries)),
        "decoded_programs": len(programs),
        "decoded_vectors": len(vectors),
        "finalize_count": len(finalize),
        "proofs_validated": sum(
            bool(f["proof_check"] and f["proof_check"]["passes_captured_comparison"])
            for f in finalize
        ),
        "conversations": len(chats),
        "proof_matches_req_response_count": sum(
            c["proof_matches_req_response"] for c in chats
        ),
        "websocket_frame_capture": any(w["websocket_frame_fields"] for w in websocket),
        "integrity_cookie_observation_matches": sum(
            x["nonce_matches_observation"]
            for r in integrity
            for x in r["state_cookie_matches"]
        ),
    }
    write("summary.json", summary)
    for p in OUT.rglob("*"):
        p.chmod(0o700 if p.is_dir() else 0o600)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    previous = os.umask(0o077)
    try:
        main()
    finally:
        os.umask(previous)
