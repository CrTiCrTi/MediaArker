<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useDark, useToggle } from '@vueuse/core'
import { Activity, Film, History, Moon, Settings, Sun, Wand2 } from 'lucide-vue-next'
import { useJobsStore } from './stores/jobs'
import { useSettingsStore } from './stores/settings'
import HistoryView from './views/HistoryView.vue'
import JobsView from './views/JobsView.vue'
import SettingsView from './views/SettingsView.vue'
import WorkspaceView from './views/WorkspaceView.vue'

type TabKey = 'workspace' | 'jobs' | 'history' | 'settings'

const activeTab = ref<TabKey>('workspace')
const isDark = useDark()
const toggleDark = useToggle(isDark)

const settingsStore = useSettingsStore()
const jobsStore = useJobsStore()

onMounted(() => {
  void settingsStore.load()
  jobsStore.connectSse()
})

const navItems: { key: TabKey; label: string; icon: typeof Wand2 }[] = [
  { key: 'workspace', label: '整理工作台', icon: Wand2 },
  { key: 'jobs', label: '后台任务', icon: Activity },
  { key: 'history', label: '历史与回滚', icon: History },
  { key: 'settings', label: '系统设置', icon: Settings },
]
</script>

<template>
  <div class="flex min-h-screen bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
    <!-- Left Sidebar -->
    <aside class="flex w-56 shrink-0 flex-col border-r border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
        <div class="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
          <Film class="h-4 w-4" />
        </div>
        <div>
          <div class="text-sm font-bold tracking-tight">MediaArker</div>
          <div class="text-[10px] text-slate-400">Zero Clutter · Jellyfin</div>
        </div>
      </div>

      <nav class="flex-1 space-y-1 p-3">
        <button
          v-for="item in navItems"
          :key="item.key"
          class="flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 text-sm font-medium transition"
          :class="
            activeTab === item.key
              ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300'
              : 'text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800'
          "
          @click="activeTab = item.key"
        >
          <component :is="item.icon" class="h-4 w-4" />
          <span>{{ item.label }}</span>
        </button>
      </nav>

      <div class="border-t border-slate-200 p-3 dark:border-slate-800">
        <button
          class="flex w-full items-center justify-between rounded-lg px-3 py-2 text-xs font-medium text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
          @click="toggleDark()"
        >
          <span>{{ isDark ? '暗黑模式' : '明亮模式' }}</span>
          <Sun v-if="isDark" class="h-4 w-4 text-amber-400" />
          <Moon v-else class="h-4 w-4 text-slate-500" />
        </button>
      </div>
    </aside>

    <!-- Main Content -->
    <main class="min-w-0 flex-1 overflow-y-auto p-6">
      <div class="mx-auto max-w-6xl">
        <WorkspaceView v-if="activeTab === 'workspace'" @navigate="(t) => (activeTab = t)" />
        <JobsView v-else-if="activeTab === 'jobs'" />
        <HistoryView v-else-if="activeTab === 'history'" />
        <SettingsView v-else-if="activeTab === 'settings'" />
      </div>
    </main>
  </div>
</template>
