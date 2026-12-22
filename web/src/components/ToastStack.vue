<script setup>
import UiIcon from './UiIcon.vue'

defineProps({ toasts: { type: Array, default: () => [] } })

function toastIcon(kind) {
  if (kind === 'ok') return 'check'
  if (kind === 'err') return 'close'
  return 'dot'
}
</script>

<template>
  <Teleport to="body">
    <div class="toast-stack" role="status" aria-live="polite">
      <div v-for="t in toasts" :key="t.id" class="toast" :class="t.kind">
        <span class="toast-ico"><UiIcon :name="toastIcon(t.kind)" :size="13" :stroke-width="2.6" /></span>
        <span class="toast-msg">{{ t.message }}</span>
      </div>
    </div>
  </Teleport>
</template>
