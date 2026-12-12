from __future__ import annotations

import codecs
import os
import re
import shutil
from pathlib import Path
from typing import Literal

from charset_normalizer import from_bytes
from pydantic import BaseModel

from app.core.path_utils import safe_exists, safe_mkdir, to_display_path, to_os_path
from app.core.subtitle.zh_dict import SIMPLIFIED_UNIQUE_CHARS, TRADITIONAL_UNIQUE_CHARS

BINARY_SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({".sup", ".sub", ".idx", ".mks"})
TEXT_SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({".ass", ".ssa", ".srt", ".vtt"})

# Word-boundary regexes (prevent false positives like "disc", "school", "scan")
SIMPLIFIED_FNAME_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\]()【】&])"
    r"(sc|chs|gb|zh[-_]?hans|zh[-_]?cn|simp|简体?|简中|简日|简英|chsjpn|scjp)"
    r"(?:$|[\s._\-\[\]()【】&])"
)
TRADITIONAL_FNAME_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\]()【】&])"
    r"(tc|cht|big5|zh[-_]?hant|zh[-_]?tw|zh[-_]?hk|trad|繁體?|繁体?|繁中|繁日|繁英|chtjpn|tcjp)"
    r"(?:$|[\s._\-\[\]()【】&])"
)

BILINGUAL_HINT_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\]()【】&])"
    r"(jpn|jap|jp|eng|en|双语|雙語|简日|繁日|简英|繁英|chsjpn|chtjpn|scjp|tcjp)"
    r"(?:$|[\s._\-\[\]()【】&])"
)

ASS_TAG_RE = re.compile(r"\{[^}]*\}")
ASS_ESCAPE_RE = re.compile(r"\\[Nnh]")
HTML_TAG_RE = re.compile(r"<[^>]+>")
SRT_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->")

DetectedLang = Literal["zh-Hans", "zh-Hant", "unknown"]


class SubtitleInspection(BaseModel):
    path: str
    filename: str
    ext: str
    is_binary: bool
    encoding: str = "binary"
    needs_transcode: bool = False
    language: DetectedLang = "unknown"
    language_source: Literal["filename", "content", "none"] = "none"
    qualifier: str = ""
    simplified_hits: int = 0
    traditional_hits: int = 0


def detect_encoding_and_decode(raw: bytes) -> tuple[str, str]:
    """
    Detect encoding of a text subtitle and decode it cleanly.
    Order: BOM -> strict UTF-8 -> charset-normalizer -> GB18030/Big5/UTF-16 fallback.
    """
    if not raw:
        return "utf-8", ""

    # 1. Explicit BOM checks
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", raw[len(codecs.BOM_UTF8) :].decode("utf-8", errors="replace")
    if raw.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le", raw.decode("utf-16", errors="replace")
    if raw.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be", raw.decode("utf-16", errors="replace")
    if raw.startswith(codecs.BOM_UTF32_LE) or raw.startswith(codecs.BOM_UTF32_BE):
        return "utf-32", raw.decode("utf-32", errors="replace")

    # 2. Strict UTF-8 check (fast & exact for valid UTF-8)
    try:
        text = raw.decode("utf-8")
        return "utf-8", text
    except UnicodeDecodeError:
        pass

    # 3. charset-normalizer best match
    matches = from_bytes(raw)
    best = matches.best()
    if best is not None and best.encoding:
        enc = best.encoding.lower().replace("_", "-")
        try:
            text = raw.decode(best.encoding)
            return enc, text
        except (UnicodeDecodeError, LookupError):
            pass

    # 4. CJK fallback decoders
    for fallback_enc in ("gb18030", "big5", "utf-16", "latin-1"):
        try:
            text = raw.decode(fallback_enc)
            return fallback_enc, text
        except UnicodeDecodeError:
            continue

    return "utf-8", raw.decode("utf-8", errors="replace")


def detect_language_from_filename(filename: str) -> tuple[DetectedLang, str]:
    """
    L1 filename detection using strict token boundaries.
    Returns (language, optional_qualifier).
    """
    stem = Path(filename).stem
    has_sc = bool(SIMPLIFIED_FNAME_RE.search(stem))
    has_tc = bool(TRADITIONAL_FNAME_RE.search(stem))

    qualifier = ""
    hint_m = BILINGUAL_HINT_RE.search(stem)
    if hint_m:
        raw_hint = hint_m.group(1).lower()
        if raw_hint in {"jpn", "jap", "jp", "简日", "繁日", "chsjpn", "chtjpn", "scjp", "tcjp"}:
            qualifier = "jpn"
        elif raw_hint in {"eng", "en", "简英", "繁英"}:
            qualifier = "eng"
        elif raw_hint in {"双语", "雙語"}:
            qualifier = "bilingual"

    if has_sc and not has_tc:
        return "zh-Hans", qualifier
    if has_tc and not has_sc:
        return "zh-Hant", qualifier
    return "unknown", qualifier


