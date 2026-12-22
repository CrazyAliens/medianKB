<script setup>
import { computed, onMounted, ref } from 'vue'
import { api } from '../api'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  agent: { type: Object, required: true },
})
const emit = defineEmits(['close', 'toast'])

const access = ref(null)
const loading = ref(true)
const busy = ref(false)

const origin = typeof window !== 'undefined' ? window.location.origin : ''
const fullUrl = computed(() => {
  const url = access.value?.endpoint_url || ''
  return /^https?:\/\//.test(url) ? url : `${origin}${url}`
})
const curlExample = computed(() => {
  const key = access.value?.api_key || '<API Key>'
  return [
    `curl -X POST "${fullUrl.value}" \\`,
    `  -H "Authorization: Bearer ${key}" \\`,
    '  -H "Content-Type: application/json" \\',
    "  -d '{\"query\": \"你好\"}'",
  ].join('\n')
})

async function load() {
  loading.value = true
  try {
    access.value = await api.getAgentApiAccess(props.agent.id)
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function generateKey() {
  busy.value = true
  try {
    access.value = await api.rotateAgentApiKey(props.agent.id)
    emit('toast', { kind: 'ok', message: '已生成新的 API Key' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function revokeKey() {
  busy.value = true
  try {
    access.value = await api.revokeAgentApiKey(props.agent.id)
    emit('toast', { kind: 'ok', message: 'API Key 已撤销' })
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    busy.value = false
  }
}

async function copy(text, label) {
  try {
    await navigator.clipboard.writeText(text)
    emit('toast', { kind: 'ok', message: `${label}已复制` })
  } catch {
    emit('toast', { kind: 'err', message: '复制失败，请手动选择文本复制' })
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="modal-mask" @click.self="emit('close')">
      <div class="modal-card api-dialog" role="dialog" aria-modal="true" aria-label="API 访问">
        <div class="modal-head">
          <span class="modal-title">API 访问</span>
          <button class="icon-btn" title="关闭" @click="emit('close')"><UiIcon name="close" :size="15" /></button>
        </div>

        <div class="modal-body api-body">
          <div v-if="loading" class="api-loading"><span class="spinner"></span> 加载中…</div>

          <template v-else-if="access">
            <div class="api-status">
              <span class="badge" :class="access.published ? 'green' : 'orange'">{{ access.published ? '已发布' : '未发布' }}</span>
              <span v-if="!access.published" class="api-warn">智能体尚未发布：请先在编辑器顶栏点击「发布」，外部应用才能调用此 API。</span>
            </div>

            <div class="api-block">
              <div class="api-label">API 地址</div>
              <div class="api-field">
                <code class="api-url">{{ fullUrl }}</code>
                <button class="btn small" @click="copy(fullUrl, 'API 地址')">复制</button>
              </div>
            </div>

            <div class="api-block">
              <div class="api-label">API Key</div>
              <template v-if="access.has_key">
                <div class="api-field">
                  <code class="api-key">{{ access.api_key }}</code>
                  <button class="btn small" @click="copy(access.api_key, 'API Key')">复制</button>
                  <button class="btn small" :disabled="busy" @click="generateKey">重新生成</button>
                  <button class="btn small danger" :disabled="busy" @click="revokeKey">撤销</button>
                </div>
                <p class="api-hint">重新生成后旧 Key 立即失效。请妥善保管，不要暴露给无关应用。</p>
              </template>
              <template v-else>
                <p class="api-hint">还没有 API Key，外部应用暂时无法调用。</p>
                <button class="btn primary" :disabled="busy" @click="generateKey">生成 API Key</button>
              </template>
            </div>

            <div class="api-block">
              <div class="api-label">请求方式</div>
              <p class="api-hint">
                <b>POST</b>，JSON 请求体 <code>{"query": "你的问题"}</code>；请求头携带
                <code>Authorization: Bearer &lt;API Key&gt;</code> 或 <code>X-API-Key</code>。
              </p>
              <p class="api-hint">响应返回 <code>answer</code>（回答）、<code>citations</code>（引用）、<code>answer_status</code> 等字段。</p>
            </div>

            <div class="api-block">
              <div class="api-label">调用示例</div>
              <pre class="api-code">{{ curlExample }}</pre>
              <button class="btn small" @click="copy(curlExample, '调用示例')">复制示例</button>
            </div>
          </template>
        </div>

        <div class="modal-foot">
          <button class="btn" @click="emit('close')">关闭</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.api-dialog { width: min(720px, 100%); }
.api-body { display: flex; flex-direction: column; gap: 14px; }
.api-loading { display: flex; align-items: center; gap: 8px; color: var(--ink-2); padding: 16px 0; }
.api-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.api-warn { font-size: 12.5px; color: var(--orange); }
.api-block { display: flex; flex-direction: column; gap: 6px; }
.api-label { font-size: 12.5px; font-weight: 650; color: var(--ink); }
.api-field { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.api-url, .api-key {
  flex: 1 1 auto; min-width: 0; padding: 7px 10px; border-radius: 8px; background: var(--glass);
  border: 1px solid var(--hair-2); color: var(--ink); word-break: break-all; font-size: 12px;
}
.api-hint { margin: 0; font-size: 12.5px; color: var(--ink-2); line-height: 1.6; }
.api-code {
  margin: 0; padding: 10px 12px; border-radius: 10px; background: var(--glass);
  border: 1px solid var(--hair-2); font: 12px/1.55 var(--mono); color: var(--ink);
  white-space: pre-wrap; word-break: break-all; overflow-x: auto;
}
</style>
