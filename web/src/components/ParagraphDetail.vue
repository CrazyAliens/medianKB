<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'
import { api } from '../api'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  kbId: { type: String, required: true },
  doc: { type: Object, required: true },
})
const emit = defineEmits(['back', 'toast', 'changed'])

// html:false escapes raw HTML in uploaded Markdown (no XSS via v-html).
const md = new MarkdownIt({ html: false, breaks: true, linkify: false, typographer: false })
// Defence in depth: even if markdown-it ever lets markup through, v-html only
// receives DOMPurify's allow-listed HTML (no scripts / event handlers / styles).
const PURIFY_CONFIG = {
  USE_PROFILES: { html: true },
  FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select', 'option', 'iframe', 'object', 'embed', 'link', 'meta'],
  FORBID_ATTR: ['style', 'onerror', 'onload', 'onclick'],
}

const items = ref([])
const loading = ref(true)
const search = ref('')
const activeId = ref('')
const contentEl = ref(null)
const editing = ref(null)
const saving = ref(false)
const editArea = ref(null)
const newQuestion = ref('')

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  if (!q) return items.value
  return items.value.filter((p) =>
    [p.heading, p.title, p.content].some((v) => String(v || '').toLowerCase().includes(q)),
  )
})

async function load() {
  loading.value = true
  try {
    const data = await api.listParagraphs(props.kbId, props.doc.id)
    items.value = data.items || []
    if (!items.value.some((p) => p.id === activeId.value)) activeId.value = ''
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => props.doc?.id, () => {
  activeId.value = ''
  search.value = ''
  load()
})

function renderMarkdown(text) {
  return DOMPurify.sanitize(md.render(String(text || '')), PURIFY_CONFIG)
}

function scrollToParagraph(p) {
  scrollToParagraphId(p.id, true)
}

function scrollToParagraphId(id, smooth = true) {
  activeId.value = id
  nextTick(() => {
    const el = document.getElementById('para-' + id)
    if (!el) return
    const scroller = el.closest('.kb-detail-v2')
    if (!scroller) {
      el.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'center' })
      return
    }
    // 让分段卡片停在悬浮顶部栏（sticky .para-detail-top）下方，而不是被它遮住。
    const topbar = document.querySelector('.para-detail-top')
    const offset = (topbar ? topbar.getBoundingClientRect().height : 0) + 16
    const top = el.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - offset
    scroller.scrollTo({ top: Math.max(0, top), behavior: smooth ? 'smooth' : 'auto' })
  })
}

function headingOf(p) {
  return p.heading || p.title || '（无标题）'
}

function openEdit(p) {
  editing.value = {
    id: p.id,
    ordinal: p.ordinal,
    title: headingOf(p),
    content: p.content || '',
    originalTitle: headingOf(p),
    originalContent: p.content || '',
    questions: Array.isArray(p.questions) ? [...p.questions] : [],
    originalQuestions: Array.isArray(p.questions) ? [...p.questions] : [],
    preview: false,
  }
  newQuestion.value = ''
}

function addEditQuestion() {
  const q = newQuestion.value.trim()
  if (!editing.value || !q) return
  if (q.length > 500) return emit('toast', { kind: 'err', message: '关联问题不能超过 500 个字符' })
  if (editing.value.questions.includes(q)) return emit('toast', { kind: 'err', message: '该关联问题已存在' })
  if (editing.value.questions.length >= 50) return emit('toast', { kind: 'err', message: '每个分段最多 50 个关联问题' })
  editing.value.questions.push(q)
  newQuestion.value = ''
}

function removeEditQuestion(index) {
  if (editing.value) editing.value.questions.splice(index, 1)
}

function insertMarkdown(kind) {
  const e = editing.value
  if (!e || e.preview) return
  const el = editArea.value
  const text = e.content || ''
  const start = el?.selectionStart ?? text.length
  const end = el?.selectionEnd ?? text.length
  const picked = text.slice(start, end)
  const table = '\n| 列1 | 列2 |\n| --- | --- |\n| 内容 | 内容 |\n'
  const pairs = {
    bold: ['**', '**', '加粗文字'],
    italic: ['*', '*', '斜体文字'],
    heading: ['### ', '', '标题'],
    quote: ['> ', '', '引用文字'],
    ul: ['- ', '', '列表项'],
    ol: ['1. ', '', '列表项'],
    code: ['`', '`', '代码'],
    codeblock: ['```\n', '\n```', '代码块'],
    link: ['[', '](https://)', '链接文字'],
  }
  if (kind === 'table') {
    e.content = text.slice(0, start) + table + text.slice(end)
    nextTick(() => {
      if (el) { el.focus(); el.setSelectionRange(start + table.length, start + table.length) }
    })
    return
  }
  const [before, after, placeholder] = pairs[kind] || ['', '', '']
  const chosen = picked || placeholder
  e.content = text.slice(0, start) + before + chosen + after + text.slice(end)
  nextTick(() => {
    if (el) {
      el.focus()
      const s = start + before.length
      el.setSelectionRange(s, s + chosen.length)
    }
  })
}

