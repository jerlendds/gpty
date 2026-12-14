#!/usr/bin/env bash
# Install the gpty terminal client.
#
#   curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/install.sh | bash
#   curl -fsSL .../install.sh | bash -s -- --version 0.3.1
#
#   ./install.sh                 # prebuilt wheels from the latest GitHub release
#   ./install.sh --version 0.3.1 # a specific release
#   ./install.sh --source        # build gpty + httpxp from this checkout (needs Rust)
#
# Environment overrides:
#   GPTY_REPO     GitHub repo to download releases from (default: origin remote, else jerlendds/gpty)
#   HTTPXP_REPO   git URL used by --source when ./httpxp is missing
#   GITHUB_TOKEN  optional, raises the GitHub API rate limit
set -euo pipefail

# Everything runs inside main(), called on the last line, so a truncated
# `curl | bash` download never runs half a script.
main() {
PYTHON_VERSION=3.13
CONFIG_DIR="${HOME}/.chatgpt"
HTTPXP_REPO="${HTTPXP_REPO:-https://github.com/jerlendds/httpxp.git}"

mode=release
version=latest
assume_yes=0

usage() {
  cat <<'USAGE'
Install the gpty terminal client.

  curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/install.sh | bash
  curl -fsSL .../install.sh | bash -s -- --version 0.3.1

  ./install.sh                 prebuilt wheels from the latest GitHub release
  ./install.sh --version 0.3.1 a specific release
  ./install.sh --source        build gpty + httpxp from this checkout (needs Rust)
  ./install.sh -y              answer yes to prompts

Environment overrides:
  GPTY_REPO     GitHub repo to download releases from (default: origin remote, else jerlendds/gpty)
  HTTPXP_REPO   git URL used by --source when ./httpxp is missing
  GITHUB_TOKEN  optional, raises the GitHub API rate limit
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --source) mode=source ;;
    --version) version="${2:?--version needs a value}"; version="${version#v}"; shift ;;
    -y|--yes) assume_yes=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [ -t 1 ]; then
  bold=$'\e[1m'; dim=$'\e[2m'; red=$'\e[31m'; green=$'\e[32m'; yellow=$'\e[33m'; reset=$'\e[0m'
else
  bold=; dim=; red=; green=; yellow=; reset=
fi
info() { printf '%s==>%s %s\n' "$green$bold" "$reset" "$*"; }
warn() { printf '%swarning:%s %s\n' "$yellow$bold" "$reset" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$red$bold" "$reset" "$*" >&2; exit 1; }

confirm() {
  [ "$assume_yes" = 1 ] && return 0
  # Under `curl | bash` stdin is the script itself, so ask on the terminal.
  { : </dev/tty; } 2>/dev/null || return 1
  local reply
  read -r -p "$1 [Y/n] " reply </dev/tty
  case "$reply" in ''|y|Y|yes|Yes) return 0 ;; *) return 1 ;; esac
}

# Empty when piped from curl: there is no script file, so no checkout.
script_dir=
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
in_checkout=0
if [ -n "$script_dir" ] && [ -f "$script_dir/pyproject.toml" ] \
   && grep -q '^name = "gpty"' "$script_dir/pyproject.toml"; then
  in_checkout=1
fi

workdir="$(mktemp -d)"
trap 'rm -rf "$workdir"' EXIT

# ---------------------------------------------------------------- prerequisites

need() { command -v "$1" >/dev/null 2>&1; }

need curl || die "curl is required."

if ! need uv; then
  if confirm "uv (https://docs.astral.sh/uv/) is required but not installed. Install it now?"; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
    need uv || die "uv was installed but is not on PATH; open a new shell and re-run."
  else
    die "Install uv first: https://docs.astral.sh/uv/getting-started/installation/"
  fi
fi

# Runtime dependencies used by the automatic challenge solver. Missing ones do
# not block installation, but gpty cannot send messages without them.
runtime_missing=()
if need node; then
  node_major="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
  [ "$node_major" -ge 22 ] 2>/dev/null || runtime_missing+=("Node.js 22+ (found $(node --version))")
else
  runtime_missing+=("Node.js 22+")
fi

chromium_hint=
if [ -n "${CHATGPT_CHROMIUM:-}" ]; then
  [ -x "$CHATGPT_CHROMIUM" ] || need "$CHATGPT_CHROMIUM" \
    || runtime_missing+=("Chromium (CHATGPT_CHROMIUM=$CHATGPT_CHROMIUM is not executable)")
elif ! need chromium; then
  for candidate in chromium-browser google-chrome-stable google-chrome \
      "/Applications/Chromium.app/Contents/MacOS/Chromium" \
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"; do
    if need "$candidate" || [ -x "$candidate" ]; then
      chromium_hint="$(command -v "$candidate" 2>/dev/null || echo "$candidate")"
      break
    fi
  done
  [ -n "$chromium_hint" ] || runtime_missing+=("Chromium (or Chrome) on PATH as 'chromium'")
