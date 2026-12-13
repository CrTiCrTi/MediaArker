export interface NetworkConfig {
  proxy: string
  timeout: number
}

export interface MetadataConfig {
  tmdb_api_key: string
  bangumi_token: string
  preferred_language: string
  language_fallback: string[]
  anime_source_priority: ('tmdb' | 'bangumi')[]
  cache_ttl_days: number
}

export interface PathPreset {
  name: string
  path: string
  role: 'source' | 'target'
}

export interface RenameProfile {
  label: string
  tv_folder_template: string
  season_folder_template: string
  specials_folder_name: string
  episode_filename_template: string
  movie_folder_template: string
  movie_filename_template: string
}

export interface CustomRegexRule {
  name: string
  scope: 'subgroup' | 'title' | 'filename'
  pattern: string
  replacement: string
  enabled: boolean
}

export interface RenamerConfig {
  active_profile: string
  profiles: Record<string, RenameProfile>
  normalize_brackets: boolean
  max_filename_bytes: number
  forbidden_char_mode: 'unicode' | 'space' | 'remove'
  exclude_folder_regex: string
  custom_regex_rules: CustomRegexRule[]
}

export interface SubtitleConfig {
  simplified_suffix: string
  traditional_suffix: string
  add_default_to_simplified: boolean
  convert_to_utf8: boolean
  keep_languages: string[]
  keep_undo_backups_batches: number
}

export interface MigrationConfig {
  verify_mode: 'size' | 'fast_hash' | 'full_hash'
  merge_existing_show_folder: boolean
  clean_empty_source_dirs: boolean
  ignore_junk_when_cleaning: string[]
}

export interface JellyfinConfig {
  enabled: boolean
  url: string
  api_key: string
  auto_refresh_after_job: boolean
}

export interface AppConfig {
  network: NetworkConfig
  metadata: MetadataConfig
  paths: { presets: PathPreset[] }
  renamer: RenamerConfig
  subtitle: SubtitleConfig
  migration: MigrationConfig
  jellyfin: JellyfinConfig
}

export interface FsRootItem {
  name: string
  path: string
}

export interface FsEntryItem {
  name: string
  path: string
  is_dir: boolean
  size: number
  ext: string
}

export interface FsListResponse {
  current_path: string
  parent_path: string | null
  entries: FsEntryItem[]
}

export interface ScannedEntry {
  path: string
  rel_path: string
  name: string
  category: 'MAIN_VIDEO' | 'EXTRA_VIDEO' | 'SUBTITLE' | 'AUDIO_SIDECAR' | 'PROTECTED_DIR' | 'OTHER_ATTACHMENT'
  size: number
  parent_rel: string
  ext: string
}

export interface ScanResult {
  root_dir: string
  entries: ScannedEntry[]
}

export interface ParsedMediaItem {
  path: string
  rel_path: string
  filename: string
  media_type: 'tv' | 'movie'
  title: string
  subgroup: string
  year: number | null
  season: number | null
  episode: number | null
  episode_end: number | null
  episode_raw: string | null
  is_special_decimal: boolean
  has_ova_tag?: boolean
  parser_used: 'anitopy' | 'guessit' | 'regex'
}

export interface SubtitleBinding {
  subtitle_path: string
  subtitle_name: string
  video_path: string | null
  match_method: 'stem' | 'episode' | 'manual' | 'unmatched'
  confidence: number
  is_external: boolean
  is_binary: boolean
  encoding: string
  needs_transcode: boolean
  language: 'zh-Hans' | 'zh-Hant' | 'unknown'
  language_source: 'filename' | 'content' | 'none'
  qualifier: string
  track_title?: string
  ext: string
  size: number
  keep: boolean
  add_default: boolean
  parsed_season: number | null
  parsed_episode: number | null
}

export interface EpisodeInfo {
  season: number
  episode: number
  title: string | null
  air_date: string | null
}

export interface SeasonInfo {
  season: number
  name: string
  alt_names?: string[]
  episode_count: number
  air_date: string | null
}

export interface SearchCandidate {
  source: 'tmdb' | 'bangumi'
  source_id: string
  media_type: 'tv' | 'movie'
  title: string
  original_title: string
  year: number | null
  overview: string | null
  poster_url: string | null
  score: number
}

export interface MediaMetadata {
  source: 'tmdb' | 'bangumi'
  source_id: string
  media_type: 'tv' | 'movie'
  title: string
  original_title: string
  year: number | null
  overview: string | null
  poster_url: string | null
  seasons: number[]
  season_infos?: SeasonInfo[]
  episodes: Record<string, EpisodeInfo>
}

export interface ScanResponse {
  scan: ScanResult
  parsed_videos: ParsedMediaItem[]
  subtitle_bindings: SubtitleBinding[]
  inferred_media_type: 'tv' | 'movie'
  inferred_title: string
  inferred_year: number | null
  search_queries?: string[]
  candidates: SearchCandidate[]
}

export interface EpisodeOverride {
  src_path: string
  season: number | null
  episode: number | null
  subgroup: string | null
  episode_title: string | null
  ignore: boolean
}

