<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { ArrowUp, Folder, HardDrive, X } from 'lucide-vue-next'
import { api, type FsEntryItem, type FsRootItem, type PathPreset } from '../api/client'

const props = defineProps<{
  open: boolean
  title?: string
  initialPath?: string
}>()

const emit = defineEmits<{
  close: []
  select: [path: string]
}>()

const roots = ref<FsRootItem[]>([])
const presets = ref<PathPreset[]>([])
const currentPath = ref('')
const parentPath = ref<string | null>(null)
const entries = ref<FsEntryItem[]>([])
const loading = ref(false)
const error = ref<string | null>(null)

async function loadRoots() {
  try {
    const res = await api.getFsRoots()
    roots.value = res.roots
    presets.value = res.presets
    const start = props.initialPath || res.presets[0]?.path || res.roots[0]?.path
    if (start) await browse(start)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
}

async function browse(target: string) {
  loading.value = true
  error.value = null
  try {
    const res = await api.listFs(target)
    currentPath.value = res.current_path
    parentPath.value = res.parent_path
    entries.value = res.entries
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

watch(
  () => props.open,
  (val) => {
    if (val) void loadRoots()
  },
)

onMounted(() => {
  if (props.open) void loadRoots()
})
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
  >
    <div
      class="flex h-[540px] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-2xl dark:border-slate-700 dark:bg-slate-900"
    >
      <div class="flex items-center justify-between border-b border-slate-200 px-5 py-3.5 dark:border-slate-800">
        <h3 class="text-base font-semibold">{{ title || '选择目录' }}</h3>
        <button
          class="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-slate-800"
          @click="emit('close')"
        >
          <X class="h-5 w-5" />
        </button>
      </div>

      <div class="flex min-h-0 flex-1">
        <!-- Left roots & presets -->
        <div class="w-48 shrink-0 overflow-y-auto border-r border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950/60">
          <div v-if="presets.length" class="mb-4">
            <div class="mb-1.5 px-2 text-xs font-medium uppercase tracking-wider text-slate-400">
              路径预设
            </div>
            <button
              v-for="p in presets"
              :key="p.name + p.path"
              class="mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-indigo-50 hover:text-indigo-700 dark:hover:bg-indigo-950/50 dark:hover:text-indigo-300"
              @click="browse(p.path)"
            >
              <Folder class="h-3.5 w-3.5 shrink-0 text-indigo-500" />
              <span class="truncate">{{ p.name }}</span>
            </button>
          </div>
          <div>
            <div class="mb-1.5 px-2 text-xs font-medium uppercase tracking-wider text-slate-400">
              可用根目录
            </div>
            <button
              v-for="r in roots"
              :key="r.path"
              class="mb-1 flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-slate-200/70 dark:hover:bg-slate-800"
              @click="browse(r.path)"
            >
              <HardDrive class="h-3.5 w-3.5 shrink-0 text-slate-500" />
              <span class="truncate">{{ r.name }}</span>
            </button>
          </div>
        </div>

        <!-- Right directory listing -->
        <div class="flex min-w-0 flex-1 flex-col">
          <div class="flex items-center gap-2 border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
            <button
              :disabled="!parentPath"
              class="rounded-md border border-slate-200 px-2 py-1 text-xs hover:bg-slate-100 disabled:opacity-40 dark:border-slate-700 dark:hover:bg-slate-800"
              @click="parentPath && browse(parentPath)"
            >
              <ArrowUp class="h-3.5 w-3.5" />
            </button>
            <input
              v-model="currentPath"
              class="min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-mono dark:border-slate-700 dark:bg-slate-800"
              @keyup.enter="browse(currentPath)"
            />
            <button
              class="rounded-md bg-slate-100 px-2.5 py-1 text-xs font-medium hover:bg-slate-200 dark:bg-slate-800 dark:hover:bg-slate-700"
              @click="browse(currentPath)"
            >
              跳转
            </button>
          </div>

          <div v-if="error" class="bg-red-50 px-4 py-2 text-xs text-red-600 dark:bg-red-950/50 dark:text-red-400">
            {{ error }}
          </div>

          <div class="flex-1 overflow-y-auto p-2">
            <div v-if="loading" class="py-12 text-center text-sm text-slate-400">加载目录中...</div>
            <div v-else-if="entries.length === 0" class="py-12 text-center text-sm text-slate-400">
              当前目录为空
            </div>
            <div v-else class="space-y-0.5">
              <button
                v-for="e in entries"
                :key="e.path"
                :disabled="!e.is_dir"
                class="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition hover:bg-slate-100 disabled:cursor-default disabled:opacity-55 dark:hover:bg-slate-800"
                @click="e.is_dir && browse(e.path)"
              >
                <Folder v-if="e.is_dir" class="h-4 w-4 shrink-0 text-amber-500" />
                <span v-else class="inline-block h-4 w-4 shrink-0 text-center text-xs text-slate-400">·</span>
                <span class="truncate">{{ e.name }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>

      <div class="flex items-center justify-between border-t border-slate-200 bg-slate-50 px-5 py-3 dark:border-slate-800 dark:bg-slate-950/60">
        <span class="truncate font-mono text-xs text-slate-500">{{ currentPath }}</span>
        <div class="flex shrink-0 gap-2">
          <button
            class="rounded-lg border border-slate-300 px-3.5 py-1.5 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="emit('close')"
          >
            取消
          </button>
          <button
            :disabled="!currentPath"
            class="rounded-lg bg-indigo-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
            @click="emit('select', currentPath)"
          >
            选择此目录
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
