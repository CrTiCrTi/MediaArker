from __future__ import annotations

import re
from typing import Literal

FORBIDDEN_UNICODE_MAP: dict[str, str] = {
    ":": "：",
    "?": "？",
    "*": "＊",
    '"': "”",
    "<": "＜",
    ">": "＞",
    "|": "｜",
    "/": "／",
    "\\": "＼",
}

FORBIDDEN_CHARS_RE = re.compile(r'[:?*"<>|/\\]')
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
MULTISPACE_RE = re.compile(r"\s{2,}")

WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def sanitize_filename_component(
    text: str,
    mode: Literal["unicode", "space", "remove"] = "unicode",
) -> str:
    """Clean forbidden filesystem characters, control chars, trailing dots/spaces, and Win reserved names."""
    if not text:
        return ""

    cleaned = CONTROL_CHARS_RE.sub("", text)
    if mode == "unicode":
        cleaned = FORBIDDEN_CHARS_RE.sub(lambda m: FORBIDDEN_UNICODE_MAP[m.group(0)], cleaned)
    elif mode == "space":
        cleaned = FORBIDDEN_CHARS_RE.sub(" ", cleaned)
    else:
        cleaned = FORBIDDEN_CHARS_RE.sub("", cleaned)

    cleaned = MULTISPACE_RE.sub(" ", cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned


def utf8_byte_len(text: str) -> int:
    return len(text.encode("utf-8"))


def truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate text to at most max_bytes in UTF-8 without splitting multibyte characters."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text

    cut = encoded[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8").rstrip(" .-_~")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def build_safe_stem(
    full_stem: str,
    *,
    max_filename_bytes: int,
    max_related_suffix_bytes: int,
    stem_without_ep_title: str | None = None,
    episode_title: str | None = None,
    episode_anchor: str | None = None,
    render_with_ep_title=None,
) -> tuple[str, bool]:
    """
    Cooperatively truncate a shared media stem so that video + all related subtitles
    fit within max_filename_bytes in UTF-8 without breaking SxxExx or splitting UTF-8 chars.

    Returns: (safe_stem, was_truncated)
    """
    budget = max(16, max_filename_bytes - max_related_suffix_bytes)
    if utf8_byte_len(full_stem) <= budget:
        return full_stem, False

    # Step 1: Try truncating or dropping episode_title first
    if episode_title and stem_without_ep_title is not None:
        base_len = utf8_byte_len(stem_without_ep_title)
        if render_with_ep_title is not None:
            # Reserve separator overhead (full_stem vs base + episode_title)
            overhead = utf8_byte_len(full_stem) - base_len - utf8_byte_len(episode_title)
            remain = budget - base_len - max(overhead, 0)
            if remain >= 6:
                ep_trunc = truncate_utf8_bytes(episode_title, remain)
                if ep_trunc:
                    candidate = render_with_ep_title(ep_trunc)
                    if utf8_byte_len(candidate) <= budget:
                        return candidate, True
        if base_len <= budget:
            return stem_without_ep_title, True
        working_stem = stem_without_ep_title
    else:
        working_stem = full_stem

    # Step 2: Preserve episode_anchor (e.g. " S01E01") and truncate the prefix before it
    if episode_anchor and episode_anchor in working_stem:
        idx = working_stem.rfind(episode_anchor)
        prefix = working_stem[:idx]
        tail = working_stem[idx:]  # anchor + anything after (usually just anchor)
        tail_bytes = utf8_byte_len(tail)
        prefix_budget = budget - tail_bytes
        if prefix_budget > 0:
            safe_prefix = truncate_utf8_bytes(prefix, prefix_budget)
            candidate = f"{safe_prefix}{tail}".strip()
            if utf8_byte_len(candidate) <= budget:
                return candidate, True
        # Extreme fallback: keep anchor intact if it fits
        if utf8_byte_len(episode_anchor.strip()) <= budget:
            return episode_anchor.strip(), True

    # Step 3: Generic fallback truncation
    return truncate_utf8_bytes(working_stem, budget), True
