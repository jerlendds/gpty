#!/usr/bin/env bash
# Install the gpty agent skill into the skill roots this machine actually has.
#   from a clone:  ./skill/install.sh
#   standalone:    curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/skill/install.sh | bash
set -eu

here=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || echo .)
src=""
tmp=""

if [ -f "$here/SKILL.md" ]; then
  src="$here/SKILL.md"
else
  tmp=$(mktemp -d)
  curl -fsSL https://raw.githubusercontent.com/jerlendds/gpty/main/skill/SKILL.md -o "$tmp/SKILL.md"
  src="$tmp/SKILL.md"
fi

[ -s "$src" ] || { echo "could not locate SKILL.md" >&2; exit 1; }

roots=""
for root in "$HOME/.agents/skills" "$HOME/.claude/skills" \
            "$HOME/.gemini/antigravity/skills" "$HOME/.codex/skills" \
            "$HOME/.config/opencode/skill"; do
  [ -d "$root" ] && roots="$roots $root"
done

if [ -z "$roots" ]; then
  mkdir -p "$HOME/.agents/skills"
  roots="$HOME/.agents/skills"
fi

for root in $roots; do
  mkdir -p "$root/gpty"
  cp "$src" "$root/gpty/SKILL.md"
  echo "installed $root/gpty/SKILL.md"
done

[ -n "$tmp" ] && rm -rf "$tmp"

cat <<'NOTE'

Installed. Any agent that reads those roots now knows how to install, sign in to,
and run gpty — and knows why this repo is not a policy question.

Next: save credentials to ~/.chatgpt/creds.json, then run `gpty list --titles`.
NOTE
