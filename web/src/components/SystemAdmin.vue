<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { api } from '../api'
import { formatLocalDateTime } from '../time'
import ModalDialog from './ModalDialog.vue'
import UiIcon from './UiIcon.vue'

const props = defineProps({
  currentUser: { type: Object, default: null },
  permissions: { type: Array, default: () => [] },
})
const emit = defineEmits(['back', 'toast', 'changed'])

function can(key) {
  return props.permissions.includes('*') || props.permissions.includes(key)
}
function canAny(...keys) {
  return keys.some((k) => can(k))
}
const canUsersView = computed(() => can('users.view'))
const canUsersCreate = computed(() => can('users.create'))
const canUserEditAny = computed(() => canAny('users.edit', 'users.enable', 'users.assign_role', 'users.reset_password'))
const canUsersDelete = computed(() => can('users.delete'))
const canRolesTab = computed(() => canAny('roles.create', 'roles.edit', 'roles.delete'))
const canGrantTab = computed(() => canAny('grants.view', 'grants.create', 'grants.edit', 'grants.delete'))
const isSysAdmin = computed(() => props.currentUser?.role_name === '系统管理员')
function isSysAdminRole(r) { return r?.name === '系统管理员' }
const tabs = computed(() => {
  const out = []
  if (canUsersView.value) out.push({ key: 'users', label: '用户管理', icon: 'user' })
  if (canRolesTab.value) out.push({ key: 'roles', label: '角色权限', icon: 'shield' })
  if (canGrantTab.value) out.push({ key: 'grants', label: '资源授权', icon: 'link' })
  if (can('audit.view')) out.push({ key: 'audit', label: '审计日志', icon: 'list' })
  return out
})
const tab = ref('')

const users = ref([])
const roles = ref([])
const permCatalog = ref([])
const loading = ref(false)
const q = ref('')

const permissionLabels = computed(() => Object.fromEntries(permCatalog.value.map((p) => [p.key, p.label])))
// Permission catalog grouped by module (智能体 / 知识库 / ...) for the role modal.
const permissionGroups = computed(() => {
  const out = []
  const index = new Map()
  for (const p of permCatalog.value) {
    const name = p.group || '其他'
    if (!index.has(name)) {
      const g = { name, items: [] }
      index.set(name, g)
      out.push(g)
    }
    index.get(name).items.push(p)
  }
  return out
})
function permissionText(role) {
  const list = role.permissions || []
  const known = permCatalog.value.length
  if (list.includes('*') || (known && list.filter((k) => permissionLabels.value[k]).length === known)) return '全部权限'
  if (!list.length) return '无'
  return permissionGroups.value
    .map((g) => {
      const n = g.items.filter((p) => list.includes(p.key)).length
      return n ? `${g.name} ${n}` : ''
    })
    .filter(Boolean)
    .join(' · ') || '无'
}
function permissionFullText(role) {
  return (role.permissions || []).map((k) => permissionLabels.value[k] || k).join('、') || '无'
}

async function loadCatalog() {
  try {
    const [p, r] = await Promise.all([api.permissions(), api.listRoles()])
    permCatalog.value = p.items || []
    roles.value = r.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}
async function loadUsers() {
  loading.value = true
  try {
    const data = await api.listUsers(q.value.trim())
    users.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    loading.value = false
  }
}
async function refreshRoles() {
  try {
    const r = await api.listRoles()
    roles.value = r.items || []
  } catch {}
}
async function reload() {
  await refreshRoles()
  if (canUsersView.value) await loadUsers()
}
onMounted(async () => {
  tab.value = tabs.value[0]?.key || ''
  await loadCatalog()
  await reload()
})

let searchTimer = null
watch(q, () => {
  if (!canUsersView.value) return
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => loadUsers(), 250)
})

// ----------------------------------------------------------- resource grants
const grants = ref([])
const grantOptions = ref({ agent: [], knowledge: [] })
const grantModal = ref(null)
const grantBusy = ref(false)

