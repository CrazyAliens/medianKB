<script setup>
import { onMounted, ref } from 'vue'
import { api } from './api'
import TopBar from './components/TopBar.vue'
import AgentView from './components/AgentView.vue'
import KnowledgeView from './components/KnowledgeView.vue'
import RecordPanel from './components/RecordPanel.vue'
import ModelConfigPanel from './components/ModelConfigPanel.vue'
import ToolPanel from './components/ToolPanel.vue'
import ToastStack from './components/ToastStack.vue'

const meta = ref(null)
const kbs = ref([])
const providers = ref([])
const loadingKbs = ref(true)
const currentId = ref(localStorage.getItem('mediankb.kb') || '')
const savedTop = localStorage.getItem('mediankb.top')
const topTab = ref(
  ['studio', 'knowledge', 'models', 'tools', 'records'].includes(savedTop)
    ? savedTop
    : (savedTop === 'providers' ? 'models' : 'studio'),
)
const toasts = ref([])
const mode = ref(localStorage.getItem('mediankb.mode') === 'dark' ? 'dark' : 'light')

let toastSeq = 0
function notify(t) {
  const id = ++toastSeq
  toasts.value.push({ id, kind: t.kind || '', message: t.message })
  setTimeout(() => { toasts.value = toasts.value.filter((x) => x.id !== id) }, 3800)
}

function navigate(tab) {
  topTab.value = tab
  localStorage.setItem('mediankb.top', tab)
}

function selectKb(id) {
  currentId.value = id
  localStorage.setItem('mediankb.kb', id)
}

function toggleMode() {
  mode.value = mode.value === 'dark' ? 'light' : 'dark'
  document.documentElement.setAttribute('data-ui-mode', mode.value)
  localStorage.setItem('mediankb.mode', mode.value)
}

async function boot() {
  loadingKbs.value = true
  try {
    const [m, k] = await Promise.all([api.meta(), api.listKnowledge()])
    meta.value = m
    kbs.value = k.items || []
    if (!kbs.value.some((kb) => kb.id === currentId.value)) {
      selectKb(kbs.value[0]?.id || '')
    }
  } catch (err) {
    notify({ kind: 'err', message: err.message })
  } finally {
    loadingKbs.value = false
  }
}

async function loadProviders() {
  try {
    const data = await api.providers()
    providers.value = data.items || []
  } catch (err) {
    notify({ kind: 'err', message: err.message })
  }
}

async function onModelConfigChanged() {
  await boot()
}

onMounted(() => {
  document.documentElement.setAttribute('data-ui-mode', mode.value)
  boot()
  loadProviders()
})
</script>

<template>
  <div class="app-shell">
    <TopBar :meta="meta" :mode="mode" :active="topTab" @toggle-mode="toggleMode" @refresh="boot" @navigate="navigate" />

    <main class="sheet main-sheet">
      <AgentView v-if="topTab === 'studio'" :kbs="kbs" :meta="meta" @toast="notify" @refresh="boot" />
      <KnowledgeView
        v-else-if="topTab === 'knowledge'"
        :kbs="kbs"
        :meta="meta"
        @toast="notify"
        @refresh="boot"
        @select="selectKb"
        @navigate="navigate"
      />
      <ModelConfigPanel
        v-else-if="topTab === 'models'"
        :providers="providers"
        :meta="meta"
        @toast="notify"
        @changed="onModelConfigChanged"
      />
      <ToolPanel v-else-if="topTab === 'tools'" @toast="notify" />
      <section v-else class="panel">
        <RecordPanel @toast="notify" />
      </section>
    </main>

    <ToastStack :toasts="toasts" />
  </div>
</template>
