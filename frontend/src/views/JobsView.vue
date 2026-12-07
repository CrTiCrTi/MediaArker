<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Activity, RefreshCw, RotateCw, Square, Wifi, WifiOff } from 'lucide-vue-next'
import { formatBytes } from '../api/client'
import { useJobsStore } from '../stores/jobs'

const jobsStore = useJobsStore()

const activeLiveJobs = computed(() => Object.values(jobsStore.liveJobs))

onMounted(() => {
  jobsStore.connectSse()
  void jobsStore.refreshBatches()
})

function statusBadge(status: string): string {
  const map: Record<string, string> = {
    completed: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300',
    running: 'bg-indigo-100 text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300',
    pending: 'bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300',
    cancelled: 'bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300',
    interrupted: 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300',
    failed: 'bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300',
    partial_failed: 'bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300',
    undone: 'bg-purple-100 text-purple-700 dark:bg-purple-950 dark:text-purple-300',
  }
  return map[status] || 'bg-slate-100 text-slate-600'
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center gap-3">
        <Activity class="h-5 w-5 text-indigo-500" />
        <h2 class="text-base font-semibold">后台任务监控中心</h2>
        <span
          class="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium"
          :class="
            jobsStore.connected
              ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300'
              : 'bg-amber-50 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300'
          "
        >
          <Wifi v-if="jobsStore.connected" class="h-3.5 w-3.5" />
          <WifiOff v-else class="h-3.5 w-3.5" />
          {{ jobsStore.connected ? 'SSE 实时推送已连接' : '连接中...' }}
        </span>
      </div>
      <button
        class="flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
        @click="jobsStore.refreshBatches()"
      >
        <RefreshCw class="h-3.5 w-3.5" />
        刷新列表
      </button>
    </div>

    <!-- Live SSE Active Jobs -->
    <div v-if="activeLiveJobs.length" class="space-y-3">
      <h3 class="text-xs font-semibold uppercase tracking-wider text-slate-400">实时运行状态</h3>
      <div
        v-for="job in activeLiveJobs"
        :key="job.batch_id"
        class="space-y-2.5 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900"
      >
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <span class="font-semibold text-sm">{{ job.summary_title || job.batch_id.slice(0, 8) }}</span>
            <span class="rounded px-2 py-0.5 text-xs font-medium" :class="statusBadge(job.status)">
              {{ job.status }}
            </span>
          </div>
          <div class="flex items-center gap-3 text-xs text-slate-500">
            <span v-if="job.speed_mbps">{{ job.speed_mbps }} MB/s</span>
            <span v-if="job.eta_seconds !== null && job.eta_seconds !== undefined">ETA {{ job.eta_seconds }}s</span>
            <button
              v-if="job.status === 'running' || job.status === 'pending'"
              class="flex items-center gap-1 rounded-md border border-red-300 px-2.5 py-1 text-red-600 hover:bg-red-50 dark:border-red-900 dark:text-red-400 dark:hover:bg-red-950/50"
              @click="jobsStore.cancelJob(job.batch_id)"
            >
              <Square class="h-3 w-3" />
              安全取消
            </button>
          </div>
        </div>

        <div class="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
          <div
            class="h-full rounded-full bg-indigo-600 transition-all duration-300"
            :style="{ width: `${job.progress_percent}%` }"
          />
        </div>

        <div class="flex flex-wrap items-center justify-between text-xs text-slate-500">
          <span class="truncate font-mono">{{ job.current_file || '等待调度...' }}</span>
          <span class="font-mono">
            {{ job.completed_files }}/{{ job.total_files }} 项 · {{ formatBytes(job.processed_bytes) }} /
            {{ formatBytes(job.total_bytes) }} ({{ job.progress_percent }}%)
          </span>
        </div>

        <div v-if="job.jellyfin_notice" class="text-xs text-emerald-600 dark:text-emerald-400">
          Jellyfin: {{ job.jellyfin_notice.message }}
        </div>
      </div>
    </div>

    <!-- All Persisted Job Batches -->
    <div class="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div v-if="jobsStore.batches.length === 0" class="py-12 text-center text-sm text-slate-400">
        暂无任务记录
      </div>
      <table v-else class="w-full text-left text-xs">
        <thead class="border-b border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-800 dark:bg-slate-950/50">
          <tr>
            <th class="px-4 py-2.5">批次</th>
            <th class="px-4 py-2.5">模式</th>
            <th class="px-4 py-2.5">进度</th>
            <th class="px-4 py-2.5">状态</th>
            <th class="px-4 py-2.5">创建时间</th>
            <th class="px-4 py-2.5 text-right">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-100 dark:divide-slate-800">
          <tr v-for="b in jobsStore.batches" :key="b.batch_id">
            <td class="px-4 py-2.5">
              <div class="font-medium">{{ b.summary_title || '-' }}</div>
              <div class="font-mono text-[11px] text-slate-400">{{ b.batch_id.slice(0, 12) }}</div>
            </td>
            <td class="px-4 py-2.5 font-mono">{{ b.mode }}</td>
            <td class="px-4 py-2.5 font-mono">
              {{ b.completed_files }}/{{ b.total_files }} ({{ formatBytes(b.processed_bytes) }})
            </td>
            <td class="px-4 py-2.5">
              <span class="rounded px-2 py-0.5 text-[11px] font-medium" :class="statusBadge(b.status)">
                {{ b.status }}
              </span>
            </td>
            <td class="px-4 py-2.5 text-slate-500">{{ b.created_at.slice(0, 19).replace('T', ' ') }}</td>
            <td class="px-4 py-2.5 text-right">
              <button
                v-if="['interrupted', 'failed', 'partial_failed', 'cancelled'].includes(b.status)"
                class="inline-flex items-center gap-1 rounded-md border border-indigo-400 px-2.5 py-1 text-indigo-600 hover:bg-indigo-50 dark:text-indigo-400 dark:hover:bg-indigo-950/40"
                @click="jobsStore.retryJob(b.batch_id)"
              >
                <RotateCw class="h-3 w-3" />
                续跑剩余
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
