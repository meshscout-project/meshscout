"""Removable drive discovery and storage validation adapter.

Provides cross-platform inspection of attached removable storage devices
and validation of target field-kit export directories.
"""

from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import shutil
import sys
from typing import List, Tuple, Union

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class RemovableDriveInfo(BaseModel):
    device_id: str
    mount_point: str
    volume_label: str
    total_bytes: int
    free_bytes: int
    filesystem: str
    is_removable: bool


def _list_removable_drives_windows() -> List[RemovableDriveInfo]:
    results: List[RemovableDriveInfo] = []
    drive_removable_code = 2
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if bitmask & (1 << i):
                letter = chr(ord("A") + i)
                drive_str = f"{letter}:\\"
                try:
                    dtype = ctypes.windll.kernel32.GetDriveTypeW(drive_str)
                    if dtype == drive_removable_code:
                        vol_name_buf = ctypes.create_unicode_buffer(1024)
                        fs_name_buf = ctypes.create_unicode_buffer(1024)
                        ctypes.windll.kernel32.GetVolumeInformationW(
                            ctypes.c_wchar_p(drive_str),
                            vol_name_buf,
                            len(vol_name_buf),
                            None,
                            None,
                            None,
                            fs_name_buf,
                            len(fs_name_buf),
                        )
                        usage = shutil.disk_usage(drive_str)
                        results.append(
                            RemovableDriveInfo(
                                device_id=f"{letter}:",
                                mount_point=drive_str,
                                volume_label=vol_name_buf.value,
                                total_bytes=usage.total,
                                free_bytes=usage.free,
                                filesystem=fs_name_buf.value,
                                is_removable=True,
                            )
                        )
                except (OSError, ValueError, ctypes.ArgumentError, AttributeError) as exc:
                    logger.debug("Skipping Windows removable drive %s: %s", drive_str, exc)
                    continue
    except (OSError, ctypes.ArgumentError, AttributeError) as exc:
        logger.debug("Windows removable drive enumeration unavailable: %s", exc)
    return results


def _list_removable_drives_darwin() -> List[RemovableDriveInfo]:
    results: List[RemovableDriveInfo] = []
    volumes_dir = Path("/Volumes")
    if not volumes_dir.is_dir():
        return results
    try:
        for entry in volumes_dir.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if entry.name in ("Macintosh HD", "Macintosh HD - Data"):
                continue
            mount_path = str(entry.resolve())
            try:
                usage = shutil.disk_usage(mount_path)
            except (OSError, ValueError) as exc:
                logger.debug("Disk usage check skipped for %s: %s", mount_path, exc)
                continue
            results.append(
                RemovableDriveInfo(
                    device_id=mount_path,
                    mount_point=mount_path,
                    volume_label=entry.name,
                    total_bytes=usage.total,
                    free_bytes=usage.free,
                    filesystem="unknown",
                    is_removable=True,
                )
            )
    except (OSError, ValueError) as exc:
        logger.debug("macOS removable volume scan skipped: %s", exc)
    return results


def _collect_linux_removable_devices() -> set[str]:
    """Return block device names flagged as removable in /sys/block."""
    removable_devs: set[str] = set()
    sys_block = Path("/sys/block")
    if not sys_block.is_dir():
        return removable_devs
    for block in sys_block.iterdir():
        removable_file = block / "removable"
        if removable_file.is_file():
            try:
                if removable_file.read_text(encoding="utf-8").strip() == "1":
                    removable_devs.add(block.name)
            except (OSError, ValueError) as exc:
                logger.debug("Failed reading removable flag %s: %s", removable_file, exc)
    return removable_devs


def _append_linux_mount(results: List[RemovableDriveInfo], seen_mounts: set[str], dev_path: str, mnt_point: str, fs_type: str, label: str) -> None:
    """Stat a Linux mount path and append removable drive info on success."""
    try:
        usage = shutil.disk_usage(mnt_point)
        results.append(
            RemovableDriveInfo(
                device_id=dev_path,
                mount_point=mnt_point,
                volume_label=label,
                total_bytes=usage.total,
                free_bytes=usage.free,
                filesystem=fs_type,
                is_removable=True,
            )
        )
        seen_mounts.add(mnt_point)
    except OSError as exc:
        logger.debug("Skipping Linux mount %s: %s", mnt_point, exc)


def _list_removable_drives_linux() -> List[RemovableDriveInfo]:
    results: List[RemovableDriveInfo] = []
    candidate_dirs: List[Path] = []
    if user := os.environ.get("USER", ""):
        candidate_dirs.extend((Path(f"/media/{user}"), Path(f"/run/media/{user}")))
    candidate_dirs.extend((Path("/media"), Path("/mnt")))
    seen_mounts: set[str] = set()
    try:
        removable_devs = _collect_linux_removable_devices()
        mounts_file = Path("/proc/mounts")
        if mounts_file.is_file():
            with open(mounts_file, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 3 and any(d in parts[0] for d in removable_devs) and parts[1] not in seen_mounts and parts[1] != "/":
                        _append_linux_mount(results, seen_mounts, parts[0], parts[1], parts[2], os.path.basename(parts[1]))
        for cdir in candidate_dirs:
            if cdir.is_dir():
                for sub in cdir.iterdir():
                    if sub.is_dir() and str(sub) not in seen_mounts:
                        _append_linux_mount(results, seen_mounts, str(sub), str(sub), "unknown", sub.name)
    except OSError as exc:
        logger.debug("Linux removable drive scan skipped: %s", exc)
    return results


def list_removable_drives() -> List[RemovableDriveInfo]:
    """List mounted removable drives across Windows, macOS, and Linux platforms."""
    try:
        if sys.platform.startswith("win"):
            return _list_removable_drives_windows()
        if sys.platform == "darwin":
            return _list_removable_drives_darwin()
        if sys.platform.startswith("linux"):
            return _list_removable_drives_linux()
        return []
    except (OSError, ValueError) as exc:
        logger.debug("Removable drive discovery failed: %s", exc)
        return []


def validate_field_kit_target_directory(
    target_path: Union[str, Path],
    required_free_bytes: int = 250 * 1024 * 1024,
) -> Tuple[bool, str]:
    """Validate that target directory exists or can be created and has sufficient free space."""
    try:
        p = Path(target_path)
        if p.exists():
            if not p.is_dir():
                return False, f"Target path '{target_path}' is an existing file, not a directory"
        else:
            p.mkdir(parents=True, exist_ok=True)

        usage = shutil.disk_usage(p)
        if usage.free < required_free_bytes:
            return (
                False,
                f"Insufficient disk space: {usage.free} bytes available, {required_free_bytes} bytes required",
            )
        return True, ""
    except Exception as exc:
        return False, f"Directory validation failed: {exc}"
