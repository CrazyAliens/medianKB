<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { api } from '../api'
import { embedderLabel } from '../modelLabel'
import ModalDialog from './ModalDialog.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  kb: { type: Object, required: true },
  meta: { type: Object, default: null },
})
const emit = defineEmits(['toast', 'saved', 'request-delete'])

const globalMaxMb = computed(() => Number(props.meta?.max_upload_mb ?? 20))
const form = reactive({ name: '', desc: '', max_files_per_upload: 50, max_file_size_mb: 20 })
const busy = ref(false)
const modal = ref(null)

// ---- embedding model selection (v0.9.0) ----
const embeddingConfigs = ref([])
const savedConfigId = ref('')
const selectedConfigId = ref('')

const embeddingOptions = computed(() => {
  const serviceModel = embedderLabel(props.meta?.embedding_model || props.meta?.embedder) || '服务端默认'
  const list = [{ id: '', label: `跟随服务端向量模型（${serviceModel}）` }]
  for (const c of embeddingConfigs.value) {
    list.push({ id: c.id, label: c.name.includes(c.model_name) ? c.name : `${c.name} · ${c.model_name}` })
  }
  return list
})
const embeddingChanged = computed(() => selectedConfigId.value !== savedConfigId.value)
const currentModelLabel = computed(() => embedderLabel(props.kb.embedding_model))