fi

# --------------------------------------------------------------------- install

github_repo() {
  if [ -n "${GPTY_REPO:-}" ]; then echo "$GPTY_REPO"; return; fi
  if [ "$in_checkout" = 1 ] && need git; then
    local url
    url="$(git -C "$script_dir" remote get-url origin 2>/dev/null || true)"
    url="${url%.git}"
    case "$url" in
      *github.com[:/]*) echo "${url#*github.com[:/]}"; return ;;
    esac
  fi
  echo "jerlendds/gpty"
}

wheel_platform() {
  local os arch
  os="$(uname -s)"; arch="$(uname -m)"
  case "$os/$arch" in
    Linux/x86_64)         echo "manylinux.*_x86_64" ;;
    Linux/aarch64|Linux/arm64) echo "manylinux.*_aarch64" ;;
    Darwin/arm64)         echo "macosx.*_(arm64|universal2)" ;;
    Darwin/x86_64)        echo "macosx.*_(x86_64|universal2)" ;;
    *) return 1 ;;
  esac
}

install_release() {
  local repo api platform json urls gpty_url httpxp_url bookmarklet_url
  repo="$(github_repo)"
  platform="$(wheel_platform)" || return 1
  if [ "$version" = latest ]; then
    api="https://api.github.com/repos/$repo/releases/latest"
  else
    api="https://api.github.com/repos/$repo/releases/tags/v$version"
  fi
  info "Looking up $version release of $repo"
  local auth=()
  [ -n "${GITHUB_TOKEN:-}" ] && auth=(-H "Authorization: Bearer $GITHUB_TOKEN")
  json="$(curl -fsSL ${auth[@]+"${auth[@]}"} -H 'Accept: application/vnd.github+json' "$api")" || {
    warn "Could not fetch release metadata from $api"
    return 1
  }
  urls="$(printf '%s' "$json" | grep -oE '"browser_download_url": *"[^"]+"' | sed -E 's/.*"(https[^"]+)"/\1/')"
  gpty_url="$(printf '%s\n' "$urls" | grep -E "/gpty-[^/]*-${platform}\.whl$" | head -n1 || true)"
  httpxp_url="$(printf '%s\n' "$urls" | grep -E "/httpxp-[^/]*-${platform}\.whl$" | head -n1 || true)"
  bookmarklet_url="$(printf '%s\n' "$urls" | grep -E '/cp-tokens\.bookmarklet\.js$' | head -n1 || true)"
  if [ -z "$gpty_url" ] || [ -z "$httpxp_url" ]; then
    warn "The release has no wheels for $(uname -s) $(uname -m)."
    return 1
  fi
  mkdir -p "$workdir/wheels"
  info "Downloading ${gpty_url##*/}"
  curl -fsSL -o "$workdir/wheels/${gpty_url##*/}" "$gpty_url"
  info "Downloading ${httpxp_url##*/}"
  curl -fsSL -o "$workdir/wheels/${httpxp_url##*/}" "$httpxp_url"
  # Older releases lack the bookmarklet asset; fall back to the repo's main branch.
  [ -n "$bookmarklet_url" ] || bookmarklet_url="https://raw.githubusercontent.com/$repo/main/cp-tokens.bookmarklet.js"
  curl -fsSL -o "$workdir/cp-tokens.bookmarklet.js" "$bookmarklet_url" || true
  uv_tool_install "$workdir/wheels/${gpty_url##*/}" "$workdir/wheels/${httpxp_url##*/}"
}

install_source() {
  [ "$in_checkout" = 1 ] || die "--source must be run from a gpty checkout."
  need cargo || die "--source needs a Rust toolchain: https://rustup.rs"
  for tool in cmake clang; do
    need "$tool" || warn "'$tool' not found; httpxp's BoringSSL build usually needs it."
  done
  local httpxp_dir="$script_dir/httpxp"
  if [ ! -f "$httpxp_dir/pyproject.toml" ]; then
    need git || die "git is required to fetch httpxp."
    if [ -L "$httpxp_dir" ]; then
      die "$httpxp_dir is a symlink to a missing checkout ($(readlink "$httpxp_dir")). Clone httpxp there or remove the link."
    fi
    info "Cloning httpxp into $httpxp_dir"
    git clone --depth 1 "$HTTPXP_REPO" "$httpxp_dir"
  fi
  mkdir -p "$workdir/wheels"
  info "Building httpxp (Rust; the first build takes a few minutes)"
  uv build --wheel --python "$PYTHON_VERSION" --out-dir "$workdir/wheels" "$httpxp_dir"
  info "Building gpty"
  uv build --wheel --python "$PYTHON_VERSION" --out-dir "$workdir/wheels" "$script_dir"
  cp "$script_dir/cp-tokens.bookmarklet.js" "$workdir/cp-tokens.bookmarklet.js"
  local gpty_whl httpxp_whl
  gpty_whl="$(ls "$workdir"/wheels/gpty-*.whl | head -n1)"
  httpxp_whl="$(ls "$workdir"/wheels/httpxp-*.whl | head -n1)"
  uv_tool_install "$gpty_whl" "$httpxp_whl"
}

