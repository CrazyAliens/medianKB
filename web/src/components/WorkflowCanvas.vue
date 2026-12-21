<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { removeNodeAndIncidentEdges, selectedEdgeStillExists } from '../workflowGraph'
import UiIcon from './UiIcon.vue'

// MaxKB-style workflow canvas. Registration / authoring only: the execution
// engine is not part of the runtime yet (调试 stays disabled).

const NODE_W = 260
const PORT_Y = 21

const NODE_TYPES = {
  start: { label: '基本信息', icon: 'clipboard', color: '#f2a53a', outputs: [{ key: 'knowledge', label: '知识库 {knowledge}' }] },
  extract: { label: '文档内容提取', icon: 'file-text', color: '#2f7bff', outputs: [{ key: 'content', label: '文档内容 {content}' }, { key: 'document_list', label: '文档列表 {document_list}' }] },
  segment: { label: '智能分段', icon: 'scissors', color: '#2f7bff', outputs: [{ key: 'paragraph_list', label: '分段列表 {paragraph_list}' }] },
  kb_write: { label: '知识库写入', icon: 'database', color: '#2f7bff', outputs: [] },
  kb_search: { label: '知识库检索', icon: 'search', color: '#2f7bff', outputs: [{ key: 'hits', label: '命中结果 {hits}' }] },
  llm: { label: '大语言模型', icon: 'bot', color: '#7c5cff', outputs: [{ key: 'answer', label: '回答 {answer}' }] },
}

const ADDABLE = ['extract', 'segment', 'kb_write', 'kb_search', 'llm']
const STRATEGIES = { smart: '智能分段（推荐）', title: '按标题分段', custom: '自定义长度' }
const SEARCH_MODES = { blend: '混合 RRF', keywords: '关键词 BM25', embedding: '语义向量' }

const props = defineProps({
  kbId: { type: String, required: true },
  kbName: { type: String, default: '' },
})
const emit = defineEmits(['toast'])

const nodes = ref([])
const edges = ref([])
const vp = reactive({ x: 40, y: 40, zoom: 1 })
const loading = ref(true)
const saving = ref(false)
const lastSaved = ref('')
const selectedNode = ref('')
const selectedEdge = ref('')
const selectedEdgeObj = computed(() => edges.value.find((edge) => edge.id === selectedEdge.value) || null)
const linking = ref(null)
const addMenuOpen = ref(false)
const canvasEl = ref(null)
const llmConfigs = ref([])

const nodeTitle = (node) => {
  if (node.type === 'start') return '基本信息'
  return NODE_TYPES[node.type]?.label || node.type
}
const nodeIcon = (node) => NODE_TYPES[node.type]?.icon || 'puzzle'
const nodeColor = (node) => NODE_TYPES[node.type]?.color || '#2f7bff'

function defaultData(type) {
  if (type === 'extract') return { source: 'upload' }
  if (type === 'segment') return { source: '', strategy: 'smart', chunk_length: 256, assoc_question: true, assoc_title: true }
  if (type === 'kb_write') return { input: '' }
  if (type === 'kb_search') return { mode: 'blend', top_k: 5 }
  if (type === 'llm') return { model: '', prompt: '' }
  return {}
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
    const data = await api.getKbWorkflow(props.kbId)
    const def = data.definition || { nodes: [], edges: [], viewport: null }
    nodes.value = def.nodes || []
    edges.value = def.edges || []
    if (def.viewport) Object.assign(vp, def.viewport)
    lastSaved.value = data.update_time || ''
    selectedNode.value = ''
    selectedEdge.value = ''
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}

async function loadLlmConfigs() {
  try {
    const data = await api.modelConfigs('llm')
    llmConfigs.value = (data.items || []).filter((c) => c.enabled)
  } catch {
    llmConfigs.value = []
  }
}

onMounted(() => {
  load()
  loadLlmConfigs()
  document.addEventListener('click', closeAddMenu)
})
onBeforeUnmount(() => document.removeEventListener('click', closeAddMenu))
watch(() => props.kbId, () => { if (props.kbId) load() })