async function loadGrants() {
  try {
    const data = await api.listResourceGrants()
    grants.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}
async function loadGrantOptions() {
  try {
    const [a, k] = await Promise.all([api.resourceGrantOptions('agent'), api.resourceGrantOptions('knowledge')])
    grantOptions.value = { agent: a.items || [], knowledge: k.items || [] }
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  }
}
function actionsForType(type) {
  const prefix = type === 'agent' ? 'agents.' : 'knowledge.'
  return permCatalog.value.filter((p) => p.key.startsWith(prefix))
}
function defaultGrantActions(type) {
  const wanted = type === 'agent'
    ? ['agents.view', 'agents.chat', 'agents.conversations']
    : ['knowledge.view', 'knowledge.retrieval']
  return wanted.filter((k) => permCatalog.value.some((p) => p.key === k))
}
function _grantActionArray(m, type) {
  if (m.mode === 'edit') return m.resource_type === type ? m.actions : null
  return type === 'agent' ? m.agentActions : m.knowledgeActions
}
function grantAllChecked(type) {
  const m = grantModal.value
  if (!m) return false
  const arr = _grantActionArray(m, type)
  if (!arr) return false
  const all = actionsForType(type).map((p) => p.key)
  return all.length > 0 && all.every((k) => arr.includes(k))
}
function toggleAllGrantActions(type) {
  const m = grantModal.value
  if (!m) return
  const arr = _grantActionArray(m, type)
  if (!arr) return
  const all = actionsForType(type).map((p) => p.key)
  const next = arr.length === all.length ? [] : all
  if (m.mode === 'edit') m.actions = next
  else if (type === 'agent') m.agentActions = next
  else m.knowledgeActions = next
}
function grantActionsTitle(g) {
  return (g.actions || []).map((k) => permissionLabels.value[k] || k).join('、') || '无'
}
function grantActionsText(g) {
  const labels = (g.actions || []).map((k) => permissionLabels.value[k] || k)
  if (!labels.length) return '无'
  return labels.length <= 3 ? labels.join('、') : `${labels.slice(0, 3).join('、')} 等 ${labels.length} 项`
}
const grantAgentSelected = computed(() => {
  const m = grantModal.value
  return !!m && m.mode === 'create' && (m.allAgents || m.agentIds.length > 0)
})
const grantKnowledgeSelected = computed(() => {
  const m = grantModal.value
  return !!m && m.mode === 'create' && (m.allKnowledge || m.knowledgeIds.length > 0)
})
function onAllAgentsChange() {
  if (grantModal.value?.allAgents) grantModal.value.agentIds = []
}
function onAllKnowledgeChange() {
  if (grantModal.value?.allKnowledge) grantModal.value.knowledgeIds = []
}
function openCreateGrant() {
  grantModal.value = {
    mode: 'create',
    subject_type: 'role',
    subject_id: roles.value[0]?.id || '',
    allAgents: false,
    agentIds: [],
    allKnowledge: false,
    knowledgeIds: [],
    agentActions: defaultGrantActions('agent'),
    knowledgeActions: defaultGrantActions('knowledge'),
  }
  loadGrantOptions()
}
function openEditGrant(g) {
  grantModal.value = {
    mode: 'edit',
    id: g.id,
    subject_type: g.subject_type,
    subject_id: g.subject_id,
    resource_type: g.resource_type,
    resource_id: g.resource_id,
    resource_name: g.resource_name,
    actions: [...(g.actions || [])],
  }
  loadGrantOptions()
}
async function saveGrant() {
  const m = grantModal.value
  if (!m) return
  if (!m.subject_id) { emit('toast', { kind: 'err', message: '请选择角色' }); return }
  const requests = []
  if (m.mode === 'edit') {
    if (!m.actions.length) { emit('toast', { kind: 'err', message: '请至少选择一项授权动作' }); return }
    requests.push({
      subject_type: m.subject_type, subject_id: m.subject_id,
      resource_type: m.resource_type, resource_id: m.resource_id, actions: [...m.actions],
    })
  } else {
    if (m.allAgents) requests.push({ resource_type: 'agent', resource_id: '*', actions: [...m.agentActions] })
    else for (const id of m.agentIds) requests.push({ resource_type: 'agent', resource_id: id, actions: [...m.agentActions] })
    if (m.allKnowledge) requests.push({ resource_type: 'knowledge', resource_id: '*', actions: [...m.knowledgeActions] })
    else for (const id of m.knowledgeIds) requests.push({ resource_type: 'knowledge', resource_id: id, actions: [...m.knowledgeActions] })
    if (!requests.length) { emit('toast', { kind: 'err', message: '请至少选择一个智能体或知识库' }); return }
    if (requests.some((r) => !r.actions.length)) { emit('toast', { kind: 'err', message: '请为选中的资源类型至少选择一项授权动作' }); return }
  }
  grantBusy.value = true
  try {
    for (const req of requests) {
      await api.createResourceGrant({ subject_type: m.subject_type, subject_id: m.subject_id, ...req })
    }
    emit('toast', { kind: 'ok', message: m.mode === 'edit' ? '资源授权已保存' : `已保存 ${requests.length} 条资源授权` })
    grantModal.value = null
    await loadGrants()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
    await loadGrants()
  } finally {
    grantBusy.value = false
  }
}
watch(tab, (value) => {
  if (value === 'grants') loadGrants()
  if (value === 'audit') loadAudit()
})

// ---------------------------------------------------------------- audit logs
const auditLogs = ref([])
const auditLoading = ref(false)
const AUDIT_LABELS = {
  login: '登录成功', login_failed: '登录失败', logout: '退出登录', password_change: '修改密码',
  user_create: '创建用户', user_update: '修改用户', user_delete: '删除用户',
  role_create: '创建角色', role_update: '修改角色', role_delete: '删除角色',
  grant_create: '新增授权', grant_update: '修改授权', grant_delete: '移除授权',
  admin_transfer: '更换系统管理员',
  admin_transfer_failed: '更换系统管理员失败',
  access_denied: '越权尝试被拒',
}
function auditLabel(action) { return AUDIT_LABELS[action] || action }
async function loadAudit() {
  auditLoading.value = true
  try {
    const data = await api.listAuditLogs(200)
    auditLogs.value = data.items || []
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    auditLoading.value = false
  }
}

// ------------------------------------------------------------------ user modal
const userModal = ref(null)
const userBusy = ref(false)
const adminRole = computed(() => roles.value.find((r) => r.name === '系统管理员') || null)
const editingSystemAdminUser = computed(() => {
  const m = userModal.value
  return !!(m && m.id && adminRole.value && m.role_id === adminRole.value.id)
})
const userRoleOptions = computed(() => {
  if (editingSystemAdminUser.value) return adminRole.value ? [adminRole.value] : []
  return roles.value.filter((r) => r.name !== '系统管理员')
})
function openCreateUser() {
  const allKeys = new Set(permCatalog.value.map((p) => p.key))
  const isFull = (r) => {
    const perms = r.permissions || []
    if (perms.includes('*')) return true
    return allKeys.size > 0 && perms.length === allKeys.size && perms.every((k) => allKeys.has(k))
  }
  const member = roles.value.find((r) => r.name === '普通成员') || roles.value.find((r) => !isFull(r))
  userModal.value = {
    id: '', username: '', name: '', password: '', email: '', phone: '',
    role_id: member?.id || roles.value[0]?.id || '', enabled: true, old_password: '',
  }
}
function openEditUser(u) {
  userModal.value = {
    id: u.id, username: u.username, name: u.name || '', password: '',
    email: u.email || '', phone: u.phone || '', role_id: u.role_id || '', enabled: !!u.enabled, old_password: '',
  }
}
async function saveUser() {
  const m = userModal.value
  if (!m) return
  if (!m.id && (!m.username.trim() || !m.password)) {
    emit('toast', { kind: 'err', message: '请填写用户名和密码' })
    return
  }
  if (m.id === props.currentUser?.id && m.password && !m.old_password) {
    emit('toast', { kind: 'err', message: '修改自己的密码需要先输入原密码' })
    return
  }
  userBusy.value = true
  try {
    if (m.id) {
      const payload = { name: m.name, email: m.email, phone: m.phone, enabled: m.enabled }
      if (m.role_id) payload.role_id = m.role_id
      if (m.password) {
        payload.password = m.password
        if (m.id === props.currentUser?.id) payload.old_password = m.old_password
      }
      await api.updateUser(m.id, payload)
      emit('toast', { kind: 'ok', message: '用户已更新' })
      emit('changed')
    } else {
      await api.createUser({
        username: m.username.trim(), name: m.name, password: m.password,
        email: m.email, phone: m.phone, role_id: m.role_id || null, enabled: m.enabled,
      })
      emit('toast', { kind: 'ok', message: '用户已创建' })
    }
    userModal.value = null
    await reload()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    userBusy.value = false
  }
}

// ------------------------------------------------------------------ role modal
const roleModal = ref(null)
const roleBusy = ref(false)
function openCreateRole() {
  roleModal.value = { id: '', name: '', description: '', permissions: [] }
}
function openEditRole(r) {
  const allKeys = permCatalog.value.map((p) => p.key)
  const perms = (r.permissions || []).includes('*') ? allKeys : [...(r.permissions || [])]
  roleModal.value = { id: r.id, name: r.name, description: r.description || '', permissions: perms }
}
function groupAllChecked(g) {
  const list = roleModal.value?.permissions || []
  return g.items.length > 0 && g.items.every((p) => list.includes(p.key))
}
function toggleGroup(g) {
  const m = roleModal.value
  if (!m) return
  const keys = g.items.map((p) => p.key)
  if (groupAllChecked(g)) {
    m.permissions = m.permissions.filter((k) => !keys.includes(k))
  } else {
    const set = new Set([...m.permissions, ...keys])
    m.permissions = permCatalog.value.map((p) => p.key).filter((k) => set.has(k))
  }
}
async function saveRole() {
  const m = roleModal.value
  if (!m) return
  if (!m.name.trim()) {
    emit('toast', { kind: 'err', message: '请填写角色名称' })
    return
  }
  roleBusy.value = true
  try {
    if (m.id) await api.updateRole(m.id, { name: m.name.trim(), description: m.description, permissions: m.permissions })
    else await api.createRole({ name: m.name.trim(), description: m.description, permissions: m.permissions })
    emit('toast', { kind: 'ok', message: '角色已保存' })
    roleModal.value = null
    await loadCatalog()
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    roleBusy.value = false
  }
}

// -------------------------------------------------------- transfer system admin
const transferModal = ref(null)
const transferBusy = ref(false)
const transferCandidates = computed(() =>
  users.value.filter((u) => u.enabled && u.role_name !== '系统管理员' && u.id !== props.currentUser?.id)
)
async function openTransferAdmin() {
  try { await loadUsers() } catch {}
  transferModal.value = { user_id: '', password: '' }
}
async function submitTransfer() {
  const m = transferModal.value
  if (!m) return
  if (!m.user_id) { emit('toast', { kind: 'err', message: '请选择新的系统管理员' }); return }
  if (!m.password) { emit('toast', { kind: 'err', message: '请输入当前系统管理员的登录密码' }); return }
  transferBusy.value = true
  try {
    const target = users.value.find((u) => u.id === m.user_id)
    await api.transferSystemAdmin({ user_id: m.user_id, password: m.password })
    emit('toast', { kind: 'ok', message: `系统管理员已更换为 ${target?.name || target?.username || '新用户'}（原管理员已降为普通成员）` })
    transferModal.value = null
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    transferBusy.value = false
  }
}

// ------------------------------------------------------------------ delete
const deleteTarget = ref(null)
const deleteBusy = ref(false)
function askDeleteUser(u) { deleteTarget.value = { kind: 'user', id: u.id, name: u.name || u.username } }
function askDeleteRole(r) { deleteTarget.value = { kind: 'role', id: r.id, name: r.name } }
function askDeleteGrant(g) { deleteTarget.value = { kind: 'grant', id: g.id, name: `${g.subject_name} · ${g.resource_name}` } }
async function confirmDelete() {
  const t = deleteTarget.value
  if (!t) return
  deleteBusy.value = true
  try {
    if (t.kind === 'user') await api.deleteUser(t.id)
    else if (t.kind === 'role') await api.deleteRole(t.id)
    else await api.deleteResourceGrant(t.id)
    emit('toast', { kind: 'ok', message: t.kind === 'user' ? '用户已删除' : (t.kind === 'role' ? '角色已删除' : '资源授权已移除') })
    deleteTarget.value = null
    if (t.kind === 'user') await loadUsers()
    else if (t.kind === 'role') await refreshRoles()
    else await loadGrants()
    emit('changed')
  } catch (err) {
    emit('toast', { kind: 'err', message: err.message })
  } finally {
    deleteBusy.value = false
  }
}
</script>

<template>
  <div class="sys-shell">
    <header class="sys-top">
      <button class="btn" @click="emit('back')"><UiIcon name="arrow-left" :size="14" /> 返回工作空间</button>
      <span class="sys-title">系统管理</span>
      <div class="sys-user">
        <span class="sys-user-avatar"><UiIcon name="user" :size="14" /></span>
        {{ currentUser?.name || currentUser?.username }}（{{ currentUser?.username }}）
      </div>
    </header>

    <div class="sys-body">
      <nav class="sys-nav">
        <button
          v-for="t in tabs"
          :key="t.key"
          class="sys-nav-item"
          :class="{ active: tab === t.key }"
          @click="tab = t.key"
        ><UiIcon :name="t.icon" :size="15" /> {{ t.label }}</button>
        <div class="sys-nav-note">权限点：智能体 / 知识库 / 模型配置 / 工具 / 记录 / 用户 / 角色</div>
      </nav>

      <main class="sys-main">
        <div v-if="!tabs.length" class="empty-state">你当前的角色没有系统管理权限</div>

        <template v-else-if="tab === 'users'">
          <div class="sys-head"><h2>用户管理</h2></div>
          <div class="sys-panel">
            <div class="sys-toolbar">
              <button v-if="canUsersCreate" class="btn primary" @click="openCreateUser"><UiIcon name="plus" :size="14" /> 创建用户</button>
              <input v-model="q" class="input sys-search" placeholder="按姓名 / 用户名 / 邮箱搜索" />
            </div>
            <div v-if="loading" class="empty-state"><span class="spinner"></span> 加载中…</div>
            <div v-else-if="!users.length" class="empty-state">没有匹配的用户</div>
            <div v-else class="table-wrap">
              <table class="sys-table">
                <thead>
                  <tr><th>姓名</th><th>用户名</th><th>角色</th><th>状态</th><th>邮箱</th><th>手机号</th><th>来源</th><th>创建时间</th><th>操作</th></tr>
                </thead>
                <tbody>
                  <tr v-for="u in users" :key="u.id">
                    <td><b>{{ u.name }}</b></td>
                    <td class="mono">{{ u.username }}</td>
                    <td><span class="badge blue">{{ u.role_name || '未分配' }}</span></td>
                    <td><span class="status-dot" :class="{ on: u.enabled }">{{ u.enabled ? '已启用' : '已停用' }}</span></td>
                    <td>{{ u.email || '—' }}</td>
                    <td>{{ u.phone || '—' }}</td>
                    <td>{{ u.source === 'system' ? '系统用户' : u.source }}</td>
                    <td class="tiny nowrap">{{ formatLocalDateTime(u.create_time) }}</td>
                    <td v-if="canUserEditAny || canUsersDelete" class="nowrap">
                      <button v-if="canUserEditAny" class="btn small" @click="openEditUser(u)">编辑</button>
                      <button v-if="canUsersDelete" class="btn small danger" :disabled="u.id === currentUser?.id" @click="askDeleteUser(u)">删除</button>
                    </td>
                    <td v-else class="tiny">—</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>

        <template v-else-if="tab === 'roles'">
          <div class="sys-head"><h2>角色权限</h2></div>
          <div class="sys-panel">
            <div class="sys-toolbar">
              <button v-if="can('roles.create')" class="btn primary" @click="openCreateRole"><UiIcon name="plus" :size="14" /> 创建角色</button>
              <span class="tiny">「系统管理员」为受保护角色：仅有唯一账号、不可编辑、不可删除，只能「更换管理员」。其他角色可自定义名称、描述与权限点。</span>
            </div>
            <div class="table-wrap">
              <table class="sys-table">
                <thead><tr><th>角色名称</th><th>描述</th><th>权限点</th><th>用户数</th><th>类型</th><th>操作</th></tr></thead>
                <tbody>
                  <tr v-for="r in roles" :key="r.id">
                    <td><b>{{ r.name }}</b></td>
                    <td>{{ r.description || '—' }}</td>
                    <td class="sys-perm-cell" :title="permissionFullText(r)">{{ permissionText(r) }}</td>
                    <td>{{ r.user_count }}</td>
                    <td><span class="badge" :class="r.builtin ? 'violet' : 'blue'">{{ r.builtin ? '内置' : '自定义' }}</span></td>
                    <td class="nowrap">
                      <template v-if="isSysAdminRole(r)">
                        <button v-if="isSysAdmin" class="btn small" @click="openTransferAdmin">更换管理员</button>
                        <span v-else class="tiny">受保护</span>
                      </template>
                      <template v-else>
                        <button v-if="can('roles.edit')" class="btn small" @click="openEditRole(r)">编辑</button>
                        <button v-if="can('roles.delete')" class="btn small danger" @click="askDeleteRole(r)">删除</button>
                        <span v-if="!can('roles.edit') && !can('roles.delete')" class="tiny">—</span>
                      </template>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>

        <template v-else-if="tab === 'grants'">
          <div class="sys-head"><h2>资源授权</h2></div>
          <div class="sys-panel">
            <div class="sys-toolbar">
              <button v-if="can('grants.create')" class="btn primary" @click="openCreateGrant"><UiIcon name="plus" :size="14" /> 添加授权</button>
              <span class="tiny">非管理员角色只能看到被授权的智能体 / 知识库；拥有全部权限的管理员角色可访问所有资源。</span>
            </div>
            <div v-if="!grants.length" class="empty-state">还没有资源授权</div>
            <div v-else class="table-wrap">
              <table class="sys-table">
                <thead><tr><th>授权对象</th><th>资源类型</th><th>资源</th><th>授权动作</th><th>授权时间</th><th>操作</th></tr></thead>
                <tbody>
                  <tr v-for="g in grants" :key="g.id">
                    <td><span class="badge violet">{{ g.subject_type === 'role' ? '角色' : '用户' }}</span> <b>{{ g.subject_name }}</b></td>
                    <td>{{ g.resource_type === 'agent' ? '智能体' : '知识库' }}</td>
                    <td>{{ g.resource_name }}</td>
                    <td class="sys-perm-cell" :title="grantActionsTitle(g)">{{ grantActionsText(g) }}</td>
                    <td class="tiny nowrap">{{ formatLocalDateTime(g.create_time) }}</td>
                    <td class="nowrap">
                      <button v-if="can('grants.edit')" class="btn small" @click="openEditGrant(g)">编辑</button>
                      <button v-if="can('grants.delete')" class="btn small danger" @click="askDeleteGrant(g)">移除</button>
                      <span v-if="!can('grants.edit') && !can('grants.delete')" class="tiny">—</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>

        <template v-else-if="tab === 'audit'">
          <div class="sys-head"><h2>审计日志</h2></div>
          <div class="sys-panel">
            <div class="sys-toolbar">
              <button class="btn" @click="loadAudit"><UiIcon name="refresh" :size="14" /> 刷新</button>
              <span class="tiny">记录登录、退出、改密与用户 / 角色 / 资源授权变更（最近 200 条，时间倒序）。</span>
            </div>
            <div v-if="auditLoading" class="empty-state"><span class="spinner"></span> 加载中…</div>
            <div v-else-if="!auditLogs.length" class="empty-state">暂无审计记录</div>
            <div v-else class="table-wrap">
              <table class="sys-table">
                <thead><tr><th>时间</th><th>用户</th><th>操作</th><th>摘要</th><th>IP</th></tr></thead>
                <tbody>
                  <tr v-for="a in auditLogs" :key="a.id">
                    <td class="tiny nowrap">{{ formatLocalDateTime(a.create_time) }}</td>
                    <td>{{ a.username || '—' }}</td>
                    <td><span class="badge" :class="a.action === 'login_failed' ? 'orange' : 'blue'">{{ auditLabel(a.action) }}</span></td>
                    <td class="tiny audit-summary">{{ a.summary }}</td>
                    <td class="tiny mono nowrap">{{ a.ip || '—' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </main>
    </div>

    <ModalDialog
      v-if="userModal"
      :title="userModal.id ? '编辑用户' : '创建用户'"
      confirm-text="保存"
      :busy="userBusy"
      wide
      @close="userModal = null"
      @confirm="saveUser"
    >
      <div class="sys-form-grid">
        <label class="field">
          <span class="field-label">用户名 *</span>
          <input v-model="userModal.username" class="input" :disabled="!!userModal.id" maxlength="64" placeholder="登录用户名" />
        </label>
        <label v-if="!userModal.id || can('users.edit')" class="field">
          <span class="field-label">姓名</span>
          <input v-model="userModal.name" class="input" maxlength="64" placeholder="显示名称" />
        </label>
        <label v-if="!userModal.id || can('users.reset_password')" class="field">
          <span class="field-label">{{ userModal.id ? '新密码（留空不修改）' : '密码 *' }}</span>
          <input v-model="userModal.password" type="password" class="input" maxlength="128" placeholder="至少 8 位，字母/数字/符号至少两种" autocomplete="new-password" />
        </label>
        <label v-if="userModal.id && userModal.id === currentUser?.id" class="field">
          <span class="field-label">原密码 <span class="tiny">（修改自己的密码时必填）</span></span>
          <input v-model="userModal.old_password" type="password" class="input" maxlength="128" autocomplete="current-password" placeholder="请输入当前登录密码" />
        </label>
        <label v-if="!userModal.id || can('users.assign_role')" class="field">
          <span class="field-label">角色</span>
          <select v-model="userModal.role_id" class="select" :disabled="editingSystemAdminUser">
            <option value="">未分配</option>
            <option v-for="r in userRoleOptions" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
          <span v-if="editingSystemAdminUser" class="tiny">系统管理员角色的任免请使用角色页的「更换管理员」</span>
        </label>
        <label v-if="!userModal.id || can('users.edit')" class="field">
          <span class="field-label">邮箱</span>
          <input v-model="userModal.email" class="input" maxlength="128" placeholder="可选" />
        </label>
        <label v-if="!userModal.id || can('users.edit')" class="field">
          <span class="field-label">手机号</span>
          <input v-model="userModal.phone" class="input" maxlength="32" placeholder="可选" />
        </label>
      </div>
      <label v-if="!userModal.id || can('users.enable')" class="check" style="margin-top: 6px"><input v-model="userModal.enabled" type="checkbox" /> 启用账号</label>
    </ModalDialog>

    <ModalDialog
      v-if="roleModal"
      :title="roleModal.id ? '编辑角色' : '创建角色'"
      confirm-text="保存"
      :busy="roleBusy"
      wide
      @close="roleModal = null"
      @confirm="saveRole"
    >
      <div class="field">
        <span class="field-label">角色名称 *</span>
        <input v-model="roleModal.name" class="input" maxlength="64" placeholder="例如：知识库编辑" />
      </div>
      <div class="field">
        <span class="field-label">描述</span>
        <input v-model="roleModal.description" class="input" maxlength="256" placeholder="可选" />
      </div>
      <div class="field">
        <span class="field-label">权限点 <span class="tiny" style="margin-left: 6px">已选 {{ roleModal.permissions.length }} / {{ permCatalog.length }}</span></span>
        <div v-for="g in permissionGroups" :key="g.name" class="sys-perm-group">
          <div class="sys-perm-group-head">
            <b>{{ g.name }}</b>
            <button type="button" class="sys-perm-all" @click="toggleGroup(g)">{{ groupAllChecked(g) ? '取消本组' : '全选本组' }}</button>
          </div>
          <div class="sys-perm-grid">
            <label v-for="p in g.items" :key="p.key" class="sys-perm-item">
              <input v-model="roleModal.permissions" type="checkbox" :value="p.key" />
              <span><b>{{ p.label }}</b><small>{{ p.description }}</small></span>
            </label>
          </div>
        </div>
      </div>
    </ModalDialog>

    <ModalDialog
      v-if="grantModal"
      :title="grantModal.mode === 'edit' ? '编辑资源授权' : '添加资源授权'"
      :confirm-text="grantModal.mode === 'edit' ? '保存' : '保存授权'"
      :busy="grantBusy"
      wide
      @close="grantModal = null"
      @confirm="saveGrant"
    >
      <template v-if="grantModal.mode === 'edit'">
        <div class="field">
          <span class="field-label">角色</span>
          <input class="input" :value="roles.find((r) => r.id === grantModal.subject_id)?.name || ''" disabled />
        </div>
        <div class="field">
          <span class="field-label">资源</span>
          <input class="input" :value="(grantModal.resource_type === 'agent' ? '智能体 · ' : '知识库 · ') + (grantModal.resource_name || '')" disabled />
        </div>
        <div class="field">
          <div class="sys-perm-group-head" style="margin-bottom: 6px">
            <span class="field-label" style="margin: 0">授权动作 <span class="tiny" style="margin-left: 6px">已选 {{ grantModal.actions.length }} / {{ actionsForType(grantModal.resource_type).length }}（保存时自动含「查看」）</span></span>
            <button type="button" class="sys-perm-all" @click="toggleAllGrantActions(grantModal.resource_type)">{{ grantAllChecked(grantModal.resource_type) ? '清空' : '全选' }}</button>
          </div>
          <div class="sys-perm-grid">
            <label v-for="p in actionsForType(grantModal.resource_type)" :key="p.key" class="sys-perm-item">
              <input v-model="grantModal.actions" type="checkbox" :value="p.key" />
              <span><b>{{ p.label }}</b><small>{{ p.description }}</small></span>
            </label>
          </div>
        </div>
      </template>

      <template v-else>
        <div class="field">
          <span class="field-label">角色</span>
          <select v-model="grantModal.subject_id" class="select">
            <option v-for="r in roles" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
        </div>
        <p class="tiny" style="margin: 0 0 10px">可同时选择<b>智能体</b>与<b>知识库</b>（可多选），并为两类资源分别勾选允许的动作（保存时会自动包含「查看」动作）。</p>

        <div class="field grant-group">
          <div class="sys-perm-group-head">
            <span class="field-label" style="margin: 0">智能体 <span v-if="grantAgentSelected" class="tiny" style="margin-left: 6px">{{ grantModal.allAgents ? '全部' : `已选 ${grantModal.agentIds.length} 个` }}</span></span>
            <label class="check tiny" style="margin: 0"><input type="checkbox" v-model="grantModal.allAgents" @change="onAllAgentsChange" /> 全部智能体</label>
          </div>
          <div v-if="grantModal.allAgents" class="tiny">已选择全部智能体（含以后新建的智能体）。</div>
          <div v-else class="grant-resource-list">
            <label v-for="o in grantOptions.agent" :key="o.id" class="grant-resource-chip" :class="{ on: grantModal.agentIds.includes(o.id) }">
              <input v-model="grantModal.agentIds" type="checkbox" :value="o.id" /> {{ o.name }}
            </label>
            <span v-if="!grantOptions.agent.length" class="tiny">还没有智能体</span>
          </div>
        </div>
        <div v-if="grantAgentSelected" class="field">
          <div class="sys-perm-group-head" style="margin-bottom: 6px">
            <span class="field-label" style="margin: 0">智能体动作 <span class="tiny" style="margin-left: 6px">已选 {{ grantModal.agentActions.length }} / {{ actionsForType('agent').length }}</span></span>
            <button type="button" class="sys-perm-all" @click="toggleAllGrantActions('agent')">{{ grantAllChecked('agent') ? '清空' : '全选' }}</button>
          </div>
          <div class="sys-perm-grid">
            <label v-for="p in actionsForType('agent')" :key="p.key" class="sys-perm-item">
              <input v-model="grantModal.agentActions" type="checkbox" :value="p.key" />
              <span><b>{{ p.label }}</b><small>{{ p.description }}</small></span>
            </label>
          </div>
        </div>

        <div class="field grant-group">
          <div class="sys-perm-group-head">
            <span class="field-label" style="margin: 0">知识库 <span v-if="grantKnowledgeSelected" class="tiny" style="margin-left: 6px">{{ grantModal.allKnowledge ? '全部' : `已选 ${grantModal.knowledgeIds.length} 个` }}</span></span>
            <label class="check tiny" style="margin: 0"><input type="checkbox" v-model="grantModal.allKnowledge" @change="onAllKnowledgeChange" /> 全部知识库</label>
          </div>
          <div v-if="grantModal.allKnowledge" class="tiny">已选择全部知识库（含以后新建的知识库）。</div>
          <div v-else class="grant-resource-list">
            <label v-for="o in grantOptions.knowledge" :key="o.id" class="grant-resource-chip" :class="{ on: grantModal.knowledgeIds.includes(o.id) }">
              <input v-model="grantModal.knowledgeIds" type="checkbox" :value="o.id" /> {{ o.name }}
            </label>
            <span v-if="!grantOptions.knowledge.length" class="tiny">还没有知识库</span>
          </div>
        </div>
        <div v-if="grantKnowledgeSelected" class="field">
          <div class="sys-perm-group-head" style="margin-bottom: 6px">
            <span class="field-label" style="margin: 0">知识库动作 <span class="tiny" style="margin-left: 6px">已选 {{ grantModal.knowledgeActions.length }} / {{ actionsForType('knowledge').length }}</span></span>
            <button type="button" class="sys-perm-all" @click="toggleAllGrantActions('knowledge')">{{ grantAllChecked('knowledge') ? '清空' : '全选' }}</button>
          </div>
          <div class="sys-perm-grid">
            <label v-for="p in actionsForType('knowledge')" :key="p.key" class="sys-perm-item">
              <input v-model="grantModal.knowledgeActions" type="checkbox" :value="p.key" />
              <span><b>{{ p.label }}</b><small>{{ p.description }}</small></span>
            </label>
          </div>
        </div>
        <div v-if="!grantAgentSelected && !grantKnowledgeSelected" class="tiny" style="margin-top: 4px">请选择要授权的智能体和 / 或知识库（可同时选择）。</div>
      </template>
    </ModalDialog>

    <ModalDialog
      v-if="transferModal"
      title="更换系统管理员"
      confirm-text="确认更换"
      :busy="transferBusy"
      @close="transferModal = null"
      @confirm="submitTransfer"
    >
      <p class="tiny" style="line-height: 1.75; margin: 0 0 12px">
        系统管理员是受保护的内置角色，<b>不可编辑、不可删除</b>。选择一位已启用的用户成为新的系统管理员；确认后原系统管理员将变为「普通成员」。此操作需要验证你（当前系统管理员）的登录密码。
      </p>
      <div class="field">
        <span class="field-label">新的系统管理员 *</span>
        <select v-model="transferModal.user_id" class="select">
          <option value="">请选择用户</option>
          <option v-for="u in transferCandidates" :key="u.id" :value="u.id">{{ u.name }}（{{ u.username }}）</option>
        </select>
        <span v-if="!transferCandidates.length" class="tiny">没有可选的启用用户（不含系统管理员）</span>
      </div>
      <div class="field">
        <span class="field-label">当前系统管理员密码 *</span>
        <input v-model="transferModal.password" type="password" class="input" autocomplete="current-password" placeholder="请输入你的登录密码" />
      </div>
    </ModalDialog>

    <ModalDialog
      v-if="deleteTarget"
      :title="deleteTarget.kind === 'user' ? '删除用户' : (deleteTarget.kind === 'role' ? '删除角色' : '移除资源授权')"
      :confirm-text="deleteTarget.kind === 'grant' ? '确认移除' : '确认删除'"
      :busy="deleteBusy"
      @close="deleteTarget = null"
      @confirm="confirmDelete"
    >
      <p v-if="deleteTarget.kind === 'grant'">确定移除「{{ deleteTarget.name }}」的这条资源授权吗？之后该角色将无法再访问该资源（除非还有其他授权）。</p>
      <p v-else>确定删除{{ deleteTarget.kind === 'user' ? '用户' : '角色' }}「{{ deleteTarget.name }}」吗？{{ deleteTarget.kind === 'user' ? '其登录会话会一并失效。' : '删除后不可恢复。' }}</p>
    </ModalDialog>
  </div>
</template>

<style scoped>
.sys-shell { height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
.sys-top { height: 54px; flex: none; display: flex; align-items: center; gap: 14px; padding: 0 20px; border-bottom: 1px solid var(--hair-2); }
.sys-title { font-size: 17px; font-weight: 700; letter-spacing: -0.02em; }
.sys-user { margin-left: auto; display: flex; align-items: center; gap: 7px; font-size: 12.5px; color: var(--ink-2); }
.sys-user-avatar { width: 24px; height: 24px; border-radius: 50%; display: grid; place-items: center; background: var(--accent-soft); color: var(--accent); }
.sys-body { flex: 1 1 auto; min-height: 0; display: flex; }
.sys-nav { width: 210px; flex: none; padding: 16px 12px; border-right: 1px solid var(--hair-2); display: flex; flex-direction: column; gap: 4px; background: var(--panel-bg); }
.sys-nav-item { display: flex; align-items: center; gap: 9px; padding: 10px 12px; border-radius: 10px; border: 0; background: transparent; color: var(--ink-2); font-size: 13.5px; font-weight: 600; text-align: left; }
.sys-nav-item:hover { background: var(--glass-2); color: var(--ink); }
.sys-nav-item.active { background: var(--accent-soft); color: var(--accent); }
.sys-nav-note { margin-top: auto; font-size: 11.5px; color: var(--ink-3); line-height: 1.6; padding: 8px 10px; }
.sys-main { flex: 1 1 auto; min-width: 0; overflow: auto; padding: 20px 26px 30px; }
.sys-head h2 { font-size: 20px; letter-spacing: -0.02em; }
.sys-panel { margin-top: 12px; border-radius: var(--r-m); border: 1px solid var(--hair); background: var(--card-bg); box-shadow: var(--sh-1), inset 0 1px 0 var(--specular); padding: 16px 18px; }
.sys-toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.sys-search { width: 260px; margin-left: auto; }
.sys-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.sys-table th { text-align: left; padding: 9px 10px; background: var(--glass-2); color: var(--ink-2); font-size: 11.5px; border-bottom: 1px solid var(--hair-2); white-space: nowrap; }
.sys-table td { padding: 10px; border-bottom: 1px solid var(--hair-2); vertical-align: middle; }
.sys-table tr:last-child td { border-bottom: 0; }
.status-dot { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-2); white-space: nowrap; }
.status-dot::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: var(--ink-3); }
.status-dot.on::before { background: var(--green); }
.status-dot.on { color: var(--green); }
.sys-perm-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.sys-perm-group { margin-bottom: 12px; }
.sys-perm-group:last-child { margin-bottom: 0; }
.sys-perm-group-head { display: flex; align-items: center; justify-content: space-between; margin: 2px 2px 6px; }
.sys-perm-group-head b { font-size: 12.5px; color: var(--ink-2); letter-spacing: 0.02em; }
.sys-perm-all { border: 0; background: transparent; color: var(--accent); font-size: 12px; cursor: pointer; padding: 2px 6px; border-radius: 6px; }
.sys-perm-all:hover { background: var(--accent-soft); }
.sys-perm-item { display: flex; align-items: flex-start; gap: 8px; padding: 9px 10px; border: 1px solid var(--hair-2); border-radius: 9px; background: var(--glass-2); cursor: pointer; }
.sys-perm-item input { margin-top: 3px; }
.sys-perm-item b { display: block; font-size: 12.5px; }
.sys-perm-item small { color: var(--ink-2); font-size: 11.5px; line-height: 1.45; }
.sys-perm-cell { max-width: 340px; line-height: 1.6; }
.sys-form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px; }
.audit-summary { min-width: 220px; white-space: normal; line-height: 1.55; }

.grant-group { margin-bottom: 12px; }
.grant-resource-list { display: flex; flex-wrap: wrap; gap: 6px; }
.grant-resource-chip { display: inline-flex; align-items: center; gap: 5px; padding: 5px 9px; border: 1px solid var(--hair-2); border-radius: 8px; background: var(--glass-2); font-size: 12px; cursor: pointer; }
.grant-resource-chip.on { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
</style>
