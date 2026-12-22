<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api'
import ModalDialog from './ModalDialog.vue'
import ToolIcon from './ToolIcon.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['toast'])
function canTool(key) {
  return props.permissions.includes('*') || props.permissions.includes(key)
}
function canAddMenu(key) {
  if (key === 'import') return canTool('tools.import')
  if (key === 'folder') return canTool('tools.edit')
  return canTool('tools.create')
}

// "添加工具" dropdown: six Dify entry types + 添加文件夹 at the bottom.
const ADD_MENU = [
  { key: 'tool', label: '工具', desc: '脚本工具或工作流工具' },
  { key: 'workflow', label: '工作流', desc: '把工作流发布为可调用工具' },
  { key: 'skills', label: 'Skills', desc: '可复用的技能指令包' },
  { key: 'mcp', label: 'MCP', desc: 'Model Context Protocol 服务' },
  { key: 'data_source', label: '数据源', desc: '外部数据连接' },
  { key: 'import', label: '导入创建', desc: '从 OpenAPI / MCP JSON / Skills ZIP 导入' },
  { key: 'folder', label: '添加文件夹', desc: '在根目录下新建分类文件夹' },
]
const AUTH_TYPES = { none: '无认证', bearer: 'Bearer Token', api_key: 'API Key' }
const DS_KINDS = { http_api: 'HTTP API', database: '数据库', file: '文件存储', vector_store: '向量库' }
const MCP_TRANSPORTS = { sse: 'SSE', streamable_http: 'Streamable HTTP', stdio: 'stdio（本地进程）' }
const DS_PLACEHOLDER = {
  http_api: 'https://api.example.com/data',
  database: 'postgresql://db.internal:5432/kb（地址中请勿写密码）',
  file: 'D:/shared/exports',
  vector_store: 'https://vec.example.com:8000',
}
const NAME_PLACEHOLDER = {
  tool: '例如：天气查询',
  workflow: '例如：日报生成工作流',
  skills: '例如：合同审查',
  mcp: '例如：文件系统 MCP',
  data_source: '例如：订单数据库',
}

const types = ref([])
const tools = ref([])
const loading = ref(true)
const activeType = ref('all')
const search = ref('')
const addMenuOpen = ref(false)
const modal = ref(null)
const busy = ref(false)
const form = ref(defaultForm('tool'))
const importForm = ref({ content: '', name: '' })
const importFileName = ref('')
const folders = ref([])
const activeFolder = ref('root')
const folderName = ref('')

function defaultConfig(type) {
  if (type === 'tool') return { openapi_url: '', endpoint: '', auth_type: 'none' }
  if (type === 'workflow') return { definition: '' }
  if (type === 'skills') return { instructions: '', files: '' }
  if (type === 'mcp') return { transport: 'sse', url: '', command: '' }
  if (type === 'data_source') return { kind: 'http_api', address: '' }
  return {}
}

function defaultForm(type) {
  return {
    name: '', description: '', tool_type: type, config: defaultConfig(type),
    folder_id: '', enabled: true, secret: '', secret_set: false, secret_hint: '', clear_secret: false,
  }
}

function typeLabel(key) {
  return types.value.find((t) => t.key === key)?.label || key
}

function modalTitle() {
  if (!modal.value) return ''
  if (modal.value.type === 'import') return '导入创建'
  if (modal.value.type === 'delete') return '删除工具'
  if (modal.value.type === 'folder-create') return '添加文件夹'
  if (modal.value.type === 'folder-delete') return '删除文件夹'
  const label = typeLabel(form.value.tool_type)
  const spaced = ['Skills', 'MCP'].includes(label) ? ` ${label}` : label
  return (modal.value.id ? '编辑' : '添加') + spaced
}

const folderScoped = computed(() =>
  tools.value.filter((row) => (activeFolder.value === 'root' ? !row.folder_id : row.folder_id === activeFolder.value)),
)
const rootCount = computed(() => tools.value.filter((row) => !row.folder_id).length)

const countOf = (key) =>
  key === 'all' ? folderScoped.value.length : folderScoped.value.filter((t) => t.tool_type === key).length

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return folderScoped.value.filter((row) => {
    const matchType = activeType.value === 'all' || row.tool_type === activeType.value
    const matchQ = !q || [row.name, row.description, row.tool_type_label, JSON.stringify(row.config || {})]
      .some((v) => String(v || '').toLowerCase().includes(q))
    return matchType && matchQ
  })
})

