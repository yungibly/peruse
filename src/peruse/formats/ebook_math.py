"""Plain-text alternatives for inline MathML and equation images.

Some editions supply a separate image for every variable. Read the publisher's
notation without executing TeX or interrupting a sentence with image blocks.
"""

from __future__ import annotations

import re

from lxml import etree

from .ebook_io import compact, content

_SUP = str.maketrans("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")
_SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_SYMBOLS = dict(
    zip(
        [
            "alpha",
            "beta",
            "gamma",
            "delta",
            "epsilon",
            "zeta",
            "eta",
            "theta",
            "iota",
            "kappa",
            "lambda",
            "mu",
            "nu",
            "xi",
            "omicron",
            "pi",
            "rho",
            "sigma",
            "tau",
            "upsilon",
            "phi",
            "chi",
            "psi",
            "omega",
        ],
        "αβγδεζηθικλμνξοπρστυφχψω",
        strict=True,
    )
)
_SYMBOLS.update({key.capitalize(): value.upper() for key, value in _SYMBOLS.items()})
_SYMBOLS.update(
    {
        "int": "∫",
        "iint": "∬",
        "iiint": "∭",
        "infty": "∞",
        "sum": "∑",
        "prod": "∏",
        "cdot": "·",
        "circ": "°",
        "prime": "′",
        "partial": "∂",
        "times": "×",
        "div": "÷",
        "pm": "±",
        "mp": "∓",
        "ldots": "…",
        "cdots": "⋯",
        "ge": "≥",
        "geq": "≥",
        "le": "≤",
        "leq": "≤",
        "neq": "≠",
        "approx": "≈",
        "therefore": "∴",
        "longrightarrow": "⟶",
        "longleftarrow": "⟵",
        "to": "→",
        "triangleleft": "◁",
        "lvert": "|",
        "rvert": "|",
        "vert": "|",
        "quad": " ",
        "qquad": " ",
        ",": " ",
        ";": " ",
        "!": "",
        " ": " ",
        "left": "",
        "right": "",
        "{": "{",
        "}": "}",
        "%": "%",
        "\\": "\n",
    }
)
_FRACTIONS = {"frac", "tfrac", "dfrac"}
_TEXT = {"text", "mathrm", "textit", "operatorname", "mathbf", "mathit", "underline"}
_ENVIRONMENT = re.compile(
    r"\\(?:begin|end)\{(?:align(?:ed)?\*?|gathered|array|equation\*?)\}(?:\{[lcr]+\})?"
)


def _group(value: str) -> str:
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|[^\W\d_][\w′°]*|√\([^()]+\))", value):
        return value
    return f"({value})"


def _script(mark: str, value: str) -> str:
    if value in {"°", "′", "″"}:
        return value
    table = _SUP if mark == "^" else _SUB
    if value and all(ord(letter) in table for letter in value):
        return value.translate(table)
    return mark + (value if len(value) == 1 else f"({value})")


def _tidy(value: str) -> str:
    value = re.sub(r"\bd([²³]?) ([a-zA-Zα-ω])\b", r"d\1\2", value)
    return " ".join(value.split())


def tex(raw: str) -> str:
    """Linearize common constructs. Retain source notation on unfamiliar syntax."""
    source = raw.strip()
    if source.startswith((r"\(", r"\[")) and source.endswith((r"\)", r"\]")):
        source = source[2:-2].strip()
    if len(source) > 8192:
        return source
    text = _ENVIRONMENT.sub("", source).replace(r"\right.", "").replace(r"\left.", "")
    text = re.sub(r"(?<=\d)(?=\\[dt]?frac)", " ", text)
    tokens = iter(re.findall(r"\\(?:[A-Za-z]+|.)|.", text, flags=re.DOTALL))

    def argument(depth: int) -> str:
        token = next(tokens)
        while token.isspace():
            token = next(tokens)
        return _tidy(atom(token, depth + 1))

    def atom(token: str, depth: int) -> str:
        if depth > 24:
            raise ValueError
        if token == "{":
            return sequence(depth + 1, "}")
        if token in {"^", "_"}:
            return _script(token, argument(depth))
        if token == "&":
            return " "
        if not token.startswith("\\"):
            return token
        cmd = token[1:]
        if cmd in _SYMBOLS:
            return _SYMBOLS[cmd]
        if cmd in _FRACTIONS:
            numerator, denominator = argument(depth), argument(depth)
            return f"{_group(numerator)}/{_group(denominator)}"
        if cmd == "sqrt":
            first = next(tokens)
            degree = ""
            if first == "[":
                degree = _script("^", sequence(depth + 1, "]"))
                first = next(tokens)
            return degree + "√" + _group(_tidy(atom(first, depth + 1)))
        if cmd in _TEXT:
            return argument(depth)
        if cmd in {"dot", "ddot"}:
            return argument(depth) + ("\u0307" if cmd == "dot" else "\u0308")
        if cmd == "unicode":
            code = argument(depth)
            value = int(code[1:], 16) if code.startswith("x") else int(code)
            if not 32 <= value <= 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                raise ValueError
            return chr(value)
        if re.fullmatch(r"(?:arc)?(?:sin|cos|tan|cot|sec|csc)h?|log|ln|exp|min|max|lim", cmd):
            return cmd
        raise ValueError

    def sequence(depth: int, end: str = "") -> str:
        parts = []
        for token in tokens:
            if token == end:
                break
            if token == "}":
                raise ValueError
            parts.append(atom(token, depth))
        else:
            if end:
                raise ValueError
        return "".join(parts)

    try:
        result = sequence(0)
        result = re.sub(r"[ \t]*=[ \t]*", " = ", result)
        return "\n".join(_tidy(line) for line in result.splitlines() if line.strip()) or source
    except (ValueError, StopIteration):
        return source


def mathml(node: etree._Element) -> str:
    """Read presentation MathML once, excluding duplicate annotations."""
    tag = node.tag.rsplit(":", 1)[-1]
    if tag == "math":
        for annotation in node.iter("annotation"):
            if "tex" in annotation.get("encoding", "").lower() and annotation.text:
                return tex(annotation.text)
        if node.get("alttext"):
            return compact(node.get("alttext"))
    if tag in {"annotation", "annotation-xml"}:
        return ""
    if not len(node):
        return content(node)
    parts = [mathml(item) for item in node if isinstance(item.tag, str)]
    if tag == "mfrac" and len(parts) == 2:
        return f"{_group(parts[0])}/{_group(parts[1])}"
    if tag in {"msup", "msub", "msubsup"} and len(parts) >= 2:
        scripts = {"msup": "^", "msub": "_", "msubsup": "_^"}[tag]
        return parts[0] + "".join(
            _script(op, arg) for op, arg in zip(scripts, parts[1:], strict=False)
        )
    if tag == "msqrt":
        return "√" + _group("".join(parts))
    if tag == "mroot" and len(parts) == 2:
        return _script("^", parts[1]) + "√" + _group(parts[0])
    if tag == "mfenced":
        return node.get("open", "(") + ",".join(parts) + node.get("close", ")")
    if tag == "mtable":
        return "\n".join(parts)
    return (" " if tag == "mtr" else "").join(parts)
