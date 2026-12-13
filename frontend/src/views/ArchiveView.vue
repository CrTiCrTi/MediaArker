<script setup lang="ts">
import { computed, ref } from 'vue'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FolderOpen,
  HardDrive,
  Play,
  RefreshCw,
  XCircle,
} from 'lucide-vue-next'
import { api, formatBytes, type ExecutionPlan } from '../api/client'
import DirBrowserModal from '../components/DirBrowserModal.vue'
import { useJobsStore } from '../stores/jobs'
import { useSettingsStore } from '../stores/settings'

const emit = defineEmits<{ navigate: [tab: 'workspace' | 'archive' | 'jobs' | 'history' | 'settings'] }>()

const settingsStore = useSettingsStore()
const jobsStore = useJobsStore()

const step = ref<1 | 2>(1)
const sourceDir = ref('')
const targetBaseDir = ref('')
const mergeExisting = ref(true)
const browseMode = ref<'source' | 'target' | null>(null)

const previewing = ref(false)
const submitting = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const plan = ref<ExecutionPlan | null>(null)

const sourcePresets = computed(
  () => settingsStore.config?.paths.presets.filter((p) => p.role === 'source') ?? [],
)
const targetPresets = computed(
  () => settingsStore.config?.paths.presets.filter((p) => p.role === 'target') ?? [],
)
const verifyModeLabel = computed(() => {
  const m = settingsStore.config?.migration.verify_mode ?? 'fast_hash'
  if (m === 'full_hash') return '全量 SHA-256 校验'
  if (m === 'size') return '文件大小校验'
  return '头尾抽样快速校验 (fast_hash)'
})

const planErrors = computed(() => plan.value?.issues.filter((i) => i.level === 'error') ?? [])
const planWarnings = computed(() => plan.value?.issues.filter((i) => i.level === 'warning') ?? [])

const expectedTargetPreview = computed(() => {
  const src = sourceDir.value.trim().replace(/[\\/]+$/, '')
  const dst = targetBaseDir.value.trim().replace(/[\\/]+$/, '')
  if (!src || !dst) return ''
  const parts = src.split(/[\\/]/)
  const leaf = parts[parts.length - 1]
  if (!leaf) return ''
  const sep = dst.includes('\\') ? '\\' : '/'
  return `${dst}${sep}${leaf}`
})

function onDirSelected(path: string) {
  if (browseMode.value === 'source') sourceDir.value = path
  else if (browseMode.value === 'target') targetBaseDir.value = path
  browseMode.value = null
  plan.value = null
  step.value = 1
}

async function runPreview() {
  if (!sourceDir.value.trim() || !targetBaseDir.value.trim()) {
    error.value = '请先选择待搬运的源目录和目标归档根目录'
    return
  }
  previewing.value = true
  error.value = null
  notice.value = null
  try {
    plan.value = await api.previewArchiveMove({
      source_dir: sourceDir.value.trim(),
      target_base_dir: targetBaseDir.value.trim(),
      merge_existing: mergeExisting.value,
    })
    step.value = 2
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
    plan.value = null
  } finally {
    previewing.value = false
  }
}

async function executeArchiveMove() {
  if (!plan.value || !plan.value.can_execute) return
  submitting.value = true
  error.value = null
  notice.value = null
  try {
    const res = await api.executeJob(plan.value, true)
    await jobsStore.refreshBatches()
    notice.value = `已提交后台安全搬运任务（Batch ${res.batch_id.slice(0, 8)}），正在跳转任务中心...`
    plan.value = null
    emit('navigate', 'jobs')
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    submitting.value = false
  }
}

function itemTypeLabel(t: string) {
  const map: Record<string, string> = {
    video: '视频',
    subtitle: '字幕',
    attachment: '伴随/Extras',
  }
  return map[t] ?? t
}
</script>

