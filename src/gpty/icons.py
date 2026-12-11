"""The glyphs of the workspace: one color, one cell, no special font.

Anything a terminal might draw as a color emoji or two cells wide is left out.
That includes U+2630, the usual hamburger, which Unicode 16 made wide; the
terminals that follow it would push the rest of its row out of line.
"""

MENU = "≡"
CLOSE = "×"
NEW = "⊕"
SEND = "➤"
STOP = "■"
HISTORY = "◷"
SEARCH = "⌕"
ATTACH = "⊞"
UNDO = "↶"
COPY = "⧉"
PROMPTS = "▤"  # the prompt library; ❯ stays free for running a prompt

USER = "◉"
ASSISTANT = "✦"
TOOL = "⌬"
RESULT = "↳"
SYSTEM = "§"
COMPACT = "≋"
ERROR = "✗"
THOUGHT = "∿"

STREAM = "≈"
BRANCH = "⊶"
CONTEXT = "⌗"

EXPAND = "▸"
COLLAPSE = "▾"
ACTIVE = "●"
INACTIVE = "○"
SELECTED = "⊙"
DISABLED = "⊘"

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
