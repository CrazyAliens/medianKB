// Thin fetch wrapper around the medianKB REST API.
// VITE_API_BASE lets a standalone build point at another host; otherwise the
// Vite dev proxy forwards /api to the FastAPI service.

const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')
const WS = '/workspace/default'

async function request(path, options = {}) {
  const url = path.startsWith('http') ? path : `${BASE}${path}`
  const init = { ...options }
  // Optional admin token (MEDIANKB_ADMIN_TOKEN on the server). When the
  // server does not require one, this header is simply ignored.
  const adminToken = typeof localStorage !== 'undefined' ? localStorage.getItem('mediankb.admin_token') : ''
  if (adminToken) init.headers = { ...(init.headers || {}), 'X-Admin-Token': adminToken }
  if (init.body && !(init.body instanceof FormData) && typeof init.body !== 'string') {
    init.headers = { 'Content-Type': 'application/json', ...(init.headers || {}) }
    init.body = JSON.stringify(init.body)
  }
  let res
  try {
    res = await fetch(url, init)
  } catch (err) {
    throw new Error(`无法连接 medianKB 服务：${err.message}`)
  }
  if (res.status === 204) return null
  let data
  try {
    data = await res.json()
  } catch {
    throw new Error(`服务返回了无法解析的响应（HTTP ${res.status}）`)
  }
  if (!res.ok) throw new Error(data?.error?.message || `请求失败（HTTP ${res.status}）`)
  return data
}

export const api = {
  meta: () => request('/meta'),
  health: () => request('/health'),
  providers: () => request('/providers'),
  credentials: () => request('/credentials'),
  setCredential: (provider, apiKey) =>
    request(`/credentials/${encodeURIComponent(provider)}`, { method: 'PUT', body: { api_key: apiKey } }),
  deleteCredential: (provider) =>
    request(`/credentials/${encodeURIComponent(provider)}`, { method: 'DELETE' }),
  apps: () => request('/apps'),
  getApp: (id) => request(`/apps/${encodeURIComponent(id)}`),
  createApp: (body) => request('/apps', { method: 'POST', body }),
  updateApp: (id, body) => request(`/apps/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteApp: (id) => request(`/apps/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  agentChat: (id, body) => request(`/apps/${encodeURIComponent(id)}/chat`, { method: 'POST', body }),
  agentChatRecords: (id, limit = 100) =>
    request(`/apps/${encodeURIComponent(id)}/chat/records?limit=${limit}`),
  appFolders: () => request('/app-folders'),
  createAppFolder: (name) => request('/app-folders', { method: 'POST', body: { name } }),
  deleteAppFolder: (id) => request(`/app-folders/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  modelCategories: () => request('/model-categories'),
  modelConfigs: (category = '') =>
    request(category ? `/model-configs?category=${encodeURIComponent(category)}` : '/model-configs'),
  createModelConfig: (body) => request('/model-configs', { method: 'POST', body }),
  updateModelConfig: (id, body) => request(`/model-configs/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteModelConfig: (id) => request(`/model-configs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  toolTypes: () => request('/tool-types'),
  tools: (type = '') => request(type ? `/tools?type=${encodeURIComponent(type)}` : '/tools'),
  createTool: (body) => request('/tools', { method: 'POST', body }),
  updateTool: (id, body) => request(`/tools/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteTool: (id) => request(`/tools/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  importTool: (body) => request('/tools/import', { method: 'POST', body }),
  importSkillsZip: (file, fields = {}) => {
    const form = new FormData()
    form.append('file', file)
    for (const [key, value] of Object.entries(fields)) {
      if (value) form.append(key, value)
    }
    return request('/tools/import-skills-zip', { method: 'POST', body: form })
  },
  getKbWorkflow: (kbId) => request(`${WS}/knowledge/${encodeURIComponent(kbId)}/workflow`),
  saveKbWorkflow: (kbId, body) =>
    request(`${WS}/knowledge/${encodeURIComponent(kbId)}/workflow`, { method: 'PUT', body }),
  convertKbWorkflow: (kbId) =>
    request(`${WS}/knowledge/${encodeURIComponent(kbId)}/convert-workflow`, { method: 'POST' }),
  toolFolders: () => request('/tool-folders'),
  createToolFolder: (name) => request('/tool-folders', { method: 'POST', body: { name } }),
  deleteToolFolder: (id) => request(`/tool-folders/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  listKnowledge: () => request(`${WS}/knowledge`),
  createKnowledge: (body) => request(`${WS}/knowledge`, { method: 'POST', body }),
  getKnowledge: (id) => request(`${WS}/knowledge/${encodeURIComponent(id)}`),
  updateKnowledge: (id, body) => request(`${WS}/knowledge/${encodeURIComponent(id)}`, { method: 'PUT', body }),
  deleteKnowledge: (id) => request(`${WS}/knowledge/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  reembedKnowledge: (kbId, body) =>
    request(`${WS}/knowledge/${encodeURIComponent(kbId)}/reembed`, { method: 'POST', body }),

  listDocuments: (kb) => request(`${WS}/knowledge/${kb}/document`),
  addDocument: (kb, body) => request(`${WS}/knowledge/${kb}/document`, { method: 'POST', body }),
  uploadDocument: (kb, file, replace = true, vectorize = false) => {
    const form = new FormData()
    form.append('file', file)
    form.append('replace', String(replace))
    form.append('vectorize', String(vectorize))
    return request(`${WS}/knowledge/${kb}/document/upload`, { method: 'POST', body: form })
  },
  vectorizeDocuments: (kb, body) =>
    request(`${WS}/knowledge/${kb}/documents/vectorize`, { method: 'POST', body }),
  updateDocument: (kb, doc, body) =>
    request(`${WS}/knowledge/${kb}/document/${doc}`, { method: 'PATCH', body }),
  deleteDocument: (kb, doc) =>
    request(`${WS}/knowledge/${kb}/document/${doc}`, { method: 'DELETE' }),
  listParagraphs: (kb, doc) => request(`${WS}/knowledge/${kb}/document/${doc}/paragraph`),
  getParagraph: (kb, doc, paragraph) =>
    request(`${WS}/knowledge/${kb}/document/${doc}/paragraph/${encodeURIComponent(paragraph)}`),
  updateParagraph: (kb, doc, paragraph, body) =>
    request(`${WS}/knowledge/${kb}/document/${doc}/paragraph/${encodeURIComponent(paragraph)}`, {
      method: 'PATCH',
      body,
    }),
  generateQuestions: (kb, body) => request(`${WS}/knowledge/${kb}/generate-questions`, { method: 'POST', body }),

  hitTest: (kb, body) => request(`${WS}/knowledge/${kb}/hit_test`, { method: 'POST', body }),
  chat: (kb, body) => request(`${WS}/knowledge/${kb}/chat`, { method: 'POST', body }),
  chatRecords: (limit = 50) => request(`${WS}/chat/record?limit=${limit}`),
}

export const STATUS_LABEL = {
  answered: '已回答',
  no_llm: '未配置 LLM',
  no_evidence: '无证据',
  llm_error: '调用失败',
}

export const STATUS_BADGE = {
  answered: 'green',
  no_llm: 'orange',
  no_evidence: 'gray',
  llm_error: 'red',
}
