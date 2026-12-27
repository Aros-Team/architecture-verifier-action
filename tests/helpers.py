"""Shared test fixtures paths and mutation helpers."""

from __future__ import annotations

import io
import shutil
import tarfile
import threading
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"
ARCH_EXAMPLE = FIXTURES_DIR / "architecture-example"
TARGET_EXAMPLE = FIXTURES_DIR / "target-example"
REPO_ROOT = TESTS_DIR.parent
REPORT_SCHEMA = REPO_ROOT / "schemas" / "report.schema.json"


def copy_architecture(tmp_path: Path, name: str = "architecture") -> Path:
    destination = tmp_path / name
    shutil.copytree(ARCH_EXAMPLE, destination)
    return destination


def copy_target(tmp_path: Path, name: str = "target") -> Path:
    destination = tmp_path / name
    shutil.copytree(TARGET_EXAMPLE, destination)
    return destination


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def read_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def write_yaml(path: Path, data: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def mutate_yaml(path: Path, mutator: Callable[[dict[str, Any]], None]) -> None:
    data = read_yaml(path)
    mutator(data)
    write_yaml(path, data)


def restrict_policies(architecture: Path, rule_ids: Iterable[str]) -> None:
    wanted = list(rule_ids)
    policies_path = architecture / "model" / "policies.yaml"

    def mutate(data: dict[str, Any]) -> None:
        rules = data["rules"]
        filtered = [rule for rule in rules if rule["id"] in wanted]
        missing = set(wanted) - {rule["id"] for rule in filtered}
        if missing:
            raise AssertionError(f"Unknown rule ids requested: {sorted(missing)}")
        data["rules"] = filtered

    mutate_yaml(policies_path, mutate)


def build_tarball_bytes(entries: dict[str, bytes | None]) -> bytes:
    """Build a gzip tar archive from relative paths.

    ``None`` values create directories; bytes create regular files.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in entries.items():
            info = tarfile.TarInfo(name=name)
            if content is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                archive.addfile(info)
            else:
                info.type = tarfile.REGTYPE
                info.mode = 0o644
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def tarball_from_directory(directory: Path, top_level: str) -> bytes:
    entries: dict[str, bytes | None] = {top_level + "/": None}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if path.is_dir():
            entries[f"{top_level}/{relative}/"] = None
        else:
            entries[f"{top_level}/{relative}"] = path.read_bytes()
    return build_tarball_bytes(entries)


@contextmanager
def serve_tarball(
    tarball: bytes, valid_path: str
) -> Iterator[tuple[str, list[dict[str, str]]]]:
    """Serve a tarball over local HTTP for one path; records request headers."""
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization", ""),
                    "accept": self.headers.get("Accept", ""),
                    "user_agent": self.headers.get("User-Agent", ""),
                }
            )
            if self.path == valid_path:
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Length", str(len(tarball)))
                self.end_headers()
                self.wfile.write(tarball)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