function fmtSaved(iso) {
  if (!iso) return '未保存'
  const d = new Date(iso)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}

// ---------------------------------------------------------------- interactions
function closeAddMenu() { addMenuOpen.value = false }

function addNode(type) {
  addMenuOpen.value = false
  const rect = canvasEl.value?.getBoundingClientRect()
  const cx = rect ? (rect.width / 2 - vp.x) / vp.zoom : 200
  const cy = rect ? (rect.height / 2 - vp.y) / vp.zoom : 120
  const id = `${type}-${Date.now()}`
  nodes.value.push({
    id,
    type,
    position: { x: Math.round(cx - NODE_W / 2 + (nodes.value.length % 3) * 24), y: Math.round(cy - 40 + (nodes.value.length % 3) * 18) },
    data: defaultData(type),
    collapsed: false,
  })
  selectedNode.value = id
  selectedEdge.value = ''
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
function resetView() { vp.x = 40; vp.y = 40; vp.zoom = 1 }

async function save() {
  if (!nodes.value.some((n) => n.type === 'kb_write')) {
    emit('toast', { kind: 'err', message: '提示：工作流没有「知识库写入」节点，已按当前画布保存' })
  }
  saving.value = true
  try {
    const plain = JSON.parse(JSON.stringify({ nodes: nodes.value, edges: edges.value, viewport: { x: vp.x, y: vp.y, zoom: vp.zoom } }))
    const data = await api.saveKbWorkflow(props.kbId, plain)
    lastSaved.value = data.update_time || lastSaved.value
    emit('toast', { kind: 'ok', message: '工作流画布已保存' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="wf-root">
    <div class="wf-topbar">
      <span class="badge violet">工作流知识库</span>
      <span class="tiny">保存时间：{{ fmtSaved(lastSaved) }}</span>
      <div class="wf-topbar-right">
        <div class="wf-add-wrap" @click.stop>
          <button class="btn" @click="addMenuOpen = !addMenuOpen">＋ 添加组件</button>
          <div v-if="addMenuOpen" class="wf-add-menu" role="menu">
            <button v-for="t in ADDABLE" :key="t" class="wf-add-item" role="menuitem" @click="addNode(t)">
              <span class="wf-add-ico"><UiIcon :name="NODE_TYPES[t].icon" :size="14" /></span>{{ NODE_TYPES[t].label }}
            </button>
          </div>
        </div>
        <button class="btn" disabled title="执行引擎后续接入"><UiIcon name="play" :size="14" /> 调试</button>
        <button class="btn primary" :disabled="saving" @click="save">
          <span v-if="saving" class="spinner"></span>{{ saving ? '保存中…' : '保存' }}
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
          :class="[`wf-t-${node.type}`, { selected: selectedNode === node.id }]"
          :style="{ left: node.position.x + 'px', top: node.position.y + 'px', width: NODE_W + 'px' }"
        >
          <div class="wf-node-head" @pointerdown="startNodeDrag(node, $event)">
            <span class="wf-node-ico" :style="{ background: nodeColor(node) }"><UiIcon :name="nodeIcon(node)" :size="14" /></span>
            <b class="wf-node-title" :title="nodeTitle(node)">{{ nodeTitle(node) }}</b>
            <button class="wf-node-btn" :title="node.collapsed ? '展开' : '折叠'" @click.stop="toggleCollapse(node)"><UiIcon :name="node.collapsed ? 'chevron-down' : 'chevron-up'" :size="12" /></button>
            <button v-if="node.type !== 'start'" class="wf-node-btn" title="删除节点" @click.stop="deleteNode(node)"><UiIcon name="close" :size="12" /></button>
          </div>
          <div v-if="!node.collapsed" class="wf-node-body">
            <template v-if="node.type === 'start'">
              <div class="wf-group-title">节点设置</div>
              <div class="wf-row"><span>文档处理设置</span><button class="wf-mini-add" disabled title="后续接入">⊕ 添加</button></div>
              <table class="wf-param-table">
                <thead><tr><th>参数</th><th>显示名称</th><th>组件类型</th><th>默认值</th><th>必填</th><th>操作</th></tr></thead>
                <tbody><tr><td colspan="6" class="wf-none">暂无数据</td></tr></tbody>
              </table>
            </template>

            <template v-else-if="node.type === 'extract'">
              <div class="wf-group-title">节点设置</div>
              <label class="wf-field-label">选择文档 <em>*</em></label>
              <select v-model="node.data.source" class="wf-input">
                <option value="upload">工作流上传文件</option>
              </select>
            </template>

            <template v-else-if="node.type === 'segment'">
              <div class="wf-group-title">节点设置</div>
              <label class="wf-field-label">选择文档 <em>*</em></label>
              <select v-model="node.data.source" class="wf-input">
                <option value="">暂无数据</option>
                <option v-for="opt in upstreamOptions(node)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
              <label class="wf-field-label">分段策略 <em>*</em></label>
              <select v-model="node.data.strategy" class="wf-input">
                <option v-for="(label, key) in STRATEGIES" :key="key" :value="key">{{ label }}</option>
              </select>
              <div class="wf-inline-field">
                <label class="wf-field-label">子分段长度 ⓘ</label>
                <input v-model.number="node.data.chunk_length" class="wf-input" type="number" min="50" max="2000" step="1" />
              </div>
              <div class="wf-toggle-row">
                <span class="tiny">分段标题设置为分段的关联问题</span>
                <button class="doc-switch" :class="{ on: node.data.assoc_question }" @click.stop="node.data.assoc_question = !node.data.assoc_question"><span></span></button>
              </div>
              <div class="wf-toggle-row">
                <span class="tiny">文档名称设置为分段的关联问题</span>
                <button class="doc-switch" :class="{ on: node.data.assoc_title }" @click.stop="node.data.assoc_title = !node.data.assoc_title"><span></span></button>
              </div>
            </template>

            <template v-else-if="node.type === 'kb_write'">
              <div class="wf-group-title">节点设置</div>
              <label class="wf-field-label">输入内容 <em>*</em></label>
              <select v-model="node.data.input" class="wf-input">
                <option value="">暂无数据</option>
                <option v-for="opt in upstreamOptions(node)" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
              </select>
              <p class="tiny wf-note">写入使用本知识库当前的向量模型与分段配置；执行引擎后续接入。</p>
            </template>

            <template v-else-if="node.type === 'kb_search'">
              <div class="wf-group-title">节点设置</div>
              <label class="wf-field-label">检索模式</label>
              <select v-model="node.data.mode" class="wf-input">
                <option v-for="(label, key) in SEARCH_MODES" :key="key" :value="key">{{ label }}</option>
              </select>
              <label class="wf-field-label">引用段落数 top_k</label>
              <input v-model.number="node.data.top_k" class="wf-input" type="number" min="1" max="50" />
            </template>

            <template v-else-if="node.type === 'llm'">
              <div class="wf-group-title">节点设置</div>
              <label class="wf-field-label">模型</label>
              <select v-model="node.data.model" class="wf-input">
                <option value="">暂无数据</option>
                <option v-for="c in llmConfigs" :key="c.id" :value="c.id">{{ c.name }} · {{ c.model_name }}</option>
              </select>
              <label class="wf-field-label">提示词</label>
              <textarea v-model="node.data.prompt" class="wf-input wf-textarea" rows="3" placeholder="写一段提示词…"></textarea>
            </template>

            <div v-if="(NODE_TYPES[node.type]?.outputs || []).length" class="wf-node-outputs">
              <div class="wf-group-title">输出参数</div>
              <div v-for="out in NODE_TYPES[node.type].outputs" :key="out.key" class="wf-output">{{ out.label }}</div>
            </div>
          </div>
          <span
            v-if="node.type !== 'kb_write'"
            class="wf-port out"
            :data-port="'out'"
            :data-node="node.id"
            title="拖拽连线"
            @pointerdown.stop="startLink(node, $event)"
          ></span>
          <span
            v-if="node.type !== 'start'"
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
</template>
