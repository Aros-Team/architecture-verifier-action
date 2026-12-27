"""Core verification engine shared by the CLI and (Phase 2) the GitHub Action."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from architecture_verifier.annotations.source import FileAnnotationSource
from architecture_verifier.core.config import VerifierConfig
from architecture_verifier.core.models import (
    ArchitectureInfo,
    Diagnostic,
    DiagnosticCode,
    FailOn,
    Resource,
    RuleResult,
    Severity,
    Status,
    TargetInfo,
    VerificationReport,
)
from architecture_verifier.errors import ConfigError, VerifierError
from architecture_verifier.identification.annotations import AnnotationSource
from architecture_verifier.identification.resolver import IdentificationResolver
from architecture_verifier.inspectors.base import Inspector, InspectorContext, InspectorOutcome
from architecture_verifier.inspectors.imports.registry import ImportAdapterRegistry
from architecture_verifier.model.architecture import ArchitectureModel, Policy
from architecture_verifier.rules.registry import InspectorRegistry, default_registry


class VerificationEngine:
    """Runs every policy rule in the architecture model against a target tree.

    Extension points for Phase 2 live in the constructor: inject additional
    inspectors via ``registry``, supply file annotations via
    ``annotation_source``, pass test report paths/framework through to
    ``InspectorContext``, and configure scope filters via ``config``.
    """

    def __init__(
        self,
        model: ArchitectureModel,
        *,
        registry: InspectorRegistry | None = None,
        annotation_source: AnnotationSource | None = None,
        config: VerifierConfig | None = None,
        test_reports: Sequence[Path | str] = (),
        test_framework: str = "auto",
        import_registry: ImportAdapterRegistry | None = None,
    ) -> None:
        self._model = model
        self._registry = registry or default_registry()
        self._explicit_annotation_source: AnnotationSource | None = annotation_source
        self._config = config or VerifierConfig()
        self._test_reports = tuple(Path(path) for path in test_reports)
        self._test_framework = test_framework
        self._import_registry = import_registry

    def verify(
        self,
        target: Path | str = ".",
        *,
        scope: str = "all",
        repository: str | None = None,
        ref: str | None = None,
        architecture_path: str | None = None,
        fail_on: FailOn = FailOn.ERROR,
    ) -> VerificationReport:
        """Verify ``target`` and return a normalized report.

        Raises :class:`ConfigError` for invalid target paths; configuration and
        model loading errors are raised earlier by :func:`load_architecture` /
        :func:`load_config`.
        """
        target_path = Path(target)
        if not target_path.exists():
            raise ConfigError(f"Target path does not exist: {target_path}", resource=Resource(path=str(target_path)))
        if not target_path.is_dir():
            raise ConfigError(f"Target path is not a directory: {target_path}", resource=Resource(path=str(target_path)))

        annotation_source = self._explicit_annotation_source
        if annotation_source is None:
            scope_filter = self._config.filter_for_scope(scope)
            annotation_source = FileAnnotationSource(
                target_path,
                known_module_ids=self._model.module_ids,
                known_layer_ids=self._model.layer_ids,
                known_rule_ids=frozenset(policy.id for policy in self._model.policies),
                exclude_globs=(*self._model.identification.exclude, *scope_filter.exclude),
                include_globs=scope_filter.include,
            )
        resolver = IdentificationResolver(
            self._model.identification,
            target_path,
            known_module_ids=self._model.module_ids,
            known_layer_ids=self._model.layer_ids,
            annotations=annotation_source,
            module_layers={module_id: module.layer for module_id, module in self._model.modules.items()},
        )
        context = InspectorContext(
            model=self._model,
            target_root=target_path,
            resolver=resolver,
            scope=scope,
            config=self._config,
            annotation_source=annotation_source,
            test_reports=self._test_reports,
            test_framework=self._test_framework,
            import_registry=self._import_registry,
        )

        results: list[RuleResult] = []
        diagnostics: list[Diagnostic] = list(context.test_report_data().diagnostics)
        if isinstance(annotation_source, FileAnnotationSource):
            # Surface annotation diagnostics (UNKNOWN_RULE, NOT_A_TEST,
            # INVALID_ANNOTATION, DUPLICATE_ANNOTATION) and identification
            # problems even when no policy needs those files.
            annotation_scan = annotation_source.rule_scan()
            diagnostics.extend(annotation_scan.diagnostics)
            for rel_path in annotation_scan.scanned_files:
                resolver.identify(rel_path)

        for policy in self._model.policies:
            inspector = self._registry.resolve(policy)
            if inspector is None:
                result, diagnostic = self._unavailable_result(policy)
                results.append(result)
                diagnostics.append(diagnostic)
                continue
            outcome = self._run_inspector(inspector=inspector, policy=policy, context=context)
            diagnostics.extend(outcome.diagnostics)
            results.append(
                RuleResult(
                    rule_id=policy.id,
                    title=policy.title,
                    status=outcome.status,
                    severity=policy.severity,
                    source=inspector.name,
                    resource=outcome.resource,
                    evidence=outcome.evidence,
                    message=outcome.message,
                    recommendation=outcome.recommendation,
                    required=policy.verification.required,
                )
            )

        scan = context.cached_source_scan
        if scan is not None:
            diagnostics.extend(scan.diagnostics)
        diagnostics.extend(resolver.diagnostics())

        unique_diagnostics: list[Diagnostic] = []
        seen: set[str] = set()
        for diagnostic in diagnostics:
            key = diagnostic.dedup_key()
            if key not in seen:
                seen.add(key)
                unique_diagnostics.append(diagnostic)

        return VerificationReport(
            architecture=ArchitectureInfo(
                repository=repository,
                ref=ref,
                spec_version=self._model.spec_version,
                path=architecture_path if architecture_path is not None else str(self._model.root),
            ),
            target=TargetInfo(path=str(target), scope=scope),
            results=results,
            diagnostics=unique_diagnostics,
            fail_on=fail_on,
        )

    def _run_inspector(self, *, inspector: Inspector, policy: Policy, context: InspectorContext) -> InspectorOutcome:
        inspector_name = inspector.name
        try:
            return inspector.inspect(policy, context)
        except VerifierError as exc:
            diagnostics = list(exc.diagnostics)
            outcome = InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=f"Inspector '{inspector_name}' could not evaluate policy '{policy.id}': {exc.message}",
                evidence={"error": exc.message},
                diagnostics=diagnostics,
            )
            return outcome
        except Exception as exc:  # noqa: BLE001 - convert unexpected inspector bugs into NOT_VERIFIABLE, never PASS
            diagnostic = Diagnostic(
                code=DiagnosticCode.INSPECTOR_ERROR,
                severity=Severity.WARNING,
                message=(
                    f"Inspector '{inspector_name}' failed unexpectedly while evaluating policy '{policy.id}': "
                    f"{type(exc).__name__}: {exc}"
                ),
                resource=Resource(path=self._model.model_files.get("policies")),
                evidence={"rule_id": policy.id, "inspector": inspector_name, "exception": type(exc).__name__},
            )
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Inspector '{inspector_name}' failed unexpectedly while evaluating policy '{policy.id}'; "
                    "rule is NOT_VERIFIABLE."
                ),
                evidence={"rule_id": policy.id, "exception": type(exc).__name__},
                diagnostics=[diagnostic],
            )

    def _unavailable_result(self, policy: Policy) -> tuple[RuleResult, Diagnostic]:
        inspector_name = self._registry.inspector_name_for(policy)
        strategy = policy.verification.strategy
        required = policy.verification.required
        if inspector_name is None:
            description = f"Policy '{policy.id}' does not specify an inspector for strategy '{strategy}'"
        else:
            description = f"Inspector '{inspector_name}' for strategy '{strategy}' is not available in this verifier build"
        if required:
            status = Status.NOT_VERIFIABLE
            message = f"{description}; the rule was not evaluated and is NOT_VERIFIABLE."
        else:
            status = Status.SKIPPED
            message = f"{description}; the rule was skipped (required: false)."
        policies_path = self._model.model_files.get("policies")
        resource = Resource(path=policies_path)
        evidence = {
            "rule_id": policy.id,
            "strategy": strategy,
            "inspector": inspector_name,
            "required": required,
            "available": False,
        }
        diagnostic = Diagnostic(
            code=DiagnosticCode.INSPECTOR_UNAVAILABLE,
            severity=Severity.WARNING,
            message=f"{description} (policy '{policy.id}').",
            resource=resource,
            evidence=evidence,
        )
        result = RuleResult(
            rule_id=policy.id,
            title=policy.title,
            status=status,
            severity=policy.severity,
            source=inspector_name or strategy,
            resource=resource,
            evidence=evidence,
            message=message,
            recommendation=(
                "Use a verifier build that implements this inspector, or remove/adjust the policy if it is not required."
                if required
                else None
            ),
            required=required,
        )
        return result, diagnostic
