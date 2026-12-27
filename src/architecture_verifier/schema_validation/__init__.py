"""JSON Schema (Draft 2020-12) and semantic validation for architecture models."""

from architecture_verifier.schema_validation.semantic import validate_semantics
from architecture_verifier.schema_validation.validator import validate_against_schema

__all__ = ["validate_against_schema", "validate_semantics"]
