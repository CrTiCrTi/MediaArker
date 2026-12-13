<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useDark, useStorage, useToggle } from '@vueuse/core'
import {
  Activity,
  Film,
  FolderInput,
  History,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Settings,
  Sun,
  Wand2,
} from 'lucide-vue-next'
import { useJobsStore } from './stores/jobs'
import { useSettingsStore } from './stores/settings'
import ArchiveView from './views/ArchiveView.vue'
import HistoryView from './views/HistoryView.vue'
import JobsView from './views/JobsView.vue'
import SettingsView from './views/SettingsView.vue'
import WorkspaceView from './views/WorkspaceView.vue'

type TabKey = 'workspace' | 'archive' | 'jobs' | 'history' | 'settings'

const activeTab = ref<TabKey>('workspace')
const sidebarCollapsed = useStorage('mediaarker-sidebar-collapsed', false)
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
  { key: 'archive', label: '归档搬运', icon: FolderInput },
  { key: 'jobs', label: '后台任务', icon: Activity },
  { key: 'history', label: '历史与回滚', icon: History },
  { key: 'settings', label: '系统设置', icon: Settings },
]
</script>

<template>
  <div class="flex h-screen overflow-hidden bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
    <!-- Collapsible Left Sidebar -->
    <aside
      class="flex h-full shrink-0 flex-col border-r border-slate-200 bg-white transition-all duration-200 dark:border-slate-800 dark:bg-slate-900"
      :class="sidebarCollapsed ? 'w-16' : 'w-56'"
    >
      <div
        class="flex items-center border-b border-slate-200 py-4 dark:border-slate-800"
        :class="sidebarCollapsed ? 'justify-center px-2' : 'justify-between px-4'"
      >
        <div v-if="!sidebarCollapsed" class="flex items-center gap-2.5 overflow-hidden">
          <div class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white shadow-sm">
            <Film class="h-4 w-4" />
          </div>
          <div class="truncate">
            <div class="text-sm font-bold tracking-tight">MediaArker</div>
            <div class="text-[10px] text-slate-400">Zero Clutter · Jellyfin</div>
          </div>
        </div>
        <button
          :title="sidebarCollapsed ? '展开侧边栏' : '折叠侧边栏'"
          class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          @click="sidebarCollapsed = !sidebarCollapsed"
        >
          <PanelLeftOpen v-if="sidebarCollapsed" class="h-4 w-4" />
          <PanelLeftClose v-else class="h-4 w-4" />
        </button>
      </div>

      <nav class="flex-1 space-y-1 p-2.5">
        <button
          v-for="item in navItems"
          :key="item.key"
          :title="sidebarCollapsed ? item.label : undefined"
          class="flex w-full items-center rounded-lg py-2.5 text-sm font-medium transition"
          :class="[
            sidebarCollapsed ? 'justify-center px-2' : 'gap-2.5 px-3',
            activeTab === item.key
              ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-950/60 dark:text-indigo-300'
              : 'text-slate-600 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800',
          ]"
          @click="activeTab = item.key"
        >
          <component :is="item.icon" class="h-4 w-4 shrink-0" />
          <span v-if="!sidebarCollapsed" class="truncate">{{ item.label }}</span>
        </button>
      </nav>

      <div class="border-t border-slate-200 p-2.5 dark:border-slate-800">
        <button
          :title="isDark ? '切换明亮模式' : '切换暗黑模式'"
          class="flex w-full items-center rounded-lg py-2 text-xs font-medium text-slate-500 hover:bg-slate-100 dark:text-slate-400 dark:hover:bg-slate-800"
          :class="sidebarCollapsed ? 'justify-center px-2' : 'justify-between px-3'"
          @click="toggleDark()"
        >
          <span v-if="!sidebarCollapsed">{{ isDark ? '暗黑模式' : '明亮模式' }}</span>
          <Sun v-if="isDark" class="h-4 w-4 text-amber-400" />
          <Moon v-else class="h-4 w-4 text-slate-500" />
        </button>
      </div>
    </aside>

    <!-- Main Content -->
    <main class="min-w-0 flex-1 overflow-y-auto p-6">
      <div class="mx-auto max-w-7xl">
        <WorkspaceView v-if="activeTab === 'workspace'" @navigate="(t) => (activeTab = t)" />
        <ArchiveView v-else-if="activeTab === 'archive'" @navigate="(t) => (activeTab = t)" />
        <JobsView v-else-if="activeTab === 'jobs'" />
        <HistoryView v-else-if="activeTab === 'history'" />
        <SettingsView v-else-if="activeTab === 'settings'" />
      </div>
    </main>
  </div>
</template>
