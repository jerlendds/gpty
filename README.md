# ChatGPT unofficial client

Python API, CLI, and Textual terminal workspace using **httpxp**.
Requests are defined in Python; CLI and TUI operation requires no HAR files.
The inspected challenge interpreter is bundled as a standalone JavaScript asset.

```bash
uv sync
uv run gpty                           # Agent harness
uv run gpty chat                      # Direct ChatGPT conversation
uv run python -m gpty.main list                 # First 100 non-archived chats; one request
uv run python -m gpty.main list --offset 100    # Next page
uv run python -m gpty.main list --titles        # IDs and titles only
uv run python -m gpty.main list --archived      # Archived chats and metadata
uv run python -m gpty.main read CONVERSATION_ID > history.json
uv run python -m gpty.main resume CONVERSATION_ID            # Open existing chat
uv run python -m gpty.main resume CONVERSATION_ID 'Continue' # Append one message
uv run python -m gpty.main images CONVERSATION_ID            # Open image gallery
```

`list` outputs JSON with every conversation item's metadata. `read` returns
the full server JSON, including the message mapping/tree, branches, and metadata.
Both commands use authenticated GET requests without generating turn challenges.
Progress and request timings go to stderr; use `--quiet` to suppress them.
The request timeout defaults to 30 seconds; override with `--timeout SECONDS`.

Terminal replies from `send`/`resume` and history from `read` render rich Markdown,
with Pygments syntax highlighting for fenced code blocks such as `python`,
`bash`, and `json`. The terminal workspace uses the same rendering,
preserving code indentation and wrapping long lines. Unknown or omitted
language tags fall back to plain code. `read --json` retains full server JSON;
redirected/piped output, `--json` output, and saved logs remain plain text.
Set `NO_COLOR=1` to disable colors.
The palette follows the supplied VS Code Ayu Dark colors, including Markdown
headings, links, code backgrounds, and Pygments tokens.
The chat header, prompt, input background, status messages, and error colors also
follow Ayu. The TermVisage gallery uses the same palette for frames, selection,
key hints, and notifications.

Server-returned thinking summaries, reasoning recaps, commentary, and tool text
appear in CLI/TUI replies, resumed history, and saved text logs. Timing is shown
when supplied by the server. No missing trace text is reconstructed.
`send --json` and `resume --json` include `traces`, `messages`, and `display_text`;
`text` remains the final answer. Python callers can inspect `client.last_reply`
for these fields after `send()`.

Downloaded images are previewed with TermVisage after terminal replies and
`read`. In the chat TUI, `/images` opens the conversation's gallery; quit the
viewer to return to the chat. JSON and redirected output never launch previews.
`--no-images` disables automatic previews. TermVisage loads its normal XDG config;
override it with `--image-config FILE` or choose `--image-style auto|block|iterm2|kitty`.
These global flags go before the command, for example:
`uv run python -m gpty.main --image-style block read CONVERSATION_ID`.
For pixel-quality images, automatic selection prefers native Kitty/iTerm protocols
on recognized terminals. VS Code uses iTerm graphics, with image support enabled
in `.vscode/settings.json`; reload an existing terminal if needed. `block` is a
character-cell fallback and will look pixelated regardless of source resolution.
An explicitly supplied image config or non-auto style overrides this selection.
The viewer preserves the original image pixels for native graphics even when
the terminal cannot report pixel dimensions; it does not reduce them to the
character grid before rendering.
Automatic previews show the first frame of animations and time out after 30
seconds; the interactive gallery retains TermVisage's normal viewer controls.
Image-generation streams may finish before their asynchronous result is ready.
If a stream uses an unsupported patch operation, the client drains the stream
and retrieves the submitted turn from conversation history instead of returning
partial text or resending the prompt.
The client waits up to 180 seconds, fetching only that conversation's submitted
turn every two seconds. It never resends the prompt. If the result remains pending,
the error includes the conversation ID for a later `read`. Downloads hosted on
`https://chatgpt.com` use the signed-in session; external downloads and cross-origin
redirects use a separate client without ChatGPT credentials.