const showSecretField = computed(() => {
  const t = form.value.tool_type
  if (t === 'tool') return form.value.config.auth_type !== 'none'
  return ['mcp', 'data_source'].includes(t)
})

const secretLabel = computed(() => {
  if (form.value.tool_type === 'tool') return AUTH_TYPES[form.value.config.auth_type] || '访问令牌'
  if (form.value.tool_type === 'mcp') return '访问令牌 / API Key（可选，加密保存）'
  return '访问令牌（可选，加密保存）'
})

function summary(row) {
  const c = row.config || {}
  if (row.tool_type === 'tool') return c.endpoint || c.openapi_url || '未配置端点'
  if (row.tool_type === 'workflow') return `工作流定义 · ${(c.definition || '').length} 字符`
  if (row.tool_type === 'skills') {
    const files = c.files ? c.files.split('\n').filter(Boolean).length : 0
    return `技能指令 · ${(c.instructions || '').length} 字符` + (files ? ` · 包内 ${files} 个附件` : '')
  }
  if (row.tool_type === 'mcp') return `${MCP_TRANSPORTS[c.transport] || c.transport || 'mcp'} · ${c.url || c.command || '未配置地址'}`
  if (row.tool_type === 'data_source') return `${DS_KINDS[c.kind] || c.kind || '数据源'} · ${c.address || '未配置地址'}`
  return JSON.stringify(c)
}

async function load() {
  loading.value = true
  try {
    const [typeData, list, folderData] = await Promise.all([api.toolTypes(), api.tools(), api.toolFolders()])
    types.value = typeData.items || []
    tools.value = list.items || []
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
  document.addEventListener('click', closeAddMenu)
})
onBeforeUnmount(() => document.removeEventListener('click', closeAddMenu))

function closeAddMenu() { addMenuOpen.value = false }

function menuAction(key) {
  addMenuOpen.value = false
  if (key === 'import') openImport()
  else if (key === 'folder') openFolderCreate()
  else openCreate(key)
}

function openCreate(type) {
  form.value = defaultForm(type)
  if (activeFolder.value !== 'root') form.value.folder_id = activeFolder.value
  modal.value = { type: 'edit', id: null }
}

function openEdit(row) {
  form.value = {
    name: row.name,
    description: row.description || '',
    tool_type: row.tool_type,
    folder_id: row.folder_id || '',
    config: { ...defaultConfig(row.tool_type), ...(row.config || {}) },
    enabled: row.enabled,
    secret: '',
    secret_set: row.secret_set,
    secret_hint: row.secret_hint || '',
    clear_secret: false,
  }
  modal.value = { type: 'edit', id: row.id }
}

function openImport() {
  importForm.value = { content: '', name: '' }
  importFileName.value = ''
  modal.value = { type: 'import' }
}

function openFolderCreate() {
  folderName.value = ''
  modal.value = { type: 'folder-create' }
}

function openDeleteFolder(folder) {
  modal.value = { type: 'folder-delete', folder }
}

