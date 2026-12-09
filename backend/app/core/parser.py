from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import anitopy
from guessit import guessit
from pydantic import BaseModel

from app.config import CustomRegexRule

# Tags that should never be mistaken for a subgroup name
NON_SUBGROUP_TAG_RE = re.compile(
    r"(?i)^(?:"
    r"\d{1,4}(?:v\d)?|"
    r"(?:19|20)\d{2}|"
    r"\d{3,4}p|4k|2k|uhd|"
    r"hevc|avc|h\.?26[45]|x26[45]|av1|vp9|"
    r"8bit|10bit|hdr\d*|dv|dolby|"
    r"bdrip|webrip|web-dl|bluray|dvdrip|remux|hdtv|"
    r"flac|aac|ac3|dts|opus|mp3|truehd|"
    r"chs|cht|sc|tc|gb|big5|jpn|jap|eng|raw|sub|subs|multi"
    r")$"
)

LEADING_BRACKET_RE = re.compile(r"^\s*(?:\[(?P<sq>[^\[\]]+)\]|【(?P<cn>[^【】]+)】)\s*(?P<rest>.*)$")

# Patterns to test whether anything substantive remains after stripping a leading bracket
NOISE_ONLY_RE = re.compile(
    r"(?i)(?:"
    r"S\d{1,2}E\d{1,4}(?:\s*-\s*E?\d{1,4})?|"
    r"(?:EP?|第)\s*\d{1,4}(?:\.\d+)?\s*[话話集]?|"
    r"\[\d{1,4}(?:v\d)?\]|"
    r"[\[(【][^\]\)】]+[\])】]|"
    r"\b(?:19|20)\d{2}\b|"
    r"\b\d{3,4}p\b|"
    r"\b(?:v\d)\b|"
    r"[\s._\-–—~]+"
    r")"
)

SEASON_FROM_TEXT_PATTERNS = [
    re.compile(r"(?i)\bS(\d{1,2})E\d{1,4}\b"),
    re.compile(r"(?i)\bSeason\s*0*(\d{1,2})\b"),
    re.compile(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)\s+Season\b"),
    re.compile(r"(?i)(?:^|[\s._\-\[\]()【】])S0*([0-9]|[12]\d)(?:$|[\s._\-\[\]()【】])"),
    re.compile(r"第\s*(\d{1,2})\s*[季期]"),
]

CN_SEASON_MAP = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
CN_SEASON_RE = re.compile(r"第([一二三四五六七八九十])[季期]")
SPECIALS_DIR_RE = re.compile(r"(?i)^(?:specials?|sp|ova|oad|season\s*0+)$")

# Explicit special-prefixed episode tokens e.g. [OVA01], [OVA 02], [OAD01], - OVA03, [Special 01]
SPECIAL_PREFIX_EP_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\]()【】])(?:OVA|OAD|Special)\s*[-_.]?\s*(?P<ep>\d{1,3}(?:\.\d+)?)(?:v\d)?(?:$|[\s._\-\[\]()【】])"
)
STANDALONE_OVA_TAG_RE = re.compile(
    r"(?i)(?:\[\s*(?:OVA|OAD)\s*\]|【\s*(?:OVA|OAD)\s*】)"
)
PAREN_OVA_HINT_RE = re.compile(
    r"(?i)(?:\(\s*(?:OVA|OAD|SP|SPECIAL)\s*\)|(?:^|[\s._\-\[\]()【】])(?:OVA|OAD)(?:\d|\b))"
)

