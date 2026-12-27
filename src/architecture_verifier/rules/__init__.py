"""Inspector registry: maps policy (strategy, inspector) pairs to implementations."""

from architecture_verifier.rules.registry import (
    DEFAULT_INSPECTOR_BY_STRATEGY,
    InspectorRegistry,
    default_registry,
)

__all__ = ["DEFAULT_INSPECTOR_BY_STRATEGY", "InspectorRegistry", "default_registry"]
