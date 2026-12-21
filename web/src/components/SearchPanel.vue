<script setup>
import { computed, ref, watch } from 'vue'
import { api } from '../api'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  kbId: { type: String, default: '' },
  kbName: { type: String, default: '' },
})
const emit = defineEmits(['toast'])

const query = ref('')
const mode = ref('blend')
const topK = ref(5)
const includeContext = ref(true)
const loading = ref(false)
const result = ref(null)
const detail = ref(null)
const hitMaskDown = ref(false)
const modes = [
  { key: 'keywords', label: '关键词 BM25' },
  { key: 'embedding', label: '语义向量' },
  { key: 'blend', label: '混合 RRF' },
]

watch(() => props.kbId, () => {
  result.value = null
  detail.value = null
})

function toNumber(value) {
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function fmtNum(value, digits = 4) {
  const n = toNumber(value)
  return n === null ? '—' : n.toFixed(digits)
}

function fmtScore(value) {
  const n = toNumber(value)
  if (n === null) return '—'
  const abs = Math.abs(n)
  if (abs >= 1000) return n.toFixed(1)
  if (abs >= 100) return n.toFixed(2)
  if (abs >= 1) return n.toFixed(3)
  return n.toFixed(4)
}

/** MaxKB 式卡片只显示一个主分数；BM25 / 向量分数放进「分段详情」里。 */
function primaryInfo(hit) {
  const scores = hit.scores || {}
  const m = result.value?.mode || mode.value
  if (m === 'keywords') return { label: 'BM25', value: toNumber(scores.bm25 ?? hit.score) }
  if (m === 'embedding') return { label: '向量相似度', value: toNumber(scores.dense ?? hit.score) }
  return { label: 'RRF 得分', value: toNumber(scores.rrf ?? hit.score) }
}

const scoreExplanation = computed(() => {
  const m = result.value?.mode || mode.value
  if (m === 'keywords') return '关键词检索按 BM25 分数排序，分数越高越相关。'
  if (m === 'embedding') return '语义检索按向量余弦相似度排序，越接近 1 越相关。'
  return '混合检索按 RRF（倒数名次融合）排序：rrf 越大排名越靠前；BM25 与向量分数是两路各自的原始分，仅作参考。'
})

function openHit(hit, index) {
  detail.value = { hit, index: index + 1, questions: [], loadingQuestions: true }
  api.getParagraph(props.kbId, hit.document_id, hit.paragraph_id)
    .then((paragraph) => {
      if (detail.value && detail.value.hit.paragraph_id === hit.paragraph_id) {
        detail.value.questions = paragraph.questions || []
      }
    })
    .catch(() => {})
    .finally(() => {
      if (detail.value && detail.value.hit.paragraph_id === hit.paragraph_id) {
        detail.value.loadingQuestions = false
      }
    })
}

function onHitMaskDown(event) {
  hitMaskDown.value = event.target === event.currentTarget
}
function onHitMaskClick(event) {
  if (event.target === event.currentTarget && hitMaskDown.value) detail.value = null
  hitMaskDown.value = false
}

const detailMetrics = computed(() => {
  const d = detail.value
  if (!d) return { scores: [], ranks: [] }
  const hit = d.hit
  const scores = hit.scores || {}
  const ranks = hit.ranks || {}
  const scoreRows = []
  if (scores.bm25 !== undefined) {
    scoreRows.push({ key: 'bm25', label: '关键词 BM25 分数', value: fmtNum(scores.bm25, 4) })
  }
  if (scores.dense !== undefined) {
    scoreRows.push({ key: 'dense', label: '向量相似度（余弦）', value: fmtNum(scores.dense, 4) })
  }
  if (scores.rrf !== undefined) {
    scoreRows.push({ key: 'rrf', label: '混合 RRF 得分', value: fmtNum(scores.rrf, 6) })
  }
  if (!scoreRows.length) {
    scoreRows.push({ key: 'score', label: '最终得分', value: fmtNum(hit.score, 6) })
  }
  const rankLabels = { bm25: 'BM25 名次', dense: '向量名次', final: '最终名次' }
  const rankRows = Object.entries(ranks)
    .filter(([key]) => rankLabels[key])
    .map(([key, value]) => ({ key, label: rankLabels[key], value }))
  return { scores: scoreRows, ranks: rankRows }
})

function primaryKey() {
  const m = result.value?.mode || mode.value
  if (m === 'keywords') return 'bm25'
  if (m === 'embedding') return 'dense'
  return 'rrf'
}

async function run() {
  if (loading.value) return
  if (!props.kbId) return emit('toast', { kind: 'err', message: '请先选择一个知识库' })
  if (!query.value.trim()) return emit('toast', { kind: 'err', message: '请输入检索问题' })
  loading.value = true
  try {
    result.value = await api.hitTest(props.kbId, {
      query: query.value.trim(),
      mode: mode.value,
      top_k: Number(topK.value),
      include_context: includeContext.value,
    })
    detail.value = null
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="panel-body hit-panel">
    <div class="hit-searchbar">
      <input
        v-model="query"
        class="input hit-query"
        placeholder="输入问题，回车检索…"
        @keydown.enter.prevent="run"
      />
      <button class="btn primary hit-run" :disabled="loading || !kbId" @click="run">
        <span v-if="loading" class="spinner"></span>{{ loading ? '检索中' : '检索' }}
      </button>
    </div>

    <div class="hit-controls">
      <button
        v-for="m in modes"
        :key="m.key"
        class="chip hit-mode"
        :class="{ on: mode === m.key }"
        @click="mode = m.key"
      >{{ m.label }}</button>
      <label class="check hit-topk">top_k
        <input v-model.number="topK" class="range" type="range" min="1" max="20" step="1" />
        <b class="mono">{{ topK }}</b>
      </label>
      <label class="check"><input v-model="includeContext" type="checkbox" /> 生成证据上下文</label>
      <span v-if="result" class="tiny hit-summary">命中 {{ result.hits.length }} 段 · {{ result.elapsed_ms }} ms</span>
    </div>

    <div v-if="!result" class="empty-state">
      <span class="empty-ico"><UiIcon name="search" :size="28" /></span>
      <b>{{ kbName ? `在「${kbName}」中检索` : '选择一个知识库开始检索' }}</b>
      <span>关键词、语义、混合三种模式共享同一份段落索引，可直接对比检索结果。</span>
    </div>

    <template v-else>
      <div v-if="result.hits.length" class="hit-grid">
        <article
          v-for="(hit, i) in result.hits"
          :key="hit.paragraph_id"
          class="glass-card hit-result-card"
          tabindex="0"
          role="button"
          @click="openHit(hit, i)"
          @keydown.enter.prevent="openHit(hit, i)"
        >
          <div class="hit-result-top">
            <span class="hit-result-rank">{{ i + 1 }}</span>
            <div class="hit-result-heads">
              <div class="hit-result-title" :title="hit.heading || '（无标题）'">{{ hit.heading || '（无标题）' }}</div>
              <div class="hit-result-doc">
                <span class="hit-result-docname">{{ hit.document_name }}</span>
                <span class="hit-result-ord">#{{ hit.ordinal }}</span>
              </div>
            </div>
            <div class="hit-score-box" :title="`${primaryInfo(hit).label} ${fmtNum(primaryInfo(hit).value, 6)}`">
              <b class="hit-score-num">{{ fmtScore(primaryInfo(hit).value) }}</b>
              <span class="hit-score-label">{{ primaryInfo(hit).label }}</span>
            </div>
          </div>
          <div class="hit-result-snippet">{{ hit.content }}</div>
          <div class="hit-result-foot">
            <UiIcon name="list" :size="13" /><span class="hit-result-footname">{{ hit.document_name }}</span>
            <span class="hit-result-view">查看分段详情 <UiIcon name="arrow-right" :size="13" /></span>
          </div>
        </article>
      </div>
      <div v-else class="empty-state">
        <span class="empty-ico">∅</span><b>没有命中任何段落</b>
        <span>试试更短的关键词，或切换到「关键词 BM25」模式。</span>
      </div>

      <div v-if="result.context" class="context-box glass-card">
        <div class="context-title">证据上下文（带 [n] 编号，受字符 / 段落预算约束）</div>
        <pre class="context-pre">{{ result.context }}</pre>
      </div>
    </template>

    <Teleport to="body">
      <div v-if="detail" class="modal-mask hit-detail-mask" @mousedown="onHitMaskDown" @click="onHitMaskClick">
        <div class="modal-card hit-detail-card" role="dialog" aria-modal="true" aria-label="分段详情">
          <div class="modal-head">
            <span class="modal-title">分段详情</span>
            <span class="hit-detail-index">#{{ detail.index }}</span>
            <button class="icon-btn" title="关闭" @click="detail = null">×</button>
          </div>
          <div class="hit-detail-layout">
            <div class="hit-detail-main">
              <div class="hit-detail-block">
                <div class="hit-detail-label">分段标题</div>
                <div class="hit-detail-heading">{{ detail.hit.heading || '（无标题）' }}</div>
              </div>
              <div class="hit-detail-block">
                <div class="hit-detail-label">分段内容 <em>*</em></div>
                <div class="hit-detail-content">{{ detail.hit.content }}</div>
              </div>
              <div class="hit-detail-source">
                <span>来源文档：{{ detail.hit.document_name }}</span>
                <span class="tiny">· 段落 #{{ detail.hit.ordinal }}</span>
              </div>
            </div>
            <aside class="hit-detail-side">
              <div class="hit-detail-side-title">分路评分</div>
              <div class="hit-metric-list">
                <div
                  v-for="row in detailMetrics.scores"
                  :key="row.key"
                  class="hit-metric-row"
                  :class="{ primary: row.key === primaryKey() }"
                >
                  <span>{{ row.label }}</span>
                  <b>{{ row.value }}</b>
                </div>
              </div>
              <template v-if="detailMetrics.ranks.length">
                <div class="hit-detail-side-title">分路名次</div>
                <div class="hit-rank-list">
                  <span v-for="row in detailMetrics.ranks" :key="row.key" class="hit-rank-chip">
                    {{ row.label }} <b>#{{ row.value }}</b>
                  </span>
                </div>
              </template>
              <p class="tiny hit-detail-note">{{ scoreExplanation }}</p>
              <div class="hit-detail-side-title" style="margin-top: 16px">关联问题</div>
              <div v-if="detail.loadingQuestions" class="tiny hit-detail-note">加载关联问题…</div>
              <div v-else-if="detail.questions?.length" class="para-questions para-questions-side">
                <span v-for="q in detail.questions" :key="q" class="para-q-chip">{{ q }}</span>
              </div>
              <div v-else class="hit-detail-empty">
                <span>该分段暂无关联问题</span>
              </div>
            </aside>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