# Explicit square-bracketed episode token e.g. [01], [03v2], [12.5], [01-02], [11(OVA)], [12END]
_EP_BRACKET_SUFFIX = (
    r"(?:v\d)?"
    r"(?:"
    r"\s*[-_ ]?\s*(?:END|FIN(?:AL)?|完|全|OVA|OAD|SP|SPECIAL)"
    r"|\s*\(\s*(?:OVA|OAD|SP|SPECIAL|END|FIN(?:AL)?|TV|BD|UNCENSORED)\s*\)"
    r")?"
)
BRACKETED_EP_RE = re.compile(
    rf"(?i)\[\s*(?P<ep>\d{{1,4}}(?:\.\d+)?)(?:\s*[-~]\s*(?P<ep_end>\d{{1,4}}))?{_EP_BRACKET_SUFFIX}\s*\]"
)
EXPLICIT_EP_BEFORE_BRACKET_RE = re.compile(
    r"(?i)(?:\bS\d{1,2}E\d{1,4}\b|\bEP\.?\s*\d{1,4}\b|第\s*\d{1,4}\s*[话話集]|[-–—]\s*\d{1,4}(?:\.\d+)?(?:v\d)?\s*$)"
)

TECH_TAG_TOKEN_RE = re.compile(
    r"(?i)^(?:"
    r"\d{1,4}(?:\.\d+)?(?:v\d)?|"
    r"(?:19|20)\d{2}|"
    r"\d{3,4}p|4k|2k|uhd|"
    r"hevc(?:[-_]?10bit)?|avc|h\.?26[45]|x26[45]|av1|vp9|ma10p|hi10p|main10|"
    r"8bit|10bit|hdr\d*|dv|dolby|bdr?ip|web[-_]?rip|web[-_]?dl|bluray|dvdrip|remux|hdtv|"
    r"flac|aac|ac3|dts|opus|mp3|truehd|ass|srt|ssa|sup|"
    r"chs|cht|sc|tc|gb|big5|jpn|jap|eng|raw|sub|subs|multi|end|fin|final|ova|oad|sp"
    r")$"
)
ANY_BRACKET_RE = re.compile(r"(?:\[([^\[\]]+)\]|【([^【】]+)】)")

ROMAN_SEASON_MAP = {"II": 2, "III": 3, "IV": 4}
ROMAN_TAIL_RE = re.compile(r"^(?P<before>.+?\S)\s+(?P<roman>II|III|IV)\s*$")
DIGIT_TAIL_RE = re.compile(r"^(?P<before>.+?\S)\s+(?P<num>[2-9])\s*$")
CJK_PREFIX_SEASON_RE = re.compile(
    r"^\s*(?P<cjk>[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]{2,})(?P<num>[1-9])(?:\s|[\[\(【]|$)"
)
CJK_NON_SEASON_ENDINGS = frozenset("话話集卷册冊篇章节節部版弹彈幕第")
NON_SEASON_PREFIX_WORDS = frozenset({
    "chapter", "ch", "part", "pt", "cour", "vol", "volume",
    "disc", "disk", "cd", "bd", "dvd", "movie", "film", "act",
    "episode", "ep", "ova", "oad", "sp", "special", "no", "stage",
    "ver", "version", "v", "persona", "type", "unit", "class",
    "level", "lv", "rank", "grade", "room", "floor", "day", "night",
})

EPISODE_FALLBACK_PATTERNS = [
    # S01E01 or S01E01-E02
    re.compile(r"(?i)\bS(?P<season>\d{1,2})E(?P<ep>\d{1,4})(?:\s*-\s*E?(?P<ep_end>\d{1,4}))?\b"),
    # 第01话 / 第01集 / 第12.5話
    re.compile(r"第\s*(?P<ep>\d{1,4}(?:\.\d+)?)\s*[话話集]"),
    # EP01 / Ep.01 / E01
    re.compile(r"(?i)(?:^|[\s._\-\[\]()【】])(?:EP\.?|E)(?P<ep>\d{1,4}(?:\.\d+)?)(?:v\d)?(?:$|[\s._\-\[\]()【】])"),
    # [01] or [01v2] or [12.5] or [11(OVA)] or [12END]
    re.compile(rf"(?i)[\[\(【]\s*(?P<ep>\d{{1,4}}(?:\.\d+)?){_EP_BRACKET_SUFFIX}\s*[\]\)】]"),
    # - 01 or - 01v2
    re.compile(r"(?:^|\s)[-–—]\s*(?P<ep>\d{1,4}(?:\.\d+)?)(?:v\d)?(?:\s|\[|\(|【|$)"),
    # Space-separated episode number before tag or end (e.g. "【我推的孩子】 01 [1080p]")
    re.compile(r"(?:\s+)(?P<ep>\d{1,3}(?:\.\d+)?)(?:v\d)?(?=\s*(?:[\[\(【]|$))"),
    # Pure number stem like 01 or 01v2
    re.compile(r"^(?P<ep>\d{1,4}(?:\.\d+)?)(?:v\d)?$"),
]

