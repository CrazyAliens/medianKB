<script setup>
import { ref } from 'vue'

defineProps({
  title: { type: String, default: '' },
  confirmText: { type: String, default: '确定' },
  busy: { type: Boolean, default: false },
  wide: { type: Boolean, default: false },
  xl: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'confirm'])
// Only a click that both starts AND ends on the backdrop closes the dialog.
// A text selection dragged from an input onto the backdrop must not dismiss it.
const maskDown = ref(false)
function onMaskDown(event) {
  maskDown.value = event.target === event.currentTarget
}
function onMaskClick(event) {
  if (event.target === event.currentTarget && maskDown.value) emit('close')
  maskDown.value = false
}
</script>

<template>
  <Teleport to="body">
    <div class="modal-mask" @mousedown="onMaskDown" @click="onMaskClick">
      <div class="modal-card" :class="{ 'modal-wide': wide, 'modal-xl': xl }" role="dialog" aria-modal="true">
        <div class="modal-head">
          <span class="modal-title">{{ title }}</span>
          <button class="icon-btn" title="关闭" @click="$emit('close')">×</button>
        </div>
        <div class="modal-body"><slot /></div>
        <div class="modal-foot">
          <button class="btn" @click="$emit('close')">取消</button>
          <button class="btn primary" :disabled="busy" @click="$emit('confirm')">
            <span v-if="busy" class="spinner"></span>{{ busy ? '处理中…' : confirmText }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
