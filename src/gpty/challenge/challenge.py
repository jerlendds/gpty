"""Per-turn challenge execution using the bundled interpreter."""

from __future__ import annotations

import json
import selectors
import shutil
import subprocess
from pathlib import Path


def captured_runtime(entries):
    """Extract only the inspected config/VM block; fail closed on changed code."""
    from gpty.chatgpt import ChallengeRequired

    for entry in entries:
        source = entry["response"]["content"].get("text", "")
        if "function ePt(e)" in source and "function XPt(e)" in source:
            start = source.index("function ePt(e)")
            end = source.index(",AFt,jFt", start)
            block = source[start:end] + ";"
            break
    else:
        raise ChallengeRequired(
            "Selected HAR does not contain the supported challenge interpreter"
        )
    return (
        """(() => {
      const e=f=>{let done=false;return ()=>{if(!done){done=true;f();}}};
      const ie=()=>{}, rr=()=>{}, Me=()=>crypto.randomUUID();
      const R=(o,k,v)=>Object.defineProperty(o,k,{value:v,writable:true,configurable:true,enumerable:true});
    """
        + block
        + """
      oPt(); R$(); YPt(); kFt();
      window.__challenge={
        requirements:()=>({p:P$.getRequirementsTokenBlocking(),config:P$.getConfig()}),
        solve:async (prepared,p)=>{
          F$(prepared,p);hPt(prepared);
          if(!prepared.turnstile?.required)return null;
          if(!prepared.turnstile.dx)throw Error('Unsupported widget challenge');
          return await QPt(prepared,prepared.turnstile.dx);
        }
      };
      return true;
    })()"""
    )


class AutomaticTokenProvider:
    """Use a Rust PoW; HTTP stays in httpxp."""

    def __init__(self):
        self.process = None

    def check_ready(self):
        from gpty.chatgpt import ChallengeRequired

        if not shutil.which("node"):
            raise ChallengeRequired("Automatic challenges require Node.js on PATH")

    def _call(self, **payload):
        from gpty.chatgpt import ChallengeRequired

        try:
            self.process.stdin.write(json.dumps(payload) + "\n")
            self.process.stdin.flush()
            with selectors.DefaultSelector() as selector:
                selector.register(self.process.stdout, selectors.EVENT_READ)
                if not selector.select(45):
                    raise ChallengeRequired("Challenge browser timed out")
            line = self.process.stdout.readline()
            response = json.loads(line)
            if response.get("error"):
                raise ChallengeRequired(response["error"])
            return response["result"]
        except (OSError, ValueError, KeyError) as exc:
            raise ChallengeRequired("Challenge browser disconnected") from exc

    def _start(self, client):
        from gpty.chatgpt import CONVERSATION, ChallengeRequired

        self.check_ready()
        try:
            source = Path(__file__).with_name("challenge_interpreter.js").read_text()
        except (OSError, UnicodeError) as exc:
            raise ChallengeRequired(
                "Cannot load the bundled challenge interpreter"
            ) from exc
        self.process = subprocess.Popen(
            [
                shutil.which("node"),
                str(Path(__file__).with_name("challenge_runtime.mjs")),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        headers = {k.lower(): v for k, v in client.headers(CONVERSATION)}
        cookie = client.credentials["cookie"]
        if isinstance(cookie, str):
            cookie = dict(
                part.strip().split("=", 1) for part in cookie.split(";") if "=" in part
            )
        cookies = [
            {"name": k, "value": v, "url": "https://chatgpt.com/"}
            for k, v in cookie.items()
        ]
        self._call(
            op="init",
            source=source,
            scripts=[],
            cookies=cookies,
            userAgent=headers["user-agent"],
            language=client.credentials.get("lang", "en-US"),
            build=client.credentials.get("version", ""),
        )

    def __call__(self, client):
        try:
            if self.process is None:
                self._start(client)
            signals = self._call(op="requirements")
            return client.mint_tokens(
                lambda prepared, p: self._call(op="solve", prepared=prepared, p=p),
                requirements_p=signals["p"],
                proof_config=signals["config"],
            )
        except Exception:
            self.close()
            raise

    def close(self):
        if self.process is not None:
            try:
                self.process.stdin.close()
                self.process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait()
            finally:
                self.process.stdout.close()
                self.process = None