EPISODE_ONLY_TITLE_RE = re.compile(
    r"(?i)^(?:"
    r"\d+(?:\.\d+)?(?:v\d)?|"
    r"第\s*\d+(?:\.\d+)?\s*[话話集]|"
    r"(?:S\d{1,2})?E(?:P\.?)?\d+(?:\.\d+)?|"
    r"Episode\s*\d+"
    r")$"
)

YEAR_RE = re.compile(r"(?:^|[\s._\-\[\]()【】])((?:19|20)\d{2})(?:$|[\s._\-\[\]()【】])")
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")


class ParsedMediaItem(BaseModel):
    path: str
    rel_path: str
    filename: str
    media_type: Literal["tv", "movie"] = "tv"
    title: str = ""
    subgroup: str = ""
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_raw: str | None = None
    is_special_decimal: bool = False
    has_ova_tag: bool = False
    parser_used: Literal["anitopy", "guessit", "regex"] = "anitopy"


def _apply_custom_rules(
    text: str,
    rules: list[CustomRegexRule],
    scope: Literal["subgroup", "title", "filename"],
) -> str:
    result = text
    for rule in rules:
        if not rule.enabled or rule.scope != scope:
            continue
        try:
            result = re.sub(rule.pattern, rule.replacement, result)
        except re.error:
            continue
    return result


def _is_noise_or_ep_bracket(content: str) -> bool:
    text = content.strip()
    if not text:
        return True
    if BRACKETED_EP_RE.fullmatch(f"[{text}]"):
        return True
    tokens = [t for t in re.split(r"[\s._\-/+&()]+", text) if t]
    if not tokens:
        return True
    return all(bool(TECH_TAG_TOKEN_RE.match(t)) for t in tokens)


def extract_leading_subgroup(stem: str) -> tuple[str, str]:
    """Extract leading [subgroup] or 【subgroup】 without mistaking bracketed titles like 【我推的孩子】."""
    match = LEADING_BRACKET_RE.match(stem)
    if not match:
        return "", stem

    tag = (match.group("sq") or match.group("cn") or "").strip()
    rest = match.group("rest").strip()
    if not tag or NON_SUBGROUP_TAG_RE.match(tag):
        return "", stem

    # Check if stripping the leading bracket leaves any substantive title text
    # (either plain text or a subsequent title bracket such as [Subgroup][Title][01][1080p])
    residual = NOISE_ONLY_RE.sub("", rest).strip()
    if not residual:
        has_title_bracket = any(
            not _is_noise_or_ep_bracket(m.group(1) or m.group(2) or "")
            for m in ANY_BRACKET_RE.finditer(rest)
        )
        if not has_title_bracket:
            # The leading bracket IS the title (e.g. "【我推的孩子】 S01E01")
            return "", stem

    return tag, rest


def _infer_season_from_text(text: str) -> int | None:
    if not text:
        return None
    if SPECIALS_DIR_RE.match(text.strip()):
        return 0
    for pattern in SEASON_FROM_TEXT_PATTERNS:
        m = pattern.search(text)
        if m:
            return int(m.group(1))
    cn_m = CN_SEASON_RE.search(text)
    if cn_m:
        return CN_SEASON_MAP.get(cn_m.group(1))
    return None


