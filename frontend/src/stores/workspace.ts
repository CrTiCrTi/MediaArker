import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  api,
  type EpisodeOverride,
  type ExecutionPlan,
  type MediaMetadata,
  type ParsedMediaItem,
  type ScanResult,
  type SearchCandidate,
  type SubtitleBinding,
} from '../api/client'

export const useWorkspaceStore = defineStore('workspace', () => {
  const step = ref<1 | 2 | 3 | 4>(1)
  const sourceDir = ref('')
  const mode = ref<'rename' | 'safe_move' | 'copy' | 'hardlink'>('rename')
  const targetBaseDir = ref('')
  const renameRootFolder = ref(true)
  const keepInCurrentFolder = ref(false)
  const profileName = ref('default')

  const scanning = ref(false)
  const previewing = ref(false)
  const executing = ref(false)
  const error = ref<string | null>(null)

  const scanResult = ref<ScanResult | null>(null)
  const parsedVideos = ref<ParsedMediaItem[]>([])
  const subtitleBindings = ref<SubtitleBinding[]>([])
  const searchQueries = ref<string[]>([])
  const candidates = ref<SearchCandidate[]>([])
  const metadata = ref<MediaMetadata | null>(null)

  const seasonOverride = ref<number | null>(null)
  const episodeOffset = ref<number>(0)
  const itemOverrides = ref<Record<string, EpisodeOverride>>({})
  const extraVideoActions = ref<Record<string, 'ignore' | 'extras' | 'specials'>>({})
  const protectedDirActions = ref<Record<string, 'keep' | 'extras' | 'skip'>>({})
  const attachmentActions = ref<Record<string, 'keep' | 'extras' | 'skip'>>({})
  const plan = ref<ExecutionPlan | null>(null)

  async function runScan(autoMatch = true) {
    if (!sourceDir.value.trim()) {
      error.value = '请先输入或选择待整理的源目录'
      return false
    }
    scanning.value = true
    error.value = null
    plan.value = null
    try {
      const res = await api.scanWorkspace(sourceDir.value.trim(), autoMatch)
      scanResult.value = res.scan
      parsedVideos.value = res.parsed_videos
      subtitleBindings.value = res.subtitle_bindings
      searchQueries.value = res.search_queries ?? []
      candidates.value = res.candidates
      seasonOverride.value = null
      episodeOffset.value = 0

      // Build editable override table
      const ov: Record<string, EpisodeOverride> = {}
      for (const pv of res.parsed_videos) {
        ov[pv.path] = {
          src_path: pv.path,
          season: pv.season,
          episode: pv.episode,
          subgroup: pv.subgroup,
          episode_title: null,
          ignore: false,
        }
      }
      itemOverrides.value = ov

      const evMap: Record<string, 'ignore' | 'extras' | 'specials'> = {}
      const pdirMap: Record<string, 'keep' | 'extras' | 'skip'> = {}
      const attMap: Record<string, 'keep' | 'extras' | 'skip'> = {}
      const videoExtraDirRe = /^(sps?|bonus|menus?|ncop.*|nced.*|pv.*|cm.*|trailers?)$/i
      const junkRe = /^(\.ds_store|thumbs\.db|desktop\.ini)$/i
      for (const entry of res.scan.entries) {
        if (entry.category === 'EXTRA_VIDEO') {
          evMap[entry.path] = 'ignore'
        } else if (entry.category === 'PROTECTED_DIR') {
          pdirMap[entry.path] = videoExtraDirRe.test(entry.name) ? 'extras' : 'keep'
        } else if (entry.category === 'OTHER_ATTACHMENT') {
          attMap[entry.path] = junkRe.test(entry.name) ? 'skip' : 'keep'
        }
      }
      extraVideoActions.value = evMap
      protectedDirActions.value = pdirMap
      attachmentActions.value = attMap

      // Initialize metadata from top candidate or inferred title
      if (res.candidates.length > 0) {
        await selectCandidate(res.candidates[0])
      } else {
        metadata.value = {
          source: 'tmdb',
          source_id: 'manual',
          media_type: res.inferred_media_type,
          title: res.inferred_title || '未命名作品',
          original_title: res.inferred_title || '',
          year: res.inferred_year,
          overview: null,
          poster_url: null,
          seasons: [1],
          episodes: {},
        }
      }

      step.value = 2
      return true
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
      return false
    } finally {
      scanning.value = false
    }
  }

  async function selectCandidate(cand: SearchCandidate) {
    error.value = null
    try {
      const seasonsSet = new Set<number>()
      for (const pv of parsedVideos.value) {
        if (pv.season !== null) seasonsSet.add(pv.season)
      }
      if (seasonsSet.size === 0) seasonsSet.add(1)
      metadata.value = await api.getMetadataDetail({
        source: cand.source,
        source_id: cand.source_id,
        media_type: cand.media_type,
        seasons: Array.from(seasonsSet),
      })
    } catch {
      // Fallback to candidate summary if detail call fails (e.g. offline)
      metadata.value = {
        source: cand.source,
        source_id: cand.source_id,
        media_type: cand.media_type,
        title: cand.title,
        original_title: cand.original_title,
        year: cand.year,
        overview: cand.overview,
        poster_url: cand.poster_url,
        seasons: [1],
        episodes: {},
      }
    }
  }

  async function runPreview() {
    if (!metadata.value) {
      error.value = '请先锁定元数据标题'
      return false
    }
    previewing.value = true
    error.value = null
    try {
      const overridesList = Object.values(itemOverrides.value).map((o) => {
        const effSeason = seasonOverride.value !== null ? seasonOverride.value : o.season
        const applyOffset = effSeason !== 0
        return {
          ...o,
          season: effSeason,
          episode: o.episode !== null ? o.episode + (applyOffset ? episodeOffset.value : 0) : null,
        }
      })
      plan.value = await api.previewWorkspace({
        root_dir: sourceDir.value.trim(),
        metadata: metadata.value,
        mode: mode.value,
        target_base_dir: mode.value === 'rename' ? null : targetBaseDir.value.trim() || null,
        profile_name: profileName.value,
        rename_root_folder: renameRootFolder.value,
        keep_in_current_folder: keepInCurrentFolder.value,
        season_override: null,
        episode_offset: 0,
        item_overrides: overridesList,
        subtitle_bindings: subtitleBindings.value,
        extra_video_actions: extraVideoActions.value,
        protected_dir_actions: protectedDirActions.value,
        attachment_actions: attachmentActions.value,
      })
      step.value = 4
      return true
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
      return false
    } finally {
      previewing.value = false
    }
  }

  function applyBulkSeason(season: number) {
    seasonOverride.value = null
    const specialPaths = new Set(
      parsedVideos.value.filter((pv) => pv.is_special_decimal).map((pv) => pv.path),
    )
    for (const key of Object.keys(itemOverrides.value)) {
      if (season > 0 && specialPaths.has(key)) {
        continue
      }
      itemOverrides.value[key].season = season
    }
  }

  function keepSimplifiedOnly() {
    for (const sb of subtitleBindings.value) {
      sb.keep = sb.language === 'zh-Hans' || sb.language === 'unknown'
    }
  }

  function appendSubtitles(incoming: SubtitleBinding[]) {
    subtitleBindings.value = [...subtitleBindings.value, ...incoming]
  }

  return {
    step,
    sourceDir,
    mode,
    targetBaseDir,
    renameRootFolder,
    keepInCurrentFolder,
    profileName,
    scanning,
    previewing,
    executing,
    error,
    scanResult,
    parsedVideos,
    subtitleBindings,
    searchQueries,
    candidates,
    metadata,
    seasonOverride,
    episodeOffset,
    itemOverrides,
    extraVideoActions,
    protectedDirActions,
    attachmentActions,
    plan,
    runScan,
    selectCandidate,
    runPreview,
    applyBulkSeason,
    keepSimplifiedOnly,
    appendSubtitles,
  }
})
