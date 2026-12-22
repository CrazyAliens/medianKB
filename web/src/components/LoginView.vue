<script setup>
import { ref } from 'vue'
import { api } from '../api'
import UiIcon from './UiIcon.vue'
import illustration from '../assets/login-illustration.svg'

const emit = defineEmits(['success'])
const username = ref('')
const password = ref('')
const busy = ref(false)
const error = ref('')
const forgot = ref(false)

async function submit() {
  if (busy.value) return
  if (!username.value.trim() || !password.value) {
    error.value = '请输入用户名和密码'
    return
  }
  busy.value = true
  error.value = ''
  try {
    const data = await api.login(username.value.trim(), password.value)
    emit('success', data)
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <section class="login-art" aria-hidden="true">
      <div class="login-art-glow"></div>
      <img :src="illustration" class="login-art-img" alt="" />
      <div class="login-art-caption">
        <b>把知识变成可问答的能力</b>
        <span>知识库 · 智能体 · 工作流</span>
      </div>
    </section>

    <section class="login-main">
      <div class="login-panel">
        <div class="login-brand">
          <div class="login-brand-row">
            <span class="login-logo">M</span>
            <span class="login-name">medianKB</span>
          </div>
          <div class="login-tagline">轻量、可本地运行的 RAG 知识库工作台</div>
        </div>

        <form class="login-card" @submit.prevent="submit">
          <h2 class="login-card-title">账号登录</h2>

          <label class="login-field">
            <span class="field-label">用户名</span>
            <input v-model="username" class="input login-input" autocomplete="username" placeholder="请输入用户名" autofocus />
          </label>
          <label class="login-field">
            <span class="field-label">密码</span>
            <input v-model="password" class="input login-input" type="password" autocomplete="current-password" placeholder="请输入密码" />
          </label>

          <div v-if="error" class="login-error">{{ error }}</div>

          <button class="btn primary login-btn" type="submit" :disabled="busy">
            <span v-if="busy" class="spinner"></span><UiIcon v-else name="lock" :size="14" /> {{ busy ? '登录中…' : '登录' }}
          </button>

          <div class="login-foot">
            <button type="button" class="login-link" @click="forgot = !forgot">忘记密码？</button>
          </div>
          <p v-if="forgot" class="tiny login-forgot">请联系系统管理员，在「系统管理 → 用户管理」中重置密码。</p>
        </form>

        <p class="tiny login-hint">首次启动的默认管理员：<code>admin</code> / <code>admin123</code>（登录后请在右上角用户菜单修改密码）</p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.login-page { min-height: 100vh; display: flex; background: var(--tab-active); }
.login-art {
  position: relative; width: 42%; min-width: 380px; flex: none; overflow: hidden;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  padding: 40px 36px; background: linear-gradient(160deg, #071229 0%, #0c1d43 36%, #10285f 68%, #1a3a83 100%);
}
.login-art-glow {
  position: absolute; inset: 0; pointer-events: none;
  background:
    radial-gradient(40% 32% at 18% 12%, rgba(64, 160, 255, 0.32), transparent 70%),
    radial-gradient(44% 36% at 86% 82%, rgba(124, 92, 255, 0.32), transparent 72%),
    radial-gradient(50% 40% at 50% 100%, rgba(56, 189, 248, 0.14), transparent 70%);
}
.login-art::after {
  content: ''; position: absolute; inset: 0; pointer-events: none; opacity: 0.35;
  background-image: radial-gradient(rgba(160, 210, 255, 0.4) 1.2px, transparent 1.2px);
  background-size: 20px 20px;
  -webkit-mask-image: linear-gradient(180deg, transparent 0%, black 35%, black 80%, transparent 100%);
  mask-image: linear-gradient(180deg, transparent 0%, black 35%, black 80%, transparent 100%);
}
.login-art-img {
  position: relative; z-index: 1; width: min(96%, 580px); height: auto;
  filter: drop-shadow(0 24px 60px rgba(4, 16, 46, 0.45));
}
.login-art-caption { position: relative; z-index: 1; margin-top: 18px; text-align: center; color: #eaf4ff; display: flex; flex-direction: column; gap: 4px; }
.login-art-caption b { font-size: 19px; letter-spacing: -0.02em; }
.login-art-caption span { font-size: 12.5px; color: rgba(196, 222, 255, 0.7); letter-spacing: 0.04em; }

.login-main { flex: 1 1 auto; min-width: 0; display: flex; align-items: center; justify-content: center; padding: 40px 24px; }
.login-panel { width: min(420px, 100%); }
.login-brand { display: flex; flex-direction: column; align-items: center; gap: 8px; margin-bottom: 24px; }
.login-brand-row { display: flex; align-items: center; gap: 10px; }
.login-logo {
  width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center;
  background: linear-gradient(180deg, var(--accent-2), var(--accent)); color: #fff;
  font-weight: 750; font-size: 20px;
  box-shadow: 0 4px 12px rgba(10, 132, 255, 0.32), inset 0 1px 0 rgba(255,255,255,.42);
}
.login-name { font-size: 23px; font-weight: 750; letter-spacing: -0.03em; }
.login-tagline { font-size: 12.5px; color: var(--ink-2); }

.login-card {
  display: flex; flex-direction: column; gap: 13px; padding: 26px 26px 18px;
  background: var(--card-bg); border: 1px solid var(--hair); border-radius: 16px;
  box-shadow: 0 18px 50px rgba(16, 22, 36, 0.10), inset 0 1px 0 var(--specular);
  -webkit-backdrop-filter: var(--saturate-soft); backdrop-filter: var(--saturate-soft);
}
.login-card-title { font-size: 17px; font-weight: 650; margin-bottom: 2px; }
.login-field { display: flex; flex-direction: column; gap: 6px; }
.login-field .field-label { font-size: 12.5px; color: var(--ink-2); }
.login-input { height: 42px; border-radius: 10px; padding: 0 13px; font-size: 13.5px; }
.login-error { color: var(--red); font-size: 12.5px; padding: 0 2px; }
.login-btn {
  width: 100%; justify-content: center; gap: 6px; height: 42px; display: inline-flex;
  align-items: center; border-radius: 10px; font-size: 14px; margin-top: 2px;
}
.login-foot { display: flex; justify-content: flex-start; margin-top: -2px; }
.login-link { border: 0; background: transparent; padding: 0; color: var(--accent); font-size: 12.5px; cursor: pointer; }
.login-link:hover { text-decoration: underline; }
.login-forgot { margin: -6px 0 0; line-height: 1.5; }
.login-hint { margin: 14px 2px 0; text-align: center; line-height: 1.6; color: var(--ink-3); }

@media (max-width: 900px) {
  .login-art { display: none; }
  .login-page { background: var(--mesh) fixed; }
}
</style>
