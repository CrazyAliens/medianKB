<script setup>
import { computed, ref, watch } from 'vue'
import { api } from '../api'
import { embedderLabel } from '../modelLabel'
import DocumentPanel from './DocumentPanel.vue'
import SearchPanel from './SearchPanel.vue'
import WorkflowCanvas from './WorkflowCanvas.vue'
import KbSettings from './KbSettings.vue'
import ModalDialog from './ModalDialog.vue'
import UiIcon from './UiIcon.vue'
import { isAppBoundToKnowledge } from '../appBinding'

const props = defineProps({
  kbs: { type: Array, default: () => [] },
  meta: { type: Object, default: null },
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['toast', 'refresh', 'select', 'navigate'])
function canKb(key) {
  return props.permissions.includes('*') || props.permissions.includes(key)
}

const TABS = [
  { key: 'docs', label: '文档', icon: 'file-text' },
  { key: 'workflows', label: '工作流', icon: 'route' },
  { key: 'questions', label: '问题', icon: 'help-circle' },
  { key: 'segmentation', label: '自定义分词', icon: 'letter-t' },
  { key: 'search', label: '命中测试', icon: 'target' },
  { key: 'settings', label: '设置', icon: 'settings' },
]
const APP_TYPE_LABELS = { chat: '聊天助手', agent: 'Agent', workflow: '工作流', chatflow: 'Chatflow', text_generator: '文本生成' }

const kbTab = ref('docs')
const selectedId = ref('')
const modal = ref(null)
const busy = ref(false)
const form = ref({ name: '', desc: '', file_count_limit: 50 })
const search = ref('')
const apps = ref([])
const appsLoading = ref(false)
const converting = ref(false)

const current = computed(() => props.kbs.find((k) => k.id === selectedId.value) || null)
const currentTabLabel = computed(() => TABS.find((t) => t.key === kbTab.value)?.label || '')
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return props.kbs
  return props.kbs.filter((k) => [k.name, k.desc].some((v) => String(v || '').toLowerCase().includes(q)))
})
const boundApps = computed(() => apps.value.filter((a) => isAppBoundToKnowledge(a, current.value?.id)))
const effectiveMaxMb = computed(() => current.value?.max_file_size_mb ?? props.meta?.max_upload_mb ?? 20)

watch(() => props.kbs, (list) => {
  if (selectedId.value && !list.some((k) => k.id === selectedId.value)) selectedId.value = ''
})
watch(kbTab, (tab) => {
  if (tab === 'workflows') loadApps()
})

async function loadApps() {
  appsLoading.value = true
  try {
    const data = await api.apps()
    apps.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    appsLoading.value = false
  }
}

function openKb(kb) {
  selectedId.value = kb.id
  kbTab.value = 'docs'
  emit('select', kb.id)
}
function setTab(key) { kbTab.value = key }
function backToList() { selectedId.value = '' }

function fmt(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getMonth() + 1}月${d.getDate()}日 ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

function openModal(kb) {
  form.value = kb
    ? { name: kb.name, desc: kb.desc || '', file_count_limit: kb.file_count_limit }
    : { name: '', desc: '', file_count_limit: 50 }
  modal.value = { type: kb ? 'edit' : 'create', kb }
}

