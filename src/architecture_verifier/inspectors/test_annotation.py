"""Test-annotation inspector (`strategy: test-annotation`).

Scans target source for ``@architecture-rule <RULE-ID>`` comments attached to
recognized test declarations, correlates exactly one annotated test with test
report executions and reports PASS only when that test actually executed and
passed. Presence of an annotation is never treated as evidence.
"""

from __future__ import annotations

from typing import Any

from architecture_verifier.annotations.extract import RuleAnnotationAssociation
from architecture_verifier.annotations.source import FileAnnotationSource, RuleAnnotationScanResult
from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity, Status
from architecture_verifier.inspectors.base import InspectorContext, InspectorOutcome
from architecture_verifier.model.architecture import Policy
from architecture_verifier.test_reports.correlation import correlate
from architecture_verifier.test_reports.models import TestExecution, TestStatus

_MESSAGE_LIMIT = 500


def _shorten(text: str | None, limit: int = _MESSAGE_LIMIT) -> str | None:
    if not text:
        return None
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "..."


def _annotation_source(context: InspectorContext) -> FileAnnotationSource:
    source = context.annotation_source
    if isinstance(source, FileAnnotationSource):
        return source
    model = context.model
    scope_filter = context.config.filter_for_scope(context.scope)
    return FileAnnotationSource(
        context.target_root,
        known_module_ids=model.module_ids,
        known_layer_ids=model.layer_ids,
        known_rule_ids=frozenset(policy.id for policy in model.policies),
        exclude_globs=(*model.identification.exclude, *scope_filter.exclude),
        include_globs=scope_filter.include,
    )


def _base_evidence(rule: Policy, association: RuleAnnotationAssociation) -> dict[str, Any]:
    test = association.test
    return {
        "rule_id": rule.id,
        "file": test.file,
        "test": test.name,
        "test_identity": test.identity,
        "language": test.language,
        "framework_hint": test.framework,
        "annotation": {"file": association.file, "line": association.line, "rule_id": rule.id},
        "declaration": test.to_evidence(),
    }


def _execution_evidence(rule: Policy, association: RuleAnnotationAssociation, execution: TestExecution) -> dict[str, Any]:
    evidence = _base_evidence(rule, association)
    evidence.update(
        {
            "framework": execution.framework,
            "execution_status": str(execution.status),
            "execution": execution.to_evidence(),
        }
    )
    return evidence


