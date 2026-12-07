<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { CheckCircle2, Plus, Save, Settings, Trash2, Wifi } from 'lucide-vue-next'
import { api, type AppConfig } from '../api/client'
import { useSettingsStore } from '../stores/settings'

const settingsStore = useSettingsStore()
const draft = ref<AppConfig | null>(null)
const savedNotice = ref(false)
const testing = ref(false)
const testResults = ref<Record<string, { ok: boolean; latency_ms: number; message: string }>>({})

onMounted(async () => {
  await settingsStore.load()
  if (settingsStore.config) {
    draft.value = JSON.parse(JSON.stringify(settingsStore.config))
  }
})

const activeProfileObj = computed(() => {
  if (!draft.value) return null
  return draft.value.renamer.profiles[draft.value.renamer.active_profile] || null
})

const liveEpisodePreview = computed(() => {
  const prof = activeProfileObj.value
  if (!prof) return ''
  return (
    prof.episode_filename_template
      .replace('{subgroup}', 'UHA-WINGS&VCB-Studio')
      .replace('{title}', '86-不存在的战区-')
      .replace('{original_title}', '86-エイティシックス-')
      .replace('{year}', '2021')
      .replace('{season:02d}', '01')
      .replace('{season}', '1')
      .replace('{episode:02d}', '01')
      .replace('{episode}', '1')
      .replace('{episode_title}', '送葬者') + '.mkv'
  )
})

async function saveConfig() {
  if (!draft.value) return
  savedNotice.value = false
  const ok = await settingsStore.save(draft.value)
  if (ok && settingsStore.config) {
    draft.value = JSON.parse(JSON.stringify(settingsStore.config))
    savedNotice.value = true
    setTimeout(() => (savedNotice.value = false), 3000)
  }
}

async function runTest(target: 'all' | 'tmdb' | 'bangumi' | 'jellyfin') {
  if (!draft.value) return
  testing.value = true
  try {
    const res = await api.testConnection({
      target,
      proxy: draft.value.network.proxy,
      tmdb_api_key: draft.value.metadata.tmdb_api_key,
      bangumi_token: draft.value.metadata.bangumi_token,
      jellyfin_url: draft.value.jellyfin.url,
      jellyfin_api_key: draft.value.jellyfin.api_key,
    })
    testResults.value = { ...testResults.value, ...res.results }
  } finally {
    testing.value = false
  }
}

function addPreset() {
  draft.value?.paths.presets.push({ name: '新预设目录', path: '', role: 'target' })
}

function removePreset(idx: number) {
  draft.value?.paths.presets.splice(idx, 1)
}
</script>