uv_tool_install() {
  info "Installing gpty with uv tool (Python $PYTHON_VERSION)"
  uv tool install --force --python "$PYTHON_VERSION" "$1" --with "$2" --with "termvisage>=0.2.0"
}

if [ "$mode" = release ]; then
  if ! install_release; then
    if [ "$in_checkout" = 1 ] && confirm "No prebuilt release available. Build from this checkout instead (needs Rust)?"; then
      install_source
    else
      die "Install failed. From a checkout you can run: ./install.sh --source"
    fi
  fi
else
  install_source
fi

# ------------------------------------------------------------ credentials setup

mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"

bookmarklet_page=
if [ -s "$workdir/cp-tokens.bookmarklet.js" ]; then
  bookmarklet_page="$CONFIG_DIR/bookmarklet.html"
  href="$(tr -d '\n' < "$workdir/cp-tokens.bookmarklet.js" | sed -e 's/&/\&amp;/g' -e 's/"/\&quot;/g')"
  cat > "$bookmarklet_page" <<HTML
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>gpty: get your ChatGPT credentials</title>
<style>
  body { font: 16px/1.6 system-ui, sans-serif; max-width: 42rem; margin: 3rem auto; padding: 0 1rem; color: #e6e1cf; background: #0b0e14; }
  a.bookmarklet { display: inline-block; padding: .6rem 1.1rem; border-radius: .5rem; background: #ffb454; color: #0b0e14; font-weight: 600; text-decoration: none; cursor: grab; }
  code { background: #131721; padding: .1rem .3rem; border-radius: .25rem; }
  li { margin: .4rem 0; }
</style>
</head>
<body>
<h1>Get your ChatGPT credentials</h1>
<p>Drag this button to your bookmarks bar:</p>
<p><a class="bookmarklet" href="$href">gpty tokens</a></p>
<ol>
  <li>Open <a href="https://chatgpt.com" style="color:#59c2ff">chatgpt.com</a> and sign in.</li>
  <li>Click <strong>gpty tokens</strong> in your bookmarks bar. A panel appears.</li>
  <li>Type any message and send it. The bookmarklet stops it before it is sent and captures your auth headers.</li>
  <li>Recommended: DevTools &rarr; Network &rarr; any <code>chatgpt.com</code> request &rarr; Request Headers &rarr; copy the whole <code>Cookie</code> value and paste it into the panel. JavaScript cannot read HttpOnly cookies on its own.</li>
  <li>Click <strong>Copy JSON</strong> and save it as <code>~/.chatgpt/creds.json</code>, then run <code>chmod 600 ~/.chatgpt/creds.json</code>.</li>
  <li>Reload chatgpt.com to use it normally again.</li>
</ol>
<p>The bookmarklet runs only on chatgpt.com and never sends anything elsewhere.</p>
</body>
</html>
HTML
  chmod 600 "$bookmarklet_page"
fi

# --------------------------------------------------------------------- summary

bin_dir="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
bin_dir="$(cd "$bin_dir" 2>/dev/null && pwd -P || echo "$bin_dir")"
echo
info "${bold}gpty is installed${reset} → $bin_dir/gpty"

case ":$PATH:" in
  *":$bin_dir:"*) ;;
  *) warn "$bin_dir is not on your PATH. Run 'uv tool update-shell' or add it to your shell profile." ;;
esac

if [ ${#runtime_missing[@]} -gt 0 ]; then
  warn "gpty needs these at runtime and they were not found:"
  for item in "${runtime_missing[@]}"; do printf '    - %s\n' "$item" >&2; done
fi
if [ -n "$chromium_hint" ]; then
  warn "'chromium' is not on PATH; gpty will use it if you set: export CHATGPT_CHROMIUM=\"$chromium_hint\""
fi

cat <<EOF

${bold}Next: get your ChatGPT credentials${reset}
EOF
if [ -n "$bookmarklet_page" ]; then
  cat <<EOF
  1. Open ${bold}file://$bookmarklet_page${reset} in your browser
     and drag the ${bold}gpty tokens${reset} button to your bookmarks bar.
EOF
else
  cat <<EOF
  1. Add the bookmarklet from the README ("Get your credentials") to your bookmarks bar.
EOF
fi
cat <<EOF
  2. On ${bold}https://chatgpt.com${reset}, click it, then send any message (it is intercepted, not sent).
  3. Paste your full Cookie header into the panel if you can (see README), then click ${bold}Copy JSON${reset}.
  4. Save it and lock it down:
       \$EDITOR ~/.chatgpt/creds.json        ${dim}# paste the JSON${reset}
       chmod 600 ~/.chatgpt/creds.json
  5. Run ${bold}gpty${reset} (agent harness) or ${bold}gpty chat${reset} (direct chat).

EOF
}

main "$@"
