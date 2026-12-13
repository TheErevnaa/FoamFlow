#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One canonical parser for OpenFOAM result-time directories."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True, order=True)
class TimeDirectory:
    value: Decimal
    name: str
    path: Path


class TimeDirectoryService:
    @staticmethod
    def parse(name: str) -> Decimal | None:
        try:
            value = Decimal(str(name).strip())
        except (InvalidOperation, ValueError):
            return None
        return value if value.is_finite() else None

    @classmethod
    def scan(cls, case_root: str | Path | None) -> tuple[TimeDirectory, ...]:
        if case_root is None:
            return ()
        root = Path(case_root)
        if not root.is_dir():
            return ()
        result = []
        try:
            entries: Iterable[Path] = root.iterdir()
        except OSError:
            return ()
        for entry in entries:
            if not entry.is_dir():
                continue
            value = cls.parse(entry.name)
            if value is not None:
                result.append(TimeDirectory(value, entry.name, entry))
        return tuple(sorted(result, key=lambda item: (item.value, item.name)))

    @classmethod
    def names(cls, case_root: str | Path | None) -> tuple[str, ...]:
        return tuple(item.name for item in cls.scan(case_root))

    @classmethod
    def latest(cls, case_root: str | Path | None) -> str | None:
        values = cls.scan(case_root)
        return values[-1].name if values else None

