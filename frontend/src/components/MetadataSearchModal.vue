<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { onClickOutside } from '@vueuse/core'
import { ChevronDown, ExternalLink, Hash, Search, X } from 'lucide-vue-next'
import { api, metadataSourceUrl, type MediaMetadata, type SearchCandidate } from '../api/client'
import { useSettingsStore } from '../stores/settings'

const settingsStore = useSettingsStore()

const props = defineProps<{
  open: boolean
  initialQuery?: string
  initialMediaType?: 'tv' | 'movie'
  suggestedQueries?: string[]
}>()

const emit = defineEmits<{
  close: []
  pickCandidate: [candidate: SearchCandidate]
  pickDetail: [meta: MediaMetadata]
}>()

const query = ref('')
const directId = ref('')
const source = ref<'tmdb' | 'bangumi'>('tmdb')
const mediaType = ref<'tv' | 'movie'>('tv')
const loading = ref(false)
const error = ref<string | null>(null)
const results = ref<SearchCandidate[]>([])
const showDropdown = ref(false)
const comboboxRef = ref<HTMLElement | null>(null)

onClickOutside(comboboxRef, () => {
  showDropdown.value = false
})

const allSuggestions = computed(() => {
  const list: string[] = []
  const seen = new Set<string>()
  const push = (val?: string) => {
    const trimmed = (val || '').trim()
    if (!trimmed) return
    const key = trimmed.toLowerCase()
    if (!seen.has(key)) {
      seen.add(key)
      list.push(trimmed)
    }
  }
  for (const q of props.suggestedQueries || []) {
    push(q)
  }
  push(props.initialQuery)
  return list
})

watch(
  () => props.open,
  (val) => {
    if (val) {
      query.value = props.initialQuery || (props.suggestedQueries?.[0] ?? '')
      mediaType.value = props.initialMediaType || 'tv'
      // Default to Bangumi if TMDB API Key is not configured yet
      source.value = settingsStore.config?.metadata.tmdb_api_key ? 'tmdb' : 'bangumi'
      results.value = []
      error.value = null
      showDropdown.value = false
    }
  },
)

function selectSuggestion(q: string) {
  query.value = q
  showDropdown.value = false
  doSearch()
}