def _extract_bracketed_episode(text: str) -> tuple[int, str, str | None] | None:
    """Find first explicit square-bracketed episode like [01], [03v2], [12.5], [01-02] (ignoring 4-digit years)."""
    for m in BRACKETED_EP_RE.finditer(text):
        ep_raw = m.group("ep")
        if "." not in ep_raw and len(ep_raw) == 4:
            num = int(ep_raw)
            if 1900 <= num <= 2099:
                continue
        return m.start(), ep_raw, m.group("ep_end")
    return None


def _infer_sequel_season(
    text: str,
    *,
    allow_cjk_prefix: bool = False,
) -> tuple[int | None, str]:
    """
    Detect anime sequel season indicators such as:
      - trailing Roman numeral: 'Overlord II', 'Mob Psycho 100 III'
      - trailing standalone digit 2..9: 'Kono Subarashii Sekai ni Shukufuku wo! 2'
      - CJK folder prefix + digit 1..9: '素晴2 [VCB-Studio] ...' (when allow_cjk_prefix=True)
    Returns (season, cleaned_title).
    """
    raw = text.strip()
    if not raw:
        return None, raw

    if allow_cjk_prefix:
        cjk_m = CJK_PREFIX_SEASON_RE.match(raw)
        if cjk_m:
            cjk_part = cjk_m.group("cjk")
            if cjk_part[-1] not in CJK_NON_SEASON_ENDINGS:
                return int(cjk_m.group("num")), raw

    cand = raw.strip(" ._-\t")
    roman_m = ROMAN_TAIL_RE.match(cand)
    if roman_m:
        before = roman_m.group("before").strip()
        if len(before) >= 2:
            return ROMAN_SEASON_MAP[roman_m.group("roman")], before

    digit_m = DIGIT_TAIL_RE.match(cand)
    if digit_m:
        before = digit_m.group("before").strip()
        if len(before) >= 2:
            word_m = re.search(r"([A-Za-z]+)[.:\s#]*$", before)
            if word_m and word_m.group(1).lower() in NON_SEASON_PREFIX_WORDS:
                return None, raw
            if before[-1] in CJK_NON_SEASON_ENDINGS:
                return None, raw
            return int(digit_m.group("num")), before

    return None, raw


def _infer_season_from_folder(folder_name: str, *, is_subfolder: bool) -> int | None:
    """Infer season from a directory name, allowing anime sequel heuristics for subfolders or release folders."""
    explicit = _infer_season_from_text(folder_name)
    if explicit is not None:
        return explicit

    has_release_tag = ("[" in folder_name and "]" in folder_name) or ("【" in folder_name and "】" in folder_name)
    if not is_subfolder and not has_release_tag:
        return None

    # Check leading CJK+digit e.g. '素晴1 [VCB-Studio] ...', '素晴2 [VCB-Studio] ...'
    seq_season, _ = _infer_sequel_season(folder_name, allow_cjk_prefix=True)
    if seq_season is not None:
        return seq_season

    # Check title segment before release tech tags e.g. '[VCB-Studio] KonoSuba 2 [Ma10p_1080p]'
    _, rest = extract_leading_subgroup(folder_name)
    # Also handle prefix before subgroup bracket: '素晴2 [VCB-Studio] ... 2 [Ma10p_1080p]'
    after_group = re.sub(r"^.*?[\[\(【][^\]\)】]+[\]\)】]\s*", "", folder_name, count=1) if has_release_tag else rest
    for candidate_full in (rest, after_group):
        title_seg = re.split(r"[\[\(【]", candidate_full, maxsplit=1)[0].strip()
        if title_seg:
            seg_season, _ = _infer_sequel_season(title_seg, allow_cjk_prefix=is_subfolder)
            if seg_season is not None:
                return seg_season
    return None


def _extract_year_from_text(text: str) -> int | None:
    matches = YEAR_RE.findall(text)
    if not matches:
        return None
    for candidate in reversed(matches):
        year = int(candidate)
        if 1920 <= year <= 2099:
            return year
    return None


