"""Script loading: split narration text into takes and tokenize words."""
import re
from dataclasses import dataclass

_ABBREV = ("e.g.", "i.e.", "vs.", "etc.", "approx.", "dr.", "mr.", "mrs.", "no.", "st.")
_BOUNDARY = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z\"'(\[0-9])")
_MD_STRIP = re.compile(r"^\s*(?:[-*+>]\s+|\d+[.)]\s+)")


def _clean_line(line: str) -> str:
    line = _MD_STRIP.sub("", line)
    line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)  # markdown links
    line = re.sub(r"[*_`]{1,3}", "", line)
    return re.sub(r"\s+", " ", line).strip()


def split_takes(text: str) -> list[str]:
    """Split a script into takes (sentences). Every line break is a boundary.

    Skipped: blank lines, markdown headings (# ...), HTML comments, and
    whole-line [stage directions].
    """
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    takes: list[str] = []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or (s.startswith("[") and s.endswith("]")):
            continue
        s = _clean_line(s)
        if not s:
            continue
        pieces = _BOUNDARY.split(s)
        merged: list[str] = []
        for p in pieces:
            if merged and merged[-1].lower().endswith(_ABBREV):
                merged[-1] += " " + p
            else:
                merged.append(p)
        takes.extend(p.strip() for p in merged if p.strip())
    return takes


def segment_ends(text: str) -> dict[int, str]:
    """{index of the last take before a [section] line: name of the section that follows}."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    lines, ends = text.splitlines(), {}
    for n, raw in enumerate(lines):
        m = re.fullmatch(r"\[(?:\d+:\d+\s*)?(.*)\]", raw.strip())
        before = len(split_takes("\n".join(lines[:n]))) if m else 0
        if before:
            ends[before - 1] = m.group(1).strip()
    return ends


@dataclass
class Token:
    start: int
    end: int
    text: str
    norm: str  # lowercase letters/digits/apostrophes; "" if not matchable


def tokenize(text: str) -> list[Token]:
    """Display tokens (words). Hyphens and slashes split words, so
    'port-forwarding' is two tokens, matching how it is spoken."""
    out = []
    for m in re.finditer(r"[^\s\-/–—]+", text):
        norm = re.sub(r"[^a-z0-9']", "", m.group().lower().replace("’", "'"))
        out.append(Token(m.start(), m.end(), m.group(), norm))
    return out
