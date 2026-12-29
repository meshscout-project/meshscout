"""Shared regional pack build error, regex constants, and safe zip extraction helpers."""

from __future__ import annotations

from pathlib import Path
import re
import stat
import zipfile

MAX_ZIP_ENTRIES = 10_000
MAX_ZIP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_ZIP_RATIO = 100.0
SAFE_REGION_RE = re.compile(r"^[A-Za-z0-9_-]{1,16}$")
SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


class PackBuildError(Exception):
    """Raised when regional pack building fails due to fetch, parse, or quality floor violations."""


def _extract_zip_member(
    zf: zipfile.ZipFile, member: zipfile.ZipInfo, dest_path: Path, running_bytes: int
) -> int:
    """Stream one zip member safely to `dest_path` while enforcing size and compression ratio bounds."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    member_bytes = 0
    with zf.open(member, "r") as src, open(dest_path, "wb") as dst:
        while chunk := src.read(65536):
            member_bytes += len(chunk)
            if running_bytes + member_bytes > MAX_ZIP_TOTAL_BYTES:
                raise ValueError(f"Zip archive exceeds max uncompressed size ({MAX_ZIP_TOTAL_BYTES} bytes)")
            if member_bytes > 10 * 1024 * 1024 and member.compress_size > 0:
                if (member_bytes / member.compress_size) > MAX_ZIP_RATIO:
                    raise ValueError(f"Zip archive member '{member.filename}' exceeds compression ratio cap")
            dst.write(chunk)
    return running_bytes + member_bytes


def _safe_extract_zip(zf: zipfile.ZipFile, target_dir: Path) -> None:
    """Extract zip archive safely with Zip Slip, symlink, entry-count, size, and ratio guards."""
    target_resolved = target_dir.resolve()
    members = zf.infolist()
    if len(members) > MAX_ZIP_ENTRIES:
        raise ValueError(f"Zip archive entry count ({len(members)}) exceeds limit ({MAX_ZIP_ENTRIES})")

    running_bytes = 0
    for member in members:
        if stat.S_ISLNK(member.external_attr >> 16):
            raise ValueError(f"Zip archive contains forbidden symlink member: {member.filename}")
        if member.file_size > 10 * 1024 * 1024 and member.compress_size > 0:
            if (member.file_size / member.compress_size) > MAX_ZIP_RATIO:
                raise ValueError(f"Zip archive member '{member.filename}' exceeds compression ratio cap")
        resolved_dest = (target_dir / member.filename).resolve()
        if not resolved_dest.is_relative_to(target_resolved):
            raise ValueError(f"Zip Slip path traversal attempt detected: {member.filename}")
        if member.is_dir():
            resolved_dest.mkdir(parents=True, exist_ok=True)
            continue
        try:
            running_bytes = _extract_zip_member(zf, member, resolved_dest, running_bytes)
        except Exception:
            resolved_dest.unlink(missing_ok=True)
            raise
