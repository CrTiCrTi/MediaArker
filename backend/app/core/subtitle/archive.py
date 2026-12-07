from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path

import py7zr

from app.core.path_utils import to_display_path, to_os_path
from app.core.scanner import SUBTITLE_EXTENSIONS

ARCHIVE_EXTENSIONS: frozenset[str] = frozenset({".zip", ".7z"})
DRIVE_PREFIX_RE = re.compile(r"^[a-zA-Z]:")


class UnsafeArchiveError(ValueError):
    """Raised when an archive contains Zip Slip / path traversal members."""


def _validate_member_path(extract_root: Path, member_name: str) -> Path:
    """Ensure member_name resolves strictly inside extract_root (prevents Zip Slip)."""
    normalized = member_name.replace("\\", "/")
    if normalized.startswith("/") or DRIVE_PREFIX_RE.match(normalized):
        raise UnsafeArchiveError(f"Blocked unsafe absolute path in archive: {member_name}")

    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise UnsafeArchiveError(f"Blocked path traversal (Zip Slip) in archive: {member_name}")

    target = (extract_root / Path(*parts)).resolve() if parts else extract_root.resolve()
    root_resolved = extract_root.resolve()
    if not target.is_relative_to(root_resolved):
        raise UnsafeArchiveError(f"Blocked escaping archive member: {member_name}")
    return target


def _decode_zip_filename(info: zipfile.ZipInfo) -> str:
    """Handle Windows GBK-encoded zip filenames when UTF-8 flag bit (0x800) is unset."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


def extract_subtitle_archive(
    archive_path: Path | str,
    *,
    extract_dir: Path | None = None,
) -> tuple[Path, list[Path]]:
    """
    Safely extract subtitle files from a .zip or .7z archive after validating every member
    against Zip Slip path traversal. Returns (extract_root, list_of_extracted_subtitle_paths).
    """
    src = Path(to_display_path(archive_path)).resolve()
    if not os.path.isfile(to_os_path(src)):
        raise FileNotFoundError(f"Archive not found: {src}")

    ext = src.suffix.lower()
    if ext not in ARCHIVE_EXTENSIONS:
        raise ValueError(f"Unsupported archive format: {ext} (supported: .zip, .7z)")

    target_root = (
        extract_dir.resolve()
        if extract_dir is not None
        else Path(tempfile.mkdtemp(prefix="mediaarker_sub_")).resolve()
    )
    target_root.mkdir(parents=True, exist_ok=True)

    extracted: list[Path] = []

    if ext == ".zip":
        with zipfile.ZipFile(to_os_path(src), "r") as zf:
            # First pass: validate EVERY entry before writing a single byte
            plan: list[tuple[zipfile.ZipInfo, Path]] = []
            for info in zf.infolist():
                decoded_name = _decode_zip_filename(info)
                dest = _validate_member_path(target_root, decoded_name)
                if info.is_dir():
                    continue
                if dest.suffix.lower() in SUBTITLE_EXTENSIONS:
                    plan.append((info, dest))

            for info, dest in plan:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as reader, open(to_os_path(dest), "wb") as writer:
                    while True:
                        chunk = reader.read(65536)
                        if not chunk:
                            break
                        writer.write(chunk)
                extracted.append(dest)
    else:
        with py7zr.SevenZipFile(to_os_path(src), mode="r") as sz:
            names = sz.getnames()
            valid_targets: list[str] = []
            for name in names:
                dest = _validate_member_path(target_root, name)
                if dest.suffix.lower() in SUBTITLE_EXTENSIONS:
                    valid_targets.append(name)

            if valid_targets:
                sz.extract(path=to_os_path(target_root), targets=valid_targets)
                for name in valid_targets:
                    dest = _validate_member_path(target_root, name)
                    if dest.is_file():
                        extracted.append(dest)

    extracted.sort(key=lambda p: p.name.lower())
    return target_root, extracted
