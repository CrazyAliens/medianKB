<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import ModalDialog from './ModalDialog.vue'
import ParagraphDetail from './ParagraphDetail.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  kbId: { type: String, default: '' },
  maxFiles: { type: Number, default: 50 },
  maxFileSizeMb: { type: Number, default: 20 },
})
const emit = defineEmits(['toast', 'changed'])

const PAGE_SIZE = 10
const docs = ref([])
const loading = ref(false)
const expanded = ref('')
const paragraphs = ref([])
const modal = ref(null)
const busy = ref(false)
const vectorizing = ref(false)
const generating = ref(false)
const llmConfigs = ref([])
const generateForm = ref({ model_config_id: '', prompt: '', only_unprocessed: false })
const DEFAULT_Q_PROMPT = '内容：{data}\n\n请总结上面的内容，并根据内容总结生成 5 个问题。\n回答要求：\n- 请只输出问题；\n- 请将每个问题放置<question></question>标签中。'
const form = ref({ name: '', content: '', replace: true })
const fileInput = ref(null)
const uploadProgress = ref(null)
const uploadReport = ref(null)
const search = ref('')
const sortBy = ref('name')
const page = ref(1)
const selectedIds = ref(new Set())
const moreDoc = ref(null)
const morePos = ref({ top: 0, left: 0 })
const paragraphDoc = ref(null)
const togglingIds = new Set()
let scrollRaf = 0

const uploadStep = computed(() => {
  const p = uploadProgress.value
  if (!p) return 0
  return p.done < p.total ? p.done + 1 : p.total
})
const generateScope = computed(() => {
  const list = selectedIds.value.size ? docs.value.filter((d) => selectedIds.value.has(d.id)) : docs.value
  return { docs: list.length, paras: list.reduce((n, d) => n + Number(d.paragraph_count || 0), 0) }
})