def _clean_title_from_folder(folder_name: str) -> str:
    name = folder_name.strip()
    subgroup, rest = extract_leading_subgroup(name)
    if subgroup:
        name = rest
    # Strip noise/tech brackets like [Ma10p_1080p], [1080p HEVC-10bit AAC ASS], [x265_flac]
    # while preserving real bracketed titles like 【我推的孩子】
    name = ANY_BRACKET_RE.sub(
        lambda m: "" if _is_noise_or_ep_bracket(m.group(1) or m.group(2) or "") else m.group(0),
        name,
    )
    # Strip trailing year parentheses e.g. "(2021)" or "[2021]"
    name = re.sub(r"[\s._-]*[\(\[【](?:19|20)\d{2}[\)\]】]\s*$", "", name)
    # Strip trailing season markers e.g. "Season 2", "S2", "第二季", "第2期"
    name = re.sub(
        r"(?i)[\s._-]*(?:Season\s*\d+|S\d{1,2}|\d+(?:st|nd|rd|th)\s+Season|第[一二三四五六七八九十\d]+[季期])\s*$",
        "",
        name,
    )
    name = re.sub(r"\s{2,}", " ", name)
    return name.strip(" ._-")


def _parse_episode_fallback(text: str) -> tuple[int | None, int | None, int | None, str | None, bool]:
    """Return (season, episode, episode_end, episode_raw, is_special_decimal)."""
    for pattern in EPISODE_FALLBACK_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        season_val = int(m.group("season")) if "season" in m.groupdict() and m.group("season") else None
        ep_raw = m.group("ep")
        ep_end_str = m.group("ep_end") if "ep_end" in m.groupdict() else None
        ep_end = int(ep_end_str) if ep_end_str else None
        if "." in ep_raw:
            return season_val, int(float(ep_raw)), ep_end, ep_raw, True
        return season_val, int(ep_raw), ep_end, ep_raw, False
    return None, None, None, None, False


