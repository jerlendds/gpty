#!/usr/bin/env python3
"""Mint ~/.chatgpt/creds.json from a Chromium-family browser that is already
signed in to chatgpt.com, so nobody has to touch the bookmarklet.

    uv run --with cryptography python skill/creds-from-chrome.py [--profile PATH]

macOS keeps the cookie key in the login keychain ("Chrome Safe Storage"); the
first run asks for permission to read it. Cookies are AES-128-CBC with a
PBKDF2-SHA1 key derived from that password, and the access token comes from
GET /api/auth/session with those cookies. Everything stays on this machine.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.request

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:156.0) Gecko/20100101 Firefox/156.0"
DEFAULT_PROFILE = "~/Library/Application Support/Google/Chrome/Default"


def keychain_key() -> bytes:
    for account, service in (("Chrome", "Chrome Safe Storage"), ("Chromium", "Chromium Safe Storage")):
        r = subprocess.run(
            ["security", "find-generic-password", "-w", "-a", account, "-s", service],
            capture_output=True,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    sys.exit("could not read the browser cookie key from the keychain")


def decryptor(password: bytes):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    mk = hashlib.pbkdf2_hmac("sha1", password, b"saltysalt", 1003, 16)
    iv = b" " * 16

    def decrypt(encrypted: bytes, host: str) -> str:
        if not encrypted:
            return ""
        if encrypted[:3] not in (b"v10", b"v11"):
            return encrypted.decode("utf-8", "replace")
        dec = Cipher(algorithms.AES(mk), modes.CBC(iv)).decryptor()
        out = dec.update(encrypted[3:]) + dec.finalize()
        if out and 0 < out[-1] <= 16:
            out = out[: -out[-1]]
        host_hash = hashlib.sha256(host.encode()).digest()
        if out[:32] == host_hash:  # Chrome >= schema 24 prefixes the host hash
            out = out[32:]
        return out.decode("utf-8", "replace")

    return decrypt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=DEFAULT_PROFILE)
    ap.add_argument("--out", default="~/.chatgpt/creds.json")
    args = ap.parse_args()

    profile = os.path.expanduser(args.profile)
    src = os.path.join(profile, "Cookies")
    if not os.path.exists(src):
        sys.exit(f"no Cookies database at {src}")

    tmp = "/tmp/gpty-creds-cookies.db"
    shutil.copyfile(src, tmp)
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.exists(src + suffix):
            shutil.copyfile(src + suffix, tmp + suffix)

    decrypt = decryptor(keychain_key())
    jar: dict[str, str] = {}
    con = sqlite3.connect(tmp)
    for host, name, encrypted, plain in con.execute(
        "select host_key,name,encrypted_value,value from cookies where host_key like '%chatgpt%'"
    ):
        if host != "chatgpt.com" and not host.endswith(".chatgpt.com"):
            continue
        value = decrypt(encrypted, host) if encrypted else plain
        if value:
            jar[name] = value
    con.close()

    if not any("session-token" in name for name in jar):
        sys.exit("no chatgpt.com session cookie: sign in to chatgpt.com in this browser first")

    cookie_header = "; ".join(f"{k}={v}" for k, v in jar.items())
    request = urllib.request.Request(
        "https://chatgpt.com/api/auth/session",
        headers={"Cookie": cookie_header, "User-Agent": UA, "Accept": "application/json"},
    )
    session = json.loads(urllib.request.urlopen(request, timeout=30).read().decode())
    token = session.get("accessToken")
    if not token:
        sys.exit("signed in, but /api/auth/session returned no accessToken")

    creds = {
        "auth": token if token.startswith("Bearer ") else "Bearer " + token,
        "cookie": cookie_header,
        "device": jar.get("oai-did", ""),
        "version": "prod",
        "build": "prod",
        "lang": "en-US",
    }
    dest = os.path.expanduser(args.out)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w") as handle:
        json.dump(creds, handle, indent=2)
    os.chmod(dest, 0o600)
    email = (session.get("user") or {}).get("email", "unknown account")
    print(f"wrote {dest} (0600) for {email}")
    print("next: gpty list --titles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
