"""Obtain an architecture repository locally or securely from GitHub.

Remote fetching downloads the repository tarball through the GitHub REST API
(``/repos/{owner}/{repo}/tarball/{ref}``) with ``urllib``; no code from the
architecture repository is ever executed. Tarballs are extracted with strict
member validation (no absolute paths, no ``..`` traversal, no symlinks or
hardlinks, no special files, size/member limits) into a temporary directory
owned by the returned :class:`ArchitectureSource`.
"""

from __future__ import annotations

import re
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from architecture_verifier import __version__
from architecture_verifier.errors import ArchitectureNotFoundError, ArchitectureSourceError, ConfigError

_REPO_SLUG_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$")
_DEFAULT_API_BASE = "https://api.github.com"
_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
_MAX_TARBALL_MEMBERS = 20_000
_MAX_EXTRACTED_BYTES = 300 * 1024 * 1024


@dataclass
class ArchitectureSource:
    """Local directory holding an architecture repository.

    For remote sources, the directory lives inside a temporary folder that is
    removed by :meth:`close` / context-manager exit.
    """

    root: Path
    repository: str | None = None
    ref: str | None = None
    local: bool = True
    _temp_dir: tempfile.TemporaryDirectory[str] | None = field(default=None, repr=False)

    def close(self) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def __enter__(self) -> ArchitectureSource:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


def validate_repo_slug(repository: str) -> tuple[str, str]:
    """Validate an ``owner/repo`` slug before embedding it in an API URL."""
    match = _REPO_SLUG_RE.match(repository.strip())
    if match is None:
        raise ArchitectureSourceError(
            f"Invalid architecture repository '{repository}': expected 'owner/repo' with letters, digits, '.', '_' or '-'"
        )
    owner, repo = match.group(1), match.group(2)
    if owner in (".", "..") or repo in (".", ".."):
        raise ArchitectureSourceError(f"Invalid architecture repository '{repository}': invalid owner or repo name")
    return owner, repo


def validate_ref(ref: str) -> str:
    """Validate a git ref (branch, tag, or commit) for URL construction."""
    if not ref or ref.strip() != ref:
        raise ArchitectureSourceError(f"Invalid architecture ref: {ref!r}")
    if ".." in ref or ref.startswith("/") or ref.endswith("/"):
        raise ArchitectureSourceError(f"Invalid architecture ref: {ref!r}")
    if any(ord(char) <= 32 or char in "?#\\" for char in ref):
        raise ArchitectureSourceError(f"Invalid architecture ref: {ref!r}")
    return ref


def github_tarball_url(repository: str, ref: str, *, api_base_url: str = _DEFAULT_API_BASE) -> str:
    owner, repo = validate_repo_slug(repository)
    valid_ref = validate_ref(ref)
    encoded_ref = urllib.parse.quote(valid_ref, safe="/")
    return f"{api_base_url.rstrip('/')}/repos/{owner}/{repo}/tarball/{encoded_ref}"