Requires Python 3.12+, Node.js 22+ (built-in WebSocket), Chromium on PATH, Rust
for the PyO3 build, and the workspace [`httpxp`](https://github.com/jerlendds/httpxp/) package. Brotli and Zstandard
support match the Firefox Accept-Encoding header.

Optionally set `TZ` to your timezone, the default is UTC.

The CLI and harness use `--credentials` or `CHATGPT_CREDENTIALS` when set.
Otherwise they look for a bundle with auth and cookies in `--tokens`, then
`creds.json` in the current directory or its parents, then
`/tmp/opencode/creds.json` and `~/.chatgpt/creds.json`.
The client requires `auth` and `cookie` and forwards browser metadata such as
`device`, `session`, `version`, `build`, and `lang` when present.
`auth` accepts a token with or without `Bearer `. Cookies use the httpxp jar.
**No issued_at, turnstile, chatreq, proof, or p fields are needed.** Historical
challenge fields in the credential file are ignored by the default provider.

The script creates fresh browser signals, calls Sentinel prepare through
httpxp, computes proof-of-work in Rust, evaluates the returned `dx` with the
captured interpreter, and finalizes the matching challenge. It obtains a fresh
conversation conduit immediately before sending. Chromium supplies an isolated
browser environment; page navigation is fulfilled locally and application HTTP
requests use httpxp. The temporary browser profile is removed on normal exit.
No browser skill, bookmarklet, manual token export, or external solver is used.
The conventional Cloudflare widget fallback (a challenge without `dx`) is not
implemented; both supplied captures and the successful live tests use `dx`.

```python
from gpty import ChatGPTClient

with ChatGPTClient('creds.json') as client:
    print(client.send('Hello'))
    print(client.send('Continue', conversation_id=client.conversation_id))
    print(client.conversation_url)
```

`send(message)` creates a new chat. Passing `conversation_id` continues it using
the previous assistant message ID. Resuming across processes also requires
`parent_message_id` when using `send` directly. `resume` fetches the active branch
and parent ID automatically, restores the chat's model (unless `--model` overrides
it), and displays existing messages in the TUI. `send --json` and `resume --json`
return IDs. `send --conversation-id ID` also fetches the parent automatically
when `--parent-message-id` is omitted.

Attach images by including `[!!path]` in a message. Absolute paths, paths relative
to the current directory, and paths containing spaces work; use single quotes
around the complete message to prevent Bash history expansion of `!!`. Each marker is removed from the
message text and its image is uploaded alongside the remaining text. Multiple
markers and image-only messages are supported (PNG, JPEG, WebP, GIF; 20 MiB each).

```sh
uv run python -m gpty.main send '[!!/absolute/path/photo.png]'
uv run python -m gpty.main send 'Compare [!!images/first.jpg] and [!!images/second.png]'
uv run python -m gpty.main send 'Describe [!!photo.png]' --conversation-id CONVERSATION_ID
```

## Thinking level

The composer's thinking slider exposes the five stops available on chatgpt.com:

| Level        | Model slug         | `thinking_effort` |
| ------------ | ------------------ | ----------------- |
| `instant`    | `gpt-5-6`          | _(omitted)_       |
| `medium`     | `gpt-5-6-thinking` | `standard`        |
| `high`       | `gpt-5-6-thinking` | `extended`        |
| `extra-high` | `gpt-5-6-thinking` | `max`             |
| `pro`        | `gpt-6-pro`        | `standard`        |

Instant and Pro are separate models, so changing the level can change the slug;
instant models omit `thinking_effort` from the request entirely.

```sh
uv run python -m gpty.main --thinking pro send 'Prove it'
uv run python -m gpty.main --thinking instant send 'Quick question'
uv run python -m gpty.main --thinking extra-high --save-thinking send 'Think hard'
```

`--save-thinking` also PATCHes `settings/user_last_used_model_config`, so the web
composer shows the same stop. In either TUI, **Ctrl+T** (or the button beside
Run/Send) picks the model with **↑/↓** and the thinking level with **←/→**; the
choice lasts until you quit and applies from the next request. In the chat TUI, `/thinking` prints the current
level and `/thinking high` changes it. Python callers use
`client.set_thinking('high')`, the per-turn `client.send(..., thinking='pro')`,
or `ChatGPTClient(..., thinking='medium')`; `client.thinking` reads it back.
Only the five names above (in any case or spacing) are accepted, and `resume`
keeps the level the branch was written with.

## Documents and large pastes

Message text longer than 2000 characters is uploaded as a document instead of
being inlined, matching the web composer: the client creates `Pasted markdown.md`,
PUTs it to the signed storage URL, waits for indexing, and references it through
the message's attachment entry (`is_big_paste: true`). The archived transcript
keeps the original text. Control the threshold per invocation:

```sh
uv run python -m gpty.main --no-big-paste send "$(cat long.md)"       # Always inline
uv run python -m gpty.main --big-paste-chars 8000 send "$(cat long.md)"
uv run python -m gpty.main send 'Review these' --file notes.md --file data.csv
```