export interface OvaAlignItemInput {
  src_path: string
  filename: string
  rel_path: string
  title?: string
  season: number | null
  episode: number | null
  has_ova_tag: boolean
  is_special_decimal: boolean
  episode_raw: string | null
  ignore: boolean
}

export interface OvaAlignSuggestion {
  src_path: string
  season: number
  episode: number | null
  reason: string
  matched_title: string | null
  matched_air_date: string | null
}

export interface OvaAlignResult {
  suggestions: OvaAlignSuggestion[]
  season_suggestions?: OvaAlignSuggestion[]
  detected_seasons?: number[]
  occupied_special_episodes: number[]
}

export interface PlanIssue {
  level: 'error' | 'warning'
  code: string
  message: string
  src_path: string | null
  dst_path: string | null
}

export interface PlanOperation {
  op_id: string
  item_type: 'video' | 'subtitle' | 'protected_dir_file' | 'attachment' | 'dir'
  action: 'rename' | 'rename_dir' | 'copy' | 'transcode_subtitle' | 'safe_move' | 'hardlink' | 'keep'
  src_path: string
  dst_path: string
  src_rel: string
  dst_rel: string
  file_size: number
  truncated: boolean
  needs_transcode: boolean
  original_encoding: string | null
  is_external_subtitle: boolean
  warnings: string[]
  errors: string[]
}

export interface ExecutionPlan {
  plan_id: string
  mode: 'rename' | 'safe_move' | 'copy' | 'hardlink'
  source_root: string
  target_root: string
  summary_title: string
  merged_existing_show: boolean
  target_free_bytes: number | null
  operations: PlanOperation[]
  issues: PlanIssue[]
  can_execute: boolean
  total_files: number
  total_bytes: number
}

export interface TaskBatchSummary {
  batch_id: string
  mode: string
  status: string
  summary_title: string
  total_files: number
  completed_files: number
  total_bytes: number
  processed_bytes: number
  created_at: string
  finished_at: string | null
}

export interface TaskItemRecord {
  id: number
  batch_id: string
  item_type: string
  action: string
  src_path: string
  dst_path: string
  file_size: number
  checksum: string | null
  status: string
  error_message: string | null
  seq_order: number
}

export interface TaskBatchDetail extends TaskBatchSummary {
  items: TaskItemRecord[]
}

export interface UndoConflict {
  item_id: number
  action: string
  current_path: string
  restore_path: string
  reason: string
}

export interface UndoPreview {
  batch_id: string
  status: string
  mode: string
  involves_cross_disk_move: boolean
  can_undo: boolean
  items_to_restore: number
  conflicts: UndoConflict[]
}

