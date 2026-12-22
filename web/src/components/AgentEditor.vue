<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { api, STATUS_BADGE, STATUS_LABEL } from '../api'
import ModalDialog from './ModalDialog.vue'
import AgentApiDialog from './AgentApiDialog.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  agent: { type: Object, required: true },
  kbs: { type: Array, default: () => [] },
  meta: { type: Object, default: null },
})
const emit = defineEmits(['back', 'changed', 'toast', 'edit-workflow'])

function hydrate(row) {
  const copy = JSON.parse(JSON.stringify(row))
  const s = copy.settings || {}
  for (const key of ['knowledge_ids', 'mcp_ids', 'tool_ids', 'skill_ids', 'agent_ids']) {
    if (!Array.isArray(s[key])) s[key] = []
  }
  copy.settings = s
  return copy
}

// 高级智能体的「设置」就是工作流编排画布（由 AgentView 切换），详情页从概览开始。
const tab = ref(props.agent.app_type === 'agent' ? 'overview' : 'settings')
const app = ref(hydrate(props.agent))
const busy = ref(false)
const apiDialogOpen = ref(false)
const workflowInfo = ref(null)
const isAdvanced = computed(() => app.value.app_type === 'agent')
const llmConfigs = ref([])
const allTools = ref([])
const otherApps = ref([])
const logs = ref([])
const logsLoading = ref(false)
const picker = ref(null)
const msg = ref('')
const messages = ref([])
const previewBusy = ref(false)
const previewScroll = ref(null)
const openGroups = ref({ mcp: false, tool: false, skills: false, agent: false })

const settings = computed(() => app.value.settings)

const GROUPS = [
  { key: 'mcp', label: 'MCP', setting: 'mcp_ids', picker: 'mcp' },
  { key: 'tool', label: '工具', setting: 'tool_ids', picker: 'tool' },
  { key: 'skills', label: 'Skills', setting: 'skill_ids', picker: 'skills' },
  { key: 'agent', label: '智能体', setting: 'agent_ids', picker: 'agent' },
]

const llmOptions = computed(() => {
  const list = llmConfigs.value.map((c) => ({ id: c.id, label: c.name || c.model_name }))
  const cur = settings.value.model_config_id
  if (cur && !list.some((x) => x.id === cur)) list.push({ id: cur, label: `${cur}（不可用）` })
  return list
})

const llmLabel = computed(() => {
  const cur = settings.value.model_config_id
  if (cur) {
    const found = llmConfigs.value.find((c) => c.id === cur)
    return found ? `${found.name || found.model_name}（${found.model_name}）` : cur
  }
  return props.meta?.llm_configured ? props.meta.llm_model || '跟随当前默认模型' : '跟随当前默认模型'
})

const kbNames = computed(() => settings.value.knowledge_ids.map((id) => kbName(id)))
const workflowKbIds = computed(() => {
  const ids = new Set()
  for (const node of workflowInfo.value?.nodes || []) {
    if (node.type === 'kb_search') {
      for (const id of node.data?.knowledge_ids || []) ids.add(id)
    }
  }
  return [...ids]
})
const displayKbNames = computed(() => {
  const ids = new Set([...(settings.value.knowledge_ids || []), ...workflowKbIds.value])
  return [...ids].map((id) => kbName(id))
})

const openingParts = computed(() => {
  const raw = String(settings.value.opening_remarks || '').replace(/\r\n/g, '\n').trim()
  if (!raw) {
    return { greeting: `您好，我是 ${app.value.name || '智能体'}，您可以向我提出使用问题。`, suggestions: [] }
  }
  const lines = raw.split('\n')
  const greeting = (lines[0] || '').trim() || `您好，我是 ${app.value.name || '智能体'}。`
  const suggestions = lines
    .slice(1)
    .map((line) => line.trim())
    .filter((line) => line.startsWith('- '))
    .map((line) => line.slice(2).trim())
    .filter(Boolean)
  return { greeting, suggestions }
})

