<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { removeNodeAndIncidentEdges, selectedEdgeStillExists } from '../workflowGraph'
import {
  AGENT_NODE_TYPES,
  AGENT_COMPONENT_GROUPS,
  AGENT_LLM_NODE_TYPES,
  AGENT_SEARCH_MODES,
  AGENT_CONDITION_OPS,
  AGENT_DEFAULT_MODEL_FIELDS,
  AGENT_NODE_MODEL_CATEGORY,
  defaultAgentNodeData,
  blankAgentWorkflow,
} from '../agentWorkflow'
import AgentApiDialog from './AgentApiDialog.vue'
import UiIcon from './UiIcon.vue'

// MaxKB-style advanced-agent workflow canvas. Authoring only: same as workflow
// knowledge bases, the execution engine is not part of the runtime yet.

const NODE_W = 260
const PORT_Y = 21
const NODE_TYPES = AGENT_NODE_TYPES

const props = defineProps({
  app: { type: Object, required: true },
  kbs: { type: Array, default: () => [] },
  meta: { type: Object, default: null },
})
const emit = defineEmits(['back', 'toast', 'changed'])

const nodes = ref([])
const edges = ref([])
const vp = reactive({ x: 20, y: 20, zoom: 1 })
const loading = ref(true)
const saving = ref(false)
const publishing = ref(false)
const published = ref(!!props.app.published)
const publishTime = ref(props.app.publish_time || '')
const lastSaved = ref('')
const selectedNode = ref('')
const selectedEdge = ref('')
const selectedEdgeObj = computed(() => edges.value.find((edge) => edge.id === selectedEdge.value) || null)
const linking = ref(null)
const pickerOpen = ref(false)
const pickerTab = ref('basic')
const pickerSearch = ref('')
const pickerTools = ref([])
const pickerAgents = ref([])
const pickerLoading = ref(false)
const canvasEl = ref(null)
const allModelConfigs = ref([])
const llmConfigs = computed(() => allModelConfigs.value.filter((c) => c.category === 'llm' && c.enabled))
const defaultModels = reactive({})
const modelSettingsOpen = ref(false)
const apiDialogOpen = ref(false)

for (const field of AGENT_DEFAULT_MODEL_FIELDS) defaultModels[field.key] = ''

const nodeTitle = (node) => NODE_TYPES[node.type]?.label || node.type
const nodeIcon = (node) => NODE_TYPES[node.type]?.icon || 'puzzle'
const nodeColor = (node) => NODE_TYPES[node.type]?.color || '#2f7bff'

const pickerTabs = [
  { key: 'basic', label: '基础组件' },
  { key: 'tools', label: '工具' },
  { key: 'agents', label: '智能体' },
]

const filteredGroups = computed(() => {
  const q = pickerSearch.value.trim().toLowerCase()
  return AGENT_COMPONENT_GROUPS.map((group) => ({
    title: group.title,
    items: group.items.filter((type) =>
      !q || (NODE_TYPES[type]?.label || type).toLowerCase().includes(q),
    ),
  })).filter((group) => group.items.length)
})

const filteredTools = computed(() => {
  const q = pickerSearch.value.trim().toLowerCase()
  return pickerTools.value.filter((tool) =>
    !q || [tool.name, tool.description].some((value) => String(value || '').toLowerCase().includes(q)),
  )
})

const filteredAgents = computed(() => {
  const q = pickerSearch.value.trim().toLowerCase()
  return pickerAgents.value.filter((item) =>
    item.id !== props.app.id &&
    (!q || [item.name, item.description].some((value) => String(value || '').toLowerCase().includes(q))),
  )
})

function hydrateNode(n) {
  const defaults = defaultAgentNodeData(n.type)
  const data = { ...defaults, ...(n.data || {}) }
  if (n.type === 'kb_search' && !Array.isArray(data.knowledge_ids)) data.knowledge_ids = []
  if (n.type === 'condition' && !Array.isArray(data.branches)) {
    data.branches = [{ id: 'branch-1', label: '满足条件', field: '', operator: 'not_empty', value: '' }]
  }
  if (n.type === 'start' && !Array.isArray(data.params)) data.params = []
  return { ...n, data, collapsed: !!n.collapsed }
}

function upstreamOptions(node) {
  const opts = []
  for (const edge of edges.value) {
    if (edge.target !== node.id) continue
    const src = nodes.value.find((n) => n.id === edge.source)
    if (!src) continue
    for (const out of NODE_TYPES[src.type]?.outputs || []) {
      opts.push({ value: `${src.id}:${out.key}`, label: `${nodeTitle(src)} > ${out.label}` })
    }
  }
  return opts
}

