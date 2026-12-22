<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, clearAuthTokens } from './api'
import TopBar from './components/TopBar.vue'
import StudioHome from './components/StudioHome.vue'
import AgentView from './components/AgentView.vue'
import KnowledgeView from './components/KnowledgeView.vue'
import RecordPanel from './components/RecordPanel.vue'
import ModelConfigPanel from './components/ModelConfigPanel.vue'
import ToolPanel from './components/ToolPanel.vue'
import ToastStack from './components/ToastStack.vue'
import AgentChatPage from './components/AgentChatPage.vue'
import LoginView from './components/LoginView.vue'
import SystemAdmin from './components/SystemAdmin.vue'
import PasswordDialog from './components/PasswordDialog.vue'

function readChatAppId() {
  const match = window.location.hash.match(/^#\/chat\/([^/?#]+)/)
  return match ? decodeURIComponent(match[1]) : ''
}
const chatAppId = ref(readChatAppId())

const meta = ref(null)
const kbs = ref([])
const providers = ref([])
const loadingKbs = ref(true)
const currentId = ref(localStorage.getItem('mediankb.kb') || '')
const savedTop = localStorage.getItem('mediankb.top')
const topTab = ref(
  ['home', 'studio', 'knowledge', 'models', 'tools', 'records'].includes(savedTop)
    ? savedTop
    : (savedTop === 'providers' ? 'models' : 'home'),
)
const toasts = ref([])
const mode = ref(localStorage.getItem('mediankb.mode') === 'dark' ? 'dark' : 'light')

// --- console user system -----------------------------------------------------
const authChecked = ref(false)
const authEnabled = ref(false)
const currentUser = ref(null)
const permissions = ref([])
const systemAdminOpen = ref(false)
const passwordDialogOpen = ref(false)
const TAB_PERMS = { home: null, studio: 'agents.view', knowledge: 'knowledge.view', models: 'models.view', tools: 'tools.view', records: 'records.view' }

function allowedTab(tab) {
  const perm = TAB_PERMS[tab]
  return !perm || permissions.value.includes('*') || permissions.value.includes(perm)
}
function ensureAllowedTab() {
  if (!allowedTab(topTab.value)) {
    topTab.value = 'home'
    localStorage.setItem('mediankb.top', 'home')
  }
}

let toastSeq = 0
function notify(t) {
  const id = ++toastSeq
  toasts.value.push({ id, kind: t.kind || '', message: t.message })
  setTimeout(() => { toasts.value = toasts.value.filter((x) => x.id !== id) }, 1800)
}

function navigate(tab, anchor) {
  if (tab in TAB_PERMS && !allowedTab(tab)) {
    notify({ kind: 'err', message: '没有权限访问该模块' })
    return
  }
  topTab.value = tab
  localStorage.setItem('mediankb.top', tab)
  if (anchor) {
    nextTick(() => {
      document.getElementById(anchor)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    })
  }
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

function applyAuthUser(data) {
  currentUser.value = data.user || null
  permissions.value = data.permissions || []
  ensureAllowedTab()
  // v0.25 (F-09): bootstrap admin with the default password must change it first.
  if (currentUser.value?.must_change_password) passwordDialogOpen.value = true
}

async function initAuth() {
  try {
    const status = await api.authStatus()
    authEnabled.value = !!status.auth_enabled
  } catch {
    authEnabled.value = false
  }
  if (!authEnabled.value) {
    permissions.value = ['*']
    ensureAllowedTab()
    authChecked.value = true
    boot()
    loadProviders()
    return
  }
  if (localStorage.getItem('mediankb.auth_token') || localStorage.getItem('mediankb.refresh_token')) {
    try {
      applyAuthUser(await api.me())
    } catch {
      currentUser.value = null
      permissions.value = []
    }
  }
  authChecked.value = true
  if (currentUser.value && !currentUser.value.must_change_password) {
    boot()
    loadProviders()
  }
}

function onLoginSuccess(data) {
  applyAuthUser(data)
  authChecked.value = true
  if (currentUser.value?.must_change_password) return
  boot()
  loadProviders()
}

function onAuthExpired() {
  clearAuthTokens()
  currentUser.value = null
  permissions.value = []
  systemAdminOpen.value = false
  passwordDialogOpen.value = false
}

async function refreshMe() {
  if (!authEnabled.value) return
  try {
    applyAuthUser(await api.me())
  } catch {}
  // after a system-admin transfer the old admin loses access to 系统管理
  if (systemAdminOpen.value && !permissions.value.includes('*')) {
    const adminPrefixes = ['users.', 'roles.', 'grants.', 'audit.']
    if (!permissions.value.some((k) => adminPrefixes.some((p) => k.startsWith(p)))) {
      systemAdminOpen.value = false
    }
  }
}

async function onLogout() {
  try {
    await api.logout()
  } catch {}
  clearAuthTokens()
  currentUser.value = null
  permissions.value = []
  systemAdminOpen.value = false
  passwordDialogOpen.value = false
}

async function onPasswordDone() {
  notify({ kind: 'ok', message: '密码已修改' })
  await refreshMe()
  passwordDialogOpen.value = false
  if (currentUser.value && !currentUser.value.must_change_password) {
    boot()
    loadProviders()
  }
}

function onHashChange() {
  chatAppId.value = readChatAppId()
}

onMounted(() => {
  document.documentElement.setAttribute('data-ui-mode', mode.value)
  window.addEventListener('hashchange', onHashChange)
  window.addEventListener('mediankb-auth-expired', onAuthExpired)
  if (chatAppId.value) return
  initAuth()
})
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', onHashChange)
  window.removeEventListener('mediankb-auth-expired', onAuthExpired)
})
</script>