function kbName(id) {
  return props.kbs.find((k) => k.id === id)?.name || id
}
function toolLabel(id) {
  const row = allTools.value.find((t) => t.id === id)
  return row ? row.name : id
}
function appLabel(id) {
  return otherApps.value.find((a) => a.id === id)?.name || id
}
function itemLabel(key, id) {
  if (key === 'knowledge_ids') return kbName(id)
  if (key === 'agent_ids') return appLabel(id)
  return toolLabel(id)
}

const pickerTitle = computed(() => {
  const map = { kb: '关联知识库', mcp: '选择 MCP', tool: '选择工具', skills: '选择 Skills', agent: '选择智能体' }
  return map[picker.value] || ''
})
const pickerSetting = computed(() => {
  const map = { kb: 'knowledge_ids', mcp: 'mcp_ids', tool: 'tool_ids', skills: 'skill_ids', agent: 'agent_ids' }
  return map[picker.value] || 'knowledge_ids'
})
const pickerOptions = computed(() => {
  const key = picker.value
  if (key === 'kb') {
    return props.kbs.map((k) => ({ id: k.id, label: k.name, sub: `${k.document_count ?? 0} 文档 · 模型 ${k.embedding_model || '—'}` }))
  }
  if (key === 'mcp') {
    return allTools.value.filter((t) => t.tool_type === 'mcp').map((t) => ({ id: t.id, label: t.name, sub: t.description }))
  }
  if (key === 'tool') {
    return allTools.value
      .filter((t) => ['tool', 'workflow', 'data_source'].includes(t.tool_type))
      .map((t) => ({ id: t.id, label: t.name, sub: t.tool_type_label || t.tool_type }))
  }
  if (key === 'skills') {
    return allTools.value.filter((t) => t.tool_type === 'skills').map((t) => ({ id: t.id, label: t.name, sub: t.description }))
  }
  if (key === 'agent') {
    return otherApps.value.map((a) => ({ id: a.id, label: a.name, sub: a.description }))
  }
  return []
})

function toggleSetting(key, id) {
  const list = [...(app.value.settings[key] || [])]
  const index = list.indexOf(id)
  if (index >= 0) list.splice(index, 1)
  else list.push(id)
  app.value.settings[key] = list
}
function removeFromGroup(key, id) {
  app.value.settings[key] = app.value.settings[key].filter((x) => x !== id)
}

async function loadRefs() {
  try {
    const [modelData, toolData, appData] = await Promise.all([
      api.modelConfigs('llm'),
      api.tools(),
      api.apps(),
    ])
    llmConfigs.value = (modelData.items || []).filter((c) => c.enabled)
    allTools.value = toolData.items || []
    otherApps.value = (appData.items || []).filter((a) => a.id !== app.value.id)
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}

async function loadLogs() {
  logsLoading.value = true
  try {
    const data = await api.agentChatRecords(app.value.id, 100)
    logs.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    logsLoading.value = false
  }
}

async function loadWorkflowInfo() {
  if (!isAdvanced.value) return
  try {
    const data = await api.getAgentWorkflow(app.value.id)
    workflowInfo.value = data.definition || null
  } catch {
    workflowInfo.value = null
  }
}

onMounted(() => {
  loadRefs()
  loadLogs()
  loadWorkflowInfo()
})
watch(tab, (value) => {
  if (value === 'logs') loadLogs()
})

function fmtDateTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).replace('T', ' ').slice(0, 19)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

function currentPayload(nameValue, descriptionValue) {
  const name = String(nameValue ?? app.value.name ?? '').trim()
  const description = String(descriptionValue ?? app.value.description ?? '').trim()
  if (!name) throw new Error('请填写智能体名称')
  if (name.length > 64) throw new Error('名称不能超过 64 个字符')
  if (description.length > 256) throw new Error('描述不能超过 256 个字符')
  return {
    name,
    description,
    settings: JSON.parse(JSON.stringify(app.value.settings)),
    folder_id: app.value.folder_id || null,
    mode: app.value.mode || 'blend',
    top_k: app.value.top_k || 5,
  }
}