function portPos(node, which) {
  return { x: node.position.x + (which === 'out' ? NODE_W : 0), y: node.position.y + PORT_Y }
}

function bezier(a, b) {
  const dx = Math.max(50, Math.abs(b.x - a.x) / 2)
  return `M ${a.x} ${a.y} C ${a.x + dx} ${a.y}, ${b.x - dx} ${b.y}, ${b.x} ${b.y}`
}
function edgePath(edge) {
  const s = nodes.value.find((n) => n.id === edge.source)
  const t = nodes.value.find((n) => n.id === edge.target)
  if (!s || !t) return ''
  return bezier(portPos(s, 'out'), portPos(t, 'in'))
}
function edgeMid(edge) {
  const s = nodes.value.find((n) => n.id === edge.source)
  const t = nodes.value.find((n) => n.id === edge.target)
  if (!s || !t) return { x: 0, y: 0 }
  const a = portPos(s, 'out')
  const b = portPos(t, 'in')
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
}
const tempPath = computed(() => {
  if (!linking.value) return ''
  const src = nodes.value.find((n) => n.id === linking.value.source)
  if (!src) return ''
  return bezier(portPos(src, 'out'), { x: linking.value.x, y: linking.value.y })
})
const worldStyle = computed(() => ({
  transform: `translate(${vp.x}px, ${vp.y}px) scale(${vp.zoom})`,
  transformOrigin: '0 0',
}))

