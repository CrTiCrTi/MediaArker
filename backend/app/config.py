from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

SECRET_MASK = "********"

DEFAULT_EXCLUDE_FOLDER_REGEX = (
    r"(?i)^(CDs?|Scans?|Fonts?|Menus?|Extras?|Bonus|SPs?|"
    r"NCOP.*|NCED.*|PV.*|CM.*|Trailers?|Booklets?|OST|BDMV)$"
)


class NetworkConfig(BaseModel):
    proxy: str = ""
    timeout: int = Field(default=15, ge=1, le=300)


class MetadataConfig(BaseModel):
    tmdb_api_key: str = ""
    bangumi_token: str = ""
    preferred_language: str = "zh-CN"
    language_fallback: list[str] = Field(
        default_factory=lambda: ["zh-CN", "zh-TW", "ja", "en"]
    )
    anime_source_priority: list[Literal["tmdb", "bangumi"]] = Field(
        default_factory=lambda: ["tmdb", "bangumi"]
    )
    cache_ttl_days: int = Field(default=7, ge=0, le=365)


class PathPreset(BaseModel):
    name: str
    path: str
    role: Literal["source", "target"] = "source"


class PathsConfig(BaseModel):
    presets: list[PathPreset] = Field(default_factory=list)


class RenameProfile(BaseModel):
    label: str = "默认预设"
    tv_folder_template: str = "{title} ({year})"
    season_folder_template: str = "Season {season}"
    specials_folder_name: str = "Specials"
    episode_filename_template: str = "[{subgroup}] {title} S{season:02d}E{episode:02d}"
    movie_folder_template: str = "{title} ({year})"
    movie_filename_template: str = "{title} ({year})"


class CustomRegexRule(BaseModel):
    name: str
    scope: Literal["subgroup", "title", "filename"] = "filename"
    pattern: str
    replacement: str = ""
    enabled: bool = True


def default_rename_profiles() -> dict[str, RenameProfile]:
    return {
        "default": RenameProfile(
            label="标准无集标题（默认）",
            tv_folder_template="{title} ({year})",
            season_folder_template="Season {season}",
            specials_folder_name="Specials",
            episode_filename_template="[{subgroup}] {title} S{season:02d}E{episode:02d}",
            movie_folder_template="{title} ({year})",
            movie_filename_template="{title} ({year})",
        ),
        "with_ep_title": RenameProfile(
            label="带单集标题",
            tv_folder_template="{title} ({year})",
            season_folder_template="Season {season}",
            specials_folder_name="Specials",
            episode_filename_template=(
                "[{subgroup}] {title} S{season:02d}E{episode:02d} - {episode_title}"
            ),
            movie_folder_template="{title} ({year})",
            movie_filename_template="{title} ({year})",
        ),
    }


class RenamerConfig(BaseModel):
    active_profile: str = "default"
    profiles: dict[str, RenameProfile] = Field(default_factory=default_rename_profiles)
    normalize_brackets: bool = True
    max_filename_bytes: int = Field(default=220, ge=64, le=250)
    forbidden_char_mode: Literal["unicode", "space", "remove"] = "unicode"
    exclude_folder_regex: str = DEFAULT_EXCLUDE_FOLDER_REGEX
    custom_regex_rules: list[CustomRegexRule] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _compat_flat_prd_templates(cls, data: Any) -> Any:
        """Accept PRD flat template keys by folding them into the default profile."""
        if not isinstance(data, dict):
            return data
        flat_keys = (
            "tv_folder_template",
            "season_folder_template",
            "specials_folder_name",
            "episode_filename_template",
            "movie_folder_template",
            "movie_filename_template",
        )
        present = {k: data[k] for k in flat_keys if k in data}
        if not present:
            return data
        copied = copy.deepcopy(data)
        for k in present:
            copied.pop(k, None)
        profiles = copied.setdefault("profiles", {})
        default_prof = profiles.setdefault("default", {})
        for k, v in present.items():
            default_prof.setdefault(k, v)
        return copied

    def get_profile(self, profile_name: str | None = None) -> RenameProfile:
        key = profile_name or self.active_profile
        if key in self.profiles:
            return self.profiles[key]
        if "default" in self.profiles:
            return self.profiles["default"]
        return next(iter(self.profiles.values()), RenameProfile())