<template>
  <div class="space-y-6">
    <!-- Unified Step Progress Header (matches WorkspaceView) -->
    <div class="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div class="flex flex-wrap items-center gap-2">
        <button
          v-for="s in [
            { num: 1, label: '1. 选择源与目标' },
            { num: 2, label: '2. Dry Run 预览' },
          ]"
          :key="s.num"
          :disabled="s.num === 2 && !plan"
          class="rounded-lg px-3 py-1.5 text-xs font-medium transition disabled:opacity-40"
          :class="
            step === s.num
              ? 'bg-indigo-600 text-white shadow-sm'
              : 'bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700'
          "
          @click="step = s.num as 1 | 2"
        >
          {{ s.label }}
        </button>
      </div>
      <div class="text-xs text-slate-500">
        免刮削纯搬运 · {{ verifyModeLabel }} · 不覆盖已有文件 · 支持随时取消与 Undo
      </div>
    </div>

    <div
      v-if="error"
      class="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300"
    >
      <XCircle class="h-4 w-4 shrink-0" />
      <span>{{ error }}</span>
    </div>

    <div
      v-if="notice"
      class="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300"
    >
      <CheckCircle2 class="h-4 w-4 shrink-0" />
      <span>{{ notice }}</span>
    </div>

    <!-- STEP 1: Source & Target Selector -->
    <div v-if="step === 1" class="space-y-4">
      <div class="grid gap-4 lg:grid-cols-2">
        <!-- Source -->
        <div class="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h2 class="flex items-center gap-2 text-sm font-semibold">
            <FolderOpen class="h-4 w-4 text-indigo-500" />
            选择已整理好的源目录
          </h2>
          <div v-if="sourcePresets.length" class="flex flex-wrap gap-1.5">
            <button
              v-for="p in sourcePresets"
              :key="p.name + p.path"
              class="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 dark:border-indigo-900 dark:bg-indigo-950/50 dark:text-indigo-300"
              @click="sourceDir = p.path; plan = null"
            >
              {{ p.name }}
            </button>
          </div>
          <div class="flex gap-2">
            <input
              v-model="sourceDir"
              placeholder="例如 /ssd/为美好的世界献上祝福！ (2016)"
              class="min-w-0 flex-1 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-sm font-mono focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              @input="plan = null"
            />
            <button
              class="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              @click="browseMode = 'source'"
            >
              浏览目录
            </button>
          </div>
          <p class="text-[11px] text-slate-400">
            提示：请选具体某部番剧/电影的文件夹（如「出包王女 (2008)」），它会连同该文件夹名一起搬到目标根目录下。
          </p>
        </div>

        <!-- Target Base -->
        <div class="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <h2 class="flex items-center gap-2 text-sm font-semibold">
            <HardDrive class="h-4 w-4 text-indigo-500" />
            选择目标归档根目录（HDD / 媒体库根目录）
          </h2>
          <div v-if="targetPresets.length" class="flex flex-wrap gap-1.5">
            <button
              v-for="p in targetPresets"
              :key="p.name + p.path"
              class="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-medium text-indigo-700 hover:bg-indigo-100 dark:border-indigo-900 dark:bg-indigo-950/50 dark:text-indigo-300"
              @click="targetBaseDir = p.path; plan = null"
            >
              {{ p.name }}
            </button>
          </div>
          <div class="flex gap-2">
            <input
              v-model="targetBaseDir"
              placeholder="例如 /hdd/Anime 或 Z:\Media\Anime"
              class="min-w-0 flex-1 rounded-lg border border-slate-300 bg-slate-50 px-3 py-2 text-sm font-mono focus:border-indigo-500 focus:outline-none dark:border-slate-700 dark:bg-slate-800"
              @input="plan = null"
            />
            <button
              class="rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
              @click="browseMode = 'target'"
            >
              浏览目录
            </button>
          </div>
          <div
            v-if="expectedTargetPreview"
            class="rounded-lg bg-slate-50 px-3 py-1.5 text-xs font-mono text-slate-600 break-all dark:bg-slate-800/70 dark:text-slate-300"
          >
            落盘目标：{{ expectedTargetPreview }}
          </div>
          <p v-else class="text-[11px] text-slate-400">
            跨盘采用流式写入临时文件 → 校验通过落盘 → 删源并自动清理空源目录与通知 Jellyfin 刷新。
          </p>
        </div>
      </div>

      <!-- Unified Bottom Action Bar -->
      <div class="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white px-5 py-3.5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <label class="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
          <input
            v-model="mergeExisting"
            type="checkbox"
            class="rounded text-indigo-600"
            @change="plan = null"
          />
          目标已存在同名番剧目录时允许安全合并（例如向已有第 1 季的目录合并第 2 季；同名文件绝不覆盖）
        </label>

        <button
          :disabled="previewing || !sourceDir.trim() || !targetBaseDir.trim()"
          class="flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white shadow-sm hover:bg-indigo-700 disabled:opacity-50"
          @click="runPreview"
        >
          <RefreshCw v-if="previewing" class="h-4 w-4 animate-spin" />
          <span>{{ previewing ? '正在检查文件与磁盘空间...' : '生成搬运预览 (Dry Run)' }}</span>
          <ArrowRight v-if="!previewing" class="h-4 w-4" />
        </button>
      </div>
    </div>

    <!-- STEP 2: Dry Run Preview Result -->
    <div v-if="step === 2 && plan" class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div class="space-y-1">
          <div class="flex items-center gap-2">
            <h2 class="text-base font-bold">{{ plan.summary_title }}</h2>
            <span class="rounded bg-indigo-100 px-2 py-0.5 text-xs font-medium text-indigo-700 dark:bg-indigo-950 dark:text-indigo-300">
              后台安全搬运
            </span>
            <span
              v-if="plan.merged_existing_show"
              class="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-950 dark:text-amber-300"
            >
              合并至已有目录
            </span>
          </div>
          <p class="text-xs font-mono text-slate-500 break-all">
            {{ plan.source_root }} → {{ plan.target_root }}
          </p>
          <p class="text-xs text-slate-500">
            待搬运 {{ plan.total_files }} 个文件（总计 {{ formatBytes(plan.total_bytes) }}）
            <template v-if="plan.target_free_bytes !== null">
              · 目标盘剩余 {{ formatBytes(plan.target_free_bytes) }}
            </template>
          </p>
        </div>

        <div class="flex items-center gap-2">
          <button
            class="rounded-lg border border-slate-300 px-3.5 py-2 text-xs font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            @click="step = 1"
          >
            返回修改目录
          </button>
          <button
            :disabled="!plan.can_execute || submitting"
            class="flex items-center gap-2 rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-slate-400"
            @click="executeArchiveMove"
          >
            <Play class="h-4 w-4" />
            {{
              submitting
                ? '正在提交...'
                : plan.can_execute
                  ? '确认提交后台安全搬运'
                  : '存在冲突，禁止搬运'
            }}
          </button>
        </div>
      </div>

      <div
        v-if="planErrors.length"
        class="space-y-1.5 rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300"
      >
        <div class="flex items-center gap-1.5 font-semibold">
          <XCircle class="h-4 w-4" />
          发现 {{ planErrors.length }} 项阻断性问题，解决前无法搬运：
        </div>
        <ul class="list-disc pl-5 space-y-0.5">
          <li v-for="(err, idx) in planErrors" :key="idx">{{ err.message }}</li>
        </ul>
      </div>

      <div
        v-if="planWarnings.length"
        class="space-y-1.5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-300"
      >
        <div class="flex items-center gap-1.5 font-semibold">
          <AlertTriangle class="h-4 w-4" />
          提示信息（确认后可继续）：
        </div>
        <ul class="list-disc pl-5 space-y-0.5">
          <li v-for="(w, idx) in planWarnings" :key="idx">{{ w.message }}</li>
        </ul>
      </div>

      <div class="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-slate-200 bg-slate-50 text-slate-500 dark:border-slate-800 dark:bg-slate-950/50">
            <tr>
              <th class="px-3 py-2.5 w-24">类型</th>
              <th class="px-3 py-2.5">相对路径（原结构保持不变）</th>
              <th class="px-3 py-2.5 w-24 text-right">大小</th>
              <th class="px-3 py-2.5 w-24">状态</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-100 dark:divide-slate-800">
            <tr
              v-for="op in plan.operations"
              :key="op.op_id"
              :class="op.errors.length ? 'bg-red-50/60 dark:bg-red-950/30' : 'hover:bg-slate-50/70 dark:hover:bg-slate-800/40'"
            >
              <td class="px-3 py-2">
                <span class="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium dark:bg-slate-800">
                  {{ itemTypeLabel(op.item_type) }}
                </span>
              </td>
              <td class="px-3 py-2 font-mono text-slate-700 break-all dark:text-slate-200">
                {{ op.dst_rel }}
              </td>
              <td class="px-3 py-2 text-right font-mono text-slate-500 whitespace-nowrap">
                {{ formatBytes(op.file_size) }}
              </td>
              <td class="px-3 py-2 whitespace-nowrap">
                <span v-if="op.errors.length" class="font-semibold text-red-600 dark:text-red-400">
                  已存在冲突
                </span>
                <span v-else class="text-emerald-600 dark:text-emerald-400">就绪</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <DirBrowserModal
      :open="browseMode !== null"
      :title="browseMode === 'source' ? '选择已整理好的源目录' : '选择目标归档根目录'"
      :initial-path="browseMode === 'source' ? sourceDir : targetBaseDir"
      @close="browseMode = null"
      @select="onDirSelected"
    />
  </div>
</template>
