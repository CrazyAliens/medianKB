// Thin fetch wrapper around the medianKB REST API.
// VITE_API_BASE lets a standalone build point at another host; otherwise the
// Vite dev proxy forwards /api to the FastAPI service.

const BASE = (import.meta.env.VITE_API_BASE || '/api').replace(/\/$/, '')
const WS = '/workspace/default'
// 401s from these endpoints must never trigger a token refresh attempt.
const AUTH_NO_REFRESH = new Set(['/auth/login', '/auth/refresh', '/auth/status'])

function setAuthTokens(data) {
  try {
    const access = data.access_token || data.token
    if (access) localStorage.setItem('mediankb.auth_token', access)
    if (data.refresh_token) localStorage.setItem('mediankb.refresh_token', data.refresh_token)
  } catch {}
}

export function clearAuthTokens() {
  try {
    localStorage.removeItem('mediankb.auth_token')
    localStorage.removeItem('mediankb.refresh_token')
  } catch {}
}


let refreshPromise = null

function readStored(key) {
  try {
    return localStorage.getItem(key) || ''
  } catch {
    return ''
  }
}

// v0.25 (F-03): cross-tab serialisation of refresh. navigator.locks is supported
// by Chromium/Firefox/Safari; without it we fall back to the in-tab single flight.
function withRefreshLock(fn) {
  if (typeof navigator !== 'undefined' && navigator.locks && typeof navigator.locks.request === 'function') {
    return navigator.locks.request('mediankb-token-refresh', fn)
  }
  return Promise.resolve().then(fn)
}

// Exchange the refresh token for a new access JWT (+ rotated refresh token).
// - concurrent 401s in this tab share refreshPromise
// - tabs are serialised by navigator.locks: if another tab already rotated the
//   refresh token while we waited, reuse its tokens instead of replaying ours.
async function refreshAccessToken() {
  if (refreshPromise) return refreshPromise
  refreshPromise = (async () => {
    const observed = readStored('mediankb.refresh_token')
    if (!observed) return false
    const attempt = async () => {
      let current = readStored('mediankb.refresh_token')
      // localStorage is cached per renderer and synced asynchronously: right after
      // another tab refreshed, this tab may still read the old token for a few ms.
      for (let i = 0; i < 6 && current === observed; i++) {
        await new Promise((r) => setTimeout(r, 25))
        const again = readStored('mediankb.refresh_token')
        if (again !== current) {
          current = again
          break
        }
      }
      if (current && current !== observed) return true // another tab already refreshed
      if (!current) return false
      try {
        const res = await fetch(`${BASE}/auth/refresh`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: current }),
        })
        if (!res.ok) {
          // The read may still have been stale: poll briefly for tokens another tab wrote.
          for (let i = 0; i < 12; i++) {
            await new Promise((r) => setTimeout(r, 50))
            const fresh = readStored('mediankb.refresh_token')
            if (fresh && fresh !== observed) return true
          }
          return false
        }
        const data = await res.json()
        if (!data.access_token) return false
        setAuthTokens(data)
        return true
      } catch {
        return false
      }
    }
    try {
      return await withRefreshLock(attempt)
    } catch {
      return attempt()
    }
  })()
  try {
    return await refreshPromise
  } finally {
    refreshPromise = null
  }
}

async function request(path, options = {}, retried = false) {
  const url = path.startsWith('http') ? path : `${BASE}${path}`
  const init = { ...options }
  // Optional admin token (MEDIANKB_ADMIN_TOKEN on the server). When the
  // server does not require one, this header is simply ignored.
  const adminToken = typeof localStorage !== 'undefined' ? localStorage.getItem('mediankb.admin_token') : ''
  if (adminToken) init.headers = { ...(init.headers || {}), 'X-Admin-Token': adminToken }
  const authToken = typeof localStorage !== 'undefined' ? localStorage.getItem('mediankb.auth_token') : ''
  if (authToken) init.headers = { ...(init.headers || {}), Authorization: `Bearer ${authToken}` }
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
  if (!res.ok) {
    if (res.status === 401 && !AUTH_NO_REFRESH.has(path)) {
      // Another tab may already have stored a fresh access token → retry with it.
      const latest = readStored('mediankb.auth_token')
      if (!retried && latest && latest !== authToken) return request(path, options, true)
      if (!retried && (await refreshAccessToken())) {
        return request(path, options, true)
      }
      clearAuthTokens()
      try {
        window.dispatchEvent(new Event('mediankb-auth-expired'))
      } catch {}
    }
    throw new Error(data?.error?.message || `请求失败（HTTP ${res.status}）`)
  }
  return data
}

export const api = {
  authStatus: () => request('/auth/status'),
  login: async (username, password) => {
    const data = await request('/auth/login', { method: 'POST', body: { username, password } })
    setAuthTokens(data)
    return data
  },
  logout: () => request('/auth/logout', { method: 'POST' }),
  me: () => request('/auth/me'),
  changePassword: (old_password, new_password) =>
    request('/auth/change-password', { method: 'POST', body: { old_password, new_password } }),
  permissions: () => request('/permissions'),
  listUsers: (q = '') => request(q ? `/users?q=${encodeURIComponent(q)}` : '/users'),
  createUser: (body) => request('/users', { method: 'POST', body }),
  updateUser: (id, body) => request(`/users/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteUser: (id) => request(`/users/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  listRoles: () => request('/roles'),
  createRole: (body) => request('/roles', { method: 'POST', body }),
  updateRole: (id, body) => request(`/roles/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteRole: (id) => request(`/roles/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  listResourceGrants: () => request('/resource-grants'),
  resourceGrantOptions: (resourceType) =>
    request(`/resource-grants/options?resource_type=${encodeURIComponent(resourceType)}`),
  createResourceGrant: (body) => request('/resource-grants', { method: 'POST', body }),
  updateResourceGrant: (id, body) =>
    request(`/resource-grants/${encodeURIComponent(id)}`, { method: 'PATCH', body }),
  deleteResourceGrant: (id) =>
    request(`/resource-grants/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  listAuditLogs: (limit = 200, action = '') =>
    request(`/audit-logs?limit=${encodeURIComponent(limit)}${action ? `&action=${encodeURIComponent(action)}` : ''}`),
  transferSystemAdmin: (body) => request('/system-admin/transfer', { method: 'POST', body }),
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
  listConversations: (appId) => request(`/apps/${encodeURIComponent(appId)}/conversations`),
  createConversation: (appId) =>
    request(`/apps/${encodeURIComponent(appId)}/conversations`, { method: 'POST' }),
  getConversation: (appId, convId) =>
    request(`/apps/${encodeURIComponent(appId)}/conversations/${encodeURIComponent(convId)}`),
  deleteConversation: (appId, convId) =>
    request(`/apps/${encodeURIComponent(appId)}/conversations/${encodeURIComponent(convId)}`, { method: 'DELETE' }),
  getAgentWorkflow: (id) => request(`/apps/${encodeURIComponent(id)}/workflow`),
  saveAgentWorkflow: (id, body) =>
    request(`/apps/${encodeURIComponent(id)}/workflow`, { method: 'PUT', body }),
  getAgentApiAccess: (id) => request(`/apps/${encodeURIComponent(id)}/api-access`),
  rotateAgentApiKey: (id) => request(`/apps/${encodeURIComponent(id)}/api-key`, { method: 'POST' }),
  revokeAgentApiKey: (id) => request(`/apps/${encodeURIComponent(id)}/api-key`, { method: 'DELETE' }),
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
