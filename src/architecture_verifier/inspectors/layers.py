"""``layers`` inspector (strategy ``static-analysis``)."""

from __future__ import annotations

from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.inspectors.dependencies import verify_forbidden_dependencies
from architecture_verifier.model.architecture import Policy


class LayersInspector:
    """Verify ``params.forbidden`` layer pairs via static import analysis."""

    name = "layers"

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        return verify_forbidden_dependencies(rule, context, dimension="layer")
