"""Typed architecture model used by inspectors and reporters."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from architecture_verifier.core.models import Severity


@dataclass(frozen=True)
class NamedItem:
    id: str
    name: str
    description: str | None = None


@dataclass(frozen=True)
class SystemModel:
    id: str
    name: str
    description: str | None = None
    actors: tuple[NamedItem, ...] = ()
    external_systems: tuple[NamedItem, ...] = ()


@dataclass(frozen=True)
class Module:
    id: str
    name: str
    layer: str
    description: str | None = None
    responsibilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Relation:
    from_module: str
    to_module: str
    type: str
    description: str | None = None


@dataclass(frozen=True)
class Layer:
    id: str
    name: str
    order: int
    description: str | None = None


@dataclass(frozen=True)
class Interface:
    id: str
    name: str
    type: str
    source: str | None = None
    description: str | None = None
    provider: str | None = None
    consumers: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeploymentEnvironment:
    id: str
    name: str
    description: str | None = None


@dataclass(frozen=True)
class DeploymentComponent:
    id: str
    name: str
    kind: str
    module: str | None = None
    description: str | None = None


@dataclass(frozen=True)
class TerraformPath:
    path: str
    description: str | None = None


@dataclass(frozen=True)
class Deployment:
    environments: tuple[DeploymentEnvironment, ...] = ()
    components: tuple[DeploymentComponent, ...] = ()
    terraform: tuple[TerraformPath, ...] = ()


@dataclass(frozen=True)
class PolicyVerification:
    """How a policy is verified.

    ``required`` defaults to ``True`` when omitted in YAML (the contract
    mandates this for ``test-annotation``; Phase 1 applies the conservative
    default to all rules so unimplemented/unverifiable rules never pass
    silently).
    """

    strategy: str
    inspector: str | None = None
    required: bool = True
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Policy:
    id: str
    title: str
    severity: Severity
    verification: PolicyVerification
    description: str | None = None


@dataclass(frozen=True)
class MappingConventions:
    """Identification conventions for one module or layer."""

    paths: tuple[str, ...] = ()
    import_prefixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class IdentificationConventions:
    """Conventions mapping physical files/imports to model IDs."""

    exclude: tuple[str, ...] = ()
    modules: dict[str, MappingConventions] = field(default_factory=dict)
    layers: dict[str, MappingConventions] = field(default_factory=dict)

    @classmethod
    def empty(cls) -> IdentificationConventions:
        return cls()


@dataclass
class ArchitectureModel:
    """Fully loaded and validated architecture model.

    ``root`` is the architecture repository root. Phase 2 inspectors use it to
    read ADR files, Terraform paths, and interface sources without re-fetching.
    """

    root: Path
    spec_version: str
    manifest_name: str
    manifest_description: str | None
    system: SystemModel
    modules: dict[str, Module]
    relations: tuple[Relation, ...]
    layers: dict[str, Layer]
    interfaces: tuple[Interface, ...]
    deployment: Deployment
    policies: tuple[Policy, ...]
    identification: IdentificationConventions = field(default_factory=IdentificationConventions.empty)
    decisions_directory: str = "decisions"
    model_files: dict[str, str] = field(default_factory=dict)

    @property
    def module_ids(self) -> frozenset[str]:
        return frozenset(self.modules)

    @property
    def layer_ids(self) -> frozenset[str]:
        return frozenset(self.layers)

    def policy_by_id(self, rule_id: str) -> Policy | None:
        for policy in self.policies:
            if policy.id == rule_id:
                return policy
        return None
