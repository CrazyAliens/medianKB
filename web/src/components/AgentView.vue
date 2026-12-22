<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import AgentEditor from './AgentEditor.vue'
import AdvancedAgentEditor from './AdvancedAgentEditor.vue'
import ModalDialog from './ModalDialog.vue'
import UiIcon from './UiIcon.vue'
import { AGENT_TEMPLATES, buildAgentWorkflow } from '../agentWorkflow'

const props = defineProps({
  kbs: { type: Array, default: () => [] },
  meta: { type: Object, default: null },
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['toast', 'refresh'])
function canAgent(key) {
  return props.permissions.includes('*') || props.permissions.includes(key)
}

const apps = ref([])
const folders = ref([])
const loading = ref(true)
const activeFolder = ref('root')
const folderSearch = ref('')
const search = ref('')
const sortBy = ref('name')
const createMenuOpen = ref(false)
const modal = ref(null)
const busy = ref(false)
const form = ref({ name: '', description: '' })
const advancedForm = ref({ name: '', description: '', template: 'blank' })
const folderName = ref('')
const selectedApp = ref(null)
const workflowEditing = ref(false)
const batchMode = ref(false)
const selectedIds = ref(new Set())

function isSimple(app) {
  return app.app_type === 'simple' || app.app_type === 'chat'
}

const visibleFolders = computed(() => {
  const q = folderSearch.value.trim().toLowerCase()
  return folders.value.filter((f) => !q || f.name.toLowerCase().includes(q))
})
const rootCount = computed(() => apps.value.filter((a) => !a.folder_id).length)
const folderScoped = computed(() =>
  apps.value.filter((a) => (activeFolder.value === 'root' ? !a.folder_id : a.folder_id === activeFolder.value)),
)
const activeFolderName = computed(() =>
  activeFolder.value === 'root' ? '根目录' : (folders.value.find((f) => f.id === activeFolder.value)?.name || '根目录'),
)
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  const list = folderScoped.value.filter((a) => {
    if (q && ![a.name, a.description].some((v) => String(v || '').toLowerCase().includes(q))) return false
    return true
  })
  const byName = (a, b) => String(a.name).localeCompare(String(b.name), 'zh-CN')
  return [...list].sort((a, b) => {
    if (sortBy.value === 'name') return byName(a, b)
    const key = sortBy.value === 'create_time' ? 'create_time' : 'update_time'
    return String(b[key] || '').localeCompare(String(a[key] || '')) || byName(a, b)
  })
})
const selectedCount = computed(() => selectedIds.value.size)
const allVisibleSelected = computed(
  () => filtered.value.length > 0 && filtered.value.every((a) => selectedIds.value.has(a.id)),
)

async function load() {
  loading.value = true
  try {
    const [appData, folderData] = await Promise.all([api.apps(), api.appFolders()])
    apps.value = appData.items || []
    folders.value = folderData.items || []
    if (activeFolder.value !== 'root' && !folders.value.some((f) => f.id === activeFolder.value)) {
      activeFolder.value = 'root'
    }
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  load()
  document.addEventListener('click', closeMenus)
})
onBeforeUnmount(() => document.removeEventListener('click', closeMenus))
function closeMenus() { createMenuOpen.value = false }

function fmtDate(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 10)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function openAgent(app) {
  if (batchMode.value) {
    toggleSelect(app)
    return
  }
  workflowEditing.value = false
  selectedApp.value = app
}
function openChat(app) {
  const url = `${window.location.origin}${window.location.pathname}#/chat/${encodeURIComponent(app.id)}`
  window.open(url, '_blank')
}
function closeEditor() {
  selectedApp.value = null
  workflowEditing.value = false
  load()
}
function onEditorChanged(updated) {
  apps.value = apps.value.map((a) => (a.id === updated.id ? updated : a))
  selectedApp.value = updated
}

