"""Semantic validation rules that JSON Schema cannot express (referential integrity, uniqueness)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from architecture_verifier.core.models import Diagnostic, DiagnosticCode, Resource, Severity


def _diag(message: str, path: str, **evidence: Any) -> Diagnostic:
    return Diagnostic(
        code=DiagnosticCode.MODEL_VALIDATION_ERROR,
        severity=Severity.ERROR,
        message=message,
        resource=Resource(path=path),
        evidence=evidence,
    )


def _require_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _require_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _item_id(item: Any) -> str | None:
    if isinstance(item, dict) and isinstance(item.get("id"), str):
        return item["id"]
    return None


def validate_semantics(
    docs: Mapping[str, Any],
    model_files: Mapping[str, str],
) -> list[Diagnostic]:
    """Validate cross-file references and uniqueness.

    ``docs`` maps model keys (``modules``, ``layers``, ...) to parsed YAML
    documents; ``model_files`` maps the same keys to the manifest-relative paths
    used in diagnostics. Model JSON Schema validation must run first.
    """
    diagnostics: list[Diagnostic] = []

    def path_of(key: str) -> str:
        return model_files.get(key, f"{key}.yaml")

    # --- System context -------------------------------------------------
    system_doc = _require_mapping(docs.get("system"))
    context = _require_mapping(system_doc.get("context"))
    for section in ("actors", "external_systems"):
        seen_ids: set[str] = set()
        singular = "actor" if section == "actors" else "external system"
        for item in _require_list(context.get(section)):
            item_id = _item_id(item)
            if item_id is None:
                continue
            if item_id in seen_ids:
                diagnostics.append(
                    _diag(
                        f"Duplicate {singular} id '{item_id}' in {path_of('system')}",
                        path_of("system"),
                        section=f"context.{section}",
                        id=item_id,
                    )
                )
            seen_ids.add(item_id)

    # --- Layers ---------------------------------------------------------
    layers_doc = _require_mapping(docs.get("layers"))
    layer_ids: set[str] = set()
    for item in _require_list(layers_doc.get("layers")):
        layer_id = _item_id(item)
        if layer_id is None:
            continue
        if layer_id in layer_ids:
            diagnostics.append(
                _diag(f"Duplicate layer id '{layer_id}' in {path_of('layers')}", path_of("layers"), section="layers", id=layer_id)
            )
        layer_ids.add(layer_id)

    # --- Modules and relations -----------------------------------------
    modules_doc = _require_mapping(docs.get("modules"))
    module_ids: set[str] = set()
    for item in _require_list(modules_doc.get("modules")):
        module_id = _item_id(item)
        if module_id is None:
            continue
        if module_id in module_ids:
            diagnostics.append(
                _diag(
                    f"Duplicate module id '{module_id}' in {path_of('modules')}",
                    path_of("modules"),
                    section="modules",
                    id=module_id,
                )
            )
        module_ids.add(module_id)
        layer_ref = item.get("layer") if isinstance(item, dict) else None
        if isinstance(layer_ref, str) and layer_ref not in layer_ids:
            diagnostics.append(
                _diag(
                    f"Module '{module_id}' references undefined layer '{layer_ref}' in {path_of('modules')}",
                    path_of("modules"),
                    section="modules",
                    id=module_id,
                    layer=layer_ref,
                )
            )
    for relation in _require_list(modules_doc.get("relations")):
        if not isinstance(relation, dict):
            continue
        for end in ("from", "to"):
            ref = relation.get(end)
            if isinstance(ref, str) and ref not in module_ids:
                diagnostics.append(
                    _diag(
                        f"Relation in {path_of('modules')} references undefined module '{ref}' as '{end}'",
                        path_of("modules"),
                        section="relations",
                        end=end,
                        module=ref,
                    )
                )

    # --- Interfaces -----------------------------------------------------
    interfaces_doc = _require_mapping(docs.get("interfaces"))
    interface_ids: set[str] = set()
    for item in _require_list(interfaces_doc.get("interfaces")):
        interface_id = _item_id(item)
        if interface_id is None:
            continue
        if interface_id in interface_ids:
            diagnostics.append(
                _diag(
                    f"Duplicate interface id '{interface_id}' in {path_of('interfaces')}",
                    path_of("interfaces"),
                    section="interfaces",
                    id=interface_id,
                )
            )
        interface_ids.add(interface_id)
        provider = item.get("provider") if isinstance(item, dict) else None
        if isinstance(provider, str) and provider not in module_ids:
            diagnostics.append(
                _diag(
                    f"Interface '{interface_id}' references undefined provider module '{provider}' in {path_of('interfaces')}",
                    path_of("interfaces"),
                    section="interfaces",
                    id=interface_id,
                    provider=provider,
                )
            )
        consumers = item.get("consumers") if isinstance(item, dict) else None
        for consumer in _require_list(consumers):
            if isinstance(consumer, str) and consumer not in module_ids:
                diagnostics.append(
                    _diag(
                        f"Interface '{interface_id}' references undefined consumer module '{consumer}' in {path_of('interfaces')}",
                        path_of("interfaces"),
                        section="interfaces",
                        id=interface_id,
                        consumer=consumer,
                    )
                )

    # --- Deployment -----------------------------------------------------
    deployment_doc = _require_mapping(docs.get("deployment"))
    environment_ids: set[str] = set()
    for item in _require_list(deployment_doc.get("environments")):
        env_id = _item_id(item)
        if env_id is None:
            continue
        if env_id in environment_ids:
            diagnostics.append(
                _diag(
                    f"Duplicate environment id '{env_id}' in {path_of('deployment')}",
                    path_of("deployment"),
                    section="environments",
                    id=env_id,
                )
            )
        environment_ids.add(env_id)
    component_ids: set[str] = set()
    for item in _require_list(deployment_doc.get("components")):
        component_id = _item_id(item)
        if component_id is None:
            continue
        if component_id in component_ids:
            diagnostics.append(
                _diag(
                    f"Duplicate deployment component id '{component_id}' in {path_of('deployment')}",
                    path_of("deployment"),
                    section="components",
                    id=component_id,
                )
            )
        component_ids.add(component_id)
        module_ref = item.get("module") if isinstance(item, dict) else None
        if isinstance(module_ref, str) and module_ref not in module_ids:
            diagnostics.append(
                _diag(
                    f"Deployment component '{component_id}' references undefined module '{module_ref}' in {path_of('deployment')}",
                    path_of("deployment"),
                    section="components",
                    id=component_id,
                    module=module_ref,
                )
            )

    # --- Policies -------------------------------------------------------
    policies_doc = _require_mapping(docs.get("policies"))
    policy_ids: set[str] = set()
    for item in _require_list(policies_doc.get("rules")):
        policy_id = _item_id(item)
        if policy_id is None:
            continue
        if policy_id in policy_ids:
            diagnostics.append(
                _diag(
                    f"Duplicate policy id '{policy_id}' in {path_of('policies')}",
                    path_of("policies"),
                    section="rules",
                    id=policy_id,
                )
            )
        policy_ids.add(policy_id)
        _validate_policy_params(item, path_of("policies"), module_ids, layer_ids, diagnostics)

    # --- Identification conventions ------------------------------------
    identification_doc = docs.get("identification")
    if isinstance(identification_doc, dict):
        ident_path = path_of("identification")
        ident_modules = _require_mapping(identification_doc.get("modules"))
        for module_id in ident_modules:
            if module_id not in module_ids:
                diagnostics.append(
                    _diag(
                        f"Identification conventions for module '{module_id}' reference an undefined module in {ident_path}",
                        ident_path,
                        section="modules",
                        id=module_id,
                    )
                )
        ident_layers = _require_mapping(identification_doc.get("layers"))
        for layer_id in ident_layers:
            if layer_id not in layer_ids:
                diagnostics.append(
                    _diag(
                        f"Identification conventions for layer '{layer_id}' reference an undefined layer in {ident_path}",
                        ident_path,
                        section="layers",
                        id=layer_id,
                    )
                )

    return diagnostics


def _validate_policy_params(
    policy: Any,
    path: str,
    module_ids: set[str],
    layer_ids: set[str],
    diagnostics: list[Diagnostic],
) -> None:
    if not isinstance(policy, dict):
        return
    policy_id = policy.get("id")
    verification = policy.get("verification")
    if not isinstance(verification, dict):
        return
    strategy = verification.get("strategy")
    inspector = verification.get("inspector")
    params = verification.get("params")
    params = params if isinstance(params, dict) else {}
    prefix = f"Policy '{policy_id}'"

    if strategy == "static-analysis" and inspector == "module-dependencies":
        forbidden = params.get("forbidden")
        if not isinstance(forbidden, list) or not forbidden:
            diagnostics.append(
                _diag(
                    f"{prefix}: params.forbidden must be a non-empty list of {{from, to}} module pairs",
                    path,
                    section="rules",
                    id=policy_id,
                    inspector=inspector,
                )
            )
            return
        for index, entry in enumerate(forbidden):
            if not isinstance(entry, dict) or not isinstance(entry.get("from"), str) or not isinstance(entry.get("to"), str):
                diagnostics.append(
                    _diag(
                        f"{prefix}: params.forbidden[{index}] must be an object with string 'from' and 'to'",
                        path,
                        section="rules",
                        id=policy_id,
                        inspector=inspector,
                        index=index,
                    )
                )
                continue
            for field_name in ("from", "to"):
                module_id = entry[field_name]
                if module_id not in module_ids:
                    diagnostics.append(
                        _diag(
                            f"{prefix}: params.forbidden[{index}].{field_name} references undefined module '{module_id}'",
                            path,
                            section="rules",
                            id=policy_id,
                            inspector=inspector,
                            index=index,
                            module=module_id,
                        )
                    )

    if strategy == "static-analysis" and inspector == "layers":
        forbidden = params.get("forbidden")
        if not isinstance(forbidden, list) or not forbidden:
            diagnostics.append(
                _diag(
                    f"{prefix}: params.forbidden must be a non-empty list of {{from_layer, to_layer}} layer pairs",
                    path,
                    section="rules",
                    id=policy_id,
                    inspector=inspector,
                )
            )
            return
        for index, entry in enumerate(forbidden):
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("from_layer"), str)
                or not isinstance(entry.get("to_layer"), str)
            ):
                diagnostics.append(
                    _diag(
                        f"{prefix}: params.forbidden[{index}] must be an object with string 'from_layer' and 'to_layer'",
                        path,
                        section="rules",
                        id=policy_id,
                        inspector=inspector,
                        index=index,
                    )
                )
                continue
            for field_name in ("from_layer", "to_layer"):
                layer_id = entry[field_name]
                if layer_id not in layer_ids:
                    diagnostics.append(
                        _diag(
                            f"{prefix}: params.forbidden[{index}].{field_name} references undefined layer '{layer_id}'",
                            path,
                            section="rules",
                            id=policy_id,
                            inspector=inspector,
                            index=index,
                            layer=layer_id,
                        )
                    )
