<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ExternalLink,
  FolderOpen,
  Layers,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Subtitles,
  Upload,
  XCircle,
} from 'lucide-vue-next'
import { api, formatBytes, metadataSourceUrl, type EpisodeInfo } from '../api/client'
import DirBrowserModal from '../components/DirBrowserModal.vue'
import MetadataSearchModal from '../components/MetadataSearchModal.vue'
import { useJobsStore } from '../stores/jobs'
import { useSettingsStore } from '../stores/settings'
import { useWorkspaceStore } from '../stores/workspace'

const emit = defineEmits<{ navigate: [tab: 'workspace' | 'jobs' | 'history' | 'settings'] }>()

const ws = useWorkspaceStore()
const settingsStore = useSettingsStore()
const jobsStore = useJobsStore()

const browseMode = ref<'source' | 'target' | 'sub' | null>(null)
const showMetaSearch = ref(false)
const bulkSeasonInput = ref<number>(1)
const extSubPath = ref('')
const extSubOffset = ref<number>(0)
const subNotice = ref<string | null>(null)
const execNotice = ref<string | null>(null)

const sourcePresets = computed(
  () => settingsStore.config?.paths.presets.filter((p) => p.role === 'source') ?? [],
)
const targetPresets = computed(
  () => settingsStore.config?.paths.presets.filter((p) => p.role === 'target') ?? [],
)
const profiles = computed(() => settingsStore.config?.renamer.profiles ?? {})
const protectedDirs = computed(
  () => ws.scanResult?.entries.filter((e) => e.category === 'PROTECTED_DIR') ?? [],
)
const extraVideos = computed(
  () => ws.scanResult?.entries.filter((e) => e.category === 'EXTRA_VIDEO') ?? [],
)
const attachments = computed(
  () => ws.scanResult?.entries.filter((e) => e.category === 'OTHER_ATTACHMENT') ?? [],
)
const audioSidecars = computed(
  () => ws.scanResult?.entries.filter((e) => e.category === 'AUDIO_SIDECAR') ?? [],
)
const planErrors = computed(
  () => ws.plan?.issues.filter((i) => i.level === 'error') ?? [],
)
const planWarnings = computed(
  () => ws.plan?.issues.filter((i) => i.level === 'warning') ?? [],
)

const tmdbSpecialsList = computed<EpisodeInfo[]>(() => {
  const eps = ws.metadata?.episodes
  if (!eps) return []
  return Object.values(eps)
    .filter((e) => e.season === 0)
    .sort((a, b) => a.episode - b.episode)
})

const tmdbRegularSeasons = computed(() =>
  (ws.metadata?.season_infos ?? []).filter((s) => s.season > 0),
)

const hasAnyOvaOrSpecial = computed(() =>
  ws.parsedVideos.some(
    (pv) =>
      pv.has_ova_tag ||
      pv.is_special_decimal ||
      ws.itemOverrides[pv.path]?.season === 0,
  ),
)

function formatEpRanges(nums: number[]): string {
  if (!nums.length) return ''
  const sorted = Array.from(new Set(nums)).sort((a, b) => a - b)
  const parts: string[] = []
  let start = sorted[0]
  let prev = sorted[0]
  for (let i = 1; i < sorted.length; i++) {
    const n = sorted[i]
    if (n === prev + 1) {
      prev = n
    } else {
      parts.push(start === prev ? `${start}` : `${start}-${prev}`)
      start = prev = n
    }
  }
  parts.push(start === prev ? `${start}` : `${start}-${prev}`)
  return parts.join('、')
}

function getEffectiveSeason(path: string): number | null {
  const ov = ws.itemOverrides[path]
  if (!ov) return null
  return ov.season
}

function getEffectiveEpisode(path: string): number | null {
  const ov = ws.itemOverrides[path]
  if (!ov || ov.episode === null) return null
  const s = ov.season
  return ov.episode + (s === 0 ? 0 : ws.episodeOffset)
}

function getMatchedEpisode(path: string): EpisodeInfo | null {
  const eps = ws.metadata?.episodes
  if (!eps) return null
  const s = getEffectiveSeason(path)
  const ep = getEffectiveEpisode(path)
  if (s === null || ep === null) return null
  return eps[`${s}:${ep}`] ?? null
}

function getSeasonTmdbMaxEp(season: number | null): number {
  if (season === null || season <= 0 || !ws.metadata?.episodes) return 0
  let max = 0
  for (const e of Object.values(ws.metadata.episodes)) {
    if (e.season === season && e.episode > max) max = e.episode
  }
  return max
}

interface SeasonCompletenessReport {
  season: number
  localCount: number
  expectedCount: number | null
  missing: number[]
  extraOverTmdb: number[]
  source: 'tmdb' | 'continuity'
}

const seasonCompleteness = computed<SeasonCompletenessReport[]>(() => {
  if (!ws.metadata || ws.metadata.media_type !== 'tv') return []
  const todayIso = new Date().toISOString().slice(0, 10)
  const localBySeason = new Map<number, Set<number>>()

  for (const pv of ws.parsedVideos) {
    const ov = ws.itemOverrides[pv.path]
    if (ov?.ignore) continue
    const s = getEffectiveSeason(pv.path)
    const ep = getEffectiveEpisode(pv.path)
    if (s === null || s <= 0 || ep === null || ep <= 0) continue
    if (!localBySeason.has(s)) localBySeason.set(s, new Set())
    localBySeason.get(s)!.add(ep)
    if (pv.episode_end && pv.episode_end > (pv.episode ?? 0)) {
      const span = pv.episode_end - (pv.episode ?? 0)
      for (let k = 1; k <= span; k++) {
        localBySeason.get(s)!.add(ep + k)
      }
    }
  }

  const reports: SeasonCompletenessReport[] = []
  const seasons = Array.from(localBySeason.keys()).sort((a, b) => a - b)

  for (const s of seasons) {
    const localSet = localBySeason.get(s)!
    const tmdbSeasonEps = Object.values(ws.metadata.episodes || {}).filter(
      (e) => e.season === s && e.episode > 0,
    )
    if (tmdbSeasonEps.length > 0) {
      // Only count episodes that have already aired (or have unknown air_date)
      const airedEps = tmdbSeasonEps.filter(
        (e) => !e.air_date || e.air_date.slice(0, 10) <= todayIso,
      )
      const expectedSet = new Set(airedEps.map((e) => e.episode))
      const missing = Array.from(expectedSet)
        .filter((n) => !localSet.has(n))
        .sort((a, b) => a - b)
      const allTmdbSet = new Set(tmdbSeasonEps.map((e) => e.episode))
      const extraOverTmdb = Array.from(localSet)
        .filter((n) => !allTmdbSet.has(n))
        .sort((a, b) => a - b)
      reports.push({
        season: s,
        localCount: localSet.size,
        expectedCount: expectedSet.size,
        missing,
        extraOverTmdb,
        source: 'tmdb',
      })
    } else {
      const maxEp = Math.max(...Array.from(localSet))
      const missing: number[] = []
      for (let n = 1; n <= maxEp; n++) {
        if (!localSet.has(n)) missing.push(n)
      }
      reports.push({
        season: s,
        localCount: localSet.size,
        expectedCount: null,
        missing,
        extraOverTmdb: [],
        source: 'continuity',
      })
    }
  }
  return reports
})

