<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { AlertTriangle, ChevronDown, ChevronRight, History, RotateCcw, X } from 'lucide-vue-next'
import { api, formatBytes, type TaskBatchDetail, type TaskBatchSummary, type UndoPreview } from '../api/client'

const batches = ref<TaskBatchSummary[]>([])
const expandedId = ref<string | null>(null)
const detail = ref<TaskBatchDetail | null>(null)
const loading = ref(false)
const undoModal = ref<UndoPreview | null>(null)
const undoing = ref(false)
const notice = ref<string | null>(null)

async function loadHistory() {
  loading.value = true
  try {
    batches.value = await api.listHistory()
  } finally {
    loading.value = false
  }
}

async function toggleExpand(batchId: string) {
  if (expandedId.value === batchId) {
    expandedId.value = null
    detail.value = null
    return
  }
  expandedId.value = batchId
  detail.value = await api.getJobDetail(batchId)
}

async function openUndoPreview(batchId: string) {
  notice.value = null
  try {
    undoModal.value = await api.previewUndo(batchId)
  } catch (e) {
    notice.value = `无法预览回滚：${e instanceof Error ? e.message : String(e)}`
  }
}

async function confirmUndo() {
  if (!undoModal.value || !undoModal.value.can_undo) return
  undoing.value = true
  try {
    const res = await api.executeUndo(undoModal.value.batch_id)
    notice.value = `回滚完成！已安全还原 ${res.restored_items} 条操作记录。`
    undoModal.value = null
    await loadHistory()
    if (expandedId.value === res.batch_id) {
      detail.value = await api.getJobDetail(res.batch_id)
    }
  } catch (e) {
    notice.value = `回滚失败：${e instanceof Error ? e.message : String(e)}`
  } finally {
    undoing.value = false
  }
}

onMounted(() => {
  void loadHistory()
})
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex items-center gap-2">
        <History class="h-5 w-5 text-indigo-500" />
        <h2 class="text-base font-semibold">操作审计历史与一键回滚（Undo）</h2>
      </div>
      <button
        class="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
        @click="loadHistory"
      >
        刷新
      </button>
    </div>

    <div
      v-if="notice"
      class="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-700 dark:border-indigo-900 dark:bg-indigo-950/50 dark:text-indigo-300"
    >
      {{ notice }}
    </div>

    <div class="space-y-3">
      <div v-if="loading" class="py-12 text-center text-sm text-slate-400">加载历史中...</div>
      <div v-else-if="batches.length === 0" class="rounded-xl border border-slate-200 bg-white py-12 text-center text-sm text-slate-400 dark:border-slate-800 dark:bg-slate-900">
        暂无执行历史
      </div>

      <div
        v-for="b in batches"
        :key="b.batch_id"
        class="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900"
      >
        <div class="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <button class="flex items-center gap-2 text-left" @click="toggleExpand(b.batch_id)">
            <ChevronDown v-if="expandedId === b.batch_id" class="h-4 w-4 text-slate-400" />
            <ChevronRight v-else class="h-4 w-4 text-slate-400" />
            <div>
              <div class="flex items-center gap-2">
                <span class="font-semibold text-sm">{{ b.summary_title || b.batch_id.slice(0, 10) }}</span>
                <span class="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] dark:bg-slate-800">{{ b.mode }}</span>
                <span
                  class="rounded px-2 py-0.5 text-[11px] font-medium"
                  :class="
                    b.status === 'undone'
                      ? 'bg-purple-100 text-purple-700 dark:bg-purple-950 dark:text-purple-300'
                      : 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300'
                  "
                >
                  {{ b.status }}
                </span>
              </div>
              <div class="mt-0.5 text-xs text-slate-400 font-mono">
                Batch {{ b.batch_id.slice(0, 12) }} · {{ b.completed_files }}/{{ b.total_files }} 项 ({{ formatBytes(b.processed_bytes) }}) · {{ b.created_at.slice(0, 19).replace('T', ' ') }}
              </div>
            </div>
          </button>

          <button
            v-if="b.status !== 'undone'"
            class="flex items-center gap-1.5 rounded-lg border border-amber-400 px-3 py-1.5 text-xs font-medium text-amber-700 hover:bg-amber-50 dark:border-amber-700 dark:text-amber-300 dark:hover:bg-amber-950/40"
            @click="openUndoPreview(b.batch_id)"
          >
            <RotateCcw class="h-3.5 w-3.5" />
            预览并回滚
          </button>
        </div>

        <div
          v-if="expandedId === b.batch_id && detail"
          class="border-t border-slate-200 bg-slate-50/70 p-3 dark:border-slate-800 dark:bg-slate-950/40"
        >
          <div class="overflow-x-auto">
            <table class="w-full text-left text-xs">
              <thead class="text-slate-400">
                <tr>
                  <th class="px-2 py-1.5 w-24">动作</th>
                  <th class="px-2 py-1.5">原路径</th>
                  <th class="px-2 py-1.5">新路径</th>
                  <th class="px-2 py-1.5 w-20">状态</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-200/70 dark:divide-slate-800">
                <tr v-for="item in detail.items" :key="item.id">
                  <td class="px-2 py-1.5 font-mono">{{ item.action }}</td>
                  <td class="px-2 py-1.5 font-mono text-slate-500">{{ item.src_path }}</td>
                  <td class="px-2 py-1.5 font-mono text-indigo-700 dark:text-indigo-300">{{ item.dst_path }}</td>
                  <td class="px-2 py-1.5">{{ item.status }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <!-- Undo Preview Confirmation Modal -->
    <div
      v-if="undoModal"
      class="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
    >
      <div class="w-full max-w-lg rounded-xl border border-slate-200 bg-white p-5 shadow-2xl dark:border-slate-700 dark:bg-slate-900">
        <div class="flex items-center justify-between pb-3">
          <h3 class="text-base font-semibold">回滚预检（Undo Preview）</h3>
          <button class="rounded p-1 hover:bg-slate-100 dark:hover:bg-slate-800" @click="undoModal = null">
            <X class="h-4 w-4" />
          </button>
        </div>

        <div class="space-y-3 text-sm">
          <p class="text-slate-600 dark:text-slate-300">
            待还原记录数：<span class="font-mono font-semibold">{{ undoModal.items_to_restore }}</span> 条（模式：{{ undoModal.mode }}）
          </p>
          <div
            v-if="undoModal.involves_cross_disk_move"
            class="flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
          >
            <AlertTriangle class="h-4 w-4 shrink-0" />
            <span>该批次涉及跨盘安全移动，回滚将执行反向流式复制校验后再清理归档端文件。</span>
          </div>
          <div
            v-if="undoModal.conflicts.length"
            class="space-y-1 rounded-lg bg-red-50 p-3 text-xs text-red-700 dark:bg-red-950/60 dark:text-red-300"
          >
            <div class="font-semibold">检测到回滚冲突，已阻止执行以保护数据：</div>
            <ul class="list-disc pl-4 space-y-0.5">
              <li v-for="c in undoModal.conflicts" :key="c.item_id + c.reason">{{ c.reason }}</li>
            </ul>
          </div>
        </div>

        <div class="mt-5 flex justify-end gap-2">
          <button
            class="rounded-lg border border-slate-300 px-3.5 py-1.5 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="undoModal = null"
          >
            取消
          </button>
          <button
            :disabled="!undoModal.can_undo || undoing"
            class="rounded-lg bg-amber-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-40"
            @click="confirmUndo"
          >
            {{ undoing ? '正在回滚...' : '确认一键回滚' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
