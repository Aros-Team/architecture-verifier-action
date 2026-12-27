"""``module-dependencies`` inspector (strategy ``static-analysis``)."""

from __future__ import annotations

from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.inspectors.dependencies import verify_forbidden_dependencies
from architecture_verifier.model.architecture import Policy


class ModuleDependenciesInspector:
    """Verify ``params.forbidden`` module pairs via static import analysis."""

    name = "module-dependencies"

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        return verify_forbidden_dependencies(rule, context, dimension="module")
