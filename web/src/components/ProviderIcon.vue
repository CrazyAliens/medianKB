<script setup>
import { computed } from 'vue'
import openai from '../assets/provider-icons/openai.svg?raw'
import anthropic from '../assets/provider-icons/anthropic.svg?raw'
import gemini from '../assets/provider-icons/gemini.svg?raw'
import deepseek from '../assets/provider-icons/deepseek.svg?raw'
import kimi from '../assets/provider-icons/kimi.svg?raw'
import minimax from '../assets/provider-icons/minimax.svg?raw'
import zhipu from '../assets/provider-icons/zhipu.svg?raw'
import qwen from '../assets/provider-icons/qwen.svg?raw'
import siliconcloud from '../assets/provider-icons/siliconcloud.svg?raw'
import tencent from '../assets/provider-icons/tencent.svg?raw'
import volcanic from '../assets/provider-icons/volcanic.svg?raw'
import regolo from '../assets/provider-icons/regolo.svg?raw'
import docker from '../assets/provider-icons/docker.svg?raw'
import vllm from '../assets/provider-icons/vllm.svg?raw'
import xinference from '../assets/provider-icons/xinference.svg?raw'
import custom from '../assets/provider-icons/custom.svg?raw'
import hash from '../assets/provider-icons/hash.svg?raw'

// Every registered provider id maps to its own brand mark. Icons are static
// local SVG assets (see assets/provider-icons/README.md), rendered inline so
// monochrome marks follow the chip colour.
const ICONS = {
  openai,
  anthropic,
  gemini,
  deepseek,
  kimi,
  minimax,
  zhipu,
  aliyun_bai_lian: qwen,
  siliconcloud,
  tencent,
  volcanic,
  regolo,
  docker_ai: docker,
  vllm,
  xinference,
  custom,
  hash,
}

const props = defineProps({
  provider: { type: String, default: 'custom' },
  size: { type: Number, default: 36 },
})

const svg = computed(() => ICONS[props.provider] || ICONS.custom)
</script>

<template>
  <span
    class="prov-icon"
    :class="`prov-${provider}`"
    :style="{ width: size + 'px', height: size + 'px', fontSize: Math.round(size * 0.6) + 'px' }"
    role="img"
    aria-hidden="true"
    v-html="svg"
  ></span>
</template>