<template>
  <AgentChatPage v-if="chatAppId" :app-id="chatAppId" />
  <div v-else-if="!authChecked" class="empty-state" style="height: 100vh"><span class="spinner"></span> 正在加载…</div>
  <LoginView v-else-if="authEnabled && !currentUser" @success="onLoginSuccess" />
  <SystemAdmin
    v-else-if="systemAdminOpen"
    :current-user="currentUser"
    :permissions="permissions"
    @back="systemAdminOpen = false"
    @toast="notify"
    @changed="refreshMe"
  />
  <div v-else class="app-shell">
    <TopBar
      :meta="meta"
      :mode="mode"
      :active="topTab"
      :user="currentUser"
      :permissions="permissions"
      @toggle-mode="toggleMode"
      @refresh="boot"
      @navigate="navigate"
      @admin="systemAdminOpen = true"
      @password="passwordDialogOpen = true"
      @logout="onLogout"
    />

    <main class="sheet main-sheet">
      <StudioHome v-if="topTab === 'home'" :kbs="kbs" :meta="meta" @toast="notify" @navigate="navigate" />
      <AgentView v-else-if="topTab === 'studio'" :kbs="kbs" :meta="meta" :permissions="permissions" @toast="notify" @refresh="boot" />
      <KnowledgeView
        v-else-if="topTab === 'knowledge'"
        :kbs="kbs"
        :meta="meta"
        :permissions="permissions"
        @toast="notify"
        @refresh="boot"
        @select="selectKb"
        @navigate="navigate"
      />
      <ModelConfigPanel
        v-else-if="topTab === 'models'"
        :providers="providers"
        :meta="meta"
        :permissions="permissions"
        @toast="notify"
        @changed="onModelConfigChanged"
      />
      <ToolPanel v-else-if="topTab === 'tools'" :permissions="permissions" @toast="notify" />
      <section v-else class="panel">
        <RecordPanel @toast="notify" />
      </section>
    </main>

    <PasswordDialog v-if="passwordDialogOpen" :forced="!!currentUser?.must_change_password" @close="passwordDialogOpen = false" @done="onPasswordDone" />
  </div>

  <ToastStack :toasts="toasts" />
</template>