async function saveFolder() {
  const name = folderName.value.trim()
  if (!name) return emit('toast', { kind: 'err', message: '请填写文件夹名称' })
  busy.value = true
  try {
    const created = await api.createToolFolder(name)
    emit('toast', { kind: 'ok', message: '文件夹已创建' })
    modal.value = null
    await load()
    activeFolder.value = created.id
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
    await api.deleteToolFolder(removed)
    emit('toast', { kind: 'ok', message: '文件夹已删除，其中的工具已移回根目录' })
    modal.value = null
    if (activeFolder.value === removed) activeFolder.value = 'root'
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

function validateForm() {
  const f = form.value
  if (!f.name.trim()) return '请填写显示名称'
  const c = f.config
  if (f.tool_type === 'tool' && !c.openapi_url.trim() && !c.endpoint.trim()) return '请填写 OpenAPI Schema URL 或 API 基础地址'
  if (f.tool_type === 'workflow' && !c.definition.trim()) return '请填写工作流定义'
  if (f.tool_type === 'skills' && !c.instructions.trim()) return '请填写技能指令'
  if (f.tool_type === 'mcp' && ((c.transport === 'stdio' && !c.command.trim()) || (c.transport !== 'stdio' && !c.url.trim()))) {
    return c.transport === 'stdio' ? '请填写启动命令' : '请填写 MCP 服务地址'
  }
  if (f.tool_type === 'data_source' && !c.address.trim()) return '请填写连接地址'
  return ''
}

async function save() {
  const problem = validateForm()
  if (problem) return emit('toast', { kind: 'err', message: problem })
  busy.value = true
  try {
    const f = form.value
    const config = {}
    for (const [k, v] of Object.entries(f.config)) config[k] = typeof v === 'string' ? v.trim() : v
    if (f.tool_type === 'mcp') {
      if (config.transport === 'stdio') config.url = ''
      else config.command = ''
    }
    const payload = {
      name: f.name.trim(),
      description: f.description.trim(),
      tool_type: f.tool_type,
      folder_id: f.folder_id || null,
      config,
      enabled: f.enabled,
    }
    if (f.secret.trim()) payload.secret = f.secret.trim()
    if (modal.value.id) {
      if (f.clear_secret) payload.clear_secret = true
      await api.updateTool(modal.value.id, payload)
      emit('toast', { kind: 'ok', message: `${typeLabel(f.tool_type)}已更新` })
    } else {
      await api.createTool(payload)
      emit('toast', { kind: 'ok', message: `${typeLabel(f.tool_type)}已登记` })
    }
    modal.value = null
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function toggleEnabled(row) {
  try {
    await api.updateTool(row.id, { enabled: !row.enabled })
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}

async function confirmDelete() {
  busy.value = true
  try {
    await api.deleteTool(modal.value.row.id)
    emit('toast', { kind: 'ok', message: '工具已删除' })
    modal.value = null
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function importSkillsZip(file, fields = {}) {
  busy.value = true
  try {
    const created = await api.importSkillsZip(file, {
      name: (fields.name || '').trim() || null,
      description: (fields.description || '').trim() || null,
      folder_id: fields.folder_id || null,
    })
    emit('toast', { kind: 'ok', message: `已从 ZIP 导入 Skills：${created.name}（${(created.config?.instructions || '').length} 字符）` })
    modal.value = null
    await load()
    return created
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
    return null
  } finally {
    busy.value = false
  }
}

async function onSkillZipFile(e) {
  const file = e.target.files?.[0]
  e.target.value = ''
  if (!file) return
  await importSkillsZip(file, {
    name: form.value.name,
    description: form.value.description,
    folder_id: form.value.folder_id,
  })
}

async function onImportFile(e) {
  const file = e.target.files?.[0]
  if (!file) return
  if (/\.zip$/i.test(file.name)) {
    e.target.value = ''
    importFileName.value = file.name
    await importSkillsZip(file, {
      name: importForm.value.name,
      folder_id: activeFolder.value !== 'root' ? activeFolder.value : null,
    })
    return
  }
  try {
    importForm.value.content = await file.text()
    importFileName.value = file.name
    if (!importForm.value.name) importForm.value.name = file.name.replace(/\.json$/i, '')
  } catch (err) {
    emit('toast', { kind: 'err', message: `读取文件失败：${err.message}` })
  } finally {
    e.target.value = ''
  }
}

async function doImport() {
  if (!importForm.value.content.trim()) return emit('toast', { kind: 'err', message: '请粘贴 JSON 配置或选择 .json 文件' })
  busy.value = true
  try {
    const created = await api.importTool({
      content: importForm.value.content,
      name: importForm.value.name.trim() || null,
      format: 'auto',
      folder_id: activeFolder.value !== 'root' ? activeFolder.value : null,
    })
    emit('toast', { kind: 'ok', message: `已导入并创建：${created.name}（${created.tool_type_label}）` })
    modal.value = null
    await load()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="panel-body tool-page">
    <div class="studio-head">
      <div>
        <h2 class="studio-title">工具</h2>
        <p class="tiny" style="margin: 2px 0 0">
          按六类入口登记工具：工具 / 工作流 / Skills / MCP / 数据源 / 导入创建，支持用文件夹分类。当前版本为登记管理，实际执行与调用能力后续接入。
        </p>
      </div>

      <div v-if="canTool('tools.create') || canTool('tools.import') || canTool('tools.edit')" class="tool-add-wrap" @click.stop>
        <button class="tool-add-btn" :class="{ open: addMenuOpen }" @click="addMenuOpen = !addMenuOpen">
          <ToolIcon type="tool" :size="34" />
          <span class="tool-add-text"><b>添加工具</b><small>脚本工具或工作流工具</small></span>
          <span class="tool-add-caret"><UiIcon :name="addMenuOpen ? 'chevron-up' : 'chevron-down'" :size="14" /></span>
        </button>
        <div v-if="addMenuOpen" class="tool-add-menu" role="menu">
          <template v-for="m in ADD_MENU" :key="m.key">
            <div v-if="m.key === 'folder' && canAddMenu('folder')" class="tool-add-divider"></div>
            <button v-if="canAddMenu(m.key)" class="tool-add-item" role="menuitem" :title="m.desc" @click="menuAction(m.key)">
              <ToolIcon :type="m.key" :size="30" />
              <span>{{ m.label }}</span>
            </button>
          </template>
        </div>
      </div>
    </div>

    <div class="tool-layout">
      <aside class="tool-folder-side glass-card">
        <div class="tool-side-title">工具目录</div>
        <button class="tool-folder-item" :class="{ active: activeFolder === 'root' }" @click="activeFolder = 'root'">
          <ToolIcon type="folder" :size="18" />
          <span class="tf-name">根目录</span>
          <span class="tf-count">{{ rootCount }}</span>
        </button>
        <div v-for="f in folders" :key="f.id" class="tool-folder-row">
          <button class="tool-folder-item" :class="{ active: activeFolder === f.id }" @click="activeFolder = f.id">
            <ToolIcon type="folder" :size="18" />
            <span class="tf-name" :title="f.name">{{ f.name }}</span>
            <span class="tf-count">{{ f.tool_count }}</span>
          </button>
          <button v-if="canTool('tools.edit')" class="tf-del" title="删除文件夹" @click="openDeleteFolder(f)">×</button>
        </div>
        <button v-if="canTool('tools.edit')" class="tool-folder-add" @click="openFolderCreate">＋ 添加文件夹</button>
      </aside>

      <section class="tool-main">
      <div class="studio-toolbar">
      <div class="cat-tabs">
        <button class="cat-tab" :class="{ active: activeType === 'all' }" @click="activeType = 'all'">全部 <span>{{ countOf('all') }}</span></button>
        <button
          v-for="t in types"
          :key="t.key"
          class="cat-tab"
          :class="{ active: activeType === t.key }"
          :title="t.hint"
          @click="activeType = t.key"
        >{{ t.label }} <span>{{ countOf(t.key) }}</span></button>
      </div>
      <div class="studio-tools-right">
        <input v-model="search" class="input" style="width: 210px" placeholder="搜索工具 / 描述 / 配置…" />
      </div>
    </div>

    <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载工具…</div>
    <div v-else-if="!tools.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="toolbox" :size="28" /></span>
      <b>还没有登记工具</b>
      <span>点击右上角「添加工具」，选择 工具 / 工作流 / Skills / MCP / 数据源，或使用「导入创建」解析 OpenAPI / MCP JSON。</span>
    </div>
    <div v-else-if="!filtered.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="search" :size="28" /></span><b>没有匹配的工具</b><span>切换类型或换个搜索关键词试试。</span>
    </div>

    <div v-else class="tool-grid">
      <article v-for="row in filtered" :key="row.id" class="tool-card glass-card">
        <div class="app-card-top">
          <ToolIcon :type="row.tool_type" :size="38" />
          <div class="app-card-titles">
            <div class="app-card-name" :title="row.name">{{ row.name }}</div>
            <div class="app-card-type">{{ row.tool_type_label }} · <UiIcon name="folder" :size="13" /> {{ row.folder_name || '根目录' }}<span v-if="!row.enabled" class="badge orange" style="margin-left: 6px">已禁用</span></div>
          </div>
          <span v-if="row.secret_set" class="badge green" style="margin-left: auto">密钥已保存</span>
        </div>
        <p class="app-card-desc">{{ row.description || '暂无描述' }}</p>
        <div class="key-line">
          <span>配置</span>
          <code class="tool-config" :title="summary(row)">{{ summary(row) }}</code>
        </div>
        <div v-if="row.secret_set" class="key-line">
          <span>密钥</span>
          <code>{{ row.secret_hint }}</code>
          <span class="tiny">加密保存</span>
        </div>
        <div v-if="canTool('tools.edit') || canTool('tools.delete')" class="provider-actions">
          <button v-if="canTool('tools.edit')" class="btn small" @click="toggleEnabled(row)">{{ row.enabled ? '停用' : '启用' }}</button>
          <button v-if="canTool('tools.edit')" class="btn small" @click="openEdit(row)">编辑</button>
          <button v-if="canTool('tools.delete')" class="btn small danger" @click="modal = { type: 'delete', row }">删除</button>
        </div>
      </article>
    </div>
      </section>
    </div>

    <!-- add / edit form: fields vary by tool type -->
    <ModalDialog
      v-if="modal?.type === 'edit'"
      :title="modalTitle()"
      :confirm-text="modal.id ? '保存' : '添加'"
      :busy="busy"
      @close="modal = null"
      @confirm="save"
    >
      <div class="field">
        <span class="field-label">所属文件夹</span>
        <select v-model="form.folder_id" class="select">
          <option value="">根目录</option>
          <option v-for="f in folders" :key="f.id" :value="f.id">{{ f.name }}</option>
        </select>
      </div>
      <div class="field">
        <span class="field-label">显示名称</span>
        <input v-model="form.name" class="input" :placeholder="NAME_PLACEHOLDER[form.tool_type] || '名称'" />
      </div>
      <div class="field">
        <span class="field-label">描述（可选）</span>
        <input v-model="form.description" class="input" placeholder="一句话说明用途" />
      </div>

      <template v-if="form.tool_type === 'tool'">
        <div class="field">
          <span class="field-label">OpenAPI Schema URL</span>
          <input v-model="form.config.openapi_url" class="input mono" placeholder="https://example.com/openapi.json" />
        </div>
        <div class="field">
          <span class="field-label">API 基础地址（可选，覆盖 schema 中的 servers）</span>
          <input v-model="form.config.endpoint" class="input mono" placeholder="https://api.example.com/v1" />
        </div>
        <div class="field">
          <span class="field-label">认证方式</span>
          <select v-model="form.config.auth_type" class="select">
            <option v-for="(label, key) in AUTH_TYPES" :key="key" :value="key">{{ label }}</option>
          </select>
        </div>
        <p class="tiny">工具按 OpenAPI Schema 登记；脚本 / HTTP 调用执行将在后续版本接入。</p>
      </template>

      <template v-else-if="form.tool_type === 'workflow'">
        <div class="field">
          <span class="field-label">工作流定义（YAML / JSON 文本）</span>
          <textarea v-model="form.config.definition" class="textarea mono" rows="7" placeholder="steps:&#10;  - id: fetch&#10;    tool: http&#10;  - id: summarize"></textarea>
        </div>
        <p class="tiny">工作流定义会保存为可调用工具的说明，编排执行能力后续接入。</p>
      </template>

      <template v-else-if="form.tool_type === 'skills'">
        <div v-if="!modal.id" class="field">
          <span class="field-label">从 Skills ZIP 导入（可选）</span>
          <div class="tool-file-row">
            <label class="btn small" :class="{ disabled: busy }" style="cursor: pointer">
              选择 .zip 文件
              <input class="hidden" type="file" accept=".zip,application/zip" :disabled="busy" @change="onSkillZipFile" />
            </label>
            <span class="tiny">自动读取包内 SKILL.md，立即导入为一条新 Skills</span>
          </div>
          <p class="tiny">
            支持含 <b>SKILL.md</b> 的 Skills 包（根目录或子文件夹均可，可带 scripts / references 等）。YAML frontmatter 的
            <code>name</code> / <code>description</code> 和正文会被读取；上面已填的显示名称 / 描述会覆盖包内同名值。
            包内其它文件只在「包内文件清单」中记录路径和大小，不解压、不入库内容、不执行。
          </p>
        </div>
        <div class="field">
          <span class="field-label">技能指令（Markdown）</span>
          <textarea v-model="form.config.instructions" class="textarea" rows="8" placeholder="# 技能名称&#10;&#10;## 适用场景&#10;…&#10;&#10;## 步骤&#10;1. …&#10;2. …"></textarea>
        </div>
        <div v-if="form.config.files" class="field">
          <span class="field-label">包内文件清单（来自 ZIP，仅登记）</span>
          <pre class="tiny" style="white-space: pre-wrap; word-break: break-all; margin: 0">{{ form.config.files }}</pre>
        </div>
        <p class="tiny">Skills 以指令文本形式登记，供后续 Agent / 工作流引用。</p>
      </template>

      <template v-else-if="form.tool_type === 'mcp'">
        <div class="field">
          <span class="field-label">传输方式</span>
          <select v-model="form.config.transport" class="select">
            <option v-for="(label, key) in MCP_TRANSPORTS" :key="key" :value="key">{{ label }}</option>
          </select>
        </div>
        <div v-if="form.config.transport === 'stdio'" class="field">
          <span class="field-label">启动命令</span>
          <input v-model="form.config.command" class="input mono" placeholder="npx -y @modelcontextprotocol/server-filesystem D:/data" />
          <p class="tiny">只登记命令文本，不会在后端执行该命令。</p>
        </div>
        <div v-else class="field">
          <span class="field-label">MCP 服务地址</span>
          <input v-model="form.config.url" class="input mono" :placeholder="form.config.transport === 'sse' ? 'https://mcp.example.com/sse' : 'https://mcp.example.com/mcp'" />
        </div>
        <p class="tiny">MCP 服务连接与工具发现能力后续接入；当前保存传输方式与地址。</p>
      </template>

      <template v-else-if="form.tool_type === 'data_source'">
        <div class="field">
          <span class="field-label">数据源类型</span>
          <select v-model="form.config.kind" class="select">
            <option v-for="(label, key) in DS_KINDS" :key="key" :value="key">{{ label }}</option>
          </select>
        </div>
        <div class="field">
          <span class="field-label">连接地址</span>
          <input v-model="form.config.address" class="input mono" :placeholder="DS_PLACEHOLDER[form.config.kind] || '连接地址'" />
          <p class="tiny">HTTP API / 向量库地址会校验为 http(s)；数据库 / 文件地址仅做登记。地址里不要写密码，凭据请填在下方访问令牌。</p>
        </div>
      </template>

      <div v-if="showSecretField" class="field">
        <span class="field-label">{{ secretLabel }}</span>
        <input
          v-model="form.secret"
          class="input"
          type="password"
          autocomplete="new-password"
          :placeholder="modal.id ? (form.secret_set ? '留空保持现有密钥不变' : '当前未设置，填写即可保存') : '可选，粘贴后加密保存'"
        />
        <label v-if="modal.id && form.secret_set" class="check" style="margin-top: 5px">
          <input v-model="form.clear_secret" type="checkbox" /> 清除已保存的密钥<span v-if="form.secret_hint" class="tiny">（当前 {{ form.secret_hint }}）</span>
        </label>
      </div>

      <div class="field" style="flex-direction: row; align-items: center; gap: 16px">
        <label class="check"><input v-model="form.enabled" type="checkbox" /> 启用</label>
      </div>
      <p class="tiny">密钥加密保存在后端数据库，保存后只回传脱敏提示；工具本身不会在服务端自动运行。</p>
    </ModalDialog>

    <!-- import wizard -->
    <ModalDialog
      v-else-if="modal?.type === 'import'"
      title="导入创建"
      confirm-text="解析并创建"
      :busy="busy"
      @close="modal = null"
      @confirm="doImport"
    >
      <p class="tiny" style="margin-bottom: 8px">
        支持粘贴 <b>OpenAPI 3 / Swagger 2</b>、<b>MCP（mcpServers）</b> 或通用 JSON 配置，自动识别类型并创建为「工具」或「MCP」。只登记元数据，不保存其中的请求头 / 密钥。
        也可以选择 <b>Skills ZIP</b>（含 SKILL.md）直接导入为「Skills」，会读取 frontmatter 的名称 / 描述和正文指令。
      </p>
      <div class="field">
        <span class="field-label">导入 JSON 或 Skills ZIP</span>
        <div class="tool-file-row">
          <label class="btn small" style="cursor: pointer">选择 .json / .zip 文件<input class="hidden" type="file" accept=".json,.zip,application/json,application/zip" @change="onImportFile" /></label>
          <span class="tiny">{{ importFileName || '未选择文件' }}</span>
        </div>
        <textarea v-model="importForm.content" class="textarea mono" rows="9" placeholder='{"openapi":"3.0.0","info":{"title":"Pet API"},"servers":[{"url":"https://api.example.com"}]}'></textarea>
      </div>
      <div class="field">
        <span class="field-label">显示名称（可选，留空使用文档里的 title / 首个 server 名）</span>
        <input v-model="importForm.name" class="input" placeholder="例如：宠物接口" />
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
        <input v-model="folderName" class="input" placeholder="例如：办公 / 研发 / 运维" @keydown.enter.prevent="saveFolder" />
      </div>
      <p class="tiny">文件夹用于给工具分类；创建后会自动切换到该文件夹，随后「添加工具」新建的条目会默认归入当前文件夹。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'folder-delete'"
      title="删除文件夹"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmDeleteFolder"
    >
      <p>确定删除文件夹「{{ modal.folder?.name }}」吗？其中的工具不会被删除，会移回根目录。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'delete'"
      title="删除工具"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmDelete"
    >
      <p>确定删除「{{ modal.row?.name }}」吗？其配置和已加密保存的密钥会一并删除。</p>
    </ModalDialog>
  </div>
</template>
