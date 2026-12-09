from __future__ import annotations

import os
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field

from app.core.metadata.base import EpisodeInfo, MediaMetadata
from app.core.path_utils import safe_exists, safe_is_dir, to_os_path
from app.core.scanner import VIDEO_EXTENSIONS

S00_EP_RE = re.compile(r"(?i)\bS00E(\d{1,4})\b")
SPECIALS_FOLDER_CANDIDATES = frozenset({"specials", "season 0", "season 00"})


class OvaAlignItemInput(BaseModel):
    src_path: str
    filename: str
    rel_path: str = ""
    season: int | None = None
    episode: int | None = None
    has_ova_tag: bool = False
    is_special_decimal: bool = False
    episode_raw: str | None = None
    ignore: bool = False


class OvaAlignSuggestion(BaseModel):
    src_path: str
    season: int
    episode: int
    reason: str
    matched_title: str | None = None
    matched_air_date: str | None = None


class OvaAlignResult(BaseModel):
    suggestions: list[OvaAlignSuggestion] = Field(default_factory=list)
    occupied_special_episodes: list[int] = Field(default_factory=list)


def _parse_iso_date(val: str | None) -> date | None:
    if not val or len(val) < 10:
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


def scan_existing_special_episodes(target_root: Path | None) -> set[int]:
    """Scan existing Specials / Season 0 folders under target_root for already-occupied S00E## numbers."""
    occupied: set[int] = set()
    if target_root is None or not safe_is_dir(target_root):
        return occupied
    try:
        with os.scandir(to_os_path(target_root)) as it:
            for entry in it:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.name.lower() not in SPECIALS_FOLDER_CANDIDATES:
                    continue
                try:
                    with os.scandir(entry.path) as sub_it:
                        for f in sub_it:
                            if not f.is_file(follow_symlinks=False):
                                continue
                            if Path(f.name).suffix.lower() not in VIDEO_EXTENSIONS:
                                continue
                            m = S00_EP_RE.search(f.name)
                            if m:
                                occupied.add(int(m.group(1)))
                except OSError:
                    continue
    except OSError:
        return occupied
    return occupied


def _format_ep_ranges(nums: list[int]) -> str:
    if not nums:
        return ""
    s = sorted(set(nums))
    ranges: list[str] = []
    start = prev = s[0]
    for n in s[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"E{start:02d}" if start == prev else f"E{start:02d}-E{prev:02d}")
            start = prev = n
    ranges.append(f"E{start:02d}" if start == prev else f"E{start:02d}-E{prev:02d}")
    return "、".join(ranges)