async function doSearch() {
  showDropdown.value = false
  if (!query.value.trim()) return
  loading.value = true
  error.value = null
  try {
    results.value = await api.searchMetadata({
      query: query.value.trim(),
      media_type: mediaType.value,
      source: source.value,
      force_refresh: true,
    })
    if (results.value.length === 0) {
      error.value = '未找到匹配条目，请尝试换关键词或切换数据源（TMDB / Bangumi）'
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

async function lockById() {
  if (!directId.value.trim()) return
  loading.value = true
  error.value = null
  try {
    const detail = await api.getMetadataDetail({
      source: source.value,
      source_id: directId.value.trim(),
      media_type: mediaType.value,
      force_refresh: true,
    })
    emit('pickDetail', detail)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
  >
    <div
      class="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900"
    >
      <div class="flex items-center justify-between border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
        <h3 class="text-base font-semibold">元数据搜索 / ID 精准锁定</h3>
        <button
          class="rounded-lg p-1 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
          @click="emit('close')"
        >
          <X class="h-5 w-5" />
        </button>
      </div>

      <div class="space-y-3 border-b border-slate-200 p-4 dark:border-slate-800">
        <div class="flex flex-wrap items-center gap-2">
          <div class="inline-flex rounded-lg border border-slate-200 p-0.5 dark:border-slate-700">
            <button
              :class="[
                'rounded-md px-3 py-1 text-xs font-medium',
                source === 'tmdb'
                  ? 'bg-indigo-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800',
              ]"
              @click="source = 'tmdb'"
            >
              TMDB
            </button>
            <button
              :class="[
                'rounded-md px-3 py-1 text-xs font-medium',
                source === 'bangumi'
                  ? 'bg-pink-600 text-white'
                  : 'text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800',
              ]"
              @click="source = 'bangumi'"
            >
              Bangumi
            </button>
          </div>

          <select
            v-model="mediaType"
            class="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-800"
          >
            <option value="tv">动漫 / 电视剧</option>
            <option value="movie">电影 / 剧场版</option>
          </select>
        </div>

        <div class="flex gap-2">
          <div ref="comboboxRef" class="relative flex-1">
            <Search class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              v-model="query"
              placeholder="输入番剧/电影中文名、日文原名或英文名，或点右侧下拉选候选词..."
              class="w-full rounded-lg border border-slate-200 bg-slate-50 py-2 pl-9 pr-14 text-sm focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              @focus="showDropdown = allSuggestions.length > 0"
              @keyup.enter="doSearch"
              @keyup.esc="showDropdown = false"
            />
            <div class="absolute right-1.5 top-1/2 flex -translate-y-1/2 items-center gap-0.5">
              <button
                v-if="query"
                type="button"
                title="清空输入"
                class="rounded p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-600 dark:hover:bg-slate-700 dark:hover:text-slate-200"
                @click="query = ''"
              >
                <X class="h-3.5 w-3.5" />
              </button>
              <button
                v-if="allSuggestions.length"
                type="button"
                title="选择扫描提取的候选关键词"
                class="rounded p-1 text-slate-400 hover:bg-slate-200 hover:text-slate-700 dark:hover:bg-slate-700 dark:hover:text-slate-200"
                @click="showDropdown = !showDropdown"
              >
                <ChevronDown
                  class="h-4 w-4 transition-transform"
                  :class="showDropdown ? 'rotate-180' : ''"
                />
              </button>
            </div>

            <div
              v-if="showDropdown && allSuggestions.length"
              class="absolute left-0 right-0 top-full z-30 mt-1 max-h-60 overflow-y-auto rounded-lg border border-slate-200 bg-white py-1 shadow-xl dark:border-slate-700 dark:bg-slate-800"
            >
              <div class="px-3 py-1 text-[11px] font-medium text-slate-400">
                候选搜索关键词（点击即搜，也可直接手动输入）
              </div>
              <button
                v-for="item in allSuggestions"
                :key="item"
                type="button"
                class="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-sm transition hover:bg-indigo-50 hover:text-indigo-700 dark:hover:bg-indigo-950/60 dark:hover:text-indigo-300"
                :class="
                  item === query
                    ? 'bg-indigo-50/70 font-medium text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300'
                    : 'text-slate-700 dark:text-slate-200'
                "
                @mousedown.prevent="selectSuggestion(item)"
              >
                <span class="truncate">{{ item }}</span>
                <span
                  v-if="item === query"
                  class="shrink-0 text-[10px] text-indigo-500"
                >
                  当前
                </span>
              </button>
            </div>
          </div>
          <button
            :disabled="loading"
            class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            @click="doSearch"
          >
            搜索
          </button>
        </div>

        <div class="flex items-center gap-2">
          <div class="relative flex-1">
            <Hash class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              v-model="directId"
              :placeholder="`直接粘贴 ${source.toUpperCase()} ID 精准锁定（如 209867）`"
              class="w-full rounded-lg border border-slate-200 bg-slate-50 py-1.5 pl-9 pr-3 text-xs font-mono focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              @keyup.enter="lockById"
            />
          </div>
          <button
            :disabled="loading || !directId.trim()"
            class="rounded-lg border border-indigo-500 px-3 py-1.5 text-xs font-medium text-indigo-600 hover:bg-indigo-50 disabled:opacity-40 dark:text-indigo-400 dark:hover:bg-indigo-950/40"
            @click="lockById"
          >
            按 ID 锁定
          </button>
        </div>
      </div>

      <div class="flex-1 overflow-y-auto p-4">
        <div v-if="loading" class="py-10 text-center text-sm text-slate-400">正在查询元数据...</div>
        <div v-else-if="error" class="rounded-lg bg-amber-50 p-3 text-xs text-amber-700 dark:bg-amber-950/50 dark:text-amber-300">
          {{ error }}
        </div>
        <div v-else class="space-y-2.5">
          <button
            v-for="item in results"
            :key="item.source + item.source_id"
            class="flex w-full items-start gap-3 rounded-xl border border-slate-200 p-3 text-left transition hover:border-indigo-400 hover:bg-indigo-50/40 dark:border-slate-800 dark:hover:border-indigo-500 dark:hover:bg-indigo-950/30"
            @click="emit('pickCandidate', item)"
          >
            <img
              v-if="item.poster_url"
              :src="item.poster_url"
              alt=""
              class="h-20 w-14 shrink-0 rounded-md object-cover bg-slate-200 dark:bg-slate-800"
            />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2">
                <span class="font-semibold text-sm truncate">{{ item.title }}</span>
                <span
                  v-if="item.year"
                  class="rounded bg-slate-100 px-1.5 py-0.5 text-xs font-mono text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                >
                  {{ item.year }}
                </span>
                <a
                  v-if="metadataSourceUrl(item.source, item.source_id, item.media_type)"
                  :href="metadataSourceUrl(item.source, item.source_id, item.media_type)!"
                  target="_blank"
                  rel="noopener noreferrer"
                  title="在新标签页打开详情页"
                  class="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase transition hover:underline"
                  :class="item.source === 'tmdb' ? 'bg-indigo-100 text-indigo-700 hover:bg-indigo-200 dark:bg-indigo-950 dark:text-indigo-300 dark:hover:bg-indigo-900' : 'bg-pink-100 text-pink-700 hover:bg-pink-200 dark:bg-pink-950 dark:text-pink-300 dark:hover:bg-pink-900'"
                  @click.stop
                >
                  {{ item.source }} #{{ item.source_id }}
                  <ExternalLink class="h-2.5 w-2.5" />
                </a>
                <span
                  v-else
                  class="rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase"
                  :class="item.source === 'tmdb' ? 'bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300' : 'bg-pink-100 text-pink-700 dark:bg-pink-950 dark:text-pink-300'"
                >
                  {{ item.source }} #{{ item.source_id }}
                </span>
              </div>
              <div v-if="item.original_title && item.original_title !== item.title" class="mt-0.5 text-xs text-slate-500">
                {{ item.original_title }}
              </div>
              <p v-if="item.overview" class="mt-1 line-clamp-2 text-xs text-slate-500 dark:text-slate-400">
                {{ item.overview }}
              </p>
            </div>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