async function load() {
  if (!props.kbId) { docs.value = []; return }
  loading.value = true
  try {
    const data = await api.listDocuments(props.kbId)
    docs.value = data.items || []
    const ids = new Set(docs.value.map((d) => d.id))
    selectedIds.value = new Set([...selectedIds.value].filter((id) => ids.has(id)))
    if (expanded.value && !ids.has(expanded.value)) expanded.value = ''
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}

watch(() => props.kbId, () => {
  expanded.value = ''
  paragraphs.value = []
  uploadProgress.value = null
  uploadReport.value = null
  search.value = ''
  sortBy.value = 'name'
  page.value = 1
  selectedIds.value = new Set()
  moreDoc.value = null
  load()
}, { immediate: true })

const filteredSorted = computed(() => {
  const q = search.value.trim().toLowerCase()
  const list = docs.value.filter((doc) => !q || doc.name.toLowerCase().includes(q))
  const sorted = [...list]
  if (sortBy.value === 'updated') {
    sorted.sort((a, b) => String(b.update_time).localeCompare(String(a.update_time)))
  } else {
    sorted.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  }
  return sorted
})
const pages = computed(() => Math.max(1, Math.ceil(filteredSorted.value.length / PAGE_SIZE)))
const pagedDocs = computed(() => {
  const p = Math.min(page.value, pages.value)
  return filteredSorted.value.slice((p - 1) * PAGE_SIZE, p * PAGE_SIZE)
})
watch([filteredSorted, pages], () => {
  if (page.value > pages.value) page.value = pages.value
  if (page.value < 1) page.value = 1
})
const allSelected = computed(() => pagedDocs.value.length > 0 && pagedDocs.value.every((d) => selectedIds.value.has(d.id)))

function formatChars(n) {
  const v = Number(n || 0)
  return v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(v)
}

function toggleSelect(id) {
  const next = new Set(selectedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selectedIds.value = next
}
function toggleAll() {
  const next = new Set(selectedIds.value)
  if (allSelected.value) pagedDocs.value.forEach((d) => next.delete(d.id))
  else pagedDocs.value.forEach((d) => next.add(d.id))
  selectedIds.value = next
}

function closeMore() { moreDoc.value = null }
// rAF 节流：滚动时每帧最多处理一次，避免每次都写响应式状态。
function onScrollCloseMore() {
  if (scrollRaf) return
  scrollRaf = requestAnimationFrame(() => {
    scrollRaf = 0
    if (moreDoc.value) moreDoc.value = null
  })
}
function openMore(doc, event) {
  if (moreDoc.value?.id === doc.id) { closeMore(); return }
  const rect = event.currentTarget.getBoundingClientRect()
  const width = 196
  const height = 300
  let left = Math.max(8, Math.min(rect.right, window.innerWidth - 8) - width)
  let top = rect.bottom + 4
  if (top + height > window.innerHeight - 8) top = Math.max(8, window.innerHeight - 8 - height)
  morePos.value = { top, left }
  moreDoc.value = doc
}
onMounted(() => {
  document.addEventListener('click', closeMore)
  window.addEventListener('scroll', onScrollCloseMore, { capture: true, passive: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('click', closeMore)
  window.removeEventListener('scroll', onScrollCloseMore, true)
  if (scrollRaf) cancelAnimationFrame(scrollRaf)
})

function openText() {
  form.value = { name: '', content: '', replace: true }
  modal.value = { type: 'text' }
}
function openEdit(doc) {
  moreDoc.value = null
  form.value = { name: doc.name, content: '', replace: true }
  modal.value = { type: 'edit', doc }
}
function openDelete(doc) {
  moreDoc.value = null
  modal.value = { type: 'delete', doc }
}

async function confirm() {
  busy.value = true
  try {
    if (modal.value.type === 'text') {
      await api.addDocument(props.kbId, {
        name: form.value.name.trim(),
        content: form.value.content,
        replace: form.value.replace,
        vectorize: false,
      })
      emit('toast', { kind: 'ok', message: '文档已入库并完成切分（待向量化）' })
    } else if (modal.value.type === 'edit') {
      await api.updateDocument(props.kbId, modal.value.doc.id, { name: form.value.name.trim() })
      emit('toast', { kind: 'ok', message: '文档已重命名' })
    } else if (modal.value.type === 'delete') {
      await api.deleteDocument(props.kbId, modal.value.doc.id)
      emit('toast', { kind: 'ok', message: '文档已删除' })
    } else if (modal.value.type === 'delete-selected') {
      const targets = [...selectedIds.value]
      let removed = 0
      const failed = []
      for (const id of targets) {
        try {
          await api.deleteDocument(props.kbId, id)
          removed += 1
        } catch (err) {
          failed.push(err.message)
        }
      }
      selectedIds.value = new Set()
      emit('toast', { kind: failed.length ? 'err' : 'ok', message: failed.length ? `已删除 ${removed} 个，${failed.length} 个失败` : `已删除 ${removed} 个文档` })
    }
    modal.value = null
    await load()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function onFiles(e) {
  const files = Array.from(e.target.files || [])
  if (!files.length) return
  if (files.length > props.maxFiles) {
    emit('toast', { kind: 'err', message: `一次最多上传 ${props.maxFiles} 个文件，本次选择了 ${files.length} 个，请分批上传` })
    e.target.value = ''
    return
  }
  busy.value = true
  uploadReport.value = null
  uploadProgress.value = { total: files.length, done: 0, current: '', ok: 0, failed: [] }
  try {
    for (const file of files) {
      uploadProgress.value.current = file.name
      try {
        await api.uploadDocument(props.kbId, file, true)
        uploadProgress.value.ok += 1
      } catch (err) {
        uploadProgress.value.failed.push({ name: file.name, message: err.message })
      }
      uploadProgress.value.done += 1
    }
    const p = uploadProgress.value
    uploadReport.value = { total: p.total, ok: p.ok, failed: [...p.failed] }
    if (p.failed.length === 0) {
      emit('toast', { kind: 'ok', message: `已上传 ${p.total} 个文件并完成切分（待向量化）` })
    } else if (p.ok > 0) {
      emit('toast', { kind: 'err', message: `已上传 ${p.ok} 个，${p.failed.length} 个失败（详见工具栏下方）` })
    } else {
      emit('toast', { kind: 'err', message: `上传失败：${p.failed[0].message}` })
    }
    await load()
    if (p.ok > 0) emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
    uploadProgress.value = null
    e.target.value = ''
  }
}

async function toggle(doc) {
  if (togglingIds.has(doc.id)) return
  togglingIds.add(doc.id)
  try {
    await api.updateDocument(props.kbId, doc.id, { is_active: !doc.is_active })
    await load()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    togglingIds.delete(doc.id)
  }
}

async function vectorize() {
  if (vectorizing.value || busy.value) return
  const ids = [...selectedIds.value]
  const pending = docs.value.filter((d) => !d.vectorized).length
  if (!ids.length && !pending) {
    emit('toast', { kind: 'err', message: '没有待向量化的文档' })
    return
  }
  vectorizing.value = true
  try {
    const data = await api.vectorizeDocuments(props.kbId, { document_ids: ids })
    if (!data.documents) {
      emit('toast', { kind: 'ok', message: '没有需要向量化的文档' })
    } else {
      emit('toast', {
        kind: 'ok',
        message: `已向量化 ${data.documents} 个文档 / ${data.embedded} 个段落（${data.embedding_model}，维度 ${data.dimension}）`,
      })
    }
    selectedIds.value = new Set()
    await load()
    if (data.documents) emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    vectorizing.value = false
  }
}

async function openGenerateQuestions() {
  if (!props.kbId) return
  generateForm.value = { model_config_id: '', prompt: DEFAULT_Q_PROMPT, only_unprocessed: false }
  modal.value = { type: 'generate-questions' }
  try {
    const data = await api.modelConfigs('llm')
    llmConfigs.value = (data.items || []).filter((c) => c.enabled)
    const def = llmConfigs.value.find((c) => c.is_default) || llmConfigs.value[0]
    if (def) generateForm.value.model_config_id = def.id
    if (!llmConfigs.value.length) {
      emit('toast', { kind: 'err', message: '还没有可用的大语言模型，请先到「模型配置」添加并启用' })
    }
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}

async function confirmGenerateQuestions() {
  if (generating.value) return
  const prompt = generateForm.value.prompt.trim()
  if (!prompt) return emit('toast', { kind: 'err', message: '请填写提示词' })
  if (!prompt.includes('{data}')) {
    return emit('toast', { kind: 'err', message: '提示词必须包含 {data} 占位符' })
  }
  generating.value = true
  try {
    const data = await api.generateQuestions(props.kbId, {
      document_ids: [...selectedIds.value],
      model_config_id: generateForm.value.model_config_id || null,
      prompt,
      only_unprocessed: generateForm.value.only_unprocessed,
    })
    modal.value = null
    let message = `已生成 ${data.questions} 个关联问题（成功 ${data.succeeded} / ${data.total} 段`
    if (data.failed) message += `，失败 ${data.failed} 段`
    message += '）'
    emit('toast', { kind: data.failed && !data.succeeded ? 'err' : 'ok', message })
    if (data.failed && data.failures?.[0]?.message) {
      emit('toast', { kind: 'err', message: `失败原因：${data.failures[0].message}` })
    }
    if (data.succeeded) {
      await load()
      emit('changed')
    }
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    generating.value = false
  }
}

function openParagraphs(doc) {
  paragraphDoc.value = doc
}

async function refreshAfterParagraphChange() {
  await load()
  emit('changed')
  if (paragraphDoc.value) {
    const fresh = docs.value.find((d) => d.id === paragraphDoc.value.id)
    if (fresh) paragraphDoc.value = fresh
  }
}
const expandedDoc = computed(() => docs.value.find((d) => d.id === expanded.value) || null)
</script>

<template>
  <ParagraphDetail
    v-if="paragraphDoc"
    :kb-id="kbId"
    :doc="paragraphDoc"
    @back="paragraphDoc = null"
    @changed="refreshAfterParagraphChange"
    @toast="(t) => emit('toast', t)"
  />
  <div v-else class="panel-body doc-panel-v2">
    <div class="doc-toolbar">
      <div class="doc-toolbar-left">
        <button class="btn primary" :disabled="!kbId || busy" @click="fileInput?.click()">上传文档</button>
        <input ref="fileInput" class="hidden" type="file" accept=".md,.markdown,.txt" multiple @change="onFiles" />
        <button
          class="btn"
          :disabled="!kbId || busy || vectorizing || !docs.length"
          :title="selectedIds.size ? `向量化所选 ${selectedIds.size} 个文档` : '未勾选时向量化本库全部未向量化的文档'"
          @click="vectorize"
        >
          <span v-if="vectorizing" class="spinner"></span>{{ vectorizing ? '向量化中…' : '向量化' }}
        </button>
        <button
          class="btn"
          :disabled="!kbId || busy || vectorizing || generating || !docs.length"
          title="为所选文档（未勾选则本库全部文档）的分段生成关联问题"
          @click="openGenerateQuestions"
        >
          <span v-if="generating" class="spinner"></span>生成问题
        </button>
        <span class="tiny doc-limit-hint">支持 .md/.markdown/.txt · 可多选（每次最多 {{ maxFiles }} 个，单个 ≤ {{ maxFileSizeMb }} MB）· 同名默认覆盖</span>
      </div>
      <div class="doc-toolbar-right">
        <select v-model="sortBy" class="select doc-sort">
          <option value="name">名称</option>
          <option value="updated">更新时间</option>
        </select>
        <input v-model="search" class="input doc-search" placeholder="按名称搜索" />
        <button class="btn small" :disabled="!kbId || loading" title="刷新列表" @click="load"><UiIcon name="refresh" :size="14" /></button>
      </div>
    </div>

    <div v-if="uploadProgress" class="upload-banner">
      <span class="spinner"></span>
      <span class="upload-banner-text">
        正在上传 {{ uploadStep }} / {{ uploadProgress.total }}：<b>{{ uploadProgress.current }}</b>
        <span class="tiny">（成功 {{ uploadProgress.ok }}<template v-if="uploadProgress.failed.length">，失败 {{ uploadProgress.failed.length }}</template>）</span>
      </span>
      <div class="upload-bar"><i :style="{ width: Math.round((uploadProgress.done / uploadProgress.total) * 100) + '%' }"></i></div>
    </div>
    <div v-if="uploadReport" class="upload-report glass-card" :class="{ 'has-error': uploadReport.failed.length > 0 }">
      <div class="upload-report-head">
        <b>批量上传完成：成功 {{ uploadReport.ok }} / {{ uploadReport.total }}</b>
        <button class="btn link small" @click="uploadReport = null">关闭</button>
      </div>
      <ul v-if="uploadReport.failed.length" class="upload-failed">
        <li v-for="(f, i) in uploadReport.failed" :key="i"><b>{{ f.name }}</b>：{{ f.message }}</li>
      </ul>
    </div>

    <div class="doc-table-wrap glass-card">
      <table class="doc-table">
        <thead>
          <tr>
            <th class="col-check"><input type="checkbox" :checked="allSelected" title="全选当前页" @change="toggleAll" /></th>
            <th>文件名称</th>
            <th>文件状态</th>
            <th class="num">字符数</th>
            <th class="num">分段</th>
            <th>启用状态</th>
            <th>标签</th>
            <th>命中处理方式</th>
            <th>创建者</th>
            <th class="col-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading && !docs.length">
            <td colspan="10" class="doc-empty-cell"><span class="spinner"></span> 加载中…</td>
          </tr>
          <tr v-else-if="!docs.length">
            <td colspan="10" class="doc-empty-cell">
              <div class="doc-empty-inner">
                <span class="empty-ico"><UiIcon name="list" :size="28" /></span>
                <b>还没有文档</b>
                <span>点击「上传文档」选择 Markdown / 文本文件（可多选），或点击下方「＋ 快速创建空白文档」录入文本；上传后先切分并建倒排索引，再点击「向量化」生成向量（未勾选时向量化全部待向量化文档）。</span>
              </div>
            </td>
          </tr>
          <template v-else>
            <tr class="doc-quick-row">
              <td colspan="10"><button class="doc-quick-create" @click="openText">＋ 快速创建空白文档</button></td>
            </tr>
            <tr v-if="!filteredSorted.length">
              <td colspan="10" class="doc-empty-cell"><span class="empty-ico">∅</span> 没有匹配「{{ search }}」的文档</td>
            </tr>
            <tr
              v-for="doc in pagedDocs"
              :key="doc.id"
              class="doc-row clickable"
              :class="{ selected: selectedIds.has(doc.id), inactive: !doc.is_active }"
              tabindex="0"
              :title="`点击查看「${doc.name}」的分段详情`"
              @click="openParagraphs(doc)"
              @keydown.enter.self="openParagraphs(doc)"
            >
              <td class="col-check" @click.stop><input type="checkbox" :checked="selectedIds.has(doc.id)" @change="toggleSelect(doc.id)" /></td>
              <td class="doc-name-cell"><div class="doc-name-text" :title="doc.name">{{ doc.name }}</div></td>
              <td>
                <span class="doc-status">
                  <span class="status-mark" :class="doc.vectorized ? 'ok' : 'off'"><UiIcon :name="doc.vectorized ? 'check' : 'dot'" :size="12" /></span>
                  {{ doc.status === 'success' ? (doc.vectorized ? '成功' : '待向量化') : doc.status }}
                </span>
              </td>
              <td class="num">{{ formatChars(doc.char_length) }}</td>
              <td class="num">{{ doc.paragraph_count }}</td>
              <td>
                <span class="doc-enabled" :class="{ off: !doc.is_active }">
                  <span class="status-mark" :class="doc.is_active ? 'ok' : 'off'"><UiIcon :name="doc.is_active ? 'check' : 'minus'" :size="12" /></span>{{ doc.is_active ? '已启用' : '已停用' }}
                </span>
              </td>
              <td><span class="doc-tag-chip">＋ 标签</span></td>
              <td class="doc-hit-mode">模型优化</td>
              <td class="doc-owner">系统</td>
              <td class="doc-actions-cell">
                <div class="doc-row-actions">
                  <button class="doc-switch" :class="{ on: doc.is_active }" role="switch" :aria-checked="doc.is_active" :title="doc.is_active ? '点击停用' : '点击启用'" @click.stop="toggle(doc)"><span></span></button>
                  <button class="icon-action" title="分段详情（Markdown）" @click.stop="openParagraphs(doc)"><UiIcon name="list" :size="15" /></button>
                  <button class="icon-action" title="重命名 / 设置" @click.stop="openEdit(doc)"><UiIcon name="edit" :size="15" /></button>
                  <div class="doc-more-wrap">
                    <button class="icon-action" title="更多操作" @click.stop="openMore(doc, $event)">⋯</button>
                  </div>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <div class="doc-pager">
      <span class="tiny">共 {{ filteredSorted.length }} 条</span>
      <span v-if="selectedIds.size" class="doc-selected-info">
        已选 {{ selectedIds.size }} 条
        <button class="btn small danger" @click="modal = { type: 'delete-selected' }">删除所选</button>
      </span>
      <span class="doc-pages">
        <button class="doc-page-btn" :disabled="page <= 1" @click="page -= 1">‹</button>
        <span class="doc-page-no">{{ Math.min(page, pages) }}</span>
        <button class="doc-page-btn" :disabled="page >= pages" @click="page += 1">›</button>
      </span>
    </div>

    <Teleport to="body">
      <div
        v-if="moreDoc"
        class="doc-more-menu doc-more-menu-fixed"
        :style="{ top: morePos.top + 'px', left: morePos.left + 'px' }"
        @click.stop
      >
        <button @click="openEdit(moreDoc)"><UiIcon name="settings" :size="14" />设置</button>
        <button disabled title="后续接入"><UiIcon name="sparkle" :size="14" />生成问题</button>
        <button disabled title="后续接入"><UiIcon name="tag" :size="14" />标签设置</button>
        <button disabled title="后续接入"><UiIcon name="arrow-up-right" :size="14" />迁移</button>
        <button disabled title="后续接入"><UiIcon name="download" :size="14" />导出 Excel</button>
        <button disabled title="后续接入"><UiIcon name="download" :size="14" />导出 Zip</button>
        <button disabled title="后续接入：不保存原文件"><UiIcon name="download" :size="14" />下载原文档</button>
        <button disabled title="后续接入"><UiIcon name="upload" :size="14" />替换原文档</button>
        <div class="doc-more-sep"></div>
        <button class="danger" @click="openDelete(moreDoc)"><UiIcon name="trash" :size="14" />删除</button>
      </div>
    </Teleport>

    <ModalDialog
      v-if="modal?.type === 'text'"
      title="快速创建空白文档"
      confirm-text="开始入库"
      :busy="busy"
      xl
      @close="modal = null"
      @confirm="confirm"
    >
      <div class="paste-text-form">
        <div class="field">
          <span class="field-label">文档名称</span>
          <input v-model="form.name" class="input" placeholder="例如：员工手册" />
        </div>
        <div class="field paste-text-content-field">
          <div class="paste-text-label-row">
            <span class="field-label">内容（Markdown，按标题切分）</span>
            <span class="tiny paste-text-count">{{ form.content.length }} 字符</span>
          </div>
          <textarea
            v-model="form.content"
            class="textarea paste-text-area"
            rows="10"
            placeholder="# 标题&#10;&#10;## 小节&#10;&#10;正文…"
          ></textarea>
        </div>
        <label class="check"><input v-model="form.replace" type="checkbox" /> 同名文档覆盖旧版本</label>
      </div>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'edit'"
      title="重命名文档"
      confirm-text="保存"
      :busy="busy"
      @close="modal = null"
      @confirm="confirm"
    >
      <div class="field">
        <span class="field-label">文档名称</span>
        <input v-model="form.name" class="input" />
      </div>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'delete'"
      title="删除文档"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirm"
    >
      <p>确定删除「{{ modal.doc?.name }}」及其全部段落、向量与倒排索引吗？此操作不可撤销。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'delete-selected'"
      title="删除所选文档"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirm"
    >
      <p>确定删除所选 {{ selectedIds.size }} 个文档吗？它们的段落、向量与倒排索引会一并删除，且不可撤销。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'generate-questions'"
      title="生成问题"
      confirm-text="确定"
      :busy="generating"
      :wide="true"
      @close="modal = null"
      @confirm="confirmGenerateQuestions"
    >
      <div class="qgen-info">
        <span class="qgen-info-ico">i</span>
        <div>
          <p>提示词中的 <code>{data}</code> 为分段内容的占位符，执行时替换为分段内容发送给 AI 模型；</p>
          <p>AI 模型根据分段内容生成相关问题，请将生成的问题放至 <code>&lt;question&gt;&lt;/question&gt;</code> 标签中，系统会自动关联标签中的问题；</p>
          <p>生成效果依赖于所选模型和提示词，用户可自行调整至最佳效果。</p>
        </div>
      </div>
      <div class="field">
        <div class="qgen-label-row">
          <span class="field-label">AI 模型 <em style="color: var(--red); font-style: normal">*</em></span>
          <button class="btn link small" disabled title="参数设置后续接入"><UiIcon name="settings" :size="14" /> 参数设置</button>
        </div>
        <select v-model="generateForm.model_config_id" class="select">
          <option v-if="!llmConfigs.length" value="">（未找到已启用的大语言模型配置）</option>
          <option v-for="c in llmConfigs" :key="c.id" :value="c.id">{{ c.name || c.model_name }} · {{ c.model_name }}</option>
        </select>
      </div>
      <div class="field">
        <span class="field-label">提示词 <em style="color: var(--red); font-style: normal">*</em></span>
        <textarea
          v-model="generateForm.prompt"
          class="textarea qgen-prompt"
          rows="9"
          maxlength="8000"
          placeholder="内容：{data}&#10;&#10;请总结上面的内容，并根据内容总结生成 5 个问题。"
        ></textarea>
        <p class="tiny">必须包含 <code>{data}</code> 占位符；模型需把每个问题放在 <code>&lt;question&gt;…&lt;/question&gt;</code> 里。</p>
      </div>
      <div class="field">
        <span class="field-label">选择分段</span>
        <div class="qgen-radios">
          <label class="check"><input v-model="generateForm.only_unprocessed" type="radio" :value="true" /> 仅执行未成功分段<span class="tiny">（尚无关联问题的分段）</span></label>
          <label class="check"><input v-model="generateForm.only_unprocessed" type="radio" :value="false" /> 全部分段</label>
        </div>
        <p class="tiny">
          作用范围：<b>{{ selectedIds.size ? `已勾选 ${selectedIds.size} 个文档` : '本库全部文档' }}（{{ generateScope.docs }} 个文档 / 约 {{ generateScope.paras }} 个分段）</b>。
          生成会逐个分段调用一次模型，分段多时需要一些时间；生成成功后会自动把问题关联到对应分段。
        </p>
      </div>
    </ModalDialog>
  </div>
</template>
