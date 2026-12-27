"""JSON Schema Draft 2020-12 validation against schemas shipped by the architecture repo."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.errors import SchemaValidationError


def load_schema(schema_path: Path, *, instance_path: str) -> dict[str, Any]:
    """Load a JSON Schema file, raising SchemaValidationError when unusable."""
    try:
        raw = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SchemaValidationError(
            f"Schema file not found or unreadable: {instance_path} (expected at {schema_path})",
            resource=Resource(path=instance_path),
            evidence={"schema_path": str(schema_path), "error": str(exc)},
        ) from exc
    try:
        schema = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            f"Schema file is not valid JSON: {schema_path.name}: {exc}",
            resource=Resource(path=instance_path),
            evidence={"schema_path": str(schema_path)},
        ) from exc
    if not isinstance(schema, dict):
        raise SchemaValidationError(
            f"Schema file must contain a JSON object: {schema_path.name}",
            resource=Resource(path=instance_path),
            evidence={"schema_path": str(schema_path)},
        )
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise SchemaValidationError(
            f"Schema file is not a valid Draft 2020-12 JSON Schema: {schema_path.name}: {exc.message}",
            resource=Resource(path=instance_path),
            evidence={"schema_path": str(schema_path)},
        ) from exc
    return schema


def validate_against_schema(
    instance: Any,
    schema_path: Path,
    *,
    instance_path: str,
    schema_name: str | None = None,
) -> list[Diagnostic]:
    """Validate ``instance`` and return one diagnostic per violation.

    Raises :class:`SchemaValidationError` when the schema file itself is missing
    or malformed.
    """
    schema = load_schema(schema_path, instance_path=instance_path)
    label = schema_name or schema_path.name
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(instance), key=lambda err: (list(err.absolute_path), err.message))
    diagnostics: list[Diagnostic] = []
    for error in errors:
        location = error.json_path if error.json_path else "$"
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.SCHEMA_VALIDATION_ERROR,
                severity=Severity.ERROR,
                message=f"{instance_path}: schema violation at {location}: {error.message}",
                resource=Resource(path=instance_path),
                evidence={
                    "schema": label,
                    "path": location,
                    "validator": str(error.validator),
                },
            )
        )
    return diagnostics
