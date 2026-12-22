<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { api, STATUS_BADGE, STATUS_LABEL } from '../api'
import UiIcon from './UiIcon.vue'

const props = defineProps({ appId: { type: String, required: true } })

const app = ref(null)
const openingRaw = ref('')
const conversations = ref([])
const currentConvId = ref('')
const messages = ref([])
const input = ref('')
const sending = ref(false)
const loading = ref(true)
const loadingConv = ref(false)
const error = ref('')
const scrollEl = ref(null)

const opening = computed(() => {
  const name = app.value?.name || '智能体'
  const raw = openingRaw.value.replace(/\r\n/g, '\n').trim()
  if (!raw) return { greeting: `您好，我是 ${name}，您可以向我提出使用问题。`, suggestions: [] }
  const lines = raw.split('\n')
  const greeting = (lines[0] || '').trim() || `您好，我是 ${name}。`
  const suggestions = lines
    .slice(1)
    .map((line) => line.trim())
    .filter((line) => line.startsWith('- '))
    .map((line) => line.slice(2).trim())
    .filter(Boolean)
  return { greeting, suggestions }
})

const currentTitle = computed(() => {
  if (!currentConvId.value) return '新建对话'
  return conversations.value.find((c) => c.id === currentConvId.value)?.title || '新对话'
})

