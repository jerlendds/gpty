# Development

## Why httpxp has to be checked out

gpty does all of its HTTP through [httpxp](https://github.com/jerlendds/httpxp)
(`src/gpty/api.py`), a Rust/PyO3 HTTP client with browser TLS emulation.
httpxp is not published on PyPI, so `pyproject.toml` declares it as a
[uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/) member
at `./httpxp`:

```toml
[tool.uv.workspace]
members = ["httpxp"]

[tool.uv.sources]
httpxp = { workspace = true }
```

`./httpxp` is gitignored. Put a checkout of httpxp there before running
`uv sync`. Release builds do the same: the release workflow checks out
`jerlendds/httpxp` (`master`) into `./httpxp` and ships its wheel next to
gpty's.

## Setup

Prerequisites:

- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Rust via [rustup](https://rustup.rs). httpxp sets `rust-version = 1.98`.
- `cmake` and `clang` for BoringSSL, which httpxp's `wreq` dependency builds
- Node.js 22+ and Chromium, used at runtime by the challenge solver

Clone both repos. Either clone httpxp into the gpty checkout:

```sh
git clone https://github.com/jerlendds/gpty && cd gpty
git clone https://github.com/jerlendds/httpxp httpxp
```

Or keep httpxp next to gpty and symlink it. This is handy if you also work on httpxp:

```sh
git clone https://github.com/jerlendds/gpty
git clone https://github.com/jerlendds/httpxp
cd gpty && ln -s ../httpxp httpxp
```

Then:

```sh
uv sync            # builds httpxp and gpty's Rust extension; installs dev tools
uv run gpty        # run from the checkout
```

After you change `rust/lib.rs`, run `uv sync --reinstall-package gpty` to
rebuild the `gpty._pow` extension. After you change httpxp, run
`uv sync --reinstall-package httpxp`.

## Tests

```sh
uv run python -m pytest tests
```

Tests never need real credentials. Do not point them at a real `creds.json`.

## Installing your working copy

```sh
./install.sh --source
```

This builds wheels for httpxp and gpty from the checkout and installs them with
`uv tool install`, the same way end users get them. The installed `gpty` lands
in `~/.local/bin`. A `uv run` or an activated `.venv` still uses the checkout.

## Private material

Never commit or package these:

- `creds.json`, `tokens*.json`, `credentials*.json`, `.env*`
- `*.har` browser captures
- the root `/challenge/` directory (extracted HAR resources with session data)

`.gitignore` covers all of them, and `[tool.maturin] exclude` keeps them out of
wheels. `src/gpty/challenge/` is different: it is source code that ships in the
package (the challenge runtime and interpreter) and holds no captured data.

## Releases

`.github/workflows/release.yml` runs on every push to `main`:

1. It reads the newest `vX.Y.Z` tag and bumps it based on the commit messages
   since that tag:
   - `#major` or `BREAKING CHANGE` bumps major
   - `#minor` or a `feat:` subject bumps minor
   - anything else bumps patch

   The first release uses the version in `pyproject.toml`.
2. It writes that version into `pyproject.toml` and `Cargo.toml`, in CI only.
   Nothing is committed back; the tag is the source of truth.
3. It builds abi3 wheels for gpty and httpxp on Linux x86_64/aarch64
   (manylinux_2_28) and macOS arm64/x86_64, then smoke-tests each one.
4. It creates the GitHub release `vX.Y.Z`, tagged on the pushed commit, with
   every wheel that built plus `install.sh` and `cp-tokens.bookmarklet.js`.
   One platform failing does not block the release: the others still ship,
   and the release notes name the missing platform. Only a run where no
   platform builds at all publishes nothing.

To push without releasing, put `[skip ci]` in the commit message. To force a
bump, run the workflow manually from the Actions tab.

If you change `cp-tokens.js`, regenerate `cp-tokens.bookmarklet.js`
(URL-encode the source, prefixed with `javascript:`). Then update the copy in
the README's "Get your credentials" section to match.
