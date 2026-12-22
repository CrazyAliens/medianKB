<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import ModalDialog from './ModalDialog.vue'
import ProviderIcon from './ProviderIcon.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  providers: { type: Array, default: () => [] },
  meta: { type: Object, default: null },
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['toast', 'changed'])
function canModel(key) {
  return props.permissions.includes('*') || props.permissions.includes(key)
}

const CATEGORY_ICONS = {
  llm: 'message', embedding: 'calculator', rerank: 'arrows-up-down', asr: 'mic', tts: 'volume',
  vision: 'eye', image_generation: 'palette', image_to_video: 'clapper', text_to_video: 'film',
}
const RUNTIME = new Set(['llm', 'embedding'])

const categories = ref([])
const configs = ref([])
const loading = ref(true)
const activeCategory = ref('all')
const menuOpen = ref(false)
const categoryMenuOpen = ref(false)
const search = ref('')
const modal = ref(null)
const busy = ref(false)
const form = ref(defaultForm())

function defaultForm() {
  return {
    name: '', category: 'llm', provider: '', model_name: '', api_url: '',
    api_key: '', clear_api_key: false, enabled: true, is_default: false, api_key_set: false,
  }
}

const allTabs = computed(() => [{ key: 'all', label: '全部模型' }, ...categories.value])

function categoryLabel(key) {
  if (key === 'all') return '全部模型'
  return categories.value.find((c) => c.key === key)?.label || key
}

function countOf(key) {
  if (key === 'all') return configs.value.length
  return configs.value.filter((c) => c.category === key).length
}

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return configs.value.filter((row) => {
    const matchCat = activeCategory.value === 'all' || row.category === activeCategory.value
    const matchQ = !q || [row.name, row.model_name, row.provider, row.provider_name, row.api_url]
      .some((v) => String(v || '').toLowerCase().includes(q))
    return matchCat && matchQ
  })
})

const providerOptions = computed(() => {
  if (!props.providers.length) return []
  const cat = form.value.category
  if (cat === 'llm') return props.providers.filter((p) => p.chat_style !== 'none')
  if (cat === 'embedding') return props.providers.filter((p) => p.embed_style !== 'none')
  return props.providers.filter((p) => p.kind !== 'builtin')
})

const currentTemplate = computed(() =>
  props.providers.find((p) => p.provider === form.value.provider) || null,
)

const modelSuggestions = computed(() => {
  const p = currentTemplate.value
  if (!p) return []
  const pool = form.value.category === 'embedding'
    ? [...(p.embedding_models || []), p.default_embedding_model]
    : [...(p.models || []), p.default_model]
  return [...new Set(pool.filter(Boolean))]
})

function applyProviderDefaults(provider) {
  const p = props.providers.find((x) => x.provider === provider)
  if (!p) return
  form.value.api_url = p.default_base_url || ''
  if (form.value.category === 'embedding') {
    form.value.model_name = p.default_embedding_model || ''
  } else {
    form.value.model_name = p.default_model || ''
  }
}

function onProviderChange() {
  applyProviderDefaults(form.value.provider)
}

function selectProvider(provider) {
  form.value.provider = provider
  applyProviderDefaults(provider)
}

function providerLabel(p) {
  if (!p) return ''
  return p.provider === 'custom' ? '自定义（OpenAI 兼容）' : p.name
}

function onCategoryChange() {
  const options = providerOptions.value
  if (!options.some((p) => p.provider === form.value.provider)) {
    form.value.provider = options[0]?.provider || ''
    applyProviderDefaults(form.value.provider)
  }
}

async function load() {
  loading.value = true
  try {
    const [cats, list] = await Promise.all([api.modelCategories(), api.modelConfigs()])
    categories.value = cats.items || []
    configs.value = list.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  load()
  document.addEventListener('click', closeMenu)
})
onBeforeUnmount(() => document.removeEventListener('click', closeMenu))
watch(() => props.providers, () => {
  if (modal.value?.type === 'edit' && !form.value.provider && providerOptions.value.length) {
    form.value.provider = providerOptions.value[0].provider
    applyProviderDefaults(form.value.provider)
  }
}, { deep: true })