async function load() {
  loading.value = true
  try {
    const data = await api.getAgentWorkflow(props.app.id)
    const def = data.definition || blankAgentWorkflow(props.app.name || '', props.app.description || '')
    nodes.value = (def.nodes || []).map(hydrateNode)
    edges.value = def.edges || []
    const view = def.viewport
    if (view) {
      vp.x = Number(view.x) || 0
      vp.y = Number(view.y) || 0
      vp.zoom = Math.min(1.8, Math.max(0.4, Number(view.zoom) || 1))
    } else {
      vp.x = 20
      vp.y = 20
      vp.zoom = 1
    }
    lastSaved.value = data.update_time || ''
    published.value = !!props.app.published
    publishTime.value = props.app.publish_time || ''
    const savedDefaults = def.default_models || {}
    for (const field of AGENT_DEFAULT_MODEL_FIELDS) {
      defaultModels[field.key] = savedDefaults[field.key] || ''
    }
    selectedNode.value = ''
    selectedEdge.value = ''
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}

async function loadModelConfigs() {
  try {
    const data = await api.modelConfigs()
    allModelConfigs.value = data.items || []
  } catch {
    allModelConfigs.value = []
  }
}

onMounted(() => {
  load()
  loadModelConfigs()
  document.addEventListener('click', closePicker)
})
onBeforeUnmount(() => document.removeEventListener('click', closePicker))
watch(() => props.app.id, () => { if (props.app.id) load() })

function fmtSaved(iso) {
  if (!iso) return '未保存'
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}

// ---------------------------------------------------------------- interactions
function closePicker() { pickerOpen.value = false }

async function togglePicker() {
  pickerOpen.value = !pickerOpen.value
  if (!pickerOpen.value) return
  pickerSearch.value = ''
  pickerLoading.value = true
  try {
    const [tools, apps] = await Promise.all([api.tools(), api.apps()])
    pickerTools.value = (tools.items || []).filter((t) => t.enabled !== false)
    pickerAgents.value = (apps.items || []).filter((a) => a.id !== props.app.id)
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    pickerLoading.value = false
  }
}

function switchPickerTab(key) {
  pickerTab.value = key
  pickerSearch.value = ''
}

function addNode(type, extraData = {}) {
  pickerOpen.value = false
  const rect = canvasEl.value?.getBoundingClientRect()
  const cx = rect ? (rect.width / 2 - vp.x) / vp.zoom : 200
  const cy = rect ? (rect.height / 2 - vp.y) / vp.zoom : 120
  const id = `${type}-${Date.now()}`
  const data = { ...defaultAgentNodeData(type), ...extraData }
  nodes.value.push({
    id,
    type,
    position: {
      x: Math.round(cx - NODE_W / 2 + (nodes.value.length % 3) * 24),
      y: Math.round(cy - 40 + (nodes.value.length % 3) * 18),
    },
    data,
    collapsed: false,
  })
  selectedNode.value = id
  selectedEdge.value = ''
}

function pickTool(tool) {
  addNode('tool', { tool_id: tool.id, tool_name: tool.name })
}

function pickAgent(item) {
  addNode('agent', { agent_id: item.id, agent_name: item.name })
}

function deleteNode(node) {
  const next = removeNodeAndIncidentEdges(nodes.value, edges.value, node.id)
  nodes.value = next.nodes
  edges.value = next.edges
  if (selectedNode.value === node.id) selectedNode.value = ''
  if (!selectedEdgeStillExists(edges.value, selectedEdge.value)) selectedEdge.value = ''
  if (linking.value && linking.value.source === node.id) linking.value = null
}

function toggleCollapse(node) {
  node.collapsed = !node.collapsed
}

function selectEdge(edge) {
  selectedEdge.value = selectedEdge.value === edge.id ? '' : edge.id
  selectedNode.value = ''
}
function deleteSelectedEdge() {
  edges.value = edges.value.filter((e) => e.id !== selectedEdge.value)
  selectedEdge.value = ''
}

function startNodeDrag(node, e) {
  if (e.button !== 0 || e.target.closest('input, select, textarea, button, label')) return
  selectedNode.value = node.id
  selectedEdge.value = ''
  const startX = e.clientX
  const startY = e.clientY
  const origX = node.position.x
  const origY = node.position.y
  const onMove = (ev) => {
    node.position.x = Math.round(origX + (ev.clientX - startX) / vp.zoom)
    node.position.y = Math.round(origY + (ev.clientY - startY) / vp.zoom)
  }
  const onUp = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
}

function startLink(node, e) {
  e.preventDefault()
  const rect = canvasEl.value.getBoundingClientRect()
  linking.value = {
    source: node.id,
    x: (e.clientX - rect.left - vp.x) / vp.zoom,
    y: (e.clientY - rect.top - vp.y) / vp.zoom,
  }
  const onMove = (ev) => {
    const r = canvasEl.value.getBoundingClientRect()
    linking.value.x = (ev.clientX - r.left - vp.x) / vp.zoom
    linking.value.y = (ev.clientY - r.top - vp.y) / vp.zoom
  }
  const onUp = (ev) => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
    const el = document.elementFromPoint(ev.clientX, ev.clientY)
    const portEl = el && el.closest ? el.closest('[data-port="in"]') : null
    const target = portEl ? portEl.dataset.node : null
    if (target && target !== node.id && !edges.value.some((ed) => ed.source === node.id && ed.target === target)) {
      edges.value.push({ id: `edge-${Date.now()}`, source: node.id, target })
    }
    linking.value = null
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
}

function onCanvasPointerDown(e) {
  if (e.button !== 0) return
  if (e.target.closest('.wf-node') || e.target.closest('.wf-topbar') || e.target.closest('.wf-zoom-controls')) return
  selectedNode.value = ''
  selectedEdge.value = ''
  const startX = e.clientX
  const startY = e.clientY
  const origX = vp.x
  const origY = vp.y
  const onMove = (ev) => {
    vp.x = origX + (ev.clientX - startX)
    vp.y = origY + (ev.clientY - startY)
  }
  const onUp = () => {
    window.removeEventListener('pointermove', onMove)
    window.removeEventListener('pointerup', onUp)
  }
  window.addEventListener('pointermove', onMove)
  window.addEventListener('pointerup', onUp)
}

function onWheel(e) {
  const factor = e.deltaY < 0 ? 1.08 : 1 / 1.08
  vp.zoom = Math.min(1.8, Math.max(0.4, Number(vp.zoom.toFixed(3)) * factor))
}
function zoomIn() { vp.zoom = Math.min(1.8, Number((vp.zoom * 1.2).toFixed(3))) }
function zoomOut() { vp.zoom = Math.max(0.4, Number((vp.zoom / 1.2).toFixed(3))) }
function resetView() { vp.x = 20; vp.y = 20; vp.zoom = 1 }

function addBranch(node) {
  if (!Array.isArray(node.data.branches)) node.data.branches = []
  node.data.branches.push({
    id: `branch-${Date.now()}`,
    label: `分支 ${node.data.branches.length + 1}`,
    field: '',
    operator: 'not_empty',
    value: '',
  })
}
function removeBranch(node, index) {
  node.data.branches.splice(index, 1)
}

function addParam(node) {
  if (!Array.isArray(node.data.params)) node.data.params = []
  node.data.params.push({ key: `param${node.data.params.length + 1}`, label: '参数', required: false })
}
function removeParam(node, index) {
  node.data.params.splice(index, 1)
}

async function save() {
  saving.value = true
  try {
    const plain = JSON.parse(JSON.stringify({
      nodes: nodes.value,
      edges: edges.value,
      viewport: { x: vp.x, y: vp.y, zoom: vp.zoom },
      default_models: { ...defaultModels },
    }))
    const data = await api.saveAgentWorkflow(props.app.id, plain)
    lastSaved.value = data.update_time || lastSaved.value
    emit('toast', { kind: 'ok', message: '高级智能体工作流已保存' })
    return true
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
    return false
  } finally {
    saving.value = false
  }
}

function modelsFor(category) {
  return allModelConfigs.value.filter((c) => c.category === category && c.enabled)
}

// 把「默认模型设置」写入所有使用模型的节点（节点表单选「跟随默认模型」时，
// 其 model 为空；这里改为具体配置 ID，之后仍可在节点里改回）。
function applyDefaultsToNodes() {
  let count = 0
  for (const node of nodes.value) {
    const category = AGENT_NODE_MODEL_CATEGORY[node.type]
    const modelId = category ? defaultModels[category] : ''
    if (!modelId) continue
    if (!node.data || typeof node.data !== 'object') node.data = {}
    node.data.model = modelId
    count += 1
  }
  emit('toast', {
    kind: count ? 'ok' : 'err',
    message: count ? `已把默认模型应用到 ${count} 个节点（保存后生效）` : '没有可应用默认模型的节点',
  })
}

async function saveDefaultModels() {
  if (await save()) modelSettingsOpen.value = false
}

function openChatWindow() {
  window.open(`${window.location.origin}${window.location.pathname}#/chat/${encodeURIComponent(props.app.id)}`, '_blank')
}

// 发布前先把当前画布保存，成功后再切换发布状态（和简易智能体一致）。
async function togglePublish() {
  if (publishing.value) return
  publishing.value = true
  try {
    if (!(await save())) return
    const updated = await api.updateApp(props.app.id, { published: !published.value })
    published.value = !!updated.published
    publishTime.value = updated.publish_time || ''
    emit('changed', updated)
    emit('toast', { kind: 'ok', message: updated.published ? '智能体已发布' : '已取消发布' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    publishing.value = false
  }
}
</script>

<template>
  <div class="panel-body tool-page agent-wf-page">
    <div class="wf-root">
      <div class="wf-topbar">
        <button class="btn small" @click="emit('back')"><UiIcon name="arrow-left" :size="14" /> 返回</button>
        <span class="badge violet">高级智能体</span>
        <b class="agent-wf-name" :title="app.name">{{ app.name }}</b>
        <span class="badge" :class="published ? 'green' : 'orange'">{{ published ? '已发布' : '未发布' }}</span>
        <span class="tiny">保存时间：{{ fmtSaved(lastSaved) }}</span>
        <div class="wf-topbar-right">
          <div class="wf-add-wrap agent-picker-wrap" @click.stop>
            <button class="btn" @click="togglePicker">＋ 添加组件</button>
            <div v-if="pickerOpen" class="agent-picker" role="dialog" aria-label="添加组件">
              <div class="agent-picker-tabs" role="tablist">
                <button
                  v-for="tab in pickerTabs"
                  :key="tab.key"
                  class="agent-picker-tab"
                  :class="{ active: pickerTab === tab.key }"
                  role="tab"
                  @click="switchPickerTab(tab.key)"
                >{{ tab.label }}</button>
              </div>
              <label class="agent-picker-search">
                <input v-model="pickerSearch" class="input" placeholder="按名称搜索" />
                <UiIcon name="search" :size="16" />
              </label>
              <div class="agent-picker-body">
                <template v-if="pickerTab === 'basic'">
                  <section v-for="group in filteredGroups" :key="group.title" class="agent-picker-group">
                    <div class="agent-picker-group-title">{{ group.title }}</div>
                    <div class="agent-picker-grid">
                      <button v-for="t in group.items" :key="t" class="agent-picker-item" @click="addNode(t)">
                        <span class="agent-picker-ico" :style="{ background: NODE_TYPES[t].color }"><UiIcon :name="NODE_TYPES[t].icon" :size="17" /></span>
                        <span class="agent-picker-label">{{ NODE_TYPES[t].label }}</span>
                      </button>
                    </div>
                  </section>
                  <div v-if="!filteredGroups.length" class="agent-picker-empty">没有匹配的组件</div>
                </template>
                <template v-else-if="pickerTab === 'tools'">
                  <div v-if="pickerLoading" class="agent-picker-empty"><span class="spinner"></span> 加载中…</div>
                  <div v-else-if="!filteredTools.length" class="agent-picker-empty">{{ pickerTools.length ? '没有匹配的工具' : '暂无工具，请先到「工具」页登记' }}</div>
                  <div v-else class="agent-picker-grid">
                    <button v-for="tool in filteredTools" :key="tool.id" class="agent-picker-item" :title="tool.description || tool.name" @click="pickTool(tool)">
                      <span class="agent-picker-ico" style="background: #1fb85a"><UiIcon name="toolbox" :size="17" /></span>
                      <span class="agent-picker-label">{{ tool.name }}</span>
                    </button>
                  </div>
                </template>
                <template v-else>
                  <div v-if="pickerLoading" class="agent-picker-empty"><span class="spinner"></span> 加载中…</div>
                  <div v-else-if="!filteredAgents.length" class="agent-picker-empty">{{ pickerAgents.length ? '没有匹配的智能体' : '暂无其他智能体' }}</div>
                  <div v-else class="agent-picker-grid">
                    <button v-for="item in filteredAgents" :key="item.id" class="agent-picker-item" :title="item.description || item.name" @click="pickAgent(item)">
                      <span class="agent-picker-ico" style="background: #7c5cff"><UiIcon name="bot" :size="17" /></span>
                      <span class="agent-picker-label">{{ item.name }}</span>
                    </button>
                  </div>
                </template>
              </div>
            </div>
          </div>
          <button class="btn" @click="modelSettingsOpen = true"><UiIcon name="settings" :size="14" /> 默认模型设置</button>
          <button class="btn" @click="apiDialogOpen = true"><UiIcon name="link" :size="14" /> API 访问</button>
          <button class="btn" @click="openChatWindow"><UiIcon name="message" :size="14" /> 去对话</button>
          <button class="btn" disabled title="执行引擎后续接入"><UiIcon name="play" :size="14" /> 调试</button>
          <button class="btn" :disabled="saving || publishing" @click="save">
            <span v-if="saving" class="spinner"></span>{{ saving ? '保存中…' : '保存' }}
          </button>
          <button class="btn primary" :disabled="saving || publishing" @click="togglePublish">
            <span v-if="publishing" class="spinner"></span>{{ publishing ? '发布中…' : (published ? '取消发布' : '发布') }}
          </button>
        </div>
      </div>

      <div class="wf-canvas" ref="canvasEl" @pointerdown="onCanvasPointerDown" @wheel.prevent="onWheel">
        <div class="wf-world" :style="worldStyle">
          <svg class="wf-edges" width="6000" height="4000">
            <path
              v-for="edge in edges"
              :key="edge.id"
              class="wf-edge"
              :class="{ selected: selectedEdge === edge.id }"
              :d="edgePath(edge)"
              @click.stop="selectEdge(edge)"
            />
            <path v-if="linking" class="wf-edge temp" :d="tempPath" />
          </svg>
          <button
            v-if="selectedEdgeObj"
            class="wf-edge-del"
            :style="{ left: edgeMid(selectedEdgeObj).x + 'px', top: edgeMid(selectedEdgeObj).y + 'px' }"
            title="删除连线"
            @click.stop="deleteSelectedEdge"
          >×</button>

          <div
            v-for="node in nodes"
            :key="node.id"
            class="wf-node"
            :class="[`wf-agt-${node.type}`, { selected: selectedNode === node.id }]"
            :style="{ left: node.position.x + 'px', top: node.position.y + 'px', width: NODE_W + 'px' }"
          >
            <div class="wf-node-head" @pointerdown="startNodeDrag(node, $event)">
              <span class="wf-node-ico" :style="{ background: nodeColor(node) }"><UiIcon :name="nodeIcon(node)" :size="14" /></span>
              <b class="wf-node-title" :title="nodeTitle(node)">{{ nodeTitle(node) }}</b>
              <button class="wf-node-btn" :title="node.collapsed ? '展开' : '折叠'" @click.stop="toggleCollapse(node)"><UiIcon :name="node.collapsed ? 'chevron-down' : 'chevron-up'" :size="12" /></button>
              <button v-if="node.type !== 'start' && node.type !== 'base'" class="wf-node-btn" title="删除节点" @click.stop="deleteNode(node)"><UiIcon name="close" :size="12" /></button>
            </div>
            <div v-if="!node.collapsed" class="wf-node-body">
              <template v-if="node.type === 'base'">
                <div class="wf-group-title">基本信息</div>
                <label class="wf-field-label">名称 <em>*</em></label>
                <input v-model="node.data.name" class="wf-input" maxlength="150" placeholder="智能体名称" />
                <label class="wf-field-label">描述</label>
                <textarea v-model="node.data.description" class="wf-input wf-textarea" rows="2" maxlength="256" placeholder="描述该智能体的应用场景及用途"></textarea>
                <label class="wf-field-label">开场白</label>
                <textarea v-model="node.data.opening_remarks" class="wf-input wf-textarea" rows="2" maxlength="4000" placeholder="用户打开对话时显示的开场白"></textarea>
              </template>

              <template v-else-if="node.type === 'start'">
                <div class="wf-group-title">参数设置</div>
                <table class="wf-param-table">
                  <thead><tr><th>参数</th><th>显示名称</th><th>必填</th><th></th></tr></thead>
                  <tbody>
                    <tr v-for="(p, idx) in node.data.params" :key="p.key || idx">
                      <td><input v-model="p.key" class="wf-input agt-mini-input" placeholder="key" /></td>
                      <td><input v-model="p.label" class="wf-input agt-mini-input" placeholder="显示名称" /></td>
                      <td><input type="checkbox" v-model="p.required" /></td>
                      <td><button class="wf-node-btn" title="删除参数" @click.stop="removeParam(node, idx)"><UiIcon name="close" :size="11" /></button></td>
                    </tr>
                    <tr v-if="!node.data.params.length"><td colspan="4" class="wf-none">暂无参数</td></tr>
                  </tbody>
                </table>
                <button class="wf-mini-add" @click.stop="addParam(node)">＋ 添加参数</button>
              </template>

              <template v-else-if="node.type === 'kb_search'">
                <div class="wf-group-title">节点设置</div>
                <label class="wf-field-label">知识库</label>
                <div class="agt-kb-picks">
                  <label v-for="kb in kbs" :key="kb.id" class="check">
                    <input type="checkbox" :value="kb.id" v-model="node.data.knowledge_ids" /> {{ kb.name }}
                  </label>
                  <span v-if="!kbs.length" class="tiny">暂无知识库</span>
                </div>
                <label class="wf-field-label">检索模式</label>
                <select v-model="node.data.mode" class="wf-input">
                  <option v-for="(label, key) in AGENT_SEARCH_MODES" :key="key" :value="key">{{ label }}</option>
                </select>
                <label class="wf-field-label">引用段落数 top_k</label>
                <input v-model.number="node.data.top_k" class="wf-input" type="number" min="1" max="50" />
              </template>

              <template v-else-if="node.type === 'condition'">
                <div class="wf-group-title">条件分支</div>
                <div v-for="(b, idx) in node.data.branches" :key="b.id || idx" class="agt-branch">
                  <input v-model="b.label" class="wf-input" placeholder="分支名称" />
                  <select v-model="b.field" class="wf-input">
                    <option value="">选择上游变量</option>
                    <option v-for="opt in upstreamOptions(node)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
                  </select>
                  <select v-model="b.operator" class="wf-input">
                    <option v-for="(label, key) in AGENT_CONDITION_OPS" :key="key" :value="key">{{ label }}</option>
                  </select>
                  <input v-if="b.operator === 'contains' || b.operator === 'equals'" v-model="b.value" class="wf-input" placeholder="比较值" />
                  <button class="wf-mini-add" @click.stop="removeBranch(node, idx)">删除此分支</button>
                </div>
                <button class="wf-mini-add" @click.stop="addBranch(node)">＋ 添加分支</button>
              </template>

              <template v-else-if="node.type === 'llm'">
                <div class="wf-group-title">节点设置</div>
                <label class="wf-field-label">模型</label>
                <select v-model="node.data.model" class="wf-input">
                  <option value="">跟随默认模型</option>
                  <option v-for="c in llmConfigs" :key="c.id" :value="c.id">{{ c.name }} · {{ c.model_name }}</option>
                </select>
                <label class="wf-field-label">系统提示词</label>
                <textarea v-model="node.data.system_prompt" class="wf-input wf-textarea" rows="2" placeholder="设定 AI 的角色与回答要求…"></textarea>
                <label class="wf-field-label">用户提示词</label>
                <textarea v-model="node.data.user_prompt" class="wf-input wf-textarea" rows="3" placeholder="可使用 {data} / {question} 变量"></textarea>
                <label class="wf-field-label">历史记录数</label>
                <input v-model.number="node.data.history_count" class="wf-input" type="number" min="0" max="20" />
              </template>

              <template v-else-if="node.type === 'reply'">
                <div class="wf-group-title">节点设置</div>
                <label class="wf-field-label">回复内容</label>
                <textarea v-model="node.data.content" class="wf-input wf-textarea" rows="3" placeholder="支持引用上游变量，如 {start:question}"></textarea>
              </template>

              <template v-else>
                <div class="wf-group-title">节点设置</div>
                <template v-if="AGENT_LLM_NODE_TYPES.includes(node.type)">
                  <label class="wf-field-label">模型</label>
                  <select v-model="node.data.model" class="wf-input">
                    <option value="">跟随默认模型</option>
                    <option v-for="c in llmConfigs" :key="c.id" :value="c.id">{{ c.name }} · {{ c.model_name }}</option>
                  </select>
                  <label class="wf-field-label">提示词</label>
                  <textarea v-model="node.data.prompt" class="wf-input wf-textarea" rows="3" placeholder="写一段提示词…"></textarea>
                  <p class="tiny wf-note">该组件为规划项，执行引擎后续接入。</p>
                </template>
                <template v-else-if="node.type === 'tool'">
                  <p class="tiny wf-note">已选工具：{{ node.data.tool_name || '未选择' }}</p>
                </template>
                <template v-else-if="node.type === 'agent'">
                  <p class="tiny wf-note">已选智能体：{{ node.data.agent_name || '未选择' }}</p>
                </template>
                <template v-else>
                  <p class="tiny wf-note">该组件已登记到画布；详细配置与执行引擎后续接入。</p>
                </template>
              </template>

              <div v-if="(NODE_TYPES[node.type]?.outputs || []).length" class="wf-node-outputs">
                <div class="wf-group-title">输出参数</div>
                <div v-for="out in NODE_TYPES[node.type].outputs" :key="out.key" class="wf-output">{{ out.label }}</div>
              </div>
            </div>
            <span
              v-if="(NODE_TYPES[node.type]?.outputs || []).length"
              class="wf-port out"
              data-port="out"
              :data-node="node.id"
              title="拖拽连线"
              @pointerdown.stop="startLink(node, $event)"
            ></span>
            <span
              v-if="node.type !== 'start' && node.type !== 'base'"
              class="wf-port in"
              data-port="in"
              :data-node="node.id"
            ></span>
          </div>
        </div>

        <div class="wf-zoom-controls" @click.stop>
          <button class="wf-zoom-btn" title="缩小" @click="zoomOut"><UiIcon name="minus" :size="14" /></button>
          <span class="wf-zoom-value">{{ Math.round(vp.zoom * 100) }}%</span>
          <button class="wf-zoom-btn" title="放大" @click="zoomIn"><UiIcon name="plus" :size="14" /></button>
          <button class="wf-zoom-btn" title="重置视图" @click="resetView"><UiIcon name="target" :size="14" /></button>
        </div>
        <div v-if="loading" class="wf-loading"><span class="spinner"></span> 加载工作流…</div>
      </div>
    </div>

    <div v-if="modelSettingsOpen" class="model-drawer-mask" @click.self="modelSettingsOpen = false">
      <aside class="model-drawer" role="dialog" aria-label="默认模型设置">
        <div class="md-head">
          <h3 class="md-title">默认模型设置</h3>
          <p class="tiny md-sub">节点选择「默认模型」时，将使用以下配置。</p>
        </div>
        <div class="md-body">
          <label v-for="field in AGENT_DEFAULT_MODEL_FIELDS" :key="field.key" class="md-field">
            <span class="md-label">{{ field.label }}</span>
            <select v-model="defaultModels[field.key]" class="md-select">
              <option value="">{{ field.placeholder }}</option>
              <option v-for="cfg in modelsFor(field.key)" :key="cfg.id" :value="cfg.id">{{ cfg.name }} · {{ cfg.model_name }}</option>
            </select>
          </label>
        </div>
        <div class="md-foot">
          <button class="btn" @click="applyDefaultsToNodes">应用到所有节点</button>
          <button class="btn primary" :disabled="saving" @click="saveDefaultModels">保存</button>
        </div>
      </aside>
    </div>

    <AgentApiDialog
      v-if="apiDialogOpen"
      :agent="app"
      @close="apiDialogOpen = false"
      @toast="(t) => emit('toast', t)"
    />
  </div>
</template>

<style scoped>
.agent-wf-page { overflow: auto; }
.agent-wf-name { font-size: 14px; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-wf-page .wf-canvas { height: calc(100vh - 230px); min-height: 520px; }
.agt-kb-picks { display: flex; flex-direction: column; gap: 4px; }
.agt-branch { display: flex; flex-direction: column; gap: 4px; padding: 6px; margin-bottom: 5px; border: 1px dashed var(--hair-2); border-radius: 8px; }
.agt-mini-input { padding: 4px 6px; font-size: 10px; }

/* 「添加组件」面板（MaxKB 式：基础组件 / 工具 / 智能体 + 搜索 + 分组） */
.agent-picker {
  position: absolute; top: calc(100% + 8px); right: 0; z-index: 60;
  width: 640px; max-width: 86vw; max-height: min(660px, calc(100vh - 180px));
  display: flex; flex-direction: column; overflow: hidden;
  background: var(--tab-active); border: 1px solid var(--edge-strong);
  border-radius: 16px; box-shadow: var(--sh-3);
}
.agent-picker-tabs { display: flex; gap: 4px; padding: 6px 14px 0; border-bottom: 1px solid var(--hair-2); flex: none; }
.agent-picker-tab {
  border: 0; background: transparent; color: var(--ink-2); font-size: 13px; font-weight: 600;
  padding: 10px 12px; border-bottom: 2px solid transparent; margin-bottom: -1px; transition: color .14s;
}
.agent-picker-tab:hover { color: var(--ink); }
.agent-picker-tab.active { color: var(--accent); border-bottom-color: var(--accent); }
.agent-picker-search { position: relative; display: flex; align-items: center; margin: 14px 16px 6px; flex: none; }
.agent-picker-search .input {
  width: 100%; padding: 9px 34px 9px 12px; font-size: 13px; color: var(--ink);
  background: var(--glass); border: 1px solid var(--hair); border-radius: 10px; outline: none;
}
.agent-picker-search .input:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
.agent-picker-search .ui-icon { position: absolute; right: 11px; color: var(--ink-3); pointer-events: none; }
.agent-picker-body { flex: 1 1 auto; min-height: 0; overflow: auto; padding: 2px 16px 16px; }
.agent-picker-group { margin-top: 4px; }
.agent-picker-group-title { font-size: 12px; font-weight: 600; color: var(--ink-2); margin: 12px 2px 8px; }
.agent-picker-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; padding-top: 2px; }
.agent-picker-item {
  display: flex; align-items: center; gap: 10px; min-width: 0;
  padding: 8px 10px; border: 1px solid var(--hair-2); border-radius: 10px;
  background: var(--card-bg); color: var(--ink); font-size: 13px; text-align: left;
  transition: border-color .14s, transform .14s, box-shadow .14s;
}
.agent-picker-item:hover { border-color: var(--accent-2); transform: translateY(-1px); box-shadow: var(--sh-1); }
.agent-picker-ico { width: 30px; height: 30px; border-radius: 8px; display: grid; place-items: center; color: #fff; flex: none; }
.agent-picker-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.agent-picker-empty { padding: 30px 10px; text-align: center; color: var(--ink-2); font-size: 12.5px; display: flex; align-items: center; justify-content: center; gap: 8px; }

/* 「默认模型设置」右侧抽屉 */
.model-drawer-mask { position: fixed; inset: 0; z-index: 70; display: flex; justify-content: flex-end; background: rgba(10, 16, 30, 0.16); }
.model-drawer {
  width: min(430px, 96vw); height: 100%; display: flex; flex-direction: column;
  padding: 22px 22px 18px; background: var(--tab-active); border-left: 1px solid var(--hair);
  box-shadow: -18px 0 60px rgba(16, 22, 36, 0.18);
}
.md-head { flex: none; margin-bottom: 16px; }
.md-title { font-size: 19px; }
.md-sub { margin: 6px 0 0; font-size: 12px; }
.md-body { flex: 1 1 auto; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: 15px; padding-right: 4px; }
.md-field { display: flex; flex-direction: column; gap: 7px; }
.md-label { font-size: 13px; font-weight: 600; color: var(--ink); }
.md-select {
  width: 100%; height: 40px; padding: 0 12px; font-size: 13px; color: var(--ink);
  background: var(--glass); border: 1px solid var(--edge); border-radius: 10px; outline: none;
}
.md-select:focus { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent-soft); }
.md-foot { flex: none; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding-top: 14px; margin-top: 10px; border-top: 1px solid var(--hair-2); }
</style>
