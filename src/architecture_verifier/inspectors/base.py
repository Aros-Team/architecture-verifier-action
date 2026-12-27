"""Inspector protocol and the context passed to every inspector."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from architecture_verifier.core.config import VerifierConfig
from architecture_verifier.core.models import Diagnostic, Resource, Status
from architecture_verifier.identification.annotations import AnnotationSource, EmptyAnnotationSource
from architecture_verifier.identification.resolver import IdentificationResolver
from architecture_verifier.inspectors.imports.registry import ImportAdapterRegistry
from architecture_verifier.inspectors.source_scan import SourceScan, scan_target
from architecture_verifier.model.architecture import ArchitectureModel, Policy
from architecture_verifier.test_reports.loader import LoadedTestReports, load_test_reports


@dataclass
class InspectorOutcome:
    """Inspector-level result before the engine adds rule identity metadata."""

    status: Status
    message: str
    resource: Resource = field(default_factory=Resource)
    evidence: dict[str, Any] = field(default_factory=dict)
    recommendation: str | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)


@dataclass
class InspectorContext:
    """Shared, lazily-computed inputs available to every inspector.

    Phase 2 inspectors (test-annotation, terraform, adr, ...) reuse
    ``model``, ``target_root``, and the reserved ``test_reports`` /
    ``test_framework`` fields, and share the cached source scan and resolver.
    """

    model: ArchitectureModel
    target_root: Path
    resolver: IdentificationResolver
    scope: str = "all"
    config: VerifierConfig = field(default_factory=VerifierConfig)
    annotation_source: AnnotationSource = field(default_factory=EmptyAnnotationSource)
    test_reports: tuple[Path, ...] = ()
    test_framework: str = "auto"
    import_registry: ImportAdapterRegistry | None = None
    _scan: SourceScan | None = field(default=None, init=False, repr=False)
    _test_report_data: LoadedTestReports | None = field(default=None, init=False, repr=False)

    @property
    def cached_source_scan(self) -> SourceScan | None:
        """The scan result if an inspector already triggered scanning."""
        return self._scan

    def test_report_data(self) -> LoadedTestReports:
        """Expand and parse configured test reports once per verification run."""
        if self._test_report_data is None:
            self._test_report_data = load_test_reports(
                self.test_reports,
                framework=self.test_framework,
                target_root=self.target_root,
            )
        return self._test_report_data

    def source_scan(self) -> SourceScan:
        """Scan the target once per run using configured scope filters."""
        if self._scan is None:
            scope_filter = self.config.filter_for_scope(self.scope)
            self._scan = scan_target(
                self.target_root,
                self.resolver,
                registry=self.import_registry,
                include=scope_filter.include,
                exclude=scope_filter.exclude,
            )
        return self._scan


class Inspector(Protocol):
    """A verifier implementation registered for (strategy, inspector) names."""

    name: str

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        ...