export interface LiveJobState {
  batch_id: string
  mode: string
  status: string
  summary_title: string
  current_file?: string
  completed_files: number
  total_files: number
  processed_bytes: number
  total_bytes: number
  progress_percent: number
  speed_mbps?: number
  eta_seconds?: number | null
  errors?: string[]
  warnings?: string[]
  jellyfin_notice?: { ok: boolean; method: string; message: string } | null
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: {
      ...(options?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(options?.headers || {}),
    },
    ...options,
  })
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`
    try {
      const data = await resp.json()
      if (data?.detail) detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
    } catch {
      // ignore parse failure
    }
    throw new Error(detail)
  }
  return resp.json() as Promise<T>
}

export const api = {
  getSettings: () => request<AppConfig>('/api/v1/settings'),
  updateSettings: (cfg: AppConfig) =>
    request<AppConfig>('/api/v1/settings', { method: 'PUT', body: JSON.stringify(cfg) }),
  testConnection: (payload: {
    target: 'all' | 'tmdb' | 'bangumi' | 'jellyfin'
    proxy?: string
    tmdb_api_key?: string
    bangumi_token?: string
    jellyfin_url?: string
    jellyfin_api_key?: string
  }) =>
    request<{ results: Record<string, { ok: boolean; latency_ms: number; message: string }> }>(
      '/api/v1/settings/test-connection',
      { method: 'POST', body: JSON.stringify(payload) },
    ),

  getFsRoots: () => request<{ roots: FsRootItem[]; presets: PathPreset[] }>('/api/v1/fs/roots'),
  listFs: (path: string) =>
    request<FsListResponse>(`/api/v1/fs/list?path=${encodeURIComponent(path)}`),

  scanWorkspace: (root_dir: string, auto_match_metadata = true) =>
    request<ScanResponse>('/api/v1/workspace/scan', {
      method: 'POST',
      body: JSON.stringify({ root_dir, auto_match_metadata }),
    }),

  searchMetadata: (params: {
    query: string
    media_type: 'tv' | 'movie'
    source: 'tmdb' | 'bangumi' | 'auto'
    year?: number | null
    force_refresh?: boolean
  }) => {
    const qs = new URLSearchParams({
      query: params.query,
      media_type: params.media_type,
      source: params.source,
    })
    if (params.year) qs.set('year', String(params.year))
    if (params.force_refresh) qs.set('force_refresh', 'true')
    return request<SearchCandidate[]>(`/api/v1/metadata/search?${qs.toString()}`)
  },

  getMetadataDetail: (params: {
    source: 'tmdb' | 'bangumi'
    source_id: string
    media_type: 'tv' | 'movie'
    seasons?: number[]
    force_refresh?: boolean
  }) => {
    const qs = new URLSearchParams({
      source: params.source,
      source_id: params.source_id,
      media_type: params.media_type,
    })
    if (params.seasons?.length) qs.set('seasons', params.seasons.join(','))
    if (params.force_refresh) qs.set('force_refresh', 'true')
    return request<MediaMetadata>(`/api/v1/metadata/detail?${qs.toString()}`)
  },

  importSubtitles: (root_dir: string, source_path: string, episode_offset = 0) =>
    request<{ resolved_dir: string; bindings: SubtitleBinding[] }>('/api/v1/subtitle/import', {
      method: 'POST',
      body: JSON.stringify({ root_dir, source_path, episode_offset }),
    }),

  uploadSubtitleArchive: (root_dir: string, file: File, episode_offset = 0) => {
    const fd = new FormData()
    fd.append('root_dir', root_dir)
    fd.append('episode_offset', String(episode_offset))
    fd.append('file', file)
    return request<{ resolved_dir: string; bindings: SubtitleBinding[] }>('/api/v1/subtitle/upload', {
      method: 'POST',
      body: fd,
    })
  },

  alignOva: (payload: {
    root_dir: string
    metadata: MediaMetadata
    mode: 'rename' | 'safe_move' | 'copy' | 'hardlink'
    target_base_dir?: string | null
    profile_name?: string | null
    rename_root_folder?: boolean
    auto_detect_season?: boolean
    items: OvaAlignItemInput[]
  }) =>
    request<OvaAlignResult>('/api/v1/workspace/align-ova', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  previewArchiveMove: (payload: {
    source_dir: string
    target_base_dir: string
    merge_existing?: boolean
  }) =>
    request<ExecutionPlan>('/api/v1/archive/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  previewWorkspace: (payload: {
    root_dir: string
    metadata: MediaMetadata
    mode: 'rename' | 'safe_move' | 'copy' | 'hardlink'
    target_base_dir?: string | null
    profile_name?: string | null
    rename_root_folder?: boolean
    keep_in_current_folder?: boolean
    season_override?: number | null
    episode_offset?: number
    item_overrides?: EpisodeOverride[]
    subtitle_bindings?: SubtitleBinding[] | null
    extra_video_actions?: Record<string, 'ignore' | 'extras' | 'specials'> | null
    protected_dir_actions?: Record<string, 'keep' | 'extras' | 'skip'> | null
    attachment_actions?: Record<string, 'keep' | 'extras' | 'skip'> | null
  }) =>
    request<ExecutionPlan>('/api/v1/workspace/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  executeJob: (plan: ExecutionPlan, async_mode = true) =>
    request<{ batch_id: string; status: string; completed_files: number; total_files: number; errors: string[]; warnings?: string[] }>(
      '/api/v1/jobs/execute',
      { method: 'POST', body: JSON.stringify({ plan, async_mode }) },
    ),

  listJobs: () => request<TaskBatchSummary[]>('/api/v1/jobs'),
  getJobDetail: (batch_id: string) => request<TaskBatchDetail>(`/api/v1/jobs/${batch_id}`),
  cancelJob: (batch_id: string) =>
    request<{ batch_id: string; status: string }>(`/api/v1/jobs/${batch_id}/cancel`, { method: 'POST' }),
  retryJob: (batch_id: string, async_mode = true) =>
    request<{ batch_id: string; status: string }>(
      `/api/v1/jobs/${batch_id}/retry?async_mode=${async_mode}`,
      { method: 'POST' },
    ),

  listHistory: () => request<TaskBatchSummary[]>('/api/v1/history'),
  previewUndo: (batch_id: string) =>
    request<UndoPreview>(`/api/v1/history/${batch_id}/undo-preview`, { method: 'POST' }),
  executeUndo: (batch_id: string) =>
    request<{ batch_id: string; status: string; restored_items: number; errors: string[] }>(
      `/api/v1/history/${batch_id}/undo`,
      { method: 'POST' },
    ),
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '-'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let val = bytes / 1024
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx++
  }
  return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[idx]}`
}

export function metadataSourceUrl(
  source: 'tmdb' | 'bangumi',
  sourceId: string | null | undefined,
  mediaType: 'tv' | 'movie' = 'tv',
): string | null {
  const id = (sourceId || '').trim()
  if (!id || id === 'manual') return null
  if (source === 'tmdb') {
    const seg = mediaType === 'movie' ? 'movie' : 'tv'
    return `https://www.themoviedb.org/${seg}/${encodeURIComponent(id)}`
  }
  if (source === 'bangumi') {
    return `https://bgm.tv/subject/${encodeURIComponent(id)}`
  }
  return null
}