function toggleBatchMode() {
  batchMode.value = !batchMode.value
  selectedIds.value = new Set()
}
function toggleSelect(app) {
  const next = new Set(selectedIds.value)
  if (next.has(app.id)) next.delete(app.id)
  else next.add(app.id)
  selectedIds.value = next
}
function toggleSelectAll() {
  const next = new Set(selectedIds.value)
  if (allVisibleSelected.value) filtered.value.forEach((a) => next.delete(a.id))
  else filtered.value.forEach((a) => next.add(a.id))
  selectedIds.value = next
}
function askBatchDelete() {
  if (!selectedIds.value.size) return
  modal.value = { type: 'batch-delete' }
}
async function confirmBatchDelete() {
  busy.value = true
  try {
    const ids = [...selectedIds.value]
    for (const id of ids) await api.deleteApp(id)
    emit('toast', { kind: 'ok', message: `已删除 ${ids.length} 个智能体` })
    selectedIds.value = new Set()
    batchMode.value = false
    modal.value = null
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
    await load()
  } finally {
    busy.value = false
  }
}

function openSimpleCreate() {
  createMenuOpen.value = false
  form.value = { name: '', description: '' }
  modal.value = { type: 'simple-create' }
}
function openAdvancedCreate() {
  createMenuOpen.value = false
  advancedForm.value = { name: '', description: '', template: 'blank' }
  modal.value = { type: 'advanced-create' }
}
function openFolderCreate() {
  createMenuOpen.value = false
  folderName.value = ''
  modal.value = { type: 'folder-create' }
}
function openFolderDelete(folder) {
  modal.value = { type: 'folder-delete', folder }
}
function askDelete(app) {
  modal.value = { type: 'delete', app }
}

