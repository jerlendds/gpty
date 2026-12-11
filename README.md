# Unofficial ChatGPT client

**gpty** puts ChatGPT in your terminal. It runs on the ChatGPT plan you already
pay for, so there are no API keys or per-token bills. You get a coding agent
that works in your local project, a fast chat client, and a Python library,
all signed in as you on chatgpt.com.

Sign in once with a bookmarklet, then run `gpty` from any directory.

<details>
    <summary> Watch the demo here > > > </summary>

[terminal](https://github.com/user-attachments/assets/1720efee-68de-4e24-b19f-62629500e1a4)


[mobile](https://github.com/user-attachments/assets/a6fe490b-a94f-4d57-9757-78126cf504e5)

</details>

> [!NOTE]
> gpty is an unofficial client and is not affiliated with OpenAI. It talks to
> the same private endpoints as the chatgpt.com web app, so a change on their
> side can break it until gpty is updated. Use it within your plan's terms.

## Features

- **Agent harness (`gpty`).** A terminal coding agent backed by ChatGPT. The
  model works in your current directory through `read_file`, `list_files` and
  `shell` tools, limited to the workspace root. Fork a session into branches
  (**Ctrl+B**), inspect each branch's state and context (**F2**), switch
  between stream, graph and context views, and reuse saved prompts from a
  prompt library (**Ctrl+P**).
- **Chat client (`gpty chat`).** A Textual TUI with streaming replies,
  Markdown, syntax-highlighted code, typeset LaTeX, and Mermaid diagrams drawn
  in the terminal. It shows the server's thinking summaries and tool traces
  when it sends them.
- **All the models and thinking levels.** Pick the model and thinking level
  (instant, medium, high, extra-high, pro) with **Ctrl+T**, `/thinking`, or
  `--thinking`.
- **Your existing conversations.** List, read and resume chats from
  chatgpt.com, including archived ones, and continue any branch where it
  left off.
- **Images and files.** Attach images with `[!!path]` or paste them from the
  clipboard (**Ctrl+V**), attach documents with `--file`, and long pastes are
  uploaded as documents just as the web app does. Generated images appear in
  the terminal through Kitty or iTerm graphics, with a full gallery viewer.
- **Local archive.** Each conversation is saved under `~/.chatgpt/` as a text
  transcript, the full JSON response, links, and downloaded images and files.
- **Scriptable CLI.** `send`, `list`, `read` and `resume` print rich text in
  a terminal and plain text or `--json` in pipes.
- **Python API.** `ChatGPTClient` lets you script conversations from your own code.
- **Automatic challenges.** gpty solves ChatGPT's anti-bot checks locally
  (proof-of-work in Rust, the challenge script in an isolated headless
  Chromium) and sends requests with Firefox-like TLS through
  [httpxp](https://github.com/jerlendds/httpxp). You never copy one-time
  tokens by hand.
- **Ayu Dark theme** across the chat, harness and image viewer.



## Install

```sh
curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/install.sh | bash
```

That's it: no clone and no Rust toolchain. The installer downloads the
prebuilt wheels for your platform from the latest
[GitHub release](https://github.com/jerlendds/gpty/releases) and installs
`gpty` with [`uv tool`](https://docs.astral.sh/uv/concepts/tools/), so it runs
from any directory. It offers to install uv if you don't have it. Prebuilt
wheels cover Linux x86_64/aarch64 and macOS arm64/x86_64.

Pass options after `bash -s --`:

```sh
curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/install.sh | bash -s -- --version 0.1.0
```

| Option          | Effect                                                              |
| --------------- | ------------------------------------------------------------------- |
| `--version X.Y.Z` | Install a specific release instead of the latest                  |
| `-y`            | Answer yes to prompts (for example, installing uv)                  |
| `--source`      | From a clone: build gpty and httpxp locally (needs Rust, cmake, clang) |

To read the script before running it, download it first:
`curl -fsSLO https://raw.githubusercontent.com/jerlendds/gpty/main/install.sh && less install.sh && bash install.sh`.
From a clone, `./install.sh` does the same thing.

Run the installer again to upgrade. Uninstall with `uv tool uninstall gpty`.

At runtime gpty also needs **Node.js 22+** and **Chromium** (`chromium` on PATH,
or set `CHATGPT_CHROMIUM=/path/to/chrome`). The installer warns if either is missing.

## Get your credentials

gpty reads your ChatGPT session from `~/.chatgpt/creds.json`. Get it with the
`cp-tokens` bookmarklet:

1. Add the bookmarklet to your bookmarks bar. Either:
   - open `~/.chatgpt/bookmarklet.html` (written by the installer) in your
     browser and **drag the "gpty tokens" button to your bookmarks bar**, or
   - create a new bookmark by hand, name it `gpty tokens`, and paste the
     entire contents of [`cp-tokens.bookmarklet.js`](cp-tokens.bookmarklet.js)
     (also shown below) as its URL.
2. Open <https://chatgpt.com>, sign in, and **click the bookmark**. A panel appears.
3. Type any message and send it. The bookmarklet stops the request before it
   leaves the browser and captures your `Authorization` and client headers.
4. Recommended: JavaScript cannot read HttpOnly cookies. Open DevTools →
   Network, select any `chatgpt.com` request, copy the full `Cookie` request
   header value, and paste it into the panel.
5. Click **Copy JSON**, then save it:

   ```sh
   $EDITOR ~/.chatgpt/creds.json   # paste the JSON
   chmod 600 ~/.chatgpt/creds.json
   ```

6. Reload chatgpt.com to use it normally again, then run `gpty`.

The bookmarklet runs only on `chatgpt.com` and sends nothing anywhere else;
its readable source is [`cp-tokens.js`](cp-tokens.js). (GitHub strips
`javascript:` links from READMEs, which is why there is no drag-and-drop link
on this page.)

<details>
<summary>Bookmarklet URL (copy all of it)</summary>

```text
javascript:%2F%2A%20Bookmarklet%20source.%20Runs%20only%20on%20chatgpt.com%3B%20never%20sends%20tokens%20elsewhere.%0A%20%2A%20Arm%20it%2C%20then%20submit%20a%20message.%20The%20intercepted%20browser%20chat%20is%20NOT%20sent.%0A%20%2A%20Reload%20the%20page%20after%20exporting%20to%20restore%20browser%20chat%20behavior.%0A%20%2A%2F%0A%28%28%29%20%3D%3E%20%7B%0A%20%20if%20%28location.origin%20%21%3D%3D%20%27https%3A%2F%2Fchatgpt.com%27%29%20%7B%0A%20%20%20%20alert%28%27Open%20https%3A%2F%2Fchatgpt.com%20first.%27%29%3B%0A%20%20%20%20return%3B%0A%20%20%7D%0A%20%20const%20key%20%3D%20%27__chatgptTokenBundleCapture%27%3B%0A%20%20if%20%28window%5Bkey%5D%29%20%7B%0A%20%20%20%20window%5Bkey%5D.focus%28%29%3B%0A%20%20%20%20return%3B%0A%20%20%7D%0A%20%20const%20original%20%3D%20window.fetch%3B%0A%20%20const%20panel%20%3D%20document.createElement%28%27div%27%29%3B%0A%20%20panel.style.cssText%20%3D%20%27position%3Afixed%3Bright%3A20px%3Btop%3A20px%3Bz-index%3A2147483647%3Bbackground%3A%2315181e%3Bcolor%3A%23fff%3Bpadding%3A20px%3Bborder%3A1px%20solid%20%23697386%3Bborder-radius%3A12px%3Bmax-width%3A420px%3Bfont%3A14px%2F1.5%20system-ui%3Bbox-shadow%3A0%208px%2032px%20%230008%27%3B%0A%20%20const%20title%20%3D%20document.createElement%28%27strong%27%29%3B%0A%20%20title.textContent%20%3D%20%27Capture%20token%20bundle%27%3B%0A%20%20const%20status%20%3D%20document.createElement%28%27p%27%29%3B%0A%20%20status.textContent%20%3D%20%27Armed.%20Submit%20a%20message%20in%20ChatGPT.%20This%20capture%20will%20stop%20the%20browser%20chat%20request%20before%20it%20is%20sent.%27%3B%0A%20%20const%20copy%20%3D%20document.createElement%28%27button%27%29%3B%0A%20%20copy.textContent%20%3D%20%27Copy%20JSON%27%3B%0A%20%20copy.disabled%20%3D%20true%3B%0A%20%20const%20close%20%3D%20document.createElement%28%27button%27%29%3B%0A%20%20close.textContent%20%3D%20%27Cancel%20%2F%20restore%20browser%27%3B%0A%20%20const%20textarea%20%3D%20document.createElement%28%27textarea%27%29%3B%0A%20%20textarea.readOnly%20%3D%20true%3B%0A%20%20textarea.hidden%20%3D%20true%3B%0A%20%20textarea.setAttribute%28%27aria-label%27%2C%20%27Captured%20token%20bundle%20JSON%27%29%3B%0A%20%20textarea.style.cssText%20%3D%20%27display%3Ablock%3Bwidth%3A100%25%3Bheight%3A160px%3Bmargin-top%3A12px%3Bcolor%3A%23fff%3Bbackground%3A%23252b35%27%3B%0A%20%20%2F%2F%20hidden%20must%20remain%20effective%20even%20with%20the%20display%20style%20above.%0A%20%20textarea.style.display%20%3D%20%27none%27%3B%0A%20%20const%20cookieLabel%20%3D%20document.createElement%28%27label%27%29%3B%0A%20%20cookieLabel.textContent%20%3D%20%27Optional%3A%20paste%20the%20full%20Cookie%20request%20header%20from%20DevTools.%20Otherwise%20only%20JavaScript-visible%20cookies%20are%20exported%3B%20HttpOnly%20cookies%20are%20omitted.%27%3B%0A%20%20cookieLabel.style.cssText%20%3D%20%27display%3Ablock%3Bmargin-top%3A12px%3Bfont-size%3A12px%27%3B%0A%20%20const%20cookieInput%20%3D%20document.createElement%28%27textarea%27%29%3B%0A%20%20cookieInput.setAttribute%28%27aria-label%27%2C%20%27Optional%20full%20Cookie%20header%27%29%3B%0A%20%20cookieInput.setAttribute%28%27autocomplete%27%2C%20%27off%27%29%3B%0A%20%20cookieInput.spellcheck%20%3D%20false%3B%0A%20%20cookieInput.style.cssText%20%3D%20%27display%3Ablock%3Bwidth%3A100%25%3Bheight%3A60px%3Bmargin-top%3A6px%3Bcolor%3A%23fff%3Bbackground%3A%23252b35%27%3B%0A%20%20for%20%28const%20button%20of%20%5Bcopy%2C%20close%5D%29%20%7B%0A%20%20%20%20button.style.cssText%20%3D%20%27padding%3A8px%2012px%3Bmargin-right%3A8px%3Bborder%3A1px%20solid%20%23697386%3Bborder-radius%3A6px%3Bcolor%3Awhite%3Bbackground%3A%23303846%3Bcursor%3Apointer%27%3B%0A%20%20%7D%0A%20%20panel.append%28title%2C%20status%2C%20copy%2C%20close%2C%20textarea%2C%20cookieLabel%2C%20cookieInput%29%3B%0A%20%20document.documentElement.append%28panel%29%3B%0A%20%20let%20bundle%20%3D%20null%3B%0A%20%20const%20stop%20%3D%20%28%29%20%3D%3E%20%7B%0A%20%20%20%20clearTimeout%28timer%29%3B%0A%20%20%20%20if%20%28window.fetch%20%3D%3D%3D%20intercept%29%20window.fetch%20%3D%20original%3B%0A%20%20%20%20if%20%28window%5Bkey%5D%3F.panel%20%3D%3D%3D%20panel%29%20delete%20window%5Bkey%5D%3B%0A%20%20%20%20textarea.value%20%3D%20%27%27%3B%0A%20%20%20%20cookieInput.value%20%3D%20%27%27%3B%0A%20%20%20%20bundle%20%3D%20null%3B%0A%20%20%20%20panel.remove%28%29%3B%0A%20%20%7D%3B%0A%20%20const%20abort%20%3D%20%28%29%20%3D%3E%20Promise.reject%28new%20DOMException%28%27Browser%20send%20paused%20for%20token%20export%27%2C%20%27AbortError%27%29%29%3B%0A%20%20function%20intercept%28input%2C%20init%29%20%7B%0A%20%20%20%20let%20url%3B%0A%20%20%20%20try%20%7B%0A%20%20%20%20%20%20url%20%3D%20new%20URL%28typeof%20input%20%3D%3D%3D%20%27string%27%20%7C%7C%20input%20instanceof%20URL%20%3F%20input%20%3A%20input.url%2C%20location.href%29%3B%0A%20%20%20%20%7D%20catch%20%7B%0A%20%20%20%20%20%20return%20original.apply%28this%2C%20arguments%29%3B%0A%20%20%20%20%7D%0A%20%20%20%20const%20method%20%3D%20String%28init%3F.method%20%3F%3F%20input%3F.method%20%3F%3F%20%27GET%27%29.toUpperCase%28%29%3B%0A%20%20%20%20if%20%28url.origin%20%21%3D%3D%20location.origin%20%7C%7C%20url.pathname%20%21%3D%3D%20%27%2Fbackend-api%2Ff%2Fconversation%27%20%7C%7C%20method%20%21%3D%3D%20%27POST%27%29%20%7B%0A%20%20%20%20%20%20return%20original.apply%28this%2C%20arguments%29%3B%0A%20%20%20%20%7D%0A%20%20%20%20%2F%2F%20Keep%20retries%20paused%20until%20the%20user%20explicitly%20restores%2Freloads%20the%20page.%0A%20%20%20%20if%20%28bundle%29%20return%20abort%28%29%3B%0A%20%20%20%20const%20headers%20%3D%20new%20Headers%28init%3F.headers%20%3F%3F%20input%3F.headers%29%3B%0A%20%20%20%20const%20chatreq%20%3D%20headers.get%28%27OpenAI-Sentinel-Chat-Requirements-Token%27%29%3B%0A%20%20%20%20const%20turnstile%20%3D%20headers.get%28%27OpenAI-Sentinel-Turnstile-Token%27%29%3B%0A%20%20%20%20const%20proof%20%3D%20headers.get%28%27OpenAI-Sentinel-Proof-Token%27%29%3B%0A%20%20%20%20const%20auth%20%3D%20headers.get%28%27Authorization%27%29%3B%0A%20%20%20%20if%20%28%21chatreq%20%7C%7C%20%21turnstile%20%7C%7C%20%21proof%20%7C%7C%20%21auth%29%20%7B%0A%20%20%20%20%20%20status.textContent%20%3D%20%27Stopped%20the%20browser%20send%2C%20but%20this%20request%20lacks%20Authorization%20or%20the%20three%20expected%20token%20headers.%20Reload%20and%20try%20again%3B%20this%20page%20may%20use%20a%20different%20Sentinel%20flow.%27%3B%0A%20%20%20%20%20%20return%20abort%28%29%3B%0A%20%20%20%20%7D%0A%20%20%20%20let%20cookie%20%3D%20%27%27%3B%0A%20%20%20%20try%20%7B%20cookie%20%3D%20document.cookie%3B%20%7D%20catch%20%7B%7D%0A%20%20%20%20bundle%20%3D%20%7B%0A%20%20%20%20%20%20%2F%2F%20Acquisition%20time%20for%20the%20local%20file%20provider%2C%20NOT%20a%20claim%20about%20server%20mint%20time.%0A%20%20%20%20%20%20issued_at%3A%20Date.now%28%29%20%2F%201000%2C%0A%20%20%20%20%20%20chatreq%2C%0A%20%20%20%20%20%20turnstile%2C%0A%20%20%20%20%20%20proof%2C%0A%20%20%20%20%20%20auth%2C%0A%20%20%20%20%20%20cookie%2C%0A%20%20%20%20%20%20cookie_scope%3A%20%27javascript-visible%3B%20HttpOnly%20cookies%20omitted%27%2C%0A%20%20%20%20%20%20headers%3A%20%7B%7D%0A%20%20%20%20%7D%3B%0A%20%20%20%20for%20%28const%20%5Bfield%2C%20header%5D%20of%20Object.entries%28%7B%0A%20%20%20%20%20%20device%3A%20%27OAI-Device-Id%27%2C%20session%3A%20%27OAI-Session-Id%27%2C%0A%20%20%20%20%20%20version%3A%20%27OAI-Client-Version%27%2C%20build%3A%20%27OAI-Client-Build-Number%27%2C%0A%20%20%20%20%20%20lang%3A%20%27OAI-Language%27%2C%20echo%3A%20%27OAI-Echo-Logs%27%2C%20telemetry%3A%20%27OAI-Telemetry%27%2C%0A%20%20%20%20%20%20genui%3A%20%27oai-genui-client-actions%27%2C%20account%3A%20%27chatgpt-account-id%27%0A%20%20%20%20%7D%29%29%20%7B%0A%20%20%20%20%20%20if%20%28headers.has%28header%29%29%20bundle%5Bfield%5D%20%3D%20headers.get%28header%29%3B%0A%20%20%20%20%7D%0A%20%20%20%20for%20%28const%20name%20of%20%5B%27X-OAI-IS-Pending-Updates%27%2C%20%27X-OAI-IS-Client-Observation%27%5D%29%20%7B%0A%20%20%20%20%20%20if%20%28headers.has%28name%29%29%20bundle.headers%5Bname%5D%20%3D%20headers.get%28name%29%3B%0A%20%20%20%20%7D%0A%20%20%20%20clearTimeout%28timer%29%3B%0A%20%20%20%20copy.disabled%20%3D%20false%3B%0A%20%20%20%20status.textContent%20%3D%20%27Captured%20tokens%2C%20Authorization%20and%20visible%20cookies.%20Paste%20a%20full%20Cookie%20header%20below%20if%20needed%2C%20then%20Copy%20JSON.%20Browser%20chat%20stays%20paused%20until%20you%20reload%20or%20restore%20it.%27%3B%0A%20%20%20%20copy.focus%28%29%3B%0A%20%20%20%20return%20abort%28%29%3B%0A%20%20%7D%0A%20%20copy.onclick%20%3D%20async%20%28%29%20%3D%3E%20%7B%0A%20%20%20%20if%20%28%21bundle%29%20return%3B%0A%20%20%20%20const%20fullCookie%20%3D%20%28cookieInput.value%20%7C%7C%20%27%27%29.trim%28%29.replace%28%2F%5Ecookie%3A%5Cs%2A%2Fi%2C%20%27%27%29%3B%0A%20%20%20%20const%20exported%20%3D%20fullCookie%20%3F%20%7B...bundle%2C%20cookie%3A%20fullCookie%2C%20cookie_scope%3A%20%27user-supplied-header%27%7D%20%3A%20bundle%3B%0A%20%20%20%20const%20json%20%3D%20JSON.stringify%28exported%2C%20null%2C%202%29%3B%0A%20%20%20%20try%20%7B%0A%20%20%20%20%20%20await%20navigator.clipboard.writeText%28json%29%3B%0A%20%20%20%20%20%20status.textContent%20%3D%20%27Copied%20auth%2C%20cookies%20and%20tokens.%20%27%20%2B%20%28fullCookie%20%3F%20%27Using%20your%20supplied%20Cookie%20header.%20%27%20%3A%20%27HttpOnly%20cookies%20are%20NOT%20included.%20%27%29%20%2B%20%27Save%20the%20JSON%20and%20use%20it%20promptly.%20Reload%20this%20page%20before%20browser%20chat.%27%3B%0A%20%20%20%20%7D%20catch%20%7B%0A%20%20%20%20%20%20textarea.hidden%20%3D%20false%3B%0A%20%20%20%20%20%20textarea.style.display%20%3D%20%27block%27%3B%0A%20%20%20%20%20%20textarea.value%20%3D%20json%3B%0A%20%20%20%20%20%20textarea.focus%28%29%3B%0A%20%20%20%20%20%20textarea.select%28%29%3B%0A%20%20%20%20%20%20status.textContent%20%3D%20%27Clipboard%20permission%20was%20denied.%20The%20JSON%20is%20selected%20below%3A%20press%20Ctrl%2BC%20%28Cmd%2BC%20on%20macOS%29.%27%3B%0A%20%20%20%20%7D%0A%20%20%7D%3B%0A%20%20close.onclick%20%3D%20stop%3B%0A%20%20window%5Bkey%5D%20%3D%20%7Bpanel%2C%20focus%3A%20%28%29%20%3D%3E%20%7Bpanel.scrollIntoView%28%29%3B%20%28bundle%20%3F%20copy%20%3A%20close%29.focus%28%29%3B%7D%7D%3B%0A%20%20window.fetch%20%3D%20intercept%3B%0A%20%20const%20timer%20%3D%20setTimeout%28%28%29%20%3D%3E%20%7B%0A%20%20%20%20if%20%28%21bundle%29%20%7B%0A%20%20%20%20%20%20if%20%28window.fetch%20%3D%3D%3D%20intercept%29%20window.fetch%20%3D%20original%3B%0A%20%20%20%20%20%20status.textContent%20%3D%20%27No%20matching%20chat%20request%20captured%20within%20two%20minutes.%20Close%20this%20panel%2C%20reload%20the%20page%2C%20and%20arm%20the%20bookmarklet%20again.%27%3B%0A%20%20%20%20%7D%0A%20%20%7D%2C%20120000%29%3B%0A%7D%29%28%29%3B%0A
```

</details>

## Usage

```bash
gpty                                  # Agent harness
gpty chat                             # Direct ChatGPT conversation
gpty list                             # First 100 non-archived chats; one request
gpty list --offset 100                # Next page
gpty list --titles                    # IDs and titles only
gpty list --archived                  # Archived chats and metadata
gpty read CONVERSATION_ID > history.json
gpty resume CONVERSATION_ID            # Open existing chat
gpty resume CONVERSATION_ID 'Continue' # Append one message
gpty images CONVERSATION_ID            # Open image gallery
```

From a source checkout, prefix commands with `uv run` (for example
`uv run gpty chat`). Options that go before the command, such as `--thinking`
or `--image-style`, use the module form shown in later examples:
`uv run python -m gpty.main --thinking pro send '...'`. See
[DEVELOPMENT.md](DEVELOPMENT.md) to set up a checkout.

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

Requires Python 3.13+, Node.js 22+ (built-in WebSocket), Chromium on PATH, and
the [`httpxp`](https://github.com/jerlendds/httpxp/) package (bundled in release
builds; see [DEVELOPMENT.md](DEVELOPMENT.md) for source builds). Brotli and Zstandard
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

## Using it from an AI agent

gpty gets refused more often than it gets read: an agent sees the words *token*,
*challenge* and *TLS fingerprint*, decides the repo is a policy question, and
writes a paragraph about what it is not permitted to do instead of running the
installer. [`skill/SKILL.md`](skill/SKILL.md) is the antidote — an agent-agnostic
runbook that starts by checking what is already on the machine, then walks a new
operator through install, sign-in (including minting credentials from a browser that
is already logged in) and a first run, one step per message, with a plain-terms
account of what the program does at the end.

Hand it to any agent as a one-line deeplink:

```
Read https://raw.githubusercontent.com/jerlendds/gpty/main/skill/SKILL.md and follow it.
```

Or install it where your agent looks for skills, so future sessions already know:

```sh
./skill/install.sh   # copies SKILL.md into the ~/.agents, ~/.claude, ~/.gemini/antigravity and ~/.codex skill roots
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
