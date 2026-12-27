from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from architecture_verifier.core.models import DiagnosticCode
from architecture_verifier.errors import (
    ArchitectureNotFoundError,
    ModelValidationError,
    SchemaValidationError,
    VerifierError,
)
from architecture_verifier.parser import load_architecture
from tests.helpers import (
    ARCH_EXAMPLE,
    copy_architecture,
    mutate_yaml,
)


def test_load_example_architecture() -> None:
    model = load_architecture(ARCH_EXAMPLE)
    assert model.spec_version == "1.0.0"
    assert model.manifest_name == "Example Inventory Platform"
    assert set(model.modules) == {"catalog", "orders", "billing", "notifications"}
    assert model.modules["orders"].layer == "application"
    assert model.modules["catalog"].layer == "domain"
    assert model.layers["domain"].order == 1
    assert len(model.relations) == 3
    assert len(model.interfaces) == 1
    assert model.interfaces[0].provider == "orders"
    assert model.interfaces[0].consumers == ("billing",)
    assert model.deployment.components[1].module == "notifications"
    assert model.deployment.terraform[0].path == "infrastructure/terraform"
    assert model.decisions_directory == "decisions"
    assert [policy.id for policy in model.policies] == [
        "EXAMPLE-ARCH-001",
        "EXAMPLE-ARCH-002",
        "EXAMPLE-ARCH-003",
        "EXAMPLE-ARCH-004",
        "EXAMPLE-ARCH-005",
    ]
    orders_policy = model.policy_by_id("EXAMPLE-ARCH-001")
    assert orders_policy is not None
    assert orders_policy.verification.params["forbidden"] == [{"from": "orders", "to": "notifications"}]
    assert model.identification.modules["orders"].paths == ("src/orders/**", "src/test/java/**/orders/**")
    assert model.identification.layers["application"].import_prefixes == (
        "application",
        "com.example.application",
        "crate::application",
    )


def test_load_accepts_path_to_manifest_file() -> None:
    model = load_architecture(ARCH_EXAMPLE / "architecture.yaml")
    assert model.spec_version == "1.0.0"


def test_load_without_optional_identification(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate(manifest: dict[str, Any]) -> None:
        del manifest["model"]["identification"]

    mutate_yaml(arch / "architecture.yaml", mutate)
    (arch / "model" / "identification.yaml").unlink()
    model = load_architecture(arch)
    assert model.identification.modules == {}
    assert model.identification.layers == {}
    assert model.identification.exclude == ()


def test_missing_architecture_path(tmp_path: Path) -> None:
    with pytest.raises(ArchitectureNotFoundError) as excinfo:
        load_architecture(tmp_path / "does-not-exist")
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.NO_ARCHITECTURE_PATH


def test_missing_manifest_in_existing_directory(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ArchitectureNotFoundError) as excinfo:
        load_architecture(empty)
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.NO_ARCHITECTURE_PATH


def test_non_manifest_file_path_rejected(tmp_path: Path) -> None:
    other = tmp_path / "something.yaml"
    other.write_text("a: 1\n", encoding="utf-8")
    with pytest.raises(ArchitectureNotFoundError):
        load_architecture(other)


def test_unsupported_spec_version_rejected_before_model_files_are_read(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest.__setitem__("spec_version", "2.0.0"))
    # Remove all model files: the version check must fail before touching them.
    for model_file in (arch / "model").iterdir():
        model_file.unlink()
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    diagnostics = excinfo.value.diagnostics
    assert len(diagnostics) == 1
    assert diagnostics[0].code == DiagnosticCode.UNSUPPORTED_SPEC_VERSION
    assert "2.0.0" in diagnostics[0].message
    assert ">=1.0.0 <2.0.0" in diagnostics[0].message


@pytest.mark.parametrize("version", ["0.9.0", "0.0.1", "2.0.0", "10.0.0"])
def test_unsupported_spec_versions(tmp_path: Path, version: str) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest.__setitem__("spec_version", version))
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.UNSUPPORTED_SPEC_VERSION


@pytest.mark.parametrize("version", ["1.0.0", "1.5.0", "1.99.99"])
def test_supported_spec_versions(tmp_path: Path, version: str) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest.__setitem__("spec_version", version))
    model = load_architecture(arch)
    assert model.spec_version == version


