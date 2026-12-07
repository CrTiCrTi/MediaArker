<script setup lang="ts">
import { ref, watch } from 'vue'
import { Hash, Search, X } from 'lucide-vue-next'
import { api, type MediaMetadata, type SearchCandidate } from '../api/client'
import { useSettingsStore } from '../stores/settings'

const settingsStore = useSettingsStore()

const props = defineProps<{
  open: boolean
  initialQuery?: string
  initialMediaType?: 'tv' | 'movie'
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

watch(
  () => props.open,
  (val) => {
    if (val) {
      query.value = props.initialQuery || ''
      mediaType.value = props.initialMediaType || 'tv'
      // Default to Bangumi if TMDB API Key is not configured yet
      source.value = settingsStore.config?.metadata.tmdb_api_key ? 'tmdb' : 'bangumi'
      results.value = []
      error.value = null
    }
  },
)

async function doSearch() {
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
      class="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900"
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
          <div class="relative flex-1">
            <Search class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              v-model="query"
              placeholder="输入番剧/电影中文名、日文原名或英文名..."
              class="w-full rounded-lg border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-sm focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              @keyup.enter="doSearch"
            />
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
                <span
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
