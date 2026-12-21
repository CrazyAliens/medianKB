<script setup>
import { computed } from 'vue'

// Dify-style "添加工具" menu: 工具 / 工作流 / Skills / MCP / 数据源 / 导入创建.
const TOOL_SVG = '<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path fill="#fff" d="M9 4.2A2.2 2.2 0 0 1 11.2 2h1.6A2.2 2.2 0 0 1 15 4.2V6h3.2A2.8 2.8 0 0 1 21 8.8v8.4A2.8 2.8 0 0 1 18.2 20H5.8A2.8 2.8 0 0 1 3 17.2V8.8A2.8 2.8 0 0 1 5.8 6H9V4.2zM11 6h2V4.2h-2V6zM5.8 8C5.4 8 5 8.4 5 8.8v8.4c0 .4.4.8.8.8h12.4c.4 0 .8-.4.8-.8V8.8c0-.4-.4-.8-.8-.8H5.8z"/><path fill="#fff" d="M11 9.4h2v2.2h2.2v2H13v2.2h-2v-2.2H8.8v-2H11V9.4z"/></svg>'
const WORKFLOW_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg"><rect x="3" y="3.6" width="6.4" height="5" rx="1.6" fill="#fff" stroke="none"/><rect x="14.6" y="3.6" width="6.4" height="5" rx="1.6" fill="#fff" stroke="none"/><rect x="8.8" y="15.4" width="6.4" height="5" rx="1.6" fill="#fff" stroke="none"/><path d="M9.4 6.1h5.2M6.2 8.6v3.6a2 2 0 0 0 2 2h3.2M17.8 8.6v3.6a2 2 0 0 1-2 2h-3.2"/></svg>'
const SKILLS_SVG = '<svg viewBox="0 0 24 24" fill="#fff" xmlns="http://www.w3.org/2000/svg"><path d="M9.6 3.2l1.7 4.5 4.5 1.7-4.5 1.7-1.7 4.5-1.7-4.5L3.4 9.4l4.5-1.7 1.7-4.5z"/><path d="M17.6 11.9l1 2.6 2.6 1-2.6 1-1 2.6-1-2.6-2.6-1 2.6-1 1-2.6z"/><path d="M6 15.6l.75 1.9 1.9.75-1.9.75L6 20.9l-.75-1.9-1.9-.75 1.9-.75L6 15.6z"/></svg>'
const MCP_SVG = '<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><text x="12" y="15.4" text-anchor="middle" font-family="Arial, Helvetica, sans-serif" font-size="7.4" font-weight="700" fill="#fff">MCP</text></svg>'
const DATA_SOURCE_SVG = '<svg viewBox="0 0 24 24" fill="#fff" xmlns="http://www.w3.org/2000/svg"><ellipse cx="12" cy="5.8" rx="7" ry="2.9"/><path d="M5 8.6v3.7c0 1.6 3.1 2.9 7 2.9s7-1.3 7-2.9V8.6c0 1.6-3.1 2.9-7 2.9s-7-1.3-7-2.9z"/><path d="M5 13.8v3.7c0 1.6 3.1 2.9 7 2.9s7-1.3 7-2.9v-3.7c0 1.6-3.1 2.9-7 2.9s-7-1.3-7-2.9z"/></svg>'
const IMPORT_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" xmlns="http://www.w3.org/2000/svg"><path d="M12.6 3H6.8A2 2 0 0 0 4.8 5v14a2 2 0 0 0 2 2h5.4"/><path d="M12.6 3l5.2 5.2v2.2M12.6 3v5.2h5.2"/><path d="M11.5 15.8h8m-3.2-3.2l3.2 3.2-3.2 3.2"/></svg>'
const FOLDER_SVG = '<svg viewBox="0 0 24 24" fill="#FFC53D" xmlns="http://www.w3.org/2000/svg"><path d="M3 7.2A2.2 2.2 0 0 1 5.2 5h3.9a2 2 0 0 1 1.5.7L12 7.4h6.8A2.2 2.2 0 0 1 21 9.6v8.2A2.2 2.2 0 0 1 18.8 20H5.2A2.2 2.2 0 0 1 3 17.8V7.2z"/><path d="M3 10h18v1.4H3z" fill="#FFD976"/></svg>'

const ICONS = {
  tool: TOOL_SVG,
  workflow: WORKFLOW_SVG,
  skills: SKILLS_SVG,
  mcp: MCP_SVG,
  data_source: DATA_SOURCE_SVG,
  import: IMPORT_SVG,
  folder: FOLDER_SVG,
}

const props = defineProps({
  type: { type: String, default: 'tool' },
  size: { type: Number, default: 36 },
})

const svg = computed(() => ICONS[props.type] || ICONS.tool)
</script>

<template>
  <span
    class="tool-type-icon"
    :class="`tti-${type}`"
    :style="{ width: size + 'px', height: size + 'px', fontSize: Math.round(size * 0.6) + 'px' }"
    role="img"
    aria-hidden="true"
    v-html="svg"
  ></span>
</template>
