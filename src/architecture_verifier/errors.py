"""Exceptions used across the verifier.

Every :class:`VerifierError` carries one or more normalized diagnostics so the
CLI and the engine can report configuration/schema/source problems in the same
shape as rule-level diagnostics.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity


class VerifierError(Exception):
    """Base error carrying contract diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        code: DiagnosticCode = DiagnosticCode.MODEL_VALIDATION_ERROR,
        resource: Resource | None = None,
        severity: Severity = Severity.ERROR,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if diagnostics is not None:
            self.diagnostics: list[Diagnostic] = list(diagnostics)
        else:
            self.diagnostics = [
                Diagnostic(
                    code=code,
                    severity=severity,
                    message=message,
                    resource=resource or Resource(),
                    evidence=evidence or {},
                )
            ]

    @property
    def message(self) -> str:
        return str(self.args[0]) if self.args else ""


class ConfigError(VerifierError):
    """Invalid consumer config file or CLI configuration."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        resource: Resource | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            diagnostics=diagnostics,
            code=DiagnosticCode.CONFIGURATION_ERROR,
            resource=resource,
            evidence=evidence,
        )


class ArchitectureSourceError(VerifierError):
    """The architecture repository could not be fetched or unpacked safely."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        resource: Resource | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            diagnostics=diagnostics,
            code=DiagnosticCode.ARCHITECTURE_SOURCE_ERROR,
            resource=resource,
            evidence=evidence,
        )


class ArchitectureNotFoundError(VerifierError):
    """No usable architecture path / manifest was found."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        resource: Resource | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            diagnostics=diagnostics,
            code=DiagnosticCode.NO_ARCHITECTURE_PATH,
            resource=resource,
            evidence=evidence,
        )


class SchemaValidationError(VerifierError):
    """Manifest, model, or schema validation failed."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        resource: Resource | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            diagnostics=diagnostics,
            code=DiagnosticCode.SCHEMA_VALIDATION_ERROR,
            resource=resource,
            evidence=evidence,
        )


class ModelValidationError(VerifierError):
    """Semantic validation of the architecture model failed."""

    def __init__(
        self,
        message: str,
        *,
        diagnostics: Sequence[Diagnostic] | None = None,
        resource: Resource | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            diagnostics=diagnostics,
            code=DiagnosticCode.MODEL_VALIDATION_ERROR,
            resource=resource,
            evidence=evidence,
        )


class ImportParseError(Exception):
    """Raised by a language import adapter when a source file cannot be parsed."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