async function confirm() {
  busy.value = true
  try {
    if (modal.value.type === 'create') {
      const kb = await api.createKnowledge({
        name: form.value.name.trim(),
        desc: form.value.desc.trim(),
        file_count_limit: Number(form.value.file_count_limit),
      })
      emit('toast', { kind: 'ok', message: '知识库已创建' })
      modal.value = null
      emit('refresh')
      selectedId.value = kb.id
      kbTab.value = 'docs'
      emit('select', kb.id)
    } else if (modal.value.type === 'edit') {
      await api.updateKnowledge(modal.value.kb.id, { name: form.value.name.trim(), desc: form.value.desc.trim() })
      emit('toast', { kind: 'ok', message: '知识库已更新' })
      modal.value = null
      emit('refresh')
    } else if (modal.value.type === 'delete') {
      const removedId = modal.value.kb.id
      await api.deleteKnowledge(removedId)
      emit('toast', { kind: 'ok', message: '知识库已删除' })
      modal.value = null
      if (selectedId.value === removedId) selectedId.value = ''
      emit('refresh')
    }
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function onDocChanged() {
  emit('refresh')
}

function onSettingsSaved() {
  emit('refresh')
}

async function convertWorkflow() {
  busy.value = true
  try {
    await api.convertKbWorkflow(current.value.id)
    emit('toast', { kind: 'ok', message: '已转换为工作流知识库，画布已就绪' })
    emit('refresh')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="current" class="panel-body kb-page kb-detail-v2">
    <div class="kb-layout">
      <aside class="kb-side glass-card">
        <button class="kb-back" @click="backToList"><UiIcon name="arrow-left" :size="14" /> 返回知识库</button>
        <div class="kb-side-title">
          <span class="kb-side-ico" aria-hidden="true"><UiIcon name="book-open" :size="17" /></span>
          <span class="kb-side-name" :title="current.name">{{ current.name }}</span>
        </div>
        <nav class="kb-nav" aria-label="知识库导航">
          <button
            v-for="t in TABS"
            :key="t.key"
            class="kb-nav-item"
            :class="{ active: kbTab === t.key }"
            @click="setTab(t.key)"
          >
            <UiIcon :name="t.icon" :size="18" class="kb-nav-ico" />
            <span>{{ t.label }}</span>
          </button>
        </nav>
      </aside>

      <section class="kb-main-wrap">
        <div class="kb-main-head">
          <h2 class="kb-main-title">{{ currentTabLabel }}</h2>
          <div class="kb-main-meta">
            <span v-if="current.type === 'workflow'" class="badge violet">工作流知识库</span>
            <span class="badge blue" :title="current.embedding_model">{{ embedderLabel(current.embedding_model) }}</span>
            <span class="badge">{{ current.document_count }} 文档 · {{ current.paragraph_count }} 段落</span>
          </div>
        </div>

        <div class="kb-main-body">
          <DocumentPanel
            v-if="kbTab === 'docs'"
            :key="current.id"
            :kb-id="current.id"
            :max-files="current.max_files_per_upload ?? 50"
            :max-file-size-mb="effectiveMaxMb"
            @toast="(t) => emit('toast', t)"
            @changed="onDocChanged"
          />

          <SearchPanel
            v-else-if="kbTab === 'search'"
            :key="current.id"
            :kb-id="current.id"
            :kb-name="current.name"
            @toast="(t) => emit('toast', t)"
          />

          <WorkflowCanvas
            v-else-if="kbTab === 'workflows' && current.type === 'workflow'"
            :key="current.id"
            :kb-id="current.id"
            :kb-name="current.name"
            @toast="(t) => emit('toast', t)"
          />

          <div v-else-if="kbTab === 'workflows'" class="kb-workflow-convert">
            <div class="wf-convert glass-card">
              <div class="wf-convert-copy">
                <h2>转换为工作流知识库</h2>
                <p>您现在可以将现有知识库转换为工作流知识库——这是一种更开放、更灵活的知识库，通过拖拽节点的方式自主编排从不同数据源到知识库写入的全流程，满足企业个性化知识管理需求。可以使用我们工具中的数据源和工具。</p>
                <p class="muted">新的处理方式将应用到后续导入的所有文档。</p>
                <p class="wf-convert-warn">注意：转换后不可撤回。</p>
                <button class="btn primary" :disabled="busy" @click="convertWorkflow">
                  <span v-if="busy" class="spinner"></span>{{ busy ? '转换中…' : '转换' }}
                </button>
              </div>
              <div class="wf-convert-mock" aria-hidden="true">
                <div class="wf-mock-canvas">
                  <div class="wf-mock-node" style="left: 6%; top: 12%"><span class="wf-mock-ico" style="background:#f2a53a"><UiIcon name="clipboard" :size="12" /></span>基本信息</div>
                  <div class="wf-mock-node" style="left: 30%; top: 34%"><span class="wf-mock-ico" style="background:#7c5cff"><UiIcon name="toolbox" :size="12" /></span>dingding知识库</div>
                  <div class="wf-mock-node" style="left: 44%; top: 58%"><span class="wf-mock-ico" style="background:#2f7bff"><UiIcon name="file-text" :size="12" /></span>文档内容提取</div>
                  <div class="wf-mock-node" style="left: 66%; top: 40%"><span class="wf-mock-ico" style="background:#2f7bff"><UiIcon name="scissors" :size="12" /></span>智能分段</div>
                  <div class="wf-mock-node" style="left: 86%; top: 64%"><span class="wf-mock-ico" style="background:#2f7bff"><UiIcon name="database" :size="12" /></span>知识库写入</div>
                </div>
                <div class="wf-mock-debug">
                  <div class="wf-mock-debug-title">调试</div>
                  <div class="wf-mock-label">选择数据源 <em>*</em></div>
                  <div class="wf-mock-chips">
                    <span class="on"><UiIcon name="file-text" :size="13" /> 文本文件</span><span><UiIcon name="help-circle" :size="13" /> QA 问答对</span><span><UiIcon name="globe" :size="13" /> Web 站点</span><span><UiIcon name="message" :size="13" /> 飞书文档</span>
                  </div>
                  <div class="wf-mock-drop">
                    <b><UiIcon name="upload" :size="24" /></b>
                    <span>拖拽文件至此处或 <u>选择文件 / 选择文件夹</u></span>
                    <small>单个文件不超过 50 MB，每次最多选择 100 MB<br />支持排版 PDF、DOCX、PPT、HTML、MD、XLSX、CSV、DOC、ZIP</small>
                  </div>
                  <div class="wf-mock-import">开始导入</div>
                </div>
              </div>
            </div>

            <div class="kb-pane" style="margin-top: 12px">
              <div class="kb-pane-head">
                <p class="tiny" style="margin: 0">在「智能体」创建并绑定此知识库的应用会列在这里。</p>
                <button class="btn small" :disabled="appsLoading" @click="loadApps"><UiIcon name="refresh" :size="14" /> 刷新</button>
              </div>
              <div v-if="appsLoading" class="empty-state"><span class="spinner"></span> 加载中…</div>
              <div v-else-if="!boundApps.length" class="empty-state">
                <span class="empty-ico"><UiIcon name="route" :size="28" /></span>
                <b>还没有应用绑定此知识库</b>
                <span>到「智能体」创建一个应用并绑定「{{ current.name }}」。</span>
                <button class="btn small primary" @click="emit('navigate', 'studio')">去智能体</button>
              </div>
              <div v-else class="kb-bound-list">
                <article v-for="app in boundApps" :key="app.id" class="glass-card kb-bound-item">
                  <span class="app-card-icon"><UiIcon name="bot" :size="18" /></span>
                  <div style="min-width: 0; flex: 1">
                    <div class="app-card-name" :title="app.name">{{ app.name }}</div>
                    <div class="tiny">{{ app.description || '暂无描述' }}</div>
                    <div class="tiny">类型 {{ APP_TYPE_LABELS[app.app_type] || app.app_type }} · 检索模式 {{ app.mode }} · top_k {{ app.top_k }}</div>
                  </div>
                  <span class="badge" :class="app.enabled ? 'green' : 'orange'">{{ app.enabled ? '启用' : '停用' }}</span>
                </article>
              </div>
            </div>
          </div>

          <div v-else-if="kbTab === 'questions'" class="kb-placeholder glass-card">
            <span class="empty-ico"><UiIcon name="help-circle" :size="28" /></span>
            <b>问题（问答对）管理将在后续版本接入</b>
            <span>规划：为知识库维护标准问题与相似问法，命中测试优先匹配 FAQ；当前请先在「文档」中维护资料。</span>
          </div>

          <div v-else-if="kbTab === 'segmentation'" class="kb-placeholder glass-card">
            <span class="empty-ico"><UiIcon name="letter-t" :size="28" /></span>
            <b>自定义分词将在后续版本接入</b>
            <span>当前中文切词采用内置 CJK 重叠二元组 + 单字 + 英文词，暂不支持按知识库自定义词典或停用词表。</span>
          </div>

          <KbSettings
            v-else
            :kb="current"
            :meta="meta"
            @toast="(t) => emit('toast', t)"
            @saved="onSettingsSaved"
            @request-delete="modal = { type: 'delete', kb: current }"
          />
        </div>
      </section>
    </div>
  </div>

  <div v-else class="panel-body kb-page">
    <div class="studio-head">
      <div>
        <h2 class="studio-title">知识库</h2>
        <p class="tiny" style="margin: 2px 0 0">文档 → 切分段落 → 向量 / 倒排索引 → 关键词、语义、混合检索</p>
      </div>
      <div style="display: flex; gap: 8px">
        <input v-model="search" class="input" style="width: 200px" placeholder="搜索知识库…" />
        <button v-if="canKb('knowledge.create')" class="btn primary" @click="openModal(null)">＋ 创建知识库</button>
      </div>
    </div>

    <div v-if="!kbs.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="book-open" :size="28" /></span><b>还没有知识库</b><span>创建知识库后，添加文档即可建索引并用于问答。</span>
    </div>
    <div v-else-if="!filtered.length" class="empty-state"><span class="empty-ico"><UiIcon name="search" :size="28" /></span><b>没有匹配的知识库</b></div>
    <div v-else class="kb-grid">
      <article v-for="kb in filtered" :key="kb.id" class="kb-card glass-card" @click="openKb(kb)">
        <div class="kb-card-top">
          <span class="kb-card-icon"><UiIcon name="book-open" :size="22" /></span>
          <div class="kb-card-titles">
            <div class="kb-card-name">{{ kb.name }}</div>
            <div class="kb-card-desc">{{ kb.desc || '暂无描述' }}</div>
          </div>
        </div>
        <div class="kb-card-meta">
          <span v-if="kb.type === 'workflow'" class="badge violet">工作流知识库</span>
          <span class="badge blue">{{ kb.document_count }} 文档</span>
          <span class="badge">{{ kb.paragraph_count }} 段落</span>
          <span class="badge" :title="kb.embedding_model">{{ embedderLabel(kb.embedding_model) }}</span>
        </div>
        <div class="kb-card-foot">
          <span class="tiny">{{ fmt(kb.update_time) }}</span>
          <span style="margin-left: auto; display: flex; gap: 6px" @click.stop>
            <button v-if="canKb('knowledge.edit')" class="btn small" @click="openModal(kb)">编辑</button>
            <button v-if="canKb('knowledge.delete')" class="btn small danger" @click="modal = { type: 'delete', kb }">删除</button>
          </span>
        </div>
      </article>
    </div>
  </div>

  <ModalDialog
    v-if="modal?.type === 'create' || modal?.type === 'edit'"
    :title="modal.type === 'create' ? '创建知识库' : '编辑知识库'"
    :confirm-text="modal.type === 'create' ? '创建' : '保存'"
    :busy="busy"
    @close="modal = null"
    @confirm="confirm"
  >
    <div class="field">
      <span class="field-label">名称（最多 64 字符）</span>
      <input v-model="form.name" class="input" maxlength="64" placeholder="例如：员工手册" />
    </div>
    <div class="field">
      <span class="field-label">描述（最多 256 字符）</span>
      <input v-model="form.desc" class="input" maxlength="256" placeholder="例如：员工手册" />
    </div>
    <div v-if="modal.type === 'create'" class="field">
      <span class="field-label">文档数量上限</span>
      <input v-model.number="form.file_count_limit" class="input" type="number" min="1" max="1000" />
    </div>
    <p class="tiny">上传数量 / 单文件大小限额可在创建后进入知识库「设置」调整。</p>
  </ModalDialog>

  <ModalDialog
    v-else-if="modal?.type === 'delete'"
    title="删除知识库"
    confirm-text="确认删除"
    :busy="busy"
    @close="modal = null"
    @confirm="confirm"
  >
    <p>确定删除「{{ modal.kb?.name }}」吗？其文档、段落、向量与倒排索引会一并删除，且不可撤销。</p>
  </ModalDialog>
</template>