function scrollBottom() {
  nextTick(() => {
    const el = scrollEl.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function loadAll() {
  loading.value = true
  error.value = ''
  try {
    const [data, list] = await Promise.all([api.getApp(props.appId), api.listConversations(props.appId)])
    app.value = data
    openingRaw.value = data.settings?.opening_remarks || ''
    if (data.app_type === 'agent') {
      try {
        const wf = await api.getAgentWorkflow(props.appId)
        const base = (wf.definition?.nodes || []).find((n) => n.type === 'base')
        if (base?.data?.opening_remarks) openingRaw.value = base.data.opening_remarks
      } catch {}
    }
    conversations.value = list.items || []
    document.title = `${data.name || '智能体'} · 对话`
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
}
onMounted(loadAll)

async function reloadConversations() {
  try {
    const data = await api.listConversations(props.appId)
    conversations.value = data.items || []
  } catch {}
}

function newChat() {
  currentConvId.value = ''
  messages.value = []
  error.value = ''
}

function toMessages(records) {
  const out = []
  for (const r of records || []) {
    out.push({ role: 'user', text: r.question })
    out.push({
      role: 'ai',
      text: r.answer || '（未生成回答）',
      status: r.answer_status,
      citations: r.citations || [],
      model: r.llm_model,
      elapsed: r.elapsed_ms,
    })
  }
  return out
}

async function selectConversation(id) {
  if (loadingConv.value) return
  loadingConv.value = true
  error.value = ''
  try {
    const detail = await api.getConversation(props.appId, id)
    currentConvId.value = id
    messages.value = toMessages(detail.messages)
  } catch (err) {
    error.value = err.message
  } finally {
    loadingConv.value = false
    scrollBottom()
  }
}

async function deleteConversation(id) {
  try {
    await api.deleteConversation(props.appId, id)
    if (currentConvId.value === id) newChat()
    await reloadConversations()
  } catch (err) {
    error.value = err.message
  }
}

async function send(text) {
  const q = String(text ?? input.value).trim()
  if (!q || sending.value) return
  sending.value = true
  error.value = ''
  input.value = ''
  messages.value.push({ role: 'user', text: q })
  scrollBottom()
  try {
    if (!currentConvId.value) {
      const conv = await api.createConversation(props.appId)
      currentConvId.value = conv.id
    }
    const data = await api.agentChat(props.appId, { query: q, conversation_id: currentConvId.value })
    messages.value.push({
      role: 'ai',
      text: data.answer || '（未生成回答）',
      status: data.answer_status,
      citations: data.citations || [],
      model: data.llm_model,
      elapsed: data.elapsed_ms,
      error: data.error,
    })
    await reloadConversations()
  } catch (err) {
    messages.value.push({ role: 'ai', text: '', status: 'llm_error', citations: [], error: err.message })
  } finally {
    sending.value = false
    scrollBottom()
  }
}

function goBack() {
  if (window.opener) window.close()
  else window.location.href = '/'
}
</script>

<template>
  <div class="agent-chat-shell">
    <aside class="chat-side">
      <div class="chat-brand">
        <span class="chat-brand-ico"><UiIcon name="bot" :size="18" /></span>
        <span class="chat-brand-name" :title="app?.name">{{ app?.name || '智能体' }}</span>
      </div>
      <button class="chat-new-btn" @click="newChat"><UiIcon name="plus" :size="14" /> 新建对话</button>
      <div class="chat-history-head">
        <span>历史记录</span>
        <button
          v-if="currentConvId"
          class="chat-history-del"
          title="删除当前对话"
          @click="deleteConversation(currentConvId)"
        ><UiIcon name="trash" :size="14" /></button>
      </div>
      <div v-if="loading" class="chat-history-empty"><span class="spinner"></span> 加载中…</div>
      <div v-else-if="!conversations.length" class="chat-history-empty">暂无历史记录</div>
      <div v-else class="chat-conv-list">
        <div
          v-for="c in conversations"
          :key="c.id"
          class="chat-conv"
          :class="{ active: c.id === currentConvId }"
          role="button"
          tabindex="0"
          @click="selectConversation(c.id)"
          @keydown.enter="selectConversation(c.id)"
        >
          <UiIcon name="message" :size="14" />
          <span class="chat-conv-title" :title="c.title">{{ c.title || '新对话' }}</span>
          <button class="chat-conv-del" title="删除对话" @click.stop="deleteConversation(c.id)"><UiIcon name="trash" :size="13" /></button>
        </div>
      </div>
    </aside>

    <main class="chat-main">
      <header class="chat-head">
        <button class="icon-btn" title="关闭对话窗口" @click="goBack"><UiIcon name="arrow-left" :size="15" /></button>
        <span class="chat-head-title" :title="currentTitle">{{ currentTitle }}</span>
      </header>

      <div v-if="error" class="chat-error">{{ error }}</div>

      <section ref="scrollEl" class="chat-scroll">
        <div v-if="loading" class="chat-loading"><span class="spinner"></span> 加载对话…</div>
        <div v-else class="chat-content">
          <template v-if="!messages.length">
            <div class="chat-greeting">
              <div class="chat-avatar"><UiIcon name="bot" :size="16" /></div>
              <div class="chat-greeting-bubble">
                <div class="chat-greeting-text">{{ opening.greeting }}</div>
                <button
                  v-for="s in opening.suggestions"
                  :key="s"
                  class="chat-suggestion"
                  @click="send(s)"
                ><UiIcon name="edit" :size="12" /> {{ s }}</button>
              </div>
            </div>
          </template>
          <template v-else>
            <div v-for="(m, i) in messages" :key="i" class="chat-msg" :class="m.role">
              <div v-if="m.role === 'ai'" class="chat-avatar"><UiIcon name="bot" :size="16" /></div>
              <div class="chat-bubble" :class="m.role">
                <template v-if="m.role === 'user'">{{ m.text }}</template>
                <template v-else>
                  <div class="chat-bubble-head">
                    <span class="badge" :class="STATUS_BADGE[m.status] || ''">{{ STATUS_LABEL[m.status] || m.status }}</span>
                    <span v-if="m.model" class="tiny mono">{{ m.model }}</span>
                    <span v-if="m.elapsed" class="tiny">{{ Math.round(m.elapsed) }} ms</span>
                  </div>
                  <div v-if="m.text" class="chat-text">{{ m.text }}</div>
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
          </template>
          <div v-if="sending" class="chat-msg ai">
            <div class="chat-avatar"><UiIcon name="bot" :size="16" /></div>
            <div class="chat-bubble ai"><span class="spinner"></span> 正在生成…</div>
          </div>
        </div>
      </section>

      <footer class="chat-composer-wrap">
        <div class="chat-composer">
          <textarea
            v-model="input"
            class="textarea chat-input"
            rows="2"
            placeholder="请输入问题"
            @keydown.enter.exact.prevent="send()"
          ></textarea>
          <button
            class="btn primary chat-send-btn"
            :disabled="sending || !input.trim()"
            title="发送"
            @click="send()"
          >
            <span v-if="sending" class="spinner"></span><UiIcon v-else name="send" :size="16" />
          </button>
        </div>
      </footer>
    </main>
  </div>
</template>

<style scoped>
.agent-chat-shell { height: 100vh; display: flex; overflow: hidden; }
.chat-side {
  width: 270px; flex: none; display: flex; flex-direction: column; gap: 8px;
  padding: 16px 14px; background: var(--panel-bg); border-right: 1px solid var(--hair-2);
}
.chat-brand { display: flex; align-items: center; gap: 9px; padding: 2px 2px 8px; }
.chat-brand-ico {
  width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center;
  background: var(--accent-soft); color: var(--accent); flex: none;
}
.chat-brand-name { font-weight: 650; font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-new-btn {
  display: flex; align-items: center; justify-content: center; gap: 6px; width: 100%; height: 38px;
  border-radius: 10px; border: 1px solid rgba(10,132,255,.35); background: var(--accent-soft);
  color: var(--accent); font-weight: 600; font-size: 13px;
}
.chat-new-btn:hover { background: rgba(10,132,255,.18); }
.chat-history-head {
  display: flex; align-items: center; justify-content: space-between; margin-top: 8px;
  padding: 0 4px; font-size: 12px; color: var(--ink-2);
}
.chat-history-del { border: 0; background: transparent; color: var(--ink-3); cursor: pointer; padding: 3px; border-radius: 6px; display: grid; place-items: center; }
.chat-history-del:hover { color: var(--red); background: var(--glass-2); }
.chat-history-empty { padding: 14px 4px; font-size: 12px; color: var(--ink-3); text-align: center; display: flex; align-items: center; justify-content: center; gap: 6px; }
.chat-conv-list { flex: 1 1 auto; min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: 3px; }
.chat-conv {
  display: flex; align-items: center; gap: 8px; padding: 8px 8px; border-radius: 9px; cursor: pointer;
  color: var(--ink); font-size: 12.5px; border: 1px solid transparent;
}
.chat-conv:hover { background: var(--glass-2); }
.chat-conv.active { background: var(--accent-soft); border-color: rgba(10,132,255,.3); color: var(--accent); }
.chat-conv-title { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-conv-del { border: 0; background: transparent; color: var(--ink-3); opacity: 0; cursor: pointer; padding: 2px; border-radius: 6px; display: grid; place-items: center; }
.chat-conv:hover .chat-conv-del, .chat-conv.active .chat-conv-del { opacity: 1; }
.chat-conv-del:hover { color: var(--red); background: var(--glass-2); }

.chat-main { flex: 1 1 auto; min-width: 0; min-height: 0; display: flex; flex-direction: column; }
.chat-head { height: 54px; flex: none; display: flex; align-items: center; gap: 10px; padding: 0 22px; border-bottom: 1px solid var(--hair-2); }
.chat-head-title { font-size: 15px; font-weight: 650; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-error { margin: 10px 22px 0; padding: 8px 12px; border-radius: 10px; background: rgba(255,69,58,.1); color: var(--red); font-size: 12.5px; border: 1px solid rgba(255,69,58,.3); }
.chat-scroll { flex: 1 1 auto; min-height: 0; overflow: auto; padding: 24px 20px 10px; display: block; }
.chat-loading { display: flex; align-items: center; justify-content: center; gap: 8px; color: var(--ink-2); padding: 40px 0; font-size: 13px; }
.chat-content { max-width: 860px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; }

.chat-greeting { display: flex; align-items: flex-start; gap: 10px; }
.chat-avatar {
  width: 28px; height: 28px; border-radius: 50%; background: var(--accent-soft); color: var(--accent);
  display: grid; place-items: center; flex: none; margin-top: 2px;
}
.chat-greeting-bubble {
  flex: 1 1 auto; min-width: 0; border: 1px solid var(--hair-2); border-radius: 14px;
  background: var(--card-bg); padding: 14px 16px; box-shadow: var(--sh-1);
}
.chat-greeting-text { font-size: 13.5px; line-height: 1.6; margin-bottom: 4px; }
.chat-suggestion {
  display: flex; align-items: center; gap: 8px; width: 100%; text-align: left;
  border: 1px solid transparent; background: var(--glass-2); border-radius: 9px;
  padding: 10px 12px; margin-top: 8px; color: var(--ink); font-size: 13px;
}
.chat-suggestion:hover { border-color: var(--accent-2); background: var(--glass); }

.chat-msg { display: flex; gap: 10px; align-items: flex-start; }
.chat-msg.user { justify-content: flex-end; }
.chat-bubble {
  max-width: 84%; border-radius: 14px; padding: 10px 14px; font-size: 13px; line-height: 1.65;
  border: 1px solid var(--hair-2); background: var(--card-bg); box-shadow: var(--sh-1);
}
.chat-bubble.user {
  background: var(--accent); color: #fff; border-color: transparent;
  border-bottom-right-radius: 6px; white-space: pre-wrap; word-break: break-word;
}
.chat-bubble.ai { border-bottom-left-radius: 6px; }
.chat-bubble-head { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; flex-wrap: wrap; }
.chat-text { white-space: pre-wrap; word-break: break-word; }

.chat-composer-wrap { flex: none; padding: 8px 20px 18px; }
.chat-composer {
  max-width: 860px; margin: 0 auto; display: flex; align-items: flex-end; gap: 10px;
  border: 1px solid var(--hair); background: var(--card-bg); border-radius: 16px; padding: 10px 12px;
  box-shadow: var(--sh-1), inset 0 1px 0 var(--specular);
}
.chat-composer textarea.chat-input {
  flex: 1 1 auto; min-height: 46px; max-height: 160px; border: 0; background: transparent;
  box-shadow: none; resize: none; outline: none; color: var(--ink); font-size: 13.5px;
  line-height: 1.6; padding: 2px 4px;
}
.chat-send-btn { width: 36px; height: 36px; flex: none; display: grid; place-items: center; padding: 0; border-radius: 50%; }

@media (max-width: 760px) {
  .chat-side { width: 200px; }
  .chat-scroll { padding: 16px 12px 8px; }
}
</style>
