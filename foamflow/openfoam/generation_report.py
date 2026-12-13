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
    errors: list[str] = field(default_factory=list)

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

    def error(self, message: str) -> None:
        if message not in self.errors:
            self.errors.append(message)
            log.error(message)

    def skipped_inactive(self, model_name: str, requirement: str) -> None:
        self.warn(
            f"skipped inactive fvModel {model_name} (requires {requirement})")

    def summary(self) -> str:
        return "\n".join(self.warnings)


def report_skipped_inactive(model_name: str, requirement: str) -> None:
    GenerationReport.current().skipped_inactive(model_name, requirement)


# FA-A56-12 / FA-A64-2 / FA-A56-11: one helper for every case writer.  A fault in
# a rule probe or an entry builder used to be caught, logged at debug and dropped,
# so the case changed silently and Generate still reported success.
EXPECTED_ABSENT = (LookupError,)


def writer_fault(where: str, exc: BaseException, *, dropped: bool = False,
                 expected: tuple = EXPECTED_ABSENT) -> None:
    """Report a writer exception as a line of the Generate report.

    *expected* exceptions (an optional CoreDB leaf that is absent) keep the old
    quiet fallback. Anything else is a fault: a probe that fell back to a default
    (dropped=False) becomes a warning line; a writer that dropped content
    (dropped=True) becomes an error, and Generate does not report success."""
    if expected and isinstance(exc, expected):
        log.debug('%s: %s (absent, default used)', where, exc)
        return
    message = f'{where}: {type(exc).__name__}: {exc}'
    report = GenerationReport.current()
    if dropped:
        report.error(message + ' -- content dropped from the case')
    else:
        report.warn(message + ' -- a default was used')


class GenerationDroppedContent(RuntimeError):
    """Raised at the end of Generate when a writer dropped content."""


def raise_if_dropped(report: "GenerationReport") -> None:
    """Generate does not report success when a writer dropped content."""
    if report.errors:
        raise GenerationDroppedContent('Generate stopped: ' + '; '.join(report.errors))