class SubtitleConfig(BaseModel):
    simplified_suffix: str = ".zh-Hans"
    traditional_suffix: str = ".zh-Hant"
    add_default_to_simplified: bool = False
    convert_to_utf8: bool = True
    keep_languages: list[str] = Field(
        default_factory=lambda: ["zh-Hans", "zh-Hant"]
    )
    keep_undo_backups_batches: int = Field(default=30, ge=0, le=500)


class MigrationConfig(BaseModel):
    verify_mode: Literal["size", "fast_hash", "full_hash"] = "size"
    merge_existing_show_folder: bool = True
    clean_empty_source_dirs: bool = True
    ignore_junk_when_cleaning: list[str] = Field(
        default_factory=lambda: [".DS_Store", "Thumbs.db", "desktop.ini"]
    )

    @model_validator(mode="before")
    @classmethod
    def _compat_verify_checksum(cls, data: Any) -> Any:
        if isinstance(data, dict) and "verify_checksum" in data and "verify_mode" not in data:
            copied = dict(data)
            verify_checksum = copied.pop("verify_checksum")
            copied["verify_mode"] = "full_hash" if verify_checksum else "size"
            return copied
        return data


class JellyfinConfig(BaseModel):
    enabled: bool = False
    url: str = ""
    api_key: str = ""
    auto_refresh_after_job: bool = True


class AppConfig(BaseModel):
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    renamer: RenamerConfig = Field(default_factory=RenamerConfig)
    subtitle: SubtitleConfig = Field(default_factory=SubtitleConfig)
    migration: MigrationConfig = Field(default_factory=MigrationConfig)
    jellyfin: JellyfinConfig = Field(default_factory=JellyfinConfig)

    def masked(self) -> AppConfig:
        """Return a copy with sensitive API keys masked for API responses."""
        cloned = self.model_copy(deep=True)
        if cloned.metadata.tmdb_api_key:
            cloned.metadata.tmdb_api_key = SECRET_MASK
        if cloned.metadata.bangumi_token:
            cloned.metadata.bangumi_token = SECRET_MASK
        if cloned.jellyfin.api_key:
            cloned.jellyfin.api_key = SECRET_MASK
        return cloned


def resolve_config_dir() -> Path:
    env_dir = os.environ.get("MEDIAARKER_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    # Default to <repo_root>/config when running from backend/
    backend_dir = Path(__file__).resolve().parents[1]
    repo_root = backend_dir.parent
    return repo_root / "config"


class ConfigManager:
    """Thread-safe YAML configuration manager with automatic default hydration."""

    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = (config_dir or resolve_config_dir()).resolve()
        self.config_path = self.config_dir / "config.yaml"
        self._config: AppConfig | None = None

    def load(self) -> AppConfig:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            cfg = AppConfig()
            self.save(cfg)
            return cfg

        raw_text = self.config_path.read_text(encoding="utf-8")
        raw_data = yaml.safe_load(raw_text) or {}
        cfg = AppConfig.model_validate(raw_data)
        self._config = cfg
        return cfg

    def get(self) -> AppConfig:
        if self._config is None:
            return self.load()
        return self._config

    def save(self, config: AppConfig) -> AppConfig:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        payload = config.model_dump(mode="json")
        yaml_text = yaml.safe_dump(
            payload,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
        tmp_path = self.config_path.with_suffix(".yaml.tmp")
        tmp_path.write_text(yaml_text, encoding="utf-8")
        os.replace(tmp_path, self.config_path)
        self._config = config
        return config

    def update(self, incoming: AppConfig) -> AppConfig:
        """Persist updated config while preserving secrets when masked placeholder is sent."""
        current = self.get()
        merged = incoming.model_copy(deep=True)
        if merged.metadata.tmdb_api_key == SECRET_MASK:
            merged.metadata.tmdb_api_key = current.metadata.tmdb_api_key
        if merged.metadata.bangumi_token == SECRET_MASK:
            merged.metadata.bangumi_token = current.metadata.bangumi_token
        if merged.jellyfin.api_key == SECRET_MASK:
            merged.jellyfin.api_key = current.jellyfin.api_key
        return self.save(merged)
