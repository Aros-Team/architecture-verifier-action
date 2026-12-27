from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from architecture_verifier.core.models import DiagnosticCode
from architecture_verifier.errors import ArchitectureNotFoundError, ArchitectureSourceError, ConfigError
from architecture_verifier.git_source import (
    extract_tarball_safely,
    fetch_github_architecture,
    github_tarball_url,
    open_architecture_source,
    open_local_architecture,
    validate_ref,
    validate_repo_slug,
)
from tests.helpers import (
    ARCH_EXAMPLE,
    build_tarball_bytes,
    copy_architecture,
    serve_tarball,
    tarball_from_directory,
)


def _make_tar_archive(path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for info, data in members:
            if data is not None:
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                archive.addfile(info)


def test_open_local_architecture_directory() -> None:
    with open_local_architecture(ARCH_EXAMPLE) as source:
        assert source.local is True
        assert source.repository is None
        assert source.ref is None
        assert source.root == ARCH_EXAMPLE.resolve()
        assert (source.root / "architecture.yaml").is_file()


def test_open_local_architecture_manifest_file() -> None:
    source = open_local_architecture(ARCH_EXAMPLE / "architecture.yaml")
    assert source.root == ARCH_EXAMPLE.resolve()


def test_open_local_architecture_missing_and_wrong_file(tmp_path: Path) -> None:
    with pytest.raises(ArchitectureNotFoundError) as excinfo:
        open_local_architecture(tmp_path / "missing")
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.NO_ARCHITECTURE_PATH
    other = tmp_path / "other.yaml"
    other.write_text("x: 1\n", encoding="utf-8")
    with pytest.raises(ArchitectureNotFoundError):
        open_local_architecture(other)


def test_open_architecture_source_requires_exactly_one_mode(tmp_path: Path) -> None:
    with pytest.raises(ArchitectureNotFoundError):
        open_architecture_source()
    with pytest.raises(ConfigError) as excinfo:
        open_architecture_source(architecture_path=ARCH_EXAMPLE, repository="owner/repo")
    assert excinfo.value.diagnostics[0].code == DiagnosticCode.CONFIGURATION_ERROR
    with open_architecture_source(architecture_path=ARCH_EXAMPLE) as source:
        assert source.local is True


@pytest.mark.parametrize(
    ("repository", "expected"),
    [
        ("owner/repo", ("owner", "repo")),
        ("my-org/my.repo_name", ("my-org", "my.repo_name")),
    ],
)
def test_validate_repo_slug_accepts(repository: str, expected: tuple[str, str]) -> None:
    assert validate_repo_slug(repository) == expected


@pytest.mark.parametrize("repository", ["owner", "owner/repo/extra", "../repo", "owner/..", "owner/re po", ""])
def test_validate_repo_slug_rejects(repository: str) -> None:
    with pytest.raises(ArchitectureSourceError):
        validate_repo_slug(repository)


def test_github_tarball_url() -> None:
    assert (
        github_tarball_url("owner/repo", "v1.0.0")
        == "https://api.github.com/repos/owner/repo/tarball/v1.0.0"
    )
    assert (
        github_tarball_url("owner/repo", "release/1.0", api_base_url="https://example.test/api/")
        == "https://example.test/api/repos/owner/repo/tarball/release/1.0"
    )


@pytest.mark.parametrize("ref", ["", " main", "a b", "bad..ref", "/leading", "trailing/", "x#y", "x?y"])
def test_validate_ref_rejects_unsafe_values(ref: str) -> None:
    with pytest.raises(ArchitectureSourceError):
        validate_ref(ref)


def test_extract_tarball_safely_strips_github_top_level_directory(tmp_path: Path) -> None:
    tarball = tmp_path / "arch.tar.gz"
    tarball.write_bytes(
        build_tarball_bytes(
            {
                "owner-repo-abc123/": None,
                "owner-repo-abc123/architecture.yaml": b"spec_version: '1.0.0'\n",
                "owner-repo-abc123/model/": None,
                "owner-repo-abc123/model/system.yaml": b"schema_version: '1.0'\n",
            }
        )
    )
    destination = tmp_path / "out"
    root = extract_tarball_safely(tarball, destination)
    assert root == destination / "owner-repo-abc123"
    assert (root / "architecture.yaml").read_text(encoding="utf-8") == "spec_version: '1.0.0'\n"
    assert (root / "model" / "system.yaml").is_file()


def test_extract_tarball_without_wrapping_directory_returns_destination(tmp_path: Path) -> None:
    tarball = tmp_path / "flat.tar.gz"
    tarball.write_bytes(build_tarball_bytes({"architecture.yaml": b"x: 1\n"}))
    destination = tmp_path / "out"
    root = extract_tarball_safely(tarball, destination)
    assert root == destination
    assert (root / "architecture.yaml").is_file()


def test_extract_tarball_rejects_path_traversal(tmp_path: Path) -> None:
    tarball = tmp_path / "evil.tar.gz"
    tarball.write_bytes(build_tarball_bytes({"../evil.txt": b"pwned"}))
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(tarball, tmp_path / "out")
    assert "traversal" in str(excinfo.value).lower() or "unsafe" in str(excinfo.value).lower()
    assert not (tmp_path / "evil.txt").exists()


def test_extract_tarball_rejects_nested_traversal(tmp_path: Path) -> None:
    tarball = tmp_path / "evil.tar.gz"
    tarball.write_bytes(build_tarball_bytes({"repo-main/../../evil.txt": b"pwned"}))
    with pytest.raises(ArchitectureSourceError):
        extract_tarball_safely(tarball, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()


def test_extract_tarball_rejects_absolute_path(tmp_path: Path) -> None:
    tarball = tmp_path / "evil.tar.gz"
    tarball.write_bytes(build_tarball_bytes({"/tmp/opencode/evil.txt": b"pwned"}))
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(tarball, tmp_path / "out")
    assert "absolute" in str(excinfo.value).lower()
    assert not Path("/tmp/opencode/evil.txt").exists()


def test_extract_tarball_rejects_symlinks_and_hardlinks(tmp_path: Path) -> None:
    symlink = tarfile.TarInfo(name="repo-main/link")
    symlink.type = tarfile.SYMTYPE
    symlink.linkname = "/etc/passwd"
    tarball = tmp_path / "symlink.tar.gz"
    _make_tar_archive(tarball, [(symlink, None)])
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(tarball, tmp_path / "out-symlink")
    assert "link" in str(excinfo.value).lower()
    assert not (tmp_path / "out-symlink" / "repo-main" / "link").exists()

    hardlink = tarfile.TarInfo(name="repo-main/hardlink")
    hardlink.type = tarfile.LNKTYPE
    hardlink.linkname = "repo-main/architecture.yaml"
    tarball2 = tmp_path / "hardlink.tar.gz"
    _make_tar_archive(tarball2, [(hardlink, None)])
    with pytest.raises(ArchitectureSourceError):
        extract_tarball_safely(tarball2, tmp_path / "out-hardlink")


def test_extract_tarball_rejects_special_files(tmp_path: Path) -> None:
    fifo = tarfile.TarInfo(name="repo-main/fifo")
    fifo.type = tarfile.FIFOTYPE
    tarball = tmp_path / "fifo.tar.gz"
    _make_tar_archive(tarball, [(fifo, None)])
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(tarball, tmp_path / "out")
    assert "special" in str(excinfo.value).lower()


def test_extract_tarball_rejects_invalid_archive(tmp_path: Path) -> None:
    garbage = tmp_path / "garbage.tar.gz"
    garbage.write_bytes(b"this is not a tarball")
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(garbage, tmp_path / "out")
    assert "Invalid architecture repository tarball" in excinfo.value.diagnostics[0].message


def test_extract_tarball_enforces_size_limit(tmp_path: Path) -> None:
    tarball = tmp_path / "big.tar.gz"
    tarball.write_bytes(build_tarball_bytes({"repo-main/architecture.yaml": b"0123456789" * 10}))
    with pytest.raises(ArchitectureSourceError) as excinfo:
        extract_tarball_safely(tarball, tmp_path / "out", max_total_bytes=50)
    assert "size limit" in str(excinfo.value)


def test_fetch_github_architecture_downloads_with_token_and_cleans_up() -> None:
    tarball = build_tarball_bytes(
        {
            "owner-repo-sha/": None,
            "owner-repo-sha/architecture.yaml": b"spec_version: '1.0.0'\nname: Example\n",
            "owner-repo-sha/model/": None,
        }
    )
    with serve_tarball(tarball, "/repos/owner/repo/tarball/release/1.0") as (base_url, seen):
        with fetch_github_architecture(
            "owner/repo", "release/1.0", token="secret-token", api_base_url=base_url, timeout=5
        ) as source:
            assert source.local is False
            assert source.repository == "owner/repo"
            assert source.ref == "release/1.0"
            assert source.root.name == "owner-repo-sha"
            assert (source.root / "architecture.yaml").read_text(encoding="utf-8").startswith("spec_version")
            extracted_root = source.root
            assert extracted_root.exists()
        assert not extracted_root.exists()
    assert len(seen) == 1
    assert seen[0]["path"] == "/repos/owner/repo/tarball/release/1.0"
    assert seen[0]["authorization"] == "Bearer secret-token"
    assert seen[0]["accept"] == "application/vnd.github+json"
    assert "architecture-verifier-action" in seen[0]["user_agent"]


def test_fetch_github_architecture_http_error_and_no_token_header() -> None:
    with serve_tarball(b"", "/repos/owner/repo/tarball/main") as (base_url, seen):
        with pytest.raises(ArchitectureSourceError) as excinfo:
            fetch_github_architecture("owner/repo", "missing-ref", api_base_url=base_url, timeout=5)
    diagnostic = excinfo.value.diagnostics[0]
    assert diagnostic.code == DiagnosticCode.ARCHITECTURE_SOURCE_ERROR
    assert "HTTP 404" in diagnostic.message
    assert "secret" not in diagnostic.message.lower()
    assert len(seen) == 1
    assert seen[0]["authorization"] == ""
    assert seen[0]["path"] == "/repos/owner/repo/tarball/missing-ref"


def test_fetch_github_architecture_rejects_traversal_tarball_and_cleans_up() -> None:
    tarball = build_tarball_bytes({"../escape.txt": b"bad"})
    with serve_tarball(tarball, "/repos/owner/repo/tarball/main") as (base_url, _seen):
        with pytest.raises(ArchitectureSourceError):
            fetch_github_architecture("owner/repo", "main", api_base_url=base_url, timeout=5)


def test_fetched_architecture_passes_loader_and_cleanup_removes_temp() -> None:
    tarball = tarball_from_directory(ARCH_EXAMPLE, "owner-repo-sha")
    with serve_tarball(tarball, "/repos/owner/repo/tarball/v1.0.0") as (base_url, _seen):
        with fetch_github_architecture("owner/repo", "v1.0.0", api_base_url=base_url, timeout=5) as source:
            from architecture_verifier.parser import load_architecture

            model = load_architecture(source.root)
            assert model.spec_version == "1.0.0"
            root = source.root
    assert not root.exists()


def test_copy_architecture_fixture_is_independent(tmp_path: Path) -> None:
    copy = copy_architecture(tmp_path)
    assert copy != ARCH_EXAMPLE
    assert (copy / "architecture.yaml").is_file()
