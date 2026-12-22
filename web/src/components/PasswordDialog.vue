<script setup>
import { ref } from 'vue'
import { api } from '../api'
import ModalDialog from './ModalDialog.vue'

const props = defineProps({ forced: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'done'])
const title = props.forced ? '首次登录，请修改初始密码' : '修改密码'

function onClose() {
  if (props.forced) return
  emit('close')
}
const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  error.value = ''
  if (!oldPassword.value) { error.value = '请输入原密码'; return }
  if (newPassword.value.length < 8) { error.value = '新密码至少 8 位，需包含字母、数字、符号中的至少两种'; return }
  if (newPassword.value !== confirmPassword.value) { error.value = '两次输入的新密码不一致'; return }
  busy.value = true
  try {
    await api.changePassword(oldPassword.value, newPassword.value)
    emit('done')
    emit('close')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <ModalDialog :title="title" confirm-text="保存" :busy="busy" @close="onClose" @confirm="submit">
    <p v-if="forced" class="tiny" style="margin: 0 0 10px">当前使用的是初始默认密码，请先设置新密码后再继续使用。</p>
    <div class="field">
      <span class="field-label">原密码</span>
      <input v-model="oldPassword" type="password" class="input" autocomplete="current-password" placeholder="请输入当前密码" />
    </div>
    <div class="field">
      <span class="field-label">新密码</span>
      <input v-model="newPassword" type="password" class="input" autocomplete="new-password" placeholder="至少 8 位，字母/数字/符号至少两种" />
    </div>
    <div class="field">
      <span class="field-label">确认新密码</span>
      <input v-model="confirmPassword" type="password" class="input" autocomplete="new-password" placeholder="再次输入新密码" />
    </div>
    <div v-if="error" class="error-line">{{ error }}</div>
  </ModalDialog>
</template>
