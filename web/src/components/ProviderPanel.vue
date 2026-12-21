<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import ModalDialog from './ModalDialog.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({ items: { type: Array, default: () => [] } })
const emit = defineEmits(['toast', 'refresh'])

const filter = ref('')
const kinds = ref('all')
const credentials = ref([])
const modal = ref(null)
const busy = ref(false)
const apiKey = ref('')

const filtered = computed(() => props.items.filter((p) => {
  const q = filter.value.trim().toLowerCase()
  const matchQ = !q || [p.provider, p.name, p.default_model, p.default_base_url]
    .some((v) => String(v || '').toLowerCase().includes(q))
  const matchK = kinds.value === 'all' || p.kind === kinds.value
  return matchQ && matchK
}))

function credentialFor(provider) {
  return credentials.value.find((c) => c.provider === provider)
}

async function load() {
  try {
    const data = await api.credentials()
    credentials.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}
onMounted(load)

function openSet(provider) {
  apiKey.value = ''
  modal.value = { type: 'set', provider }
}
function openRemove(provider) {
  modal.value = { type: 'remove', provider }
}

async function confirm() {
  busy.value = true
  try {
    if (modal.value.type === 'set') {
      await api.setCredential(modal.value.provider, apiKey.value)
      emit('toast', { kind: 'ok', message: '密钥已加密保存到后端数据库' })
    } else {
      await api.deleteCredential(modal.value.provider)
      emit('toast', { kind: 'ok', message: '已删除该厂商的密钥' })
    }
    modal.value = null
    apiKey.value = ''
    await load()
    emit('refresh')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="panel-body">
    <div class="toolbar">
      <input v-model="filter" class="input grow" placeholder="搜索厂商 / 模型 / 地址…" />
      <select v-model="kinds" class="select" style="width: 130px">
        <option value="all">全部类型</option>
        <option value="cloud">云端</option>
        <option value="self-hosted">自托管</option>
        <option value="local">本地</option>
        <option value="custom">自定义</option>
        <option value="builtin">内置</option>
      </select>
      <span class="tiny">共 {{ items.length }} 项 · 已保存 {{ credentials.length }} 个密钥 · 明文不会下发到前端</span>
    </div>

    <div v-if="!filtered.length" class="empty-state"><span class="empty-ico">∅</span><b>没有匹配的厂商</b></div>
    <div class="provider-grid">
      <div v-for="p in filtered" :key="p.provider" class="provider-card glass-card">
        <div class="provider-head">
          <span class="provider-name">{{ p.name }}</span>
          <span class="provider-id">{{ p.provider }}</span>
          <span class="badge" style="margin-left: auto">{{ p.kind }}</span>
        </div>
        <div class="provider-tags">
          <span class="badge blue">chat · {{ p.chat_style }}</span>
          <span class="badge violet">embed · {{ p.embed_style }}</span>
          <span v-if="p.chat_style === 'openai'" class="badge green">OpenAI 兼容</span>
        </div>
        <div v-if="p.default_base_url" class="provider-url">{{ p.default_base_url }}</div>
        <div v-else class="provider-url">需显式设置 base_url</div>
        <div class="key-line">
          <span>密钥环境变量</span>
          <code v-if="p.api_key_env">{{ p.api_key_env }}</code>
          <code v-else>无需密钥</code>
          <span v-if="p.api_key_env" class="badge" :class="p.api_key_set ? 'green' : 'orange'">
            {{ p.api_key_set ? '已设置' : '未设置' }}
          </span>
        </div>
        <div v-if="credentialFor(p.provider)" class="key-line">
          <span>库中已保存</span>
          <code>{{ credentialFor(p.provider).hint }}</code>
          <span class="tiny">加密存储</span>
        </div>
        <div class="provider-models">
          <span v-for="m in p.models.slice(0, 4)" :key="m" class="model-tag">{{ m }}</span>
          <span v-for="m in p.embedding_models.slice(0, 2)" :key="'e' + m" class="model-tag"><UiIcon name="database" :size="12" /> {{ m }}</span>
        </div>
        <div v-if="p.notes" class="provider-note">{{ p.notes }}</div>
        <div v-if="p.api_key_env" class="provider-actions">
          <button class="btn small primary" @click="openSet(p.provider)">
            {{ credentialFor(p.provider) ? '更换密钥' : '设置密钥' }}
          </button>
          <button v-if="credentialFor(p.provider)" class="btn small danger" @click="openRemove(p.provider)">删除</button>
        </div>
      </div>
    </div>

    <ModalDialog
      v-if="modal?.type === 'set'"
      title="设置 API 密钥"
      confirm-text="加密保存"
      :busy="busy"
      @close="modal = null"
      @confirm="confirm"
    >
      <p class="tiny" style="margin-bottom: 12px">
        厂商 <code>{{ modal.provider }}</code> · 环境变量 <code>{{ items.find(p => p.provider === modal.provider)?.api_key_env }}</code>
      </p>
      <div class="field">
        <span class="field-label">API Key（保存后只返回脱敏提示，明文不会下发到浏览器）</span>
        <input v-model="apiKey" class="input" type="password" autocomplete="off" placeholder="粘贴密钥…" @keydown.enter.prevent="confirm" />
      </div>
      <p class="tiny">密钥写入后端 SQLite，使用本地随机密钥加密；集中保存在环境变量之外的密钥也可随时删除。</p>
    </ModalDialog>

    <ModalDialog
      v-else-if="modal?.type === 'remove'"
      title="删除已保存的密钥"
      confirm-text="确认删除"
      :busy="busy"
      @close="modal = null"
      @confirm="confirm"
    >
      <p>确定删除「{{ modal.provider }}」在数据库中保存的密钥吗？删除后仍可使用服务端环境变量中的值。</p>
    </ModalDialog>
  </div>
</template>
