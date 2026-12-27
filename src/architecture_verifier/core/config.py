"""Consumer configuration (``--config``) and scope filters.

The contract leaves the consumer config format open beyond "scope optionally
mapped to path filters via config". This verifier reads:

.. code-block:: yaml

    scopes:
      backend:
        include: ["src/**", "services/**"]   # optional; if set, only matching files are scanned
        exclude: ["**/generated/**"]        # optional; extra excludes on top of identification.exclude

An unmapped ``--scope`` label is kept as report metadata and scans the whole
target. Unknown top-level keys are tolerated for forward compatibility
(Phase 2 may add config sections); unknown keys inside a scope entry are
rejected so typos are not silently ignored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.errors import ConfigError


@dataclass(frozen=True)
class ScopeFilter:
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifierConfig:
    scopes: dict[str, ScopeFilter] = field(default_factory=dict)

    def filter_for_scope(self, scope: str) -> ScopeFilter:
        return self.scopes.get(scope, ScopeFilter())


def _config_error(message: str, path: Path, **evidence: Any) -> ConfigError:
    diag = Diagnostic(
        code=DiagnosticCode.CONFIGURATION_ERROR,
        severity=Severity.ERROR,
        message=message,
        resource=Resource(path=str(path)),
        evidence=evidence,
    )
    return ConfigError(message, diagnostics=[diag])


def _string_list(value: Any, *, label: str, path: Path) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise _config_error(f"{label} must be a list of non-empty strings in config {path}", path, field=label)
    return tuple(value)


def load_config(path: str | Path | None) -> VerifierConfig:
    """Load and validate consumer config YAML; ``None`` yields an empty config."""
    if path is None:
        return VerifierConfig()
    config_path = Path(path)
    if not config_path.is_file():
        raise _config_error(f"Config file not found: {config_path}", config_path)
    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _config_error(f"Cannot read config file {config_path}: {exc}", config_path) from exc
    try:
        document = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = int(mark.line) + 1 if mark is not None else None
        problem = getattr(exc, "problem", None) or str(exc)
        raise _config_error(f"Invalid YAML in config {config_path}: {problem}", config_path, line=line) from exc
    if document is None:
        return VerifierConfig()
    if not isinstance(document, dict):
        raise _config_error(f"Config {config_path} must be a YAML mapping", config_path)

    scopes_raw = document.get("scopes")
    if scopes_raw is None:
        return VerifierConfig()
    if not isinstance(scopes_raw, dict):
        raise _config_error(f"'scopes' in config {config_path} must be a mapping of scope name to filters", config_path)

    scopes: dict[str, ScopeFilter] = {}
    for scope_name, entry in scopes_raw.items():
        if not isinstance(scope_name, str) or not scope_name:
            raise _config_error(f"Scope names in config {config_path} must be non-empty strings", config_path)
        if entry is None:
            scopes[scope_name] = ScopeFilter()
            continue
        if not isinstance(entry, dict):
            raise _config_error(
                f"Scope '{scope_name}' in config {config_path} must be a mapping with 'include'/'exclude' lists",
                config_path,
                scope=scope_name,
            )
        unknown = sorted(set(entry) - {"include", "exclude"})
        if unknown:
            raise _config_error(
                f"Scope '{scope_name}' in config {config_path} has unknown key(s): {', '.join(map(str, unknown))}",
                config_path,
                scope=scope_name,
                unknown_keys=unknown,
            )
        include = _string_list(entry["include"], label=f"scopes.{scope_name}.include", path=config_path) if "include" in entry else ()
        exclude = _string_list(entry["exclude"], label=f"scopes.{scope_name}.exclude", path=config_path) if "exclude" in entry else ()
        scopes[scope_name] = ScopeFilter(include=include, exclude=exclude)

    return VerifierConfig(scopes=scopes)
