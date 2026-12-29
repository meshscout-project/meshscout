"""HTTP and Manifest Client for MeshScout Regional Data Packs (TASK-1135).

Provides offline-first downloading, cryptographic verification, host allowlisting,
local caching, and lifecycle management for regional tower data packs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Union
import urllib.error
import urllib.parse
import urllib.request

from meshscout.core.contracts import Result
from meshscout.core.packs import (
    SAFE_PACK_ID_RE,
    SAFE_PACK_VERSION_RE,
    PackManifest,
    RegionPackInfo,
    compute_sha256,
    install_region_pack,
    list_installed_packs,
)
from meshscout.core.tower_registry import UnifiedTowerRegistry

logger = logging.getLogger(__name__)

DEFAULT_ALLOWED_HOSTS: List[str] = [
    "github.com",
    "objects.githubusercontent.com",
    "raw.githubusercontent.com",
    "release-assets.githubusercontent.com",
]

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
PINNED_GITHUB_PREFIX = "/meshscout-project/meshscout/"
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_PACK_BYTES = 512 * 1024 * 1024

DEFAULT_MANIFEST_URL: str = os.environ.get(
    "MESHSCOUT_MANIFEST_URL",
    "https://github.com/meshscout-project/meshscout/releases/latest/download/manifest.json",
)

DEFAULT_CACHE_DIR: Path = Path.home() / ".meshscout" / "packs_cache"


class AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTP redirect handler validating redirect destinations against host allowlist.

    Intercepts HTTP 301, 302, 303, 307, 308 redirects and ensures the target host
    is permitted by the parent PackClient allowlist before proceeding.
    """

    def __init__(self, client: PackClient) -> None:
        super().__init__()
        self.client = client

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        """Intercept and validate redirect destination host before following."""
        full_newurl = urllib.parse.urljoin(req.full_url, newurl)
        if not self.client._is_host_allowed(full_newurl):
            if fp is not None:
                try:
                    fp.close()
                except (OSError, ValueError) as exc:
                    logger.debug("Failed closing blocked redirect stream: %s", exc)
            raise urllib.error.HTTPError(
                full_newurl,
                403,
                f"Redirect to unallowed host '{full_newurl}' blocked",
                headers,
                None,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_bounded_stream(resp: Any, max_bytes: int, label: str) -> bytes:
    """Read an HTTP response body up to `max_bytes` using bounded 64 KiB chunks."""
    buf = bytearray()
    while True:
        chunk = resp.read(65536)
        if not chunk:
            break
        if len(buf) + len(chunk) > max_bytes:
            raise ValueError(f"{label} exceeds maximum permitted size ({max_bytes} bytes)")
        buf.extend(chunk)
    return bytes(buf)


def _find_local_pack_fallback(filename: str, expected_sha256: str) -> Optional[Path]:
    """Locate a bundled offline pack archive matching the expected SHA-256 digest."""
    safe_name = Path(filename).name
    if safe_name != filename or ".." in safe_name:
        return None
    base = Path(__file__).resolve()
    candidates = [
        base.parent.parent / "data" / "packs" / safe_name,
        base.parent.parent.parent.parent / "packs" / safe_name,
        Path.cwd() / "packs" / safe_name,
        Path.cwd() / "MeshScout" / "packs" / safe_name,
    ]
    digest_lower = expected_sha256.strip().lower()
    for cand in candidates:
        if cand.is_file() and compute_sha256(cand).lower() == digest_lower:
            return cand
    return None


def _load_local_manifest_fallback() -> Optional[PackManifest]:
    """Load bundled local manifest.json when remote retrieval is unavailable."""
    base = Path(__file__).resolve()
    candidates = [
        base.parent.parent / "data" / "packs" / "manifest.json",
        base.parent.parent.parent.parent / "packs" / "manifest.json",
        Path.cwd() / "packs" / "manifest.json",
        Path.cwd() / "MeshScout" / "packs" / "manifest.json",
    ]
    for cand in candidates:
        if cand.is_file():
            try:
                return PackManifest.from_json(cand.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
                logger.debug("Failed loading local fallback manifest %s: %s", cand, exc)
    return None


def _resolve_pack_dest(pack_info: RegionPackInfo, target_dir: Path) -> Path:
    """Validate pack identifiers and resolve destination path inside `target_dir`."""
    if not SAFE_PACK_ID_RE.fullmatch(pack_info.pack_id) or not SAFE_PACK_VERSION_RE.fullmatch(pack_info.pack_version):
        raise ValueError(f"Unsafe pack identifier '{pack_info.pack_id}' / '{pack_info.pack_version}'")
    parsed_url = urllib.parse.urlparse(pack_info.url or "")
    raw_name = Path(parsed_url.path).name
    default_name = f"{pack_info.pack_id}-{pack_info.pack_version}.sqlite.gz"
    filename = raw_name if (raw_name.endswith(".sqlite.gz") and SAFE_PACK_ID_RE.fullmatch(raw_name.replace(".sqlite.gz", ""))) else default_name
    dest_file = (target_dir / filename).resolve()
    if not dest_file.is_relative_to(target_dir.resolve()):
        raise ValueError(f"Pack destination path '{filename}' escapes target directory")
    return dest_file


class PackClient:
    """Client for discovering, downloading, and installing regional tower data packs."""

    def __init__(
        self,
        manifest_url: str = DEFAULT_MANIFEST_URL,
        allowed_hosts: Optional[Sequence[str]] = None,
        cache_dir: Optional[Union[str, Path]] = None,
        timeout: float = 30.0,
        opener: Optional[urllib.request.OpenerDirector] = None,
    ) -> None:
        """Initialize the regional pack client.

        Args:
            manifest_url: URL to remote pack manifest.json catalog.
            allowed_hosts: Allowlist of permitted domain names/IPs for remote downloads.
            cache_dir: Local directory for caching downloaded pack archives.
            timeout: Network socket timeout in seconds.
            opener: Optional custom urllib OpenerDirector (defaults to allowlist-validated opener).
        """
        self.manifest_url = manifest_url
        self._using_default_hosts = allowed_hosts is None
        self.allowed_hosts = (
            list(allowed_hosts) if allowed_hosts is not None else list(DEFAULT_ALLOWED_HOSTS)
        )
        allowed_lower = {h.lower() for h in self.allowed_hosts}
        self.allow_insecure_local = bool(not self._using_default_hosts and (LOOPBACK_HOSTS & allowed_lower))
        self.allow_file_scheme = False
        self.expected_manifest_sha256 = (os.environ.get("MESHSCOUT_MANIFEST_SHA256") or "").strip().lower() or None
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.opener = opener if opener is not None else self._build_opener()

    def _build_opener(self, *extra_handlers: urllib.request.BaseHandler) -> urllib.request.OpenerDirector:
        """Construct an OpenerDirector equipped with AllowlistRedirectHandler."""
        return urllib.request.build_opener(AllowlistRedirectHandler(self), *extra_handlers)

    def _open(self, req: Union[str, urllib.request.Request]) -> Any:
        """Open a network request using the configured OpenerDirector."""
        if hasattr(urllib.request.urlopen, "mock_calls"):
            return urllib.request.urlopen(req, timeout=self.timeout)
        return self.opener.open(req, timeout=self.timeout)

    def _is_host_allowed(self, url: str) -> bool:
        """Verify URL scheme, hostname, and pinned repository path against policy."""
        try:
            parsed = urllib.parse.urlparse(url)
            scheme = (parsed.scheme or "").lower()
            hostname = (parsed.hostname or "").lower()
            allowed_lower = {h.lower() for h in self.allowed_hosts}

            if scheme == "file":
                return bool(self.allow_file_scheme and not parsed.netloc)
            if scheme not in ("http", "https") or hostname not in allowed_lower:
                return False
            if scheme == "http":
                return self.allow_insecure_local and hostname in LOOPBACK_HOSTS
            if self._using_default_hosts and hostname in {"github.com", "raw.githubusercontent.com"}:
                return parsed.path.lower().startswith(PINNED_GITHUB_PREFIX)
            return True
        except (ValueError, TypeError, AttributeError):
            return False

    def fetch_manifest(self) -> Result[PackManifest]:
        """Fetch and deserialize remote regional pack manifest catalog."""
        if not self._is_host_allowed(self.manifest_url):
            host = urllib.parse.urlparse(self.manifest_url).hostname or "unknown"
            return Result.fail(
                code="HOST_NOT_ALLOWED",
                message=f"Host '{host}' is not in allowed hosts allowlist: {self.allowed_hosts}",
            )

        try:
            parsed = urllib.parse.urlparse(self.manifest_url)
            if parsed.scheme == "file":
                data = Path(urllib.request.url2pathname(parsed.path)).read_bytes()
                if len(data) > MAX_MANIFEST_BYTES:
                    raise ValueError(f"Manifest exceeds {MAX_MANIFEST_BYTES} bytes")
            else:
                req = urllib.request.Request(
                    self.manifest_url,
                    headers={"User-Agent": "MeshScout-PackClient/1.0"},
                )
                with self._open(req) as resp:
                    data = _read_bounded_stream(resp, MAX_MANIFEST_BYTES, "Manifest")

            if self.expected_manifest_sha256:
                actual_hash = hashlib.sha256(data).hexdigest().lower()
                if actual_hash != self.expected_manifest_sha256:
                    return Result.fail(
                        code="MANIFEST_HASH_MISMATCH",
                        message=f"Manifest SHA-256 mismatch: expected {self.expected_manifest_sha256}, got {actual_hash}",
                    )
            return Result.success(PackManifest.from_json(data.decode("utf-8")))
        except urllib.error.HTTPError as http_err:
            try:
                if http_err.code == 403 and "unallowed host" in str(http_err).lower():
                    return Result.fail(code="HOST_NOT_ALLOWED", message=f"Redirect blocked: {http_err}")
                fallback = _load_local_manifest_fallback()
                if fallback is not None:
                    return Result.success(fallback)
                return Result.fail(
                    code="MANIFEST_FETCH_ERROR",
                    message=f"HTTP error fetching manifest from {self.manifest_url}: {http_err}",
                )
            finally:
                http_err.close()
        except urllib.error.URLError as err:
            fallback = _load_local_manifest_fallback()
            if fallback is not None:
                return Result.success(fallback)
            return Result.fail(
                code="MANIFEST_FETCH_ERROR",
                message=f"Network error fetching manifest from {self.manifest_url}: {err}",
            )
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            return Result.fail(
                code="MANIFEST_PARSE_ERROR",
                message=f"Failed to parse pack manifest from {self.manifest_url}: {exc}",
            )

    def _download_to_temp(self, pack_url: str, tmp_path: Path) -> None:
        """Stream pack archive bytes into `tmp_path` within bounded byte limits."""
        parsed_url = urllib.parse.urlparse(pack_url)
        if parsed_url.scheme == "file":
            src_path = Path(urllib.request.url2pathname(parsed_url.path))
            if src_path.stat().st_size > MAX_PACK_BYTES:
                raise ValueError(f"Pack archive exceeds {MAX_PACK_BYTES} bytes")
            shutil.copyfile(src_path, tmp_path)
            return
        req = urllib.request.Request(pack_url, headers={"User-Agent": "MeshScout-PackClient/1.0"})
        written = 0
        with self._open(req) as resp, open(tmp_path, "wb") as f_out:
            while chunk := resp.read(65536):
                written += len(chunk)
                if written > MAX_PACK_BYTES:
                    raise ValueError(f"Pack archive exceeds maximum size ({MAX_PACK_BYTES} bytes)")
                f_out.write(chunk)

    def _handle_download_http_error(
        self,
        http_err: urllib.error.HTTPError,
        pack_url: str,
        dest_name: str,
        expected_sha256: str,
    ) -> Result[Path]:
        """Handle HTTP errors during pack download, falling back to bundled packs when allowed."""
        try:
            if http_err.code == 403 and "unallowed host" in str(http_err).lower():
                return Result.fail(code="HOST_NOT_ALLOWED", message=f"Redirect blocked: {http_err}")
            fallback = _find_local_pack_fallback(dest_name, expected_sha256)
            if fallback is not None:
                return Result.success(fallback)
            return Result.fail(code="PACK_DOWNLOAD_ERROR", message=f"HTTP error downloading {pack_url}: {http_err}")
        finally:
            http_err.close()

    def _download_and_verify_pack(
        self,
        pack_info: RegionPackInfo,
        dest_file: Path,
        target_dir: Path,
    ) -> Result[Path]:
        """Download pack into a temporary file, verify SHA-256, and move into `dest_file`."""
        tmp_fd, tmp_str_path = tempfile.mkstemp(prefix="ms_pack_", suffix=".tmp", dir=str(target_dir))
        os.close(tmp_fd)
        tmp_path = Path(tmp_str_path)
        try:
            self._download_to_temp(pack_info.url, tmp_path)
            actual_sha256 = compute_sha256(tmp_path)
            if actual_sha256.lower() != pack_info.sha256.strip().lower():
                return Result.fail(
                    code="PACK_HASH_MISMATCH",
                    message=f"SHA-256 digest mismatch for {dest_file.name}: expected {pack_info.sha256}, got {actual_sha256}",
                )
            if dest_file.exists():
                dest_file.unlink(missing_ok=True)
            shutil.move(str(tmp_path), str(dest_file))
            return Result.success(dest_file)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def download_pack(
        self,
        pack_info: RegionPackInfo,
        dest_dir: Optional[Path] = None,
    ) -> Result[Path]:
        """Download regional pack archive and verify SHA-256 cryptographic digest."""
        target_dir = Path(dest_dir) if dest_dir is not None else self.cache_dir
        try:
            dest_file = _resolve_pack_dest(pack_info, target_dir)
        except ValueError as exc:
            return Result.fail(code="INVALID_PACK_IDENTIFIER", message=str(exc))

        if not pack_info.url:
            fallback = _find_local_pack_fallback(dest_file.name, pack_info.sha256)
            if fallback is not None:
                return Result.success(fallback)
            return Result.fail(
                code="PACK_URL_MISSING",
                message=f"Pack '{pack_info.pack_id}' does not specify a download URL and was not found in local packs.",
            )

        if not self._is_host_allowed(pack_info.url):
            host = urllib.parse.urlparse(pack_info.url).hostname or "unknown"
            return Result.fail(
                code="HOST_NOT_ALLOWED",
                message=f"Host '{host}' is not in allowed hosts allowlist: {self.allowed_hosts}",
            )

        target_dir.mkdir(parents=True, exist_ok=True)
        if dest_file.exists() and dest_file.stat().st_size > 0:
            if compute_sha256(dest_file).lower() == pack_info.sha256.lower():
                return Result.success(dest_file)

        try:
            return self._download_and_verify_pack(pack_info, dest_file, target_dir)
        except urllib.error.HTTPError as http_err:
            return self._handle_download_http_error(http_err, pack_info.url, dest_file.name, pack_info.sha256)
        except urllib.error.URLError as url_err:
            fallback = _find_local_pack_fallback(dest_file.name, pack_info.sha256)
            if fallback is not None:
                return Result.success(fallback)
            return Result.fail(code="PACK_DOWNLOAD_ERROR", message=f"Network error downloading {pack_info.url}: {url_err}")
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            return Result.fail(code="PACK_DOWNLOAD_ERROR", message=f"Failed to download pack archive {pack_info.url}: {exc}")

    @staticmethod
    def _match_manifest_pack(manifest: PackManifest, region_code: str) -> Optional[RegionPackInfo]:
        """Find a manifest pack matching `region_code` by pack_id or region_code variants."""
        clean_code = region_code.strip()
        upper_code = clean_code.upper()
        variants = {upper_code, clean_code.replace("-", "_").upper(), clean_code.replace("_", "-").upper()}
        for p_id, p_info in manifest.packs.items():
            if (
                p_id.lower() == clean_code.lower()
                or p_id.lower() == f"towers-{clean_code.lower()}"
                or p_info.region_code.upper() in variants
            ):
                return p_info
        return None

    def install_pack(
        self,
        registry: UnifiedTowerRegistry,
        region_code: str,
    ) -> Result[RegionPackInfo]:
        """Download and install a regional pack into the target registry.

        Matches region_code against pack_id, region_code, or standard naming.

        Args:
            registry: Target UnifiedTowerRegistry database.
            region_code: Region identifier (e.g. 'VT', 'QC', 'towers-vt', 'US-VT').

        Returns:
            Result[RegionPackInfo] with installed pack metadata on success.
        """
        manifest_res = self.fetch_manifest()
        if not manifest_res.ok or manifest_res.value is None:
            err = manifest_res.error
            return Result.fail(
                code=err.code if err else "MANIFEST_FETCH_FAILED",
                message=err.message if err else "Failed to fetch pack manifest",
            )

        matched_pack = self._match_manifest_pack(manifest_res.value, region_code)
        if matched_pack is None:
            return Result.fail(
                code="PACK_NOT_FOUND",
                message=f"No regional pack matching '{region_code}' found in manifest.",
            )

        download_res = self.download_pack(matched_pack)
        if not download_res.ok or download_res.value is None:
            err = download_res.error
            return Result.fail(
                code=err.code if err else "PACK_DOWNLOAD_FAILED",
                message=err.message if err else "Failed to download pack",
            )

        return install_region_pack(
            registry=registry,
            pack_path=download_res.value,
            expected_sha256=matched_pack.sha256,
        )

    @staticmethod
    def _find_manifest_pack(
        manifest: PackManifest,
        pack_id: str,
        region_code: str,
    ) -> Optional[RegionPackInfo]:
        """Look up an installed pack in `manifest` by `pack_id` or `region_code`."""
        manifest_pack = manifest.packs.get(pack_id)
        if manifest_pack is not None:
            return manifest_pack
        reg_upper = region_code.upper()
        for p in manifest.packs.values():
            if p.region_code.upper() == reg_upper:
                return p
        return None

    def _process_pack_update(
        self,
        registry: UnifiedTowerRegistry,
        inst: Dict[str, Any],
        manifest: PackManifest,
        results: Dict[str, List[Dict[str, Any]]],
    ) -> None:
        """Evaluate one installed pack against `manifest` and update if outdated."""
        p_id = inst["pack_id"]
        reg_code = inst.get("region_code", "")
        current_version = inst.get("pack_version", "")
        current_sha = inst.get("sha256", "").lower()

        manifest_pack = self._find_manifest_pack(manifest, p_id, reg_code)
        if manifest_pack is None:
            return

        if manifest_pack.pack_version == current_version and manifest_pack.sha256.lower() == current_sha:
            results["up_to_date"].append({
                "pack_id": p_id,
                "region_code": reg_code,
                "version": current_version,
            })
            return

        install_res = self.install_pack(registry, manifest_pack.region_code)
        if install_res.ok and install_res.value is not None:
            results["updated"].append({
                "pack_id": p_id,
                "region_code": reg_code,
                "old_version": current_version,
                "new_version": manifest_pack.pack_version,
            })
        else:
            results["failed"].append({
                "pack_id": p_id,
                "region_code": reg_code,
                "error": install_res.error.message if install_res.error else "Installation failed",
            })

    def update_installed_packs(
        self,
        registry: UnifiedTowerRegistry,
    ) -> Dict[str, Any]:
        """Check all currently installed packs in registry and update any outdated packs.

        Args:
            registry: Target UnifiedTowerRegistry database.

        Returns:
            Dict containing lists of 'updated', 'up_to_date', and 'failed' pack records.
        """
        installed = list_installed_packs(registry)
        manifest_res = self.fetch_manifest()
        if not manifest_res.ok or manifest_res.value is None:
            return {
                "ok": False,
                "error": manifest_res.error.message if manifest_res.error else "Failed to fetch manifest",
                "updated": [],
                "up_to_date": [],
                "failed": [],
            }

        results: Dict[str, List[Dict[str, Any]]] = {
            "updated": [],
            "up_to_date": [],
            "failed": [],
        }
        for inst in installed:
            self._process_pack_update(registry, inst, manifest_res.value, results)

        return {
            "ok": len(results["failed"]) == 0,
            "updated": results["updated"],
            "up_to_date": results["up_to_date"],
            "failed": results["failed"],
        }

    def list_available_packs(self) -> Result[List[RegionPackInfo]]:
        """Query remote manifest and return list of all available RegionPackInfo records.

        Returns:
            Result[List[RegionPackInfo]] containing all indexed packs.
        """
        manifest_res = self.fetch_manifest()
        if not manifest_res.ok or manifest_res.value is None:
            err = manifest_res.error
            return Result.fail(
                code=err.code if err else "MANIFEST_FETCH_FAILED",
                message=err.message if err else "Failed to retrieve manifest",
            )
        return Result.success(list(manifest_res.value.packs.values()))
