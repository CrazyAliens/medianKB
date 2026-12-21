<script setup>
defineProps({
  modelValue: { type: String, required: true },
  tabs: { type: Array, required: true },
})
defineEmits(['update:modelValue'])
</script>

<template>
  <nav class="segtabs" role="tablist">
    <button
      v-for="tab in tabs"
      :key="tab.key"
      class="seg"
      :class="{ active: modelValue === tab.key }"
      role="tab"
      :aria-selected="modelValue === tab.key"
      @click="$emit('update:modelValue', tab.key)"
    >
      {{ tab.label }}
    </button>
  </nav>
</template>