function onDirSelected(path: string) {
  if (browseMode.value === 'source') ws.sourceDir = path
  else if (browseMode.value === 'target') ws.targetBaseDir = path
  else if (browseMode.value === 'sub') extSubPath.value = path
  browseMode.value = null
}

async function importExtSubtitlePath() {
  if (!extSubPath.value.trim() || !ws.sourceDir.trim()) return
  subNotice.value = null
  try {
    const res = await api.importSubtitles(ws.sourceDir.trim(), extSubPath.value.trim(), extSubOffset.value)
    ws.appendSubtitles(res.bindings)
    subNotice.value = `成功导入并自动匹配 ${res.bindings.length} 条外挂字幕`
    extSubPath.value = ''
  } catch (e) {
    subNotice.value = `导入失败：${e instanceof Error ? e.message : String(e)}`
  }
}

async function onUploadArchive(evt: Event) {
  const input = evt.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || !ws.sourceDir.trim()) return
  subNotice.value = null
  try {
    const res = await api.uploadSubtitleArchive(ws.sourceDir.trim(), file, extSubOffset.value)
    ws.appendSubtitles(res.bindings)
    subNotice.value = `已安全解压 ${file.name}，导入 ${res.bindings.length} 条字幕`
  } catch (e) {
    subNotice.value = `压缩包导入失败：${e instanceof Error ? e.message : String(e)}`
  } finally {
    input.value = ''
  }
}

async function executePlan() {
  if (!ws.plan || !ws.plan.can_execute) return
  ws.executing = true
  execNotice.value = null
  try {
    const isTransfer = ws.plan.mode !== 'rename'
    const res = await api.executeJob(ws.plan, isTransfer)
    await jobsStore.refreshBatches()
    if (isTransfer) {
      execNotice.value = `已提交后台任务（Batch ${res.batch_id.slice(0, 8)}），正在跳转任务中心...`
      emit('navigate', 'jobs')
    } else {
      execNotice.value = `原地重命名完成！共处理 ${res.completed_files} 项（可在“历史与回滚”中一键撤销）。`
      ws.plan = null
    }
  } catch (e) {
    ws.error = e instanceof Error ? e.message : String(e)
  } finally {
    ws.executing = false
  }
}

const allSubsKept = computed(
  () => ws.subtitleBindings.length > 0 && ws.subtitleBindings.every((s) => s.keep),
)
const allSubsDefault = computed(
  () => ws.subtitleBindings.length > 0 && ws.subtitleBindings.every((s) => s.add_default),
)

function setAllSubKeep(val: boolean) {
  for (const sb of ws.subtitleBindings) sb.keep = val
}

function setAllSubDefault(val: boolean) {
  for (const sb of ws.subtitleBindings) sb.add_default = val
}

function setAllSubLanguage(lang: 'zh-Hans' | 'zh-Hant' | 'unknown') {
  for (const sb of ws.subtitleBindings) sb.language = lang
}

function applyCompanionPreset(preset: 'main_only' | 'jellyfin_best' | 'all_extras' | 'keep_all') {
  for (const d of protectedDirs.value) {
    if (preset === 'main_only') {
      ws.protectedDirActions[d.path] = 'skip'
    } else if (preset === 'all_extras') {
      ws.protectedDirActions[d.path] = 'extras'
    } else if (preset === 'keep_all') {
      ws.protectedDirActions[d.path] = 'keep'
    } else {
      if (/^(sps?|bonus|menus?|ncop.*|nced.*|pv.*|cm.*|trailers?)$/i.test(d.name)) {
        ws.protectedDirActions[d.path] = 'extras'
      } else if (/^(cds?|scans?|booklets?|ost|bdmv)$/i.test(d.name)) {
        ws.protectedDirActions[d.path] = 'skip'
      } else {
        ws.protectedDirActions[d.path] = 'keep'
      }
    }
  }
  for (const ev of extraVideos.value) {
    ws.extraVideoActions[ev.path] =
      preset === 'jellyfin_best' || preset === 'all_extras' ? 'extras' : 'ignore'
  }
  for (const a of attachments.value) {
    if (preset === 'keep_all') {
      ws.attachmentActions[a.path] = 'keep'
    } else if (preset === 'all_extras') {
      ws.attachmentActions[a.path] = /^(\.ds_store|thumbs\.db|desktop\.ini)$/i.test(a.name)
        ? 'skip'
        : 'extras'
    } else if (preset === 'main_only') {
      ws.attachmentActions[a.path] = 'skip'
    } else {
      ws.attachmentActions[a.path] = /^(\.ds_store|thumbs\.db|desktop\.ini)$/i.test(a.name)
        ? 'skip'
        : 'keep'
    }
  }
}

function actionLabel(act: string): string {
  const map: Record<string, string> = {
    rename: '重命名',
    rename_dir: '目录随行/改名',
    safe_move: '跨盘安全移动',
    copy: '安全复制',
    hardlink: '硬链接',
    transcode_subtitle: 'UTF-8 转码',
    keep: '保持不变',
  }
  return map[act] || act
}
</script>

