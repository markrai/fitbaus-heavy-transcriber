from dataclasses import dataclass
import re

from .expression import Tree, structural_key
from .notation_latex import to_latex
from .parser import MAX_PARSE_CHARS, ParseError, parse_tokens
from .tokenizer import Form, Kind, Token, tokenize

NOTATION_VERSION = "explicit-notation-v1"

MASS_ENERGY = re.compile(
    r"e[ \t]*(?:equals|is equal to|=)[ \t]*(?P<m>m)[ \t]*(?P<c>c)"
    r"[ \t]*(?P<power>squared|square|²)",
    re.IGNORECASE | re.ASCII,
)
MASS_ENERGY_MARKER = "mass_energy_recitation"
EXPLICIT_MARKERS = frozenset({
    Kind.RELATION, Kind.OPERATOR, Kind.EXPONENT, Kind.POWER, Kind.POWER_HINT,
    Kind.SUBSCRIPT, Kind.FUNCTION,
})


@dataclass(frozen=True, slots=True)
class ExplicitNotation:
    start: int
    end: int
    source_text: str
    tree: Tree
    rule: str

    def key(self):
        return structural_key(self.tree, self.source_text)

    def latex(self):
        return to_latex(self.tree, self.source_text)


def mass_energy_tokens(source, tokens):
    match = MASS_ENERGY.fullmatch(source)
    if match is None:
        return None
    relation = next((token for token in tokens if token.kind is Kind.RELATION), None)
    if relation is None:
        return None
    def symbol(name):
        start, end = match.span(name)
        return Token(Kind.SYMBOL, name, Form.SYMBOLIC, start, end, source[start:end])
    start, end = match.span("power")
    exponent = Token(Kind.EXPONENT, "2", Form.SPOKEN, start, end, source[start:end])
    first = Token(Kind.SYMBOL, "E", Form.SYMBOLIC, 0, 1, source[:1])
    return (first, relation, symbol("m"), symbol("c"), exponent)


def has_explicit_marker(tokens):
    return any(
        token.kind in EXPLICIT_MARKERS
        or (token.kind is Kind.SCOPE and token.value == "subscript")
        or (token.kind is Kind.WORD and token.value.lower() == "factorial")
        for token in tokens
    )


def recognize_explicit(source: str) -> ExplicitNotation | None:
    if not isinstance(source, str) or len(source) > MAX_PARSE_CHARS:
        raise ValueError("Invalid explicit notation source")
    if any(c in "\r\n\x00" or 0xD800 <= ord(c) <= 0xDFFF for c in source):
        raise ValueError("Invalid explicit notation character")
    start = len(source) - len(source.lstrip(" \t"))
    text = source[start:].rstrip(" \t")
    if text.endswith("."):
        text = text[:-1].rstrip(" \t")
    if not text:
        return None
    try:
        tokens = tokenize(text)
        canonical = mass_energy_tokens(text, tokens)
        if canonical is not None:
            tree = parse_tokens(text, canonical, explicit_notation=True)
            return ExplicitNotation(start, start + len(text), text, tree, MASS_ENERGY_MARKER)
        if not has_explicit_marker(tokens):
            return None
        if any(token.kind in (Kind.UNKNOWN, Kind.PUNCTUATION)
               for token in tokens):
            return None
        tree = parse_tokens(text, tokens, explicit_notation=True)
        return ExplicitNotation(start, start + len(text), text, tree, "literal_expression")
    except (ParseError, ValueError):
        return None