async function persist(silent = false) {
  const updated = await api.updateApp(app.value.id, currentPayload())
  app.value = hydrate(updated)
  emit('changed', updated)
  if (!silent) emit('toast', { kind: 'ok', message: '已保存' })
  return updated
}

async function save() {
  busy.value = true
  try {
    await persist()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

function openChatWindow() {
  window.open(`${window.location.origin}${window.location.pathname}#/chat/${encodeURIComponent(app.value.id)}`, '_blank')
}

async function togglePublish() {
  busy.value = true
  try {
    const saved = await persist(true)
    const updated = await api.updateApp(saved.id, { published: !saved.published })
    app.value = hydrate(updated)
    emit('changed', updated)
    await loadLogs()
    emit('toast', { kind: 'ok', message: updated.published ? '智能体已发布' : '已取消发布' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function scrollPreview() {
  await nextTick()
  if (previewScroll.value) previewScroll.value.scrollTop = previewScroll.value.scrollHeight
}

async function sendPreview(text) {
  const q = String(text ?? msg.value).trim()
  if (!q || previewBusy.value) return
  previewBusy.value = true
  try {
    await persist(true)
  } catch (err) {
    previewBusy.value = false
    emit('toast', { kind: 'err', message: err.message })
    return
  }
  messages.value.push({ role: 'user', text: q })
  msg.value = ''
  await scrollPreview()
  try {
    const data = await api.agentChat(app.value.id, { query: q, include_context: false })
    messages.value.push({
      role: 'ai',
      text: data.answer || '（未生成回答）',
      status: data.answer_status,
      citations: data.citations || [],
      model: data.llm_model,
      error: data.error,
      elapsed: data.elapsed_ms,
    })
  } catch (err) {
    messages.value.push({ role: 'ai', text: '请求失败', status: 'llm_error', error: err.message, citations: [] })
  } finally {
    previewBusy.value = false
    await scrollPreview()
    if (tab.value === 'logs') loadLogs()
  }
}
</script>

<template>
  <div class="panel-body agent-editor-page">
    <div class="agent-editor-top glass-card">
      <button class="icon-btn" title="返回智能体列表" @click="emit('back')"><UiIcon name="arrow-left" :size="16" /></button>
      <span class="agent-editor-top-ico"><UiIcon name="bot" :size="18" /></span>
      <div class="agent-editor-top-titles">
        <div class="agent-editor-name">{{ app.name || '未命名智能体' }}</div>
        <div class="tiny">{{ isAdvanced ? '高级智能体' : '简易智能体' }} · {{ app.published ? '已发布' : '未发布' }}</div>
      </div>
      <div class="agent-editor-top-actions">
        <button class="btn" @click="openChatWindow"><UiIcon name="message" :size="14" /> 去对话</button>
        <button class="btn" @click="apiDialogOpen = true"><UiIcon name="link" :size="14" /> API 访问</button>
        <button class="btn" :disabled="busy" @click="save">保存</button>
        <button class="btn primary" :disabled="busy" @click="togglePublish">{{ app.published ? '取消发布' : '发布' }}</button>
      </div>
    </div>

    <div class="agent-editor-layout">
      <nav class="agent-editor-nav glass-card">
        <button class="agent-nav-item" :class="{ active: tab === 'overview' }" @click="tab = 'overview'">
          <span class="agent-nav-ico"><UiIcon name="grid" :size="15" /></span> 概览
        </button>
        <button v-if="isAdvanced" class="agent-nav-item" @click="emit('edit-workflow')">
          <span class="agent-nav-ico"><UiIcon name="settings" :size="15" /></span> 设置
        </button>
        <button v-else class="agent-nav-item" :class="{ active: tab === 'settings' }" @click="tab = 'settings'">
          <span class="agent-nav-ico"><UiIcon name="settings" :size="15" /></span> 设置
        </button>
        <button class="agent-nav-item" :class="{ active: tab === 'logs' }" @click="tab = 'logs'">
          <span class="agent-nav-ico"><UiIcon name="notes" :size="15" /></span> 对话日志
        </button>
      </nav>

      <section class="agent-editor-content">
        <!-- overview -->
        <div v-if="tab === 'overview'" class="agent-overview">
          <h3 class="agent-section-title">概览</h3>
          <div class="agent-overview-grid">
            <div class="glass-card agent-overview-card">
              <span class="tiny">名称</span>
              <b>{{ app.name }}</b>
              <p class="tiny">{{ app.description || '暂无描述' }}</p>
            </div>
            <div class="glass-card agent-overview-card">
              <span class="tiny">类型与状态</span>
              <b>{{ isAdvanced ? '高级智能体' : '简易智能体' }} · {{ app.published ? '已发布' : '未发布' }}</b>
              <p class="tiny">发布时间：{{ fmtDateTime(app.publish_time) }}</p>
            </div>
            <div v-if="isAdvanced" class="glass-card agent-overview-card">
              <span class="tiny">工作流编排</span>
              <b>{{ workflowInfo ? `${(workflowInfo.nodes || []).length} 个节点 · ${(workflowInfo.edges || []).length} 条连线` : '尚未保存工作流' }}</b>
              <p class="tiny">检索、判断、AI 对话与回复节点都在画布中编排</p>
              <button class="btn small" @click="emit('edit-workflow')"><UiIcon name="route" :size="13" /> 进入工作流编排</button>
            </div>
            <div class="glass-card agent-overview-card">
              <span class="tiny">AI 模型</span>
              <b>{{ llmLabel }}</b>
              <p class="tiny">{{ isAdvanced ? '在「设置」的工作流 AI 对话节点中选择模型' : '可在「设置」里为该智能体单独选择模型' }}</p>
            </div>
            <div class="glass-card agent-overview-card">
              <span class="tiny">关联知识库</span>
              <b>{{ displayKbNames.length ? displayKbNames.join('、') : '未关联' }}</b>
              <p class="tiny">检索模式 {{ app.mode }} · top_k {{ app.top_k }}</p>
            </div>
            <div class="glass-card agent-overview-card">
              <span class="tiny">最近对话记录</span>
              <b>{{ logs.length }} 条</b>
              <p class="tiny">在「对话日志」查看每次问答与引用</p>
            </div>
            <div class="glass-card agent-overview-card">
              <span class="tiny">时间</span>
              <b>创建 {{ fmtDateTime(app.create_time) }}</b>
              <p class="tiny">更新 {{ fmtDateTime(app.update_time) }}</p>
            </div>
          </div>
        </div>

        <!-- settings -->
        <div v-else-if="tab === 'settings' && !isAdvanced" class="agent-settings-layout">
          <div class="agent-form-pane">
            <section class="agent-section glass-card">
              <h3 class="agent-section-title">基本信息</h3>
              <div class="field">
                <span class="field-label">名称 <em style="color: var(--red)">*</em></span>
                <div class="agent-input-wrap">
                  <input v-model="app.name" class="input" maxlength="64" placeholder="请输入智能体名称" />
                  <span class="agent-counter">{{ (app.name || '').length }} / 64</span>
                </div>
              </div>
              <div class="field">
                <span class="field-label">描述</span>
                <div class="agent-input-wrap">
                  <textarea v-model="app.description" class="textarea" rows="2" maxlength="256" placeholder="描述该智能体的应用场景及用途"></textarea>
                  <span class="agent-counter">{{ (app.description || '').length }} / 256</span>
                </div>
              </div>
              <div class="field">
                <span class="field-label">AI 模型</span>
                <select v-model="app.settings.model_config_id" class="select">
                  <option value="">跟随当前默认模型（{{ meta?.llm_model || '未配置' }}）</option>
                  <option v-for="m in llmOptions" :key="m.id" :value="m.id">{{ m.label }}</option>
                </select>
                <p class="tiny">只列出「模型配置」里已启用的大语言模型；留空则跟随当前默认模型。</p>
              </div>
              <div class="field">
                <span class="field-label">系统提示词</span>
                <textarea
                  v-model="app.settings.system_prompt"
                  class="textarea"
                  rows="4"
                  placeholder="系统提示词，可以引用系统中的变量：{data} 是命中知识库中的分段；{question} 是用户提出的问题；{memory} 开启长期记忆后的用户记忆。"
                ></textarea>
                <p class="tiny">留空时：关联了知识库的会话默认按「只依据资料作答」处理；未关联知识库则只有用户提示词。</p>
              </div>
              <div class="field">
                <span class="field-label">用户提示词（无引用知识库）</span>
                <textarea
                  v-model="app.settings.user_prompt"
                  class="textarea mono"
                  rows="3"
                  placeholder="{question}"
                ></textarea>
                <p class="tiny">未关联知识库时使用；支持变量 <code>{question}</code>。</p>
              </div>
              <div class="agent-inline-row">
                <div class="field grow">
                  <span class="field-label">历史聊天记录</span>
                  <input v-model.number="app.settings.history_count" class="input" type="number" min="0" max="20" step="1" />
                  <p class="tiny">带入最近 N 轮成功问答（0–20），作为多轮上下文。</p>
                </div>
                <div class="field agent-toggle-field">
                  <span class="field-label">长期记忆</span>
                  <label class="ui-switch" title="长期记忆将在后续版本开放">
                    <input type="checkbox" disabled />
                    <span class="ui-switch-track"></span>
                  </label>
                  <span class="badge orange" style="margin-left: 4px">后续</span>
                </div>
              </div>
            </section>

            <section class="agent-section glass-card">
              <h3 class="agent-section-title">知识库</h3>
              <div class="field">
                <span class="field-label">用户提示词（引用知识库）</span>
                <textarea
                  v-model="app.settings.user_prompt_kb"
                  class="textarea mono"
                  rows="5"
                  placeholder="已知信息：{data}&#10;用户问题：{question}&#10;回答要求：&#10;- 请使用中文回答用户问题"
                ></textarea>
                <p class="tiny">关联知识库后使用；<code>{data}</code> 为检索到的编号资料分段，<code>{question}</code> 为用户问题。</p>
              </div>
              <div class="field">
                <div class="agent-link-head">
                  <span class="field-label">关联知识库</span>
                  <button class="btn small" @click="picker = 'kb'">＋ 选择知识库</button>
                </div>
                <div v-if="!app.settings.knowledge_ids.length" class="agent-link-empty">关联的知识库展示在这里 — 点击右上角「＋ 选择知识库」</div>
                <div v-else class="agent-pill-row">
                  <span v-for="id in app.settings.knowledge_ids" :key="id" class="agent-pill">
                    <UiIcon name="book-open" :size="13" /> {{ kbName(id) }}
                    <button class="agent-pill-x" title="移除" @click="removeFromGroup('knowledge_ids', id)">×</button>
                  </span>
                </div>
                <p class="tiny">可关联多个知识库；回答只会引用检索到的分段并标注 [编号]。未检索到资料时不会调用模型编造答案。</p>
              </div>
            </section>

            <section class="agent-section glass-card">
              <div class="agent-link-head">
                <h3 class="agent-section-title" style="margin: 0">技能</h3>
                <label class="check tiny" title="后续版本接入"><input type="checkbox" disabled /> 输出执行过程 <span class="badge orange">后续</span></label>
              </div>
              <div class="skill-groups">
                <div v-for="g in GROUPS" :key="g.key" class="skill-group">
                  <div class="skill-group-head">
                    <button class="skill-group-toggle" @click="openGroups[g.key] = !openGroups[g.key]">
                      <span class="caret"><UiIcon :name="openGroups[g.key] ? 'chevron-down' : 'chevron-right'" :size="13" /></span> {{ g.label }}
                      <span v-if="app.settings[g.setting].length" class="badge blue" style="margin-left: 6px">{{ app.settings[g.setting].length }}</span>
                    </button>
                    <button class="btn small skill-add" @click="picker = g.picker">＋</button>
                  </div>
                  <div v-if="openGroups[g.key]" class="skill-group-body">
                    <div v-if="!app.settings[g.setting].length" class="tiny">暂未关联</div>
                    <span v-for="id in app.settings[g.setting]" :key="id" class="agent-pill">
                      {{ itemLabel(g.setting, id) }}
                      <button class="agent-pill-x" title="移除" @click="removeFromGroup(g.setting, id)">×</button>
                    </span>
                  </div>
                </div>
              </div>
              <p class="tiny">可关联「工具 / 工作流 / Skills / MCP / 智能体」页已登记的条目；当前版本仅保存关联关系，暂不参与执行或注入。</p>
            </section>

            <section class="agent-section glass-card">
              <h3 class="agent-section-title">开场白与扩展</h3>
              <div class="field">
                <span class="field-label">开场白</span>
                <textarea
                  v-model="app.settings.opening_remarks"
                  class="textarea"
                  rows="4"
                  placeholder="您好，我是 XXX 小助手，您可以向我提出 XXX 使用问题。&#10;- XXX 主要功能有什么？&#10;- XXX 如何收费？&#10;- 需要转人工服务"
                ></textarea>
                <p class="tiny">第一行是问候语；以 <code>- </code> 开头的行会作为建议问题显示在调试预览里。留空时自动生成问候语。</p>
              </div>
              <div class="agent-inline-row">
                <div class="field grow">
                  <span class="field-label">输出思考</span>
                  <label class="ui-switch" title="后续版本接入"><input type="checkbox" disabled /><span class="ui-switch-track"></span></label>
                  <span class="badge orange">后续</span>
                </div>
                <div class="field grow">
                  <span class="field-label">语音输入</span>
                  <label class="ui-switch" title="后续版本接入"><input type="checkbox" disabled /><span class="ui-switch-track"></span></label>
                  <span class="badge orange">后续</span>
                </div>
                <div class="field grow">
                  <span class="field-label">语音播放</span>
                  <label class="ui-switch" title="后续版本接入"><input type="checkbox" disabled /><span class="ui-switch-track"></span></label>
                  <span class="badge orange">后续</span>
                </div>
              </div>
            </section>
          </div>

          <aside class="agent-preview-pane">
            <div class="agent-preview-card glass-card">
              <div class="agent-preview-head">
                <span class="agent-preview-ava"><UiIcon name="bot" :size="17" /></span>
                <span>调试预览</span>
                <span class="tiny" style="margin-left: auto">{{ app.name }}</span>
              </div>
              <div ref="previewScroll" class="agent-preview-scroll">
                <div v-if="!messages.length" class="agent-preview-greeting">
                  <div class="agent-msg-avatar"><UiIcon name="bot" :size="16" /></div>
                  <div class="agent-greeting-bubble">
                    <div>{{ openingParts.greeting }}</div>
                    <button
                      v-for="s in openingParts.suggestions"
                      :key="s"
                      class="agent-suggestion"
                      @click="sendPreview(s)"
                    ><UiIcon name="edit" :size="12" /> {{ s }}</button>
                  </div>
                </div>
                <div v-for="(m, i) in messages" :key="i" class="agent-preview-msg" :class="m.role">
                  <div class="agent-msg-avatar"><template v-if="m.role === 'user'">你</template><UiIcon v-else name="bot" :size="16" /></div>
                  <div class="agent-bubble" :class="m.role">
                    <template v-if="m.role === 'user'">{{ m.text }}</template>
                    <template v-else>
                      <div class="agent-bubble-head">
                        <span class="badge" :class="STATUS_BADGE[m.status] || ''">{{ STATUS_LABEL[m.status] || m.status }}</span>
                        <span v-if="m.model" class="tiny mono">{{ m.model }}</span>
                        <span v-if="m.elapsed" class="tiny">{{ Math.round(m.elapsed) }} ms</span>
                      </div>
                      <div style="white-space: pre-wrap">{{ m.text }}</div>
                      <div v-if="m.error" class="error-line">{{ m.error }}</div>
                      <div v-if="m.citations?.length" class="citations">
                        <div v-for="c in m.citations" :key="c.index" class="cite">
                          <span class="cite-index">{{ c.index }}</span>
                          <span class="cite-name">{{ c.document_name }}</span>
                          <span class="cite-excerpt">{{ c.excerpt }}</span>
                        </div>
                      </div>
                    </template>
                  </div>
                </div>
                <div v-if="previewBusy" class="agent-preview-msg ai">
                  <div class="agent-msg-avatar"><UiIcon name="bot" :size="16" /></div>
                  <div class="agent-bubble ai"><span class="spinner"></span> 正在生成…</div>
                </div>
              </div>
              <div class="agent-preview-composer">
                <textarea
                  v-model="msg"
                  class="textarea agent-preview-input"
                  rows="2"
                  placeholder="请输入问题"
                  @keydown.enter.exact.prevent="sendPreview()"
                ></textarea>
                <button class="btn primary agent-send-btn" :disabled="previewBusy || !msg.trim()" title="发送" @click="sendPreview()"><UiIcon name="send" :size="16" /></button>
              </div>
              <p class="tiny" style="margin: 6px 2px 0">发送前会自动保存当前设置；回答按该智能体的模型与提示词生成。</p>
            </div>
          </aside>
        </div>

        <!-- chat logs -->
        <div v-else class="agent-logs">
          <div class="agent-logs-head">
            <h3 class="agent-section-title" style="margin: 0">对话日志</h3>
            <button class="btn small" :disabled="logsLoading" @click="loadLogs">刷新</button>
          </div>
          <p class="tiny">仅显示通过该智能体（调试预览 / 对话）产生的问答记录。</p>
          <div v-if="logsLoading" class="empty-state"><span class="spinner"></span> 加载对话日志…</div>
          <div v-else-if="!logs.length" class="empty-state">
            <span class="empty-ico"><UiIcon name="notes" :size="28" /></span><b>暂无对话日志</b>
            <span>在「设置 → 调试预览」里提问后，这里会出现记录。</span>
          </div>
          <div v-else class="agent-log-list">
            <article v-for="log in logs" :key="log.id" class="glass-card agent-log-card">
              <div class="agent-log-head">
                <b class="agent-log-q">{{ log.question }}</b>
                <span class="badge" :class="STATUS_BADGE[log.answer_status] || ''">{{ STATUS_LABEL[log.answer_status] || log.answer_status }}</span>
              </div>
              <div class="agent-log-a">{{ log.answer || '（未生成回答）' }}</div>
              <div v-if="log.error" class="error-line">{{ log.error }}</div>
              <div class="agent-log-meta tiny">
                <span>{{ fmtDateTime(log.create_time) }}</span>
                <span v-if="log.llm_model" class="mono">{{ log.llm_model }}</span>
                <span>引用 {{ (log.citations || []).length }} 条</span>
                <span>{{ Math.round(log.elapsed_ms || 0) }} ms</span>
              </div>
              <div v-if="log.citations?.length" class="agent-log-cites tiny">
                <span v-for="c in log.citations" :key="c.index">[{{ c.index }}] {{ c.document_name }}</span>
              </div>
            </article>
          </div>
        </div>
      </section>
    </div>

    <ModalDialog
      v-if="picker"
      :title="pickerTitle"
      confirm-text="完成"
      @close="picker = null"
      @confirm="picker = null"
    >
      <p class="tiny" style="margin-bottom: 8px">勾选或取消勾选即可加入 / 移除关联；关闭窗口后请点击右上角「保存」。</p>
      <div v-if="!pickerOptions.length" class="empty-state" style="padding: 18px 0">
        <b>暂无可选项</b><span>请先到对应页面登记，或新建知识库。</span>
      </div>
      <label v-for="o in pickerOptions" :key="o.id" class="agent-picker-item">
        <input
          type="checkbox"
          :checked="app.settings[pickerSetting].includes(o.id)"
          @change="toggleSetting(pickerSetting, o.id)"
        />
        <span class="agent-picker-text">
          <b>{{ o.label }}</b>
          <span v-if="o.sub" class="tiny">{{ o.sub }}</span>
        </span>
      </label>
    </ModalDialog>

    <AgentApiDialog
      v-if="apiDialogOpen"
      :agent="app"
      @close="apiDialogOpen = false"
      @toast="(t) => emit('toast', t)"
    />
  </div>
</template>