<template>
  <div class="space-y-6">
    <!-- Step Progress Header -->
    <div class="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex flex-wrap items-center gap-2">
        <button
          v-for="s in [
            { num: 1, label: '1. 目录与模式' },
            { num: 2, label: '2. 元数据与剧集' },
            { num: 3, label: '3. 字幕对齐' },
            { num: 4, label: '4. Dry Run 预览' },
          ]"
          :key="s.num"
          :disabled="s.num > 1 && !ws.scanResult"
          class="rounded-lg px-3 py-1.5 text-xs font-medium transition disabled:opacity-40"
          :class="
            ws.step === s.num
              ? 'bg-indigo-600 text-white shadow-sm'
              : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
          "
          @click="ws.step = s.num as 1 | 2 | 3 | 4"
        >
          {{ s.label }}
        </button>
      </div>
      <div class="text-xs text-slate-500">
        Zero Clutter · 强制先预览后执行 · 支持一键 Undo
      </div>
    </div>

    <div
      v-if="ws.error"
      class="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300"
    >
      <XCircle class="h-4 w-4 shrink-0" />
      <span>{{ ws.error }}</span>
    </div>

    <div
      v-if="execNotice"
      class="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300"
    >
      <CheckCircle2 class="h-4 w-4 shrink-0" />
      <span>{{ execNotice }}</span>
    </div>

    <!-- STEP 1: Source Directory & Mode -->
    <div v-if="ws.step === 1" class="grid gap-6 lg:grid-cols-2">
      <div class="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h2 class="flex items-center gap-2 text-base font-semibold">
          <FolderOpen class="h-5 w-5 text-indigo-500" />
          选择待整理源目录
        </h2>

        <div v-if="sourcePresets.length" class="flex flex-wrap gap-1.5">
          <button
            v-for="p in sourcePresets"
            :key="p.name + p.path"
            class="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 dark:border-indigo-900 dark:bg-indigo-950/50 dark:text-indigo-300"
            @click="ws.sourceDir = p.path"
          >
            {{ p.name }}
          </button>
        </div>

        <div class="flex gap-2">
          <input
            v-model="ws.sourceDir"
            placeholder="输入本地/NAS 目录路径，例如 F:\Anime\86_BD 或 /ssd/Frieren"
            class="min-w-0 flex-1 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-sm font-mono focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
          />
          <button
            class="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="browseMode = 'source'"
          >
            浏览目录
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-4 pt-2 text-xs text-slate-600 dark:text-slate-400">
          <label class="flex items-center gap-1.5">
            <input v-model="ws.renameRootFolder" type="checkbox" class="rounded text-indigo-600" />
            同时规范化番剧总目录名
          </label>
          <label class="flex items-center gap-1.5">
            <input v-model="ws.keepInCurrentFolder" type="checkbox" class="rounded text-indigo-600" />
            仅在原目录内改文件名（不建 Season 子目录）
          </label>
        </div>
      </div>

      <div class="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <h2 class="flex items-center gap-2 text-base font-semibold">
          <Layers class="h-5 w-5 text-indigo-500" />
          选择操作模式与归档目标
        </h2>

        <div class="grid grid-cols-2 gap-2.5">
          <button
            v-for="m in [
              { id: 'rename', title: '原地重命名', desc: '仅原地规范化目录与文件名' },
              { id: 'safe_move', title: '安全移动归档', desc: '跨盘流式复制+校验后删源' },
              { id: 'copy', title: '仅复制', desc: '保留源文件，复制至归档目录' },
              { id: 'hardlink', title: '硬链接', desc: '同盘零空间占用（不改源）' },
            ]"
            :key="m.id"
            class="rounded-xl border p-3 text-left transition"
            :class="
              ws.mode === m.id
                ? 'border-indigo-500 bg-indigo-50/70 dark:border-indigo-500 dark:bg-indigo-950/40'
                : 'border-slate-200 hover:border-slate-300 dark:border-slate-800 dark:hover:border-slate-700'
            "
            @click="ws.mode = m.id as 'rename' | 'safe_move' | 'copy' | 'hardlink'"
          >
            <div class="text-sm font-semibold">{{ m.title }}</div>
            <div class="mt-0.5 text-xs text-slate-500">{{ m.desc }}</div>
          </button>
        </div>

        <div v-if="ws.mode !== 'rename'" class="space-y-2 pt-1">
          <label class="text-xs font-medium text-slate-500">归档目标根目录</label>
          <div v-if="targetPresets.length" class="flex flex-wrap gap-1.5">
            <button
              v-for="p in targetPresets"
              :key="p.name + p.path"
              class="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-700 hover:bg-emerald-100 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300"
              @click="ws.targetBaseDir = p.path"
            >
              {{ p.name }}
            </button>
          </div>
          <div class="flex gap-2">
            <input
              v-model="ws.targetBaseDir"
              placeholder="例如 /hdd/Anime 或 Z:\Media\Anime"
              class="min-w-0 flex-1 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-sm font-mono focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
            />
            <button
              class="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              @click="browseMode = 'target'"
            >
              浏览
            </button>
          </div>
        </div>

        <div class="flex justify-end pt-2">
          <button
            :disabled="ws.scanning || !ws.sourceDir.trim()"
            class="flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
            @click="ws.runScan(true)"
          >
            <RefreshCw v-if="ws.scanning" class="h-4 w-4 animate-spin" />
            <span>{{ ws.scanning ? '正在扫描与识别...' : '开始扫描并识别' }}</span>
            <ArrowRight v-if="!ws.scanning" class="h-4 w-4" />
          </button>
        </div>
      </div>
    </div>

    <!-- STEP 2: Metadata & Episode Fine-Tuning -->
    <div v-if="ws.step === 2 && ws.metadata" class="space-y-4">
      <div class="flex flex-wrap items-start justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div class="flex items-start gap-4">
          <img
            v-if="ws.metadata.poster_url"
            :src="ws.metadata.poster_url"
            alt=""
            class="h-24 w-16 rounded-lg object-cover bg-slate-200 dark:bg-slate-800"
          />
          <div class="space-y-2">
            <div class="flex flex-wrap items-center gap-2">
              <a
                v-if="metadataSourceUrl(ws.metadata.source, ws.metadata.source_id, ws.metadata.media_type)"
                :href="metadataSourceUrl(ws.metadata.source, ws.metadata.source_id, ws.metadata.media_type)!"
                target="_blank"
                rel="noopener noreferrer"
                title="在新标签页打开对应详情页"
                class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-semibold uppercase transition hover:underline"
                :class="
                  ws.metadata.source === 'tmdb'
                    ? 'bg-indigo-100 text-indigo-700 hover:bg-indigo-200 dark:bg-indigo-950 dark:text-indigo-300 dark:hover:bg-indigo-900'
                    : 'bg-pink-100 text-pink-700 hover:bg-pink-200 dark:bg-pink-950 dark:text-pink-300 dark:hover:bg-pink-900'
                "
              >
                {{ ws.metadata.source }} #{{ ws.metadata.source_id }}
                <ExternalLink class="h-3 w-3" />
              </a>
              <span
                v-else
                class="rounded px-2 py-0.5 text-[11px] font-semibold uppercase"
                :class="
                  ws.metadata.source === 'tmdb'
                    ? 'bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300'
                    : 'bg-pink-100 text-pink-700 dark:bg-pink-950 dark:text-pink-300'
                "
              >
                {{ ws.metadata.source }} #{{ ws.metadata.source_id }}
              </span>
              <select
                v-model="ws.metadata.media_type"
                class="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs dark:border-slate-700 dark:bg-slate-800"
              >
                <option value="tv">动漫 / 剧集</option>
                <option value="movie">电影</option>
              </select>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <input
                v-model="ws.metadata.title"
                class="w-72 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1 text-base font-bold dark:border-slate-700 dark:bg-slate-800"
                placeholder="作品规范标题"
              />
              <input
                v-model.number="ws.metadata.year"
                type="number"
                class="w-24 rounded-lg border border-slate-300 bg-slate-50 px-2.5 py-1 text-sm font-mono dark:border-slate-700 dark:bg-slate-800"
                placeholder="年份"
              />
            </div>
            <p class="text-xs text-slate-500">
              原名：{{ ws.metadata.original_title || '-' }} · 共识别 {{ ws.parsedVideos.length }} 个正片，{{ ws.subtitleBindings.length }} 条字幕<template v-if="audioSidecars.length">，{{ audioSidecars.length }} 条外挂音轨（随正片同步改名）</template>
            </p>
          </div>
        </div>

        <button
          class="flex items-center gap-1.5 rounded-lg border border-indigo-500 px-3.5 py-2 text-xs font-medium text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-950/40"
          @click="showMetaSearch = true"
        >
          <Search class="h-3.5 w-3.5" />
          换一个 / 搜 ID
        </button>
      </div>

      <!-- Bulk Controls Toolbar -->
      <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div class="flex flex-wrap items-center gap-3">
          <div class="flex items-center gap-1.5">
            <span class="text-slate-500">命名预设:</span>
            <select
              v-model="ws.profileName"
              class="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 dark:border-slate-700 dark:bg-slate-800"
            >
              <option v-for="(prof, key) in profiles" :key="key" :value="key">
                {{ prof.label || key }}
              </option>
            </select>
          </div>
          <div class="flex items-center gap-1.5">
            <span class="text-slate-500">批量改季号:</span>
            <select
              v-if="ws.metadata.media_type === 'tv' && tmdbRegularSeasons.length > 1"
              class="max-w-56 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-800"
              :value="''"
              @change="(e) => { const v = Number((e.target as HTMLSelectElement).value); if (!Number.isNaN(v) && v > 0) { bulkSeasonInput = v; ws.applyBulkSeason(v) }; (e.target as HTMLSelectElement).value = '' }"
            >
              <option value="" disabled>按 TMDB 季速选...</option>
              <option
                v-for="si in tmdbRegularSeasons"
                :key="si.season"
                :value="si.season"
              >
                第 {{ si.season }} 季<template v-if="si.name && !/^第\s*\d+\s*季$|^Season\s*\d+$/i.test(si.name)"> · {{ si.name }}</template><template v-if="si.episode_count"> ({{ si.episode_count }}集)</template>
              </option>
            </select>
            <input
              v-model.number="bulkSeasonInput"
              type="number"
              min="0"
              class="w-14 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
            />
            <button
              class="rounded-md bg-slate-100 px-2.5 py-1 font-medium hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700"
              @click="ws.applyBulkSeason(bulkSeasonInput)"
            >
              应用
            </button>
          </div>
          <div class="flex items-center gap-1.5">
            <span class="text-slate-500">集数偏移:</span>
            <input
              v-model.number="ws.episodeOffset"
              type="number"
              class="w-16 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <button
            v-if="ws.metadata.media_type === 'tv' && hasAnyOvaOrSpecial"
            :disabled="ws.aligningOva"
            class="flex items-center gap-1 rounded-md bg-violet-50 px-2.5 py-1 font-medium text-violet-700 hover:bg-violet-100 disabled:opacity-50 dark:bg-violet-950/60 dark:text-violet-300 dark:hover:bg-violet-950"
            title="根据 TMDB 播出时间窗与目标目录已有 Specials 自动计算 OVA 集号"
            @click="ws.runSmartOvaAlign()"
          >
            <Sparkles class="h-3.5 w-3.5" />
            {{ ws.aligningOva ? '对齐中...' : '智能对齐 OVA' }}
          </button>
        </div>

        <div class="flex gap-2">
          <button
            class="rounded-lg border border-slate-300 px-3.5 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="ws.step = 3"
          >
            下一步：字幕对齐 ({{ ws.subtitleBindings.length }})
          </button>
          <button
            :disabled="ws.previewing"
            class="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            @click="ws.runPreview()"
          >
            生成 Dry Run 预览
            <ArrowRight class="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      <!-- Protected BD Dirs, Extra Videos & Companion Attachments Controls -->
      <div v-if="protectedDirs.length || extraVideos.length || attachments.length" class="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <!-- Unified Quick Presets for All Companion Folders & Files -->
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5 dark:border-slate-800">
          <span class="text-xs font-semibold text-slate-700 dark:text-slate-200">
            附带目录 / 花絮 / 伴随文件快捷策略（共 {{ protectedDirs.length + extraVideos.length + attachments.length }} 项）：
          </span>
          <div class="flex flex-wrap gap-1.5">
            <button
              class="rounded-md bg-emerald-50 px-2.5 py-1 text-[11px] font-medium text-emerald-700 hover:bg-emerald-100 dark:bg-emerald-950/60 dark:text-emerald-300 dark:hover:bg-emerald-950"
              @click="applyCompanionPreset('jellyfin_best')"
            >
              Jellyfin 推荐（SPs→Extras，跳过 CDs/Scans）
            </button>
            <button
              class="rounded-md bg-indigo-50 px-2.5 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100 dark:bg-indigo-950/60 dark:text-indigo-300 dark:hover:bg-indigo-950"
              @click="applyCompanionPreset('all_extras')"
            >
              全部移入 Extras/
            </button>
            <button
              class="rounded-md bg-amber-50 px-2.5 py-1 text-[11px] font-medium text-amber-700 hover:bg-amber-100 dark:bg-amber-950/60 dark:text-amber-300 dark:hover:bg-amber-950"
              @click="applyCompanionPreset('main_only')"
            >
              只要正片和字幕（全部附带跳过）
            </button>
            <button
              class="rounded-md border border-slate-200 px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
              @click="applyCompanionPreset('keep_all')"
            >
              全部原样随行
            </button>
          </div>
        </div>

        <div v-if="protectedDirs.length" class="space-y-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="flex items-center gap-1 text-xs font-semibold text-emerald-700 dark:text-emerald-400">
              <ShieldCheck class="h-4 w-4" />
              BD 附带目录（{{ protectedDirs.length }} 个）：
            </span>
            <div class="flex gap-1.5">
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="protectedDirs.forEach((d) => (ws.protectedDirActions[d.path] = 'extras'))"
              >
                目录全部改 Extras
              </button>
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="protectedDirs.forEach((d) => (ws.protectedDirActions[d.path] = 'keep'))"
              >
                目录全部随行
              </button>
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="protectedDirs.forEach((d) => (ws.protectedDirActions[d.path] = 'skip'))"
              >
                目录全部跳过
              </button>
            </div>
          </div>
          <div class="space-y-1.5">
            <div
              v-for="d in protectedDirs"
              :key="d.path"
              class="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-3 py-2 text-xs dark:bg-slate-800/60"
            >
              <div class="min-w-0 flex-1 font-mono break-all">
                <span class="font-semibold text-emerald-700 dark:text-emerald-300">{{ d.rel_path }}/</span>
                <span class="ml-1.5 whitespace-nowrap text-slate-400">({{ formatBytes(d.size) }})</span>
              </div>
              <select
                v-model="ws.protectedDirActions[d.path]"
                class="w-48 shrink-0 rounded border border-slate-200 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
              >
                <option value="keep">随行保留（原名）</option>
                <option value="extras">移入 Extras/（保留原结构）</option>
                <option value="skip">跳过（留在原处不带走）</option>
              </select>
            </div>
          </div>
        </div>

        <div v-if="extraVideos.length" class="space-y-1.5 pt-2 border-t border-slate-100 dark:border-slate-800">
          <div class="text-xs font-semibold text-amber-700 dark:text-amber-400">
            识别到花絮 / 特典视频（{{ extraVideos.length }}）：
          </div>
          <div
            v-for="ev in extraVideos"
            :key="ev.path"
            class="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-3 py-2 text-xs dark:bg-slate-800/60"
          >
            <span class="min-w-0 flex-1 break-all font-mono">{{ ev.rel_path }}</span>
            <select
              v-model="ws.extraVideoActions[ev.path]"
              class="w-40 shrink-0 rounded border border-slate-200 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="ignore">忽略（原地不动）</option>
              <option value="extras">移入 Extras/</option>
            </select>
          </div>
        </div>

        <div v-if="attachments.length" class="space-y-2 pt-2 border-t border-slate-100 dark:border-slate-800">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-semibold text-sky-700 dark:text-sky-400">
              其他伴随文件（字体包 / 说明 / 压缩包等，共 {{ attachments.length }} 个）：
            </span>
            <div class="flex gap-1.5">
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="attachments.forEach((a) => (ws.attachmentActions[a.path] = 'extras'))"
              >
                全部移入 Extras
              </button>
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="attachments.forEach((a) => (ws.attachmentActions[a.path] = 'keep'))"
              >
                全部随行
              </button>
              <button
                class="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                @click="attachments.forEach((a) => (ws.attachmentActions[a.path] = 'skip'))"
              >
                全部跳过
              </button>
            </div>
          </div>
          <div class="space-y-1.5">
            <div
              v-for="att in attachments"
              :key="att.path"
              class="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-3 py-2 text-xs dark:bg-slate-800/60"
            >
              <div class="min-w-0 flex-1 font-mono break-all">
                <div v-if="att.parent_rel" class="text-[11px] text-slate-400">
                  {{ att.parent_rel }}/
                </div>
                <span class="font-medium text-slate-700 dark:text-slate-200">{{ att.name }}</span>
                <span class="ml-1.5 whitespace-nowrap text-slate-400">({{ formatBytes(att.size) }})</span>
              </div>
              <select
                v-model="ws.attachmentActions[att.path]"
                class="w-44 shrink-0 rounded border border-slate-200 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
              >
                <option value="keep">随行保留（原名）</option>
                <option value="extras">移入 Extras/</option>
                <option value="skip">跳过（留在原处不带走）</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      <!-- Season Completeness / Missing Episode Check Banner -->
      <div
        v-if="ws.metadata.media_type === 'tv' && (seasonCompleteness.length > 0 || ws.occupiedSpecialEpisodes.length > 0)"
        class="space-y-2 rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs shadow-sm dark:border-slate-800 dark:bg-slate-900"
      >
        <div class="flex flex-wrap items-center gap-2">
          <span class="font-semibold text-slate-600 dark:text-slate-300">集数完整性检查：</span>
          <template v-for="rep in seasonCompleteness" :key="rep.season">
            <span
              v-if="rep.missing.length === 0 && rep.extraOverTmdb.length === 0"
              class="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300"
            >
              <CheckCircle2 class="h-3.5 w-3.5" />
              Season {{ rep.season }} 完整（本地 {{ rep.localCount }}<template v-if="rep.expectedCount !== null"> / TMDB {{ rep.expectedCount }}</template> 集）
            </span>
            <span
              v-else-if="rep.missing.length > 0"
              class="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 font-medium text-amber-800 dark:bg-amber-950/60 dark:text-amber-300"
            >
              <AlertTriangle class="h-3.5 w-3.5 shrink-0" />
              Season {{ rep.season }} 疑似缺集（本地 {{ rep.localCount }}<template v-if="rep.expectedCount !== null"> / TMDB {{ rep.expectedCount }}</template> 集）：缺第 {{ formatEpRanges(rep.missing) }} 集
            </span>
            <span
              v-if="rep.extraOverTmdb.length > 0"
              class="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2.5 py-0.5 font-medium text-sky-700 dark:bg-sky-950/60 dark:text-sky-300"
            >
              Season {{ rep.season }} 超出 TMDB 集数：第 {{ formatEpRanges(rep.extraOverTmdb) }} 集（可能是 OVA/特典）
            </span>
          </template>
          <span
            v-if="ws.occupiedSpecialEpisodes.length > 0"
            class="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2.5 py-0.5 font-medium text-violet-700 dark:bg-violet-950/60 dark:text-violet-300"
          >
            目标 Specials 已存在：E{{ formatEpRanges(ws.occupiedSpecialEpisodes) }}（已自动避让）
          </span>
        </div>
      </div>

      <!-- Main Videos Editable Table -->
      <div class="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-800 dark:bg-slate-950/50">
            <tr>
              <th class="px-3 py-2.5">原文件</th>
              <th class="px-3 py-2.5 w-40">字幕组</th>
              <th class="px-3 py-2.5 w-20">季号</th>
              <th class="px-3 py-2.5 w-24">集号 (含偏移)</th>
              <th class="px-3 py-2.5 w-16 text-center">忽略</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-slate-800">
            <tr v-for="pv in ws.parsedVideos" :key="pv.path" class="hover:bg-slate-50/70 dark:hover:bg-slate-800/40">
              <td class="px-3 py-2 text-slate-700 dark:text-slate-200">
                <div class="font-mono break-all">
                  {{ pv.rel_path }}
                  <span
                    v-if="pv.is_special_decimal"
                    class="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                  >
                    小数集 {{ pv.episode_raw }} · 已归 Specials (S00)
                  </span>
                  <span
                    v-else-if="pv.has_ova_tag"
                    class="ml-1.5 rounded bg-violet-100 px-1.5 py-0.5 text-[10px] font-medium text-violet-800 dark:bg-violet-950 dark:text-violet-300"
                  >
                    OVA / 特典
                  </span>
                </div>

                <!-- Inline TMDB Episode Match Info & Specials Quick Picker -->
                <div
                  v-if="ws.metadata.media_type === 'tv' && !ws.itemOverrides[pv.path].ignore"
                  class="mt-1 flex flex-wrap items-center gap-2 text-[11px]"
                >
                  <template v-if="ws.itemOverrides[pv.path].season === 0 && tmdbSpecialsList.length > 0">
                    <select
                      :value="ws.itemOverrides[pv.path].episode ?? ''"
                      class="max-w-md rounded border border-violet-200 bg-violet-50/70 px-2 py-0.5 text-[11px] text-violet-800 dark:border-violet-800 dark:bg-violet-950/50 dark:text-violet-200"
                      @change="(e) => { const v = Number((e.target as HTMLSelectElement).value); if (!Number.isNaN(v)) ws.itemOverrides[pv.path].episode = v }"
                    >
                      <option value="" disabled>选择对应的 TMDB Specials 集...</option>
                      <option
                        v-for="sp in tmdbSpecialsList"
                        :key="sp.episode"
                        :value="sp.episode"
                      >
                        S00E{{ String(sp.episode).padStart(2, '0') }} · {{ sp.title || '未命名特典' }}<template v-if="sp.air_date"> ({{ sp.air_date }})</template>
                      </option>
                    </select>
                  </template>
                  <template v-else-if="getMatchedEpisode(pv.path)">
                    <span class="text-slate-500 dark:text-slate-400">
                      TMDB: S{{ String(getEffectiveSeason(pv.path) ?? 0).padStart(2, '0') }}E{{ String(getEffectiveEpisode(pv.path) ?? 0).padStart(2, '0') }}
                      · {{ getMatchedEpisode(pv.path)?.title || '无标题' }}
                      <span v-if="getMatchedEpisode(pv.path)?.air_date" class="text-slate-400">
                        ({{ getMatchedEpisode(pv.path)?.air_date }})
                      </span>
                    </span>
                  </template>
                  <template
                    v-else-if="
                      (getEffectiveSeason(pv.path) ?? 0) > 0 &&
                      getSeasonTmdbMaxEp(getEffectiveSeason(pv.path)) > 0 &&
                      (getEffectiveEpisode(pv.path) ?? 0) > getSeasonTmdbMaxEp(getEffectiveSeason(pv.path))
                    "
                  >
                    <span class="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                      TMDB 第 {{ getEffectiveSeason(pv.path) }} 季仅 {{ getSeasonTmdbMaxEp(getEffectiveSeason(pv.path)) }} 集，此集可能应归入 Specials (季号 0)
                    </span>
                  </template>
                  <span
                    v-if="ws.ovaNotes[pv.path]"
                    class="text-[10px] text-violet-600 dark:text-violet-400"
                  >
                    {{ ws.ovaNotes[pv.path] }}
                  </span>
                </div>
              </td>
              <td class="px-3 py-2">
                <input
                  v-model="ws.itemOverrides[pv.path].subgroup"
                  placeholder="无"
                  class="w-full rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
                />
              </td>
              <td class="px-3 py-2">
                <input
                  v-model.number="ws.itemOverrides[pv.path].season"
                  type="number"
                  min="0"
                  class="w-16 rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
                  @change="ws.ensureSeasonMetadataLoaded(ws.itemOverrides[pv.path].season ?? 1)"
                />
              </td>
              <td class="px-3 py-2">
                <div class="flex items-center gap-1.5">
                  <input
                    v-model.number="ws.itemOverrides[pv.path].episode"
                    type="number"
                    min="0"
                    class="w-16 rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
                  />
                  <span
                    v-if="ws.episodeOffset !== 0 && ws.itemOverrides[pv.path].season !== 0 && ws.itemOverrides[pv.path].episode !== null"
                    class="text-indigo-500 font-mono"
                  >
                    → {{ (ws.itemOverrides[pv.path].episode ?? 0) + ws.episodeOffset }}
                  </span>
                </div>
              </td>
              <td class="px-3 py-2 text-center">
                <input v-model="ws.itemOverrides[pv.path].ignore" type="checkbox" class="rounded text-indigo-600" />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- STEP 3: Subtitle Alignment & Archive Import -->
    <div v-if="ws.step === 3" class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div class="flex flex-wrap items-center gap-2">
          <Subtitles class="h-5 w-5 text-indigo-500" />
          <span class="text-sm font-semibold">外挂字幕对齐与编码转码</span>
          <button
            class="rounded-lg border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="ws.keepSimplifiedOnly()"
          >
            一键仅留简体
          </button>
          <span class="h-4 w-px bg-slate-200 dark:bg-slate-700" />
          <button
            class="rounded-lg bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 dark:bg-indigo-950/60 dark:text-indigo-300 dark:hover:bg-indigo-950"
            @click="setAllSubLanguage('zh-Hans')"
          >
            全部 .zh-Hans
          </button>
          <button
            class="rounded-lg bg-indigo-50 px-2.5 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 dark:bg-indigo-950/60 dark:text-indigo-300 dark:hover:bg-indigo-950"
            @click="setAllSubLanguage('zh-Hant')"
          >
            全部 .zh-Hant
          </button>
          <button
            class="rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
            @click="setAllSubLanguage('unknown')"
          >
            清除语言标签
          </button>
          <span class="h-4 w-px bg-slate-200 dark:bg-slate-700" />
          <button
            class="rounded-lg bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700 hover:bg-emerald-100 dark:bg-emerald-950/60 dark:text-emerald-300 dark:hover:bg-emerald-950"
            @click="setAllSubDefault(!allSubsDefault)"
          >
            {{ allSubsDefault ? '全部取消 .default' : '全部勾选 .default' }}
          </button>
        </div>

        <button
          :disabled="ws.previewing"
          class="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
          @click="ws.runPreview()"
        >
          下一步：生成 Dry Run 预览
          <ArrowRight class="h-3.5 w-3.5" />
        </button>
      </div>

      <!-- External Subtitle Directory / Zip / 7z Import -->
      <div class="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900 md:grid-cols-2">
        <div class="space-y-2">
          <div class="text-xs font-medium text-slate-500">导入本地独立字幕目录或 .zip / .7z 路径</div>
          <div class="flex gap-2">
            <input
              v-model="extSubPath"
              placeholder="输入散乱字幕目录或压缩包路径..."
              class="min-w-0 flex-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-mono dark:border-slate-700 dark:bg-slate-800"
            />
            <button
              class="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              @click="browseMode = 'sub'"
            >
              浏览
            </button>
            <button
              class="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700"
              @click="importExtSubtitlePath"
            >
              导入
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2 text-xs">
            <span class="text-slate-500">字幕集号偏移:</span>
            <input
              v-model.number="extSubOffset"
              type="number"
              class="w-16 rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono dark:border-slate-700 dark:bg-slate-800"
            />
          </div>
          <label class="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed border-indigo-400 bg-indigo-50/50 px-3.5 py-2 text-xs font-medium text-indigo-700 hover:bg-indigo-50 dark:border-indigo-700 dark:bg-indigo-950/30 dark:text-indigo-300">
            <Upload class="h-4 w-4" />
            <span>上传 .zip / .7z 字幕包</span>
            <input type="file" accept=".zip,.7z" class="hidden" @change="onUploadArchive" />
          </label>
        </div>
        <div v-if="subNotice" class="md:col-span-2 text-xs text-indigo-600 dark:text-indigo-400">
          {{ subNotice }}
        </div>
      </div>

      <!-- Subtitle Alignment Table -->
      <div class="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div v-if="ws.subtitleBindings.length === 0" class="py-10 text-center text-sm text-slate-400">
          当前目录未发现外挂字幕，可直接上传压缩包或跳过进入 Dry Run 预览。
        </div>
        <table v-else class="w-full text-left text-xs">
          <thead class="border-b border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-800 dark:bg-slate-950/50">
            <tr>
              <th class="px-3 py-2.5 w-20 text-center whitespace-nowrap">
                <label class="inline-flex cursor-pointer items-center gap-1 whitespace-nowrap">
                  <input
                    type="checkbox"
                    :checked="allSubsKept"
                    class="rounded text-indigo-600"
                    @change="setAllSubKeep(($event.target as HTMLInputElement).checked)"
                  />
                  <span>保留</span>
                </label>
              </th>
              <th class="px-3 py-2.5">字幕文件</th>
              <th class="px-3 py-2.5 w-32 whitespace-nowrap">编码 / 转码</th>
              <th class="px-3 py-2.5 w-28 whitespace-nowrap">语言标签</th>
              <th class="px-3 py-2.5 w-28 text-center whitespace-nowrap">
                <label class="inline-flex cursor-pointer items-center gap-1 whitespace-nowrap">
                  <input
                    type="checkbox"
                    :checked="allSubsDefault"
                    class="rounded text-indigo-600"
                    @change="setAllSubDefault(($event.target as HTMLInputElement).checked)"
                  />
                  <span>.default</span>
                </label>
              </th>
              <th class="px-3 py-2.5">绑定目标视频</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-slate-800">
            <tr v-for="sb in ws.subtitleBindings" :key="sb.subtitle_path">
              <td class="px-3 py-2 text-center">
                <input v-model="sb.keep" type="checkbox" class="rounded text-indigo-600" />
              </td>
              <td class="px-3 py-2 font-mono">
                {{ sb.subtitle_name }}
                <span v-if="sb.is_external" class="ml-1 rounded bg-purple-100 px-1.5 py-0.5 text-[10px] text-purple-700 dark:bg-purple-950 dark:text-purple-300">
                  外部导入
                </span>
              </td>
              <td class="px-3 py-2">
                <span v-if="sb.is_binary" class="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] dark:bg-slate-800">
                  二进制 (不转码)
                </span>
                <span v-else-if="sb.needs_transcode" class="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-300">
                  {{ sb.encoding }} → UTF-8
                </span>
                <span v-else class="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
                  UTF-8
                </span>
              </td>
              <td class="px-3 py-2">
                <select
                  v-model="sb.language"
                  class="rounded border border-slate-200 bg-slate-50 px-1.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-800"
                >
                  <option value="zh-Hans">.zh-Hans (简)</option>
                  <option value="zh-Hant">.zh-Hant (繁)</option>
                  <option value="unknown">未知</option>
                </select>
              </td>
              <td class="px-3 py-2 text-center">
                <input v-model="sb.add_default" type="checkbox" class="rounded text-indigo-600" />
              </td>
              <td class="px-3 py-2">
                <select
                  v-model="sb.video_path"
                  class="w-full rounded border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-xs dark:border-slate-700 dark:bg-slate-800"
                >
                  <option :value="null">-- 未绑定 --</option>
                  <option v-for="pv in ws.parsedVideos" :key="pv.path" :value="pv.path">
                    S{{ String(ws.itemOverrides[pv.path]?.season ?? pv.season ?? 1).padStart(2, '0') }}E{{
                      String((ws.itemOverrides[pv.path]?.episode ?? pv.episode ?? 0) + ws.episodeOffset).padStart(2, '0')
                    }} · {{ pv.filename }}
                  </option>
                </select>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- STEP 4: Dry Run Diff Preview & Execute -->
    <div v-if="ws.step === 4 && ws.plan" class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div class="space-y-1">
          <div class="flex flex-wrap items-center gap-2">
            <h3 class="text-base font-bold">{{ ws.plan.summary_title }}</h3>
            <span class="rounded bg-indigo-100 px-2 py-0.5 text-xs font-medium text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">
              {{ actionLabel(ws.plan.mode) }}
            </span>
            <span
              v-if="ws.plan.merged_existing_show"
              class="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300"
            >
              多季智能合并
            </span>
          </div>
          <div class="text-xs text-slate-500 font-mono">
            目标：{{ ws.plan.target_root }} · 待执行 {{ ws.plan.total_files }} 项 ({{ formatBytes(ws.plan.total_bytes) }})
            <span v-if="ws.plan.target_free_bytes !== null">
              · 目标盘剩余 {{ formatBytes(ws.plan.target_free_bytes) }}
            </span>
          </div>
        </div>

        <div class="flex items-center gap-2">
          <button
            class="rounded-lg border border-slate-300 px-3.5 py-2 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="ws.step = 2"
          >
            返回微调
          </button>
          <button
            :disabled="!ws.plan.can_execute || ws.executing || ws.plan.total_files === 0"
            class="flex items-center gap-1.5 rounded-lg bg-emerald-600 px-5 py-2 text-sm font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-slate-400"
            @click="executePlan"
          >
            <Play class="h-4 w-4" />
            <span>{{ ws.executing ? '执行中...' : ws.plan.can_execute ? '确认并开始执行' : '存在冲突，禁止执行' }}</span>
          </button>
        </div>
      </div>

      <!-- Blocking Errors Banner -->
      <div
        v-if="planErrors.length"
        class="space-y-1 rounded-xl border border-red-300 bg-red-50 p-4 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/60 dark:text-red-300"
      >
        <div class="flex items-center gap-1.5 font-semibold">
          <XCircle class="h-4 w-4" />
          发现 {{ planErrors.length }} 项阻断性冲突，解决前无法执行：
        </div>
        <ul class="list-disc pl-5 space-y-0.5">
          <li v-for="(err, idx) in planErrors" :key="idx">{{ err.message }}</li>
        </ul>
      </div>

      <!-- Warnings Banner -->
      <div
        v-if="planWarnings.length"
        class="space-y-1 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-300"
      >
        <div class="flex items-center gap-1.5 font-semibold">
          <AlertTriangle class="h-4 w-4" />
          {{ planWarnings.length }} 项提示告警（可确认后继续执行）：
        </div>
        <ul class="list-disc pl-5 space-y-0.5">
          <li v-for="(w, idx) in planWarnings" :key="idx">{{ w.message }}</li>
        </ul>
      </div>

      <!-- Operations Diff Table -->
      <div class="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-800 dark:bg-slate-950/50">
            <tr>
              <th class="px-3 py-2.5 w-28">动作</th>
              <th class="px-3 py-2.5">原相对路径</th>
              <th class="px-3 py-2.5">目标相对路径</th>
              <th class="px-3 py-2.5 w-24 text-right">体积</th>
              <th class="px-3 py-2.5 w-32">状态</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-slate-800">
            <tr
              v-for="op in ws.plan.operations"
              :key="op.op_id"
              :class="op.errors.length ? 'bg-red-50/70 dark:bg-red-950/30' : ''"
            >
              <td class="px-3 py-2">
                <span class="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium dark:bg-slate-800">
                  {{ actionLabel(op.action) }}
                </span>
                <span
                  v-if="op.needs_transcode"
                  class="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800 dark:bg-amber-950 dark:text-amber-300"
                >
                  UTF-8
                </span>
              </td>
              <td class="px-3 py-2 font-mono text-slate-500">{{ op.src_rel || op.src_path }}</td>
              <td class="px-3 py-2 font-mono font-medium text-indigo-700 dark:text-indigo-300">
                {{ op.dst_rel || op.dst_path }}
              </td>
              <td class="px-3 py-2 text-right font-mono text-slate-500">{{ formatBytes(op.file_size) }}</td>
              <td class="px-3 py-2">
                <span v-if="op.errors.length" class="font-semibold text-red-600 dark:text-red-400">冲突</span>
                <span v-else-if="op.truncated" class="text-amber-600 dark:text-amber-400">已安全截断</span>
                <span v-else class="text-emerald-600 dark:text-emerald-400">就绪</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <DirBrowserModal
      :open="browseMode !== null"
      :title="browseMode === 'source' ? '选择源目录' : browseMode === 'target' ? '选择归档目标目录' : '选择字幕目录'"
      :initial-path="browseMode === 'source' ? ws.sourceDir : browseMode === 'target' ? ws.targetBaseDir : extSubPath"
      @close="browseMode = null"
      @select="onDirSelected"
    />

    <MetadataSearchModal
      :open="showMetaSearch"
      :initial-query="ws.metadata?.title"
      :initial-media-type="ws.metadata?.media_type"
      :suggested-queries="ws.searchQueries"
      @close="showMetaSearch = false"
      @pick-candidate="async (c) => { await ws.selectCandidate(c); showMetaSearch = false }"
      @pick-detail="async (m) => { await ws.applyMetadataDetail(m); showMetaSearch = false }"
    />
  </div>
</template>
