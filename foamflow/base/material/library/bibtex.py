# -*- coding: utf-8 -*-
"""A small BibTeX reader for the library's ``references.bib`` files.

Only what the library uses: ``@type{key, field = {..} | ".." | bare, ...}``
with nested braces. ``@comment``/``@preamble``/``@string`` blocks and ``%``
comment lines outside entries are skipped. Field names are lower-cased.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_SKIP_TYPES = {'comment', 'preamble', 'string'}


@dataclass(frozen=True)
class BibEntry:
    key: str
    entry_type: str
    fields: dict = field(default_factory=dict)

    def get(self, name: str, default=None):
        return self.fields.get(name.lower(), default)

    @property
    def title(self) -> str | None:
        return self.get('title')

    @property
    def authors(self) -> str | None:
        return self.get('author')

    @property
    def year(self) -> str | None:
        return self.get('year')

    @property
    def doi(self) -> str | None:
        return self.get('doi')

    @property
    def url(self) -> str | None:
        doi = self.doi
        return self.get('url') or (f'https://doi.org/{doi}' if doi else None)

    def citation(self) -> str:
        """One line: ``Authors (Year). Title. Journal. doi:...``."""
        parts = []
        head = self.authors or ''
        if self.year:
            head = f'{head} ({self.year})' if head else f'({self.year})'
        if head:
            parts.append(head)
        if self.title:
            parts.append(self.title)
        venue = self.get('journal') or self.get('booktitle') or self.get('publisher') or self.get('howpublished')
        if venue:
            parts.append(venue)
        if self.doi:
            parts.append(f'doi:{self.doi}')
        elif self.get('url'):
            parts.append(self.get('url'))
        return '. '.join(parts) if parts else self.key

    def to_dict(self) -> dict:
        return {'type': self.entry_type, 'fields': dict(self.fields)}

    @classmethod
    def from_dict(cls, key: str, data: dict) -> 'BibEntry':
        fields = {str(k).lower(): str(v) for k, v in (data.get('fields') or {}).items()}
        return cls(key=key, entry_type=str(data.get('type') or 'misc'), fields=fields)

    def to_bibtex(self) -> str:
        lines = [f'@{self.entry_type}{{{self.key},']
        for name, value in self.fields.items():
            lines.append(f'  {name} = {{{value}}},')
        lines.append('}')
        return '\n'.join(lines)


def _strip_braces(value: str) -> str:
    value = value.strip()
    value = value.replace('{', '').replace('}', '')
    return re.sub(r'\s+', ' ', value).strip()


def _read_value(text: str, i: int) -> tuple[str, int]:
    """Read one field value starting at ``text[i]``; return (value, next index)."""
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    if i >= n:
        return '', i
    if text[i] == '{':
        depth, j = 0, i
        while j < n:
            c = text[j]
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    return text[i + 1:j], j + 1
            j += 1
        return text[i + 1:], n
    if text[i] == '"':
        j, depth = i + 1, 0
        while j < n:
            c = text[j]
            if c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
            elif c == '"' and depth == 0:
                return text[i + 1:j], j + 1
            j += 1
        return text[i + 1:], n
    j = i
    while j < n and text[j] not in ',}\n':
        j += 1
    return text[i:j].strip(), j


def parse_bibtex(text: str) -> dict[str, BibEntry]:
    entries: dict[str, BibEntry] = {}
    n = len(text)
    i = 0
    while True:
        at = text.find('@', i)
        if at < 0:
            break
        m = re.match(r'@\s*([A-Za-z]+)\s*([{(])', text[at:])
        if not m:
            i = at + 1
            continue
        entry_type = m.group(1).lower()
        open_c = m.group(2)
        close_c = '}' if open_c == '{' else ')'
        body_start = at + m.end()
        # find the end of the entry by brace depth
        depth, j = 1, body_start
        while j < n and depth:
            c = text[j]
            if c == open_c:
                depth += 1
            elif c == close_c:
                depth -= 1
            j += 1
        body = text[body_start:j - 1]
        i = j
        if entry_type in _SKIP_TYPES:
            continue
        comma = body.find(',')
        if comma < 0:
            continue
        key = body[:comma].strip()
        fields = {}
        k = comma + 1
        while k < len(body):
            fm = re.match(r'\s*([A-Za-z0-9_\-:.]+)\s*=', body[k:])
            if not fm:
                break
            name = fm.group(1).lower()
            value, k2 = _read_value(body, k + fm.end())
            fields[name] = _strip_braces(value)
            k = k2
            while k < len(body) and body[k] in ' \t\r\n,':
                k += 1
        if key and key not in entries:
            entries[key] = BibEntry(key=key, entry_type=entry_type, fields=fields)
    return entries


def parse_bibtex_files(paths) -> dict[str, BibEntry]:
    """Merge several files; the first file that defines a key wins."""
    merged: dict[str, BibEntry] = {}
    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        for key, entry in parse_bibtex(path.read_text(encoding='utf-8', errors='replace')).items():
            merged.setdefault(key, entry)
    return merged
