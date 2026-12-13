# -*- coding: utf-8 -*-
"""Find and replace the value of one entry of an OpenFOAM dictionary file,
leaving every other byte of the file as it is.

    text = read_text(path)
    span = find_entry(text, ('relaxationFactors', 'equations', 'U'))   # (start, end) or None
    text = text[:span[0]] + '0.5' + text[span[1]:]

The scanner knows what the case writers emit and what a person adds by hand:
``//`` and ``/* */`` comments, quoted keywords and strings, ``#{ ... #}``
verbatim code, ``#directives`` (to the end of the line), lists in
parentheses and sub-dictionaries. A keyword is matched by its text as
written (a quoted regular-expression keyword such as ``"(U|k)"`` matches only
the same quoted text). When a keyword appears twice at one level the last one
counts, as OpenFOAM reads it.

Bytes are decoded with ``surrogateescape`` so a file with any bytes is written
back unchanged except for the replaced span.
"""
from __future__ import annotations

from typing import Optional

ENCODING = 'utf-8'
ERRORS = 'surrogateescape'
_PUNCT = '{};()[]'


def decode(data: bytes) -> str:
    return data.decode(ENCODING, ERRORS)


def encode(text: str) -> bytes:
    return text.encode(ENCODING, ERRORS)


def tokens(text: str):
    """Yield ``(kind, start, end)``; kind is one of ``word``, ``string``,
    ``verbatim``, ``directive`` or a punctuation character. Comments and
    white space are skipped."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j < 0 else j + 1
            continue
        if text.startswith('/*', i):
            j = text.find('*/', i + 2)
            i = n if j < 0 else j + 2
            continue
        if text.startswith('#{', i):
            j = text.find('#}', i + 2)
            end = n if j < 0 else j + 2
            yield 'verbatim', i, end
            i = end
            continue
        if c == '#':
            j = text.find('\n', i)
            end = n if j < 0 else j
            yield 'directive', i, end
            i = end
            continue
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == '\\' else 1
            end = min(j + 1, n)
            yield 'string', i, end
            i = end
            continue
        if c in _PUNCT:
            yield c, i, i + 1
            i += 1
            continue
        j = i
        while j < n and not text[j].isspace() and text[j] not in _PUNCT and text[j] != '"' \
                and not text.startswith('//', j) and not text.startswith('/*', j):
            j += 1
        yield 'word', i, j
        i = j


class _Entry:
    __slots__ = ('key', 'value_start', 'value_end', 'children')

    def __init__(self, key):
        self.key = key
        self.value_start = self.value_end = None
        self.children = None        # a list of _Entry for a sub-dictionary


def parse(text: str) -> list:
    """The entries of the top level (each with its sub-entries)."""
    toks = list(tokens(text))
    pos = [0]

    def level(closing: bool) -> list:
        out = []
        while pos[0] < len(toks):
            kind, s, e = toks[pos[0]]
            if kind == '}':
                pos[0] += 1
                if closing:
                    return out
                continue
            if kind in ('directive', ';'):
                pos[0] += 1
                continue
            if kind not in ('word', 'string'):
                pos[0] += 1          # stray punctuation: skip it
                continue
            entry = _Entry(text[s:e])
            pos[0] += 1
            if pos[0] < len(toks) and toks[pos[0]][0] == '{':
                pos[0] += 1
                entry.children = level(True)
                out.append(entry)
                continue
            depth, first, last = 0, None, None
            while pos[0] < len(toks):
                k, ts, te = toks[pos[0]]
                if depth == 0 and k == ';':
                    pos[0] += 1
                    break
                if depth == 0 and k == '}':
                    break           # a missing ';' before the closing brace
                if k in '([{':
                    depth += 1
                elif k in ')]}':
                    depth -= 1
                first = ts if first is None else first
                last = te
                pos[0] += 1
            entry.value_start, entry.value_end = first, last
            out.append(entry)
        return out

    return level(False)


def _find(entries: list, path: tuple):
    hit = None
    for entry in entries:
        if entry.key == path[0]:
            hit = entry            # the last one counts
    if hit is None:
        return None
    if len(path) == 1:
        return hit
    if hit.children is None:
        return None
    return _find(hit.children, path[1:])


def find_entry(text: str, path: tuple) -> Optional[tuple]:
    """``(start, end)`` of the value text of the leaf entry at ``path``, or
    None when it is not there (or is a sub-dictionary, or has no value)."""
    hit = _find(parse(text), tuple(path))
    if hit is None or hit.children is not None or hit.value_start is None:
        return None
    return hit.value_start, hit.value_end


def value_of(text: str, path: tuple) -> Optional[str]:
    span = find_entry(text, path)
    return None if span is None else text[span[0]:span[1]]


def replace_values(text: str, changes: dict) -> tuple:
    """``changes``: ``{path: new value text}``. Returns ``(new text, {path:
    True when replaced, False when the entry is not there})``. Spans are
    found on the original text and replaced from the end, so one replacement
    never moves another."""
    entries = parse(text)
    found, spans = {}, []
    for path, value in changes.items():
        hit = _find(entries, tuple(path))
        ok = hit is not None and hit.children is None and hit.value_start is not None
        found[path] = ok
        if ok:
            spans.append((hit.value_start, hit.value_end, value))
    for start, end, value in sorted(spans, reverse=True):
        text = text[:start] + value + text[end:]
    return text, found


__all__ = ['decode', 'encode', 'tokens', 'parse', 'find_entry', 'value_of', 'replace_values']
