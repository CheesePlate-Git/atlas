"""Syntax highlighting for the built-in text editor: one small regex-based highlighter for the common languages."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat

LANGS = {
    "python": ("py pyw pyi", "#"),
    "c": ("c h cc cpp cxx hpp hh cs java kt kts swift dart go rs js mjs cjs ts tsx jsx scala groovy php zig", "//"),
    "css": ("css scss less", None),
    "shell": ("sh bash zsh fish ksh", "#"),
    "conf": ("conf cfg ini toml yaml yml desktop service env properties gitignore editorconfig nix mk cmake", "#"),
    "lua": ("lua", "--"),
    "sql": ("sql", "--"),
    "markup": ("html htm xhtml xml svg vue svelte plist ui qrc xsd xsl rss gpx kml", None),
    "json": ("json jsonc json5 ipynb geojson jsonl ndjson lock", None),
    "markdown": ("md markdown mdown mkd rst", None),
}
NAMES = {"python": "Python", "c": "Code", "css": "CSS", "shell": "Shell", "conf": "Config", "lua": "Lua",
         "sql": "SQL", "markup": "HTML/XML", "json": "JSON", "markdown": "Markdown", "text": "Plain text"}
FILENAMES = {"makefile": "conf", "dockerfile": "shell", "pkgbuild": "shell", ".bashrc": "shell", ".zshrc": "shell",
             ".profile": "shell", "hyprland.conf": "conf"}
EXT2LANG = {e: lang for lang, (exts, _c) in LANGS.items() for e in exts.split()}

KEYWORDS = {
    "python": "False None True and as assert async await break class continue def del elif else except finally for "
              "from global if import in is lambda nonlocal not or pass raise return try while with yield match case self",
    "c": "abstract async await break case catch class const constexpr continue def default delete do else enum export "
         "extends false final finally fn for func function go if impl implements import in interface let loop match "
         "mod mut namespace new nil null package private protected pub public return self static struct super switch "
         "this throw throws trait true try type typedef typeof union use using var void volatile where while yield "
         "int char float double long short unsigned signed bool string auto val fun when object override readonly",
    "shell": "if then else elif fi for while until do done case esac in function return local export source set "
             "unset readonly declare echo exit end and or not begin switch",
    "lua": "and break do else elseif end false for function goto if in local nil not or repeat return then true until "
           "while require self",
    "sql": "select from where and or not insert into values update set delete create table index view drop alter "
           "join left right inner outer on group by order having limit offset as distinct union all null is in like "
           "primary key foreign references default exists case when then else end",
    "css": "important media import keyframes from to root",
    "conf": "true false yes no on off null",
    "json": "true false null",
}

PALETTE = {
    "keyword": ("#ff7ab2", True), "string": ("#fc6a5d", False), "comment": ("#7f8c98", False),
    "number": ("#d0bf69", False), "func": ("#67b7a4", False), "type": ("#5dd8ff", False),
    "tag": ("#5dd8ff", False), "attr": ("#d0a8ff", False), "heading": ("#ffffff", True),
    "key": ("#5dd8ff", False), "emph": ("#d0a8ff", False), "code": ("#fc6a5d", False), "link": ("#6699ff", False),
    "decorator": ("#ffa14f", False), "section": ("#ffa14f", True),
}


def language_for(path: str) -> str:
    import os
    name = os.path.basename(path).lower()
    if name in FILENAMES:
        return FILENAMES[name]
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    return EXT2LANG.get(ext, "text")


def comment_prefix(lang: str) -> str | None:
    if lang == "markup":
        return None
    return (LANGS.get(lang) or ("", None))[1]


def _fmt(kind: str) -> QTextCharFormat:
    color, bold = PALETTE[kind]
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Bold)
    if kind == "comment" or kind == "emph":
        f.setFontItalic(True)
    return f


class Highlighter(QSyntaxHighlighter):
    def __init__(self, doc, lang: str):
        super().__init__(doc)
        self.lang = lang
        self.rules: list[tuple[re.Pattern, QTextCharFormat, int]] = []
        self.block = None          # (start, end, format) for multi-line comments/strings
        F = {k: _fmt(k) for k in PALETTE}
        add = lambda pat, kind, grp=0: self.rules.append((re.compile(pat), F[kind], grp))  # noqa: E731
        kw = KEYWORDS.get(lang)
        if lang == "markdown":
            add(r"^#{1,6}\s.*$", "heading")
            add(r"(\*\*|__)(?=\S).+?(?<=\S)\1", "keyword")
            add(r"(?<![*\w])([*_])(?=\S).+?(?<=\S)\1(?![*\w])", "emph")
            add(r"`[^`]+`", "code")
            add(r"!?\[[^\]]*\]\([^)]*\)", "link")
            add(r"^\s*([-*+]|\d+\.)\s", "number")
            add(r"^\s*>.*$", "comment")
            self.block = (re.compile(r"^\s*```"), re.compile(r"^\s*```"), F["code"])
            return
        if lang == "markup":
            add(r"</?[\w:.-]+", "tag")
            add(r"/?>", "tag")
            add(r"\s[\w:.-]+(?==)", "attr")
            add(r"\"[^\"]*\"|'[^']*'", "string")
            add(r"&\w+;", "number")
            self.block = (re.compile(r"<!--"), re.compile(r"-->"), F["comment"])
            return
        if lang == "json":
            add(r"-?\b\d+(\.\d+)?([eE][-+]?\d+)?\b", "number")
            add(r"\b(true|false|null)\b", "keyword")
            add(r"\"(\\.|[^\"\\])*\"", "string")
            add(r"(\"(\\.|[^\"\\])*\")\s*:", "key", 1)
            return
        if kw:
            add(r"\b(" + "|".join(re.escape(k) for k in kw.split()) + r")\b", "keyword")
        add(r"\b(0x[0-9a-fA-F]+|\d+(\.\d+)?)\b", "number")
        if lang in ("python", "c", "lua", "shell"):
            add(r"\b([A-Za-z_]\w*)\s*(?=\()", "func", 1)
        if lang in ("c",):
            add(r"\b[A-Z][A-Za-z0-9_]*\b", "type")
        if lang == "python":
            add(r"^\s*@[\w.]+", "decorator")
        if lang == "conf":
            add(r"^\s*\[[^\]]+\]", "section")
            add(r"^\s*[\w.\-$ ]+?(?=\s*[=:])", "key")
        if lang == "shell":
            add(r"\$\{?\w+\}?", "attr")
        if lang == "css":
            add(r"[.#]?[\w-]+(?=\s*\{)", "tag")
            add(r"[\w-]+(?=\s*:)", "attr")
            add(r"#[0-9a-fA-F]{3,8}\b", "number")
        add(r"\"(\\.|[^\"\\])*\"|'(\\.|[^'\\])*'" + (r"|`[^`]*`" if lang == "c" else ""), "string")
        prefix = comment_prefix(lang)
        if prefix:
            add(r"(^|\s)" + re.escape(prefix) + r".*$", "comment")
        if lang in ("c", "css"):
            self.block = (re.compile(r"/\*"), re.compile(r"\*/"), F["comment"])
        elif lang == "python":
            self.block = (re.compile(r"\"\"\"|'''"), re.compile(r"\"\"\"|'''"), F["string"])
        elif lang == "lua":
            self.block = (re.compile(r"--\[\["), re.compile(r"\]\]"), F["comment"])

    def highlightBlock(self, text: str):
        for rx, f, grp in self.rules:
            for m in rx.finditer(text):
                s, e = m.span(grp)
                if e > s:
                    self.setFormat(s, e - s, f)
        self.setCurrentBlockState(0)
        if self.block is None:
            return
        start_rx, end_rx, f = self.block
        if self.lang == "markdown":        # fenced code: whole lines
            fence = bool(start_rx.match(text))
            inside = self.previousBlockState() == 1
            if inside or fence:
                self.setFormat(0, len(text), f)
            self.setCurrentBlockState(0 if (inside and fence) else 1 if (inside or fence) else 0)
            return
        pos = 0
        if self.previousBlockState() != 1:
            m = start_rx.search(text)
            if not m:
                return
            pos = m.start()
            search_from = m.end()
        else:
            search_from = 0
        while True:
            m = end_rx.search(text, search_from)
            if not m:
                self.setFormat(pos, len(text) - pos, f)
                self.setCurrentBlockState(1)
                return
            self.setFormat(pos, m.end() - pos, f)
            n = start_rx.search(text, m.end())
            if not n:
                return
            pos, search_from = n.start(), n.end()