async function loadEmbeddingConfigs() {
  try {
    const data = await api.modelConfigs('embedding')
    const saved = savedConfigId.value
    embeddingConfigs.value = (data.items || []).filter((c) => c.enabled || c.id === saved)
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}
onMounted(loadEmbeddingConfigs)

function reset() {
  const kb = props.kb
  form.name = kb.name || ''
  form.desc = kb.desc || ''
  form.max_files_per_upload = Number(kb.max_files_per_upload ?? 50)
  form.max_file_size_mb = Number(kb.max_file_size_mb ?? globalMaxMb.value)
  savedConfigId.value = kb.meta?.embedding_config_id || ''
  selectedConfigId.value = savedConfigId.value
}

watch(
  () => [props.kb.id, props.kb.name, props.kb.desc, props.kb.max_files_per_upload, props.kb.max_file_size_mb, props.kb.meta?.embedding_config_id, globalMaxMb.value],
  reset,
  { immediate: true },
)

function clampNumber(value, min, max, fallback) {
  const n = Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(max, Math.max(min, n))
}

function save() {
  const name = form.name.trim()
  const desc = form.desc.trim()
  if (!name) return emit('toast', { kind: 'err', message: '知识库名称不能为空' })
  if (name.length > 64) return emit('toast', { kind: 'err', message: '知识库名称不能超过 64 个字符' })
  if (desc.length > 256) return emit('toast', { kind: 'err', message: '知识库描述不能超过 256 个字符' })
  form.max_files_per_upload = Math.round(clampNumber(form.max_files_per_upload, 1, 500, 50))
  form.max_file_size_mb = clampNumber(form.max_file_size_mb, 1, 1024, globalMaxMb.value)
  if (embeddingChanged.value && props.kb.document_count > 0) {
    // Switching the vector model rebuilds every vector: confirm first.
    modal.value = { type: 'reembed-confirm' }
    return
  }
  doSave()
}

async function doSave() {
  busy.value = true
  try {
    const name = form.name.trim()
    const desc = form.desc.trim()
    await api.updateKnowledge(props.kb.id, {
      name,
      desc,
      max_files_per_upload: form.max_files_per_upload,
      max_file_size_mb: form.max_file_size_mb,
    })
    let message = '知识库设置已保存'
    if (embeddingChanged.value) {
      const result = await api.reembedKnowledge(props.kb.id, {
        embedding_config_id: selectedConfigId.value || null,
      })
      savedConfigId.value = selectedConfigId.value
      message =
        result.embedded > 0
          ? `向量模型已切换为 ${embedderLabel(result.embedding_model)}，重新向量化 ${result.embedded} 个段落（维度 ${result.dimension}）`
          : `向量模型已切换为 ${embedderLabel(result.embedding_model)}（知识库暂无文档，未生成向量）`
      await loadEmbeddingConfigs()
    }
    emit('toast', { kind: 'ok', message })
    modal.value = null
    emit('saved')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="kb-settings-page">
    <section class="kb-form-section">
      <h3 class="kb-section-title">基本信息</h3>

      <div class="kb-field">
        <label class="kb-label">知识库名称 <em>*</em></label>
        <div class="kb-input-wrap">
          <input v-model="form.name" class="input kb-input" maxlength="64" placeholder="例如：员工手册" />
          <span class="kb-counter">{{ form.name.length }} / 64</span>
        </div>
      </div>

      <div class="kb-field">
        <label class="kb-label">知识库描述 <em>*</em></label>
        <div class="kb-input-wrap">
          <textarea v-model="form.desc" class="textarea kb-textarea" rows="3" maxlength="256" placeholder="例如：员工手册"></textarea>
          <span class="kb-counter">{{ form.desc.length }} / 256</span>
        </div>
      </div>

      <div class="kb-field">
        <label class="kb-label">向量模型 <em>*</em></label>
        <select v-model="selectedConfigId" class="select kb-select">
          <option v-for="opt in embeddingOptions" :key="opt.id || 'service-default'" :value="opt.id">{{ opt.label }}</option>
        </select>
        <p class="tiny kb-hint">
          当前索引模型：<b>{{ currentModelLabel }}</b
          >。
          <template v-if="embeddingChanged">
            保存后将切换为所选模型，并对全部 <b>{{ kb.paragraph_count }}</b> 个段落<b style="color: var(--orange)">重新向量化</b>（产生向量服务调用）。
          </template>
          <template v-else> 可从「模型配置」已接入的向量模型中选择；切换后保存会对全部段落重新向量化（BM25 倒排索引不受影响）。 </template>
        </p>
      </div>

      <div class="kb-field">
        <label class="kb-label">知识库类型 <em>*</em></label>
        <div class="kb-type-card">
          <span class="kb-type-icon"><UiIcon name="file-text" :size="20" /></span>
          <div>
            <b>通用知识库</b>
            <p class="tiny">通过上传文件或手动录入构建知识库</p>
          </div>
        </div>
      </div>
    </section>

    <section class="kb-form-section">
      <h3 class="kb-section-title">其他设置</h3>

      <div class="kb-field">
        <label class="kb-label">每次上传最多文件数</label>
        <div class="kb-slider-row">
          <input v-model.number="form.max_files_per_upload" class="kb-range" type="range" min="1" max="500" step="1" />
          <input v-model.number="form.max_files_per_upload" class="input kb-number" type="number" min="1" max="500" step="1" />
        </div>
        <p class="tiny kb-hint">一次多选上传的文件数量上限（1–500）；超出时管理台会在上传前拦截。</p>
      </div>

      <div class="kb-field">
        <label class="kb-label">上传的每个文档最大 (MB) <span class="kb-info" title="未单独设置时沿用服务端 MEDIANKB_MAX_UPLOAD_MB">ⓘ</span></label>
        <div class="kb-slider-row">
          <input v-model.number="form.max_file_size_mb" class="kb-range" type="range" min="1" max="500" step="1" />
          <input v-model.number="form.max_file_size_mb" class="input kb-number" type="number" min="0.1" max="1024" step="0.1" />
        </div>
        <p class="tiny kb-hint">
          单个上传文档的大小上限，后端上传接口按该值返回 413；当前生效值 {{ kb.max_file_size_mb ?? globalMaxMb }} MB
          <template v-if="kb.max_file_size_mb === null || kb.max_file_size_mb === undefined">（继承服务端默认 {{ globalMaxMb }} MB；保存后将写入本知识库）</template>。
        </p>
      </div>
    </section>

    <div class="kb-settings-foot">
      <button class="btn danger" type="button" @click="$emit('request-delete')">删除知识库</button>
      <button class="btn primary" :disabled="busy" @click="save">
        <span v-if="busy" class="spinner"></span>{{ busy ? (embeddingChanged ? '切换向量模型中…' : '保存中…') : '保存' }}
      </button>
    </div>

    <ModalDialog
      v-if="modal?.type === 'reembed-confirm'"
      title="确认切换向量模型"
      confirm-text="切换并重新向量化"
      :busy="busy"
      @close="modal = null"
      @confirm="doSave"
    >
      <p>
        将把「{{ kb.name }}」的向量模型切换为所选模型，并对全部 <b>{{ kb.paragraph_count }}</b> 个段落
        <b>重新向量化</b>（删除旧向量、按新模型重建，产生向量服务调用费用）。
      </p>
      <p class="tiny">BM25 倒排索引保持不变；过程中请勿上传新文档。切换完成后该知识库的语义 / 混合检索立即使用新模型。</p>
    </ModalDialog>
  </div>
</template>