class TestAnnotationInspector:
    __test__ = False  # Prevent pytest from collecting this inspector class.
    name = "test-annotation"

    def inspect(self, rule: Policy, context: InspectorContext) -> InspectorOutcome:
        # Trigger the shared source scan so parse diagnostics are reported.
        context.source_scan()
        source = _annotation_source(context)
        scan: RuleAnnotationScanResult = source.rule_scan()
        loaded = context.test_report_data()
        diagnostics: list[Diagnostic] = [*scan.diagnostics, *loaded.diagnostics]

        if rule.id in scan.duplicate_rules:
            associations = scan.associations_by_rule.get(rule.id, [])
            occurrences = [item.occurrence() for item in associations]
            first = associations[0]
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Rule '{rule.id}' has duplicate @architecture-rule annotations "
                    f"({len(associations)} occurrences); a rule must map to exactly one test."
                ),
                resource=Resource(path=first.file, line=first.line),
                evidence={
                    "rule_id": rule.id,
                    "reason": "duplicate_annotation",
                    "occurrences": occurrences,
                },
                recommendation=(
                    "Keep exactly one @architecture-rule annotation on one recognized test declaration "
                    "for this rule and re-run."
                ),
                diagnostics=diagnostics,
            )

        associations = scan.associations_by_rule.get(rule.id, [])
        issues = scan.issues_by_rule.get(rule.id, [])
        if issues:
            first_issue = issues[0]
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"An annotation for rule '{rule.id}' was found but is not usable: {first_issue.message}"
                ),
                resource=Resource(path=first_issue.file, line=first_issue.line),
                evidence={
                    "rule_id": rule.id,
                    "reason": "invalid_annotation_attachment",
                    "annotations_found": len(associations),
                    "issues": [
                        {
                            "code": str(issue.code),
                            "message": issue.message,
                            "file": issue.file,
                            "line": issue.line,
                            "test_identity": issue.test_identity,
                        }
                        for issue in issues
                    ],
                },
                recommendation=(
                    "Place @architecture-rule directly above a recognized test declaration "
                    "(for example a pytest test_* function, Jest/Vitest test()/it(), JUnit @Test "
                    "method or Rust #[test] function)."
                ),
                diagnostics=diagnostics,
            )
        if not associations:
            if rule.verification.required:
                return InspectorOutcome(
                    status=Status.NOT_VERIFIABLE,
                    message=(
                        f"No test annotated with '@architecture-rule {rule.id}' was found in the inspected scope."
                    ),
                    evidence={
                        "rule_id": rule.id,
                        "reason": "no_annotation",
                        "annotations_found": 0,
                        "required": True,
                        "scanned_files": len(scan.scanned_files),
                    },
                    recommendation=(
                        f"Add '@architecture-rule {rule.id}' directly above a recognized test that verifies "
                        "this rule, run the tests and pass the report with --test-report."
                    ),
                    diagnostics=diagnostics,
                )
            return InspectorOutcome(
                status=Status.SKIPPED,
                message=(
                    f"No test annotated with '@architecture-rule {rule.id}' was found; rule skipped "
                    "because required is false."
                ),
                evidence={
                    "rule_id": rule.id,
                    "reason": "no_annotation",
                    "annotations_found": 0,
                    "required": False,
                    "scanned_files": len(scan.scanned_files),
                },
                diagnostics=diagnostics,
            )

        association = associations[0]
        test = association.test
        resource = Resource(path=test.file, line=association.line)
        evidence_base = _base_evidence(rule, association)
        evidence_base["framework_hints"] = [test.framework]

        if loaded.has_errors:
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Annotated test '{test.identity}' for rule '{rule.id}' could not be verified because "
                    "one or more test reports failed to load."
                ),
                resource=resource,
                evidence={
                    **evidence_base,
                    "reason": "test_report_error",
                    "reports": list(loaded.files),
                },
                recommendation="Fix the missing, unreadable or malformed test report input(s) and re-run.",
                diagnostics=diagnostics,
            )

        if not loaded.files:
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Annotated test '{test.identity}' for rule '{rule.id}' was found, but no test reports "
                    "were provided to verify that it ran and passed."
                ),
                resource=resource,
                evidence={
                    **evidence_base,
                    "reason": "no_test_reports",
                    "reports": [],
                },
                recommendation="Run the test suite and pass the report with --test-report / test-reports.",
                diagnostics=diagnostics,
            )

        outcome = correlate(test, loaded.executions)
        if outcome.reason == "not_found" or not outcome.matches:
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Annotated test '{test.identity}' for rule '{rule.id}' was not found in the provided "
                    "test reports (test not executed or identity mismatch)."
                ),
                resource=resource,
                evidence={
                    **evidence_base,
                    "reason": "test_not_found",
                    "reports": list(loaded.files),
                    "frameworks": list(loaded.frameworks),
                    "executions_searched": len(loaded.executions),
                },
                recommendation=(
                    "Run the annotated test so it appears in a fresh report, run tests from the repository "
                    "root so file paths match, and ensure the annotation sits on the executed test."
                ),
                diagnostics=diagnostics,
            )

        if outcome.reason == "ambiguous":
            ambiguous = Diagnostic(
                code=DiagnosticCode.AMBIGUOUS_TEST,
                severity=Severity.WARNING,
                message=(
                    f"Annotated test '{test.identity}' for rule '{rule.id}' matched {len(outcome.matches)} "
                    "test executions; correlation must be unique"
                ),
                resource=resource,
                evidence={
                    "rule_id": rule.id,
                    "test_identity": test.identity,
                    "matches": outcome.match_details,
                },
            )
            return InspectorOutcome(
                status=Status.NOT_VERIFIABLE,
                message=(
                    f"Annotated test '{test.identity}' for rule '{rule.id}' matched {len(outcome.matches)} "
                    "executions in the test reports; cannot correlate unambiguously."
                ),
                resource=resource,
                evidence={
                    **evidence_base,
                    "reason": "ambiguous_test",
                    "reports": list(loaded.files),
                    "matched_executions": [execution.to_evidence() for execution in outcome.matches],
                    "matches": outcome.match_details,
                },
                recommendation=(
                    "Provide one fresh report per annotated test (or avoid duplicate/parametrized executions) "
                    "so exactly one execution matches the annotation."
                ),
                diagnostics=[*diagnostics, ambiguous],
            )

        execution = outcome.matches[0]
        evidence = _execution_evidence(rule, association, execution)
        evidence["reports"] = list(loaded.files)
        evidence["match"] = outcome.match_details[0]
        if execution.report_format == "junit" and test.language in ("javascript", "typescript"):
            evidence["framework"] = execution.framework

        if execution.status == TestStatus.PASSED:
            return InspectorOutcome(
                status=Status.PASS,
                message=(
                    f"Annotated test '{test.identity}' passed in {execution.framework} report "
                    f"'{execution.report_path}' for rule '{rule.id}'."
                ),
                resource=resource,
                evidence=evidence,
                diagnostics=diagnostics,
            )

        if execution.status == TestStatus.FAILED:
            failure = _shorten(execution.message)
            message = (
                f"Annotated test '{test.identity}' failed in {execution.framework} report "
                f"'{execution.report_path}' for rule '{rule.id}'."
            )
            if failure:
                message += f" {failure}"
            if failure:
                evidence["failure_message"] = failure
            return InspectorOutcome(
                status=Status.FAIL,
                message=message,
                resource=resource,
                evidence=evidence,
                recommendation=(
                    f"Fix the failing test or the architectural violation it detects for rule {rule.id}."
                ),
                diagnostics=diagnostics,
            )

        status_label = str(execution.status)
        evidence["reason"] = f"test_{status_label}"
        return InspectorOutcome(
            status=Status.NOT_VERIFIABLE,
            message=(
                f"Annotated test '{test.identity}' for rule '{rule.id}' has execution status "
                f"'{status_label}' in {execution.framework} report '{execution.report_path}'; "
                "skipped or errored tests are not evidence of compliance."
            ),
            resource=resource,
            evidence=evidence,
            recommendation=(
                "Run the test to completion and ensure it passes; skipped or errored tests never satisfy "
                "a test-annotation rule."
            ),
            diagnostics=diagnostics,
        )
