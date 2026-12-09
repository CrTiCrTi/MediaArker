from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.config import SubtitleConfig
from app.core.parser import ParsedMediaItem, parse_media_filename
from app.core.path_utils import normalize_case_key, to_display_path, to_os_path
from app.core.scanner import SUBTITLE_EXTENSIONS, ScannedEntry
from app.core.subtitle.archive import ARCHIVE_EXTENSIONS, extract_subtitle_archive
from app.core.subtitle.detector import DetectedLang, SubtitleInspection, inspect_subtitle

# Strip common trailing language tags from subtitle stem when comparing with video stem
LANG_SUFFIX_STRIP_RE = re.compile(
    r"(?i)(?:\.(?:zh[-_]?hans|zh[-_]?hant|zh[-_]?cn|zh[-_]?tw|zh[-_]?hk|chs|cht|sc|tc|gb|big5|"
    r"jpn|jap|jp|eng|en|default|forced|sdh|简体?|繁体?|繁體?|简中|繁中|简日|繁日|chsjpn|chtjpn|scjp|tcjp))+$"
)

LANG_OR_FLAG_TOKEN_RE = re.compile(
    r"(?i)^(?:zh[-_]?hans|zh[-_]?hant|zh[-_]?cn|zh[-_]?tw|zh[-_]?hk|chs|cht|sc|tc|gb|big5|"
    r"jpn|jap|jp|eng|en|default|forced|sdh|简体?|繁体?|繁體?|简中|繁中|简日|繁日|简英|繁英|"
    r"chsjpn|chtjpn|scjp|tcjp|双语|雙語|simp|trad)$"
)


class SubtitleBinding(BaseModel):
    subtitle_path: str
    subtitle_name: str
    video_path: str | None = None
    match_method: Literal["stem", "episode", "manual", "unmatched"] = "unmatched"
    confidence: float = 0.0
    is_external: bool = False
    is_binary: bool = False
    encoding: str = "utf-8"
    needs_transcode: bool = False
    language: DetectedLang = "unknown"
    language_source: Literal["filename", "content", "none"] = "none"
    qualifier: str = ""
    track_title: str = ""
    ext: str = ""
    size: int = 0
    keep: bool = True
    add_default: bool = False
    parsed_season: int | None = None
    parsed_episode: int | None = None


def strip_subtitle_lang_tags(stem: str) -> str:
    return LANG_SUFFIX_STRIP_RE.sub("", stem).strip()


def _extract_track_title_from_stem_tail(video_stem: str, sub_name: str) -> str:
    """
    Extract custom track/subgroup title tokens placed between video_stem and language/ext.
    e.g. 'Movie.Airota.zh-hans.ass' with video_stem='Movie' -> 'Airota'
         'Movie.UHA-WINGS.zh-hans.ass' -> 'UHA-WINGS'
         'Demo 01.scjp.ass' -> '' (pure language/bilingual tag)
    """
    sub_stem = Path(sub_name).stem
    if not sub_stem.lower().startswith(video_stem.lower() + "."):
        return ""
    tail = sub_stem[len(video_stem) + 1 :]
    tokens = [t.strip() for t in tail.split(".") if t.strip()]
    custom = [t for t in tokens if not LANG_OR_FLAG_TOKEN_RE.match(t)]
    if not custom:
        return ""
    # Clean filesystem-unsafe characters from custom track title
    cleaned = re.sub(r'[<>:"/\\|?*]+', "", ".".join(custom)).strip(" .")
    return cleaned


def compute_jellyfin_subtitle_suffix(
    language: DetectedLang,
    ext: str,
    config: SubtitleConfig,
    *,
    add_default: bool | None = None,
    disambig_tag: str = "",
    track_title: str = "",
) -> str:
    """Build Jellyfin-compliant BCP 47 subtitle suffix (e.g. .Airota.zh-Hans.default.ass)."""
    parts: list[str] = []
    if track_title:
        parts.append(track_title.strip("."))
    if language == "zh-Hans":
        parts.append(config.simplified_suffix.lstrip("."))
    elif language == "zh-Hant":
        parts.append(config.traditional_suffix.lstrip("."))

    if disambig_tag:
        parts.append(disambig_tag.lstrip("."))

    use_default = (
        (language == "zh-Hans" and config.add_default_to_simplified)
        if add_default is None
        else add_default
    )
    if use_default:
        if "default" not in parts:
            parts.append("default")

    dot_ext = ext if ext.startswith(".") else f".{ext}"
    if parts:
        return "." + ".".join(parts) + dot_ext
    return dot_ext


