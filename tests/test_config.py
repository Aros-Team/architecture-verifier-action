from __future__ import annotations

from pathlib import Path

import pytest

from architecture_verifier.core.config import ScopeFilter, VerifierConfig, load_config
from architecture_verifier.core.models import DiagnosticCode
from architecture_verifier.errors import ConfigError


def test_load_config_none_returns_empty_config() -> None:
    config = load_config(None)
    assert config == VerifierConfig()
    assert config.filter_for_scope("backend") == ScopeFilter()


def test_load_config_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")
    assert load_config(path) == VerifierConfig()


def test_load_config_parses_scope_filters(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        """
        # consumer configuration
        extra_top_level_key: tolerated
        scopes:
          backend:
            include: ["src/**", "services/**"]
            exclude: ["**/generated/**"]
          docs: {}
        """,
        encoding="utf-8",
    )
    config = load_config(path)
    backend = config.filter_for_scope("backend")
    assert backend.include == ("src/**", "services/**")
    assert backend.exclude == ("**/generated/**",)
    docs = config.filter_for_scope("docs")
    assert docs.include == () and docs.exclude == ()
    assert config.filter_for_scope("unknown") == ScopeFilter()


@pytest.mark.parametrize(
    ("content", "expected_fragment"),
    [
        ("scopes: [a, b]\n", "'scopes'"),
        ("scopes:\n  backend:\n    include: src/**\n", "scopes.backend.include must be a list"),
        ("scopes:\n  backend:\n    include: [123]\n", "scopes.backend.include must be a list"),
        ("scopes:\n  backend:\n    exclude: nope\n", "scopes.backend.exclude must be a list"),
        ("scopes:\n  backend:\n    includes: ['src/**']\n", "unknown key(s): includes"),
        ("- a\n- b\n", "must be a YAML mapping"),
        ("scopes: [\n", "Invalid YAML"),
    ],
)
def test_load_config_rejects_invalid_shapes(tmp_path: Path, content: str, expected_fragment: str) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(path)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.CONFIGURATION_ERROR
    assert diagnostic.severity == "error"
    assert expected_fragment in diagnostic.message
    assert diagnostic.resource.path == str(path)


def test_load_config_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.yaml"
    with pytest.raises(ConfigError) as excinfo:
        load_config(missing)
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.CONFIGURATION_ERROR
    assert "Config file not found" in excinfo.value.diagnostics[0].message