Attach existing files with `--file PATH` (repeatable). Python callers pass
`documents=` and `big_paste=` to `client.send()`; `big_paste=False` always
inlines. Documents contribute no message part, so the message keeps
`content_type: text`. Unlike images, documents are indexed for retrieval and
their MIME type is resolved from the filename extension.

In the TUI, **Ctrl+V** reads an image from the desktop clipboard and inserts a
`[!!…]` reference into the draft; it falls back to clipboard text. Install `xclip`
for X11 or `wl-paste` (from wl-clipboard) for Wayland. The clipboard must be on
the machine running the TUI. Image snapshots stay available for retries until
exit, when their temporary directory is removed. Ctrl+U clears the draft.
Terminal paste shortcuts usually transfer only text; use Ctrl+V for image bytes.
Bracketed text pastes, including newlines, stay in the draft until you press Enter.

Successful sends, follow-ups, and `read`/`resume` automatically save under
`~/.chatgpt/{active_model}/{conversation_id}/`. Each UTC timestamp gets a
`-log.txt` transcript, `-response.json` with complete returned message data,
`-urls.txt` with returned links, and `-files.json` tracking attachment downloads.
Images and files are saved beside them as `{timestamp}-image.png`,
`{timestamp}-file.pdf`, etc., retaining the actual file type and numbering multiple
assets. Direct asset URLs, file-service IDs, and sandbox download links are handled;
ordinary reference URLs are recorded. Unavailable assets remain in the manifest.
Downloads have a 20-second request timeout and 50 MiB per-file limit. Archive
failures warn without treating a delivered message as an unsuccessful send.
Directories and files are created with private permissions. Python callers can
override the location with `ChatGPTClient(..., archive_root=...)`.

In direct chat, **Enter** sends, **Shift+Enter** (or **Alt+Enter**) inserts a
newline, and **Page Up/Down** scrolls history. **⊕ new** beside the title, or
**Ctrl+N**, starts an empty chat and keeps your draft. **Ctrl+O** attaches a file; **Tab**
moves to the right sidebar, **↑/↓** selects a preview, **Enter** focuses the
preview for scrolling, **Delete** removes a selected draft file, and **Escape**
returns to the composer. **F3** toggles the sidebar. Downloaded images are listed
in the transcript and previewed in the sidebar; `/images` opens the full gallery.

LaTeX in replies is typeset in the transcript. Drag to highlight text and **Ctrl+C**
to copy it; highlighted equations are copied as their LaTeX source.

Use `/new` for a fresh chat, `/resume ID` to switch conversations, or `/help` for
all in-chat commands. Failed sends retain the draft and attachments and are
never automatically retried.

The agent harness keeps **Enter** for newlines and **Ctrl+S** to run. Its sidebar
also contains branches; **Ctrl+B** forks, **F2** opens branch state, and
**Ctrl+P** opens the prompt library.

`/auto` restores automatic challenges. An explicit `--tokens` or `/tokens <path>`
selects the optional external file provider. It reloads per turn, checks any
explicit `expires_at`/`expire_at`, and rejects a previously attempted result.
It does not infer expiry from an arbitrary age cutoff.

## Fidelity and limitations

The inspected challenge interpreter is shipped in `src/challenge_interpreter.js`;
server protocol changes may require updating this asset and the Python request
definitions. The client uses the finalized-token flow. Headers use Firefox 156
application values while TLS uses Firefox151 emulation and the isolated challenge
runtime uses Chromium. This is not byte-identical browser emulation.
Captured observation headers and page script lists are not replayed; supported
observation headers can be supplied by a fresh token provider. Live acceptance
still depends on the current server challenge and signed-in session.

Historical HAR analysis utilities remain available separately. Credentials,
token bundles, HARs, and extracted challenge evidence must remain private.

## Rust proof-of-work

`rust/lib.rs` implements the captured synchronous algorithm: UTF-16 hashing,
wrapping 32-bit arithmetic, JavaScript-compatible JSON serialization, UTF-8 and
base64, nonce/elapsed slots 3 and 9, hexadecimal prefix comparison, the 500,000
attempt limit, result encodings, and seed caching. PyO3 releases the GIL during
nonce search. The default runtime collects browser values for this Rust solver.
Ten original captured proofs are reproduced byte-for-byte with their recorded
config, nonce, and elapsed time; fresh results naturally have different timing.

`gpty.pow.ProofOfWork.get_enforcement_token(prepared, config)` exposes the solver.
`gpty._pow` also provides `run_check`, `solve`, `verify`, `hash_text`,
`stringify_config`, and `requirements_token_blocking` for offline analysis.