function selectCategory(key) {
  activeCategory.value = key
  menuOpen.value = false
}
function closeMenu() { menuOpen.value = false; categoryMenuOpen.value = false }

function pickCategory(key) {
  form.value.category = key
  categoryMenuOpen.value = false
  onCategoryChange()
}

function openCreate() {
  categoryMenuOpen.value = false
  form.value = defaultForm()
  form.value.category = activeCategory.value !== 'all' ? activeCategory.value : 'llm'
  form.value.provider = providerOptions.value[0]?.provider || ''
  applyProviderDefaults(form.value.provider)
  modal.value = { type: 'edit', id: null }
}

function openEdit(row) {
  categoryMenuOpen.value = false
  form.value = {
    name: row.name,
    category: row.category,
    provider: row.provider,
    model_name: row.model_name,
    api_url: row.api_url,
    api_key: '',
    clear_api_key: false,
    enabled: row.enabled,
    is_default: row.is_default,
    api_key_set: row.api_key_set,
  }
  modal.value = { type: 'edit', id: row.id }
}

async function save() {
  busy.value = true
  try {
    const cat = form.value.category
    const payload = {
      name: form.value.name.trim(),
      category: cat,
      provider: form.value.provider,
      model_name: form.value.model_name.trim(),
      api_url: form.value.api_url.trim(),
      enabled: form.value.enabled,
      is_default: form.value.is_default,
    }
    if (modal.value.id) {
      if (form.value.api_key.trim()) payload.api_key = form.value.api_key.trim()
      if (form.value.clear_api_key) payload.clear_api_key = true
      await api.updateModelConfig(modal.value.id, payload)
      emit('toast', { kind: 'ok', message: '模型配置已更新' })
    } else {
      payload.api_key = form.value.api_key.trim() || null
      await api.createModelConfig(payload)
      emit('toast', { kind: 'ok', message: '模型配置已保存（API Key 已加密入库）' })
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

async function setCurrent(row) {
  if (busy.value) return
  busy.value = true
  try {
    await api.updateModelConfig(row.id, { is_default: true, enabled: true })
    emit('toast', { kind: 'ok', message: `已将「${row.name}」设为当前使用` })
    await load()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function toggleEnabled(row) {
  if (busy.value) return
  busy.value = true
  try {
    await api.updateModelConfig(row.id, { enabled: !row.enabled })
    await load()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function confirmDelete() {
  busy.value = true
  try {
    await api.deleteModelConfig(modal.value.row.id)
    emit('toast', { kind: 'ok', message: '模型配置已删除' })
    modal.value = null
    await load()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="panel-body model-page">
    <div class="studio-head">
      <div>
        <h2 class="studio-title">模型配置</h2>
        <p class="tiny" style="margin: 2px 0 0">
          按模型类型分别配置厂商、模型名称、API URL 与 API Key；大语言模型 / 向量模型的「当前使用」会直接驱动对话与检索。
        </p>
      </div>
      <button v-if="canModel('models.create')" class="btn primary" @click="openCreate">＋ 添加模型</button>
    </div>

    <div class="studio-toolbar">
      <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap">
        <div class="model-filter" @click.stop>
          <button class="model-filter-btn" :class="{ open: menuOpen }" @click="menuOpen = !menuOpen">
            <span>{{ categoryLabel(activeCategory) }}</span>
            <span class="caret"><UiIcon name="chevron-down" :size="14" /></span>
          </button>
          <div v-if="menuOpen" class="model-menu" role="menu">
            <button
              v-for="tab in allTabs"
              :key="tab.key"
              class="model-menu-item"
              :class="{ active: activeCategory === tab.key }"
              role="menuitem"
              @click="selectCategory(tab.key)"
            >
              <span>{{ tab.label }}</span>
              <span class="menu-right">
                <span v-if="tab.key !== 'all'" class="menu-count">{{ countOf(tab.key) }}</span>
                <span v-if="activeCategory === tab.key" class="check"><UiIcon name="check" :size="12" /></span>
              </span>
            </button>
          </div>
        </div>
        <span class="tiny">共 {{ configs.length }} 个模型配置 · API Key 仅显示脱敏提示</span>
      </div>
      <div class="studio-tools-right">
        <input v-model="search" class="input" style="width: 210px" placeholder="搜索模型 / 厂商 / URL…" />
      </div>
    </div>

    <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载模型配置…</div>
    <div v-else-if="!configs.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="puzzle" :size="28" /></span>
      <b>还没有模型配置</b>
      <span>点击右上角「添加模型」，先选择模型类型，再填写厂商、模型名称、API URL 与 API Key。</span>
    </div>
    <div v-else-if="!filtered.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="search" :size="28" /></span><b>没有匹配的模型配置</b>
      <span>切换模型类型或换个搜索关键词试试。</span>
    </div>

    <div v-else class="model-grid">
      <article v-for="row in filtered" :key="row.id" class="model-card glass-card">
        <div class="app-card-top">
          <ProviderIcon :provider="row.provider" :size="38" />
          <div class="app-card-titles">
            <div class="app-card-name" :title="row.name">{{ row.name }}</div>
            <div class="app-card-type"><UiIcon :name="CATEGORY_ICONS[row.category] || 'puzzle'" :size="13" /> {{ row.category_label }} · {{ row.provider_name }}</div>
          </div>
          <span v-if="row.is_active" class="badge green" style="margin-left: auto">当前使用</span>
          <span v-else-if="!row.enabled" class="badge orange" style="margin-left: auto">已停用</span>
          <span v-else-if="row.is_default && row.runtime" class="badge blue" style="margin-left: auto">默认</span>
        </div>

        <div class="model-id-line">
          <span class="model-id-tag">{{ row.model_name }}</span>
          <span class="tiny mono">{{ row.provider }}</span>
        </div>

        <div class="key-line">
          <span>API URL</span>
          <code class="model-url" :title="row.api_url">{{ row.api_url || '内置，无需 URL' }}</code>
        </div>
        <div class="key-line">
          <span>API Key</span>
          <code v-if="row.api_key_set">{{ row.api_key_hint }}</code>
          <code v-else>未设置</code>
          <span class="badge" :class="row.api_key_set ? 'green' : 'orange'">{{ row.api_key_set ? '已保存' : '未设置' }}</span>
        </div>
        <div v-if="!row.runtime" class="provider-note">该类型仅登记配置，调用能力将在后续版本接入。</div>

        <div v-if="canModel('models.edit') || canModel('models.delete')" class="provider-actions">
          <button v-if="canModel('models.edit') && row.runtime && row.enabled && !row.is_active" class="btn small primary" @click="setCurrent(row)">设为当前</button>
          <button v-if="canModel('models.edit')" class="btn small" @click="toggleEnabled(row)">{{ row.enabled ? '停用' : '启用' }}</button>
          <button v-if="canModel('models.edit')" class="btn small" @click="openEdit(row)">编辑</button>
          <button v-if="canModel('models.delete')" class="btn small danger" @click="modal = { type: 'delete', row }">删除</button>
        </div>
      </article>
    </div>

    <ModalDialog
      v-if="modal?.type === 'edit'"
      :title="modal.id ? '编辑模型配置' : '添加模型'"
      :confirm-text="modal.id ? '保存' : '添加'"
      :busy="busy"
      @close="modal = null"
      @confirm="save"
    >
      <div class="field">
        <span class="field-label">模型类型</span>
        <div class="model-filter category-picker" @click.stop>
          <button type="button" class="model-filter-btn category-picker-btn" :class="{ open: categoryMenuOpen }" @click="categoryMenuOpen = !categoryMenuOpen">
            <span class="category-picker-label"><UiIcon :name="CATEGORY_ICONS[form.category] || 'puzzle'" :size="15" /> {{ categories.find((c) => c.key === form.category)?.label || form.category }}</span>
            <UiIcon name="chevron-down" :size="14" />
          </button>
          <div v-if="categoryMenuOpen" class="model-menu category-menu" role="listbox">
            <button
              v-for="c in categories"
              :key="c.key"
              type="button"
              class="model-menu-item category-menu-item"
              :class="{ active: form.category === c.key }"
              role="option"
              :aria-selected="form.category === c.key"
              @click="pickCategory(c.key)"
            >
              <UiIcon :name="CATEGORY_ICONS[c.key] || 'puzzle'" :size="15" />
              <span>{{ c.label }}</span>
              <UiIcon v-if="form.category === c.key" name="check" :size="14" class="category-menu-check" />
            </button>
          </div>
        </div>
        <p v-if="RUNTIME.has(form.category)" class="tiny" style="margin-top: 4px">该类型会参与实际调用：设为当前使用后立即对问答 / 检索生效，无需重启。</p>
        <p v-else class="tiny" style="margin-top: 4px">该类型目前仅保存配置（重排 / 语音 / 视觉 / 图像 / 视频调用能力后续接入）。</p>
      </div>

      <div class="field">
        <span class="field-label">厂商模板</span>
        <div v-if="!providerOptions.length" class="tiny">加载厂商模板中…</div>
        <div v-else class="provider-picker" role="radiogroup" aria-label="厂商模板">
          <button
            v-for="p in providerOptions"
            :key="p.provider"
            type="button"
            class="provider-opt"
            :class="{ on: form.provider === p.provider }"
            role="radio"
            :aria-checked="form.provider === p.provider"
            :title="`${p.name}（${p.provider}）`"
            @click="selectProvider(p.provider)"
          >
            <ProviderIcon :provider="p.provider" :size="26" />
            <span class="provider-opt-name">{{ providerLabel(p) }}</span>
            <span v-if="form.provider === p.provider" class="provider-opt-check"><UiIcon name="check" :size="13" /></span>
          </button>
        </div>
        <p v-if="currentTemplate?.notes" class="tiny" style="margin-top: 6px">{{ currentTemplate.notes }}</p>
      </div>

      <div class="field">
        <span class="field-label">模型名称</span>
        <input v-model="form.model_name" class="input" list="mc-model-options" placeholder="例如 deepseek-chat / BAAI/bge-m3" />
        <datalist id="mc-model-options">
          <option v-for="m in modelSuggestions" :key="m" :value="m" />
        </datalist>
      </div>

      <div class="field">
        <span class="field-label">API URL</span>
        <input v-model="form.api_url" class="input mono" placeholder="https://api.deepseek.com 或 http://127.0.0.1:8000/v1" />
        <p class="tiny" style="margin-top: 4px">切换厂商会自动填入默认地址，可手动改成自建 / 代理地址。内置 hash 向量后端留空即可。</p>
      </div>

      <div class="field">
        <span class="field-label">API Key</span>
        <input
          v-model="form.api_key"
          class="input"
          type="password"
          autocomplete="new-password"
          :placeholder="modal.id ? (form.api_key_set ? '留空表示保持现有密钥不变' : '当前未设置，填写即可保存') : '粘贴密钥；本地 / 自建模型可留空'"
        />
        <label v-if="modal.id && form.api_key_set" class="check" style="margin-top: 5px">
          <input v-model="form.clear_api_key" type="checkbox" /> 清除已保存的 API Key
        </label>
      </div>

      <div class="field">
        <span class="field-label">显示名称（可选）</span>
        <input v-model="form.name" class="input" placeholder="留空自动使用：厂商 · 模型名" />
      </div>

      <div class="field" style="flex-direction: row; align-items: center; gap: 16px">
        <label class="check"><input v-model="form.enabled" type="checkbox" /> 启用</label>
        <label class="check"><input v-model="form.is_default" type="checkbox" /> 设为当前使用</label>
      </div>
      <p class="tiny">Key 加密保存在后端数据库，保存后只回传脱敏提示；未勾选「设为当前使用」时，该类型下首个启用的配置会自动成为默认。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'delete'"
      title="删除模型配置"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirmDelete"
    >
      <p>确定删除「{{ modal.row?.name }}」的模型配置吗？其加密保存的 API Key 会一并删除，不影响其他模型配置。</p>
    </ModalDialog>
  </div>
</template>