def assign_disambiguated_suffixes(
    bindings: list[SubtitleBinding],
    config: SubtitleConfig,
) -> list[tuple[SubtitleBinding, str, bool]]:
    """
    Assign Jellyfin suffixes for all subtitles bound to a single video, preventing
    same-language collisions via subgroup track title (e.g. .Airota.zh-Hans.ass),
    qualifier (e.g. .jpn), or numeric index (.2, .3).
    Returns list of (binding, suffix, had_collision_disambiguation).
    """
    kept = [
        b
        for b in bindings
        if b.keep
        and (
            b.language == "unknown"
            or not config.keep_languages
            or b.language in config.keep_languages
        )
    ]

    # Count how many kept subtitles share each (language, ext) group so we only
    # inject track_title (e.g. .Airota / .UHA-WINGS) when multiple tracks share a language.
    group_counts: dict[tuple[str, str], int] = {}
    for b in kept:
        gk = (b.language, b.ext.lower())
        group_counts[gk] = group_counts.get(gk, 0) + 1

    results: list[tuple[SubtitleBinding, str, bool]] = []
    used_lower: set[str] = set()

    for b in kept:
        gk = (b.language, b.ext.lower())
        use_title = b.track_title if group_counts.get(gk, 0) > 1 and b.track_title else ""
        base_suffix = compute_jellyfin_subtitle_suffix(
            b.language,
            b.ext,
            config,
            add_default=b.add_default,
            track_title=use_title,
        )
        if base_suffix.lower() not in used_lower:
            used_lower.add(base_suffix.lower())
            results.append((b, base_suffix, False))
            continue

        # Collision with an earlier subtitle of the same language + ext
        disambiguated = None
        if b.qualifier:
            cand = compute_jellyfin_subtitle_suffix(
                b.language,
                b.ext,
                config,
                add_default=False,
                disambig_tag=b.qualifier,
                track_title=use_title,
            )
            if cand.lower() not in used_lower:
                disambiguated = cand

        if disambiguated is None:
            idx = 2
            while True:
                cand = compute_jellyfin_subtitle_suffix(
                    b.language,
                    b.ext,
                    config,
                    add_default=False,
                    disambig_tag=str(idx),
                    track_title=use_title,
                )
                if cand.lower() not in used_lower:
                    disambiguated = cand
                    break
                idx += 1

        used_lower.add(disambiguated.lower())
        results.append((b, disambiguated, True))

    return results


def _build_binding_from_inspection(
    insp: SubtitleInspection,
    *,
    video_path: str | None,
    match_method: Literal["stem", "episode", "manual", "unmatched"],
    confidence: float,
    is_external: bool,
    size: int,
    config: SubtitleConfig,
    parsed_season: int | None = None,
    parsed_episode: int | None = None,
    track_title: str = "",
) -> SubtitleBinding:
    keep = True
    if insp.language != "unknown" and config.keep_languages:
        keep = insp.language in config.keep_languages
    return SubtitleBinding(
        subtitle_path=insp.path,
        subtitle_name=insp.filename,
        video_path=video_path,
        match_method=match_method,
        confidence=confidence,
        is_external=is_external,
        is_binary=insp.is_binary,
        encoding=insp.encoding,
        needs_transcode=(insp.needs_transcode and config.convert_to_utf8 and not insp.is_binary),
        language=insp.language,
        language_source=insp.language_source,
        qualifier=insp.qualifier,
        track_title=track_title,
        ext=insp.ext,
        size=size,
        keep=keep,
        add_default=(
            ".default." in insp.filename.lower()
            or (insp.language == "zh-Hans" and config.add_default_to_simplified)
        ),
        parsed_season=parsed_season,
        parsed_episode=parsed_episode,
    )