def _extract_dialogue_lines(text: str, ext: str, max_lines: int = 200) -> list[str]:
    """Strip ASS/SSA headers/tags or SRT/VTT timestamps and return up to max_lines dialogue text."""
    lines: list[str] = []
    ext_low = ext.lower()

    if ext_low in {".ass", ".ssa"}:
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped.startswith("Dialogue:"):
                continue
            # Standard ASS Dialogue has 9 commas before Text field
            parts = stripped.split(",", 9)
            payload = parts[9] if len(parts) >= 10 else stripped
            cleaned = ASS_TAG_RE.sub("", payload)
            cleaned = ASS_ESCAPE_RE.sub(" ", cleaned).strip()
            if cleaned:
                lines.append(cleaned)
                if len(lines) >= max_lines:
                    break
        # Fallback if non-standard ASS without Dialogue: lines
        if lines:
            return lines

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.isdigit() or stripped.upper() == "WEBVTT":
            continue
        if SRT_TIME_RE.search(stripped):
            continue
        cleaned = HTML_TAG_RE.sub("", ASS_TAG_RE.sub("", stripped)).strip()
        if cleaned:
            lines.append(cleaned)
            if len(lines) >= max_lines:
                break

    return lines


def detect_language_from_content(text: str, ext: str) -> tuple[DetectedLang, int, int]:
    """
    L2 content sampling: count unique Simplified vs Traditional characters across dialogue lines.
    Decision rule per SOLUTION.md:
      S >= T * 1.5 -> zh-Hans
      T >= S * 1.5 -> zh-Hant
    """
    dialogue_lines = _extract_dialogue_lines(text, ext, max_lines=200)
    sc_hits = 0
    tc_hits = 0
    for line in dialogue_lines:
        for ch in line:
            if ch in SIMPLIFIED_UNIQUE_CHARS:
                sc_hits += 1
            elif ch in TRADITIONAL_UNIQUE_CHARS:
                tc_hits += 1

    if sc_hits == 0 and tc_hits == 0:
        return "unknown", 0, 0
    if sc_hits >= tc_hits * 1.5 and sc_hits > 0:
        return "zh-Hans", sc_hits, tc_hits
    if tc_hits >= sc_hits * 1.5 and tc_hits > 0:
        return "zh-Hant", sc_hits, tc_hits
    return "unknown", sc_hits, tc_hits


def inspect_subtitle(file_path: Path | str) -> SubtitleInspection:
    """Inspect a subtitle file for binary status, encoding, transcode need, and zh-Hans/zh-Hant."""
    p = Path(to_display_path(file_path))
    ext = p.suffix.lower()
    is_binary = ext in BINARY_SUBTITLE_EXTENSIONS

    fname_lang, qualifier = detect_language_from_filename(p.name)

    if is_binary:
        return SubtitleInspection(
            path=to_display_path(p),
            filename=p.name,
            ext=ext,
            is_binary=True,
            encoding="binary",
            needs_transcode=False,
            language=fname_lang,
            language_source="filename" if fname_lang != "unknown" else "none",
            qualifier=qualifier,
        )

    raw = Path(to_os_path(p)).read_bytes()
    encoding, decoded = detect_encoding_and_decode(raw)
    needs_transcode = encoding not in {"utf-8"}

    if fname_lang != "unknown":
        return SubtitleInspection(
            path=to_display_path(p),
            filename=p.name,
            ext=ext,
            is_binary=False,
            encoding=encoding,
            needs_transcode=needs_transcode,
            language=fname_lang,
            language_source="filename",
            qualifier=qualifier,
        )

    content_lang, sc_hits, tc_hits = detect_language_from_content(decoded, ext)
    return SubtitleInspection(
        path=to_display_path(p),
        filename=p.name,
        ext=ext,
        is_binary=False,
        encoding=encoding,
        needs_transcode=needs_transcode,
        language=content_lang,
        language_source="content" if content_lang != "unknown" else "none",
        qualifier=qualifier,
        simplified_hits=sc_hits,
        traditional_hits=tc_hits,
    )


def transcode_subtitle_file_to_utf8(file_path: Path | str) -> tuple[str, bytes]:
    """
    Read file_path, decode using detected encoding, rewrite in-place as UTF-8 (no BOM).
    Returns (original_encoding, original_raw_bytes) so caller can back up for 100% Undo.
    """
    os_path = to_os_path(file_path)
    raw = Path(os_path).read_bytes()
    encoding, decoded = detect_encoding_and_decode(raw)
    utf8_bytes = decoded.encode("utf-8")

    tmp_path = f"{os_path}.__ma_utf8_tmp__"
    Path(tmp_path).write_bytes(utf8_bytes)
    os.replace(tmp_path, os_path)
    return encoding, raw


def save_subtitle_undo_backup(
    backup_root: Path,
    batch_id: str,
    item_seq: int,
    raw_bytes: bytes,
) -> str:
    """Save exact original subtitle bytes under <backup_root>/<batch_id>/<item_seq>.bak."""
    batch_dir = backup_root / batch_id
    safe_mkdir(batch_dir, parents=True, exist_ok=True)
    rel_path = f"{batch_id}/{item_seq}.bak"
    target = backup_root / rel_path
    Path(to_os_path(target)).write_bytes(raw_bytes)
    return rel_path


def prune_old_subtitle_backups(backup_root: Path, keep_batches: int) -> int:
    """Rolling cleanup of oldest subtitle Undo backup folders beyond keep_batches."""
    if keep_batches <= 0 or not safe_exists(backup_root):
        return 0
    dirs = [d for d in backup_root.iterdir() if d.is_dir()]
    if len(dirs) <= keep_batches:
        return 0
    dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    removed = 0
    for old_dir in dirs[keep_batches:]:
        try:
            shutil.rmtree(to_os_path(old_dir))
            removed += 1
        except OSError:
            continue
    return removed
