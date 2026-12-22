<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../api'
import { embedderLabel } from '../modelLabel'
import UiIcon from './UiIcon.vue'
import { formatLocalDateTime } from '../time'

const props = defineProps({
  meta: { type: Object, default: null },
  kbs: { type: Array, default: () => [] },
})

const emit = defineEmits(['navigate', 'toast'])

const apps = ref([])
const tools = ref([])
const recent = ref([])
const loading = ref(false)

const quickLinks = [
  { tab: 'studio', icon: 'bot', title: '智能体', desc: '创建、调试并发布对话智能体', tone: 'blue' },
  { tab: 'knowledge', icon: 'book-open', title: '知识库', desc: '管理文档、分段与向量检索', tone: 'violet' },
  { tab: 'models', icon: 'settings', title: '模型配置', desc: '接入 LLM 与向量模型厂商', tone: 'teal' },
  { tab: 'tools', icon: 'toolbox', title: '工具', desc: '登记工具、工作流与 MCP', tone: 'orange' },
  { tab: 'records', icon: 'clock', title: '记录', desc: '追溯每一次问答与审计日志', tone: 'green' },
]

async function load() {
  loading.value = true
  try {
    const [a, t, r] = await Promise.allSettled([
      api.apps(),
      api.tools(),
      api.chatRecords(5),
    ])
    if (a.status === 'fulfilled') apps.value = a.value.items || []
    if (t.status === 'fulfilled') tools.value = t.value.items || []
    if (r.status === 'fulfilled') recent.value = r.value.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
onMounted(load)

function go(tab) {
  emit('navigate', tab)
}
</script>

<template>
  <div class="panel-body home-body">
    <!-- hero -->
    <section class="hero">
      <div class="hero-glow"></div>
      <div class="hero-copy">
        <h1 class="hero-title">工作室</h1>
        <p class="hero-sub">把知识变成可检索、可问答的能力。从这里快速进入智能体、知识库与模型配置。</p>
        <div class="hero-actions">
          <button class="btn primary" @click="go('studio')"><UiIcon name="bot" :size="16" /> 进入智能体</button>
          <button class="btn" @click="go('knowledge')"><UiIcon name="book-open" :size="16" /> 管理知识库</button>
        </div>
      </div>
      <div class="hero-badge">
        <span class="dot ok"></span>
        <span>v{{ meta?.version || '—' }}</span>
      </div>
    </section>

    <!-- stats -->
    <section class="stat-grid">
      <div class="stat-card">
        <span class="stat-ico blue"><UiIcon name="database" :size="20" /></span>
        <div class="stat-num">{{ meta?.stats?.knowledge ?? 0 }}</div>
        <div class="stat-label">知识库</div>
      </div>
      <div class="stat-card">
        <span class="stat-ico violet"><UiIcon name="file-text" :size="20" /></span>
        <div class="stat-num">{{ meta?.stats?.documents ?? 0 }}</div>
        <div class="stat-label">文档</div>
      </div>
      <div class="stat-card">
        <span class="stat-ico teal"><UiIcon name="list" :size="20" /></span>
        <div class="stat-num">{{ meta?.stats?.paragraphs ?? 0 }}</div>
        <div class="stat-label">段落</div>
      </div>
      <div class="stat-card">
        <span class="stat-ico orange"><UiIcon name="bot" :size="20" /></span>
        <div class="stat-num">{{ apps.length }}</div>
        <div class="stat-label">智能体</div>
      </div>
      <div class="stat-card">
        <span class="stat-ico green"><UiIcon name="toolbox" :size="20" /></span>
        <div class="stat-num">{{ tools.length }}</div>
        <div class="stat-label">工具</div>
      </div>
    </section>

    <!-- main grid -->
    <section class="home-grid">
      <div class="home-col">
        <div class="card">
          <div class="card-head"><span class="panel-title">快速开始</span><span class="tiny">点击卡片进入对应模块</span></div>
          <div class="quick-grid">
            <button v-for="q in quickLinks" :key="q.tab" class="quick-card" @click="go(q.tab)">
              <span class="quick-ico" :class="q.tone"><UiIcon :name="q.icon" :size="20" /></span>
              <span class="quick-body">
                <b>{{ q.title }}</b>
                <span>{{ q.desc }}</span>
              </span>
              <UiIcon name="arrow-right" :size="15" class="quick-arrow" />
            </button>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><span class="panel-title">最近问答</span><button class="btn small" @click="go('records')"><UiIcon name="arrow-right" :size="13" /> 全部记录</button></div>
          <div v-if="!recent.length" class="mini-empty"><UiIcon name="clock" :size="22" /><span>还没有问答记录</span></div>
          <div v-else class="recent-list">
            <div v-for="r in recent" :key="r.id" class="recent-row">
              <span class="recent-ico"><UiIcon name="message" :size="15" /></span>
              <span class="recent-q" :title="r.question">{{ r.question }}</span>
              <span class="recent-time tiny">{{ formatLocalDateTime(r.create_time) }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="home-col">
        <div class="card">
          <div class="card-head"><span class="panel-title">运行状态</span></div>
          <div class="status-list">
            <div class="status-row">
              <span class="status-key"><UiIcon name="sparkle" :size="15" /> 向量模型</span>
              <span class="status-val" :title="meta?.embedding_model || meta?.embedder">
                {{ embedderLabel(meta?.embedding_model || meta?.embedder) || '未配置' }}
              </span>
            </div>
            <div class="status-row">
              <span class="status-key"><UiIcon name="bot" :size="15" /> LLM</span>
              <span class="status-val">
                <span class="dot" :class="meta?.llm_configured ? 'ok' : 'warn'"></span>
                {{ meta?.llm_configured ? (meta?.llm_model || '已配置') : '未配置' }}
              </span>
            </div>
            <div class="status-row">
              <span class="status-key"><UiIcon name="book-open" :size="15" /> 已选知识库</span>
              <span class="status-val">{{ kbs.length }} 个</span>
            </div>
          </div>
        </div>

        <div class="card tip-card">
          <div class="card-head"><span class="panel-title">使用提示</span></div>
          <ul class="tip-list">
            <li>先在「模型配置」接入一个 LLM 与向量模型。</li>
            <li>在「知识库」上传文档并点击「向量化」生成索引。</li>
            <li>到「智能体」创建一个对话应用，关联知识库即可问答。</li>
          </ul>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.home-body { display: flex; flex-direction: column; gap: 16px; overflow: auto; padding: 18px 24px 22px; }

.hero {
  position: relative; overflow: hidden; min-height: 168px;
  border-radius: var(--r-l); padding: 26px 30px;
  background: var(--card-bg); border: 1px solid var(--hair);
  box-shadow: var(--sh-2), inset 0 1px 0 var(--specular);
  display: flex; align-items: center;
}
.hero-glow {
  position: absolute; inset: 0; pointer-events: none;
  background: radial-gradient(60% 120% at 88% -10%, var(--tint-2), transparent 62%),
              radial-gradient(50% 100% at 8% 120%, var(--tint-3), transparent 60%);
}
.hero-copy { position: relative; z-index: 1; max-width: 620px; }
.hero-kicker { font-size: 11.5px; letter-spacing: .08em; text-transform: uppercase; color: var(--ink-2); font-weight: 650; }
.hero-title { font-size: 30px; margin: 6px 0 8px; letter-spacing: -.04em; }
.hero-sub { font-size: 13px; color: var(--ink-2); margin-bottom: 16px; }
.hero-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.hero-badge {
  position: absolute; right: 20px; top: 18px; z-index: 1;
  display: inline-flex; align-items: center; gap: 7px;
  padding: 6px 12px; border-radius: 999px; font-size: 12px;
  background: var(--glass); border: 1px solid var(--hair); color: var(--ink-2);
}
.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--ink-3); display: inline-block; }
.dot.ok { background: var(--green); box-shadow: 0 0 0 3px rgba(31,184,90,.16); }
.dot.warn { background: var(--orange); }

.stat-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; }
.stat-card {
  padding: 16px 18px; border-radius: var(--r-m);
  background: var(--card-bg); border: 1px solid var(--hair);
  box-shadow: var(--sh-1), inset 0 1px 0 var(--specular);
}
.stat-ico { width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center; margin-bottom: 10px; }
.stat-ico.blue { color: var(--accent); background: var(--tint-2); }
.stat-ico.violet { color: var(--violet); background: rgba(94,92,230,.12); }
.stat-ico.teal { color: var(--teal); background: rgba(10,166,199,.12); }
.stat-ico.orange { color: var(--orange); background: var(--tint-4); }
.stat-ico.green { color: var(--green); background: var(--tint-3); }
.stat-num { font-size: 26px; font-weight: 700; letter-spacing: -.03em; line-height: 1.1; }
.stat-label { font-size: 12px; color: var(--ink-2); margin-top: 4px; }