async function createSimple() {
  const name = form.value.name.trim()
  const description = form.value.description.trim()
  if (!name) return emit('toast', { kind: 'err', message: '请填写智能体名称' })
  if (name.length > 64) return emit('toast', { kind: 'err', message: '名称不能超过 64 个字符' })
  if (description.length > 256) return emit('toast', { kind: 'err', message: '描述不能超过 256 个字符' })
  busy.value = true
  try {
    const created = await api.createApp({
      name,
      description,
      icon: 'bot',
      app_type: 'simple',
      folder_id: activeFolder.value !== 'root' ? activeFolder.value : null,
      knowledge_id: null,
      mode: 'blend',
      top_k: 5,
    })
    modal.value = null
    emit('toast', { kind: 'ok', message: `简易智能体「${created.name}」已创建` })
    emit('refresh')
    await load()
    selectedApp.value = apps.value.find((a) => a.id === created.id) || created
    workflowEditing.value = true
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function createAdvanced() {
  const name = advancedForm.value.name.trim()
  const description = advancedForm.value.description.trim()
  if (!name) return emit('toast', { kind: 'err', message: '请填写智能体名称' })
  if (name.length > 64) return emit('toast', { kind: 'err', message: '名称不能超过 64 个字符' })
  if (description.length > 256) return emit('toast', { kind: 'err', message: '描述不能超过 256 个字符' })
  busy.value = true
  try {
    const created = await api.createApp({
      name,
      description,
      icon: 'bot',
      app_type: 'agent',
      folder_id: activeFolder.value !== 'root' ? activeFolder.value : null,
      knowledge_id: null,
      mode: 'blend',
      top_k: 5,
    })
    const workflow = buildAgentWorkflow(advancedForm.value.template, {
      name,
      description,
      knowledgeIds: props.kbs.map((k) => k.id),
    })
    await api.saveAgentWorkflow(created.id, workflow)
    modal.value = null
    emit('toast', { kind: 'ok', message: `高级智能体「${created.name}」已创建` })
    emit('refresh')
    await load()
    selectedApp.value = apps.value.find((a) => a.id === created.id) || created
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
    await load()
  } finally {
    busy.value = false
  }
}

async function confirmDelete() {
  busy.value = true
  try {
    await api.deleteApp(modal.value.app.id)
    emit('toast', { kind: 'ok', message: '智能体已删除' })
    modal.value = null
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function saveFolder() {
  const name = folderName.value.trim()
  if (!name) return emit('toast', { kind: 'err', message: '请填写文件夹名称' })
  busy.value = true
  try {
    const created = await api.createAppFolder(name)
    modal.value = null
    await load()
    activeFolder.value = created.id
    emit('toast', { kind: 'ok', message: '文件夹已创建' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function confirmDeleteFolder() {
  busy.value = true
  try {
    const removed = modal.value.folder.id
    await api.deleteAppFolder(removed)
    modal.value = null
    if (activeFolder.value === removed) activeFolder.value = 'root'
    await load()
    emit('toast', { kind: 'ok', message: '文件夹已删除，其中的智能体已移回根目录' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <AdvancedAgentEditor
    v-if="selectedApp && !isSimple(selectedApp) && workflowEditing"
    :key="selectedApp.id"
    :app="selectedApp"
    :kbs="kbs"
    :meta="meta"
    @back="workflowEditing = false"
    @changed="onEditorChanged"
    @toast="(t) => emit('toast', t)"
  />

  <AgentEditor
    v-else-if="selectedApp"
    :key="selectedApp.id"
    :agent="selectedApp"
    :kbs="kbs"
    :meta="meta"
    @back="closeEditor"
    @changed="onEditorChanged"
    @edit-workflow="workflowEditing = true"
    @toast="(t) => emit('toast', t)"
  />

  <div v-else class="panel-body tool-page agent-page">
    <div class="studio-head">
      <div>
        <h2 class="studio-title">智能体</h2>
        <p class="tiny" style="margin: 2px 0 0">创建智能体并配置模型、提示词、知识库与技能；当前已开放「简易智能体」</p>
      </div>
      <div class="tool-add-wrap" @click.stop>
        <button v-if="canAgent('agents.create')" class="btn primary" @click="createMenuOpen = !createMenuOpen">创建 <UiIcon name="chevron-down" :size="13" /></button>
        <div v-if="createMenuOpen" class="tool-add-menu agent-create-menu" role="menu">
          <button class="tool-add-item agent-menu-item" role="menuitem" @click="openSimpleCreate">
            <span class="agent-menu-ico"><UiIcon name="bot" :size="16" /></span>
            <span class="agent-menu-text"><b>简易智能体</b><small>通过表单配置，快速搭建基础功能的智能体</small></span>
          </button>
          <button class="tool-add-item agent-menu-item" role="menuitem" @click="openAdvancedCreate">
            <span class="agent-menu-ico"><UiIcon name="settings" :size="16" /></span>
            <span class="agent-menu-text"><b>高级智能体</b><small>使用低代码拖拽方式，灵活编排复杂逻辑</small></span>
          </button>
          <button class="tool-add-item agent-menu-item" role="menuitem" disabled>
            <span class="agent-menu-ico"><UiIcon name="inbox" :size="16" /></span>
            <span class="agent-menu-text"><b>导入智能体 <em>后续</em></b><small>从导出的智能体文件创建</small></span>
          </button>
          <div class="tool-add-divider"></div>
          <button v-if="canAgent('agents.edit')" class="tool-add-item" role="menuitem" @click="openFolderCreate">
            <span class="agent-menu-ico"><UiIcon name="folder" :size="16" /></span><span>添加文件夹</span>
          </button>
        </div>
      </div>
    </div>

    <div class="tool-layout agent-layout">
      <aside class="tool-folder-side glass-card agent-folder-side">
        <div class="tool-side-title">智能体</div>
        <input v-model="folderSearch" class="input agent-folder-search" placeholder="搜索文件夹" />
        <button class="tool-folder-item" :class="{ active: activeFolder === 'root' }" @click="activeFolder = 'root'">
          <span class="agent-folder-ico"><UiIcon name="folder" :size="15" /></span>
          <span class="tf-name">根目录</span>
          <span class="tf-count">{{ rootCount }}</span>
        </button>
        <div v-for="f in visibleFolders" :key="f.id" class="tool-folder-row">
          <button class="tool-folder-item" :class="{ active: activeFolder === f.id }" @click="activeFolder = f.id">
            <span class="agent-folder-ico"><UiIcon name="folder" :size="15" /></span>
            <span class="tf-name" :title="f.name">{{ f.name }}</span>
            <span class="tf-count">{{ f.agent_count }}</span>
          </button>
          <button v-if="canAgent('agents.edit')" class="tf-del" title="删除文件夹" @click="openFolderDelete(f)">×</button>
        </div>
        <button v-if="canAgent('agents.edit')" class="tool-folder-add" @click="openFolderCreate">＋ 添加文件夹</button>
      </aside>

      <section class="tool-main agent-main">
        <div class="agent-head">
          <div class="agent-head-title">
            <span class="agent-root-ico"><UiIcon name="folder" :size="17" /></span>
            <h3>{{ activeFolderName }}</h3>
          </div>
          <div class="agent-head-actions">
            <select v-model="sortBy" class="select agent-sort">
              <option value="name">名称</option>
              <option value="update_time">更新时间</option>
              <option value="create_time">创建时间</option>
            </select>
            <input v-model="search" class="input agent-search" placeholder="按名称搜索" />
            <button v-if="canAgent('agents.delete')" class="btn" :class="{ primary: batchMode }" @click="toggleBatchMode">批量选择</button>
            <button class="btn" disabled title="模板中心将在后续版本开放">模板中心</button>
          </div>
        </div>

        <div v-if="batchMode" class="agent-batch-bar glass-card">
          <label class="check"><input type="checkbox" :checked="allVisibleSelected" @change="toggleSelectAll" /> 全选当前列表</label>
          <span class="tiny">已选 {{ selectedCount }} 个</span>
          <button v-if="canAgent('agents.delete')" class="btn small danger" :disabled="!selectedCount || busy" @click="askBatchDelete">删除所选</button>
          <button class="btn small" @click="toggleBatchMode">取消</button>
        </div>

        <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载智能体…</div>
        <div v-else-if="!apps.length" class="empty-state">
          <span class="empty-ico"><UiIcon name="bot" :size="28" /></span>
          <b>还没有智能体</b>
          <span v-if="canAgent('agents.create')">点击右上角「创建」→「简易智能体」，填写名称和描述即可开始。</span>
          <span v-else>当前没有可查看的智能体；请联系管理员在「资源授权」中授予访问权限。</span>
        </div>
        <div v-else-if="!filtered.length" class="empty-state">
          <span class="empty-ico"><UiIcon name="search" :size="28" /></span><b>没有匹配的智能体</b><span>切换文件夹或换个搜索关键词试试。</span>
        </div>

        <div v-else class="agent-grid">
          <article
            v-for="app in filtered"
            :key="app.id"
            class="glass-card agent-card"
            :class="{ 'is-selectable': batchMode, 'is-selected': selectedIds.has(app.id) }"
            @click="openAgent(app)"
          >
            <div class="agent-card-top">
              <input
                v-if="batchMode"
                class="agent-card-check"
                type="checkbox"
                :checked="selectedIds.has(app.id)"
                @click.stop="toggleSelect(app)"
              />
              <span class="agent-card-icon"><UiIcon name="bot" :size="20" /></span>
              <div class="agent-card-titles">
                <div class="agent-card-name" :title="app.name">{{ app.name }}</div>
                <div class="agent-card-sub">系统管理员 创建于 {{ fmtDate(app.create_time) }}</div>
              </div>
              <span class="badge" :class="isSimple(app) ? 'green' : 'orange'">{{ isSimple(app) ? '简易' : '高级' }}</span>
            </div>
            <p class="agent-card-desc">{{ app.description || '暂无描述' }}</p>
            <div class="agent-card-foot">
              <span class="agent-status" :class="app.published ? 'pub' : 'draft'">
                <span class="agent-status-dot"></span>{{ app.published ? '已发布' : '未发布' }}
              </span>
              <span v-if="app.published && app.publish_time" class="tiny">{{ fmtDate(app.publish_time) }}</span>
              <span class="agent-card-actions" @click.stop>
                <button v-if="canAgent('agents.chat')" class="btn small" @click="openChat(app)">对话</button>
                <button v-if="canAgent('agents.delete')" class="btn small danger" @click="askDelete(app)">删除</button>
              </span>
            </div>
          </article>
        </div>
      </section>
    </div>

    <ModalDialog
      v-if="modal?.type === 'simple-create'"
      title="创建简易智能体"
      confirm-text="创建"
      :busy="busy"
      @close="modal = null"
      @confirm="createSimple"
    >
      <div class="field">
        <span class="field-label">名称 <em style="color: var(--red)">*</em></span>
        <div class="agent-input-wrap">
          <input v-model="form.name" class="input" maxlength="64" placeholder="请输入智能体名称" />
          <span class="agent-counter">{{ form.name.length }} / 64</span>
        </div>
      </div>
      <div class="field">
        <span class="field-label">描述</span>
        <div class="agent-input-wrap">
          <textarea v-model="form.description" class="textarea" rows="4" maxlength="256" placeholder="描述该智能体的应用场景及用途，如：XXX 小助手回答用户提出的 XXX 产品使用问题"></textarea>
          <span class="agent-counter">{{ form.description.length }} / 256</span>
        </div>
      </div>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'advanced-create'"
      title="创建高级智能体"
      confirm-text="创建"
      :busy="busy"
      @close="modal = null"
      @confirm="createAdvanced"
    >
      <div class="field">
        <span class="field-label">名称 <em style="color: var(--red)">*</em></span>
        <div class="agent-input-wrap">
          <input v-model="advancedForm.name" class="input" maxlength="64" placeholder="请输入智能体名称" />
          <span class="agent-counter">{{ advancedForm.name.length }} / 64</span>
        </div>
      </div>
      <div class="field">
        <span class="field-label">描述</span>
        <div class="agent-input-wrap">
          <textarea v-model="advancedForm.description" class="textarea" rows="4" maxlength="256" placeholder="描述该智能体的应用场景及用途，如：XXX 小助手回答用户提出的 XXX 产品使用问题"></textarea>
          <span class="agent-counter">{{ advancedForm.description.length }} / 256</span>
        </div>
      </div>
      <div class="field">
        <span class="field-label">模板</span>
        <div class="agt-tpl-grid">
          <button
            type="button"
            class="agt-tpl-card agt-tpl-blank"
            :class="{ active: advancedForm.template === 'blank' }"
            @click="advancedForm.template = 'blank'"
          >
            <span class="agt-tpl-plus">＋</span> 空白创建
          </button>
          <button
            type="button"
            class="agt-tpl-card"
            :class="{ active: advancedForm.template === 'kb_qa' }"
            @click="advancedForm.template = 'kb_qa'"
          >
            <span class="agt-tpl-head">
              <span class="agt-tpl-ico"><UiIcon name="bot" :size="20" /></span>
              {{ AGENT_TEMPLATES.kb_qa.label }}
            </span>
            <span class="agt-tpl-desc">{{ AGENT_TEMPLATES.kb_qa.description }}</span>
          </button>
        </div>
      </div>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'folder-create'"
      title="添加文件夹"
      confirm-text="创建"
      :busy="busy"
      @close="modal = null"
      @confirm="saveFolder"
    >
      <div class="field">
        <span class="field-label">文件夹名称</span>
        <input v-model="folderName" class="input" maxlength="100" placeholder="例如：客服 / 办公 / 研发" @keydown.enter.prevent="saveFolder" />
      </div>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'folder-delete'"
      title="删除文件夹"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmDeleteFolder"
    >
      <p>确定删除文件夹「{{ modal.folder?.name }}」吗？其中的智能体不会被删除，会移回根目录。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'delete'"
      title="删除智能体"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmDelete"
    >
      <p>确定删除「{{ modal.app?.name }}」吗？其配置、设置与发布状态会被移除，知识库本身不受影响。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'batch-delete'"
      title="批量删除智能体"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmBatchDelete"
    >
      <p>确定删除所选的 {{ selectedCount }} 个智能体吗？此操作不可撤销，知识库本身不受影响。</p>
    </ModalDialog>
  </div>
</template>

<style scoped>
.agt-tpl-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.agt-tpl-card {
  display: flex; flex-direction: column; align-items: flex-start; gap: 8px;
  min-height: 112px; padding: 14px; text-align: left; color: var(--ink);
  border: 1px solid var(--edge); border-radius: var(--r-s); background: var(--glass-2);
  transition: border-color .16s, box-shadow .16s, background .16s;
}
.agt-tpl-card:hover { border-color: var(--accent-2); background: var(--glass); }
.agt-tpl-card.active { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); background: var(--glass); }
.agt-tpl-blank { align-items: center; justify-content: center; font-size: 13.5px; font-weight: 600; }
.agt-tpl-plus { font-size: 18px; line-height: 1; margin-right: 2px; }
.agt-tpl-head { display: inline-flex; align-items: center; gap: 8px; font-size: 13.5px; font-weight: 650; }
.agt-tpl-ico { width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center; color: var(--violet); background: rgba(94,92,230,.12); flex: none; }
.agt-tpl-desc { font-size: 12px; color: var(--ink-2); line-height: 1.5; }
</style>
