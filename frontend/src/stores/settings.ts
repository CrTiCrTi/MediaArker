import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, type AppConfig } from '../api/client'

export const useSettingsStore = defineStore('settings', () => {
  const config = ref<AppConfig | null>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref<string | null>(null)

  async function load() {
    loading.value = true
    error.value = null
    try {
      config.value = await api.getSettings()
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      loading.value = false
    }
  }

  async function save(updated: AppConfig) {
    saving.value = true
    error.value = null
    try {
      config.value = await api.updateSettings(updated)
      return true
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e)
      return false
    } finally {
      saving.value = false
    }
  }

  return { config, loading, saving, error, load, save }
})
