"""Load and validate an architecture repository.

Order of operations (per contract section 2):
1. Read ``architecture.yaml`` and parse YAML.
2. Check ``spec_version`` is SemVer inside the supported range before any model
   file is touched; reject otherwise with ``UNSUPPORTED_SPEC_VERSION``.
3. Validate the manifest against ``specification/schemas/architecture.schema.json``.
4. Resolve model paths safely inside the architecture root (no traversal, no
   symlink escape) and validate every model file against the schema shipped by
   the architecture repository (Draft 2020-12).
5. Run semantic validation (uniqueness and referential integrity).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity
from architecture_verifier.errors import (
    ArchitectureNotFoundError,
    ModelValidationError,
    SchemaValidationError,
    VerifierError,
)
from architecture_verifier.model.architecture import (
    ArchitectureModel,
    Deployment,
    DeploymentComponent,
    DeploymentEnvironment,
    IdentificationConventions,
    Interface,
    Layer,
    MappingConventions,
    Module,
    NamedItem,
    Policy,
    PolicyVerification,
    Relation,
    SystemModel,
    TerraformPath,
)
from architecture_verifier.schema_validation.semantic import validate_semantics
from architecture_verifier.schema_validation.validator import validate_against_schema

SUPPORTED_SPEC_RANGE = ">=1.0.0 <2.0.0"
_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")

_REQUIRED_MODEL_KEYS = ("system", "modules", "layers", "interfaces", "deployment", "policies")
_SCHEMA_FILES = {
    "architecture": "architecture.schema.json",
    "system": "system.schema.json",
    "modules": "modules.schema.json",
    "layers": "layers.schema.json",
    "interfaces": "interfaces.schema.json",
    "deployment": "deployment.schema.json",
    "policies": "policies.schema.json",
    "identification": "identification.schema.json",
}


class _YamlDocumentError(Exception):
    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


def _parse_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _YamlDocumentError(f"Cannot read file: {exc}") from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        line: int | None = None
        mark = getattr(exc, "problem_mark", None)
        if mark is not None:
            line = int(mark.line) + 1
        problem = getattr(exc, "problem", None) or str(exc)
        raise _YamlDocumentError(f"Invalid YAML: {problem}", line=line) from exc


def _normalize_rel_path(rel: str) -> str:
    """Normalize a manifest-declared relative path for reporting."""
    return Path(rel).as_posix()


def _resolve_inside_root(root: Path, rel: str, *, key: str, manifest_rel: str) -> Path:
    if rel.startswith("~") or os.path.isabs(rel) or Path(rel).is_absolute():
        raise SchemaValidationError(
            f"Model path for '{key}' in {manifest_rel} must be relative to the architecture root: {rel!r}",
            resource=Resource(path=manifest_rel),
            evidence={"key": key, "path": rel},
        )
    root_resolved = root.resolve()
    try:
        candidate = (root / rel).resolve(strict=False)
    except OSError as exc:
        raise SchemaValidationError(
            f"Model path for '{key}' in {manifest_rel} cannot be resolved: {rel!r} ({exc})",
            resource=Resource(path=manifest_rel),
            evidence={"key": key, "path": rel},
        ) from exc
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise SchemaValidationError(
            f"Model path for '{key}' in {manifest_rel} escapes the architecture root: {rel!r}",
            resource=Resource(path=manifest_rel),
            evidence={"key": key, "path": rel},
        )
    return candidate


def _check_spec_version(manifest: dict[str, Any], manifest_rel: str, schema_path: Path) -> str:
    spec_version = manifest.get("spec_version")
    if not isinstance(spec_version, str) or not _SEMVER_RE.match(spec_version):
        # Let the manifest JSON Schema produce the precise validation error.
        diagnostics = validate_against_schema(
            manifest, schema_path, instance_path=manifest_rel, schema_name=_SCHEMA_FILES["architecture"]
        )
        if not diagnostics:
            diagnostics = [
                Diagnostic(
                    code=DiagnosticCode.SCHEMA_VALIDATION_ERROR,
                    severity=Severity.ERROR,
                    message=f"{manifest_rel}: 'spec_version' must be a SemVer string MAJOR.MINOR.PATCH",
                    resource=Resource(path=manifest_rel),
                )
            ]
        raise SchemaValidationError("Invalid architecture manifest", diagnostics=diagnostics)

    match = _SEMVER_RE.match(spec_version)
    assert match is not None
    major = int(match.group(1))
    supported = major == 1
    if not supported:
        raise VerifierError(
            f"Unsupported architecture spec_version '{spec_version}': this verifier supports {SUPPORTED_SPEC_RANGE}",
            code=DiagnosticCode.UNSUPPORTED_SPEC_VERSION,
            resource=Resource(path=manifest_rel),
            evidence={"spec_version": spec_version, "supported_range": SUPPORTED_SPEC_RANGE},
        )
    return spec_version


def load_architecture(architecture_path: Path | str) -> ArchitectureModel:
    """Load, schema-validate, and semantically validate an architecture repository."""
    root = Path(architecture_path)
    if not root.exists():
        raise ArchitectureNotFoundError(
            f"Architecture path does not exist: {root}",
            resource=Resource(path=str(root)),
        )
    if root.is_file():
        if root.name != "architecture.yaml":
            raise ArchitectureNotFoundError(
                f"Architecture path must be a directory containing architecture.yaml (got file {root})",
                resource=Resource(path=str(root)),
            )
        root = root.parent
    manifest_path = root / "architecture.yaml"
    if not manifest_path.is_file():
        raise ArchitectureNotFoundError(
            f"No architecture.yaml found in architecture path: {root}",
            resource=Resource(path=str(root)),
        )
    manifest_rel = "architecture.yaml"

    try:
        manifest_raw = _parse_yaml(manifest_path)
    except _YamlDocumentError as exc:
        raise SchemaValidationError(
            f"{manifest_rel}: {exc.message}",
            resource=Resource(path=manifest_rel, line=exc.line),
        ) from exc
    if not isinstance(manifest_raw, dict):
        raise SchemaValidationError(
            f"{manifest_rel}: manifest must be a YAML mapping",
            resource=Resource(path=manifest_rel),
        )
    manifest: dict[str, Any] = manifest_raw

    schemas_dir = root / "specification" / "schemas"
    manifest_schema_path = schemas_dir / _SCHEMA_FILES["architecture"]

    spec_version = _check_spec_version(manifest, manifest_rel, manifest_schema_path)

    manifest_diagnostics = validate_against_schema(
        manifest,
        manifest_schema_path,
        instance_path=manifest_rel,
        schema_name=_SCHEMA_FILES["architecture"],
    )
    if manifest_diagnostics:
        raise SchemaValidationError(
            f"Architecture manifest failed schema validation with {len(manifest_diagnostics)} error(s)",
            diagnostics=manifest_diagnostics,
        )

    model_map = manifest["model"]
    assert isinstance(model_map, dict)
    keys_to_load = list(_REQUIRED_MODEL_KEYS)
    if "identification" in model_map:
        keys_to_load.append("identification")

    docs: dict[str, Any] = {}
    model_files: dict[str, str] = {}
    load_diagnostics: list[Diagnostic] = []
    for key in keys_to_load:
        rel = str(model_map[key])
        display = _normalize_rel_path(rel)
        model_files[key] = display
        try:
            resolved = _resolve_inside_root(root, rel, key=key, manifest_rel=manifest_rel)
        except SchemaValidationError as exc:
            load_diagnostics.extend(exc.diagnostics)
            continue
        if not resolved.exists():
            load_diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.MODEL_VALIDATION_ERROR,
                    severity=Severity.ERROR,
                    message=f"Model file for '{key}' declared in {manifest_rel} does not exist: {display}",
                    resource=Resource(path=display),
                    evidence={"key": key, "path": rel},
                )
            )
            continue
        if not resolved.is_file():
            load_diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.MODEL_VALIDATION_ERROR,
                    severity=Severity.ERROR,
                    message=f"Model path for '{key}' declared in {manifest_rel} is not a regular file: {display}",
                    resource=Resource(path=display),
                    evidence={"key": key, "path": rel},
                )
            )
            continue
        try:
            doc = _parse_yaml(resolved)
        except _YamlDocumentError as exc:
            load_diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.MODEL_VALIDATION_ERROR,
                    severity=Severity.ERROR,
                    message=f"{display}: {exc.message}",
                    resource=Resource(path=display, line=exc.line),
                    evidence={"key": key},
                )
            )
            continue
        schema_path = schemas_dir / _SCHEMA_FILES[key]
        schema_diags = validate_against_schema(
            doc,
            schema_path,
            instance_path=display,
            schema_name=_SCHEMA_FILES[key],
        )
        if schema_diags:
            load_diagnostics.extend(schema_diags)
            continue
        docs[key] = doc

    if load_diagnostics:
        message = f"Architecture model validation failed with {len(load_diagnostics)} error(s)"
        if all(d.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR for d in load_diagnostics):
            raise SchemaValidationError(message, diagnostics=load_diagnostics)
        raise VerifierError(message, diagnostics=load_diagnostics)

    semantic_diagnostics = validate_semantics(docs, model_files)
    if semantic_diagnostics:
        raise ModelValidationError(
            f"Architecture model failed semantic validation with {len(semantic_diagnostics)} error(s)",
            diagnostics=semantic_diagnostics,
        )

    return _build_model(
        root=root,
        spec_version=spec_version,
        manifest=manifest,
        docs=docs,
        model_files=model_files,
    )


def _build_model(
    *,
    root: Path,
    spec_version: str,
    manifest: dict[str, Any],
    docs: dict[str, Any],
    model_files: dict[str, str],
) -> ArchitectureModel:
    system_doc = docs["system"]
    context = system_doc.get("context", {})
    system = SystemModel(
        id=system_doc["id"],
        name=system_doc["name"],
        description=system_doc.get("description"),
        actors=tuple(_named_item(item) for item in context.get("actors", [])),
        external_systems=tuple(_named_item(item) for item in context.get("external_systems", [])),
    )

    layers_doc = docs["layers"]
    layers: dict[str, Layer] = {}
    for item in layers_doc["layers"]:
        layer = Layer(
            id=item["id"],
            name=item["name"],
            order=item["order"],
            description=item.get("description"),
        )
        layers[layer.id] = layer

    modules_doc = docs["modules"]
    modules: dict[str, Module] = {}
    for item in modules_doc["modules"]:
        module = Module(
            id=item["id"],
            name=item["name"],
            layer=item["layer"],
            description=item.get("description"),
            responsibilities=tuple(item.get("responsibilities", [])),
        )
        modules[module.id] = module
    relations = tuple(
        Relation(
            from_module=item["from"],
            to_module=item["to"],
            type=item["type"],
            description=item.get("description"),
        )
        for item in modules_doc.get("relations", [])
    )

    interfaces_doc = docs["interfaces"]
    interfaces = tuple(
        Interface(
            id=item["id"],
            name=item["name"],
            type=item["type"],
            source=item.get("source"),
            description=item.get("description"),
            provider=item.get("provider"),
            consumers=tuple(item.get("consumers", [])),
        )
        for item in interfaces_doc["interfaces"]
    )

    deployment_doc = docs["deployment"]
    deployment = Deployment(
        environments=tuple(
            DeploymentEnvironment(id=item["id"], name=item["name"], description=item.get("description"))
            for item in deployment_doc["environments"]
        ),
        components=tuple(
            DeploymentComponent(
                id=item["id"],
                name=item["name"],
                kind=item["kind"],
                module=item.get("module"),
                description=item.get("description"),
            )
            for item in deployment_doc.get("components", [])
        ),
        terraform=tuple(
            TerraformPath(path=item["path"], description=item.get("description"))
            for item in deployment_doc.get("terraform", [])
        ),
    )

    policies_doc = docs["policies"]
    policies: list[Policy] = []
    for item in policies_doc["rules"]:
        verification_doc = item["verification"]
        policies.append(
            Policy(
                id=item["id"],
                title=item["title"],
                description=item.get("description"),
                severity=Severity(item["severity"]),
                verification=PolicyVerification(
                    strategy=verification_doc["strategy"],
                    inspector=verification_doc.get("inspector"),
                    required=bool(verification_doc.get("required", True)),
                    params=dict(verification_doc.get("params") or {}),
                ),
            )
        )

    identification = IdentificationConventions.empty()
    if "identification" in docs:
        identification = _build_identification(docs["identification"])

    decisions = manifest.get("decisions", {})
    decisions_directory = str(decisions.get("directory", "decisions")) if isinstance(decisions, dict) else "decisions"

    return ArchitectureModel(
        root=root,
        spec_version=spec_version,
        manifest_name=str(manifest["name"]),
        manifest_description=manifest.get("description"),
        system=system,
        modules=modules,
        relations=relations,
        layers=layers,
        interfaces=interfaces,
        deployment=deployment,
        policies=tuple(policies),
        identification=identification,
        decisions_directory=decisions_directory,
        model_files=model_files,
    )


def _named_item(item: dict[str, Any]) -> NamedItem:
    return NamedItem(id=item["id"], name=item["name"], description=item.get("description"))


def _build_identification(doc: dict[str, Any]) -> IdentificationConventions:
    def mapping(section: Any) -> dict[str, MappingConventions]:
        result: dict[str, MappingConventions] = {}
        if not isinstance(section, dict):
            return result
        for key, value in section.items():
            if not isinstance(value, dict):
                continue
            result[key] = MappingConventions(
                paths=tuple(value.get("paths", [])),
                import_prefixes=tuple(value.get("import_prefixes", [])),
            )
        return result

    return IdentificationConventions(
        exclude=tuple(doc.get("exclude", [])),
        modules=mapping(doc.get("modules")),
        layers=mapping(doc.get("layers")),
    )
