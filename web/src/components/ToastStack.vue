<script setup>
defineProps({ toasts: { type: Array, default: () => [] } })
</script>

<template>
  <Teleport to="body">
    <div class="toast-stack">
      <div v-for="t in toasts" :key="t.id" class="toast" :class="t.kind">{{ t.message }}</div>
    </div>
  </Teleport>
</template>
