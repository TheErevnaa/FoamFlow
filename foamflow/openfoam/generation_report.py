# -*- coding: utf-8 -*-
"""Per-generation warnings surfaced by canonical configuration generation."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
import logging


log = logging.getLogger(__name__)
_current: ContextVar["GenerationReport | None"] = ContextVar(
    "foamflow_generation_report", default=None)


@dataclass
class GenerationReport:
    warnings: list[str] = field(default_factory=list)

    @classmethod
    def begin(cls) -> "GenerationReport":
        report = cls()
        _current.set(report)
        return report

    @classmethod
    def current(cls) -> "GenerationReport":
        report = _current.get()
        if report is None:
            report = cls.begin()
        return report

    @classmethod
    def clear(cls) -> None:
        _current.set(None)

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)
            log.warning(message)

    def skipped_inactive(self, model_name: str, requirement: str) -> None:
        self.warn(
            f"skipped inactive fvModel {model_name} (requires {requirement})")

    def summary(self) -> str:
        return "\n".join(self.warnings)


def report_skipped_inactive(model_name: str, requirement: str) -> None:
    GenerationReport.current().skipped_inactive(model_name, requirement)