def match_same_dir_subtitles(
    videos: list[ScannedEntry],
    parsed_videos: list[ParsedMediaItem],
    subtitles: list[ScannedEntry],
    config: SubtitleConfig,
) -> list[SubtitleBinding]:
    """
    Two-round subtitle binding for subtitles located alongside videos:
      Round 1: Exact stem match after stripping language tags (confidence 1.0)
      Round 2: (season, episode) match within same parent dir or season (confidence 0.85)
    """
    parsed_by_key = {normalize_case_key(p.path): p for p in parsed_videos}
    video_by_parent_stem: dict[tuple[str, str], ScannedEntry] = {}
    video_by_ep: dict[tuple[int, int], ScannedEntry] = {}
    video_by_ep_only: dict[int, list[ScannedEntry]] = {}

    for v in videos:
        v_stem = Path(v.name).stem.lower()
        video_by_parent_stem[(v.parent_rel.lower(), v_stem)] = v
        pv = parsed_by_key.get(normalize_case_key(v.path))
        if pv and pv.episode is not None:
            s = pv.season if pv.season is not None else 1
            video_by_ep.setdefault((s, pv.episode), v)
            video_by_ep_only.setdefault(pv.episode, []).append(v)

    bindings: list[SubtitleBinding] = []
    for sub in subtitles:
        insp = inspect_subtitle(sub.path)
        sub_stem_clean = strip_subtitle_lang_tags(Path(sub.name).stem).lower()
        parsed_sub = parse_media_filename(sub.path, sibling_video_count=max(len(videos), 2))

        matched_video: ScannedEntry | None = None
        method: Literal["stem", "episode", "manual", "unmatched"] = "unmatched"
        conf = 0.0

        # Round 1: Same-dir stem match (exact or after stripping language tags)
        cand_v = video_by_parent_stem.get((sub.parent_rel.lower(), sub_stem_clean))
        if cand_v is None:
            for v in videos:
                if v.parent_rel.lower() != sub.parent_rel.lower():
                    continue
                v_stem = Path(v.name).stem.lower()
                if sub.name.lower().startswith(v_stem + "."):
                    cand_v = v
                    break

        if cand_v is not None:
            matched_video = cand_v
            method = "stem"
            conf = 1.0
        elif parsed_sub.episode is not None:
            # Round 2: Match by (season, episode) or unique episode number
            sub_season = parsed_sub.season if parsed_sub.season is not None else 1
            cand_ep = video_by_ep.get((sub_season, parsed_sub.episode))
            if cand_ep is None:
                cands = video_by_ep_only.get(parsed_sub.episode, [])
                if len(cands) == 1:
                    cand_ep = cands[0]
            if cand_ep is not None:
                matched_video = cand_ep
                method = "episode"
                conf = 0.85
        elif len(videos) == 1 and parsed_videos and parsed_videos[0].media_type == "movie":
            # Movie with single video & subtitle in same folder
            matched_video = videos[0]
            method = "episode"
            conf = 0.8

        track_title = ""
        if matched_video is not None and method == "stem":
            track_title = _extract_track_title_from_stem_tail(
                Path(matched_video.name).stem,
                sub.name,
            )
        elif parsed_sub.subgroup:
            track_title = parsed_sub.subgroup

        bindings.append(
            _build_binding_from_inspection(
                insp,
                video_path=matched_video.path if matched_video else None,
                match_method=method,
                confidence=conf,
                is_external=False,
                size=sub.size,
                config=config,
                parsed_season=parsed_sub.season,
                parsed_episode=parsed_sub.episode,
                track_title=track_title,
            )
        )

    return bindings


def import_external_subtitles(
    source_path: Path | str,
    target_videos: list[ParsedMediaItem],
    config: SubtitleConfig,
    *,
    episode_offset: int = 0,
    extract_dir: Path | None = None,
) -> tuple[str, list[SubtitleBinding]]:
    """
    Import subtitles from a loose external directory or a .zip/.7z archive,
    inspect encoding & zh-Hans/zh-Hant, and auto-pair with target_videos by episode number.
    Returns (resolved_source_dir, list[SubtitleBinding]).
    """
    src = Path(to_display_path(source_path)).resolve()
    sub_files: list[Path] = []
    resolved_dir = src

    if os.path.isfile(to_os_path(src)) and src.suffix.lower() in ARCHIVE_EXTENSIONS:
        extracted_root, sub_files = extract_subtitle_archive(src, extract_dir=extract_dir)
        resolved_dir = extracted_root
    elif os.path.isdir(to_os_path(src)):
        for root, _, files in os.walk(to_os_path(src)):
            for fname in sorted(files):
                p = Path(to_display_path(os.path.join(root, fname)))
                if p.suffix.lower() in SUBTITLE_EXTENSIONS:
                    sub_files.append(p)
    else:
        raise FileNotFoundError(f"Subtitle source not found or unsupported: {src}")

    video_by_ep: dict[tuple[int, int], ParsedMediaItem] = {}
    video_by_ep_only: dict[int, list[ParsedMediaItem]] = {}
    for pv in target_videos:
        if pv.episode is not None:
            s = pv.season if pv.season is not None else 1
            video_by_ep[(s, pv.episode)] = pv
            video_by_ep_only.setdefault(pv.episode, []).append(pv)

    bindings: list[SubtitleBinding] = []
    for sub_p in sub_files:
        insp = inspect_subtitle(sub_p)
        parsed_sub = parse_media_filename(sub_p, sibling_video_count=max(len(target_videos), 2))
        size = os.path.getsize(to_os_path(sub_p))

        matched: ParsedMediaItem | None = None
        method: Literal["stem", "episode", "manual", "unmatched"] = "unmatched"
        conf = 0.0

        if parsed_sub.episode is not None:
            ep_target = parsed_sub.episode + episode_offset
            s_target = parsed_sub.season if parsed_sub.season is not None else 1
            matched = video_by_ep.get((s_target, ep_target))
            if matched is None:
                cands = video_by_ep_only.get(ep_target, [])
                if len(cands) == 1:
                    matched = cands[0]
            if matched is not None:
                method = "episode"
                conf = 0.9
        elif len(target_videos) == 1 and target_videos[0].media_type == "movie":
            matched = target_videos[0]
            method = "episode"
            conf = 0.85

        bindings.append(
            _build_binding_from_inspection(
                insp,
                video_path=matched.path if matched else None,
                match_method=method,
                confidence=conf,
                is_external=True,
                size=size,
                config=config,
                parsed_season=parsed_sub.season,
                parsed_episode=parsed_sub.episode,
                track_title=parsed_sub.subgroup or "",
            )
        )

    return to_display_path(resolved_dir), bindings
