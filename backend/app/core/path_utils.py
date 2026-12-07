from __future__ import annotations

import os
import string
from pathlib import Path

WIN_LONG_PATH_THRESHOLD = 240


def to_display_path(path: Path | str) -> str:
    """Return a clean human-readable path without Windows \\\\?\\ prefix."""
    text = str(path)
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def to_os_path(path: Path | str) -> str:
    """Convert path to OS-safe string, adding Windows \\\\?\\ prefix for long paths."""
    clean = to_display_path(path)
    if os.name != "nt":
        return clean

    normalized = os.path.abspath(clean)
    if len(normalized) < WIN_LONG_PATH_THRESHOLD:
        return normalized
    if normalized.startswith("\\\\?\\"):
        return normalized
    if normalized.startswith("\\\\"):
        return "\\\\?\\UNC\\" + normalized[2:]
    return "\\\\?\\" + normalized


def safe_exists(path: Path | str) -> bool:
    try:
        return os.path.exists(to_os_path(path))
    except OSError:
        return False


def safe_is_dir(path: Path | str) -> bool:
    try:
        return os.path.isdir(to_os_path(path))
    except OSError:
        return False


def safe_is_file(path: Path | str) -> bool:
    try:
        return os.path.isfile(to_os_path(path))
    except OSError:
        return False


def safe_stat(path: Path | str) -> os.stat_result:
    return os.stat(to_os_path(path))


def safe_mkdir(path: Path | str, parents: bool = True, exist_ok: bool = True) -> None:
    target = to_os_path(path)
    if parents:
        os.makedirs(target, exist_ok=exist_ok)
    else:
        if exist_ok and os.path.isdir(target):
            return
        os.mkdir(target)


def safe_rename(src: Path | str, dst: Path | str) -> None:
    os.rename(to_os_path(src), to_os_path(dst))


def safe_rmdir(path: Path | str) -> None:
    os.rmdir(to_os_path(path))


def is_same_entry(a: Path | str, b: Path | str) -> bool:
    """Check whether two paths resolve to the exact same existing filesystem entry."""
    try:
        return os.path.samefile(to_os_path(a), to_os_path(b))
    except OSError:
        return False


def is_case_only_rename(src: Path | str, dst: Path | str) -> bool:
    """True if src and dst refer to the same entry on a case-insensitive FS with different casing."""
    src_str = os.path.normpath(to_display_path(src))
    dst_str = os.path.normpath(to_display_path(dst))
    if src_str == dst_str:
        return False
    if src_str.lower() != dst_str.lower():
        return False
    return is_same_entry(src, dst)


def normalize_case_key(path: Path | str) -> str:
    """Normalized comparison key (case-folded on Windows/macOS, exact on POSIX)."""
    norm = os.path.normpath(to_display_path(path))
    return norm.lower() if os.name == "nt" else norm


def is_same_filesystem(src: Path | str, dst_parent: Path | str) -> bool:
    """Determine if src and dst_parent reside on the same filesystem/volume."""
    src_p = Path(to_display_path(src)).resolve()
    dst_p = Path(to_display_path(dst_parent)).resolve()
    # Walk up until dst_p exists
    probe = dst_p
    while not safe_exists(probe) and probe.parent != probe:
        probe = probe.parent

    if os.name == "nt":
        return src_p.drive.lower() == probe.drive.lower()

    try:
        return safe_stat(src_p).st_dev == safe_stat(probe).st_dev
    except OSError:
        return False


def get_allowed_roots() -> list[Path]:
    raw = os.environ.get("ALLOWED_ROOTS", "").strip()
    if not raw:
        return []
    roots: list[Path] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if cleaned:
            roots.append(Path(cleaned).expanduser().resolve())
    return roots


def is_path_within_roots(path: Path | str, allowed_roots: list[Path]) -> bool:
    if not allowed_roots:
        return True
    resolved = Path(to_display_path(path)).expanduser().resolve()
    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def assert_path_allowed(path: Path | str, allowed_roots: list[Path] | None = None) -> Path:
    roots = get_allowed_roots() if allowed_roots is None else allowed_roots
    resolved = Path(to_display_path(path)).expanduser().resolve()
    if roots and not is_path_within_roots(resolved, roots):
        raise PermissionError(
            f"Path '{resolved}' is outside ALLOWED_ROOTS: {[str(r) for r in roots]}"
        )
    return resolved


def list_available_roots() -> list[dict[str, str]]:
    """Return browsable filesystem roots (ALLOWED_ROOTS, Windows drives, or POSIX root)."""
    allowed = get_allowed_roots()
    if allowed:
        return [{"name": r.name or str(r), "path": str(r)} for r in allowed if safe_exists(r)]

    if os.name == "nt":
        drives: list[dict[str, str]] = []
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if safe_exists(drive):
                drives.append({"name": f"{letter}:", "path": drive})
        return drives

    return [{"name": "/", "path": "/"}]
