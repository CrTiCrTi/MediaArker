import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, type LiveJobState, type TaskBatchSummary } from '../api/client'

export const useJobsStore = defineStore('jobs', () => {
  const liveJobs = ref<Record<string, LiveJobState>>({})
  const batches = ref<TaskBatchSummary[]>([])
  const connected = ref(false)
  const loading = ref(false)
  let eventSource: EventSource | null = null

  function connectSse() {
    if (eventSource) return
    eventSource = new EventSource('/api/v1/jobs/stream')
    eventSource.onopen = () => {
      connected.value = true
    }
    eventSource.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data)
        if (msg.type === 'snapshot' && Array.isArray(msg.jobs)) {
          const next: Record<string, LiveJobState> = {}
          for (const j of msg.jobs) next[j.batch_id] = j
          liveJobs.value = next
        } else if (msg.batch_id) {
          liveJobs.value = { ...liveJobs.value, [msg.batch_id]: msg }
          if (msg.type === 'job_finished' || msg.type === 'job_queued') {
            void refreshBatches()
          }
        }
      } catch {
        // ignore keepalive / malformed frames
      }
    }
    eventSource.onerror = () => {
      connected.value = false
    }
  }

  function disconnectSse() {
    if (eventSource) {
      eventSource.close()
      eventSource = null
      connected.value = false
    }
  }

  async function refreshBatches() {
    loading.value = true
    try {
      batches.value = await api.listJobs()
    } finally {
      loading.value = false
    }
  }

  async function cancelJob(batchId: string) {
    await api.cancelJob(batchId)
    await refreshBatches()
  }

  async function retryJob(batchId: string) {
    await api.retryJob(batchId, true)
    await refreshBatches()
  }

  return {
    liveJobs,
    batches,
    connected,
    loading,
    connectSse,
    disconnectSse,
    refreshBatches,
    cancelJob,
    retryJob,
  }
})