def _download_file(url: str, destination: Path, *, token: str | None, timeout: float) -> None:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"architecture-verifier-action/{__version__}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, destination.open("wb") as handle:
            total = 0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_DOWNLOAD_BYTES:
                    raise ArchitectureSourceError(
                        f"Architecture repository tarball exceeds the download limit of {_MAX_DOWNLOAD_BYTES} bytes"
                    )
                handle.write(chunk)
    except urllib.error.HTTPError as exc:
        detail = ""
        if exc.code == 404:
            detail = " (repository, ref, or token permissions may be wrong)"
        elif exc.code in (401, 403):
            detail = " (authentication or rate limit problem; check the token)"
        exc.close()
        raise ArchitectureSourceError(
            f"Failed to download architecture repository tarball: HTTP {exc.code} {exc.reason}{detail}",
            evidence={"url": url, "status": exc.code},
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ArchitectureSourceError(
            f"Failed to download architecture repository tarball: {exc}",
            evidence={"url": url},
        ) from exc


def _safe_member_parts(member: tarfile.TarInfo) -> tuple[str, ...]:
    name = member.name
    if not name or "\x00" in name:
        raise ArchitectureSourceError(f"Unsafe tar member path rejected: {name!r}")
    path = PurePosixPath(name)
    if name.startswith("/") or path.is_absolute():
        raise ArchitectureSourceError(f"Unsafe absolute tar member path rejected: {name!r}")
    if "\\" in name:
        raise ArchitectureSourceError(f"Unsafe tar member path rejected: {name!r}")
    parts = tuple(part for part in path.parts if part not in ("", "."))
    if any(part == ".." for part in parts):
        raise ArchitectureSourceError(f"Unsafe tar member path traversal rejected: {name!r}")
    if not parts:
        raise ArchitectureSourceError(f"Unsafe empty tar member path rejected: {name!r}")
    return parts


def extract_tarball_safely(
    tarball_path: Path,
    destination: Path,
    *,
    max_members: int = _MAX_TARBALL_MEMBERS,
    max_total_bytes: int = _MAX_EXTRACTED_BYTES,
) -> Path:
    """Extract a tarball into ``destination`` rejecting unsafe members.

    Returns the single top-level directory when the archive has one (GitHub
    tarballs wrap everything in ``owner-repo-sha/``), otherwise ``destination``.
    """
    destination.mkdir(parents=True, exist_ok=True)
    destination_resolved = destination.resolve()
    total_bytes = 0
    member_count = 0
    try:
        archive = tarfile.open(tarball_path, mode="r:*")
    except (tarfile.TarError, OSError) as exc:
        raise ArchitectureSourceError(f"Invalid architecture repository tarball: {exc}") from exc

    with archive:
        for member in archive:
            member_count += 1
            if member_count > max_members:
                raise ArchitectureSourceError(f"Architecture tarball has more than {max_members} entries; refusing to extract")
            parts = _safe_member_parts(member)
            if member.issym() or member.islnk():
                raise ArchitectureSourceError(f"Link entries are not allowed in architecture tarballs: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise ArchitectureSourceError(f"Unsupported special file in architecture tarball: {member.name!r}")
            target = destination.joinpath(*parts)
            resolved_target = target.resolve(strict=False)
            if resolved_target != destination_resolved and destination_resolved not in resolved_target.parents:
                raise ArchitectureSourceError(f"Tar member escapes extraction directory: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.size < 0:
                raise ArchitectureSourceError(f"Invalid negative size for tar member: {member.name!r}")
            total_bytes += member.size
            if total_bytes > max_total_bytes:
                raise ArchitectureSourceError(
                    f"Architecture tarball exceeds the extracted size limit of {max_total_bytes} bytes"
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ArchitectureSourceError(f"Cannot read tar member: {member.name!r}")
            with source, target.open("wb") as output:
                shutil.copyfileobj(source, output, length=64 * 1024)

    entries = list(destination.iterdir())
    if len(entries) == 1 and entries[0].is_dir() and not entries[0].is_symlink():
        return entries[0]
    return destination


def fetch_github_architecture(
    repository: str,
    ref: str = "main",
    token: str | None = None,
    *,
    api_base_url: str = _DEFAULT_API_BASE,
    timeout: float = 60.0,
) -> ArchitectureSource:
    """Download and safely extract an architecture repository from GitHub."""
    url = github_tarball_url(repository, ref, api_base_url=api_base_url)
    temp_dir = tempfile.TemporaryDirectory(prefix="architecture-verifier-")
    base = Path(temp_dir.name)
    try:
        tarball_path = base / "architecture.tar.gz"
        _download_file(url, tarball_path, token=token, timeout=timeout)
        extracted_root = extract_tarball_safely(tarball_path, base / "repository")
    except BaseException:
        temp_dir.cleanup()
        raise
    return ArchitectureSource(root=extracted_root, repository=repository, ref=ref, local=False, _temp_dir=temp_dir)


def open_local_architecture(path: str | Path) -> ArchitectureSource:
    """Open a local architecture directory (or its ``architecture.yaml`` file)."""
    source_path = Path(path)
    if not source_path.exists():
        raise ArchitectureNotFoundError(
            f"Architecture path does not exist: {source_path}",
            evidence={"path": str(source_path)},
        )
    if source_path.is_file():
        if source_path.name != "architecture.yaml":
            raise ArchitectureNotFoundError(
                f"Architecture path must be a directory containing architecture.yaml (got file {source_path})",
                evidence={"path": str(source_path)},
            )
        source_path = source_path.parent
    if not source_path.is_dir():
        raise ArchitectureNotFoundError(
            f"Architecture path is not a directory: {source_path}",
            evidence={"path": str(source_path)},
        )
    return ArchitectureSource(root=source_path.resolve(), local=True)


def open_architecture_source(
    *,
    architecture_path: str | Path | None = None,
    repository: str | None = None,
    ref: str = "main",
    token: str | None = None,
    api_base_url: str = _DEFAULT_API_BASE,
) -> ArchitectureSource:
    """Open a local or remote architecture source (exactly one must be given)."""
    if architecture_path is not None and repository is not None:
        raise ConfigError("Specify either a local architecture path or an architecture repository, not both")
    if architecture_path is not None:
        return open_local_architecture(architecture_path)
    if repository is not None:
        return fetch_github_architecture(repository, ref=ref, token=token, api_base_url=api_base_url)
    raise ArchitectureNotFoundError(
        "No architecture path or repository was provided",
        evidence={"architecture_path": None, "repository": None},
    )
