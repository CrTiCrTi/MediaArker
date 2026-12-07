from __future__ import annotations

import os
import shutil
from pathlib import Path

from app.core.path_utils import (
    safe_exists,
    safe_is_dir,
    to_display_path,
    to_os_path,
)
from app.core.scanner import ScannedEntry


def check_merge_eligibility(
    target_root: Path,
    *,
    merge_existing_show_folder: bool,
) -> tuple[bool, str | None]:
    """
    Determine whether target_root already exists and whether smart multi-season merging is allowed.
    Returns (is_merging_existing_show, blocking_error_or_None).
    """
    if not safe_exists(target_root):
        return False, None

    if not safe_is_dir(target_root):
        return False, f"目标路径已存在同名文件而非目录：{to_display_path(target_root)}"

    if not merge_existing_show_folder:
        return (
            False,
            f"目标番剧目录已存在且未开启多季智能合并：{to_display_path(target_root)}",
        )

    return True, None


def expand_protected_dir_files(
    protected_dir: ScannedEntry,
    target_root: Path,
    *,
    dest_rel_prefix: str | None = None,
) -> list[tuple[Path, Path, str, int]]:
    """
    Expand a PROTECTED_DIR (e.g. CDs/, Fonts/, Extras/, Scans/, SPs/) into individual file-level
    (src_path, dst_path, rel_path, file_size) tuples so cross-disk transfers can stream with
    progress, checksum-verify, and detect per-file collisions during multi-season merge.
    """
    src_root = Path(protected_dir.path)
    prefix = dest_rel_prefix if dest_rel_prefix is not None else protected_dir.rel_path
    results: list[tuple[Path, Path, str, int]] = []

    for dirpath, _, filenames in os.walk(to_os_path(src_root)):
        for fname in sorted(filenames):
            src_file = Path(to_display_path(os.path.join(dirpath, fname)))
            rel_inside = src_file.relative_to(src_root).as_posix()
            full_rel = f"{prefix}/{rel_inside}" if prefix else rel_inside
            dst_file = target_root / Path(full_rel)
            try:
                size = os.path.getsize(to_os_path(src_file))
            except OSError:
                size = 0
            results.append((src_file, dst_file, full_rel, size))

    return results


def get_destination_free_bytes(target_path: Path) -> int | None:
    """Return available free bytes on the target filesystem by walking up to the nearest existing ancestor."""
    probe = target_path.resolve()
    while not safe_exists(probe) and probe.parent != probe:
        probe = probe.parent
    try:
        return shutil.disk_usage(to_os_path(probe)).free
    except OSError:
        return None
