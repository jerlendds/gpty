"""LaTeX typeset in terminal cells: stacked fractions, scripts, and matrices.

``typeset(source)`` lays an equation out over as many rows as it needs;
``typeset(source, inline=True)`` keeps it on one row for use inside a sentence.
Both raise ``LatexError`` for what they cannot read, so callers can fall back
to showing the source.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from rich.cells import cell_len

# Replies are untrusted and drawn on the UI thread.
MAX_SOURCE = 6_000
MAX_DEPTH = 40


class LatexError(ValueError):
    pass


def _table(text: str) -> dict[str, str]:
    words = text.split()
    return dict(zip(words[::2], words[1::2], strict=True))


ORDINARY = _table("""
alpha α beta β gamma γ delta δ epsilon ϵ varepsilon ε zeta ζ eta η theta θ vartheta ϑ
iota ι kappa κ varkappa ϰ lambda λ mu μ nu ν xi ξ omicron ο pi π varpi ϖ rho ρ varrho ϱ
sigma σ varsigma ς tau τ upsilon υ phi ϕ varphi φ chi χ psi ψ omega ω
Gamma Γ Delta Δ Theta Θ Lambda Λ Xi Ξ Pi Π Sigma Σ Upsilon Υ Phi Φ Psi Ψ Omega Ω
infty ∞ partial ∂ nabla ∇ hbar ℏ hslash ℏ ell ℓ wp ℘ Re ℜ Im ℑ aleph ℵ beth ℶ
emptyset ∅ varnothing ∅ forall ∀ exists ∃ nexists ∄ neg ¬ lnot ¬ top ⊤ bot ⊥ angle ∠
measuredangle ∡ triangle △ square □ Box □ blacksquare ■ Diamond ◇ lozenge ◊ star ⋆
clubsuit ♣ diamondsuit ♢ heartsuit ♡ spadesuit ♠ prime ′ backprime ‵ degree ° imath ı
jmath ȷ eth ð mho ℧ dots … ldots … cdots ⋯ vdots ⋮ ddots ⋱ dotsc … dotsb ⋯ dotsm ⋯
dotso … checkmark ✓ dagger † ddagger ‡ S § P ¶ pounds £ euro € flat ♭ sharp ♯ natural ♮
complement ∁ surd √ backslash \\ qedsymbol ∎ qed ∎ therefore ∴ because ∵ AA Å aa å ss ß
ae æ oe œ o ø l ł i ı
""")
BINARY = _table("""
pm ± mp ∓ times × div ÷ cdot · ast ∗ circ ∘ bullet • cap ∩ cup ∪ uplus ⊎ sqcap ⊓ sqcup ⊔
vee ∨ lor ∨ wedge ∧ land ∧ setminus ∖ smallsetminus ∖ wr ≀ oplus ⊕ ominus ⊖ otimes ⊗
oslash ⊘ odot ⊙ amalg ⨿ ltimes ⋉ rtimes ⋊ bowtie ⋈ boxplus ⊞ boxtimes ⊠ veebar ⊻
barwedge ⊼ intercal ⊺ triangleleft ◁ triangleright ▷ bmod mod
""")
RELATION = _table("""
le ≤ leq ≤ leqslant ⩽ ge ≥ geq ≥ geqslant ⩾ ne ≠ neq ≠ equiv ≡ sim ∼ simeq ≃ approx ≈
cong ≅ propto ∝ varpropto ∝ ll ≪ gg ≫ lll ⋘ ggg ⋙ prec ≺ succ ≻ preceq ⪯ succeq ⪰
subset ⊂ supset ⊃ subseteq ⊆ supseteq ⊇ subsetneq ⊊ supsetneq ⊋ nsubseteq ⊈ sqsubseteq ⊑
sqsupseteq ⊒ in ∈ notin ∉ ni ∋ mid ∣ nmid ∤ parallel ∥ nparallel ∦ perp ⟂ vdash ⊢ dashv ⊣
models ⊨ vDash ⊨ Vdash ⊩ asymp ≍ doteq ≐ triangleq ≜ coloneqq ≔ eqqcolon ≕ lesssim ≲
gtrsim ≳ approxeq ≊ to → rightarrow → gets ← leftarrow ← leftrightarrow ↔ Rightarrow ⇒
Leftarrow ⇐ Leftrightarrow ⇔ implies ⟹ impliedby ⟸ iff ⟺ mapsto ↦ longmapsto ⟼
longrightarrow ⟶ longleftarrow ⟵ Longrightarrow ⟹ Longleftarrow ⟸ Longleftrightarrow ⟺
longleftrightarrow ⟷ uparrow ↑ downarrow ↓ updownarrow ↕ Uparrow ⇑ Downarrow ⇓ nearrow ↗
searrow ↘ swarrow ↙ nwarrow ↖ hookrightarrow ↪ hookleftarrow ↩ rightharpoonup ⇀
rightharpoondown ⇁ leftharpoonup ↼ rightleftharpoons ⇌ leftrightharpoons ⇋ rightsquigarrow ⇝
leadsto ⇝ twoheadrightarrow ↠ nrightarrow ↛ lt < gt > colon :
""")
# These take their scripts above and below when there is room.
BIG = _table("""
sum ∑ prod ∏ coprod ∐ bigcup ⋃ bigcap ⋂ bigvee ⋁ bigwedge ⋀ bigoplus ⨁ bigotimes ⨂
bigodot ⨀ biguplus ⨄ bigsqcup ⨆
""")
INTEGRAL = _table("int ∫ iint ∬ iiint ∭ oint ∮ oiint ∯ smallint ∫")
FUNCTIONS = set(
    "sin cos tan cot sec csc sinh cosh tanh coth arcsin arccos arctan log ln lg exp det dim "
    "ker deg hom arg gcd Pr".split())
LIMITS = {
    **{name: name for name in "lim max min sup inf".split()},
    "limsup": "lim sup", "liminf": "lim inf", "argmax": "arg max", "argmin": "arg min",
    "injlim": "inj lim", "projlim": "proj lim",
}
OPENING = {"(": "(", "[": "[", "lbrace": "{", "{": "{", "lbrack": "[", "langle": "⟨",
           "lfloor": "⌊", "lceil": "⌈", "lvert": "|", "lVert": "‖", "lgroup": "(", "ulcorner": "⌜"}
CLOSING = {")": ")", "]": "]", "rbrace": "}", "}": "}", "rbrack": "]", "rangle": "⟩",
           "rfloor": "⌋", "rceil": "⌉", "rvert": "|", "rVert": "‖", "rgroup": ")", "urcorner": "⌝"}
FENCES = {**OPENING, **CLOSING, "|": "|", "vert": "|", "Vert": "‖", "\\|": "‖", "/": "/",
          ".": "", "<": "⟨", ">": "⟩", "backslash": "\\", "uparrow": "↑", "downarrow": "↓"}
SPACES = {",": " ", ";": " ", ":": " ", ">": " ", " ": " ", "!": "", "quad": "   ", "qquad": "      ",
          "enspace": "  ", "thinspace": " ", "medspace": " ", "thickspace": " ", "space": " ",
          "negthinspace": "", "/": ""}
IGNORED = set(
    "displaystyle textstyle scriptstyle scriptscriptstyle limits nolimits nonumber notag "
    "hline middle big Big bigg Bigg bigl Bigl biggl Biggl bigr Bigr biggr Biggr bigm Bigm "
    "biggm Biggm allowbreak nobreak centering relax strut mathstrut left. rm bf it "
    "mathord mathop mathbin mathrel mathopen mathclose mathpunct mathinner".split())
IGNORED_WITH_GROUP = {"label", "color", "vspace", "phantom", "vphantom", "hphantom", "ref", "eqref"}
TEXTS = {"text", "textrm", "textit", "textbf", "textsf", "texttt", "textnormal", "mbox", "hbox",
         "mathrm", "mathsf", "mathtt", "mathit", "operatorname", "operatorname*"}
ALPHABETS = {
    "mathbf": (0x1D400, 0x1D41A, 0x1D7CE), "bm": (0x1D400, 0x1D41A, 0x1D7CE),
    "boldsymbol": (0x1D400, 0x1D41A, 0x1D7CE), "pmb": (0x1D400, 0x1D41A, 0x1D7CE),
    "mathbb": (0x1D538, 0x1D552, 0x1D7D8), "mathcal": (0x1D4D0, 0x1D4EA, None),
    "mathscr": (0x1D4D0, 0x1D4EA, None), "mathfrak": (0x1D56C, 0x1D586, None),
}
DOUBLE_STRUCK = dict(zip("CHNPQRZ", "ℂℍℕℙℚℝℤ"))
# name -> (combining mark for one letter, mark drawn above several)
ACCENTS = {
    "hat": ("\u0302", "^"), "widehat": ("\u0302", "^"), "bar": ("\u0304", "‾"),
    "overline": ("\u0305", "‾"), "vec": ("\u20d7", "→"), "overrightarrow": ("\u20d7", "→"),
    "tilde": ("\u0303", "~"), "widetilde": ("\u0303", "~"), "dot": ("\u0307", "˙"),
    "ddot": ("\u0308", "¨"), "check": ("\u030c", "ˇ"), "breve": ("\u0306", "˘"),
    "acute": ("\u0301", "´"), "grave": ("\u0300", "`"), "mathring": ("\u030a", "˚"),
    "underline": ("\u0332", "‾"),
}
SUPER = dict(zip("0123456789+-−=()abcdefghijklmnoprstuvwxyzABDEGHIJKLMNOPRTUVWαβγδεθιϕχ′∗",
                 "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂᵅᵝᵞᵟᵋᶿᶥᶲᵡ′*"))
SUB = dict(zip("0123456789+-−=()aehijklmnoprstuvxβγρϕχ", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓᵦᵧᵨᵩᵪ"))
TALL = {"(": "⎛⎜⎝", ")": "⎞⎟⎠", "[": "⎡⎢⎣", "]": "⎤⎥⎦", "|": "│││", "‖": "║║║",
        "⌊": "⎢⎢⎣", "⌋": "⎥⎥⎦", "⌈": "⎡⎢⎢", "⌉": "⎤⎥⎥"}
BRACES = {"{": ("⎧", "⎪", "⎨", "⎩", "⎰⎱"), "}": ("⎫", "⎪", "⎬", "⎭", "⎱⎰")}
MATRICES = {"matrix": ("", ""), "smallmatrix": ("", ""), "pmatrix": ("(", ")"),
            "bmatrix": ("[", "]"), "Bmatrix": ("{", "}"), "vmatrix": ("|", "|"),
            "Vmatrix": ("‖", "‖"), "cases": ("{", ""), "dcases": ("{", ""), "rcases": ("", "}"),
            "array": ("", ""), "tabular": ("", "")}
ALIGNED = {"align", "aligned", "alignat", "alignedat", "split", "eqnarray", "flalign"}
GATHERED = {"gather", "gathered", "equation", "multline", "displaymath", "math"}

_TOKEN = re.compile(r"\\[A-Za-z]+\*?|\\.|[^\s]", re.DOTALL)


@dataclass(frozen=True)
class Box:
    """A rectangle of text. ``base`` is the row its neighbours line up with."""

    rows: tuple[str, ...]
    base: int = 0
    # ord, op, func, bin, rel, open, close, punct, space, or frac
    kind: str = "ord"
    limits: bool = False

    @property
    def width(self) -> int:
        return max((cell_len(row) for row in self.rows), default=0)

    @property
    def height(self) -> int:
        return len(self.rows)

    @property
    def below(self) -> int:
        return self.height - 1 - self.base

    def of(self, kind: str) -> Box:
        return Box(self.rows, self.base, kind, self.limits)


EMPTY = Box(("",))


def _pad(row: str, width: int, align: str = "l") -> str:
    spare = width - cell_len(row)
    left = {"l": 0, "r": spare, "c": spare // 2}[align]
    return " " * left + row + " " * (spare - left)


def _beside(boxes: list[Box]) -> Box:
    """Join boxes left to right along their base rows."""
    boxes = [box for box in boxes if box.rows != ("",)]
    if not boxes:
        return EMPTY
    if len(boxes) == 1:
        return boxes[0]
    above = max(box.base for box in boxes)
    below = max(box.below for box in boxes)
    rows = [""] * (above + below + 1)
    for box in boxes:
        width, top = box.width, above - box.base
        for y in range(len(rows)):
            row = box.rows[y - top] if 0 <= y - top < box.height else ""
            rows[y] += _pad(row, width)
    return Box(tuple(rows), above)


def _stack(boxes: list[Box], base_of: int, align: str = "c") -> Box:
    """Pile boxes top to bottom; the numbered one supplies the base row."""
    width = max(box.width for box in boxes)
    rows = [_pad(_pad(row, box.width), width, align) for box in boxes for row in box.rows]
    base = sum(box.height for box in boxes[:base_of]) + boxes[base_of].base
    return Box(tuple(rows), base)


def _row(boxes: list[Box]) -> Box:
    """Set a run of atoms, spacing operators and relations as TeX would."""
    boxes = [box for box in boxes if box.rows != ("",)]
    out: list[Box] = []
    before: Box | None = None
    blank = Box((" ",), kind="space")
    for index, box in enumerate(boxes):
        kind = box.kind
        if kind == "bin" and (
            before is None or before.kind in ("bin", "rel", "open", "punct", "op", "func")
            or index == len(boxes) - 1
        ):
            box, kind = box.of("ord"), "ord"  # a sign, not an operation
        if before is not None and "space" not in (kind, before.kind):
            last = before.kind
            if (
                (kind in ("bin", "rel") or last in ("bin", "rel")) and not kind == last == "rel"
                or last == "punct"
                or last == "func" and kind not in ("open", "close", "punct")
                or last == "op" and kind not in ("open", "close", "punct")
                or kind in ("func", "op") and last not in ("open",)
                or kind == last == "frac"
            ):
                out.append(blank)
        out.append(box)
        before = box
    joined = _beside(out)
    return joined if len(boxes) == 1 else joined.of("ord")


def _fence(mark: str, inner: Box) -> Box:
    if not mark:
        return EMPTY
    height = inner.height
    if height == 1:
        return Box((mark,))
    if mark in BRACES:
        top, middle, point, bottom, pair = BRACES[mark]
        if height == 2:
            return Box(tuple(pair), inner.base)
        rows = [top] + [middle] * (height - 2) + [bottom]
        rows[min(max(inner.base, 1), height - 2)] = point
        return Box(tuple(rows), inner.base)
    if mark in ("⟨", "⟩", "/", "\\"):
        return Box(tuple(mark if y == inner.base else " " for y in range(height)), inner.base)
    top, middle, bottom = TALL.get(mark, mark * 3)
    return Box((top, *[middle] * (height - 2), bottom), inner.base)


def _simple(text: str) -> bool:
    """Reads as one thing without brackets around it."""
    return len(text) == 1 or re.fullmatch(r"\w+|\w[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿ′₀-₉ₐ-ₜᵢⱼ]+", text) is not None


def _bracketed(box: Box) -> Box:
    return box if _simple(box.rows[0]) else Box((f"({box.rows[0]})",))


def _mapped(box: Box, alphabet: dict[str, str]) -> str | None:
    if box.height != 1:
        return None
    text = box.rows[0].replace(" ", "")
    return "".join(alphabet[char] for char in text) if text and all(
        char in alphabet for char in text) else None


def _tight(box: Box) -> Box:
    """Scripts are set without room around their operators."""
    if box.height != 1:
        return box
    return Box((re.sub(r" ?([+−=<>∼→←≤≥≠∈∣±×·]) ?", r"\1", box.rows[0]),), 0, box.kind)


def _restyle(text: str, name: str) -> str:
    upper, lower, digit = ALPHABETS[name]
    out = []
    for char in text:
        if name == "mathbb" and char in DOUBLE_STRUCK:
            char = DOUBLE_STRUCK[char]
        elif "A" <= char <= "Z":
            char = chr(upper + ord(char) - ord("A"))
        elif "a" <= char <= "z":
            char = chr(lower + ord(char) - ord("a"))
        elif digit and "0" <= char <= "9":
            char = chr(digit + ord(char) - ord("0"))
        out.append(char)
    return "".join(out)


class _Parser:
    def __init__(self, source: str, inline: bool) -> None:
        self.source = source
        self.inline = inline
        self.at = 0
        self.depth = 0

    # -- reading

    def peek(self) -> str:
        while True:
            match = _TOKEN.search(self.source, self.at)
            if match is None:
                return ""
            if match[0] != "%":
                return match[0]
            newline = self.source.find("\n", match.end())
            self.at = len(self.source) if newline < 0 else newline + 1

    def next(self) -> str:
        token = self.peek()
        match = _TOKEN.search(self.source, self.at)
        if match is None:
            raise LatexError("unexpected end")
        self.at = match.end()
        return token

    def raw_group(self) -> str:
        """The text of a {group}, untouched."""
        if self.peek() != "{":
            return self.next()
        self.next()
        start, depth = self.at, 1
        while self.at < len(self.source):
            char = self.source[self.at]
            self.at += 1
            if char == "\\":
                self.at += 1
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if not depth:
                    return self.source[start:self.at - 1]
        raise LatexError("unclosed group")

    def optional(self) -> str | None:
        if self.peek() != "[":
            return None
        self.next()
        end = self.source.find("]", self.at)
        if end < 0:
            raise LatexError("unclosed option")
        start, self.at = self.at, end + 1
        return self.source[start:end]

    def argument(self) -> Box:
        if self.peek() in ("", "}", "&", "\\\\"):
            raise LatexError("missing argument")
        return self.atom()

    # -- building

    def row(self, *stops: str) -> Box:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise LatexError("nested too deeply")
        boxes: list[Box] = []
        while (token := self.peek()) and token not in stops:
            if token in ("}", "&", "\\\\", "\\right", "\\end", "\\cr"):
                raise LatexError(f"unexpected {token}")
            if token in ("\\over", "\\choose"):
                self.next()
                top, bottom = _row(boxes), self.row(*stops)
                boxes = [self.fraction(top, bottom) if token == "\\over"
                         else self.binomial(top, bottom)]
                break
            boxes.append(self.scripted(self.atom()))
        if stops and self.peek() not in stops:
            raise LatexError(f"missing {stops[0]}")
        self.depth -= 1
        return _row(boxes)

    def scripted(self, box: Box) -> Box:
        upper: list[Box] = []
        lower: Box | None = None
        while (token := self.peek()) in ("^", "_", "'", "\\limits", "\\nolimits"):
            self.next()
            if token == "'":
                upper.append(Box(("′",)))
            elif token == "^":
                upper.append(self.argument())
            elif token == "_":
                lower = self.argument()
            else:
                box = Box(box.rows, box.base, box.kind, token == "\\limits")
        if not upper and lower is None:
            return box
        return self.attach(box, _beside(upper) if upper else None, lower)

    def attach(self, box: Box, upper: Box | None, lower: Box | None) -> Box:
        kind = "ord" if box.kind == "frac" else box.kind
        upper, lower = (part and _tight(part) for part in (upper, lower))
        if box.limits and not self.inline:
            pile = [part for part in (upper, box, lower) if part is not None]
            return _stack(pile, pile.index(box)).of(kind)

        raised = _mapped(upper, SUPER) if upper else ""
        lowered = _mapped(lower, SUB) if lower else ""
        if box.height == 1 and raised is not None and lowered is not None:
            return Box((box.rows[0] + lowered + raised,), 0, kind)
        if self.inline:
            text = box.rows[0]
            if lower:
                inner = lower.rows[0].replace(" ", "")
                text += lowered or f"_{inner if re.fullmatch(r'\w+', inner) else f'({inner})'}"
            if upper:
                inner = upper.rows[0]
                text += raised or f"^{inner if len(inner) == 1 else f'({inner})'}"
            return Box((text,), 0, kind)

        # A column to the right, its parts clear of the base row.
        tall = box.height > 1
        above = list(upper.rows) if upper else []
        under = list(lower.rows) if lower else []
        top = box.base + (0 if tall else 1) if upper else 0
        bottom = box.below + (0 if tall else 1) if lower else 0
        rise = top + len(above) - 1 if upper else 0
        fall = bottom + len(under) - 1 if lower else 0
        width = max(upper.width if upper else 0, lower.width if lower else 0)
        column = [" " * width] * (rise + fall + 1)
        for y, row in enumerate(above):
            column[y] = _pad(row, width)
        for y, row in enumerate(under):
            column[rise + bottom + y] = _pad(row, width)
        return _beside([box, Box(tuple(column), rise)]).of(kind)

    def fraction(self, top: Box, bottom: Box) -> Box:
        if self.inline:
            return Box((f"{_bracketed(top).rows[0]}/{_bracketed(bottom).rows[0]}",))
        width = max(top.width, bottom.width) + 2
        return _stack([top, Box(("─" * width,)), bottom], 1).of("frac")

    def binomial(self, top: Box, bottom: Box) -> Box:
        if self.inline:
            return Box((f"C({top.rows[0]}, {bottom.rows[0]})",))
        inner = _stack([top, EMPTY, bottom], 1)
        return _beside([_fence("(", inner), inner, _fence(")", inner)])

    def root(self, box: Box, index: Box | None) -> Box:
        small = _mapped(index, SUPER) if index else ""
        if small is None:
            small = f"[{index.rows[0]}]"
        sign = {"³": "∛", "⁴": "∜"}.get(small, small + "√")
        if self.inline or box.height == 1 and box.width == 1:
            return Box((sign + _bracketed(box).rows[0],))
        # An overline carries the radical's roof across what is under it.
        rows = ["┌" + "─" * box.width]
        rows += ["│" + _pad(row, box.width) for row in box.rows]
        rows[-1] = "╲" + rows[-1]
        rows = [" " + row if not row.startswith("╲") else row for row in rows]
        inner = Box(tuple(rows), box.base + 1)
        if small and index:
            lead = [" " * cell_len(small)] * inner.height
            lead[max(0, inner.height - 2)] = small
            inner = _beside([Box(tuple(lead), inner.base), inner])
        return inner

    def accent(self, name: str, box: Box) -> Box:
        combining, drawn = ACCENTS[name]
        if box.height == 1 and (box.width == 1 or self.inline and name in (
                "overline", "underline")):
            return Box(("".join(char + combining for char in box.rows[0]),), 0)
        if self.inline:
            return Box((f"{name.removeprefix('wide')}({box.rows[0]})",))
        if name == "underline":
            return _stack([box, Box((drawn * box.width,))], 0)
        if name == "overline" or name == "bar":
            return _stack([Box(("_" * box.width,)), box], 1)
        mark = "─" * (box.width - 1) + "→" if drawn == "→" else drawn
        return _stack([Box((mark,)), box], 1)

    def fenced(self) -> Box:
        opening = self.delimiter()
        row = self.row("\\right")
        self.next()
        return self.enclose(opening, row, self.delimiter())

    def enclose(self, opening: str, inner: Box, closing: str) -> Box:
        return _beside([_fence(opening, inner), inner, _fence(closing, inner)])

    def delimiter(self) -> str:
        token = self.next()
        name = token if token == "\\|" else token.removeprefix("\\")
        if name not in FENCES:
            raise LatexError(f"unknown delimiter {token}")
        return FENCES[name]

    def words(self, name: str) -> Box:
        raw = self.raw_group()
        if name in ("text", "textrm", "textit", "textbf", "textsf", "texttt", "textnormal",
                    "mbox", "hbox"):
            # Text keeps its spaces, and may step back into math with $...$.
            parts = re.split(r"\$([^$]+)\$|\\\(([^)]+)\\\)", raw)
            boxes = []
            for index, part in enumerate(parts):
                if part is None:
                    continue
                boxes.append(_Parser(part, self.inline).whole() if index % 3 else
                             Box((re.sub(r"\\([#$%&_{}])", r"\1", re.sub(r"\s+|~", " ", part)),)))
            return _beside(boxes)
        if "\\" in raw or "^" in raw or "_" in raw:
            inner = _Parser(raw, self.inline)
            inner.depth = self.depth + 1
            box = inner.whole()
        else:
            box = Box((raw.strip(),))
        if name.startswith("operatorname"):
            return Box(box.rows, box.base, "func", name.endswith("*"))
        return box

    def atom(self) -> Box:
        token = self.next()
        if token == "{":
            row = self.row("}")
            self.next()
            return row if row.kind == "frac" else row.of("ord")
        if not token.startswith("\\"):
            return self.character(token)
        name = token[1:]
        if token == "\\left":
            return self.fenced()
        if name == "begin":
            return self.environment()
        if name in ("frac", "dfrac", "tfrac", "cfrac", "sfrac"):
            return self.fraction(self.argument(), self.argument())
        if name in ("binom", "dbinom", "tbinom"):
            return self.binomial(self.argument(), self.argument())
        if name == "sqrt":
            option = self.optional()
            index = _Parser(option, True).whole() if option else None
            return self.root(self.argument(), index)
        if name in TEXTS:
            return self.words(name)
        if name in ALPHABETS:
            box = self.argument()
            return Box(tuple(_restyle(row, name) for row in box.rows), box.base)
        if name in ACCENTS:
            return self.accent(name, self.argument())
        if name in ("boxed", "fbox"):
            return self.boxed(self.argument())
        if name in ("overset", "stackrel", "underset"):
            mark, box = self.argument(), self.argument()
            box = Box(box.rows, box.base, "rel" if box.kind == "rel" else "ord", True)
            return self.attach(box, *((None, mark) if name == "underset" else (mark, None)))
        if name in ("underbrace", "overbrace"):
            return self.brace(name, self.argument())
        if name in ("xrightarrow", "xleftarrow"):
            self.optional()
            over = self.argument()
            line = "─" * (over.width + 1)
            arrow = line + "→" if name == "xrightarrow" else "←" + line
            if self.inline:
                return Box((f"─{over.rows[0]}→" if name == "xrightarrow" else f"←{over.rows[0]}─",),
                           kind="rel")
            return _stack([over, Box((arrow,))], 1).of("rel")
        if name == "substack":
            inner = _Parser(self.raw_group(), self.inline)
            inner.depth = self.depth + 1
            return inner.whole("c")
        if name in ("pmod", "pod"):
            inner = self.argument()
            return _beside([Box(("  (mod " if name == "pmod" else "  (",)), inner, Box((")",))])
        if name.rstrip("*") == "tag":
            return Box((f"    ({self.raw_group()})",), kind="space")
        if name == "not":
            box = self.atom()
            return Box((box.rows[0] + "\u0338",), 0, box.kind)
        if name == "textcolor":
            self.raw_group()
            return self.argument()
        if name in ("hspace", "hspace*", "mspace", "kern"):
            self.raw_group()
            return Box((" ",), kind="space")
        if name in IGNORED_WITH_GROUP:
            self.raw_group()
            return EMPTY
        if name in IGNORED:
            return EMPTY
        if name in SPACES:
            return Box((SPACES[name],), kind="space")
        if name in BIG:
            return Box((BIG[name],), kind="op", limits=True)
        if name in INTEGRAL:
            return Box((INTEGRAL[name],), kind="op")
        if name in LIMITS:
            return Box((LIMITS[name],), kind="func", limits=True)
        if name in FUNCTIONS:
            return Box((name,), kind="func", limits=name in ("det", "gcd", "Pr"))
        for kind, table in (("ord", ORDINARY), ("bin", BINARY), ("rel", RELATION)):
            if name in table:
                return Box((table[name],), kind=kind)
        if token == "\\|":
            return Box(("‖",))
        for kind, table in (("open", OPENING), ("close", CLOSING)):
            if name in table:
                return Box((table[name],), kind=kind)
        if name in ("vert", "Vert"):
            return Box((FENCES[name],))
        if len(name) == 1 and not name.isalpha():
            return Box((name,))
        # Better to show a name nobody taught us than to lose the equation.
        return Box((token,), kind="func")

    def character(self, char: str) -> Box:
        if char in "^_":
            # A script with nothing to hang from.
            self.at -= 1
            return EMPTY
        if char in "+*" or char == "-":
            return Box(({"-": "−", "*": "∗"}.get(char, char),), kind="bin")
        if char in "=<>:":
            return Box((char,), kind="rel")
        if char in "([":
            return Box((char,), kind="open")
        if char in ")]!":
            return Box((char,), kind="close")
        if char in ",;":
            return Box((char,), kind="punct")
        if char == "~":
            return Box((" ",), kind="space")
        if char == "$":
            raise LatexError("unexpected $")
        return Box((char,))

    def boxed(self, box: Box) -> Box:
        if self.inline:
            return Box((f"[{box.rows[0]}]",))
        line = "─" * (box.width + 2)
        rows = [f"┌{line}┐", *(f"│ {_pad(row, box.width)} │" for row in box.rows), f"└{line}┘"]
        return Box(tuple(rows), box.base + 1)

    def brace(self, name: str, box: Box) -> Box:
        if self.inline:
            return box
        half = max(1, (box.width - 3) // 2)
        rest = max(1, box.width - 3 - half)
        if name == "underbrace":
            line = "╰" + "─" * half + "┬" + "─" * rest + "╯"
            pile = _stack([box, Box((line,))], 0)
        else:
            line = "╭" + "─" * half + "┴" + "─" * rest + "╮"
            pile = _stack([Box((line,)), box], 1)
        return Box(pile.rows, pile.base, "ord", True)

    # -- tables

    def cells(self, *stops: str) -> tuple[list[list[Box]], set[int]]:
        """Rows of cells up to a stop, and which rows have a line above them."""
        table: list[list[Box]] = [[]]
        lines: set[int] = set()
        while True:
            while self.peek() == "\\hline":
                self.next()
                lines.add(len(table) - 1)
            ends = ("&", "\\\\", "\\cr", *stops)
            if not stops:
                table[-1].append(self.loose("&", "\\\\", "\\cr"))
            else:
                table[-1].append(self.row(*ends))
            token = self.peek()
            if token == "&":
                self.next()
            elif token in ("\\\\", "\\cr"):
                self.next()
                # \\[4pt] asks for extra leading.
                if re.match(r"\s*\[\s*-?[\d.]+\s*[a-z]+\s*\]", self.source[self.at:]):
                    self.optional()
                table.append([])
            else:
                break
        if len(table) > 1 and all(cell.rows == ("",) for cell in table[-1]):
            table.pop()
        return table, lines

    def loose(self, *stops: str) -> Box:
        """A row that may also run to the end of the source."""
        boxes: list[Box] = []
        start = self.at
        while (token := self.peek()) and token not in stops:
            if token in ("\\over", "\\choose"):
                self.at = start
                return self.row()
            if token in ("}", "\\right", "\\end"):
                raise LatexError(f"unexpected {token}")
            boxes.append(self.scripted(self.atom()))
        return _row(boxes)

    def environment(self) -> Box:
        name = self.raw_group()
        plain = name.rstrip("*")
        columns = None
        if plain in ("array", "tabular"):
            self.optional()
            columns = self.raw_group()
        elif plain in ("alignat", "alignedat"):
            self.raw_group()
        elif plain in ("aligned", "gathered", "split") or plain.endswith("matrix"):
            if re.match(r"\s*\[[tbclr]\]", self.source[self.at:]):
                self.optional()
        if plain not in MATRICES and plain not in ALIGNED and plain not in GATHERED:
            raise LatexError(f"unknown environment {name}")
        table, lines = self.cells("\\end")
        self.next()
        if self.raw_group() != name:
            raise LatexError("environments overlap")
        if plain in GATHERED:
            return self.grid(table, "c", set())
        if plain in ALIGNED:
            return self.grid(table, "rl", set())
        opening, closing = MATRICES[plain]
        align = "l" if plain.endswith("cases") else "c"
        if columns is None:
            inner = self.grid(table, align, lines, gap=2)
        else:
            # Bars in the column spec rule off what follows them.
            found = re.findall(r"(\|*)\s*([lcr]|p\{[^}]*\})", re.sub(r"[@!>]\{[^}]*\}", "", columns))
            align = "".join(letter[0] if letter in "lcr" else "l" for _, letter in found) or "c"
            bars = {index for index, (bar, _) in enumerate(found) if bar and index}
            inner = self.grid(table, align, lines, gap=2, bars=bars)
        if self.inline:
            return Box((f"{opening}{inner.rows[0]}{closing}",))
        return self.enclose(opening, inner, closing) if opening or closing else inner

    def grid(self, table: list[list[Box]], align: str, lines: set[int], *,
             gap: int | None = None, bars: set[int] = frozenset()) -> Box:
        """Lay out rows of cells. Without a gap, columns meet at alignment points."""
        if self.inline:
            joint = "  " if gap else " "
            return Box(("; ".join(
                joint.join(cell.rows[0] for cell in row if cell.rows != ("",)) for row in table),))
        count = max(len(row) for row in table)
        widths = [max((row[x].width for row in table if x < len(row)), default=0)
                  for x in range(count)]
        tall = any(cell.height > 1 for row in table for cell in row)
        rows: list[str] = []
        single_base = 0
        for y, row in enumerate(table):
            if y and tall:
                rows.append(self.across([""] * count, widths, align, gap, bars))
            if y in lines:
                rows.append("─" * len(self.across([""] * count, widths, align, gap, bars)))
            cells = [*row, *[EMPTY] * (count - len(row))]
            above = max(cell.base for cell in cells)
            below = max(cell.below for cell in cells)
            single_base = len(rows) + above
            for line in range(-above, below + 1):
                parts = []
                for x, cell in enumerate(cells):
                    at = line + cell.base
                    text = cell.rows[at] if 0 <= at < cell.height else ""
                    # Center the cell, not each of its rows.
                    parts.append(_pad(_pad(text, cell.width), widths[x], align[x % len(align)]))
                rows.append(self.across(parts, widths, align, gap, bars))
        return Box(tuple(rows), single_base if len(table) == 1 else (len(rows) - 1) // 2)

    def across(self, parts, widths, align, gap, bars) -> str:
        out = ""
        for x, part in enumerate(parts):
            if x in bars:
                out += " │ "
            elif x:
                out += " " * (gap if gap is not None else 1 if align[x % len(align)] == "l" else 4)
            out += _pad(part, widths[x], align[x % len(align)])
        return out

    def whole(self, align: str = "l") -> Box:
        """Everything, including bare line breaks and alignment points."""
        table, _ = self.cells()
        if self.peek():
            raise LatexError(f"unexpected {self.peek()}")
        if len(table) == len(table[0]) == 1:
            return table[0][0]
        aligned = any(len(row) > 1 for row in table)
        return self.grid(table, "rl" if aligned else align, set())


@lru_cache(maxsize=512)
def typeset(source: str, inline: bool = False) -> tuple[str, ...]:
    """The rows of an equation, all one width."""
    if len(source) > MAX_SOURCE:
        raise LatexError("equation is too long")
    try:
        box = _Parser(source.strip(), inline).whole()
    except (IndexError, KeyError, RecursionError) as error:
        raise LatexError("equation could not be read") from error
    rows = [unicodedata.normalize("NFC", row) for row in box.rows]
    while len(rows) > 1 and not rows[-1].strip():
        rows.pop()
    if not any(row.strip() for row in rows):
        raise LatexError("nothing to draw")
    if inline:
        return (re.sub(r"\s+", " ", rows[0]).strip(),)
    width = max(cell_len(row.rstrip()) for row in rows)
    return tuple(_pad(row.rstrip(), width) for row in rows)
