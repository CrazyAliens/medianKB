<script setup>
import { onMounted, ref } from 'vue'
import { api, STATUS_BADGE, STATUS_LABEL } from '../api'
import UiIcon from './UiIcon.vue'
import { formatLocalDateTime } from '../time'

const emit = defineEmits(['toast'])
const limit = ref(50)
const rows = ref([])
const loading = ref(false)

async function load() {
  loading.value = true
  try {
    const data = await api.chatRecords(Number(limit.value))
    rows.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <div class="panel-body">
    <div class="toolbar">
      <span class="panel-title">最近问答记录</span>
      <label class="check" style="margin-left: auto">显示条数
        <select v-model.number="limit" class="select" style="width: 84px">
          <option :value="20">20</option><option :value="50">50</option><option :value="100">100</option>
        </select>
      </label>
      <button class="btn small" :disabled="loading" @click="load"><UiIcon name="refresh" :size="14" /> 刷新</button>
    </div>

    <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载中…</div>
    <div v-else-if="!rows.length" class="empty-state">
      <span class="empty-ico"><UiIcon name="clock" :size="28" /></span><b>还没有问答记录</b><span>每次问答都会落库，便于后续追溯与审计。</span>
    </div>
    <div v-else class="table-wrap">
      <table class="tbl">
        <thead>
          <tr><th>问题</th><th>回答</th><th>状态</th><th>模型</th><th>模式</th><th>耗时</th><th>时间</th></tr>
        </thead>
        <tbody>
          <tr v-for="r in rows" :key="r.id">
            <td class="q">{{ r.question }}</td>
            <td class="a" :title="r.answer || ''">{{ r.answer || '—' }}</td>
            <td><span class="badge" :class="STATUS_BADGE[r.answer_status] || ''">{{ STATUS_LABEL[r.answer_status] || r.answer_status }}</span></td>
            <td class="nowrap mono tiny">{{ r.llm_model || '—' }}</td>
            <td class="tiny">{{ r.search_mode }}</td>
            <td class="nowrap tiny">{{ Math.round(r.elapsed_ms) }} ms</td>
            <td class="nowrap tiny" :title="r.create_time">{{ formatLocalDateTime(r.create_time) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