async function saveEdit() {
  const e = editing.value
  if (!e || saving.value) return
  const title = String(e.title || '').trim()
  const content = String(e.content || '').trim()
  if (!title) return emit('toast', { kind: 'err', message: '请填写分段标题' })
  if (title.length > 256) return emit('toast', { kind: 'err', message: '分段标题不能超过 256 个字符' })
  if (!content) return emit('toast', { kind: 'err', message: '请填写分段内容' })
  if (content.length > 100000) return emit('toast', { kind: 'err', message: '分段内容不能超过 100000 个字符' })
  saving.value = true
  try {
    const updated = await api.updateParagraph(props.kbId, props.doc.id, e.id, {
      title,
      content,
      questions: e.questions,
    })
    const idx = items.value.findIndex((p) => p.id === e.id)
    if (idx >= 0) items.value[idx] = updated
    const textChanged = e.originalTitle !== title || e.originalContent !== content
    const questionsChanged = JSON.stringify(e.originalQuestions) !== JSON.stringify(e.questions)
    const changed = textChanged || questionsChanged
    editing.value = null
    // 搜索过滤可能因内容变化不再包含刚编辑的分段：清空搜索，保证它仍可见。
    search.value = ''
    emit('toast', {
      kind: 'ok',
      message: textChanged ? '分段已保存；旧向量已失效，请到文档页点「向量化」重新生成' : '分段已保存',
    })
    if (textChanged) emit('changed')
    // 不重新拉取 / 重建列表（会丢滚动位置）；直接用 PATCH 返回的更新项替换，
    // 然后把视图定位到刚保存的分段。
    scrollToParagraphId(updated.id, false)
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="para-detail-page">
    <div class="para-detail-top glass-card">
      <button class="btn small" @click="emit('back')"><UiIcon name="arrow-left" :size="14" /> 返回文档列表</button>
      <div class="para-detail-titles">
        <div class="para-detail-name">分段详情 <span class="tiny">· {{ doc.name }}</span></div>
        <div class="tiny">共 {{ items.length }} 个段落 · 按 Markdown 渲染 <span class="badge blue" style="margin-left: 4px">{{ doc.vectorized ? '已向量化' : '待向量化' }}</span></div>
      </div>
      <div class="para-detail-tools">
        <input v-model="search" class="input para-detail-search" placeholder="搜索分段标题 / 内容…" />
        <button class="btn small" :disabled="loading" title="刷新分段" @click="load"><UiIcon name="refresh" :size="14" /></button>
      </div>
    </div>

    <div class="para-detail-layout">
      <aside class="para-side glass-card">
        <div class="para-side-head">
          <b>段落列表</b>
          <span class="tiny">{{ filtered.length }} 段落</span>
        </div>
        <div class="para-side-list">
          <button
            v-for="p in filtered"
            :key="p.id"
            class="para-side-item"
            :class="{ active: activeId === p.id }"
            :title="headingOf(p)"
            @click="scrollToParagraph(p)"
          >
            <span class="para-side-idx">#{{ p.ordinal }}</span>
            <span class="para-side-title">{{ headingOf(p) }}</span>
          </button>
          <div v-if="!loading && !filtered.length" class="tiny para-side-empty">没有匹配的段落</div>
        </div>
      </aside>

      <main class="para-content">
        <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载分段…</div>
        <div v-else-if="!items.length" class="empty-state">
          <span class="empty-ico"><UiIcon name="list" :size="28" /></span><b>该文档没有分段</b>
          <span>可以返回文档列表重新上传并切分该文档。</span>
        </div>
        <div v-else-if="!filtered.length" class="empty-state">
          <span class="empty-ico"><UiIcon name="search" :size="28" /></span><b>没有匹配的段落</b><span>换个搜索关键词试试。</span>
        </div>
        <div v-else ref="contentEl" class="para-cards">
          <article
            v-for="p in filtered"
            :id="'para-' + p.id"
            :key="p.id"
            class="glass-card para-card"
            :class="{ active: activeId === p.id }"
          >
            <header class="para-card-head">
              <span class="para-card-ord">#{{ p.ordinal }}</span>
              <h3 class="para-card-title">{{ headingOf(p) }}</h3>
              <span class="para-card-meta tiny">{{ p.char_length }} 字符 · {{ p.token_count }} tokens</span>
              <button class="icon-btn para-edit-btn" title="编辑分段" @click="openEdit(p)"><UiIcon name="edit" :size="14" /></button>
            </header>
            <div class="para-markdown" v-html="renderMarkdown(p.content)"></div>
            <div v-if="p.questions && p.questions.length" class="para-questions">
              <span class="para-q-label">关联问题</span>
              <span v-for="q in p.questions" :key="q" class="para-q-chip">{{ q }}</span>
            </div>
          </article>
        </div>
      </main>
    </div>

    <Teleport to="body">
      <!-- 编辑分段弹窗不响应遮罩点击：只能点「取消 / 保存 / ×」关闭，避免误触丢失编辑 -->
      <div v-if="editing" class="modal-mask para-edit-mask">
        <div class="modal-card para-edit-card" role="dialog" aria-modal="true" aria-label="编辑分段">
          <div class="modal-head">
            <span class="modal-title">编辑分段</span>
            <span class="tiny">#{{ editing.ordinal }}</span>
            <button class="icon-btn" title="关闭" @click="editing = null">×</button>
          </div>
          <div class="para-edit-layout">
            <div class="para-edit-main">
              <div class="field">
                <span class="field-label">分段标题</span>
                <div class="agent-input-wrap">
                  <input v-model="editing.title" class="input" maxlength="256" placeholder="分段标题（支持完整路径：父级 > 子级）" />
                  <span class="agent-counter">{{ editing.title.length }} / 256</span>
                </div>
              </div>
              <div class="field">
                <span class="field-label">分段内容 <em style="color: var(--red); font-style: normal">*</em></span>
                <div class="para-edit-editor">
                  <div class="para-edit-toolbar">
                    <button type="button" class="pe-tool" title="加粗" @click="insertMarkdown('bold')"><b>B</b></button>
                    <button type="button" class="pe-tool" title="斜体" @click="insertMarkdown('italic')"><i>I</i></button>
                    <button type="button" class="pe-tool" title="标题" @click="insertMarkdown('heading')">H</button>
                    <button type="button" class="pe-tool" title="引用" @click="insertMarkdown('quote')"><UiIcon name="quote" :size="14" /></button>
                    <button type="button" class="pe-tool" title="无序列表" @click="insertMarkdown('ul')">• ≡</button>
                    <button type="button" class="pe-tool" title="有序列表" @click="insertMarkdown('ol')">1. ≡</button>
                    <button type="button" class="pe-tool" title="行内代码" @click="insertMarkdown('code')">&lt;/&gt;</button>
                    <button type="button" class="pe-tool" title="代码块" @click="insertMarkdown('codeblock')">{ }</button>
                    <button type="button" class="pe-tool" title="链接" @click="insertMarkdown('link')"><UiIcon name="link" :size="14" /></button>
                    <button type="button" class="pe-tool" title="插入表格" @click="insertMarkdown('table')"><UiIcon name="table" :size="14" /></button>
                    <span class="pe-tool-sep"></span>
                    <button type="button" class="pe-tool para-edit-preview-toggle" @click="editing.preview = !editing.preview">
                      {{ editing.preview ? '继续编辑' : '预览' }}
                    </button>
                  </div>
                  <div
                    v-if="editing.preview"
                    class="para-markdown para-edit-preview"
                    v-html="renderMarkdown(editing.content)"
                  ></div>
                  <textarea
                    v-else
                    ref="editArea"
                    v-model="editing.content"
                    class="textarea para-edit-textarea"
                    rows="14"
                    maxlength="100000"
                    placeholder="分段内容（Markdown）…"
                  ></textarea>
                  <div class="para-edit-foot">
                    <span class="tiny">字数：{{ editing.content.length }} / 100000</span>
                    <span class="tiny para-edit-hint">保存后标题/正文的变更会让该分段旧向量失效，请到文档页点「向量化」重新生成。</span>
                  </div>
                </div>
              </div>
            </div>
            <aside class="para-edit-side">
              <div class="para-edit-side-head">
                <b>关联问题</b>
                <button class="icon-btn" title="添加关联问题" @click="addEditQuestion">＋</button>
              </div>
              <div v-if="editing.questions.length" class="para-edit-qlist">
                <span v-for="(q, qi) in editing.questions" :key="q" class="para-q-chip para-q-chip-edit">
                  {{ q }}
                  <button class="agent-pill-x" title="移除关联问题" @click="removeEditQuestion(qi)">×</button>
                </span>
              </div>
              <p v-else class="tiny para-edit-tip">该分段暂无关联问题，可在下方输入添加，或回到文档页用「生成问题」自动生成。</p>
              <div class="para-edit-qadd">
                <input v-model="newQuestion" class="input" maxlength="500" placeholder="输入关联问题，回车添加" @keydown.enter.prevent="addEditQuestion" />
                <button class="btn small" @click="addEditQuestion">添加</button>
              </div>
              <p class="tiny para-edit-tip">分段标题支持完整路径写法，例如 <code>员工手册 · 全员制度 &gt; 休假管理</code>；修改标题路径会同步用于检索。</p>
            </aside>
          </div>
          <div class="modal-foot">
            <button class="btn" :disabled="saving" @click="editing = null">取消</button>
            <button class="btn primary" :disabled="saving" @click="saveEdit">
              <span v-if="saving" class="spinner"></span>{{ saving ? '保存中…' : '保存' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
