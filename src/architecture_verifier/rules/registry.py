"""Extensible registry resolving policies to inspectors.

Phase 2 adds inspectors (``terraform``, ``adr``, ``test-annotation``) by
registering instances on :class:`InspectorRegistry` (or extending
:func:`default_registry`) under their ``(strategy, inspector)`` pair.
"""

from __future__ import annotations

from architecture_verifier.inspectors.adr import AdrInspector
from architecture_verifier.inspectors.base import Inspector
from architecture_verifier.inspectors.layers import LayersInspector
from architecture_verifier.inspectors.module_dependencies import ModuleDependenciesInspector
from architecture_verifier.inspectors.terraform import TerraformInspector
from architecture_verifier.inspectors.test_annotation import TestAnnotationInspector
from architecture_verifier.model.architecture import Policy

DEFAULT_INSPECTOR_BY_STRATEGY: dict[str, str] = {
    "test-annotation": "test-annotation",
    "adr": "adr",
    "api-contracts": "interfaces",
}


class InspectorRegistry:
    """Lookup of inspector instances by strategy and inspector name."""

    def __init__(self) -> None:
        self._inspectors: dict[tuple[str, str], Inspector] = {}

    def register(self, strategy: str, inspector: Inspector) -> None:
        key = (strategy, inspector.name)
        if key in self._inspectors:
            raise ValueError(f"Inspector already registered for strategy={strategy!r}, inspector={inspector.name!r}")
        self._inspectors[key] = inspector

    def inspector_name_for(self, policy: Policy) -> str | None:
        verification = policy.verification
        if verification.inspector:
            return verification.inspector
        return DEFAULT_INSPECTOR_BY_STRATEGY.get(verification.strategy)

    def resolve(self, policy: Policy) -> Inspector | None:
        name = self.inspector_name_for(policy)
        if name is None:
            return None
        return self._inspectors.get((policy.verification.strategy, name))

    def registered_pairs(self) -> list[tuple[str, str]]:
        return sorted(self._inspectors)


def default_registry() -> InspectorRegistry:
    """Registry with the built-in verifier inspectors enabled.

    ``api-contracts`` / ``interfaces`` (and any other unknown strategy or
    inspector) is intentionally not registered: the engine reports it as
    NOT_VERIFIABLE/SKIPPED with an ``INSPECTOR_UNAVAILABLE`` diagnostic.
    """
    registry = InspectorRegistry()
    registry.register("static-analysis", ModuleDependenciesInspector())
    registry.register("static-analysis", LayersInspector())
    registry.register("static-analysis", TerraformInspector())
    registry.register("adr", AdrInspector())
    registry.register("test-annotation", TestAnnotationInspector())
    return registry
