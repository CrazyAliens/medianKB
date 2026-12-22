<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { embedderLabel } from '../modelLabel'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  meta: { type: Object, default: null },
  mode: { type: String, default: 'light' },
  active: { type: String, default: 'home' },
  user: { type: Object, default: null },
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['toggle-mode', 'refresh', 'navigate', 'admin', 'password', 'logout'])

const menuOpen = ref(false)
function closeMenu() { menuOpen.value = false }
onMounted(() => document.addEventListener('click', closeMenu))
onBeforeUnmount(() => document.removeEventListener('click', closeMenu))

function hasView(perm) {
  return props.permissions.includes('*') || props.permissions.includes(perm)
}
const canAdmin = computed(
  () =>
    props.permissions.includes('*') ||
    props.permissions.some((k) => ['users', 'roles', 'grants', 'audit'].some((p) => k.startsWith(p + '.')))
)
const NAV = [
  { key: 'home', label: '工作室', perm: null },
  { key: 'studio', label: '智能体', perm: 'agents.view' },
  { key: 'knowledge', label: '知识库', perm: 'knowledge.view' },
  { key: 'models', label: '模型配置', perm: 'models.view' },
  { key: 'tools', label: '工具', perm: 'tools.view' },
  { key: 'records', label: '记录', perm: 'records.view' },
]
const visibleNav = computed(() =>
  NAV.filter((item) => !item.perm || hasView(item.perm))
)
function action(name) {
  menuOpen.value = false
  emit(name)
}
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
      <button
        v-for="item in visibleNav"
        :key="item.key"
        class="topnav-item"
        :class="{ active: active === item.key }"
        @click="$emit('navigate', item.key)"
      >{{ item.label }}</button>
    </nav>

    <div class="topbar-right">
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

      <div v-if="user" class="user-menu" @click.stop>
        <button class="user-chip" :title="`${user.name || user.username}（${user.username}）`" @click="menuOpen = !menuOpen">
          <span class="user-avatar"><UiIcon name="user" :size="14" /></span>
          <span class="user-chip-name">{{ user.name || user.username }}</span>
          <UiIcon name="chevron-down" :size="12" />
        </button>
        <div v-if="menuOpen" class="user-pop" role="menu">
          <div class="user-pop-head">
            <span class="user-avatar big"><UiIcon name="user" :size="16" /></span>
            <div class="user-pop-who">
              <b>{{ user.name || user.username }}</b>
              <span class="tiny">{{ user.role_name || '成员' }}（{{ user.username }}）</span>
            </div>
          </div>
          <button v-if="canAdmin" class="user-pop-item" role="menuitem" @click="action('admin')"><UiIcon name="settings" :size="14" /> 系统管理</button>
          <button class="user-pop-item" role="menuitem" @click="action('password')"><UiIcon name="lock" :size="14" /> 修改密码</button>
          <div class="user-pop-sep"></div>
          <button class="user-pop-item danger" role="menuitem" @click="action('logout')"><UiIcon name="arrow-left" :size="14" /> 退出登录</button>
        </div>
      </div>
    </div>
  </header>
</template>

<style scoped>
.user-menu { position: relative; }
.user-chip {
  display: inline-flex; align-items: center; gap: 7px; height: 32px; padding: 0 10px 0 4px;
  border-radius: 999px; border: 1px solid var(--hair); background: var(--glass); color: var(--ink);
  box-shadow: var(--sh-1), inset 0 1px 0 var(--specular); font-size: 12.5px; font-weight: 600;
}
.user-chip:hover { border-color: var(--accent-2); }
.user-chip-name { max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-avatar {
  width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; flex: none;
  background: var(--accent-soft); color: var(--accent);
}
.user-avatar.big { width: 32px; height: 32px; }
.user-pop {
  position: absolute; top: calc(100% + 8px); right: 0; z-index: 70; width: 240px; padding: 8px;
  background: var(--tab-active); border: 1px solid var(--edge-strong); border-radius: 14px;
  box-shadow: var(--sh-3); display: flex; flex-direction: column; gap: 2px;
}
.user-pop-head { display: flex; align-items: center; gap: 10px; padding: 8px 8px 10px; border-bottom: 1px solid var(--hair-2); margin-bottom: 4px; }
.user-pop-who { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.user-pop-who b { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.user-pop-item {
  display: flex; align-items: center; gap: 9px; width: 100%; padding: 8px 9px; border: 0; border-radius: 8px;
  background: transparent; color: var(--ink); font-size: 13px; text-align: left;
}
.user-pop-item:hover { background: var(--glass-2); }
.user-pop-item.danger { color: var(--red); }
.user-pop-sep { height: 1px; background: var(--hair-2); margin: 4px 2px; }
</style>