def _coerce_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, list) and value:
        value = value[0]
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_media_filename(
    file_path: Path | str,
    root_dir: Path | str | None = None,
    *,
    custom_rules: list[CustomRegexRule] | None = None,
    sibling_video_count: int = 1,
) -> ParsedMediaItem:
    """Three-layer filename parser combining custom regex, anitopy, guessit, and directory context."""
    rules = custom_rules or []
    path_obj = Path(file_path)
    filename = path_obj.name
    stem = path_obj.stem

    rel_path = filename
    parent_dir_name = path_obj.parent.name if path_obj.parent else ""
    root_dir_name = ""
    if root_dir is not None:
        root_p = Path(root_dir)
        root_dir_name = root_p.name
        try:
            rel_path = path_obj.relative_to(root_p).as_posix()
        except ValueError:
            rel_path = filename

    # L1: Custom filename pre-processing & subgroup extraction
    cleaned_stem = _apply_custom_rules(stem, rules, "filename")
    subgroup, rest_stem = extract_leading_subgroup(cleaned_stem)

    # Check if filename is anime-like (subgroup present, CJK characters, or bracketed tags)
    is_anime_like = bool(
        subgroup
        or CJK_RE.search(cleaned_stem)
        or CJK_RE.search(root_dir_name)
        or ("[" in cleaned_stem and "]" in cleaned_stem)
        or ("【" in cleaned_stem and "】" in cleaned_stem)
    )

    title = ""
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    episode_end: int | None = None
    episode_raw: str | None = None
    is_special_decimal = False
    parser_used: Literal["anitopy", "guessit", "regex"] = "anitopy"

    # L2: Primary parser dispatch
    if is_anime_like:
        # Normalize 【】 -> [] on temporary string for anitopy only when subgroup was extracted
        anitopy_input = rest_stem if subgroup else cleaned_stem
        if subgroup:
            anitopy_input = f"[{subgroup}] {rest_stem}"
        ani = anitopy.parse(f"{anitopy_input}{path_obj.suffix}") or {}

        if not subgroup and isinstance(ani.get("release_group"), str):
            rg = ani["release_group"].strip()
            # Ensure we didn't steal a bracketed title like 【我推的孩子】
            if rg and not NON_SUBGROUP_TAG_RE.match(rg) and cleaned_stem.startswith(f"[{rg}]"):
                _, check_rest = extract_leading_subgroup(cleaned_stem)
                if check_rest != cleaned_stem:
                    subgroup = rg

        raw_title = ani.get("anime_title")
        if isinstance(raw_title, str):
            title = raw_title.strip()

        season = _coerce_int(ani.get("anime_season"))
        year = _coerce_int(ani.get("anime_year"))

        ep_val = ani.get("episode_number")
        if isinstance(ep_val, list) and ep_val:
            ep_str = str(ep_val[0])
            episode_raw = ep_str
            if "." in ep_str:
                is_special_decimal = True
                episode = int(float(ep_str))
            else:
                episode = _coerce_int(ep_str)
            if len(ep_val) > 1:
                episode_end = _coerce_int(ep_val[-1])
        elif ep_val is not None:
            ep_str = str(ep_val).strip()
            episode_raw = ep_str
            if "." in ep_str:
                is_special_decimal = True
                episode = int(float(ep_str))
            else:
                episode = _coerce_int(ep_str)

        # Guard against anitopy misreading a trailing sequel digit as episode_number
        # when the real episode is explicitly bracketed (e.g. "KonoSuba 2 [03][Ma10p_1080p]"
        # or "Steins;Gate 0 [03]" where anitopy returns ep='2'/'0' and ep_alt='03').
        bracket_match = _extract_bracketed_episode(rest_stem)
        if bracket_match is not None:
            b_pos, b_ep_raw, b_ep_end = bracket_match
            b_prefix = rest_stem[:b_pos].strip()
            if b_prefix and not EXPLICIT_EP_BEFORE_BRACKET_RE.search(b_prefix):
                b_decimal = "." in b_ep_raw
                b_ep_num = int(float(b_ep_raw)) if b_decimal else _coerce_int(b_ep_raw)
                b_ep_end_num = _coerce_int(b_ep_end) if b_ep_end else None
                if ani.get("episode_number_alt") is not None or episode is None or episode != b_ep_num:
                    episode = b_ep_num
                    episode_end = b_ep_end_num
                    episode_raw = b_ep_raw
                    is_special_decimal = b_decimal
                if season is None:
                    seq_s, cleaned_prefix = _infer_sequel_season(b_prefix)
                    if seq_s is not None:
                        season = seq_s
                        if not title or title == b_prefix:
                            title = cleaned_prefix
    else:
        parser_used = "guessit"
        g = guessit(filename)
        if isinstance(g.get("title"), str):
            title = g["title"].strip()
        year = _coerce_int(g.get("year"))
        season = _coerce_int(g.get("season"))
        ep_val = g.get("episode")
        if isinstance(ep_val, list) and ep_val:
            episode = _coerce_int(ep_val[0])
            episode_raw = str(ep_val[0])
            if len(ep_val) > 1:
                episode_end = _coerce_int(ep_val[-1])
        elif ep_val is not None:
            episode = _coerce_int(ep_val)
            episode_raw = str(ep_val)

    # Detect explicit OVA/OAD/Special episode markers (e.g. [OVA01], [OVA 02], [OAD01], [OVA])
    # which must always map to Season 0 (Specials) instead of colliding with Season 1/2 episodes.
    is_explicit_special = False
    sp_ep_m = SPECIAL_PREFIX_EP_RE.search(rest_stem)
    if sp_ep_m:
        is_explicit_special = True
        sp_ep_raw = sp_ep_m.group("ep")
        if "." in sp_ep_raw:
            is_special_decimal = True
            episode = int(float(sp_ep_raw))
        else:
            episode = int(sp_ep_raw)
        episode_raw = sp_ep_raw
        episode_end = None
        season = 0
    elif STANDALONE_OVA_TAG_RE.search(rest_stem):
        is_explicit_special = True
        season = 0
        if episode is None:
            episode = 1
            episode_raw = "01"

    # Enhanced regex fallback for episode / season when primary parser misses
    fb_season, fb_ep, fb_ep_end, fb_ep_raw, fb_decimal = _parse_episode_fallback(rest_stem)
    if season is None and fb_season is not None:
        season = fb_season
    if episode is None and fb_ep is not None:
        episode = fb_ep
        episode_end = fb_ep_end
        episode_raw = fb_ep_raw
        is_special_decimal = fb_decimal
        if not title:
            parser_used = "regex"

    # Also check season directly in filename or sequel title tail if still missing
    if season is None:
        season = _infer_season_from_text(rest_stem)
    if season is None and is_anime_like and episode is not None and title:
        seq_s, cleaned_title = _infer_sequel_season(title)
        if seq_s is not None:
            season = seq_s
            title = cleaned_title

    # L3: Context fusion from intermediate subfolders (deepest first) and root directory
    if season is None:
        rel_dir_parts = list(Path(rel_path).parts[:-1]) if root_dir is not None else []
        for dir_part in reversed(rel_dir_parts):
            season = _infer_season_from_folder(dir_part, is_subfolder=True)
            if season is not None:
                break
        if season is None and parent_dir_name and parent_dir_name != root_dir_name:
            season = _infer_season_from_folder(parent_dir_name, is_subfolder=True)
        if season is None and root_dir_name:
            season = _infer_season_from_folder(root_dir_name, is_subfolder=False)

    if is_explicit_special:
        season = 0

    # Preserve bracketed title like 【我推的孩子】 when anitopy strips or misses it
    title_source = rest_stem if subgroup else cleaned_stem
    lead_match = LEADING_BRACKET_RE.match(title_source)
    if lead_match and lead_match.group("cn"):
        cn_title = f"【{lead_match.group('cn')}】"
        if not title or title == lead_match.group("cn") or EPISODE_ONLY_TITLE_RE.match(title):
            title = cn_title

    if not title or EPISODE_ONLY_TITLE_RE.match(title):
        if root_dir_name and not _infer_season_from_text(root_dir_name):
            title = _clean_title_from_folder(root_dir_name)
        elif parent_dir_name and _infer_season_from_text(parent_dir_name) is None:
            title = _clean_title_from_folder(parent_dir_name)
        elif root_dir_name:
            title = _clean_title_from_folder(root_dir_name)

    if year is None:
        year = _extract_year_from_text(cleaned_stem) or _extract_year_from_text(root_dir_name)

    # Custom post-rules on subgroup and title
    if subgroup:
        subgroup = _apply_custom_rules(subgroup, rules, "subgroup").strip()
    if title:
        title = _apply_custom_rules(title, rules, "title").strip()

    # Infer media_type
    has_tv_signals = (
        sibling_video_count > 1
        or episode is not None
        or season is not None
        or (parent_dir_name and _infer_season_from_text(parent_dir_name) is not None)
    )
    media_type: Literal["tv", "movie"] = "tv" if has_tv_signals else "movie"

    if media_type == "tv":
        if is_special_decimal:
            # Decimal episodes (e.g. 12.5, 14.5(OVA)) are always Specials (Season 0) in Jellyfin/TMDB
            season = 0
        elif season is None:
            season = 1

    has_ova_tag = bool(is_explicit_special or PAREN_OVA_HINT_RE.search(rest_stem))

    return ParsedMediaItem(
        path=str(path_obj),
        rel_path=rel_path,
        filename=filename,
        media_type=media_type,
        title=title,
        subgroup=subgroup,
        year=year,
        season=season,
        episode=episode,
        episode_end=episode_end,
        episode_raw=episode_raw,
        is_special_decimal=is_special_decimal,
        has_ova_tag=has_ova_tag,
        parser_used=parser_used,
    )