@pytest.mark.parametrize("version", ["1.0", "01.0.0", "1.02.0"])
def test_malformed_spec_version_is_schema_error(tmp_path: Path, version: str) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest.__setitem__("spec_version", version))
    with pytest.raises(SchemaValidationError) as excinfo:
        load_architecture(arch)
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.SCHEMA_VALIDATION_ERROR
    assert excinfo.value.diagnostics[0].resource.path == "architecture.yaml"


def test_manifest_schema_violation(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate(manifest: dict[str, Any]) -> None:
        del manifest["name"]

    mutate_yaml(arch / "architecture.yaml", mutate)
    with pytest.raises(SchemaValidationError) as excinfo:
        load_architecture(arch)
    assert all(d.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR for d in excinfo.value.diagnostics)
    assert any("name" in d.message for d in excinfo.value.diagnostics)


@pytest.mark.parametrize("bad_path", ["../../outside.yaml", "/etc/passwd", "~/architecture.yaml"])
def test_model_path_traversal_and_absolute_paths_rejected(tmp_path: Path, bad_path: str) -> None:
    arch = copy_architecture(tmp_path)
    mutate_yaml(arch / "architecture.yaml", lambda manifest: manifest["model"].__setitem__("modules", bad_path))
    with pytest.raises(SchemaValidationError) as excinfo:
        load_architecture(arch)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR
    assert "must be relative" in diagnostic.message or "escapes" in diagnostic.message


def test_symlink_escape_rejected(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    outside = tmp_path / "outside-modules.yaml"
    outside.write_text((arch / "model" / "modules.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    modules_path = arch / "model" / "modules.yaml"
    modules_path.unlink()
    modules_path.symlink_to(outside)
    with pytest.raises(SchemaValidationError) as excinfo:
        load_architecture(arch)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR
    assert "escapes the architecture root" in diagnostic.message


def test_missing_model_file(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    (arch / "model" / "deployment.yaml").unlink()
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    diagnostics = excinfo.value.diagnostics
    assert len(diagnostics) == 1
    assert diagnostics[0].code == DiagnosticCode.MODEL_VALIDATION_ERROR
    assert "does not exist" in diagnostics[0].message
    assert diagnostics[0].resource.path == "model/deployment.yaml"


def test_missing_schema_file(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    (arch / "specification" / "schemas" / "layers.schema.json").unlink()
    with pytest.raises(SchemaValidationError) as excinfo:
        load_architecture(arch)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR
    assert "layers.schema.json" in diagnostic.message


def test_model_schema_violation_reports_path_and_schema(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate(modules: dict[str, Any]) -> None:
        del modules["modules"][0]["layer"]

    mutate_yaml(arch / "model" / "modules.yaml", mutate)
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    diagnostics = excinfo.value.diagnostics
    assert diagnostics
    assert all(d.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR for d in diagnostics)
    assert any(d.resource.path == "model/modules.yaml" for d in diagnostics)
    assert any(d.evidence.get("schema") == "modules.schema.json" for d in diagnostics)
    assert any("layer" in d.message for d in diagnostics)


def test_model_yaml_syntax_error(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    (arch / "model" / "layers.yaml").write_text("layers: [\n", encoding="utf-8")
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.MODEL_VALIDATION_ERROR
    assert diagnostic.resource.path == "model/layers.yaml"
    assert "Invalid YAML" in diagnostic.message


def test_semantic_validation_collects_referential_and_uniqueness_errors(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate_modules(data: dict[str, Any]) -> None:
        catalog = dict(data["modules"][0])
        data["modules"].append(catalog)  # duplicate catalog
        data["modules"][1]["layer"] = "nonexistent-layer"  # orders references unknown layer
        data["relations"].append({"from": "orders", "to": "ghost-module", "type": "depends_on"})

    def mutate_interfaces(data: dict[str, Any]) -> None:
        data["interfaces"][0]["provider"] = "ghost-provider"
        data["interfaces"][0]["consumers"] = ["billing", "ghost-consumer"]

    def mutate_deployment(data: dict[str, Any]) -> None:
        duplicate = dict(data["components"][0])
        duplicate["module"] = "ghost-component-module"
        data["components"].append(duplicate)  # duplicate id 'api' + unknown module

    def mutate_policies(data: dict[str, Any]) -> None:
        data["rules"].append(dict(data["rules"][0]))  # duplicate EXAMPLE-ARCH-001

    def mutate_identification(data: dict[str, Any]) -> None:
        data["modules"]["ghost-ident"] = {"paths": ["src/ghost/**"]}
        data["layers"]["ghost-layer-ident"] = {"paths": ["src/ghost-layer/**"]}

    def mutate_system(data: dict[str, Any]) -> None:
        data["context"]["actors"].append({"id": "customer", "name": "Duplicate"})
        data["context"]["external_systems"].append({"id": "payment-gateway", "name": "Duplicate"})

    mutate_yaml(arch / "model" / "modules.yaml", mutate_modules)
    mutate_yaml(arch / "model" / "interfaces.yaml", mutate_interfaces)
    mutate_yaml(arch / "model" / "deployment.yaml", mutate_deployment)
    mutate_yaml(arch / "model" / "policies.yaml", mutate_policies)
    mutate_yaml(arch / "model" / "identification.yaml", mutate_identification)
    mutate_yaml(arch / "model" / "system.yaml", mutate_system)

    with pytest.raises(ModelValidationError) as excinfo:
        load_architecture(arch)
    diagnostics = excinfo.value.diagnostics
    assert all(d.code == DiagnosticCode.MODEL_VALIDATION_ERROR for d in diagnostics)
    messages = "\n".join(d.message for d in diagnostics)
    assert "Duplicate module id 'catalog'" in messages
    assert "Module 'orders' references undefined layer 'nonexistent-layer'" in messages
    assert "references undefined module 'ghost-module' as 'to'" in messages
    assert "undefined provider module 'ghost-provider'" in messages
    assert "undefined consumer module 'ghost-consumer'" in messages
    assert "Duplicate deployment component id 'api'" in messages
    assert "references undefined module 'ghost-component-module'" in messages
    assert "Duplicate policy id 'EXAMPLE-ARCH-001'" in messages
    assert "Duplicate actor id 'customer'" in messages
    assert "Duplicate external system id 'payment-gateway'" in messages
    assert "Identification conventions for module 'ghost-ident' reference an undefined module" in messages
    assert "Identification conventions for layer 'ghost-layer-ident' reference an undefined layer" in messages


def test_semantic_validation_of_inspector_params(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate(policies: dict[str, Any]) -> None:
        for rule in policies["rules"]:
            if rule["id"] == "EXAMPLE-ARCH-001":
                rule["verification"]["params"]["forbidden"][0]["to"] = "ghost-module"
            if rule["id"] == "EXAMPLE-ARCH-003":
                rule["verification"]["params"]["forbidden"][0]["from_layer"] = "ghost-layer"

    mutate_yaml(arch / "model" / "policies.yaml", mutate)
    with pytest.raises(ModelValidationError) as excinfo:
        load_architecture(arch)
    messages = "\n".join(d.message for d in excinfo.value.diagnostics)
    assert "undefined module 'ghost-module'" in messages
    assert "undefined layer 'ghost-layer'" in messages


def test_semantic_validation_of_empty_forbidden_params(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)

    def mutate(policies: dict[str, Any]) -> None:
        policies["rules"][0]["verification"]["params"]["forbidden"] = []

    mutate_yaml(arch / "model" / "policies.yaml", mutate)
    with pytest.raises(ModelValidationError) as excinfo:
        load_architecture(arch)
    assert any("params.forbidden must be a non-empty list" in d.message for d in excinfo.value.diagnostics)


def test_model_file_must_be_mapping(tmp_path: Path) -> None:
    arch = copy_architecture(tmp_path)
    layers_path = arch / "model" / "layers.yaml"
    layers_path.write_text("- not\n- a\n- mapping\n", encoding="utf-8")
    with pytest.raises(VerifierError) as excinfo:
        load_architecture(arch)
    assert any(d.code == DiagnosticCode.SCHEMA_VALIDATION_ERROR for d in excinfo.value.diagnostics)
