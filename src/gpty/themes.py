"""Pygments mapping of the user-supplied VS Code Ayu Dark palette.

Source: https://github.com/ayu-theme/vscode-ayu/blob/master/ayu-dark.json
"""

from typing import ClassVar

from pygments.style import Style
from pygments.token import (
    Comment,
    Error,
    Generic,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Text,
)


class AyuDarkStyle(Style):
    name = "VS Code Ayu Dark"
    background_color = "#10141c"
    highlight_color = "#161a24"
    styles: ClassVar = {
        Text: "#bfbdb6",
        Comment: "italic #5a6673",
        Comment.Preproc: "#ff8f40",
        Keyword: "#ff8f40",
        Keyword.Constant: "#d2a6ff",
        Keyword.Type: "#59c2ff",
        Name: "#bfbdb6",
        Name.Function: "#ffb454",
        Name.Class: "#59c2ff",
        Name.Namespace: "#aad94c",
        Name.Builtin: "#ffb454",
        Name.Builtin.Pseudo: "italic #39bae6",
        Name.Decorator: "#e6c08a",
        Name.Tag: "#39bae6",
        Name.Attribute: "#ffb454",
        Name.Variable.Instance: "#f07178",
        Name.Constant: "#d2a6ff",
        String: "#aad94c",
        String.Regex: "#95e6cb",
        String.Escape: "#95e6cb",
        String.Interpol: "#ff8f40",
        Number: "#d2a6ff",
        Operator: "#f29668",
        Operator.Word: "#ff8f40",
        Punctuation: "#bfbdb6",
        Error: "#d95757",
        Generic.Heading: "bold #aad94c",
        Generic.Subheading: "bold #aad94c",
        Generic.Deleted: "#f26d78",
        Generic.Inserted: "#70bf56",
        Generic.Emph: "italic #f07178",
        Generic.Strong: "bold #f07178",
    }


class AuroraStyle(AyuDarkStyle):
    """Code inside the TUI, tuned to the aurora palette."""

    name = "gpty aurora"
    background_color = "#171830"
    highlight_color = "#24264a"
    styles: ClassVar = {
        **AyuDarkStyle.styles,
        Text: "#e8e6f5",
        Name: "#e8e6f5",
        Punctuation: "#a3a6c6",
        Comment: "italic #7b80a6",
        Comment.Preproc: "#ff9dc4",
        Keyword: "#c8a6ff",
        Keyword.Constant: "#ff9dc4",
        Keyword.Type: "#72d7ff",
        Name.Function: "#72d7ff",
        Name.Class: "#ffd27a",
        Name.Builtin: "#72d7ff",
        Name.Tag: "#72d7ff",
        Name.Attribute: "#ffd27a",
        Name.Variable.Instance: "#ff9dc4",
        Name.Constant: "#ff9dc4",
        String: "#7df0b4",
        String.Interpol: "#ff9dc4",
        Number: "#ffd27a",
        Operator: "#c8a6ff",
        Operator.Word: "#c8a6ff",
    }