def align_ova_episodes(
    items: list[OvaAlignItemInput],
    metadata: MediaMetadata,
    *,
    target_root: Path | None = None,
) -> OvaAlignResult:
    """
    Intelligently detect & align OVA/Special episodes to TMDB Season 0 (Specials):
      1. Auto-reclassify tagged OVAs (e.g. [11(OVA)]) whose episode exceeds TMDB's season episode count.
      2. Avoid S00E## numbers already occupied in target_root/Specials (multi-season merge safe).
      3. Match incoming OVA blocks to TMDB Season 0 episodes using the associated season's broadcast date window.
    """
    if metadata.media_type != "tv":
        return OvaAlignResult()

    tmdb_by_season: dict[int, list[EpisodeInfo]] = {}
    for ep_info in metadata.episodes.values():
        tmdb_by_season.setdefault(ep_info.season, []).append(ep_info)
    for ep_list in tmdb_by_season.values():
        ep_list.sort(key=lambda e: e.episode)

    occupied = scan_existing_special_episodes(target_root) if target_root and safe_exists(target_root) else set()
    used_s0: set[int] = set(occupied)

    # First identify which active items are regular vs OVA/Special
    ova_entries: list[tuple[OvaAlignItemInput, bool, int | None]] = []
    parent_regular_seasons: dict[str, Counter[int]] = {}
    overall_regular_seasons: Counter[int] = Counter()

    for it in items:
        if it.ignore:
            continue
        is_ova = False
        exceeded_tmdb = False
        orig_season = it.season

        if it.season == 0 or it.is_special_decimal:
            is_ova = True
        elif it.has_ova_tag and it.season is not None and it.season > 0 and it.episode is not None:
            s_eps = tmdb_by_season.get(it.season, [])
            if s_eps:
                max_ep = max(e.episode for e in s_eps)
                if it.episode > max_ep:
                    is_ova = True
                    exceeded_tmdb = True

        if is_ova:
            ova_entries.append((it, exceeded_tmdb, orig_season))
        elif it.season is not None and it.season > 0:
            overall_regular_seasons[it.season] += 1
            parent_key = str(PurePosixPath(it.rel_path).parent).lower() if "/" in it.rel_path else ""
            parent_regular_seasons.setdefault(parent_key, Counter())[it.season] += 1

    if not ova_entries:
        return OvaAlignResult(occupied_special_episodes=sorted(occupied))

    default_ctx_season = (
        overall_regular_seasons.most_common(1)[0][0] if overall_regular_seasons else 1
    )

    # Group OVAs by their contextual regular season (e.g. S1 vs S2 vs S3 Darkness)
    groups: dict[int, list[tuple[OvaAlignItemInput, bool]]] = {}
    for it, exceeded_tmdb, orig_season in ova_entries:
        if orig_season is not None and orig_season > 0:
            ctx_s = orig_season
        else:
            parent_key = str(PurePosixPath(it.rel_path).parent).lower() if "/" in it.rel_path else ""
            if parent_key in parent_regular_seasons and parent_regular_seasons[parent_key]:
                ctx_s = parent_regular_seasons[parent_key].most_common(1)[0][0]
            else:
                ctx_s = default_ctx_season
        groups.setdefault(ctx_s, []).append((it, exceeded_tmdb))

    s0_tmdb_list = tmdb_by_season.get(0, [])
    s0_by_num = {e.episode: e for e in s0_tmdb_list}
    suggestions: list[OvaAlignSuggestion] = []

    for ctx_s in sorted(groups.keys()):
        grp = groups[ctx_s]

        def _sort_key(pair: tuple[OvaAlignItemInput, bool]) -> tuple[float, str]:
            item = pair[0]
            if item.episode_raw:
                try:
                    return (float(item.episode_raw), item.filename.lower())
                except ValueError:
                    pass
            return (float(item.episode or 0), item.filename.lower())

        grp.sort(key=_sort_key)

        # Compute broadcast date window of ctx_s from TMDB episodes
        ctx_dates = [
            d
            for e in tmdb_by_season.get(ctx_s, [])
            if (d := _parse_iso_date(e.air_date)) is not None
        ]
        s_min_date = min(ctx_dates) if ctx_dates else None
        s_max_date = max(ctx_dates) if ctx_dates else None

        avail_s0 = [e for e in s0_tmdb_list if e.episode not in used_s0]
        assigned_ep_nums: list[int] = []
        match_mode = "sequential"

        if avail_s0 and s_min_date and s_max_date:
            win_start = s_min_date - timedelta(days=180)
            win_end = s_max_date + timedelta(days=450)
            start_idx: int | None = None
            for idx, ep_info in enumerate(avail_s0):
                d = _parse_iso_date(ep_info.air_date)
                if d is not None and win_start <= d <= win_end:
                    start_idx = idx
                    break
            if start_idx is None:
                for idx, ep_info in enumerate(avail_s0):
                    d = _parse_iso_date(ep_info.air_date)
                    if d is not None and d >= win_start:
                        start_idx = idx
                        break

            if start_idx is not None:
                match_mode = "tmdb_date"
                slice_eps = [e.episode for e in avail_s0[start_idx : start_idx + len(grp)]]
                assigned_ep_nums.extend(slice_eps)

        # Fill any remaining items if TMDB Specials had fewer entries than local OVAs
        if len(assigned_ep_nums) < len(grp):
            temp_used = used_s0 | set(assigned_ep_nums)
            if match_mode == "sequential" and not occupied:
                # Try preserving explicit non-decimal OVA01..06 numbering when free
                all_explicit = all(
                    (not it.is_special_decimal and not exceeded and it.episode is not None and it.episode > 0)
                    for it, exceeded in grp
                )
                if all_explicit:
                    cand_nums = [int(it.episode) for it, _ in grp if it.episode is not None]
                    if len(set(cand_nums)) == len(grp) and not (set(cand_nums) & temp_used):
                        assigned_ep_nums = cand_nums
                        temp_used |= set(cand_nums)

            next_ep = max(temp_used, default=0) + 1
            while len(assigned_ep_nums) < len(grp):
                while next_ep in temp_used:
                    next_ep += 1
                assigned_ep_nums.append(next_ep)
                temp_used.add(next_ep)
                next_ep += 1

        for (it, exceeded_tmdb), target_ep in zip(grp, assigned_ep_nums):
            used_s0.add(target_ep)
            ep_meta = s0_by_num.get(target_ep)
            reasons: list[str] = []
            if exceeded_tmdb:
                max_ep = max((e.episode for e in tmdb_by_season.get(ctx_s, [])), default=0)
                reasons.append(f"超出 TMDB 第 {ctx_s} 季正片集数（{max_ep}集），已归入 Specials")
            if match_mode == "tmdb_date" and ep_meta is not None:
                reasons.append(f"按第 {ctx_s} 季播出时间窗对齐 TMDB Specials")
            elif occupied:
                reasons.append(f"已避让目标 Specials 已有集号（{_format_ep_ranges(sorted(occupied))}）")
            else:
                reasons.append("已归入 Specials (S00)")

            suggestions.append(
                OvaAlignSuggestion(
                    src_path=it.src_path,
                    season=0,
                    episode=target_ep,
                    reason="；".join(reasons),
                    matched_title=ep_meta.title if ep_meta else None,
                    matched_air_date=ep_meta.air_date if ep_meta else None,
                )
            )

    return OvaAlignResult(
        suggestions=suggestions,
        occupied_special_episodes=sorted(occupied),
    )