.home-grid { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.home-col { display: grid; gap: 16px; min-width: 0; }
.card {
  border-radius: var(--r-m); padding: 16px 18px;
  background: var(--card-bg); border: 1px solid var(--hair);
  box-shadow: var(--sh-1), inset 0 1px 0 var(--specular);
}
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.card-head .panel-title::before { display: none; }

.quick-grid { display: grid; gap: 8px; }
.quick-card {
  display: flex; align-items: center; gap: 12px; width: 100%; text-align: left;
  padding: 10px 12px; border-radius: var(--r-s);
  border: 1px solid var(--hair-2); background: var(--glass-2);
  transition: transform .14s var(--lg-ease-tap), border-color .16s, background .16s;
}
.quick-card:hover { transform: translateY(-1px); border-color: var(--accent-2); background: var(--glass); }
.quick-ico { width: 36px; height: 36px; border-radius: 10px; display: grid; place-items: center; flex: none; }
.quick-ico.blue { color: var(--accent); background: var(--tint-2); }
.quick-ico.violet { color: var(--violet); background: rgba(94,92,230,.12); }
.quick-ico.teal { color: var(--teal); background: rgba(10,166,199,.12); }
.quick-ico.orange { color: var(--orange); background: var(--tint-4); }
.quick-ico.green { color: var(--green); background: var(--tint-3); }
.quick-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.quick-body b { font-size: 13.5px; }
.quick-body span { font-size: 11.5px; color: var(--ink-2); }
.quick-arrow { margin-left: auto; color: var(--ink-3); flex: none; }

.mini-empty { display: flex; align-items: center; gap: 8px; color: var(--ink-2); font-size: 12.5px; padding: 12px 2px; }
.recent-list { display: grid; gap: 2px; }
.recent-row { display: flex; align-items: center; gap: 10px; padding: 8px 4px; border-bottom: 1px solid var(--hair-2); }
.recent-row:last-child { border-bottom: 0; }
.recent-ico { color: var(--ink-3); flex: none; display: grid; place-items: center; }
.recent-q { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1 1 auto; }
.recent-time { flex: none; }

.status-list { display: grid; gap: 4px; }
.status-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 9px 2px; border-bottom: 1px solid var(--hair-2); }
.status-row:last-child { border-bottom: 0; }
.status-key { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--ink-2); }
.status-val { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; font-weight: 600; max-width: 62%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.tip-list { margin: 0; padding-left: 18px; display: grid; gap: 8px; }
.tip-list li { font-size: 12.5px; color: var(--ink-2); line-height: 1.5; }

@media (max-width: 980px) {
  .stat-grid { grid-template-columns: repeat(2, 1fr); }
  .home-grid { grid-template-columns: 1fr; }
}
</style>
