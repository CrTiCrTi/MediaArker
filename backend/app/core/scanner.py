from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.config import DEFAULT_EXCLUDE_FOLDER_REGEX
from app.core.path_utils import to_display_path, to_os_path

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {".mkv", ".mp4", ".avi", ".mov", ".m2ts", ".ts", ".wmv", ".flv", ".rmvb"}
)

SUBTITLE_EXTENSIONS: frozenset[str] = frozenset(
    {".ass", ".ssa", ".srt", ".sup", ".vtt", ".sub", ".idx", ".mks"}
)

AUDIO_SIDECAR_EXTENSIONS: frozenset[str] = frozenset(
    {".mka", ".flac", ".ac3", ".eac3", ".dts", ".aac", ".opus", ".thd", ".wav", ".mp3"}
)

EXTRA_VIDEO_REGEX = re.compile(
    r"(?i)(?:^|[\s._\-\[\]()【】])"
    r"(NCOP\d*[a-z]?|NCED\d*[a-z]?|PV\d*|CM\d*|Menu\d*|Trailer\d*|"
    r"Preview\d*|Teaser\d*|IV\d*|Interview\d*|SP\d+[a-z]?|Creditless)"
    r"(?:$|[\s._\-\[\]()【】])"
)

EntryCategory = Literal[
    "MAIN_VIDEO",
    "EXTRA_VIDEO",
    "SUBTITLE",
    "AUDIO_SIDECAR",
    "PROTECTED_DIR",
    "OTHER_ATTACHMENT",
]


class ScannedEntry(BaseModel):
    path: str
    rel_path: str
    name: str
    category: EntryCategory
    size: int = 0
    parent_rel: str = ""
    ext: str = ""


class ScanResult(BaseModel):
    root_dir: str
    entries: list[ScannedEntry] = Field(default_factory=list)

    @property
    def main_videos(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "MAIN_VIDEO"]

    @property
    def extra_videos(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "EXTRA_VIDEO"]

    @property
    def subtitles(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "SUBTITLE"]

    @property
    def audio_sidecars(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "AUDIO_SIDECAR"]

    @property
    def protected_dirs(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "PROTECTED_DIR"]

    @property
    def attachments(self) -> list[ScannedEntry]:
        return [e for e in self.entries if e.category == "OTHER_ATTACHMENT"]


def _dir_total_size(dir_path: Path) -> int:
    total = 0
    stack = [dir_path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(to_os_path(current)) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(to_display_path(entry.path)))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def scan_directory(
    root_dir: Path | str,
    exclude_folder_regex: str = DEFAULT_EXCLUDE_FOLDER_REGEX,
) -> ScanResult:
    """Recursively scan root_dir, classifying videos, subtitles, protected BD dirs, and attachments."""
    root = Path(to_display_path(root_dir)).resolve()
    if not os.path.isdir(to_os_path(root)):
        raise FileNotFoundError(f"Directory not found: {root}")

    exclude_pattern = re.compile(exclude_folder_regex) if exclude_folder_regex else None
    entries: list[ScannedEntry] = []

    def _walk(current_dir: Path, rel_prefix: str) -> None:
        try:
            with os.scandir(to_os_path(current_dir)) as it:
                children = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            return

        for child in children:
            name = child.name
            child_path = current_dir / name
            rel_path = f"{rel_prefix}/{name}" if rel_prefix else name

            try:
                is_dir = child.is_dir(follow_symlinks=False)
                is_file = child.is_file(follow_symlinks=False)
            except OSError:
                continue

            if is_dir:
                if exclude_pattern and exclude_pattern.search(name):
                    entries.append(
                        ScannedEntry(
                            path=to_display_path(child_path),
                            rel_path=rel_path,
                            name=name,
                            category="PROTECTED_DIR",
                            size=_dir_total_size(child_path),
                            parent_rel=rel_prefix,
                            ext="",
                        )
                    )
                    # Stop recursing into protected BD subdirectories
                    continue
                _walk(child_path, rel_path)
            elif is_file:
                ext = Path(name).suffix.lower()
                stem = Path(name).stem
                try:
                    size = child.stat(follow_symlinks=False).st_size
                except OSError:
                    size = 0

                if ext in VIDEO_EXTENSIONS:
                    category: EntryCategory = (
                        "EXTRA_VIDEO" if EXTRA_VIDEO_REGEX.search(stem) else "MAIN_VIDEO"
                    )
                elif ext in SUBTITLE_EXTENSIONS:
                    category = "SUBTITLE"
                else:
                    category = "OTHER_ATTACHMENT"

                entries.append(
                    ScannedEntry(
                        path=to_display_path(child_path),
                        rel_path=rel_path,
                        name=name,
                        category=category,
                        size=size,
                        parent_rel=rel_prefix,
                        ext=ext,
                    )
                )

    _walk(root, "")

    # Reclassify same-directory, same-stem external audio files (e.g. .mka commentary/FLAC)
    # as AUDIO_SIDECAR so they automatically follow & rename with their paired MAIN_VIDEO
    # instead of cluttering OTHER_ATTACHMENT.
    video_stems_by_parent: dict[str, list[str]] = {}
    for entry in entries:
        if entry.category == "MAIN_VIDEO":
            video_stems_by_parent.setdefault(entry.parent_rel.lower(), []).append(
                Path(entry.name).stem.lower()
            )
    for entry in entries:
        if entry.category == "OTHER_ATTACHMENT" and entry.ext in AUDIO_SIDECAR_EXTENSIONS:
            parent_stems = video_stems_by_parent.get(entry.parent_rel.lower())
            if not parent_stems:
                continue
            name_low = entry.name.lower()
            stem_low = Path(entry.name).stem.lower()
            if any(stem_low == vs or name_low.startswith(vs + ".") for vs in parent_stems):
                entry.category = "AUDIO_SIDECAR"

    return ScanResult(root_dir=to_display_path(root), entries=entries)