<template>
  <div v-if="draft" class="space-y-6 pb-8">
    <div class="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center gap-2">
        <Settings class="h-5 w-5 text-indigo-500" />
        <h2 class="text-base font-semibold">系统设置（即时生效）</h2>
      </div>
      <div class="flex items-center gap-3">
        <span v-if="savedNotice" class="flex items-center gap-1 text-xs font-medium text-emerald-600 dark:text-emerald-400">
          <CheckCircle2 class="h-4 w-4" />
          已保存至 config.yaml
        </span>
        <button
          :disabled="settingsStore.saving"
          class="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
          @click="saveConfig"
        >
          <Save class="h-4 w-4" />
          保存配置
        </button>
      </div>
    </div>

    <!-- Network & Metadata APIs -->
    <section class="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center justify-between">
        <h3 class="text-sm font-semibold">数据源 API 与网络代理</h3>
        <button
          :disabled="testing"
          class="flex items-center gap-1.5 rounded-lg border border-indigo-400 px-3 py-1.5 text-xs font-medium text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-950/40"
          @click="runTest('all')"
        >
          <Wifi class="h-3.5 w-3.5" />
          {{ testing ? '测试中...' : '测试连通性' }}
        </button>
      </div>

      <div class="grid gap-4 md:grid-cols-2">
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">HTTP / HTTPS / SOCKS5 代理（留空直连）</span>
          <input
            v-model="draft.network.proxy"
            placeholder="http://127.0.0.1:7890 或 socks5://127.0.0.1:7891"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">首选语言</span>
          <input
            v-model="draft.metadata.preferred_language"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">TMDB API Key / Read Access Token</span>
          <input
            v-model="draft.metadata.tmdb_api_key"
            type="password"
            placeholder="填写 TMDB Key（已保存密钥自动脱敏）"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">Bangumi Access Token（可选）</span>
          <input
            v-model="draft.metadata.bangumi_token"
            type="password"
            placeholder="可选，用于提高 Bangumi API 限额"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
      </div>

      <div v-if="Object.keys(testResults).length" class="flex flex-wrap gap-2 pt-1">
        <div
          v-for="(r, name) in testResults"
          :key="name"
          class="rounded-lg px-3 py-1.5 text-xs font-medium"
          :class="
            r.ok
              ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300'
              : 'bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300'
          "
        >
          {{ name.toUpperCase() }}: {{ r.message }} ({{ r.latency_ms }}ms)
        </div>
      </div>
    </section>

    <!-- Path Presets -->
    <section class="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center justify-between">
        <h3 class="text-sm font-semibold">常用源目录与归档目标预设</h3>
        <button
          class="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          @click="addPreset"
        >
          <Plus class="h-3.5 w-3.5" />
          添加预设
        </button>
      </div>
      <div v-for="(p, idx) in draft.paths.presets" :key="idx" class="flex flex-wrap gap-2">
        <input
          v-model="p.name"
          placeholder="名称"
          class="w-40 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-800"
        />
        <input
          v-model="p.path"
          placeholder="目录路径"
          class="min-w-0 flex-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono text-xs dark:border-slate-700 dark:bg-slate-800"
        />
        <select
          v-model="p.role"
          class="rounded-lg border border-slate-200 bg-slate-50 px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-800"
        >
          <option value="source">源目录</option>
          <option value="target">归档目标</option>
        </select>
        <button
          class="rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600 dark:hover:bg-red-950/50"
          @click="removePreset(idx)"
        >
          <Trash2 class="h-4 w-4" />
        </button>
      </div>
    </section>

    <!-- Rename Templates & Live Preview -->
    <section class="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center justify-between">
        <h3 class="text-sm font-semibold">重命名模板与安全策略</h3>
        <select
          v-model="draft.renamer.active_profile"
          class="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-800"
        >
          <option v-for="(prof, key) in draft.renamer.profiles" :key="key" :value="key">
            {{ prof.label || key }}
          </option>
        </select>
      </div>

      <div v-if="activeProfileObj" class="grid gap-3 md:grid-cols-2">
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">剧集总目录模板</span>
          <input
            v-model="activeProfileObj.tv_folder_template"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1 text-xs">
          <span class="text-slate-500">季目录模板</span>
          <input
            v-model="activeProfileObj.season_folder_template"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1 text-xs md:col-span-2">
          <span class="text-slate-500">单集文件名模板</span>
          <input
            v-model="activeProfileObj.episode_filename_template"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <div class="rounded-lg bg-slate-100 px-3 py-2 text-xs md:col-span-2 dark:bg-slate-800/80">
          <span class="text-slate-500">实时示例预览：</span>
          <span class="font-mono font-medium text-indigo-600 dark:text-indigo-300">{{ liveEpisodePreview }}</span>
        </div>
      </div>

      <div class="grid gap-3 md:grid-cols-3 text-xs">
        <label class="space-y-1">
          <span class="text-slate-500">最大文件名 UTF-8 字节上限</span>
          <input
            v-model.number="draft.renamer.max_filename_bytes"
            type="number"
            min="64"
            max="250"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800"
          />
        </label>
        <label class="space-y-1">
          <span class="text-slate-500">非法字符替换策略</span>
          <select
            v-model="draft.renamer.forbidden_char_mode"
            class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="unicode">转全角 Unicode（推荐）</option>
            <option value="space">替换为空格</option>
            <option value="remove">直接移除</option>
          </select>
        </label>
        <label class="flex items-center gap-2 pt-5">
          <input v-model="draft.renamer.normalize_brackets" type="checkbox" class="rounded text-indigo-600" />
          <span>字幕组括号 【】 统一转为 []</span>
        </label>
      </div>

      <label class="block space-y-1 text-xs">
        <span class="text-slate-500">BD 附带目录保护排除正则（匹配的子目录完整随行保留）</span>
        <input
          v-model="draft.renamer.exclude_folder_regex"
          class="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800"
        />
      </label>
    </section>

    <!-- Subtitle, Migration & Jellyfin -->
    <div class="grid gap-6 md:grid-cols-2">
      <section class="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 text-xs">
        <h3 class="text-sm font-semibold">字幕与跨盘迁移安全选项</h3>
        <div class="grid grid-cols-2 gap-3">
          <label class="space-y-1">
            <span class="text-slate-500">简体后缀</span>
            <input v-model="draft.subtitle.simplified_suffix" class="w-full rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800" />
          </label>
          <label class="space-y-1">
            <span class="text-slate-500">繁体后缀</span>
            <input v-model="draft.subtitle.traditional_suffix" class="w-full rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800" />
          </label>
        </div>
        <label class="flex items-center gap-2">
          <input v-model="draft.subtitle.add_default_to_simplified" type="checkbox" class="rounded text-indigo-600" />
          <span>简体字幕默认追加 .default（Jellyfin 自动挂载）</span>
        </label>
        <label class="flex items-center gap-2">
          <input v-model="draft.subtitle.convert_to_utf8" type="checkbox" class="rounded text-indigo-600" />
          <span>非 UTF-8 文本字幕自动转码为 UTF-8（含原字节备份）</span>
        </label>
        <label class="block space-y-1 pt-1">
          <span class="text-slate-500">跨盘移动完整性校验策略</span>
          <select v-model="draft.migration.verify_mode" class="w-full rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 dark:border-slate-700 dark:bg-slate-800">
            <option value="size">文件大小校验（极速）</option>
            <option value="fast_hash">头尾中采样 SHA-256（推荐平衡）</option>
            <option value="full_hash">全量 SHA-256（极致安全）</option>
          </select>
        </label>
        <label class="flex items-center gap-2">
          <input v-model="draft.migration.merge_existing_show_folder" type="checkbox" class="rounded text-indigo-600" />
          <span>目标已存在同名番剧目录时自动多季合并</span>
        </label>
      </section>

      <section class="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 text-xs">
        <div class="flex items-center justify-between">
          <h3 class="text-sm font-semibold">Jellyfin 联动刷新（可选）</h3>
          <button
            class="rounded border border-slate-200 px-2.5 py-1 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="runTest('jellyfin')"
          >
            测试 Jellyfin
          </button>
        </div>
        <label class="flex items-center gap-2">
          <input v-model="draft.jellyfin.enabled" type="checkbox" class="rounded text-indigo-600" />
          <span>启用 Jellyfin 刷新联动</span>
        </label>
        <label class="block space-y-1">
          <span class="text-slate-500">Jellyfin 地址</span>
          <input v-model="draft.jellyfin.url" placeholder="http://192.168.x.x:8096" class="w-full rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800" />
        </label>
        <label class="block space-y-1">
          <span class="text-slate-500">Jellyfin API Key</span>
          <input v-model="draft.jellyfin.api_key" type="password" class="w-full rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-mono dark:border-slate-700 dark:bg-slate-800" />
        </label>
        <label class="flex items-center gap-2">
          <input v-model="draft.jellyfin.auto_refresh_after_job" type="checkbox" class="rounded text-indigo-600" />
          <span>迁移/改名完成后自动触发局部增量刷新</span>
        </label>
      </section>
    </div>
  </div>
</template>
