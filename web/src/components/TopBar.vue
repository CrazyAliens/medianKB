<script setup>
import { embedderLabel } from '../modelLabel'
import UiIcon from './UiIcon.vue'

defineProps({
  meta: { type: Object, default: null },
  mode: { type: String, default: 'light' },
  active: { type: String, default: 'studio' },
})
defineEmits(['toggle-mode', 'refresh', 'navigate'])
</script>

<template>
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark">M</div>
      <div>
        <div class="brand-name">medianKB</div>
      </div>
    </div>

    <nav class="topnav" role="menubar">
      <button class="topnav-item" :class="{ active: active === 'studio' }" @click="$emit('navigate', 'studio')">智能体</button>
      <button class="topnav-item" :class="{ active: active === 'knowledge' }" @click="$emit('navigate', 'knowledge')">知识库</button>
      <button class="topnav-item" :class="{ active: active === 'models' }" @click="$emit('navigate', 'models')">模型配置</button>
      <button class="topnav-item" :class="{ active: active === 'tools' }" @click="$emit('navigate', 'tools')">工具</button>
      <button class="topnav-item" :class="{ active: active === 'records' }" @click="$emit('navigate', 'records')">记录</button>
    </nav>

    <div class="topbar-right">
      <span v-if="meta" class="status-pill optional">
        <b>{{ meta.stats?.knowledge ?? 0 }}</b> 库 · <b>{{ meta.stats?.documents ?? 0 }}</b> 文档 · <b>{{ meta.stats?.paragraphs ?? 0 }}</b> 段落
      </span>
      <span
        v-if="meta"
        class="status-pill optional"
        :class="(meta.embedding_model || meta.embedder) ? 'ok' : 'warn'"
        :title="`当前生效的向量模型：${meta.embedder}`"
      >
        <span class="dot"></span>向量 <b>{{ embedderLabel(meta.embedding_model || meta.embedder) }}</b>
      </span>
      <span v-if="meta" class="status-pill" :class="meta.llm_configured ? 'ok' : 'warn'">
        <span class="dot"></span>LLM
        <b>{{ meta.llm_configured ? (meta.llm_model || '已配置') : '未配置' }}</b>
      </span>
      <button class="icon-btn" :title="mode === 'dark' ? '切换浅色' : '切换深色'" @click="$emit('toggle-mode')">
        <UiIcon :name="mode === 'dark' ? 'sun' : 'moon'" :size="16" />
      </button>
      <button class="icon-btn" title="刷新状态" @click="$emit('refresh')"><UiIcon name="refresh" :size="16" /></button>
    </div>
  </header>
</template>
