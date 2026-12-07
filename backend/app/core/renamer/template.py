from __future__ import annotations

import re
from typing import Any, Literal

from app.config import CustomRegexRule
from app.core.renamer.sanitizer import sanitize_filename_component

# Matches optional wrapper expressions around a single placeholder, e.g. [{subgroup}], ({year})
OPTIONAL_WRAPPER_RE = re.compile(
    r"(?P<open>[\[\(【])\s*\{(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)(?::(?P<spec>[^}]+))?\}\s*(?P<close>[\]\)】])"
)
# Matches separator + placeholder like " - {episode_title}"
SEP_PLACEHOLDER_RE = re.compile(
    r"(?P<sep>\s*[-–—·]\s*)\{(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)(?::(?P<spec>[^}]+))?\}"
)
# Matches bare placeholder {name} or {name:02d}
BARE_PLACEHOLDER_RE = re.compile(
    r"\{(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)(?::(?P<spec>[^}]+))?\}"
)
MULTISPACE_RE = re.compile(r"\s{2,}")

SAFE_FORMAT_SPEC_RE = re.compile(r"^[0-9]*d$")


def normalize_subgroup_value(subgroup: str, normalize_brackets: bool = True) -> str:
    """Clean outer brackets from subgroup text only; never called on show title."""
    val = (subgroup or "").strip()
    if not val:
        return ""
    if normalize_brackets:
        # Strip outer [] or 【】 if caller passed bracketed text
        while (val.startswith("[") and val.endswith("]")) or (
            val.startswith("【") and val.endswith("】")
        ):
            val = val[1:-1].strip()
    return val


def _format_value(value: Any, spec: str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if spec and SAFE_FORMAT_SPEC_RE.match(spec):
        try:
            return format(int(value), spec)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def render_template(
    template: str,
    variables: dict[str, Any],
    *,
    forbidden_char_mode: Literal["unicode", "space", "remove"] = "unicode",
    normalize_brackets: bool = True,
    custom_rules: list[CustomRegexRule] | None = None,
) -> str:
    """
    Safely render a MediaArker naming template without eval/str.format vulnerabilities.
    Automatically removes empty optional wrappers like [{subgroup}], ({year}), and ' - {episode_title}',
    while preserving brackets that belong to {title} itself (e.g. 【我推的孩子】).
    """
    prepared: dict[str, Any] = dict(variables)
    if "subgroup" in prepared and isinstance(prepared["subgroup"], str):
        prepared["subgroup"] = normalize_subgroup_value(
            prepared["subgroup"], normalize_brackets=normalize_brackets
        )

    def _replace_wrapper(match: re.Match[str]) -> str:
        name = match.group("name")
        spec = match.group("spec")
        formatted = _format_value(prepared.get(name), spec)
        if not formatted:
            return ""
        open_b = match.group("open")
        close_b = match.group("close")
        if normalize_brackets and name == "subgroup" and open_b == "【" and close_b == "】":
            open_b, close_b = "[", "]"
        return f"{open_b}{formatted}{close_b}"

    def _replace_sep(match: re.Match[str]) -> str:
        name = match.group("name")
        spec = match.group("spec")
        formatted = _format_value(prepared.get(name), spec)
        if not formatted:
            return ""
        return f"{match.group('sep')}{formatted}"

    def _replace_bare(match: re.Match[str]) -> str:
        name = match.group("name")
        spec = match.group("spec")
        return _format_value(prepared.get(name), spec)

    rendered = OPTIONAL_WRAPPER_RE.sub(_replace_wrapper, template)
    rendered = SEP_PLACEHOLDER_RE.sub(_replace_sep, rendered)
    rendered = BARE_PLACEHOLDER_RE.sub(_replace_bare, rendered)

    # Collapse spaces and trim dangling edge separators
    rendered = MULTISPACE_RE.sub(" ", rendered).strip()
    rendered = re.sub(r"^\s*[-–—·]+\s+", "", rendered)
    rendered = re.sub(r"\s+[-–—·]+\s*$", "", rendered)

    # Apply optional user filename regex rules
    for rule in custom_rules or []:
        if rule.enabled and rule.scope == "filename":
            try:
                rendered = re.sub(rule.pattern, rule.replacement, rendered)
            except re.error:
                continue

    return sanitize_filename_component(rendered, mode=forbidden_char_mode)
